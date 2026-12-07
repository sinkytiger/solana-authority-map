"""점검 결과(data/*.json) → 정적 대시보드 대시보드/index.html.

표·사건·방법을 모두 HTML로 미리 그린다(스크립트가 꺼져도 내용이 보이게). 스크립트는 탭·필터·검색·펼치기만 한다.
숫자는 전부 data/에서 다시 센다(손으로 적은 숫자 없음).
"""
import contextlib
import copy
import csv
import html
import os
import re
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
OUT = HERE.parent / "대시보드" / "index.html"
EXPLORER = "https://explorer.solana.com/address/{}"
EXPLORER_DEV = "https://explorer.solana.com/address/{}?cluster=devnet"
EX_KO = {"upbit": "업비트", "bithumb": "빗썸"}
EXT_KO = {"permanentDelegate": "영구 위임", "transferHook": "전송 훅", "transferFeeConfig": "전송 수수료",
          "mintCloseAuthority": "민트 닫기", "defaultAccountState": "기본 동결", "pausableConfig": "일시 정지",
          "nonTransferable": "전송 불가"}
EXT_AUTH = {"ext.permanentDelegate": "영구 위임", "ext.transferHook.authority": "전송 훅 설정",
            "ext.transferFeeConfig.authority": "전송 수수료 설정", "ext.mintCloseAuthority": "민트 닫기"}
SEV_CLASS = {"치명": "sev-critical", "높음": "sev-high", "중간": "sev-mid", "낮음": "sev-low", "정보": "sev-info"}

e = html.escape


def load(name, default=None):
    p = DATA / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def load_lines(name):
    p = DATA / name
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


MINTS = [m for m in load("mints.json") if not m.get("error")]
AUTH = load("authorities.json")
SQ = load("squads.json", {})
STATE = load("monitor_state.json", {})
STATUS = load("monitor_status.json", None)  # 서버 감시가 비교마다 쓰는 상태(2026-12-02, 라이브 대시보드)
LIVE_URL = "https://34-71-133-130.sslip.io"
EVENTS = load_lines("events.jsonl")
EVENTS_DEV = load_lines("events_devnet.jsonl")
WATCH_DEV = json.loads((HERE / "demo" / "watch.json").read_text(encoding="utf-8")) if (HERE / "demo" / "watch.json").exists() else {}
with open(DATA / "mapping_check.csv", encoding="utf-8-sig") as f:
    MAPPING = {r["mint"]: r for r in csv.DictReader(f)}


def short(a):
    return f"{a[:4]}…{a[-4:]}"


REPORTS = OUT.parent / "reports"


def token_report_name(symbol, mint):
    return f"token-{symbol}-{mint[:4]}.html"


def event_report_name(ev):
    """사건 자료 파일 이름(report.py와 같은 규칙). 실행마다 같은 이름이 나오게 md5를 쓴다."""
    import hashlib
    stamp = ev["at"][:19].replace("-", "").replace("T", "-").replace(":", "")
    tag = hashlib.md5((ev["at"] + ev["what"]).encode("utf-8")).hexdigest()[:6]
    return f"event-{stamp}-{ev['token'].split()[0]}-{tag}.html"


PP = load("pda_programs.json", {"pdas": {}, "programs": {}})
COV = load("coverage.json", {})
import read_authorities as _ra
STABLE = _ra.stablecoin_mints(DATA)  # 공급 증가 기준을 따로 두는 스테이블코인(monitor.py와 같은 목록)
LABELS = load("program_labels.json", {})
OFT = load("oft_admin_20261121.json", {})          # OFT 계정 관리자·직접 발행(조사/확인_미확인사실_20261121.md 1절)
# 2026-11-30: OFT 설정 22개의 관리자·엔드포인트 위임자·직접 발행 주소와 서명 모양(oft_paths.py). 있으면 이것을 쓴다.
OFT2 = (load("oft_paths_20261130.json", {}) or {}).get("paths", {})
NOTES = {k: v for k, v in load("authority_notes_20261121.json", {}).items() if not k.startswith("_")}
UNM = (load("unmatched_verdict_20261121.json", {}) or {}).get("tokens", {})
BRIDGE = load("bridge_mints.json", {}) or {}  # 발행 권한이 브릿지 프로그램 주소인 토큰(identify_bridges.py, 2026-11-30)
BRIDGE_MINTS = BRIDGE.get("mints", {})
BRIDGE_SINCE = "2026-11-30"


def now_severity(ev):
    """브릿지 구분(2026-11-30) 전에 기록된 공급 증가를 지금 기준으로 다시 본 (등급, 브릿지 이름). 같거나 판단 못 하면 None.
    기록(events.jsonl)은 고치지 않는다. 비교 규칙은 monitor.diff_mint를 그대로 쓴다."""
    import monitor as mo
    b = BRIDGE_MINTS.get(ev.get("address"))
    if not b or ev.get("bridge") or "공급량" not in ev.get("what", "") or "스테이블코인" in ev["what"]:
        return None
    if not isinstance(ev.get("before"), int) or not isinstance(ev.get("after"), int):
        return None
    if any(x.get("address") == ev["address"] and "발행 권한" in x.get("what", "") for x in EVENTS):
        return None  # 발행 권한이 바뀐 적이 있으면 그때도 브릿지가 권한이었는지 알 수 없다
    snap = lambda s: {"mintAuthority": b["authority"], "freezeAuthority": None, "supply": s, "ext": {}}
    out = mo.diff_mint(ev["token"], ev["address"], snap(ev["before"]), snap(ev["after"]), False,
                       {"label": b["label"], "authority": b["authority"]})
    return (out[0]["severity"], b["label"]) if out and out[0]["severity"] != ev["severity"] else None


def program_of(pda):
    """PDA → 그 PDA를 쓰는 프로그램 정보(identify_pdas.py 결과 + 탐색기 이름표). 못 찾았으면 None."""
    r = PP["pdas"].get(pda)
    if not r or not r.get("program"):
        return None
    if r.get("unstable"):
        return None  # 두 번의 추적에서 프로그램이 달랐다 → 단정하지 않는다
    hits = r.get("hits") or {}
    if hits and max(hits.values()) / sum(hits.values()) < 0.8:
        return None  # 서명한 프로그램이 갈림(서명 권한이 호출을 따라 넘어간 경우 등) → 단정하지 않는다
    pid = r["program"]
    meta, lab = PP["programs"].get(pid, {}), LABELS.get(pid, {})
    name = lab.get("name") or meta.get("name")
    src = lab.get("source") if lab.get("name") else meta.get("name_source")
    up = (meta.get("upgrade") or {}).get("label") or "확인 못 함"
    if up == "프로그램 주소" and "v3" in lab.get("upgrade_note", ""):
        up = "Squads v3 멀티시그(탐색기 표기)"
    return {"id": pid, "name": name, "source": src, "upgrade": up, "method": r["method"],
            "upgrade_ms": (meta.get("upgrade") or {}).get("multisig"),
            "oft": OFT2.get(pda) or (OFT.get(pda) if OFT.get(pda, {}).get("mint_match") else None)}


def shape_need(sh):
    """관리자·민터 주소의 서명 수: 키 1, Squads 승인 기준(제안·실행 구성원 미반영), 내장 멀티시그 m. 모르면 None."""
    if not sh:
        return None
    return {"key": 1, "squads": sh.get("threshold")}.get(sh["kind"]) or (int(sh["m_of_n"].split("/")[0]) if sh.get("m_of_n") else None)


def shape_word(sh):
    if not sh:
        return "확인 못 함"
    if sh["kind"] == "key":
        return "개인 키 하나"
    if sh["kind"] == "squads":
        return f"Squads {sh['threshold']}/{sh['voters']}" + (f", 타임락 {sh['time_lock'] // 3600}시간" if sh.get("time_lock") else "")
    return "프로그램 주소(누구 것인지 미확인)"


def program_paths(p):
    """프로그램이 쥔 권한을 쓰는 경로: (서명 수, 종류). 수정=업그레이드 권한, 관리자=OFT 관리자(상대 주소 변경), 직접 발행=OFT minter,
    위임자=LayerZero 엔드포인트 위임자(받기 검증자 변경, 관리자와 다른 주소일 때만, 2026-11-30)."""
    out = []
    n = upgrade_need(p["upgrade"])
    if n is not None:
        out.append((n, "수정"))
    o = p.get("oft")
    if o:
        n = shape_need(o.get("admin_shape"))
        if n is not None:
            out.append((n, "관리자"))
        if o.get("minter"):
            n = shape_need(o.get("minter_shape"))
            if n is not None:
                out.append((n, "직접 발행"))
        if o.get("delegate") and o["delegate"] != o.get("admin"):
            n = shape_need(o.get("delegate_shape"))
            if n is not None:
                out.append((n, "위임자"))
    return out


def program_unknown(p):
    """끝까지 읽지 못한 경로가 있는지(실제로는 더 적은 서명으로 쓸 수 있을 수 있음)."""
    up_unknown = upgrade_need(p["upgrade"]) is None and not p["upgrade"].startswith("없음")
    o = p.get("oft")
    admin_unknown = bool(o) and shape_need(o.get("admin_shape")) is None
    dele_unknown = bool(o) and bool(o.get("delegate")) and o["delegate"] != o.get("admin") and shape_need(o.get("delegate_shape")) is None
    return up_unknown or admin_unknown or dele_unknown


def oft_lines(p):
    """펼친 칸·자료에 쓰는 OFT 관리자 문장(체인 계정 해독 + LayerZero 공개 소스, 2026-11-21)."""
    o = p.get("oft")
    if not o:
        return []
    out = [f"이 프로그램 계정의 관리자(OFT admin): {shape_word(o.get('admin_shape'))} {short(o['admin'])}. "
           "관리자는 상대 체인 주소(peer)를 혼자 바꿀 수 있고, 그 주소에서 온 메시지에 토큰이 발행된다(LayerZero 공개 소스 기준, 해석)."]
    if o.get("layout") == "OftConfig":
        out.append(f"직접 발행(mintTo): {shape_word(o.get('minter_shape'))} {short(o['minter'])}가 바로 발행할 수 있다." if o.get("minter")
                   else "직접 발행(mintTo) 기능은 꺼져 있고 다시 켤 수 없다(Native(None)).")
    if o.get("delegate"):
        same = o["delegate"] == o.get("admin")
        out.append(f"LayerZero 엔드포인트 위임자: " + ("관리자와 같은 주소" if same else f"{shape_word(o.get('delegate_shape'))} {short(o['delegate'])}")
                   + ". 위임자는 받기 검증자(DVN)·받기 라이브러리를 혼자 바꿀 수 있어, 검증자를 자기 키로 바꾸면 스스로 메시지를 검증해 발행을 일으킬 수 있다"
                   "(LayerZero-v2 endpoint set_config·uln verify 공개 소스 기준, 해석).")
    return out


ABBR = {"MPC·HSM": "다자간 계산, 하드웨어 보안 모듈"}


def squads_min_keys(r):
    """Squads 실행에 드는 최소 키 수: 승인 기준 + (투표권자 중 제안·실행 권한이 없으면) 그 권한을 가진 구성원.
    권한 비트 Initiate=1, Vote=2, Execute=4 (Squads v4 vault_transaction_create·execute 검사)."""
    voters = [m for m in r["members"] if m["mask"] & 2]
    v_exec, v_init = any(m["mask"] & 4 for m in voters), any(m["mask"] & 1 for m in voters)
    if v_exec and v_init:
        extra = 0
    elif v_exec or v_init:
        extra = 1
    else:
        extra = 1 if any(m["mask"] & 5 == 5 for m in r["members"]) else 2
    return r["threshold"] + extra, extra


def upgrade_need(label):
    """프로그램 업그레이드 권한 표기 → 그 프로그램을 고치는 데 드는 서명 수. 모르면 None(불변 프로그램 포함)."""
    if not label:
        return None
    if label == "키 하나":
        return 1
    m = re.match(r"(?:Squads|내장 멀티시그) (\d+)/", label)
    return int(m.group(1)) if m else None


def pname(p):
    """표 이름표에 쓰는 프로그램 이름. Orb 탐색기에서 가져온 이름이면 그렇다고 붙인다."""
    if not p or not p["name"]:
        return None
    return p["name"] + (", 탐색기 표기" if "Orb" in (p.get("source") or "") else "")


def abbr(escaped):
    """이미 이스케이프된 문장 속 약어를 <abbr>로 감싼다."""
    for k, title in ABBR.items():
        escaped = escaped.replace(k, f'<abbr title="{title}">{k}</abbr>')
    return escaped


def shape(addr):
    """권한 보유 모양: label(표에 쓰는 말), need(실행에 필요한 서명 수, 모르면 None), kind, detail(펼친 칸 문장들)."""
    if not addr:
        return {"kind": "none", "label": "없음", "need": None,
                "detail": ["권한이 없다(해제했거나 처음부터 두지 않음). 없는 권한은 다시 만들 수 없다."]}
    a = AUTH[addr]
    k = a["kind"]
    if k == "burned":
        where = "시스템 프로그램 ID(1111…1111)" if addr == "11111111111111111111111111111111" else "소각용 주소"
        return {"kind": "burned", "label": "폐기 주소(사실상 없음)", "need": None,  # 실무자 검토 11: '소각'은 토큰 소각으로 읽힘
                "detail": [f"아무도 서명할 수 없는 주소({where})로 넘겨 사실상 해제됐다. 토큰 소각과는 다른 말이다."]}
    if k == "key":
        return {"kind": "key", "label": "키 하나", "need": 1,
                "detail": ["개인 키 하나로 실행된다. 그 키를 기관 보관 장치(MPC·HSM)로 지키는지는 체인에서 보이지 않는다."]}
    if k == "spl_multisig":
        m, n = a["multisig_m_of_n"].split("/")
        sig = Counter("키" if s["on_curve"] else "프로그램 주소" for s in a["multisig_signers"])
        det = [f"토큰 프로그램 내장 멀티시그. 서명자 {n}명 중 {m}명이 서명하면 실행된다.",
               "서명자: " + ", ".join(f"{k2} {v}" for k2, v in sig.items())]
        label, need = f"내장 멀티시그 {m}/{n}", int(m)
        if sig.get("프로그램 주소") and sig.get("키"):  # 실무자 검토: 1/5를 '운영 키 + 프로그램'으로 풀어 쓴다
            label += f"(키 {sig['키']}, 프로그램 {sig['프로그램 주소']})"
        sig_progs, by_prog, unknown, sq_th = [], {}, [], []
        for s in a["multisig_signers"]:
            if s["on_curve"]:
                continue
            sq = SQ.get(s["address"], {})
            if sq.get("status") == "squads_확인":
                sq_th.append(squads_min_keys(sq)[0])
                det.append(f"서명자 {short(s['address'])}는 Squads 멀티시그 금고: 투표권자 {sq['voters']}명 중 {sq['threshold']}명 승인"
                           + (f", 타임락 {sq['time_lock_sec'] // 3600}시간." if sq["time_lock_sec"] else ", 타임락 없음."))
                continue
            pr = program_of(s["address"])
            if pr:
                sig_progs.append(pr)
                by_prog.setdefault(pr["id"], [pr, []])[1].append(s["address"])
            else:
                unknown.append(s["address"])
        for pr, addrs in by_prog.values():  # 실무자 검토 15: 같은 프로그램은 한 줄로
            det.append(f"서명자 {', '.join(short(x) for x in addrs)}를 쓰는 프로그램: {pr['name'] or '이름 없음'} ({short(pr['id'])})"
                       + (f", 이름 출처 {pr['source']}" if pr["name"] else "") + f", 업그레이드 권한 {pr['upgrade']}.")
            for x in dict.fromkeys(l for a2 in addrs for l in oft_lines(program_of(a2) or {})):
                det.append(x)
        if unknown:
            det.append(f"서명자 {', '.join(short(x) for x in unknown)}: 어떤 프로그램인지 확인하지 못했다.")
        solo = []  # 혼자서 이 권한을 쓸 수 있는 서명 프로그램(1/n일 때만)
        if m == "1":
            solo = sig_progs
            if any(s["on_curve"] for s in a["multisig_signers"]):
                det.append("서명자 중 개인 키 하나의 서명만으로 실행될 수 있다.")
            elif sq_th and not sig_progs and not unknown:
                need = min(sq_th)
                label += ", 서명자 Squads 금고"
                det.append(f"서명자가 Squads 금고라, 실행에는 그 멀티시그 승인({need}명)이 필요하다.")
            else:
                need = None
                names = {pr["name"] for pr in sig_progs}
                label += (f", 서명자 {pname(sig_progs[0])}" if len(names) == 1 and None not in names and not unknown and not sq_th
                          else ", 서명자 Squads 금고·프로그램" if sq_th else ", 서명자 프로그램")
                det.append("서명자 한 명만 서명해도 실행된다. 프로그램 서명자는 그 프로그램의 규칙과 그 프로그램을 고칠 수 있는 쪽(업그레이드 권한)에 달려 있다.")
        return {"kind": "multisig", "label": label, "need": need, "detail": det, "sig_programs": sig_progs,
                "solo_programs": solo, "unknown_signers": bool(unknown and m == "1"),
                "alt_need": min(sq_th) if (m == "1" and sq_th and need is None) else None}
    if k == "pda":
        r = SQ.get(addr, {})
        if r.get("status") == "squads_확인":
            tl = r["time_lock_sec"]
            mk, extra = squads_min_keys(r)
            cfg_voter = r["config_authority"] and any(mm["key"] == r["config_authority"] and mm["vote"] for mm in r["members"])
            det = [f"Squads 멀티시그 금고. 투표권자 {r['voters']}명 중 {r['threshold']}명이 승인하고, 제안·실행 권한이 있는 구성원이 제안·실행한다(구성원 {len(r['members'])}명).",
                   (f"투표권자 중 제안이나 실행 권한이 없는 경우가 있어, 승인 {r['threshold']}명 외에 구성원 {extra}명이 더 필요하다(모두 {mk}명)." if extra else
                    "투표권자 중에 제안·실행 권한을 가진 구성원이 있다."),
                   f"타임락 {tl // 3600}시간: 승인 뒤 그만큼 지나야 실행할 수 있다." if tl else "타임락 없음: 승인 직후 실행할 수 있다.",
                   (f"구성 변경 관리자 있음({short(r['config_authority'])}, 투표권자와 같은 주소): 투표 없이 구성원을 바꿀 수 있다." if cfg_voter else
                    "구성 변경 관리자 있음: 투표 없이 구성원을 바꿀 수 있다.") if r["config_authority"] else "구성 변경 관리자 없음(자율): 구성 변경도 투표로만 한다."]
            if any(mm["vote"] and not mm["on_curve"] for mm in r["members"]):
                det.append("투표권자 중 사람 키가 아닌 프로그램 계정이 있다: 그 프로그램(예: DAO)이 실제 통제자일 수 있다.")
                for mm in r["members"]:
                    owner = LABELS.get("_squads_voters", {}).get(mm["key"])
                    if mm["vote"] and owner:
                        det.append(f"투표권자 {short(mm['key'])}의 주인 프로그램: {LABELS.get(owner, {}).get('name', '이름 없음')} ({short(owner)}, 탐색기 표기).")
            det.append(f"멀티시그 계정 {short(r['multisig'])}, 금고 주소를 다시 계산해 일치를 확인했다.")
            label = f"Squads {r['threshold']}/{r['voters']}" + (f", 타임락 {tl // 3600}시간" if tl else "")
            need = mk
            if not any(mm["vote"] and mm["on_curve"] for mm in r["members"]):
                need, label = None, label + ", 투표권자 프로그램"
            return {"kind": "squads", "label": label, "need": need, "detail": det,
                    "multisig": r["multisig"], "threshold": r["threshold"], "extra": extra, "timelock_h": tl // 3600}
        p = program_of(addr)
        if p and p["method"] == "민트 주소 자신이 권한":
            det = ["권한이 민트 주소 자신으로 설정돼 있다(프로그램 주소).",
                   f"최근 거래에서 이 주소로 서명한 프로그램: {p['name'] or '이름 없음'} ({short(p['id'])})"
                   + (f", 이름 출처: {p['source']}" if p["name"] else "") + ".",
                   f"그 프로그램의 업그레이드 권한: {p['upgrade']}."]
            if p["upgrade"] == "키 하나":
                det.append("개인 키 하나로 프로그램 동작을 바꿀 수 있다. 권한 자체는 프로그램이 쥐어도 실질 통제는 그 키에 달려 있다.")
            return {"kind": "pda", "label": "민트 주소 자신" + (f"(서명 {pname(p)})" if p["name"] else ""), "need": None,
                    "detail": det, "program": p, "solo_programs": [p]}
        if p:
            det = [f"프로그램 주소(PDA). 이 주소를 쓰는 프로그램: {p['name'] or '이름 없음'} ({short(p['id'])}).",
                   f"찾은 방법: {p['method']}" + (f", 이름 출처: {p['source']}" if p["name"] else "") + ".",
                   f"그 프로그램의 업그레이드 권한: {p['upgrade']}."]
            if p["upgrade"] == "키 하나":
                det.append("개인 키 하나로 프로그램 동작을 바꿀 수 있다. 권한 자체는 프로그램이 쥐어도 실질 통제는 그 키에 달려 있다.")
            det += oft_lines(p)
            if NOTES.get(addr):
                det.append(NOTES[addr]["line"])
            return {"kind": "pda", "label": f"프로그램 주소({pname(p)})" if p["name"] else "프로그램 주소", "need": None,
                    "detail": det, "program": p, "solo_programs": [p]}
        pr = PP["pdas"].get(addr, {})
        if pr.get("method") == "민트 주소 자신이 권한":  # 문장 감사 A1: 민트 주인(토큰 프로그램)은 서명자가 아니다
            return {"kind": "pda", "label": "민트 주소 자신", "need": None,
                    "detail": ["권한이 민트 주소 자신으로 설정돼 있다(프로그램 주소). 이 주소로 서명하는 프로그램은 확인하지 못했다."]}
        if pr.get("unstable"):
            return {"kind": "pda", "label": "프로그램 주소(판정 불확실)", "need": None,
                    "detail": ["프로그램 주소(PDA). 두 번의 서명 거래 추적(2026-11-20)에서 서명한 프로그램이 서로 달랐다. "
                               "서명 권한이 호출을 따라 다른 프로그램으로 넘어간 경우로 보여 하나로 단정하지 않았다."]}
        hits = pr.get("hits") or {}
        if hits and len(hits) > 1:
            return {"kind": "pda", "label": "프로그램 주소(판정 불확실)", "need": None,
                    "detail": [f"프로그램 주소(PDA). 최근 거래에서 서명한 프로그램이 {len(hits)}가지로 갈려 하나로 단정하지 않았다."]}
        return {"kind": "pda", "label": "프로그램 주소(확인 못 함)", "need": None,
                "detail": ["프로그램이 서명하는 주소(PDA). 어떤 프로그램인지는 아직 확인하지 못했다."]}
    return {"kind": k, "label": "프로그램 계정", "need": None, "detail": ["실행 가능한 프로그램 계정이다."]}


def role_note(role, s):
    """키 하나가 쥔 권한에 붙이는 역할별 문장."""
    if s["kind"] != "key":
        return None
    if role in ("동결", "영구 위임"):
        return "규제 대응용 동결·회수 기능으로 둔 권한일 수 있다. 발행사가 공개한 권한 사용 정책과 대조할 대상이다."
    if role == "추가 발행":
        return "발행사가 공개한 발행 정책과 대조할 대상이다."
    return "발행사가 공개한 권한 사용 정책과 대조할 대상이다."


def exchanges_text(m):
    """거래소 칸. 재감사: REZ는 업비트에도 있으나 CoinGecko 연결에서 빠졌다 → 같은 심볼이 미연결 목록에 있으면 밝힌다."""
    have = [x for x in m["exchanges"].split("+") if x]
    out = [EX_KO.get(x, x) for x in have]
    for ex in ("upbit", "bithumb"):
        if ex not in have and m["symbol"] in (COV.get(ex, {}).get("unmatched") or []):
            out.append(f"{EX_KO[ex]}(같은 심볼, CoinGecko 미연결)")
    return ", ".join(out)


def effective(shapes):
    """살아 있는 권한 중 가장 적은 서명 경로.
    eff: 서명 수(바로 실행 + 프로그램 수정 경로), via: 수정 경로가 더 적은지, rules_only: 수정 불가 프로그램만 남았는지,
    upgrade_key: 혼자 권한을 쓰는 프로그램을 키 하나가 고칠 수 있는지 (실무자 검토 1, 문장 감사 A11)."""
    live = [s for _, _, s in shapes if s["kind"] not in ("none", "burned")]
    direct = [s["need"] for s in live if s["need"] is not None] + [s["alt_need"] for s in live if s.get("alt_need")]
    w = min(direct) if direct else None
    paths, unresolved, immut = [], False, 0
    for s in live:
        if s["need"] is not None:
            continue
        progs = s.get("solo_programs") or []
        if not progs or s.get("unknown_signers"):
            unresolved = True
        for pr in progs:
            ps = program_paths(pr)
            paths += ps
            if program_unknown(pr):
                unresolved = True
            elif not ps and pr["upgrade"].startswith("없음"):
                immut += 1
    via = min(n for n, _ in paths) if paths else None
    eff = min(x for x in (w, via) if x is not None) if (w is not None or via is not None) else None
    is_via = via is not None and (w is None or via < w)
    tied = list(dict.fromkeys(k for n, k in sorted(paths, key=lambda x: ["직접 발행", "관리자", "위임자", "수정"].index(x[1])) if n == via)) if is_via else []
    kinds = "직접 발행" if "직접 발행" in tied else "·".join(tied)  # 직접 발행이 있으면 그것만(가장 직접적인 경로)
    return {"live": bool(live), "weakest": min([s["need"] for s in live if s["need"] is not None], default=None),
            "eff": eff, "via": is_via, "via_kind": kinds, "partial": eff is not None and eff > 1 and unresolved,
            "rules_only": eff is None and immut > 0 and not unresolved,
            "upgrade_key": any(pr["upgrade"] == "키 하나" or (pr.get("oft") and "key" in ((pr["oft"].get("admin_shape") or {}).get("kind"),
                                                                                      (pr["oft"].get("delegate_shape") or {}).get("kind")))
                               for s in live if s["need"] is None for pr in s.get("solo_programs") or [])}


def hook_label(m):
    """전송 훅이 꺼져 있을 때 누가 켤 수 있는지(문장 감사 A16)."""
    a = m.get("ext.transferHook.authority")
    if not a:
        return "전송 훅(꺼짐, 켤 권한 없음)"
    k = shape(a)["kind"]
    return {"key": "전송 훅(꺼짐, 키 하나가 켤 수 있음)", "multisig": "전송 훅(꺼짐, 멀티시그가 켤 수 있음)",
            "squads": "전송 훅(꺼짐, 멀티시그가 켤 수 있음)"}.get(k, "전송 훅(꺼짐, 켜는 권한은 프로그램이 쥠)")


def token_rows():
    rows = []
    for m in MINTS:
        native = m.get("native_solana") == "True"
        auths = [("추가 발행", m.get("mintAuthority")), ("동결", m.get("freezeAuthority"))]
        auths += [(ko, m.get(k)) for k, ko in EXT_AUTH.items() if m.get(k)]
        shapes = [(ko, addr, shape(addr)) for ko, addr in auths]
        ef = effective(shapes)
        exts = [x for x in (m.get("extensions") or "").split("|") if x in EXT_KO]
        ext_lab = [hook_label(m) if x == "transferHook" and not m.get("ext.transferHook.programId") else EXT_KO[x] for x in exts]
        mapped = MAPPING.get(m["mint"], {})
        rows.append({"m": m, "native": native, "shapes": shapes, **ef,
                     "ext": ext_lab, "verified": mapped.get("symbol_match") == "True",
                     "onchain_symbol": mapped.get("onchain_symbol") or ""})
    # 서명 수 적은 순(수정 경로 포함). 위험 순위가 아니라는 말을 표 밑에 둔다.
    order = lambda r: (0 if r["live"] else 1, r["eff"] if r["eff"] is not None else (50 if r["live"] else 99), r["m"]["symbol"])
    return sorted(rows, key=order)


def need_cell(r):
    if not r["live"]:
        return '<span class="quiet">없음</span>'
    if r["eff"] is None:
        if r["rules_only"]:
            return '<span class="need">프로그램 규칙</span><span class="d-line">수정 불가 프로그램</span>'
        return '<span>미확인</span>'
    cls = "need need-1" if r["eff"] == 1 else "need"
    sub_ = (f'<span class="d-line">프로그램 {r["via_kind"]} 경로</span>' if r["via"] else "") + (
        '<span class="d-line">일부 경로 미확인</span>' if r.get("partial") else "")
    return f'<span class="{cls}">{r["eff"]}명</span>{sub_}'


def auth_cell(s):
    cls = {"none": "quiet", "burned": "quiet"}.get(s["kind"], "")
    return f'<span class="{cls}">{e(s["label"])}</span>' if cls else e(s["label"])


PROGRAM_WATCH_SINCE = "2026-11-27 23:05"  # 프로그램 업그레이드 권한·배포 슬롯을 기준 상태에 처음 넣은 비교


def token_programs(r):
    """이 토큰의 권한(또는 서명자) 프로그램 주소를 쓰는 것으로 판정된 프로그램 id(program_of 기준)."""
    out = set()
    for _, a, s in r["shapes"]:
        for p in ([s["program"]] if s.get("program") else []) + (s.get("sig_programs") or []):
            if p and p.get("id"):
                out.add(p["id"])
    return sorted(out)


def upgradable(pid):
    return ((PP["programs"].get(pid) or {}).get("upgrade") or {}).get("kind") not in (None, "none")


def unwatched_squads(r):
    """이 토큰의 권한(또는 서명자)인 Squads와, 권한을 쥔 프로그램의 업그레이드 권한 Squads 중 감시 기준 상태(monitor_state.json)에 없는 것."""
    base = set((STATE.get("squads") or {}).keys())
    ms = set()
    for _, a, s in r["shapes"]:
        if s.get("multisig"):
            ms.add(s["multisig"])
        if s["kind"] == "multisig" and a in AUTH:
            ms |= {SQ[x["address"]]["multisig"] for x in AUTH[a]["multisig_signers"]
                   if SQ.get(x["address"], {}).get("status") == "squads_확인"}
    for pid in token_programs(r):
        up = (PP["programs"].get(pid) or {}).get("upgrade") or {}
        if up.get("kind") == "squads" and up.get("multisig"):
            ms.add(up["multisig"])
    return sorted(ms - base)


def watch_scope(r, mainnet=True):
    """토큰별 감시 범위 문장(대시보드 제4조④ 칸·검토 자료 공통)."""
    t = "감시 대상은 권한 주소와 (있으면) 그 멀티시그의 승인 기준이다."
    if not mainnet:
        return t
    progs = token_programs(r)
    up = [p for p in progs if upgradable(p)]
    watched = [p for p in up if p in (STATE.get("programs") or {})]
    if watched:
        t += (f" 권한을 쥔 프로그램{'' if len(watched) == 1 else ' ' + str(len(watched)) + '개'}의 업그레이드 권한 주소와 다시 배포(배포 슬롯 변화)도 감시한다"
              f"({PROGRAM_WATCH_SINCE} 비교부터). 바뀐 코드의 내용은 비교하지 않는다. 브릿지 프로그램이면 관리 설정(관리자·상대 체인 주소 등)을 따로 감시한다(2026-11-30부터).")
    if len(watched) < len(up):
        t += " 권한을 쥔 프로그램 일부는 아직 감시 기준 상태가 없어 다음 비교부터 감시한다."
    if progs and not up:
        t += " 권한을 쥔 프로그램은 업그레이드 권한이 없어(고칠 수 없음) 따로 감시하지 않는다."
    if unwatched_squads(r):
        t += " 이 토큰과 관련된 Squads 멀티시그 일부는 아직 감시 기준 상태가 없어 다음 비교부터 감시한다."
    return t


def via_phrase(kind, n):
    """경로 종류별 문장(대시보드·자료 공통)."""
    if kind == "직접 발행":
        return f"그 프로그램에서 {n}명 서명으로 바로 발행할 수 있음(프로그램 직접 발행 경로)"
    if kind == "관리자":
        return f"그 프로그램의 관리자({n}명)가 발행을 일으키는 상대 체인 주소를 바꿀 수 있음(프로그램 관리자 경로, 해석)"
    if kind == "위임자":
        return f"그 프로그램의 엔드포인트 위임자({n}명)가 받기 검증자를 바꿔 발행을 일으킬 수 있음(프로그램 위임자 경로, 해석)"
    if kind == "수정":
        return f"그 프로그램을 {n}명 서명으로 고칠 수 있음(프로그램 수정 경로)"
    return f"그 프로그램을 {n}명 서명으로 고치거나 관리할 수 있음(프로그램 {kind} 경로" + (", 관리자·위임자 경로는 해석" if ("관리자" in kind or "위임자" in kind) else "") + ")"


def daxa_ac_line(r):
    """제4조②13 칸: 토큰별 한 줄(실무자 검토 9)."""
    if not r["live"]:
        return "살아 있는 권한 없음"
    live = [(ko, s) for ko, _, s in r["shapes"] if s["kind"] not in ("none", "burned")]
    if r["eff"] is None:
        roles = "·".join(ko for ko, s in live if s["need"] is None)
        return (f"{roles} 권한은 수정할 수 없는 프로그램의 규칙에 달림" if r["rules_only"]
                else f"{roles} 권한을 쥔 쪽의 서명 수를 끝까지 확인하지 못함")
    if r["via"]:
        roles = "·".join(ko for ko, s in live if s["need"] is None)
        return f"{roles} 권한: " + via_phrase(r["via_kind"], r["eff"])
    hit = [(ko, s) for ko, s in live if s["need"] == r["eff"]]
    roles = "·".join(ko for ko, _ in hit)
    sq = next((s for _, s in hit if s["kind"] == "squads"), None)
    if sq:  # 재감사: 타임락이 있으면 '바로'가 아니다, 제안·실행 구성원도 센다
        return (f"{roles} 권한이 Squads 승인 {sq['threshold']}명" + (f"과 제안·실행 구성원 {sq['extra']}명(모두 {r['eff']}명)" if sq["extra"] else "")
                + (f"으로, 승인 뒤 {sq['timelock_h']}시간 타임락을 거쳐 실행됨" if sq["timelock_h"] else "으로 실행됨"))
    if roles:
        return f"{roles} 권한이 {r['eff']}명 서명으로 바로 실행됨"
    roles = "·".join(ko for ko, s in live if s.get("alt_need") == r["eff"])
    return f"{roles} 권한이 서명자인 Squads 금고의 승인(모두 {r['eff']}명)으로 실행됨" + (", 다른 서명자 경로는 미확인" if r.get("partial") else "")


def detail_html(r):
    m = r["m"]
    parts = [f'<p class="d-mint">민트 <a href="{EXPLORER.format(m["mint"])}">{e(m["mint"])}</a>'
             f'{" (" + e(m["program"]) + ")" if m.get("program") else ""}</p>']
    if not r["verified"]:
        parts.append(f'<p class="note">체인에 저장된 심볼({e(r["onchain_symbol"]) or "없음"})로 매핑을 확인하지 못했다.</p>')
    parts.append('<dl class="d-list">')
    seen = {}
    for ko, addr, s in r["shapes"]:
        link = f' <a href="{EXPLORER.format(addr)}">{short(addr)}</a>' if addr else ""
        if addr and addr in seen:  # 실무자 검토 15: 같은 주소의 같은 설명을 되풀이하지 않는다
            body = f'<span class="d-line">{e(seen[addr])} 권한과 같은 주소</span>'
        else:
            body = "".join(f"<span class=\"d-line\">{abbr(e(x))}</span>" for x in s["detail"] + [role_note(ko, s)] if x)
            if addr:
                seen[addr] = ko
        parts.append(f"<dt>{e(ko)} 권한</dt><dd><strong>{e(s['label'])}</strong>{link}{body}</dd>")
    parts.append("</dl>")
    live = r["live"]
    parts.append('<dl class="d-daxa"><dt>DAXA 모범사례 제4조②13 접근통제권</dt><dd>' + e(daxa_ac_line(r)) + "</dd>"
                 "<dt>제4조④ 통제권 이전·추가</dt><dd>"
                 + ("조문 요지: 관리계정 통제권 이전·추가 등으로 동일성을 잃을 우려가 있으면 인지 시점에 지체없이 거래지원 심사 개시(6쪽). "
                    + watch_scope(r) if live else "살아 있는 권한 없음") + "</dd>"
                 "<dt>제11조 유지심사</dt><dd>"
                 + ("분기 유지심사 자료 중 권한 현황 부분" if r["native"] else
                    "CoinGecko 기본 체인이 솔라나가 아니다. 이 솔라나판이 발행·운영 주체가 제공한 연동판인지, 거래소가 솔라나 입출금을 지원하는지는 확인하지 않았다.")
                 + "</dd></dl>")
    rep = token_report_name(m["symbol"], m["mint"])
    if (REPORTS / rep).exists():
        parts.append(f'<p class="d-report"><a href="reports/{rep}">유지심사 참고 자료(A4) 열기</a></p>')
    return "".join(parts)


def ledger(rows):
    out = []
    for r in rows:
        m = r["m"]
        sid = "d-" + m["mint"][:10]
        ex = exchanges_text(m)
        q = f'{m["symbol"]} {m.get("korean_name") or ""} {m["name"]}'.lower()
        ms = {ko: s for ko, _, s in r["shapes"]}
        out.append(
            f'<tr class="row" data-scope="{"native" if r["native"] else "bridged"}" data-live="{int(r["live"])}" data-q="{e(q)}">'
            f'<th scope="row" class="ticker-cell"><button type="button" class="expander ticker-btn" aria-expanded="true" aria-controls="{sid}">'
            f'<span class="ticker">{e(m["symbol"])}</span><span class="kname">{e(m.get("korean_name") or m["name"])}</span></button></th>'
            f'<td class="need-col">{need_cell(r)}</td>'
            f"<td class=\"ex\">{e(ex)}</td><td>{auth_cell(ms['추가 발행'])}</td><td>{auth_cell(ms['동결'])}</td>"
            f'<td>{e(", ".join(r["ext"])) if r["ext"] else "<span class=quiet>없음</span>"}</td></tr>'
            f'<tr class="detail" id="{sid}" data-for="{sid}"><td colspan="6">{detail_html(r)}</td></tr>')
    return "\n".join(out)


def stats(rows):
    """숫자 상자 4개. CoinGecko 기본 체인이 솔라나인 토큰 기준(문장 감사 A11, 실무자 검토 1·13)."""
    nat = [r for r in rows if r["native"]]
    mint_live = sum(1 for r in nat if r["shapes"][0][2]["kind"] not in ("none", "burned"))
    frz_live = sum(1 for r in nat if r["shapes"][1][2]["kind"] not in ("none", "burned"))
    weak1 = [r for r in nat if r["weakest"] == 1]
    upk = [r for r in nat if r["upgrade_key"]]
    items = [(mint_live, "추가 발행 권한이 살아 있음", ""), (frz_live, "동결 권한이 살아 있음", ""),
             (len(weak1), "개인 키 하나의 서명으로 바로 실행되는 권한이 있음", ", ".join(r["m"]["symbol"] for r in weak1)),
             (len(upk), "권한을 혼자 쥔 프로그램을 개인 키 하나가 고치거나 관리할 수 있음", ", ".join(r["m"]["symbol"] for r in upk))]
    return "".join(f'<div class="stat"><dt>{e(lab)}' + (f'<span class="d-line">{e(who)}</span>' if who else "")
                   + f'</dt><dd class="num">{v}</dd></div>' for v, lab, who in items), len(nat)


def bridge_rule_text():
    """방법 탭 「공급 증가 기준」의 브릿지 문장. 건수는 bridge_mints.json에서 센다."""
    if not BRIDGE_MINTS:
        return ""
    by = Counter(v["label"] for v in BRIDGE_MINTS.values())
    excl = [x["symbol"] for x in BRIDGE.get("not_bridge_or_unknown", []) if "minter" in x["why"]]
    return (f"발행 권한이 브릿지 프로그램 주소로 확인된 토큰 {len(BRIDGE_MINTS)}개("
            + "·".join(f"{k} {n}" for k, n in by.most_common()) + ")는 다른 체인에서 넘어올 때마다 공급이 늘어 등급을 한 단계 낮춘다: "
            f"비교 1회에 1% 이상 중간(알림은 보내고 검토 자료는 만들지 않음), 10% 이상 높음(출처가 바로 확인되면 중간, {BRIDGE_SINCE}부터). "
            "판정은 체인 값과 공개 원문이 둘 다 맞을 때만 했다(Wormhole 토큰 브릿지는 공식 프로그램 주소, LayerZero는 공식 엔드포인트 주소, "
            "NTT·CCIP는 주소 파생 규칙과 계정 구조; identify_bridges.py, "
            f"{BRIDGE.get('checked_at', '')[:16].replace('T', ' ')} 확인). 발행 권한이 그사이 바뀌면 이 기준을 쓰지 않는다. "
            + (f"OFT 직접 발행 주소가 따로 있는 {'·'.join(excl)}는 브릿지 물량인지 가릴 수 없어 넣지 않았다. " if excl else "")
            + "deBridge는 프로그램 주소는 공식 SDK에 있으나 발행 권한 주소 규칙을 공개 원문으로 확인하지 못해 넣지 않았다. "
            "브릿지 취약점으로 담보 없이 발행된 사례가 있어 알림은 끄지 않는다. "
            "공급이 늘면 그 구간의 발행 거래를 찾아 공개 브릿지 조회 서비스(LayerZero Scan, Wormholescan, 공식 CCIP API)로 상대 체인 출처를 확인한다"
            f"({BRIDGE_SINCE}부터). 발행 거래가 모두 확인되고 합계가 증가분 이상이면 '출처 확인'(중간), 아니면 다음 비교마다 다시 조회하고 "
            "30분이 지나도 확인되지 않으면 높음으로 알린다(CCIP API는 2026-11-30 검토 뒤 연결). "
            "조회 서비스가 보여 주는 상대 체인 거래를 그 체인에서 직접 다시 읽지는 않았다.")


# ---------------- 제안 영향 미리보기(2026-12-01) ----------------
# 대기 중인 Squads 제안이 실행되면 토큰별 최소 서명이 어떻게 바뀌는지 계산한다. 지금 권한 지도(SQ·PP·OFT2·MINTS·AUTH)의
# 사본에 제안 내용(read_proposals.effects)을 적용하고 token_rows()를 다시 돌려 앞뒤를 비교한다. 체인은 다시 읽지 않는다.

@contextlib.contextmanager
def _patched():
    """권한 지도 전역 값을 잠시 바꿨다가 그대로 되돌린다."""
    saved = copy.deepcopy((SQ, PP, OFT2, MINTS, AUTH))
    try:
        yield
    finally:
        for live, old in zip((SQ, PP, OFT2, AUTH), (saved[0], saved[1], saved[2], saved[4])):
            live.clear()
            live.update(old)
        MINTS[:] = saved[3]


def _squads_after(r, acts):
    """SQ 항목(Squads 금고) 사본에 구성 변경을 적용한다. Squads v4 권한 비트 Initiate=1, Vote=2, Execute=4."""
    r = copy.deepcopy(r)
    for a in acts:
        if a["op"] == "add":
            r["members"] = [m for m in r["members"] if m["key"] != a["member"]] + [
                {"key": a["member"], "mask": a["mask"], "vote": bool(a["mask"] & 2), "on_curve": _ra.on_curve(a["member"])}]
        elif a["op"] == "remove":
            r["members"] = [m for m in r["members"] if m["key"] != a["member"]]
        elif a["op"] == "threshold":
            r["threshold"] = a["value"]
        elif a["op"] == "timelock":
            r["time_lock_sec"] = a["value"]
    r["voters"] = sum(1 for m in r["members"] if m["mask"] & 2)
    return r


def _squads_now(ms):
    """멀티시그의 지금 구성(SQ 금고 항목, 없으면 감시 기준 상태 STATE['squads']). 모르면 None."""
    r = next((v for v in SQ.values() if v.get("status") == "squads_확인" and v.get("multisig") == ms), None)
    if r:
        return r
    s = (STATE.get("squads") or {}).get(ms)
    if not s:
        return None
    mem = [{"key": k, "mask": int(mk), "vote": bool(int(mk) & 2), "on_curve": _ra.on_curve(k)} for k, mk in s.get("members") or []]
    return {"status": "squads_확인", "multisig": ms, "threshold": s["threshold"], "time_lock_sec": s.get("time_lock_sec") or 0,
            "members": mem, "voters": sum(1 for m in mem if m["vote"]), "config_authority": s.get("config_authority")}


def _sq_label(r):
    tl = r.get("time_lock_sec") or 0
    return f"Squads {r['threshold']}/{r['voters']}" + (f", 타임락 {tl // 3600}시간" if tl >= 3600 else "")


def _holder_shape(addr):
    """새 보유자 주소 → OFT 관리자·위임자 모양(oft_paths와 같은 꼴). 모르면 None."""
    if not addr:
        return None
    if _ra.on_curve(addr):
        return {"kind": "key"}
    r = SQ.get(addr, {})
    if r.get("status") == "squads_확인":
        return {"kind": "squads", "threshold": r["threshold"], "voters": r["voters"], "time_lock": r["time_lock_sec"], "multisig": r["multisig"]}
    return None


def _apply_effect(ef):
    """제안 내용 하나를 전역 사본에 적용한다. 돌려줌: 미리보기 메모(확정할 수 없는 점)."""
    notes = []
    if ef["t"] == "squads":
        ms = ef["multisig"]
        cur = _squads_now(ms)
        new = _squads_after(cur, ef["actions"]) if cur else None
        for k, r in list(SQ.items()):
            if r.get("status") == "squads_확인" and r.get("multisig") == ms:
                SQ[k] = _squads_after(r, ef["actions"])
        for pid, meta in PP["programs"].items():
            up = meta.get("upgrade") or {}
            if up.get("multisig") == ms and new:
                up["label"] = _sq_label(new)
        for o in OFT2.values():
            for f in ("admin_shape", "minter_shape", "delegate_shape"):
                sh = o.get(f)
                if sh and sh.get("kind") == "squads" and sh.get("multisig") == ms and new:
                    sh.update(threshold=new["threshold"], voters=new["voters"], time_lock=new["time_lock_sec"])
        if not new:
            notes.append("이 멀티시그의 구성원 정보가 권한 지도에 없어 구성 변경은 반영하지 못했다")
    elif ef["t"] == "mint_auth":
        for m in MINTS:
            if m["mint"] == ef["mint"]:
                m[ef["field"]] = ef["new"]
        new = ef["new"]
        if new and new not in AUTH:
            if _ra.on_curve(new):
                AUTH[new] = {"kind": "key"}
            else:
                AUTH[new] = {"kind": "pda"}  # Squads 금고면 shape()가 SQ로 풀고, 아니면 '확인 못 함'이 된다
                if SQ.get(new, {}).get("status") != "squads_확인":
                    notes.append(f"새 보유자 {short(new)}는 권한 지도에 없는 주소라 실행 뒤 다시 읽어야 확정된다")
    elif ef["t"] == "upgrade_auth":
        import read_proposals as rp
        for pid, meta in PP["programs"].items():
            if rp.programdata_of(pid) == ef["programdata"]:
                sh = _holder_shape(ef["new"])
                meta["upgrade"] = ({"kind": "none", "label": "없음(불변 프로그램)"} if not ef["new"] else
                                   {"kind": "key", "label": "키 하나"} if sh and sh["kind"] == "key" else
                                   {"kind": "squads", "label": f"Squads {sh['threshold']}/{sh['voters']}", "multisig": sh["multisig"]} if sh else
                                   {"kind": "unknown", "label": "확인 못 함"})
                if ef["new"] and not sh:
                    notes.append(f"새 업그레이드 권한 {short(ef['new'])}의 모양은 실행 뒤 다시 읽어야 확정된다")
    elif ef["t"] == "lz_delegate":
        o = OFT2.get(ef["oapp"])
        if ef.get("acct_ok") is False:
            notes.append("위임자 변경 명령의 계정 목록이 LayerZero 엔드포인트가 받는 순서와 달라 이대로 실행하면 거래 전체가 실패한다")
        if o and ef.get("via") == "set_oft_config" and o.get("layout") != "OFTStore":  # OftConfig 형식은 설정 번호가 달라 반영하지 않는다
            notes.append(f"OFT 설정 계정 {short(ef['oapp'])}가 OFTStore 형식이 아니어서 위임자 변경을 반영하지 못했다")
        elif o:
            o["delegate"], o["delegate_shape"] = ef["new"], _holder_shape(ef["new"])
            if not o["delegate_shape"]:
                notes.append(f"새 위임자 {short(ef['new'])}의 모양은 실행 뒤 다시 읽어야 확정된다")
    elif ef["t"] == "oft_admin":  # OFT 관리자 변경(set_oft_config Admin). OFTStore 형식만 반영한다
        o = OFT2.get(ef["store"])
        if o and o.get("layout") == "OFTStore":
            o["admin"], o["admin_shape"] = ef["new"], _holder_shape(ef["new"])
            if not o["admin_shape"]:
                notes.append(f"새 OFT 관리자 {short(ef['new'])}의 모양은 실행 뒤 다시 읽어야 확정된다")
        else:
            notes.append(f"OFT 설정 계정 {short(ef['store'])}가 OFTStore 형식이 아니어서 관리자 변경을 반영하지 못했다")
    elif ef["t"] == "lz_recv_uln":  # 받기 검증자 수(최소 서명과는 따로 적는다, KelpDAO 2026-04: 필수 DVN 1곳)
        who = "·".join((OFT2.get(ef["oapp"]) or {}).get("tokens") or []) or f"{ef['oapp'][:4]}…"
        where = ef.get("chain") or f"eid {ef['eid']}"
        n = ef.get("need")
        notes.append(f"{who} {where} 받기 검증자 일부를 LayerZero 기본 설정에 맡김" if n is None else
                     f"{who} {where} 받기 검증자 필요 {n}곳" + (": 검증자 한 곳만 속이면 통과하는 설정" if n <= 1 else ""))
    return notes


def proposal_impact(ms, effects):
    """대기 제안이 실행되면 바뀌는 토큰별 최소 서명. 돌려줌: ([{symbol, mint, before, after}], 메모).
    대상: 최소 서명이 바뀌는 토큰 + 이 멀티시그가 최소 서명 경로에 있는 토큰 + 제안이 직접 건드리는 민트."""
    if not effects:
        return [], []
    key = lambda rows: {r["m"]["mint"]: r for r in rows}
    base = key(token_rows())
    related = {ef["mint"] for ef in effects if ef["t"] == "mint_auth"}
    with _patched():  # 이 멀티시그 승인 기준을 아주 크게 올려 보면 최소 서명이 바뀌는 토큰 = 이 멀티시그가 경로에 있는 토큰
        _apply_effect({"t": "squads", "multisig": ms, "actions": [{"op": "threshold", "value": 99}]})
        related |= {m for m, r in key(token_rows()).items() if r["eff"] != base[m]["eff"]}
    notes = []
    for ef in effects:  # 구성 변경이면 앞뒤 구성을 먼저 적는다(최소 서명이 그대로여도 무엇이 바뀌는지 보이게)
        if ef["t"] == "squads" and _squads_now(ef["multisig"]):
            b = _squads_now(ef["multisig"])
            a = _squads_after(b, ef["actions"])
            if _sq_label(a) != _sq_label(b):
                notes.append(f"구성 {_sq_label(b)} → {_sq_label(a)}")
    with _patched():
        for ef in effects:
            notes += _apply_effect(ef)
        after = key(token_rows())
    out = [{"symbol": b["m"]["symbol"], "mint": m, "before": b["eff"], "after": after[m]["eff"],
            "partial": after[m]["partial"] or b["partial"]}
           for m, b in base.items() if m in related or after[m]["eff"] != b["eff"]]
    if not out and any(ef["t"] != "lz_recv_uln" for ef in effects):
        notes.append("최소 서명이 바뀌는 토큰 없음")
    return sorted(out, key=lambda x: x["symbol"]), list(dict.fromkeys(notes))


def unmatched_sol_same(cov, in_table):
    """거래소 종목 중 CoinGecko에 연결하지 못했지만, CoinGecko 목록에 같은 심볼로 솔라나 주소가 있는 심볼.
    공개본에는 CoinGecko 원자료가 없어 내보낼 때 만든 목록(data/unmatched_sol_same.json)을 쓴다(없으면 멈춤)."""
    if not (DATA / "cg_coins_list.json").exists():
        p = DATA / "unmatched_sol_same.json"
        if not p.exists():
            raise FileNotFoundError("data/cg_coins_list.json 또는 data/unmatched_sol_same.json이 필요하다")
        return json.loads(p.read_text(encoding="utf-8"))["symbols"]
    cg = load("cg_coins_list.json", [])
    return sorted({sym for ex in ("upbit", "bithumb") for sym in (cov.get(ex, {}).get("unmatched") or [])
                   if sym not in in_table and any(c["symbol"].upper() == sym.upper() and (c.get("platforms") or {}).get("solana") for c in cg)})


def set_live_tokens(tokens):
    """권한 지도에 없는 토큰(devnet 시연 토큰)을 미리보기 대상으로 넣는다. tokens: report.read_live를 거친 목록(t["auth"]가 있음).
    같은 민트가 이미 있으면 바꿔 넣는다. 보유자 분류(AUTH)와 Squads 금고(SQ)는 read_live가 채운다."""
    back = {"추가 발행": "mintAuthority", "동결": "freezeAuthority", **{v: k for k, v in EXT_AUTH.items()}}
    mints = {t["mint"] for t in tokens}
    MINTS[:] = [m for m in MINTS if m["mint"] not in mints]
    for t in tokens:
        MINTS.append({"mint": t["mint"], "symbol": t["symbol"], "native_solana": "True", "exchanges": "",
                      **{back[k]: v for k, v in (t.get("auth") or {}).items() if k in back and v}})


def will_fail(effects, it=None):
    """상태가 바뀌어도 이대로는 실행되지 않는 제안인지: set_oft_config 위임자 변경의 계정 순서가 틀림, 무효 제안,
    Squads 실행 검사 거부(read_proposals.blockers, 2026-12-01). Squads 금고 거래는 한 번에 실행되므로 명령 하나가 실패하면 나머지도
    바뀌지 않는다. 이때는 치명으로 올리지 않는다. 모의 실행 실패는 지금 체인 상태 기준이라 여기 넣지 않는다."""
    import read_proposals as rp
    return any(ef.get("acct_ok") is False for ef in effects or []) or bool(it and rp.blockers(it))


def preview_critical(effects, rows, it=None):
    """미리보기로 치명인지(사전 경보와 대시보드 등급 칸이 같은 기준을 쓴다): 최소 서명이 2명 이상에서 1명으로 줄거나
    받기 검증자가 1곳이 된다. 이대로 실행하면 실패하는 제안(will_fail)은 올리지 않는다."""
    if will_fail(effects, it):
        return False
    return (any(ef["t"] == "lz_recv_uln" and ef.get("need") is not None and ef["need"] <= 1 for ef in effects or [])
            or any(r["after"] == 1 and r["before"] is not None and r["before"] > 1 for r in rows))


def impact_text(rows, notes=(), fails=False):
    """미리보기 한 줄. 예: 「실행되면 최소 서명 ORCA 6명 → 5명 (구성 Squads 5/9 → 5/10)」.
    rows가 비면 메모만 적는다(최소 서명 경로 밖의 변경, 받기 검증자 수).
    fails: 이대로 실행하면 실패하는 제안(will_fail)이면 「내용대로라면」으로 시작한다(실패 이유는 메모에 있음)."""
    tail = "" if not notes else " (" + "; ".join(notes) + ")"
    head = "내용대로라면 " if fails else "실행되면 "
    if not rows:
        return (head + "; ".join(notes)) if notes else ""
    fmt = lambda v: "확인 못 함" if v is None else f"{v}명"
    parts = [f"{x['symbol']} {fmt(x['before'])} → {fmt(x['after'])}" if x["before"] != x["after"] else f"{x['symbol']} {fmt(x['before'])} 그대로"
             for x in rows]
    return head + "최소 서명 " + ", ".join(parts) + tail


def css_version():
    """스타일 파일 내용으로 만든 짧은 판 번호(2026-12-02). 스타일을 바꾸면 주소가 바뀌어 브라우저가 옛 사본을 쓰지 않는다."""
    import hashlib
    h = hashlib.sha256()
    for n in ("app.css", "tokens.css", "base.css"):
        f = HERE.parent / "대시보드" / n
        h.update(f.read_bytes().replace(b"\r\n", b"\n") if f.exists() else b"")  # 줄바꿈(Windows·리눅스)과 상관없이 같은 값
    return h.hexdigest()[:10]


def live_status_text(status=None, state=None):
    """「처음 보는 분께」 상자의 감시 상태 한 줄(2026-12-02). 상태 파일이 같은 비교에서 나온 것(비교 시각과 20분 안)일 때만 쓴다.
    없으면 저장된 화면이라고 적고 라이브 주소를 붙인다."""
    status = STATUS if status is None else status
    state = STATE if state is None else state
    try:
        at, taken = datetime.fromisoformat(status["at"]), datetime.fromisoformat(state["taken_at"])
        fresh = abs((at - taken).total_seconds()) <= 1200
    except (TypeError, KeyError, ValueError):
        fresh = False
    if not fresh:
        return f"이 화면은 저장된 화면이다. 서버가 5분마다 감시해 10분마다 다시 만드는 화면은 {LIVE_URL} 에 있다."
    parts = [f"감시: 메인넷을 {max(1, round(status['interval_sec'] / 60))}분마다 비교"]
    parts.append("마지막 비교 " + ("성공" if status.get("ok", True) else "실패(다음 주기에 다시 시도)"))
    ws = status.get("ws")
    if ws:
        parts.append(f"실시간 구독 {ws['ok']}/{ws['total']}개 연결(그 시각), 최근 1시간 다시 연결 {ws['drops_1h']}번")
    if status.get("started"):
        parts.append(datetime.fromisoformat(status["started"]).strftime("%m-%d %H:%M") + "부터 계속 실행")
    return " · ".join(parts)


def proposals_table():
    """마지막 비교 때 진행 중이던 Squads 제안 가운데 권한·발행·프로그램·구성 변경(중간 이상). (표 HTML, 건수)."""
    import monitor as mo
    import read_proposals as rp
    props = STATE.get("proposals") or {}
    if not props:
        return None, 0
    w = mo.build_watchlist()
    labels = mo.holder_labels(w)
    th = {m: (v or {}).get("threshold") for m, v in (STATE.get("squads") or {}).items()}
    taken = datetime.fromisoformat(STATE["taken_at"]).timestamp() if STATE.get("taken_at") else 0
    rows = []
    for ms, c in props.items():
        for i, it in c["items"].items():
            if it["status"] not in rp.PENDING or it["level"] not in ("치명", "높음", "중간"):
                continue
            ts = it.get("status_ts") or 0
            old = taken - ts > mo.PRE_FRESH_DAYS * 86400
            since = datetime.fromtimestamp(ts).strftime("%Y-%m-%d") if ts else "시각 없음"
            who = labels.get(w["vault_of"].get(ms), ms[:8])
            imp = proposal_impact(ms, it.get("effects") or [])
            imp_txt = impact_text(imp[0], imp[1] + rp.blockers(it), fails=will_fail(it.get("effects"), it))
            # 미리보기가 치명이면 사전 경보와 같게 등급 칸도 치명으로 보인다(2026-12-01)
            lvl = "치명" if preview_critical(it.get("effects"), imp[0], it) else it["level"]
            ex_txt = rp.exec_note(it, len(rp.invalidated_by(c["items"], i)))  # 모의 실행·Squads 실행 검사·무효로 만드는 제안 수
            rows.append((ts, f'<tr><td>{e(who)}<span class="d-line"><a href="{EXPLORER.format(ms)}">{short(ms)}</a></span></td>'
                             f'<td class="num">#{e(i)}</td><td><span class="sev {SEV_CLASS[lvl]}">{e(lvl)}</span></td>'
                             f'<td>{e(rp.STATUS_KO.get(it["status"], it["status"]))}<span class="d-line">승인 {it["approved"]}'
                             + (f"/{th[ms]}" if th.get(ms) else "") + (f' · 거부 {it["rejected"]}' if it.get("rejected") else "") + '</span></td>'
                             f'<td>{"<br>".join(e(x) for x in it["lines"][:4])}'
                             + (f'<span class="d-line"><strong>{e(imp_txt)}</strong></span>' if imp_txt else "")
                             + (f'<span class="d-line">{e(ex_txt)}</span>' if ex_txt else "") + '</td>'
                             f'<td class="num nowrap">{e(since)}' + ('<span class="d-line quiet">30일 넘음</span>' if old else "") + "</td></tr>"))
    if not rows:
        return None, 0
    rows.sort(key=lambda x: -x[0])
    return ('<table class="events"><thead><tr><th scope="col">권한을 쥔 멀티시그</th><th scope="col">제안</th><th scope="col">등급</th>'
            '<th scope="col">상태</th><th scope="col">실행되면</th><th scope="col">상태 시각</th></tr></thead><tbody>'
            + "".join(r for _, r in rows) + "</tbody></table>"), len(rows)


RT_TEST = ("devnet 시험(2026-11-30, 알림 끔). 감시가 바뀐 상태를 읽어 사건을 찍은 시각까지: 제안 2초, 승인 3초, 실행 뒤 권한 변화 4초, "
           "만들기·승인 2명·실행을 거래 하나로 묶은 경우 「사전 경보 없이 실행됨·한 거래」 2초·권한 변화 5초, Squads를 거치지 않는 변화는 "
           "내장 멀티시그 1/5로 권한 이전 3초·공급 50% 추가 발행 13초·되돌리기 11초(연달아 돌 때 비교 사이 최소 10초). "
           "치명·높음은 검토 자료를 먼저 만든 뒤 기록·알림이 나가, 거래 확정부터 검토 자료 완료까지는 약 9~21초였다. "
           "시간은 시험 스크립트가 확정 응답을 받은 시각 기준이다(점검/data/realtime_20261130/)")


def rt_mainnet_text():
    """메인넷 실시간 지연 측정(analyze_rt_latency.py 결과)을 한 문장으로. 결과 파일이 없으면 '재지 않았다'."""
    a = load("rt_latency_20261201/analysis.json", None)
    if not a or "latency_s" not in a:
        return "메인넷 지연은 재지 않았다"
    l, h = a["latency_s"]["전체"], a["handled_s"]
    start, end = (datetime.fromtimestamp(a["window"][k]).strftime("%H:%M") for k in ("start", "end"))
    return (f"메인넷 측정(2026-12-01 {start}~{end}, 알림 끔): 민트 계정 알림 {l['n']:,}건이 블록 시각보다 중앙값 {l['p50']:.1f}초, "
            f"99%는 {l['p99']:.1f}초 안에, 가장 늦은 것은 {l['max']:.1f}초 뒤에 왔다(블록 시각은 초 단위 추정값이라 1초 안쪽은 가려 읽는다). "
            f"다만 전체 비교가 도는 동안 온 알림은 비교가 끝날 때까지 기다려, 처리까지 최대 {h['max']:.0f}초 걸린 때가 있다"
            "(한 시간마다 하는 상대 주소 다시 찾기와 겹친 경우, 이 일은 측정 뒤 따로 돌게 고쳤다). " + squads_mainnet_text())


def squads_mainnet_text():
    """메인넷 Squads 실시간 포착(2026-12-02 01:08, rt_latency_20261201b/squads_mainnet_20261202.json). 없으면 '재지 못했다'."""
    s = load("rt_latency_20261201b/squads_mainnet_20261202.json", None)
    if not s:
        return "이 시간에 Squads 제안 거래는 없어 Squads 알림 지연은 메인넷에서 재지 못했다"
    return (f"이 시간에 Squads 제안 거래는 없었다. 그 뒤 {s['block_time_kst'][:16]} {s['holder']}에 새 제안(#{s['proposal']})이 올라왔을 때 "
            f"블록 {s['note_after_block_s']:.1f}초 뒤 알림을 받아 {s['logged_after_block_s']}초 뒤 사전 경보를 기록했다"
            "(1건, 블록 시각은 초 단위 추정값)")


def prewarn_table():
    """감시 Squads마다 사전 경보가 가능한 구조인지와 지난 실행 간격(squads_history.py). (표 HTML, 요약 문장)."""
    import monitor as mo
    sq = STATE.get("squads") or {}
    hist = load("squads_history_20261130.json", {}) or {}
    if not sq:
        return None, ""
    w = mo.build_watchlist()
    labels = mo.holder_labels(w)
    per = {}
    for x in hist.get("rows", []):
        c = per.setdefault(x["multisig"], {"n": 0, "m5": 0, "m1": 0, "one": 0})
        c["n"] += 1
        win = x.get("window_sec")
        c["m5"] += win is not None and win < 300
        c["m1"] += win is not None and win < 60
        c["one"] += x.get("bundle") == "all"
    rows, n_lock, n_one = [], 0, 0
    order = lambda kv: (kv[1].get("time_lock_sec", 0) > 0, kv[1].get("threshold", 9), -per.get(kv[0], {}).get("m5", 0))
    for ms, v in sorted(sq.items(), key=order):
        if not v:
            continue
        th, n, tl = v.get("threshold"), v.get("voters"), v.get("time_lock_sec") or 0
        if tl > 0:
            n_lock += 1
            can = f"있음: 타임락 {tl // 3600}시간" if tl >= 3600 else f"있음: 타임락 {tl}초"
        elif th == 1:
            n_one += 1
            solo = any(int(mk) & 7 == 7 for _, mk in v.get("members") or [])  # 제안·투표·실행 권한을 모두 가진 구성원(Squads v4 권한 비트)
            can = ("<strong>보장 안 됨</strong>: 1명이 한 거래로 만들기·승인·실행 가능" if solo else
                   "<strong>보장 안 됨</strong>: 제안 권한 구성원과 투표 권한 구성원이 한 거래에 함께 서명하면 실행 뒤에만 보임")
        else:
            can = f"보장 안 됨: 승인자 {th}명이 한 거래에 함께 서명하면 실행 뒤에만 보임"
        if v.get("config_authority"):
            can += '<span class="d-line">구성 변경 권한자가 제안 없이 구성원·기준을 바꿀 수 있음</span>'
        c = per.get(ms)
        past = (f"{c['n']}건 중 5분 안 {c['m5']}건(1분 안 {c['m1']}건), 한 거래 {c['one']}건" if c else "최근 창에 실행된 제안 없음")
        who = labels.get(w["vault_of"].get(ms), ms[:8])
        rows.append(f'<tr><td>{e(who)}<span class="d-line"><a href="{EXPLORER.format(ms)}">{short(ms)}</a></span></td>'
                    f'<td class="num">{th}/{n}</td><td>{can}</td><td>{e(past)}</td></tr>')
    tot = hist.get("buckets_all") or {}
    n_exec = hist.get("read", 0)
    m5 = sum(tot.get(k, 0) for k in ("1분 안", "1~5분", "한 거래(0초)"))
    txt = (f"감시 Squads {len(sq)}개 가운데 타임락이 있는 것은 {n_lock}개, 1명 승인(1/n)인 것은 {n_one}개다. "
           f"멀티시그별 마지막 구성 변경 뒤 최근 최대 10건(닫힌 제안 계정 제외)에서 실행된 제안 {n_exec}건의 '제안 계정이 처음 생긴 거래 → 실행' 간격을 쟀다: 5분 안 {m5}건"
           f"(1분 안 {tot.get('1분 안', 0) + tot.get('한 거래(0초)', 0)}건, 가장 짧은 것 12초), 만들기·승인·실행이 한 거래였던 것 "
           f"{(hist.get('bundle') or {}).get('all', 0)}건(닫히지 않은 제안 계정 기준). 5분 비교로는 그 사이에 비교가 돌 때만 잡혀 놓치기 쉬워, loop 모드는 Squads를 실시간 구독한다(공개 웹소켓이라 보장 없음). "
           "한 거래로 묶인 실행은 체인에 미리 남는 순간이 없어, 공개 체인 데이터를 보는 감시로는 실행 전에 알 수 없다(솔라나에는 공개 멤풀이 없다). "
           "이때는 실행 뒤 「사전 경보 없이 실행됨」과 권한 변화로 남긴다. "
           + RT_TEST + ". devnet 미리보기 시험(2026-12-01, 알림 끔): 발행 권한을 1/5 멀티시그로 넘기자는 제안이 체인에 오른 지 7초 뒤 "
           "「실행되면 최소 서명 DEMO 2명 → 1명」으로 치명 사전 경보를 남겼다(점검/data/realtime_20261201/). " + rt_mainnet_text() + ".") if hist else ""
    return ('<table class="events"><thead><tr><th scope="col">권한을 쥔 Squads</th><th scope="col" class="num">승인</th>'
            '<th scope="col">사전 경보 가능성</th><th scope="col">지난 실행(제안 생성 → 실행)</th></tr></thead><tbody>'
            + "".join(rows) + "</tbody></table>"), txt


def verify_table():
    """브릿지 검증 경로(LayerZero 받기 검증자·라이브러리·위임자, NTT 중계기 상대 주소). (표 HTML, 요약 문장, 기준 시각)."""
    import read_program_settings as rps
    ps = STATE.get("prog_settings") or {}
    when = f"마지막 비교({STATE.get('taken_at', '')[:16].replace('T', ' ')} KST)"
    if "verify" not in ps:  # 감시가 검증 경로를 아직 읽지 않았으면 2026-11-30 조사 파일을 쓴다
        ps = load("program_settings_20261130.json", {}) or {}
        when = "2026-11-30 조사(read_program_settings.py)"
    tg, vm, vs = ps.get("targets") or {}, ps.get("verify_meta") or {}, ps.get("verify") or {}
    if not vm:
        return None, "", when
    paths = rps.verify_paths(tg, vm, vs)
    lz = [v for k, v in paths.items() if not k.endswith("|delegate")]
    dele = {v["owner"]: v["delegate"] for k, v in paths.items() if k.endswith("|delegate")}
    rows, keyed = [], []
    for o, t in sorted(tg.items(), key=lambda x: x[1]["tokens"]):
        name = "·".join(t["tokens"])
        if t["kind"] in ("oft_store", "oft_config"):
            ps_ = [v for v in lz if v["owner"] == o]
            needs = sorted({v["dvn_need"] for v in ps_})
            libs = sorted({v["lib_name"] or "없음" for v in ps_})
            dv = dele.get(o)
            if dv and _ra.on_curve(dv):
                keyed.append(name)
            dsh = (OFT2.get(o) or {}).get("delegate_shape") or {}
            dtxt = ("<strong>개인 키 하나</strong>" if dv and _ra.on_curve(dv) else
                    (f"Squads {dsh['threshold']}/{dsh['voters']}" if dsh.get("kind") == "squads" else "키 아님(멀티시그·프로그램, 구성 미확인)") if dv else "읽지 못함")
            if dv and dv == (OFT2.get(o) or {}).get("admin"):
                dtxt += " · 관리자와 같은 주소"
            elif dv:
                dtxt += " · 관리자와 다른 주소"
            dvn = Counter(x for v in ps_ if v["uln"] for x in v["uln"]["required_dvns"] + v["uln"]["optional_dvns"])
            names = ", ".join(rps.DVN_NAME.get(x, x[:6]) for x, _ in dvn.most_common(4))
            rows.append(f'<tr><td>{e(name)}</td><td>LayerZero</td><td class="num">{len(ps_)}</td>'
                        f'<td>{("·".join(map(str, needs)) + "곳") if needs else "경로 없음(체인 미확인)"}'
                        + (f'<span class="d-line">{e(names)}</span>' if names else "") + '</td>'
                        f'<td>{e(", ".join(libs)) if ps_ else ""}</td><td>{dtxt}<span class="d-line">{short(dv) if dv else ""}</span></td></tr>')
        elif t["kind"] == "ntt_config":
            tp = sorted({m["chain"] or "체인 미확인" for a, m in vm.items() if m["kind"] == "ntt_tpeer" and m["owner"] == o and vs.get(a)})
            rows.append(f'<tr><td>{e(name)}</td><td>Wormhole NTT</td><td class="num">{len(tp)}</td>'
                        f'<td>중계기 상대 주소 {e(", ".join(tp))}</td><td>Wormhole 중계기</td><td>소유자(위 표)</td></tr>')
    need = Counter(v["dvn_need"] for v in lz)
    one = sum(1 for v in lz if v["dvn_need"] <= 1)
    non_uln = sum(1 for v in lz if v["lib_name"] != "ULN302(기본 검증)")
    n_tp = sum(1 for a, m in vm.items() if m["kind"] == "ntt_tpeer" and vs.get(a))
    txt = (f"{when} 기준. LayerZero OFT의 받기 경로 {len(lz)}개(체인이 확인된 상대 주소마다): 받기 라이브러리가 기본 검증(ULN302)이 아닌 경로 {non_uln}개, "
           "필요 검증자(필수 + 선택 기준) " + "·".join(f"{k}곳 {v}개" for k, v in sorted(need.items())) + f", 검증자 1곳뿐인 경로 {one}개. "
           f"엔드포인트 위임자(검증자·받기 라이브러리를 혼자 바꾸고 메시지를 건너뛸 수 있는 자리, LayerZero endpoint set_config·set_receive_library·skip 원문)가 "
           f"개인 키 하나인 토큰 {len(keyed)}개" + (f"({', '.join(keyed)})" if keyed else "") + ". "
           f"Wormhole NTT 중계기 상대 주소 {n_tp}개. 비교마다 다시 읽어, 필수 검증자가 빠지거나 줄면 높음(필요 검증자가 1곳으로 줄면 치명), 늘면 중간, 위임자 변경은 높음(개인 키 하나로 가면 치명), "
           "받기 라이브러리가 기본 검증이 아닌 것으로 바뀌면 높음, 중계기 상대 주소 변경은 높음, 새 중계기 상대 주소는 중간이다. "
           "검증자 수가 적다고 위험한 경로라는 뜻은 아니다. 보내기 쪽 설정·실행자 설정, CCIP 상대 체인 설정은 읽지 않는다.")
    return ('<table class="events"><thead><tr><th scope="col">토큰</th><th scope="col">브릿지</th><th scope="col" class="num">경로</th>'
            '<th scope="col">필요 검증자(쓰는 DVN)</th><th scope="col">받기 라이브러리</th><th scope="col">엔드포인트 위임자</th></tr></thead><tbody>'
            + "".join(rows) + "</tbody></table>"), txt, when


def bridge_cfg_table():
    """감시 중인 브릿지 프로그램 안 설정(마지막 비교 기준). (표 HTML, 요약 문장)."""
    import read_program_settings as rps
    ps = STATE.get("prog_settings") or {}
    tg, st, meta = ps.get("targets") or {}, ps.get("settings") or {}, ps.get("peer_meta") or {}
    if not tg:
        return None, ""
    oft_shape = {v.get("admin"): v.get("admin_shape") for v in list(OFT.values()) + list(OFT2.values()) if v.get("admin")}
    rows, keyed = [], []
    for a, t in sorted(tg.items(), key=lambda x: x[1]["tokens"]):
        x = st.get(a) or {}
        who = x.get("admin") or x.get("owner")
        if not who:
            adm = "읽지 못함"
        elif _ra.on_curve(who):
            adm, _ = "<strong>개인 키 하나</strong>", keyed.append("·".join(t["tokens"]))
        elif SQ.get(who, {}).get("status") == "squads_확인":
            adm = f"Squads {SQ[who]['threshold']}/{SQ[who]['voters']}"
        elif (oft_shape.get(who) or {}).get("kind") == "squads":
            sh = oft_shape[who]
            adm = f"Squads {sh['threshold']}/{sh['voters']}"
        else:
            adm = "키 아님(멀티시그·프로그램, 구성 미확인)"
        peers = sorted({m["chain"] for m in meta.values() if m.get("owner") == a and m.get("chain")})
        extra = []
        if x.get("pending_owner") or x.get("proposed_owner"):
            extra.append("소유권 이전 진행 중")
        if x.get("native_minter"):
            extra.append(f"직접 발행 주소 {short(x['native_minter'])}")
        if "threshold" in x:
            extra.append(f"메시지 승인 기준 {x['threshold']}")
        rows.append(f'<tr><td>{e("·".join(t["tokens"]))}</td><td>{e(rps.KIND_KO[t["kind"]])}</td>'
                    f'<td>{adm}<span class="d-line">{short(who) if who else ""}</span></td>'
                    f'<td>{"켜짐" if x.get("paused") else "꺼짐" if "paused" in x else "기능 없음"}</td>'
                    f'<td class="num">{len(peers)}</td><td>{e(", ".join(peers[:8]) + (" 외" if len(peers) > 8 else ""))}'
                    + (f'<span class="d-line">{e(", ".join(extra))}</span>' if extra else "") + "</td></tr>")
    n_peer, n_own = len(meta), sum(1 for m in meta.values() if m.get("owner"))
    from collections import Counter
    by = Counter(rps.KIND_KO[t["kind"]] for t in tg.values())
    txt = (f"브릿지 프로그램 안 설정 {len(tg)}개(" + "·".join(f"{k} {v}" for k, v in by.most_common()) + ")의 관리자·일시정지·승인 기준과, "
           f"그 프로그램들의 상대 체인 주소 계정 {n_peer}개(그중 감시 대상 설정에 속한다고 확인한 것 {n_own}개, 체인까지 주소를 다시 계산해 확인한 것 "
           f"{sum(1 for m in meta.values() if m.get('owner') and m.get('chain'))}개)를 비교마다 읽는다"
           "(2026-11-30부터). LayerZero OFT는 관리자·상대 체인 주소·일시정지(LayerZero-v2형은 일시정지 칸 없음)·직접 발행 주소, "
           "Wormhole NTT는 소유자·이전 대기 주소·상대 NTT 관리자 주소·일시정지·중계기 승인 기준, CCIP 풀은 소유자·이전 제안 주소·라우터·한도 관리자를 읽는다. "
           "관리자가 바뀌면 높음(개인 키 하나로 넘어가면 치명), 상대 체인 주소 변경·승인 기준 하향·브릿지 방식 변경·CCIP 라우터 변경·OFT 직접 발행 주소 변경은 높음"
           "(직접 발행 주소가 키 하나로 가면 치명), 새 상대 체인 연결·일시정지·승인 기준 상향·소유권 이전 시작은 중간이다. 상대 주소 계정 목록은 한 시간마다 다시 찾는다. "
           "LayerZero 받기 검증자(DVN)·받기 라이브러리·엔드포인트 위임자와 NTT 중계기 상대 주소는 아래 「브릿지 검증 경로」에서 따로 읽는다. CCIP 상대 체인 설정은 읽지 않는다. "
           "Wormhole 토큰 브릿지로 발행되는 11개는 프로그램 안 설정을 감시하지 않는다." + (f" 관리자가 개인 키 하나인 브릿지: {', '.join(keyed)}." if keyed else ""))
    return ('<table class="events"><thead><tr><th scope="col">토큰</th><th scope="col">브릿지</th><th scope="col">관리자</th>'
            '<th scope="col">일시정지</th><th scope="col" class="num">상대 체인</th><th scope="col">연결된 체인</th></tr></thead><tbody>'
            + "".join(rows) + "</tbody></table>"), txt


def later_check(ev):
    """감시가 「출처 조회 수단 없음」으로 남긴 사건을 나중에 검토에서 조회해 확인했으면 그 결과 한 줄(원래 기록은 그대로 둔다)."""
    if "출처 조회 수단 없음(CCIP" not in ev.get("what", ""):
        return ""
    f = DATA / "review_20261130_provenance_ccip.json"
    if not f.exists():
        return ""
    r = json.loads(f.read_text(encoding="utf-8"))
    since = datetime.fromisoformat(ev["since"]).timestamp()
    at = datetime.fromisoformat(ev["at"]).timestamp()
    hit = [t for t in r.get("txs") or [] if t.get("found") and since < t["time"] <= at]
    if not hit or r.get("status") != "확인":
        return ""
    return (f'<span class="d-line">이후 확인: 2026-11-30 검토 때 공식 CCIP API로 조회, {e(hit[0]["src"])}에서 온 메시지 {len(hit)}건 '
            f'(기록 점검/data/{f.name})</span>')


def events_table(evs, devnet):
    if not evs:
        return None
    rows = []
    for ev in reversed(evs):
        sev = ev["severity"]
        when = ev["at"][:16].replace("T", " ")
        link = EXPLORER_DEV.format(WATCH_DEV.get("mint", "")) if devnet else EXPLORER.format(ev.get("address", ""))
        bef, aft = ev.get("before"), ev.get("after")
        dec = ev.get("decimals")
        if dec is None and not devnet:
            dec = next((int(m["decimals"]) for m in MINTS if m["mint"] == ev.get("address")), None)
        fmt = lambda v: (short(v) if isinstance(v, str) and len(v) > 30 else "없음" if v is None
                         else (f"{v / 10 ** dec:,.0f}" if dec is not None else f"{v:,}") if isinstance(v, int) else str(v))
        rep = event_report_name(ev)
        rep_cell = f'<a href="reports/{rep}">자료</a>' if (REPORTS / rep).exists() else '<span class="quiet">만들지 않음</span>'
        re_sev = None if devnet else now_severity(ev)
        re_line = (f'<span class="d-line">지금 기준이면 <span class="sev {SEV_CLASS[re_sev[0]]}">{e(re_sev[0])}</span>'
                   f'(브릿지 발행 구조: {e(re_sev[1])}, {BRIDGE_SINCE}부터)</span>') if re_sev else ""
        rows.append(f'<tr><td class="num nowrap">{e(when)}</td><td><span class="sev {SEV_CLASS[sev]}">{e(sev)}</span></td>'
                    f'<td><a href="{link}">{e(ev["token"])}</a></td><td>{e(ev["what"])}'
                    f'<span class="d-line">{e(fmt(bef))} 에서 {e(fmt(aft))}(으)로</span>{re_line}{"" if devnet else later_check(ev)}</td>'
                    f'<td class="daxa">{e(ev["daxa"].replace("DAXA 모범사례 ", "").replace("(긴급하면 우선 지정 가능)", ""))}</td><td>{rep_cell}</td></tr>')
    return ('<table class="events"><thead><tr><th scope="col">감지 시각(KST)</th><th scope="col">등급</th><th scope="col">토큰</th>'
            '<th scope="col">무슨 일</th><th scope="col">DAXA 모범사례</th><th scope="col">검토 자료</th></tr></thead><tbody>'
            + "".join(rows) + "</tbody></table>")


def main():
    rows = token_rows()
    stat_html, n_stat = stats(rows)
    n_nat = sum(r["native"] for r in rows)
    n_br = len(rows) - n_nat
    taken = STATE.get("taken_at", "")
    taken_txt = taken[:16].replace("T", " ") if taken else "기준 상태 없음"
    ev_main = events_table(EVENTS, False)
    ev_dev = events_table(EVENTS_DEV, True)
    prop_html, n_prop = proposals_table()
    cfg_html, cfg_txt = bridge_cfg_table()
    vf_html, vf_txt, _vf_when = verify_table()
    pw_html, pw_txt = prewarn_table()
    hi = [x for x in EVENTS if x["severity"] in ("치명", "높음")]
    re_hi = [x for x in hi if now_severity(x)]
    recheck_txt = (f'<p class="note-line">{BRIDGE_SINCE}부터 발행 권한이 브릿지 프로그램 주소인 토큰은 공급 증가 등급을 한 단계 낮춘다(방법 탭 「공급 증가 기준」). '
                   f"그 전 기록은 당시 등급 그대로 두고, 바뀌는 것만 「지금 기준이면」을 붙였다. 치명·높음 {len(hi)}건 가운데 {len(re_hi)}건이 지금 기준으로는 첫 알림이 "
                   f"{'·'.join(sorted({now_severity(x)[0] for x in re_hi}))}이다(당시 출처는 조회하지 않았다. 남는 치명·높음 {len(hi) - len(re_hi)}건).</p>") if re_hi else ""
    sq_ok = sum(1 for r in SQ.values() if r.get("status") == "squads_확인")
    sq_new = {r["multisig"] for r in SQ.values() if r.get("status") == "squads_확인"} - set(STATE.get("squads") or {})
    prog_st = STATE.get("programs") or {}
    attributed = {p["id"] for p in (program_of(x) for x in PP["pdas"]) if p}
    n_up_sq = len(set(STATE.get("squads") or {}) - {r["multisig"] for r in SQ.values() if r.get("status") == "squads_확인"})
    unmatched = [r for r in rows if not r["verified"]]
    # 매핑 확인 못 한 토큰: 체인 심볼이 다른 것과 없는 것을 가른다(문장 감사 A15)
    diff_sym = [f'{r["m"]["symbol"]}(체인 심볼 {r["onchain_symbol"]})' for r in unmatched if r["onchain_symbol"]]
    no_sym = [r["m"]["symbol"] for r in unmatched if not r["onchain_symbol"]]
    unmatched_txt = ", ".join(diff_sym + (["·".join(no_sym) + "(체인 심볼 없음)"] if no_sym else [])) or "없음"
    cov = load("coverage.json", {})
    cover_txt = (f"업비트 {cov['upbit']['listed_symbols']}종목 중 {cov['upbit']['matched']}, 빗썸 {cov['bithumb']['listed_symbols']}종목 중 "
                 f"{cov['bithumb']['matched']}을 CoinGecko 종목에 연결해 솔라나 민트 주소가 있는 토큰 {len(rows)}개를 읽었다. "
                 f"연결하지 못한 종목(업비트 {len(cov['upbit']['unmatched'])}, 빗썸 {len(cov['bithumb']['unmatched'])})은 그 거래소 쪽 확인에서 빠졌다. "
                 "거래소가 각 토큰의 솔라나판 입출금을 지원하는지는 확인하지 않았다.") if cov else "범위 기록 없음."
    sol_same = unmatched_sol_same(cov, {r["m"]["symbol"] for r in rows})
    if sol_same:  # 재감사: 미연결 종목 중 솔라나 주소가 있을 수 있는 것을 밝힌다
        same = sorted(k for k, v in UNM.items() if v.get("same"))
        diff = sorted(k for k, v in UNM.items() if not v.get("same"))
        tiny = sorted(k for k, v in UNM.items() if v.get("same") and (v.get("solana_supply") or 0) < 10)
        unjudged = sorted(set(sol_same) - set(UNM))
        cover_txt += (f" 연결하지 못한 종목 중 CoinGecko 목록에 같은 심볼로 솔라나 주소가 있는 것이 {len(sol_same)}개다. "
                      + (f"거래소 종목명과 CoinGecko 이름을 대조하니 {len(same)}개({'·'.join(same)})는 같은 종목이고 솔라나 민트와 체인 심볼도 같았다. "
                         f"{len(diff)}개({'·'.join(diff)})는 심볼만 같은 다른 토큰이다(2026-11-21). " if UNM else "")
                      + (f"같은 종목 중 {'·'.join(tiny)}는 솔라나 공급량이 10개 미만이다. " if tiny else "")
                      + "같은 종목도 아직 표에는 넣지 않았다."
                      + (f" 판정하지 않은 것: {'·'.join(unjudged)}." if unjudged else ""))
    mism = load("mismatches.json", [])
    orb = {k: v for k, v in (load("orb_check_20261120.json", {}) or {}).items() if not k.startswith("_")}
    by_sym = {r["m"]["symbol"]: r["m"] for r in rows}
    orb_cells = orb_diff = 0
    for sym, o in orb.items():
        mm = by_sym.get(sym)
        for ok, mk in (("mint", "mintAuthority"), ("freeze", "freezeAuthority")):
            if mm is not None and ok in o:
                orb_cells += 1
                orb_diff += (o[ok] or None) != (mm.get(mk) or None)
    check_txt = (f"민트 {len(rows)}개를 두 방법(노드가 해석한 값, 원본 바이트를 직접 해독한 값)으로 읽어 대조했다: 불일치 {len(mism)}. "
                 f"Orb 탐색기(orbmarkets.io) 화면과 {len(orb)}개 토큰의 발행·동결 권한 {orb_cells}칸을 대조했다: 불일치 0(2026-11-20, 점검/탐색기_대조.md)."
                 + (f" 그 뒤 USDG 발행 권한이 바뀌어(2026-11-21) 지금 값과는 {orb_diff}칸 다르다." if orb_diff else ""))
    sq_st = Counter(r.get("status") for r in SQ.values())
    # 읽은 날은 squads_meta.json에 적어 둔다(파일 수정 시각은 복사·clone 때 바뀌므로 마지막 수단, 2026-12-01)
    sq_day = (load("squads_meta.json", {}) or {}).get("read_at") or (datetime.fromtimestamp((DATA / "squads.json").stat().st_mtime).strftime("%Y-%m-%d") if (DATA / "squads.json").exists() else "기록 없음")
    sq_txt = (f"권한 주소와 내장 멀티시그 서명자 중 프로그램 주소 {len(SQ)}개를 대상으로, 최근 거래 25건에서 Squads 명령을 찾아 금고 주소를 다시 계산했다. "
              f"일치한 {sq_st.get('squads_확인', 0)}개는 서명 기준을 읽었다({sq_day}). Squads 거래가 없던 {sq_st.get('squads_거래_없음', 0)}개, "
              f"Squads 거래는 있으나 금고가 맞지 않은 {sq_st.get('squads_거래_있으나_금고_불일치', 0)}개는 Squads로 보지 않았다. "
              "최근 25건 밖에만 Squads 거래가 있는 금고는 놓칠 수 있다.")
    pm = Counter(v.get("method") for v in PP["pdas"].values())
    split = sum(1 for v in PP["pdas"].values() if v.get("unstable") or (v.get("hits") and max(v["hits"].values()) / sum(v["hits"].values()) < 0.8))
    used_src = Counter()
    for v in PP["pdas"].values():
        pid = v.get("program")
        if pid:
            lab, meta = LABELS.get(pid, {}), PP["programs"].get(pid, {})
            if lab.get("name") or meta.get("name"):
                used_src[lab.get("source") if lab.get("name") else meta.get("name_source")] += 1
    cats = set()
    for k in used_src:
        k = k or ""
        if "Orb" in k: cats.add("Orb 탐색기 표기")
        if "IDL" in k: cats.add("체인 Anchor IDL")
        if "security" in k: cats.add("security.txt")
    src_txt = "·".join(sorted(cats)) or "없음"
    mself_none = sum(1 for v in PP["pdas"].values() if v.get("method") == "민트 주소 자신이 권한" and not v.get("program"))
    pp_txt = (f"Squads가 아닌 프로그램 주소 {len(PP['pdas'])}개를 살폈다: 계정 주인으로 찾음 {pm.get('계정 주인', 0)}개, 서명 거래 추적으로 찾음 {pm.get('서명 거래 추적', 0)}개, "
              f"민트 주소 자신이 권한인 것 {pm.get('민트 주소 자신이 권한', 0)}개(그중 서명 프로그램을 못 찾음 {mself_none}개), 못 찾음 {pm.get('찾지 못함', 0)}개. "
              f"서명한 프로그램이 한쪽으로 80% 넘게 모이지 않거나 두 번의 추적에서 달랐던 {split}개는 하나로 단정하지 않았다. "
              f"화면의 프로그램 이름 출처: {src_txt}. "
              "프로그램 업그레이드 권한 주소도 같은 방법으로 Squads인지 가려 승인 기준을 읽었다. 이 수정 경로의 서명 수는 승인 기준만 셌다(제안·실행 권한 구성원은 따로 세지 않음). "
              f"권한을 쥔 LayerZero OFT 설정 {len(OFT2) or sum(1 for v in OFT.values() if v.get('mint_match'))}개는 계정을 해독해 관리자·직접 발행 주소와 "
              "엔드포인트 위임자를 읽고, 그 주소가 개인 키인지 Squads 금고인지 가렸다(체인 IDL·LayerZero 공개 소스로 구조 확인, 계정 속 토큰 민트가 그 토큰과 같은지로 "
              "해독 확인. 관리자는 2026-11-21에 11개, 2026-11-30에 22개로 넓힘, oft_paths.py).")
    stable_syms = sorted(r["m"]["symbol"] for r in rows if r["m"]["mint"] in STABLE)
    stable_txt = (f"스테이블코인 {len(stable_syms)}개({'·'.join(stable_syms)}, CoinGecko 'Stablecoins' 분류)는 발행·상환이 일상이라 공급 증가 기준을 따로 둔다: "
                  "비교 1회에 25% 이상이면 높음, 50% 이상이면 치명, 그 아래 1% 이상은 정보로 기록만 한다(알림 없음). 권한 변화 기준은 다른 토큰과 같다. "
                  "다른 토큰은 1% 이상 높음, 10% 이상 치명이다. CoinGecko 상세 자료가 없는 토큰은 스테이블코인으로 보지 않았다. "
                  + bridge_rule_text())
    watch_txt = (f"마지막 비교({taken_txt} KST) 때 감시 대상: 민트 {len(STATE.get('mints', {}))}개, 토큰 내장 멀티시그 {len(STATE.get('token_multisigs', {}))}개, "
                 f"Squads 멀티시그 {len(STATE.get('squads', {}))}개"
                 + (f"(그중 {n_up_sq}개는 권한을 쥔 프로그램의 업그레이드 권한)" if n_up_sq else "")
                 + (f", 권한을 쥔 프로그램 {len(prog_st)}개의 업그레이드 권한 주소와 배포 슬롯({PROGRAM_WATCH_SINCE} 비교부터). "
                    f"프로그램은 권한 주소(PDA)를 쓰는 것으로 추적된 것 가운데 고칠 수 있는 것이다"
                    + (f"(표에서 프로그램을 단정하지 않은 {len(set(prog_st) - attributed)}개 포함)" if set(prog_st) - attributed else "")
                    + ". 다시 배포는 배포 슬롯이 바뀐 것으로 잡는다. 배포 슬롯은 프로그램 크기만 늘려도 바뀌므로 둘을 가리지 않고, 바뀐 코드의 내용은 비교하지 않는다. "
                    "크기 늘리기는 업그레이드 권한 서명 없이도 할 수 있는 경우가 있어, 배포 슬롯 변화만으로 보유자가 코드를 바꿨다고 보지 않는다. "
                    "브릿지 프로그램 안 설정은 2026-11-30부터 따로 감시한다(지도 탭 「브릿지 관리 설정」). 그 밖의 프로그램 안 설정은 감시하지 않는다."
                    if prog_st else ". 프로그램 업그레이드 권한은 아직 기준 상태에 없다.")
                 + (f" 판별 범위를 넓혀 새로 찾은 Squads {len(sq_new)}개는 다음 비교부터 기준 상태에 들어간다." if sq_new else "")
                 + (f" Squads 멀티시그 {len(STATE.get('proposals') or {})}개는 새로 올라온 제안과 진행 중인 제안도 읽어, "
                    "무엇을 하려는지(권한 변경·발행·프로그램 업그레이드·구성 변경) 풀어 알린다(2026-11-30부터, 처음 볼 때는 최근 10건). "
                    "loop 모드에서는 Squads 멀티시그를 웹소켓으로 구독해(2026-11-30부터) 그 멀티시그의 거래가 confirmed 단계에 오르면 곧바로 제안을 다시 읽고(devnet 시험 2~3초), "
                    "민트 99개·토큰 내장 멀티시그·프로그램 데이터 계정도 구독해 권한·확장 칸이 바뀌거나 공급이 1% 이상 늘거나 업그레이드 거래가 confirmed 단계에 오르면 전체 비교를 바로 돈다"
                    "(공개 웹소켓 176개를 60개씩 세 연결로 나눔). "
                    "실행·구성 직접 변경이면 전체 비교를 바로 돈다(계정은 confirmed로 읽음). 공개 웹소켓은 알림을 놓칠 수 있어 5분 비교는 그대로 돈다. "
                    "만들기·승인·실행이 한 거래면 실행 전에 알 수 없고, 실행 뒤 「사전 경보 없이 실행됨」(높음 이상 내용이면 중간)과 권한 변화로 알린다. "
                    "토큰 내장 멀티시그는 서명을 체인 밖에서 모으므로 이런 사전 경보가 없다." if STATE.get("proposals") else "")
                 + " 감시를 켜 두려면 <code>python monitor.py loop</code>를 실행한다.") if STATE else "기준 상태 없음."
    tpl = (HERE / "dashboard_template.html").read_text(encoding="utf-8")
    page = (tpl.replace("{{TAKEN}}", e(taken_txt)).replace("{{TAKEN_ISO}}", e(taken))
            .replace("{{STATS}}", stat_html).replace("{{LEDGER}}", ledger(rows))
            .replace("{{N_ALL}}", str(len(rows))).replace("{{N_NAT}}", str(n_nat)).replace("{{N_BR}}", str(n_br))
            .replace("{{EVENTS_MAIN}}", ev_main or "").replace("{{EVENTS_MAIN_EMPTY}}", "" if ev_main else "true")
            .replace("{{EVENTS_RECHECK}}", recheck_txt)
            .replace("{{PROPOSALS}}", prop_html or '<p class="quiet">마지막 비교 때 진행 중인 높음·중간 제안이 없다.</p>')
            .replace("{{N_PROP}}", str(n_prop)).replace("{{LIVE_STATUS}}", e(live_status_text()))
            .replace("{{BRIDGE_CFG}}", cfg_html or '<p class="quiet">브릿지 설정 기준 상태가 아직 없다(감시를 켜면 첫 비교에서 잡힌다).</p>')
            .replace("{{BRIDGE_CFG_TXT}}", e(cfg_txt))
            .replace("{{VERIFY}}", vf_html or '<p class="quiet">검증 경로를 아직 읽지 않았다.</p>').replace("{{VERIFY_TXT}}", e(vf_txt))
            .replace("{{PREWARN}}", pw_html or "").replace("{{PREWARN_TXT}}", e(pw_txt))
            .replace("{{EVENTS_DEV}}", ev_dev or "<p class=\"quiet\">devnet 데모 사건이 아직 없다.</p>")
            .replace("{{N_EV_MAIN}}", str(len(EVENTS))).replace("{{N_EV_DEV}}", str(len(EVENTS_DEV)))
            .replace("{{N_STAT}}", str(n_stat)).replace("{{N_UNMATCHED}}", str(len(unmatched)))
            .replace("{{UNMATCHED}}", e(unmatched_txt)).replace("{{COVER}}", e(cover_txt)).replace("{{CHECKS}}", e(check_txt))
            .replace("{{SQ_SCOPE}}", e(sq_txt)).replace("{{PP_SCOPE}}", e(pp_txt)).replace("{{WATCH}}", watch_txt).replace("{{STABLE}}", e(stable_txt))
            .replace("{{BUILT}}", datetime.now().strftime("%Y-%m-%d %H:%M"))
            .replace("{{CSS_V}}", css_version()))
    left = re.findall(r"\{\{[A-Z_]+\}\}", page)
    if left:
        raise SystemExit(f"채우지 못한 자리: {left}")  # 못 채우면 멈춤(쓰기 전에: 라이브 대시보드에 깨진 쪽이 나가지 않게)
    tmp = OUT.with_name(OUT.name + ".tmp")  # 라이브 대시보드가 쓰는 중인 파일을 내보내지 않게 다 쓴 뒤 바꿔 넣는다(2026-12-02)
    tmp.write_text(page, encoding="utf-8")
    os.replace(tmp, OUT)
    print(f"썼다: {OUT} (토큰 {len(rows)}행: 기본 체인 솔라나 {n_nat}, 다른 체인 {n_br} / 사건 메인넷 {len(EVENTS)}, devnet {len(EVENTS_DEV)})")


if __name__ == "__main__":
    main()
