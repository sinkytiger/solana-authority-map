"""제출 전 검토(2026-11-30) 1단계: README·발표·영상 자막·대시보드에 적은 숫자를 원자료에서 다시 계산해 대조한다.
못 읽는 파일이 있으면 멈춘다. 결과: data/review_20261130_numbers.json, 화면에 일치·불일치 표."""
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import read_authorities as ra

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
ROOT = HERE.parent


def load(name):
    p = DATA / name
    if not p.exists():
        sys.exit(f"못 읽음: {p} → 멈춤")
    return json.loads(p.read_text(encoding="utf-8"))


rows = []


def check(where, claim, expected, actual, note=""):
    ok = expected == actual
    rows.append({"where": where, "claim": claim, "expected": expected, "actual": actual, "ok": ok, "note": note})


ev = [json.loads(x) for x in (DATA / "events.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
state = load("monitor_state.json")
bridge = load("bridge_mints.json")
scan = load("proposals_scan_20261130.json")
ps_file = load("program_settings_20261130.json")
mints = [m for m in load("mints.json") if not m.get("error")]

# 1. 브릿지 판정 33개와 종류별
by = Counter(v["label"] for v in bridge["mints"].values())
check("README·발표 noise·대시보드", "브릿지 발행 구조 토큰 33개", 33, len(bridge["mints"]))
for lab, n in (("LayerZero OFT", 12), ("Wormhole 토큰 브릿지", 11), ("Wormhole NTT", 7), ("Chainlink CCIP", 3)):
    check("README", f"브릿지 종류별 {lab} {n}", n, by.get(lab, 0))
excl = sorted(x["symbol"] for x in bridge["not_bridge_or_unknown"] if "minter" in x["why"])
check("README·대시보드", "OFT 직접 발행 주소가 있어 제외한 토큰 ENA·USDE", ["ENA", "USDE"], excl)
sd = [x for x in bridge["not_bridge_or_unknown"] if x["symbol"] == "SD"]
check("README", "deBridge(SD)는 브릿지로 보지 않음", True, bool(sd))

# 2. 사건 27·25·19·8 (2026-11-30 08:18 기준)
cut = [x for x in ev if x["at"] <= "2026-11-30T08:18:59+09:00"]
hi = [x for x in cut if x["severity"] in ("치명", "높음")]
sup = [x for x in hi if "공급량" in x["what"]]
auth = [x for x in hi if "공급량" not in x["what"]]
bm = bridge["mints"]
re_ = [x for x in sup if x.get("address") in bm and "스테이블코인" not in x["what"]
       and not any(y.get("address") == x["address"] and "발행 권한" in y.get("what", "") for y in ev)]
check("발표 noise·영상·README", "치명·높음 27건", 27, len(hi))
check("발표 noise·영상", "그중 공급 증가 25건", 25, len(sup))
check("발표 noise", "권한 보유자 변경 2건(USDG·PYUSD)", ["PYUSD", "USDG"], sorted(x["token"] for x in auth))
check("발표·README·영상", "지금 기준 중간 19건", 19, len(re_), "브릿지 판정 토큰이고 발행 권한 변경 기록이 없는 공급 증가")
check("발표 noise", "남는 치명·높음 8건", 8, len(hi) - len(re_))
check("발표 noise foot", "감시 기록 시작 2026-11-20 16:41", "2026-11-20T16:41", ev[0]["at"][:16])

# 3. Squads 제안
check("README·발표 verify", "감시 Squads 25개", 25, len(scan["result"]))
check("README·발표 verify", "메인넷 최근 제안 139건 해독", 139, sum(len(r["items"]) for r in scan["result"].values()))
props = state.get("proposals") or {}
pend = [(m, i, it) for m, c in props.items() for i, it in c["items"].items()
        if it["status"] in ("Draft", "Active", "Approved", "Executing") and it["level"] in ("치명", "높음", "중간")]
check("README·발표 prewarn·영상", "진행 중 권한 관련 제안 17건(11시대)", 17, len(pend), f"검토 시각 상태 기준({state['taken_at'][:16]})")
orca = [m for m in mints if m["symbol"] == "ORCA"][0]
sq = load("squads.json")
orca_ms = sq[orca["mintAuthority"]]["multisig"] if orca["mintAuthority"] in sq else None
o_items = [it for i, it in (props.get(orca_ms, {}).get("items") or {}).items() if it["status"] == "Active" and it["level"] == "높음"]
check("README·발표 prewarn", "ORCA 발행 권한 Squads 5/9", "5/9", f"{state['squads'][orca_ms]['threshold']}/{state['squads'][orca_ms]['voters']}" if orca_ms else None)
check("README·발표 prewarn", "ORCA 구성원 교체 제안 3건", 3, len(o_items))
check("README·발표 prewarn", "ORCA 제안 내용 4명 제거·3명 추가", True, all(it["lines"] == ["멀티시그 구성원 제거 × 4", "멀티시그 구성원 추가 × 3"] for it in o_items))
check("README·발표 prewarn", "ORCA 제안 승인 0/5", True, all(it["approved"] == 0 for it in o_items))
check("README", "ORCA 제안 2026-11-27부터", True,
      all(datetime.fromtimestamp(it["status_ts"]).strftime("%Y-%m-%d") == "2026-11-27" for it in o_items))

scan_pend = [it for r in scan["result"].values() for it in r["items"].values()
             if it["status"] in ("Draft", "Active", "Approved", "Executing") and it["level"] in ("치명", "높음", "중간")]
lv = Counter(it["level"] for it in scan_pend)
check("README·발표 prewarn·영상", "진행 중 제안 17건(스캔 파일 기준)", 17, len(scan_pend), f"scan {scan['checked_at'][:16]}")
check("README·발표 prewarn·대시보드", "높음 15·중간 2", (15, 2), (lv["높음"], lv["중간"]))
check("README·발표 verify", "139건 중 1건은 제안 계정 없이 거래 계정만", 1,
      sum(1 for r in scan["result"].values() for it in r["items"].values() if it["status"] == "제안 없음"),
      "proposal 칸은 PDA 주소라 늘 있음, 계정 없음은 status로 표시")
sqs = {m: state["squads"][m] for m in scan["result"]}
check("README·발표 prewarn", "감시 Squads 25개 중 23개 타임락 없음", 23, sum(1 for v in sqs.values() if not v["time_lock_sec"]))
one = sorted(m[:6] for m, v in sqs.items() if v["threshold"] == 1 and v["voters"] == 1)
check("README", "1/1 Squads 2개(HrBPcY META 발행, G97eJF PEAQ 업그레이드)", ["G97eJF", "HrBPcY"], one)

# 4b. 브릿지 출처 시험(검토 증거 파일)
pa = load("review_20261130_provenance_ape.json"); pw = load("review_20261130_provenance_wh.json"); pc = load("review_20261130_provenance_ccip.json")
check("README·발표 noise·영상", "APE 출처 LayerZero, 이더리움, 필수 검증자 3곳", ("확인", "이더리움", 3),
      (pa["status"], pa["txs"][0]["src"], pa["txs"][0].get("dvn")))
check("README·발표 noise", "AAVE·AGI 출처 Wormholescan 이더리움", ["이더리움", "이더리움"],
      [pw[k]["row"]["src"] if pw[k]["row"]["found"] else None for k in ("AAVE", "AGI")])
check("README·발표 noise·영상", "LINK 출처 CCIP API 이더리움 4,800개", ("확인", "이더리움", 4800.0),
      (pc["status"], pc["txs"][0]["src"], pc["txs"][0]["amount"] / 1e8))

# 4. devnet 시연(run3)
log = (DATA / "video_20261130" / "run3" / "05_monitor.log").read_text(encoding="utf-8")
for t, kind in (("11:32:06", "[높음]"), ("11:33:26", "[높음]"), ("11:34:13", "[치명]"), ("11:32:49", "[정보]")):
    blk = log.split(f"2026-11-30T{t}+09:00 비교 완료")[1].split("비교 완료")[0] if f"2026-11-30T{t}+09:00 비교 완료" in log else ""
    check("발표 prewarn·demo·영상", f"devnet {t} {kind} 사건", True, kind in blk)
t_prop = (DATA / "video_20261130" / "run3" / "06_t_propose.txt").read_text(encoding="utf-8").strip()
t_exec = (DATA / "video_20261130" / "run3" / "09_t_execute.txt").read_text(encoding="utf-8").strip()
check("발표 demo 메모", "제안 전송 11:31:55", "11:31:55", t_prop)
check("발표 demo 메모", "실행 거래 11:33:43 전송", "11:33:43", t_exec)
sec = lambda s: int(s[:2]) * 3600 + int(s[3:5]) * 60 + int(s[6:8])
check("발표 demo 메모", "실행보다 1분 37초 먼저(11:32:06 경보)", 97, sec(t_exec) - sec("11:32:06"))

# 5. 브릿지 설정
tg = ps_file["targets"]
kinds = Counter(v["kind"] for v in tg.values())
check("README·대시보드", "브릿지 설정 32개", 32, len(tg))
check("README", "LayerZero OFT 22(OFTStore 19+OftConfig 3)", 22, kinds["oft_store"] + kinds["oft_config"])
check("README", "Wormhole NTT 7", 7, kinds["ntt_config"])
check("README", "CCIP 풀 3", 3, kinds["ccip_state"])
check("README·대시보드", "상대 체인 주소 계정 382개", 382, len(ps_file["peer_meta"]))
check("README·대시보드", "감시 대상 설정 것으로 확인 114개", 114, sum(1 for m in ps_file["peer_meta"].values() if m["owner"]))
check("README·대시보드", "체인까지 주소 재계산 확인 104개", 104, sum(1 for m in ps_file["peer_meta"].values() if m["owner"] and m.get("chain")))
dec_ok = sum(1 for v in ps_file["settings"].values() if v and "error" not in v)
check("README", "32개 모두 해독", 32, dec_ok)
sym_mint = {m["symbol"]: m["mint"] for m in mints}
mint_ok = sum(1 for a, v in ps_file["settings"].items() if v and v.get("mint") in {sym_mint.get(t) for t in tg[a]["tokens"]})
check("README", "계정 속 민트가 그 토큰과 같음 32개", 32, mint_ok)
keyed = sorted({t for a, v in ps_file["settings"].items() if v and (v.get("admin") or v.get("owner")) and ra.on_curve(v.get("admin") or v.get("owner"))
                for t in tg[a]["tokens"]})
check("README·발표 prewarn·대시보드", "관리자 키 하나 BMT·GEOD·PAXG·PYUSD·USDG·WOO", ["BMT", "GEOD", "PAXG", "PYUSD", "USDG", "WOO"], keyed)
check("README·기획", "LayerZero eid 187개", 187, len(load("lz_eids_20261130.json")["eids"]))
check("README·기획", "Wormhole 체인 85개", 85, len(load("wh_chains_20261130.json")["chains"]))

# 6. 기타
check("README", "프로그램 37개·업그레이드 Squads 16개(11-27)", (37, 16),
      (len(state.get("programs") or {}), len(set(state["squads"]) - {r["multisig"] for r in sq.values() if r.get("status") == "squads_확인"})))
nat = [m for m in mints if m.get("native_solana") == "True"]
check("README·발표 numbers·영상", "상장 토큰 99개·기본 체인 솔라나 45개", (99, 45), (len(mints), len(nat)))

out = {"checked_at": datetime.now().isoformat(timespec="seconds"), "n": len(rows), "mismatch": sum(not r["ok"] for r in rows), "rows": rows}
(DATA / "review_20261130_numbers.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
for r in rows:
    print(("OK " if r["ok"] else "XX ") + f"{r['claim']} | 기대 {r['expected']} | 다시 계산 {r['actual']}" + (f" | {r['note']}" if r["note"] else ""))
print(f"\n숫자 {out['n']}건, 불일치 {out['mismatch']}건")
