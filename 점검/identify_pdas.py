"""권한을 쥔 프로그램 주소(PDA)가 어떤 프로그램 것인지 찾고 이름과 업그레이드 권한을 읽는다.

1) 데이터가 있는 PDA: 계정 주인(owner) 프로그램이 곧 그 프로그램이다.
2) 데이터가 없는 PDA: 그 PDA가 권한자로 들어간 토큰·시스템 명령(안쪽 호출)을 최근 거래에서 찾고,
   호출 깊이(stackHeight)를 거슬러 바로 위에서 부른 프로그램을 '서명한 프로그램'으로 본다.
   (PDA 서명은 그 PDA를 만든 프로그램만 만들 수 있다. 서명 권한이 다시 아래로 넘어갈 수는 있어 조상 목록도 남긴다.)
3) 프로그램 이름: 체인에 올라간 Anchor IDL(이름) → 프로그램 바이너리 속 security.txt(name) 순서로 읽는다. 둘 다 없으면 '이름 없음'.
4) 업그레이드 권한: 업그레이드 가능 로더의 programdata 머리에서 읽어 키/멀티시그/PDA/없음(불변)으로 가른다.
원칙: 추측으로 이름을 붙이지 않는다. 근거(거래 서명, 읽은 방법)를 같이 저장한다.
"""
import base64
import hashlib
import json
import sys
import zlib
from collections import Counter
from pathlib import Path

import read_authorities as ra
import read_squads as rs
from verify_mapping import find_pda

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
LOADER_UP = "BPFLoaderUpgradeab1e11111111111111111111111"
TOKEN_PROGS = {ra.TOKEN, ra.TOKEN22, ra.SYSTEM}
# 서명해야 하는 자리만 센다(받는 계정·민트 같은 자리는 서명과 무관). 토큰: 발행·동결 권한자, 소유자 / 시스템: 보내는 쪽
# 명령 종류별로 실제로 서명하는 자리만 센다(검토 지적 A2: initializeAccount3의 owner는 서명 자리가 아님)
SIGNER_BY_TYPE = {
    "mintTo": ("mintAuthority", "multisigMintAuthority"), "mintToChecked": ("mintAuthority", "multisigMintAuthority"),
    "burn": ("authority", "multisigAuthority"), "burnChecked": ("authority", "multisigAuthority"),
    "transfer": ("authority", "multisigAuthority", "source"), "transferChecked": ("authority", "multisigAuthority"),
    "approve": ("owner", "multisigOwner"), "approveChecked": ("owner", "multisigOwner"),
    "revoke": ("owner", "multisigOwner"), "closeAccount": ("owner", "multisigOwner"),
    "setAuthority": ("authority", "multisigAuthority"),
    "freezeAccount": ("freezeAuthority", "multisigFreezeAuthority"),
    "thawAccount": ("freezeAuthority", "multisigFreezeAuthority"),
    "createAccount": ("source",), "createAccountWithSeed": ("source",), "assign": ("account",),
}
SEC_BEGIN, SEC_END = b"=======BEGIN SECURITY.TXT V1=======\x00", b"=======END SECURITY.TXT V1======="


def signing_programs(x, limit=15):
    """x가 권한자로 쓰인 안쪽 명령의 바로 위 호출 프로그램들."""
    sigs = ra.rpc("getSignaturesForAddress", [x, {"limit": limit}])
    found = Counter()
    evidence = {}
    for s in sigs:
        tx = ra.rpc("getTransaction", [s["signature"], {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 1}])
        if not tx or not tx.get("meta"):
            continue
        outer = tx["transaction"]["message"]["instructions"]
        for g in tx["meta"].get("innerInstructions") or []:
            chain = {1: outer[g["index"]].get("programId")}
            for ins in g["instructions"]:
                h = ins.get("stackHeight") or 2
                for k in [k for k in chain if k >= h]:
                    del chain[k]
                chain[h] = ins.get("programId")
                p = ins.get("parsed")
                info = p.get("info", {}) if isinstance(p, dict) else {}
                keys = SIGNER_BY_TYPE.get(p.get("type")) if isinstance(p, dict) else None
                if ins.get("programId") in TOKEN_PROGS and keys and any(info.get(k) == x for k in keys):
                    parent = chain.get(h - 1)
                    if parent and parent not in TOKEN_PROGS:
                        found[parent] += 1
                        evidence.setdefault(parent, {"signature": s["signature"], "instruction": p.get("type"),
                                                     "ancestors": [chain[k] for k in sorted(chain) if k < h]})
    return len(sigs), found, evidence


def anchor_idl_name(pid):
    base = find_pda([], pid)
    idl_addr = ra.b58encode(hashlib.sha256(ra.b58decode(base) + b"anchor:idl" + ra.b58decode(pid)).digest())
    acct = ra.get_accounts([idl_addr], "base64")[idl_addr]
    if not acct or acct["owner"] != pid:
        return None
    raw = base64.b64decode(acct["data"][0])
    n = int.from_bytes(raw[40:44], "little")
    try:
        j = json.loads(zlib.decompress(raw[44:44 + n]))
    except Exception:
        return None
    return (j.get("metadata") or {}).get("name") or j.get("name")


def program_meta(pid):
    """(이름, 이름 출처, 업그레이드 권한 주소 또는 None, 불변 여부)"""
    acct = ra.get_accounts([pid], "base64")[pid]
    if not acct or not acct.get("executable"):
        return {"exists": bool(acct), "executable": False}
    out = {"exists": True, "executable": True, "loader": acct["owner"]}
    name = anchor_idl_name(pid)
    if name:
        out.update(name=name, name_source="Anchor IDL(체인)")
    if acct["owner"] == LOADER_UP:
        raw = base64.b64decode(acct["data"][0])
        pdata = ra.b58encode(raw[4:36])
        pd = ra.rpc("getAccountInfo", [pdata, {"encoding": "base64"}])["value"]
        body = base64.b64decode(pd["data"][0])
        out["upgrade_authority"] = ra.b58encode(body[13:45]) if body[12] == 1 else None
        i = body.find(SEC_BEGIN)
        if i >= 0:
            j = body.find(SEC_END, i)
            parts = body[i + len(SEC_BEGIN):j].split(b"\x00")
            sec = {parts[k].decode("utf-8", "replace"): parts[k + 1].decode("utf-8", "replace")
                   for k in range(0, len(parts) - 1, 2) if parts[k]}
            out["security_txt"] = {k: sec[k] for k in ("name", "project_url", "source_code", "contacts") if k in sec}
            if not out.get("name") and sec.get("name"):
                out.update(name=sec["name"], name_source="security.txt(체인)")
    else:
        out["upgrade_authority"] = None  # 고전 로더: 업그레이드 불가
    return out


def authority_shape(addr):
    if not addr:
        return {"kind": "none", "label": "없음(불변 프로그램)"}
    acct = ra.get_accounts([addr], "base64")[addr]
    c = ra.classify(addr, acct)
    if c["kind"] == "pda":
        r = rs.resolve(addr)
        if r.get("status") == "squads_확인":
            return {"kind": "squads", "label": f"Squads {r['threshold']}/{r['voters']}" + (f", 타임락 {r['time_lock_sec'] // 3600}시간" if r["time_lock_sec"] else ""),
                    "multisig": r["multisig"], "address": addr}
    lab = {"key": "키 하나", "spl_multisig": f"내장 멀티시그 {c.get('multisig_m_of_n')}", "pda": "프로그램 주소"}.get(c["kind"], c["kind"])
    return {"kind": c["kind"], "label": lab, "address": addr}


def mark_unstable(res, prev_path):
    """직전 판정과 이번 판정이 둘 다 '서명 거래 추적'인데 프로그램이 다르면 단정하지 않는다.
    한 PDA를 만든 프로그램은 하나뿐이므로, 다르게 나왔다면 서명 권한이 호출을 따라 넘어간 경우다(11/20 FLUID·LINK 동결 권한).
    최근 거래 몇 건만 보는 추적의 한계를 두 번의 관측으로 보완한다."""
    if not Path(prev_path).exists():
        return 0
    prev = json.loads(Path(prev_path).read_text(encoding="utf-8")).get("pdas", {})
    n = 0
    for t, r in res.items():
        o = prev.get(t) or {}
        if (r.get("method") == o.get("method") == "서명 거래 추적" and o.get("program") and r.get("program")
                and o["program"] != r["program"]):
            r["unstable"] = {"previous_program": o["program"], "previous_hits": o.get("hits"),
                             "previous_evidence": o.get("evidence")}
            n += 1
    return n


def main():
    auth = json.loads((DATA / "authorities.json").read_text(encoding="utf-8"))
    sq = json.loads((DATA / "squads.json").read_text(encoding="utf-8"))
    mints = json.loads((DATA / "mints.json").read_text(encoding="utf-8"))
    native = {m[k] for m in mints if m.get("native_solana") == "True" for k in m
              if (k in ("mintAuthority", "freezeAuthority") or k.startswith("ext.")) and isinstance(m[k], str) and m[k] in auth}
    targets = set()
    for a, v in auth.items():
        if v["kind"] == "pda":
            targets.add(a)
        if v["kind"] == "spl_multisig":  # 검토 지적: 브릿지판 멀티시그 서명자도 포함
            targets |= {s["address"] for s in v["multisig_signers"] if not s["on_curve"]}
    targets = sorted(t for t in targets if sq.get(t, {}).get("status") != "squads_확인")  # Squads 금고는 read_squads.py가 맡음
    print(f"대상 PDA {len(targets)}개 (본래 솔라나 토큰 관련 {sum(1 for t in targets if t in native)}개)")
    accts = ra.get_accounts(targets, "base64")
    res, progs = {}, set()
    for t in targets:
        acct = accts[t]
        if acct and acct["owner"] in (ra.TOKEN, ra.TOKEN22):
            # 검토 지적 A1: 민트·토큰 계정 자신이 권한인 경우. 계정 주인(토큰 프로그램)은 서명자가 아니다.
            n, found, ev = signing_programs(t)
            top = found.most_common(1)[0][0] if found else None
            res[t] = {"method": "민트 주소 자신이 권한", "program": top, "n_sigs": n, "hits": dict(found),
                      "evidence": ev.get(top) if top else None}
        elif acct and acct["owner"] not in (ra.SYSTEM,) and base64.b64decode(acct["data"][0]):
            res[t] = {"method": "계정 주인", "program": acct["owner"]}
        else:
            n, found, ev = signing_programs(t)
            if found:
                top = found.most_common(1)[0][0]
                res[t] = {"method": "서명 거래 추적", "program": top, "n_sigs": n, "hits": dict(found), "evidence": ev[top]}
            else:
                res[t] = {"method": "찾지 못함", "program": None, "n_sigs": n}
        if res[t]["program"]:
            progs.add(res[t]["program"])
        print(f"  {t[:8]}… {res[t]['method']} → {res[t]['program']}", flush=True)
    meta = {}
    for p in sorted(progs):
        meta[p] = program_meta(p)
        m = meta[p]
        m["upgrade"] = authority_shape(m.get("upgrade_authority")) if m.get("executable") else None
        print(f"  프로그램 {p[:8]}… 이름 {m.get('name') or '이름 없음'} ({m.get('name_source', '-')}) "
              f"업그레이드 권한 {m['upgrade']['label'] if m.get('upgrade') else '-'}", flush=True)
    mark_unstable(res, DATA / "pda_programs.json")
    (DATA / "pda_programs.json").write_text(json.dumps({"pdas": res, "programs": meta}, ensure_ascii=False, indent=1),
                                            encoding="utf-8")
    print("판정:", dict(Counter(v["method"] for v in res.values())), "| RPC:", dict(ra._calls))


if __name__ == "__main__":
    sys.exit(main())
