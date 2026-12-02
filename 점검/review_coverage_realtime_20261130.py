"""2026-11-30 저녁 감사: (1) 원자료 ↔ 체인 표본 재조회, (2) 점검 코드가 대상을 빠짐없이 읽었는지 단위별 건수.
못 읽으면 멈춘다. 결과: data/review_realtime_20261130_coverage.json"""
import base64
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import read_authorities as ra
import read_program_settings as rps

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
out = {"checked_at": datetime.now().isoformat(timespec="seconds"), "chain": {}, "coverage": []}


def load(n):
    p = DATA / n
    if not p.exists():
        sys.exit(f"못 읽음: {p} → 멈춤")
    return json.loads(p.read_text(encoding="utf-8"))


st = load("monitor_state.json")
ps = st["prog_settings"]
vm, vs = ps["verify_meta"], ps["verify"]

# (1) 검증 경로 계정 285개를 지금 체인에서 다시 읽어 감시 상태(마지막 비교)와 대조
ra.COMMITMENT = "finalized"
acc = ra.get_accounts(sorted(vm), "base64")
unread = [a for a in vm if acc.get(a) is None and vs.get(a) is not None]
diff = []
for a, m in vm.items():
    x = acc.get(a)
    now = None if not x or x["owner"] != m["program"] else rps.decode_verify(m["kind"], base64.b64decode(x["data"][0]))
    if now != vs.get(a):
        diff.append({"addr": a, "kind": m["kind"], "tokens": ps["targets"].get(m.get("owner") or "", {}).get("tokens"), "state": vs.get(a), "now": now})
out["chain"]["verify_reread"] = {"accounts": len(vm), "read_now": sum(1 for a in vm if acc.get(a)), "unread_now": len(unread),
                                  "differs_from_state": len(diff), "diff": diff[:10], "state_taken_at": st["taken_at"]}
# ULN302 MessageLib 주소 계산이 실제 기본 받기 라이브러리 값과 같은지(「모두 ULN302」 판정의 근거)
uln_lib = rps.find_pda([b"MessageLib"], rps.ULN302)
dflt = [vs[a]["lib"] for a, m in vm.items() if m["kind"] == "recv_lib_default" and vs.get(a)]
out["chain"]["uln302_lib_pda"] = {"computed": uln_lib, "default_lib_values": dict(Counter(dflt)), "all_match": all(x == uln_lib for x in dflt)}
# 위임자가 키 하나인 8개: 지금 체인 값으로 다시
paths = rps.verify_paths(ps["targets"], vm, {a: (rps.decode_verify(m["kind"], base64.b64decode(acc[a]["data"][0])) if acc.get(a) and acc[a]["owner"] == m["program"] else None)
                                             for a, m in vm.items()})
dk = sorted("·".join(ps["targets"][v["owner"]]["tokens"]) for k, v in paths.items() if k.endswith("|delegate") and v["delegate"] and ra.on_curve(v["delegate"]))
out["chain"]["delegate_key_now"] = dk

# (2) 범위 확인
cov = out["coverage"]
h = load("squads_history_20261130.json")
cov.append({"target": "squads_history.py", "unit": "실행된 제안", "expected": h["expected_executed"], "read": h["read"], "failed": len(h["failed"]),
            "per_multisig": {m[:6]: sum(v.values()) for m, v in h["per_multisig"].items()}})
cov.append({"target": "squads_history.py relevel", "unit": "제안(139건 창)", "expected": h["relevel"]["expected"], "read": h["relevel"]["read"],
            "missing": h["relevel"]["missing"]})
kinds = Counter(m["kind"] for m in vm.values())
lz_t = [a for a, t in ps["targets"].items() if t["kind"] in ("oft_store", "oft_config")]
lz_peers_owned = [p for p, m in ps["peer_meta"].items() if m.get("owner") in lz_t]
lz_peers_chain = [p for p in lz_peers_owned if ps["peer_meta"][p].get("num")]
cov.append({"target": "read_program_settings.scan_verify", "unit": "LayerZero 받기 경로(소속 확인된 상대 주소)", "owned_peers": len(lz_peers_owned),
            "with_chain": len(lz_peers_chain), "recv_config_paths": kinds["recv_config"],
            "no_chain_by_token": dict(Counter("·".join(ps["targets"][ps["peer_meta"][p]["owner"]]["tokens"]) for p in lz_peers_owned if not ps["peer_meta"][p].get("num"))),
            "oapp_registry": kinds["oapp_registry"], "lz_targets": len(lz_t)})
ntt_t = {a: t for a, t in ps["targets"].items() if t["kind"] == "ntt_config"}
mgr = Counter(ps["peer_meta"][p]["owner"] for p, m in ps["peer_meta"].items() if m.get("owner") in ntt_t)
tp = Counter(m["owner"] for a, m in vm.items() if m["kind"] == "ntt_tpeer" and vs.get(a))
cov.append({"target": "read_program_settings.scan_verify", "unit": "NTT 중계기 상대 주소(토큰별: 관리자 상대 수 / 중계기 상대 수)",
            "per_token": {"·".join(ntt_t[o]["tokens"]): [mgr.get(o, 0), tp.get(o, 0)] for o in ntt_t},
            "zero_tpeer": ["·".join(ntt_t[o]["tokens"]) for o in ntt_t if not tp.get(o)]})
op = load("oft_paths_20261130.json")["paths"]
cov.append({"target": "oft_paths.py", "unit": "OFT 설정", "expected": len(lz_t), "read": len(op),
            "shape_unknown": {f: sorted("·".join(v["tokens"]) for v in op.values() if (v[f + "_shape"] or {}).get("kind") == "unknown") for f in ("admin", "delegate")}})
rc = load("recheck_events_20261130.json")
cov.append({"target": "recheck_events_20261130.py", "unit": "사건", "expected": rc["events"], "read": len(rc["rows"]),
            "unread": sum(1 for r in rc["rows"] if r["verdict"] == "못 읽음"), "verdicts": rc["verdicts"]})
loop = (DATA / "monitor_loop.log").read_text(encoding="utf-8")
w_tokens = len(st["mints"])
cov.append({"target": "squads_ws(메인넷 감시)", "unit": "구독", "expected": 25 + w_tokens + len(st["token_multisigs"]) + len(st.get("programs") or {}),
            "log_176_ok": "전체 176/176" in loop, "mints": w_tokens, "token_multisigs": len(st["token_multisigs"]), "programs": len(st.get("programs") or {})})
(DATA / "review_realtime_20261130_coverage.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=dict), encoding="utf-8")
print(json.dumps(out["chain"]["verify_reread"] | {"diff": len(diff)}, ensure_ascii=False))
print("ULN302 계산 일치", out["chain"]["uln302_lib_pda"]["all_match"], out["chain"]["uln302_lib_pda"]["default_lib_values"])
print("지금 위임자 키 하나", dk)
for c in cov:
    print(json.dumps(c, ensure_ascii=False, default=dict)[:400])
