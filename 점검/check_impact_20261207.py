"""제안 영향 미리보기 점검(2026-12-07, 12-01판을 마지막 기준 시각에 다시 돌림). 결과: data/impact_check_20261207.json

1) 받기 검증자 설정 해독(read_proposals.uln_need)이 맞는지
   - 지난 실행 제안 기록(squads_history) 가운데 받기 검증자(DVN) 설정 제안의 거래 계정을 다시 읽어 해독한다.
   - 그 경로의 지금 체인 설정(감시 기준 상태의 검증 경로)과 필요 검증자 수를 비교한다.
2) 메인넷에서 진행 중인 제안에 미리보기를 돌린 결과
   - 감시 기준 상태의 진행 중 제안을 다시 읽어 effects를 얻고, build_dashboard.proposal_impact를 돌린다.
못 읽으면 멈춤: 거래 계정을 하나도 못 읽거나, 비교할 경로가 0개면 멈춘다.
"""
import base64
import json
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

import build_dashboard as bd
import monitor as mo
import read_authorities as ra
import read_program_settings as rps
import read_proposals as rp

HERE = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))


def main():
    st = json.loads((HERE / "data" / "monitor_state.json").read_text(encoding="utf-8"))
    h = json.loads((HERE / "data" / "squads_history_20261130.json").read_text(encoding="utf-8"))
    w = mo.build_watchlist()
    ctx = rp.build_context(w)[1]

    # 1) 받기 검증자 설정 해독 대조
    hits = [r for r in h["rows"] if any("받기 검증자" in x for x in (r.get("lines_now") or []))]
    addrs = {(r["multisig"], r["index"]): rp.tx_pda(r["multisig"], r["index"]) for r in hits}
    acc = ra.get_accounts(list(addrs.values()), "base64")
    decoded = []
    for (ms, i), a in addrs.items():
        v = acc.get(a)
        if not v:
            decoded.append({"multisig": ms, "index": i, "status": "거래 계정 닫힘"})
            continue
        tx = rp.decode_transaction(base64.b64decode(v["data"][0]))
        luts = [lk["key"] for lk in tx["message"]["lookups"]] if "message" in tx else []
        alts = {k: rp.parse_alt(x) for k, x in (ra.get_accounts(luts, "base64") if luts else {}).items() if x}
        for e in rp.effects(tx, rp.resolve_keys(tx["message"], alts), ctx):
            if e["t"] == "lz_recv_uln":
                decoded.append({"multisig": ms, "index": i, "status": "해독", **e})
    if not any(d["status"] == "해독" for d in decoded):
        sys.exit("받기 검증자 설정 제안을 하나도 해독하지 못함")
    ps = st["prog_settings"]
    paths = rps.verify_paths(ps["targets"], ps["verify_meta"], ps["verify"])
    now = {(c["owner"], c["eid"]): c for k, c in paths.items() if not k.endswith("|delegate")}
    compared = []
    for d in decoded:
        c = now.get((d.get("oapp"), d.get("eid")))
        if d["status"] == "해독" and c and d["need"] is not None:
            compared.append({"oapp": d["oapp"], "chain": d["chain"], "index": d["index"], "proposal_need": d["need"], "chain_need": c["dvn_need"],
                             "match": d["need"] == c["dvn_need"]})
    if not compared:
        sys.exit("비교할 경로가 0개")

    # 2) 진행 중 제안 미리보기
    live = []
    for ms, c in (st.get("proposals") or {}).items():
        pend = {i: it for i, it in c["items"].items() if it["status"] in rp.PENDING}
        if not pend:
            continue
        cur = rp.read_proposals({ms: {"tx_index": c["tx_index"], "stale": c["stale"]}}, ctx, prev={ms: c})
        for i, it in cur[ms]["items"].items():
            if it["status"] in rp.PENDING and it.get("effects"):
                rows, notes = bd.proposal_impact(ms, it["effects"])
                live.append({"multisig": ms, "index": int(i), "status": it["status"], "approved": it["approved"], "rejected": it["rejected"],
                             "level": it["level"], "will_fail": bd.will_fail(it["effects"]), "critical": bd.preview_critical(it["effects"], rows),
                             "lines": it["lines"], "impact": bd.impact_text(rows, notes, bd.will_fail(it["effects"])),
                             "rows": [{k: r[k] for k in ("symbol", "before", "after")} for r in rows]})
    out = {"taken_at": datetime.now(KST).isoformat(timespec="seconds"),
           "uln_decode": {"proposals": len(hits), "decoded": sum(d["status"] == "해독" for d in decoded),
                          "closed": sum(d["status"] != "해독" for d in decoded),
                          "need_none_default": sum(1 for d in decoded if d["status"] == "해독" and d["need"] is None),
                          "compared": len(compared), "mismatch": sum(not x["match"] for x in compared), "rows": compared,
                          "decoded_rows": decoded},
           "live_preview": live}
    p = HERE / "data" / "impact_check_20261207.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in out["uln_decode"].items() if k not in ("rows", "decoded_rows")}, ensure_ascii=False))
    for x in live:
        print(x["multisig"][:6], x["index"], x["status"], x["impact"])


if __name__ == "__main__":
    main()
