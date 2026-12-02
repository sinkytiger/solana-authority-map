# 재부팅 뒤 다시 켜기(2026-12-01): 메인넷 감시(알림 끔, 지연 기록 계속)와 유휴 절전 막기(12/9 18:00까지)
# 실행: powershell -ExecutionPolicy Bypass -File 운영\restart_after_reboot.ps1
$root = Split-Path -Parent $PSScriptRoot
$work = Join-Path $root "점검"
$end = Get-Date "2026-12-09 18:00"
$hours = [math]::Round(($end - (Get-Date)).TotalHours, 2)
if ($hours -gt 0) {
    Start-Process python -ArgumentList @("`"$(Join-Path $root '운영\keep_awake.py')`"", "$hours") -WindowStyle Minimized
    Write-Output "절전 막기: $hours 시간(12/9 18:00까지)"
}
Set-Location $work
$day = Get-Date -Format "yyyyMMdd"
Write-Output "감시 시작: 알림 끔, 지연 기록 data/rt_latency_$day/trace.jsonl"
python monitor.py loop --no-alert --log data/monitor_loop.log --rt-trace "data/rt_latency_$day/trace.jsonl"
