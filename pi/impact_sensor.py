#!/usr/bin/env python3
"""
하원 후 할 일 퀘스트 Temi · Raspberry Pi 4 충격 감지 (ADXL345, I2C) → 서버 POST /api/device/impact

필요 패키지 (Pi):
    sudo raspi-config  → Interface Options → I2C 켜기
    pip install smbus2 requests
    (시뮬레이션 모드 --simulate 는 requests 만 있으면 된다)

배선 (ADXL345 ↔ Raspberry Pi 4 GPIO 헤더):
    VCC -> 3V3 (핀 1)      GND -> GND (핀 6)
    SDA -> SDA1 GPIO2 (핀 3)   SCL -> SCL1 GPIO3 (핀 5)
    CS  -> 3V3 (I2C 모드)   SDO -> GND (주소 0x53) / 3V3 (주소 0x1D)
    확인: i2cdetect -y 1  → 53 이 보이면 OK

사용:
    python3 impact_sensor.py --server http://192.168.0.10:8000 --token change-this-token
    python3 impact_sensor.py --simulate            # 센서 없이 키 입력으로 충격 전송
      (Enter = 기본 g, 숫자 입력 후 Enter = 그 g 값, q = 종료)

동작:
    |a| - 1g 가 --threshold 를 넘으면 충격 1회로 보고하고 --cooldown 초 동안은 무시한다.
    SPEC 4.6: 서버가 10분 창 횟수·큰 충격(2.5g 등) 판정을 하므로 여기서는 g 값만 보낸다.

상태: 실물 미검증 (Pi 와 ADXL345 가 없어 --simulate 와 py_compile 만 확인).
"""

import argparse
import math
import sys
import time

try:
    import requests
except ImportError:  # pragma: no cover - 안내용
    print("requests 가 없습니다: pip install requests", file=sys.stderr)
    raise

ADXL345_DEFAULT_ADDR = 0x53
REG_DEVID = 0x00
REG_BW_RATE = 0x2C
REG_POWER_CTL = 0x2D
REG_DATA_FORMAT = 0x31
REG_DATAX0 = 0x32
SCALE_G_PER_LSB = 0.004  # FULL_RES 모드 4mg/LSB


class Adxl345:
    """smbus2 로 ADXL345 를 읽는 최소 드라이버."""

    def __init__(self, bus_no=1, addr=ADXL345_DEFAULT_ADDR):
        from smbus2 import SMBus  # 센서 모드에서만 import

        self.bus = SMBus(bus_no)
        self.addr = addr
        devid = self.bus.read_byte_data(addr, REG_DEVID)
        if devid != 0xE5:
            raise RuntimeError(f"ADXL345 DEVID=0x{devid:02X} (기대 0xE5). 배선/주소 확인")
        self.bus.write_byte_data(addr, REG_BW_RATE, 0x0A)      # 100Hz
        self.bus.write_byte_data(addr, REG_DATA_FORMAT, 0x0B)  # FULL_RES, ±16g
        self.bus.write_byte_data(addr, REG_POWER_CTL, 0x08)    # 측정 모드

    def read_g(self):
        raw = self.bus.read_i2c_block_data(self.addr, REG_DATAX0, 6)
        vals = []
        for lo, hi in ((raw[0], raw[1]), (raw[2], raw[3]), (raw[4], raw[5])):
            v = (hi << 8) | lo
            if v & 0x8000:
                v -= 0x10000
            vals.append(v * SCALE_G_PER_LSB)
        return tuple(vals)


class ImpactSender:
    """서버로 충격을 보낸다. 실패하면 최근 1건을 보관했다가 다음 기회에 재시도."""

    def __init__(self, server, token, timeout=3.0):
        self.url = server.rstrip("/") + "/api/device/impact"
        self.headers = {"Content-Type": "application/json", "X-Device-Token": token}
        self.timeout = timeout
        self.pending = None
        self.last_retry = 0.0

    def send(self, g):
        if not self._post({"g": round(float(g), 2)}):
            self.pending = {"g": round(float(g), 2)}
            self.last_retry = time.monotonic()
            print("[impact] 전송 실패 → 보관(최근 1건)")

    def retry_if_needed(self, interval=3.0):
        if self.pending and time.monotonic() - self.last_retry >= interval:
            self.last_retry = time.monotonic()
            if self._post(self.pending):
                print("[impact] 재시도 성공")
                self.pending = None

    def _post(self, payload):
        try:
            r = requests.post(self.url, json=payload, headers=self.headers, timeout=self.timeout)
            print(f"[impact] POST {self.url} {payload} -> {r.status_code}")
            return 200 <= r.status_code < 300
        except requests.RequestException as e:
            print(f"[impact] POST 실패: {e}")
            return False


def run_sensor(args):
    sensor = Adxl345(bus_no=args.bus, addr=args.addr)
    sender = ImpactSender(args.server, args.token)
    print(f"[impact] 센서 모드. 임계 {args.threshold}g, 쿨다운 {args.cooldown}s, 샘플 {args.interval}s")
    last_impact = 0.0
    while True:
        ax, ay, az = sensor.read_g()
        mag = math.sqrt(ax * ax + ay * ay + az * az)
        excess = abs(mag - 1.0)
        now = time.monotonic()
        if excess > args.threshold and now - last_impact >= args.cooldown:
            last_impact = now
            print(f"[impact] 충격 |a|={mag:.2f}g (초과 {excess:.2f}g)")
            sender.send(mag)
        sender.retry_if_needed()
        time.sleep(args.interval)


def run_simulate(args):
    sender = ImpactSender(args.server, args.token)
    print("[impact] 시뮬레이션 모드. Enter = %.1fg 전송, 숫자 입력 = 그 g 값 전송, q = 종료"
          % args.sim_g)
    while True:
        try:
            line = input("impact> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if line.lower() in ("q", "quit", "exit"):
            return
        if line == "":
            g = args.sim_g
        else:
            try:
                g = float(line)
            except ValueError:
                print("숫자나 빈 줄, q 만 입력")
                continue
        sender.send(g)
        sender.retry_if_needed()


def main():
    p = argparse.ArgumentParser(description="ADXL345 충격 감지 → Temi 퀘스트 서버")
    p.add_argument("--server", default="http://127.0.0.1:8000", help="서버 URL (끝 슬래시 없이)")
    p.add_argument("--token", default="change-this-token", help="X-Device-Token (서버 .env DEVICE_SHARED_TOKEN)")
    p.add_argument("--threshold", type=float, default=1.2, help="|a|-1g 충격 임계 (g)")
    p.add_argument("--cooldown", type=float, default=1.0, help="충격 보고 후 무시 시간 (초)")
    p.add_argument("--interval", type=float, default=0.01, help="샘플 주기 (초)")
    p.add_argument("--bus", type=int, default=1, help="I2C 버스 번호 (Pi 4 = 1)")
    p.add_argument("--addr", type=lambda s: int(s, 0), default=ADXL345_DEFAULT_ADDR,
                   help="ADXL345 I2C 주소 (0x53 또는 0x1D)")
    p.add_argument("--simulate", action="store_true", help="센서 없이 키 입력으로 충격 전송")
    p.add_argument("--sim-g", type=float, default=1.8, help="시뮬레이션에서 Enter 만 쳤을 때 g 값")
    args = p.parse_args()

    try:
        if args.simulate:
            run_simulate(args)
        else:
            run_sensor(args)
    except KeyboardInterrupt:
        print("\n[impact] 종료")


if __name__ == "__main__":
    main()
