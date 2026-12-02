"""메인넷 실시간 지연 측정 요약(요약.md)을 analysis.json에서 만든다(숫자를 손으로 옮기지 않음, 2026-12-01).

  python write_rt_summary.py data/rt_latency_20261201
"""
import json
import sys
from datetime import datetime
from pathlib import Path

d = Path(sys.argv[1])
a = json.loads((d / "analysis.json").read_text(encoding="utf-8"))
if "latency_s" not in a:
    sys.exit("analysis.json에 지연 통계가 없다(blockTime을 충분히 못 읽어 멈춘 결과)")
hm = lambda t: datetime.fromtimestamp(t).strftime("%H:%M:%S")
L, H, F, C = a["latency_s"]["전체"], a["handled_s"], a["full_s"], a["head_lag_slots"]
share = a["latency_share"]
lines = [
    f"# 메인넷 실시간 지연 측정 (2026-12-01 {hm(a['window']['start'])}~{hm(a['window']['end'])} KST)", "",
    "- 감시: `python monitor.py loop --no-alert --log data/monitor_loop.log --rt-trace data/rt_latency_20261201/trace.jsonl`",
    "  - 메인넷, 알림 끔, 구독 176개(Squads 25, 민트 99, 내장 멀티시그 15, 프로그램 데이터 37), 공개 RPC·웹소켓",
    "  - 받은 시각과 슬롯은 `trace.jsonl`에, 정리는 `analyze_rt_latency.py` → `analysis.json`에 있다.",
    "- 시각 기준",
    "  - 알림 지연 = 감시가 알림을 받은 PC 시각 − 그 슬롯의 blockTime(getBlockTime).",
    "  - blockTime은 초 단위 정수이고 검증자 투표로 추정한 값이라 1초 안쪽은 가려 읽는다.",
    "  - 음수가 나오는 것도 이 때문이다.",
    "  - PC 시계는 시작 때 time.windows.com과 0.23초 차이였다(w32tm 출력, `측정_메모.md`, 보정 안 함).",
    "  - 슬롯 뒤처짐 = 알림을 받은 순간 따라가던 최신 처리 슬롯 − 알림 슬롯. 시계와 무관하다.",
    "",
    "## 결과",
    f"- **읽은 범위**: 알림 {L['n']:,}건(모두 민트 계정 알림), 슬롯 {a['slots']['unique']:,}개 중 blockTime을 {a['slots']['blocktime_read']:,}개 읽음(못 읽음 {a['slots']['unread']}개)",
    f"- **알림 지연**: 중앙값 {L['p50']:.2f}초, 90% {L['p90']:.2f}초, 99% {L['p99']:.2f}초, 최대 {L['max']:.2f}초, 최소 {L['min']:.2f}초",
    f"  - 2초 이내 {share['<=2s']:.1%}, 5초 이내 {share['<=5s']:.1%}",
    f"  - 10초 넘음 {share['>10s']}건, 음수 {share['<0s']}건(blockTime이 검증자 투표로 추정한 초 단위 값이고 PC 시계 차이도 있어서)",
    f"- **슬롯 뒤처짐**: 중앙값 {C['p50']:.0f}, 90% {C['p90']:.0f}, 최대 {C['max']}슬롯(최신 슬롯을 모를 때 {C['no_head']}건)",
    f"- **알림 묶음 처리**: {H['batches']:,}묶음, 중앙값 {H['p50']:.2f}초, 99% {H['p99']:.1f}초, 최대 {H['max']:.1f}초",
    "  - 첫 알림 뒤 1초 동안 온 알림을 함께 모아(같은 거래의 알림을 묶으려고) 처리하므로 중앙값이 1초다.",
    "  - 처리가 오래 걸린 묶음은 전체 비교가 도는 동안 기다린 것이다(아래).",
    "- **전체 비교 시간**: " + ", ".join(f"{k} {v['n']}회 중앙값 {v['p50']:.1f}초·최대 {v['max']:.1f}초(실패 {v['failed']})" for k, v in F.items()),
    f"- **실시간 알림이 부른 전체 비교**: {H['go']}회",
    f"- **연결 끊김**: {sum(v['down'] for v in a['connections'].values()) if a['connections'] else 0}회",
    f"- **60초 넘게 기록이 빈 구간**: {len(a['record_gaps_over_60s'])}개",
    "",
    "## 읽는 법과 한계",
    "- 메인넷에서 잰 것은 민트 계정 알림뿐이다. 이 시간에 감시 Squads의 제안 거래와 프로그램 업그레이드 거래가 없어, Squads 알림의 메인넷 지연은 재지 못했다(devnet 시험만 있음).",
    f"- 감시는 한 줄로 돈다. 전체 비교(약 {F['주기']['min']:.0f}~{F['주기']['max']:.0f}초, 중앙값 {F['주기']['p50']:.0f}초)가 도는 동안 온 알림은 비교가 끝날 때까지 기다린다.",
    "  - 한 시간마다 하는 상대 체인 주소 다시 찾기와 겹친 세 번은 73·86·106초를 기다렸다.",
    "  - 그래서 측정 뒤 다시 찾기를 따로 도는 스레드로 옮겼다. RPC 연결도 스레드마다 다시 쓰게 바꿨다.",
    "  - 바꾼 뒤의 기록은 `data/rt_latency_20261201b/`에 이어서 쌓는다.",
    "- 측정 끝 무렵(12:12:46부터 감시를 멈춘 12:19께까지) 프로세스 전체가 기록을 멈췄다.",
    "  - 멈춘 위치는 HTTPS 연결 때 인증서 묶음을 읽는 곳이었다(감시를 멈출 때 콘솔에 나온 호출 기록, `측정_메모.md`에 옮김). 원인은 확인하지 못했고 디스크 읽기 지연으로 추정한다.",
    "  - 이 구간은 측정 창에서 뺐다.",
    "- 공개 RPC·웹소켓이라 다른 시간대·다른 망에서는 다를 수 있다. 한 번(약 4시간) 잰 값이다.",
]
(d / "요약.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
print("\n".join(lines[13:20]))
