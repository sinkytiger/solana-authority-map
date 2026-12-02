"""devnet 확인(2026-12-01, 시험 키·토큰만): 모의 실행이 실제 실행 결과와 같은지.
1. 발행 권한 A(3/5) → Squads 금고(to-squads)
2. 「금고 → B(1/5)」 제안을 올리고(propose) 승인 전에 모의 실행 → 성공, 실행 뒤 발행 권한 = B인지(미리보기 대조)
3. 승인 2명 → 실제 실행 → 체인에서 읽은 발행 권한이 모의 실행 결과와 같은지
4. 실행이 끝난 같은 메시지를 다시 모의 실행 → 금고가 더는 권한을 쥐지 않아 실패해야 한다(지금 상태 기준이라는 뜻)
5. 되돌리기(back: B → A)
결과: data/sim_devnet_20261201.json. 단계 하나라도 어긋나면 멈춘다."""
import base64
import json
import sys
import time
from datetime import datetime

import demo_devnet as dd
import demo_squads_devnet as ds
import read_authorities as ra
import read_proposals as rp

ra.COMMITMENT = "confirmed"


def read_tx(ms, i):
    a = rp.tx_pda(str(ms), i)
    for _ in range(10):
        acct = ra.get_accounts([a], "base64")[a]
        if acct:
            return rp.decode_transaction(base64.b64decode(acct["data"][0]))
        time.sleep(2)
    sys.exit(f"거래 계정 #{i}를 못 읽음 → 멈춤")


def main():
    w, ms, vault = ds.squads()
    a_ms, b_ms, mint = w["multisig_a"], w["multisig_b"], w["mint"]
    out = {"run_at": datetime.now(rp.KST).isoformat(timespec="seconds"), "mint": mint, "squads": str(ms), "vault": str(vault)}
    cur = dd.mint_info()["mintAuthority"]
    if cur == a_ms:
        ds.to_squads()
        i = ds.propose()
    elif cur == str(vault):  # 지난 실행이 제안까지 하고 멈춘 경우: 열린 제안을 이어서 쓴다
        i, prop = ds.latest_pending(ms)
        if prop["status"] != "Active" or prop["approved"]:
            sys.exit(f"제안 #{i} 상태 {prop['status']} 승인 {len(prop['approved'])} → 이어 쓸 수 없음, 멈춤")
        out["resumed"] = i
    else:
        sys.exit("발행 권한이 A(3/5)도 Squads 금고도 아님 → 멈춤")
    payers = [str(dd.key(n).pubkey()) for n in ds.MEMBERS] + [str(dd.key("payer").pubkey())]
    t = read_tx(ms, i)
    effs = rp.effects(t, t["message"]["keys"], {"mints": {mint: "DEMO"}})
    if [ef["t"] for ef in effs] != ["mint_auth"] or effs[0]["new"] != b_ms:
        sys.exit(f"제안 해독이 예상과 다름: {effs} → 멈춤")
    before = rp.simulate(t["message"], effs, [t["creator"], *payers])
    out["before_exec"] = {"index": i, "effects": effs, "sim": before}
    print("승인 전 모의 실행:", before)
    if not (before["ok"] and before.get("post") == {"checked": 1, "same": 1, "diff": []}):
        sys.exit("승인 전 모의 실행이 성공·대조 일치가 아님 → 멈춤(되돌리기는 손으로 back)")
    ds.approve_one()
    ds.approve_one()
    ds.execute()
    time.sleep(2)
    actual = dd.mint_info()["mintAuthority"]
    out["actual_after_exec"] = actual
    print("실제 실행 뒤 발행 권한:", actual, "= B" if actual == b_ms else "≠ B")
    again = rp.simulate(t["message"], effs, [t["creator"], *payers])
    out["after_exec_resim"] = again
    print("실행 뒤 같은 메시지 다시 모의 실행:", again)
    ds.back()
    out["restored"] = dd.mint_info()["mintAuthority"] == a_ms
    out["result"] = {"sim_ok_before": before["ok"], "sim_post_matches_preview": before["post"]["same"] == 1,
                     "actual_equals_sim": actual == b_ms, "resim_fails_after_exec": again["ok"] is False, "restored": out["restored"]}
    (rp.DATA / "sim_devnet_20261201.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out["result"], ensure_ascii=False))
    if not all(out["result"].values()):
        sys.exit("어긋난 단계가 있음")


if __name__ == "__main__":
    main()
