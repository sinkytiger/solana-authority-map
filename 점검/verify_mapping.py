"""민트 주소 매핑 검증: CoinGecko에서 받은 민트가 정말 그 종목인지 체인에 저장된 토큰 이름·심볼로 대조한다.

- SPL Token: Metaplex Token Metadata 계정(PDA: "metadata" + 프로그램 ID + 민트)의 name/symbol
- Token-2022: tokenMetadata 확장의 name/symbol (없으면 Metaplex로 다시 시도)
결과: data/mapping_check.csv, 심볼 불일치는 화면에 출력. 메타데이터를 못 읽은 건수도 센다(0건이 아니면 따로 확인).
"""
import base64
import csv
import hashlib
import json
import sys
from pathlib import Path

import read_authorities as ra

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
METAPLEX = "metaqbxxUerdq28cj1RbAWkYQm3ybzjb6a8bt518x1s"


def find_pda(seeds, program):
    pid = ra.b58decode(program)
    for bump in range(255, -1, -1):
        h = hashlib.sha256(b"".join(seeds) + bytes([bump]) + pid + b"ProgramDerivedAddress").digest()
        addr = ra.b58encode(h)
        if not ra.on_curve(addr):
            return addr
    raise RuntimeError("bump 없음")


def borsh_str(buf, o):
    n = int.from_bytes(buf[o:o + 4], "little")
    return buf[o + 4:o + 4 + n].decode("utf-8", "replace").rstrip("\x00").strip(), o + 4 + n


def parse_metaplex(raw):
    if raw[0] != 4:  # Key::MetadataV1
        raise ValueError(f"메타데이터 계정 종류가 아님: {raw[0]}")
    o = 1 + 32 + 32
    name, o = borsh_str(raw, o)
    symbol, o = borsh_str(raw, o)
    return name, symbol, ra.b58encode(raw[1:33])  # update authority


def main():
    mints = [m for m in json.loads((DATA / "mints.json").read_text(encoding="utf-8")) if not m.get("error")]
    md_addr = {m["mint"]: find_pda([b"metadata", ra.b58decode(METAPLEX), ra.b58decode(m["mint"])], METAPLEX)
               for m in mints}
    md = ra.get_accounts(list(md_addr.values()), "base64")
    t22 = ra.get_accounts([m["mint"] for m in mints if m["program"] == "Token-2022"], "jsonParsed")
    rows, unread = [], []
    for m in mints:
        name = symbol = upd = src = None
        if m["program"] == "Token-2022":
            for e in t22[m["mint"]]["data"]["parsed"]["info"].get("extensions") or []:
                if e["extension"] == "tokenMetadata":
                    st = e["state"]
                    name, symbol, upd, src = st.get("name"), st.get("symbol"), st.get("updateAuthority"), "token2022"
        acct = md[md_addr[m["mint"]]]
        if symbol is None and acct:
            name, symbol, upd = parse_metaplex(base64.b64decode(acct["data"][0]))
            src = "metaplex"
        if symbol is None:
            unread.append(m["symbol"])
        same = symbol is not None and symbol.strip().upper().lstrip("$") == m["symbol"].upper()
        rows.append({"exchange_symbol": m["symbol"], "coin_id": m["coin_id"], "native_solana": m["native_solana"],
                     "mint": m["mint"], "onchain_name": name, "onchain_symbol": symbol, "source": src,
                     "metadata_update_authority": upd, "symbol_match": same})
    with open(DATA / "mapping_check.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    mism = [r for r in rows if r["onchain_symbol"] is not None and not r["symbol_match"]]
    print(f"대상 {len(rows)}개: 체인 심볼 읽음 {len(rows) - len(unread)}, 일치 {sum(r['symbol_match'] for r in rows)}, "
          f"불일치 {len(mism)}, 못 읽음 {len(unread)} {unread}")
    for r in mism:
        print(f"  불일치: 거래소 {r['exchange_symbol']} / 체인 {r['onchain_symbol']!r} ({r['onchain_name']!r}) "
              f"{r['coin_id']} native={r['native_solana']}")


if __name__ == "__main__":
    sys.exit(main())
