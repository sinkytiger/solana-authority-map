"""읽기 전용(2026-12-07, 12-01판을 마지막 기준 시각에 다시 돌림): 진행 중인 Squads 제안이 지금 실행되면 성공하는지 본다.
- 금고·배치 거래: 메인넷 모의 실행(simulateTransaction, 서명 검사 끔, 보내지 않음) + 실행 뒤 계정과 미리보기 대조
- 구성 변경: Squads v4 원문의 실행 검사(read_proposals.squads_check) + 무효(stale) 여부
- 같은 Squads에 진행 중 제안이 여럿이면 구성 변경 하나가 실행될 때 무효가 되는 건수
읽는 범위는 감시 Squads 전부(12-07 재스캔 뒤 27개)의 1번부터 마지막 번호까지 전부(2026-12-01 저녁 감사 뒤). 멀티시그를 못 읽으면 멈춘다.
결과: data/exec_check_20261207.json"""
import base64
import json
import sys
from collections import Counter
from datetime import datetime

import monitor as mo
import read_authorities as ra
import read_proposals as rp

ra.COMMITMENT = "confirmed"
rp.SIM_BUDGET = 10 ** 6  # 확인 스크립트는 모두 돌린다(감시는 한 번에 24건)


def main():
    state = json.loads((rp.DATA / "monitor_state.json").read_text(encoding="utf-8"))
    prev = None  # 지난 결과를 쓰지 않고 모든 번호를 새로 읽는다
    w, ctx = rp.build_context()
    ms_list = w["squads_multisigs"]
    acc = ra.get_accounts(ms_list, "base64")
    unread = [m for m in ms_list if not acc.get(m)]
    if unread:
        sys.exit(f"멀티시그를 못 읽음 {len(unread)}개 → 멈춤")
    ctx["squads_cfg"] = {m: mo.snap_squads(acc[m]) for m in ms_list}
    idx = rp.multisig_indexes({m: base64.b64decode(acc[m]["data"][0]) for m in ms_list})
    res = rp.read_proposals(idx, ctx, prev)
    rows = []
    for ms, r in res.items():
        pend = {i: it for i, it in r["items"].items() if it["status"] in rp.PENDING}
        live = [i for i, it in pend.items() if not it.get("stale")]
        for i, it in sorted(pend.items(), key=lambda x: int(x[0])):
            if it["level"] not in ("치명", "높음", "중간"):
                continue
            acts = [a for ef in it.get("effects") or [] if ef["t"] == "squads" for a in ef["actions"]]
            invalidates = it["kind"] == "config" and any(a["op"] in rp.INVALIDATING for a in acts)
            # 무효가 되면 막히는 것: 구성 변경(승인돼도 실행 불가), 아직 승인 전인 금고·배치(승인 불가). 이미 승인된 금고·배치는 실행 가능
            blocked = [j for j in live if j != i and (pend[j]["kind"] == "config" or pend[j]["status"] != "Approved")]
            rows.append({"multisig": ms, "index": int(i), "kind": it["kind"], "level": it["level"], "status": it["status"],
                         "approved": it["approved"], "rejected": it["rejected"], "stale": it.get("stale"),
                         "check": it.get("check"), "sim": it.get("sim"),
                         "others_invalidated": len(blocked) if invalidates and not it.get("stale") else 0,
                         "others": [{"index": int(j), "kind": pend[j]["kind"], "level": pend[j]["level"], "status": pend[j]["status"]}
                                    for j in blocked] if invalidates and not it.get("stale") else [],
                         "lines": it["lines"][:3], "effects": [ef["t"] for ef in it.get("effects") or []]})
    sims = [x for x in rows if x["kind"] in ("vault", "batch")]
    cfgs = [x for x in rows if x["kind"] == "config"]
    if any(x["sim"] is None for x in sims):
        sys.exit("모의 실행 결과가 없는 금고·배치 제안이 있음 → 멈춤: " + ", ".join(f"{x['multisig'][:6]}#{x['index']}" for x in sims if x["sim"] is None))
    if any(x["check"] is None for x in cfgs):
        sys.exit("구성을 몰라 실행 검사를 못 한 구성 변경 제안이 있음 → 멈춤")
    out = {"checked_at": datetime.now(rp.KST).isoformat(timespec="seconds"), "pending_mid_up": len(rows),
           "read": {"tx_index_sum": sum(v["tx_index"] for v in idx.values()), "dead": sum(r["dead"] for r in res.values()),
                    "pending_all": sum(1 for r in res.values() for it in r["items"].values() if it["status"] in rp.PENDING),
                    "stale_exec": sum(1 for x in rows if x["stale"])},
           "counts": {"종류": Counter(x["kind"] for x in rows),
                      "모의 실행": Counter({True: "성공", False: "실패", None: "못 함"}[x["sim"]["ok"]] for x in sims),
                      "실행 검사": Counter("통과" if not x["check"] else "거부" for x in cfgs),
                      "무효": sum(1 for x in rows if x["stale"]),
                      "다른 제안을 무효로 만드는 구성 변경": sum(1 for x in rows if x["others_invalidated"])},
           "rows": rows}
    (rp.DATA / "exec_check_20261207.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=dict), encoding="utf-8")
    print(out["checked_at"], "진행 중 중간 이상", len(rows), json.dumps(out["counts"], ensure_ascii=False, default=dict))
    for x in rows:
        s = x["sim"] or {}
        what = (("모의 실행 " + {True: "성공", False: "실패", None: "못 함"}[s.get("ok")] + (f" {s['err']}" if s.get("err") else "")
                 + (f" · 대조 {s['post']['same']}/{s['post']['checked']}" if s.get("post") else "")) if x["kind"] != "config" else
                ("실행 검사 " + ("통과" if not x["check"] else "; ".join(x["check"]))
                 + (f" · 실행되면 다른 진행 중 {x['others_invalidated']}건 무효" if x["others_invalidated"] else "")))
        print(f"  {x['multisig'][:6]} #{x['index']} {x['kind']} {x['status']} 승인 {x['approved']} 거부 {x['rejected']}"
              f"{' 무효' if x['stale'] else ''} [{x['level']}] {what} | {' / '.join(x['lines'])[:90]}")


if __name__ == "__main__":
    main()
