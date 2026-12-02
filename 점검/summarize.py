"""mints.json + authorities.json → 권한 유형별 집계와 토큰별 표 (결과_요약.md, data/token_table.csv).

집계 기준(헤드라인): 본래 체인이 솔라나인 토큰(native_solana=True). 여러 체인 토큰은 따로 센다.
"""
import csv
import json
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"

KIND_KO = {None: "없음(해제)", "burned": "소각 주소(사실상 해제)", "key": "키 하나",
           "spl_multisig": "토큰 내장 멀티시그", "pda": "프로그램 주소(PDA)", "program": "프로그램 계정"}
# 확장 중 '보유자 토큰을 직접 건드리거나 전송을 막을 수 있는' 것
RISKY_EXT = ["permanentDelegate", "transferHook", "transferFeeConfig", "defaultAccountState", "pausableConfig",
             "mintCloseAuthority", "nonTransferable"]


def kind_of(addr, auth):
    if not addr:
        return None
    return auth[addr]["kind"]


SQ_PATH = DATA / "squads.json"
SQUADS = json.loads(SQ_PATH.read_text(encoding="utf-8")) if SQ_PATH.exists() else {}


def squads_label(r):
    s = f"Squads 멀티시그 {r['threshold']}/{r['voters']}"
    s += f", 타임락 {r['time_lock_sec'] // 3600}시간" if r["time_lock_sec"] else ", 타임락 없음"
    if r["config_authority"]:
        s += ", 구성 변경 관리자 있음"
    if any(m["vote"] and not m["on_curve"] for m in r["members"]):
        s += " (투표자 중 프로그램 계정 있음)"
    return s


def label(addr, auth):
    k = kind_of(addr, auth)
    if k == "pda" and SQUADS.get(addr, {}).get("status") == "squads_확인":
        return squads_label(SQUADS[addr])
    s = KIND_KO[k]
    if k == "spl_multisig":
        a = auth[addr]
        sig_kinds = Counter("키" if x["on_curve"] else "PDA" for x in a["multisig_signers"])
        s += f" {a['multisig_m_of_n']} (서명자 {', '.join(f'{k2} {v}' for k2, v in sig_kinds.items())})"
        if a["multisig_m_of_n"].startswith("1/"):
            s += " ⚠ 1명 서명으로 실행"
    if k in ("pda", "key") and auth[addr].get("programs"):
        progs = [p for p in auth[addr]["programs"] if p not in ("SPL Token", "Token-2022", "Associated Token")]
        if progs:
            s += f" [최근 거래: {', '.join(progs[:2])}]"
    return s


def main():
    mints = json.loads((DATA / "mints.json").read_text(encoding="utf-8"))
    auth = json.loads((DATA / "authorities.json").read_text(encoding="utf-8"))
    errors = [m for m in mints if m.get("error")]
    ok = [m for m in mints if not m.get("error")]
    native = [m for m in ok if m["native_solana"] in (True, "True")]
    multi = [m for m in ok if m["native_solana"] not in (True, "True")]

    rows = []
    for m in ok:
        exts = [e for e in (m.get("extensions") or "").split("|") if e]
        rows.append({
            "symbol": m["symbol"], "name": m["name"], "korean_name": m["korean_name"], "exchanges": m["exchanges"],
            "native_solana": m["native_solana"], "program": m["program"], "mint": m["mint"],
            "mint_authority": label(m["mintAuthority"], auth), "mint_authority_addr": m["mintAuthority"] or "",
            "freeze_authority": label(m["freezeAuthority"], auth), "freeze_authority_addr": m["freezeAuthority"] or "",
            "risky_extensions": "|".join(
                ("transferHook(꺼짐·켤 권한 있음)" if e == "transferHook" and not m.get("ext.transferHook.programId")
                 else e) for e in exts if e in RISKY_EXT),
            "permanent_delegate": label(m.get("ext.permanentDelegate"), auth) if m.get("ext.permanentDelegate") else "",
            "transfer_hook_program": m.get("ext.transferHook.programId") or "",
        })
    with open(DATA / "token_table.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    def dist(group, field):
        return Counter(KIND_KO[kind_of(m[field], auth)] for m in group)

    lines = ["# 점검 결과 요약 (자동 생성: summarize.py)", ""]
    lines.append(f"- 대상: 솔라나 주소가 있는 국내 상장 종목 {len(mints)}행 → 해독 {len(ok)}, 오류 {len(errors)}")
    lines.append(f"- 본래 체인이 솔라나 {len(native)}개 / 여러 체인(솔라나판 따로 있음) {len(multi)}개")
    for title, group in (("본래 체인이 솔라나", native), ("여러 체인 토큰의 솔라나판", multi)):
        lines += ["", f"## {title} ({len(group)}개)", "", "| 권한 | " + " | ".join(KIND_KO.values()) + " |",
                  "|---|" + "---|" * len(KIND_KO)]
        for field, ko in (("mintAuthority", "추가 발행"), ("freezeAuthority", "동결")):
            d = dist(group, field)
            lines.append(f"| {ko} | " + " | ".join(str(d.get(v, 0)) for v in KIND_KO.values()) + " |")
        t22 = [m for m in group if m["program"] == "Token-2022"]
        lines.append("")
        lines.append(f"- Token-2022 토큰 {len(t22)}개" + (": " + ", ".join(
            f"{m['symbol']}({m.get('extensions') or '-'})" for m in t22) if t22 else ""))
    lines += ["", "## 권한이 살아 있는 토큰 (본래 체인 솔라나)", "",
              "| 종목 | 거래소 | 추가 발행 | 동결 | 위험 확장 |", "|---|---|---|---|---|"]
    for r in rows:
        if r["native_solana"] not in (True, "True"):
            continue
        if r["mint_authority_addr"] or r["freeze_authority_addr"] or r["risky_extensions"]:
            lines.append(f"| {r['symbol']} {r['korean_name'] or ''} | {r['exchanges']} | {r['mint_authority']} | "
                         f"{r['freeze_authority']} | {r['risky_extensions'] or '-'} |")
    if errors:
        lines += ["", "## 오류", ""] + [f"- {m['symbol']} {m['mint']}: {m['error']}" for m in errors]
    lines += ["", f"권한 주소 {len(auth)}개 유형: {dict(Counter(KIND_KO[v['kind']] for v in auth.values()))}"]
    (HERE / "결과_요약.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
