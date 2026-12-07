"""메인넷 Squads 실시간 포착률(2026-12-07, 결과 data/catch_20261207/check.json): 감시 Squads 25개(12-07 09:07 재스캔 전 목록)의 체인 거래(getSignaturesForAddress)와 서버 trace의 실시간 알림(sig)을 맞춘다.
인자: server_dump.txt, 시작 KST(YYYY-mm-ddTHH:MM), 끝 KST, 출력 json, [기대 멀티시그 수, 기본 25]. 못 읽은 멀티시그가 있으면 멈춘다."""
import json, sys, time, datetime, urllib.request
RPC = "https://api.mainnet-beta.solana.com"
KST = datetime.timezone(datetime.timedelta(hours=9))
dump, start_s, end_s, out = sys.argv[1:5]
WANT = int(sys.argv[5]) if len(sys.argv) > 5 else 25
t0 = datetime.datetime.fromisoformat(start_s).replace(tzinfo=KST).timestamp()
t1 = datetime.datetime.fromisoformat(end_s).replace(tzinfo=KST).timestamp()
notes, squads = {}, None
for line in open(dump, encoding="utf-8"):
    if line.startswith("SQUADS "):
        squads = json.loads(line[7:])
    elif line.startswith("{"):
        d = json.loads(line)
        notes.setdefault(d["sig"], d)
if not squads or len(squads) != WANT:
    sys.exit(f"멀티시그 목록 이상: {None if not squads else len(squads)}")
def rpc(method, params):
    for i in range(6):
        try:
            req = urllib.request.Request(RPC, json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
                                         {"Content-Type": "application/json", "User-Agent": "authority-map-check"})
            r = json.loads(urllib.request.urlopen(req, timeout=30).read())
            if "error" in r:
                raise RuntimeError(r["error"])
            return r["result"]
        except Exception as e:
            time.sleep(2 + 3 * i)
    raise RuntimeError(f"RPC 실패: {method}")
rows, per = [], {}
for ms in squads:
    before, n = None, 0
    while True:
        p = {"limit": 100}
        if before: p["before"] = before
        res = rpc("getSignaturesForAddress", [ms, p]); time.sleep(0.4)
        if not res: break
        stop = False
        for s in res:
            bt = s.get("blockTime")
            if bt is None: continue
            if bt < t0: stop = True; break
            if bt <= t1:
                nt = notes.get(s["signature"])
                rows.append({"multisig": ms, "sig": s["signature"], "block": bt, "failed": s.get("err") is not None,
                             "realtime": nt is not None, "note_delay": round(nt["t"] - bt, 2) if nt else None})
                n += 1
        if stop or len(res) < 100: break
        before = res[-1]["signature"]
    per[ms] = n
if len(per) != len(squads):
    sys.exit(f"읽은 멀티시그 수 불일치: {len(per)}/{len(squads)}")
ok = [r for r in rows if not r["failed"]]
summ = {"start": start_s, "end": end_s, "multisigs_read": len(per), "tx_all": len(rows), "tx_ok": len(ok),
        "realtime_ok": sum(r["realtime"] for r in ok), "missed_ok": [ (r["multisig"][:8], r["sig"][:10], datetime.datetime.fromtimestamp(r["block"], KST).strftime("%m-%d %H:%M:%S")) for r in ok if not r["realtime"]],
        "notes_in_window": sum(1 for d in notes.values() if t0 <= d["t"] <= t1 + 60)}
json.dump({"summary": summ, "per_multisig": per, "rows": sorted(rows, key=lambda r: r["block"])}, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(summ, ensure_ascii=False, indent=1))
