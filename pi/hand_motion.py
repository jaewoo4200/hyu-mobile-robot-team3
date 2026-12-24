"""
하원 후 할 일 퀘스트 Temi · 가위바위보 지시봉 자세 (SPEC 21.9) — rps_hand.py 가 불러 쓴다(같은 폴더에 함께 복사).

자세 (2026-12-18 사용자 결정, 팀 확정 전 반영안):
    대기  모두 세움(바닥과 90°)     켜질 때(home)·게임이 끝난 뒤·게임 없이 다시 붙었을 때
    준비  모두 뒤로 눕힘             게임 시작·다음 판 부르기 (show_hand hand=null, shake=true)
    공개  Temi 손 하나만 세움        show_hand hand=rock|scissors|paper. 나머지 둘은 뒤로 눕힌 채.
          준비 자세가 아니면(앞 판 손이 서 있음 등) 먼저 모두 뒤로 눕히고 REVEAL_PAUSE_SEC 쉰 뒤 세운다
          — 같은 손이 또 나와도 새로 낸 것이 보이게.
    끝    모두 세움(대기)            show_hand hand=null, shake=false · 상태의 game 이 null
    게임 중(상태의 game 이 있음)인데 뒤로 눕힌 지시봉이 하나도 없으면(게임 중에 켜짐·시작 메시지를 놓침) 준비 자세로.
    돌아다님  게임 중이어도 Temi 가 움직이면 모두 세움 (2026-12-18 보완 — "돌아다닐 때는 똑바로 위로").
          상태의 robot 이 서버 _moving_now 와 같은 기준(moving_to 가 있거나 task.kind 가 follow·go·go_and_back·route)이면
          세우고, 그동안 오는 준비·공개 show_hand 는 세운 채 둔다. 멈춘 뒤 상태에 게임이 남아 있으면 위 규칙대로 준비 자세로.
펄스: 세움 = HAND_UP_US(--up-us), 뒤로 = HAND_DOWN_US(--down-us). 이름은 예전 그대로 두고 DOWN 의 뜻만 '뒤로 눕힘(준비)'.
서보는 한 번에 하나만, 펄스를 MOVE_SETTLE_SEC 내고 끊는다(SPEC 21.4). 흔들기는 없앴다.
"""

import json
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Optional

HAND_NAMES = ("rock", "scissors", "paper")            # 게임에 쓰는 지시봉 (SPEC 21.2)
SERVO_NAMES = HAND_NAMES + ("spare",)                 # 예비는 핀만 잡아 두고 움직이지 않는다 (--move 로만)
HAND_LABELS = {"rock": "바위", "scissors": "가위", "paper": "보", "spare": "예비"}
UP = "up"                                             # 똑바로 세움 — 대기·공개
BACK = "back"                                         # 뒤로 눕힘 — 준비
MOVE_SETTLE_SEC = 0.6                                 # 펄스를 내고 이만큼 기다린 뒤 끊는다 (SPEC 21.4)
REVEAL_PAUSE_SEC = 0.3                                # 공개 전 모두 뒤로 눕힌 뒤 쉬는 시간 (새로 낸 손이 보이게)
SELFTEST_HOLD_SEC = 1.0
ROAMING_TASK_KINDS = ("follow", "go", "go_and_back", "route")   # 서버 _moving_now 와 같은 이동 작업 (SPEC 12.2·12.6)


def log(msg: str) -> None:
    print(msg, flush=True)


@dataclass(frozen=True)
class ServoConfig:
    name: str
    gpio: int
    back_us: int                                      # 뒤로 눕힘(준비) — env HAND_DOWN_US · --down-us
    up_us: int                                        # 똑바로 세움(대기·공개) — env HAND_UP_US · --up-us

    def pulse_for(self, position: str) -> int:
        if position == UP:
            return self.up_us
        if position == BACK:
            return self.back_us
        raise ValueError(f"모르는 자세 {position!r} ({UP}|{BACK})")


class Hand:
    """지시봉 셋의 자세(up|back|None=모름)를 기억하고 바뀌는 서보만 하나씩 움직인다."""

    def __init__(self, servos: tuple[ServoConfig, ...], driver: Any, sleep: Optional[Callable[[float], None]] = None,
                 moving: Optional[threading.Event] = None):
        self.by_name = {s.name: s for s in servos}
        self.driver = driver
        self.sleep = sleep if sleep is not None else time.sleep
        self.positions: dict[str, Optional[str]] = {name: None for name in HAND_NAMES}
        self.moving = moving if moving is not None else threading.Event()  # 움직이는 동안 섬 — 깨우기가 그 차례를 건너뜀
        self.roaming = False                          # 마지막 상태에서 Temi 가 돌아다니는 중이었나 (apply_state 가 정함)
        self._busy_depth = 0

    def home(self) -> None:
        """켜질 때: 자세를 모르니 셋 다 세운다(대기)."""
        self.idle()

    def idle(self) -> None:
        """대기: 모두 세움."""
        with self._busy():
            self._set_all(UP)

    def ready(self) -> None:
        """준비: 모두 뒤로 눕힘."""
        with self._busy():
            self._set_all(BACK)

    def reveal(self, hand: str) -> None:
        """공개: hand 만 세운다. 준비 자세가 아니면 먼저 모두 눕히고 잠깐 쉰다. 눕히기·쉬기·세우기가 한 덩어리."""
        if hand not in HAND_NAMES:
            raise ValueError(f"모르는 손 {hand!r}")
        with self._busy():
            if not self.is_ready():
                self._set_all(BACK)
                self.sleep(REVEAL_PAUSE_SEC)
            self._set(hand, UP)

    def is_idle(self) -> bool:
        return all(pos == UP for pos in self.positions.values())

    def is_ready(self) -> bool:
        return all(pos == BACK for pos in self.positions.values())

    def any_back(self) -> bool:
        return any(pos == BACK for pos in self.positions.values())

    def move_raw(self, name: str, us: int) -> None:
        """펄스 맞추기(--move): 자세 기억과 상관없이 그 펄스로 한 번."""
        with self._busy():
            self._pulse_then_stop(self.by_name[name], us, MOVE_SETTLE_SEC)

    @contextmanager
    def _busy(self) -> Iterator[None]:
        """움직이는 동안 moving 을 세운다. reveal 안의 눕히기처럼 겹쳐 불러도 맨 바깥이 끝날 때 한 번만 내린다."""
        self._busy_depth += 1
        self.moving.set()
        try:
            yield
        finally:
            self._busy_depth -= 1
            if self._busy_depth == 0:
                self.moving.clear()

    def _set_all(self, position: str) -> None:
        for name in HAND_NAMES:
            self._set(name, position)

    def _set(self, name: str, position: str) -> None:
        if self.positions[name] == position:
            return
        servo = self.by_name[name]
        self._pulse_then_stop(servo, servo.pulse_for(position), MOVE_SETTLE_SEC)
        self.positions = {**self.positions, name: position}

    def _pulse_then_stop(self, servo: ServoConfig, us: int, settle: float) -> None:
        try:
            self.driver.pulse(servo, us)
            self.sleep(settle)
        finally:
            self.driver.stop(servo)


# ---- 서버 메시지 ----

def apply_show_hand(hand: Hand, msg: dict) -> None:
    """robot show_hand (SPEC 21.2·21.9). hand 가 있으면 공개(shake 는 보지 않는다), 없으면 shake 로 준비·대기를 가른다.
    모르는 손 이름은 무시한다. 마지막 상태에서 Temi 가 돌아다니는 중이었으면 준비·공개도 세운 채 둔다."""
    target = msg.get("hand")
    if target is not None and target not in HAND_NAMES:
        log(f"  모르는 손 {target!r} — 무시")
        return
    if hand.roaming and (target is not None or msg.get("shake") is True):
        log("  손: 돌아다니는 중이라 모두 세운 채 둬요")
        hand.idle()
        return
    if target is not None:
        log(f"  손: {HAND_LABELS[target]} 세움")
        hand.reveal(target)
    elif msg.get("shake") is True:
        log("  손: 모두 뒤로(준비)")
        hand.ready()
    else:
        log("  손: 모두 세움")
        hand.idle()


def robot_roaming(state: dict) -> bool:
    """상태의 robot 으로 Temi 가 돌아다니는 중인가 — 서버 _moving_now 와 같은 기준. robot 이 없거나 이상하면 False."""
    rb = state.get("robot")
    if not isinstance(rb, dict):
        return False
    task = rb.get("task")
    kind = task.get("kind") if isinstance(task, dict) else None
    return bool(rb.get("moving_to")) or kind in ROAMING_TASK_KINDS


def apply_state(hand: Hand, state: Any) -> None:
    """상태의 game·robot 으로 자세를 맞춘다(놓친 메시지·다시 붙음·게임 중에 켜짐·게임 중 이동 대비). game 키가 없으면(옛 서버)
    아무것도 안 한다. 서버는 같은 응답에서 상태를 로봇 동작보다 먼저 보내므로 게임 시작·끝·이동 시작에는 이쪽이 먼저 움직이고
    뒤의 show_hand 는 그대로 두거나(이미 그 자세) 세운 채 둔다(돌아다니는 중)."""
    if not isinstance(state, dict) or "game" not in state:
        return
    hand.roaming = robot_roaming(state)
    game = state["game"]
    if game is None or hand.roaming:
        if not hand.is_idle():
            log("  돌아다니는 중이라 지시봉을 모두 세워요" if game is not None else "  게임이 끝나 있어 지시봉을 모두 세워요")
            hand.idle()
    elif isinstance(game, dict) and not hand.any_back():
        log("  게임 중이라 지시봉을 모두 뒤로 눕혀요(준비)")
        hand.ready()


def handle_message(hand: Hand, raw: Any) -> None:
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    try:
        msg = json.loads(raw)
    except (TypeError, ValueError):
        return
    if not isinstance(msg, dict):
        return
    if msg.get("type") == "robot" and msg.get("action") == "show_hand":
        apply_show_hand(hand, msg)
    elif msg.get("type") == "state":
        apply_state(hand, msg.get("state"))


def run_selftest(hand: Hand, hold: float = SELFTEST_HOLD_SEC) -> None:
    """서버 없이: 모두 세움 → 모두 뒤로 → 바위 세움 → (뒤로) 가위 세움 → (뒤로) 보 세움 → 모두 세움."""
    log("시험: 모두 세움(대기)")
    hand.idle()
    hand.sleep(hold)
    log("시험: 모두 뒤로(준비)")
    hand.ready()
    hand.sleep(hold)
    for name in HAND_NAMES:
        log(f"시험: {HAND_LABELS[name]} 세움")
        hand.reveal(name)
        hand.sleep(hold)
    hand.idle()
    log("시험 끝: 모두 세움")
