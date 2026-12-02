"""제출 전 검토(2026-11-30) 4단계: 원문(체인 계정)을 읽어 판정하는 코드가 대상을 빠짐없이 읽었는지 단위별 건수로 본다.
못 읽는 파일이 있으면 멈춘다. 결과: data/review_20261130_coverage.json."""
import base64
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import read_authorities as ra
from verify_mapping import find_pda

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"


def load(name):
    p = DATA / name
    if not p.exists():
        sys.exit(f"못 읽음: {p} → 멈춤")
    return json.loads(p.read_text(encoding="utf-8"))


cov = []
mints = [m for m in load("mints.json") if not m.get("error")]
auth = load("authorities.json")
bridge = load("bridge_mints.json")

# 1. 브릿지 판정: 발행 권한이 PDA인 민트 = 판정 + 제외
pda_mints = sum(1 for m in mints if m.get("mintAuthority") and not ra.on_curve(m["mintAuthority"]))
c = bridge["counts"]
cov.append({"target": "identify_bridges", "unit": "발행 권한이 PDA인 민트", "expected": c["발행 권한이 PDA"],
            "read": c["브릿지 판정"] + c["판정 제외"], "note": f"mints.json(11-20) 기준 PDA {pda_mints}개, 판정 때 체인 재조회 기준 {c['발행 권한이 PDA']}개"})

# 2. Squads 제안: 멀티시그마다 읽어야 할 번호 수와 읽은 수
scan = load("proposals_scan_20261130.json")
rows, zero = [], []
for ms, r in scan["result"].items():
    ix = scan["tx_index"][ms]
    want = max(0, ix["tx_index"] - max(ix["stale"] + 1, ix["tx_index"] - 9, 1) + 1)
    got = len(r["items"])
    rows.append({"multisig": ms[:8], "tx_index": ix["tx_index"], "stale": ix["stale"], "want": want, "read": got})
    if want and not got:
        zero.append(ms[:8])
cov.append({"target": "read_proposals(메인넷 검증)", "unit": "멀티시그", "expected": len(scan["result"]), "read": len(rows),
            "numbers_expected": sum(x["want"] for x in rows), "numbers_read": sum(x["read"] for x in rows),
            "zero_read": zero, "detail": rows,
            "note": "읽어야 할 번호 중 계정이 닫힌(정리된) 것은 읽은 수에서 빠진다"})

# 3. 브릿지 설정: 후보 계정 → 읽음 → 종류 판정
ps = load("program_settings_20261130.json")
tg = ps["targets"]
cand = {a for m in mints for k, a in m.items()
        if (k in ("mintAuthority", "freezeAuthority") or (k.startswith("ext.") and "uthority" in k)) and isinstance(a, str) and a in auth}
cand |= {s["address"] for a in list(cand) if auth[a]["kind"] == "spl_multisig" for s in auth[a]["multisig_signers"] if not s["on_curve"]}
cand = {a for a in cand if not ra.on_curve(a)}
ntt = [v for v in bridge["mints"].values() if v["kind"] == "wormhole_ntt"]
ccip = [v for v in bridge["mints"].values() if v["kind"] == "ccip"]
by_kind = Counter(v["kind"] for v in tg.values())
cov.append({"target": "read_program_settings.targets", "unit": "설정 계정",
            "candidates_pda": len(cand), "ntt_tokens": len(ntt), "ccip_tokens": len(ccip),
            "matched": len(tg), "by_kind": by_kind,
            "ntt_found": by_kind["ntt_config"], "ccip_found": by_kind["ccip_state"],
            "oft_tokens_in_oft_admin_file": len(load("oft_admin_20261121.json")),
            "note": "NTT 7개·CCIP 3개 브릿지 토큰은 모두 설정 계정을 찾아야 한다"})
# OFT: 11-21 해독 파일의 OFT 계정이 모두 대상에 들어갔는지
oft_prev = set(load("oft_admin_20261121.json"))
cov.append({"target": "read_program_settings.targets", "unit": "11-21에 해독한 OFT 계정", "expected": len(oft_prev),
            "read": len(oft_prev & set(tg)), "missing": sorted(x[:8] for x in oft_prev - set(tg))})

# 4. 상대 체인 주소: 프로그램별 찾은 수와 소속 확인 수
meta = ps["peer_meta"]
per = {}
for p, m in meta.items():
    d = per.setdefault(m["program"], {"found": 0, "owned": 0, "tokens": set()})
    d["found"] += 1
    if m["owner"]:
        d["owned"] += 1
for a, t in tg.items():
    if t["program"] in per:
        per[t["program"]]["tokens"] |= set(t["tokens"])
prog_rows = [{"program": k[:8], "tokens": "·".join(sorted(v["tokens"])), "found": v["found"], "owned": v["owned"]} for k, v in per.items()]
no_owned = [r for r in prog_rows if r["found"] and not r["owned"]]
cov.append({"target": "read_program_settings.scan_peers", "unit": "프로그램", "programs": len(prog_rows), "peers": len(meta),
            "owned": sum(r["owned"] for r in prog_rows), "found_but_none_owned": no_owned, "detail": prog_rows})

# 4-1. 소속을 하나도 못 맞춘 프로그램: eid를 작은끝(LE)으로 바꿔 보면 맞는지(씨앗 해석 확인)
lz = {int(k) for k in load("lz_eids_20261130.json")["eids"]}
probe = []
for r in no_owned:
    prog = next(k for k in per if k.startswith(r["program"]))
    stores = [a for a, t in tg.items() if t["program"] == prog and t["kind"] in ("oft_store", "oft_config")]
    peers = {p for p, m in meta.items() if m["program"] == prog}
    hit_le = sum(1 for s in stores for e in lz if find_pda([b"Peer", ra.b58decode(s), e.to_bytes(4, "little")], prog) in peers)
    accts = ra.get_accounts(sorted(peers)[:20], "base64")
    store_count = None
    probe.append({"program": r["program"], "stores_in_targets": len(stores), "peer_accounts": len(peers), "match_if_eid_little_endian": hit_le})
cov.append({"target": "read_program_settings.scan_peers", "unit": "소속 0개 프로그램 점검", "detail": probe})

# 5. 검토 자료: 민트 계정 치명·높음 사건마다 자료 파일
ev = [json.loads(x) for x in (DATA / "events.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
import build_dashboard as bd
mint_set = {m["mint"] for m in mints}
need = [x for x in ev if x["severity"] in ("치명", "높음") and (x.get("mint") or x.get("address")) in mint_set]
have = [x for x in need if (bd.REPORTS / bd.event_report_name(x)).exists()]
cov.append({"target": "report.event_reports(메인넷)", "unit": "민트 계정 치명·높음 사건", "expected": len(need), "read": len(have),
            "missing": [x["token"] + " " + x["at"][:16] for x in need if x not in have]})

out = {"checked_at": datetime.now().isoformat(timespec="seconds"), "coverage": cov}
(DATA / "review_20261130_coverage.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=lambda o: dict(o) if isinstance(o, Counter) else sorted(o) if isinstance(o, set) else str(o)), encoding="utf-8")
for x in cov:
    print({k: v for k, v in x.items() if k != "detail"})
