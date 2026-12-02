"""권한 변화 감시 뼈대.

한 번 돌 때(cycle):
  1) 감시 목록(상장 토큰 민트 + 권한을 쥔 내장 멀티시그 + Squads 멀티시그 + 권한을 쥔 프로그램의 업그레이드 권한·배포 슬롯)을
     getMultipleAccounts로 한꺼번에 읽는다(프로그램은 머리 45바이트만).
     Squads 멀티시그는 새로 올라온 제안과 진행 중인 제안도 읽어 실행 전에 알린다(read_proposals.py, 2026-11-30).
     loop 모드에서는 웹소켓으로 실시간 구독한다(squads_ws.py): Squads 멀티시그 거래가 confirmed 단계에 오르면 그 제안만 곧바로 다시 읽고(realtime),
     실행·구성 직접 변경이면 전체 비교를 바로 한 번 더 돈다. 민트·토큰 내장 멀티시그 계정이 바뀌거나 프로그램 데이터 계정이 든 거래가 오면
     전체 비교를 바로 돈다(realtime_other). 이때 계정은 confirmed로 읽는다. 브릿지 설정·검증 경로는 5분 비교로만 읽는다.
  2) 지난 상태(data/monitor_state.json)와 비교해 사건(event)을 만든다. 비교 규칙은 diff_*() — RPC 없이 순수 함수.
  3) 사건을 data/events.jsonl에 쌓고, 화면에 찍고, 알림 설정(.env)이 있으면 보낸다.
  4) 못 읽은(없어진) 계정은 치명 사건으로 한 번 알리고 상태에 '없음'으로 남긴다. 다시 읽히면 새 기준으로 삼는다.
     못 읽은 계정이 많으면(MISSING_STOP개 넘게) RPC 이상으로 보고 상태를 갱신하지 않고 멈춘다(헛알림 방지).

사용:
  python monitor.py once                 # 1회 (처음 실행이면 기준 상태만 저장)
  python monitor.py loop --interval 300  # 5분 간격 반복
  python monitor.py loop --no-alert --log data/monitor_loop.log  # 알림 없이 기록만, 출력은 로그 파일에도
알림(.env, 선택): DISCORD_WEBHOOK_URL=... / TELEGRAM_BOT_TOKEN=... + TELEGRAM_CHAT_ID=...
"""
import argparse
import base64
import json
import math
import os
import sys
import threading
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests

import bridge_provenance as bp
import read_authorities as ra
import read_program_settings as rps
import read_proposals as rp
import read_squads as rs
import squads_ws as sw

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
STATE = DATA / "monitor_state.json"
EVENTS = DATA / "events.jsonl"
STATUS = DATA / "monitor_status.json"
KST = timezone(timedelta(hours=9))


def write_status(watcher, ok, started, interval, now=None):
    """라이브 대시보드용 감시 상태(2026-12-02): 마지막 비교 시각·성공 여부, 비교 간격, 시작 시각, 실시간 구독 수와 최근 1시간 끊긴 횟수.
    다 쓴 뒤 바꿔 넣는다. 쓰기에 실패해도 감시는 계속한다."""
    st = {"at": (now or datetime.now(KST)).isoformat(timespec="seconds"), "ok": ok, "interval_sec": interval, "started": started,
          "ws": ({"ok": watcher.subscribed, "total": len(watcher.subs), "drops_1h": watcher.drops_since(3600)} if watcher else None)}
    try:
        tmp = STATUS.with_name(STATUS.name + ".tmp")
        tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, STATUS)
    except OSError:
        pass
    return st


def save_state(obj):
    """감시 상태를 다 쓴 뒤 바꿔 넣는다(2026-12-02: 서버에서 대시보드를 10분마다 다시 만들며 이 파일을 읽으므로 반쯤 쓴 파일을 읽지 않게)."""
    tmp = STATE.with_name(STATE.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, STATE)

SEV_ORDER = {"치명": 0, "높음": 1, "중간": 2, "낮음": 3, "정보": 4}
# 11/20 문장 감사 반영: 원문은 '재심사'가 아니라 '거래지원 심사 개시', 조건은 '동일성을 상실할 우려'
DAXA_RECHECK = "DAXA 모범사례 제4조④: 관리계정 통제권 이전·추가 등으로 동일성을 잃을 우려가 있으면 인지 시점에 지체없이 거래지원 심사 개시 → 검토 대상"
DAXA_MAINT = "DAXA 모범사례 제4조②13·제11조: 접근통제권 적절성 재확인, 분기 유지심사에 반영"
# 실무자 검토 8: 보유자가 바뀌면 방향과 상관없이 통제권 이전이다. 서명 수가 늘어도 같은 사람들일 수 있어 '강화'로 단정하지 않는다.
# 문장 감사 A19: 계정을 못 읽은 것은 통제권 이전이 아니다. 닫힘인지 RPC 오류인지 먼저 가린다.
DAXA_UNREAD = "DAXA 모범사례 제4조④ 해당 여부 확인 필요: 계정을 읽지 못함(닫힘인지 RPC 오류인지 먼저 확인)"
# 재감사 지적: 제4조④에 '기록' 개념은 없다. 이 도구의 분류임을 밝힌다.
DAXA_RECORD = "DAXA 모범사례 제4조④ 관련(이 도구의 분류: 기록·알림): 통제권 이전이지만 필요 서명 수는 늘어남. 동일성 상실 우려 여부는 담당자 판단"
# 재감사 지적: 대량 발행은 원문 제4조①1가(총발행량을 공시 없이 임의 변경, 3쪽)·제11조①1호(13쪽)·③(거래유의종목, 15쪽)과 바로 이어진다.
DAXA_SUPPLY = "DAXA 모범사례 제4조①1가·제11조①1호·③: 공시 없이 발행량을 바꾼 것인지 확인, 해당(가능성 포함)하면 거래유의종목 지정 검토"
HIGH_EXT = {"permanentDelegate", "transferHook", "pausableConfig", "defaultAccountState", "mintCloseAuthority",
            "transferFeeConfig", "nonTransferable", "confidentialTransferMint"}
LOW_EXT = {"tokenMetadata", "metadataPointer", "groupPointer", "groupMemberPointer", "tokenGroup", "tokenGroupMember"}
VOLATILE_KEYS = ("withheld", "Timestamp", "timestamp")  # 계속 변하는 값은 비교에서 뺀다
SUPPLY_JUMP = 0.01  # 한 번에 공급 1% 이상 증가 → 사건
MISSING_STOP = 5  # 못 읽은 계정이 이보다 많으면 RPC 이상으로 보고 멈춘다
# 스테이블코인은 발행·상환이 일상이라 공급 증가 기준을 따로 둔다(사용자 결정 2026-11-20).
# 비교 1회에 25% 이상 높음, 50% 이상 치명, 그 아래 1% 이상은 정보(기록만, 알림 없음). 권한 변화 기준은 같다.
STABLE_HIGH, STABLE_CRIT = 0.25, 0.50
LOADER_UP = "BPFLoaderUpgradeab1e11111111111111111111111"
# 2026-11-27: 권한을 쥔 프로그램이 다시 배포되면(코드 변경) 소스코드 확인을 다시 본다(이 도구의 해석)
# 배포 슬롯(ProgramData.slot, "Slot that the program was last modified": solana-sdk loader-v3-interface state.rs)은 Upgrade와
# ExtendProgram(크기 늘리기) 때 바뀐다(동작: Agave bpf_loader lib.rs, 2026-11-27 확인). 크기 늘리기는 업그레이드 권한 서명 없이도 할 수 있는
# 경우가 있어(기능 플래그에 따라) 배포 슬롯 변화만으로 보유자가 코드를 바꿨다고 단정하지 않는다(2026-11-30 검토 지적).
DAXA_PROGRAM = "DAXA 모범사례 제4조①3나·제11조①6호 관련(이 도구의 해석): 권한을 쥔 프로그램이 다시 배포됐거나 크기가 늘어남. 코드가 바뀌었는지, 바뀐 코드의 소스 확인 여부와 권한 동작을 다시 본다"
DAXA_STABLE_INFO = "DAXA 모범사례 제9조③(12쪽): 공개 자료를 분기 1회 이상 점검할 때 참고. 스테이블코인의 평소 발행·상환 범위로 보고 기록만 한다(이 도구의 기준)"
# 2026-11-30 사용자 결정: 발행 권한이 브릿지 프로그램 주소인 토큰(identify_bridges.py → data/bridge_mints.json)은
# 다른 체인에서 넘어올 때마다 공급이 는다. 공급 증가 등급을 한 단계 낮춘다(10% 이상 높음, 1% 이상 중간). 알림은 그대로 간다.
# 브릿지 취약점으로 담보 없이 발행된 사례가 있어 기록·알림을 끄지는 않는다.
BRIDGE_HIGH = 0.10
# 2026-11-30: Squads 제안 사전 경보. 제안은 실행 전이라 통제권 이전 자체는 아니다(이 도구의 분류).
DAXA_PRE = ("DAXA 모범사례 제4조④ 관련(이 도구의 분류: 사전 경보): 실행되면 관리계정 통제권 이전·추가, 발행, 프로그램 변경으로 "
            "이어질 수 있는 제안이다. 실행 전에 발행 주체에 내용과 목적을 확인")
DAXA_PRE_INFO = "DAXA 모범사례 제11조 관련(이 도구의 분류: 기록): 권한을 쥔 멀티시그의 제안 진행 기록. 분기 유지심사 때 참고"
# 2026-11-30: 브릿지 발행 출처 확인(bridge_provenance.py). 확인되면 중간, 30분 동안 확인 못 하면 높음.
PROV_WAIT_SEC = 1800
# 2026-11-30: 브릿지 프로그램 안 설정(관리자·상대 체인 주소·일시정지·승인 기준) 감시(read_program_settings.py).
DAXA_BRIDGE_CFG = ("DAXA 모범사례 제4조②13·④ 관련(이 도구의 해석): 발행 권한을 쥔 브릿지 프로그램의 관리 설정이 바뀜. "
                   "발행을 일으키는 상대 주소와 그 관리자는 실질 통제권이다. 변경 목적과 절차를 발행 주체에 확인")
PEER_RESCAN_SEC = 3600  # 상대 체인 주소 계정 목록을 다시 찾는 간격(getProgramAccounts)
DAXA_UNTRACED = ("DAXA 모범사례 제4조①1가·제11조①1호·③: 브릿지 발행 구조지만 상대 체인 출처를 30분 동안 확인하지 못함. "
                 "공시 없는 발행인지 확인, 해당(가능성 포함)하면 거래유의종목 지정 검토(조회 서비스 지연일 수도 있음)")
PRE_FRESH_DAYS = 30  # 감시 시작 때 이미 진행 중이던 제안은 이 기간 안에 올라온 것만 중간으로 알린다
DAXA_BRIDGE = ("DAXA 모범사례 제4조①1가 관련(이 도구의 분류): 발행 권한이 브릿지 프로그램 주소라 다른 체인에서 넘어온 물량일 가능성이 크다. "
               "상대 체인에서 같은 양이 잠기거나 소각됐는지 확인하고, 맞지 않으면 공시 없는 발행(제11조①1호·③ 거래유의종목)으로 검토")


# ---------------- 감시 목록 ----------------
def build_watchlist():
    mints = json.loads((DATA / "mints.json").read_text(encoding="utf-8"))
    auth = json.loads((DATA / "authorities.json").read_text(encoding="utf-8"))
    sq = json.loads((DATA / "squads.json").read_text(encoding="utf-8")) if (DATA / "squads.json").exists() else {}
    stable = ra.stablecoin_mints(DATA)
    tokens = {m["mint"]: {"symbol": m["symbol"], "native": m.get("native_solana") == "True", "stable": m["mint"] in stable}
              for m in mints if not m.get("error")}
    bf = DATA / "bridge_mints.json"
    for mint, b in (json.loads(bf.read_text(encoding="utf-8"))["mints"] if bf.exists() else {}).items():
        if mint in tokens:
            tokens[mint]["bridge"] = {"label": b["label"], "authority": b["authority"], "kind": b["kind"]}
    token_ms = sorted(a for a, v in auth.items() if v["kind"] == "spl_multisig")
    vault_of = {r["multisig"]: a for a, r in sq.items() if r.get("status") == "squads_확인"}
    # 권한을 쥔 프로그램(권한 PDA·멀티시그 서명자 PDA의 프로그램) 중 업그레이드 권한이 있는 것
    pp = json.loads((DATA / "pda_programs.json").read_text(encoding="utf-8")) if (DATA / "pda_programs.json").exists() else {"pdas": {}, "programs": {}}
    use = {}
    for m in mints:
        if m.get("error"):
            continue
        for k, v in m.items():
            if (k in ("mintAuthority", "freezeAuthority") or (k.startswith("ext.") and "uthority" in k)) and isinstance(v, str) and v in auth:
                use.setdefault(v, set()).add(m["symbol"])
                if auth[v]["kind"] == "spl_multisig":
                    for s in auth[v]["multisig_signers"]:
                        use.setdefault(s["address"], set()).add(m["symbol"])
    programs, extra_labels = {}, {}
    for pda, r in pp["pdas"].items():
        meta = pp["programs"].get(r.get("program") or "", {})
        up = meta.get("upgrade") or {}
        if meta.get("loader") == LOADER_UP and up.get("kind") not in (None, "none") and use.get(pda):
            programs.setdefault(r["program"], set()).update(use[pda])
    prog_label = {p: f"프로그램 {pp['programs'][p].get('name') or p[:8]}({'·'.join(sorted(t))})" for p, t in programs.items()}
    for p in programs:
        up = pp["programs"][p]["upgrade"]
        if up.get("kind") == "squads" and up.get("multisig"):
            vault_of.setdefault(up["multisig"], up["address"])
            extra_labels.setdefault(up["address"], prog_label[p] + " 업그레이드 권한")
    squads_ms = sorted(vault_of)
    return {"tokens": tokens, "token_multisigs": token_ms, "squads_multisigs": squads_ms, "vault_of": vault_of,
            "programs": sorted(programs), "program_labels": prog_label, "extra_labels": extra_labels}


# ---------------- 스냅샷 ----------------
def strip_volatile(state):
    if isinstance(state, dict):
        return {k: strip_volatile(v) for k, v in state.items() if not any(x in k for x in VOLATILE_KEYS)}
    return state


def snap_mint(acct):
    if acct is None:
        return None
    info = acct["data"]["parsed"]["info"]
    return {"program": acct["owner"], "mintAuthority": info.get("mintAuthority"),
            "freezeAuthority": info.get("freezeAuthority"), "supply": int(info["supply"]),
            "decimals": info["decimals"],
            "ext": {e["extension"]: strip_volatile(e.get("state") or {}) for e in info.get("extensions") or []}}


def snap_token_multisig(acct):
    if acct is None:
        return None
    raw = base64.b64decode(acct["data"][0])
    m, n = raw[0], raw[1]
    return {"m": m, "n": n, "signers": [ra.b58encode(raw[3 + 32 * i:35 + 32 * i]) for i in range(n)]}


def snap_squads(acct):
    if acct is None:
        return None
    d = rs.decode_multisig(base64.b64decode(acct["data"][0]))
    return {"threshold": d["threshold"], "time_lock_sec": d["time_lock_sec"], "config_authority": d["config_authority"],
            "members": sorted([m["key"], m["mask"]] for m in d["members"]), "voters": d["voters"]}


def get_slices(addrs, length):
    """계정 머리 length바이트만 읽는다(프로그램 데이터는 크므로)."""
    out = {}
    for i in range(0, len(addrs), 100):
        chunk = addrs[i:i + 100]
        vals = ra.rpc("getMultipleAccounts", [chunk, {"encoding": "base64", "commitment": ra.COMMITMENT,
                                                     "dataSlice": {"offset": 0, "length": length}}])["value"]
        if len(vals) != len(chunk):
            raise RuntimeError("응답 개수 불일치")
        out.update(zip(chunk, vals))
    return out


def snap_programs(pids):
    """프로그램 → {업그레이드 권한, 배포 슬롯}. 못 읽으면 None."""
    accts = get_slices(pids, 36)
    pdata = {}
    for p in pids:
        a = accts.get(p)
        if a and a["owner"] == LOADER_UP:
            raw = base64.b64decode(a["data"][0])
            if int.from_bytes(raw[:4], "little") == 2:  # Program { programdata_address }
                pdata[p] = ra.b58encode(raw[4:36])
    pd = get_slices(sorted(set(pdata.values())), 45) if pdata else {}
    out = {}
    for p in pids:
        d = pd.get(pdata.get(p, ""))
        body = base64.b64decode(d["data"][0]) if d else b""
        if len(body) < 45 or int.from_bytes(body[:4], "little") != 3:  # ProgramData
            out[p] = None
            continue
        out[p] = {"slot": int.from_bytes(body[4:12], "little"),
                  "upgrade_authority": ra.b58encode(body[13:45]) if body[12] == 1 else None}
    return out


def take_snapshot(w):
    mint_addrs = list(w["tokens"])
    parsed = ra.get_accounts(mint_addrs, "jsonParsed")
    raw = ra.get_accounts(w["token_multisigs"] + w["squads_multisigs"], "base64")
    snap = {"taken_at": datetime.now(KST).isoformat(timespec="seconds"),
            "mints": {a: snap_mint(parsed[a]) for a in mint_addrs},
            "token_multisigs": {a: snap_token_multisig(raw[a]) for a in w["token_multisigs"]},
            "squads": {a: snap_squads(raw[a]) for a in w["squads_multisigs"]},
            "squads_idx": rp.multisig_indexes({a: base64.b64decode(raw[a]["data"][0]) for a in w["squads_multisigs"] if raw[a]}),
            "programs": snap_programs(w.get("programs") or [])}
    missing = [a for grp in ("mints", "token_multisigs", "squads", "programs") for a, v in snap[grp].items() if v is None]
    return snap, missing


# ---------------- 비교 규칙 (순수 함수) ----------------
def ev(sev, token, what, before, after, daxa, addr):
    return {"severity": sev, "token": token, "what": what, "before": before, "after": after, "daxa": daxa,
            "address": addr}


def diff_mint(sym, addr, a, b, stable=False, bridge=None):
    """bridge: {"label", "authority"} — 발행 권한이 브릿지 프로그램 주소로 확인된 토큰. 그 권한이 그대로일 때만 쓴다."""
    out = []
    if a is None or b is None:
        if a is not None and b is None:
            out.append(ev("치명", sym, "민트 계정을 읽을 수 없음(닫힘?)", "있음", "없음", DAXA_UNREAD, addr))
        return out
    for role, ko in (("mintAuthority", "추가 발행 권한"), ("freezeAuthority", "동결 권한")):
        x, y = a[role], b[role]
        if x == y:
            continue
        if y is None:
            out.append(ev("정보", sym, f"{ko} 해제", x, None, DAXA_MAINT, addr))
        elif x is None:
            out.append(ev("치명", sym, f"{ko}이 없던 상태에서 생김(비정상)", None, y, DAXA_RECHECK, addr))
        else:
            out.append(ev("높음", sym, f"{ko} 보유자 변경", x, y, DAXA_RECHECK, addr))
    if b["supply"] > a["supply"] and a["supply"] > 0 and (b["supply"] - a["supply"]) / a["supply"] >= SUPPLY_JUMP:
        pct = (b["supply"] - a["supply"]) / a["supply"] * 100
        shown = f"{math.floor(pct * 100) / 100:.2f}%"  # 반올림하면 등급 기준을 넘은 것처럼 보일 수 있어 버림
        if stable:
            sev = "치명" if pct >= STABLE_CRIT * 100 else "높음" if pct >= STABLE_HIGH * 100 else "정보"
            e = ev(sev, sym, f"공급량 {shown} 증가(직전 비교 이후, 스테이블코인)", a["supply"], b["supply"],
                   DAXA_STABLE_INFO if sev == "정보" else DAXA_SUPPLY, addr)
        elif bridge and a["mintAuthority"] == b["mintAuthority"] == bridge["authority"]:
            sev = "높음" if pct >= BRIDGE_HIGH * 100 else "중간"
            e = ev(sev, sym, f"공급량 {shown} 증가(직전 비교 이후, 브릿지 발행 구조: {bridge['label']})", a["supply"], b["supply"],
                   DAXA_BRIDGE, addr)
            e["bridge"] = bridge["label"]
        else:
            sev = "치명" if pct >= 10 else "높음"  # 실무자 검토 반영: 실제 희석이 큰 대량 발행은 치명
            e = ev(sev, sym, f"공급량 {shown} 증가(직전 비교 이후)", a["supply"], b["supply"], DAXA_SUPPLY, addr)
        e["decimals"] = b.get("decimals")
        out.append(e)
    for name in sorted(set(a["ext"]) | set(b["ext"])):
        x, y = a["ext"].get(name), b["ext"].get(name)
        if x == y:
            continue
        sev = "높음" if name in HIGH_EXT else "낮음" if name in LOW_EXT else "중간"
        what = f"확장 '{name}' " + ("추가됨" if x is None else "사라짐" if y is None else "설정 변경")
        control = name == "permanentDelegate"  # 남의 토큰을 옮길 수 있는 권한자가 생기거나 바뀜 = 통제권 추가
        if name == "transferHook" and x and y and not x.get("programId") and y.get("programId"):
            what, sev, control = "전송 훅이 켜짐(프로그램 연결)", "높음", True
        out.append(ev(sev, sym, what, x, y, DAXA_RECHECK if control else DAXA_MAINT, addr))
    return out


def diff_token_multisig(label, addr, a, b):
    if a is None or b is None or a == b:
        return [] if a == b or a is None else [ev("치명", label, "멀티시그 계정을 읽을 수 없음", "있음", "없음", DAXA_UNREAD, addr)]
    out = []
    if (a["m"], a["n"]) != (b["m"], b["n"]):
        if b["m"] < a["m"]:
            sev = "치명" if b["m"] == 1 else "높음"
            out.append(ev(sev, label, "내장 멀티시그 서명 기준 낮아짐", f"{a['m']}/{a['n']}", f"{b['m']}/{b['n']}", DAXA_RECHECK, addr))
        else:  # 재감사 지적: 기준이 올라가는 변화는 Squads와 같이 중간·유지심사 쪽
            out.append(ev("중간", label, "내장 멀티시그 서명 기준 변경", f"{a['m']}/{a['n']}", f"{b['m']}/{b['n']}", DAXA_MAINT, addr))
    if sorted(a["signers"]) != sorted(b["signers"]):
        out.append(ev("높음", label, "내장 멀티시그 서명자 변경", a["signers"], b["signers"], DAXA_RECHECK, addr))
    return out


def diff_squads(label, addr, a, b):
    if a is None or b is None or a == b:
        return [] if a == b or a is None else [ev("치명", label, "Squads 멀티시그 계정을 읽을 수 없음", "있음", "없음", DAXA_UNREAD, addr)]
    out = []
    if b["threshold"] < a["threshold"]:
        sev = "치명" if b["threshold"] == 1 else "높음"
        out.append(ev(sev, label, "Squads 승인 기준 낮아짐", f"{a['threshold']}/{a['voters']}", f"{b['threshold']}/{b['voters']}", DAXA_RECHECK, addr))
    elif b["threshold"] != a["threshold"] or b["voters"] != a["voters"]:
        out.append(ev("중간", label, "Squads 승인 기준 변경", f"{a['threshold']}/{a['voters']}", f"{b['threshold']}/{b['voters']}", DAXA_MAINT, addr))
    if b["time_lock_sec"] < a["time_lock_sec"]:  # 통제권 이전·추가는 아니므로 유지심사 쪽 조항(문장 감사 A19)
        out.append(ev("높음", label, "Squads 타임락 줄어듦", a["time_lock_sec"], b["time_lock_sec"], DAXA_MAINT, addr))
    if b["config_authority"] != a["config_authority"]:
        sev = "높음" if b["config_authority"] else "정보"
        out.append(ev(sev, label, "Squads 구성 변경 관리자 " + ("생김/바뀜" if b["config_authority"] else "없어짐(자율)"),
                      a["config_authority"], b["config_authority"], DAXA_RECHECK if b["config_authority"] else DAXA_MAINT, addr))
    if a["members"] != b["members"]:
        ka, kb = {m[0] for m in a["members"]}, {m[0] for m in b["members"]}
        out.append(ev("높음", label, "Squads 구성원 변경", f"{len(ka)}명",  # 재감사 지적: 맞바꾸면 수만 보면 안 바뀐 것처럼 보임
                      f"{len(kb)}명(빠짐 {len(ka - kb)}, 새로 {len(kb - ka)}, 권한만 바뀜 {sum(1 for m in b['members'] if m[0] in ka and m not in a['members'])})",
                      DAXA_RECHECK, addr))
    return out


def diff_program(label, pid, a, b):
    """권한을 쥔 프로그램: 업그레이드 권한 변경, 배포 슬롯 바뀜(다시 배포 또는 크기 늘림)."""
    if a is None or b is None or a == b:
        return [] if a == b or a is None else [ev("치명", label, "권한을 쥔 프로그램을 읽을 수 없음(닫힘?)", "있음", "없음", DAXA_UNREAD, pid)]
    out = []
    x, y = a["upgrade_authority"], b["upgrade_authority"]
    if x != y:
        if y is None:
            out.append(ev("정보", label, "프로그램 업그레이드 권한 해제(수정 불가가 됨)", x, None, DAXA_MAINT, pid))
        else:
            out.append(ev("높음", label, "프로그램 업그레이드 권한 보유자 변경", x, y, DAXA_RECHECK, pid))
    if b["slot"] != a["slot"]:
        out.append(ev("높음", label, "권한을 쥔 프로그램의 배포 슬롯이 바뀜(다시 배포 또는 크기 늘림)", f"배포 슬롯 {a['slot']}", f"배포 슬롯 {b['slot']}", DAXA_PROGRAM, pid))
    return out


def diff_all(prev, cur, w, holders_of):
    events = []
    for a, b_snap in cur["mints"].items():
        t = w["tokens"][a]
        events += diff_mint(t["symbol"], a, prev["mints"].get(a), b_snap, t.get("stable", False), t.get("bridge"))
    for a, b_snap in cur["token_multisigs"].items():
        events += diff_token_multisig(holders_of.get(a, a[:8]), a, prev["token_multisigs"].get(a), b_snap)
    for a, b_snap in cur["squads"].items():
        events += diff_squads(holders_of.get(w["vault_of"].get(a), a[:8]), a, prev["squads"].get(a), b_snap)
    for p, b_snap in (cur.get("programs") or {}).items():  # 이전 상태에 없으면 기준만 잡는다
        events += diff_program((w.get("program_labels") or {}).get(p, p[:8]), p, (prev.get("programs") or {}).get(p), b_snap)
    return sorted(events, key=lambda e: SEV_ORDER[e["severity"]])


def rescan_peers(tg, box):
    """상대 체인 주소·검증 경로 계정 목록을 다시 찾는다(따로 도는 스레드용). 결과는 box["result"] = (meta, vmeta, 오류)."""
    try:
        meta = rps.scan_peers(tg)
        box["result"] = (meta, rps.scan_verify(tg, meta), None)
    except Exception as ex:
        box["result"] = (None, None, ex)


IMPACT_DEV_WATCH = None  # devnet이면 main()이 시연 감시 목록 경로를 넣는다(미리보기 전에 시연 토큰을 체인에서 다시 읽음)


def impact_of(ms, it):
    """제안 영향 미리보기(2026-12-01): (문장, 치명인지 = build_dashboard.preview_critical).
    build_dashboard의 권한 지도 사본에 제안 내용을 적용해 다시 센다. 실패해도 감시는 계속한다."""
    if not it.get("effects"):
        return "", False
    try:
        import build_dashboard as bd
        if IMPACT_DEV_WATCH:  # devnet 시연 토큰은 메인넷 권한 지도에 없다 → 지금 상태를 읽어 넣는다
            import report
            w, _ = build_watchlist_demo(IMPACT_DEV_WATCH)
            toks = [{"mint": m, "symbol": t["symbol"]} for m, t in w["tokens"].items()]
            report.read_live(toks, "devnet")
            bd.set_live_tokens(toks)
        rows, notes = bd.proposal_impact(ms, it["effects"])
        return (bd.impact_text(rows, notes + rp.blockers(it), bd.will_fail(it["effects"], it)),
                bd.preview_critical(it["effects"], rows, it))
    except Exception as ex:
        return f"실행되면 최소 서명: 계산하지 못함({type(ex).__name__})", False


def diff_proposals(prev, cur, w, holders_of, thresholds, now_ts=None):
    """Squads 제안 비교. prev·cur: read_proposals 결과. 처음 보는 멀티시그는 진행 중인 높음 제안만 알린다
    (최근 PRE_FRESH_DAYS일 안이면 중간, 그보다 오래됐으면 정보)."""
    now_ts = now_ts or time.time()
    out = []
    for ms, c in (cur or {}).items():
        label = holders_of.get(w.get("vault_of", {}).get(ms), ms[:8]) + " Squads"
        th = thresholds.get(ms)
        p = (prev or {}).get(ms)
        for i, it in sorted(c["items"].items(), key=lambda x: int(x[0])):
            ko = rp.STATUS_KO.get(it["status"], it["status"])
            head = f"Squads 제안 #{i} {ko}(승인 {it['approved']}" + (f"/{th}" if th else "") + "): " + "; ".join(it["lines"])
            lvl = it["level"] if it["level"] in ("치명", "높음", "중간") else "정보"
            daxa = DAXA_PRE if lvl in ("치명", "높음", "중간") else DAXA_PRE_INFO
            if p is None:  # 감시 시작
                if it["status"] in rp.PENDING and lvl in ("치명", "높음"):
                    fresh = it.get("status_ts") and now_ts - it["status_ts"] <= PRE_FRESH_DAYS * 86400
                    when = datetime.fromtimestamp(it["status_ts"], KST).strftime("%Y-%m-%d") if it.get("status_ts") else "시각 없음"
                    out.append(ev("중간" if fresh else "정보", label, f"(감시 시작 때 이미 진행 중, {when}부터) " + head, "새 제안", ko,
                                  DAXA_PRE if fresh else DAXA_PRE_INFO, it.get("proposal")))
                continue
            q = (p.get("items") or {}).get(i)
            if q is None and int(i) <= p.get("tx_index", 0) and not p.get("full"):
                # 읽는 범위를 1번부터로 넓혀(2026-12-01 저녁) 처음 읽은 오래된 진행 중 제안: 감시 시작 때와 같게 다룬다
                if it["status"] in rp.PENDING and lvl in ("치명", "높음"):
                    fresh = it.get("status_ts") and now_ts - it["status_ts"] <= PRE_FRESH_DAYS * 86400
                    when = datetime.fromtimestamp(it["status_ts"], KST).strftime("%Y-%m-%d") if it.get("status_ts") else "시각 없음"
                    out.append(ev("중간" if fresh else "정보", label, f"(읽는 범위를 넓혀 처음 읽음, {when}부터 진행 중) " + head, "새 제안", ko,
                                  DAXA_PRE if fresh else DAXA_PRE_INFO, it.get("proposal")))
                continue
            warn = it["status"] in rp.PENDING and (q is None and int(i) > p.get("tx_index", 0) or
                                                   q is not None and q["status"] != it["status"] and it["status"] == "Approved")
            if warn:  # 사전 경보에는 실행되면 최소 서명이 어떻게 바뀌는지 붙인다. 1명으로 줄면 치명.
                txt, to_one = impact_of(ms, it)
                if txt:
                    head += " · " + txt
                ex = rp.exec_note(it, len(rp.invalidated_by(c["items"], i)))  # 모의 실행·Squads 실행 검사(2026-12-01)
                if ex:
                    head += " · " + ex
                if to_one:
                    lvl, daxa = "치명", DAXA_PRE
            if q is None:
                if int(i) > p.get("tx_index", 0) and it["status"] in rp.PENDING:
                    out.append(ev(lvl, label, "사전 경보: " + head, "새 제안", ko, daxa, it.get("proposal")))
                elif int(i) > p.get("tx_index", 0):  # 같은 주기 안에 올라와 바로 실행·취소된 제안: 사전 경보를 못 냄
                    # 2026-11-30: 높음 이상 내용이 사전 경보 없이 실행됐으면 그 사실만으로 알린다(중간). 결과 권한 변화는 따로 잡힌다.
                    done_hi = lvl in ("치명", "높음") and it["status"] == "Executed"
                    out.append(ev("중간" if done_hi else "정보", label,
                                  ("사전 경보 없이 실행됨(직전 확인 뒤 올라와 바로 끝남) " if done_hi else "(직전 확인 뒤 올라와 바로 끝남, 사전 경보 없음) ") + head,
                                  "새 제안", ko, DAXA_PRE if done_hi else DAXA_PRE_INFO, it.get("proposal")))
                continue
            if q["status"] != it["status"]:
                if it["status"] == "Approved":
                    out.append(ev(lvl, label, "사전 경보: " + head, rp.STATUS_KO.get(q["status"], q["status"]), ko, daxa, it.get("proposal")))
                else:
                    out.append(ev("정보", label, head, rp.STATUS_KO.get(q["status"], q["status"]), ko, DAXA_PRE_INFO, it.get("proposal")))
            elif it["approved"] > q["approved"] and lvl in ("치명", "높음"):
                out.append(ev("정보", label, f"제안 #{i} 승인 {q['approved']} → {it['approved']}명: " + "; ".join(it["lines"]),
                              q["approved"], it["approved"], DAXA_PRE_INFO, it.get("proposal")))
    # 감시 민트를 건드리는 제안이면 그 민트를 붙인다(검토 자료를 그 토큰으로 만들 수 있게)
    mint_of = {it.get("proposal"): (it.get("mints") or [None])[0] for c in (cur or {}).values() for it in c["items"].values()}
    for e in out:
        if mint_of.get(e["address"]):
            e["mint"] = mint_of[e["address"]]
    return out


def apply_provenance(events, prev, cur, w, check=None, now_ts=None):
    """브릿지 공급 증가 사건에 출처 확인을 붙이고, 확인 대기 목록을 다시 본다. 돌려줌: (새 사건, 다음 대기 목록).
    check는 시험용으로 바꿔 끼운다(기본 bp.check)."""
    check = check or bp.check
    now_ts = now_ts or time.time()
    extra, pending = [], []
    for e in events:
        if not e.get("bridge"):
            continue
        t = w["tokens"].get(e["address"], {})
        b = t.get("bridge") or {}
        job = {"mint": e["address"], "symbol": e["token"], "kind": b.get("kind"), "authority": b.get("authority"),
               "since": prev["taken_at"], "until": cur["taken_at"], "increase": e["after"] - e["before"],
               "decimals": e.get("decimals"), "first": now_ts, "label": b.get("label")}
        try:
            p = check(job["kind"], job["mint"], job["authority"], job["since"], job["until"], job["increase"])
        except Exception as ex:  # RPC·조회 오류는 대기로 둔다
            p = {"status": "대기", "method": bp.METHOD.get(job["kind"]), "txs": [], "partial": True, "error": type(ex).__name__}
        e["provenance"] = {k: p.get(k) for k in ("status", "method", "minted", "traced", "partial")}
        e["provenance"]["txs"] = [{k: r.get(k) for k in ("sig", "amount", "src", "src_tx", "status", "dvn")} for r in p.get("txs") or []]
        e["what"] += " · " + bp.summary(p, e.get("decimals"))
        if p["status"] == "확인" and SEV_ORDER[e["severity"]] < SEV_ORDER["중간"]:
            e["severity"] = "중간"
        if p["status"] == "대기":
            pending.append(job)
    for job in (prev.get("provenance_pending") or []):
        try:
            p = check(job["kind"], job["mint"], job["authority"], job["since"], job["until"], job["increase"])
        except Exception as ex:
            p = {"status": "대기", "method": bp.METHOD.get(job["kind"]), "txs": [], "partial": True, "error": type(ex).__name__}
        when = f"{job['until'][11:16]} 감지분"
        if p["status"] == "확인":
            e = ev("정보", job["symbol"], f"공급 증가({when}) " + bp.summary(p, job.get("decimals")), job["increase"], job["increase"],
                   DAXA_BRIDGE, job["mint"])
        elif now_ts - job["first"] >= PROV_WAIT_SEC:
            e = ev("높음", job["symbol"], f"공급 증가 출처 미확인(브릿지 발행 구조: {job.get('label')}, {when}, 30분 경과) · "
                   + bp.summary(p, job.get("decimals")), job["increase"], job["increase"], DAXA_UNTRACED, job["mint"])
        else:
            pending.append(job)
            continue
        e["decimals"] = job.get("decimals")
        e["provenance"] = {k: p.get(k) for k in ("status", "method", "minted", "traced", "partial")}
        e["provenance"]["txs"] = [{k: r.get(k) for k in ("sig", "amount", "src", "src_tx", "status", "dvn")} for r in p.get("txs") or []]
        extra.append(e)
    return extra, pending


def diff_settings(prev, cur, tg, meta):
    """브릿지 프로그램 안 설정 비교. prev가 없으면(처음) 기준만 잡는다."""
    out = []
    if not prev or not cur:
        return out
    ps, pp = prev.get("settings") or {}, prev.get("peers") or {}
    lab = lambda a: f"{'·'.join(tg[a]['tokens'])} 브릿지 설정({rps.KIND_KO[tg[a]['kind']]})" if a in tg else a[:8]
    for a, b in (cur.get("settings") or {}).items():
        if a not in ps:
            continue  # 새로 넣은 대상은 기준만
        x = ps[a]
        if b is None or "error" in b:
            if x and "error" not in x:
                out.append(ev("치명", lab(a), "브릿지 설정 계정을 읽을 수 없음(닫힘?)", "있음", "없음", DAXA_UNREAD, a))
            continue
        if not x or "error" in x:
            continue
        for f in ("admin", "owner"):
            if f in b and b[f] != x.get(f):
                key = bool(b[f]) and ra.on_curve(b[f])
                out.append(ev("치명" if key else "높음", lab(a), "브릿지 관리자 변경" + (" → 개인 키 하나" if key else ""),
                              x.get(f), b[f], DAXA_BRIDGE_CFG, a))
        for f, ko in (("pending_owner", "소유권 이전 대기 주소"), ("proposed_owner", "소유권 이전 제안 주소")):
            if f in b and b[f] != x.get(f):
                out.append(ev("중간" if b[f] else "정보", lab(a), f"{ko} " + ("지정(이전 진행 중)" if b[f] else "해제"),
                              x.get(f), b[f], DAXA_BRIDGE_CFG if b[f] else DAXA_MAINT, a))
        if "paused" in b and b["paused"] != x.get("paused"):
            out.append(ev("중간", lab(a), "브릿지 일시정지 " + ("켜짐" if b["paused"] else "풀림"), x.get("paused"), b["paused"], DAXA_MAINT, a))
        if "threshold" in b and b["threshold"] != x.get("threshold"):
            lower = b["threshold"] < (x.get("threshold") or 0)
            out.append(ev("높음" if lower else "중간", lab(a), "브릿지 메시지 승인 기준(중계기 수) " + ("낮아짐" if lower else "바뀜"),
                          x.get("threshold"), b["threshold"], DAXA_BRIDGE_CFG if lower else DAXA_MAINT, a))
        if "enabled_transceivers" in b and b["enabled_transceivers"] != x.get("enabled_transceivers"):
            out.append(ev("중간", lab(a), "브릿지 중계기 구성 변경", x.get("enabled_transceivers"), b["enabled_transceivers"], DAXA_MAINT, a))
        if "mode" in b and b["mode"] != x.get("mode"):
            out.append(ev("높음", lab(a), "브릿지 방식(잠금·소각) 변경", x.get("mode"), b["mode"], DAXA_BRIDGE_CFG, a))
        if "native_minter" in b and b["native_minter"] != x.get("native_minter"):
            if b["native_minter"]:
                key = ra.on_curve(b["native_minter"])
                out.append(ev("치명" if key else "높음", lab(a), "OFT 직접 발행 주소 변경" + (" → 개인 키 하나" if key else ""),
                              x.get("native_minter"), b["native_minter"], DAXA_BRIDGE_CFG, a))
            else:
                out.append(ev("정보", lab(a), "OFT 직접 발행 주소 해제", x.get("native_minter"), None, DAXA_MAINT, a))
        if "router" in b and b["router"] != x.get("router"):
            out.append(ev("높음", lab(a), "CCIP 풀 라우터 변경", x.get("router"), b["router"], DAXA_BRIDGE_CFG, a))
        if "rate_limit_admin" in b and b["rate_limit_admin"] != x.get("rate_limit_admin"):
            out.append(ev("중간", lab(a), "CCIP 풀 한도 관리자 변경", x.get("rate_limit_admin"), b["rate_limit_admin"], DAXA_MAINT, a))
        for f, ko in (("pauser", "일시정지 권한자"), ("unpauser", "일시정지 해제 권한자"), ("rebalancer", "재조정 권한자"),
                      ("default_fee_bps", "기본 수수료"), ("list_enabled", "허용 목록 사용"), ("allow_list", "허용 목록")):
            if f in b and b[f] != x.get(f):
                out.append(ev("정보", lab(a), f"브릿지 {ko} 변경", x.get(f), b[f], DAXA_MAINT, a))
    cp = cur.get("peers") or {}
    gone = [p for p, v in cp.items() if v is None and pp.get(p)]
    if len(gone) > MISSING_STOP:  # 한꺼번에 많이 못 읽으면 RPC 이상으로 보고 상대 주소 비교는 건너뛴다
        print(f"  상대 체인 주소 계정 {len(gone)}개를 못 읽음 → 이번 비교에서 상대 주소는 건너뜀")
        return out
    for p, v in cp.items():
        m = meta.get(p) or {}
        owner = m.get("owner")
        prog = m.get("program") or "????????"
        name = lab(owner) if owner else f"프로그램 {prog[:4]}…{prog[-4:]} 브릿지 설정(소속 미확인)"
        ch = m.get("chain") or "체인 미확인"
        if p not in pp:
            if v:
                out.append(ev("중간", name, f"새 상대 체인 연결({ch})", None, v.get("address"), DAXA_BRIDGE_CFG, p))
            continue
        q = pp[p]
        if v is None:
            if q:
                out.append(ev("정보", name, f"상대 체인 설정 계정 없어짐({ch})", q.get("address"), None, DAXA_MAINT, p))
            continue
        if q is None:
            out.append(ev("중간", name, f"상대 체인 연결 다시 생김({ch})", None, v.get("address"), DAXA_BRIDGE_CFG, p))
            continue
        if v.get("address") != q.get("address"):
            out.append(ev("높음", name, f"상대 체인 주소 변경({ch}): 이 주소에서 온 메시지에 발행된다", q.get("address"), v.get("address"),
                          DAXA_BRIDGE_CFG, p))
        if m.get("kind") == "oft_store" and v.get("inbound") != q.get("inbound"):  # devtools OFT: 받기 한도
            up = v.get("inbound") is None or (v["inbound"][0] > (q.get("inbound") or [0, 0])[0])
            out.append(ev("중간" if up else "정보", name, f"받기 한도 변경({ch})" + (" → 한도 없음" if v.get("inbound") is None else ""),
                          q.get("inbound"), v.get("inbound"), DAXA_MAINT, p))
        if m.get("kind") == "oft_config" and "outbound" in q and v.get("outbound") != q.get("outbound"):
            # LayerZero-v2 OFT의 Peer 한도는 보낼 때 쓰고 받을 때 다시 찬다(send.rs try_consume, lz_receive.rs refill) → 보내기 한도
            out.append(ev("정보", name, f"보내기 한도 변경({ch})", q.get("outbound"), v.get("outbound"), DAXA_MAINT, p))
    return out


DAXA_VERIFY = ("DAXA 모범사례 제4조②13·④ 관련(이 도구의 해석): 발행을 일으키는 브릿지 메시지를 누가 검증하는지가 바뀜. "
               "검증자를 줄이거나 바꾸면 위조 메시지로 발행될 수 있다. 변경 목적과 절차를 발행 주체에 확인")


def dvn_names(xs):
    return ", ".join(rps.DVN_NAME.get(x, f"{x[:4]}…") for x in sorted(xs)) or "없음"


def diff_verify(prev, cur, tg, vmeta):
    """브릿지 검증 경로 비교(2026-11-30). LayerZero: 엔드포인트 위임자, 받기 라이브러리, 실제로 쓰이는 받기 검증자(DVN).
    Wormhole NTT: 중계기 상대 주소. prev에 검증 경로가 없으면(처음·옛 상태) 기준만 잡는다."""
    out = []
    if not prev or not cur or "verify" not in prev or "verify" not in cur:
        return out
    pv, cv = prev["verify"] or {}, cur["verify"] or {}
    if sum(1 for a, v in cv.items() if v is None and pv.get(a)) > MISSING_STOP:
        print("  검증 경로 계정을 한꺼번에 많이 못 읽음 → 이번 비교에서 검증 경로는 건너뜀")
        return out
    known = {a: m for a, m in vmeta.items() if a in pv}  # 지난번에도 본 계정만 비교(새로 찾은 경로는 기준만)
    P, C = rps.verify_paths(tg, known, pv), rps.verify_paths(tg, known, cv)
    lab = lambda o: f"{'·'.join(tg[o]['tokens'])} 브릿지 검증(LayerZero)" if o in tg else o[:8]
    for k, c in C.items():
        q = P.get(k)
        if not q:
            continue
        o = c["owner"]
        if k.endswith("|delegate"):
            if q["delegate"] and c["delegate"] and q["delegate"] != c["delegate"]:
                key = ra.on_curve(c["delegate"])
                out.append(ev("치명" if key else "높음", lab(o), "엔드포인트 위임자 변경(검증자·받기 라이브러리를 혼자 바꿀 수 있는 자리)"
                              + (" → 개인 키 하나" if key else ""), q["delegate"], c["delegate"], DAXA_VERIFY, o))
            continue
        ch = c["chain"] or f"eid {c['eid']}"
        if q["lib"] and c["lib"] and q["lib"] != c["lib"]:
            if c["lib_name"] == "막기(받기 차단)":
                sev, what = "중간", f"받기 막힘({ch}): 받기 라이브러리를 막기로 바꿈"
            elif c["lib_name"] == "ULN302(기본 검증)":
                sev, what = "중간", f"받기 라이브러리를 기본 검증(ULN302)으로 되돌림({ch})"
            else:
                sev, what = "높음", f"받기 라이브러리 변경({ch}): 기본 검증(ULN302)이 아닌 라이브러리"
            out.append(ev(sev, lab(o), what, q["lib"], c["lib"], DAXA_VERIFY, o))
        pu, cu = q["uln"] or {}, c["uln"] or {}
        if q["lib_name"] == "ULN302(기본 검증)" and c["lib_name"] == "ULN302(기본 검증)" and pu != cu:
            p_req, c_req = set(pu.get("required_dvns", [])), set(cu.get("required_dvns", []))
            p_opt, c_opt = set(pu.get("optional_dvns", [])), set(cu.get("optional_dvns", []))
            weaker = bool(p_req - c_req) or c["dvn_need"] < q["dvn_need"] or (
                cu.get("optional_dvn_threshold", 0) < pu.get("optional_dvn_threshold", 0)) or bool(p_opt - c_opt and cu.get("optional_dvn_threshold"))
            src = " · LayerZero 기본 설정이 바뀜" if cu.get("source") == "기본" and pu.get("source") == "기본" else ""
            if p_req != c_req or p_opt != c_opt or pu.get("optional_dvn_threshold") != cu.get("optional_dvn_threshold"):
                what = (f"받기 검증자(DVN) 변경({ch}): 필요 {q['dvn_need']}곳 → {c['dvn_need']}곳, 필수 [{dvn_names(c_req)}]"
                        + (f", 빠짐 [{dvn_names(p_req - c_req)}]" if p_req - c_req else "") + src)
                # 2026-12-01: 검증자 한 곳만 속이면 메시지가 통과하는 설정으로 줄면 치명
                # (KelpDAO 2026-04-18: 필수 DVN 1곳 경로에서 위조 메시지로 rsETH 116,500개 유출, The Block 2026-04-20)
                single = weaker and c["dvn_need"] <= 1 < q["dvn_need"]
                if single:
                    what += " · 검증자 한 곳만 속이면 통과하는 설정(필요 1곳)"
                out.append(ev("치명" if single else "높음" if weaker else "중간", lab(o), what, q["dvn_need"], c["dvn_need"], DAXA_VERIFY, o))
            elif pu.get("confirmations") != cu.get("confirmations"):
                down = (cu.get("confirmations") or 0) < (pu.get("confirmations") or 0)
                out.append(ev("중간" if down else "정보", lab(o), f"받기 확인 블록 수 {'줄어듦' if down else '바뀜'}({ch}){src}",
                              pu.get("confirmations"), cu.get("confirmations"), DAXA_VERIFY if down else DAXA_MAINT, o))
    nlab = lambda o: f"{'·'.join(tg[o]['tokens'])} 브릿지 검증(Wormhole NTT 중계기)" if o in tg else (o or "")[:8]
    for a, m in vmeta.items():
        if m["kind"] != "ntt_tpeer":
            continue
        ch = m.get("chain") or "체인 미확인"
        x, y = pv.get(a), cv.get(a)
        if a not in pv:
            if y:
                out.append(ev("중간", nlab(m["owner"]), f"새 중계기 상대 주소({ch}): 이 주소가 보낸 메시지를 받는다", None, y.get("address"), DAXA_VERIFY, a))
        elif x and y and x.get("address") != y.get("address"):
            out.append(ev("높음", nlab(m["owner"]), f"중계기 상대 주소 변경({ch}): 이 주소가 보낸 메시지를 받는다", x.get("address"), y.get("address"),
                          DAXA_VERIFY, a))
        elif x and not y:
            out.append(ev("중간", nlab(m["owner"]), f"중계기 상대 주소 계정 없어짐({ch})", x.get("address"), None, DAXA_MAINT, a))
    return out


def holder_labels(w):
    """멀티시그 주소 → '토큰:권한' 이름표 (알림에 토큰 이름을 붙이려고)."""
    mints = json.loads((DATA / "mints.json").read_text(encoding="utf-8"))
    out = {}
    for m in mints:
        for k in ("mintAuthority", "freezeAuthority"):
            if m.get(k):
                out.setdefault(m[k], []).append(f"{m['symbol']} {'발행' if k == 'mintAuthority' else '동결'}")
    labels = {a: ", ".join(v) for a, v in out.items()}
    labels.update(w.get("extra_labels") or {})
    return labels


# ---------------- 새 보유자 판별 (사건이 있을 때만 RPC) ----------------
def strength(k):
    """권한 보유 모양의 세기(필요한 서명 수). 키 하나·1/n 멀티시그=1, m/n 멀티시그=m. PDA 등은 모름(None)."""
    if k is None:
        return None
    if k["kind"] == "key":
        return 1
    if k["kind"] == "spl_multisig":
        return int(k["multisig_m_of_n"].split("/")[0])
    return None


def enrich(events):
    holder_ev = [e for e in events if "보유자" in e["what"] and isinstance(e["after"], str) and len(e["after"]) >= 32]
    addrs = sorted({e["after"] for e in holder_ev} | {e["before"] for e in holder_ev if isinstance(e["before"], str)})
    if not addrs:
        return
    accts = ra.get_accounts(addrs, "base64")
    kinds = {a: ra.classify(a, accts[a]) for a in addrs}
    for e in holder_ev:
        k = kinds.get(e["after"])
        before_s, after_s = strength(kinds.get(e["before"])), strength(k)
        if before_s is not None and after_s is not None and after_s > before_s:
            e["after_kind"] = k["kind"] + (f" {k.get('multisig_m_of_n')}" if k.get("multisig_m_of_n") else "")
            e["severity"] = "중간"
            e["daxa"] = DAXA_RECORD
            e["what"] += f" (필요 서명 {before_s}명 → {after_s}명)"
            continue
        if before_s is not None and after_s is not None and after_s == before_s:
            # 2026-11-21 실제 사례(USDG·PYUSD 1/5 → 1/6): 필요 서명 수가 같으면 약해진 것이 아니다 → 높음 그대로
            e["after_kind"] = k["kind"] + (f" {k.get('multisig_m_of_n')}" if k.get("multisig_m_of_n") else "")
            e["what"] += f" (필요 서명 {after_s}명 그대로, 새 보유자 {e['after_kind']})"
            continue
        if k:
            e["after_kind"] = k["kind"] + (f" {k.get('multisig_m_of_n')}" if k.get("multisig_m_of_n") else "")
            if k["kind"] == "key":
                e["severity"] = "치명"
                e["what"] += " → 키 하나로 넘어감"
            elif k["kind"] == "spl_multisig" and k["multisig_m_of_n"].startswith("1/"):
                e["severity"] = "치명"
                e["what"] += f" → 1명 서명으로 실행되는 멀티시그({k['multisig_m_of_n']})로 넘어감"


# ---------------- 알림 ----------------
def load_env():
    p = HERE / ".env"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def fmt(e, at):
    short = lambda v: show_val(v, e.get("decimals"))
    s = f"[{e['severity']}] {e['token']}: {e['what']} ({short(e['before'])} → {short(e['after'])})"
    if e.get("after_kind"):
        s += f" / 새 보유자 유형: {e['after_kind']}"
    return s + f"\n  {at} · {e['daxa']}"


NOTIFY_MIN = "중간"  # 이 등급 이상만 보낸다(.env NOTIFY_MIN_SEVERITY로 바꿈). 정보·낮음은 기록만.


def explorer_link(addr, net, kind="address"):
    return f"https://explorer.solana.com/{kind}/{addr}" + ("?cluster=devnet" if net == "devnet" else "")


def show_val(v, decimals=None):
    """알림·기록에 쓰는 값 표기. 공급량은 소수점을 반영한 단위로 적는다(실무자 검토 5)."""
    if isinstance(v, int) and decimals is not None:
        return f"{v / 10 ** decimals:,.0f}"
    if isinstance(v, str) and len(v) > 20:
        return v[:6] + "…" + v[-4:]
    return f"{v:,}" if isinstance(v, int) else v


def alert_text(e, net):
    """알림 한 건. 비밀 값(웹훅 주소 등)은 절대 넣지 않는다."""
    short = lambda v: show_val(v, e.get("decimals"))
    lines = [f"[{e['severity']}] {e['token']}: {e['what']}",
             f"바뀐 값: {short(e['before'])} → {short(e['after'])}" + (f" (새 보유자 유형: {e['after_kind']})" if e.get("after_kind") else ""),
             e["daxa"],
             f"감지: {e['at'][:16].replace('T', ' ')} KST" + (f" (직전 비교 {e['since'][:16].replace('T', ' ')} 이후 변화)" if e.get("since") else "")
             + f", {'devnet 시험' if net == 'devnet' else '메인넷'}"]
    if e.get("address"):
        lines.append(f"탐색기: {explorer_link(e['address'], net)}")
    for x in (e.get("txs") or [])[:2]:  # {"sig","time","kinds","match"} (옛 기록은 문자열이나 [서명, 시각])
        sig = x["sig"] if isinstance(x, dict) else x[0] if isinstance(x, (list, tuple)) else x
        label = "이번 사건 거래" if isinstance(x, dict) and x.get("match") else "같은 15분 안 이 민트 거래"
        lines.append(f"{label}: {explorer_link(sig, net, 'tx')}")
    if e.get("report_file"):
        base = os.environ.get("DASHBOARD_URL", "").rstrip("/")
        lines.append(f"검토 자료: {base + '/reports/' + e['report_file'] if base else e['report_file']}")
    return "\n".join(lines)


def chunks(blocks, limit):
    """메시지 길이 제한(디스코드 2000자, 텔레그램 4096자) 안으로 나눈다."""
    out, cur = [], ""
    for b in blocks:
        b = b[:limit]
        add = b if not cur else "\n\n" + b
        if cur and len(cur) + len(add) > limit:
            out.append(cur)
            cur = b
        else:
            cur += add
    if cur:
        out.append(cur)
    return out


def _post(url, payload, label):
    """실패해도 주소(비밀 토큰이 들어 있음)를 오류 문구에 남기지 않는다."""
    try:
        r = requests.post(url, json=payload, timeout=20)
    except requests.RequestException as ex:
        raise RuntimeError(f"{label} 알림 실패: 연결 오류({type(ex).__name__})") from None
    if r.status_code >= 300:
        raise RuntimeError(f"{label} 알림 실패: HTTP {r.status_code}")


def notify(blocks, header):
    hook = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(), os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    sent = 0
    if hook:
        for c in chunks([header] + blocks, 1900):
            _post(hook, {"content": c, "allowed_mentions": {"parse": []}}, "디스코드")  # @everyone 등 호출 막음
            sent += 1
    if tok and chat:
        for c in chunks([header] + blocks, 3900):
            _post(f"https://api.telegram.org/bot{tok}/sendMessage",
                  {"chat_id": chat, "text": c, "disable_web_page_preview": True}, "텔레그램")
            sent += 1
    return sent


def to_notify(events):
    min_sev = os.environ.get("NOTIFY_MIN_SEVERITY", "").strip() or NOTIFY_MIN
    limit = SEV_ORDER.get(min_sev, SEV_ORDER[NOTIFY_MIN])
    return [e for e in events if SEV_ORDER[e["severity"]] <= limit]


# ---------------- 실행 ----------------
def cycle(w, labels, net="mainnet", ctx=None):
    cur, missing = take_snapshot(w)
    if ctx and ctx.get("ps_tg"):  # 브릿지 프로그램 안 설정(설정 계정을 못 읽으면 못 읽은 계정 수에 더한다)
        cur["prog_settings"] = rps.snapshot(ctx["ps_tg"], ctx["ps_meta"], ctx.get("ps_vmeta"))
        cur["prog_settings"].update(targets=ctx["ps_tg"], peer_meta=ctx["ps_meta"], verify_meta=ctx.get("ps_vmeta") or {})  # 대시보드가 쓰는 이름표
        missing += [a for a, v in cur["prog_settings"]["settings"].items() if v is None]
    if len(missing) > MISSING_STOP:
        raise RuntimeError(f"못 읽은 계정 {len(missing)}개 → RPC 이상으로 보고 상태 갱신 안 함: {missing[:3]}")
    if missing:  # 재감사 지적: 전에는 여기서 멈춰 '못 읽음' 사건 규칙이 한 번도 쓰이지 않았다
        print(f"  못 읽은 계정 {len(missing)}개(닫힘 등): {[m[:8] for m in missing]} → 사건으로 기록")
    pctx = dict(ctx or {}, squads_cfg=cur.get("squads") or {})  # 구성 변경 제안의 Squads 실행 검사에 지금 구성을 쓴다(2026-12-01)
    if not STATE.exists():
        cur["proposals"] = rp.read_proposals(cur["squads_idx"], pctx, None) if cur["squads_idx"] else {}
        save_state(cur)
        print(f"{cur['taken_at']} 기준 상태 저장 (민트 {len(cur['mints'])}, 내장 멀티시그 {len(cur['token_multisigs'])}, "
              f"Squads {len(cur['squads'])}, 프로그램 {len(cur.get('programs') or {})})")
        return []
    prev = json.loads(STATE.read_text(encoding="utf-8"))
    cur["proposals"] = rp.read_proposals(cur["squads_idx"], pctx, prev.get("proposals")) if cur["squads_idx"] else {}
    events = diff_all(prev, cur, w, labels)
    if ctx and ctx.get("ps_tg"):
        events += diff_settings(prev.get("prog_settings"), cur.get("prog_settings"), ctx["ps_tg"], ctx["ps_meta"])
        if ctx.get("ps_vmeta"):
            events += diff_verify(prev.get("prog_settings"), cur.get("prog_settings"), ctx["ps_tg"], ctx["ps_vmeta"])
    th = {m: (v or {}).get("threshold") for m, v in cur["squads"].items()}
    events = sorted(events + diff_proposals(prev.get("proposals"), cur["proposals"], w, labels, th), key=lambda e: SEV_ORDER[e["severity"]])
    enrich(events)
    if net == "mainnet":  # 브릿지 발행 출처 확인(검토 자료를 만들기 전에 붙인다)
        extra, cur["provenance_pending"] = apply_provenance(events, prev, cur, w)
        events = sorted(events + extra, key=lambda e: SEV_ORDER[e["severity"]])
    save_state(cur)
    print(f"{cur['taken_at']} 비교 완료: 사건 {len(events)}건 (이전 {prev['taken_at']})")
    record(events, cur["taken_at"], prev["taken_at"], net)
    return events


def record(events, at, since, net="mainnet"):
    """사건을 기록한다: 치명·높음 검토 자료 → events.jsonl → 화면 → 알림(중간 이상). 비교(cycle)와 실시간(realtime)이 같이 쓴다."""
    stamped = [{"at": at, "since": since, **e} for e in events]  # 직전 비교 시각(변화가 생긴 구간)
    serious = [e for e in stamped if e["severity"] in ("치명", "높음")]
    if serious:  # 치명·높음 사건은 권한 변화 검토 자료를 바로 만든다(실패해도 감시는 계속)
        try:
            import report
            for p in report.event_reports(serious, net):
                print(f"  검토 자료: {p.name}")
        except Exception as ex:
            print(f"  검토 자료를 만들지 못함: {ra.mask_secrets(ex)}")
    with open(EVENTS, "a", encoding="utf-8") as f:
        for e in stamped:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    for e in events:
        print(fmt(e, at))
    send = to_notify(stamped)
    if send:
        try:
            n = notify([alert_text(e, net) for e in send], f"권한 지도 알림: 사건 {len(send)}건")
            print(f"  알림 보냄({n}통)" if n else "  알림 설정 없음(.env) → 화면에만 표시")
        except Exception as ex:
            print(f"  {ra.mask_secrets(ex)}")


def realtime(batch, w, labels, net="mainnet", ctx=None):
    """웹소켓 알림 묶음 → 그 멀티시그의 제안만 다시 읽어 지난 상태와 비교한다(사전 경보를 몇 초 안에).
    만들기·승인·실행이 한 거래면 '사전 경보 불가(한 거래)'를 붙인다. 돌려줌: 전체 비교를 바로 돌려야 하면 True(실행·구성 직접 변경)."""
    infos = [(n, sw.classify(n)) for n in batch if n.get("ms")]
    ok = [(n, c) for n, c in infos if c]
    for n, c in ok:
        print(f"  실시간: {holders_of_ms(w, labels, n['ms'])} 거래 {n['sig'][:8]}… Squads 명령 {', '.join(c['names']) or '없음'}"
              + (" (한 거래로 만들기·승인·실행)" if c["bundle"] == "all" else ""), flush=True)
    if not ok or not STATE.exists():
        return bool(ok)
    prev = json.loads(STATE.read_text(encoding="utf-8"))
    prev_props = prev.get("proposals") or {}
    ms_set = sorted({n["ms"] for n, _ in ok if n["ms"] in prev_props})
    if ms_set:
        raw = ra.get_accounts(ms_set, "base64")
        idx = rp.multisig_indexes({m: base64.b64decode(raw[m]["data"][0]) for m in ms_set if raw.get(m)})
        sub_prev = {m: prev_props[m] for m in idx}
        cur = rp.read_proposals(idx, dict(ctx or {}, squads_cfg=prev.get("squads") or {}), sub_prev)
        th = {m: (prev.get("squads", {}).get(m) or {}).get("threshold") for m in idx}
        events = realtime_events(sub_prev, cur, ok, w, labels, th)
        enrich(events)
        prev_props.update(cur)
        prev["proposals"] = prev_props
        save_state(prev)
        now = datetime.now(KST).isoformat(timespec="seconds")
        if events:
            print(f"{now} 실시간 비교: 사건 {len(events)}건", flush=True)
            record(sorted(events, key=lambda e: SEV_ORDER[e["severity"]]), now, prev["taken_at"], net)
    return any(c["exec"] or c["direct"] for _, c in ok)


def realtime_events(prev_props, cur_props, ok, w, labels, thresholds):
    """제안 비교(diff_proposals)에 실시간 표시를 붙인다(순수 함수). ok: [(알림, classify 결과)]."""
    events = diff_proposals(prev_props, cur_props, w, labels, thresholds)
    bundled = {n["ms"]: n["sig"] for n, c in ok if c["bundle"] == "all"}
    sig_of = {n["ms"]: n["sig"] for n, c in ok}
    ms_of = {it.get("proposal"): m for m, c in cur_props.items() for it in c["items"].values()}
    for e in events:
        m = ms_of.get(e["address"])
        if sig_of.get(m):
            e["sig"] = sig_of[m]
        if m in bundled and e.get("after") == rp.STATUS_KO["Executed"]:
            e["what"] += f" · 한 거래로 만들기·승인·실행(사전 경보 불가, 거래 {bundled[m][:8]}…)"
        e["via"] = "실시간"
    return events


def realtime_other(batch, prev, names=None):
    """민트·토큰 내장 멀티시그 계정 알림과 프로그램 데이터 계정 거래 알림 → 바로 전체 비교를 돌릴 까닭 목록(순수 함수).
    민트: 공급 말고 다른 칸(권한·확장)이 지난 상태와 다르거나, 공급이 지난 비교보다 SUPPLY_JUMP 이상 늘었을 때.
    토큰 내장 멀티시그: 서명자·기준이 지난 상태와 다를 때. 프로그램 데이터 계정: 그 계정이 든 성공 거래(업그레이드·권한 변경)."""
    names = names or {}
    out = []
    for n in batch:
        tag, addr = n.get("tag"), n.get("addr")
        nm = names.get(addr) or (addr or "")[:8]
        if n.get("type") == "logs" and tag == "programdata" and n.get("err") is None:
            out.append(f"{nm} 프로그램 데이터 계정이 든 거래 {(n.get('sig') or '')[:8]}…")
        elif n.get("type") == "account" and tag == "mint":
            try:
                cur = snap_mint(n["value"])
            except (KeyError, TypeError, ValueError):
                cur = None
            old = (prev.get("mints") or {}).get(addr)
            if not cur or not old:
                if old and not cur:
                    out.append(f"{nm} 민트 계정을 읽을 수 없게 됨")
                continue
            if {k: v for k, v in cur.items() if k != "supply"} != {k: v for k, v in old.items() if k != "supply"}:
                out.append(f"{nm} 민트의 권한·확장 칸이 바뀜")
            elif old.get("supply") and (cur["supply"] - old["supply"]) / old["supply"] >= SUPPLY_JUMP:
                out.append(f"{nm} 공급량 {(cur['supply'] - old['supply']) / old['supply']:.2%} 증가(지난 비교 대비)")
        elif n.get("type") == "account" and tag == "token_multisig":
            try:
                cur = snap_token_multisig(n["value"])
            except (KeyError, TypeError, ValueError, IndexError):
                cur = None
            old = (prev.get("token_multisigs") or {}).get(addr)
            if cur != old:
                out.append(f"{nm} 토큰 내장 멀티시그의 서명자·기준이 바뀜")
    return out


def holders_of_ms(w, labels, ms):
    return labels.get(w.get("vault_of", {}).get(ms), (ms or "")[:8]) + " Squads"


def test_alert(net):
    """시험 알림 한 통. 실제 사건이 아니라고 머리말에 적는다."""
    sample = {"at": datetime.now(KST).isoformat(timespec="seconds"), "severity": "치명", "token": "TEST",
              "what": "추가 발행 권한 보유자 변경 → 키 하나로 넘어감(시험 문구)", "before": "멀티시그 3/5", "after": "키 하나",
              "daxa": DAXA_RECHECK, "address": None}
    n = notify([alert_text(sample, net)], "권한 지도 시험 알림 (실제 사건 아님)")
    print(f"시험 알림 보냄({n}통)" if n else "보낼 곳이 없습니다. 점검/.env 에 DISCORD_WEBHOOK_URL 또는 TELEGRAM_BOT_TOKEN·TELEGRAM_CHAT_ID를 넣으세요.")
    return n


def build_watchlist_demo(path):
    """devnet 데모용 감시 목록(demo_devnet.py가 만든 watch.json)."""
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    w = {"tokens": {d["mint"]: {"symbol": d["symbol"], "native": True}},
         "token_multisigs": [d["multisig_a"], d["multisig_b"]], "squads_multisigs": d.get("squads", []),
         "vault_of": d.get("vault_of", {}), "programs": [], "program_labels": {}}
    labels = {d["multisig_a"]: f"{d['symbol']} 멀티시그 A", d["multisig_b"]: f"{d['symbol']} 멀티시그 B"}
    if d.get("squads_vault"):
        labels[d["squads_vault"]] = f"{d['symbol']} 발행 권한"
    w["names"] = {d["multisig_a"]: "멀티시그 A(3/5)", d["multisig_b"]: "멀티시그 B(1/5)"}
    if d.get("squads_vault"):
        w["names"][d["squads_vault"]] = "Squads 금고(2/3)"
    return w, labels


class Tee:
    """화면과 로그 파일에 같이 쓴다."""
    def __init__(self, stream, path):
        self.stream, self.f = stream, open(path, "a", encoding="utf-8")

    def write(self, s):
        try:
            self.stream.write(s)
        except UnicodeEncodeError:
            self.stream.write(s.encode(self.stream.encoding or "utf-8", "replace").decode(self.stream.encoding or "utf-8"))
        self.f.write(s)
        self.f.flush()
        return len(s)

    def flush(self):
        self.stream.flush()
        self.f.flush()


def main():
    global STATE, EVENTS, IMPACT_DEV_WATCH
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["once", "loop", "test-alert"])
    ap.add_argument("--interval", type=int, default=300)
    ap.add_argument("--network", choices=["mainnet", "devnet"], default="mainnet")
    ap.add_argument("--watch", help="devnet 데모 감시 목록 (기본: demo/watch.json)")
    ap.add_argument("--no-alert", action="store_true", help=".env를 읽지 않는다(알림 없이 기록만)")
    ap.add_argument("--log", help="화면 출력을 이 파일에도 덧붙인다(UTF-8)")
    ap.add_argument("--no-ws", action="store_true", help="loop 모드에서 실시간 구독(웹소켓: Squads·민트·내장 멀티시그·프로그램 데이터)을 모두 끈다")
    ap.add_argument("--rt-trace", help="실시간 지연 측정 기록(jsonl): 알림 받은 시각·슬롯, 처리 끝 시각, 전체 비교 시작·끝, 연결 끊김")
    args = ap.parse_args()
    if args.log:
        sys.stdout = Tee(sys.stdout, args.log)
    if args.rt_trace:  # 기록 파일을 못 쓰면 측정이 조용히 비므로 시작 때 멈춘다
        Path(args.rt_trace).parent.mkdir(parents=True, exist_ok=True)
        with open(args.rt_trace, "a", encoding="utf-8"):
            pass
        print(f"실시간 지연 기록: {args.rt_trace}", flush=True)
    if args.no_alert:
        print("알림 끔(--no-alert): .env를 읽지 않고 기록만 한다", flush=True)
    else:
        load_env()
    if args.network == "devnet":
        ra.RPC = "https://api.devnet.solana.com"
        STATE, EVENTS = DATA / "monitor_state_devnet.json", DATA / "events_devnet.jsonl"
        IMPACT_DEV_WATCH = args.watch or HERE / "demo" / "watch.json"
        w, labels = build_watchlist_demo(IMPACT_DEV_WATCH)
    else:
        # 서버에서 전용 RPC를 쓸 때(.env 또는 환경 변수). 주소에 키가 들어 있을 수 있어 화면·기록에 찍지 않는다.
        if os.environ.get("SOLANA_RPC_URL", "").strip():
            ra.RPC = os.environ["SOLANA_RPC_URL"].strip()
            print("RPC: SOLANA_RPC_URL 사용(주소는 표시하지 않음)", flush=True)
        w = build_watchlist()
        labels = holder_labels(w)
    ctx = rp.build_context(w)[1] if args.network == "mainnet" else {"mints": {a: t["symbol"] for a, t in w["tokens"].items()},
                                                                 "programs": {}, "programdata": {}, "auth_programs": {},
                                                                 "names": w.get("names", {})}
    if args.network == "mainnet" and args.mode != "test-alert":
        try:  # 브릿지 설정 대상·상대 주소 계정 찾기(실패해도 다른 감시는 계속)
            ctx["ps_tg"] = rps.targets()
            ctx["ps_meta"] = rps.scan_peers(ctx["ps_tg"])
            ctx["ps_vmeta"] = rps.scan_verify(ctx["ps_tg"], ctx["ps_meta"])
            ctx["ps_scan_at"] = time.time()
            print(f"브릿지 설정 감시: 설정 계정 {len(ctx['ps_tg'])}개, 상대 체인 주소 계정 {len(ctx['ps_meta'])}개, "
                  f"검증 경로 계정 {len(ctx['ps_vmeta'])}개", flush=True)
        except Exception as ex:
            ctx["ps_tg"] = None
            print(f"브릿지 설정 대상을 찾지 못함(이번 실행은 설정 감시 없이): {ra.mask_secrets(ex)}", flush=True)
    if args.mode == "test-alert":
        return 0 if test_alert(args.network) else 2
    if args.mode == "once":
        cycle(w, labels, args.network, ctx)
        return
    watcher = None
    if not args.no_ws and (w.get("squads_multisigs") or w.get("tokens")):
        ra.COMMITMENT = "confirmed"  # 실시간 알림(confirmed)과 같은 시점의 계정을 읽는다
        url = os.environ.get("SOLANA_WS_URL", "").strip() or sw.ws_url(ra.RPC)
        pdata = {rp.programdata_of(pid): pid for pid in (w.get("programs") or [])}
        rt_names = {**{a: t["symbol"] for a, t in w["tokens"].items()}, **{a: labels.get(a, a[:8]) for a in w["token_multisigs"]},
                    **{pd: (w.get("program_labels") or {}).get(pid, pid[:8]) for pd, pid in pdata.items()}}
        watcher = sw.SquadsWatcher(url, w["squads_multisigs"],
                                   log=lambda m: print(f"{datetime.now(KST).isoformat(timespec='seconds')} {m}", flush=True),
                                   extra_logs=[(pd, "programdata") for pd in pdata],
                                   accounts=[(a, "mint", "jsonParsed") for a in w["tokens"]] + [(a, "token_multisig", "base64") for a in w["token_multisigs"]],
                                   trace=args.rt_trace)
        watcher.start()
        print(f"실시간 구독 시작: Squads {len(w['squads_multisigs'])}개, 민트 {len(w['tokens'])}개, 토큰 내장 멀티시그 {len(w['token_multisigs'])}개, "
              f"프로그램 데이터 {len(pdata)}개(계정 읽기 confirmed)", flush=True)
    next_full, last_full, rt_go = 0.0, 0.0, False
    started = datetime.now(KST).isoformat(timespec="seconds")
    rescan = {"thread": None, "result": None}
    while True:
        if time.time() < next_full:
            if not watcher:
                time.sleep(max(0.0, next_full - time.time()))
                continue
            batch = watcher.take(next_full - time.time())
            if batch:
                try:
                    sq_batch = [n for n in batch if n.get("tag") == "squads"]
                    rest = [n for n in batch if n.get("tag") != "squads"]
                    go = realtime(sq_batch, w, labels, args.network, ctx) if sq_batch else False  # 실행·구성 직접 변경이면 True
                    if rest and STATE.exists():
                        why = realtime_other(rest, json.loads(STATE.read_text(encoding="utf-8")), rt_names)
                        for x in why:
                            print(f"  실시간: {x} → 전체 비교", flush=True)
                        go = go or bool(why)
                    if go:  # 전체 비교를 바로 돈다(바로 전에 돌았으면 10초 뒤)
                        next_full = max(time.time(), last_full + 10)
                        rt_go = True
                    watcher.trace({"ev": "handled", "n": len(batch), "first_t": batch[0]["t"], "squads": len(sq_batch), "go": bool(go)})
                except Exception as ex:
                    print(f"{datetime.now(KST).isoformat(timespec='seconds')} 실시간 처리 실패: {ra.mask_secrets(ex)}", flush=True)
            continue
        if ctx.get("ps_tg"):
            # 새로 생긴 상대 체인 주소 계정을 한 시간마다 다시 찾는다. 1분 넘게 걸려 실시간 처리를 막았으므로
            # (2026-12-01 메인넷 측정: 겹친 세 번 그사이 온 알림이 73·86·106초 기다림) 따로 돌리고, 끝나면 다음 비교 때 바꿔 넣는다.
            if rescan["thread"] and not rescan["thread"].is_alive():
                meta, vmeta, err = rescan["result"] or (None, None, RuntimeError("결과 없음"))
                rescan.update(thread=None, result=None)
                if err:
                    print(f"  상대 체인 주소 계정 다시 찾기 실패(지난 목록 사용): {ra.mask_secrets(err)}", flush=True)
                else:
                    ctx["ps_meta"], ctx["ps_vmeta"] = meta, vmeta
            elif not rescan["thread"] and time.time() - ctx.get("ps_scan_at", 0) >= PEER_RESCAN_SEC:
                ctx["ps_scan_at"] = time.time()
                rescan["thread"] = threading.Thread(target=rescan_peers, args=(ctx["ps_tg"], rescan), daemon=True)
                rescan["thread"].start()
        t_full, ok_full = time.time(), True
        try:
            cycle(w, labels, args.network, ctx)
        except Exception as ex:  # 한 번 실패해도 다음 주기에 다시 시도(상태는 갱신 안 됨)
            ok_full = False
            print(f"{datetime.now(KST).isoformat(timespec='seconds')} 실패: {ra.mask_secrets(ex)}", flush=True)
        last_full = time.time()
        if watcher:
            watcher.trace({"ev": "full", "t0": t_full, "by": "실시간" if rt_go else "주기", "ok": ok_full})
        if args.network == "mainnet":
            write_status(watcher, ok_full, started, args.interval)
        rt_go = False
        next_full = last_full + args.interval


if __name__ == "__main__":
    sys.exit(main())
