"""2026-11-27~30 메인넷 사건을 체인에서 다시 읽어 기록과 대조한다(2026-11-30, 검토 지적 A13: 재조회 기록은 11-20~21 13건뿐이었다).

대조 방법
  공급량 사건: 사건 구간(직전 비교 시각, 이번 비교 시각]에 그 민트를 건드린 성공 거래를 모두 읽어(getSignaturesForAddress → getTransaction
      jsonParsed, 안쪽 명령 포함) 발행(mintTo·mintToChecked) − 소각(burn·burnChecked) 합을 구하고, 기록의 (이후 − 이전) 공급량과 비교한다.
      비교 시각은 계정을 읽기 시작한 시각이라 경계에서 몇 초 어긋날 수 있다. 정확히 안 맞으면 경계를 ±60초 옮겨 맞는지 따로 적는다.
      거래가 너무 많은 민트(한 민트 서명 10,000건을 넘겨도 구간 시작에 못 닿음)는 발행 권한 주소의 거래만 읽어 발행 쪽 합을 본다
      ('발행 쪽만 대조': 소각은 발행 권한 없이도 일어나 이 방법으로는 다 못 센다. 순증 = 증가면 '일치(발행 쪽)',
       발행 합이 증가 이상이면 '발행 합 ≥ 증가(차이는 소각일 수 있음)', 발행 합이 증가보다 작으면 '불일치(발행 합 < 증가)').
      한 구간에서 읽어야 할 거래가 MAX_TX건을 넘으면 읽지 않고 '미대조(거래 많음)'으로 건수만 남긴다.
  Squads 제안 사건: 제안 계정을 지금 다시 읽어 멀티시그·번호·내용(해독 줄)·시작 날짜가 기록과 같은지 본다. 상태·승인 수가 그 뒤 바뀌었으면
      바뀐 시각이 사건 시각보다 뒤인지 본다.
못 읽으면 멈춘다: 거래·계정을 못 읽은 사건은 '못 읽음'으로 남기고 끝에 예외로 멈춘다(결과 파일은 남긴다).
출력: data/recheck_events_20261130.json
"""
import base64
import json
import re
import sys
from collections import Counter
from datetime import datetime

import read_authorities as ra
import read_proposals as rp

DATA = rp.DATA
MAX_PAGES = 10
MAX_TX = 40  # 한 사건 구간에서 읽을 거래 수 상한(넘으면 '미대조(거래 많음)'으로 건수만 남긴다. 공개 RPC 부담)
SUPPLY_IX = {"mintTo": 1, "mintToChecked": 1, "burn": -1, "burnChecked": -1}
ts = lambda iso: datetime.fromisoformat(iso).timestamp()


def sigs_back_to(mint, since_ts, cache):
    """민트 서명을 최신부터 since_ts 이전까지 모은다. 못 닿으면 None."""
    got = cache.get(mint)
    if got and (got["reached"] <= since_ts):
        return got["sigs"]
    sigs, before, reached = (got or {}).get("sigs", []), (got or {}).get("before"), (got or {}).get("reached", 1e12)
    for _ in range(MAX_PAGES):
        res = ra.rpc("getSignaturesForAddress", [mint, {"limit": 1000, **({"before": before} if before else {})}])
        if not res:
            reached = 0
            break
        sigs += res
        before = res[-1]["signature"]
        reached = min(x["blockTime"] or 1e12 for x in res)
        if reached <= since_ts or len(res) < 1000:
            reached = min(reached, since_ts) if len(res) < 1000 else reached
            break
    cache[mint] = {"sigs": sigs, "before": before, "reached": reached}
    return sigs if reached <= since_ts else None


def net_supply(sig, mint, tx_cache):
    if sig not in tx_cache:
        tx = ra.rpc("getTransaction", [sig, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 1, "commitment": "finalized"}])
        if not tx:
            raise RuntimeError(f"거래를 못 읽음 {sig[:12]}")
        ixs = list(tx["transaction"]["message"]["instructions"])
        for inner in tx["meta"].get("innerInstructions") or []:
            ixs += inner["instructions"]
        tx_cache[sig] = ixs
    n = 0
    for ix in tx_cache[sig]:
        pr = ix.get("parsed")
        if not isinstance(pr, dict) or pr.get("type") not in SUPPLY_IX:
            continue
        info = pr.get("info") or {}
        if info.get("mint") != mint:
            continue
        amt = info.get("amount") or (info.get("tokenAmount") or {}).get("amount")
        n += SUPPLY_IX[pr["type"]] * int(amt)
    return n


def check_supply(e, sig_cache, tx_cache):
    mint, s0, s1 = e["address"], ts(e["since"]), ts(e["at"])
    want = e["after"] - e["before"]
    sigs = sigs_back_to(mint, s0 - 60, sig_cache)
    if sigs is None:
        auth = AUTH.get(mint)
        if not auth:
            return {"verdict": "미대조(거래 많음)", "want": want, "note": f"서명 {MAX_PAGES * 1000}건 넘게 읽어도 구간 시작에 못 닿음, 발행 권한 없음"}
        asigs = sigs_back_to(auth, s0 - 60, sig_cache)
        if asigs is None:
            return {"verdict": "미대조(거래 많음)", "want": want, "note": "민트·발행 권한 주소 모두 거래가 너무 많음"}
        ins = [x for x in asigs if x.get("err") is None and x.get("blockTime") and s0 < x["blockTime"] <= s1]
        if len(ins) > MAX_TX:
            return {"verdict": "미대조(거래 많음)", "want": want, "txs": len(ins), "note": f"발행 권한 주소 거래 {len(ins)}건(상한 {MAX_TX})"}
        minted = sum(max(0, net_supply(x["signature"], mint, tx_cache)) for x in ins)
        net = sum(net_supply(x["signature"], mint, tx_cache) for x in ins)
        v = ("일치(발행 쪽)" if net == want else "발행 합 ≥ 증가(차이는 소각일 수 있음, 소각 미대조)" if minted >= want
             else "불일치(발행 합 < 증가)")
        return {"verdict": v, "want": want, "got": net, "minted": minted, "txs": len(ins), "via": "발행 권한 주소 거래",
                "note": "민트 거래가 많아 발행 권한 주소 거래만 읽음"}
    ok = [x for x in sigs if x.get("err") is None and x.get("blockTime")]
    inside = [x for x in ok if s0 < x["blockTime"] <= s1]
    wide = [x for x in ok if s0 - 60 < x["blockTime"] <= s1 + 60]
    if len(wide) > MAX_TX:
        return {"verdict": "미대조(거래 많음)", "want": want, "txs": len(inside), "note": f"민트 거래 {len(wide)}건(상한 {MAX_TX})"}
    nets = {x["signature"]: net_supply(x["signature"], mint, tx_cache) for x in wide}
    got = sum(nets[x["signature"]] for x in inside)
    if got == want:
        return {"verdict": "일치", "want": want, "got": got, "txs": len(inside)}
    # 경계 조정: 구간 안팎 60초 거래를 넣고 빼는 조합 중 맞는 것이 있는지(앞·뒤 경계를 각각 옮겨 본다)
    edge0 = sorted((x for x in wide if abs(x["blockTime"] - s0) <= 60), key=lambda x: x["blockTime"])
    edge1 = sorted((x for x in wide if abs(x["blockTime"] - s1) <= 60), key=lambda x: x["blockTime"])
    for c0 in sorted({x["blockTime"] for x in edge0} | {s0}):
        for c1 in sorted({x["blockTime"] for x in edge1} | {s1}):
            g = sum(nets[x["signature"]] for x in wide if c0 < x["blockTime"] <= c1)
            if g == want:
                return {"verdict": "경계 조정 시 일치", "want": want, "got": got, "got_adjusted": g, "txs": len(inside),
                        "shift_sec": [c0 - s0, c1 - s1]}
    return {"verdict": "불일치", "want": want, "got": got, "txs": len(inside)}


def check_proposal(e, now_props):
    m = re.search(r"Squads 제안 #(\d+) ([^(]+)\(승인 (\d+)/?(\d*)\): (.+)$", e["what"])
    if not m:
        return {"verdict": "미대조(형식)", "note": e["what"][:80]}
    idx, status_ko, appr, lines = int(m.group(1)), m.group(2).strip(), int(m.group(3)), m.group(5)
    cur = now_props.get(e["address"])
    if not cur:
        return {"verdict": "못 읽음", "note": "제안 계정 없음(닫힘?)"}
    it, ms = cur
    same_lines = "; ".join(it["lines"]) == lines.split(" (")[0] or lines.startswith("; ".join(it["lines"]))
    start = re.search(r"(\d{4}-\d{2}-\d{2})부터", e["what"])
    rec_ko = rp.STATUS_KO.get(it["status"], it["status"])
    out = {"index": idx, "multisig": ms, "recorded": [status_ko, appr], "now": [rec_ko, it["approved"]], "lines_same": same_lines}
    if not same_lines:
        out["verdict"], out["note"] = "불일치", f"내용 다름: 지금 {'; '.join(it['lines'])[:80]}"
        return out
    if rec_ko == status_ko and it["approved"] == appr:
        if start and it.get("status_ts"):
            d = datetime.fromtimestamp(it["status_ts"], rp.KST).strftime("%Y-%m-%d")
            out["start_same"] = d == start.group(1)
            out["verdict"] = "일치" if d == start.group(1) else "불일치"
            if d != start.group(1):
                out["note"] = f"시작 날짜 기록 {start.group(1)}, 지금 {d}"
        else:
            out["verdict"] = "일치"
        return out
    changed_after = it.get("status_ts") and it["status_ts"] > ts(e["at"])
    out["verdict"] = "그 뒤 바뀜(사건 시각보다 뒤)" if changed_after or (rec_ko == status_ko and it["approved"] > appr) else "불일치"
    return out


AUTH = {}


def main():
    st0 = json.loads((DATA / "monitor_state.json").read_text(encoding="utf-8"))
    AUTH.update({m: (v or {}).get("mintAuthority") for m, v in (st0.get("mints") or {}).items()})
    ev = [json.loads(x) for x in (DATA / "events.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    sel = [e for e in ev if "2026-11-27" <= e["at"][:10] <= "2026-11-30"]
    # Squads 제안: 지금 상태를 한꺼번에 다시 읽는다(번호별 제안·거래 계정)
    want = {}
    for e in sel:
        m = re.search(r"Squads 제안 #(\d+)", e["what"])
        if m:
            want.setdefault(e["address"], int(m.group(1)))
    st = json.loads((DATA / "monitor_state.json").read_text(encoding="utf-8"))
    props = st.get("proposals") or {}
    addr_ms = {it.get("proposal"): ms for ms, c in props.items() for it in c["items"].values()}
    by_ms = {}
    for a, i in want.items():
        if a in addr_ms:
            by_ms.setdefault(addr_ms[a], set()).add(i)
    _, ctx = rp.build_context()
    ms_arg = {ms: {"tx_index": max(ix), "stale": 0} for ms, ix in by_ms.items()}
    fake = {ms: {"tx_index": max(ix), "items": {str(i): {"status": "Active"} for i in ix}} for ms, ix in by_ms.items()}
    now = rp.read_proposals(ms_arg, ctx, fake)
    now_props = {it["proposal"]: (it, ms) for ms, c in now.items() for it in c["items"].values()}

    sig_cache, tx_cache, rows, fail = {}, {}, [], []
    for e in sel:
        kind = "공급량" if "공급량" in e["what"] else "Squads 제안" if "Squads 제안" in e["what"] else "기타"
        try:
            r = check_supply(e, sig_cache, tx_cache) if kind == "공급량" else check_proposal(e, now_props) if kind == "Squads 제안" else {"verdict": "미대조(종류)"}
        except Exception as ex:
            r = {"verdict": "못 읽음", "note": str(ex)[:160]}
            fail.append(e["at"])
        rows.append({"at": e["at"], "since": e.get("since"), "severity": e["severity"], "token": e["token"], "kind": kind, **r})
        print(f"{e['at'][:16]} {e['severity']} {e['token'][:26]:26} {kind:10} {r['verdict']}" + (f" ({r.get('note')})" if r.get("note") else ""), flush=True)
    out = {"checked_at": datetime.now(rp.KST).isoformat(timespec="seconds"), "events": len(sel),
           "verdicts": Counter(r["verdict"] for r in rows), "by_kind": Counter(f'{r["kind"]}|{r["verdict"]}' for r in rows),
           "rpc_calls": dict(ra._calls) if hasattr(ra, "_calls") else None, "rows": rows}
    (DATA / "recheck_events_20261130.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=lambda o: dict(o) if isinstance(o, Counter) else str(o)),
                                                       encoding="utf-8")
    print("판정", dict(out["verdicts"]))
    if fail:
        sys.exit(f"못 읽은 사건 {len(fail)}건 → 멈춤(결과 파일에 남김)")


if __name__ == "__main__":
    main()
