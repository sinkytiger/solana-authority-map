"""12-01 추가분(제안 영향 미리보기·검증자 1곳·메인넷 지연·사업 장) 숫자 검토. 결과: data/review_20261201_numbers.json

원자료에서 다시 계산한 값과 (1) 분석 결과 파일, (2) 발표·README·대시보드·영상 자막의 문장을 대조한다.
지연 통계는 analyze_rt_latency.py를 쓰지 않고 이 파일에서 따로 계산한다.
못 읽으면 멈춤: 원자료 파일이 없거나 대조할 문장을 못 찾으면 그 항목을 실패로 적는다.
  python review_numbers_20261201.py <발표 slides 폴더>
"""
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import read_authorities as _ra

ra_on_curve = _ra.on_curve

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DATA = HERE / "data"
SLIDES = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "발표" / "초안_20261125" / "project" / "slides"
checks = []


def chk(name, got, want, src):
    checks.append({"check": name, "got": got, "want": want, "ok": got == want, "source": src})


def has(name, path, text):
    s = Path(path).read_text(encoding="utf-8")
    checks.append({"check": name, "got": text in s, "want": True, "ok": text in s, "source": str(Path(path).relative_to(ROOT))})


def q(xs, p):  # 선형 보간 분위수(따로 구현)
    xs = sorted(xs)
    k = (len(xs) - 1) * p
    i = int(k)
    j = min(i + 1, len(xs) - 1)
    return xs[i] + (xs[j] - xs[i]) * (k - i)


# A. 메인넷 지연(따로 계산)
rows = [json.loads(x) for x in (DATA / "rt_latency_20261201" / "trace.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
bt = {int(k): v for k, v in json.loads((DATA / "rt_latency_20261201" / "blocktime_cache.json").read_text(encoding="utf-8")).items()}
notes = [r for r in rows if r["ev"] == "note"]
lat = [r["t"] - bt[r["slot"]] for r in notes if r["slot"] in bt]
an = json.loads((DATA / "rt_latency_20261201" / "analysis.json").read_text(encoding="utf-8"))
chk("알림 수", len(notes), an["latency_s"]["전체"]["n"], "trace.jsonl note 줄 / analysis.json")
chk("blockTime 못 읽은 알림", len(notes) - len(lat), 0, "blocktime_cache.json")
for k, p in (("p50", .5), ("p90", .9), ("p99", .99)):
    chk(f"지연 {k}", round(q(lat, p), 3), an["latency_s"]["전체"][k], "따로 계산 / analysis.json")
chk("지연 최대", round(max(lat), 3), an["latency_s"]["전체"]["max"], "따로 계산 / analysis.json")
chk("2초 이내 비율(소수 셋째)", round(sum(x <= 2 for x in lat) / len(lat), 3), round(an["latency_share"]["<=2s"], 3), "따로 계산")
chk("음수 지연 수", sum(x < 0 for x in lat), an["latency_share"]["<0s"], "따로 계산")
lag = [r["head"] - r["slot"] for r in notes if r.get("head") is not None]
chk("슬롯 뒤처짐 최대", max(lag), an["head_lag_slots"]["max"], "따로 계산")
hd = [r["t"] - r["first_t"] for r in rows if r["ev"] == "handled"]
chk("처리 최대(초, 반올림)", round(max(hd)), 106, "따로 계산")
full = [r["t"] - r["t0"] for r in rows if r["ev"] == "full" and r["by"] == "주기"]
chk("주기 비교 최대(초, 소수 첫째)", round(max(full), 1), 21.3, "따로 계산")
hm = lambda t: datetime.fromtimestamp(t).strftime("%H:%M")
chk("측정 창", f"{hm(rows[0]['t'])}~{hm(rows[-1]['t'])}", "08:13~12:12", "trace.jsonl 첫·끝 줄")
chk("측정 시간(시간, 반올림)", round((rows[-1]["t"] - rows[0]["t"]) / 3600), 4, "trace.jsonl")
chk("Squads 알림 수(메인넷 측정 중)", sum(1 for r in notes if r.get("tag") == "squads"), 0, "trace.jsonl")
p50, p99, mx = f"{q(lat, .5):.1f}", f"{q(lat, .99):.1f}", f"{max(lat):.1f}"
chk("반올림 표기", (p50, p99, mx), ("0.5", "1.3", "3.0"), "따로 계산")
has("README 지연 문장", ROOT / "README.md", f"민트 계정 알림 {len(notes):,}건이 블록 시각보다 중앙값 {p50}초, 99%가 {p99}초 안에 왔습니다(가장 늦은 것 {mx}초)")
has("README 106초", ROOT / "README.md", "106초까지 기다렸습니다")
has("발표 live 지연", SLIDES / "live.html", f"민트 계정 웹소켓 알림은 블록 시각보다 중앙값 {p50}초, 99%가 {p99}초 안에 도착했다")
has("발표 live 자료", SLIDES / "live.html", f"민트 알림 {len(notes):,}건")
has("발표 prewarn 메모 지연", SLIDES / "prewarn.html", f"민트 알림은 블록보다 중앙값 {p50}초")
has("대시보드 지연 문장", ROOT / "대시보드" / "index.html", f"민트 계정 알림 {len(notes):,}건이 블록 시각보다 중앙값 {p50}초, 99%는 {p99}초 안에")

# B. devnet 12-01 장면
R6 = DATA / "realtime_20261201"
bts = json.loads((R6 / "block_times.json").read_text(encoding="utf-8"))
log6 = (R6 / "monitor.log").read_text(encoding="utf-8").splitlines()
sec = lambda t: int(t[:2]) * 3600 + int(t[3:5]) * 60 + int(t[6:8])


def first(t0, pat):
    for ln in log6:
        m = re.match(r"2026-12-01T(\d\d:\d\d:\d\d)\+09:00 (.*)", ln)
        if m and sec(m.group(1)) >= sec(t0) and re.search(pat, m.group(2)):
            return m.group(1)


lags = {f: sec(first(bts[f]["block_time"], pat)) - sec(bts[f]["block_time"]) for f, pat in
        (("01_to_squads.txt", "비교 완료"), ("02_propose.txt", "실시간 비교"), ("03_approve1.txt", "실시간 비교"),
         ("04_approve2.txt", "실시간 비교"), ("05_execute.txt", "비교 완료"), ("06_back.txt", "비교 완료"))}
chk("devnet 블록부터 감시 기록(초)", lags, {"01_to_squads.txt": 4, "02_propose.txt": 7, "03_approve1.txt": 4, "04_approve2.txt": 7,
                                     "05_execute.txt": 5, "06_back.txt": 3}, "block_times.json / monitor.log")
chk("치명 사전 경보 줄(2명 → 1명)", sum(1 for x in log6 if x.startswith("[치명]") and "실행되면 최소 서명 DEMO 2명 → 1명" in x), 2, "monitor.log")
has("발표 prewarn 카드 7초", SLIDES / "prewarn.html", "7초 뒤 「최소 서명 2명 → 1명」 치명 사전 경보")
has("README devnet 7초", ROOT / "README.md", "체인에 오른 지 7초 뒤 「실행되면 최소 서명 DEMO 2명 → 1명」")

# C. 메인넷 미리보기
ic = json.loads((DATA / "impact_check_20261201.json").read_text(encoding="utf-8"))
home = [x for x in ic["live_preview"] if any(r["symbol"] == "HOME" for r in x["rows"])]
chk("미리보기 대상 제안 수", len(ic["live_preview"]), 15, "impact_check_20261201.json(읽는 범위를 1번부터로 넓힌 뒤, CHZ #26 더해짐)")
chk("HOME 앞뒤", [(r["before"], r["after"]) for x in home for r in x["rows"] if r["symbol"] == "HOME"], [(5, 4)], "impact_check")
chk("HOME 구성 변화", "구성 Squads 5/8 → Squads 4/7" in home[0]["impact"], True, "impact_check")
chk("최소 서명이 바뀌는 메인넷 제안", sum(1 for x in ic["live_preview"] for r in x["rows"] if r["before"] != r["after"]), 4, "impact_check")
soon = [(x["index"], [(r["before"], r["after"]) for r in x["rows"] if r["symbol"] == "SOON"]) for x in ic["live_preview"] if any(r["symbol"] == "SOON" for r in x["rows"])]
chk("SOON 미리보기(제안 번호, 앞뒤)", soon, [(6, [(3, 1)]), (7, [(3, 1)]), (8, [(3, 1)])], "impact_check")
st = json.loads((DATA / "monitor_state.json").read_text(encoding="utf-8"))
sq = st["proposals"]["H3vvWhKW6xPn9JVg8HMGPduSwciWRRadFTFjkUFAibud"]["items"]
eff = {i: sorted((e["t"], e.get("new")) for e in sq[i]["effects"]) for i in ("6", "7", "8")}
new_keys = {e[1] for v in eff.values() for e in v}
chk("SOON 제안 내용(위임자·관리자 → 같은 개인 키)", ([sorted(t for t, _ in v) for v in eff.values()], len(new_keys), all(ra_on_curve(k) for k in new_keys)),
    ([["lz_delegate", "oft_admin"]] * 3, 1, True), "monitor_state.json effects")
chk("SOON 제안 상태(투표 중, 승인 0, 거부 1, 시작일)", sorted({(sq[i]["status"], sq[i]["approved"], sq[i]["rejected"], datetime.fromtimestamp(sq[i]["status_ts"]).strftime("%Y-%m-%d")) for i in ("6", "7", "8")}),
    [("Active", 0, 1, "2025-12-30")], "monitor_state.json")
chk("SOON 위임자 명령 계정 순서(state)", [[e.get("acct_ok") for e in sq[i]["effects"] if e["t"] == "lz_delegate"] for i in ("6", "7", "8")], [[False]] * 3,
    "monitor_state.json effects(read_proposals.lz_delegate_accounts)")
chk("SOON 미리보기 실패 표시·치명 아님", [(x["index"], x["will_fail"], x["critical"]) for x in ic["live_preview"] if any(r["symbol"] == "SOON" for r in x["rows"])],
    [(6, True, False), (7, True, False), (8, True, False)], "impact_check")
chk("미리보기 치명 제안 수(메인넷 진행 중)", sum(1 for x in ic["live_preview"] if x["critical"]), 0, "impact_check")
has("발표 prewarn 메모 SOON", SLIDES / "prewarn.html", "제안 3건이 승인 0, 만든 사람의 거부 1인 채로 남아 있습니다. 내용대로면 SOON의 최소 서명이 3명에서 1명이지만, "
    "위임자 명령의 계정 순서가 달라 이대로는 실행이 실패합니다(메인넷 모의 실행으로 확인)")
has("대시보드 SOON 줄", ROOT / "대시보드" / "index.html", "내용대로라면 최소 서명 SOON 3명 → 1명 (위임자 변경 명령의 계정 목록이 LayerZero 엔드포인트가 받는 순서와 달라")
_dash = (ROOT / "대시보드" / "index.html").read_text(encoding="utf-8")
_props = _dash[_dash.index("실행 전 제안(Squads)"):]
_props = _props[:_props.index("</tbody>")]
chk("대시보드 실행 전 제안 등급(높음, 중간)", (_props.count('">높음<'), _props.count('">중간<'), _props.count('">치명<')), (16, 29, 0), "대시보드 index.html(읽는 범위 넓힌 뒤)")
chk("대시보드 SOON 상태 칸 거부", _props.count("승인 0/3 · 거부 1"), 4, "대시보드 index.html(SOON #5~#8)")
# 체인 다시 읽기(2026-12-01 감사): 같은 변경 #9 실행, 지금 관리자·위임자. 못 읽으면 멈춤
import base64  # noqa: E402
import read_proposals as _rp  # noqa: E402
_ms, _store = "H3vvWhKW6xPn9JVg8HMGPduSwciWRRadFTFjkUFAibud", "HizhG4ReokRRjtGe16yD5J5nVbZiZ3BZG5X3HnVxCdXN"
_reg = _rp.lz_delegate_accounts(_store)[2]
_acc = _ra.get_accounts([_rp.proposal_pda(_ms, 9), _rp.tx_pda(_ms, 9), _store, _reg], "base64")
if any(_acc.get(a) is None for a in (_rp.proposal_pda(_ms, 9), _rp.tx_pda(_ms, 9), _store, _reg)):
    sys.exit("SOON 체인 계정을 못 읽음 → 멈춤")
_p9 = _rp.decode_proposal(base64.b64decode(_acc[_rp.proposal_pda(_ms, 9)]["data"][0]))
_t9 = _rp.decode_transaction(base64.b64decode(_acc[_rp.tx_pda(_ms, 9)]["data"][0]))
_e9 = _rp.effects(_t9, _rp.resolve_keys(_t9["message"], {}), {"oapps": {_store: "SOON"}})
chk("SOON #9(같은 변경) 실행·승인·시각·계정 순서", (_p9["status"], len(_p9["approved"]), datetime.fromtimestamp(_p9["status_ts"]).strftime("%Y-%m-%d %H:%M"),
                                       [e.get("acct_ok") for e in _e9 if e["t"] == "lz_delegate"]),
    ("Executed", 3, "2026-01-04 22:37", [True]), "메인넷 Squads 제안 #9")
_vault = "Au79Zagcxq7gvZVZYLwiqf5EEj5fd99W4pNYkgfejqLP"
_sb, _rb = (base64.b64decode(_acc[a]["data"][0]) for a in (_store, _reg))
chk("SOON 지금 OFT 관리자·위임자 = Squads 금고", (_ra.b58encode(_sb[122:154]), _ra.b58encode(_rb[8:40])), (_vault, _vault), "메인넷 OFTStore·OApp 등록 계정")
chk("SOON 금고 = H3vv 멀티시그 금고 0", _rp.pda([b"multisig", _ra.b58decode(_ms), b"vault", bytes([0])]), _vault, "Squads 금고 PDA")
st = json.loads((DATA / "monitor_state.json").read_text(encoding="utf-8"))
h5 = st["proposals"]["8yzfALr4rnNxVtmy26Up538EQEon7s9qTbareCUv465k"]["items"]["5"]
chk("HOME 제안 상태·승인·투표 시작일", (h5["status"], h5["approved"], datetime.fromtimestamp(h5["status_ts"]).strftime("%Y-%m-%d")), ("Active", 4, "2026-03-10"), "monitor_state.json")
has("발표 prewarn 메모 HOME", SLIDES / "prewarn.html", "HOME 발행 권한을 쥔 프로그램의 업그레이드 권한 Squads에 2026-03-10부터 투표 중이고 지금 승인 4/5인 구성 변경 제안이 있는데, 실행되면 HOME의 최소 서명이 5명에서 4명이 됩니다")

# D. 받기 검증자 해독 대조
u = ic["uln_decode"]
chk("받기 검증자 설정 해독", (u["proposals"], u["decoded"], u["need_none_default"], u["compared"], u["mismatch"]), (11, 11, 4, 5, 0), "impact_check")
has("발표 verify 해독", SLIDES / "verify.html", "받기 검증자 설정 제안 11건 해독(체인과 비교한 5건 불일치 0)")

# E. 사업 크기
lc = json.loads((DATA / "listing_chains_20261201.json").read_text(encoding="utf-8"))
mints = json.loads((DATA / "mints.json").read_text(encoding="utf-8"))
chk("상장 종목(CoinGecko 연결)", lc["coin_ids_union"], 493, "listing_chains_20261201.json")
chk("솔라나 주소(SOL 자체 포함) / 토큰", (lc["counts"]["solana"], len(mints)), (100, 99), "listing_chains / mints.json")
chk("EVM·이더리움", (lc["counts"]["evm_any"], lc["counts"]["ethereum"]), (367, 284), "listing_chains")
has("발표 biz 크기", SLIDES / "biz.html", "업비트·빗썸 상장 중 CoinGecko로 연결된 493종목 가운데 지금은 솔라나 토큰 99개. EVM 주소가 있는 종목은 367개(이더리움 284개)")
has("발표 biz DAXA", SLIDES / "biz.html", "5대 원화마켓 거래소(DAXA 회원 5곳)")

# F. 시험 수
t = subprocess.run([sys.executable, "-m", "unittest", "test_monitor"], cwd=HERE, capture_output=True, text=True, encoding="utf-8", errors="replace")
n = int(re.search(r"Ran (\d+) tests", t.stderr).group(1)) if "OK" in t.stderr else -1
chk("시험 수(모두 통과)", n, 130, "python -m unittest test_monitor(비밀값 가림 5개는 다른 작업, OFT 관리자 2개·SOON 감사 2개·실행 가능성 7개·감사 반영 2개·서버 다시 붙기 1개·라이브 상태 2개 추가)")
has("발표 verify 시험 수", SLIDES / "verify.html", f"감시 규칙 시험 {n}개 통과")

# G. 대기 제안 수와 영상
import build_dashboard as bd  # noqa: E402
chk("진행 중 높음·중간 제안(대시보드 표)", int(re.search(r"실행 전 제안\(Squads\) (\d+)건", (ROOT / "대시보드" / "index.html").read_text(encoding="utf-8")).group(1)), 45, "대시보드 index.html(읽는 범위 넓힌 뒤)")
srt = (ROOT / "발표" / "영상_20261130" / "권한지도_데모_자막판_20261130_v8.srt").read_text(encoding="utf-8")
for s in (f"민트 계정 알림 {len(notes):,}건이 블록보다 중앙값 {p50}초, 99%는 {p99}초 안에", "7초 뒤 감시가 제안을 풀고, 실행되면 최소 서명이 2명에서 1명이 된다고",
          "최소 서명이 5명에서 4명이 됩니다", "높음·중간 제안 45건 중 15건은 실행 뒤 최소 서명을 계산하고", "3초 뒤 「사전 경보 없이 실행됨」을, 6초 뒤",
          "SOON 제안 3건은 내용대로면 최소 서명 3명 → 1명이지만, 모의 실행에서 실패해 치명으로 올리지 않습니다",
          "권한 이전은 4초, 50% 추가 발행은 14초", "12월 2일 새벽에는 메인넷 Squads 제안 1건을 블록 2초 뒤 받아, 5초 뒤 사전 경보로 남겼습니다"):
    checks.append({"check": f"영상 자막: {s[:20]}…", "got": s in srt, "want": True, "ok": s in srt, "source": "v8.srt"})
last = re.findall(r"(\d\d):(\d\d):(\d\d),\d+\n", srt)[-1]
chk("영상 길이 3분 이내", int(last[1]) * 60 + int(last[2]) <= 180, True, "v8.srt 마지막 시각")

# H. 감사 반영분(12-01 오후)
go = [r for r in rows if r["ev"] == "handled" and r["go"]]
rtf = [r for r in rows if r["ev"] == "full" and r["by"] == "실시간"]
b2f = []
for g in go:
    ns = [n for n in notes if g["first_t"] - 0.01 <= n["t"] <= g["t"] and n["slot"] in bt]
    fl = next(x for x in rtf if x["t0"] >= g["t"] - 0.5)
    b2f.append(round(fl["t"] - min(bt[n["slot"]] for n in ns)))
chk("실시간이 부른 비교: 블록부터 기록까지(초)", b2f, [17, 17], "trace.jsonl / blocktime_cache")
has("발표 live 17초", SLIDES / "live.html", "바뀐 것을 비교해 기록하기까지는 블록부터 약 17초였다(실시간 알림이 부른 비교 2건)")
chk("오래 기다린 묶음(30초 넘음, 초)", sorted(round(x) for x in hd if x > 30), [73, 86, 106], "trace.jsonl handled")
has("개선 문서 73·86·106", ROOT / "조사" / "개선_20261201_미리보기_지연.md", "73·86·106초")
chk("주기 비교 최소·중앙값(초)", (round(min(full)), round(q(full, .5))), (12, 15), "trace.jsonl full")
has("요약 12~21초", DATA / "rt_latency_20261201" / "요약.md", "전체 비교(약 12~21초, 중앙값 15초)")
S11 = (DATA / "realtime_20261130" / "요약.md").read_text(encoding="utf-8")
log11 = (DATA / "realtime_20261130" / "monitor.log").read_text(encoding="utf-8").splitlines()
log11b = (DATA / "realtime_20261130" / "rt2_monitor.log").read_text(encoding="utf-8").splitlines()
blk = lambda sc: re.search(r"\| " + re.escape(sc) + r"[^|]*\| (\d\d:\d\d:\d\d) \|", S11).group(1)


def first11(log, t0, pat):
    for ln in log:
        m = re.match(r"2026-11-30T(\d\d:\d\d:\d\d)\+09:00 (.*)", ln)
        if m and sec(m.group(1)) >= sec(t0) and re.search(pat, m.group(2)):
            return m.group(1)


bb = lambda log, sc, pat: sec(first11(log, blk(sc), pat)) - sec(blk(sc))
chk("11-30 블록 기준(한 거래 경보·권한, 권한 이전, 50% 발행, 제안, 승인 완료)",
    (bb(log11, "한 거래로 만들기·승인 2명·실행(#6)", "실시간 비교"), bb(log11, "한 거래로 만들기·승인 2명·실행(#6)", "비교 완료"),
     bb(log11b, "발행 권한 A(3/5) → B(1/5)", "비교 완료"), bb(log11b, "공급 50% 추가 발행", "비교 완료"),
     bb(log11, "제안 올리기(#4)", "실시간 비교"), bb(log11, "승인 2명(승인 완료)", "실시간 비교")), (3, 6, 4, 14, 3, 3), "realtime_20261130 요약.md 블록 시각 / 로그")
has("발표 prewarn 한 거래 3초", SLIDES / "prewarn.html", "한 거래로 묶으면 3초 뒤 「사전 경보 없이 실행됨」")
has("devnet 요약 11-30 3초", DATA / "realtime_20261201" / "요약.md", "블록 시각 기준으로 11-30에는 3초(제안·승인 완료)였고 이번에는 7초다")
import read_program_settings as rps  # noqa: E402
ps = bd.STATE["prog_settings"]
P = rps.verify_paths(ps["targets"], ps["verify_meta"], ps["verify"])
req1 = [(c["tokens"], c["chain"], c["dvn_need"]) for k, c in P.items() if not k.endswith("|delegate") and c.get("uln") and len(c["uln"].get("required_dvns", [])) == 1]
chk("필수 검증자 1곳 경로", req1, [(["ZAMA"], "이더리움", 3)], "monitor_state 검증 경로")
chk("필요 검증자 1곳 경로 수", sum(1 for k, c in P.items() if not k.endswith("|delegate") and c.get("uln") and c["dvn_need"] == 1), 0, "monitor_state 검증 경로")
DT = re.search(r"메인넷 마지막 비교 <time datetime=\"[^\"]*\">(\d{4}-\d\d-\d\d \d\d:\d\d)</time>", (ROOT / "대시보드" / "index.html").read_text(encoding="utf-8")).group(1)
has("발표 prewarn 기준 시각(대시보드 비교 시각)", SLIDES / "prewarn.html", f"{int(DT[5:7])}월 {int(DT[8:10])}일 {int(DT[11:13])}시 {int(DT[14:16])}분 비교 기준 45건입니다")
has("README 기준 시각(대시보드 비교 시각)", ROOT / "README.md", f"2026-12-01 {DT[11:16]} 비교 기준 진행 중 제안은 95건이고")
has("README 실패 제안 문장", ROOT / "README.md", "(OFT 위임자 명령의 계정 순서가 틀린 SOON 3건, 무효 제안, Squads 실행 검사 거부)은 그 이유를 적고 치명으로 올리지 않습니다")
has("발표 limits 모의 실행", SLIDES / "limits.html", "성공 여부는 Squads 밖 모의 실행(근사)으로 본다")
srt_t = re.search(r"(\d+)월 (\d+)일 (\d+)시 (\d+)분 기준 높음·중간 제안", srt)
chk("영상 v8 기준 시각 = 대시보드 비교 시각", srt_t and f"{int(srt_t.group(3)):02d}:{int(srt_t.group(4)):02d}", DT[11:16], "v8.srt / 대시보드")

# I. 실행 가능성(12-01 저녁): 모의 실행·Squads 실행 검사·무효 제안, SOON 키 하나 기간, devnet 대조
import base64  # noqa: E402
import urllib.request  # noqa: E402
EX = json.loads((DATA / "exec_check_20261201.json").read_text(encoding="utf-8"))
ST = json.loads((DATA / "monitor_state.json").read_text(encoding="utf-8"))
xr = EX["rows"]
chk("실행 가능성 대상(실행될 수 있는 높음·중간)", len(xr), 45, "exec_check_20261201.json")
RDX = EX["read"]
chk("읽은 범위(거래 번호 합, 무효라 뺀 수, 진행 중 전체, 무효지만 실행 가능)", (RDX["tx_index_sum"], RDX["dead"], RDX["pending_all"], RDX["stale_exec"]),
    (2201, 146, 95, 14), "exec_check read")
chk("높음·중간", (sum(x["level"] == "높음" for x in xr), sum(x["level"] == "중간" for x in xr)), (16, 29), "exec_check")
OLD18 = {"2BKH1G#10", "8yzfAL#5", "BGia6c#315", "BQsDWk#100", "BQsDWk#101", "BQsDWk#102", "Bins1K#278", "F7itfP#21", "F7itfP#22", "F7itfP#23", "GPuMML#59", "H3vvWh#5", "H3vvWh#6", "H3vvWh#7", "H3vvWh#8", "HB3boZ#3", "HB3boZ#4", "HB3boZ#5"}
_live = {f'{x["multisig"][:6]}#{x["index"]}': x for x in xr if not x["stale"]}
chk("무효 아닌 것·전에 읽던 18건이 모두 들어 있음·새로 찾은 것(높음)", (len(_live), OLD18 <= set(_live), len(set(_live) - OLD18),
                                                       sorted(k for k in set(_live) - OLD18 if _live[k]["level"] == "높음")),
    (31, True, 13, ["7dmYoo#26"]), "exec_check / 12-01 16:58 감시 목록")
_c26 = _live["7dmYoo#26"]
_s26 = ST["proposals"][_c26["multisig"]]["items"]["26"]
chk("CHZ #26(승인, 승인 기준, 시작일, 필요 검증자, 모의 실행)", (_c26["approved"], (ST["squads"][_c26["multisig"]] or {}).get("threshold"),
                                                     datetime.fromtimestamp(_s26["status_ts"]).strftime("%Y-%m-%d"),
                                                     [e.get("need") for e in _s26["effects"] if e["t"] == "lz_recv_uln"], _c26["sim"]["ok"]),
    (1, 2, "2026-07-10", [2], True), "exec_check / monitor_state")
chk("무효지만 실행 가능 14건의 모의 실행 실패 수", sum(1 for x in xr if x["stale"] and x["sim"]["ok"] is False), 14, "exec_check")
chk("종류(금고·구성·배치)", (sum(x["kind"] == "vault" for x in xr), sum(x["kind"] == "config" for x in xr), sum(x["kind"] == "batch" for x in xr)),
    (20, 11, 14), "exec_check")
sims = [x for x in xr if x["kind"] != "config"]
chk("모의 실행 성공·실패·못 함", (sum(x["sim"]["ok"] is True for x in sims), sum(x["sim"]["ok"] is False for x in sims), sum(x["sim"]["ok"] is None for x in sims)),
    (5, 28, 1), "exec_check")
fails = sorted((x["multisig"][:6], x["index"], x["sim"]["err"]) for x in sims if x["sim"]["ok"] is False)
chk("실패 제안과 오류(이름 붙인 5건)", [f for f in fails if f[0] in ("2BKH1G", "H3vvWh")], [("2BKH1G", 10, "명령 1번째 Custom 2006(ConstraintSeeds, 계정 peer)"),
                              ("H3vvWh", 5, "명령 1번째 Custom 0(만들 계정이 이미 있음)"),
                              ("H3vvWh", 6, "명령 1번째 Custom 2012(ConstraintAddress)"), ("H3vvWh", 7, "명령 1번째 Custom 2012(ConstraintAddress)"),
                              ("H3vvWh", 8, "명령 1번째 Custom 2012(ConstraintAddress)")], "exec_check")
cfgs = [x for x in xr if x["kind"] == "config"]
chk("구성 변경 Squads 실행 검사 통과", sum(1 for x in cfgs if x["check"] == []), 11, "exec_check")
# 감시 상태(16:58 감시 주기)가 따로 낸 결과와 같은지
same = sum(1 for x in xr for it in [ST["proposals"][x["multisig"]]["items"][str(x["index"])]]
           if (x["kind"] == "config" and it.get("check") == x["check"]) or (x["kind"] != "config" and (it.get("sim") or {}).get("ok") == x["sim"]["ok"]
                                                                            and (it.get("sim") or {}).get("err") == x["sim"]["err"]))
chk("감시 주기 결과와 같은 제안 수", same, 45, "monitor_state.json / exec_check")
# 무효로 만드는 건수: 이 파일에서 따로 센다(Squads v4: 구성원·기준·타임락 변경 → 그때까지 만든 제안 무효. 승인된 금고·배치는 실행 가능)
inv = {}
for ms, v in ST["proposals"].items():
    pend = {int(i): it for i, it in v["items"].items() if it["status"] in ("Draft", "Active", "Approved", "Executing") and not it.get("stale")}
    for i, it in pend.items():
        ops = {a["op"] for ef in it.get("effects") or [] if ef["t"] == "squads" for a in ef["actions"]}
        if it["kind"] == "config" and ops & {"add", "remove", "threshold", "timelock"} and it["level"] in ("치명", "높음", "중간"):
            inv[f"{ms[:6]}#{i}"] = sum(1 for j, o in pend.items() if j != i and (o["kind"] == "config" or o["status"] != "Approved"))
chk("다른 제안을 무효로 만드는 구성 변경 수·건수 분포", (sum(1 for n in inv.values() if n), sorted(inv.values())),
    (10, [0, 1, 2, 2, 2, 2, 2, 2, 3, 3, 3]), "monitor_state.json(따로 셈)")
chk("무효로 만드는 건수 = exec_check", dict(sorted(inv.items())), dict(sorted((f'{x["multisig"][:6]}#{x["index"]}', x["others_invalidated"]) for x in cfgs)), "따로 셈 / exec_check")
# CPOOL #10: peer 자리에 금고 주소(체인을 다시 읽어 따로 해독, 못 읽으면 멈춤)
_cms, _ci = "2BKH1GkYDFpW573cqzdUe2YZbGpFEPVXmPsT1FYQPMcj", 10
_ca = _rp.tx_pda(_cms, _ci)
_cacc = _ra.get_accounts([_ca], "base64")
if not _cacc.get(_ca):
    sys.exit("CPOOL #10 거래 계정을 못 읽음 → 멈춤")
_ct = _rp.decode_transaction(base64.b64decode(_cacc[_ca]["data"][0]))
_ck = _ct["message"]["keys"]
_cix = _ct["message"]["instructions"][0]
_eid = int.from_bytes(bytes(_cix["data"])[8:12], "little")
_store = _ck[_cix["accts"][2]]
_want = _rp.find_pda([b"Peer", _ra.b58decode(_store), _eid.to_bytes(4, "big")], _ck[_cix["prog"]])
chk("CPOOL #10 peer 자리 = 금고(첫 서명자), 맞는 peer와 다름", (_ck[_cix["accts"][1]] == _ck[0], _ck[_cix["accts"][1]] != _want, _eid),
    (True, True, 30101), "메인넷 거래 계정 따로 해독(eid 30101 = " + str(rps.chain_maps()[0].get(30101)) + ")")
# SOON 키 하나 기간(체인 이력 결과 파일 + 명령의 eid는 다시 읽음)
SK = json.loads((DATA / "soon_key_20261201.json").read_text(encoding="utf-8"))
chk("SOON 키로 넘김·되돌림·초", (SK["handed_to_key"], SK["returned_to_vault"], SK["single_key_seconds"]), ("2026-01-04 22:37:34", "2026-01-05 17:02:49", 66315),
    "soon_key_20261201.json")
chk("SOON 키 기간(시간·분)", divmod(SK["single_key_seconds"] // 60, 60), (18, 25), "따로 계산")
kt = [t for t in SK["key_history"] if t["signers"][0] == SK["key"]]
_EP = _rp.LZ_ENDPOINT
eids = []
for t in kt:
    tx = _ra.rpc("getTransaction", [t["sig"], {"encoding": "json", "maxSupportedTransactionVersion": 1, "commitment": "confirmed"}])
    if not tx:
        sys.exit(f"SOON 키 거래를 못 읽음 {t['sig'][:8]} → 멈춤")
    m = tx["transaction"]["message"]
    la = tx["meta"].get("loadedAddresses") or {}
    keys = m["accountKeys"] + la.get("writable", []) + la.get("readonly", [])
    e = set()
    for ix in m["instructions"]:
        d = _ra.b58decode(ix["data"])
        if keys[ix["programIdIndex"]] == _EP:
            e.add(int.from_bytes(d[40:44], "little"))
        elif d[:8] == _rp.disc("global", "set_peer_config"):
            e.add(int.from_bytes(d[8:12], "little"))
    eids.append(sorted(e))
chk("SOON 키가 보낸 거래(경로 설정·되돌림)", (len(kt), sum(1 for e in eids if e == [30367]), sum(1 for e in eids if not e)), (8, 7, 1), "메인넷 거래 다시 읽음")
chk("eid 30367 이름", rps.chain_maps()[0].get(30367), "hyperliquid", "lz_eids_20261130.json")
# devnet 대조
DV = json.loads((DATA / "sim_devnet_20261201.json").read_text(encoding="utf-8"))
_wb = json.loads((HERE / "demo" / "watch.json").read_text(encoding="utf-8"))["multisig_b"]
chk("devnet: 승인 전 모의 실행 성공·대조 일치·실제 실행 = B·실행 뒤 다시 모의 실행 실패·되돌림",
    (DV["before_exec"]["sim"]["ok"], DV["before_exec"]["sim"]["post"], DV["actual_after_exec"] == _wb, DV["after_exec_resim"]["ok"], DV["restored"]),
    (True, {"checked": 1, "same": 1, "diff": []}, True, False, True), "sim_devnet_20261201.json / demo/watch.json")
# Squads v4 원문(커밋 고정, 못 읽으면 멈춤)
SQ_RAW = "https://raw.githubusercontent.com/Squads-Protocol/v4/3a39735d0c56249bf2ce4b16b3229d7be87ad55f/programs/squads_multisig_program/src/"


def src(path):
    try:
        return urllib.request.urlopen(urllib.request.Request(SQ_RAW + path, headers={"User-Agent": "review-script"}), timeout=30).read().decode("utf-8")
    except Exception as ex:
        sys.exit(f"Squads 원문을 못 읽음({path}): {ex} → 멈춤")


_msrc, _csrc, _vsrc, _pv = src("state/multisig.rs"), src("instructions/config_transaction_execute.rs"), src("instructions/vault_transaction_execute.rs"), src("instructions/proposal_vote.rs")
chk("Squads 원문 근거 문구", ("MAX_TIME_LOCK: u32 = 3 * 30 * 24 * 60 * 60" in _msrc, "Stale config transaction proposals CANNOT be executed even if approved" in _csrc,
                          "hence no check for staleness here" in _vsrc, "CANNOT approve or reject a stale proposal" in _pv,
                          _csrc.count("multisig.invalidate_prior_transactions();"), "multisig.invariant()?;" in _csrc),
    (True, True, True, True, 4, True), "Squads v4 3a39735 원문")
RD = (ROOT / "README.md").read_text(encoding="utf-8")
for s_ in ("금고·배치 34건 가운데 모의 실행 성공 5건, 실패 28건, 돌릴 명령이 없는 빈 배치 1건",
           "SOON 4건(OFT 위임자 명령의 계정 순서 3건, 만들 계정이 이미 있는 검증 설정 준비 1건)과 CPOOL 1건",
           "구성 변경 11건은 Squads 실행 검사를 모두 통과했고, 그중 10건은 실행되면 같은 Squads의 다른 진행 중 제안 1~3건의 승인·실행을 막습니다",
           "감시 Squads 25개의 거래 번호 2,201개를 1번부터 모두 읽습니다", "높음·중간은 45건(높음 16·중간 29)", "무효라 승인·실행될 수 없는 146건은 뺌",
           "그중 14건은 무효가 되기 전에 승인 완료돼", "31건은 무효가 아닙니다", "전에 놓친 것은 무효가 아닌 13건(높음 1건", "2026-07-10부터 승인 1/2",
           "무효지만 실행할 수 있는 14건은 모두 지금 상태로는 실패합니다", "devnet 시험 1건(발행 권한 이전)에서는",
           "2026-01-04 22:37 Squads 제안 #9로 키 하나(Ae8HGs…)에 넘어갔다가, 그 키가 2026-01-05 17:02 스스로", "(약 18시간 25분)",
           "LayerZero eid 30367(hyperliquid) 경로 설정 거래 7건", f"실행 가능성({DT[11:16]} 비교", "Squads v4 원문(main 3a39735)"):
    has(f"README: {s_[:24]}…", ROOT / "README.md", s_)
for s_ in ("2026-01-04 22시 37분 다른 제안으로 실행됐고, 그 키가 다음 날 17시 2분", "약 18시간 동안 권한 지도 기준 SOON의 최소 서명이 1명",
           "무효가 되기 전에 승인 완료돼 지금도 실행할 수 있는 14건", "처음에는 최근 번호만 읽어 18건이었는데", "계산할 수 있는 변경이 든 15건은 미리보기를 계산",
           "금고·배치 34건 중 28건은 지금 상태로 모의 실행하면 실패합니다(Squads를 거치지 않은 근사)", "devnet 시험 1건(발행 권한 이전)에서는"):
    has(f"발표 prewarn: {s_[:20]}…", SLIDES / "prewarn.html", s_)
_dash = (ROOT / "대시보드" / "index.html").read_text(encoding="utf-8")
chk("대시보드 실행 가능성 줄(모의 실행·실행 검사·무효로 만듦·무효지만 실행 가능)", (_dash.count(f"모의 실행({DT[5:7]}-{DT[8:10]} "), _dash.count("Squads 실행 검사 통과"),
                                                len(re.findall(r"실행되면 같은 Squads의 다른 진행 중 제안 \d+건이 무효", _dash)), _dash.count("무효 표시지만 무효가 되기 전에 승인 완료돼 실행할 수 있음")),
    (33, 11, 10, 14), "대시보드 index.html(표 줄만)")

# J. 메인넷 Squads 실시간 포착 1건(2026-12-02 01:08): 기록 파일·체인에서 다시 계산(못 읽으면 멈춤)
SQM = json.loads((DATA / "rt_latency_20261201b" / "squads_mainnet_20261202.json").read_text(encoding="utf-8"))
_tx = _ra.rpc("getTransaction", [SQM["sig"], {"encoding": "json", "maxSupportedTransactionVersion": 1, "commitment": "confirmed"}])
if not _tx:
    sys.exit("Squads 포착 거래를 못 읽음 → 멈춤")
_tr = [json.loads(x) for x in (DATA / "rt_latency_20261201b" / "trace.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
_nt = [r for r in _tr if r.get("ev") == "note" and r.get("sig") == SQM["sig"]]
if len(_nt) != 1:
    sys.exit(f"trace에서 포착 알림을 {len(_nt)}건 찾음 → 멈춤")
_ml = (DATA / "monitor_loop.log").read_text(encoding="utf-8").splitlines()
_lg = next((x for x in _ml if x.startswith("2026-12-02T01:08:39+09:00 실시간 비교: 사건 1건")), None)
_i = _ml.index(_lg) if _lg else -1
chk("Squads 포착: 거래 성공·슬롯·블록 시각", (_tx["meta"]["err"] is None, _tx["slot"], _tx["blockTime"]), (True, SQM["slot"], SQM["block_time"]), "메인넷 getTransaction / squads_mainnet_20261202.json")
chk("Squads 포착: 알림 = 블록 뒤 초(소수 둘째)", round(_nt[0]["t"] - _tx["blockTime"], 2), SQM["note_after_block_s"], "trace.jsonl note / 체인 블록 시각")
chk("Squads 포착: 기록 = 블록 뒤 초", (_lg is not None, round(datetime(2026, 12, 2, 1, 8, 39).timestamp() - _tx["blockTime"])), (True, SQM["logged_after_block_s"]), "monitor_loop.log / 체인 블록 시각")
chk("Squads 포착: 기록 줄 다음이 제안 #192 사전 경보(정보)", _i >= 0 and _ml[_i + 1].startswith("[정보]") and f"사전 경보: Squads 제안 #{SQM['proposal']} 투표 중(승인 0/3)" in _ml[_i + 1], True, "monitor_loop.log")
chk("Squads 포착: 실시간 줄의 거래·Squads 명령", any(SQM["sig"][:8] in x and "VaultTransactionCreate, ProposalCreate" in x for x in _ml), True, "monitor_loop.log")
for s_ in ("메인넷 Squads 제안 1건은 블록 2초 뒤 알림을 받아 5초 뒤 사전 경보로 기록)", "감시는 블록(01:08:34) 2.1초 뒤 알림을 받아 블록 5초 뒤 「사전 경보」를 기록했습니다(1건뿐이고"):
    has(f"README Squads 포착: {s_[:20]}…", ROOT / "README.md", s_)
has("발표 prewarn Squads 포착", SLIDES / "prewarn.html", "12월 2일 새벽 HNT 프로그램 업그레이드 권한 Squads에 올라온 제안 1건을 블록 2초 뒤 받아 5초 뒤 사전 경보로 남겼습니다")
chk("대시보드 방법 문장(Squads 포착)", "블록 2.1초 뒤 알림을 받아 5초 뒤 사전 경보를 기록했다" in bd.squads_mainnet_text(), True, "build_dashboard.squads_mainnet_text")

vtxt = (SLIDES / "verify.html").read_text(encoding="utf-8")
mm = re.search(r"(\d+)건\(12/2\)", vtxt)
checks.append({"check": "발표 verify의 12/2 숫자 건수 = 이 검토 건수", "got": int(mm.group(1)) if mm else None, "want": len(checks) + 1,
               "ok": bool(mm) and int(mm.group(1)) == len(checks) + 1, "source": "verify.html / 이 파일"})
bad = [c for c in checks if not c["ok"]]
(DATA / "review_20261201_numbers.json").write_text(json.dumps({"checks": checks, "n": len(checks), "mismatch": len(bad)},
                                                              ensure_ascii=False, indent=1, default=str), encoding="utf-8")
print(f"숫자 검토 {len(checks)}건, 불일치 {len(bad)}건")
for c in bad:
    print("  불일치:", c["check"], "| 계산", c["got"], "| 기대", c["want"], "|", c["source"])
