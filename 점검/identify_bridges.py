"""상장 토큰의 추가 발행 권한이 브릿지 프로그램 주소(PDA)인지 체인에서 확인한다(2026-11-30).

왜: 감시 기록(2026-11-20~30)의 치명·높음 27건 중 25건이 공급량 증가였고, 대부분 다른 체인에서 넘어온 토큰이다.
브릿지가 발행 권한을 쥔 토큰은 상대 체인에서 넘어올 때마다 공급량이 는다. 이것을 가려 등급을 한 단계 낮춘다(monitor.py).

판정 규칙(체인 값과 공개 원문이 둘 다 맞아야 넣는다. 단정 못 하면 넣지 않는다):
  wormhole_wtt  권한 = PDA(["mint_signer"], wormDTUJ…)
                프로그램 id: Wormhole 문서 Contract Addresses(Wrapped Token Transfers, Solana 메인넷)
                시드: wormhole-foundation/wormhole solana/modules/token_bridge/program/src/accounts.rs (MintSigner)
  wormhole_ntt  권한 = PDA(["token_authority"], P), 그리고 PDA(["config"], P) 계정이 P 소유이고
                Anchor 구분자가 Config이며 그 mint 필드가 이 토큰
                원문: wormhole-foundation/native-token-transfers solana/.../src/lib.rs(TOKEN_AUTHORITY_SEED)·config.rs(Config)
  ccip          권한 = PDA(["ccip_tokenpool_signer", mint], P)
                원문: smartcontractkit/chainlink-ccip chains/solana/contracts/programs/base-token-pool/src/common.rs
  layerzero_oft 권한 계정 = OFTStore(Anchor 구분자, 223바이트), 종류 Native(발행형), token_mint = 이 토큰,
                endpoint_program = LayerZero Endpoint V2(76y77…)
                원문: LayerZero-Labs/devtools examples/oft-solana/programs/oft/src/state/oft.rs(OFTStore, OFTType),
                엔드포인트 주소는 metadata.layerzero-api.com/v1/metadata/deployments의 solana-mainnet endpointV2
                또는 OftConfig 구조(oft_admin_20261121.json 해독, mint 일치)이면서 직접 발행 주소(minter)가 없을 때
                (minter가 있으면 브릿지 물량인지 직접 발행인지 가릴 수 없어 넣지 않는다)
  P는 identify_pdas.py가 추적한 그 PDA의 프로그램(pda_programs.json). 시드가 맞아야 하므로 추적이 틀려도 잘못 넣지 않는다.
  deBridge는 프로그램 주소가 공식 SDK(debridge-solana-sdk)에 있으나 발행 권한 주소 규칙을 공개 원문으로 확인하지 못해 넣지 않았다(2026-11-30).

못 읽으면 멈춘다: RPC 오류·응답 개수 불일치는 예외로 끝낸다. 결과에 단계별 건수를 남기고 합이 맞는지 확인한다.

사용: python identify_bridges.py   → data/bridge_mints.json
"""
import base64
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime

from solders.pubkey import Pubkey

import read_authorities as ra
from monitor import DATA, KST

WORMHOLE_WTT = "wormDTUJ6AWPNvk59vGQbDvGJmqbDTdgWgAqcLBCgUb"
LZ_ENDPOINT = "76y77prsiCMvXMjuoZ5VRrhG5qYBrUMYTE5WgHqgjEn6"
CONFIG_DISC = hashlib.sha256(b"account:Config").digest()[:8]
OFTSTORE_DISC = hashlib.sha256(b"account:OFTStore").digest()[:8]
LABEL = {"wormhole_wtt": "Wormhole 토큰 브릿지", "wormhole_ntt": "Wormhole NTT", "ccip": "Chainlink CCIP",
         "layerzero_oft": "LayerZero OFT"}
SOURCES = {
    "wormhole_wtt": "https://wormhole.com/docs/reference/contract-addresses/ · wormhole/solana/modules/token_bridge/program/src/accounts.rs",
    "wormhole_ntt": "native-token-transfers/solana/programs/example-native-token-transfers/src/lib.rs·config.rs",
    "ccip": "chainlink-ccip/chains/solana/contracts/programs/base-token-pool/src/common.rs",
    "layerzero_oft": "LayerZero-Labs/devtools examples/oft-solana/programs/oft/src/state/oft.rs · "
                     "metadata.layerzero-api.com/v1/metadata/deployments(solana-mainnet endpointV2) · data/oft_admin_20261121.json(OftConfig)",
}


def oft_store(acct, mint):
    """권한 계정이 이 토큰의 발행형 OFTStore이면 그 프로그램 id. 아니면 None.
    배치(oft.rs): 구분자 8, oft_type 1, ld2sd_rate 8, token_mint 32, token_escrow 32, endpoint_program 32, ..."""
    if not acct:
        return None
    raw = base64.b64decode(acct["data"][0])
    if len(raw) != 223 or raw[:8] != OFTSTORE_DISC or raw[8] != 0:  # 0 = Native(발행형)
        return None
    if ra.b58encode(raw[17:49]) != mint or ra.b58encode(raw[81:113]) != LZ_ENDPOINT:
        return None
    return acct["owner"]


def pda(seeds, program):
    return str(Pubkey.find_program_address(seeds, Pubkey.from_string(program))[0])


def ntt_config_mint(acct, program):
    """NTT Config 계정에서 mint를 꺼낸다. 모양이 다르면 None."""
    if not acct or acct["owner"] != program:
        return None
    raw = base64.b64decode(acct["data"][0])
    if raw[:8] != CONFIG_DISC or len(raw) < 74:
        return None
    off = 8 + 1 + 32  # discriminator, bump, owner
    off += 1 + (32 if raw[off] == 1 else 0)  # pending_owner: Option<Pubkey>
    return ra.b58encode(raw[off:off + 32])


def main():
    mints = [m for m in json.loads((DATA / "mints.json").read_text(encoding="utf-8")) if not m.get("error")]
    pp = json.loads((DATA / "pda_programs.json").read_text(encoding="utf-8"))
    oft = json.loads((DATA / "oft_admin_20261121.json").read_text(encoding="utf-8"))

    # 지금 발행 권한은 체인에서 다시 읽는다(mints.json은 2026-11-20 기준이라 그사이 바뀐 것이 있다)
    live = ra.get_accounts([m["mint"] for m in mints], "jsonParsed")
    unread = [m["symbol"] for m in mints if live.get(m["mint"]) is None]
    if unread:
        sys.exit(f"민트를 못 읽음 {len(unread)}개: {unread[:5]} → 멈춤")
    cur = {m["mint"]: live[m["mint"]]["data"]["parsed"]["info"].get("mintAuthority") for m in mints}
    pda_auths = sorted({a for a in cur.values() if a and not ra.on_curve(a)})
    auth_acct = ra.get_accounts(pda_auths, "base64")  # 없는 계정은 None(PDA는 계정이 없는 경우가 많다)

    out, skip, tried = {}, [], Counter()
    ntt_try = []  # (mint, sym, auth, program, config주소)
    for m in mints:
        mint, sym, auth = m["mint"], m["symbol"], cur[m["mint"]]
        if not auth:
            tried["발행 권한 없음"] += 1
            continue
        if ra.on_curve(auth):
            tried["발행 권한이 키·멀티시그 등(PDA 아님)"] += 1
            continue
        tried["발행 권한이 PDA"] += 1
        prog = (pp["pdas"].get(auth) or {}).get("program")
        o = oft.get(auth)
        oft_prog = oft_store(auth_acct.get(auth), mint)
        if auth == pda([b"mint_signer"], WORMHOLE_WTT):
            out[mint] = {"symbol": sym, "kind": "wormhole_wtt", "authority": auth, "program": WORMHOLE_WTT,
                         "evidence": "발행 권한 = PDA('mint_signer', Wormhole 토큰 브릿지)"}
        elif oft_prog:
            out[mint] = {"symbol": sym, "kind": "layerzero_oft", "authority": auth, "program": oft_prog,
                         "evidence": "발행 권한 계정 = 발행형(Native) OFTStore, token_mint = 이 토큰, 엔드포인트 = LayerZero Endpoint V2"}
        elif o and o.get("layout") == "OftConfig" and o.get("mint_match") and o.get("owner_ok") and o.get("token_mint") == mint:
            if o.get("minter"):
                skip.append({"symbol": sym, "mint": mint, "why": "LayerZero OFT지만 직접 발행 주소(minter)가 있어 브릿지 물량인지 가릴 수 없음"})
            else:
                out[mint] = {"symbol": sym, "kind": "layerzero_oft", "authority": auth, "program": prog,
                             "evidence": f"발행 권한 = OFT 계정({o.get('layout')}, mint 일치, 직접 발행 주소 없음)"}
        elif prog and auth == pda([b"ccip_tokenpool_signer", bytes(Pubkey.from_string(mint))], prog):
            out[mint] = {"symbol": sym, "kind": "ccip", "authority": auth, "program": prog,
                         "evidence": "발행 권한 = PDA('ccip_tokenpool_signer', mint, 프로그램)"}
        elif prog and auth == pda([b"token_authority"], prog):
            ntt_try.append((mint, sym, auth, prog, pda([b"config"], prog)))
        else:
            skip.append({"symbol": sym, "mint": mint, "program": prog,
                         "why": "알려진 브릿지 구조와 맞지 않음" if prog else "발행 권한 PDA의 프로그램을 찾지 못함"})

    if ntt_try:
        cfg = ra.get_accounts(sorted({c for *_, c in ntt_try}), "base64")
        for mint, sym, auth, prog, c in ntt_try:
            got = ntt_config_mint(cfg.get(c), prog)
            if got == mint:
                out[mint] = {"symbol": sym, "kind": "wormhole_ntt", "authority": auth, "program": prog,
                             "evidence": "발행 권한 = PDA('token_authority', 프로그램), Config 계정의 mint = 이 토큰"}
            else:
                skip.append({"symbol": sym, "mint": mint, "program": prog,
                             "why": "token_authority 시드는 맞지만 Config 계정이 없거나 mint가 다름"})

    n_pda = tried["발행 권한이 PDA"]
    if len(out) + len(skip) != n_pda:
        sys.exit(f"건수 불일치: 판정 {len(out)} + 제외 {len(skip)} != PDA {n_pda} → 멈춤")
    for v in out.values():
        v["label"] = LABEL[v["kind"]]
    res = {"_note": "추가 발행 권한이 브릿지 프로그램 주소인 상장 토큰. 판정 규칙과 원문은 identify_bridges.py 머리말. "
                    "브릿지 구조라는 것이지 매번 정상 브릿지 물량이라는 뜻은 아니다(브릿지 취약점으로 담보 없이 발행된 사례가 있다).",
           "checked_at": datetime.now(KST).isoformat(timespec="seconds"),
           "sources": SOURCES,
           "counts": {"민트": len(mints), **tried, "브릿지 판정": len(out), "판정 제외": len(skip),
                      **{f"판정:{LABEL[k]}": n for k, n in Counter(v["kind"] for v in out.values()).items()}},
           "mints": dict(sorted(out.items(), key=lambda x: x[1]["symbol"])),
           "not_bridge_or_unknown": sorted(skip, key=lambda x: x["symbol"])}
    (DATA / "bridge_mints.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res["counts"], ensure_ascii=False, indent=1))
    for v in res["mints"].values():
        print(f"  {v['symbol']:8} {v['label']}")
    print("제외:")
    for s in res["not_bridge_or_unknown"]:
        print(f"  {s['symbol']:8} {s['why']}")


if __name__ == "__main__":
    main()
