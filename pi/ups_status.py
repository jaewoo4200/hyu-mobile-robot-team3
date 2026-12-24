#!/usr/bin/env python3
"""
하원 후 할 일 퀘스트 Temi · 라즈베리파이 UPS 배터리 → 서버 POST /api/device/ups (SPEC 22)

부품: 52Pi EP-0245 (UPS Gen 6). 18650 두 개를 직렬(2S, 완충 8.4V)로 넣어야 켜진다 — 보호·자동 켜짐 기준이 7400 mV.

레지스터 (I2C 버스 1, 주소 0x17, 제조사 위키 wiki-md.52pi.com/docs/EP-0245):
    0x10 입력 전압 mV (16비트) · 0x12 배터리 전압 mV (16비트) · 0x1A 배터리 전류 mA (16비트, 부호 있음)
    0x1F 상태 SR1 (8비트): bit5 배터리 낮음, bit7 배터리 이상. 퍼센트 레지스터는 없다(서버가 전압으로 어림).
    충전 중(charging)은 **전류의 부호**로 정한다: 양수 = 배터리로 들어감. SR1 bit2 는 쓰지 않는다 — 위키 표에는 0=충전·1=방전이지만
    2026-12-18 실물 기록에서 전류가 흐른 327건이 모두 거꾸로였다(들어올 때 1, 나갈 때 0. 나머지 11건은 0 mA).
    위키에는 전류 부호의 뜻이 없어 같은 기록의 입력 전압으로 확인했다(전원 있음 최대 +1796 mA, 없음 -364~-774 mA).
    **읽기만 한다.** 이 파일에는 레지스터를 바꾸는 함수 호출이 하나도 없다(테스트가 소스를 검사한다).
    0x29 는 0xA5A5 가 들어가면 펌웨어 업데이트(OTA) 모드로 바뀌고, 0x21·0x23·0x25 는 보호 전압·종료 타이머라 건드리지 않는다.

바이트 순서 (확인 못 함 — 현장에서 볼 것):
    위키 표에는 16비트 값의 바이트 순서가 적혀 있지 않다. 위키 예제가 smbus2 read_word_data(SMBus 낱말 읽기 = 아래 바이트 먼저,
    리틀 엔디언)로 읽으므로 그대로 따른다. 현장에서 `--once --no-post` 로 배터리 전압이 7000~8500 근처인지 본다.
    터무니없으면(예: 8.0V 가 16415) `--swap-bytes` 로 바꿔 본다. 20000 mV 를 넘는 값은 보내지 않고 기록만 남긴다.

필요 패키지 (Pi): I2C 켜기(sudo raspi-config nonint do_i2c 0), venv/bin/pip install smbus2 (또는 sudo apt install python3-smbus2)
확인: i2cdetect -y 1 → 17 이 보이면 OK

사용:
    python3 ups_status.py                                   # env SERVER_URL·DEVICE_TOKEN (systemd 의 temi.env), 60초마다
    python3 ups_status.py --once --no-post                  # 한 번 읽어 출력만 (서버·토큰 없이, 바이트 순서 확인)
    python3 ups_status.py --dry-run --server http://127.0.0.1:8011 --token change-this-token --once   # UPS 없이 가짜 값

오류: UPS 가 없거나 I2C 오류면 5분에 한 번만 기록하고 그 차례는 보내지 않는다. 토큰은 어디에도 출력하지 않는다.

상태: 실물 미검증 (UPS·배터리 미도착 — 가짜 smbus 테스트와 --dry-run 만 확인).
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from typing import Any, Callable, Optional

UPS_BUS = 1
UPS_ADDR = 0x17
REG_INPUT_MV = 0x10
REG_BATTERY_MV = 0x12
REG_BATTERY_MA = 0x1A
REG_STATUS = 0x1F
STATUS_LOW = 1 << 5
STATUS_FAIL = 1 << 7
MV_MAX = 20000                       # 서버 범위 검사와 같다 (SPEC 22.2)
INTERVAL_SEC = 60.0
ERROR_LOG_EVERY_SEC = 300.0          # 같은 종류의 오류는 5분에 한 번만 기록
POST_TIMEOUT_SEC = 5.0
DEFAULT_SERVER = "http://127.0.0.1:8000"
FAKE_READING = {"battery_mv": 7950, "input_mv": 5080, "current_ma": 310, "charging": True, "low": False, "fail": False}


def log(msg: str) -> None:
    print(msg, flush=True)


@dataclass(frozen=True)
class UpsReading:
    battery_mv: int
    input_mv: int
    current_ma: int
    charging: bool
    low: bool
    fail: bool

    def payload(self) -> dict:
        return asdict(self)

    def plausible(self) -> bool:
        return 0 <= self.battery_mv <= MV_MAX and 0 <= self.input_mv <= MV_MAX


# ---- 읽기 ----

def swap16(value: int) -> int:
    return ((value & 0xFF) << 8) | ((value >> 8) & 0xFF)


def to_signed16(value: int) -> int:
    value &= 0xFFFF
    return value - 0x10000 if value & 0x8000 else value


def decode(input_word: int, battery_word: int, current_word: int, status: int, swap_bytes: bool = False) -> UpsReading:
    fix = swap16 if swap_bytes else (lambda v: v & 0xFFFF)
    current_ma = to_signed16(fix(current_word))
    return UpsReading(
        battery_mv=fix(battery_word),
        input_mv=fix(input_word),
        current_ma=current_ma,
        charging=current_ma > 0,
        low=bool(status & STATUS_LOW),
        fail=bool(status & STATUS_FAIL),
    )


def read_ups(bus: Any, addr: int = UPS_ADDR, swap_bytes: bool = False) -> UpsReading:
    """레지스터 넷을 읽기만 한다 (read_word_data·read_byte_data)."""
    return decode(
        input_word=bus.read_word_data(addr, REG_INPUT_MV),
        battery_word=bus.read_word_data(addr, REG_BATTERY_MV),
        current_word=bus.read_word_data(addr, REG_BATTERY_MA),
        status=bus.read_byte_data(addr, REG_STATUS),
        swap_bytes=swap_bytes,
    )


class I2cReader:
    """읽을 때마다 버스를 열고 닫는다(I2C 가 다시 잡혀도 이어 가게). bus_factory 는 smbus2.SMBus(테스트는 가짜)."""

    def __init__(self, bus_factory: Callable[[int], Any], bus_no: int = UPS_BUS, swap_bytes: bool = False):
        self.bus_factory = bus_factory
        self.bus_no = bus_no
        self.swap_bytes = swap_bytes

    def __call__(self) -> UpsReading:
        with self.bus_factory(self.bus_no) as bus:
            return read_ups(bus, UPS_ADDR, self.swap_bytes)


def fake_reading() -> UpsReading:
    return UpsReading(**FAKE_READING)


# ---- 보내기 ----

def post_reading(url: str, token: str, reading: UpsReading, opener: Callable[..., Any] = urllib.request.urlopen,
                 timeout: float = POST_TIMEOUT_SEC) -> int:
    body = json.dumps(reading.payload()).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json", "X-Device-Token": token})
    with opener(req, timeout=timeout) as resp:
        return int(getattr(resp, "status", 200))


class ThrottledLog:
    """같은 종류(key)의 기록은 every 초에 한 번만. 다시 괜찮아지면(ok) 한 번 알린다."""

    def __init__(self, clock: Callable[[], float], every: float = ERROR_LOG_EVERY_SEC, out: Callable[[str], None] = log):
        self.clock = clock
        self.every = every
        self.out = out
        self.last: dict[str, float] = {}

    def warn(self, key: str, msg: str) -> None:
        now = self.clock()
        at = self.last.get(key)
        if at is None or now - at >= self.every:
            self.out(msg)
            self.last = {**self.last, key: now}

    def ok(self, key: str, msg: str) -> None:
        if key in self.last:
            self.out(msg)
            self.last = {k: v for k, v in self.last.items() if k != key}


class Reporter:
    """한 차례(tick): 읽고 → 값이 그럴듯하면 → 보낸다. 실패는 ThrottledLog 로."""

    def __init__(self, read: Callable[[], UpsReading], send: Optional[Callable[[UpsReading], int]],
                 throttle: ThrottledLog, out: Callable[[str], None] = log):
        self.read = read
        self.send = send
        self.throttle = throttle
        self.out = out
        self.sent = 0
        self.last_sent_ok = False

    def tick(self) -> Optional[UpsReading]:
        reading = self._read()
        self.last_sent_ok = False
        if reading is not None and self.send is not None:
            self.last_sent_ok = self._send(reading)
        return reading

    def _read(self) -> Optional[UpsReading]:
        try:
            reading = self.read()
        except OSError as e:  # UPS 가 없음(errno 121)·I2C 꺼짐(/dev/i2c-1 없음)·권한
            self.throttle.warn("i2c", f"UPS 를 읽지 못했어요 ({e}) — I2C 가 켜져 있는지, UPS 가 꽂혀 있는지 보세요 (5분에 한 번만 기록)")
            return None
        self.throttle.ok("i2c", "UPS 가 다시 읽혀요")
        if not reading.plausible():
            self.throttle.warn("range", f"UPS 값이 이상해요 (배터리 {reading.battery_mv} mV, 입력 {reading.input_mv} mV) — "
                                        "바이트 순서(--swap-bytes)를 확인하세요. 보내지 않아요")
            return None
        self.throttle.ok("range", "UPS 값이 다시 정상이에요")
        return reading

    def _send(self, reading: UpsReading) -> bool:
        try:
            self.send(reading)
        except urllib.error.HTTPError as e:
            hint = " — DEVICE_TOKEN 이 서버 DEVICE_SHARED_TOKEN 과 같은지" if e.code == 401 else ""
            body = e.read()[:200].decode("utf-8", "replace")
            self.throttle.warn("http", f"서버 {e.code}: {body}{hint}")
            return False
        except (urllib.error.URLError, OSError) as e:
            self.throttle.warn("net", f"전송 실패: {getattr(e, 'reason', e)}")
            return False
        self.throttle.ok("http", "서버가 다시 받아요")
        self.throttle.ok("net", "서버에 다시 보내져요")
        if self.sent == 0:
            self.out(f"UPS 보고 시작: 배터리 {reading.battery_mv} mV · 입력 {reading.input_mv} mV · "
                     f"{'충전 중' if reading.charging else '배터리로 동작'}")
        self.sent += 1
        return True


def run_forever(reporter: Reporter, interval: float, sleep: Callable[[float], None] = time.sleep,
                clock: Callable[[], float] = time.monotonic) -> None:
    while True:
        started = clock()
        reporter.tick()
        sleep(max(0.0, interval - (clock() - started)))


# ---- 실행 ----

def parse_args(argv: Optional[list[str]]) -> argparse.Namespace:
    env = os.environ
    ap = argparse.ArgumentParser(description="UPS 배터리 → /api/device/ups (SPEC 22)")
    ap.add_argument("--server", default=env.get("SERVER_URL") or DEFAULT_SERVER, help="서버 주소 (기본 env SERVER_URL)")
    ap.add_argument("--token", default=env.get("DEVICE_TOKEN", ""), help="서버 DEVICE_SHARED_TOKEN 과 같은 값 (기본 env DEVICE_TOKEN)")
    ap.add_argument("--interval", type=float, default=INTERVAL_SEC, help="보내는 간격(초)")
    ap.add_argument("--dry-run", action="store_true", help="UPS 대신 가짜 값")
    ap.add_argument("--once", action="store_true", help="한 번 읽어 출력(과 전송)하고 끝")
    ap.add_argument("--no-post", action="store_true", help="서버에 보내지 않는다 (토큰 없이 읽기 확인)")
    ap.add_argument("--swap-bytes", action="store_true", help="16비트 값의 두 바이트를 바꿔 읽는다 (값이 터무니없을 때)")
    return ap.parse_args(argv)


def make_reader(args: argparse.Namespace) -> Optional[Callable[[], UpsReading]]:
    if args.dry_run:
        return fake_reading
    try:
        from smbus2 import SMBus  # 지연 임포트 — 노트북·테스트에는 없다
    except ImportError:
        log("smbus2 가 없어요: venv/bin/pip install smbus2 (또는 sudo apt install python3-smbus2). 시험은 --dry-run")
        return None
    return I2cReader(SMBus, UPS_BUS, args.swap_bytes)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    if not args.no_post and not args.token:
        log("토큰이 없어요: --token 또는 env DEVICE_TOKEN (서버에 보내지 않으려면 --no-post)")
        return 2
    read = make_reader(args)
    if read is None:
        return 2
    url = args.server.rstrip("/") + "/api/device/ups"
    send = None if args.no_post else (lambda r: post_reading(url, args.token, r))
    reporter = Reporter(read, send, ThrottledLog(time.monotonic))
    try:
        if args.once:
            reading = reporter.tick()
            log(json.dumps(reading.payload(), ensure_ascii=False) if reading else "읽은 값 없음")
            return 0 if reading and (send is None or reporter.last_sent_ok) else 1
        log(f"UPS → {url} ({args.interval:.0f}초마다){' [가짜 값]' if args.dry_run else ''}")
        run_forever(reporter, args.interval)
    except KeyboardInterrupt:
        log("끝")
    return 0


if __name__ == "__main__":
    sys.exit(main())
