"""권한을 쥔 브릿지 프로그램 안의 설정(관리자·상대 체인 주소·일시정지·승인 기준)을 읽는다(2026-11-30).

왜: 발행 권한이 브릿지 프로그램 주소이면, 실제로 '어느 메시지에 발행할지'는 프로그램 안 설정이 정한다.
    관리자가 상대 체인 주소(peer)를 바꾸면 발행 경로가 바뀐다. 관리자가 개인 키 하나면 Squads 제안 없이 바로 바뀌므로,
    사전 경보(read_proposals.py)로는 못 잡고 설정 자체를 비교해야 한다.

근거(공식 소스, 2026-11-30 확인):
  LayerZero OFT(devtools examples/oft-solana): OFTStore{oft_type u8, ld2sd_rate u64, token_mint, token_escrow, endpoint_program, bump,
      tvl_ld u64, admin, default_fee_bps u16, paused bool, pauser Option, unpauser Option}, PeerConfig{peer_address[32], enforced_options
      {send Vec<u8>, send_and_call Vec<u8>}, outbound_rate_limiter Option<RateLimiter>, inbound_rate_limiter Option<RateLimiter>, fee_bps Option<u16>,
      bump}, RateLimiter{capacity, tokens, refill_per_second, last_refill_time}(u64), peer 씨앗 ["Peer", oft_store, remote_eid(u32 BE)]
  LayerZero OFT(LayerZero-v2 oft): OftConfig{ld2sd_rate, token_mint, token_program, endpoint_program, bump, admin, ext: Native(Option<Pubkey>)|Adapter(Pubkey)},
      Peer{address[32], rate_limiter Option<RateLimiter>(보내기 한도), bump}
  Wormhole NTT: Config{bump, owner, pending_owner Option, mint, token_program, mode u8, chain_id u16, next_transceiver_id u8, threshold u8,
      enabled_transceivers u128, paused bool, custody}, NttManagerPeer{bump, address[32], token_decimals}, 씨앗 ["peer", chain_id(u16 BE)]
  Chainlink CCIP 풀: State{version u8, config: BaseConfig{token_program, mint, decimals u8, pool_signer, pool_token_account, owner, proposed_owner,
      rate_limit_admin, router_onramp_authority, router, rebalancer, can_accept_liquidity bool, list_enabled bool, allow_list Vec<Pubkey>, rmn_remote}},
      씨앗 ["ccip_tokenpool_config", mint] (BaseConfig: base-token-pool common.rs, State: burnmint-token-pool lib.rs). 상대 체인 설정(ChainConfig)은 읽지 않는다.
검증 경로(2026-11-30 추가, scan_verify·snapshot의 "verify"):
  LayerZero(LayerZero-v2 solana endpoint·uln 원문): 엔드포인트 OAppRegistry{delegate, bump} 씨앗 ["OApp", oapp](위임자는 검증 설정을 바꿀 수 있다),
      ReceiveLibraryConfig{message_lib, timeout Option<{message_lib, expiry}>, bump} 씨앗 ["ReceiveLibraryConfig", oapp, eid(u32 BE)]
      (기본값은 ["ReceiveLibraryConfig", eid]), ULN302(7a4Wjy…) ReceiveConfig{bump, UlnConfig{confirmations u64, required_dvn_count u8,
      optional_dvn_count u8, optional_dvn_threshold u8, required_dvns Vec<Pubkey>, optional_dvns Vec<Pubkey>}} 씨앗 ["ReceiveConfig", eid(BE), oapp]
      (기본값은 ["ReceiveConfig", eid]). 실제로 쓰이는 값은 uln.rs UlnConfig::get_config(기본, 개별)로 합친다(0은 기본값, 255·u64::MAX는 '없음').
      oapp 주소 = OFT 설정 계정(OFTStore·OftConfig). PEAQ의 Squads 제안(set_config oapp=Hd6dAx…)으로 확인.
  Wormhole NTT 중계기(native-token-transfers solana): 관리 프로그램의 RegisteredTransceiver{bump, id, transceiver_address}
      ["registered_transceiver", 중계기 프로그램], 중계기 프로그램의 TransceiverPeer{bump, address[32]} ["transceiver_peer", chain_id(u16 BE)].
      받을 때 VAA 보낸 주소가 이 상대 주소와 같아야 한다(receive_message.rs).
읽지 않는 것: CCIP 상대 체인 설정, Wormhole 토큰 브릿지 설정, LayerZero 보내기 쪽 설정(SendConfig·실행자). LayerZero-v2 OftConfig와 CCIP 풀에는 일시정지 칸이 없다.
상대 체인 주소 계정은 프로그램 소유 계정 중 식별자가 맞는 것을 모아(getProgramAccounts) 찾고, 알려진 체인 번호로 주소를 다시 계산해 체인을 붙인다.
"""
import base64
import hashlib
import json
from pathlib import Path

import read_authorities as ra
from verify_mapping import find_pda

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
disc = lambda n: hashlib.sha256(f"account:{n}".encode()).digest()[:8]
D = {"OFTStore": disc("OFTStore"), "OftConfig": disc("OftConfig"), "PeerConfig": disc("PeerConfig"), "Peer": disc("Peer"),
     "NttManagerPeer": disc("NttManagerPeer"), "Config": disc("Config"), "State": disc("State"),
     "OAppRegistry": disc("OAppRegistry"), "ReceiveConfig": disc("ReceiveConfig"), "ReceiveLibraryConfig": disc("ReceiveLibraryConfig"),
     "RegisteredTransceiver": disc("RegisteredTransceiver"), "TransceiverPeer": disc("TransceiverPeer")}
LZ_META = json.loads((DATA / "lz_solana_meta_20261130.json").read_text(encoding="utf-8"))
LZ_ENDPOINT, ULN302 = LZ_META["endpointV2"], LZ_META["uln302"]
DVN_NAME = LZ_META["dvns"]
NIL_DVN, NIL_CONF = 255, 2 ** 64 - 1
ZERO = ra.b58encode(bytes(32))
KO = {"ethereum": "이더리움", "bsc": "BNB 체인", "avalanche": "아발란체", "polygon": "폴리곤", "arbitrum": "아비트럼",
      "optimism": "옵티미즘", "base": "베이스", "solana": "솔라나", "Ethereum": "이더리움", "BSC": "BNB 체인", "Avalanche": "아발란체",
      "Polygon": "폴리곤", "Arbitrum": "아비트럼", "Optimism": "옵티미즘", "Base": "베이스", "Solana": "솔라나"}


def chain_maps():
    """LayerZero eid·Wormhole 체인 번호 → 이름(공식 자료에서 받아 둔 파일: data/lz_eids_20261130.json, data/wh_chains_20261130.json)."""
    lz = json.loads((DATA / "lz_eids_20261130.json").read_text(encoding="utf-8"))["eids"]
    wh = json.loads((DATA / "wh_chains_20261130.json").read_text(encoding="utf-8"))["chains"]
    return ({int(k): KO.get(v, v) for k, v in lz.items()}, {int(k): KO.get(v, v) for k, v in wh.items() if int(k) != 1})


KIND_KO = {"oft_store": "LayerZero OFT", "oft_config": "LayerZero OFT", "ntt_config": "Wormhole NTT", "ccip_state": "Chainlink CCIP 풀"}


class R:
    def __init__(self, b, o=8):
        self.b, self.o = b, o

    def take(self, n):
        if self.o + n > len(self.b):
            raise ValueError("계정 데이터가 짧음")
        v = self.b[self.o:self.o + n]
        self.o += n
        return v

    def u8(self): return self.take(1)[0]
    def u16(self): return int.from_bytes(self.take(2), "little")
    def u64(self): return int.from_bytes(self.take(8), "little")
    def u128(self): return int.from_bytes(self.take(16), "little")
    def key(self): return ra.b58encode(self.take(32))

    def opt(self, f):
        t = self.u8()
        if t not in (0, 1):
            raise ValueError(f"Option 태그 이상: {t}")
        return f() if t else None

    def vec_bytes(self):
        return self.take(int.from_bytes(self.take(4), "little"))


def rate(r):
    """RateLimiter → 바뀌면 의미 있는 값(capacity, refill_per_second)만."""
    cap, _tokens, refill, _last = r.u64(), r.u64(), r.u64(), r.u64()
    return [cap, refill]


# ---------------- 해독 ----------------
def decode_oft_store(raw):
    r = R(raw)
    oft_type, _rate, mint, _escrow, endpoint = r.u8(), r.u64(), r.key(), r.key(), r.key()
    r.u8(); r.u64()  # bump, tvl_ld
    admin, fee, paused = r.key(), r.u16(), bool(r.u8())
    return {"mint": mint, "admin": admin, "paused": paused, "pauser": r.opt(r.key), "unpauser": r.opt(r.key),
            "default_fee_bps": fee, "oft_type": oft_type}


def decode_oft_config(raw):
    r = R(raw)
    r.u64()
    mint, _tp, _ep = r.key(), r.key(), r.key()
    r.u8()
    admin = r.key()
    tag = r.u8()
    if tag == 0:
        ext = {"native_minter": r.opt(r.key)}
    elif tag == 1:
        ext = {"adapter_escrow": r.key()}
    else:
        raise ValueError(f"OftConfigExt 태그 이상: {tag}")
    return {"mint": mint, "admin": admin, **ext}


def decode_ntt_config(raw):
    r = R(raw)
    r.u8()
    owner, pending = r.key(), r.opt(r.key)
    mint, _tp, mode, chain_id = r.key(), r.key(), r.u8(), r.u16()
    r.u8()  # next_transceiver_id
    threshold, enabled, paused = r.u8(), r.u128(), bool(r.u8())
    return {"mint": mint, "owner": owner, "pending_owner": pending, "mode": mode, "threshold": threshold,
            "enabled_transceivers": enabled, "paused": paused}


def decode_ccip_state(raw):
    r = R(raw)
    r.u8()  # version
    _tp, mint, _dec, _signer, _ata = r.key(), r.key(), r.u8(), r.key(), r.key()
    owner, proposed, rl_admin, _onramp, router, rebalancer = r.key(), r.key(), r.key(), r.key(), r.key(), r.key()
    r.u8()
    list_enabled = bool(r.u8())
    n = int.from_bytes(r.take(4), "little")
    allow = sorted(ra.b58encode(r.take(32)) for _ in range(min(n, 256)))
    return {"mint": mint, "owner": owner, "proposed_owner": None if proposed == ZERO else proposed, "rate_limit_admin": rl_admin,
            "router": router, "rebalancer": rebalancer, "list_enabled": list_enabled, "allow_list": allow}


def decode_peer(kind, raw):
    """상대 체인 주소 계정 → {"address": hex, "inbound": [capacity, refill]|None}."""
    if kind == "oft_store":  # PeerConfig
        r = R(raw)
        addr = r.take(32).hex()
        r.vec_bytes(); r.vec_bytes()
        r.opt(lambda: rate(r))  # outbound
        return {"address": addr, "inbound": r.opt(lambda: rate(r))}
    if kind == "oft_config":  # Peer(LayerZero-v2): rate_limiter는 보낼 때 쓰는 한도(send.rs try_consume)
        r = R(raw)
        addr = r.take(32).hex()
        return {"address": addr, "inbound": None, "outbound": r.opt(lambda: rate(r))}
    if kind == "ntt_config":  # NttManagerPeer
        r = R(raw)
        r.u8()
        return {"address": r.take(32).hex(), "inbound": None}
    raise ValueError(kind)


DECODE = {"oft_store": decode_oft_store, "oft_config": decode_oft_config, "ntt_config": decode_ntt_config, "ccip_state": decode_ccip_state}
PEER_DISC = {"oft_store": D["PeerConfig"], "oft_config": D["Peer"], "ntt_config": D["NttManagerPeer"]}


# ---------------- 대상 찾기 ----------------
def targets():
    """감시할 설정 계정: 권한 PDA·멀티시그 서명자 PDA 가운데 OFTStore·OftConfig 계정, NTT·CCIP 브릿지 토큰의 Config·State 계정.
    돌려줌: {설정 계정: {"kind", "program", "tokens"}}. 계정을 읽어 식별자와 민트가 맞는 것만 넣는다(못 읽으면 예외)."""
    mints = [m for m in json.loads((DATA / "mints.json").read_text(encoding="utf-8")) if not m.get("error")]
    auth = json.loads((DATA / "authorities.json").read_text(encoding="utf-8"))
    bridge = json.loads((DATA / "bridge_mints.json").read_text(encoding="utf-8"))["mints"]
    use = {}  # 권한·서명자 PDA → 토큰
    for m in mints:
        for k, v in m.items():
            if (k in ("mintAuthority", "freezeAuthority") or (k.startswith("ext.") and "uthority" in k)) and isinstance(v, str) and v in auth:
                use.setdefault(v, set()).add(m["symbol"])
                if auth[v]["kind"] == "spl_multisig":
                    for s in auth[v]["multisig_signers"]:
                        if not s["on_curve"]:
                            use.setdefault(s["address"], set()).add(m["symbol"])
    cand = {a: {"tokens": t} for a, t in use.items() if not ra.on_curve(a)}
    for mint, b in bridge.items():
        if b["kind"] == "wormhole_ntt" and b.get("program"):
            cand.setdefault(find_pda([b"config"], b["program"]), {"tokens": set()})["tokens"].add(b["symbol"])
        if b["kind"] == "ccip" and b.get("program"):
            cand.setdefault(find_pda([b"ccip_tokenpool_config", ra.b58decode(mint)], b["program"]), {"tokens": set()})["tokens"].add(b["symbol"])
    accts = ra.get_accounts(sorted(cand), "base64")
    out = {}
    for a, c in cand.items():
        acct = accts.get(a)
        if not acct:
            continue
        raw = base64.b64decode(acct["data"][0])
        kind = {D["OFTStore"]: "oft_store", D["OftConfig"]: "oft_config", D["Config"]: "ntt_config", D["State"]: "ccip_state"}.get(raw[:8])
        if not kind:
            continue
        try:
            DECODE[kind](raw)
        except ValueError:
            continue
        out[a] = {"kind": kind, "program": acct["owner"], "tokens": sorted(c["tokens"])}
    return out


# ---------------- 읽기 ----------------
def scan_peers(tg):
    """프로그램마다 상대 체인 주소 계정을 모으고(getProgramAccounts, 식별자 거르기), 알려진 체인 번호로 주소를 다시 계산해
    어느 설정 계정의 어느 체인 것인지 정한다. 돌려줌: {상대 주소 계정: {"program", "kind", "owner"(설정 계정|None), "chain"(이름|None)}}.
    같은 프로그램에 감시하지 않는 다른 토큰의 설정이 있으면 그 상대 주소는 owner None으로 남는다."""
    lz, wh = chain_maps()
    out = {}
    for prog in sorted({v["program"] for v in tg.values() if v["kind"] in PEER_DISC}):
        owners = {a: t["kind"] for a, t in tg.items() if t["program"] == prog and t["kind"] in PEER_DISC}
        expect = {}
        for o, k in owners.items():
            if k in ("oft_store", "oft_config"):
                for eid, name in lz.items():
                    expect[find_pda([b"Peer", ra.b58decode(o), eid.to_bytes(4, "big")], prog)] = (o, name, eid)
            else:
                for cid, name in wh.items():
                    expect[find_pda([b"peer", cid.to_bytes(2, "big")], prog)] = (o, name, cid)
        for k in set(owners.values()):
            res = ra.rpc("getProgramAccounts", [prog, {"encoding": "base64", "dataSlice": {"offset": 0, "length": 0},
                                                       "filters": [{"memcmp": {"offset": 0, "bytes": ra.b58encode(PEER_DISC[k])}}]}])
            # 그 프로그램에 이 종류의 설정 계정이 하나뿐이고 그것이 감시 대상이면, 주소 규칙이 안 맞아도 그 설정의 상대 주소다
            # (2026-11-30 검토: CAKE OFT 프로그램은 OFTStore 1개·PeerConfig 10개인데 표준 씨앗과 맞지 않았다 → 체인은 미확인으로 둔다)
            store_disc = {"oft_store": D["OFTStore"], "oft_config": D["OftConfig"], "ntt_config": D["Config"]}[k]
            stores = ra.rpc("getProgramAccounts", [prog, {"encoding": "base64", "dataSlice": {"offset": 0, "length": 0},
                                                          "filters": [{"memcmp": {"offset": 0, "bytes": ra.b58encode(store_disc)}}]}])
            only = stores[0]["pubkey"] if len(stores) == 1 and stores[0]["pubkey"] in owners else None
            for x in res:
                o, name, num = expect.get(x["pubkey"], (only, None, None))
                out[x["pubkey"]] = {"program": prog, "kind": k, "owner": o, "chain": name, "num": num}
    return out


def scan_verify(tg, peer_meta):
    """검증 경로 계정 목록을 만든다(시작 때·한 시간마다). 돌려줌: {계정: {"kind", "owner"(설정 계정), "num"(eid·체인 번호), "chain", "program"}}.
    kind: oapp_registry · recv_config · recv_config_default · recv_lib · recv_lib_default(LayerZero), ntt_tpeer(NTT 중계기 상대 주소).
    LayerZero 경로는 체인이 확인된 상대 주소(peer)가 있는 eid만 만든다. NTT 중계기는 등록된 중계기 프로그램의 상대 주소 계정을 모두 모은다."""
    _, wh = chain_maps()
    out = {}
    for o, t in tg.items():
        if t["kind"] not in ("oft_store", "oft_config"):
            continue
        ob = ra.b58decode(o)
        out[find_pda([b"OApp", ob], LZ_ENDPOINT)] = {"kind": "oapp_registry", "owner": o, "num": None, "chain": None, "program": LZ_ENDPOINT}
        for m in peer_meta.values():
            if m["owner"] != o or not m.get("num"):
                continue
            e, be = m["num"], m["num"].to_bytes(4, "big")
            base = {"owner": o, "num": e, "chain": m["chain"]}
            out[find_pda([b"ReceiveConfig", be, ob], ULN302)] = {"kind": "recv_config", **base, "program": ULN302}
            out[find_pda([b"ReceiveConfig", be], ULN302)] = {"kind": "recv_config_default", **base, "owner": None, "program": ULN302}
            out[find_pda([b"ReceiveLibraryConfig", ob, be], LZ_ENDPOINT)] = {"kind": "recv_lib", **base, "program": LZ_ENDPOINT}
            out[find_pda([b"ReceiveLibraryConfig", be], LZ_ENDPOINT)] = {"kind": "recv_lib_default", **base, "owner": None, "program": LZ_ENDPOINT}
    for o, t in tg.items():
        if t["kind"] != "ntt_config":
            continue
        regs = ra.rpc("getProgramAccounts", [t["program"], {"encoding": "base64", "filters": [
            {"memcmp": {"offset": 0, "bytes": ra.b58encode(D["RegisteredTransceiver"])}}]}])
        for x in regs:
            raw = base64.b64decode(x["account"]["data"][0])
            tp = ra.b58encode(raw[10:42])  # 구분자 8, bump 1, id 1, transceiver_address 32
            expect = {find_pda([b"transceiver_peer", cid.to_bytes(2, "big")], tp): (cid, name) for cid, name in wh.items()}
            peers = ra.rpc("getProgramAccounts", [tp, {"encoding": "base64", "dataSlice": {"offset": 0, "length": 0}, "filters": [
                {"memcmp": {"offset": 0, "bytes": ra.b58encode(D["TransceiverPeer"])}}]}])
            for y in peers:
                cid, name = expect.get(y["pubkey"], (None, None))
                if len(regs) > 1 or tp == t["program"] or cid is not None:
                    out[y["pubkey"]] = {"kind": "ntt_tpeer", "owner": o, "num": cid, "chain": name, "program": tp}
    return out


def decode_uln(raw):
    r = R(raw)
    r.u8()  # bump
    conf, req_n, opt_n, opt_th = r.u64(), r.u8(), r.u8(), r.u8()
    req = [r.key() for _ in range(min(int.from_bytes(r.take(4), "little"), 64))]
    opt = [r.key() for _ in range(min(int.from_bytes(r.take(4), "little"), 64))]
    return {"confirmations": conf, "required_dvn_count": req_n, "optional_dvn_count": opt_n, "optional_dvn_threshold": opt_th,
            "required_dvns": req, "optional_dvns": opt}


def decode_verify(kind, raw):
    if kind == "oapp_registry":
        return {"delegate": R(raw).key()}
    if kind in ("recv_config", "recv_config_default"):
        return decode_uln(raw)
    if kind in ("recv_lib", "recv_lib_default"):
        r = R(raw)
        lib = r.key()
        return {"lib": lib, "timeout": r.opt(lambda: [r.key(), r.u64()])}
    if kind == "ntt_tpeer":
        r = R(raw)
        r.u8()
        return {"address": r.take(32).hex()}
    raise ValueError(kind)


def effective_uln(custom, default):
    """uln.rs UlnConfig::get_config를 그대로 옮김. custom이 None(계정 없음)이면 기본값을 그대로 쓴다. 검증자가 하나도 없으면 None."""
    c = custom or {"confirmations": 0, "required_dvn_count": 0, "optional_dvn_count": 0, "optional_dvn_threshold": 0,
                   "required_dvns": [], "optional_dvns": []}
    d = default or {}
    out = {"confirmations": 0, "required_dvns": [], "optional_dvns": [], "optional_dvn_threshold": 0}
    if c["confirmations"] == 0:
        out["confirmations"] = d.get("confirmations", 0)
    elif c["confirmations"] != NIL_CONF:
        out["confirmations"] = c["confirmations"]
    if c["required_dvn_count"] == 0:
        if d.get("required_dvn_count", 0) > 0:
            out["required_dvns"] = list(d["required_dvns"])
    elif c["required_dvn_count"] != NIL_DVN:
        out["required_dvns"] = list(c["required_dvns"])
    if c["optional_dvn_count"] == 0:
        if d.get("optional_dvn_count", 0) > 0:
            out["optional_dvns"], out["optional_dvn_threshold"] = list(d["optional_dvns"]), d["optional_dvn_threshold"]
    elif c["optional_dvn_count"] != NIL_DVN:
        out["optional_dvns"], out["optional_dvn_threshold"] = list(c["optional_dvns"]), c["optional_dvn_threshold"]
    out["source"] = "기본" if custom is None or (c["required_dvn_count"] == 0 and c["optional_dvn_count"] == 0) else "개별"
    if not out["required_dvns"] and out["optional_dvn_threshold"] == 0:
        return None
    return out


def lib_ok():
    """받기 라이브러리 이름표: ULN302의 MessageLib 주소, 막기 라이브러리 주소."""
    return {find_pda([b"MessageLib"], ULN302): "ULN302(기본 검증)", find_pda([b"MessageLib"], LZ_META["blocked_messagelib"]): "막기(받기 차단)"}


def verify_paths(tg, vmeta, vsnap):
    """(설정 계정, eid)별로 실제로 쓰이는 받기 라이브러리·검증자와 위임자를 합친다(대시보드·비교용, 순수 함수)."""
    by = {}
    for a, m in vmeta.items():
        by.setdefault((m["kind"], m.get("owner"), m.get("num")), a)
    libs = lib_ok()
    out = {}
    for a, m in vmeta.items():
        if m["kind"] != "recv_config":
            continue
        o, e = m["owner"], m["num"]
        cust = vsnap.get(a)
        dflt = vsnap.get(by.get(("recv_config_default", None, e)))
        lib_c = vsnap.get(by.get(("recv_lib", o, e)))
        lib_d = vsnap.get(by.get(("recv_lib_default", None, e)))
        lib = lib_c["lib"] if lib_c and lib_c["lib"] != ZERO else (lib_d or {}).get("lib")
        eff = effective_uln(cust, dflt)
        out[f"{o}|{e}"] = {"owner": o, "eid": e, "chain": m["chain"], "tokens": tg.get(o, {}).get("tokens", []),
                           "lib": lib, "lib_name": libs.get(lib, "다른 라이브러리") if lib else None,
                           "lib_custom": bool(lib_c and lib_c["lib"] != ZERO), "uln": eff,
                           "dvn_need": (len(eff["required_dvns"]) + eff["optional_dvn_threshold"]) if eff else 0}
    for a, m in vmeta.items():
        if m["kind"] == "oapp_registry":
            out[f"{m['owner']}|delegate"] = {"owner": m["owner"], "delegate": (vsnap.get(a) or {}).get("delegate")}
    return out


def snapshot(tg, peer_meta, vmeta=None):
    """설정 계정과 상대 주소 계정(+ 검증 경로 계정)을 읽는다(getMultipleAccounts). 못 읽은 계정은 None. RPC 오류는 예외로 올린다.
    검증 경로의 개별 설정 계정은 없는 것이 정상일 수 있다(없으면 기본값을 쓴다)."""
    vmeta = vmeta or {}
    accts = ra.get_accounts(sorted(tg) + sorted(peer_meta) + sorted(vmeta), "base64")
    settings, peers = {}, {}
    for a, t in tg.items():
        acct = accts.get(a)
        try:
            settings[a] = None if not acct else DECODE[t["kind"]](base64.b64decode(acct["data"][0]))
        except ValueError as ex:
            settings[a] = {"error": str(ex)}
    for pa, m in peer_meta.items():
        acct = accts.get(pa)
        if not acct or acct["owner"] != m["program"]:
            peers[pa] = None
            continue
        try:
            peers[pa] = decode_peer(m["kind"], base64.b64decode(acct["data"][0]))
        except ValueError as ex:
            peers[pa] = {"address": None, "inbound": None, "error": str(ex)}
    verify = {}
    for va, m in vmeta.items():
        acct = accts.get(va)
        if not acct or acct["owner"] != m["program"]:
            verify[va] = None
            continue
        try:
            verify[va] = decode_verify(m["kind"], base64.b64decode(acct["data"][0]))
        except ValueError as ex:
            verify[va] = {"error": str(ex)}
    return {"settings": settings, "peers": peers, "verify": verify}


def main():
    """메인넷 검증: 대상과 설정을 읽어 요약하고 저장한다."""
    from collections import Counter
    tg = targets()
    meta = scan_peers(tg)
    vmeta = scan_verify(tg, meta)
    snap = snapshot(tg, meta, vmeta)
    print("설정 계정", len(tg), dict(Counter(v["kind"] for v in tg.values())))
    print("상대 주소 계정", len(meta), "소속 확인", sum(1 for m in meta.values() if m["owner"]), "체인 확인", sum(1 for m in meta.values() if m["chain"]))
    bad = [a for a, x in snap["settings"].items() if x is None or "error" in x]
    print("설정 못 읽음·해독 실패", len(bad), bad[:3])
    mism = [a for a, x in snap["settings"].items() if x and x.get("mint") and tg[a]["tokens"] and not mint_ok(a, x["mint"], tg)]
    print("민트 불일치", len(mism), mism[:3])
    for a, t in sorted(tg.items(), key=lambda x: x[1]["tokens"]):
        x = snap["settings"][a] or {}
        who = x.get("admin") or x.get("owner")
        ps = [m for m in meta.values() if m["owner"] == a]
        print(f"  {'·'.join(t['tokens'])[:22]:22} {KIND_KO[t['kind']]:16} 관리자 {'키 하나' if who and ra.on_curve(who) else '프로그램 주소/멀티시그'} {who[:6] if who else '-'}"
              f" 일시정지 {x.get('paused')} 상대 {len(ps)}개({', '.join(sorted({m['chain'] or '체인 미확인' for m in ps}))[:80]})")
    paths = verify_paths(tg, vmeta, snap["verify"])
    lz = [v for k, v in paths.items() if not k.endswith("|delegate")]
    print("검증 경로 계정", len(vmeta), dict(Counter(m["kind"] for m in vmeta.values())),
          "있음", sum(1 for x in snap["verify"].values() if x), "해독 실패", sum(1 for x in snap["verify"].values() if x and "error" in x))
    print("LayerZero 받기 경로", len(lz), "검증자 수(필수+선택 기준)", dict(Counter(v["dvn_need"] for v in lz)),
          "라이브러리", dict(Counter(v["lib_name"] for v in lz)), "개별 설정", sum(1 for v in lz if v["uln"] and v["uln"]["source"] == "개별"))
    for v in sorted(lz, key=lambda v: (v["dvn_need"], v["tokens"])):
        if v["dvn_need"] <= 1 or v["lib_name"] != "ULN302(기본 검증)":
            u = v["uln"] or {}
            print(f"  {'·'.join(v['tokens'])[:16]:16} {v['chain'] or v['eid']}: 검증자 {v['dvn_need']}곳 "
                  f"({', '.join(DVN_NAME.get(d, d[:6]) for d in u.get('required_dvns', []))}) 라이브러리 {v['lib_name']}")
    (DATA / "program_settings_20261130.json").write_text(json.dumps({"targets": tg, "peer_meta": meta, "verify_meta": vmeta, **snap},
                                                                    ensure_ascii=False, indent=1), encoding="utf-8")


def mint_ok(addr, mint, tg):
    """설정 계정 속 민트가 그 설정을 쓰는 토큰 가운데 하나의 민트인지(해독 확인용)."""
    syms = {m["symbol"]: m["mint"] for m in json.loads((DATA / "mints.json").read_text(encoding="utf-8")) if not m.get("error")}
    return mint in {syms.get(t) for t in tg[addr]["tokens"]}


if __name__ == "__main__":
    main()
