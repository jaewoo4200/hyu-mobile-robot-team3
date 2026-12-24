"""라즈베리파이 UPS 배터리 보고(poc/pi/ups_status.py, SPEC 22).

UPS(52Pi EP-0245)는 읽기만 해야 한다 — 0x29 에 값이 들어가면 펌웨어 업데이트 모드로 바뀐다.
가짜 smbus 로 레지스터 풀이·오류 기록 5분 1번·전송 헤더를 보고, 소스에 쓰기 호출이 없는지 검사한다.
"""
import importlib.util
import io
import json
import re
import urllib.error
from pathlib import Path

import pytest

from app import pi_power

SCRIPT = Path(__file__).resolve().parents[2] / "pi" / "ups_status.py"
TOKEN = "unit-test-token-123"


@pytest.fixture(scope="module")
def ups():
    spec = importlib.util.spec_from_file_location("ups_status", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeBus:
    """읽기 함수만 있는 가짜 SMBus. 낱말(16비트)은 리틀 엔디언 두 바이트에서 만든다(SMBus read_word_data 와 같다)."""

    def __init__(self, regs, fail=None):
        self.regs = regs
        self.fail = fail
        self.reads = []
        self.opened = self.closed = 0

    def __call__(self, bus_no):
        assert bus_no == 1
        self.opened += 1
        return self

    def __enter__(self):
        if self.fail:
            raise self.fail
        return self

    def __exit__(self, *exc):
        self.closed += 1
        return False

    def read_word_data(self, addr, reg):
        assert addr == 0x17
        self.reads.append(("word", reg))
        return self.regs.get(reg, 0) | (self.regs.get(reg + 1, 0) << 8)

    def read_byte_data(self, addr, reg):
        assert addr == 0x17
        self.reads.append(("byte", reg))
        return self.regs.get(reg, 0)

    def __getattr__(self, name):
        raise AssertionError(f"UPS 에 읽기 말고 다른 호출: {name}")


def regs_for(input_mv=5080, battery_mv=7950, current_ma=-200, status=0x00):
    cur = current_ma & 0xFFFF
    return {0x10: input_mv & 0xFF, 0x11: input_mv >> 8, 0x12: battery_mv & 0xFF, 0x13: battery_mv >> 8,
            0x1A: cur & 0xFF, 0x1B: cur >> 8, 0x1F: status}


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


# ---- 읽기만 한다 ----

def test_source_has_no_register_changing_calls(ups):
    # Arrange
    src = SCRIPT.read_text(encoding="utf-8")

    # Act
    found = re.findall(r"write\w*|i2c_rdwr|process_call", src, flags=re.IGNORECASE)

    # Assert
    assert found == []


def test_reader_only_reads_the_four_registers(ups):
    bus = FakeBus(regs_for())

    ups.I2cReader(bus)()

    assert bus.reads == [("word", 0x10), ("word", 0x12), ("word", 0x1A), ("byte", 0x1F)]
    assert bus.opened == bus.closed == 1


# ---- 풀이 ----

def test_decodes_little_endian_words_and_signed_current(ups):
    bus = FakeBus(regs_for(input_mv=5080, battery_mv=7950, current_ma=-200, status=0x00))

    r = ups.I2cReader(bus)()

    assert (r.input_mv, r.battery_mv, r.current_ma) == (5080, 7950, -200)
    assert r.payload() == {"battery_mv": 7950, "input_mv": 5080, "current_ma": -200,
                           "charging": False, "low": False, "fail": False}


@pytest.mark.parametrize("status,low,fail", [
    (0x00, False, False),
    (0x04, False, False),
    (0x24, True, False),      # bit5 배터리 낮음
    (0x80, False, True),      # bit7 배터리 이상
    (0xFF, True, True),
])
def test_status_bits(ups, status, low, fail):
    r = ups.decode(5000, 8000, 0, status)

    assert (r.low, r.fail) == (low, fail)


# 2026-12-18 실물 기록(events-20261218.jsonl)의 값. 상태 비트는 그때 보드가 준 bit2 — 위키 표(0=충전·1=방전)와 거꾸로였다.
BIT2 = 0x04


@pytest.mark.parametrize("input_mv,battery_mv,current_ma,status,charging", [
    (11464, 8392, 1796, BIT2, True),      # 충전기 꽂음, 전류가 들어감
    (11997, 8176, 2, BIT2, True),
    (11990, 8148, 0, BIT2, False),        # 흐르는 전류 없음
    (11993, 8195, 0, 0x00, False),
    (11915, 8167, -4, 0x00, False),
    (82, 8022, -364, 0x00, False),        # 충전기 뽑음, 전류가 나감
    (74, 7357, -774, 0x00, False),
])
def test_charging_follows_current_sign_in_logged_readings(ups, input_mv, battery_mv, current_ma, status, charging):
    r = ups.I2cReader(FakeBus(regs_for(input_mv, battery_mv, current_ma, status)))()

    assert (r.current_ma, r.charging) == (current_ma, charging)


@pytest.mark.parametrize("status", [0x00, BIT2])
def test_charging_ignores_status_bit2(ups, status):
    """펌웨어가 나중에 bit2 를 위키대로 고쳐도 결과가 뒤집히지 않는다."""
    assert ups.decode(11900, 8000, 500, status).charging is True
    assert ups.decode(80, 8000, -500 & 0xFFFF, status).charging is False


def test_charging_uses_current_after_swapping_bytes(ups):
    # -200 mA = 0xFF38 → 바이트가 거꾸로 오면 0x38FF(그대로 읽으면 양수)
    assert ups.decode(0, 0, 0x38FF, 0, swap_bytes=True).charging is False
    assert ups.decode(0, 0, 0x38FF, 0).charging is True


def test_low_battery_on_battery_power_reaches_parent_alert(ups):
    """배터리로 동작 중 낮아지면 부모 알림 조건이 된다 (거꾸로 된 비트 때문에 '충전 중'으로 막히던 것)."""
    on_battery = ups.I2cReader(FakeBus(regs_for(input_mv=80, battery_mv=7520, current_ma=-600, status=0x00)))()
    plugged_in = ups.I2cReader(FakeBus(regs_for(input_mv=11900, battery_mv=7520, current_ma=1500, status=BIT2)))()

    def state_of(r):
        return pi_power.updated(None, pi_power.clean_reading(r.payload()), "2026-12-19T10:00:00+09:00")

    assert state_of(on_battery)["on_battery"] is True and pi_power.should_notify(state_of(on_battery)) is True
    assert pi_power.should_notify(state_of(plugged_in)) is False


def test_swap_bytes_option_reverses_word_byte_order(ups):
    # 8000 mV = 0x1F40 → 바이트가 거꾸로 오면 0x401F
    r = ups.decode(input_word=0x8813, battery_word=0x401F, current_word=0x38FF, status=0, swap_bytes=True)

    assert (r.input_mv, r.battery_mv, r.current_ma) == (5000, 8000, -200)


def test_positive_current_stays_positive(ups):
    assert ups.to_signed16(310) == 310
    assert ups.to_signed16(0xFFFF) == -1


# ---- 한 차례 (읽기 → 보내기) ----

def make_reporter(ups, read, send=None, clock=None, out=None):
    out = out if out is not None else []
    clock = clock or FakeClock()
    throttle = ups.ThrottledLog(clock, out=out.append)
    return ups.Reporter(read, send, throttle, out=out.append), out, clock


def test_tick_sends_reading_payload(ups):
    sent = []
    reporter, out, _ = make_reporter(ups, ups.I2cReader(FakeBus(regs_for())), sent.append)

    reading = reporter.tick()

    assert sent == [reading] and reporter.last_sent_ok
    assert any("UPS 보고 시작" in line for line in out)


def test_i2c_error_is_logged_once_per_five_minutes_and_not_sent(ups):
    sent = []
    bus = FakeBus({}, fail=OSError(121, "Remote I/O error"))
    reporter, out, clock = make_reporter(ups, ups.I2cReader(bus), sent.append)

    for _ in range(4):                  # 1분 간격 4번
        reporter.tick()
        clock.t += 60
    clock.t += 60                       # 처음 기록에서 5분
    reporter.tick()

    assert sent == []
    assert sum("UPS 를 읽지 못했어요" in line for line in out) == 2


def test_recovery_after_i2c_error_is_logged_once(ups):
    state = {"fail": True}

    def read():
        if state["fail"]:
            raise FileNotFoundError(2, "No such file", "/dev/i2c-1")
        return ups.fake_reading()

    reporter, out, _ = make_reporter(ups, read, lambda r: 200)
    reporter.tick()
    state["fail"] = False

    reporter.tick()
    reporter.tick()

    assert sum("다시 읽혀요" in line for line in out) == 1


def test_implausible_voltage_is_not_sent(ups):
    sent = []
    reporter, out, _ = make_reporter(ups, lambda: ups.decode(5000, 0x401F + 0x8000, 0, 0), sent.append)

    assert reporter.tick() is None

    assert sent == []
    assert any("--swap-bytes" in line for line in out)


def test_http_error_is_throttled_and_never_prints_token(ups):
    def send(_r):
        raise urllib.error.HTTPError("http://h/api/device/ups", 401, "Unauthorized", {},
                                     io.BytesIO("X-Device-Token이 맞지 않아요".encode()))

    reporter, out, clock = make_reporter(ups, ups.fake_reading, send)

    reporter.tick()
    clock.t += 60
    reporter.tick()

    assert not reporter.last_sent_ok
    assert sum("서버 401" in line for line in out) == 1
    assert all(TOKEN not in line for line in out)


def test_network_error_is_logged(ups):
    def send(_r):
        raise urllib.error.URLError("Connection refused")

    reporter, out, _ = make_reporter(ups, ups.fake_reading, send)

    reporter.tick()

    assert any("전송 실패: Connection refused" in line for line in out)


# ---- 전송 ----

class FakeResp:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_post_reading_sends_json_with_device_token_header(ups):
    seen = {}

    def opener(req, timeout):
        seen.update(url=req.full_url, method=req.get_method(), body=json.loads(req.data),
                    token=req.get_header("X-device-token"), ctype=req.get_header("Content-type"), timeout=timeout)
        return FakeResp()

    status = ups.post_reading("http://h:8011/api/device/ups", TOKEN, ups.fake_reading(), opener)

    assert status == 200
    assert seen["url"] == "http://h:8011/api/device/ups" and seen["method"] == "POST"
    assert seen["token"] == TOKEN and seen["ctype"] == "application/json"
    assert set(seen["body"]) == {"battery_mv", "input_mv", "current_ma", "charging", "low", "fail"}
    assert seen["timeout"] == ups.POST_TIMEOUT_SEC


def test_dry_run_values_are_in_server_range(ups):
    r = ups.fake_reading()

    assert r.plausible() and 7400 <= r.battery_mv <= 8400


# ---- 실행 ----

def test_run_forever_waits_interval_minus_work_time(ups):
    clock = FakeClock()
    waits = []

    class Stop(Exception):
        pass

    class Rep:
        def tick(self):
            clock.t += 2

    def sleep(sec):
        waits.append(sec)
        if len(waits) == 2:
            raise Stop()

    with pytest.raises(Stop):
        ups.run_forever(Rep(), 60, sleep, clock)

    assert waits == [58, 58]


def test_main_refuses_to_post_without_token(ups, monkeypatch, capsys):
    monkeypatch.delenv("DEVICE_TOKEN", raising=False)

    rc = ups.main(["--dry-run", "--once"])

    assert rc == 2
    assert "토큰이 없어요" in capsys.readouterr().out


def test_main_once_no_post_prints_reading_without_token(ups, monkeypatch, capsys):
    monkeypatch.delenv("DEVICE_TOKEN", raising=False)

    rc = ups.main(["--dry-run", "--once", "--no-post"])

    out = capsys.readouterr().out
    assert rc == 0
    assert json.loads(out.strip().splitlines()[-1])["battery_mv"] == 7950


def test_main_once_posts_with_env_token_and_never_prints_it(ups, monkeypatch, capsys):
    monkeypatch.setenv("DEVICE_TOKEN", TOKEN)
    monkeypatch.setenv("SERVER_URL", "http://h:8011/")
    seen = {}

    def fake_post(url, token, reading, *a, **k):
        seen.update(url=url, token=token)
        return 200

    monkeypatch.setattr(ups, "post_reading", fake_post)

    rc = ups.main(["--dry-run", "--once"])

    assert rc == 0
    assert seen == {"url": "http://h:8011/api/device/ups", "token": TOKEN}
    assert TOKEN not in capsys.readouterr().out


def test_main_once_returns_error_when_post_fails(ups, monkeypatch):
    monkeypatch.setenv("DEVICE_TOKEN", TOKEN)

    def failing_post(*a, **k):
        raise urllib.error.URLError("down")

    monkeypatch.setattr(ups, "post_reading", failing_post)

    assert ups.main(["--dry-run", "--once"]) == 1
