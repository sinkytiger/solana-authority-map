"""감시 Squads 25개의 지난 실행 제안이 '체인에 처음 올라온 뒤 몇 초 만에 실행됐는지'를 잰다(2026-11-30).

왜: 사전 경보는 제안이 실행되기 전에 체인에 남아 있어야 가능하다. 5분 비교로 놓친 것, 실시간 구독이면 잡을 수 있었던 것,
    한 거래로 만들기·승인·실행이 끝나 공개 체인 데이터로는 미리 알 수 없었던 것을 실제 기록으로 센다.

방법(대상: data/proposals_scan_20261130.json의 실행된 제안. 멀티시그별 마지막 구성 변경 뒤 최근 최대 10건이고 닫힌 제안 계정은 빠져 전부가 아니다):
  1. 제안 계정 주소의 거래 목록(getSignaturesForAddress, 성공한 것만) → 가장 이른 거래 = 제안 계정이 처음 생긴 거래
     (그 전에 거래 계정만 먼저 만든 경우는 거래 계정 쪽이 더 이르다. 그래서 이 창은 '제안 계정 기준'의 보수적 값이다)
  2. 실행 시각 = 제안 계정 상태 Executed의 시각(해독값 status_ts)
  3. 가장 이른 거래의 로그에 Squads 실행 명령이 있으면 '한 거래로 만들기~실행'(사전 경보 불가)
  4. 실행 시각과 같은 초의 거래 로그에 승인과 실행이 함께 있으면 '마지막 승인과 실행이 한 거래'
못 읽으면 멈춘다: 거래 목록·거래를 못 읽은 제안이 있으면 그 수를 남기고 끝에 예외로 멈춘다.
출력: data/squads_history_20261130.json
"""
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime

import read_authorities as ra
import read_proposals as rp

DATA = rp.DATA


def sigs_of(addr):
    out, before = [], None
    for _ in range(5):  # 제안 계정은 거래가 몇 건뿐이다(최대 5쪽 = 5,000건)
        opt = {"limit": 1000, **({"before": before} if before else {})}
        res = ra.rpc("getSignaturesForAddress", [addr, opt])
        out += res
        if len(res) < 1000:
            return [x for x in out if x.get("err") is None]
        before = res[-1]["signature"]
    raise RuntimeError(f"{addr} 거래가 너무 많음")


def logs_of(sig):
    tx = ra.rpc("getTransaction", [sig, {"encoding": "json", "maxSupportedTransactionVersion": 1, "commitment": "finalized"}])
    if not tx:
        raise RuntimeError(f"거래를 못 읽음 {sig[:12]}")
    return tx["meta"].get("logMessages") or []


def bucket(win):
    if win is None:
        return "알 수 없음"
    if win == 0:
        return "한 거래(0초)"
    if win < 60:
        return "1분 안"
    if win < 300:
        return "1~5분"
    if win < 3600:
        return "5분~1시간"
    if win < 86400:
        return "1시간~1일"
    return "1일 이상"


def main():
    scan = json.loads((DATA / "proposals_scan_20261130.json").read_text(encoding="utf-8"))
    rows, fail = [], []
    sample_logs = None
    for ms, r in scan["result"].items():
        for i, it in r["items"].items():
            if it["status"] != "Executed":
                continue
            try:
                sg = sigs_of(it["proposal"])
                if not sg:
                    raise RuntimeError("성공한 거래 없음")
                first = min(sg, key=lambda x: (x["blockTime"] or 0, x["slot"]))
                exec_ts = it["status_ts"]
                first_names = rp.squads_ix_names(logs_of(first["signature"]))
                sample_logs = sample_logs or first_names
                b = rp.bundle_kind(first_names)
                if b is None:  # 실행 거래(같은 초) 확인
                    same = [x for x in sg if x["blockTime"] == exec_ts and x["signature"] != first["signature"]]
                    for x in same[:3]:
                        bk = rp.bundle_kind(rp.squads_ix_names(logs_of(x["signature"])))
                        if bk:
                            b = bk
                            break
                win = None if exec_ts is None or first["blockTime"] is None else max(0, exec_ts - first["blockTime"])
                if b == "all":
                    win = 0
                rows.append({"multisig": ms, "index": int(i), "level": it["level"], "kind": it["kind"], "lines": it["lines"],
                             "first_tx": first["signature"], "first_ts": first["blockTime"], "exec_ts": exec_ts,
                             "window_sec": win, "bundle": b, "n_tx": len(sg)})
            except Exception as ex:
                fail.append({"multisig": ms, "index": int(i), "error": str(ex)[:200]})
    want = sum(1 for r in scan["result"].values() for it in r["items"].values() if it["status"] == "Executed")
    per = defaultdict(Counter)
    for x in rows:
        per[x["multisig"]][bucket(x["window_sec"])] += 1
    tot = Counter(bucket(x["window_sec"]) for x in rows)
    hi = Counter(bucket(x["window_sec"]) for x in rows if x["level"] in ("치명", "높음"))
    out = {"checked_at": datetime.now(rp.KST).isoformat(timespec="seconds"), "source": "data/proposals_scan_20261130.json(멀티시그별 최근 10건 창)",
           "expected_executed": want, "read": len(rows), "failed": fail,
           "buckets_all": tot, "buckets_high": hi, "bundle": Counter(x["bundle"] or "따로" for x in rows),
           "per_multisig": per, "rows": rows, "sample_squads_names": sample_logs}
    (DATA / "squads_history_20261130.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=dict), encoding="utf-8")
    print(f"실행된 제안 {want}건 중 읽음 {len(rows)}건, 실패 {len(fail)}건")
    print("전체", dict(tot)); print("높음·치명", dict(hi)); print("한 거래", dict(out["bundle"]))
    print("로그 예시(Squads 명령):", sample_logs)
    if fail:
        sys.exit(f"못 읽은 제안 {len(fail)}건 → 멈춤(결과 파일에 failed로 남김)")


def relevel():
    """같은 139건을 지금 해독 규칙(엔드포인트 명령 이름 붙이기 추가)으로 다시 등급을 매겨 결과 파일에 level_now로 더한다."""
    scan = json.loads((DATA / "proposals_scan_20261130.json").read_text(encoding="utf-8"))
    f = DATA / "squads_history_20261130.json"
    out = json.loads(f.read_text(encoding="utf-8"))
    _, ctx = rp.build_context()
    ms_arg = {ms: {"tx_index": r["tx_index"], "stale": r["stale"]} for ms, r in scan["result"].items()}
    fake = {ms: {"tx_index": r["tx_index"], "items": {i: {"status": "Active"} for i in r["items"]}} for ms, r in scan["result"].items()}
    now = rp.read_proposals(ms_arg, ctx, fake)
    got = {(ms, int(i)): it for ms, r in now.items() for i, it in r["items"].items()}
    want = {(ms, int(i)) for ms, r in scan["result"].items() for i in r["items"]}
    miss = sorted(want - set(got))
    changed = []
    for ms, r in scan["result"].items():
        for i, it in r["items"].items():
            n = got.get((ms, int(i)))
            if n and n["level"] != it["level"]:
                changed.append({"multisig": ms, "index": int(i), "status": it["status"], "before": it["level"], "now": n["level"], "lines_now": n["lines"]})
    for x in out["rows"]:
        n = got.get((x["multisig"], x["index"]))
        x["level_now"], x["lines_now"] = (n["level"], n["lines"]) if n else (None, None)
    out["relevel"] = {"read": len(got), "expected": len(want), "missing": miss, "changed": changed,
                      "note": "LayerZero 엔드포인트 명령에 이름·등급을 붙인 뒤(2026-11-30) 같은 139건을 다시 해독"}
    out["buckets_high_now"] = Counter(bucket(x["window_sec"]) for x in out["rows"] if x.get("level_now") in ("치명", "높음"))
    f.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=dict), encoding="utf-8")
    print(f"다시 해독 {len(got)}/{len(want)}건, 등급 바뀜 {len(changed)}건, 못 읽음 {len(miss)}건")
    for c in changed:
        print(f"  {c['multisig'][:6]} #{c['index']} {c['status']} {c['before']} → {c['now']}: {'; '.join(c['lines_now'])[:120]}")
    print("높음·치명(지금 규칙) 실행 간격", dict(out["buckets_high_now"]))
    if miss:
        sys.exit(f"못 읽은 제안 {len(miss)}건 → 멈춤")


if __name__ == "__main__":
    relevel() if sys.argv[1:] == ["relevel"] else main()
