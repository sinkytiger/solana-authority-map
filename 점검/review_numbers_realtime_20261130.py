"""2026-11-30 실시간 구독·검증 경로·사건 재조회에서 README·대시보드·발표에 쓴 숫자를 원자료에서 다시 계산해 대조한다.
못 읽는 파일이 있으면 멈춘다. 결과: data/review_realtime_20261130_numbers.json"""
import json
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import read_authorities as ra
import read_program_settings as rps

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
rows = []


def load(name):
    p = DATA / name
    if not p.exists():
        sys.exit(f"못 읽음: {p} → 멈춤")
    return json.loads(p.read_text(encoding="utf-8"))


def check(where, claim, expected, actual, note=""):
    rows.append({"where": where, "claim": claim, "expected": expected, "actual": actual, "ok": expected == actual, "note": note})


# 1. 지난 실행 간격
h = load("squads_history_20261130.json")
win = [x["window_sec"] for x in h["rows"]]
check("README·발표 prewarn·대시보드", "실행된 제안 112건 모두 읽음", (112, 112, 0), (h["expected_executed"], h["read"], len(h["failed"])))
check("README·발표 prewarn·대시보드", "5분 안 실행 14건", 14, sum(1 for w in win if w is not None and w < 300))
check("README·대시보드", "1분 안 10건", 10, sum(1 for w in win if w is not None and w < 60))
check("README·발표 prewarn·대시보드", "가장 짧은 간격 12초", 12, min(w for w in win if w is not None))
fast = min(h["rows"], key=lambda x: x["window_sec"])
check("README", "가장 짧은 것은 PEAQ 업그레이드 권한 1/1 Squads(G97eJF)", "G97eJF", fast["multisig"][:6])
check("README·발표 prewarn·대시보드", "한 거래로 만들기~실행 0건", 0, sum(1 for x in h["rows"] if x["bundle"] == "all"))

# 2. 엔드포인트 명령 해독 뒤 다시 등급
rl = h["relevel"]
ch = Counter((c["status"], c["before"], c["now"]) for c in rl["changed"])
check("README", "139건 다시 해독, 못 읽음 0", (139, 0), (rl["read"], len(rl["missing"])))
check("README", "등급 바뀜 29건", 29, len(rl["changed"]))
check("README", "실행된 것 정보→높음 12·정보→중간 16, 진행 중 정보→중간 1",
      (12, 16, 1), (ch[("Executed", "정보", "높음")], ch[("Executed", "정보", "중간")], ch[("Active", "정보", "중간")]))
hi = [c for c in rl["changed"] if c["now"] == "높음"]
check("발표 dvn", "높음 12건 모두 받기 검증자·받기 라이브러리 변경 포함", 12,
      sum(1 for c in hi if any("받기 검증자" in l or "받기 라이브러리 변경" in l for l in c["lines_now"])))

# 3. 지금 진행 중 제안(감시 상태)
st = load("monitor_state.json")
pend = Counter(it["level"] for c in st["proposals"].values() for it in c["items"].values()
               if it["status"] in ("Draft", "Active", "Approved", "Executing") and it["level"] in ("치명", "높음", "중간"))
check("README·발표 메모·대시보드", "진행 중 높음·중간 18건(높음 15·중간 3)", (18, 15, 3), (sum(pend.values()), pend["높음"], pend["중간"]),
      f"감시 상태 {st['taken_at'][:16]}")

# 4. 검증 경로(감시 상태의 마지막 비교)
ps = st["prog_settings"]
vm, vs, tg = ps["verify_meta"], ps["verify"], ps["targets"]
kinds = Counter(m["kind"] for m in vm.values())
check("README·발표 how·dvn", "검증 경로 계정 285개", 285, len(vm))
check("README", "검증 경로 계정 모두 있음·해독 실패 0", (285, 0), (sum(1 for v in vs.values() if v), sum(1 for v in vs.values() if v and "error" in v)))
paths = rps.verify_paths(tg, vm, vs)
lz = [v for k, v in paths.items() if not k.endswith("|delegate")]
need = Counter(v["dvn_need"] for v in lz)
check("README·발표 dvn·대시보드", "LayerZero 받기 경로 93개", 93, len(lz))
check("README·발표 dvn·대시보드", "모두 ULN302", 93, sum(1 for v in lz if v["lib_name"] == "ULN302(기본 검증)"))
check("README·발표 dvn·대시보드", "필요 검증자 2곳 45·3곳 40·4곳 8", {2: 45, 3: 40, 4: 8}, dict(sorted(need.items())))
check("README·발표 dvn·대시보드", "검증자 1곳뿐인 경로 0", 0, sum(1 for v in lz if v["dvn_need"] <= 1))
dkey = sorted("·".join(tg[v["owner"]]["tokens"]) for k, v in paths.items() if k.endswith("|delegate") and v["delegate"] and ra.on_curve(v["delegate"]))
check("README·발표 dvn·대시보드", "위임자가 개인 키 하나인 토큰 8개",
      ["BMT", "CAKE", "CARV", "PAXG", "PYBOBO", "PYUSD", "USDG", "WOO"], dkey)
adm_key = {"·".join(t["tokens"]) for a, t in tg.items() if (ps["settings"].get(a) or {}).get("admin") and ra.on_curve(ps["settings"][a]["admin"])}
check("README·발표 dvn", "그중 CAKE·CARV·PYBOBO는 OFT 관리자가 키가 아님", ["CAKE", "CARV", "PYBOBO"], sorted(set(dkey) - adm_key))
check("README·대시보드", "NTT 중계기 상대 주소 11개", 11, sum(1 for a, m in vm.items() if m["kind"] == "ntt_tpeer" and vs.get(a)))

# 5. devnet 실시간 시험(보낸 시각 → 감시 기록 시각)
RT = DATA / "realtime_20261130"
log = (RT / "monitor.log").read_text(encoding="utf-8").splitlines()
sent = lambda f: re.search(r"보냄 완료 (\d\d:\d\d:\d\d)", (RT / f).read_text(encoding="utf-8")).group(1)
sec = lambda t: int(t[:2]) * 3600 + int(t[3:5]) * 60 + int(t[6:8])
def logged(after, pat):
    for ln in log:
        m = re.match(r"2026-11-30T(\d\d:\d\d:\d\d)\+09:00 (.*)", ln)
        if m and sec(m.group(1)) >= sec(after) and re.search(pat, m.group(2)):
            return m.group(1)
for f, pat, want, claim in (("02_propose.txt", "실시간 비교", 2, "제안 2초"), ("03_approve1.txt", "실시간 비교", 3, "승인 1명 3초"),
                            ("04_approve2.txt", "실시간 비교", 3, "승인 완료 3초"), ("05_execute.txt", "비교 완료", 4, "실행 뒤 권한 변화 4초"),
                            ("11_bundle.txt", "실시간 비교", 2, "한 거래 2초"), ("11_bundle.txt", "비교 완료", 5, "한 거래 권한 변화 5초")):
    t0 = sent(f)
    t1 = logged(t0, pat)
    check("README·발표 prewarn·대시보드", f"devnet {claim}", want, sec(t1) - sec(t0) if t1 else None, f"{t0} → {t1}")
blk = "\n".join(log)
check("발표 prewarn", "한 거래 사건 문구", True, "한 거래로 만들기·승인·실행(사전 경보 불가, 거래 T5sudynm…)" in blk)
check("README", "실시간 구독 25개 연결(메인넷 감시 로그)", True,
      "실시간 구독: Squads 25개 연결" in (DATA / "monitor_loop.log").read_text(encoding="utf-8"))

# 6. 시험 수
out = subprocess.run([sys.executable, "-X", "utf8", "-m", "pytest", "-q", "test_monitor.py"], capture_output=True, text=True, cwd=HERE)
m = re.search(r"(\d+) passed", out.stdout)
check("발표 verify", "감시 규칙 시험 98개 통과(실패 0)", (98, False), (int(m.group(1)) if m else None, "failed" in out.stdout))

# 8. 위임자 경로를 넣은 최소 서명(2026-11-30 저녁)
import build_dashboard as bd
rows_ = bd.token_rows()
check("README·발표 numbers·dvn", "최소 서명 1명 토큰 13개(99개 중)", 13, sum(1 for r in rows_ if r["eff"] == 1))
before = json.loads((HERE / "보관/before_delegate_20261130/min_sig_before.json").read_text(encoding="utf-8"))
check("README", "넣기 전 11개", 11, sum(1 for v in before.values() if v["eff"] == 1))
by = {r["m"]["symbol"]: r for r in rows_}
check("README·발표 dvn·개선", "CAKE·PYBOBO 최소 서명 3→1, 위임자 경로", [(3, 1, "위임자"), (3, 1, "위임자")],
      [(next(v["eff"] for k, v in before.items() if k.startswith(sym + "|")), by[sym]["eff"], by[sym]["via_kind"]) for sym in ("CAKE", "PYBOBO")])
check("README", "살아 있는 권한 67, 미확인 26 그대로", (67, 26),
      (sum(1 for r in rows_ if r["live"]), sum(1 for r in rows_ if r["live"] and r["eff"] is None and not r["rules_only"])))
op = json.loads((DATA / "oft_paths_20261130.json").read_text(encoding="utf-8"))["paths"]
check("대시보드·README", "OFT 설정 22개, 모양 미확인 ORDER·USDS", (22, ["ORDER", "USDS"]),
      (len(op), sorted("·".join(v["tokens"]) for v in op.values() if (v["admin_shape"] or {}).get("kind") == "unknown")))
st_rows = bd.stats(rows_)
check("발표 numbers", "45개 숫자 상자 그대로(12·2·1·1)", True, all(x in st_rows[0] for x in ('>12<', '>2<', 'USDG', 'BMT')))

# 9. 민트·내장 멀티시그 실시간(devnet 18:40)
for f, want, claim in (("rt2_01_to_1of5.txt", 3, "내장 멀티시그 1/5로 권한 이전 3초"), ("rt2_02_big_mint.txt", 13, "50% 발행 13초"),
                       ("rt2_03_restore.txt", 11, "되돌리기 11초")):
    log2 = (RT / "rt2_monitor.log").read_text(encoding="utf-8").splitlines()
    t0 = sent(f)
    t1 = None
    for ln in log2:
        mm = re.match(r"2026-11-30T(\d\d:\d\d:\d\d)\+09:00 비교 완료", ln)
        if mm and sec(mm.group(1)) >= sec(t0):
            t1 = mm.group(1)
            break
    check("README·대시보드·요약", f"devnet {claim}", want, sec(t1) - sec(t0) if t1 else None, f"{t0} → {t1}")
loop = (DATA / "monitor_loop.log").read_text(encoding="utf-8")
check("README·영상·발표", "메인넷 실시간 구독 176/176(세 연결)", True, "전체 176/176" in loop and "[3/3]" in loop)

# 10. 2026-12-01 감사 반영분
import os, glob
from datetime import datetime as _dt
recv = [c for c in rl["changed"] if c["status"] == "Executed" and any("받기 검증자" in l or "받기 라이브러리 변경" in l for l in c["lines_now"])]
check("발표 dvn", "받기 검증자·라이브러리 변경 든 실행 제안 15건(감시 OFT 것 12건)", (15, 12), (len(recv), sum(1 for c in recv if c["now"] == "높음")))
REPd = HERE.parent / "대시보드" / "reports"
def mt(prefix):
    f = glob.glob(str(REPd / f"event-20261130-{prefix}-DEMO-*.html"))
    bk = glob.glob(str(HERE / "보관/before_audit_20261201/event_sheets" / f"event-20261130-{prefix}-DEMO-*.html"))
    src = bk[0] if bk else f[0]  # 12-01 표시 고침 전 원본의 쓰기 시각
    return _dt.fromtimestamp(os.path.getmtime(src)).strftime("%H:%M:%S")
lat = {k: sec(mt(pre)) - sec(sent(f)) for k, pre, f in (("제안", "162149", "02_propose.txt"), ("승인 완료", "162220", "04_approve2.txt"),
                                                         ("실행", "162238", "05_execute.txt"), ("한 거래", "162901", "11_bundle.txt"))}
lat.update({k: sec(mt(pre)) - sec(sent(f)) for k, pre, f in (("권한 이전", "184056", "rt2_01_to_1of5.txt"), ("50% 발행", "184115", "rt2_02_big_mint.txt"))})
check("README·발표·대시보드·자막", "확정부터 검토 자료 완료까지 약 9~21초", (9, 21), (min(lat.values()), max(lat.values())), str(lat))
check("자막 v5", "실행 뒤 검토 자료 13초(50% 발행 13초는 위 devnet 점검)", 13, lat["실행"])
drops = sorted({ln[11:16] for ln in loop.splitlines() if "실시간 구독 끊김" in ln and ln.startswith("2026-11-30")})
check("README", "11-30 끊김 17:53·18:21·19:11·19:24", ["17:53", "18:21", "19:11", "19:24"], drops)
t0 = next(ln[11:19] for ln in loop.splitlines() if ln.startswith("2026-11-30T19:11") and "끊김[3/3]" in ln)
t1 = next(ln[11:19] for ln in loop.splitlines() if ln.startswith("2026-11-30T19:11") and "구독[3/3]" in ln)
check("README", "19:11 세 번째 연결 HTTP 429로 약 34초", 34, sec(t1) - sec(t0), f"{t0} → {t1}")
sq_ = st["squads"]
meta = next(v for m, v in sq_.items() if m.startswith("HrBPcY")); peaq = next(v for m, v in sq_.items() if m.startswith("G97eJF"))
check("대시보드", "META 1/1이지만 혼자 다 하는 구성원 없음, PEAQ는 있음", (False, True),
      (any(int(mk) & 7 == 7 for _, mk in meta["members"]), any(int(mk) & 7 == 7 for _, mk in peaq["members"])))
bad = 0
evmap = {}
for f in ("events.jsonl", "events_devnet.jsonl"):
    for ln in (DATA / f).read_text(encoding="utf-8").splitlines():
        if ln.strip():
            e = json.loads(ln)
            if e.get("report_file"):
                evmap[e["report_file"]] = e
for fp in REPd.glob("event-*.html"):
    e = evmap.get(fp.name)
    if not e or not e.get("since"):
        continue
    since = _dt.fromisoformat(e["since"]).replace(tzinfo=None)
    for m in re.finditer(r"<li>이번 사건 거래\([^)]*?체인 발생 (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", fp.read_text(encoding="utf-8")):
        if (since - _dt.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")).total_seconds() > 1:
            bad += 1
check("사건 자료", "「이번 사건 거래」 중 직전 비교 전 거래 0건(38개 고친 뒤)", 0, bad)

# 7. 사건 재조회
rc = load("recheck_events_20261130.json")
check("발표 verify·README", "11/27~30 사건 42건 재조회", 42, rc["events"])

out_j = {"checked_at": datetime.now().isoformat(timespec="seconds"), "n": len(rows), "mismatch": sum(not r["ok"] for r in rows), "rows": rows,
         "recheck_verdicts": rc["verdicts"]}
(DATA / "review_realtime_20261130_numbers.json").write_text(json.dumps(out_j, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
for r in rows:
    print(("OK " if r["ok"] else "XX ") + f"{r['claim']} | 기대 {r['expected']} | 다시 계산 {r['actual']}" + (f" | {r['note']}" if r["note"] else ""))
print(f"\n숫자 {out_j['n']}건, 불일치 {out_j['mismatch']}건 / 재조회 판정 {rc['verdicts']}")
