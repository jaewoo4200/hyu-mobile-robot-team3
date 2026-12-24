"""부모 앱 방향 조작 — 버튼을 누르고 있는 동안만 움직이기 (SPEC 26.1, 팀 확정 전 반영안 · 실기기 미검증).

부모 앱이 약 200 ms 마다 보내는 cmd `remote_drive {client, hold, seq, dir: forward|back|left|right|stop}` 는 reducer 를 거치지 않는다:
한 명령마다 기록 한 줄·전체 상태 방송이 나가면 안 되기 때문이다. 여기서 확인해 Temi 화면에만 `{"action": "drive", dir, seq}` /
`{"action": "drive_stop", seq}` 로 넘기고, **시작과 끝에만** 내부 cmd `svc_drive {on, why}` 로 상태(robot.drive)를 한 번씩 바꾼다.

멈춤이 이긴다:
- `seq` 는 휴대폰(client, 화면을 열 때마다 새로 정함)마다 1씩 느는 번호다. 받은 것보다 작거나 같은 번호는 버린다 → 멈춤 뒤에 늦게 온
  방향 명령이 다시 움직이지 않는다 (화면이 끊겨 REST 로 보낸 멈춤이 먼저 와도 같다).
- `hold` 는 누를 때마다 1씩 느는 번호다. 다른 이동·멈춤·긴급·연결 끊김으로 끝난 누르기는 손을 떼고 다시 눌러야 움직인다.
- 방향 명령이 EXPIRE_SEC 동안 없으면 서버도 끝낸다. 로봇 쪽은 Android 앱이 500 ms 안에 스스로 멈춘다(TemiController — 화면·서버와 무관).
- `at` 은 휴대폰이 보낸 시각(서버 시계 ms — drive_sync 로 맞춘다)이다. MAX_AGE_MS 넘게 묵은 방향 명령은 움직이게 하지 않는다: Wi-Fi 가
  막혔다 풀리면 밀린 명령이 한꺼번에, 멈춤보다 먼저 온다(번호로는 못 막는다). Temi 로 보내는 drive 에도 서버 시각 `at` 을 실어
  Temi 화면이 같은 검사를 한다 (SPEC 26.5).
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Callable, Optional

from . import rules
from .state import ApplyResult

logger = logging.getLogger("temiquest.drive")

CMD = "remote_drive"
SYNC_CMD = "drive_sync"              # 시계 맞추기 {id, t} → 물어본 역할의 화면에 로봇 메시지 {action: drive_sync, id, t, at}
STATE_CMD = "svc_drive"
REPORT_CMD = "drive_report"          # Temi 화면: 조종할 수 없었다 (앱 가려짐·로봇 미준비·오류)
SYNC_ROLES = ("parent", "temi")
STOP = "stop"
DIRS = ("forward", "back", "left", "right")
EXPIRE_SEC = 0.6                     # 방향 명령이 이만큼 없으면 서버도 누르기를 끝낸다 (부모 앱은 0.2초마다 보낸다)
MAX_AGE_MS = 500                     # 보낸 지 이만큼 넘은 방향 명령은 버린다 (Temi 화면 app.js 의 DRIVE_MAX_AGE_MS 와 같은 값)
MAX_CLIENTS = 8                      # 기억하는 휴대폰 수
CLIENT_MAX = 40
NUM_MAX = 2 ** 53                    # JS 정수 한도
# 이 로봇 동작이 나가면 누르기를 끝낸다 — 나중에 시작한 이동이 이긴다 (SPEC 26.1 goto 와 겹칠 때)
TAKEOVER_ACTIONS = frozenset({"goto", "goto_mark", "backoff", "follow", "look", "turn", "stop"})


@dataclass(frozen=True)
class DriveCmd:
    client: str
    hold: int
    seq: int
    dir: str
    at: Optional[float] = None       # 휴대폰이 보낸 시각 (서버 시계 ms). 멈춤에는 필요 없다


def _positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 1 <= value < NUM_MAX or value != int(value):
        raise ValueError(f"{name} 은(는) 1 이상의 정수여야 해요")
    return int(value)


def _is_time(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def clean(payload: Optional[dict]) -> DriveCmd:
    """remote_drive payload 확인. 잘못되면 ValueError (HTTP 400 / ack 거절)."""
    p = payload if isinstance(payload, dict) else {}
    client = p.get("client")
    if not isinstance(client, str) or not client.strip() or len(client) > CLIENT_MAX:
        raise ValueError("client 가 필요해요")
    direction = p.get("dir")
    if direction != STOP and direction not in DIRS:
        raise ValueError("dir 는 " + "|".join(DIRS + (STOP,)) + " 중 하나여야 해요")
    at = p.get("at")
    if direction == STOP:
        at = None                    # 멈춤은 언제 보냈든 받는다
    elif not _is_time(at):
        raise ValueError("보낸 시각(at)이 없어요. 부모 앱 화면을 새로 고쳐 주세요")
    return DriveCmd(client.strip(), _positive_int(p.get("hold"), "hold"), _positive_int(p.get("seq"), "seq"), direction, at)


def block_reason(state: dict) -> Optional[str]:
    """지금 방향 조작을 받을 수 없는 까닭 (부모 앱에 그대로 보인다), 되면 None. 긴급이 먼저."""
    rb = state["robot"]
    if state["safety"]["emergency"]["active"]:
        return "긴급 상황 중에는 조종할 수 없어요"
    if rules.is_safety_overlay(state["overlay"]) or state["safety"].get("safety_mode"):
        return "Temi가 안전 안내를 하는 중이라 조종할 수 없어요"      # 때림 뒤 쉬기·주방으로 가는 이동을 끊지 않는다 (SPEC 26.5)
    if not rb.get("remote_connected"):
        return "원격 연결이 꺼져 있어요"
    bridge = rb.get("bridge")
    if not bridge:
        return "로봇 Temi 화면이 서버에 연결돼 있지 않아요"
    if bridge.get("drive") is not True:
        return f"Temi 앱을 업데이트해야 방향 조작을 쓸 수 있어요 (지금 {bridge.get('version') or '옛 버전'})"
    if (state["call"].get("native") or {}).get("state") in ("dialing", "connected"):
        return "영상통화 중에는 temi 앱에서 조종해 주세요"
    return None


class DriveGate:
    """누르기 하나(client, hold)와 번호만 본다 — 시계는 받아 쓰고, 보내기·상태는 모른다."""

    def __init__(self) -> None:
        self._seen: OrderedDict[str, tuple[int, int]] = OrderedDict()      # client → (마지막 seq, 끝난 hold 중 가장 큰 번호)
        self.active: Optional[tuple[str, int]] = None
        self.deadline = 0.0

    def _mark(self, cmd: DriveCmd, dead: bool) -> None:
        seq, hold = self._seen.pop(cmd.client, (0, 0))
        self._seen[cmd.client] = (max(seq, cmd.seq), max(hold, cmd.hold) if dead else hold)
        while len(self._seen) > MAX_CLIENTS:
            self._seen.popitem(last=False)

    def take(self, cmd: DriveCmd, now: float) -> str:
        """start(새로 움직임)·go(이어서)·stop(멈춤)·idle(멈출 것이 없음)·stale(늦게 온 번호)·dead(끝난 누르기)·late(묵은 명령)·
        busy(다른 휴대폰이 조종 중 — 이 누르기는 끝난 것으로 친다: 앞사람이 손을 떼도 저절로 움직이지 않게)."""
        seq, dead_hold = self._seen.get(cmd.client, (0, 0))
        if cmd.seq <= seq:
            return "stale"
        mine = self.active is not None and self.active[0] == cmd.client
        if cmd.dir == STOP:
            self._mark(cmd, dead=True)
            if not mine:
                return "idle"
            self.active = None
            return "stop"
        if cmd.hold <= dead_hold:
            self._mark(cmd, dead=False)
            return "dead"
        if cmd.at is not None and abs(now * 1000 - cmd.at) > MAX_AGE_MS:     # 앞날의 시각이면 시계가 안 맞는 것 — 나이를 모르니 버린다
            self._mark(cmd, dead=False)
            return "late"
        if self.active is not None and not mine:
            self._mark(cmd, dead=True)
            return "busy"
        self._mark(cmd, dead=False)
        started = self.active is None
        self.active = (cmd.client, cmd.hold)
        self.deadline = now + EXPIRE_SEC
        return "start" if started else "go"

    def refuse(self, cmd: DriveCmd) -> None:
        """막힌 동안 온 명령 — 이 누르기는 끝난 것으로 친다 (풀려도 다시 눌러야 움직인다)."""
        self._mark(cmd, dead=True)

    def end(self) -> bool:
        """서버가 누르기를 끝낸다 (다른 이동·긴급·연결 끊김). 누르는 중이었으면 True."""
        if self.active is None:
            return False
        client, hold = self.active
        self._mark(DriveCmd(client, hold, 0, STOP), dead=True)
        self.active = None
        return True

    def expire(self, now: float) -> bool:
        """방향 명령이 EXPIRE_SEC 동안 없었으면 멈춘 것으로 본다. 통신이 잠깐 밀린 것일 수 있어 누르기를 끝난 것으로 치지는 않는다 —
        더 큰 번호의 새 명령이 오면 이어서 움직인다 (멈춤 명령은 위 take 가 막는다)."""
        if self.active is None or now < self.deadline:
            return False
        self.active = None
        return True


class DriveRelay:
    """main.Store 에 붙는 쪽: 확인 → Temi 화면으로 넘기기 → 시작·끝만 상태로."""

    def __init__(self, store: Any, mono: Callable[[], float] = time.monotonic):
        self.store = store
        self.gate = DriveGate()
        self.mono = mono
        self._seq = 0                # Temi 로 보내는 번호 (서버가 켜진 동안 1씩 는다 — 화면은 다시 붙을 때 0 부터 다시 본다)
        self._watch: Optional[asyncio.Task] = None

    # ---- 부모 명령 ----
    async def handle(self, role: str, payload: Optional[dict]) -> ApplyResult:
        if role != "parent":
            raise ValueError("방향 조작은 부모 앱(parent)만 할 수 있어요")
        cmd = clean(payload)
        why = None if cmd.dir == STOP else block_reason(self.store.state)
        if why:
            self.gate.refuse(cmd)
            await self.halt("blocked")
            raise ValueError(why)
        verdict = self.gate.take(cmd, self.mono())
        if verdict == "busy":
            raise ValueError("다른 휴대폰에서 조종하고 있어요")
        if verdict in ("start", "go"):
            self._send("drive", dir=cmd.dir, at=self._now_ms())
        if verdict == "start":
            self._start_watch()
            await self._note(True, client=cmd.client)
        elif verdict == "late" and self.gate.active is None and (self.store.state["robot"].get("drive") or {}).get("why") != "timeout":
            await self._note(False, "timeout")       # 눌렀는데 움직이지 않는 까닭(연결이 느림)을 부모 앱에 — 한 번만
        elif verdict == "stop":
            self._send("drive_stop")
            await self._note(False, "released")
        return ApplyResult(self.store.state)

    def sync(self, role: str, payload: Optional[dict]) -> ApplyResult:
        """시계 맞추기: 화면이 보낸 시각 t 를 서버 시각과 함께 그 역할의 화면에 돌려준다(id 로 제 것을 고른다). 상태·기록은 그대로."""
        p = payload if isinstance(payload, dict) else {}
        sid = p.get("id")
        if role not in SYNC_ROLES:
            raise ValueError("drive_sync 는 부모 앱(parent)·Temi 화면(temi)만 보낼 수 있어요")
        if not isinstance(sid, str) or not sid.strip() or len(sid) > CLIENT_MAX or not _is_time(p.get("t")):
            raise ValueError("id 와 t(보낸 시각 ms)가 필요해요")
        self._put(role, {"action": SYNC_CMD, "id": sid, "t": p["t"], "at": self._now_ms()})
        return ApplyResult(self.store.state)

    async def client_gone(self, client: Optional[str]) -> None:
        """이 휴대폰의 연결이 끊겼다 → 조종 중이었으면 바로 멈춘다."""
        if client and self.gate.active and self.gate.active[0] == client:
            await self.halt("lost")

    async def halt(self, why: str) -> None:
        if self.gate.end():
            self._send("drive_stop")
            await self._note(False, why)

    # ---- dispatch 가 부르는 자리 ----
    def before_broadcast(self, name: str, payload: Optional[dict], result: ApplyResult) -> Optional[str]:
        """방금 처리한 명령 때문에 누르기가 끝나야 하면 멈춤을 **그 로봇 동작보다 먼저** 보내고 까닭을 돌려준다 (after_broadcast 에 넘긴다)."""
        if self.gate.active is None or name == STATE_CMD:
            return None
        if block_reason(result.state):       # 안전 화면의 멈춤·이동도 "다른 이동"이 아니라 조종할 수 없는 상태다 — 다시 누르라고 하지 않게
            why = "blocked"
        elif any(a.get("action") in TAKEOVER_ACTIONS for a in result.robot_actions):
            why = "move"
        elif name == REPORT_CMD:
            why = "temi"
        else:
            return None
        self.gate.end()
        self._send("drive_stop")
        return why

    async def after_broadcast(self, why: Optional[str]) -> None:
        if why:
            await self._note(False, why)

    # ---- 안쪽 ----
    def _send(self, action: str, **kw: Any) -> None:
        """Temi 화면(role temi)에만 보낸다 — 상태 방송·기록 없음."""
        self._seq += 1
        self._put("temi", {"action": action, "seq": self._seq, **kw})

    def _put(self, role: str, body: dict) -> None:
        msg = json.dumps({"type": "robot", **body}, ensure_ascii=False)
        for info in list(self.store.clients.values()):
            if info.get("role") == role:
                info["queue"].put_nowait(msg)

    def _now_ms(self) -> int:
        return int(self.mono() * 1000)

    async def _note(self, on: bool, why: Optional[str] = None, client: Optional[str] = None) -> None:
        await self.store.dispatch("system", STATE_CMD, {"on": on, "why": why, "client": client}, wait_llm=False)

    def _start_watch(self) -> None:
        if self._watch is None or self._watch.done():
            self._watch = asyncio.create_task(self._watch_loop())

    async def _watch_loop(self) -> None:
        """누르는 동안만 돈다: 방향 명령이 끊기면 서버도 끝낸다."""
        try:
            while self.gate.active is not None:
                if self.gate.expire(self.mono()):
                    self._send("drive_stop")
                    await self._note(False, "timeout")
                    return
                await asyncio.sleep(max(0.02, self.gate.deadline - self.mono()))
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("방향 조작 시간 확인 실패")
