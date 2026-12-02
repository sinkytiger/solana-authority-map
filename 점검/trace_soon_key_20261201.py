"""읽기 전용(2026-12-01): SOON OFT 관리자·위임자가 키 하나(Ae8HGs…)였던 기간을 체인 이력으로 추적한다.
- H3vv Squads #9 거래 계정의 서명 이력 → 실행 시각(관리자·위임자를 키로 넘김)
- 키 Ae8HGs의 서명 이력 전부 → 명령 이름(OFT·엔드포인트 sighash), 되돌린 set_oft_config의 새 값
- 지금 OFTStore 관리자
못 읽은 거래가 있으면 멈춘다. 결과: data/soon_key_20261201.json"""
import base64, hashlib, json, sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
import read_authorities as ra
import read_proposals as rp

KST = timezone(timedelta(hours=9))
MS = "H3vvWhKW6xPn9JVg8HMGPduSwciWRRadFTFjkUFAibud"
OFTPROG = "Ec7reZd3UgZEzng2CCCs46EQK5XZWTQmd9dF2K25TYpV"
STORE = "HizhG4ReokRRjtGe16yD5J5nVbZiZ3BZG5X3HnVxCdXN"
KEY = "Ae8HGsK2dNatqU3DhESa9FYVx2qjfJnTK9oDGgJ5BYLn"
VAULT = "Au79Zagcxq7gvZVZYLwiqf5EEj5fd99W4pNYkgfejqLP"
NAMES = ["set_oft_config", "set_peer_config", "set_pause", "init_config", "init_send_library", "init_receive_library",
         "init_nonce", "set_send_library", "set_receive_library", "set_config", "vault_transaction_execute",
         "proposal_create", "proposal_approve", "vault_transaction_create"]
SIGH = {hashlib.sha256(f"global:{n}".encode()).digest()[:8]: n for n in NAMES}


def ts(t):
    return datetime.fromtimestamp(t, KST).strftime("%Y-%m-%d %H:%M:%S")


def read_tx(sig):
    tx = ra.rpc("getTransaction", [sig, {"encoding": "json", "maxSupportedTransactionVersion": 1, "commitment": "confirmed"}])
    if not tx:
        sys.exit(f"거래를 못 읽음: {sig} — 멈춤")
    msg = tx["transaction"]["message"]
    la = tx["meta"].get("loadedAddresses") or {}
    keys = msg["accountKeys"] + la.get("writable", []) + la.get("readonly", [])
    ixs = []
    for ix in msg["instructions"]:
        d = ra.b58decode(ix["data"])
        name = SIGH.get(d[:8], d[:8].hex())
        row = {"program": keys[ix["programIdIndex"]], "name": name}
        if name == "set_peer_config":
            row["eid"] = int.from_bytes(d[8:12], "little"); row["kind"] = d[12]
        if name == "set_oft_config":
            row["variant"] = {0: "Admin", 1: "Delegate"}.get(d[8], d[8])
            if d[8] in (0, 1):
                row["new"] = ra.b58encode(d[9:41])
        ixs.append(row)
    return {"sig": sig, "slot": tx["slot"], "time": ts(tx["blockTime"]), "ok": tx["meta"]["err"] is None,
            "signers": keys[:msg["header"]["numRequiredSignatures"]], "instructions": ixs}


def history(addr):
    sigs = ra.rpc("getSignaturesForAddress", [addr, {"limit": 1000}])
    if len(sigs) >= 1000:
        sys.exit(f"{addr} 서명이 1000건 이상 — 이 스크립트 범위 밖, 멈춤")
    return [read_tx(s["signature"]) for s in reversed(sigs)]


def main():
    tx9 = rp.tx_pda(MS, 9)
    h9 = history(tx9)
    key = history(KEY)
    store = ra.rpc("getMultipleAccounts", [[STORE], {"encoding": "base64"}])["value"][0]
    admin_now = ra.b58encode(base64.b64decode(store["data"][0])[122:154])
    execs = [t for t in h9 if t["ok"] and any(i["program"] == rp.SQDS and i["name"] == "vault_transaction_execute" for i in t["instructions"])]
    back = [t for t in key if t["ok"] and sum(1 for i in t["instructions"] if i["name"] == "set_oft_config" and i.get("new") == VAULT) == 2]
    out = {"read_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M"), "squads": MS, "tx9_account": tx9, "tx9_history": h9,
           "key": KEY, "key_history": key, "store": STORE, "admin_now": admin_now,
           "handed_to_key": execs[0]["time"] if len(execs) == 1 else None,
           "returned_to_vault": back[0]["time"] if len(back) == 1 else None}
    if out["handed_to_key"] and out["returned_to_vault"]:
        a = datetime.strptime(out["handed_to_key"], "%Y-%m-%d %H:%M:%S")
        b = datetime.strptime(out["returned_to_vault"], "%Y-%m-%d %H:%M:%S")
        out["single_key_seconds"] = int((b - a).total_seconds())
    p = Path(__file__).parent / "data" / "soon_key_20261201.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("키로 넘김", out["handed_to_key"], "/ 금고로 되돌림", out["returned_to_vault"], "/ 초", out.get("single_key_seconds"),
          "/ 키 거래", len(key), "/ 지금 관리자", admin_now)
    for t in key:
        print(" ", t["time"], "성공" if t["ok"] else "실패", [s[:6] for s in t["signers"]],
              [i["name"] + (f"(eid {i['eid']} 종류 {i['kind']})" if "eid" in i else "") + (f"({i['variant']}→{i['new'][:6]})" if "new" in i else "") for i in t["instructions"]])


if __name__ == "__main__":
    main()
