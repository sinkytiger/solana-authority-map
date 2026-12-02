"""측정 시간 동안 Windows 유휴 절전을 막고(설정은 바꾸지 않음, 이 프로세스가 살아 있는 동안만), 끝나면 종료한다."""
import ctypes
import sys
import time
from datetime import datetime

ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
hours = float(sys.argv[1]) if len(sys.argv) > 1 else 4.0
end = time.time() + hours * 3600
ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
print("유휴 절전 막음 시작", datetime.now().isoformat(timespec="seconds"), "끝", datetime.fromtimestamp(end).isoformat(timespec="seconds"), flush=True)
try:
    while time.time() < end:
        time.sleep(min(60, max(0.0, end - time.time())))
finally:
    ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
print("측정 시간 끝", datetime.now().isoformat(timespec="seconds"), flush=True)
