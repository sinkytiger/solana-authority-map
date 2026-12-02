"""브릿지 토큰의 공급 증가가 실제로 다른 체인에서 넘어온 것인지, 공개 브릿지 조회 API로 출처를 확인한다(2026-11-30).

왜: 발행 권한이 브릿지 PDA인 토큰은 브릿지 프로그램만 발행할 수 있어, 솔라나 쪽만 보면 정상 발행과
    가짜 메시지로 생긴 발행(2022년 Wormhole 사고 같은 경우)이 똑같이 보인다. 상대 체인 출처가 확인되는지 따로 본다.

방법:
  1) 공급이 는 구간(직전 비교 ~ 이번 비교)에 발행 권한 주소가 들어간 거래를 찾고(getSignaturesForAddress),
     그 거래의 MintTo·MintToChecked 중 이 민트 것만 더한다(바깥·안쪽 명령 모두).
  2) 발행 거래마다 조회:
     - LayerZero OFT: https://scan.layerzero-api.com/v1/messages/tx/<솔라나 거래> → 받는 쪽 거래가 이 거래인 메시지의
       보낸 체인·보낸 거래·상태·필수 검증자(DVN) 수
     - Wormhole(토큰 브릿지·NTT): https://api.wormholescan.io/api/v1/operations?txHash=<솔라나 거래> → 솔라나로 들어온
       메시지의 보낸 체인·보낸 거래
     - Chainlink CCIP: https://api.ccip.chain.link/v2/messages?q=<솔라나 거래> (공식 CCIP API, docs.chain.link/ccip/tools/api)
       → 받는 쪽 거래(receiptTransactionHash)가 이 거래인 메시지의 보낸 체인·보낸 거래·상태
       (2026-11-30 검토 지적: 처음엔 공개 조회 수단이 없다고 적었으나 공식 API가 있어 연결했다)
  3) 판정: 발행 거래를 모두 찾았고 모두 출처가 확인되면 '확인', 못 찾거나 조회가 안 된 것이 있으면 '대기'(다음 비교에서 다시),
     조회 수단이 없으면 '조회 수단 없음'.
체인 번호: Wormhole sdk/vaa/structs.go, LayerZero metadata.layerzero-api.com(eid). 2026-11-30 확인.
"""
import time
from datetime import datetime, timezone, timedelta

import requests

import read_authorities as ra
from verify_mapping import find_pda

KST = timezone(timedelta(hours=9))
UA = {"User-Agent": "authority-map/0.1"}
WH_CHAIN = {1: "솔라나", 2: "이더리움", 4: "BNB 체인", 5: "폴리곤", 6: "아발란체", 23: "아비트럼", 24: "옵티미즘", 30: "베이스"}
LZ_CHAIN = {"ethereum": "이더리움", "bsc": "BNB 체인", "avalanche": "아발란체", "polygon": "폴리곤", "arbitrum": "아비트럼",
            "optimism": "옵티미즘", "base": "베이스", "solana": "솔라나"}
LZ_EID = {30101: "이더리움", 30102: "BNB 체인", 30106: "아발란체", 30109: "폴리곤", 30110: "아비트럼", 30111: "옵티미즘",
          30184: "베이스", 30168: "솔라나"}
WORMHOLE_WTT = "wormDTUJ6AWPNvk59vGQbDvGJmqbDTdgWgAqcLBCgUb"
METHOD = {"layerzero_oft": "LayerZero Scan", "wormhole_wtt": "Wormholescan", "wormhole_ntt": "Wormholescan", "ccip": "CCIP API"}
SCAN_LINK = {"LayerZero Scan": "https://layerzeroscan.com/tx/{}", "Wormholescan": "https://wormholescan.io/#/tx/{}",
             "CCIP API": "https://explorer.solana.com/tx/{}"}
CCIP_CHAIN = {"ethereum-mainnet": "이더리움", "binance_smart_chain-mainnet": "BNB 체인", "avalanche-mainnet": "아발란체",
              "polygon-mainnet": "폴리곤", "ethereum-mainnet-arbitrum-1": "아비트럼", "ethereum-mainnet-optimism-1": "옵티미즘",
              "ethereum-mainnet-base-1": "베이스"}


def ts(iso):
    return datetime.fromisoformat(iso).timestamp()


def mint_txs(mint, authority, since_ts, until_ts, cap=25, pages=3):
    """구간 안에서 발행 권한 주소가 들어간 거래 → 이 민트의 발행량. (발행 거래 목록, 다 못 봤는지)."""
    window, before, partial = [], None, False
    for _ in range(pages):
        opts = {"limit": 1000, "commitment": "finalized"}
        if before:
            opts["before"] = before
        sigs = ra.rpc("getSignaturesForAddress", [authority, opts])
        if not sigs:
            break
        window += [s for s in sigs if since_ts <= (s.get("blockTime") or 0) <= until_ts and not s.get("err")]
        before = sigs[-1]["signature"]
        if (sigs[-1].get("blockTime") or 0) < since_ts:
            break
    else:
        partial = True  # 구간 끝까지 못 감
    if len(window) > cap:
        window, partial = window[:cap], True
    rows = []
    for s in window:
        tx = ra.rpc("getTransaction", [s["signature"], {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 1,
                                                         "commitment": "finalized"}])
        if not tx:
            partial = True
            continue
        ixs = list(tx["transaction"]["message"]["instructions"])
        for inner in tx["meta"].get("innerInstructions") or []:
            ixs += inner["instructions"]
        amt = 0
        for ix in ixs:
            p = ix.get("parsed")
            if isinstance(p, dict) and p.get("type") in ("mintTo", "mintToChecked") and p["info"].get("mint") == mint:
                amt += int(p["info"].get("amount") or p["info"].get("tokenAmount", {}).get("amount") or 0)
        if amt:
            rows.append({"sig": s["signature"], "amount": amt, "time": s.get("blockTime")})
    return rows, partial


def scan_address(kind, mint, authority):
    """발행 거래를 찾을 때 볼 주소. Wormhole 토큰 브릿지는 발행 권한(mint_signer)을 모든 포장 토큰이 같이 쓰므로,
    토큰마다 하나인 WrappedMeta 계정(씨앗 ["meta", 민트])을 본다. 그 주소에 토큰 브릿지 소유 계정이 있을 때만 쓰고(체인에서 확인),
    없으면 발행 권한을 본다. 2026-11-30 AGI로 시험: 이 계정의 거래에 AGI 발행 거래가 있었다."""
    if kind == "wormhole_wtt":
        meta = find_pda([b"meta", ra.b58decode(mint)], WORMHOLE_WTT)
        acct = ra.get_accounts([meta], "base64")[meta]
        if acct and acct["owner"] == WORMHOLE_WTT:
            return meta
    return authority


def lookup_lz(sig):
    r = requests.get(f"https://scan.layerzero-api.com/v1/messages/tx/{sig}", headers=UA, timeout=30)
    if r.status_code == 404:
        return {"found": False}
    r.raise_for_status()
    for m in r.json().get("data") or []:
        if ((m.get("destination") or {}).get("tx") or {}).get("txHash") == sig:
            pw = m.get("pathway") or {}
            src = LZ_CHAIN.get((pw.get("sender") or {}).get("chain")) or LZ_EID.get(pw.get("srcEid")) or str(pw.get("srcEid"))
            return {"found": True, "src": src, "src_tx": ((m.get("source") or {}).get("tx") or {}).get("txHash"),
                    "status": (m.get("status") or {}).get("name"),
                    "dvn": ((m.get("config") or {}).get("inboundConfig") or {}).get("requiredDVNCount")}
    return {"found": False}


def lookup_wh(sig, mint):
    r = requests.get("https://api.wormholescan.io/api/v1/operations", params={"txHash": sig}, headers=UA, timeout=30)
    if r.status_code == 404:
        return {"found": False}
    r.raise_for_status()
    for op in r.json().get("operations") or []:
        tgt = (((op.get("targetChain") or {}).get("transaction") or {}).get("txHash"))
        sp = ((op.get("content") or {}).get("standarizedProperties") or {})
        if tgt == sig or (tgt is None and sp.get("toChain") == 1 and sp.get("fromChain") != 1):
            sc = op.get("sourceChain") or {}
            return {"found": True, "src": WH_CHAIN.get(sc.get("chainId"), f"체인 ID {sc.get('chainId')}"),
                    "src_tx": (sc.get("transaction") or {}).get("txHash"), "status": sc.get("status")}
    return {"found": False}


def lookup_ccip(sig):
    r = requests.get("https://api.ccip.chain.link/v2/messages", params={"q": sig}, headers=UA, timeout=30)
    if r.status_code == 404:
        return {"found": False}
    r.raise_for_status()
    for m in r.json().get("data") or []:
        if m.get("receiptTransactionHash") == sig:
            src = m.get("sourceNetworkInfo") or {}
            return {"found": True, "src": CCIP_CHAIN.get(src.get("name"), src.get("displayName") or src.get("name")),
                    "src_tx": m.get("sendTransactionHash"), "status": m.get("status")}
    return {"found": False}


def check(kind, mint, authority, since_iso, until_iso, increase, lookups=None):
    """판정 결과(dict). lookups는 시험용으로 조회 함수를 바꿔 끼울 때 쓴다."""
    method = METHOD.get(kind)
    out = {"method": method, "increase": increase, "checked_at": datetime.now(KST).isoformat(timespec="seconds")}
    if not method:
        out.update(status="조회 수단 없음", minted=None, traced=None, partial=False, txs=[])
        return out
    lk = lookups or {"LayerZero Scan": lookup_lz, "Wormholescan": lambda s: lookup_wh(s, mint), "CCIP API": lookup_ccip}
    rows, partial = mint_txs(mint, scan_address(kind, mint, authority), ts(since_iso) - 60, ts(until_iso) + 60)
    for row in rows:
        try:
            row.update(lk[method](row["sig"]))
        except Exception as ex:  # 조회 API 오류는 '대기'로 둔다(감시는 계속)
            row.update(found=None, error=type(ex).__name__)
        time.sleep(0.2)
    minted = sum(r["amount"] for r in rows)
    traced = sum(r["amount"] for r in rows if r.get("found"))
    ok = rows and not partial and all(r.get("found") for r in rows) and minted >= increase
    out.update(status="확인" if ok else "대기", minted=minted, traced=traced, partial=partial, txs=rows)
    return out


def summary(p, decimals=None):
    """사건 문장 뒤에 붙일 짧은 설명."""
    fmt = (lambda v: f"{v / 10 ** decimals:,.0f}") if decimals is not None else (lambda v: f"{v:,}")
    if p["status"] == "조회 수단 없음":
        return "출처 조회 수단 없음(미대조)"
    if p["status"] == "확인":
        chains = sorted({r["src"] for r in p["txs"]})
        dvn = sorted({r["dvn"] for r in p["txs"] if r.get("dvn")})
        return (f"출처 확인({p['method']}): {'·'.join(chains)}에서 온 메시지 {len(p['txs'])}건, 발행 {fmt(p['minted'])}"
                + (f", 필수 검증자 {dvn[0]}곳" if len(dvn) == 1 else ""))
    miss = sum(1 for r in p["txs"] if not r.get("found"))
    if not p["txs"]:
        return f"출처 확인 대기({p['method']}): 구간 안 발행 거래를 아직 못 찾음"
    return f"출처 확인 대기({p['method']}): 발행 거래 {len(p['txs'])}건 중 {miss}건 출처 미확인" + (", 일부 거래 못 읽음" if p["partial"] else "")
