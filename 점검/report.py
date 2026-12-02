"""거래지원 유지심사 참고 자료·권한 변화 검토 자료(A4 HTML, 선택 PDF).

  python report.py tokens                      # 메인넷 상장 토큰 전부: 정기 유지심사용(제11조), 대시보드/reports/token-*.html
  python report.py token LAYER                 # 한 토큰만
  python report.py events [--network devnet]   # 사건 기록(events*.jsonl)의 치명·높음 사건마다: 대시보드/reports/event-*.html
  --pdf  를 붙이면 Chrome으로 PDF도 만든다.

원칙: 작성 시각에 체인을 다시 읽어(getMultipleAccounts) 그 값으로 쓴다. 판단 문장은 "검토 대상"까지만 쓰고 결론은 거래소 몫으로 둔다.
monitor.py가 치명·높음 사건을 잡으면 event_reports()를 불러 바로 만든다.
"""
import argparse
import base64
import html
import json
import subprocess
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

import bridge_provenance as bp
import build_dashboard as bd
import read_authorities as ra

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "대시보드" / "reports"
KST = timezone(timedelta(hours=9))
DEVNET = "https://api.devnet.solana.com"
MAINNET = "https://api.mainnet-beta.solana.com"  # monitor가 RPC를 바꾼 뒤 import해도 섞이지 않게 고정
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
REPORT_SEV = ("치명", "높음")
e = html.escape

EXT_AUTH = {"ext.permanentDelegate": "영구 위임", "ext.transferHook.authority": "전송 훅 설정",
            "ext.transferFeeConfig.authority": "전송 수수료 설정", "ext.mintCloseAuthority": "민트 닫기"}
PARSED_EXT = {"permanentDelegate": ("ext.permanentDelegate", "delegate"),
              "transferHook": ("ext.transferHook.authority", "authority"),
              "transferFeeConfig": ("ext.transferFeeConfig.authority", "transferFeeConfigAuthority"),
              "mintCloseAuthority": ("ext.mintCloseAuthority", "closeAuthority")}


# ---------------- 체인 다시 읽기 ----------------
def read_live(tokens, network):
    """tokens: [{symbol, name, korean_name, exchanges, native, mint}] → 각 토큰에 live 상태를 붙인다."""
    ra.RPC = DEVNET if network == "devnet" else MAINNET
    mints = [t["mint"] for t in tokens]
    parsed = ra.get_accounts(mints, "jsonParsed")
    missing = [m for m in mints if parsed[m] is None]
    if missing:
        raise RuntimeError(f"민트를 못 읽음(보고서 안 만듦): {missing[:3]}")
    addrs = set()
    for t in tokens:
        acct = parsed[t["mint"]]
        info = acct["data"]["parsed"]["info"]
        t["program"] = "Token-2022" if acct["owner"] == ra.TOKEN22 else "SPL Token"
        t["supply"], t["decimals"] = int(info["supply"]), info["decimals"]
        t["auth"] = {"추가 발행": info.get("mintAuthority"), "동결": info.get("freezeAuthority")}
        t["ext"] = {}
        for ext in info.get("extensions") or []:
            name, st = ext["extension"], ext.get("state") or {}
            t["ext"][name] = st
            if name in PARSED_EXT and st.get(PARSED_EXT[name][1]):
                t["auth"][EXT_AUTH[PARSED_EXT[name][0]]] = st[PARSED_EXT[name][1]]
        addrs |= {a for a in t["auth"].values() if a}
    addrs = sorted(addrs)
    accts = ra.get_accounts(addrs, "base64")
    for a in addrs:  # 작성 시각의 분류로 덮어쓰되, 스캔 때 모은 최근 거래 프로그램은 남긴다
        live = ra.classify(a, accts[a])
        if a in bd.AUTH and "programs" in bd.AUTH[a]:
            live["programs"] = bd.AUTH[a]["programs"]
        bd.AUTH[a] = live
    if network == "devnet":  # 시연용 Squads 금고는 메인넷 squads.json에 없으므로 그 멀티시그를 직접 읽는다(2026-11-30)
        import read_squads as rs
        w = bd.WATCH_DEV
        for ms, vault in (w.get("vault_of") or {}).items():
            acct = ra.get_accounts([ms], "base64")[ms]
            if acct:  # 지금 보유자가 아니어도 읽는다(권한을 Squads로 넘기는 제안의 미리보기, 2026-12-01)
                d = rs.decode_multisig(base64.b64decode(acct["data"][0]))
                bd.SQ[vault] = {"status": "squads_확인", "multisig": ms, "threshold": d["threshold"], "voters": d["voters"],
                                "time_lock_sec": d["time_lock_sec"], "config_authority": d["config_authority"], "members": d["members"]}
    read_at = datetime.now(KST).isoformat(timespec="seconds")
    for t in tokens:
        t["read_at"], t["network"] = read_at, network
    return tokens


TX_KIND = {"mintTokens": "발행 권한 변경", "freezeAccount": "동결 권한 변경"}


def tx_kinds(tx):
    """거래 안의 토큰 명령 종류(권한 변경·발행). 바깥·안쪽 명령 모두."""
    msg = tx["transaction"]["message"]
    inner = [i for g in (tx.get("meta") or {}).get("innerInstructions") or [] for i in g["instructions"]]
    out = []
    for ins in msg["instructions"] + inner:
        p = ins.get("parsed")
        if not isinstance(p, dict) or ins.get("programId") not in (ra.TOKEN, ra.TOKEN22):
            continue
        t, info = p.get("type"), p.get("info", {})
        if t == "setAuthority":
            out.append(TX_KIND.get(info.get("authorityType"), f"권한 변경({info.get('authorityType')})"))
        elif t in ("mintTo", "mintToChecked"):
            out.append("발행")
    return out


def related_txs(mint, at_iso, what="", window_sec=900, since_iso=None):
    """사건 시각 앞 window_sec 안에 이 민트가 들어간 거래. 재감사 지적: 다른 사건의 거래가 섞였다 →
    거래마다 명령 종류를 읽어, 사건 종류와 맞는 거래를 '이번 사건 거래'로 표시한다.
    2026-12-01 감사 지적: 직전 비교(since) 앞의 거래까지 '이번 사건 거래'로 붙었다 → since 뒤 거래만 붙이고 앞 거래는 따로 표시.
    Squads 제안 사건은 민트 거래가 제안 거래가 아니므로 붙이지 않는다(실시간이면 알림의 거래 서명을 따로 싣는다)."""
    at = datetime.fromisoformat(at_iso).timestamp()
    since = datetime.fromisoformat(since_iso).timestamp() if since_iso else None
    want = (None if "Squads 제안" in what else
            "발행 권한 변경" if "추가 발행 권한" in what else "동결 권한 변경" if "동결 권한" in what
            else "발행" if "공급량" in what else None)
    sigs = [s for s in ra.rpc("getSignaturesForAddress", [mint, {"limit": 25}])
            if s.get("blockTime") and at - window_sec <= s["blockTime"] <= at + 5][:10]
    out = []
    for s in sigs:
        tx = ra.rpc("getTransaction", [s["signature"], {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 1}])
        kinds = tx_kinds(tx) if tx else []
        before = since is not None and s["blockTime"] < since - 1  # 직전 비교 시각과 블록 시각의 초 단위 어긋남 1초 허용
        out.append({"sig": s["signature"], "time": s["blockTime"], "kinds": kinds, "match": bool(want and want in kinds and not before),
                    "before_since": before})
    return sorted(out, key=lambda x: (not x["match"], -x["time"]))


# ---------------- 내용 ----------------
def explorer(addr, network, kind="address"):
    suffix = "?cluster=devnet" if network == "devnet" else ""
    return f"https://explorer.solana.com/{kind}/{addr}{suffix}"


def fmt_supply(t):
    v = t["supply"] / 10 ** t["decimals"]
    return f"{v:,.0f}" if v >= 1000 else f"{v:,.{min(t['decimals'], 4)}f}"


def shapes_of(t):
    out = []
    for role, addr in t["auth"].items():
        s = bd.shape(addr)
        out.append((role, addr, s))
    return out


def weakest(shapes):
    live = [s for _, _, s in shapes if s["kind"] not in ("none", "burned")]
    needs = [s["need"] for s in live if s["need"] is not None]
    return live, (min(needs) if needs else None)


def token_events(t):
    # 재감사 지적: loop 모드에서는 모듈이 캐시돼 건수가 낡는다 → 매번 파일을 다시 읽는다
    evs = bd.load_lines("events_devnet.jsonl" if t["network"] == "devnet" else "events.jsonl")
    return [ev for ev in evs if ev.get("address") == t["mint"] or ev.get("token", "").startswith(t["symbol"])]


def fmt_val(v, decimals=None):
    if isinstance(v, int) and decimals is not None:
        return f"{v / 10 ** decimals:,.0f}"
    if isinstance(v, str) and len(v) > 30:
        return bd.short(v)
    return "없음" if v is None else (f"{v:,}" if isinstance(v, int) else str(v))


def upgrade_key_programs(shapes):
    """프로그램이 혼자 쓰는 권한 중, 그 프로그램을 개인 키 하나가 업그레이드할 수 있는 것(대시보드와 같은 규칙)."""
    out = []
    for role, _, s in shapes:
        if s["kind"] in ("none", "burned") or s["need"] is not None:
            continue
        for p in s.get("solo_programs") or []:
            if p["upgrade"] == "키 하나":
                out.append((role, p))
    return out


SCOPE = "추가 발행·동결·영구 위임·전송 훅 설정·전송 수수료 설정·민트 닫기"


def _paths(s):
    """권한 하나의 서명 경로: (알려진 경로 (서명 수, 종류) 목록, 미확인 경로가 있는지, 프로그램들). 대시보드 effective()와 같은 규칙."""
    progs = s.get("solo_programs") or []
    paths = [x for p in progs for x in bd.program_paths(p)]
    unresolved = bool(s.get("unknown_signers")) or any(bd.program_unknown(p) for p in progs)
    return paths, unresolved, progs


def _kind(paths, n):
    tied = list(dict.fromkeys(k for m, k in sorted(paths, key=lambda x: ["직접 발행", "관리자", "위임자", "수정"].index(x[1])) if m == n))
    return "직접 발행" if "직접 발행" in tied else "·".join(tied)


def need_text(s):
    """권한 하나의 최소 서명 표기(대시보드와 같은 규칙). 미확인 경로가 남으면 '이하'로 쓴다(재감사: VIRTUAL)."""
    if s["kind"] in ("none", "burned"):
        return "없음"
    if s["need"]:
        return f"{s['need']}명"
    paths, unresolved, progs = _paths(s)
    known = [n for n, _ in paths]
    if s.get("alt_need") and (not known or s["alt_need"] <= min(known)):
        return f"{s['alt_need']}명 이하(Squads 서명자 경로, 다른 경로 미확인)" if unresolved and s["alt_need"] > 1 else f"{s['alt_need']}명(Squads 서명자)"
    if known:
        n = min(known)
        k = _kind(paths, n)
        return f"{n}명 이하({k} 경로, 다른 경로 미확인)" if unresolved and n > 1 else f"{n}명({k} 경로)"
    if progs and not unresolved:
        return "프로그램 규칙"
    return "미확인"


def program_held(s):
    """추가 발행 권한을 프로그램(브릿지 등)이 쥐는지."""
    return s["kind"] == "pda" or (s["kind"] == "multisig" and s["need"] is None and not s.get("alt_need"))


def next_checks(t, shapes):
    """구조 유형별 '다음 확인할 것'(실무자 검토 7, 재감사 반영). 체인 사실에서 나온 항목만."""
    out, seen = [], set()

    def add(x):
        if x not in seen:
            seen.add(x)
            out.append(x)
    listed_ms = set()
    for role, addr, s in shapes:
        if s["kind"] == "squads":
            listed_ms.add(s["multisig"])
        if s["kind"] == "multisig" and addr in bd.AUTH:
            listed_ms |= {bd.SQ[x["address"]]["multisig"] for x in bd.AUTH[addr]["multisig_signers"]
                          if bd.SQ.get(x["address"], {}).get("status") == "squads_확인"}
    sq_done = set()
    for role, addr, s in shapes:  # Squads 항목을 먼저 적는다(뒤 항목이 '위의 멀티시그'를 가리킬 수 있게)
        vaults = [addr] if s["kind"] == "squads" else [x["address"] for x in bd.AUTH[addr]["multisig_signers"]] if s["kind"] == "multisig" and addr in bd.AUTH else []
        for v in vaults:
            r = bd.SQ.get(v, {})
            if r.get("status") == "squads_확인" and r["multisig"] not in sq_done:
                sq_done.add(r["multisig"])
                add(f"Squads 멀티시그 {bd.short(r['multisig'])}: 투표권자 {r['voters']}명이 누구인지 확인한다."
                    + (" 타임락이 없는 사유를 질의한다." if not r.get("time_lock_sec") else ""))
    for role, addr, s in shapes:
        if s["kind"] == "key":
            add(f"{bd.short(addr)}(개인 키 하나): 소속과 보관 방식(MPC·HSM 여부)을 발행 주체에 확인하고, 공개된 권한 사용 정책과 대조한다.")
        if s["kind"] == "multisig" and addr in bd.AUTH:
            keys = sum(1 for x in bd.AUTH[addr]["multisig_signers"] if x["on_curve"])
            if keys:
                add(f"{role} 권한 내장 멀티시그 {bd.short(addr)}: 키 서명자 {keys}개의 소속을 발행 주체에 확인한다.")
        for p in s.get("solo_programs") or []:
            nm = p["name"] or bd.short(p["id"])
            if p["upgrade"] == "키 하나":
                add(f"프로그램 {nm}: 업그레이드 권한(개인 키 하나) 보유자를 발행 주체에 확인하고, 멀티시그 이전 계획을 질의한다.")
            elif p["upgrade"].startswith("Squads"):
                if p.get("upgrade_ms") and p["upgrade_ms"] in listed_ms:
                    add(f"프로그램 {nm}: 업그레이드 권한도 위의 Squads 멀티시그 {bd.short(p['upgrade_ms'])}가 쥔다.")
                else:
                    add(f"프로그램 {nm}: 고칠 수 있는 멀티시그({p['upgrade']})의 구성원을 확인한다.")
            elif p["upgrade"].startswith("없음"):
                add(f"프로그램 {nm}: 수정할 수 없는 프로그램이라도 그 안의 관리자 역할이 있는지 프로그램 문서로 확인한다.")
            else:
                add(f"프로그램 {nm}: 업그레이드 권한을 쥔 쪽({p['upgrade']})이 누구인지 확인한다.")
        for p in (s.get("sig_programs") or ([s["program"]] if s.get("program") else [])):
            o = (p or {}).get("oft")
            if not o:
                continue
            nm = p["name"] or bd.short(p["id"])
            sh = o.get("admin_shape") or {}
            if sh.get("kind") == "key":
                add(f"프로그램 {nm}: 관리자(OFT admin) 키 {bd.short(o['admin'])}의 보유자와, 상대 체인 주소(peer)를 바꾸는 절차를 발행 주체에 확인한다.")
            elif sh.get("kind") == "squads":
                add(f"프로그램 {nm}: 관리자(OFT admin)인 Squads {sh['threshold']}/{sh['voters']} 멀티시그 {bd.short(sh['multisig'])}의 구성원을 확인한다.")
            else:
                add(f"프로그램 {nm}: 관리자(OFT admin) 주소 {bd.short(o['admin'])}가 누구 것인지 확인한다.")
            if o.get("minter"):
                add(f"프로그램 {nm}: 직접 발행(mintTo) 주소 {bd.short(o['minter'])}의 발행 기록과 사용 정책을 확인한다.")
            if o.get("delegate") and o["delegate"] != o.get("admin"):  # 2026-11-30: 관리자와 다른 엔드포인트 위임자
                dsh = o.get("delegate_shape") or {}
                who = "개인 키" if dsh.get("kind") == "key" else f"Squads {dsh['threshold']}/{dsh['voters']}" if dsh.get("kind") == "squads" else "주소"
                add(f"프로그램 {nm}: LayerZero 엔드포인트 위임자({who} {bd.short(o['delegate'])})의 보유자와, 받기 검증자(DVN)를 바꾸는 절차를 발행 주체에 확인한다.")
        if bd.NOTES.get(addr):
            add(bd.NOTES[addr]["check"])
        if s["kind"] == "pda" and not s.get("program"):
            add(f"{role} 권한을 쥔 프로그램 주소 {bd.short(addr)}: 어떤 프로그램 것인지 발행 주체에 확인한다.")
        if s.get("unknown_signers"):
            add(f"{role} 권한 멀티시그: 확인하지 못한 서명자가 어떤 프로그램 것인지 발행 주체에 확인한다.")
    mint_s = shapes[0][2] if shapes else {"kind": "none"}
    if mint_s["kind"] not in ("none", "burned"):
        add("가상자산설명서 총발행한도(첨부 양식 Ⅱ-7): 추가 발행 권한을 쥔 프로그램(브릿지 등)의 발행 조건과 기재가 맞는지 대조한다."
            if program_held(mint_s) else
            "가상자산설명서 총발행한도(첨부 양식 Ⅱ-7): 체인 상태로는 임의 발행이 가능하다. 기재가 이와 맞는지 대조한다.")
    if not t["native"]:
        add("이 솔라나판이 발행·운영 주체가 제공한 연동판인지, 거래소가 솔라나 입출금을 지원하는지 확인한다.")
    if out:
        return out
    live = any(s["kind"] not in ("none", "burned") for _, _, s in shapes)
    return ["체인 사실에서 나온 추가 확인 항목은 없다." if live else f"이 자료가 보는 권한({SCOPE})이 모두 없어 권한 쪽으로 더 확인할 것은 없다."]


def summary_lines(t, shapes, ev):
    live, w = weakest(shapes)
    lines = []
    if ev:
        lines.append(f"감지 {ev['at'][:19].replace('T', ' ')}" + (f"(직전 비교 {ev['since'][:16].replace('T', ' ')} 이후 변화)" if ev.get("since") else "")
                     + f", 등급 {ev['severity']}: {ev['what'].replace('spl_multisig', '내장 멀티시그')}"
                     f" (바뀐 값 {fmt_val(ev.get('before'), ev.get('decimals'))} → {fmt_val(ev.get('after'), ev.get('decimals'))}).")
        lines.append(ev["daxa"] + ".")  # 대시보드·알림과 같은 조항(검토 지적: 자료와 대시보드 조항 불일치)
    else:
        lines.append("분기 유지심사(DAXA 모범사례 제11조)에 붙일 권한 현황이다. 판단은 거래소 심의 절차가 한다.")
    if not live:
        lines.append(f"이 자료가 보는 권한({SCOPE}) 가운데 살아 있는 것이 없다. 메타데이터 수정 권한 등은 보지 않았다.")
    else:
        groups = {}  # 같은 주소가 쥔 권한은 한 줄로 묶는다
        for role, addr, s in shapes:
            if s["kind"] not in ("none", "burned"):
                groups.setdefault(addr, (s, []))[1].append(role)
        for addr, (s, roles) in groups.items():
            who = "·".join(roles)
            same = f"(같은 주소 {bd.short(addr)})" if len(roles) > 1 else ""
            nt = need_text(s)
            n = nt.split("명")[0]
            if s["need"] and s["kind"] == "squads":
                tail = ((f", 실행에 {s['need']}명 필요(승인 {s['threshold']}명 + 제안·실행 구성원 {s['extra']}명)" if s["extra"]
                         else f", 실행에 승인 {s['need']}명 필요")
                        + (f", 승인 뒤 {s['timelock_h']}시간 타임락." if s["timelock_h"] else "."))
            elif s["need"]:
                tail = f", 실행에 서명 {s['need']}명 필요."
            elif "Squads 서명자" in nt:
                tail = f", 서명자인 Squads 금고의 승인(모두 {n}명)으로 실행될 수 있다."
            elif "경로" in nt:
                tail = ", " + bd.via_phrase(nt.split("(")[1].split(" 경로")[0], n).replace("있음(", "있다(") + "."
            elif nt == "프로그램 규칙":
                tail = ", 수정할 수 없는 프로그램의 규칙에 달려 있다."
            else:
                tail = ", 실행에 드는 서명 수를 끝까지 확인하지 못했다."
            if "이하" in nt:
                tail += " 다른 경로를 확인하지 못해 실제로는 더 적을 수 있다."
            lines.append(f"{who} 권한: {s['label']}{same}{tail}")
        if w == 1:
            lines.append("개인 키 하나의 서명으로 바로 실행될 수 있는 권한이 있다. 키 보관 방식은 발행 주체에게 확인이 필요하다.")
        for role, p in upgrade_key_programs(shapes):
            lines.append(f"{role} 권한을 쥔 프로그램({p['name'] or bd.short(p['id'])})은 개인 키 하나가 업그레이드할 수 있다. "
                         "그 키로 프로그램 동작을 바꿀 수 있으므로 실질 통제는 그 키에 달려 있다.")
        seen_admin = set()
        for role, _, s in shapes:
            if s["kind"] in ("none", "burned"):
                continue
            for p in s.get("sig_programs") or ([s["program"]] if s.get("program") else []):
                o = (p or {}).get("oft")
                if o and (o.get("admin_shape") or {}).get("kind") == "key" and o["admin"] not in seen_admin:
                    seen_admin.add(o["admin"])
                    lines.append(f"{role} 권한에 쓰이는 브릿지 프로그램({p['name'] or bd.short(p['id'])})의 관리자는 개인 키 하나({bd.short(o['admin'])})다. "
                                 "관리자는 발행을 일으키는 상대 체인 주소를 혼자 바꿀 수 있다(LayerZero 공개 소스 기준, 해석).")
                d = (o or {}).get("delegate")
                if d and d != o.get("admin") and (o.get("delegate_shape") or {}).get("kind") == "key" and d not in seen_admin:
                    seen_admin.add(d)
                    lines.append(f"{role} 권한에 쓰이는 브릿지 프로그램({p['name'] or bd.short(p['id'])})의 LayerZero 엔드포인트 위임자는 관리자와 다른 개인 키 하나"
                                 f"({bd.short(d)})다. 위임자는 받기 검증자(DVN)를 혼자 바꿀 수 있어, 자기 키를 검증자로 두면 스스로 메시지를 검증해 발행을 일으킬 수 있다"
                                 "(LayerZero-v2 endpoint set_config·uln verify 공개 소스 기준, 해석).")
    return lines


def daxa_rows(t, shapes, ev):
    """DAXA 「가상자산 거래지원 모범사례」(개정 2025.6.1) 원문 조항 대조. 쪽은 원문 PDF 쪽(꼬리말 - N -).
    재감사 반영: 쪽수(①1나 3쪽, 제9조①3호 11쪽·③ 12쪽, 양식 24쪽), 유지심사 때 붙는 제11조①N호 조건, ②는 '종합적으로 고려'."""
    live, w = weakest(shapes)
    mint_s = shapes[0][2]
    mint_live = mint_s["kind"] not in ("none", "burned")
    hist = token_events(t)
    n_hist = len(hist) + (1 if ev and not any(h.get("at") == ev.get("at") and h.get("what") == ev.get("what") for h in hist) else 0)
    state = bd.load("monitor_state_devnet.json" if t["network"] == "devnet" else "monitor_state.json", {}) or {}
    taken = (state.get("taken_at") or "")[:16].replace("T", " ")
    std = t["program"] in ("SPL Token", "Token-2022")
    holders = "; ".join(f"{r} {s['label']}" for r, _, s in shapes if s["kind"] not in ("none", "burned")) or "살아 있는 권한 없음"
    addrs = ", ".join(bd.short(a) for _, a, s in shapes if a and s["kind"] not in ("none", "burned"))
    upk = upgrade_key_programs(shapes)
    row = {"shapes": shapes, **bd.effective(shapes)}
    memo_ac = bd.daxa_ac_line(row) + "."
    if w == 1:
        memo_ac += " 보관 방식 확인 필요."
    if upk and "경로" not in memo_ac:
        memo_ac += " 권한을 쥔 프로그램을 개인 키 하나가 업그레이드할 수 있다."
    if live:
        memo_ac += " " + bd.watch_scope(row, t["network"] == "mainnet")
    if ev:
        count = f"이번 사건: {ev['what'].replace('spl_multisig', '내장 멀티시그')}. 감시 기록에 이 토큰 사건 {n_hist}건(이번 사건 포함)."
        if "사전 경보" in ev["what"]:
            memo4 = "실행 전 제안이다. 실행되면 제4조④ 심사 개시 검토 대상이 될 수 있다(사전 경보는 이 자료의 분류)."
        elif ev["daxa"].startswith("DAXA 모범사례 제4조④:"):
            memo4 = "심사 개시 여부 검토 대상(기준 하향 등을 통제권 이전·추가로 보는 것은 이 자료의 해석)."
        elif "제4조①1가" in ev["daxa"]:
            memo4 = "발행량 변화 사건이다. 제4조④보다 제4조①1가·제11조①1호·③(거래유의종목) 쪽 검토 대상이다."
        else:
            memo4 = "통제권 이전·추가가 아닌 변화. 유지심사에 반영."
    else:
        count = f"마지막 감시 비교({taken} KST)까지 기록된 이 토큰 사건 {n_hist}건." if taken else f"감시 기록에 이 토큰 사건 {n_hist}건."
        memo4 = ("감시를 켜 두면 권한 주소·멀티시그 승인 기준의 변화가 사건으로 기록된다. 민트 계정의 변화(권한 보유자·공급량·확장)가 "
                 "치명·높음이면 사건 자료가 따로 만들어지고(감시 토큰의 권한·발행을 직접 바꾸는 Squads 제안도 사전 경보 자료를 만든다), 그 밖의 멀티시그·Squads 변화는 자료 없이 기록되며 중간 이상이면 알림이 간다.")
        if t["mint"] in bd.STABLE:
            memo4 += " 스테이블코인이라 공급 증가는 비교 1회에 25% 이상이면 높음, 50% 이상이면 치명이고, 그 아래는 기록만 한다."
        elif t["mint"] in bd.BRIDGE_MINTS:
            memo4 += (f" 발행 권한이 브릿지 프로그램({bd.BRIDGE_MINTS[t['mint']]['label']}) 주소라 공급 증가는 비교 1회에 1% 이상이면 중간(알림만), "
                      "10% 이상이면 높음이다(2026-11-30부터).")
    if not mint_live:
        memo9 = "거래소가 공개한 설명서의 총발행한도 칸과 맞는지 대조."
    elif program_held(mint_s):
        memo9 = "추가 발행 권한을 프로그램(브릿지 등)이 쥔다. 설명서 총발행한도가 그 프로그램의 발행 조건과 맞는지 대조."
    else:
        memo9 = "체인 상태로는 임의 발행이 가능하다. 설명서 총발행한도 기재가 이와 맞는지 대조."
    return [
        ("제4조①3나 (4쪽)", "토큰 스마트컨트랙트 소스코드가 확인되지 않거나, 발행·소각, 실행 권한자 변경, 계정 비활성화 등 중요사건에 이벤트 함수가 "
         "적절히 설정돼 있지 않으면 거래지원 불가. 유지심사(제11조①6호, 13쪽)는 이로 인해 이용자 피해가 발생했거나 예상되는 경우",
         f"{t['program']} 표준 프로그램을 쓴다. 발행·권한 변경·동결은 표준 명령으로 체인에 기록된다." if std else "표준 토큰 프로그램이 아니다.",
         "솔라나 토큰은 계약 함수가 아니라 표준 명령을 쓰므로, 표준 프로그램 사용 여부로 대신 확인했다(해석)."),
        ("제4조①1나 (3쪽)", "발행·운영 주체의 거래를 모니터링할 수 있는 주요 지갑 정보가 확인되지 않으면 거래지원 불가(예외 있음). "
         "유지심사(제11조①2호, 13쪽)는 이로 인해 신뢰성을 상실한 경우",
         f"살아 있는 권한 주소: {addrs}" if addrs else "살아 있는 권한 주소 없음",
         ("상장 때 받은 주요 지갑 정보에 이 주소들이 들어 있는지 거래소 자료와 대조. 권한 주소를 주요 지갑 정보로 보는 것은 해석이다"
          "(원문 제4조④는 주요 지갑과 스마트컨트랙트 관리계정을 나눠 쓴다).") if addrs else "대조할 권한 주소 없음."),
        ("제4조②13 (6쪽)", "거래지원 여부를 판단할 때 종합적으로 고려할 사항: 중요사건 관련 함수의 접근통제권(Access Control)이 적절히 설정돼 있는지. "
         "유지심사(제11조①13호, 14쪽)는 제4조② 각 호를 종합해 이용자 피해 가능성이 있는 경우", holders, memo_ac),
        ("제4조④ (6쪽)", "관리계정 통제권 이전·추가 등으로 동일성을 상실할 우려가 있으면 인지한 시점에 지체없이 거래지원 심사 개시", count, memo4),
        ("제9조①3호·③ (11~12쪽, 첨부 양식 24쪽)", "거래지원 개시 전 가상자산설명서 공개(첨부 양식 Ⅱ-7 총발행한도, 작성 예시 「최대발행량, 임의발행가능」), "
         "공개 자료를 분기 1회 이상 점검해 유지심사에 반영",
         "추가 발행 권한 " + ("살아 있음(추가 발행 가능)" if mint_live else "없음(추가 발행 불가)") + ".", memo9),
        ("제11조 (13~15쪽)", "분기별 1회 이상 유지심사(발행·운영 주체가 제공한 브릿지 기술로 다른 체인에 유통되는, 실질적으로 동일한 자산 포함). "
         "사유에 해당하거나 해당할 가능성이 있으면 거래유의종목 지정(③)",
         f"권한·공급량은 작성 시각 {t['read_at'][:16].replace('T', ' ')} 기준, Squads 판별·프로그램 식별은 2026-11-21 저장 파일, OFT 관리자·위임자는 2026-11-30 저장값 기준.",
         "이 자료를 유지심사 기록의 권한 현황 부분에 붙인다." if t["native"] else
         "CoinGecko 기본 체인이 솔라나가 아니다. 솔라나판이 발행·운영 주체가 제공한 브릿지인지, 발행사가 솔라나에서 직접 발행한 것인지 확인한다."),
        ("제4조①5나 (5쪽)", "온라인 콘텐츠를 기반으로 발행돼 용도·목적·기능이 불분명한 자산이 기술적으로 추가 발행 가능한데 사전에 공개하지 않은 경우 "
         "거래지원 불가. 유지심사(제11조①12호, 14쪽)는 이로 인해 이용자 피해 가능성이 있는 경우",
         "추가 발행 권한 " + ("살아 있음" if mint_live else "없음") + ".",
         "온라인 콘텐츠 기반·용도 불분명 자산이면 공개 자료에 추가 발행 가능성이 적혀 있는지 확인." if mint_live else "해당 없음."),
    ]


def glance(t, ev, txs):
    """사건 자료 맨 위 세 줄: 무슨 일·왜 봐야 하나·먼저 할 일(2026-11-30 사용자 요청: 글이 길어 한눈에 안 들어온다).
    근거 문장은 아래 1~7절에 그대로 두고, 여기는 사건 종류별로 정한 짧은 문장만 쓴다."""
    if not ev:
        return []
    what, d = ev["what"], ev["daxa"]
    found = any(x.get("match") for x in txs)
    ko = lambda s: s.replace("spl_multisig", "내장 멀티시그")  # 기록의 유형 이름을 화면용으로만 바꾼다
    head = ko(f"{t['symbol']} {what}, 등급 {ev['severity']}")
    if "사전 경보" in what:  # Squads 제안(실행 전)
        head = ko(f"{ev['token']}: {what.replace('사전 경보: ', '')}, 등급 {ev['severity']}")
        why = ("아직 실행되지 않은 제안이다. 실행되면 위 변화가 일어난다. "
               + ("승인 기준을 채워 언제든 실행될 수 있다. " if "승인 완료" in what else "")
               + "거래소가 실행 전에 알 수 있는 단계다(DAXA 제4조④는 인지한 시점에 지체없이 심사 개시).")
        first = "발행 주체에 제안의 목적과 실행 계획을 확인한다. 실행되면 감시가 권한 변화로 다시 알리고 검토 자료를 만든다."
    elif "공급량" in what:
        bridge = ev.get("bridge") or (what.split("브릿지 발행 구조: ")[1].rstrip(")") if "브릿지 발행 구조: " in what else None)
        re_sev = bd.now_severity(ev) if t["network"] == "mainnet" else None
        if "출처 미확인" in what:  # 브릿지 발행 구조인데 30분 동안 상대 체인 출처를 못 찾음
            why = ("발행 권한이 브릿지 프로그램 주소인데, 공개 브릿지 조회 서비스에서 이 발행의 상대 체인 출처를 30분 동안 확인하지 못했다. "
                   "정상 메시지라면 조회 서비스에 나타나야 한다(조회 서비스가 늦을 수도 있다).")
            first = "5절의 발행 거래를 브릿지 조회 페이지에서 직접 찾아보고, 발행 주체·브릿지 운영사에 확인한다. 맞지 않으면 거래유의종목 지정을 검토한다(DAXA 제11조③)."
        elif re_sev:  # 브릿지 구분(2026-11-30) 전에 기록된 사건
            why = (f"발행 권한을 브릿지 프로그램({re_sev[1]})이 쥔다. 다른 체인에서 넘어온 물량일 가능성이 크다. "
                   f"이 사건은 브릿지 구분 전에 기록됐고, {bd.BRIDGE_SINCE} 기준이면 {re_sev[0]}(알림만, 검토 자료 없음)이다.")
            first = "상대 체인에서 같은 양이 잠기거나 소각됐는지 브릿지 탐색기로 확인한다. 맞지 않으면 공시 없는 발행으로 보고 거래유의종목 지정을 검토한다(DAXA 제11조③)."
        elif bridge:
            why = (f"발행 권한을 브릿지 프로그램({bridge})이 쥔다. 다른 체인에서 넘어온 물량일 가능성이 크지만 한 번에 10% 넘게 늘었다. "
                   "브릿지 취약점으로 담보 없이 발행된 사례가 있어 크기를 확인한다.")
            first = "상대 체인에서 같은 양이 잠기거나 소각됐는지 브릿지 탐색기로 확인한다. 맞지 않으면 공시 없는 발행으로 보고 거래유의종목 지정을 검토한다(DAXA 제11조③)."
        elif "스테이블코인" in what:
            why = "스테이블코인의 평소 발행·상환 범위로 둔 기준(비교 1회 25%)을 넘었다."
            first = "발행사의 발행 공시·준비자산 자료와 대조한다."
        else:
            why = "공시 없이 발행량을 바꾼 것이면(가능성 포함) 거래유의종목 지정 검토 대상이다(DAXA 제4조①1가·제11조①1호·③)."
            first = ("5절 「이번 사건 거래」에서 늘어난 물량을 받은 계정을 보고, 발행사 공시·발행 계획과 대조한다." if found else
                     "직전 비교 이후의 발행 거래를 탐색기에서 찾아(이 자료의 15분 검색에서는 찾지 못함) 받은 계정을 보고, 발행사 공시와 대조한다.")
    elif d.startswith("DAXA 모범사례 제4조④:"):
        why = "관리계정 통제권이 옮겨 갔을 수 있다. 동일성을 잃을 우려가 있으면 지체없이 거래지원 심사를 개시한다(DAXA 제4조④)."
        if "보유자" in what and isinstance(ev.get("after"), str):
            kind = f"({'개인 키 하나' if ev['after_kind'] == 'key' else ko(ev['after_kind'])})" if ev.get("after_kind") else ""
            first = f"새 보유자 {bd.short(ev['after'])}{kind}가 누구인지 발행 주체에 확인하고, 공지된 권한 이전 계획이 있는지 본다."
        else:
            first = "바뀐 설정과 그 권한자(3절·5절)가 누구인지 발행 주체에 확인한다."
    elif d.startswith("DAXA 모범사례 제4조④ 해당 여부 확인 필요"):
        why = "계정을 읽지 못했다. 닫힌 것인지 RPC 오류인지에 따라 대응이 다르다."
        first = "탐색기에서 계정이 아직 있는지 직접 확인한다."
    else:
        why = "통제권 이전은 아니지만 권한·설정이 바뀌었다. 분기 유지심사에 반영한다."
        first = "바뀐 값(1절)을 발행 주체의 공지와 대조한다."
    return [("무슨 일", head), ("왜 봐야 하나", why), ("먼저 할 일", first)]


def extra_limits(ev):
    """사건 종류별 한계(사용자 요청 2026-11-20: 공급량 사건 자료에만. 2026-11-30: Squads 제안 자료 추가)."""
    if ev and "Squads 제안" in ev.get("what", ""):
        return ["제안 내용은 Squads v4 제안·거래 계정을 공개 소스 기준으로 해독해 읽었다. 실행 여부와 시점은 정해지지 않았다.",
                "토큰 내장 멀티시그는 서명을 체인 밖에서 모으므로 이런 사전 경보가 없다.",
                "만들기·승인·실행이 한 거래로 묶이거나 실시간 알림(공개 웹소켓)을 놓치면 실행 뒤에야 잡혀, 사전 경보가 늘 앞선다는 보장은 없다."]
    if not ev or "공급량" not in ev.get("what", ""):
        return []
    out = ["늘어난 물량을 받은 계정과 그 계정이 거래소 입금 주소인지는 찾지 않았다.",
           "발행사가 공시한 발행 계획·준비자산 자료와 맞는지는 대조하지 않았다."]
    if ev.get("since"):
        out.append(f"증가율은 직전 비교({ev['since'][:16].replace('T', ' ')} KST)와 이번 감지 사이의 차이다. "
                   "그사이 여러 번 발행·소각이 있었을 수 있고, 한 번에 발행된 양이라는 뜻은 아니다.")
    return out


def render(t, ev=None, txs=()):
    shapes = shapes_of(t)
    # 검토 지적 A7: DAXA 원문에 '재심사'라는 말이 없다. 정기 자료는 유지심사(제11조), 사건 자료는 심사 개시 검토(제4조④)
    if ev:
        title = (f"사전 경보 검토 자료: {t['symbol']}" if "사전 경보" in ev["what"] else
                 f"공급량 변화 검토 자료: {t['symbol']}" if "공급량" in ev["what"] else f"권한 변화 검토 자료: {t['symbol']}")
        kind = ("사건 자료, 실행 전 제안(제4조④ 인지 시점)" if "사전 경보" in ev["what"] else "사건 자료, 제4조④ 심사 개시 검토" if ev["daxa"].startswith("DAXA 모범사례 제4조④:") else
                "사건 자료, 제4조①1가·제11조 검토" if "제4조①1가" in ev["daxa"] else "사건 자료, 유지심사 반영")
    else:
        title = f"거래지원 유지심사 참고 자료: {t['symbol']}"
        kind = "정기 자료, 제11조 분기 유지심사"
    made = datetime.now(KST).strftime("%Y-%m-%d %H:%M")

    def holder_link(a):  # f-string 식 안에 역슬래시를 두지 않는다(파이썬 3.10 서버에서도 돌게, 2026-12-02)
        return f'<a href="{explorer(a, t["network"])}">{bd.short(a)}</a>' if a else "없음"
    rows_auth = "".join(
        f"<tr><td>{e(r)}</td><td><strong>{e(s['label'])}</strong></td>"
        f"<td class=\"num\">{e(need_text(s))}</td>"
        f"<td>{holder_link(a)}</td>"
        f"<td>{'<br>'.join(bd.abbr(e(x)) for x in s['detail'] + [bd.role_note(r, s)] if x)}</td></tr>" for r, a, s in shapes)
    rows_daxa = "".join(f"<tr><td class=\"nowrap\">{e(a)}</td><td>{e(b)}</td><td>{e(c)}</td><td>{e(d)}</td></tr>"
                        for a, b, c, d in daxa_rows(t, shapes, ev))
    links = [f'<li>민트 <a href="{explorer(t["mint"], t["network"])}">{e(t["mint"])}</a></li>']
    for r, a, s in shapes:
        if a:
            links.append(f'<li>{e(r)} 권한 <a href="{explorer(a, t["network"])}">{e(a)}</a></li>')
            if s.get("multisig"):
                links.append(f'<li>{e(r)} 권한의 Squads 멀티시그 <a href="{explorer(s["multisig"], t["network"])}">{e(s["multisig"])}</a></li>')
    for x in txs:  # 체인 발생 시각과 감지 시각을 나눠 적는다(실무자 검토: '인지 시점' 증빙)
        when = datetime.fromtimestamp(x["time"], KST).strftime("%Y-%m-%d %H:%M:%S") if x.get("time") else "시각 없음"
        head = ("이번 사건 거래" if x["match"] else "직전 비교 전 이 민트 거래" if x.get("before_since") else "같은 15분 안의 이 민트 거래")
        kinds = ", ".join(dict.fromkeys(x["kinds"])) or "토큰 권한·발행 명령 없음"
        links.append(f'<li>{head}({kinds}, 체인 발생 {when}, 감지 {ev["at"][:19].replace("T", " ")}) '
                     f'<a href="{explorer(x["sig"], t["network"], "tx")}">{e(x["sig"])}</a></li>')
    for r in ((ev or {}).get("provenance") or {}).get("txs") or []:  # 브릿지 출처 확인(2026-11-30)
        method = ev["provenance"].get("method")
        scan = bp.SCAN_LINK.get(method, "{}").format(r["sig"])
        src = (f"{r.get('src')} 거래 {r.get('src_tx')}" if r.get("src") else "상대 체인 출처 미확인")
        links.append(f'<li>브릿지 발행 거래({e(method or "")}): 발행 {r["amount"]:,}(최소 단위), {e(src)} '
                     f'<a href="{scan}">{e(r["sig"])}</a></li>')
    if ev and ev.get("since"):  # 거래 검색은 감지 전 15분만 본다. 변화 구간은 직전 비교부터다.
        links.append(f'<li>거래 검색 범위: 감지 전 15분 안의 이 민트 거래 최대 10건. 변화는 직전 비교({ev["since"][:16].replace("T", " ")}) 이후 구간에서 생겼으므로, '
                     "그 뒤에 체인에 오른 거래 가운데 사건 종류와 맞는 것만 「이번 사건 거래」로 붙이고, 그 앞 거래는 「직전 비교 전」으로 따로 적었다"
                     + (". 이번 사건 거래를 이 범위에서 찾지 못했다.</li>" if not any(x.get("match") for x in txs) else ".</li>"))
    if ev and ev.get("sig"):  # 실시간 알림의 거래 서명(Squads 제안·승인·실행 거래)
        links.insert(1, f'<li>실시간 알림의 거래(Squads) <a href="{explorer(ev["sig"], t["network"], "tx")}">{e(ev["sig"])}</a></li>')
    ex = ", ".join(bd.EX_KO.get(x, x) for x in t.get("exchanges", "").split("+") if x) or "시험 토큰(상장 아님)"
    info = [("종목", f"{t['symbol']} {t.get('korean_name') or t.get('name') or ''}".strip()), ("거래소", ex),
            ("네트워크", "솔라나 메인넷" if t["network"] == "mainnet" else "솔라나 devnet(시험용)"),
            ("토큰 프로그램", t["program"]), ("공급량", fmt_supply(t)), ("소수점", str(t["decimals"])),
            ("구분", "시험 토큰(CoinGecko 등록 없음)" if t["network"] == "devnet" else "CoinGecko 기본 체인이 솔라나" if t["native"] else "CoinGecko 기본 체인이 다른 체인(솔라나판이 브릿지인지 직접 발행인지 확인 필요)")]
    info_html = "".join(f"<tr><th scope=\"row\">{e(a)}</th><td>{e(b)}</td></tr>" for a, b in info)
    lead = "".join(f"<li>{e(x)}</li>" for x in summary_lines(t, shapes, ev))
    checks = "".join(f"<li>{bd.abbr(e(x))}</li>" for x in next_checks(t, shapes))
    g = glance(t, ev, txs)
    glance_html = ('<div class="glance"><dl>' + "".join(f"<dt>{e(a)}</dt><dd>{e(b)}</dd>" for a, b in g)
                   + '</dl><p class="more">근거와 체인 증거는 아래 1~7절.</p></div>') if g else ""
    tpl = (HERE / "report_template.html").read_text(encoding="utf-8")
    return (tpl.replace("{{TITLE}}", e(title)).replace("{{KIND}}", kind).replace("{{MADE}}", made)
            .replace("{{READ_AT}}", e(t["read_at"][:16].replace("T", " "))).replace("{{GLANCE}}", glance_html).replace("{{LEAD}}", lead)
            .replace("{{INFO}}", info_html).replace("{{AUTH}}", rows_auth).replace("{{DAXA}}", rows_daxa)
            .replace("{{LINKS}}", "".join(links)).replace("{{CHECKS}}", checks).replace("{{HEADER}}", e(f"{title} | {made[:10]}"))
            .replace("{{EXTRA_LIMITS}}", "".join(f"<li>{e(x)}</li>" for x in extra_limits(ev))))


def write(path, page, pdf):
    OUT.mkdir(parents=True, exist_ok=True)
    path.write_text(page, encoding="utf-8")
    if pdf:
        subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                        f"--print-to-pdf={path.with_suffix('.pdf')}", path.as_uri()],
                       check=True, capture_output=True)
    return path


# ---------------- 대상 ----------------
def mainnet_tokens():
    return [{"symbol": m["symbol"], "name": m["name"], "korean_name": m.get("korean_name"), "exchanges": m["exchanges"],
             "native": m.get("native_solana") == "True", "mint": m["mint"]} for m in bd.MINTS]


def token_file(t):
    return OUT / bd.token_report_name(t["symbol"], t["mint"])


def event_file(ev, symbol):
    return OUT / bd.event_report_name(ev)  # 대시보드 링크와 같은 이름 규칙


def event_reports(events, network, pdf=False, demo_watch=None):
    """monitor.py가 부른다. 치명·높음 사건마다 자료 한 장."""
    out = []
    targets = [ev for ev in events if ev["severity"] in REPORT_SEV]
    if not targets:
        return out
    if network == "devnet":
        w = demo_watch or bd.WATCH_DEV
        toks = [{"symbol": w["symbol"], "name": "시험 토큰", "korean_name": "", "exchanges": "", "native": True,
                 "mint": w["mint"]}]
    else:
        toks = mainnet_tokens()
    by_mint = {t["mint"]: t for t in toks}
    if network == "devnet":
        need = {toks[0]["mint"]}
    else:
        need = {ev.get("mint") or ev.get("address") for ev in targets} & set(by_mint)
    live = {t["mint"]: t for t in read_live([by_mint[m] for m in need], network)} if need else {}
    for ev in targets:
        t = live.get(ev.get("mint") or ev.get("address")) or (next(iter(live.values())) if network == "devnet" and live else None)
        if t is None:
            continue  # 멀티시그 계정 사건 등: 해당 토큰을 찾는 일은 다음 단계
        txs = related_txs(t["mint"], ev["at"], ev.get("what", ""), since_iso=ev.get("since"))
        path = write(event_file(ev, t["symbol"]), render(t, ev, txs), pdf)
        ev["txs"], ev["report_file"] = txs, path.name  # 알림과 사건 기록에 같이 싣는다
        out.append(path)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["tokens", "token", "events"])
    ap.add_argument("symbol", nargs="?")
    ap.add_argument("--network", choices=["mainnet", "devnet"], default="mainnet")
    ap.add_argument("--pdf", action="store_true")
    a = ap.parse_args()
    if a.mode in ("tokens", "token"):
        toks = mainnet_tokens()
        if a.mode == "token":
            toks = [t for t in toks if t["symbol"].upper() == (a.symbol or "").upper()]
            if not toks:
                sys.exit(f"상장 목록에 없는 종목: {a.symbol}")
        read_live(toks, "mainnet")
        for t in toks:
            write(token_file(t), render(t), a.pdf)
        print(f"정기 자료 {len(toks)}개 → {OUT}")
    else:
        evs = bd.EVENTS_DEV if a.network == "devnet" else bd.EVENTS
        paths = event_reports(evs, a.network, a.pdf)
        print(f"사건 자료 {len(paths)}개 → {OUT}")
        for p in paths:
            print(" ", p.name)


if __name__ == "__main__":
    main()
