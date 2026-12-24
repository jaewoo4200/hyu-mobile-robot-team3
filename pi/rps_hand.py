#!/usr/bin/env python3
"""
하원 후 할 일 퀘스트 Temi · 라즈베리파이 가위바위보 서보 손 (SPEC 21.4)

하는 일:
    서버 WebSocket 에 듣기 전용 역할 hand 로 붙어(ws://<서버>/ws?role=hand, SPEC 21.3)
    {"type": "robot", "action": "show_hand", "hand": "rock"|"scissors"|"paper"|null, "shake": bool} 를 따라
    지시봉 자세를 바꾼다. 판정·손 고르기는 서버가 한다 — 여기서는 받은 대로만 움직인다.
    자세 (2026-12-18 새 손 동작, SPEC 21.9 — 자세한 규칙은 옆 파일 hand_motion.py):
        대기 = 모두 세움(켜질 때·게임 끝) · 준비 = 모두 뒤로 눕힘(hand=null, shake=true: 게임 시작·다음 판)
        공개 = Temi 손만 세움(hand=이름; 앞 판 손이 서 있으면 모두 눕히고 0.3초 쉰 뒤) · 끝 = 모두 세움(hand=null, shake=false)
    상태 메시지의 game 으로도 자세를 맞춘다(null 이면 세움, 게임 중인데 눕힌 것이 없으면 준비 — 놓친 메시지 대비).
    게임 중이어도 상태의 robot 이 돌아다니는 중(moving_to·따라가기·말로 시킨 이동)이면 모두 세우고 준비·공개는 세운 채 둔다.
    hand_motion.py 를 같은 폴더에 함께 복사해야 한다(pi/README.md 2절).

서보 (SG-90 4개, BCM 번호 · 헤더 핀):
    바위 rock GPIO12(32) · 가위 scissors GPIO13(33) · 보 paper GPIO5(29) · 예비 spare GPIO6(31, 게임에는 안 씀)
    lgpio 를 직접 쓴다: gpiochip_open → gpio_claim_output → tx_servo(h, g, 펄스 µs, 50) → 0.6초 뒤 tx_servo(h, g, 0) 으로 펄스를 끊는다
    (떨림·소음 없음, 가벼운 지시봉은 기어 마찰로 선다). 한 번에 서보 하나만 움직인다(전류 봉우리 줄이기).
    gpiozero Servo 는 쓰지 않는다(lgpio 핀 팩토리가 듀티를 정수 %로 잘라 6단계뿐, SPEC 21.6).

필요 패키지 (Pi):
    sudo apt install python3-lgpio          # PyPI 에 cp313 바퀴가 없다 — venv 는 include-system-site-packages = true
    venv/bin/pip install websocket-client
    lgpio 는 작업 폴더에 FIFO 를 만들므로 쓰기 가능한 폴더에서 실행한다(systemd 는 WorkingDirectory).

사용:
    python3 rps_hand.py --server http://192.168.1.4:8000          # 또는 env SERVER_URL (systemd 의 temi.env)
    python3 rps_hand.py --dry-run --server http://127.0.0.1:8000   # lgpio 없이 할 일을 출력 (노트북에서 시험)
    python3 rps_hand.py --selftest                                 # 서버 없이 세움→뒤로→바위→가위→보→세움 (배선 확인)
    python3 rps_hand.py --move rock=1500                           # 서보 하나를 그 펄스로 (펄스 맞추기, README)

펄스 바꾸기 (인자 또는 env, 서보마다 현장에서 맞춘다 — 허용 500~2500 µs 밖은 거부):
    --up-us 1500                              똑바로 세움(대기·공개), 모든 서보 같은 값
    --down-us rock=650,paper=2350             뒤로 눕힘(준비), 이름별 (안 적은 서보는 기본값). 이름은 예전 그대로
                                              'down' 이지만 뜻은 '뒤로 눕힘' — 세움보다 작아도 커도 된다(혼을 끼운 방향대로)
    --pins rock=12,scissors=13,paper=5,spare=6
    env: HAND_DOWN_US · HAND_UP_US · HAND_PINS · HAND_GPIOCHIP(기본 0)

보조배터리 깨우기 (선택, SPEC 21.8 — 부하가 작으면 꺼지는 보조배터리로 서보 5V 를 줄 때, README):
    env HAND_KEEPALIVE_GPIO=26 (비우면 끔, 기본) · HAND_KEEPALIVE_EVERY_SEC(기본 10) · HAND_KEEPALIVE_ON_SEC(기본 1).
    서버 모드에서만 그 핀을 EVERY 초마다 ON 초 HIGH 로 더미 부하를 켠다. 서보가 움직이는 차례는 건너뛰고, 끝낼 때 LOW 로 놓는다.

끝내기: SIGTERM·SIGINT(Ctrl+C) 에 펄스를 끊고 핀을 놓고 끝낸다.
    신호는 Shutdown 예외로 던지면서 깃발(_shutdown_signal)로도 남긴다 — websocket-client close() 처럼 맨 except 로
    예외를 삼키는 남의 코드 안에서 신호가 와도, 연결을 닫은 뒤·다시 붙기 전에 깃발을 보고 끝낸다.

상태: 실물 미검증 (서보·Pi 없이 가짜 lgpio·가짜 WebSocket 테스트와 --dry-run 만 확인).
    깨우기 회로는 2026-12-15 LED 로 켜짐·꺼짐 확인. 이 코드의 깨우기와 2WPB050 이 깨어 있는지는 시험 전.
    2026-12-18 새 손 동작(세움·뒤로)도 실물 시험 전.
"""

import argparse
import json
import math
import os
import signal
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any, Callable, Optional

try:
    from hand_motion import HAND_LABELS, SERVO_NAMES, Hand, ServoConfig, handle_message, log, run_selftest
except ImportError as e:  # rps_hand.py 만 복사하고 옆의 hand_motion.py 를 빠뜨린 경우 (서비스가 이 줄을 남기며 다시 켜진다)
    sys.exit(f"hand_motion.py 를 불러오지 못했어요({e}) — rps_hand.py 와 같은 폴더에 함께 복사해 주세요 (pi/README.md 2절)")

DEFAULT_PINS = {"rock": 12, "scissors": 13, "paper": 5, "spare": 6}
DEFAULT_BACK_US = 600                                 # 뒤로 눕힘(준비) 기본 — env HAND_DOWN_US 로 서보마다 맞춘다
DEFAULT_UP_US = 1500                                  # 똑바로 세움(대기·공개) 기본 — 2026-12-18 지시봉을 1500 µs 에서 세워 끼움
PULSE_MIN_US = 500
PULSE_MAX_US = 2500
GPIO_MAX = 27                                         # 40핀 헤더의 BCM 번호 범위 0~27
SERVO_HZ = 50
BACKOFF_START_SEC = 1.0
BACKOFF_MAX_SEC = 30.0
RECV_TIMEOUT_SEC = 30.0                               # 이만큼 아무 메시지가 없으면 ping, 그다음에도 없으면 다시 붙는다
CLOSE_TIMEOUT_SEC = 1.0                               # 연결을 닫을 때 서버의 닫기 답을 기다리는 최대 시간 (websocket-client 기본 3초)
DEFAULT_SERVER = "http://127.0.0.1:8000"
PING_MESSAGE = json.dumps({"type": "ping"})
KEEPALIVE_EVERY_DEFAULT_SEC = 10.0                    # 보조배터리 깨우기 (SPEC 21.8): 이만큼마다
KEEPALIVE_ON_DEFAULT_SEC = 1.0                        # 이만큼 부하를 켠다
KEEPALIVE_ON_MIN_SEC = 0.1
KEEPALIVE_ON_MAX_SEC = 3.0
KEEPALIVE_EVERY_MAX_SEC = 60.0
KEEPALIVE_MIN_RATIO = 4                               # 간격 ≥ 켜는 시간 × 4 (25 % 이하) — 1/4 W 저항이 켜 두면 꽉 찬다
KEEPALIVE_JOIN_SEC = 1.0                              # 끝낼 때 스레드를 기다리는 최대 시간 (못 기다려도 핀은 LOW 로 놓는다)
KEEPALIVE_RESERVED_GPIOS = {                          # 깨우기 핀으로 못 쓰는 핀 — 같은 Pi 가 이미 쓴다
    0: "HAT ID EEPROM ID_SD", 1: "HAT ID EEPROM ID_SC",
    2: "UPS(SPEC 22) 가 쓰는 I2C-1 SDA", 3: "UPS(SPEC 22) 가 쓰는 I2C-1 SCL",
}
KEEPALIVE_THREAD_NAME = "hand-keepalive"
DRY_RUN_KEEPALIVE_SHOWN = 2                           # --dry-run 은 첫 켬·끔만 찍는다 (매 차례 찍으면 시끄럽다)


class Shutdown(BaseException):
    """SIGTERM·SIGINT — 하던 동작을 멈추고(finally 에서 펄스를 끊음) 끝낸다. 연결 오류 처리(except Exception)에 걸리지 않게 BaseException."""


_shutdown_signal: Optional[int] = None                # 받은 끝내기 신호. 남의 코드가 Shutdown 을 삼켜도 남는다 (SPEC 21.4)


def raise_if_shutdown() -> None:
    """끝내기 신호를 받았으면(Shutdown 이 어디선가 삼켜졌어도) 다시 던진다."""
    if _shutdown_signal is not None:
        raise Shutdown(_shutdown_signal)


# ---- 설정 ----

def parse_pulse(value: Any, what: str) -> int:
    try:
        us = int(str(value).strip())
    except ValueError as e:
        raise ValueError(f"{what}: 숫자가 아니에요 ({value!r})") from e
    if not PULSE_MIN_US <= us <= PULSE_MAX_US:
        raise ValueError(f"{what}: {us} µs 는 허용 범위 {PULSE_MIN_US}~{PULSE_MAX_US} µs 밖이에요")
    return us


def parse_gpio(value: Any, what: str) -> int:
    try:
        gpio = int(str(value).strip())
    except ValueError as e:
        raise ValueError(f"{what}: 숫자가 아니에요 ({value!r})") from e
    if not 0 <= gpio <= GPIO_MAX:
        raise ValueError(f"{what}: GPIO{gpio} 는 0~{GPIO_MAX} 밖이에요")
    return gpio


def parse_named_values(text: str, what: str, parse_one: Callable[[Any, str], int]) -> dict[str, int]:
    """'' → {} (기본값), '1500' → 모든 서보, 'rock=1500,paper=1400' → 이름별."""
    text = (text or "").strip()
    if not text:
        return {}
    if "=" not in text:
        value = parse_one(text, what)
        return {name: value for name in SERVO_NAMES}
    out: dict[str, int] = {}
    for part in text.split(","):
        name, sep, raw = part.partition("=")
        name = name.strip().lower()
        if not sep or name not in SERVO_NAMES:
            raise ValueError(f"{what}: '{part.strip()}' — 이름은 {', '.join(SERVO_NAMES)} 중 하나 (예: rock=1500)")
        out = {**out, name: parse_one(raw, f"{what} {name}")}
    return out


def build_servos(pins_text: str = "", back_text: str = "", up_text: str = "") -> tuple[ServoConfig, ...]:
    """back_text = --down-us·HAND_DOWN_US(뒤로 눕힘, 준비), up_text = --up-us·HAND_UP_US(똑바로 세움). 뒤로가 세움보다
    작아도 커도 된다(혼을 끼운 방향대로) — 같은 값만 거부한다."""
    pins = {**DEFAULT_PINS, **parse_named_values(pins_text, "핀", parse_gpio)}
    backs = parse_named_values(back_text, "뒤로(준비) 펄스 HAND_DOWN_US", parse_pulse)
    ups = parse_named_values(up_text, "세움 펄스 HAND_UP_US", parse_pulse)
    if len(set(pins.values())) != len(pins):
        raise ValueError(f"핀이 겹쳐요: {pins}")
    servos = tuple(ServoConfig(name, pins[name], backs.get(name, DEFAULT_BACK_US), ups.get(name, DEFAULT_UP_US))
                   for name in SERVO_NAMES)
    for s in servos:
        if s.back_us == s.up_us:
            raise ValueError(f"{s.name}: 뒤로(HAND_DOWN_US)와 세움(HAND_UP_US) 펄스가 같아요 ({s.back_us} µs) — 움직이지 않아요")
    return servos


@dataclass(frozen=True)
class KeepAliveConfig:
    """보조배터리 깨우기 (SPEC 21.8): every_sec 마다 on_sec 동안 gpio 를 HIGH (더미 부하 켬)."""
    gpio: int
    every_sec: float
    on_sec: float


def parse_seconds(value: Any, what: str) -> float:
    try:
        sec = float(str(value).strip())
    except ValueError as e:
        raise ValueError(f"{what}: 숫자가 아니에요 ({value!r})") from e
    if not math.isfinite(sec):
        raise ValueError(f"{what}: {value!r} 는 쓸 수 없어요")
    return sec


def build_keepalive(gpio_text: str, every_text: str, on_text: str,
                    servos: tuple[ServoConfig, ...]) -> Optional[KeepAliveConfig]:
    """핀이 비어 있으면 None(끔, 기본). 저항이 뜨거워지지 않게 켜는 시간·비율을 막는다."""
    gpio_text = (gpio_text or "").strip()
    if not gpio_text:
        return None
    gpio = parse_gpio(gpio_text, "보조배터리 깨우기 핀")
    if gpio in KEEPALIVE_RESERVED_GPIOS:
        raise ValueError(f"보조배터리 깨우기 핀 GPIO{gpio} 은 이미 쓰는 핀이에요({KEEPALIVE_RESERVED_GPIOS[gpio]}) — 보통 26")
    for s in servos:
        if s.gpio == gpio:
            raise ValueError(f"보조배터리 깨우기 핀 GPIO{gpio} 이 {HAND_LABELS[s.name]} 서보 핀과 겹쳐요")
    on = parse_seconds(on_text or KEEPALIVE_ON_DEFAULT_SEC, "보조배터리 깨우기 켜는 시간")
    every = parse_seconds(every_text or KEEPALIVE_EVERY_DEFAULT_SEC, "보조배터리 깨우기 간격")
    if not KEEPALIVE_ON_MIN_SEC <= on <= KEEPALIVE_ON_MAX_SEC:
        raise ValueError(f"보조배터리 깨우기 켜는 시간 {on:g}초는 {KEEPALIVE_ON_MIN_SEC:g}~{KEEPALIVE_ON_MAX_SEC:g}초 밖이에요")
    shortest = on * KEEPALIVE_MIN_RATIO
    if not shortest <= every <= KEEPALIVE_EVERY_MAX_SEC:
        raise ValueError(f"보조배터리 깨우기 간격 {every:g}초는 {shortest:g}~{KEEPALIVE_EVERY_MAX_SEC:g}초 밖이에요 "
                         f"(켜는 시간의 {KEEPALIVE_MIN_RATIO}배 이상 — 저항이 뜨거워지지 않게)")
    return KeepAliveConfig(gpio, every, on)


def to_ws_url(server: str) -> str:
    """http://host:8000 → ws://host:8000/ws?role=hand (https → wss). 스킴이 없으면 http 로 본다."""
    text = (server or "").strip()
    if "://" not in text:
        text = "http://" + text
    parts = urllib.parse.urlsplit(text)
    scheme = {"http": "ws", "https": "wss", "ws": "ws", "wss": "wss"}.get(parts.scheme.lower())
    if scheme is None or not parts.netloc:
        raise ValueError(f"서버 주소가 이상해요: {server!r} (예: http://192.168.1.4:8000)")
    return f"{scheme}://{parts.netloc}{parts.path.rstrip('/')}/ws?role=hand"


# ---- 서보 구동 ----

def cleanup_call(label: str, fn: Callable[..., Any], *args: Any) -> None:
    """끝내는 중의 정리 호출: 실패해도 기록만 하고 다음 정리를 이어 간다."""
    try:
        fn(*args)
    except Exception as e:  # 끝내는 중이라 기록만 하고 계속
        log(f"  {label} 실패: {e}")


class LgpioServos:
    """lgpio 로 서보 펄스를 직접 낸다 (SPEC 21.4). lg 는 lgpio 모듈(테스트는 가짜).
    lgpio 호출은 self.lock 으로 한 줄로 세운다 — 보조배터리 깨우기 스레드가 같은 칩 핸들을 쓴다(21.8)."""

    def __init__(self, servos: tuple[ServoConfig, ...], lg: Any, chip: int = 0):
        self.lg = lg
        self.servos = servos
        self.lock = threading.Lock()
        self.handle = lg.gpiochip_open(chip)
        self.claimed: tuple[ServoConfig, ...] = ()
        self.pulsing: frozenset[int] = frozenset()    # 펄스를 내고 아직 끊지 않은 핀 — 닫을 때 이 핀만 끊는다
        try:
            for s in servos:
                lg.gpio_claim_output(self.handle, s.gpio, 0)
                self.claimed = self.claimed + (s,)
        except Exception:
            self.close()
            raise

    def pulse(self, servo: ServoConfig, us: int) -> None:
        with self.lock:
            self.pulsing = self.pulsing | {servo.gpio}  # 부르기 전에 적는다 — 중간에 끊겨도 닫을 때 끊게
            self.lg.tx_servo(self.handle, servo.gpio, us, SERVO_HZ)

    def stop(self, servo: ServoConfig) -> None:
        with self.lock:
            self.lg.tx_servo(self.handle, servo.gpio, 0)
            self.pulsing = self.pulsing - {servo.gpio}

    def open_keepalive_pin(self, gpio: int) -> "LgpioKeepAlivePin":
        return LgpioKeepAlivePin(self.lg, self.handle, gpio, self.lock)

    def close(self) -> None:
        """끊지 않은 펄스만 끊고 모든 핀을 놓는다. 하나가 실패해도 나머지는 끝까지.
        펄스를 낸 적 없는 핀에 tx_servo 0 을 보내면 lgpio 가 'bad PWM micros' 로 거절해 헷갈리는 '정리 실패' 가 남았다."""
        with self.lock:
            for s in self.claimed:
                if s.gpio in self.pulsing:
                    cleanup_call(f"GPIO{s.gpio} 정리", self.lg.tx_servo, self.handle, s.gpio, 0)
                cleanup_call(f"GPIO{s.gpio} 정리", self.lg.gpio_free, self.handle, s.gpio)
            self.claimed = ()
            self.pulsing = frozenset()
            if self.handle is not None:
                cleanup_call("gpiochip 닫기", self.lg.gpiochip_close, self.handle)
                self.handle = None


class DryRunServos:
    """--dry-run: lgpio 없이 할 일만 출력한다."""

    def pulse(self, servo: ServoConfig, us: int) -> None:
        log(f"  [dry-run] {HAND_LABELS[servo.name]}(GPIO{servo.gpio}) {us} µs")

    def stop(self, servo: ServoConfig) -> None:
        log(f"  [dry-run] {HAND_LABELS[servo.name]}(GPIO{servo.gpio}) 펄스 끊기")

    def open_keepalive_pin(self, gpio: int) -> "DryRunKeepAlivePin":
        return DryRunKeepAlivePin(gpio)

    def close(self) -> None:
        log("  [dry-run] 모든 핀 놓기")


class LgpioKeepAlivePin:
    """보조배터리 깨우기 부하 스위치(2N2222A 베이스) 핀. HIGH = 부하 켬. 서보와 같은 잠금으로 lgpio 를 부른다."""

    def __init__(self, lg: Any, handle: Any, gpio: int, lock: threading.Lock):
        self.lg = lg
        self.handle = handle
        self.gpio = gpio
        self.lock = lock
        with lock:
            lg.gpio_claim_output(handle, gpio, 0)     # 처음부터 LOW (부하 끔)
        self.claimed = True

    def write(self, on: bool) -> None:
        with self.lock:
            if self.claimed:                          # 놓은 뒤 늦게 온 쓰기(멈춘 스레드)는 무시 — 다시 켜지 않게
                self.lg.gpio_write(self.handle, self.gpio, 1 if on else 0)

    def close(self) -> None:
        """LOW 로 두고 놓는다. 쓰기가 실패해도 놓기는 한다."""
        with self.lock:
            if not self.claimed:
                return
            self.claimed = False
            cleanup_call(f"GPIO{self.gpio} 정리", self.lg.gpio_write, self.handle, self.gpio, 0)
            cleanup_call(f"GPIO{self.gpio} 정리", self.lg.gpio_free, self.handle, self.gpio)


class DryRunKeepAlivePin:
    """--dry-run: 핀 대신 출력. 매 차례 찍으면 시끄러우니 첫 켬·끔만 찍는다."""

    def __init__(self, gpio: int):
        self.gpio = gpio
        self.shown = 0
        log(f"  [dry-run] 보조배터리 깨우기 GPIO{gpio} 출력 LOW 로 잡기")

    def write(self, on: bool) -> None:
        if self.shown >= DRY_RUN_KEEPALIVE_SHOWN:
            return
        self.shown += 1
        tail = " (다음 차례부터는 출력 생략)" if self.shown == DRY_RUN_KEEPALIVE_SHOWN else ""
        log(f"  [dry-run] 보조배터리 깨우기 GPIO{self.gpio} {'HIGH (부하 켬)' if on else 'LOW (부하 끔)'}{tail}")

    def close(self) -> None:
        log(f"  [dry-run] 보조배터리 깨우기 GPIO{self.gpio} LOW·놓기")


# ---- 보조배터리 깨우기 (SPEC 21.8) ----

class KeepAlive:
    """every_sec 마다 on_sec 동안 부하를 켠다(데몬 스레드). 서보가 움직이는 중이면 건너뛴다(막 켠 뒤 시작된 움직임과는
    on_sec 안에서 겹칠 수 있다 — lgpio 호출은 잠금으로 한 줄). 핀 쓰기가 실패하면 한 번 기록하고 핀을 LOW 로 두고
    놓은 뒤 깨우기만 멈춘다."""

    def __init__(self, cfg: KeepAliveConfig, pin: Any, moving: threading.Event,
                 wait: Optional[Callable[[float], bool]] = None):
        self.cfg = cfg
        self.pin = pin
        self.moving = moving
        self.stop_event = threading.Event()
        self.wait = wait if wait is not None else self.stop_event.wait  # True = 멈추라고 함 (테스트는 가짜 시계)
        self.thread: Optional[threading.Thread] = None

    def start(self) -> None:
        log(f"보조배터리 깨우기: GPIO{self.cfg.gpio} {self.cfg.every_sec:g}초마다 {self.cfg.on_sec:g}초")
        self.thread = threading.Thread(target=self.run, name=KEEPALIVE_THREAD_NAME, daemon=True)
        self.thread.start()

    def run(self) -> None:
        while not self.wait(self.cfg.every_sec - self.cfg.on_sec):
            if not self.tick():
                return

    def tick(self) -> bool:
        """한 차례 켰다 끈다(차례마다 기록하지 않는다). 움직이는 중이면 건너뛴다. 핀을 못 쓰면 False."""
        if self.moving.is_set():
            return True
        try:
            try:
                self.pin.write(True)
                self.wait(self.cfg.on_sec)
            finally:
                self.pin.write(False)                 # 오류·멈춤이어도 끈다
        except Exception as e:  # 핀 쓰기 실패 — 손은 그대로 두고 깨우기만 멈춘다
            log(f"보조배터리 깨우기 핀 GPIO{self.cfg.gpio} 을 쓸 수 없어 깨우기를 멈춰요(핀은 LOW 로 두고 놓아요): {e}")
            self.pin.close()                          # 켠 뒤 끄기만 실패했어도 끝낼 때까지 켜 두지 않게: LOW 한 번 더·놓기
            return False
        return True

    def stop(self, join_timeout: float = KEEPALIVE_JOIN_SEC) -> None:
        """스레드를 깨워 기다린 뒤(못 기다려도) 핀을 LOW 로 두고 놓는다."""
        self.stop_event.set()
        try:
            if self.thread is not None:
                self.thread.join(join_timeout)
        finally:
            self.pin.close()


def make_keepalive(cfg: Optional[KeepAliveConfig], args: argparse.Namespace, driver: Any,
                   moving: threading.Event) -> Optional[KeepAlive]:
    """서버 모드에서만 깨우기 핀을 LOW 로 잡는다(시작은 부른 쪽이 받아 둔 뒤). 핀을 못 잡으면 깨우기 없이 손만 돈다."""
    if cfg is None:
        return None
    if not is_server_mode(args):
        log("보조배터리 깨우기: --selftest·--move 에서는 쓰지 않아요")
        return None
    try:
        pin = driver.open_keepalive_pin(cfg.gpio)
    except Exception as e:  # 다른 프로그램이 핀을 잡고 있음 등
        log(f"보조배터리 깨우기 핀 GPIO{cfg.gpio} 을 잡지 못해 깨우기 없이 계속해요: {e}")
        return None
    return KeepAlive(cfg, pin, moving)


# ---- WebSocket 연결 ----

class WsConnection:
    """websocket-client 연결을 감싸 시간 초과를 표준 TimeoutError 로 바꾼다 (HandClient 가 websocket 모듈을 모르게)."""

    def __init__(self, ws: Any, module: Any):
        self.ws = ws
        self.module = module

    def recv(self) -> Any:
        try:
            return self.ws.recv()
        except self.module.WebSocketTimeoutException as e:
            raise TimeoutError("응답 기다림 시간 초과") from e

    def send(self, text: str) -> None:
        self.ws.send(text)

    def close(self) -> None:
        self.ws.close(timeout=CLOSE_TIMEOUT_SEC)


def open_websocket(url: str, timeout: float) -> WsConnection:
    import websocket  # 지연 임포트 — 테스트는 가짜 모듈·가짜 connect 를 넘긴다

    return WsConnection(websocket.create_connection(url, timeout=timeout), websocket)


class Backoff:
    """다시 붙기 대기: 1·2·4·…·30초. 메시지를 하나라도 받으면 처음부터."""

    def __init__(self, start: float = BACKOFF_START_SEC, cap: float = BACKOFF_MAX_SEC):
        self.start = start
        self.cap = cap
        self.current = start

    def next(self) -> float:
        wait = self.current
        self.current = min(self.cap, self.current * 2)
        return wait

    def reset(self) -> None:
        self.current = self.start


class HandClient:
    """서버에 붙어 메시지를 on_message 로 넘긴다. 끊기면 Backoff 만큼 쉬고 다시 붙는다. stop_requested 가 서면 끝."""

    def __init__(self, url: str, on_message: Callable[[Any], None], connect: Callable[[str, float], Any] = open_websocket,
                 sleep: Optional[Callable[[float], None]] = None, recv_timeout: float = RECV_TIMEOUT_SEC):
        self.url = url
        self.on_message = on_message
        self.connect = connect
        self.sleep = sleep if sleep is not None else time.sleep
        self.recv_timeout = recv_timeout
        self.backoff = Backoff()
        self.stop_requested = False

    def run(self) -> None:
        while not self.stop_requested:
            raise_if_shutdown()
            try:
                conn = self.connect(self.url, self.recv_timeout)
            except Exception as e:  # 연결 거절·주소 못 찾음·서버 꺼짐 — 기다렸다 다시
                self._wait(f"연결 실패 ({e})")
                continue
            log(f"연결됨: {self.url}")
            lost = self._listen_until_lost(conn)
            if lost:
                self._wait(lost)

    def _listen_until_lost(self, conn: Any) -> Optional[str]:
        """끊길 때까지 듣고 이유를 돌려준다(멈추라고 했으면 None). 기다리기 전에 연결부터 닫는다."""
        try:
            self._listen(conn)
            return None
        except Exception as e:  # 끊김·응답 없음
            return f"연결 끊김 ({e})"
        finally:
            self._close(conn)

    def _listen(self, conn: Any) -> None:
        idle = 0
        while not self.stop_requested:
            try:
                raw = conn.recv()
            except TimeoutError:
                idle += 1
                if idle >= 2:
                    raise ConnectionError(f"{self.recv_timeout * 2:.0f}초 동안 응답 없음")
                conn.send(PING_MESSAGE)
                continue
            if raw is None or raw == "" or raw == b"":
                raise ConnectionError("서버가 연결을 닫음")
            idle = 0
            self.backoff.reset()
            self._deliver(raw)

    def _deliver(self, raw: Any) -> None:
        try:
            self.on_message(raw)
        except Exception as e:  # 서보 오류 등 — 연결은 두고 기록만 (Shutdown 은 BaseException 이라 그대로 나간다)
            log(f"  메시지 처리 실패: {e}")

    def _wait(self, reason: str) -> None:
        raise_if_shutdown()
        if self.stop_requested:
            return
        delay = self.backoff.next()
        log(f"{reason} → {delay:.0f}초 뒤 다시 붙어요")
        self.sleep(delay)

    @staticmethod
    def _close(conn: Any) -> None:
        """연결을 닫는다. 닫기 답을 기다리는 사이 온 신호를 websocket-client 가 삼키므로 닫은 뒤 깃발을 본다."""
        try:
            conn.close()
        except Exception:  # 이미 끊긴 연결 — 닫기 실패는 상관없다
            pass
        raise_if_shutdown()


# ---- 실행 ----

def install_signal_handlers() -> None:
    def _raise(signum: int, _frame: Any) -> None:
        global _shutdown_signal
        _shutdown_signal = signum                     # 먼저 남겨 둔다 — 아래 예외가 남의 코드에서 삼켜질 수 있다
        raise Shutdown(signum)

    signal.signal(signal.SIGTERM, _raise)
    signal.signal(signal.SIGINT, _raise)


def parse_move(text: str) -> tuple[str, int]:
    name, sep, raw = (text or "").partition("=")
    name = name.strip().lower()
    if not sep or name not in SERVO_NAMES:
        raise ValueError(f"--move 는 이름=펄스 (이름: {', '.join(SERVO_NAMES)}, 예: rock=1500)")
    return name, parse_pulse(raw, f"--move {name}")


def parse_args(argv: Optional[list[str]]) -> argparse.Namespace:
    env = os.environ
    ap = argparse.ArgumentParser(description="가위바위보 서보 손 (SPEC 21.4)")
    ap.add_argument("--server", default=env.get("SERVER_URL") or DEFAULT_SERVER, help="서버 주소 (기본 env SERVER_URL)")
    ap.add_argument("--pins", default=env.get("HAND_PINS", ""), help="예: rock=12,scissors=13,paper=5,spare=6")
    ap.add_argument("--down-us", default=env.get("HAND_DOWN_US", ""),
                    help=f"뒤로 눕힘(준비) 펄스 — 이름은 예전 그대로 (기본 {DEFAULT_BACK_US}, env HAND_DOWN_US)")
    ap.add_argument("--up-us", default=env.get("HAND_UP_US", ""),
                    help=f"똑바로 세움(대기·공개) 펄스 (기본 {DEFAULT_UP_US}, env HAND_UP_US)")
    ap.add_argument("--chip", type=int, default=env.get("HAND_GPIOCHIP") or "0", help="gpiochip 번호 (기본 0)")
    ap.add_argument("--dry-run", action="store_true", help="lgpio 없이 할 일만 출력")
    ap.add_argument("--selftest", action="store_true", help="서버 없이 모두 세움→모두 뒤로→바위→가위→보 세움→모두 세움")
    ap.add_argument("--move", help="서보 하나를 그 펄스로 한 번 (펄스 맞추기), 예: rock=1500")
    ap.add_argument("--keepalive-gpio", default=env.get("HAND_KEEPALIVE_GPIO", ""),
                    help="보조배터리 깨우기 부하 핀 BCM 번호, 예: 26. 비우면 끔 (기본 env HAND_KEEPALIVE_GPIO)")
    ap.add_argument("--keepalive-every-sec", default=env.get("HAND_KEEPALIVE_EVERY_SEC", ""),
                    help=f"깨우기 간격 초 (기본 {KEEPALIVE_EVERY_DEFAULT_SEC:g}, env HAND_KEEPALIVE_EVERY_SEC)")
    ap.add_argument("--keepalive-on-sec", default=env.get("HAND_KEEPALIVE_ON_SEC", ""),
                    help=f"깨우기 켜는 시간 초 (기본 {KEEPALIVE_ON_DEFAULT_SEC:g}, env HAND_KEEPALIVE_ON_SEC)")
    return ap.parse_args(argv)


def is_server_mode(args: argparse.Namespace) -> bool:
    """--selftest·--move 가 아니면 서버에 붙는 보통 모드."""
    return not (args.move or args.selftest)


def load_config(args: argparse.Namespace) -> tuple[tuple[ServoConfig, ...], Optional[KeepAliveConfig]]:
    """설정을 모두 검사한다(잘못되면 ValueError — GPIO 를 건드리기 전에)."""
    servos = build_servos(args.pins, args.down_us, args.up_us)
    keepalive = build_keepalive(args.keepalive_gpio, args.keepalive_every_sec, args.keepalive_on_sec, servos)
    if args.move:
        parse_move(args.move)
    if is_server_mode(args):
        to_ws_url(args.server)
    return servos, keepalive


def make_driver(args: argparse.Namespace, servos: tuple[ServoConfig, ...]) -> Any:
    if args.dry_run:
        return DryRunServos()
    try:
        import lgpio  # 지연 임포트 — 노트북·테스트에는 없다
    except ImportError:
        log("lgpio 가 없어요: sudo apt install python3-lgpio (venv 는 include-system-site-packages = true). 시험은 --dry-run")
        return None
    return LgpioServos(servos, lgpio, args.chip)


def websocket_available() -> bool:
    try:
        import websocket  # noqa: F401
    except ImportError:
        log("websocket-client 가 없어요: venv/bin/pip install websocket-client")
        return False
    return True


def run(args: argparse.Namespace, hand: Hand) -> None:
    if args.move:
        name, us = parse_move(args.move)
        log(f"{HAND_LABELS[name]} → {us} µs")
        hand.move_raw(name, us)
        return
    log("손: 모두 세움 (시작)")
    hand.home()
    if args.selftest:
        run_selftest(hand)
        return
    url = to_ws_url(args.server)
    log(f"손 장치 시작 → {url}")
    HandClient(url, lambda raw: handle_message(hand, raw)).run()


def release(keepalive: Optional[KeepAlive], driver: Any) -> None:
    """깨우기 핀(LOW 로 두고 놓기) → 서보 핀 → 칩 순서로 정리한다. 앞이 실패해도 뒤는 한다."""
    try:
        if keepalive is not None:
            keepalive.stop()
    finally:
        driver.close()


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    try:
        servos, keepalive_cfg = load_config(args)
    except ValueError as e:
        log(f"설정 오류: {e}")
        return 2
    if is_server_mode(args) and not websocket_available():
        return 2
    install_signal_handlers()
    try:
        driver = make_driver(args, servos)
    except Exception as e:  # GPIO 가 이미 쓰이는 중·권한 없음 등
        log(f"GPIO 를 열 수 없어요: {e} (gpio 그룹·다른 프로그램이 핀을 잡고 있는지)")
        return 1
    if driver is None:
        return 2
    hand = Hand(servos, driver)
    keepalive: Optional[KeepAlive] = None
    try:
        keepalive = make_keepalive(keepalive_cfg, args, driver, hand.moving)
        if keepalive is not None:
            keepalive.start()                         # 받아 둔 뒤에 시작 — 신호가 와도 finally 가 멈춘다
        run(args, hand)
    except Shutdown:
        log("끝내라는 신호 — 펄스를 끊고 끝내요")
    finally:
        release(keepalive, driver)
    return 0


if __name__ == "__main__":
    sys.exit(main())
