"""devnet 데모 2: Squads 멀티시그가 쥔 발행 권한을 바꾸는 제안을, 감시가 실행 전에 잡는지 보여 준다(2026-11-30).  ※ devnet 전용, 시험 키·토큰.

  python demo_squads_devnet.py setup        # Squads v4 멀티시그(2/3, 시험 서명자 1~3) 만들기 → demo/watch.json에 기록
  python demo_squads_devnet.py to-squads    # 녹화 전 준비: 발행 권한 A(3/5) → Squads 금고
  python demo_squads_devnet.py propose      # 장면: 발행 권한을 Squads 금고 → B(1/5)로 넘기자는 제안 올리기
  python demo_squads_devnet.py approve-one  # 장면: 아직 승인 안 한 서명자 한 명 승인(2명이면 승인 완료)
  python demo_squads_devnet.py execute      # 장면: 실행 → 발행 권한이 B(1/5)로 바뀜
  python demo_squads_devnet.py back         # 되돌리기: 발행 권한을 A(3/5)로(Squads가 쥐고 있으면 제안·승인·실행으로)
  python demo_squads_devnet.py bundle       # 장면: 만들기·승인 2명·실행을 거래 하나로(사전 경보가 불가능한 경우, 2026-11-30)
  python demo_squads_devnet.py status

근거(공식 소스 github.com/Squads-Protocol/v4, 2026-11-30 확인):
  instructions/multisig_create.rs(MultisigCreateArgsV2·계정 순서), vault_transaction_create.rs, proposal_create.rs, proposal_vote.rs,
  vault_transaction_execute.rs(남는 계정 = 주소 조회 테이블 → 메시지 주소 → 조회 테이블 주소 순서. 이 시연은 조회 테이블이 없다), sdk/multisig/src/types.ts(transactionMessageBeet: 주소·명령 개수 u8, 명령 데이터 길이 u16),
  state/program_config.rs(authority, multisig_creation_fee, treasury). 명령 식별자 sha256("global:<이름>")[:8].
"""
import base64
import json
import sys

from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.pubkey import Pubkey

import demo_devnet as dd
import read_authorities as ra
import read_proposals as rp

ra.RPC = "https://api.devnet.solana.com"
SQDS = Pubkey.from_string(rp.SQDS)
SYSTEM = Pubkey.from_string("11111111111111111111111111111111")
MEMBERS = dd.SIGNERS[:3]  # 시험 서명자 1~3, 승인 기준 2


def ix(name, data, metas):
    return Instruction(SQDS, rp.disc("global", name) + data, metas)


def u32(n):
    return n.to_bytes(4, "little")


def squads():
    w = dd.watch()
    if "squads" not in w:
        sys.exit("먼저 setup을 실행하세요")
    ms = w["squads"][0]
    return w, Pubkey.from_string(ms), Pubkey.from_string(w["vault_of"][ms])


def tx_index(ms):
    acct = ra.get_accounts([str(ms)], "base64")[str(ms)]
    return rp.multisig_indexes({str(ms): base64.b64decode(acct["data"][0])})[str(ms)]["tx_index"]


def setup():
    w = dd.watch()
    if "squads" in w:
        print("이미 만든 Squads 멀티시그:", w["squads"][0])
        return
    payer, create_key = dd.key("payer"), dd.key("squads_create_key")
    pc = Pubkey.from_string(rp.pda([b"multisig", b"program_config"]))
    raw = base64.b64decode(ra.get_accounts([str(pc)], "base64")[str(pc)]["data"][0])
    treasury = Pubkey.from_bytes(raw[8 + 32 + 8:8 + 32 + 8 + 32])
    ms = Pubkey.from_string(rp.pda([b"multisig", b"multisig", bytes(create_key.pubkey())]))
    vault = Pubkey.from_string(rp.pda([b"multisig", bytes(ms), b"vault", bytes([0])]))
    members = b"".join(bytes(dd.key(n).pubkey()) + bytes([7]) for n in MEMBERS)  # 권한 7 = 제안·투표·실행
    args = b"\x00" + (2).to_bytes(2, "little") + u32(len(MEMBERS)) + members + u32(0) + b"\x00" + b"\x00"
    dd.send([ix("multisig_create_v2", args, [AccountMeta(pc, False, False), AccountMeta(treasury, False, True),
                                               AccountMeta(ms, False, True), AccountMeta(create_key.pubkey(), True, False),
                                               AccountMeta(payer.pubkey(), True, True), AccountMeta(SYSTEM, False, False)])],
            [create_key], "Squads 멀티시그(2/3) 만들기")
    w.update({"squads": [str(ms)], "vault_of": {str(ms): str(vault)}, "squads_vault": str(vault)})
    dd.WATCH.write_text(json.dumps(w, indent=1), encoding="utf-8")
    print(f"  멀티시그 {ms}\n  금고 {vault}")


def to_squads():
    w, ms, vault = squads()
    dd.set_auth(0, "mintAuthority", str(vault), "발행 권한 → Squads 금고(2/3)")


def propose(new_owner=None, label_txt="장면: 발행 권한을 B(1/5)로 넘기자는 제안"):
    w, ms, vault = squads()
    mint = Pubkey.from_string(w["mint"])
    new_owner = Pubkey.from_string(new_owner or w["multisig_b"])
    msg = bytes([1, 0, 1]) + bytes([3]) + bytes(vault) + bytes(mint) + bytes(dd.TOKEN)  # 서명자 1(금고), 쓰기 비서명 1(민트), 읽기 1
    data = bytes([6, 0, 1]) + bytes(new_owner)  # SetAuthority(MintTokens → new_owner)
    msg += bytes([1]) + bytes([2]) + bytes([2, 1, 0]) + len(data).to_bytes(2, "little") + data + bytes([0])
    i = tx_index(ms) + 1
    t = Pubkey.from_string(rp.tx_pda(str(ms), i))
    p = Pubkey.from_string(rp.proposal_pda(str(ms), i))
    creator, payer = dd.key(MEMBERS[0]), dd.key("payer")
    create = ix("vault_transaction_create", bytes([0, 0]) + u32(len(msg)) + msg + b"\x00",
                [AccountMeta(ms, False, True), AccountMeta(t, False, True), AccountMeta(creator.pubkey(), True, False),
                 AccountMeta(payer.pubkey(), True, True), AccountMeta(SYSTEM, False, False)])
    prop = ix("proposal_create", i.to_bytes(8, "little") + b"\x00",
              [AccountMeta(ms, False, False), AccountMeta(p, False, True), AccountMeta(creator.pubkey(), True, False),
               AccountMeta(payer.pubkey(), True, True), AccountMeta(SYSTEM, False, False)])
    dd.send([create, prop], [creator], f"{label_txt}(제안 #{i})")
    return i


def latest_pending(ms):
    i = tx_index(ms)
    acct = ra.get_accounts([rp.proposal_pda(str(ms), i)], "base64")[rp.proposal_pda(str(ms), i)]
    if not acct:
        sys.exit("열린 제안이 없음")
    return i, rp.decode_proposal(base64.b64decode(acct["data"][0]))


def approve_one():
    w, ms, vault = squads()
    i, prop = latest_pending(ms)
    left = [n for n in MEMBERS if str(dd.key(n).pubkey()) not in prop["approved"]]
    if prop["status"] != "Active" or not left:
        sys.exit(f"제안 #{i} 상태 {prop['status']}: 더 승인할 것이 없음")
    m = dd.key(left[0])
    p = Pubkey.from_string(rp.proposal_pda(str(ms), i))
    dd.send([ix("proposal_approve", b"\x00", [AccountMeta(ms, False, False), AccountMeta(m.pubkey(), True, True),
                                               AccountMeta(p, False, True)])], [m],
            f"장면: {left[0]} 승인(제안 #{i}, {len(prop['approved']) + 1}/2)")


def execute():
    w, ms, vault = squads()
    i, prop = latest_pending(ms)
    if prop["status"] != "Approved":
        sys.exit(f"제안 #{i} 상태 {prop['status']}: 승인 완료가 아니라 실행할 수 없음")
    t = Pubkey.from_string(rp.tx_pda(str(ms), i))
    tx = rp.decode_transaction(base64.b64decode(ra.get_accounts([str(t)], "base64")[str(t)]["data"][0]))
    m = tx["message"]
    n, ns, nws, nwn = len(m["keys"]), m["num_signers"], m["num_writable_signers"], m["num_writable_non_signers"]
    writable = lambda k: k < nws or (k >= ns and k - ns < nwn)
    rest = [AccountMeta(Pubkey.from_string(m["keys"][k]), False, writable(k)) for k in range(n)]  # 금고는 프로그램이 대신 서명
    member = dd.key(MEMBERS[0])
    dd.send([ix("vault_transaction_execute", b"", [AccountMeta(ms, False, False), AccountMeta(Pubkey.from_string(rp.proposal_pda(str(ms), i)), False, True),
                                                   AccountMeta(t, False, False), AccountMeta(member.pubkey(), True, False)] + rest)],
            [member], f"장면: 제안 #{i} 실행")


def bundle():
    """만들기 → 제안 → 승인(구성원 1·2) → 실행을 거래 하나에 담는다. 발행 권한을 Squads 금고 → B(1/5).
    타임락 0인 2/3 멀티시그에서 승인자 두 명이 같은 거래에 서명하면 되는 것을 보여 준다(Squads v4는 실행 때 타임락만 확인)."""
    w, ms, vault = squads()
    if dd.mint_info()["mintAuthority"] != str(vault):
        sys.exit("발행 권한이 Squads 금고에 있지 않음 → 먼저 to-squads")
    mint, new_owner = Pubkey.from_string(w["mint"]), Pubkey.from_string(w["multisig_b"])
    msg = bytes([1, 0, 1]) + bytes([3]) + bytes(vault) + bytes(mint) + bytes(dd.TOKEN)
    data = bytes([6, 0, 1]) + bytes(new_owner)
    msg += bytes([1]) + bytes([2]) + bytes([2, 1, 0]) + len(data).to_bytes(2, "little") + data + bytes([0])
    i = tx_index(ms) + 1
    t = Pubkey.from_string(rp.tx_pda(str(ms), i))
    p = Pubkey.from_string(rp.proposal_pda(str(ms), i))
    m1, m2, payer = dd.key(MEMBERS[0]), dd.key(MEMBERS[1]), dd.key("payer")
    ixs = [ix("vault_transaction_create", bytes([0, 0]) + u32(len(msg)) + msg + b"\x00",
              [AccountMeta(ms, False, True), AccountMeta(t, False, True), AccountMeta(m1.pubkey(), True, False),
               AccountMeta(payer.pubkey(), True, True), AccountMeta(SYSTEM, False, False)]),
           ix("proposal_create", i.to_bytes(8, "little") + b"\x00",
              [AccountMeta(ms, False, False), AccountMeta(p, False, True), AccountMeta(m1.pubkey(), True, False),
               AccountMeta(payer.pubkey(), True, True), AccountMeta(SYSTEM, False, False)])]
    for m in (m1, m2):
        ixs.append(ix("proposal_approve", b"\x00", [AccountMeta(ms, False, False), AccountMeta(m.pubkey(), True, True), AccountMeta(p, False, True)]))
    rest = [AccountMeta(vault, False, True), AccountMeta(mint, False, True), AccountMeta(dd.TOKEN, False, False)]
    ixs.append(ix("vault_transaction_execute", b"", [AccountMeta(ms, False, False), AccountMeta(p, False, True), AccountMeta(t, False, False),
                                                    AccountMeta(m1.pubkey(), True, False)] + rest))
    dd.send(ixs, [m1, m2], f"장면: 제안 #{i}를 만들기·승인 2명·실행까지 거래 하나로")


def back():
    w, ms, vault = squads()
    cur = dd.mint_info()["mintAuthority"]
    if cur == w["multisig_a"]:
        print("이미 A(3/5)")
    elif cur == str(vault):
        propose(w["multisig_a"], "되돌리기: 발행 권한을 A(3/5)로 넘기는 제안")
        approve_one()
        approve_one()
        execute()
    else:
        dd.set_auth(0, "mintAuthority", w["multisig_a"], "되돌리기: 발행 권한 → A(3/5)")
    status()


def status():
    w = dd.watch()
    info = dd.mint_info()
    names = {w["multisig_a"]: "멀티시그 A(3/5)", w["multisig_b"]: "멀티시그 B(1/5)", w.get("squads_vault"): "Squads 금고(2/3)"}
    print(f"DEMO 토큰 {w['mint']}\n  발행 권한 {names.get(info['mintAuthority'], info['mintAuthority'])}"
          f" / 동결 권한 {names.get(info['freezeAuthority'], info['freezeAuthority'])}")
    if "squads" in w:
        ms = Pubkey.from_string(w["squads"][0])
        print(f"  Squads 멀티시그 {ms} 마지막 거래 번호 {tx_index(ms)}")


if __name__ == "__main__":
    sys.stdout.reconfigure(line_buffering=True)
    cmds = {"setup": setup, "to-squads": to_squads, "propose": propose, "approve-one": approve_one, "execute": execute,
            "back": back, "status": status, "bundle": bundle}
    if len(sys.argv) != 2 or sys.argv[1] not in cmds:
        print(__doc__)
        sys.exit(1)
    cmds[sys.argv[1]]()
