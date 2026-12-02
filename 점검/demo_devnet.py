"""devnet 데모: 시험 토큰의 권한을 바꿔 감시(monitor.py)가 잡는지 보여 준다.  ※ devnet 전용, 값어치 없는 시험 키·토큰.

  python demo_devnet.py setup        # 시험 키 만들기 → devnet SOL 받기 → 멀티시그 A(3/5)·B(1/5) → 시험 토큰(발행·동결 권한 = A) → 100만 개 발행
  python demo_devnet.py to-1of5      # 장면 1: 발행 권한 A(3/5) → B(1/5)
  python demo_devnet.py to-key       # 장면 2: 동결 권한 A(3/5) → 키 하나
  python demo_devnet.py big-mint     # 장면 3: 공급량 50% 추가 발행 (지금 발행 권한자로 서명)
  python demo_devnet.py restore      # 연습용 되돌리기: 발행·동결 권한을 다시 A(3/5)로
  python demo_devnet.py status       # 지금 권한 상태 보기
  python demo_devnet.py rehearse     # 리허설: 감시 기준 → 장면 1·2·3(사이마다 감시) → 되돌리기 → 감시
  python demo_devnet.py reset        # 녹화 전 정리: devnet 사건 기록·감시 상태·사건 자료를 demo/archive_<시각>/으로 옮김(삭제 안 함)
  python demo_devnet.py reset-new-token  # 위 + watch.json도 옮김 → 다음 setup이 새 시험 토큰을 만든다

SPL Token 명령(고전 Token 프로그램) 직접 인코딩:
  InitializeMint2=20 [decimals, mint_auth, opt freeze] / InitializeMultisig2=19 [m] / InitializeAccount3=18 [owner]
  MintTo=7 [u64] / SetAuthority=6 [type, opt new]  (명령 데이터의 Option은 1바이트 태그 + 32바이트)
"""
import base64
import json
import sys
import time
from pathlib import Path

from solders.hash import Hash
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.message import Message
from solders.pubkey import Pubkey
from solders.system_program import CreateAccountParams, create_account
from solders.transaction import Transaction

import read_authorities as ra

ra.RPC = "https://api.devnet.solana.com"  # 이 스크립트는 devnet만 쓴다
HERE = Path(__file__).resolve().parent
DEMO = HERE / "demo"
KEYS = DEMO / "keys"
WATCH = DEMO / "watch.json"
TOKEN = Pubkey.from_string(ra.TOKEN)
DECIMALS = 6


# ---------- 키 ----------
def key(name):
    KEYS.mkdir(parents=True, exist_ok=True)
    p = KEYS / f"{name}.json"
    if p.exists():
        return Keypair.from_bytes(bytes(json.loads(p.read_text())))
    kp = Keypair()
    p.write_text(json.dumps(list(bytes(kp))))
    return kp


SIGNERS = [f"signer{i}" for i in range(1, 6)]


# ---------- 거래 보내기 ----------
def send(ixs, signers, label):
    payer = key("payer")
    bh = Hash.from_string(ra.rpc("getLatestBlockhash", [{"commitment": "confirmed"}])["value"]["blockhash"])
    msg = Message.new_with_blockhash(ixs, payer.pubkey(), bh)
    tx = Transaction([payer] + [s for s in signers if s.pubkey() != payer.pubkey()], msg, bh)
    sig = ra.rpc("sendTransaction", [base64.b64encode(bytes(tx)).decode(), {"encoding": "base64",
                                                                           "preflightCommitment": "confirmed"}])
    for _ in range(40):
        st = ra.rpc("getSignatureStatuses", [[sig]])["value"][0]
        if st and st.get("confirmationStatus") in ("confirmed", "finalized"):
            if st.get("err"):
                raise RuntimeError(f"{label} 실패: {st['err']} {sig}")
            print(f"  {label}: https://explorer.solana.com/tx/{sig}?cluster=devnet")
            return sig
        time.sleep(1.5)
    raise RuntimeError(f"{label} 확인 시간 초과: {sig}")


def rent(space):
    return ra.rpc("getMinimumBalanceForRentExemption", [space])


def opt_key(pk):
    return bytes([0]) + bytes(32) if pk is None else bytes([1]) + bytes(pk)


# ---------- SPL Token 명령 ----------
def ix_init_multisig(ms, signer_pks, m):
    return Instruction(TOKEN, bytes([19, m]), [AccountMeta(ms, False, True)] +
                       [AccountMeta(p, False, False) for p in signer_pks])


def ix_init_mint(mint, mint_auth, freeze_auth):
    return Instruction(TOKEN, bytes([20, DECIMALS]) + bytes(mint_auth) + opt_key(freeze_auth),
                       [AccountMeta(mint, False, True)])


def ix_init_account(acct, mint, owner):
    return Instruction(TOKEN, bytes([18]) + bytes(owner), [AccountMeta(acct, False, True), AccountMeta(mint, False, False)])


def ix_mint_to(mint, dest, authority, amount, signer_pks):
    return Instruction(TOKEN, bytes([7]) + amount.to_bytes(8, "little"),
                       [AccountMeta(mint, False, True), AccountMeta(dest, False, True),
                        AccountMeta(authority, not signer_pks, False)] + [AccountMeta(p, True, False) for p in signer_pks])


def ix_set_authority(mint, auth_type, current, new, signer_pks):
    return Instruction(TOKEN, bytes([6, auth_type]) + opt_key(new),
                       [AccountMeta(mint, False, True), AccountMeta(current, not signer_pks, False)] +
                       [AccountMeta(p, True, False) for p in signer_pks])


def create(new_kp, space):
    payer = key("payer")
    return create_account(CreateAccountParams(from_pubkey=payer.pubkey(), to_pubkey=new_kp.pubkey(),
                                              lamports=rent(space), space=space, owner=TOKEN))


# ---------- 상태 ----------
def watch():
    return json.loads(WATCH.read_text(encoding="utf-8"))


def current_signers(holder):
    """(권한자 주소, 거래에 서명할 키들, 멀티시그 서명자 주소 목록). 단일 키면 권한자 자신이 서명하고 목록은 비운다."""
    w = watch()
    sk = [key(n) for n in SIGNERS]
    if holder == w["multisig_a"]:
        return Pubkey.from_string(holder), sk[:3], [s.pubkey() for s in sk[:3]]
    if holder == w["multisig_b"]:
        return Pubkey.from_string(holder), sk[:1], [sk[0].pubkey()]
    if holder == w["single_key"]:
        return Pubkey.from_string(holder), [key("single_key")], []
    raise RuntimeError(f"모르는 권한자: {holder}")


def mint_info():
    w = watch()
    acct = ra.get_accounts([w["mint"]], "jsonParsed")[w["mint"]]
    return acct["data"]["parsed"]["info"]


def label(addr):
    w = watch()
    return {w["multisig_a"]: "멀티시그 A(3/5)", w["multisig_b"]: "멀티시그 B(1/5)",
            w["single_key"]: "키 하나"}.get(addr, addr or "없음")


# ---------- 명령 ----------
def setup():
    payer = key("payer")
    sk = [key(n) for n in SIGNERS]
    single = key("single_key")
    bal = ra.rpc("getBalance", [str(payer.pubkey())])["value"]
    print(f"수수료 키 {payer.pubkey()} 잔액 {bal / 1e9} SOL")
    if bal < 50_000_000:
        # 공개 devnet RPC의 airdrop은 2026-11 현재 닫혀 있다(410, "Request test SOL at https://faucet.solana.com").
        print("  devnet SOL이 부족합니다(0.05 SOL 이상 필요).")
        print(f"  https://faucet.solana.com 에서 Network=Devnet, 주소={payer.pubkey()} 로 받은 뒤 다시 실행하세요.")
        sys.exit(2)
    if WATCH.exists():
        print("이미 만들어 둔 시험 토큰이 있음:", watch()["mint"])
        return
    ms_a, ms_b, mint, acct = Keypair(), Keypair(), Keypair(), Keypair()
    pks = [s.pubkey() for s in sk]
    send([create(ms_a, 355), ix_init_multisig(ms_a.pubkey(), pks, 3),
          create(ms_b, 355), ix_init_multisig(ms_b.pubkey(), pks, 1)], [ms_a, ms_b], "멀티시그 A(3/5)·B(1/5) 만들기")
    send([create(mint, 82), ix_init_mint(mint.pubkey(), ms_a.pubkey(), ms_a.pubkey()),
          create(acct, 165), ix_init_account(acct.pubkey(), mint.pubkey(), payer.pubkey())], [mint, acct],
         "시험 토큰 만들기(발행·동결 권한 = A)")
    WATCH.write_text(json.dumps({"network": "devnet", "symbol": "DEMO", "mint": str(mint.pubkey()),
                                 "token_account": str(acct.pubkey()), "multisig_a": str(ms_a.pubkey()),
                                 "multisig_b": str(ms_b.pubkey()), "single_key": str(single.pubkey())},
                                indent=1), encoding="utf-8")
    send([ix_mint_to(mint.pubkey(), acct.pubkey(), ms_a.pubkey(), 1_000_000 * 10 ** DECIMALS, pks[:3])], sk[:3],
         "100만 개 발행(A의 서명자 3명)")
    status()


def set_auth(auth_type, field, new_addr, label_txt):
    w = watch()
    info = mint_info()
    cur, signers, ms_pks = current_signers(info[field])
    send([ix_set_authority(Pubkey.from_string(w["mint"]), auth_type, cur, Pubkey.from_string(new_addr), ms_pks)],
         signers, label_txt)


def to_1of5():
    set_auth(0, "mintAuthority", watch()["multisig_b"], "장면 1: 발행 권한 A(3/5) → B(1/5)")


def to_key():
    set_auth(1, "freezeAuthority", watch()["single_key"], "장면 2: 동결 권한 A(3/5) → 키 하나")


def big_mint():
    w = watch()
    info = mint_info()
    cur, signers, ms_pks = current_signers(info["mintAuthority"])
    amount = int(info["supply"]) // 2
    send([ix_mint_to(Pubkey.from_string(w["mint"]), Pubkey.from_string(w["token_account"]), cur, amount, ms_pks)],
         signers, f"장면 3: 공급량 50% 추가 발행({amount / 10 ** DECIMALS:,.0f}개)")


def restore():
    w = watch()
    for t, field in ((0, "mintAuthority"), (1, "freezeAuthority")):
        if mint_info()[field] != w["multisig_a"]:
            set_auth(t, field, w["multisig_a"], f"되돌리기: {field} → A(3/5)")
    status()


def rehearse():
    """데모 리허설: 감시 기준 → 장면 1 → 감시 → 장면 2 → 감시 → 장면 3 → 감시 → 되돌리기 → 감시 기준 갱신."""
    import subprocess

    def mon():
        subprocess.run([sys.executable, str(HERE / "monitor.py"), "once", "--network", "devnet"], check=True)

    status()
    mon()
    for step in (to_1of5, to_key, big_mint):
        step()
        mon()
    restore()
    mon()


def archive(new_token):
    """devnet 사건 기록·감시 상태·사건 자료를 지우지 않고 demo/archive_<시각>/으로 옮긴다. new_token이면 watch.json도 옮겨 다음 setup이 새 토큰을 만든다."""
    import shutil
    from datetime import datetime
    dest = DEMO / f"archive_{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    dest.mkdir(parents=True)
    moved = []
    for p in (HERE / "data" / "events_devnet.jsonl", HERE / "data" / "monitor_state_devnet.json"):
        if p.exists():
            shutil.move(str(p), str(dest / p.name))
            moved.append(p.name)
    sym = watch()["symbol"] if WATCH.exists() else "DEMO"
    for p in sorted((HERE.parent / "대시보드" / "reports").glob(f"event-*-{sym}-*")):
        shutil.move(str(p), str(dest / p.name))
        moved.append(p.name)
    if new_token and WATCH.exists():
        shutil.move(str(WATCH), str(dest / "watch.json"))
        moved.append("watch.json")
    print(f"보관 {len(moved)}개 → {dest}")
    for name in moved:
        print("  ", name)


def status():
    info = mint_info()
    print(f"DEMO 토큰 {watch()['mint']}\n  발행 권한 {label(info['mintAuthority'])} / 동결 권한 {label(info['freezeAuthority'])}"
          f" / 공급량 {int(info['supply']) / 10 ** DECIMALS:,.0f}")


if __name__ == "__main__":
    sys.stdout.reconfigure(line_buffering=True)  # 감시 출력과 순서가 섞이지 않게
    cmds = {"setup": setup, "to-1of5": to_1of5, "to-key": to_key, "big-mint": big_mint, "restore": restore,
            "status": status, "rehearse": rehearse,
            "reset": lambda: archive(False), "reset-new-token": lambda: archive(True)}
    if len(sys.argv) != 2 or sys.argv[1] not in cmds:
        print(__doc__)
        sys.exit(1)
    cmds[sys.argv[1]]()
