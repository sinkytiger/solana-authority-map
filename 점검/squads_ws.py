"""Squads 멀티시그 실시간 구독(2026-11-30).

왜: 5분 비교 사이에 제안이 올라와 실행되면 사전 경보를 낼 수 없다. 감시 Squads 25개의 지난 실행 제안 112건 중
    14건이 체인에 올라온 뒤 5분 안에 실행됐고(가장 짧은 것 12초, 1/1 Squads), 한 거래로 만들기~실행이 끝난 것은 0건이었다
    (squads_history.py → data/squads_history_20261130.json).
    그래서 멀티시그 주소가 들어간 거래가 체인에 확정(confirmed)되는 순간 알림을 받아, 그 멀티시그의 제안만 곧바로 다시 읽는다.

방법: Solana JSON-RPC 웹소켓 logsSubscribe {"mentions": [멀티시그]}(주소 하나당 구독 하나), commitment confirmed.
    알림에는 거래 서명·성공 여부·로그가 온다. 로그에서 Squads 명령 이름을 꺼내(read_proposals.squads_ix_names)
    만들기·승인·실행이 한 거래에 들어 있으면 '사전 경보 불가(한 거래)'로 표시한다.
    끊기면 1초부터 120초까지 늘려 가며 다시 붙는다. 구독이 끊긴 동안에도 5분 비교는 그대로 돈다.
한계: 공개 웹소켓은 알림을 놓치거나 늦게 줄 수 있다(보장 없음). 한 거래로 묶인 실행은 실행 뒤에만 알 수 있다.
2026-11-30 넓힘: 민트 99개·토큰 내장 멀티시그(accountSubscribe, 계정이 바뀌면 알림. 내장 멀티시그는 만든 뒤 바꾸는 명령이 없어 사실상 닫힘·이상만 잡는다)와 권한을 쥔 프로그램의
    프로그램 데이터 계정(logsSubscribe mentions, 업그레이드·권한 변경 거래)도 구독한다. 프로그램 데이터 계정은 수 MB라 계정 대신 거래를 구독한다.
    구독은 60개씩 나눠 연결마다 따로 건다(CHUNK). 브릿지 설정·검증 경로 계정은 구독하지 않는다(5분 비교).
"""
import collections
import json
import queue
import threading
import time

from websockets.sync.client import connect

import read_authorities as ra
import read_proposals as rp

# 구성 변경 권한(config_authority)으로 제안 없이 바로 바꾸는 명령(Squads v4 lib.rs의 multisig_* 명령)
SQ_DIRECT = {"MultisigAddMember", "MultisigRemoveMember", "MultisigChangeThreshold", "MultisigSetTimeLock",
             "MultisigSetConfigAuthority", "MultisigAddSpendingLimit", "MultisigRemoveSpendingLimit", "MultisigSetRentCollector"}


def ws_url(rpc_url):
    if rpc_url.startswith("https://"):
        return "wss://" + rpc_url[len("https://"):]
    if rpc_url.startswith("http://"):
        return "ws://" + rpc_url[len("http://"):]
    return rpc_url


def classify(note):
    """알림 하나 → {"names", "bundle", "exec", "direct"}. 실패한 거래는 None."""
    if note.get("err") is not None:
        return None
    names = rp.squads_ix_names(note.get("logs"))
    return {"names": names, "bundle": rp.bundle_kind(names), "exec": any(n in rp.SQ_EXEC for n in names),
            "direct": any(n in SQ_DIRECT for n in names)}


CHUNK = 60        # 연결 하나에 거는 구독 수(공개 wss는 한 연결에 176개를 한꺼번에 걸자 1013 "Too many subscriptions attempted"로 끊었다, 2026-11-30)
SUB_GAP = 0.02    # 구독 요청 사이 간격(초)


class SquadsWatcher:
    """구독을 CHUNK개씩 나눠 연결마다 스레드 하나로 받는다. 알림은 한 줄(q)로 모은다."""

    def __init__(self, url, multisigs, log=print, extra_logs=(), accounts=(), trace=None, fetch=None):
        """multisigs: Squads 멀티시그(로그 구독). extra_logs: [(주소, 꼬리표)] 로그 구독. accounts: [(주소, 꼬리표, 인코딩)] 계정 구독.
        trace: 지연 측정용 기록 파일(jsonl). 주면 알림마다 받은 시각·슬롯, 연결이 붙고 끊긴 시각을 적고,
               연결을 하나 더 열어 slotSubscribe로 최신 처리 슬롯(head)을 따라간다(2026-12-01 메인넷 지연 측정).
        fetch: 다시 붙은 뒤 계정을 한 번 읽는 함수(기본 read_authorities.get_accounts). 끊긴 동안 바뀐 계정을 바로 비교하게 한다(2026-12-02)."""
        self.url, self.multisigs, self.log = url, list(multisigs), log
        self.subs = ([("logs", m, "squads", None) for m in self.multisigs] + [("logs", a, t, None) for a, t in extra_logs]
                     + [("account", a, t, enc) for a, t, enc in accounts])
        self.q = queue.Queue()
        self.stop = threading.Event()
        self.chunks = [self.subs[i:i + CHUNK] for i in range(0, len(self.subs), CHUNK)]
        self.ok = [0] * len(self.chunks)
        self.fetch = fetch or ra.get_accounts
        self.ups = [0] * len(self.chunks)  # 연결마다 구독이 다 확인된 횟수(두 번째부터는 다시 붙은 것)
        self.drops = collections.deque(maxlen=1000)  # 연결이 끊긴 시각(라이브 대시보드 상태 줄, 2026-12-02)
        self.threads = [threading.Thread(target=self._run, args=(i,), daemon=True) for i in range(len(self.chunks))]
        self.trace_path, self.head = trace, None
        self._tlock = threading.Lock()
        if trace:
            self.threads.append(threading.Thread(target=self._slots, daemon=True))

    @property
    def subscribed(self):
        return sum(self.ok)

    def drops_since(self, sec):
        """최근 sec초 동안 끊긴 횟수(모든 연결)."""
        t0 = time.time() - sec
        return sum(1 for t in list(self.drops) if t >= t0)

    def start(self):
        if self.trace_path:
            self.trace({"ev": "start", "subs": len(self.subs), "chunks": len(self.chunks)})
        for t in self.threads:
            t.start()

    def trace(self, rec):
        """지연 측정 기록 한 줄(받은 시각 t는 없으면 지금). 기록 실패는 감시를 멈추지 않는다."""
        if not self.trace_path:
            return
        rec = {"t": time.time(), **rec}
        try:
            with self._tlock, open(self.trace_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _slots(self):
        """최신 처리(processed) 슬롯을 따라간다. 알림을 받은 순간 head와 알림 슬롯의 차이로 몇 슬롯 늦었는지 본다.
        25슬롯(약 10초)마다 한 번 슬롯과 받은 시각을 적어 둔다."""
        backoff = 1
        self.stop.wait(len(self.chunks) * 2)
        while not self.stop.is_set():
            try:
                with connect(self.url, open_timeout=20, ping_interval=20, ping_timeout=20) as ws:
                    ws.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "slotSubscribe"}))
                    while not self.stop.is_set():
                        try:
                            msg = json.loads(ws.recv(timeout=60))
                        except TimeoutError:
                            continue
                        if "id" in msg and "result" in msg:
                            backoff = 1
                            self.trace({"ev": "up", "ci": "slot"})
                        elif msg.get("method") == "slotNotification":
                            s = msg["params"]["result"]["slot"]
                            self.head = s
                            if s % 25 == 0:
                                self.trace({"ev": "slot", "slot": s})
            except Exception as ex:
                self.head = None
                self.trace({"ev": "down", "ci": "slot", "err": ra.mask_secrets(ex)[:120], "backoff": backoff})
                self.stop.wait(backoff)
                backoff = min(backoff * 2, 120)

    def _run(self, ci):
        subs, tag_n = self.chunks[ci], f"[{ci + 1}/{len(self.chunks)}]"
        backoff = 1
        self.stop.wait(ci * 2)  # 연결을 한꺼번에 열지 않는다
        while not self.stop.is_set():
            try:
                with connect(self.url, open_timeout=20, ping_interval=20, ping_timeout=20, max_size=2 ** 22) as ws:
                    id_ms = {}
                    for k, (kind, addr, tag, enc) in enumerate(subs, 1):
                        id_ms[k] = (kind, addr, tag)
                        if kind == "logs":
                            ws.send(json.dumps({"jsonrpc": "2.0", "id": k, "method": "logsSubscribe",
                                                "params": [{"mentions": [addr]}, {"commitment": "confirmed"}]}))
                        else:
                            ws.send(json.dumps({"jsonrpc": "2.0", "id": k, "method": "accountSubscribe",
                                                "params": [addr, {"encoding": enc, "commitment": "confirmed"}]}))
                        self.stop.wait(SUB_GAP)
                    sub_ms, errs = {}, 0
                    while not self.stop.is_set():
                        try:
                            msg = json.loads(ws.recv(timeout=60))
                        except TimeoutError:
                            continue
                        if "id" in msg and "result" in msg:
                            sub_ms[msg["result"]] = id_ms.get(msg["id"])
                            if len(sub_ms) + errs == len(subs):
                                self.ok[ci] = len(sub_ms)
                                backoff = 1  # 구독이 다 확인된 뒤에만 대기 시간을 되돌린다(끊김이 잦을 때 1초마다 다시 붙는 것을 막음)
                                from collections import Counter
                                c = Counter(t for _, _, t in sub_ms.values())
                                self.log(f"실시간 구독{tag_n}: " + ", ".join(f"{k} {v}개" for k, v in c.items()) + " 연결"
                                         + (f", 실패 {errs}개" if errs else "") + f"(전체 {self.subscribed}/{len(self.subs)})")
                                self.trace({"ev": "up", "ci": ci, "n": len(sub_ms), "errs": errs})
                                self.ups[ci] += 1
                                if self.ups[ci] > 1:
                                    self._resync(ci, subs, tag_n)
                        elif "error" in msg:
                            errs += 1
                            self.log(f"실시간 구독 오류{tag_n}: {str(msg['error'])[:120]}")
                        elif msg.get("method") == "logsNotification":
                            p = msg["params"]
                            v = p["result"]["value"]
                            kind, addr, tag = sub_ms.get(p["subscription"]) or (None, None, None)
                            note = {"type": "logs", "tag": tag, "addr": addr, "ms": addr if tag == "squads" else None,
                                    "sig": v.get("signature"), "err": v.get("err"),
                                    "logs": v.get("logs") or [], "slot": p["result"]["context"]["slot"], "t": time.time()}
                            self.q.put(note)
                            self.trace({"ev": "note", "t": note["t"], "type": "logs", "tag": tag, "addr": addr, "slot": note["slot"],
                                        "sig": note["sig"], "failed": note["err"] is not None, "head": self.head})
                        elif msg.get("method") == "accountNotification":
                            p = msg["params"]
                            kind, addr, tag = sub_ms.get(p["subscription"]) or (None, None, None)
                            note = {"type": "account", "tag": tag, "addr": addr, "value": p["result"]["value"],
                                    "slot": p["result"]["context"]["slot"], "t": time.time()}
                            self.q.put(note)
                            self.trace({"ev": "note", "t": note["t"], "type": "account", "tag": tag, "addr": addr,
                                        "slot": note["slot"], "head": self.head})
            except Exception as ex:
                self.ok[ci] = 0
                self.drops.append(time.time())
                self.trace({"ev": "down", "ci": ci, "err": ra.mask_secrets(ex)[:120], "backoff": backoff})
                self.log(f"실시간 구독 끊김{tag_n}: {ra.mask_secrets(ex)[:120]} → {backoff}초 뒤 다시 연결")
                self.stop.wait(backoff)
                backoff = min(backoff * 2, 120)

    def _resync(self, ci, subs, tag_n):
        """다시 붙은 뒤 이 연결이 구독하는 계정을 한 번 읽어 알림처럼 넣는다(2026-12-02).
        왜: 공개 RPC가 연결을 끊고(서버에서 종료 코드 1006 "unexpected EOF"를 보내 프로토콜 오류로 끊김) 다시 붙는 몇 초 동안의
        계정 변화는 알림이 오지 않는다. 받는 쪽(monitor.realtime_other)은 지난 상태와 달라야만 전체 비교를 부르므로 그대로면 아무 일도 없다."""
        accts = [(a, t, enc) for kind, a, t, enc in subs if kind == "account"]
        if not accts:
            return
        try:
            got = 0
            for enc in sorted({e for _, _, e in accts}):
                vals = self.fetch([a for a, _, e in accts if e == enc], enc)
                for a, t, e in accts:
                    if e == enc and vals.get(a) is not None:
                        self.q.put({"type": "account", "tag": t, "addr": a, "value": vals[a], "slot": None, "t": time.time(), "resync": True})
                        got += 1
            self.trace({"ev": "resync", "ci": ci, "n": got})
        except Exception as ex:
            self.log(f"실시간 구독{tag_n}: 다시 붙은 뒤 계정 읽기 실패({type(ex).__name__}) → 5분 비교에 맡김")

    def take(self, timeout, settle=1.0):
        """알림을 기다린다. 하나가 오면 settle초 더 모아(같은 거래 묶음) 목록으로 돌려준다. 없으면 []."""
        end0 = time.time() + max(0.0, timeout)
        first = None
        while first is None:  # 1초씩 나눠 기다린다(Windows에서 긴 대기 중에는 Ctrl-C가 늦게 먹는다)
            try:
                first = self.q.get(timeout=max(0.0, min(1.0, end0 - time.time())))
            except queue.Empty:
                if time.time() >= end0:
                    return []
        out = [first]
        end = time.time() + settle
        while time.time() < end:
            try:
                out.append(self.q.get(timeout=max(0.0, end - time.time())))
            except queue.Empty:
                break
        return out
