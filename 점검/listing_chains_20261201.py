"""업비트·빗썸 상장 종목을 체인별로 센다(사업 확장 크기, 2026-12-01). 결과: data/listing_chains_20261201.json

collect_list.py와 같은 방법·같은 자료(2026-11-19에 받은 업비트·빗썸 마켓 목록, CoinGecko 거래소 시세의 coin_id, CoinGecko 코인 목록의 platforms)로 센다.
- 상장 종목: 두 거래소의 모든 마켓(KRW·BTC·USDT)의 기초 심볼. CoinGecko 시세로 coin_id를 찾은 것만 센다.
- 체인: CoinGecko platforms에 주소가 있는 체인. 한 종목이 여러 체인에 있으면 각 체인에 센다.
- EVM 계열은 아래 EVM 목록에 있는 체인 키 가운데 하나라도 있으면 센다(목록은 이 파일에 적은 것뿐이다).
못 읽으면 멈춤: 자료 파일이 없거나 매칭된 종목이 0개면 멈춘다.
"""
import json
import sys
from collections import Counter
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
EVM = {"ethereum", "binance-smart-chain", "arbitrum-one", "base", "polygon-pos", "optimistic-ethereum", "avalanche", "linea", "zksync",
       "mantle", "blast", "scroll", "sonic", "berachain", "hyperevm", "unichain", "ronin", "klay-token", "kaia", "cronos", "fantom", "celo",
       "gnosis", "moonbeam", "metis-andromeda", "manta-pacific", "mode", "abstract", "world-chain", "sei-v2", "plasma", "soneium", "katana",
       "flare-network", "core", "opbnb", "taiko", "x-layer", "zircuit", "ink", "lisk", "kroma"}


def main():
    try:
        coins = {c["id"]: c for c in json.loads((DATA / "cg_coins_list.json").read_text(encoding="utf-8"))}
        ex_rows = {ex: json.loads((DATA / f"{ex}_markets.json").read_text(encoding="utf-8")) for ex in ("upbit", "bithumb")}
        ticks = {ex: json.loads((DATA / f"cg_{ex}_tickers.json").read_text(encoding="utf-8")) for ex in ("upbit", "bithumb")}
    except FileNotFoundError as ex:
        sys.exit(f"자료 파일 없음: {ex}")
    ids, per_ex = set(), {}
    for ex in ("upbit", "bithumb"):
        syms = {r["market"].split("-", 1)[1] for r in ex_rows[ex]}
        s2i = {}
        for t in ticks[ex]:
            if t.get("coin_id"):
                s2i.setdefault(t["base"].upper(), set()).add(t["coin_id"])
        got = set().union(*(s2i[s.upper()] for s in syms if s.upper() in s2i))
        per_ex[ex] = {"symbols": len(syms), "matched_symbols": sum(1 for s in syms if s.upper() in s2i), "coin_ids": len(got)}
        ids |= got
    if not ids:
        sys.exit("매칭된 종목이 0개")
    c = Counter()
    for i in ids:
        p = {k for k, v in (coins.get(i, {}).get("platforms") or {}).items() if k and v}
        c["solana"] += "solana" in p or i == "solana"
        c["ethereum"] += "ethereum" in p
        c["evm_any"] += bool(p & EVM)
        c["no_platform"] += not p
        c["other_only"] += bool(p) and not (p & EVM) and "solana" not in p
    out = {"source_date": "2026-11-19", "per_exchange": per_ex, "coin_ids_union": len(ids), "counts": dict(c),
           "evm_keys": sorted(EVM)}
    (DATA / "listing_chains_20261201.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("per_exchange", "coin_ids_union", "counts")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
