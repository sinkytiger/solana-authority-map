"""12-08 네 겹 검토 1층(숫자): 2026-12-07 09:07 비교 기준 숫자를 원자료에서 다시 세어 장표·소개 글·README·영상 자막·대시보드와 대조한다.
결과: data/review_20261207_numbers.json

원자료: data/mints.json·authorities.json·squads.json(12-07 재스캔), data/monitor_state.json(서버 09:07:44 감시 상태),
data/exec_check_20261207.json·impact_check_20261207.json(09:13~14 따로 돌림), data/catch_20261207/check.json·journal_zama_20261203_2147.txt,
data/events.jsonl, data/bridge_mints.json, data/squads_history_20261130.json, data/rt_latency_20261201/.
대시보드 숫자는 서버가 만든 대시보드/index.html의 표에서 따로 센다(build_dashboard를 부르지 않음).
못 읽으면 멈춤: 원자료가 없거나, 대조할 문장을 문서에서 못 찾으면 그 항목을 실패로 적는다.
  python review_numbers_20261207.py
"""
import html as _html
import json
import re
import statistics
import sys
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DATA = HERE / "data"
KST = timezone(timedelta(hours=9))
sys.path.insert(0, str(HERE))
import read_authorities as ra  # noqa: E402  (on_curve: 주소가 ed25519 곡선 위인지, 개인 키 판정)
import read_program_settings as rps  # noqa: E402  (verify_paths: 검증 경로 계정 묶기)

checks = []


def chk(name, got, want, src):
    checks.append({"check": name, "got": got, "want": want, "ok": got == want, "source": src})


def load(p):
    p = DATA / p
    if not p.exists():
        sys.exit(f"원자료 없음: {p}")
    return json.loads(p.read_text(encoding="utf-8"))


def text_of(path):
    s = Path(path).read_text(encoding="utf-8")
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", s, flags=re.S)
    s = re.sub(r"<br\s*/?>", "", s)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", _html.unescape(s))


SLIDES = ROOT / "발표" / "초안_20261125" / "project" / "slides"
DOCS = {
    "장표": " ".join(text_of(p) for p in sorted(SLIDES.glob("*.html"))),
    "README": re.sub(r"\s+", " ", (ROOT / "README.md").read_text(encoding="utf-8")),
    "소개": re.sub(r"\s+", " ", (ROOT / "발표" / "제출_프로젝트소개_초안.md").read_text(encoding="utf-8")),
    "자막": re.sub(r"\s+", " ", (ROOT / "발표" / "영상_20261130" / "권한지도_데모_자막판_20261207_v9.srt").read_text(encoding="utf-8")),
    "대시보드": text_of(ROOT / "대시보드" / "index.html"),
}
if len(list(SLIDES.glob("*.html"))) != 24:
    sys.exit("장표 24쪽을 다 읽지 못함")


def has(doc, text, name=None):
    ok = text in DOCS[doc]
    checks.append({"check": name or f"문장: {text}", "got": ok, "want": True, "ok": ok, "source": doc})


# ---------- A. 토큰 집계(mints·authorities에서 따로 셈) ----------
M = load("mints.json")
A = load("authorities.json")
chk("민트 수", len(M), 99, "mints.json")
chk("권한 주소 수(재스캔 전과 같은 69개)", len(A), 69, "authorities.json")
A_old = json.loads((DATA / "보관_스냅샷_20261207_0904" / "authorities.json").read_text(encoding="utf-8"))
chk("권한 주소 집합이 재스캔 전과 같음", sorted(A) == sorted(A_old), True, "authorities.json / 보관_스냅샷_20261207_0904")
dead = {a for a, v in A.items() if v.get("kind") == "burned"}
nat = [m for m in M if m.get("native_solana") == "True"]
chk("기본 체인 솔라나", len(nat), 45, "mints.json native_solana")
alive = lambda a: bool(a) and a not in dead
mint_live = [m["symbol"] for m in nat if alive(m.get("mintAuthority"))]
frz_live = sorted(m["symbol"] for m in nat if alive(m.get("freezeAuthority")))
chk("45개 중 발행 권한 살아 있음", len(mint_live), 12, "mints.json")
chk("45개 중 동결 권한 살아 있음", frz_live, ["LAYER", "USDG"], "mints.json")
EXT_KEYS = sorted({k for m in M for k in m if k.startswith("ext.") and k.endswith("uthority") or k.endswith("Delegate")})
auth_keys = lambda m: [m.get("mintAuthority"), m.get("freezeAuthority")] + [m.get(k) for k in m if k.startswith("ext.") and (k.endswith("Authority") or k.endswith("authority") or k.endswith("Delegate") or k.endswith("delegate"))]
live99 = [m for m in M if any(alive(a) for a in auth_keys(m))]
chk("99개 중 살아 있는 권한이 있는 토큰", len(live99), 67, "mints.json (발행·동결·확장 권한, 폐기 주소 제외)")
# 11-21 첫 집계와 같은지(45개 숫자)
M21 = [x for x in json.loads((DATA / "보관_스냅샷_20261207_0904" / "mints.json").read_text(encoding="utf-8"))]
nat21 = [m for m in M21 if m.get("native_solana") == "True"]
chk("재스캔 전 45개 발행 살아 있음(같음)", sum(1 for m in nat21 if alive(m.get("mintAuthority"))), 12, "보관_스냅샷 mints.json")
chk("재스캔 전 45개 동결 살아 있음(같음)", sum(1 for m in nat21 if alive(m.get("freezeAuthority"))), 2, "보관_스냅샷 mints.json")
# 영구 위임과 동결을 같은 주소가 쥔 토큰
pd = sorted(m["symbol"] for m in M if m.get("ext.permanentDelegate") and m.get("ext.permanentDelegate") == m.get("freezeAuthority"))
chk("영구 위임 = 동결 주소", pd, ["PAXG", "PYUSD", "USDG"], "mints.json ext.permanentDelegate")

# 대시보드 표(서버 빌드)에서 따로 셈
D = (ROOT / "대시보드" / "index.html").read_text(encoding="utf-8")
trs = re.findall(r'<tr class="row" data-scope="(\w+)" data-live="(\d)"[^>]*>.*?<span class="ticker">([^<]+)</span>.*?<td class="need-col">(.*?)</td>', D, flags=re.S)
chk("대시보드 표 행 수", len(trs), 99, "대시보드/index.html")
need_txt = lambda c: re.sub(r"<[^>]+>", " ", c)
d_live = [t for t in trs if t[1] == "1"]
chk("대시보드 살아 있는 권한 행", len(d_live), 67, "대시보드 data-live")
d_unk = [t[2] for t in d_live if need_txt(t[3]).strip().startswith("미확인")]
chk("대시보드 미확인", len(d_unk), 25, "대시보드 최소 서명 칸")
d_one = sorted(t[2] for t in trs if re.match(r"\s*1명", need_txt(t[3])))
chk("대시보드 최소 서명 1명", len(d_one), 11, "대시보드 최소 서명 칸")
d_one_direct_nat = sorted(t[2] for t in trs if t[0] == "native" and re.match(r"\s*1명\s*$", need_txt(t[3])))
chk("기본 체인 솔라나 중 키 하나로 바로 실행(경로 표시 없는 1명)", d_one_direct_nat, ["USDG"], "대시보드")
stat = re.findall(r'<div class="stat"><dt>(.*?)</dt><dd class="num">(\d+)</dd>', D)
chk("대시보드 숫자 상자", [int(v) for _, v in stat], [12, 2, 1, 1], "대시보드 숫자 상자")
chk("숫자 상자 3·4 토큰", [re.sub(r".*<span class=\"d-line\">([^<]*)</span>.*", r"\1", s) for s, _ in stat[2:]], ["USDG", "BMT"], "대시보드")
# 11-30 → 12-07 최소 서명 1명 바뀐 토큰(rows_old/new: 재스캔 때 build_dashboard.token_rows 덤프)
SP = Path(r"<작업 폴더>\rescan_1207")
if (SP / "rows_old.json").exists():
    ro = json.loads((SP / "rows_old.json").read_text(encoding="utf-8"))
    rn = json.loads((SP / "rows_new.json").read_text(encoding="utf-8"))
    one_o = {k.split("|")[0] for k, v in ro.items() if v["eff"] == 1}
    one_n = {k.split("|")[0] for k, v in rn.items() if v["eff"] == 1}
    chk("재스캔 전 최소 서명 1명", len(one_o), 13, "rows_old.json")
    chk("재스캔 뒤 최소 서명 1명(대시보드와 같은 토큰)", sorted(one_n), d_one, "rows_new.json / 대시보드")
    chk("1명에서 빠진 토큰", sorted(one_o - one_n), ["PEAQ", "WOO"], "rows_old/new")
    unk_o = sum(1 for v in ro.values() if v["live"] and v["eff"] is None and not v["rules_only"])
    chk("재스캔 전 미확인", unk_o, 26, "rows_old.json")
    chk("재스캔 전 살아 있는 권한", sum(1 for v in ro.values() if v["live"]), 67, "rows_old.json")
else:
    chk("rows_old/new 읽기", False, True, "scratchpad/rescan_1207")
SQJ = load("squads.json")
chk("squads.json Squads 확인", sum(1 for v in SQJ.values() if v.get("status") == "squads_확인"), 10, "squads.json")
SQJ_old = json.loads((DATA / "보관_스냅샷_20261207_0904" / "squads.json").read_text(encoding="utf-8"))
chk("재스캔 전 squads.json Squads 확인", sum(1 for v in SQJ_old.values() if v.get("status") == "squads_확인"), 9, "보관_스냅샷 squads.json")

# ---------- B. 감시 상태(09:07:44) ----------
S = load("monitor_state.json")
chk("감시 상태 시각", S["taken_at"][:16], "2026-12-07T09:07", "monitor_state.json")
sq = S["squads"]
chk("감시 Squads", len(sq), 27, "monitor_state squads")
chk("감시 민트", len(S["mints"]), 99, "monitor_state mints")
chk("토큰 내장 멀티시그", len(S["token_multisigs"]), 15, "monitor_state token_multisigs")
chk("권한을 쥔 프로그램", len(S["programs"]), 39, "monitor_state programs")
LOG = (DATA / "catch_20261207" / "monitor_loop_server_20261207_0924.log").read_text(encoding="utf-8").splitlines()
subs = [x for x in LOG if "실시간 구독 시작" in x]
last_sub = subs[-1] if subs else ""
chk("서버 기록 마지막 구독 시작 줄 있음", bool(last_sub), True, "monitor_loop_server_20261207_0924.log")
nums = [int(x) for x in re.findall(r"(\d+)개", last_sub)]
chk("구독 계정 수(서버 기록 줄의 합계)", sum(nums), 180, last_sub[:120])
chk("구독 줄 숫자 = 감시 상태 키 수", nums, [27, 99, 15, 39], "서버 기록 / monitor_state")
chk("구독 = 민트+내장 멀티시그+Squads+프로그램 데이터", 99 + 15 + 27 + 39, 180, "monitor_state 키 수")
tl = Counter(v.get("time_lock_sec", 0) for v in sq.values())
chk("타임락 없음", tl[0], 24, "monitor_state squads time_lock_sec")
chk("타임락 24시간", tl[86400], 2, "monitor_state")
chk("타임락 12시간", tl[43200], 1, "monitor_state")
one_of_n = [k for k, v in sq.items() if v["threshold"] == 1]
chk("1명 승인 Squads 수", len(one_of_n), 1, "monitor_state")
chk("1명 승인 Squads가 1/1", [(sq[k]["threshold"], sq[k]["voters"]) for k in one_of_n], [(1, 1)], "monitor_state")
# PEAQ·ZAMA Squads 구성
peaq = [v for v in sq.values() if v.get("time_lock_sec") == 43200]
chk("PEAQ Squads 2/4", [(v["threshold"], v["voters"]) for v in peaq], [(2, 4)], "monitor_state")

# ---------- C. 실행 전 제안(exec_check·impact_check, 행에서 다시 셈) ----------
X = load("exec_check_20261207.json")
rows = X["rows"]
chk("높음·중간 제안 행 수", len(rows), 42, "exec_check rows")
chk("요약 pending_mid_up", X["pending_mid_up"], 42, "exec_check")
lv = Counter(r["level"] for r in rows)
chk("높음/중간", (lv["높음"], lv["중간"]), (13, 29), "exec_check rows")
kd = Counter(r["kind"] for r in rows)
chk("종류 vault/config/batch", (kd["vault"], kd["config"], kd["batch"]), (20, 8, 14), "exec_check rows")
sims = [r for r in rows if r["kind"] in ("vault", "batch")]
chk("금고·배치", len(sims), 34, "exec_check rows")
sim_ok = Counter("성공" if (r.get("sim") or {}).get("ok") is True else "실패" if (r.get("sim") or {}).get("ok") is False else "못 함" for r in sims)
chk("모의 실행 성공/실패/못 함", (sim_ok["성공"], sim_ok["실패"], sim_ok["못 함"]), (5, 28, 1), "exec_check rows sim")
chk("무효지만 승인 완료(실행 가능)", sum(1 for r in rows if r.get("stale")), 14, "exec_check rows stale")
chk("무효 14건 모두 모의 실행 실패", all((r.get("sim") or {}).get("ok") is False for r in rows if r.get("stale")), True, "exec_check rows")
cfg = [r for r in rows if r["kind"] == "config"]
chk("구성 변경 실행 검사 통과", sum(1 for r in cfg if r.get("check") == []), 8, "exec_check rows check")
chk("다른 제안을 무효로 만드는 구성 변경", sum(1 for r in cfg if r.get("others_invalidated", 0) > 0), 7, "exec_check rows")
chk("읽은 거래 번호 합", X["read"]["tx_index_sum"], sum(v["tx_index"] for v in S["proposals"].values()), "exec_check / monitor_state proposals")
chk("거래 번호 합 2,235", X["read"]["tx_index_sum"], 2235, "exec_check")
chk("진행 중 / 무효", (X["read"]["pending_all"], X["read"]["dead"]), (93, 148), "exec_check")
chk("감시 상태 제안 멀티시그 수", len(S["proposals"]), 27, "monitor_state proposals")
X1 = load("exec_check_20261201.json")
k7 = {(r["multisig"], r["index"]) for r in rows}
k1 = {(r["multisig"], r["index"]) for r in X1["rows"]}
gone = sorted(k1 - k7)
chk("12-01 45건 → 12-07 42건: 새로 생긴 것", sorted(k7 - k1), [], "exec_check 12-01/12-07")
chk("빠진 3건(같은 멀티시그, 번호 3·4·5)", (len({m for m, _ in gone}), sorted(i for _, i in gone)), (1, [3, 4, 5]), "exec_check 12-01/12-07")
zama_ms = gone[0][0] if gone else None
I = load("impact_check_20261207.json")
chk("미리보기 계산 제안", len(I["live_preview"]), 12, "impact_check live_preview")
# HOME #5: 승인 4/5, 2026-03-10부터
home = [x for x in I["live_preview"] if any("HOME" in str(y) for y in (x.get("lines") or []) + [json.dumps(x.get("impact"), ensure_ascii=False)])]
chk("HOME 미리보기 제안 수", len(home), 1, "impact_check")
if home:
    h = home[0]
    th = sq.get(h["multisig"], {}).get("threshold")
    chk("HOME 제안 승인 / 기준", (h["approved"], th), (4, 5), "impact_check / monitor_state")
    it = S["proposals"][h["multisig"]]["items"].get(str(h["index"])) or {}
    ts = it.get("status_ts")
    chk("HOME 제안 투표 시작일(status_ts)", datetime.fromtimestamp(ts, KST).strftime("%Y-%m-%d") if ts else None, "2026-03-10", "monitor_state proposals")
    chk("HOME 미리보기 5명 → 4명", "5명 → 4명" in json.dumps(h, ensure_ascii=False), True, "impact_check")
# SOON 3건: 승인 0, 거부 1
soon = [r for r in rows if "SOON" in json.dumps(r.get("lines"), ensure_ascii=False) and "set_oft_config" in json.dumps(r.get("lines"), ensure_ascii=False)]
chk("SOON 관리자·위임자 변경 제안 수", len(soon), 3, "exec_check rows")
chk("SOON 위임자 제안 승인0·거부1", sorted((r["approved"], r["rejected"]) for r in soon)[:3], [(0, 1)] * 3, "exec_check rows")

# ---------- D. 실시간 포착(check.json 행에서 다시 셈) ----------
C = load("catch_20261207/check.json")
cr = C["rows"]
chk("거래 수", len(cr), 49, "check.json rows")
chk("실패 거래", sum(1 for r in cr if r["failed"]), 0, "check.json rows")
chk("읽은 멀티시그", C["summary"]["multisigs_read"], 25, "check.json")
chk("per_multisig 수", len(C["per_multisig"]), 25, "check.json per_multisig")
rt = [r for r in cr if r["realtime"]]
chk("실시간으로 받음", len(rt), 44, "check.json rows")
dl = [r["note_delay"] for r in rt]
chk("중앙값(초, 소수 첫째)", round(statistics.median(dl), 1), 1.5, "check.json note_delay")
chk("2초 안", sum(1 for x in dl if x <= 2), 35, "check.json")
chk("5초 안", sum(1 for x in dl if x <= 5), 43, "check.json")
mx = max(rt, key=lambda r: r["note_delay"])
chk("가장 늦은 것(초)", round(mx["note_delay"], 1), 24.7, "check.json")
chk("가장 늦은 것 시각·멀티시그", (datetime.fromtimestamp(mx["block"], KST).strftime("%m-%d %H:%M"), mx["multisig"][:8]), ("12-03 22:52", "BQsDWkL4"), "check.json")
miss = sorted(datetime.fromtimestamp(r["block"], KST).strftime("%m-%d %H:%M:%S") for r in cr if not r["realtime"])
chk("놓친 5건 시각", miss, ["12-03 00:35:19", "12-04 02:03:06", "12-04 02:49:53", "12-04 06:27:01", "12-04 14:08:56"], "check.json")
chk("12-04 14:08:56 뒤 놓친 것", sum(1 for r in cr if not r["realtime"] and datetime.fromtimestamp(r["block"], KST).strftime("%m-%d %H:%M:%S") > "12-04 14:08:56"), 0, "check.json")
chk("감시 Squads 27 - 읽은 25 = 재스캔으로 더한 2", sorted(k[:8] for k in set(sq) - set(C["per_multisig"])), ["4ZgdJx4K", "G1pvPySr"], "monitor_state / check.json")

# ---------- E. ZAMA #5 시각 ----------
J = (DATA / "catch_20261207" / "journal_zama_20261203_2147.txt").read_text(encoding="utf-8").splitlines()
jk = [k for k, x in enumerate(J) if "실시간 비교: 사건 1건" in x and k + 1 < len(J) and "사전 경보: Squads 제안 #5 승인 완료" in J[k + 1]]
chk("journal 실시간 비교 줄", len(jk), 1, "journal_zama")
t_alert = datetime.strptime(J[jk[0]][:31], "%Y-%m-%dT%H:%M:%S.%f%z").timestamp() if jk else None
zr = sorted([r for r in cr if r["multisig"] == zama_ms], key=lambda r: r["block"])
ap = [r for r in zr if r["sig"].startswith("2ppa5RwJ")]
ex = [r for r in zr if r["sig"].startswith("2qtDhuNs")]
chk("ZAMA 승인·실행 거래 찾음", (len(ap), len(ex)), (1, 1), "check.json rows (ZAMA 멀티시그)")
if ap and ex and t_alert:
    chk("승인 블록 시각", datetime.fromtimestamp(ap[0]["block"], KST).strftime("%H:%M:%S"), "21:47:04", "check.json")
    chk("실행 블록 시각", datetime.fromtimestamp(ex[0]["block"], KST).strftime("%H:%M:%S"), "21:47:14", "check.json")
    chk("승인 블록 → 경보(초, 반올림)", round(t_alert - ap[0]["block"]), 8, "journal / check.json")
    chk("경보 → 실행 블록(초, 반올림)", round(ex[0]["block"] - t_alert), 2, "journal / check.json")
    chk("승인 → 실행(초)", ex[0]["block"] - ap[0]["block"], 10, "check.json")
z_sq = sq.get(zama_ms, {})
chk("ZAMA Squads 지금 4/7, 타임락 0", (z_sq.get("threshold"), z_sq.get("voters"), z_sq.get("time_lock_sec")), (4, 7, 0), "monitor_state")
orca = [r for r in cr if r["sig"].startswith("587ruqMt")]
chk("ORCA #102 승인 거래 놓침", [r["realtime"] for r in orca], [False], "check.json")

# ---------- F. 사건(events.jsonl) ----------
EV = [json.loads(x) for x in (DATA / "events.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
chk("사건 마지막 시각이 기준 전", EV[-1]["at"] < "2026-12-07T09:08", True, "events.jsonl")
chk("사건 첫 시각", EV[0]["at"][:16], "2026-11-20T16:41", "events.jsonl")
hi = [e for e in EV if e["severity"] in ("치명", "높음")]
chk("치명·높음", len(hi), 55, "events.jsonl")
sup = [e for e in hi if "공급량" in e["what"]]
chk("그중 공급 증가", len(sup), 46, "events.jsonl")
BM = load("bridge_mints.json")["mints"]
chk("브릿지 토큰", len(BM), 33, "bridge_mints.json")
chk("브릿지 종류", dict(Counter(v["label"] for v in BM.values())), {"LayerZero OFT": 12, "Wormhole 토큰 브릿지": 11, "Wormhole NTT": 7, "Chainlink CCIP": 3}, "bridge_mints.json")
auth_changed = {e["address"] for e in EV if "발행 권한" in e["what"]}
STABLE = set(ra.stablecoin_mints(DATA))


def would_drop(e):
    """지금 기준이면 첫 알림이 한 단계 낮은가(따로 판정): 브릿지 토큰, 출처 확인 기능 전, 스테이블코인 아님, 발행 권한이 바뀐 적 없음,
    증가율 10% 미만(10% 이상이면 지금도 높음 → 출처가 바로 확인될 때만 중간인데 당시 조회 안 함)."""
    if e["address"] not in BM or e.get("bridge") or "공급량" not in e["what"] or "스테이블코인" in e["what"]:
        return False
    if e["address"] in auth_changed or not isinstance(e.get("before"), int) or not isinstance(e.get("after"), int):
        return False
    return (e["after"] - e["before"]) / e["before"] < 0.10


re_ = [e for e in hi if would_drop(e)]
chk("지금 기준이면 중간(따로 판정)", len(re_), 19, "events.jsonl + bridge_mints.json")
chk("19건 모두 기준 변경(11-30 08:18) 전", all(e["at"] < "2026-11-30T08:19" for e in re_), True, "events.jsonl")
win = [e for e in hi if e["at"] < "2026-11-30T08:19"]
chk("11-20~11-30 08:18 치명·높음", len(win), 27, "events.jsonl")
chk("그 창의 공급 증가", sum(1 for e in win if "공급량" in e["what"]), 25, "events.jsonl")
hold = sorted({e["token"].split()[0] for e in win if "공급량" not in e["what"]})
chk("그 창의 보유자 변경 토큰", hold, ["PYUSD", "USDG"], "events.jsonl")
woo = [e for e in EV if e["token"].startswith("WOO") and e["at"].startswith("2026-12-03")]
chk("WOO 12-03 높음 기록", (len([e for e in woo if e["severity"] == "높음"]), woo[0]["at"][11:16] if woo else None), (2, "22:03"), "events.jsonl")

# ---------- G. 브릿지 검증 경로·설정 ----------
ps = S["prog_settings"]
chk("브릿지 설정", len(ps["targets"]), 32, "monitor_state prog_settings targets")
chk("브릿지 설정 종류", dict(Counter(t["kind"] for t in ps["targets"].values())), {"oft_store": 22 - sum(1 for t in ps["targets"].values() if t["kind"] == "oft_config"), "oft_config": sum(1 for t in ps["targets"].values() if t["kind"] == "oft_config"), "ntt_config": 7, "ccip_state": 3}, "monitor_state")
chk("OFT 설정(oft_store+oft_config)", sum(1 for t in ps["targets"].values() if t["kind"] in ("oft_store", "oft_config")), 22, "monitor_state")
pm = ps["peer_meta"]
chk("상대 체인 주소 계정 / 소속 확인 / 체인까지", (len(pm), sum(1 for m in pm.values() if m.get("owner")), sum(1 for m in pm.values() if m.get("owner") and m.get("chain"))), (382, 114, 104), "monitor_state peer_meta")
chk("검증 경로 계정", len(ps["verify_meta"]), 285, "monitor_state verify_meta")
P20 = json.loads((DATA / "보관_스냅샷_20261207_0904" / "program_settings_20261130.json").read_text(encoding="utf-8"))  # 재스캔 때 덮어써 원본은 보관본
chk("11-30 조사 검증 경로 계정", len(P20["verify_meta"]), 285, "program_settings_20261130.json")
paths = rps.verify_paths(ps["targets"], ps["verify_meta"], ps["verify"])
lz = [v for k, v in paths.items() if not k.endswith("|delegate")]
chk("받기 경로", len(lz), 93, "verify_paths")
chk("필요 검증자 2/3/4곳", dict(sorted(Counter(v["dvn_need"] for v in lz).items())), {2: 45, 3: 40, 4: 8}, "verify_paths")
chk("1곳뿐인 경로", sum(1 for v in lz if v["dvn_need"] <= 1), 0, "verify_paths")
chk("기본 검증 라이브러리 아닌 경로", sum(1 for v in lz if v["lib_name"] != "ULN302(기본 검증)"), 0, "verify_paths")
dk = sorted({"·".join(ps["targets"][v["owner"]]["tokens"]) for k, v in paths.items() if k.endswith("|delegate") and v["delegate"] and ra.on_curve(v["delegate"])})
chk("위임자가 개인 키 하나", dk, ["BMT", "CAKE", "CARV", "PAXG", "PYBOBO", "PYUSD", "USDG"], "verify_paths + on_curve")
adm_key = {"·".join(t["tokens"]) for a, t in ps["targets"].items() if (ps["settings"].get(a) or {}).get("admin") and ra.on_curve(ps["settings"][a]["admin"])}
chk("위임자 키 하나인데 관리자는 키 아님", sorted(set(dk) - adm_key), ["CAKE", "CARV", "PYBOBO"], "settings admin")
adm_all = sorted({"·".join(t["tokens"]) for a, t in ps["targets"].items() if ((ps["settings"].get(a) or {}).get("admin") or (ps["settings"].get(a) or {}).get("owner")) and ra.on_curve((ps["settings"][a].get("admin") or ps["settings"][a].get("owner")))})
chk("관리자가 개인 키 하나인 브릿지(12-07)", adm_all, ["BMT", "GEOD", "PAXG", "PYUSD", "USDG"], "settings admin/owner")
# 11-30 조사 때 위임자 키 하나 8개(WOO 포함)
paths20 = rps.verify_paths(P20["targets"], P20["verify_meta"], P20["verify"])
dk20 = sorted({"·".join(P20["targets"][v["owner"]]["tokens"]) for k, v in paths20.items() if k.endswith("|delegate") and v["delegate"] and ra.on_curve(v["delegate"])})
chk("11-30 위임자 키 하나(8개, WOO 포함)", dk20, ["BMT", "CAKE", "CARV", "PAXG", "PYBOBO", "PYUSD", "USDG", "WOO"], "program_settings_20261130.json")

# ---------- H. 지난 실행 기록(11-30 조사) ----------
HS = load("squads_history_20261130.json")
hr = HS["rows"]
w = [r["window_sec"] for r in hr if r["window_sec"] is not None]
chk("실행 제안", len(hr), 112, "squads_history rows")
chk("5분 안 실행", sum(1 for x in w if x <= 300), 14, "squads_history")
chk("1분 안", sum(1 for x in w if x <= 60), 10, "squads_history")
chk("가장 짧은 것(초)", min(w), 12, "squads_history")
chk("한 거래로 끝난 것", sum(1 for r in hr if r.get("bundle")), 0, "squads_history")
PS = load("proposals_scan_20261130.json")
chk("지난 기록 조사 대상 멀티시그(proposals_scan)", PS["multisigs"], 25, "proposals_scan_20261130.json")
chk("실행 제안이 있는 멀티시그", len(HS["per_multisig"]), 21, "squads_history per_multisig")

# ---------- I. 메인넷 지연(12-01) ----------
an = load("rt_latency_20261201/analysis.json")
chk("민트 알림 수", an["latency_s"]["전체"]["n"], 2275, "rt_latency_20261201/analysis.json")
chk("중앙값·99%", (round(an["latency_s"]["전체"]["p50"], 1), round(an["latency_s"]["전체"]["p99"], 1)), (0.5, 1.3), "analysis.json")

# ---------- J. 문서 문장 ----------
for doc, ts in {
    "장표": ["12 / 45", "2 / 45", "67개 가운데 25개", "최소 서명이 1명인 토큰은 11개", "11월 30일에는 13개", "Squads 27개와 민트 99개 등 180개",
            "감시 27개 중 24개는 타임락 없음", "112건 중 14건", "가장 짧은 것 12초", "42건", "14건이 들어 있습니다", "12월 1일 45건에서 ZAMA 제안 3건",
            "12건은 미리보기", "금고·배치 34건 중 28건", "승인 4/5", "2026-03-10부터", "약 8초 뒤", "약 2초 뒤", "4/6 → 4/7", "다른 진행 중 제안 2건 무효",
            "다른 진행 중 제안 4건 무효", "Squads 25개의 거래 49건 중 44건", "중앙값 1.5초", "43건은 5초 안", "가장 늦은 것 25초", "토큰 25개는 「미확인」",
            "치명·높음 27건 가운데 19건", "27건 가운데 25건이 공급 증가", "권한 보유자 변경은 2건(USDG·PYUSD)", "33개(Wormhole·LayerZero OFT·Chainlink CCIP)",
            "받기 경로 93개", "2곳 45개, 3곳 40개, 4곳 8개", "1곳뿐인 경로 0개", "BMT, CAKE, CARV, PAXG, PYBOBO, PYUSD, USDG", "7개", "WOO까지 8개",
            "검증 경로 계정 285개", "브릿지 설정 32개", "토큰 33개", "2,275건", "중앙값 0.5초, 99%가 1.3초", "PAXG·PYUSD·USDG", "27건 중 19건"],
    "소개": ["67개 가운데 25개", "180개 계정", "중앙값 0.5초", "Squads 25개의 거래 49건 중 44건", "중앙값 1.5초, 43건은 5초 안, 가장 늦은 것 25초",
            "약 8초 뒤", "약 2초 뒤", "4/6 → 4/7, 다른 진행 중 제안 2건 무효", "높음·중간 제안 42건", "금고·배치 34건 중 28건", "PAXG·PYUSD·USDG"],
    "README": ["180개", "49건 중 44건", "중앙값 1.5초", "45개입니다", "12개, 동결 권한이 살아 있는 토큰은 2개", "1개(USDG)", "1개(BMT)", "Squads 멀티시그 9개",
               "재스캔에서 10개", "토큰 33개(LayerZero OFT 12, Wormhole 토큰 브릿지 11, Wormhole NTT 7, Chainlink CCIP 3)", "27건 가운데 19건",
               "지난 실행 제안 112건", "14건(1분 안 10건, 가장 짧은 것 12초", "설정 32개(LayerZero OFT 22, Wormhole NTT 7, CCIP 풀 3)",
               "계정 382개(그중 감시 대상 설정 것으로 확인한 것 114개, 체인까지 주소를 다시 계산해 확인한 것 104개)", "12-07 기준 5개",
               "검증 경로 계정 285개", "2곳 45개·3곳 40개·4곳 8개", "12-07 기준 7개", "권한 주소 69개는 그대로", "26개에서 25개로", "13개에서 11개로",
               "Squads 25개에서 27개", "37개에서 39개", "176개에서 180개", "거래 번호 2,235개", "진행 중 제안 93건", "148건은 뺌", "42건(높음 13·중간 29)",
               "14건 그대로", "성공 5건·실패 28건·빈 배치 1건", "구성 변경 8건", "그중 7건", "미리보기를 계산한 제안은 12건", "35건은 2초·43건은 5초 안",
               "24.7초(ORCA 발행 권한 Squads, 2026-12-03 22:52)", "12-03 00:35, 12-04 02:03·02:49·06:27·14:08", "민트 계정 알림 2,275건"],
    "자막": ["Squads 27개, 민트 99개 등 180개", "Squads 25개의 거래 49건 중 44건", "중앙값 1.5초", "약 10초", "약 2초 전", "42건 중 12건", "7개", "55건 중 19건", "112건"],
    "대시보드": ["실행 전 제안(Squads) 42건", "받기 경로 93개", "2곳 45개·3곳 40개·4곳 8개", "개인 키 하나인 토큰 7개", "상대 체인 주소 계정 382개"],
}.items():
    for t in ts:
        has(doc, t)

bad = [c for c in checks if not c["ok"]]
out = {"checked_at": datetime.now(KST).isoformat(timespec="seconds"), "basis": S["taken_at"], "n": len(checks), "fail": len(bad), "checks": checks}
(DATA / "review_20261207_numbers.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
print(f"대조 {len(checks)}건, 불일치 {len(bad)}건")
for c in bad:
    print("  ✗", c["check"], "| got", c["got"], "| want", c["want"], "|", c["source"])
