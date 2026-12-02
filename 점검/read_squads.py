"""권한을 쥔 프로그램 주소(PDA)가 Squads v4 멀티시그 금고인지 찾고, 그 멀티시그의 서명 기준을 읽는다.

근거(공식 소스, github.com/Squads-Protocol/v4):
- 금고 PDA 씨앗: [b"multisig", 멀티시그 주소, b"vault", 금고 번호(1바이트)]  (sdk pda.ts getVaultPda)
- 멀티시그 PDA 씨앗: [b"multisig", b"multisig", create_key]  (sdk pda.ts getMultisigPda)
- 멀티시그 계정: create_key, config_authority, threshold(u16), time_lock(u32), transaction_index(u64),
  stale_transaction_index(u64), rent_collector(Option<Pubkey>), bump(u8), members(Vec<{key, permissions.mask}>)
  권한 비트 Initiate=1, Vote=2, Execute=4. config_authority가 기본값(0)이면 '자율' — 구성 변경도 투표로만.
찾는 법: 금고 주소가 들어간 최근 거래에서 Squads 명령의 계정들을 후보로 모은 뒤,
         후보로 금고 주소를 다시 계산해 일치하는 것만 인정한다(추측 금지). 멀티시그 주소도 create_key로 다시 계산해 대조.
대상: authorities.json의 PDA 권한 주소 전부 + 내장 멀티시그 서명자 중 PDA.
"""
import base64
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

import read_authorities as ra
from verify_mapping import find_pda

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
SQDS = "SQDS4ep65T869zMMBKyuUq6aD6EgTu8psMjkvj52pCf"
DISC = hashlib.sha256(b"account:Multisig").digest()[:8]  # Anchor 계정 식별자
ZERO = ra.b58encode(b"\x00" * 32)


def decode_multisig(raw):
    if raw[:8] != DISC:
        raise ValueError("Multisig 식별자 불일치")
    o = 8
    create_key = ra.b58encode(raw[o:o + 32]); o += 32
    config_authority = ra.b58encode(raw[o:o + 32]); o += 32
    threshold = int.from_bytes(raw[o:o + 2], "little"); o += 2
    time_lock = int.from_bytes(raw[o:o + 4], "little"); o += 4
    o += 16  # transaction_index, stale_transaction_index
    if raw[o] == 1:
        o += 33
    elif raw[o] == 0:
        o += 1
    else:
        raise ValueError(f"rent_collector 태그 이상: {raw[o]}")
    o += 1  # bump
    n = int.from_bytes(raw[o:o + 4], "little"); o += 4
    if n > 100:
        raise ValueError(f"구성원 수 이상: {n}")
    members = []
    for _ in range(n):
        key = ra.b58encode(raw[o:o + 32]); mask = raw[o + 32]; o += 33
        members.append({"key": key, "mask": mask, "vote": bool(mask & 2), "on_curve": ra.on_curve(key)})
    return {"create_key": create_key, "config_authority": None if config_authority == ZERO else config_authority,
            "threshold": threshold, "time_lock_sec": time_lock, "members": members,
            "voters": sum(m["vote"] for m in members)}


def squads_candidates(addr, limit=25):
    sigs = ra.rpc("getSignaturesForAddress", [addr, {"limit": limit}])
    cands = Counter()
    for s in sigs:
        tx = ra.rpc("getTransaction", [s["signature"], {"encoding": "jsonParsed",
                                                     "maxSupportedTransactionVersion": 1}])
        if not tx:
            continue
        for ins in tx["transaction"]["message"]["instructions"]:
            if ins.get("programId") == SQDS:
                for a in ins.get("accounts", []):
                    cands[a] += 1
    return len(sigs), cands


def resolve(vault):
    n_sigs, cands = squads_candidates(vault)
    if not cands:
        return {"status": "squads_거래_없음", "n_sigs": n_sigs}
    accts = ra.get_accounts(list(cands), "base64")
    for c, acct in accts.items():
        if not acct or acct["owner"] != SQDS:
            continue
        raw = base64.b64decode(acct["data"][0])
        if raw[:8] != DISC:
            continue
        for idx in range(16):
            v = find_pda([b"multisig", ra.b58decode(c), b"vault", bytes([idx])], SQDS)
            if v == vault:
                ms = decode_multisig(raw)
                ms_check = find_pda([b"multisig", b"multisig", ra.b58decode(ms["create_key"])], SQDS)
                return {"status": "squads_확인", "multisig": c, "vault_index": idx, "n_sigs": n_sigs,
                        "multisig_addr_recomputed_ok": ms_check == c, **ms}
    return {"status": "squads_거래_있으나_금고_불일치", "n_sigs": n_sigs, "candidates": len(cands)}


def main():
    auth = json.loads((DATA / "authorities.json").read_text(encoding="utf-8"))
    mints = json.loads((DATA / "mints.json").read_text(encoding="utf-8"))
    # 범위: 상장 토큰 99개 전부의 PDA 권한 주소 + 내장 멀티시그의 PDA 서명자
    # (11/20 검토 지적: 처음엔 본래 솔라나 토큰만 봐서 REZ·CAKE·VIRTUAL 동결 권한의 Squads 금고를 놓침)
    all_addrs = {m[k] for m in mints for k in m
                 if (k in ("mintAuthority", "freezeAuthority") or k.startswith("ext.")) and isinstance(m[k], str)
                 and m[k] in auth}
    targets = {a for a in all_addrs if auth[a]["kind"] == "pda"}
    for a in all_addrs:
        if auth[a]["kind"] == "spl_multisig":
            targets |= {s["address"] for s in auth[a]["multisig_signers"] if not s["on_curve"]}
    targets = sorted(targets)
    print(f"대상 PDA {len(targets)}개")
    out = {}
    for t in targets:
        out[t] = resolve(t)
        r = out[t]
        if r["status"] == "squads_확인":
            print(f"  {t[:8]}… Squads {r['threshold']}/{r['voters']} (구성원 {len(r['members'])}) "
                  f"타임락 {r['time_lock_sec']}s 관리자 {'있음' if r['config_authority'] else '없음(자율)'} "
                  f"금고#{r['vault_index']} 재계산 {r['multisig_addr_recomputed_ok']}")
        else:
            print(f"  {t[:8]}… {r['status']} (최근 거래 {r['n_sigs']})")
    (DATA / "squads.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    from datetime import date  # 읽은 날을 따로 적는다(대시보드가 파일 수정 시각 대신 쓴다, 2026-12-01)
    (DATA / "squads_meta.json").write_text(json.dumps({"read_at": date.today().isoformat()}, ensure_ascii=False), encoding="utf-8")
    print("판정:", dict(Counter(r["status"] for r in out.values())), "| RPC:", dict(ra._calls))


if __name__ == "__main__":
    sys.exit(main())
