"""메인넷 실시간 지연 측정 결과 정리(2026-12-01).

입력: monitor.py loop --rt-trace 로 남긴 기록(jsonl).
  note    알림을 받은 시각 t, 알림 슬롯 slot, 그때 따라가던 최신 처리 슬롯 head
  handled 알림 묶음 처리가 끝난 시각(first_t = 묶음 첫 알림을 받은 시각)
  full    전체 비교 시작 t0·끝 t, 누가 불렀는지(by: 실시간/주기)
  up/down 연결이 붙고 끊긴 시각(ci: 연결 번호, slot = 슬롯 따라가기 연결)
계산
  1) 알림 지연 = 받은 시각 - 그 슬롯의 blockTime(getBlockTime). blockTime은 초 단위 정수이고 검증자 투표 시각으로 추정한 값이라
     ±1초 안쪽은 가려 읽는다. PC 시계 차이는 시작 때 w32tm으로 0.23초였다(보정하지 않음).
  2) 슬롯 뒤처짐 = head - slot(알림을 받은 순간 최신 처리 슬롯과의 차이). 시계와 무관하다.
  3) 처리 시간 = handled.t - first_t, 전체 비교 시간 = full.t - full.t0
  4) 연결 끊김 횟수와 끊긴 시간(down → 다음 up)
못 읽으면 멈춤: blockTime을 못 읽은 슬롯이 5%를 넘으면 지연 통계를 내지 않고 멈춘다(읽은 수·못 읽은 수는 항상 적는다).
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

RPC = "https://api.mainnet-beta.solana.com"


def rpc(method, params, tries=5):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    wait = 1.0
    for _ in range(tries):
        try:
            req = urllib.request.Request(RPC, body, {"Content-Type": "application/json", "User-Agent": "authority-map/0.1"})
            with urllib.request.urlopen(req, timeout=20) as r:
                out = json.loads(r.read())
            if "error" in out:
                return None, str(out["error"])[:120]
            return out.get("result"), None
        except urllib.error.HTTPError as ex:
            if ex.code == 429:
                time.sleep(wait)
                wait = min(wait * 2, 16)
                continue
            return None, f"HTTP {ex.code}"
        except Exception as ex:  # 네트워크 끊김 등
            time.sleep(wait)
            wait = min(wait * 2, 16)
            last = str(ex)[:120]
    return None, locals().get("last", "재시도 초과")


def pct(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 3)


def stats(xs):
    if not xs:
        return {"n": 0}
    return {"n": len(xs), "min": round(min(xs), 3), "p50": pct(xs, 0.5), "p90": pct(xs, 0.9), "p99": pct(xs, 0.99),
            "max": round(max(xs), 3)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("trace")
    ap.add_argument("--out", required=True)
    ap.add_argument("--gap", type=float, default=0.25, help="getBlockTime 요청 사이 간격(초)")
    ap.add_argument("--cache", help="읽은 blockTime을 모아 두는 파일(json, 다시 돌릴 때 이미 읽은 슬롯은 건너뜀)")
    a = ap.parse_args()
    rows = [json.loads(x) for x in Path(a.trace).read_text(encoding="utf-8").splitlines() if x.strip()]
    if not rows:
        sys.exit("기록이 비어 있다")
    ev = Counter(r["ev"] for r in rows)
    notes = [r for r in rows if r["ev"] == "note"]
    if not notes:
        sys.exit("알림 기록이 0건이다(측정 실패로 본다)")
    t_first, t_last = rows[0]["t"], rows[-1]["t"]

    # 1) blockTime
    slots = sorted({n["slot"] for n in notes})
    cache = Path(a.cache) if a.cache else None
    bt = {int(k): v for k, v in json.loads(cache.read_text(encoding="utf-8")).items()} if cache and cache.exists() else {}
    fail = {}
    todo = [s for s in slots if s not in bt]
    print(f"  슬롯 {len(slots)}개 중 이미 읽음 {len(slots) - len(todo)}, 새로 읽을 것 {len(todo)}", flush=True)
    for i, s in enumerate(todo, 1):
        v, err = rpc("getBlockTime", [s])
        if v is None:
            fail[s] = err or "null"
        else:
            bt[s] = v
        if i % 200 == 0:
            print(f"  blockTime {i}/{len(todo)} (못 읽음 {len(fail)})", flush=True)
            if cache:
                cache.write_text(json.dumps(bt), encoding="utf-8")
        time.sleep(a.gap)
    if cache:
        cache.write_text(json.dumps(bt), encoding="utf-8")
    bt = {s: v for s, v in bt.items() if s in set(slots)}
    read_ok = len(bt) / len(slots)
    out = {"trace": str(a.trace), "rows": len(rows), "ev": dict(ev),
           "window": {"start": t_first, "end": t_last, "hours": round((t_last - t_first) / 3600, 2)},
           "slots": {"unique": len(slots), "blocktime_read": len(bt), "unread": len(fail),
                     "unread_examples": dict(list(fail.items())[:5])}}
    if read_ok < 0.95:
        out["stopped"] = f"blockTime을 읽은 슬롯이 {read_ok:.1%}라 지연 통계를 내지 않는다"
        Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        sys.exit(out["stopped"])

    lat = defaultdict(list)
    for n in notes:
        if n["slot"] in bt:
            d = n["t"] - bt[n["slot"]]
            lat["전체"].append(d)
            lat[f"{n['type']}:{n.get('tag')}"].append(d)
    out["latency_s"] = {k: stats(v) for k, v in sorted(lat.items())}
    allv = lat["전체"]
    out["latency_share"] = {"<=2s": round(sum(x <= 2 for x in allv) / len(allv), 4),
                            "<=5s": round(sum(x <= 5 for x in allv) / len(allv), 4),
                            ">10s": sum(x > 10 for x in allv), "<0s": sum(x < 0 for x in allv)}

    # 2) 슬롯 뒤처짐
    lag = [n["head"] - n["slot"] for n in notes if n.get("head") is not None]
    out["head_lag_slots"] = {**stats(lag), "no_head": sum(n.get("head") is None for n in notes)}

    # 3) 처리·전체 비교
    hd = [r for r in rows if r["ev"] == "handled"]
    out["handled_s"] = {**stats([r["t"] - r["first_t"] for r in hd]), "batches": len(hd), "go": sum(r["go"] for r in hd),
                        "with_squads": sum(r.get("squads", 0) > 0 for r in hd)}
    fulls = [r for r in rows if r["ev"] == "full"]
    out["full_s"] = {by: {**stats([r["t"] - r["t0"] for r in fulls if r["by"] == by]),
                          "failed": sum(not r["ok"] for r in fulls if r["by"] == by)}
                     for by in sorted({r["by"] for r in fulls})}
    # 실시간이 부른 전체 비교: 그 앞 go 처리 끝 → 비교 시작
    go_t = [r["t"] for r in hd if r["go"]]
    gaps = []
    for r in fulls:
        if r["by"] == "실시간":
            prev = [t for t in go_t if t <= r["t0"]]
            if prev:
                gaps.append(r["t0"] - prev[-1])
    out["rt_trigger_to_full_start_s"] = stats(gaps)

    # 4) 연결
    conn = defaultdict(lambda: {"down": 0, "downtime_s": 0.0, "errors": Counter()})
    open_down = {}
    for r in rows:
        if r["ev"] == "down":
            c = conn[str(r["ci"])]
            c["down"] += 1
            c["errors"][r["err"][:60]] += 1
            open_down.setdefault(str(r["ci"]), r["t"])
        elif r["ev"] == "up":
            k = str(r["ci"])
            if k in open_down:
                conn[k]["downtime_s"] += r["t"] - open_down.pop(k)
    for k, t0 in open_down.items():
        conn[k]["downtime_s"] += t_last - t0
    out["connections"] = {k: {"down": v["down"], "downtime_s": round(v["downtime_s"], 1),
                              "errors": dict(v["errors"].most_common(5))} for k, v in sorted(conn.items())}
    # 기록이 끊긴 구간(슬롯 표본은 약 10초마다): 60초 넘게 아무 기록이 없던 구간
    ts = [r["t"] for r in rows]
    out["record_gaps_over_60s"] = [[round(ts[i - 1], 1), round(ts[i] - ts[i - 1], 1)] for i in range(1, len(ts)) if ts[i] - ts[i - 1] > 60]
    out["by_tag_count"] = dict(Counter(f"{n['type']}:{n.get('tag')}" for n in notes))
    out["failed_tx_notes"] = sum(bool(n.get("failed")) for n in notes)

    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("window", "slots", "latency_share", "head_lag_slots")}, ensure_ascii=False))
    print(json.dumps(out["latency_s"]["전체"], ensure_ascii=False))


if __name__ == "__main__":
    main()
