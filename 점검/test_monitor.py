"""monitor.py 비교 규칙 시험 (RPC 없이 가짜 스냅샷으로). 실행: python -m unittest test_monitor -v"""
import base64
import copy
import json
import time
import unittest
from datetime import datetime

import monitor as mo
import read_authorities as ra

KEY = "2apBGMsS6ti9RyF5TwQTDswXBWskiJP2LD4cUEDqYJjk"   # 체인에서 확인한 개인 키 주소(on-curve)
PDA = "7671j7qpSf9X5KbQDraXReGK8Dxg5xGjr9n913BWhqru"   # LAYER 권한 PDA(off-curve)
PDA2 = "GwH3Hiv5mACLX3ufTw1pFsrhSPon7tdw252DBkxzWbuU"
HOOK = "333UA891CYPpAJAthphPT3hg1EkUBLhNFoP9HoWW3nug"

BASE_MINT = {"program": ra.TOKEN22, "mintAuthority": PDA, "freezeAuthority": PDA, "supply": 1_000_000, "decimals": 6,
             "ext": {"transferHook": {"authority": PDA, "programId": None},
                     "transferFeeConfig": {"transferFeeConfigAuthority": PDA, "newerTransferFee": {"transferFeeBasisPoints": 0}}}}
BASE_SQ = {"threshold": 3, "time_lock_sec": 86400, "config_authority": None,
           "members": [[PDA, 7], [PDA2, 7], [KEY, 7]], "voters": 3}
BASE_TM = {"m": 2, "n": 3, "signers": [PDA, PDA2, KEY]}


def changed(**kw):
    b = copy.deepcopy(BASE_MINT)
    b.update(kw)
    return b


class TestMint(unittest.TestCase):
    def test_no_change(self):
        self.assertEqual(mo.diff_mint("T", "m", BASE_MINT, copy.deepcopy(BASE_MINT)), [])

    def test_holder_change(self):
        ev = mo.diff_mint("T", "m", BASE_MINT, changed(mintAuthority=PDA2))
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["severity"], "높음")
        self.assertIn("제4조④", ev[0]["daxa"])

    def test_revoke_is_info(self):
        ev = mo.diff_mint("T", "m", BASE_MINT, changed(freezeAuthority=None))
        self.assertEqual([e["severity"] for e in ev], ["정보"])

    def test_authority_appears_is_critical(self):
        a = changed(freezeAuthority=None)
        ev = mo.diff_mint("T", "m", a, changed(freezeAuthority=KEY))
        self.assertEqual(ev[0]["severity"], "치명")

    def test_supply_jump_severity(self):
        self.assertEqual(mo.diff_mint("T", "m", BASE_MINT, changed(supply=1_020_000))[0]["severity"], "높음")
        big = mo.diff_mint("T", "m", BASE_MINT, changed(supply=1_500_000))[0]
        self.assertEqual(big["severity"], "치명")
        self.assertEqual(big["decimals"], 6)

    def test_ext_setting_change_is_maintenance_clause(self):
        b = copy.deepcopy(BASE_MINT)
        b["ext"]["transferFeeConfig"]["newerTransferFee"] = {"transferFeeBasisPoints": 50}
        self.assertIn("제11조", mo.diff_mint("T", "m", BASE_MINT, b)[0]["daxa"])

    def test_supply_jump(self):
        self.assertEqual(len(mo.diff_mint("T", "m", BASE_MINT, changed(supply=1_020_000))), 1)
        self.assertEqual(mo.diff_mint("T", "m", BASE_MINT, changed(supply=1_005_000)), [])
        self.assertEqual(mo.diff_mint("T", "m", BASE_MINT, changed(supply=900_000)), [])  # 소각은 사건 아님

    def test_hook_switched_on(self):
        b = copy.deepcopy(BASE_MINT)
        b["ext"]["transferHook"]["programId"] = HOOK
        ev = mo.diff_mint("T", "m", BASE_MINT, b)
        self.assertEqual(ev[0]["what"], "전송 훅이 켜짐(프로그램 연결)")
        self.assertEqual(ev[0]["severity"], "높음")

    def test_new_extension_metadata_is_low(self):
        b = copy.deepcopy(BASE_MINT)
        b["ext"]["tokenMetadata"] = {"name": "X"}
        self.assertEqual(mo.diff_mint("T", "m", BASE_MINT, b)[0]["severity"], "낮음")

    def test_unread_alerts_once(self):
        self.assertEqual(mo.diff_mint("T", "m", None, None), [])  # 두 번째 주기부터는 다시 알리지 않음

    def test_supply_pct_not_rounded_over_threshold(self):
        e = mo.diff_mint("T", "m", BASE_MINT, changed(supply=1_099_740))[0]
        self.assertEqual(e["severity"], "높음")
        self.assertIn("9.97%", e["what"])  # 9.974%가 10.0%로 보이면 치명 기준과 어긋남

    def test_stablecoin_supply_thresholds(self):
        sev = lambda s: mo.diff_mint("T", "m", BASE_MINT, changed(supply=s), stable=True)[0]["severity"]
        self.assertEqual(sev(1_099_700), "정보")    # 9.97%: 일반 토큰이면 높음
        self.assertEqual(sev(1_250_000), "높음")    # 25%
        self.assertEqual(sev(1_500_000), "치명")    # 50%
        self.assertEqual(mo.diff_mint("T", "m", BASE_MINT, changed(supply=1_005_000), stable=True), [])  # 1% 미만은 사건 아님
        e = mo.diff_mint("T", "m", BASE_MINT, changed(supply=1_099_700), stable=True)[0]
        self.assertEqual(e["daxa"], mo.DAXA_STABLE_INFO)
        self.assertIn("스테이블코인", e["what"])

    def test_stablecoin_authority_rules_unchanged(self):
        self.assertEqual(mo.diff_mint("T", "m", BASE_MINT, changed(mintAuthority=PDA2), stable=True)[0]["severity"], "높음")

    def test_supply_jump_clause(self):
        self.assertIn("제4조①1가", mo.diff_mint("T", "m", BASE_MINT, changed(supply=1_500_000))[0]["daxa"])

    def test_mint_closed(self):
        self.assertEqual(mo.diff_mint("T", "m", BASE_MINT, None)[0]["severity"], "치명")

    def test_volatile_fields_ignored(self):
        def acct(withheld):
            return {"owner": ra.TOKEN22, "data": {"parsed": {"info": {
                "mintAuthority": PDA, "freezeAuthority": None, "supply": "100", "decimals": 6,
                "extensions": [{"extension": "transferFeeConfig",
                                "state": {"withheldAmount": withheld, "transferFeeConfigAuthority": PDA}}]}}}}
        self.assertEqual(mo.diff_mint("T", "m", mo.snap_mint(acct(1)), mo.snap_mint(acct(999))), [])


class TestBridge(unittest.TestCase):
    """2026-11-30: 발행 권한이 브릿지 프로그램 주소인 토큰은 공급 증가 등급을 한 단계 낮춘다."""
    BR = {"label": "Wormhole NTT", "authority": PDA}

    def sev(self, supply, **kw):
        return [(e["severity"], e["daxa"]) for e in mo.diff_mint("T", "m", BASE_MINT, changed(supply=supply), **kw)]

    def test_bridge_small_jump_is_medium(self):
        ev = mo.diff_mint("T", "m", BASE_MINT, changed(supply=1_020_000), bridge=self.BR)
        self.assertEqual([e["severity"] for e in ev], ["중간"])
        self.assertIn("브릿지 발행 구조: Wormhole NTT", ev[0]["what"])
        self.assertEqual(ev[0]["daxa"], mo.DAXA_BRIDGE)
        self.assertEqual(ev[0]["bridge"], "Wormhole NTT")

    def test_bridge_large_jump_is_high(self):
        self.assertEqual(self.sev(1_100_000, bridge=self.BR), [("높음", mo.DAXA_BRIDGE)])
        self.assertEqual(self.sev(1_099_999, bridge=self.BR)[0][0], "중간")  # 9.99%는 버림이라 10% 미만

    def test_bridge_medium_is_still_notified(self):
        ev = mo.diff_mint("T", "m", BASE_MINT, changed(supply=1_020_000), bridge=self.BR)
        self.assertEqual(len(mo.to_notify(ev)), 1)

    def test_no_bridge_unchanged(self):
        self.assertEqual(self.sev(1_020_000), [("높음", mo.DAXA_SUPPLY)])
        self.assertEqual(self.sev(1_100_000), [("치명", mo.DAXA_SUPPLY)])

    def test_bridge_rule_off_when_authority_moves(self):
        # 같은 비교에서 발행 권한이 브릿지 주소를 떠났으면 브릿지 규칙을 쓰지 않는다
        ev = mo.diff_mint("T", "m", BASE_MINT, changed(supply=1_020_000, mintAuthority=PDA2), bridge=self.BR)
        self.assertEqual(sorted(e["severity"] for e in ev), ["높음", "높음"])
        self.assertTrue(all("브릿지" not in e["what"] for e in ev))

    def test_bridge_label_must_match_authority(self):
        other = {"label": "Wormhole NTT", "authority": PDA2}  # 기록된 브릿지 권한과 지금 권한이 다르면 쓰지 않는다
        self.assertEqual(self.sev(1_020_000, bridge=other), [("높음", mo.DAXA_SUPPLY)])

    def test_stablecoin_rule_wins(self):
        self.assertEqual(self.sev(1_020_000, stable=True, bridge=self.BR), [("정보", mo.DAXA_STABLE_INFO)])


class TestProgram(unittest.TestCase):
    A = {"slot": 100, "upgrade_authority": KEY}

    def test_same(self):
        self.assertEqual(mo.diff_program("P", "p", self.A, dict(self.A)), [])
        self.assertEqual(mo.diff_program("P", "p", None, self.A), [])  # 처음 보는 프로그램은 기준만

    def test_upgrade_authority_change(self):
        e = mo.diff_program("P", "p", self.A, dict(self.A, upgrade_authority=PDA))[0]
        self.assertEqual((e["severity"], e["daxa"]), ("높음", mo.DAXA_RECHECK))

    def test_upgrade_authority_revoked_is_info(self):
        self.assertEqual(mo.diff_program("P", "p", self.A, dict(self.A, upgrade_authority=None))[0]["severity"], "정보")

    def test_redeploy(self):
        e = mo.diff_program("P", "p", self.A, dict(self.A, slot=200))[0]
        self.assertEqual((e["severity"], e["daxa"]), ("높음", mo.DAXA_PROGRAM))

    def test_unreadable(self):
        self.assertEqual(mo.diff_program("P", "p", self.A, None)[0]["severity"], "치명")


class TestMultisig(unittest.TestCase):
    def test_token_multisig_down_to_one(self):
        b = dict(BASE_TM, m=1)
        ev = mo.diff_token_multisig("T 발행", "x", BASE_TM, b)
        self.assertEqual(ev[0]["severity"], "치명")

    def test_token_multisig_signer_swap(self):
        b = dict(BASE_TM, signers=[PDA, PDA2, HOOK])
        self.assertEqual(mo.diff_token_multisig("T", "x", BASE_TM, b)[0]["what"], "내장 멀티시그 서명자 변경")

    def test_token_multisig_unreadable(self):
        self.assertEqual(mo.diff_token_multisig("T", "x", BASE_TM, None)[0]["severity"], "치명")

    def test_squads_threshold_to_one(self):
        ev = mo.diff_squads("T", "s", BASE_SQ, dict(BASE_SQ, threshold=1))
        self.assertEqual(ev[0]["severity"], "치명")

    def test_squads_timelock_cut_and_admin(self):
        b = dict(BASE_SQ, time_lock_sec=0, config_authority=KEY)
        whats = {e["what"] for e in mo.diff_squads("T", "s", BASE_SQ, b)}
        self.assertIn("Squads 타임락 줄어듦", whats)
        self.assertIn("Squads 구성 변경 관리자 생김/바뀜", whats)

    def test_squads_member_change(self):
        b = dict(BASE_SQ, members=[[PDA, 7], [PDA2, 7], [HOOK, 7]])
        e = mo.diff_squads("T", "s", BASE_SQ, b)[0]
        self.assertEqual(e["what"], "Squads 구성원 변경")
        self.assertIn("빠짐 1, 새로 1", e["after"])

    def test_token_multisig_raised_is_medium(self):
        e = mo.diff_token_multisig("T", "x", BASE_TM, dict(BASE_TM, m=3))[0]
        self.assertEqual((e["severity"], e["daxa"]), ("중간", mo.DAXA_MAINT))

    def test_squads_same(self):
        self.assertEqual(mo.diff_squads("T", "s", BASE_SQ, copy.deepcopy(BASE_SQ)), [])


class TestEnrichMultisig(unittest.TestCase):
    def test_new_holder_one_of_n_multisig_becomes_critical(self):
        orig_get, orig_cls = ra.get_accounts, ra.classify
        ra.get_accounts = lambda addrs, enc: {a: None for a in addrs}
        ra.classify = lambda a, acct: ({"kind": "spl_multisig", "multisig_m_of_n": "3/5"} if a == PDA   # 이전 보유자 3/5
                                       else {"kind": "spl_multisig", "multisig_m_of_n": "1/5"})
        try:
            ev = mo.diff_mint("T", "m", BASE_MINT, changed(mintAuthority=PDA2))
            mo.enrich(ev)
        finally:
            ra.get_accounts, ra.classify = orig_get, orig_cls
        self.assertEqual(ev[0]["severity"], "치명")
        self.assertIn("1/5", ev[0]["what"])


class TestEnrichStrengthen(unittest.TestCase):
    def test_back_to_stronger_multisig_is_medium(self):
        orig_get, orig_cls = ra.get_accounts, ra.classify
        ra.get_accounts = lambda addrs, enc: {a: None for a in addrs}
        ra.classify = lambda a, acct: ({"kind": "spl_multisig", "multisig_m_of_n": "1/5"} if a == PDA
                                       else {"kind": "spl_multisig", "multisig_m_of_n": "3/5"})
        try:
            ev = mo.diff_mint("T", "m", BASE_MINT, changed(mintAuthority=PDA2))  # 1/5(PDA) → 3/5(PDA2)
            mo.enrich(ev)
        finally:
            ra.get_accounts, ra.classify = orig_get, orig_cls
        self.assertEqual(ev[0]["severity"], "중간")  # 보유자 변경은 방향과 상관없이 최소 중간
        self.assertIn("필요 서명 1명 → 3명", ev[0]["what"])
        self.assertEqual(ev[0]["daxa"], mo.DAXA_RECORD)


class TestEnrichSameStrength(unittest.TestCase):
    def test_one_of_five_to_one_of_six_stays_high(self):
        orig_get, orig_cls = ra.get_accounts, ra.classify
        ra.get_accounts = lambda addrs, enc: {a: None for a in addrs}
        ra.classify = lambda a, acct: ({"kind": "spl_multisig", "multisig_m_of_n": "1/5"} if a == PDA
                                       else {"kind": "spl_multisig", "multisig_m_of_n": "1/6"})
        try:
            ev = mo.diff_mint("T", "m", BASE_MINT, changed(mintAuthority=PDA2))
            mo.enrich(ev)
        finally:
            ra.get_accounts, ra.classify = orig_get, orig_cls
        self.assertEqual(ev[0]["severity"], "높음")
        self.assertIn("필요 서명 1명 그대로", ev[0]["what"])
        self.assertEqual(ev[0]["daxa"], mo.DAXA_RECHECK)


class TestEnrich(unittest.TestCase):
    def test_new_holder_single_key_becomes_critical(self):
        orig = ra.get_accounts
        ra.get_accounts = lambda addrs, enc: {a: None for a in addrs}  # 계정 데이터 없음 → 곡선 판정만
        try:
            ev = mo.diff_mint("T", "m", BASE_MINT, changed(mintAuthority=KEY))
            mo.enrich(ev)
        finally:
            ra.get_accounts = orig
        self.assertEqual(ev[0]["severity"], "치명")
        self.assertTrue(ev[0]["what"].endswith("키 하나로 넘어감"))


class TestAlert(unittest.TestCase):
    EV = {"at": "2026-11-19T16:19:33+09:00", "severity": "치명", "token": "DEMO", "what": "추가 발행 권한 보유자 변경",
          "before": PDA, "after": KEY, "daxa": mo.DAXA_RECHECK, "address": PDA2, "txs": ["5s2iBiop93pz"],
          "report_file": "event-x.html"}

    def test_alert_supply_uses_decimals(self):
        ev = dict(self.EV, what="공급량 급증", before=1_000_000_000_000, after=1_500_000_000_000, decimals=6)
        self.assertIn("1,000,000 → 1,500,000", mo.alert_text(ev, "devnet"))

    def test_alert_text_has_links_and_report(self):
        t = mo.alert_text(self.EV, "devnet")
        self.assertIn("[치명] DEMO", t)
        self.assertIn("?cluster=devnet", t)
        self.assertIn("이 민트 거래:", t)
        self.assertIn("event-x.html", t)

    def test_alert_tx_formats(self):
        for txs in (["SIGA"], [["SIGA", 1795148583]], [{"sig": "SIGA", "time": 1, "kinds": ["발행"], "match": True}]):
            t = mo.alert_text(dict(self.EV, txs=txs), "devnet")
            self.assertIn("/tx/SIGA?cluster=devnet", t)  # 재감사 중 발견: [서명, 시각] 꼴이면 링크가 깨졌다
        self.assertIn("이번 사건 거래:", t)

    def test_severity_filter(self):
        evs = [dict(self.EV, severity=s) for s in ("치명", "높음", "중간", "낮음", "정보")]
        self.assertEqual(len(mo.to_notify(evs)), 3)

    def test_chunks_respect_limit(self):
        parts = mo.chunks(["가" * 1500, "나" * 1500, "다" * 10], 1900)
        self.assertTrue(all(len(p) <= 1900 for p in parts))
        self.assertEqual(len(parts), 2)

    def test_post_error_hides_url(self):
        class R:
            status_code = 404
        orig = mo.requests.post
        mo.requests.post = lambda *a, **k: R()
        try:
            with self.assertRaises(RuntimeError) as cm:
                mo._post("https://discord.com/api/webhooks/123/SECRET", {}, "디스코드")
        finally:
            mo.requests.post = orig
        self.assertNotIn("SECRET", str(cm.exception))


# ---------------- Squads 제안 사전 경보(2026-11-30) ----------------
import read_proposals as rp  # noqa: E402

rp.SIMULATE = False  # 시험은 RPC를 부르지 않는다

MS = "7AyrFeSL72DCB98knQh33hHre1sUmBAQodwmHfX5qP7D"   # 형식만 쓰는 주소
MINT = "5ZKvJDK6ALKEAVEFP1snw7nMN1zxMS4hUwJfKt1Q8rH2"
B = lambda a: ra.b58decode(a)
u32 = lambda n: n.to_bytes(4, "little")


def enc_proposal(ms, idx, status, ts=1_700_000_000, approved=(), rejected=()):
    tag = rp.STATUS.index(status)
    body = B(ms) + idx.to_bytes(8, "little") + bytes([tag]) + (b"" if status == "Executing" else ts.to_bytes(8, "little", signed=True))
    body += b"\x01" + u32(len(approved)) + b"".join(B(k) for k in approved) + u32(len(rejected)) + b"".join(B(k) for k in rejected) + u32(0)
    return rp.D_PROPOSAL + body


def enc_vault_tx(ms, idx, keys, ixs):
    msg = bytes([1, 1, 0]) + u32(len(keys)) + b"".join(B(k) for k in keys)
    msg += u32(len(ixs)) + b"".join(bytes([p]) + u32(len(a)) + bytes(a) + u32(len(d)) + d for p, a, d in ixs) + u32(0)
    return rp.D_VTX + B(ms) + B(KEY) + idx.to_bytes(8, "little") + b"\xff\x00\xfe" + u32(0) + msg


def enc_config_tx(ms, idx, actions):
    return rp.D_CTX + B(ms) + B(KEY) + idx.to_bytes(8, "little") + b"\xff" + u32(len(actions)) + b"".join(actions)


CTX = {"mints": {MINT: "DEMO"}, "programs": {}, "programdata": {}, "auth_programs": {}}


class TestProposalDecode(unittest.TestCase):
    def test_proposal_roundtrip(self):
        d = rp.decode_proposal(enc_proposal(MS, 7, "Active", approved=[KEY]))
        self.assertEqual((d["multisig"], d["index"], d["status"], len(d["approved"])), (MS, 7, "Active", 1))
        self.assertEqual(rp.decode_proposal(enc_proposal(MS, 7, "Executing"))["status_ts"], None)  # 값 없는 상태

    def test_set_authority_on_watched_mint_is_high(self):
        data = bytes([6, 0, 1]) + B(PDA2)  # SetAuthority(MintTokens → PDA2)
        tx = rp.decode_transaction(enc_vault_tx(MS, 3, [KEY, MINT, rp.TOKEN], [(2, [1, 0], data)]))
        lvl, lines = rp.summarize(tx, tx["message"]["keys"], CTX)
        self.assertEqual(lvl, "높음")
        self.assertIn("DEMO 추가 발행 권한 → GwH3…WbuU", lines[0])

    def test_mint_to_and_other_token(self):
        tx = rp.decode_transaction(enc_vault_tx(MS, 3, [KEY, MINT, HOOK, rp.TOKEN], [(3, [1, 2, 0], bytes([7]) + (5000).to_bytes(8, "little"))]))
        self.assertEqual(rp.summarize(tx, tx["message"]["keys"], CTX), ("높음", ["DEMO 발행 5,000(최소 단위)"]))
        other = rp.decode_transaction(enc_vault_tx(MS, 3, [KEY, HOOK, rp.TOKEN], [(2, [1, 0], bytes([6, 0, 0]))]))
        self.assertEqual(rp.summarize(other, other["message"]["keys"], CTX)[0], "정보")

    def test_program_upgrade_on_watched_program(self):
        pd = rp.programdata_of(HOOK)
        ctx = dict(CTX, programdata={pd: "프로그램 X(DEMO)"})
        tx = rp.decode_transaction(enc_vault_tx(MS, 3, [KEY, pd, HOOK, rp.LOADER_UP], [(3, [1, 2], u32(3))]))
        self.assertEqual(rp.summarize(tx, tx["message"]["keys"], ctx), ("높음", ["프로그램 X(DEMO) 업그레이드(다시 배포)"]))

    def test_anchor_name_on_authority_program(self):
        ctx = dict(CTX, auth_programs={HOOK: "프로그램 OFT(DEMO)"})
        tx = rp.decode_transaction(enc_vault_tx(MS, 3, [KEY, HOOK], [(1, [0], rp.disc("global", "set_peer_config") + b"\x00")]))
        self.assertEqual(rp.summarize(tx, tx["message"]["keys"], ctx), ("높음", ["프로그램 OFT(DEMO): 상대 체인 설정 변경(set_peer_config)"]))
        tx2 = rp.decode_transaction(enc_vault_tx(MS, 3, [KEY, HOOK], [(1, [0], b"\x01" * 8)]))
        self.assertEqual(rp.summarize(tx2, tx2["message"]["keys"], ctx)[0], "중간")  # 이름 모르는 명령

    def test_config_threshold_change(self):
        tx = rp.decode_transaction(enc_config_tx(MS, 4, [bytes([2]) + (1).to_bytes(2, "little"), bytes([6, 0])]))
        self.assertEqual(rp.summarize(tx, [], CTX), ("높음", ["멀티시그 승인 기준 변경 → 1", "멀티시그 임대료 수거자 변경"]))

    def test_repeated_lines_collapsed(self):
        self.assertEqual(rp.dedupe(["a", "a", "b", "a"]), ["a × 2", "b", "a"])

    def test_short_data_raises(self):
        with self.assertRaises(ValueError):
            rp.decode_proposal(enc_proposal(MS, 1, "Active")[:30])


def item(status, level="높음", approved=1, ts=1_700_000_000):
    return {"status": status, "status_ts": ts, "approved": approved, "rejected": 0, "kind": "vault", "level": level,
            "lines": ["DEMO 추가 발행 권한 → GwH3…WbuU"], "proposal": "P"}


class TestProposalDiff(unittest.TestCase):
    W = {"vault_of": {MS: PDA}}
    LABELS = {PDA: "DEMO 발행"}
    NOW = 1_700_000_000 + 86400

    def d(self, prev, cur):
        return mo.diff_proposals(prev, cur, self.W, self.LABELS, {MS: 3}, now_ts=self.NOW)

    def test_baseline_fresh_high_is_medium(self):
        ev = self.d(None, {MS: {"tx_index": 5, "items": {"5": item("Active")}}})
        self.assertEqual([e["severity"] for e in ev], ["중간"])
        self.assertIn("감시 시작 때 이미 진행 중", ev[0]["what"])
        self.assertIn("(승인 1/3)", ev[0]["what"])
        self.assertEqual(ev[0]["token"], "DEMO 발행 Squads")

    def test_baseline_old_or_low_items(self):
        old = self.d(None, {MS: {"tx_index": 5, "items": {"5": item("Active", ts=1_600_000_000)}}})
        self.assertEqual([e["severity"] for e in old], ["정보"])
        self.assertEqual(self.d(None, {MS: {"tx_index": 5, "items": {"5": item("Active", level="정보")}}}), [])
        self.assertEqual(self.d(None, {MS: {"tx_index": 5, "items": {"5": item("Executed")}}}), [])

    def test_new_pending_high_is_pre_alert(self):
        prev = {MS: {"tx_index": 4, "items": {}}}
        ev = self.d(prev, {MS: {"tx_index": 5, "items": {"5": item("Active")}}})
        self.assertEqual([(e["severity"], e["daxa"]) for e in ev], [("높음", mo.DAXA_PRE)])
        self.assertTrue(ev[0]["what"].startswith("사전 경보: Squads 제안 #5 투표 중"))
        self.assertEqual(len(mo.to_notify(ev)), 1)

    def test_status_changes(self):
        prev = {MS: {"tx_index": 5, "items": {"5": item("Active")}}}
        appr = self.d(prev, {MS: {"tx_index": 5, "items": {"5": item("Approved", approved=3)}}})
        self.assertEqual([e["severity"] for e in appr], ["높음"])
        self.assertIn("승인 완료", appr[0]["what"])
        done = self.d({MS: {"tx_index": 5, "items": {"5": item("Approved", approved=3)}}},
                      {MS: {"tx_index": 5, "items": {"5": item("Executed", approved=3)}}})
        self.assertEqual([e["severity"] for e in done], ["정보"])

    def test_more_approvals_is_info(self):
        prev = {MS: {"tx_index": 5, "items": {"5": item("Active", approved=1)}}}
        ev = self.d(prev, {MS: {"tx_index": 5, "items": {"5": item("Active", approved=2)}}})
        self.assertEqual([(e["severity"], e["before"], e["after"]) for e in ev], [("정보", 1, 2)])

    def test_no_change_no_event(self):
        prev = {MS: {"tx_index": 5, "items": {"5": item("Active")}}}
        self.assertEqual(self.d(prev, {MS: {"tx_index": 5, "items": {"5": item("Active")}}}), [])

    def test_event_carries_touched_mint(self):
        it = dict(item("Active"), mints=[MINT])
        ev = self.d({MS: {"tx_index": 4, "items": {}}}, {MS: {"tx_index": 5, "items": {"5": it}}})
        self.assertEqual(ev[0]["mint"], MINT)
        self.assertEqual(ev[0]["address"], "P")  # 탐색기 링크는 제안 계정

    def test_approved_wording_not_doubled(self):
        prev = {MS: {"tx_index": 5, "items": {"5": item("Active")}}}
        ev = self.d(prev, {MS: {"tx_index": 5, "items": {"5": item("Approved", approved=3)}}})
        self.assertEqual(ev[0]["what"].count("승인 완료"), 1)
        self.assertTrue(ev[0]["what"].startswith("사전 경보: "))


import bridge_provenance as bp  # noqa: E402


class TestProvenance(unittest.TestCase):
    """2026-11-30: 브릿지 발행 출처 확인. RPC·API 없이 조회 결과를 바꿔 끼워 판정만 본다."""
    W = {"tokens": {MINT: {"symbol": "APE", "bridge": {"label": "LayerZero OFT", "authority": PDA, "kind": "layerzero_oft"}}}}
    PREV = {"taken_at": "2026-11-29T17:25:39+09:00"}
    CUR = {"taken_at": "2026-11-29T17:30:44+09:00"}

    def bridge_event(self, sev="중간"):
        return {"severity": sev, "token": "APE", "what": "공급량 2.43% 증가(직전 비교 이후, 브릿지 발행 구조: LayerZero OFT)",
                "before": 1000, "after": 1100, "daxa": mo.DAXA_BRIDGE, "address": MINT, "decimals": 0, "bridge": "LayerZero OFT"}

    def fake(self, status, txs=None):
        return lambda *a, **k: {"status": status, "method": "LayerZero Scan", "minted": 100, "traced": 100 if status == "확인" else 0,
                                "partial": False, "txs": txs or [{"sig": "S", "amount": 100, "found": status == "확인",
                                                                   "src": "이더리움" if status == "확인" else None, "src_tx": "0xabc", "dvn": 3}]}

    def test_confirmed_keeps_medium_and_annotates(self):
        e = self.bridge_event("높음")
        extra, pending = mo.apply_provenance([e], self.PREV, self.CUR, self.W, check=self.fake("확인"))
        self.assertEqual((extra, pending), ([], []))
        self.assertEqual(e["severity"], "중간")
        self.assertIn("출처 확인(LayerZero Scan): 이더리움에서 온 메시지 1건, 발행 100, 필수 검증자 3곳", e["what"])
        self.assertEqual(e["provenance"]["txs"][0]["src_tx"], "0xabc")

    def test_waiting_goes_to_pending_then_escalates(self):
        e = self.bridge_event()
        _, pending = mo.apply_provenance([e], self.PREV, self.CUR, self.W, check=self.fake("대기"), now_ts=1000)
        self.assertEqual(len(pending), 1)
        self.assertIn("출처 확인 대기", e["what"])
        still, p2 = mo.apply_provenance([], {"provenance_pending": pending}, self.CUR, self.W, check=self.fake("대기"), now_ts=1000 + 600)
        self.assertEqual((still, len(p2)), ([], 1))
        late, p3 = mo.apply_provenance([], {"provenance_pending": pending}, self.CUR, self.W, check=self.fake("대기"),
                                       now_ts=1000 + mo.PROV_WAIT_SEC)
        self.assertEqual([x["severity"] for x in late], ["높음"])
        self.assertEqual(late[0]["daxa"], mo.DAXA_UNTRACED)
        self.assertIn("출처 미확인", late[0]["what"])
        self.assertEqual(p3, [])

    def test_pending_resolved_is_info(self):
        job = {"mint": MINT, "symbol": "APE", "kind": "layerzero_oft", "authority": PDA, "since": "a", "until": "2026-11-29T17:30:44",
               "increase": 100, "decimals": 0, "first": 0, "label": "LayerZero OFT"}
        done, p = mo.apply_provenance([], {"provenance_pending": [job]}, self.CUR, self.W, check=self.fake("확인"), now_ts=100)
        self.assertEqual([x["severity"] for x in done], ["정보"])
        self.assertTrue(done[0]["what"].startswith("공급 증가(17:30 감지분) 출처 확인"))

    def test_lookup_error_is_waiting(self):
        def boom(*a, **k):
            raise RuntimeError("API down")
        e = self.bridge_event()
        _, pending = mo.apply_provenance([e], self.PREV, self.CUR, self.W, check=boom)
        self.assertEqual(len(pending), 1)

    def test_summary_texts(self):
        self.assertEqual(bp.summary({"status": "조회 수단 없음"}), "출처 조회 수단 없음(미대조)")
        wait = {"status": "대기", "method": "Wormholescan", "txs": [{"found": True}, {"found": False}], "partial": False}
        self.assertEqual(bp.summary(wait), "출처 확인 대기(Wormholescan): 발행 거래 2건 중 1건 출처 미확인")

    def test_check_requires_all_traced_and_amount(self):
        orig = bp.mint_txs
        bp.mint_txs = lambda *a, **k: ([{"sig": "A", "amount": 60}, {"sig": "B", "amount": 40}], False)
        try:
            ok = bp.check("layerzero_oft", MINT, PDA, "2026-11-29T17:25:39+09:00", "2026-11-29T17:30:44+09:00", 100,
                          lookups={"LayerZero Scan": lambda s: {"found": True, "src": "이더리움"}})
            half = bp.check("layerzero_oft", MINT, PDA, "2026-11-29T17:25:39+09:00", "2026-11-29T17:30:44+09:00", 100,
                            lookups={"LayerZero Scan": lambda s: {"found": s == "A", "src": "이더리움"}})
            short = bp.check("layerzero_oft", MINT, PDA, "2026-11-29T17:25:39+09:00", "2026-11-29T17:30:44+09:00", 150,
                             lookups={"LayerZero Scan": lambda s: {"found": True, "src": "이더리움"}})
        finally:
            bp.mint_txs = orig
        self.assertEqual([ok["status"], half["status"], short["status"]], ["확인", "대기", "대기"])
        self.assertEqual(bp.check("unknown_bridge", MINT, PDA, "x", "y", 1)["status"], "조회 수단 없음")
        self.assertEqual(bp.METHOD["ccip"], "CCIP API")  # 2026-11-30 검토: CCIP 공식 API 연결


import read_program_settings as rps  # noqa: E402


def enc_oft_store(mint, admin, paused=False):
    return (rps.D["OFTStore"] + b"\x00" + (1000).to_bytes(8, "little") + B(mint) + B(PDA) + B(PDA2) + b"\xff" + bytes(8)
            + B(admin) + (0).to_bytes(2, "little") + bytes([1 if paused else 0]) + b"\x00" + b"\x00")


def enc_ntt_config(mint, owner, threshold=1, pending=None, paused=False):
    return (rps.D["Config"] + b"\xfe" + B(owner) + (b"\x01" + B(pending) if pending else b"\x00") + B(mint) + B(rp.TOKEN)
            + b"\x01" + (1).to_bytes(2, "little") + b"\x02" + bytes([threshold]) + (3).to_bytes(16, "little") + bytes([paused]) + B(PDA))


def enc_peer_config(addr32, inbound=None):
    rl = lambda c: b"\x01" + c.to_bytes(8, "little") + bytes(8) + (5).to_bytes(8, "little") + bytes(8)
    return (rps.D["PeerConfig"] + addr32 + (0).to_bytes(4, "little") + (0).to_bytes(4, "little") + b"\x00"
            + (rl(inbound) if inbound is not None else b"\x00") + b"\x00" + b"\xff")


class TestProgramSettings(unittest.TestCase):
    """2026-11-30: 브릿지 프로그램 안 설정. 원문 구조로 만든 가짜 계정으로 해독·비교만 본다."""
    def test_decoders(self):
        d = rps.decode_oft_store(enc_oft_store(MINT, KEY, paused=True))
        self.assertEqual((d["mint"], d["admin"], d["paused"], d["pauser"]), (MINT, KEY, True, None))
        n = rps.decode_ntt_config(enc_ntt_config(MINT, KEY, threshold=2, pending=PDA2))
        self.assertEqual((n["owner"], n["pending_owner"], n["threshold"], n["enabled_transceivers"], n["mode"]), (KEY, PDA2, 2, 3, 1))
        p = rps.decode_peer("oft_store", enc_peer_config(b"\xab" * 32, inbound=1000))
        self.assertEqual((p["address"], p["inbound"]), ("ab" * 32, [1000, 5]))
        with self.assertRaises(ValueError):
            rps.decode_oft_store(enc_oft_store(MINT, KEY)[:60])

    TG = {"S": {"kind": "oft_store", "program": "P", "tokens": ["PYUSD"]}, "N": {"kind": "ntt_config", "program": "Q", "tokens": ["AAVE"]}}
    META = {"PEER1": {"program": "P", "kind": "oft_store", "owner": "S", "chain": "이더리움"},
            "PEER2": {"program": "P", "kind": "oft_store", "owner": None, "chain": None}}

    def snap(self, admin=KEY, paused=False, owner=PDA, threshold=2, pending=None, peer1="aa", peer2="bb", inbound=[10, 1], extra=None):
        st = {"settings": {"S": {"mint": MINT, "admin": admin, "paused": paused, "pauser": None, "unpauser": None, "default_fee_bps": 0},
                           "N": {"mint": MINT, "owner": owner, "pending_owner": pending, "mode": 1, "threshold": threshold,
                                 "enabled_transceivers": 3, "paused": False}},
              "peers": {"PEER1": {"address": peer1, "inbound": inbound}, "PEER2": {"address": peer2, "inbound": None}}}
        if extra:
            st["peers"].update(extra)
        return st

    def d(self, prev, cur):
        return [(e["severity"], e["token"], e["what"]) for e in mo.diff_settings(prev, cur, self.TG, self.META)]

    def test_first_run_is_baseline(self):
        self.assertEqual(mo.diff_settings(None, self.snap(), self.TG, self.META), [])
        self.assertEqual(self.d(self.snap(), self.snap()), [])

    def test_admin_change_to_key_is_critical(self):
        ev = self.d(self.snap(admin=PDA2), self.snap(admin=KEY))
        self.assertEqual(ev, [("치명", "PYUSD 브릿지 설정(LayerZero OFT)", "브릿지 관리자 변경 → 개인 키 하나")])
        self.assertEqual(self.d(self.snap(admin=KEY), self.snap(admin=PDA))[0][0], "높음")

    def test_peer_address_change_is_high(self):
        ev = self.d(self.snap(), self.snap(peer1="cc"))
        self.assertEqual(ev, [("높음", "PYUSD 브릿지 설정(LayerZero OFT)", "상대 체인 주소 변경(이더리움): 이 주소에서 온 메시지에 발행된다")])
        other = self.d(self.snap(), self.snap(peer2="dd"))
        self.assertIn("소속 미확인", other[0][1])

    def test_new_peer_pause_threshold_pending(self):
        prev = self.snap()
        meta = dict(self.META, PEER3={"program": "P", "kind": "oft_store", "owner": "S", "chain": "베이스"})
        ev = [(e["severity"], e["what"]) for e in mo.diff_settings(prev, self.snap(extra={"PEER3": {"address": "ee", "inbound": None}}), self.TG, meta)]
        self.assertEqual(ev, [("중간", "새 상대 체인 연결(베이스)")])
        self.assertEqual(self.d(prev, self.snap(paused=True))[0][:1], ("중간",))
        self.assertEqual(self.d(prev, self.snap(threshold=1))[0][0], "높음")
        self.assertEqual(self.d(prev, self.snap(threshold=3))[0][0], "중간")
        self.assertEqual(self.d(prev, self.snap(pending=KEY))[0][:1], ("중간",))

    def test_inbound_limit_removed_is_medium(self):
        self.assertEqual(self.d(self.snap(), self.snap(inbound=None))[0][:1], ("중간",))
        self.assertEqual(self.d(self.snap(), self.snap(inbound=[5, 1]))[0][0], "정보")

    def test_unreadable_settings_and_many_missing_peers(self):
        cur = self.snap()
        cur["settings"]["S"] = None
        self.assertEqual(self.d(self.snap(), cur)[0][0], "치명")
        prev = self.snap(extra={f"X{i}": {"address": "00", "inbound": None} for i in range(8)})
        cur2 = self.snap(extra={f"X{i}": None for i in range(8)})
        self.assertEqual(mo.diff_settings(prev, cur2, self.TG, self.META), [])  # RPC 이상으로 보고 건너뜀


class TestProposalMintsAndSheet(unittest.TestCase):
    def test_touched_mints(self):
        tx = rp.decode_transaction(enc_vault_tx(MS, 3, [KEY, MINT, rp.TOKEN], [(2, [1, 0], bytes([6, 0, 0]))]))
        self.assertEqual(rp.touched_mints(tx, tx["message"]["keys"], CTX), [MINT])
        other = rp.decode_transaction(enc_vault_tx(MS, 3, [KEY, HOOK, rp.TOKEN], [(2, [1, 0], bytes([6, 0, 0]))]))
        self.assertEqual(rp.touched_mints(other, other["message"]["keys"], CTX), [])

    def test_pre_alert_sheet_glance(self):
        import report
        ev = {"severity": "높음", "token": "DEMO 발행 권한 Squads", "daxa": mo.DAXA_PRE,
              "what": "사전 경보: Squads 제안 #1 투표 중(승인 0/2): DEMO 추가 발행 권한 → 멀티시그 B(1/5)(CXQr…yHWj)"}
        g = dict(report.glance({"symbol": "DEMO", "network": "devnet"}, ev, []))
        self.assertTrue(g["무슨 일"].startswith("DEMO 발행 권한 Squads: Squads 제안 #1"))
        self.assertIn("아직 실행되지 않은 제안", g["왜 봐야 하나"])
        self.assertNotIn("승인 기준을 채워", g["왜 봐야 하나"])
        self.assertEqual(report.extra_limits(ev)[1], "토큰 내장 멀티시그는 서명을 체인 밖에서 모으므로 이런 사전 경보가 없다.")


import squads_ws as sw  # noqa: E402

SQ = rp.SQDS
TOK = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"


def logs(*steps):
    """Squads 명령 이름 목록 → 로그 줄(맨 위 호출 아래에 토큰 프로그램 안쪽 호출을 섞는다)."""
    out = [f"Program {SQ} invoke [1]"]
    for n in steps:
        out.append(f"Program log: Instruction: {n}")
    out += [f"Program {TOK} invoke [2]", "Program log: Instruction: SetAuthority", f"Program {TOK} success",
            f"Program {SQ} consumed 1000 of 200000 compute units", f"Program {SQ} success"]
    return out


class TestRealtime(unittest.TestCase):
    """2026-11-30 실시간 구독: 로그에서 Squads 명령만 꺼내고, 한 거래 묶음을 가린다."""

    def test_names_only_squads_level(self):
        self.assertEqual(rp.squads_ix_names(logs("ProposalApprove", "VaultTransactionExecute")),
                         ["ProposalApprove", "VaultTransactionExecute"])  # 안쪽 SetAuthority는 빠진다

    def test_bundle_kinds(self):
        self.assertEqual(rp.bundle_kind(["VaultTransactionCreate", "ProposalCreate", "ProposalApprove", "VaultTransactionExecute"]), "all")
        self.assertEqual(rp.bundle_kind(["ProposalApprove", "VaultTransactionExecute"]), "approve")
        self.assertIsNone(rp.bundle_kind(["VaultTransactionCreate", "ProposalCreate", "ProposalApprove"]))
        self.assertIsNone(rp.bundle_kind(["VaultTransactionExecute"]))

    def test_classify_failed_and_direct(self):
        self.assertIsNone(sw.classify({"err": {"InstructionError": [0, "x"]}, "logs": logs("ProposalApprove")}))
        c = sw.classify({"err": None, "logs": logs("MultisigChangeThreshold")})
        self.assertTrue(c["direct"])
        self.assertFalse(c["exec"])

    def test_ws_url(self):
        self.assertEqual(sw.ws_url("https://api.mainnet-beta.solana.com"), "wss://api.mainnet-beta.solana.com")

    def test_done_without_prewarning_high_is_medium(self):
        d = TestProposalDiff()
        ev = d.d({MS: {"tx_index": 4, "items": {}}}, {MS: {"tx_index": 5, "items": {"5": item("Executed")}}})
        self.assertEqual([e["severity"] for e in ev], ["중간"])
        self.assertTrue(ev[0]["what"].startswith("사전 경보 없이 실행됨"))
        low = d.d({MS: {"tx_index": 4, "items": {}}}, {MS: {"tx_index": 5, "items": {"5": item("Executed", level="정보")}}})
        self.assertEqual([e["severity"] for e in low], ["정보"])

    def test_realtime_marks_bundle(self):
        note = {"ms": MS, "sig": "SIGabcdefgh123", "err": None,
                "logs": logs("VaultTransactionCreate", "ProposalCreate", "ProposalApprove", "VaultTransactionExecute")}
        ok = [(note, sw.classify(note))]
        ev = mo.realtime_events({MS: {"tx_index": 4, "items": {}}}, {MS: {"tx_index": 5, "items": {"5": item("Executed")}}}, ok,
                                TestProposalDiff.W, TestProposalDiff.LABELS, {MS: 3})
        self.assertEqual(len(ev), 1)
        self.assertIn("한 거래로 만들기·승인·실행(사전 경보 불가, 거래 SIGabcde…)", ev[0]["what"])
        self.assertEqual(ev[0]["via"], "실시간")


class TestLzEndpoint(unittest.TestCase):
    """2026-11-30: LayerZero 엔드포인트 명령 해독(set_config의 설정 종류, 감시 OApp 여부)."""
    OAPP = PDA

    def data(self, name, oapp, eid, ctype=None):
        b = rp.disc("global", name) + ra.b58decode(oapp) + eid.to_bytes(4, "little")
        return b + (ctype.to_bytes(4, "little") + (0).to_bytes(4, "little") if ctype is not None else (0).to_bytes(40, "little"))

    def ctx(self, watched=True):
        return {"mints": {}, "programs": {}, "programdata": {}, "auth_programs": {},
                "oapps": {self.OAPP: "LAYER"} if watched else {}, "lz_eids": {30101: "이더리움"}}

    def test_receive_dvn_config_watched_is_high(self):
        lv, txt = rp.classify_ix(rp.LZ_ENDPOINT, [], self.data("set_config", self.OAPP, 30101, 3), self.ctx())
        self.assertEqual(lv, "높음")
        self.assertEqual(txt, "LayerZero LAYER OFT: 받기 검증자(DVN) 설정 이더리움 경로(set_config)")

    def test_send_config_and_unwatched_are_lower(self):
        self.assertEqual(rp.classify_ix(rp.LZ_ENDPOINT, [], self.data("set_config", self.OAPP, 30101, 2), self.ctx())[0], "중간")
        self.assertEqual(rp.classify_ix(rp.LZ_ENDPOINT, [], self.data("set_config", self.OAPP, 30101, 3), self.ctx(False))[0], "중간")

    def test_receive_library_and_delegate(self):
        self.assertEqual(rp.classify_ix(rp.LZ_ENDPOINT, [], self.data("set_receive_library", self.OAPP, 30101), self.ctx())[0], "높음")
        self.assertEqual(rp.classify_ix(rp.LZ_ENDPOINT, [self.OAPP], rp.disc("global", "set_delegate") + bytes(32), self.ctx())[0], "높음")


class TestVerifyPaths(unittest.TestCase):
    """2026-11-30 검증 경로: LayerZero 받기 검증자(DVN)·라이브러리·위임자, NTT 중계기 상대 주소."""
    O = PDA                      # OFT 설정 계정(= OApp)
    LABS, HORIZEN, CANARY = "4VDjp6XQaxoZf5RGwiPU9NR1EXSZn2TP4ATMmiSzLfhb", "HR9NQKK1ynW9NzgdM37dU5CBtqRHTukmbMKS7qkwSkHX", "7jMeX5mzXnSSKYd8DxBDP4xMnkNFZZZm5W28FWUTbwU3"
    TG = {PDA: {"kind": "oft_store", "program": "P", "tokens": ["LAYER"]}}
    VM = {"REG": {"kind": "oapp_registry", "owner": PDA, "num": None, "chain": None, "program": "E"},
          "RC": {"kind": "recv_config", "owner": PDA, "num": 30101, "chain": "이더리움", "program": "U"},
          "RCD": {"kind": "recv_config_default", "owner": None, "num": 30101, "chain": "이더리움", "program": "U"},
          "RL": {"kind": "recv_lib", "owner": PDA, "num": 30101, "chain": "이더리움", "program": "E"},
          "RLD": {"kind": "recv_lib_default", "owner": None, "num": 30101, "chain": "이더리움", "program": "E"},
          "TP": {"kind": "ntt_tpeer", "owner": PDA, "num": 2, "chain": "이더리움", "program": "T"}}

    def uln(self, req, opt=(), th=0, conf=0):
        return {"confirmations": conf, "required_dvn_count": len(req) or 0, "optional_dvn_count": len(opt), "optional_dvn_threshold": th,
                "required_dvns": sorted(req), "optional_dvns": sorted(opt)}

    def snap(self, req, delegate=PDA, lib=None, tpeer="aa" * 32, default_req=None):
        uln_lib = next(iter(rps.lib_ok()))
        return {"verify": {"REG": {"delegate": delegate}, "RC": self.uln(req) if req is not None else None,
                           "RCD": self.uln(default_req or [self.LABS, self.HORIZEN]),
                           "RL": {"lib": lib or rps.ZERO, "timeout": None}, "RLD": {"lib": uln_lib, "timeout": None},
                           "TP": {"address": tpeer}}}

    def d(self, a, b):
        return mo.diff_verify(a, b, self.TG, self.VM)

    def test_effective_uses_default_when_custom_zero(self):
        eff = rps.effective_uln(None, self.uln([self.LABS, self.HORIZEN]))
        self.assertEqual((eff["required_dvns"], eff["source"]), (sorted([self.LABS, self.HORIZEN]), "기본"))
        nil = dict(self.uln([]), required_dvn_count=255)  # '없음'이면 기본값도 안 쓴다 → 검증자 0이면 None
        self.assertIsNone(rps.effective_uln(nil, self.uln([self.LABS])))

    def test_required_dvn_removed_is_high(self):
        ev = self.d(self.snap([self.LABS, self.HORIZEN, self.CANARY]), self.snap([self.LABS, self.HORIZEN]))
        self.assertEqual([e["severity"] for e in ev], ["높음"])
        self.assertIn("필요 3곳 → 2곳", ev[0]["what"])
        self.assertIn("빠짐 [Canary]", ev[0]["what"])

    def test_dvn_added_is_medium(self):
        ev = self.d(self.snap([self.LABS, self.HORIZEN]), self.snap([self.LABS, self.HORIZEN, self.CANARY]))
        self.assertEqual([e["severity"] for e in ev], ["중간"])

    def test_default_change_is_marked(self):
        ev = self.d(self.snap(None, default_req=[self.LABS, self.HORIZEN, self.CANARY]), self.snap(None, default_req=[self.LABS, self.HORIZEN]))
        self.assertEqual([e["severity"] for e in ev], ["높음"])
        self.assertIn("LayerZero 기본 설정이 바뀜", ev[0]["what"])

    def test_down_to_single_dvn_is_critical(self):
        # 2026-12-01: 필요 검증자가 1곳으로 줄면 치명(KelpDAO 2026-04 설정)
        ev = self.d(self.snap([self.LABS, self.HORIZEN]), self.snap([self.LABS]))
        self.assertEqual([e["severity"] for e in ev], ["치명"])
        self.assertIn("필요 2곳 → 1곳", ev[0]["what"])
        self.assertIn("검증자 한 곳만 속이면 통과", ev[0]["what"])
        ev = self.d(self.snap(None, default_req=[self.LABS, self.HORIZEN]), self.snap(None, default_req=[self.LABS]))
        self.assertEqual([e["severity"] for e in ev], ["치명"])  # 기본 설정이 1곳으로 줄어도
        # 이미 1곳이던 경로에서 검증자만 바뀌면(줄지 않음) 치명이 아니다
        ev = self.d(self.snap([self.LABS]), self.snap([self.HORIZEN]))
        self.assertEqual([e["severity"] for e in ev], ["높음"])

    def test_delegate_to_key_is_critical(self):
        ev = self.d(self.snap([self.LABS, self.HORIZEN]), self.snap([self.LABS, self.HORIZEN], delegate=PDA2))
        self.assertEqual([e["severity"] for e in ev], ["치명"])
        self.assertIn("위임자 변경", ev[0]["what"])

    def test_custom_receive_library_is_high(self):
        ev = self.d(self.snap([self.LABS, self.HORIZEN]), self.snap([self.LABS, self.HORIZEN], lib=PDA2))
        self.assertEqual([e["severity"] for e in ev], ["높음"])
        self.assertIn("기본 검증(ULN302)이 아닌", ev[0]["what"])

    def test_ntt_transceiver_peer_change(self):
        ev = self.d(self.snap([self.LABS]), self.snap([self.LABS], tpeer="bb" * 32))
        self.assertEqual([(e["severity"], e["token"]) for e in ev], [("높음", "LAYER 브릿지 검증(Wormhole NTT 중계기)")])

    def test_no_baseline_no_events(self):
        self.assertEqual(self.d({"settings": {}}, self.snap([self.LABS])), [])


class TestRealtimeAccounts(unittest.TestCase):
    """2026-11-30 민트·토큰 내장 멀티시그·프로그램 데이터 실시간 알림 → 바로 비교할지."""
    M = "So11111111111111111111111111111111111111112"

    def acct(self, auth="AAA", supply=1000, ext=None):
        return {"owner": TOK, "data": {"parsed": {"info": {"mintAuthority": auth, "freezeAuthority": None, "supply": str(supply), "decimals": 6,
                                                           "extensions": ext or []}}}}

    def prev(self, auth="AAA", supply=1000):
        return {"mints": {self.M: mo.snap_mint(self.acct(auth, supply))}, "token_multisigs": {"MS": {"m": 3, "n": 5, "signers": ["a"]}}}

    def run_(self, n, prev=None):
        return mo.realtime_other([n], prev or self.prev(), {self.M: "WSOL"})

    def test_authority_change_triggers(self):
        why = self.run_({"type": "account", "tag": "mint", "addr": self.M, "value": self.acct("BBB")})
        self.assertEqual(why, ["WSOL 민트의 권한·확장 칸이 바뀜"])

    def test_small_supply_change_ignored_big_triggers(self):
        self.assertEqual(self.run_({"type": "account", "tag": "mint", "addr": self.M, "value": self.acct(supply=1005)}), [])
        why = self.run_({"type": "account", "tag": "mint", "addr": self.M, "value": self.acct(supply=1020)})
        self.assertEqual(why, ["WSOL 공급량 2.00% 증가(지난 비교 대비)"])

    def test_token_multisig_change_triggers(self):
        raw = bytes([2, 5, 1]) + bytes(32 * 11)
        import base64 as b64
        why = mo.realtime_other([{"type": "account", "tag": "token_multisig", "addr": "MS", "value": {"data": [b64.b64encode(raw).decode(), "base64"]}}],
                                self.prev(), {"MS": "DEMO 멀티시그 A"})
        self.assertEqual(why, ["DEMO 멀티시그 A 토큰 내장 멀티시그의 서명자·기준이 바뀜"])

    def test_programdata_logs(self):
        ok = {"type": "logs", "tag": "programdata", "addr": "PD", "sig": "SIG12345678", "err": None}
        self.assertEqual(mo.realtime_other([ok], self.prev(), {"PD": "oft(ZAMA)"}), ["oft(ZAMA) 프로그램 데이터 계정이 든 거래 SIG12345…"])
        self.assertEqual(mo.realtime_other([dict(ok, err={"x": 1})], self.prev()), [])


class TestProposalImpact(unittest.TestCase):
    """제안 영향 미리보기(2026-12-01): 대기 제안이 실행되면 토큰별 최소 서명이 어떻게 바뀌는지.
    뒤 세 시험은 저장소의 권한 지도 자료(ORCA 발행 권한 = Squads 5/9, 타임락 24시간, 최소 서명 6명)를 쓴다."""
    ORCA_MS = "BQsDWkL417U4tVE2sDnPks469pKdm6YzFgKH77doiEjF"
    ORCA = "orcaEKTdK7LKz57vaAYr9QeNsVEPfiu6QeMU1kektZE"

    def test_effects_config(self):
        tx = {"kind": "config", "multisig": "MS", "actions": [{"type": "구성원 추가", "member": KEY, "mask": 7},
                                                              {"type": "승인 기준 변경", "value": 3},
                                                              {"type": "임대료 수거자 변경", "value": None}]}
        self.assertEqual(rp.effects(tx, [], {}), [{"t": "squads", "multisig": "MS", "actions": [
            {"op": "add", "member": KEY, "mask": 7}, {"op": "threshold", "value": 3}]}])

    def test_effects_vault_instructions(self):
        new = ra.b58encode(bytes(range(32)))
        keys = [rp.TOKEN, MINT, KEY, rp.LOADER_UP, "PD", "NEW"]
        msg = {"instructions": [{"prog": 0, "accts": [1, 2], "data": bytes([6, 0, 1]) + bytes(range(32))},   # 발행 권한 → new
                                {"prog": 0, "accts": [1, 2], "data": bytes([6, 1, 0])},                    # 동결 권한 해제
                                {"prog": 3, "accts": [4, 2, 5], "data": (4).to_bytes(4, "little")}]}       # 업그레이드 권한 → NEW
        ef = rp.effects({"kind": "vault", "message": msg}, keys, {"mints": {MINT: "DEMO"}})
        self.assertEqual(ef, [{"t": "mint_auth", "mint": MINT, "field": "mintAuthority", "new": new},
                              {"t": "mint_auth", "mint": MINT, "field": "freezeAuthority", "new": None},
                              {"t": "upgrade_auth", "programdata": "PD", "new": "NEW"}])
        self.assertEqual(rp.effects({"kind": "vault", "message": msg}, keys, {"mints": {}})[0]["t"], "upgrade_auth")  # 감시 밖 민트는 뺀다

    def test_squads_after(self):
        import build_dashboard as bd
        r = {"threshold": 2, "time_lock_sec": 0, "members": [{"key": "A", "mask": 7, "vote": True, "on_curve": True},
                                                              {"key": "B", "mask": 2, "vote": True, "on_curve": True}]}
        a = bd._squads_after(r, [{"op": "remove", "member": "B"}, {"op": "add", "member": KEY, "mask": 3}, {"op": "threshold", "value": 1}])
        self.assertEqual((a["threshold"], a["voters"], [m["key"] for m in a["members"]]), (1, 2, ["A", KEY]))
        self.assertEqual(r["threshold"], 2)  # 원본은 그대로

    def test_orca_full_member_lowers_min_sig(self):
        import build_dashboard as bd
        rows, notes = bd.proposal_impact(self.ORCA_MS, [{"t": "squads", "multisig": self.ORCA_MS,
                                                         "actions": [{"op": "add", "member": KEY, "mask": 7}]}])
        orca = [r for r in rows if r["mint"] == self.ORCA]
        self.assertEqual([(r["before"], r["after"]) for r in orca], [(6, 5)])  # 제안·투표·실행 권한을 다 가진 투표권자가 생기면 실행 구성원 1명이 덜 든다
        self.assertIn("구성 Squads 5/9, 타임락 24시간 → Squads 5/10, 타임락 24시간", notes)
        self.assertEqual({r["m"]["mint"]: r["eff"] for r in bd.token_rows()}[self.ORCA], 6)  # 미리보기 뒤 권한 지도는 그대로

    def test_mint_to_key_is_critical_prewarn(self):
        it = {"status": "Active", "status_ts": 1_700_000_000, "approved": 0, "rejected": 0, "kind": "vault", "level": "높음",
              "lines": ["ORCA 추가 발행 권한 → 키"], "proposal": "P", "mints": [self.ORCA],
              "effects": [{"t": "mint_auth", "mint": self.ORCA, "field": "mintAuthority", "new": KEY}]}
        txt, to_one = mo.impact_of(self.ORCA_MS, it)
        self.assertEqual((txt, to_one), ("실행되면 최소 서명 ORCA 6명 → 1명", True))
        ev = mo.diff_proposals({self.ORCA_MS: {"tx_index": 4, "items": {}}}, {self.ORCA_MS: {"tx_index": 5, "items": {"5": it}}},
                               {"vault_of": {}}, {}, {self.ORCA_MS: 5})
        self.assertEqual([e["severity"] for e in ev], ["치명"])
        self.assertTrue(ev[0]["what"].endswith("· 실행되면 최소 서명 ORCA 6명 → 1명"))

    def test_effects_oft_set_config(self):
        # set_oft_config(SetOFTConfigParams 0 Admin, 1 Delegate): 감시 OFT 설정 계정일 때만 뽑는다
        store = "HizhG4ReokRRjtGe16yD5J5nVbZiZ3BZG5X3HnVxCdXN"
        new = ra.b58encode(bytes(range(32)))
        ix = lambda v, acct=1: {"prog": 0, "accts": [2, acct], "data": rp.OFT_SET_CONFIG + bytes([v]) + bytes(range(32))}
        keys = ["OFTPROG", store, KEY, "OTHER"]
        msg = {"instructions": [ix(1), ix(0), ix(3), ix(0, acct=3)]}
        ef = rp.effects({"kind": "vault", "message": msg}, keys, {"oapps": {store: "SOON"}})
        self.assertEqual(ef, [{"t": "lz_delegate", "oapp": store, "new": new, "via": "set_oft_config", "acct_ok": False},
                              {"t": "oft_admin", "store": store, "new": new}])

    def test_oft_delegate_account_order(self):
        # 엔드포인트 set_delegate에 넘기는 나머지 계정 순서(2026-12-01 감사). 메인넷 SOON #6(계정 순서 다름)은 모의 실행에서 실패, #9는 실행됨
        store, ms = "HizhG4ReokRRjtGe16yD5J5nVbZiZ3BZG5X3HnVxCdXN", "H3vvWhKW6xPn9JVg8HMGPduSwciWRRadFTFjkUFAibud"
        reg, eva = "E7mqKEYJgj3ZfveYork9rpUfbJ8Pisgbktq8LG2ZLMba", "F8E8QGhKmHEx2esh5LpVizzcP4cHYhzXdXTwg9w3YYY2"
        self.assertEqual(rp.lz_delegate_accounts(store), [rp.LZ_ENDPOINT, store, reg, eva, rp.LZ_ENDPOINT])
        keys = ["OFTPROG", "VAULT", store, rp.LZ_ENDPOINT, reg, eva]
        data = rp.OFT_SET_CONFIG + bytes([1]) + ra.b58decode(KEY)
        run = lambda idx: rp.effects({"kind": "vault", "message": {"instructions": [{"prog": 0, "accts": idx, "data": data}]}},
                                     keys, {"oapps": {store: "SOON"}})[0]["acct_ok"]
        self.assertTrue(run([1, 2, 3, 2, 4, 5, 3]))      # #9 순서
        self.assertFalse(run([1, 2, 2, 4]))              # #6 순서
        self.assertFalse(run([1, 2, 2, 4, 5, 3]))        # #7 순서
        # 실패할 거래: 내용대로 계산은 하되 이유를 적고 치명으로 올리지 않는다
        it = {"effects": [{"t": "lz_delegate", "oapp": store, "new": KEY, "via": "set_oft_config", "acct_ok": False},
                          {"t": "oft_admin", "store": store, "new": KEY}]}
        txt, crit = mo.impact_of(ms, it)
        self.assertFalse(crit)
        self.assertEqual(txt, "내용대로라면 최소 서명 SOON 3명 → 1명 (위임자 변경 명령의 계정 목록이 LayerZero 엔드포인트가 받는 순서와 달라 "
                              "이대로 실행하면 거래 전체가 실패한다)")
        it["effects"][0]["acct_ok"] = True
        self.assertEqual(mo.impact_of(ms, it), ("실행되면 최소 서명 SOON 3명 → 1명", True))

    def test_oft_delegate_oftconfig_layout_skipped(self):
        # set_oft_config 설정 번호는 OFTStore 형식 기준이라 OftConfig 형식(CARV·ENA·USDE)에는 반영하지 않는다
        import build_dashboard as bd
        oc = next(k for k, o in bd.OFT2.items() if o.get("layout") == "OftConfig")
        with bd._patched():
            notes = bd._apply_effect({"t": "lz_delegate", "oapp": oc, "new": KEY, "via": "set_oft_config", "acct_ok": True})
            self.assertNotEqual(bd.OFT2[oc].get("delegate"), KEY)
        self.assertEqual(notes, [f"OFT 설정 계정 {bd.short(oc)}가 OFTStore 형식이 아니어서 위임자 변경을 반영하지 못했다"])

    def test_soon_admin_and_delegate_to_key(self):
        # 저장소 권한 지도 자료: SOON OFT 관리자·위임자 = Squads 3/5(H3vvWh…), 최소 서명 3명
        store, ms = "HizhG4ReokRRjtGe16yD5J5nVbZiZ3BZG5X3HnVxCdXN", "H3vvWhKW6xPn9JVg8HMGPduSwciWRRadFTFjkUFAibud"
        it = {"effects": [{"t": "lz_delegate", "oapp": store, "new": KEY}, {"t": "oft_admin", "store": store, "new": KEY}]}
        txt, crit = mo.impact_of(ms, it)
        self.assertEqual((txt, crit), ("실행되면 최소 서명 SOON 3명 → 1명", True))
        import build_dashboard as bd
        self.assertEqual({r["m"]["symbol"]: r["eff"] for r in bd.token_rows()}["SOON"], 3)  # 미리보기 뒤 그대로
        # 관리자만 바꾸면(위임자는 Squads 그대로) 관리자 경로가 1명
        txt2, _ = mo.impact_of(ms, {"effects": it["effects"][1:]})
        self.assertEqual(txt2, "실행되면 최소 서명 SOON 3명 → 1명")

    def test_no_effects_no_text(self):
        import build_dashboard as bd
        self.assertEqual(mo.impact_of("MS", {"effects": []}), ("", False))
        self.assertEqual(bd.impact_text([], []), "")
        self.assertEqual(bd.impact_text([], ["구성 Squads 2/3 → Squads 2/4", "최소 서명이 바뀌는 토큰 없음"]),
                         "실행되면 구성 Squads 2/3 → Squads 2/4; 최소 서명이 바뀌는 토큰 없음")

    def test_receive_dvn_single_is_critical_prewarn(self):
        labs = "4VDjp6XQaxoZf5RGwiPU9NR1EXSZn2TP4ATMmiSzLfhb"

        def cfg(req, opt_n=255, opt_th=0, req_n=None):
            b = (15).to_bytes(8, "little") + bytes([len(req) if req_n is None else req_n, opt_n, opt_th])
            b += len(req).to_bytes(4, "little") + b"".join(ra.b58decode(k) for k in req) + (0).to_bytes(4, "little")
            return b

        def ix(c):
            return {"prog": 0, "accts": [], "data": rp.disc("global", "set_config") + ra.b58decode(PDA) + (30101).to_bytes(4, "little")
                    + (3).to_bytes(4, "little") + len(c).to_bytes(4, "little") + c}
        ctx = {"lz_eids": {30101: "이더리움"}}
        one = rp.effects({"kind": "vault", "message": {"instructions": [ix(cfg([labs]))]}}, [rp.LZ_ENDPOINT], ctx)
        self.assertEqual(one, [{"t": "lz_recv_uln", "oapp": PDA, "eid": 30101, "chain": "이더리움", "need": 1}])
        self.assertEqual(rp.uln_need(cfg([labs, KEY])), 2)
        self.assertIsNone(rp.uln_need(cfg([], req_n=0)))  # 기본 설정을 따르면 셀 수 없다
        txt, crit = mo.impact_of("MS", {"effects": one})
        self.assertTrue(crit)
        self.assertEqual(txt, f"실행되면 {PDA[:4]}… 이더리움 받기 검증자 필요 1곳: 검증자 한 곳만 속이면 통과하는 설정")


class TestRescanThread(unittest.TestCase):
    """상대 체인 주소 다시 찾기를 따로 돌린다(2026-12-01): 결과·오류를 box에 담고 예외를 밖으로 던지지 않는다."""

    def test_result_and_error(self):
        real = mo.rps

        class Ok:
            scan_peers = staticmethod(lambda tg: {"P": 1})
            scan_verify = staticmethod(lambda tg, meta: {"V": meta})

        class Bad(Ok):
            @staticmethod
            def scan_peers(tg):
                raise RuntimeError("rpc")
        try:
            mo.rps = Ok
            box = {}
            mo.rescan_peers({}, box)
            self.assertEqual(box["result"], ({"P": 1}, {"V": {"P": 1}}, None))
            mo.rps = Bad
            mo.rescan_peers({}, box)
            self.assertEqual((box["result"][0], str(box["result"][2])), (None, "rpc"))
        finally:
            mo.rps = real


class TestTrace(unittest.TestCase):
    """지연 측정 기록(--rt-trace, 2026-12-01)."""

    def test_off_by_default(self):
        w = sw.SquadsWatcher("wss://x", ["M1"], accounts=[("A1", "mint", "jsonParsed")])
        self.assertEqual(len(w.threads), len(w.chunks))  # 슬롯 연결을 따로 열지 않는다
        w.trace({"ev": "x"})  # 아무것도 안 함

    def test_writes_lines(self):
        import json
        import os
        import tempfile
        d = tempfile.mkdtemp()
        p = os.path.join(d, "trace.jsonl")
        w = sw.SquadsWatcher("wss://x", ["M1"], trace=p)
        self.assertEqual(len(w.threads), len(w.chunks) + 1)  # 슬롯 연결 하나 더
        w.trace({"ev": "note", "slot": 5, "t": 1.5})
        w.trace({"ev": "down", "ci": 0})
        with open(p, encoding="utf-8") as f:
            rows = [json.loads(x) for x in f]
        self.assertEqual([r["ev"] for r in rows], ["note", "down"])
        self.assertEqual(rows[0]["t"], 1.5)  # 받은 시각을 주면 그대로
        self.assertIn("t", rows[1])  # 안 주면 지금 시각


class TestMaskSecrets(unittest.TestCase):
    """오류 문구·로그에 RPC 키가 남지 않는다(2026-12-01 보안 점검)."""
    KEY = "abcd1234-5678-90ef-feed-0123456789ab"

    def setUp(self):
        self.old = ra.RPC

    def tearDown(self):
        ra.RPC = self.old

    def test_query_key(self):
        ra.RPC = f"https://rpc.example.com/?api-key={self.KEY}"
        msg = f"HTTPSConnectionPool(host='rpc.example.com', port=443): Max retries exceeded with url: /?api-key={self.KEY} (Caused by x)"
        out = ra.mask_secrets(msg)
        self.assertNotIn(self.KEY, out)
        self.assertIn("url: /?***", out)

    def test_path_token_and_ws(self):
        tok = "q1w2e3r4t5y6u7i8o9p0"
        ra.RPC = f"https://x.solana-mainnet.example.pro/{tok}/"
        out = ra.mask_secrets(f"server rejected WebSocket connection: wss://x.solana-mainnet.example.pro/{tok}/ HTTP 401")
        self.assertNotIn(tok, out)

    def test_unknown_url_query_key(self):
        out = ra.mask_secrets(f"failed: https://other.example.com/rpc?token={self.KEY}&x=1")
        self.assertNotIn(self.KEY, out)
        self.assertIn("token=***&x=1", out)

    def test_plain_text_unchanged(self):
        ra.RPC = "https://api.mainnet-beta.solana.com"
        s = "getMultipleAccounts 503 Service Unavailable"
        self.assertEqual(ra.mask_secrets(s), s)

    def test_rpc_connection_error_hides_key(self):
        # 실제 requests 연결 실패(닫힌 로컬 포트)로 오류 문구를 만든다
        ra.RPC = f"http://127.0.0.1:9/?api-key={self.KEY}"
        with self.assertRaises(RuntimeError) as cm:
            ra.rpc("getSlot", [], tries=1)
        self.assertNotIn(self.KEY, str(cm.exception))
        self.assertIn("연결 오류", str(cm.exception))


class TestResyncAfterReconnect(unittest.TestCase):
    """다시 붙은 뒤 계정 다시 읽기(2026-12-02, 서버에서 공개 RPC가 종료 코드 1006으로 연결을 자주 끊음)."""

    def test_resync_puts_account_notes_by_encoding(self):
        asked = []

        def fetch(addrs, enc):
            asked.append((enc, list(addrs)))
            return {a: {"data": [enc]} for a in addrs if a != "GONE"}
        subs = [("logs", "MS", "squads", None), ("account", "M1", "mint", "jsonParsed"), ("account", "GONE", "mint", "jsonParsed"),
                ("account", "T1", "token_multisig", "base64")]
        logs = []
        w = sw.SquadsWatcher("wss://x", [], log=logs.append, fetch=fetch)
        w._resync(0, subs, "[1/1]")
        notes = [w.q.get_nowait() for _ in range(w.q.qsize())]
        self.assertEqual(asked, [("base64", ["T1"]), ("jsonParsed", ["M1", "GONE"])])
        self.assertEqual([(n["tag"], n["addr"], n["resync"]) for n in notes], [("token_multisig", "T1", True), ("mint", "M1", True)])
        self.assertEqual(logs, [])
        # 읽기 실패는 감시를 멈추지 않고 한 줄만 남긴다
        w2 = sw.SquadsWatcher("wss://x", [], log=logs.append, fetch=lambda a, e: (_ for _ in ()).throw(RuntimeError("x")))
        w2._resync(0, subs, "[1/1]")
        self.assertEqual(w2.q.qsize(), 0)
        self.assertIn("5분 비교에 맡김", logs[0])
        # 로그 구독만 있는 연결은 읽지 않는다
        asked.clear()
        w._resync(0, subs[:1], "[1/1]")
        self.assertEqual(asked, [])


class TestLiveStatus(unittest.TestCase):
    """라이브 대시보드 감시 상태 줄(2026-12-02)."""

    def test_status_line_fresh_stale_missing(self):
        import build_dashboard as bd
        st = {"taken_at": "2026-12-02T09:30:00+09:00"}
        s = {"at": "2026-12-02T09:30:20+09:00", "ok": True, "interval_sec": 300, "started": "2026-12-02T08:26:36+09:00",
             "ws": {"ok": 176, "total": 176, "drops_1h": 12}}
        self.assertEqual(bd.live_status_text(s, st), "감시: 메인넷을 5분마다 비교 · 마지막 비교 성공 · 실시간 구독 176/176개 연결(그 시각), "
                                                     "최근 1시간 다시 연결 12번 · 12-02 08:26부터 계속 실행")
        self.assertIn("실패(다음 주기에 다시 시도)", bd.live_status_text(dict(s, ok=False), st))
        old = dict(s, at="2026-12-02T08:00:00+09:00")  # 상태 파일이 다른 비교에서 나옴 → 저장된 화면
        self.assertTrue(bd.live_status_text(old, st).startswith("이 화면은 저장된 화면이다"))
        self.assertIn(bd.LIVE_URL, bd.live_status_text({}, st))
        self.assertIn("5분마다 비교 · 마지막 비교 성공 · 12-02", bd.live_status_text(dict(s, ws=None), st))

    def test_write_status_atomic_and_drops(self):
        import tempfile
        from pathlib import Path
        w = sw.SquadsWatcher("wss://x", ["MS"], log=lambda m: None)
        now = time.time()
        w.drops.extend([now - 7200, now - 1800, now - 10])
        self.assertEqual(w.drops_since(3600), 2)
        with tempfile.TemporaryDirectory() as d:
            orig = mo.STATUS
            mo.STATUS = Path(d) / "monitor_status.json"
            try:
                st = mo.write_status(w, True, "2026-12-02T08:26:36+09:00", 300)
                self.assertEqual(json.loads(mo.STATUS.read_text(encoding="utf-8")), st)
                self.assertEqual(st["ws"], {"ok": 0, "total": 1, "drops_1h": 2})
                self.assertFalse((Path(d) / "monitor_status.json.tmp").exists())
                self.assertIsNone(mo.write_status(None, False, "x", 300)["ws"])
            finally:
                mo.STATUS = orig


class TestExecCheck(unittest.TestCase):
    """실행 가능성(2026-12-01): Squads v4 실행 검사(원문 main 3a39735), 모의 실행 거래 만들기·결과 읽기, 무효 제안."""
    A, B, C, D = (ra.b58encode(bytes([n]) * 32) for n in (1, 2, 3, 4))
    CFG = {"threshold": 2, "time_lock_sec": 0, "members": [[A, 7], [B, 7], [C, 3]]}

    def test_squads_check_rules(self):
        chk = lambda acts, cfg=None: rp.squads_check(cfg or self.CFG, acts)
        self.assertEqual(chk([{"op": "add", "member": self.D, "mask": 7}, {"op": "threshold", "value": 3}]), [])
        self.assertIn("NotAMember", chk([{"op": "remove", "member": self.D}])[0])
        self.assertIn("DuplicateMember", chk([{"op": "add", "member": self.A, "mask": 7}])[0])
        self.assertIn("InvalidThreshold", chk([{"op": "remove", "member": self.B}, {"op": "remove", "member": self.C}])[0])
        self.assertIn("NoExecutors", chk([{"op": "remove", "member": self.A}, {"op": "remove", "member": self.B}])[0])
        self.assertIn("InvalidThreshold", chk([{"op": "threshold", "value": 0}])[0])
        self.assertIn("UnknownPermission", chk([{"op": "add", "member": self.D, "mask": 8}])[0])
        self.assertIn("TimeLockExceedsMaxAllowed", chk([{"op": "timelock", "value": rp.SQ_MAX_TIME_LOCK + 1}])[0])
        self.assertEqual(chk([{"op": "timelock", "value": rp.SQ_MAX_TIME_LOCK}]), [])
        self.assertIsNone(rp.squads_check(None, []))

    @staticmethod
    def parse_tx(b):
        """시험용: sim_tx가 만든 v0 거래(개수 127 이하) → (서명 수, 머리, 주소, 명령, 조회 테이블)."""
        ns = b[0]
        o = 1 + 64 * ns
        assert b[o] == 0x80
        head, o = tuple(b[o + 1:o + 4]), o + 4
        nk = b[o]; o += 1
        keys = [ra.b58encode(b[o + 32 * k:o + 32 * k + 32]) for k in range(nk)]
        o += 32 * nk + 32
        ixs = []
        n_ix = b[o]; o += 1
        for _ in range(n_ix):
            prog, na = b[o], b[o + 1]
            accts = list(b[o + 2:o + 2 + na]); o += 2 + na
            nd = b[o]; data = b[o + 1:o + 1 + nd]; o += 1 + nd
            ixs.append((prog, accts, data))
        n_lut = b[o]; o += 1
        luts = []
        for _ in range(n_lut):
            key = ra.b58encode(b[o:o + 32]); o += 32
            w = list(b[o + 1:o + 1 + b[o]]); o += 1 + b[o]
            r = list(b[o + 1:o + 1 + b[o]]); o += 1 + b[o]
            luts.append((key, w, r))
        assert o == len(b)
        return ns, head, keys, ixs, luts

    def test_sim_tx_payer_shift(self):
        msg = {"num_signers": 1, "num_writable_signers": 1, "num_writable_non_signers": 1, "keys": [self.A, self.B, self.C],
               "instructions": [{"prog": 2, "accts": [0, 1, 3], "data": b"\x06\x00"}], "lookups": [{"key": self.D, "w": [], "r": [5]}]}
        ns, head, keys, ixs, luts = self.parse_tx(rp.sim_tx(msg))
        self.assertEqual((ns, head, keys, ixs, luts), (1, (1, 0, 1), [self.A, self.B, self.C], [(2, [0, 1, 3], b"\x06\x00")], [(self.D, [], [5])]))
        payer = ra.b58encode(bytes([9]) * 32)
        ns, head, keys, ixs, luts = self.parse_tx(rp.sim_tx(msg, payer))
        # 수수료 계정이 맨 앞(쓰기 서명자)에 들어가고, 조회 테이블로 불러온 계정(3번)까지 번호가 하나씩 밀린다
        self.assertEqual((ns, head, keys, ixs, luts), (2, (2, 0, 1), [payer, self.A, self.B, self.C], [(3, [1, 2, 4], b"\x06\x00")], [(self.D, [], [5])]))

    def test_sim_tx_flattens_lookup_programs(self):
        # 프로그램 주소를 조회 테이블에서 부르는 Squads 메시지(C9sTdC #155): 맨 위 거래는 이걸 못 하므로 정적 주소로 옮긴다
        X, Y, Z, T = (ra.b58encode(bytes([n]) * 32) for n in (5, 6, 7, 8))
        msg = {"num_signers": 1, "num_writable_signers": 1, "num_writable_non_signers": 1, "keys": [self.A, self.B, self.C],
               "instructions": [{"prog": 4, "accts": [0, 3, 2, 5], "data": b"\x01"}], "lookups": [{"key": T, "w": [0], "r": [1, 2]}]}
        ns, head, keys, ixs, luts = self.parse_tx(rp.sim_tx(msg, alts={T: [X, Y, Z]}))
        # 정적 주소: 쓰기 서명 A → 쓰기 비서명 B·X(테이블 쓰기) → 읽기 비서명 C·Y·Z(테이블 읽기)
        self.assertEqual((ns, head, keys, ixs, luts), (1, (1, 0, 3), [self.A, self.B, X, self.C, Y, Z], [(4, [0, 2, 3, 5], b"\x01")], []))
        with self.assertRaises(ValueError):
            rp.sim_tx(msg, alts={})  # 테이블을 못 읽으면 만들지 않는다

    def test_simulate_reads_result(self):
        mint = self.B
        ef = {"t": "mint_auth", "mint": mint, "field": "mintAuthority", "new": self.C}
        msg = {"num_signers": 1, "num_writable_signers": 1, "num_writable_non_signers": 1, "keys": [self.A, mint, rp.TOKEN],
               "instructions": [{"prog": 2, "accts": [1, 0], "data": bytes([6, 0, 1]) + ra.b58decode(self.C)}], "lookups": []}
        mint_raw = lambda who: (1).to_bytes(4, "little") + ra.b58decode(who) + bytes(8) + bytes([6, 1]) + bytes(36)
        sys_acct = {"owner": rp.SYSTEM_PROGRAM, "lamports": 5_000_000, "data": ["", "base64"]}
        fetch = lambda addrs, enc: {a: (sys_acct if a == self.D else None) for a in addrs}
        seen = {}

        def rpc_ok(method, params):
            seen["cfg"] = params[1]
            return {"value": {"err": None, "logs": [], "accounts": [{"data": [base64.b64encode(mint_raw(self.C)).decode(), "base64"]}]}}
        s = rp.simulate(msg, [ef], [None, "없는주소", self.D], rpc=rpc_ok, fetch=lambda a, e: fetch(a, e))
        self.assertEqual((s["ok"], s["post"], s["payer"]), (True, {"checked": 1, "same": 1, "diff": []}, f"후보 2번째({self.D[:4]}…)"))
        self.assertEqual((seen["cfg"]["sigVerify"], seen["cfg"]["replaceRecentBlockhash"], seen["cfg"]["accounts"]["addresses"]), (False, True, [mint]))
        # 미리보기와 다른 값이면 diff
        rpc_diff = lambda m, p: {"value": {"err": None, "logs": [], "accounts": [{"data": [base64.b64encode(mint_raw(self.A)).decode(), "base64"]}]}}
        self.assertEqual(rp.simulate(msg, [ef], [], rpc=rpc_diff, fetch=fetch)["post"]["same"], 0)
        # 명령 실패: Anchor 오류 이름과 계정을 붙인다
        logs = ["Program log: AnchorError caused by account: peer. Error Code: ConstraintSeeds. Error Number: 2006."]
        rpc_fail = lambda m, p: {"value": {"err": {"InstructionError": [0, {"Custom": 2006}]}, "logs": logs, "accounts": None}}
        f = rp.simulate(msg, [ef], [], rpc=rpc_fail, fetch=fetch)
        self.assertEqual((f["ok"], f["err"]), (False, "명령 1번째 Custom 2006(ConstraintSeeds, 계정 peer)"))
        self.assertEqual(f["log"], logs[0])
        # 수수료 계정 문제는 명령 실패가 아니라 '못 함'
        rpc_fee = lambda m, p: {"value": {"err": "InvalidAccountForFee", "logs": [], "accounts": None}}
        self.assertIsNone(rp.simulate(msg, [ef], [], rpc=rpc_fee, fetch=fetch)["ok"])
        # 시스템 프로그램 Allocate 실패(만들 계정이 이미 있음)
        self.assertEqual(rp.sim_err_text({"InstructionError": [0, {"Custom": 0}]},
                                         ["Allocate: account Address { address: X, base: None } already in use"]),
                         "명령 1번째 Custom 0(만들 계정이 이미 있음)")

    def test_post_value_layouts(self):
        new = self.C
        freeze = bytes(4) + bytes(32) + bytes(8) + bytes([6, 1]) + (1).to_bytes(4, "little") + ra.b58decode(new)
        self.assertEqual(rp.post_value({"t": "mint_auth", "field": "freezeAuthority"}, freeze), (True, new))
        self.assertEqual(rp.post_value({"t": "mint_auth", "field": "mintAuthority"}, freeze), (True, None))
        pd = (3).to_bytes(4, "little") + bytes(8) + b"\x01" + ra.b58decode(new)
        self.assertEqual(rp.post_value({"t": "upgrade_auth"}, pd), (True, new))
        store = rp.D_OFTSTORE + bytes(114) + ra.b58decode(new) + bytes(10)
        self.assertEqual(rp.post_value({"t": "oft_admin"}, store), (True, new))
        self.assertEqual(rp.post_value({"t": "oft_admin"}, b"\x00" * 8 + store[8:]), (False, None))  # 다른 형식은 읽지 않음
        self.assertEqual(rp.post_value({"t": "lz_delegate"}, rp.D_OAPPREG + ra.b58decode(new) + b"\xff"), (True, new))
        self.assertEqual(rp.post_value({"t": "mint_auth", "field": "ext.permanentDelegate"}, freeze), (False, None))

    def test_invalidated_and_blockers(self):
        add = [{"t": "squads", "multisig": "M", "actions": [{"op": "add", "member": self.D, "mask": 7}]}]
        rent = [{"t": "squads", "multisig": "M", "actions": []}]
        items = {"5": {"kind": "config", "status": "Active", "effects": add},
                 "6": {"kind": "config", "status": "Approved", "effects": add},
                 "7": {"kind": "vault", "status": "Active", "effects": []},
                 "8": {"kind": "vault", "status": "Approved", "effects": []},   # 승인된 금고 거래는 무효가 돼도 실행 가능
                 "9": {"kind": "batch", "status": "Executed", "effects": []},
                 "4": {"kind": "config", "status": "Active", "effects": add, "stale": True},
                 "10": {"kind": "config", "status": "Active", "effects": rent}}  # 임대료 수거자만: 무효로 만들지 않음
        self.assertEqual(rp.invalidated_by(items, 5), [6, 7, 10])
        self.assertEqual(rp.invalidated_by(items, 4), [])
        self.assertEqual(rp.invalidated_by(items, 10), [])
        self.assertEqual(rp.invalidated_by(items, 7), [])
        self.assertEqual(rp.blockers({"kind": "config", "stale": True, "status": "Approved"}), ["뒤에 실행된 구성 변경으로 무효가 된 제안이라 실행할 수 없다"])
        self.assertEqual(rp.blockers({"kind": "vault", "stale": True, "status": "Active"}), ["뒤에 실행된 구성 변경으로 무효가 된 제안이라 승인·거부할 수 없어 실행되지 않는다"])
        self.assertEqual(rp.blockers({"kind": "vault", "stale": True, "status": "Approved"}), [])
        self.assertEqual(rp.blockers({"kind": "config", "check": ["X(InvalidThreshold)"]}), ["X(InvalidThreshold)"])

    def test_exec_note(self):
        at = int(datetime(2026, 12, 1, 16, 54, tzinfo=rp.KST).timestamp())
        self.assertEqual(rp.exec_note({"kind": "config", "check": []}, 2), "Squads 실행 검사 통과 · 실행되면 같은 Squads의 다른 진행 중 제안 2건이 무효가 된다")
        self.assertEqual(rp.exec_note({"kind": "config", "check": None}), "Squads 실행 검사: 구성을 몰라 못 함")
        self.assertEqual(rp.exec_note({"kind": "vault", "sim": {"at": at, "ok": False, "err": "명령 1번째 Custom 2012(ConstraintAddress)"}}),
                         "모의 실행(12-01 16:54) 실패: 명령 1번째 Custom 2012(ConstraintAddress) — 지금 체인 상태 기준")
        self.assertEqual(rp.exec_note({"kind": "vault", "sim": {"at": at, "ok": True, "post": {"checked": 1, "same": 1, "diff": []}}}),
                         "모의 실행(12-01 16:54) 성공, 실행 뒤 계정이 미리보기와 같음(1/1)")
        self.assertEqual(rp.exec_note({"kind": "vault"}), "")

    def test_read_range_full_then_pending(self):
        # 2026-12-01 저녁 감사: 처음에는 1번부터 모두 읽는다. 무효라 실행될 수 없는 제안은 빼고, 무효여도 승인 완료 금고 거래는 남긴다
        set_th = bytes([2]) + (1).to_bytes(2, "little")
        acct = lambda raw: {"owner": rp.SQDS, "data": [base64.b64encode(raw).decode(), "base64"]}
        chain = {}

        def put(i, status, tx):
            chain[rp.proposal_pda(MS, i)] = acct(enc_proposal(MS, i, status))
            chain[rp.tx_pda(MS, i)] = acct(tx)
        put(2, "Approved", enc_vault_tx(MS, 2, [KEY, MINT, rp.TOKEN], [(2, [1, 0], bytes([6, 0, 1]) + B(PDA2))]))  # 무효지만 실행 가능
        put(3, "Active", enc_vault_tx(MS, 3, [KEY, HOOK], [(1, [0], b"\x01" * 8)]))                               # 무효·투표 중 → 실행 불가
        put(4, "Executed", enc_vault_tx(MS, 4, [KEY, HOOK], [(1, [0], b"\x01" * 8)]))                             # 오래된 실행 완료
        put(7, "Active", enc_config_tx(MS, 7, [set_th]))
        put(8, "Executed", enc_vault_tx(MS, 8, [KEY, HOOK], [(1, [0], b"\x01" * 8)]))
        asked = []

        def fake(addrs, enc):
            asked.append(list(addrs))
            return {a: chain.get(a) for a in addrs}
        orig = ra.get_accounts
        ra.get_accounts = fake
        try:
            ctx = dict(CTX, squads_cfg={MS: {"threshold": 2, "time_lock_sec": 0, "members": [[KEY, 7], [PDA, 7]]}})
            r = rp.read_proposals({MS: {"tx_index": 8, "stale": 5}}, ctx, None, window=2)[MS]
            self.assertEqual(len(asked[0]), 16)  # 1~8번 제안·거래 계정 모두
            self.assertEqual((sorted(r["items"]), r["dead"], r["full"]), (["2", "7", "8"], 1, True))
            self.assertTrue(r["items"]["2"]["stale"])
            self.assertEqual(r["items"]["7"]["check"], [])
            self.assertTrue(rp.exec_note(r["items"]["2"]).startswith("무효 표시지만 무효가 되기 전에 승인 완료돼 실행할 수 있음"))
            asked.clear()
            put(9, "Active", enc_vault_tx(MS, 9, [KEY, HOOK], [(1, [0], b"\x01" * 8)]))
            r2 = rp.read_proposals({MS: {"tx_index": 9, "stale": 5}}, ctx, {MS: r}, window=2)[MS]
            self.assertEqual(sorted(asked[0]), sorted([rp.proposal_pda(MS, i) for i in (2, 7, 9)] + [rp.tx_pda(MS, i) for i in (2, 7, 9)]))
            self.assertEqual((sorted(r2["items"]), r2["dead"]), (["2", "7", "9"], 1))
        finally:
            ra.get_accounts = orig
        # 감시가 이미 쓰던 상태(전체를 안 읽음)에서 처음 읽힌 오래된 높음 제안은 감시 시작 때처럼 알린다(새 제안 사전 경보가 아님)
        prev = {MS: {"tx_index": 8, "items": {}}}
        ev = mo.diff_proposals(prev, {MS: {"tx_index": 8, "items": {"7": item("Active")}}}, {"vault_of": {MS: PDA}}, {PDA: "DEMO 발행"}, {MS: 2},
                               now_ts=1_700_000_000 + 86400)
        self.assertEqual([e["severity"] for e in ev], ["중간"])
        self.assertIn("읽는 범위를 넓혀 처음 읽음", ev[0]["what"])
        prev[MS]["full"] = True
        self.assertEqual(mo.diff_proposals(prev, {MS: {"tx_index": 8, "items": {"7": item("Active")}}}, {"vault_of": {MS: PDA}},
                                           {PDA: "DEMO 발행"}, {MS: 2}, now_ts=1_700_000_000 + 86400), [])

    def test_config_reject_not_critical(self):
        # Squads 실행 검사에서 거부되는 구성 변경은 내용대로 계산하되 치명으로 올리지 않는다
        import build_dashboard as bd
        it = {"kind": "config", "status": "Active", "effects": [], "check": ["승인 기준 3명이 투표권자 2명보다 많거나 0이라 Squads가 실행을 거부한다(InvalidThreshold)"]}
        self.assertTrue(bd.will_fail([], it))
        self.assertFalse(bd.preview_critical([], [{"after": 1, "before": 3}], it))
        self.assertTrue(bd.preview_critical([], [{"after": 1, "before": 3}], {"kind": "config", "check": []}))
        # 모의 실행 실패만으로는 등급을 낮추지 않는다(지금 체인 상태 기준)
        self.assertFalse(bd.will_fail([], {"kind": "vault", "sim": {"ok": False}}))


if __name__ == "__main__":
    unittest.main()
