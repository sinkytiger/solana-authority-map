"""국내 거래소(업비트·빗썸) 상장 종목 중 솔라나 토큰과 민트 주소를 모은다.

출처
- 상장 목록(기준): 업비트 /v1/market/all, 빗썸 /v1/market/all (거래소 공개 API)
- 종목 → CoinGecko id 매핑: CoinGecko /exchanges/{id}/tickers
- id → 체인별 주소: CoinGecko /coins/list?include_platform=true, 여러 체인이면 /coins/{id}의 asset_platform_id

원칙: 못 읽으면 멈춘다(재시도 뒤에도 실패하면 예외). 캐시가 있으면 다시 받지 않는다.
"""
import csv
import json
import sys
import time
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
DATA.mkdir(exist_ok=True)
(DATA / "coin_detail").mkdir(exist_ok=True)

UA = {"User-Agent": "hackathon-feasibility-check/0.1", "Accept": "application/json"}
CG = "https://api.coingecko.com/api/v3"
CG_SLEEP = 7  # 키 없는 공개 API: 분당 약 8회로 제한


def get_json(url, params=None, sleep=0, tries=5):
    for i in range(tries):
        r = requests.get(url, params=params, headers=UA, timeout=60)
        if r.status_code == 200:
            time.sleep(sleep)
            return r.json()
        if r.status_code in (429, 500, 502, 503, 504):
            wait = 60 * (i + 1)
            print(f"  {r.status_code} {url} → {wait}s 대기", flush=True)
            time.sleep(wait)
            continue
        raise RuntimeError(f"{r.status_code} {url} {r.text[:200]}")
    raise RuntimeError(f"재시도 실패: {url}")


def cached(path, fetch):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    obj = fetch()
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return obj


def exchange_symbols(name, url):
    rows = cached(DATA / f"{name}_markets.json", lambda: get_json(url))
    syms = {}
    for r in rows:
        quote, base = r["market"].split("-", 1)
        syms.setdefault(base, {"korean_name": r.get("korean_name"), "markets": []})
        syms[base]["markets"].append(quote)
    return syms


def cg_tickers(exchange):
    def fetch():
        out, page = [], 1
        while True:
            d = get_json(f"{CG}/exchanges/{exchange}/tickers", {"page": page}, sleep=CG_SLEEP)
            t = d.get("tickers", [])
            print(f"  {exchange} tickers page {page}: {len(t)}", flush=True)
            if not t:
                break
            out.extend(t)
            page += 1
            if page > 30:
                raise RuntimeError("페이지가 너무 많음 — 응답 구조 확인 필요")
        return out
    return cached(DATA / f"cg_{exchange}_tickers.json", fetch)


def main():
    listings = {
        "upbit": exchange_symbols("upbit", "https://api.upbit.com/v1/market/all"),
        "bithumb": exchange_symbols("bithumb", "https://api.bithumb.com/v1/market/all"),
    }
    coins = cached(DATA / "cg_coins_list.json",
                   lambda: get_json(f"{CG}/coins/list", {"include_platform": "true"}, sleep=CG_SLEEP))
    by_id = {c["id"]: c for c in coins}

    sym2id = {}  # (exchange, symbol) -> set(coin_id)
    coverage = {}
    for ex, syms in listings.items():
        tick = cg_tickers(ex)
        for t in tick:
            if t.get("coin_id"):
                sym2id.setdefault((ex, t["base"].upper()), set()).add(t["coin_id"])
        matched = [s for s in syms if (ex, s.upper()) in sym2id]
        unmatched = sorted(s for s in syms if (ex, s.upper()) not in sym2id)
        multi = {s: sorted(sym2id[(ex, s.upper())]) for s in matched if len(sym2id[(ex, s.upper())]) > 1}
        coverage[ex] = {"listed_symbols": len(syms), "matched": len(matched),
                        "unmatched": unmatched, "multi_id": multi}
        print(f"{ex}: 상장 {len(syms)} / 매핑 {len(matched)} / 미매핑 {len(unmatched)} / id 여러 개 {len(multi)}")

    # 솔라나 주소가 있는 종목 추리기
    cand = {}  # coin_id -> info
    for ex, syms in listings.items():
        for s, info in syms.items():
            for cid in sym2id.get((ex, s.upper()), ()):
                c = by_id.get(cid)
                if not c:
                    continue
                plats = {k: v for k, v in (c.get("platforms") or {}).items() if k and v}
                if cid == "solana" or "solana" in plats:
                    e = cand.setdefault(cid, {"coin_id": cid, "symbol": c["symbol"].upper(), "name": c["name"],
                                              "mint": plats.get("solana", ""), "platforms": sorted(plats),
                                              "exchanges": set(), "korean_name": info["korean_name"]})
                    e["exchanges"].add(ex)

    # 여러 체인에 있는 종목은 본래 체인(asset_platform_id)을 확인
    for cid, e in sorted(cand.items()):
        if cid == "solana":
            e["asset_platform_id"] = "(native SOL)"
            continue
        if e["platforms"] == ["solana"]:
            e["asset_platform_id"] = "solana"
            continue
        d = cached(DATA / "coin_detail" / f"{cid}.json",
                   lambda: get_json(f"{CG}/coins/{cid}", {"localization": "false", "tickers": "false",
                                                           "market_data": "false", "community_data": "false",
                                                           "developer_data": "false"}, sleep=CG_SLEEP))
        e["asset_platform_id"] = d.get("asset_platform_id") or ""
        print(f"  detail {cid}: {e['asset_platform_id']}", flush=True)

    rows = []
    for cid, e in sorted(cand.items(), key=lambda kv: kv[1]["symbol"]):
        rows.append({**e, "exchanges": "+".join(sorted(e["exchanges"])), "platforms": "|".join(e["platforms"]),
                     "native_solana": e["asset_platform_id"] == "solana"})
    with open(DATA / "listed_solana.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["symbol", "name", "korean_name", "coin_id", "exchanges", "native_solana",
                                          "asset_platform_id", "mint", "platforms"])
        w.writeheader()
        w.writerows(rows)
    (DATA / "coverage.json").write_text(json.dumps(coverage, ensure_ascii=False, indent=1), encoding="utf-8")
    n_native = sum(r["native_solana"] for r in rows)
    print(f"솔라나 주소 있는 상장 종목 {len(rows)}개 (본래 체인이 솔라나 {n_native}개) → data/listed_solana.csv")


if __name__ == "__main__":
    sys.exit(main())
