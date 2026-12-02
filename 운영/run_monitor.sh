#!/usr/bin/env sh
# 권한 지도 감시를 리눅스 서버에서 돌린다. 설치와 등록 순서는 운영/서버_운영.md.
#   sh 운영/run_monitor.sh                 # 5분 간격 감시(.env가 있으면 알림)
#   sh 운영/run_monitor.sh loop --no-alert # 알림 없이 기록만
#   MODE=once sh 운영/run_monitor.sh       # 1회
# 상태는 점검/data/monitor_state.json 하나다. 껐다 켜도 마지막 상태와 비교해 이어 간다.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/점검"
PY="${PYTHON:-$ROOT/.venv/bin/python}"
export PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8
if [ "$#" -gt 0 ]; then
  exec "$PY" monitor.py "$@"
fi
exec "$PY" monitor.py "${MODE:-loop}" --interval "${INTERVAL:-300}" --log data/monitor_loop.log
