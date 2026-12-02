"""상장 솔라나 토큰의 민트 계정을 읽어 권한과 확장 기능을 정리한다.

두 가지 방법으로 읽고 대조한다.
  (1) RPC jsonParsed (노드가 해석해 준 값)
  (2) base64 원본 바이트를 직접 해독 (SPL Token 민트 82바이트 + Token-2022 TLV 확장)
권한 주소는 곡선 위 여부(on-curve)로 '서명 키 주소'와 '프로그램 주소(PDA)'를 가르고,
계정 주인 프로그램·데이터 크기·최근 거래에 나온 프로그램을 덧붙인다.

원칙: 못 읽으면 멈춘다. 읽은 건수는 단계마다 출력한다.
"""
import base64
import csv
import json
import os
import re
import sys
import threading
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

import requests

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
RPC = "https://api.mainnet-beta.solana.com"
UA = {"User-Agent": "hackathon-feasibility-check/0.1", "Content-Type": "application/json"}


# 오류 문구에 RPC 주소의 비밀값이 섞이지 않게 한다(2026-12-01 보안 점검).
# requests 연결 오류는 "url: /?api-key=..."처럼 요청 주소를 그대로 문구에 넣고, 그 문구가 git이 추적하는 로그에 남는다.
_SECRET_Q = re.compile(r"((?:[?&]|%3F|%26)(?:api[-_]?key|apikey|key|token|access[-_]?token|auth)=)[^&\s'\"),]+", re.I)


def mask_secrets(text):
    """문구 속 RPC·WebSocket 주소의 비밀값(쿼리의 키, 경로에 든 토큰, 주소 속 비밀번호)을 ***로 가린다."""
    s = str(text)
    for url in {RPC, os.environ.get("SOLANA_RPC_URL", ""), os.environ.get("SOLANA_WS_URL", "")}:
        u = urlsplit(url.strip())
        if not u.netloc:
            continue
        for part in (u.query, u.path.strip("/"), u.password or ""):
            if len(part) >= 8:
                s = s.replace(part, "***")
    return _SECRET_Q.sub(lambda m: m.group(1) + "***", s)


SYSTEM = "11111111111111111111111111111111"
TOKEN = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN22 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
# 거래 내역에서 자주 나오는 프로그램 (이름은 탐색기로 다시 확인할 것)
KNOWN_PROGRAMS = {
    SYSTEM: "System", TOKEN: "SPL Token", TOKEN22: "Token-2022",
    "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL": "Associated Token",
    "ComputeBudget111111111111111111111111111111": "Compute Budget",
    "SQDS4ep65T869zMMBKyuUq6aD6EgTu8psMjkvj52pCf": "Squads v4",  # github.com/Squads-Protocol/v4 README에서 확인
    "SMPLecH534NA9acpos4G6x7uf3LWbCAwZQE9e8ZekMu": "Squads v3 (확인 필요)",
    "GovER5Lthms3bLBqWub97yVrMmEogzX7xNjdXpPPCVZw": "SPL Governance (확인 필요)",
    "metaqbxxUerdq28cj1RbAWkYQm3ybzjb6a8bt518x1s": "Metaplex Token Metadata (확인 필요)",
    "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr": "Memo (확인 필요)",
}
# 개인 키가 알려져 있지 않아 아무도 서명할 수 없는 주소 (권한을 여기로 넘기면 사실상 해제)
BURN_ADDRESSES = {SYSTEM, "1nc1nerator11111111111111111111111111111111"}
# Token-2022 확장 번호 (spl-token-2022 ExtensionType 순서; jsonParsed 이름과 대조해 검증)
EXT_NAMES = {
    1: "transferFeeConfig", 2: "transferFeeAmount", 3: "mintCloseAuthority", 4: "confidentialTransferMint",
    5: "confidentialTransferAccount", 6: "defaultAccountState", 7: "immutableOwner", 8: "memoTransfer",
    9: "nonTransferable", 10: "interestBearingConfig", 11: "cpiGuard", 12: "permanentDelegate",
    13: "nonTransferableAccount", 14: "transferHook", 15: "transferHookAccount",
    16: "confidentialTransferFeeConfig", 17: "confidentialTransferFeeAmount", 18: "metadataPointer",
    19: "tokenMetadata", 20: "groupPointer", 21: "tokenGroup", 22: "groupMemberPointer", 23: "tokenGroupMember",
}

# ---------- base58 / ed25519 곡선 판정 ----------
B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def b58decode(s):
    n = 0
    for ch in s:
        n = n * 58 + B58.index(ch)
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    pad = len(s) - len(s.lstrip("1"))
    return b"\x00" * pad + raw


def b58encode(b):
    n = int.from_bytes(b, "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = B58[r] + out
    pad = len(b) - len(b.lstrip(b"\x00"))
    return "1" * pad + out


P = 2 ** 255 - 19
D = (-121665 * pow(121666, P - 2, P)) % P


def on_curve(addr):
    """ed25519 점 복원이 되면 True(개인 키가 있을 수 있는 주소), 안 되면 PDA."""
    b = b58decode(addr)
    if len(b) != 32:
        raise ValueError(f"32바이트 아님: {addr}")
    y = int.from_bytes(b, "little") & ((1 << 255) - 1)
    yy = y * y % P
    x2 = (yy - 1) * pow(D * yy + 1, P - 2, P) % P
    if x2 == 0:
        return True
    x = pow(x2, (P + 3) // 8, P)
    if (x * x - x2) % P:
        x = x * pow(2, (P - 1) // 4, P) % P
    return (x * x - x2) % P == 0


# ---------- RPC ----------
_calls = Counter()


def stablecoin_mints(data_dir=DATA):
    """CoinGecko 상세 자료(data/coin_detail/<coin_id>.json)의 분류에 'Stablecoins'가 있는 토큰의 민트 주소.
    상세 자료가 없는 토큰은 스테이블코인으로 보지 않는다(2026-11-20 기준 99개 중 73개만 상세 자료 있음)."""
    data_dir = Path(data_dir)
    if not (data_dir / "coin_detail").exists():  # 공개본: 원자료 대신 내보낼 때 만든 목록을 쓴다(없으면 멈춤, 2026-12-01)
        derived = data_dir / "stablecoin_mints.json"
        if not derived.exists():
            raise FileNotFoundError("스테이블코인 분류 자료 없음(data/coin_detail 또는 data/stablecoin_mints.json)")
        return set(json.loads(derived.read_text(encoding="utf-8"))["mints"])
    mints = json.loads((data_dir / "mints.json").read_text(encoding="utf-8"))
    out = set()
    for m in mints:
        f = data_dir / "coin_detail" / f"{m.get('coin_id')}.json"
        if not m.get("error") and f.exists():
            if "Stablecoins" in (json.loads(f.read_text(encoding="utf-8")).get("categories") or []):
                out.add(m["mint"])
    return out


_local = threading.local()


def _session():
    """스레드마다 연결 하나를 다시 쓴다(2026-12-01). 호출마다 새 연결을 열면 그때마다 인증서 묶음을 다시 읽는데,
    그 읽기가 멈추면 프로세스 전체가 멈춘 기록이 있다(메인넷 측정 12:12~12:19)."""
    s = getattr(_local, "s", None)
    if s is None:
        s = _local.s = requests.Session()
    return s


def rpc(method, params, tries=5):
    for i in range(tries):
        try:
            r = _session().post(RPC, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                                headers=UA, timeout=60)
        except requests.RequestException as ex:  # 오류 문구에 주소(키 포함)가 들어 있어 가린다
            raise RuntimeError(f"{method} 연결 오류({type(ex).__name__}): {mask_secrets(ex)}") from None
        _calls[method] += 1
        if r.status_code == 200:
            j = r.json()
            if "error" in j:
                raise RuntimeError(mask_secrets(f"{method} 오류: {j['error']}"))
            time.sleep(0.25)
            return j["result"]
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(10 * (i + 1))
            continue
        raise RuntimeError(mask_secrets(f"{method} {r.status_code} {r.text[:200]}"))
    raise RuntimeError(f"{method} 재시도 실패")


COMMITMENT = "finalized"  # 감시를 실시간 구독과 함께 돌릴 때는 monitor.py가 "confirmed"로 바꾼다(2026-11-30)


def get_accounts(addrs, encoding):
    out = {}
    for i in range(0, len(addrs), 100):
        chunk = addrs[i:i + 100]
        res = rpc("getMultipleAccounts", [chunk, {"encoding": encoding, "commitment": COMMITMENT}])
        vals = res["value"]
        if len(vals) != len(chunk):
            raise RuntimeError("응답 개수 불일치")
        out.update(zip(chunk, vals))
    return out


# ---------- 원본 해독 ----------
def coption_pubkey(buf, off):
    tag = int.from_bytes(buf[off:off + 4], "little")
    return (b58encode(buf[off + 4:off + 36]) if tag == 1 else None), off + 36


def decode_mint_raw(data):
    if len(data) < 82:
        raise ValueError("민트 길이 부족")
    mint_auth, o = coption_pubkey(data, 0)
    supply = int.from_bytes(data[o:o + 8], "little"); o += 8
    decimals = data[o]; o += 1
    initialized = data[o]; o += 1
    freeze_auth, o = coption_pubkey(data, o)
    exts = {}
    if len(data) > 165:
        if data[165] != 1:
            raise ValueError(f"계정 종류 바이트가 Mint(1)가 아님: {data[165]}")
        o = 166
        while o + 4 <= len(data):
            t = int.from_bytes(data[o:o + 2], "little")
            ln = int.from_bytes(data[o + 2:o + 4], "little")
            if t == 0:
                break
            exts[t] = data[o + 4:o + 4 + ln]
            o += 4 + ln
    return {"mintAuthority": mint_auth, "supply": str(supply), "decimals": decimals,
            "isInitialized": bool(initialized), "freezeAuthority": freeze_auth, "ext_raw": exts}


def optional_pubkey(b):
    return None if (not b or b == b"\x00" * 32) else b58encode(b[:32])


def ext_authorities_raw(exts):
    """권한이 들어 있는 확장만 주소를 뽑는다."""
    out = {}
    if 12 in exts:
        out["permanentDelegate"] = optional_pubkey(exts[12][:32])
    if 14 in exts:
        out["transferHook.authority"] = optional_pubkey(exts[14][:32])
        out["transferHook.programId"] = optional_pubkey(exts[14][32:64])
    if 3 in exts:
        out["mintCloseAuthority"] = optional_pubkey(exts[3][:32])
    if 1 in exts:
        out["transferFeeConfig.authority"] = optional_pubkey(exts[1][:32])
        out["transferFeeConfig.withdrawAuthority"] = optional_pubkey(exts[1][32:64])
    if 6 in exts:
        out["defaultAccountState"] = {0: "uninitialized", 1: "initialized", 2: "frozen"}.get(exts[6][0], exts[6][0])
    return out


def ext_authorities_parsed(ext_list):
    out = {}
    for e in ext_list or []:
        name, st = e.get("extension"), e.get("state") or {}
        if name == "permanentDelegate":
            out["permanentDelegate"] = st.get("delegate")
        elif name == "transferHook":
            out["transferHook.authority"] = st.get("authority")
            out["transferHook.programId"] = st.get("programId")
        elif name == "mintCloseAuthority":
            out["mintCloseAuthority"] = st.get("closeAuthority")
        elif name == "transferFeeConfig":
            out["transferFeeConfig.authority"] = st.get("transferFeeConfigAuthority")
            out["transferFeeConfig.withdrawAuthority"] = st.get("withdrawWithheldAuthority")
        elif name == "defaultAccountState":
            out["defaultAccountState"] = st.get("accountState")
    return out


# ---------- 권한 주소 판별 ----------
def classify(addr, acct):
    curve = on_curve(addr)
    owner = acct["owner"] if acct else None
    dlen = len(base64.b64decode(acct["data"][0])) if acct else 0
    info = {"address": addr, "on_curve": curve, "exists": acct is not None, "owner": owner,
            "owner_name": KNOWN_PROGRAMS.get(owner, ""), "data_len": dlen,
            "executable": bool(acct and acct.get("executable")), "lamports": acct["lamports"] if acct else 0}
    if addr in BURN_ADDRESSES:  # 아무도 서명할 수 없는 주소로 넘긴 경우 = 사실상 해제
        info["kind"] = "burned"
    elif acct and owner in (TOKEN, TOKEN22) and dlen == 355:  # 토큰 프로그램 내장 멀티시그(m, n, 서명자 11칸)
        raw = base64.b64decode(acct["data"][0])
        m, n = raw[0], raw[1]
        signers = [b58encode(raw[3 + 32 * i:35 + 32 * i]) for i in range(n)]
        info["kind"] = "spl_multisig"
        info["multisig_m_of_n"] = f"{m}/{n}"
        info["multisig_signers"] = [{"address": s, "on_curve": on_curve(s)} for s in signers]
    elif acct and acct.get("executable"):
        info["kind"] = "program"
    elif curve:
        info["kind"] = "key"  # 서명 키 하나로 움직이는 주소(키 보관 방식은 체인에서 안 보임)
    else:
        info["kind"] = "pda"  # 프로그램이 서명하는 주소(멀티시그·DAO·스테이킹 등)
    return info


def recent_programs(addr, limit=5):
    sigs = rpc("getSignaturesForAddress", [addr, {"limit": limit}])
    progs = Counter()
    last_time = None
    for s in sigs:
        last_time = last_time or s.get("blockTime")
        tx = rpc("getTransaction", [s["signature"], {"encoding": "jsonParsed",
                                                     "maxSupportedTransactionVersion": 1}])
        if not tx:
            continue
        for ins in tx["transaction"]["message"]["instructions"]:
            progs[ins["programId"]] += 1
    return {"n_sigs": len(sigs), "last_block_time": last_time,
            "programs": [f"{KNOWN_PROGRAMS.get(p, p)}" for p, _ in progs.most_common() if p not in
                         (SYSTEM, "ComputeBudget111111111111111111111111111111")]}


def main():
    with open(DATA / "listed_solana.csv", encoding="utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f) if r["mint"]]
    mints = sorted({r["mint"] for r in rows})
    print(f"대상 민트 {len(mints)}개 (상장 종목 {len(rows)}행)")

    parsed = get_accounts(mints, "jsonParsed")
    raw = get_accounts(mints, "base64")
    missing = [m for m in mints if parsed[m] is None or raw[m] is None]
    if missing:
        raise RuntimeError(f"민트 계정을 못 읽음 {len(missing)}개: {missing[:5]}")

    results, mismatches, auth_addrs = [], [], set()
    for r in rows:
        m = r["mint"]
        pa, ra = parsed[m], raw[m]
        prog = pa["owner"]
        if prog not in (TOKEN, TOKEN22):
            results.append({**r, "program": prog, "error": "토큰 프로그램 소유 아님"})
            continue
        pinfo = pa["data"]["parsed"]["info"]
        if pa["data"]["parsed"]["type"] != "mint":
            results.append({**r, "program": prog, "error": f"민트 아님: {pa['data']['parsed']['type']}"})
            continue
        dec = decode_mint_raw(base64.b64decode(ra["data"][0]))
        p_ext = ext_authorities_parsed(pinfo.get("extensions"))
        r_ext = ext_authorities_raw(dec["ext_raw"])
        p_names = sorted(e["extension"] for e in pinfo.get("extensions") or [])
        r_names = sorted(EXT_NAMES.get(t, f"#{t}") for t in dec["ext_raw"])
        for k in ("mintAuthority", "freezeAuthority", "supply", "decimals"):
            pv = pinfo.get(k)
            pv = str(pv) if k == "supply" else pv
            if pv != dec[k]:
                mismatches.append((r["symbol"], k, pv, dec[k]))
        if p_names != r_names:
            mismatches.append((r["symbol"], "extensions", p_names, r_names))
        for k in set(p_ext) | set(r_ext):
            if p_ext.get(k) != r_ext.get(k):
                mismatches.append((r["symbol"], k, p_ext.get(k), r_ext.get(k)))
        rec = {**r, "program": "Token-2022" if prog == TOKEN22 else "SPL Token",
               "mintAuthority": dec["mintAuthority"], "freezeAuthority": dec["freezeAuthority"],
               "supply": dec["supply"], "decimals": dec["decimals"], "extensions": "|".join(p_names),
               **{f"ext.{k}": v for k, v in p_ext.items()}}
        for k in ("mintAuthority", "freezeAuthority", "ext.permanentDelegate", "ext.transferHook.authority",
                  "ext.transferFeeConfig.authority", "ext.mintCloseAuthority"):
            if rec.get(k):
                auth_addrs.add(rec[k])
        results.append(rec)

    print(f"민트 해독 {len(results)}행, jsonParsed↔원본 불일치 {len(mismatches)}건")
    for mm in mismatches:
        print("  불일치:", mm)

    auth_addrs = sorted(auth_addrs)
    accts = get_accounts(auth_addrs, "base64")
    auth = {a: classify(a, accts[a]) for a in auth_addrs}
    print(f"권한 주소 {len(auth)}개 판별: {Counter(v['kind'] for v in auth.values())}")
    old_path = DATA / "authorities.json"
    old = json.loads(old_path.read_text(encoding="utf-8")) if old_path.exists() else {}
    reused = 0
    for a, v in auth.items():
        if v["kind"] in ("pda", "key", "spl_multisig"):
            if a in old and "n_sigs" in old[a]:  # 최근 거래는 이전 실행 결과를 다시 쓴다(이름표만 새로 붙임)
                prev = old[a]
                v.update({"n_sigs": prev["n_sigs"], "last_block_time": prev["last_block_time"],
                          "programs": ["Squads v4" if p.startswith("Squads v4") else p for p in prev["programs"]]})
                reused += 1
            else:
                v.update(recent_programs(a))
    print(f"최근 거래 정보 재사용 {reused}개")
    print(f"RPC 호출 수: {dict(_calls)}")

    (DATA / "authorities.json").write_text(json.dumps(auth, ensure_ascii=False, indent=1), encoding="utf-8")
    (DATA / "mints.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    (DATA / "mismatches.json").write_text(json.dumps(mismatches, ensure_ascii=False, indent=1), encoding="utf-8")
    print("저장: data/mints.json, data/authorities.json, data/mismatches.json")


if __name__ == "__main__":
    sys.exit(main())
