"""LayerZero OFT 설정 22개의 관리자·엔드포인트 위임자·직접 발행 주소와 그 서명 모양을 정리한다(2026-11-30).

왜: 최소 서명 계산에 OFT 관리자 경로는 11-21에 해독한 11개만 들어 있었고, 엔드포인트 위임자 경로는 없었다.
    위임자는 받기 검증자(DVN)·받기 라이브러리를 혼자 바꿀 수 있다(LayerZero-v2 endpoint set_config·set_receive_library: signer == oapp || delegate).
    ULN의 검증(verify)은 서명자 아무나 DVN이 될 수 있고(uln instructions/dvn/verify.rs `dvn: Signer`), 받기 확정(commit_verification)은
    설정에 적힌 검증자의 확인만 본다. 그래서 위임자가 검증자를 자기 키로 바꾸면 스스로 메시지를 검증해 발행을 일으킬 수 있다고 본다(이 도구의 해석).
방법: 설정 계정·위임자는 감시 상태(monitor_state.json의 prog_settings, 2026-11-30)에서 읽는다.
    서명 모양: 곡선 위 주소는 개인 키, 11-21 해독 파일(oft_admin_20261121.json)의 모양, squads.json의 Squads 판별,
    그래도 모르면 read_squads.resolve로 Squads 금고인지 다시 찾는다(최근 거래 25건, 금고 주소 재계산이 맞을 때만).
못 읽으면 멈춘다: 대상 22개 중 설정을 못 읽은 것이 있으면 멈춘다.
출력: data/oft_paths_20261130.json
"""
import json
import sys
from datetime import datetime

import read_authorities as ra
import read_program_settings as rps
import read_squads as rs

DATA = rps.DATA


def main():
    st = json.loads((DATA / "monitor_state.json").read_text(encoding="utf-8"))
    ps = st["prog_settings"]
    tg, sett = ps["targets"], ps["settings"]
    lz = {a: t for a, t in tg.items() if t["kind"] in ("oft_store", "oft_config")}
    bad = [a for a in lz if not sett.get(a) or "error" in sett[a]]
    if bad:
        sys.exit(f"설정을 못 읽은 OFT {len(bad)}개 → 멈춤")
    paths = rps.verify_paths(tg, ps["verify_meta"], ps["verify"])
    dele = {v["owner"]: v["delegate"] for k, v in paths.items() if k.endswith("|delegate")}
    old = json.loads((DATA / "oft_admin_20261121.json").read_text(encoding="utf-8"))
    sq = json.loads((DATA / "squads.json").read_text(encoding="utf-8"))
    known = {}
    for o in old.values():
        for f in ("admin", "minter"):
            if o.get(f) and (o.get(f + "_shape") or {}).get("kind") in ("key", "squads"):
                known[o[f]] = o[f + "_shape"]
    resolved = {}

    def shape(addr):
        if not addr:
            return None
        if ra.on_curve(addr):
            return {"kind": "key"}
        if addr in known:
            return known[addr]
        r = sq.get(addr) or resolved.get(addr)
        if r is None:
            r = rs.resolve(addr)
            resolved[addr] = r
        if r.get("status") == "squads_확인":
            return {"kind": "squads", "threshold": r["threshold"], "voters": r.get("voters") or len([m for m in r.get("members", []) if m.get("vote")]),
                    "time_lock": r.get("time_lock_sec", r.get("time_lock", 0)), "multisig": r.get("multisig"), "source": "Squads 금고 재계산"}
        return {"kind": "unknown", "note": r.get("status")}

    out = {}
    for a, t in sorted(lz.items(), key=lambda x: x[1]["tokens"]):
        s = sett[a]
        d = dele.get(a)
        minter = s.get("native_minter")
        out[a] = {"tokens": t["tokens"], "layout": "OftConfig" if t["kind"] == "oft_config" else "OFTStore", "program": t["program"],
                  "token_mint": s.get("mint"), "admin": s.get("admin"), "admin_shape": shape(s.get("admin")),
                  "delegate": d, "delegate_shape": shape(d), "minter": minter, "minter_shape": shape(minter),
                  "in_20261121": a in old}
        o = out[a]
        print(f"{'·'.join(t['tokens']):12} 관리자 {(o['admin_shape'] or {}).get('kind'):8} {(o['admin_shape'] or {}).get('threshold', '')!s:3} "
              f"위임자 {(o['delegate_shape'] or {}).get('kind'):8} {(o['delegate_shape'] or {}).get('threshold', '')!s:3} 같음 {o['admin'] == d}"
              + (f" 직접 발행 {(o['minter_shape'] or {}).get('kind')}" if minter else ""), flush=True)
    res = {"_note": "LayerZero OFT 설정 22개의 관리자·위임자·직접 발행 주소와 서명 모양. 만든 법은 oft_paths.py 머리말",
           "checked_at": datetime.now(rps.__dict__.get("KST") or None).isoformat(timespec="seconds") if False else datetime.now().isoformat(timespec="seconds"),
           "state_taken_at": st["taken_at"], "resolved_squads": resolved, "paths": out}
    (DATA / "oft_paths_20261130.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    from collections import Counter
    print("관리자", dict(Counter((o["admin_shape"] or {}).get("kind") for o in out.values())),
          "위임자", dict(Counter((o["delegate_shape"] or {}).get("kind") for o in out.values())))


if __name__ == "__main__":
    main()
