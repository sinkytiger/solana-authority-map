"""Squads v4 멀티시그에 올라온 제안(proposal)과 그 거래 내용을 읽어, 실행되면 무엇이 바뀌는지 풀어 쓴다(2026-11-30).

왜: Squads가 쥔 권한은 바뀌기 전에 '제안 → 승인 → 실행'을 거친다. 제안·거래 계정을 읽으면, 실행이 다음 비교보다 늦을 때 실행 전에 알릴 수 있다.
    타임락이 없으면 승인과 실행을 한 거래로 묶을 수 있어 사전 경보 없이 권한 변화로만 잡힐 수 있다(2026-11-30 검토 지적).
    토큰 내장 멀티시그(SPL multisig)는 서명을 체인 밖에서 모으므로 이 방법이 통하지 않는다.

근거(공식 소스 github.com/Squads-Protocol/v4, 2026-11-30 확인):
  - 주소: 거래 [b"multisig", 멀티시그, b"transaction", index(u64 LE)], 제안 = 거래 씨앗 + b"proposal",
          배치 하위 거래 [.., index(u64 LE), b"batch_transaction", 하위 번호(u32 LE)]  (sdk/multisig/src/pda.ts)
  - Proposal: multisig, transaction_index(u64), status(enum: Draft·Active·Rejected·Approved{ts}, Executing(값 없음), Executed·Cancelled{ts}),
              bump, approved·rejected·cancelled(Vec<Pubkey>)  (state/proposal.rs)
  - VaultTransaction: multisig, creator, index, bump, vault_index, vault_bump, ephemeral_signer_bumps(Vec<u8>), message
    message: num_signers, num_writable_signers, num_writable_non_signers(u8), account_keys(Vec<Pubkey>),
             instructions(Vec<{program_id_index u8, account_indexes Vec<u8>, data Vec<u8>}>),
             address_table_lookups(Vec<{account_key, writable_indexes Vec<u8>, readonly_indexes Vec<u8>}>)  (state/vault_transaction.rs)
  - ConfigTransaction: multisig, creator, index, bump, actions(Vec<ConfigAction>)  (state/config_transaction.rs)
  - Batch: multisig, creator, index, bump, vault_index, vault_bump, size(u32), executed_transaction_index(u32);
    VaultBatchTransaction: bump, ephemeral_signer_bumps, message  (state/batch.rs)
명령 해독: SPL Token·Token-2022 SetAuthority(6)·MintTo(7)·MintToChecked(14), AuthorityType 순서는 token-2022 interface/src/instruction.rs.
  업그레이드 로더 명령 번호(u32 LE)는 anza-xyz/solana-sdk loader-v3-interface/src/instruction.rs(Upgrade 3, SetAuthority 4, Close 5,
  ExtendProgram 6, SetAuthorityChecked 7). 브릿지 프로그램의 Anchor 명령 이름은 sha256("global:<이름>")[:8]가 맞을 때만 이름을 붙인다
  (아래 목록은 공개 소스에서 모은 후보다. 맞지 않으면 '이름 미확인'으로 남는다).
"""
import base64
import hashlib
import json
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

import read_authorities as ra
from verify_mapping import find_pda  # 순수 파이썬 PDA 계산(감시가 solders 없이도 돌게)

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
KST = timezone(timedelta(hours=9))
SQDS = "SQDS4ep65T869zMMBKyuUq6aD6EgTu8psMjkvj52pCf"
TOKEN, TOKEN22 = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA", "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
LOADER_UP = "BPFLoaderUpgradeab1e11111111111111111111111"
ALT_PROGRAM = "AddressLookupTab1e1111111111111111111111111"


def disc(kind, name):
    return hashlib.sha256(f"{kind}:{name}".encode()).digest()[:8]


D_PROPOSAL, D_VTX, D_CTX = disc("account", "Proposal"), disc("account", "VaultTransaction"), disc("account", "ConfigTransaction")
D_BATCH, D_BTX = disc("account", "Batch"), disc("account", "VaultBatchTransaction")
STATUS = ["Draft", "Active", "Rejected", "Approved", "Executing", "Executed", "Cancelled"]
STATUS_KO = {"Draft": "초안", "Active": "투표 중", "Rejected": "거부됨", "Approved": "승인 완료(실행 대기)", "Executing": "실행 중",
             "Executed": "실행됨", "Cancelled": "취소됨"}
PENDING = {"Draft", "Active", "Approved", "Executing"}
AUTH_TYPE = ["추가 발행 권한", "동결 권한", "계정 소유자", "계정 닫기", "전송 수수료 설정", "수수료 인출", "민트 닫기", "이자율",
             "영구 위임", "기밀 전송", "전송 훅", "기밀 전송 수수료", "메타데이터 포인터", "그룹 포인터", "그룹 구성원 포인터",
             "UI 배율", "일시 정지", "허가형 소각"]
LOADER_IX = {0: "버퍼 만들기", 1: "버퍼 쓰기", 2: "배포", 3: "업그레이드(다시 배포)", 4: "업그레이드 권한 변경", 5: "닫기",
             6: "크기 늘리기", 7: "업그레이드 권한 변경(서명 확인)"}  # 8·9는 현재 소스에 없어 뺐다(2026-11-30 검토)
# 브릿지·권한 프로그램의 Anchor 명령 이름 후보(LayerZero OFT, Wormhole NTT, Chainlink CCIP 풀). 값: (한국어, 높음 여부)
ANCHOR_NAMES = {
    "set_peer_config": ("상대 체인 설정 변경", True), "set_peer": ("상대 체인 주소 변경", True), "set_oft_config": ("OFT 설정 변경(관리자 포함)", True),
    "set_mint_authority": ("발행 권한 변경", True), "mint_to": ("직접 발행", True), "set_pause": ("일시 정지 설정", False),
    "set_paused": ("일시 정지 설정", False), "transfer_ownership": ("소유권 이전", True), "transfer_ownership_one_step_unchecked": ("소유권 즉시 이전", True),
    "claim_ownership": ("소유권 받기", True), "accept_ownership": ("소유권 받기", True), "set_token_authority": ("토큰 권한 이전", True),
    "set_token_authority_one_step_unchecked": ("토큰 권한 즉시 이전", True), "accept_token_authority": ("토큰 권한 받기", True),
    "claim_token_authority": ("토큰 권한 되찾기", True), "revert_token_authority": ("토큰 권한 되돌리기", True),
    "register_transceiver": ("중계기 등록", True), "deregister_transceiver": ("중계기 해제", True), "set_threshold": ("승인 기준 변경", True),
    "set_outbound_limit": ("보내기 한도 변경", False), "set_inbound_limit": ("받기 한도 변경", False),
    "transfer_mint_authority_to_multisig": ("발행 권한을 멀티시그로 이전", True), "init_chain_remote_config": ("상대 체인 등록", True),
    "edit_chain_remote_config": ("상대 체인 설정 변경", True), "append_remote_pool_addresses": ("상대 풀 주소 추가", True),
    "set_router": ("라우터 변경", True), "set_chain_rate_limit": ("체인별 한도 변경", False), "set_rate_limit_admin": ("한도 관리자 변경", True),
    "delete_chain_config": ("상대 체인 삭제", False), "configure_allow_list": ("허용 목록 설정", False), "withdraw_fee": ("수수료 인출", False),
    # 2026-11-30 검토 지적으로 더함(공개 소스에 있는 관리 명령)
    "transfer_admin": ("관리자 이전", True), "set_delegate": ("엔드포인트 위임자 변경", True), "set_rate_limit": ("한도 변경", False),
    "set_wormhole_peer": ("중계기 상대 주소 변경", True), "claim_token_authority_to_multisig": ("토큰 권한을 멀티시그로 되찾기", True),
    "accept_token_authority_from_multisig": ("멀티시그에서 토큰 권한 받기", True), "set_rmn": ("RMN 주소 변경", True),
    "transfer_mint_authority_to_pda_signer": ("발행 권한을 풀 서명 주소로 이전", True), "remove_from_allow_list": ("허용 목록에서 제거", False),
}
ANCHOR_BY_DISC = {disc("global", n): (n, ko, hi) for n, (ko, hi) in ANCHOR_NAMES.items()}
# LayerZero 엔드포인트(76y77…) 명령. 원문: LayerZero-v2 solana endpoint/src/lib.rs·instructions/oapp/*.rs, messagelib-interface SetConfigParams
#   {oapp, eid u32, config_type u32(1 실행자, 2 보내기 검증, 3 받기 검증), config}, SetReceiveLibraryParams{receiver, eid, new_lib, grace_period}
#   (2026-11-30 확인). 값: (한국어, 감시 OApp이면 등급)
LZ_ENDPOINT = "76y77prsiCMvXMjuoZ5VRrhG5qYBrUMYTE5WgHqgjEn6"
LZ_EP_NAMES = {"set_config": ("검증 설정 변경", None), "set_delegate": ("엔드포인트 위임자 변경", "높음"),
               "set_receive_library": ("받기 라이브러리 변경", "높음"), "set_receive_library_timeout": ("받기 라이브러리 유예 변경", "중간"),
               "set_send_library": ("보내기 라이브러리 변경", "중간"), "init_receive_library": ("받기 라이브러리 준비", "중간"),
               "init_send_library": ("보내기 라이브러리 준비", "중간"), "init_config": ("검증 설정 준비", "중간"), "init_nonce": ("경로 준비", "정보"),
               "register_oapp": ("OApp 등록", "중간"), "skip": ("메시지 건너뛰기", "중간"), "nilify": ("메시지 무효화", "중간"),
               "burn": ("메시지 지우기", "중간"), "clear": ("메시지 처리 완료 표시", "정보")}
LZ_EP_BY_DISC = {disc("global", n): n for n in LZ_EP_NAMES}
LZ_CONFIG_TYPE = {1: ("실행자 설정", "중간"), 2: ("보내기 검증자(DVN) 설정", "중간"), 3: ("받기 검증자(DVN) 설정", "높음")}


def classify_lz_endpoint(accts, data, ctx):
    """LayerZero 엔드포인트 명령 → (등급, 설명). 감시하는 OFT(OApp)가 아니면 한 단계 낮춘다(높음→중간, 중간→정보)."""
    n = LZ_EP_BY_DISC.get(bytes(data[:8]))
    if not n:
        return "정보", "LayerZero 엔드포인트 명령"
    ko, lvl = LZ_EP_NAMES[n]
    oapp, eid = None, None
    if n in ("set_config", "set_receive_library", "set_send_library", "init_config", "init_receive_library", "init_send_library",
             "set_receive_library_timeout") and len(data) >= 44:
        oapp, eid = ra.b58encode(bytes(data[8:40])), int.from_bytes(bytes(data[40:44]), "little")
    elif n == "set_delegate" and accts:
        oapp = accts[0]
    if n == "set_config" and len(data) >= 48:
        ko, lvl = LZ_CONFIG_TYPE.get(int.from_bytes(bytes(data[44:48]), "little"), ("설정 변경(종류 미확인)", "중간"))
    who = (ctx.get("oapps") or {}).get(oapp)
    if not who and lvl in ("높음", "중간"):
        lvl = {"높음": "중간", "중간": "정보"}[lvl]
    chain = (ctx.get("lz_eids") or {}).get(eid) if eid else None
    where = f" {chain or f'eid {eid}'} 경로" if eid else ""
    tgt = f"{who} OFT" if who else (f"{oapp[:4]}…" if oapp else "엔드포인트")
    return lvl, f"LayerZero {tgt}: {ko}{where}({n})"
SEV = {"치명": 0, "높음": 1, "중간": 2, "낮음": 3, "정보": 4}
TOKEN_IX = {3: "토큰 보내기", 12: "토큰 보내기(확인)", 4: "위임 허용", 13: "위임 허용(확인)", 8: "소각", 15: "소각(확인)", 9: "토큰 계정 닫기",
            10: "토큰 계정 동결", 11: "토큰 계정 동결 해제", 1: "토큰 계정 만들기", 18: "토큰 계정 만들기"}
KNOWN = {"ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL": "연결 토큰 계정 만들기", "11111111111111111111111111111111": "SOL 보내기·계정 만들기",
         "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr": "메모", "ComputeBudget111111111111111111111111111111": "수수료 설정"}


# ---------------- 주소 ----------------
def pda(seeds, program=SQDS):
    return find_pda(seeds, program)


def lz_delegate_accounts(oapp):
    """OFT set_oft_config(Delegate)가 엔드포인트 set_delegate를 부를 때 넘기는 나머지 계정(2026-12-01).
    oapp endpoint_cpi: [엔드포인트 프로그램, OApp, OApp 등록 계정, 이벤트 권한, 엔드포인트 프로그램]. 순서가 다르면 실행이 실패한다
    (SOON 제안 #6~#8을 메인넷 모의 실행해 ConstraintAddress, 같은 변경을 이 순서로 넣은 #9는 2026-01-04 실행됨)."""
    return [LZ_ENDPOINT, oapp, find_pda([b"OApp", kb(oapp)], LZ_ENDPOINT), find_pda([b"__event_authority"], LZ_ENDPOINT), LZ_ENDPOINT]


def kb(addr):
    return ra.b58decode(addr)


def tx_pda(ms, i):
    return pda([b"multisig", kb(ms), b"transaction", i.to_bytes(8, "little")])


def proposal_pda(ms, i):
    return pda([b"multisig", kb(ms), b"transaction", i.to_bytes(8, "little"), b"proposal"])


def batch_tx_pda(ms, i, j):
    return pda([b"multisig", kb(ms), b"transaction", i.to_bytes(8, "little"), b"batch_transaction",
                j.to_bytes(4, "little")])


def programdata_of(program_id):
    return pda([kb(program_id)], LOADER_UP)


# ---------------- 해독 ----------------
class R:
    def __init__(self, b, o=0):
        self.b, self.o = b, o

    def take(self, n):
        if self.o + n > len(self.b):
            raise ValueError("계정 데이터가 짧음")
        v = self.b[self.o:self.o + n]
        self.o += n
        return v

    def u8(self): return self.take(1)[0]
    def u16(self): return int.from_bytes(self.take(2), "little")
    def u32(self): return int.from_bytes(self.take(4), "little")
    def u64(self): return int.from_bytes(self.take(8), "little")
    def i64(self): return int.from_bytes(self.take(8), "little", signed=True)
    def key(self): return ra.b58encode(self.take(32))

    def vec(self, f, limit=10_000):
        n = self.u32()
        if n > limit:
            raise ValueError(f"목록 길이 이상: {n}")
        return [f() for _ in range(n)]

    def bytes_vec(self):
        return self.take(self.u32())


def decode_proposal(raw):
    if raw[:8] != D_PROPOSAL:
        raise ValueError("Proposal 식별자 불일치")
    r = R(raw, 8)
    ms, idx = r.key(), r.u64()
    tag = r.u8()
    if tag >= len(STATUS):
        raise ValueError(f"제안 상태 값 이상: {tag}")
    ts = None if STATUS[tag] == "Executing" else r.i64()
    r.u8()  # bump
    return {"multisig": ms, "index": idx, "status": STATUS[tag], "status_ts": ts,
            "approved": r.vec(r.key, 64), "rejected": r.vec(r.key, 64), "cancelled": r.vec(r.key, 64)}


def decode_message(r):
    ns, nws, nwn = r.u8(), r.u8(), r.u8()
    keys = r.vec(r.key, 256)
    ixs = r.vec(lambda: {"prog": r.u8(), "accts": list(r.bytes_vec()), "data": r.bytes_vec()}, 64)
    luts = r.vec(lambda: {"key": r.key(), "w": list(r.bytes_vec()), "r": list(r.bytes_vec())}, 32)
    return {"num_signers": ns, "num_writable_signers": nws, "num_writable_non_signers": nwn, "keys": keys,
            "instructions": ixs, "lookups": luts}


def decode_transaction(raw):
    """거래 계정(Vault·Config·Batch·VaultBatch) 해독. 모르는 식별자면 kind=unknown."""
    d, r = raw[:8], R(raw, 8)
    if d == D_VTX:
        ms, creator, idx = r.key(), r.key(), r.u64()
        r.u8()
        vault_index = r.u8()
        r.u8()
        r.bytes_vec()  # ephemeral_signer_bumps
        return {"kind": "vault", "multisig": ms, "creator": creator, "index": idx, "vault_index": vault_index, "message": decode_message(r)}
    if d == D_CTX:
        ms, creator, idx = r.key(), r.key(), r.u64()
        r.u8()
        return {"kind": "config", "multisig": ms, "creator": creator, "index": idx, "actions": r.vec(lambda: decode_action(r), 32)}
    if d == D_BATCH:
        ms, creator, idx = r.key(), r.key(), r.u64()
        r.u8()
        vault_index = r.u8()
        r.u8()
        return {"kind": "batch", "multisig": ms, "creator": creator, "index": idx, "vault_index": vault_index,
                "size": r.u32(), "executed": r.u32()}
    if d == D_BTX:
        r.u8()
        r.bytes_vec()
        return {"kind": "batch_tx", "message": decode_message(r)}
    return {"kind": "unknown", "disc": d.hex()}


def decode_action(r):
    t = r.u8()
    if t == 0:
        k = r.key()
        return {"type": "구성원 추가", "member": k, "mask": r.u8()}
    if t == 1:
        return {"type": "구성원 제거", "member": r.key()}
    if t == 2:
        return {"type": "승인 기준 변경", "value": r.u16()}
    if t == 3:
        return {"type": "타임락 변경", "value": r.u32()}
    if t == 4:
        ck, vi, mint, amount, period = r.key(), r.u8(), r.key(), r.u64(), r.u8()
        return {"type": "지출 한도 추가", "mint": mint, "amount": amount, "period": period,
                "members": r.vec(r.key, 64), "destinations": r.vec(r.key, 64)}
    if t == 5:
        return {"type": "지출 한도 제거", "spending_limit": r.key()}
    if t == 6:
        return {"type": "임대료 수거자 변경", "value": r.key() if r.u8() == 1 else None}
    raise ValueError(f"구성 변경 종류 이상: {t}")


def resolve_keys(msg, alts):
    """정적 주소 + 주소 조회 테이블(쓰기 → 읽기 순서). alts: {테이블 주소: [주소들]}. 못 읽은 테이블이면 None 자리."""
    w, ro = [], []
    for lk in msg["lookups"]:
        table = alts.get(lk["key"])
        w += [table[i] if table and i < len(table) else None for i in lk["w"]]
        ro += [table[i] if table and i < len(table) else None for i in lk["r"]]
    return msg["keys"] + w + ro


def parse_alt(acct):
    raw = base64.b64decode(acct["data"][0]) if acct else b""
    return [ra.b58encode(raw[i:i + 32]) for i in range(56, len(raw) - 31, 32)]


# ---------------- 명령 풀이 ----------------
def classify_ix(prog, accts, data, ctx):
    """명령 하나 → (등급, 설명). ctx: mints{민트: 심볼}, programdata{programdata: 프로그램 이름}, programs{프로그램: 이름}, auth_programs{프로그램: 이름}."""
    a = lambda i: accts[i] if i < len(accts) else None
    if prog in (TOKEN, TOKEN22) and data:
        sym = ctx["mints"].get(a(0))
        if data[0] == 6 and len(data) >= 3:
            kind = AUTH_TYPE[data[1]] if data[1] < len(AUTH_TYPE) else f"권한 종류 {data[1]}"
            new = ra.b58encode(data[3:35]) if data[2] == 1 and len(data) >= 35 else None
            nm = (ctx.get("names") or {}).get(new) if new else None
            what = f"{kind} " + ((f"→ {nm}({new[:4]}…{new[-4:]})" if nm else f"→ {new[:4]}…{new[-4:]}") if new else "해제")
            return ("높음", f"{sym} {what}") if sym else ("정보", f"다른 토큰 계정의 {what}")
        if data[0] in (7, 14) and len(data) >= 9:
            amt = int.from_bytes(data[1:9], "little")
            return ("높음", f"{sym} 발행 {amt:,}(최소 단위)") if sym else ("정보", "다른 토큰 발행")
        return ("정보", TOKEN_IX.get(data[0], f"토큰 명령 {data[0]}"))
    if prog == LOADER_UP and len(data) >= 4:
        n = int.from_bytes(data[:4], "little")
        target = ctx["programdata"].get(a(0)) or ctx["programs"].get(a(1))
        ko = LOADER_IX.get(n, f"로더 명령 {n}")
        if target and n in (3, 4, 5, 6, 7):
            return "높음", f"{target} {ko}"
        return "정보", f"다른 프로그램의 {ko}" if n in (3, 4, 5, 6, 7) else ko
    if prog in ctx["auth_programs"]:
        name = ctx["auth_programs"][prog]
        hit = ANCHOR_BY_DISC.get(bytes(data[:8]))
        if hit:
            return ("높음" if hit[2] else "중간"), f"{name}: {hit[1]}({hit[0]})"
        return "중간", f"{name}: 명령(이름 미확인)"
    if prog == LZ_ENDPOINT and data:
        return classify_lz_endpoint(accts, data, ctx)
    if prog == SQDS:
        return "정보", "Squads 명령"
    if prog in KNOWN:
        return "정보", KNOWN[prog]
    return "정보", f"기타 프로그램 {prog[:4]}…{prog[-4:]} 명령"


def summarize(tx, keys, ctx):
    """거래 하나 → (최고 등급, 설명 목록)."""
    items = []
    if tx["kind"] in ("vault", "batch_tx"):
        for ix in tx["message"]["instructions"]:
            prog = keys[ix["prog"]] if ix["prog"] < len(keys) else None
            accts = [keys[i] if i < len(keys) else None for i in ix["accts"]]
            items.append(classify_ix(prog, accts, ix["data"], ctx) if prog else ("중간", "주소 조회 테이블을 못 읽어 명령 대상 미확인"))
    elif tx["kind"] == "config":
        for act in tx["actions"]:
            lvl = "높음" if act["type"] in ("구성원 추가", "구성원 제거", "승인 기준 변경", "타임락 변경") else "중간" if "지출" in act["type"] else "정보"
            val = act.get("value")
            items.append((lvl, f"멀티시그 {act['type']}" + (f" → {val}" if isinstance(val, int) else "")))
    elif tx["kind"] == "batch":
        items.append(("중간", f"배치 거래 {tx['size']}건(하위 거래는 따로 읽음)"))
    else:
        items.append(("중간", "해독하지 못한 거래 종류"))
    top = min((SEV[x[0]] for x in items), default=SEV["정보"])
    return [k for k, v in SEV.items() if v == top][0], dedupe([x[1] for x in items])


def touched_mints(tx, keys, ctx):
    """거래가 토큰 명령으로 건드리는 감시 대상 민트(첫 계정이 민트인 SetAuthority·MintTo 등)."""
    out = []
    if tx and "message" in tx:
        for ix in tx["message"]["instructions"]:
            prog = keys[ix["prog"]] if ix["prog"] < len(keys) else None
            first = keys[ix["accts"][0]] if ix["accts"] and ix["accts"][0] < len(keys) else None
            if prog in (TOKEN, TOKEN22) and first in ctx.get("mints", {}) and first not in out:
                out.append(first)
    return out


# LayerZero OFT set_oft_config의 SetOFTConfigParams(0 Admin, 1 Delegate, 2 DefaultFee, 3 Paused, 4 Pauser, 5 Unpauser).
# 원문: LayerZero-Labs/devtools examples/oft-solana/programs/oft/src/instructions/set_oft_config.rs(2026-12-01 확인).
# 계정 순서: admin(서명), oft_store. Delegate는 엔드포인트 set_delegate를 CPI로 부른다.
OFT_SET_CONFIG = disc("global", "set_oft_config")

# 토큰 SetAuthority 권한 종류 → 민트 칸(build_dashboard가 최소 서명을 셀 때 보는 칸만). Token-2022 AuthorityType 순서(AUTH_TYPE과 같음)
AUTH_FIELD = {0: "mintAuthority", 1: "freezeAuthority", 4: "ext.transferFeeConfig.authority", 6: "ext.mintCloseAuthority",
              8: "ext.permanentDelegate", 10: "ext.transferHook.authority"}


def effects(tx, keys, ctx):
    """거래가 실행되면 바뀌는 권한 구조(제안 영향 미리보기, 2026-12-01). 최소 서명 계산에 들어가는 것만 뽑는다.
    squads: Squads 구성 변경(구성원 추가·제거, 승인 기준, 타임락) / mint_auth: 감시 민트의 권한 이전 /
    upgrade_auth: 프로그램 업그레이드 권한 이전(로더 SetAuthority·SetAuthorityChecked) / lz_delegate: LayerZero 엔드포인트 위임자 변경
    (엔드포인트 set_delegate, OFT set_oft_config Delegate) / oft_admin: OFT 관리자 변경(set_oft_config Admin, 2026-12-01)."""
    out = []
    if not tx:
        return out
    if tx["kind"] == "config":
        ops = {"구성원 추가": "add", "구성원 제거": "remove", "승인 기준 변경": "threshold", "타임락 변경": "timelock"}
        acts = [{"op": ops[a["type"]], **{k: a[k] for k in ("member", "mask", "value") if k in a}} for a in tx["actions"] if a["type"] in ops]
        if acts:
            out.append({"t": "squads", "multisig": tx["multisig"], "actions": acts})
        return out
    if "message" not in tx:
        return out
    for ix in tx["message"]["instructions"]:
        prog = keys[ix["prog"]] if ix["prog"] < len(keys) else None
        accts = [keys[i] if i < len(keys) else None for i in ix["accts"]]
        data = bytes(ix["data"] or b"")
        if prog in (TOKEN, TOKEN22) and len(data) >= 3 and data[0] == 6 and accts and accts[0] in ctx.get("mints", {}):
            if data[1] in AUTH_FIELD:
                new = ra.b58encode(data[3:35]) if data[2] == 1 and len(data) >= 35 else None
                out.append({"t": "mint_auth", "mint": accts[0], "field": AUTH_FIELD[data[1]], "new": new})
        elif prog == LOADER_UP and len(data) >= 4 and int.from_bytes(data[:4], "little") in (4, 7) and accts:
            out.append({"t": "upgrade_auth", "programdata": accts[0], "new": accts[2] if len(accts) > 2 else None})
        elif len(data) >= 41 and data[:8] == OFT_SET_CONFIG and len(accts) > 1 and accts[1] in (ctx.get("oapps") or {}):
            if data[8] == 0:  # Admin: OFT 관리자(상대 체인 주소 등을 바꾸는 자리)
                out.append({"t": "oft_admin", "store": accts[1], "new": ra.b58encode(data[9:41])})
            elif data[8] == 1:  # Delegate: 엔드포인트 위임자. 엔드포인트 set_delegate를 부르므로 나머지 계정이 정해진 모양이어야 한다
                out.append({"t": "lz_delegate", "oapp": accts[1], "new": ra.b58encode(data[9:41]), "via": "set_oft_config",
                            "acct_ok": accts[2:7] == lz_delegate_accounts(accts[1])})
        elif prog == LZ_ENDPOINT and len(data) >= 40 and LZ_EP_BY_DISC.get(data[:8]) == "set_delegate" and accts:
            out.append({"t": "lz_delegate", "oapp": accts[0], "new": ra.b58encode(data[8:40])})
        elif (prog == LZ_ENDPOINT and len(data) >= 52 and LZ_EP_BY_DISC.get(data[:8]) == "set_config"
              and int.from_bytes(data[44:48], "little") == 3):  # 받기 검증자(DVN) 설정: 실행되면 필요한 검증자 수
            eid = int.from_bytes(data[40:44], "little")
            out.append({"t": "lz_recv_uln", "oapp": ra.b58encode(data[8:40]), "eid": eid,
                        "chain": (ctx.get("lz_eids") or {}).get(eid), "need": uln_need(data[52:52 + int.from_bytes(data[48:52], "little")])})
    return out


def uln_need(cfg):
    """set_config의 받기 ULN 설정(borsh UlnConfig: confirmations u64, required_dvn_count u8, optional_dvn_count u8,
    optional_dvn_threshold u8, required_dvns Vec<Pubkey>, optional_dvns Vec<Pubkey>) → 메시지를 통과시키는 데 드는 검증자 수.
    0은 LayerZero 기본 설정을 따른다는 뜻이라 그 부분이 있으면 None, 255는 '없음'(uln.rs get_config). 해독 실패도 None."""
    try:
        r = R(bytes(cfg))
        r.u64()
        req_n, opt_n, opt_th = r.u8(), r.u8(), r.u8()
        req = r.vec(r.key, 64)
    except (ValueError, IndexError):
        return None
    if req_n == 0 or opt_n == 0:
        return None
    return (0 if req_n == 255 else len(req)) + (0 if opt_n == 255 else opt_th)


def dedupe(lines):
    """같은 설명이 이어지면 '× n'으로 묶는다."""
    out = []
    for x in lines:
        if out and out[-1][0] == x:
            out[-1][1] += 1
        else:
            out.append([x, 1])
    return [x if n == 1 else f"{x} × {n}" for x, n in out]


# ---------------- 읽기 ----------------
# ---------------- 실행 가능성: Squads 실행 검사·모의 실행(2026-12-01) ----------------
# Squads v4 원문(github.com/Squads-Protocol/v4 main 3a39735, 2026-11-09 커밋, 2026-12-01 확인):
#  - config_transaction_execute: 승인 완료 + 타임락 경과 + 무효 아님(transaction_index > stale_transaction_index).
#    구성원 추가·제거, 승인 기준·타임락 변경은 invalidate_prior_transactions(stale = transaction_index): 그때까지 만든 제안은 모두 무효.
#    구성원 제거는 구성원이 아니면 NotAMember. 다 적용한 뒤 multisig.invariant(): 중복 구성원 없음, 권한 비트 < 8,
#    제안·실행·투표 권한 구성원 각 1명 이상, 승인 기준 1 이상·투표권자 수 이하, 타임락 3개월(MAX_TIME_LOCK) 이하.
#  - proposal_approve·reject: 투표 중 + 무효 아님. proposal_cancel: 승인 완료 제안만(무효여도 됨). 그래서 투표 중·초안인 무효 제안은 영영 그대로다.
#  - vault_transaction_execute·batch_execute_transaction: 승인 완료 + 타임락 경과. 무효 검사는 없다(무효 전에 승인됐으면 실행 가능).
SQ_MAX_TIME_LOCK = 3 * 30 * 24 * 60 * 60
INVALIDATING = {"add", "remove", "threshold", "timelock"}
SIMULATE = True       # 시험에서는 끈다
SIM_TTL = 6 * 3600    # 같은 제안(상태·승인 수 그대로)은 6시간 안이면 지난 모의 실행 결과를 쓴다
SIM_BUDGET = 24       # read_proposals 한 번에 돌리는 모의 실행 수(배치는 하위 거래마다 1). 넘는 것은 다음 비교로 미룬다(주기가 길어지지 않게)
D_OFTSTORE, D_OAPPREG = disc("account", "OFTStore"), disc("account", "OAppRegistry")


def squads_check(cfg, actions):
    """구성 변경을 지금 구성에 적용했을 때 Squads가 실행을 거부하는 이유(통과면 빈 목록, 구성을 모르면 None).
    cfg: 감시 상태의 squads 항목({"threshold", "time_lock_sec", "members": [[주소, 권한 비트]]}). actions: effects의 squads actions."""
    if not cfg or cfg.get("members") is None:
        return None
    members = [list(m) for m in cfg["members"]]
    th, tl = cfg["threshold"], cfg.get("time_lock_sec") or 0
    for a in actions:
        if a["op"] == "add":
            members.append([a["member"], a.get("mask", 0)])
        elif a["op"] == "remove":
            hit = next((m for m in members if m[0] == a["member"]), None)
            if hit is None:
                return [f"구성원이 아닌 {a['member'][:4]}…를 빼려 해 Squads가 실행을 거부한다(NotAMember)"]
            members.remove(hit)
        elif a["op"] == "threshold":
            th = a["value"]
        elif a["op"] == "timelock":
            tl = a["value"]
    keys = [m[0] for m in members]
    count = lambda bit: sum(1 for _, mk in members if mk & bit)
    why = []
    if len(set(keys)) != len(keys):
        why.append("이미 있는 구성원을 다시 넣어 Squads가 실행을 거부한다(DuplicateMember)")
    if any(mk >= 8 for _, mk in members):
        why.append("모르는 권한 비트가 있어 Squads가 실행을 거부한다(UnknownPermission)")
    for bit, name, code in ((1, "제안", "NoProposers"), (4, "실행", "NoExecutors"), (2, "투표", "NoVoters")):
        if count(bit) == 0:
            why.append(f"{name} 권한 구성원이 없어져 Squads가 실행을 거부한다({code})")
    if th < 1 or th > count(2):
        why.append(f"승인 기준 {th}명이 투표권자 {count(2)}명보다 많거나 0이라 Squads가 실행을 거부한다(InvalidThreshold)")
    if tl > SQ_MAX_TIME_LOCK:
        why.append("타임락이 3개월을 넘어 Squads가 실행을 거부한다(TimeLockExceedsMaxAllowed)")
    return why


def _cu16(n):
    out = b""
    while True:
        b, n = n & 0x7F, n >> 7
        if not n:
            return out + bytes([b])
        out += bytes([b | 0x80])


def flatten_lookups(msg, alts):
    """프로그램 주소를 조회 테이블에서 불러오는 메시지(Squads 안에서는 되지만 맨 위 거래에서는 안 됨, 2026-12-01 C9sTdC #155)를
    조회 테이블 없이 모든 주소를 정적 주소로 옮긴 메시지로 바꾼다. 순서: 쓰기 서명 → 읽기 서명 → 쓰기 비서명(+테이블 쓰기) → 읽기 비서명(+테이블 읽기)."""
    keys, ns, nws, nwn = msg["keys"], msg["num_signers"], msg["num_writable_signers"], msg["num_writable_non_signers"]
    lw, lr = [], []
    for lk in msg["lookups"]:
        table = alts.get(lk["key"])
        if not table or any(i >= len(table) for i in lk["w"] + lk["r"]):
            raise ValueError(f"조회 테이블 {lk['key'][:4]}…를 못 읽음")
        lw += [table[i] for i in lk["w"]]
        lr += [table[i] for i in lk["r"]]
    old = keys + lw + lr
    new = keys[:ns + nwn] + lw + keys[ns + nwn:] + lr
    pos = {j: new.index(k) for j, k in enumerate(old)}  # 같은 주소가 두 번 나오면 첫 자리로
    return {"num_signers": ns, "num_writable_signers": nws, "num_writable_non_signers": nwn + len(lw), "keys": new, "lookups": [],
            "instructions": [{"prog": pos[ix["prog"]], "accts": [pos[a] for a in ix["accts"]], "data": ix["data"]} for ix in msg["instructions"]]}


def sim_tx(msg, payer=None, alts=None):
    """Squads 금고 거래 메시지 → 모의 실행용 v0 거래 바이트(서명 자리는 0, 블록 해시는 RPC가 바꿔 넣음).
    payer를 주면 맨 앞에 수수료 낼 서명자로 넣고 명령의 계정 번호를 하나씩 민다(실제 실행 때 수수료는 실행하는 구성원이 낸다).
    프로그램 주소가 조회 테이블에 있으면 alts로 정적 주소로 옮긴다(flatten_lookups)."""
    if any(ix["prog"] >= len(msg["keys"]) for ix in msg["instructions"]):
        msg = flatten_lookups(msg, alts or {})
    keys = list(msg["keys"])
    ns, nws, nwn, sh = msg["num_signers"], msg["num_writable_signers"], msg["num_writable_non_signers"], 0
    if payer:
        keys, ns, nws, sh = [payer] + keys, ns + 1, nws + 1, 1
    if len(keys) + sum(len(lk["w"]) + len(lk["r"]) for lk in msg["lookups"]) > 256:
        raise ValueError("계정이 256개를 넘음")
    out = bytes([0x80, ns, ns - nws, len(keys) - ns - nwn]) + _cu16(len(keys))
    for k in keys:
        b = kb(k)
        if len(b) > 32:
            raise ValueError("주소 길이 이상")
        out += b.rjust(32, b"\0")
    out += b"\x11" * 32 + _cu16(len(msg["instructions"]))
    for ix in msg["instructions"]:
        accts = [a + sh for a in ix["accts"]]
        out += bytes([ix["prog"] + sh]) + _cu16(len(accts)) + bytes(accts) + _cu16(len(ix["data"] or b"")) + bytes(ix["data"] or b"")
    out += _cu16(len(msg["lookups"]))
    for lk in msg["lookups"]:
        out += kb(lk["key"]).rjust(32, b"\0") + _cu16(len(lk["w"])) + bytes(lk["w"]) + _cu16(len(lk["r"])) + bytes(lk["r"])
    tx = _cu16(ns) + b"\0" * 64 * ns + out
    if len(tx) > 1232:
        raise ValueError(f"거래가 {len(tx)}바이트로 한도(1232)를 넘음")
    return tx


def post_addr(ef):
    """효과가 바꾸는 값을 담은 계정(모의 실행 뒤 상태를 읽어 미리보기와 대조할 곳). 대조하지 않는 효과면 None."""
    return {"mint_auth": lambda: ef["mint"], "upgrade_auth": lambda: ef["programdata"], "oft_admin": lambda: ef["store"],
            "lz_delegate": lambda: find_pda([b"OApp", kb(ef["oapp"])], LZ_ENDPOINT)}.get(ef["t"], lambda: None)()


def post_value(ef, raw):
    """모의 실행 뒤 계정 원본에서 효과가 바꾸는 값을 읽는다. (읽었는지, 값). 형식을 모르거나 확장 권한이면 (False, None)."""
    if raw is None:
        return False, None
    some = lambda tag, key: ra.b58encode(key) if tag == 1 else None
    if ef["t"] == "mint_auth" and ef["field"] == "mintAuthority" and len(raw) >= 82:
        return True, some(int.from_bytes(raw[0:4], "little"), raw[4:36])
    if ef["t"] == "mint_auth" and ef["field"] == "freezeAuthority" and len(raw) >= 82:
        return True, some(int.from_bytes(raw[46:50], "little"), raw[50:82])
    if ef["t"] == "upgrade_auth" and len(raw) >= 45 and int.from_bytes(raw[0:4], "little") == 3:
        return True, some(raw[12], raw[13:45])
    if ef["t"] == "oft_admin" and raw[:8] == D_OFTSTORE and len(raw) >= 154:
        return True, ra.b58encode(raw[122:154])
    if ef["t"] == "lz_delegate" and raw[:8] == D_OAPPREG and len(raw) >= 40:
        return True, ra.b58encode(raw[8:40])
    return False, None


def sim_check(effects, post):
    """모의 실행 뒤 계정 값과 미리보기(효과의 새 값) 대조. 돌려줌 {"checked", "same", "diff": [설명]}."""
    out = {"checked": 0, "same": 0, "diff": []}
    for ef in effects:
        a = post_addr(ef)
        if a is None or a not in post:
            continue
        ok, val = post_value(ef, post[a])
        if not ok:
            continue
        out["checked"] += 1
        if val == ef["new"]:
            out["same"] += 1
        else:
            out["diff"].append(f"{ef['t']} {a[:4]}…: 미리보기 {str(ef['new'])[:4]}… / 모의 실행 {str(val)[:4]}…")
    return out


def sim_err_text(err, logs):
    """모의 실행 오류 → 짧은 글. 예: 「명령 1번째 Custom 2012(ConstraintAddress)」."""
    if err is None:
        return None
    if isinstance(err, dict) and "InstructionError" in err:
        i, e = err["InstructionError"]
        e_txt = e if isinstance(e, str) else (f"Custom {e['Custom']}" if "Custom" in e else json.dumps(e, ensure_ascii=False))
        code = next((ln.split("Error Code: ")[1].split(".")[0] for ln in reversed(logs or []) if "Error Code: " in ln), None)
        acct = next((ln.split("caused by account: ")[1].split(".")[0] for ln in reversed(logs or []) if "caused by account: " in ln), None)
        if not code and any("already in use" in ln for ln in logs or []):  # 시스템 프로그램 Allocate: 만들 계정이 이미 있음
            code = "만들 계정이 이미 있음"
        return f"명령 {i + 1}번째 {e_txt}" + (f"({code}" + (f", 계정 {acct}" if acct else "") + ")" if code else "")
    return json.dumps(err, ensure_ascii=False)[:120]


def sim_log(logs):
    """실패 원인을 보여 주는 로그 한 줄(Anchor 오류 → 'failed' 줄 → 마지막 줄)."""
    logs = logs or []
    pick = (next((ln for ln in reversed(logs) if "AnchorError" in ln), None) or next((ln for ln in reversed(logs) if "failed" in ln), None)
            or (logs[-1] if logs else None))
    if pick is None:
        return None
    prev = logs[logs.index(pick) - 1] if logs.index(pick) > 0 and "failed" in pick and "AnchorError" not in pick else None
    return ((prev + " / ") if prev else "") + pick[:240]


SYSTEM_PROGRAM = "11111111111111111111111111111111"
FEE_LAMPORTS = 1_000_000  # 수수료 낼 계정으로 고르는 최소 잔액(0.001 SOL)


def pick_payer(cands, msg, fetch=None):
    """수수료 낼 계정 고르기: 후보(만든 사람 → 실행 권한 구성원 → 그 밖) 가운데 시스템 계정이고 데이터가 없고 잔액이 있는 첫 계정.
    실제 실행 때 수수료는 실행하는 구성원이 낸다. 메시지 안에 이미 있는 주소는 뺀다. 없으면 None(메시지 첫 서명자가 낸다)."""
    cands = [c for c in dict.fromkeys(c for c in cands if c) if c not in msg["keys"]]
    if not cands:
        return None, None
    accs = (fetch or ra.get_accounts)(cands, "base64")
    for c in cands:
        a = accs.get(c)
        if a and a["owner"] == SYSTEM_PROGRAM and a["lamports"] >= FEE_LAMPORTS and not base64.b64decode(a["data"][0]):
            return c, cands.index(c)
    return None, None


def simulate(msg, effects, payers=(), rpc=None, fetch=None, picked=None, alts=None):
    """금고 거래 메시지를 지금 체인 상태로 모의 실행한다(simulateTransaction, 서명 검사 끔, 보내지 않음).
    Squads를 거치지 않고 안의 명령을 바로 돌리므로 호출 깊이·계산량은 실제와 다를 수 있다.
    payers: 수수료 낼 계정 후보(pick_payer). 돌려줌 {"at", "ok"(True·False·None=못 함), "err", "payer", "post"(대조 결과, 성공일 때)}."""
    rpc = rpc or ra.rpc
    addrs = list(dict.fromkeys(a for a in (post_addr(ef) for ef in effects or []) if a))

    def run(p):
        cfg = {"encoding": "base64", "sigVerify": False, "replaceRecentBlockhash": True, "commitment": "confirmed"}
        if addrs:
            cfg["accounts"] = {"addresses": addrs, "encoding": "base64"}
        return rpc("simulateTransaction", [base64.b64encode(sim_tx(msg, p, alts)).decode(), cfg])["value"]

    now = int(datetime.now(KST).timestamp())
    try:
        p, rank = picked if picked is not None else pick_payer(list(payers), msg, fetch)
        v = run(p)
    except Exception as ex:
        return {"at": now, "ok": None, "err": f"모의 실행 못 함({type(ex).__name__}: {str(ex)[:80]})", "payer": None}
    out = {"at": now, "ok": v.get("err") is None, "err": sim_err_text(v.get("err"), v.get("logs")),
           "payer": p and f"후보 {rank + 1}번째({p[:4]}…)" or "메시지 첫 서명자"}
    if v.get("err") in ("AccountNotFound", "InsufficientFundsForFee", "InvalidAccountForFee"):  # 명령이 아니라 수수료 계정 문제
        out.update(ok=None, err=f"모의 실행 못 함(수수료 계정 {v['err']})")
    if not out["ok"]:
        out["log"] = sim_log(v.get("logs"))
    if out["ok"] and addrs:
        accs = v.get("accounts") or [None] * len(addrs)
        out["post"] = sim_check(effects, {a: (base64.b64decode(x["data"][0]) if x else None) for a, x in zip(addrs, accs)})
    return out


def simulate_item(t, msgs, effects_of, prev_item, status, approved, payers=(), rpc=None, budget=None, fetch=None, alts=None):
    """진행 중 금고·배치 제안 하나의 모의 실행(배치는 하위 거래마다 따로 돌려 묶는다, 앞 거래의 결과는 이어받지 않음).
    상태·승인 수가 그대로이고 SIM_TTL 안이면 지난 결과를 쓴다. payers: 수수료 낼 계정 후보(만든 사람을 맨 앞에 붙인다).
    budget({"left": n}): 이번 읽기에서 더 돌릴 수 있는 모의 실행 수. 모자라면 지난 결과(없으면 「대기」)를 돌려주고 다음 비교로 미룬다."""
    q = prev_item or {}
    s = q.get("sim")
    now = int(datetime.now(KST).timestamp())
    if (s and s.get("ok") is not None and q.get("status") == status and q.get("approved") == approved
            and now - s.get("at", 0) < SIM_TTL):
        return s
    if budget is not None:
        if budget["left"] < len(msgs):
            return s if s and s.get("ok") is not None else {"at": now, "ok": None, "wait": True,
                                                            "err": f"모의 실행 대기(한 번에 {SIM_BUDGET}건까지, 다음 비교에서)"}
        budget["left"] -= len(msgs)
    keys = {k for _, m in msgs for k in m["keys"]}
    try:
        picked = pick_payer([t.get("creator"), *payers], {"keys": keys}, fetch)
    except Exception:
        picked = (None, None)
    res = [(j, simulate(m, effects_of[j], (), rpc, picked=picked, alts=alts)) for j, m in msgs]
    if len(res) == 1 and res[0][0] is None:
        return res[0][1]
    bad = [(j, r) for j, r in res if r["ok"] is not True]
    post = {"checked": 0, "same": 0, "diff": []}
    for _, r in res:
        for k in ("checked", "same"):
            post[k] += (r.get("post") or {}).get(k, 0)
        post["diff"] += (r.get("post") or {}).get("diff", [])
    out = {"at": res[0][1]["at"] if res else int(datetime.now(KST).timestamp()), "batch": len(res),
           "ok": None if any(r["ok"] is None for _, r in bad) else not bad,
           "err": "; ".join(f"[{j}] {r['err']}" for j, r in bad) or None, "payer": res[0][1].get("payer") if res else None}
    if post["checked"]:
        out["post"] = post
    return out


def blockers(it):
    """상태가 바뀌어도 이대로는 실행되지 않는 이유: 무효 제안, Squads 실행 검사 거부(계정 순서는 build_dashboard 메모가 적는다).
    모의 실행 실패는 지금 체인 상태 기준이라 여기 넣지 않는다(등급을 낮추지 않음)."""
    out = []
    if it.get("stale"):
        if it.get("kind") == "config":
            out.append("뒤에 실행된 구성 변경으로 무효가 된 제안이라 실행할 수 없다")
        elif it.get("status") != "Approved":
            out.append("뒤에 실행된 구성 변경으로 무효가 된 제안이라 승인·거부할 수 없어 실행되지 않는다")
    return out + list(it.get("check") or [])


def invalidated_by(items, i):
    """구성 변경 제안 i가 실행되면 무효가 되어 막히는 같은 Squads의 다른 진행 중 제안 번호(구성 변경, 아직 승인 전인 금고·배치).
    이미 승인된 금고·배치는 무효가 돼도 실행할 수 있어 뺀다(Squads v4 vault_transaction_execute)."""
    it = items.get(str(i)) or {}
    acts = [a for ef in it.get("effects") or [] if ef["t"] == "squads" for a in ef["actions"]]
    if it.get("kind") != "config" or it.get("stale") or not any(a["op"] in INVALIDATING for a in acts):
        return []
    return sorted(int(j) for j, x in items.items() if str(j) != str(i) and x.get("status") in PENDING and not x.get("stale")
                  and (x.get("kind") == "config" or x.get("status") != "Approved"))


def exec_note(it, n_invalidated=0):
    """대시보드·사전 경보에 붙이는 실행 가능성 한 줄. 예: 「모의 실행(12-01 16:54) 실패: 명령 1번째 Custom 2006(ConstraintSeeds, 계정 peer)」."""
    if it.get("kind") == "config":
        c = it.get("check")
        txt = ("Squads 실행 검사: 구성을 몰라 못 함" if c is None else "Squads 실행 검사 통과" if not c else "Squads 실행 검사 거부")
        return txt + (f" · 실행되면 같은 Squads의 다른 진행 중 제안 {n_invalidated}건이 무효가 된다" if n_invalidated else "")
    s = it.get("sim")
    pre = ("무효 표시지만 무효가 되기 전에 승인 완료돼 실행할 수 있음 · "
           if it.get("stale") and it.get("status") == "Approved" and it.get("kind") in ("vault", "batch") else "")
    if not s:
        return pre.rstrip(" ·")
    when = datetime.fromtimestamp(s["at"], KST).strftime("%m-%d %H:%M")
    if s.get("wait"):
        return pre + "모의 실행 대기(다음 비교에서)"
    if s["ok"] is None:
        return pre + f"모의 실행 못 함({when}): {s.get('err')}"
    if not s["ok"]:
        return pre + f"모의 실행({when}) 실패: {s.get('err')} — 지금 체인 상태 기준"
    p = s.get("post")
    tail = ("" if not p else f", 실행 뒤 계정이 미리보기와 같음({p['same']}/{p['checked']})" if not p["diff"] else
            f", 미리보기와 다름: {'; '.join(p['diff'])}")
    return pre + f"모의 실행({when}) 성공{tail}"


def read_proposals(multisigs, ctx, prev=None, window=10):
    """multisigs: {멀티시그: {"tx_index": n, "stale": m}}. prev: 지난 결과(같은 모양).
    읽는 번호(2026-12-01 저녁 감사 뒤): 처음 보는 멀티시그와 아직 전체를 읽지 않은 멀티시그는 1번부터 마지막 번호까지 모두 읽는다
    (전에는 무효 번호 뒤 최근 window개만 읽어, 오래된 진행 중 제안과 무효지만 실행할 수 있는 승인 완료 금고·배치 거래를 놓쳤다).
    그다음부터는 진행 중이던 번호 + 지난번 뒤로 새로 생긴 번호. 저장은 진행 중(무효라 실행될 수 없는 것은 빼고 수만 "dead"에),
    최근 window개, 지난번에 있던 번호만 한다.
    돌려줌: {멀티시그: {"tx_index", "stale", "items": {번호: {...}}}}. RPC 오류는 예외로 올린다(그 주기는 상태를 갱신하지 않음).
    계정 하나를 해독하지 못하면 그 제안만 '해독 실패'(중간)로 남긴다."""
    prev = prev or {}
    want = {}
    # 전체를 처음 읽는 멀티시그가 있으면(감시 시작·범위 넓힘) 그 한 번은 모두 돌리고, 그 뒤로는 SIM_BUDGET씩 나눠 돌린다
    budget = {"left": SIM_BUDGET if all((prev.get(ms) or {}).get("full") for ms in multisigs) else 10 ** 6}
    for ms, m in multisigs.items():
        hi = m["tx_index"]
        if ms in prev and prev[ms].get("full"):
            p_items = prev[ms].get("items") or {}
            idxs = {int(i) for i, it in p_items.items() if it.get("status") in PENDING}
            idxs |= set(range(prev[ms].get("tx_index", hi) + 1, hi + 1))
        else:
            idxs = set(range(1, hi + 1))
        want[ms] = sorted(i for i in idxs if 1 <= i <= hi)
    addrs = {}
    for ms, idxs in want.items():
        for i in idxs:
            addrs[(ms, i, "p")] = proposal_pda(ms, i)
            addrs[(ms, i, "t")] = tx_pda(ms, i)
    accts = ra.get_accounts(list(addrs.values()), "base64") if addrs else {}
    raw = {k: (base64.b64decode(accts[a]["data"][0]) if accts.get(a) and accts[a]["owner"] == SQDS else None) for k, a in addrs.items()}
    txs, errs = {}, {}
    for k, v in raw.items():
        if k[2] == "t" and v:
            try:
                txs[k] = decode_transaction(v)
            except ValueError as ex:
                errs[k[:2]] = f"거래 해독 실패: {ex}"
    sub = {(ms, i, j): batch_tx_pda(ms, i, j) for (ms, i, _), tx in txs.items() if tx["kind"] == "batch"
           for j in range(1, min(tx["size"], 20) + 1)}
    sub_acc = ra.get_accounts(list(sub.values()), "base64") if sub else {}
    subs = {}
    for k, a in sub.items():
        if sub_acc.get(a):
            try:
                subs[k] = decode_transaction(base64.b64decode(sub_acc[a]["data"][0]))
            except ValueError as ex:
                errs[k[:2]] = f"배치 하위 거래 해독 실패: {ex}"
    luts = sorted({lk["key"] for t in list(txs.values()) + list(subs.values()) if "message" in t for lk in t["message"]["lookups"]})
    lut_acc = ra.get_accounts(luts, "base64") if luts else {}
    alts = {k: parse_alt(v) for k, v in lut_acc.items() if v and v["owner"] == ALT_PROGRAM}

    out = {}
    for ms, idxs in want.items():
        items = {}
        for i in idxs:
            p, t = raw.get((ms, i, "p")), txs.get((ms, i, "t"))
            if p is None and t is None and (ms, i) not in errs:
                continue  # 닫힌(정리된) 거래
            try:
                prop = decode_proposal(p) if p else None
                if prop and (prop["multisig"] != ms or prop["index"] != i):
                    raise ValueError("제안 계정의 멀티시그·번호가 주소와 다름")
                if t and t["kind"] in ("vault", "config", "batch") and (t["multisig"] != ms or t["index"] != i):
                    raise ValueError("거래 계정의 멀티시그·번호가 주소와 다름")
                if (ms, i) in errs:
                    raise ValueError(errs[(ms, i)])
                effs, msgs, effs_of = [], [], {}
                if t is None:
                    level, lines = "중간", ["거래 계정 없음(제안만 남음)"]
                elif t["kind"] == "batch":
                    level, lines = summarize(t, [], ctx)
                    for j in range(1, min(t["size"], 20) + 1):
                        sb = subs.get((ms, i, j))
                        if sb:
                            sk = resolve_keys(sb["message"], alts)
                            lv, ln = summarize(sb, sk, ctx)
                            lines += [f"[{j}] " + x for x in ln]
                            level = lv if SEV[lv] < SEV[level] else level
                            effs_of[j] = effects(sb, sk, ctx)
                            effs += effs_of[j]
                            msgs.append((j, sb["message"]))
                    lines = dedupe(lines)
                    mints = []
                else:
                    keys = resolve_keys(t["message"], alts) if "message" in t else []
                    level, lines = summarize(t, keys, ctx)
                    mints = touched_mints(t, keys, ctx)
                    effs = effects(t, keys, ctx)
                    if "message" in t:
                        msgs, effs_of = [(None, t["message"])], {None: effs}
                if t is None:
                    mints = []
                status = prop["status"] if prop else "제안 없음"
                approved = len(prop["approved"]) if prop else 0
                items[str(i)] = {"mints": mints, "status": status, "status_ts": prop["status_ts"] if prop else None,
                                 "approved": approved, "rejected": len(prop["rejected"]) if prop else 0,
                                 "kind": t["kind"] if t else None, "level": level, "lines": lines,
                                 "proposal": addrs[(ms, i, "p")], "effects": effs}
                if status in PENDING:
                    # 무효 제안(뒤에 구성 변경이 실행됨): 승인·거부가 안 되고, 구성 변경은 승인됐어도 실행이 안 된다
                    items[str(i)]["stale"] = i <= multisigs[ms]["stale"]
                    dead = items[str(i)]["stale"] and (t is None or t["kind"] == "config" or status != "Approved")
                    if dead:
                        pass  # 무효라 실행될 수 없다: 검사·모의 실행을 하지 않고 아래에서 뺀다
                    elif t and t["kind"] == "config":
                        acts = [a for ef in effs if ef["t"] == "squads" for a in ef["actions"]]
                        items[str(i)]["check"] = squads_check((ctx.get("squads_cfg") or {}).get(ms), acts)
                    elif SIMULATE and not msgs and t and t["kind"] in ("vault", "batch") and level in ("치명", "높음", "중간"):
                        items[str(i)]["sim"] = {"at": int(datetime.now(KST).timestamp()), "ok": None, "empty": True,
                                                "err": "읽은 하위 거래가 없어 돌릴 명령이 없음"}
                    elif SIMULATE and msgs and level in ("치명", "높음", "중간"):
                        prev_item = ((prev or {}).get(ms) or {}).get("items", {}).get(str(i))
                        cfg = (ctx.get("squads_cfg") or {}).get(ms) or {}
                        execs = [k for k, mk in cfg.get("members") or [] if mk & 4]  # 실행 권한 구성원(실제로 수수료를 내는 쪽)
                        items[str(i)]["sim"] = simulate_item(t, msgs, effs_of, prev_item, status, approved,
                                                             execs + list(ctx.get("sim_payers") or []), budget=budget, alts=alts)
            except ValueError as ex:
                items[str(i)] = {"status": "해독 실패", "status_ts": None, "approved": 0, "rejected": 0, "kind": None,
                                 "level": "중간", "lines": [str(ex)], "proposal": addrs[(ms, i, "p")]}
        hi, p = multisigs[ms]["tx_index"], prev.get(ms) or {}
        keep, dead = {}, (p.get("dead", 0) if p.get("full") else 0)
        for i, it in items.items():
            if it.get("status") in PENDING and it.get("stale") and (it.get("kind") in ("config", None) or it["status"] != "Approved"):
                dead += 1  # 무효라 승인·실행될 수 없는 제안: 다시 읽지 않는다
                continue
            if it.get("status") in PENDING or int(i) > hi - window or i in (p.get("items") or {}):
                keep[i] = it
        out[ms] = {"tx_index": hi, "stale": multisigs[ms]["stale"], "items": keep, "full": True, "dead": dead}
    return out


SQ_EXEC = {"VaultTransactionExecute", "ConfigTransactionExecute", "BatchExecuteTransaction"}
SQ_STEP = {"VaultTransactionCreate", "ConfigTransactionCreate", "BatchCreate", "ProposalCreate", "ProposalActivate", "ProposalApprove"}


def squads_ix_names(logs):
    """거래 로그에서 Squads 프로그램이 실행한 명령 이름만 순서대로 꺼낸다(Anchor는 'Program log: Instruction: <이름>'을 남긴다).
    프로그램 호출 깊이를 따라가 Squads가 맨 위일 때의 줄만 센다(안쪽에서 부른 토큰 프로그램 등의 줄은 뺀다)."""
    stack, names = [], []
    for ln in logs or []:
        parts = ln.split()
        if len(parts) >= 3 and parts[0] == "Program" and parts[2] == "invoke":
            stack.append(parts[1])
        elif len(parts) >= 3 and parts[0] == "Program" and parts[2] in ("success", "failed:") and stack and parts[1] == stack[-1]:
            stack.pop()
        elif ln.startswith("Program log: Instruction: ") and stack and stack[-1] == SQDS:
            names.append(ln.split("Instruction: ", 1)[1].strip())
    return names


def bundle_kind(names):
    """한 거래 안의 Squads 명령으로 '사전 경보가 가능했는지'를 가른다.
    'all': 만들기·승인과 실행이 한 거래(체인에 미리 남는 순간이 없음), 'approve': 마지막 승인과 실행이 한 거래, None: 실행 없음·따로."""
    ex = any(n in SQ_EXEC for n in names)
    if not ex:
        return None
    if any(n in ("VaultTransactionCreate", "VaultTransactionCreateFromBuffer", "ConfigTransactionCreate", "BatchCreate", "ProposalCreate") for n in names):
        return "all"
    if "ProposalApprove" in names:
        return "approve"
    return None


def multisig_indexes(raws):
    """멀티시그 계정 원본 → {"tx_index", "stale"} (Multisig 배치: create_key·config_authority 64바이트, threshold 2, time_lock 4 다음)."""
    o = 8 + 32 + 32 + 2 + 4
    return {ms: {"tx_index": int.from_bytes(b[o:o + 8], "little"), "stale": int.from_bytes(b[o + 8:o + 16], "little")}
            for ms, b in raws.items()}


def build_context(w=None):
    """감시 목록에서 해독에 쓸 이름표를 만든다. 프로그램 이름 뒤에 그 프로그램 주소를 권한으로 쓰는 토큰을 붙인다."""
    import monitor as mo
    w = w or mo.build_watchlist()
    pp = json.loads((DATA / "pda_programs.json").read_text(encoding="utf-8"))
    labels = json.loads((DATA / "program_labels.json").read_text(encoding="utf-8"))
    mints_json = [m for m in json.loads((DATA / "mints.json").read_text(encoding="utf-8")) if not m.get("error")]
    name = lambda p: (labels.get(p) or {}).get("name") or (pp["programs"].get(p) or {}).get("name") or f"{p[:4]}…{p[-4:]}"
    toks = {}
    for m in mints_json:
        for k, v in m.items():
            if (k in ("mintAuthority", "freezeAuthority") or (k.startswith("ext.") and "uthority" in k)) and isinstance(v, str):
                prog = (pp["pdas"].get(v) or {}).get("program")
                if prog:
                    toks.setdefault(prog, set()).add(m["symbol"])
    auth_programs = {p: f"프로그램 {name(p)}({'·'.join(sorted(t))})" for p, t in toks.items()}
    progs = {p: w["program_labels"].get(p, name(p)) for p in w["programs"]}
    oapps, lz_eids = {}, {}
    ps = DATA / "program_settings_20261130.json"
    if ps.exists():  # 감시하는 LayerZero OFT 설정 계정(= 엔드포인트에 등록된 OApp 주소)
        tg = json.loads(ps.read_text(encoding="utf-8"))["targets"]
        oapps = {a: "·".join(v["tokens"]) for a, v in tg.items() if v["kind"] in ("oft_store", "oft_config")}
    try:
        import read_program_settings as rps
        lz_eids = rps.chain_maps()[0]
    except Exception:
        pass
    return w, {"mints": {a: t["symbol"] for a, t in w["tokens"].items()}, "programs": progs,
               "programdata": {programdata_of(p): n for p, n in progs.items()}, "auth_programs": auth_programs,
               "oapps": oapps, "lz_eids": lz_eids}


def main():
    """메인넷 검증: 감시 중인 Squads 멀티시그의 최근 제안을 읽어 상태·내용을 세고 저장한다."""
    w, ctx = build_context()
    ms_list = w["squads_multisigs"]
    acc = ra.get_accounts(ms_list, "base64")
    unread = [m for m in ms_list if not acc.get(m)]
    if unread:
        sys.exit(f"멀티시그를 못 읽음 {len(unread)}개 → 멈춤")
    idx = multisig_indexes({m: base64.b64decode(acc[m]["data"][0]) for m in ms_list})
    res = read_proposals(idx, ctx, window=10)
    from collections import Counter
    st, kinds, lv = Counter(), Counter(), Counter()
    for ms, r in res.items():
        for i, it in r["items"].items():
            st[it["status"]] += 1
            kinds[it["kind"]] += 1
            lv[it["level"]] += 1
    out = {"checked_at": datetime.now(KST).isoformat(timespec="seconds"), "window": 10, "multisigs": len(ms_list),
           "tx_index": {m: idx[m] for m in ms_list}, "counts": {"상태": st, "종류": kinds, "등급": lv}, "result": res}
    (DATA / "proposals_scan_20261130.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=dict), encoding="utf-8")
    print(f"멀티시그 {len(ms_list)}개, 읽은 제안 {sum(len(r['items']) for r in res.values())}건")
    print("상태", dict(st)); print("종류", dict(kinds)); print("등급", dict(lv))
    for ms, r in res.items():
        for i, it in sorted(r["items"].items(), key=lambda x: -int(x[0]))[:3]:
            if it["level"] in ("치명", "높음") or it["status"] in PENDING:
                print(f"  {ms[:6]} #{i} {it['status']} 승인 {it['approved']} [{it['level']}] " + " / ".join(it["lines"])[:200])


if __name__ == "__main__":
    main()
