"""라즈베리파이 가위바위보 서보 손(poc/pi/rps_hand.py + hand_motion.py, SPEC 21.4·21.8·21.9).

lgpio·websocket-client 는 노트북에 없으므로 가짜 모듈을 넘긴다. 서보를 하나씩만 움직이는지, 새 손 동작(2026-12-18:
대기 = 모두 세움, 시작 = 모두 뒤로, 공개 = 그 손만 세움, 끝 = 모두 세움), 같은 손이 또 나올 때·다시 붙을 때·게임 중에
켜질 때, game null 로 세우기, 게임 중 돌아다닐 때 세우기, 재연결 대기, 끝낼 때 펄스 끊기, 보조배터리 깨우기(21.8)를 본다.
"""
import importlib.util
import json
import shutil
import signal
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest

PI_DIR = Path(__file__).resolve().parents[2] / "pi"
SCRIPT = PI_DIR / "rps_hand.py"
U, B = 1500, 600                                      # 기본 세움(HAND_UP_US) / 뒤로 눕힘(HAND_DOWN_US) µs
SETTLE = 0.6


@pytest.fixture(scope="module")
def rh():
    """rps_hand.py 는 옆의 hand_motion.py 를 불러온다 — Pi 에서는 스크립트 폴더가 sys.path[0], 시험에서는 여기서 넣는다."""
    sys.path.insert(0, str(PI_DIR))
    try:
        spec = importlib.util.spec_from_file_location("rps_hand", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        yield mod
    finally:
        sys.path.remove(str(PI_DIR))
        sys.modules.pop("hand_motion", None)


@pytest.fixture(scope="module")
def hm(rh):
    return sys.modules["hand_motion"]


@pytest.fixture(autouse=True)
def no_pending_shutdown(rh, monkeypatch):
    """받은 끝내기 신호는 모듈 전역에 남으므로 시험마다 비우고, 끝나면 되돌린다."""
    monkeypatch.setattr(rh, "_shutdown_signal", None)


@pytest.fixture(autouse=True)
def no_hand_env(monkeypatch):
    """노트북 env 에 깨우기·펄스 값이 있어도 시험은 기본(깨우기 끔, 세움 1500·뒤로 600)에서 시작한다."""
    for name in ("HAND_KEEPALIVE_GPIO", "HAND_KEEPALIVE_EVERY_SEC", "HAND_KEEPALIVE_ON_SEC",
                 "HAND_DOWN_US", "HAND_UP_US", "HAND_PINS"):
        monkeypatch.delenv(name, raising=False)


class FakeLgpio:
    """lgpio 흉내: 부른 것을 기록하고, 동시에 펄스가 나가는 핀 수의 최댓값을 잰다.

    strict_stop=True 면 한 번도 펄스를 안 낸 핀에 tx_servo 0 을 보낼 때 현장처럼 'bad PWM micros' 로 거절한다.
    flaky_low_gpio 는 그 핀의 첫 LOW 쓰기만 한 번 실패한다 (HIGH 는 됐는데 끄기만 실패).
    """

    def __init__(self, fail_claim_gpio=None, fail_write_gpio=None, strict_stop=False, flaky_low_gpio=None):
        self.calls = []
        self.active = set()
        self.ever_pulsed = set()
        self.max_active = 0
        self.fail_claim_gpio = fail_claim_gpio
        self.fail_write_gpio = fail_write_gpio
        self.strict_stop = strict_stop
        self.flaky_low_gpio = flaky_low_gpio

    def gpiochip_open(self, chip):
        self.calls.append(("open", chip))
        return 7

    def gpio_claim_output(self, h, gpio, level=0):
        if gpio == self.fail_claim_gpio:
            raise RuntimeError("GPIO busy")
        self.calls.append(("claim", gpio, level))

    def tx_servo(self, h, gpio, pulse, freq=50):
        assert h == 7
        if not pulse and self.strict_stop and gpio not in self.ever_pulsed:
            raise RuntimeError("bad PWM micros")
        self.calls.append(("servo", gpio, pulse))
        if pulse:
            self.active.add(gpio)
            self.ever_pulsed.add(gpio)
        else:
            self.active.discard(gpio)
        self.max_active = max(self.max_active, len(self.active))

    def gpio_write(self, h, gpio, level):
        assert h == 7
        if gpio == self.fail_write_gpio:
            raise RuntimeError("GPIO write failed")
        if gpio == self.flaky_low_gpio and level == 0:
            self.flaky_low_gpio = None
            raise RuntimeError("GPIO write failed once")
        self.calls.append(("write", gpio, level))

    def gpio_free(self, h, gpio):
        self.calls.append(("free", gpio))

    def gpiochip_close(self, h):
        self.calls.append(("close", h))

    def servo_calls(self):
        return [c for c in self.calls if c[0] == "servo"]

    def pin_calls(self, gpio):
        return [c for c in self.calls if len(c) > 1 and c[1] == gpio and c[0] != "close"]


class LockCheckingLgpio(FakeLgpio):
    """lgpio 를 부를 때마다 lock 이 잡혀 있는지 본다 (lock 을 넣은 뒤부터). 안 잡힌 호출은 unlocked 에 남는다."""

    def __init__(self):
        super().__init__()
        self.lock = None
        self.checked = 0
        self.unlocked = []

    def _check(self, *call):
        if self.lock is None:
            return
        self.checked += 1
        if not self.lock.locked():
            self.unlocked.append(call)

    def gpio_claim_output(self, h, gpio, level=0):
        self._check("claim", gpio)
        super().gpio_claim_output(h, gpio, level)

    def tx_servo(self, h, gpio, pulse, freq=50):
        self._check("servo", gpio, pulse)
        super().tx_servo(h, gpio, pulse, freq)

    def gpio_write(self, h, gpio, level):
        self._check("write", gpio, level)
        super().gpio_write(h, gpio, level)

    def gpio_free(self, h, gpio):
        self._check("free", gpio)
        super().gpio_free(h, gpio)

    def gpiochip_close(self, h):
        self._check("close", h)
        super().gpiochip_close(h)


class FakeSleep:
    def __init__(self):
        self.total = 0.0
        self.calls = []

    def __call__(self, sec):
        self.calls.append(sec)
        self.total += sec


@pytest.fixture
def rig(rh):
    lg = FakeLgpio()
    servos = rh.build_servos()
    driver = rh.LgpioServos(servos, lg)
    sleep = FakeSleep()
    hand = rh.Hand(servos, driver, sleep)
    return types.SimpleNamespace(lg=lg, hand=hand, sleep=sleep, driver=driver)


def homed(rig):
    rig.hand.home()
    rig.lg.calls.clear()
    rig.sleep.calls.clear()
    rig.sleep.total = 0.0
    return rig


# ---- 설정 ----

def test_default_servos_use_spec_pins_back_600_and_upright_1500(rh):
    # Arrange · Act
    servos = {s.name: s for s in rh.build_servos()}

    # Assert
    assert {n: s.gpio for n, s in servos.items()} == {"rock": 12, "scissors": 13, "paper": 5, "spare": 6}
    assert all(s.back_us == B and s.up_us == U for s in servos.values())


def test_per_servo_pulses_override_only_named_servos(rh):
    servos = {s.name: s for s in rh.build_servos(back_text="rock=650,paper=580", up_text="1400")}

    assert (servos["rock"].back_us, servos["paper"].back_us, servos["scissors"].back_us) == (650, 580, B)
    assert all(s.up_us == 1400 for s in servos.values())


def test_back_pulse_may_be_on_either_side_of_upright(rh):
    # Arrange · Act: 혼을 반대 방향으로 끼운 서보는 뒤로 눕히는 펄스가 세움(1500)보다 크다
    servos = {s.name: s for s in rh.build_servos(back_text="rock=900,scissors=2100", up_text="1500")}

    # Assert
    assert (servos["rock"].back_us, servos["scissors"].back_us) == (900, 2100)


@pytest.mark.parametrize("text", ["400", "2600", "rock=499", "paper=2501", "abc", "foot=1500"])
def test_pulses_outside_500_to_2500_or_bad_names_are_rejected(rh, text):
    with pytest.raises(ValueError):
        rh.build_servos(back_text=text)


def test_duplicate_or_out_of_range_pins_are_rejected(rh):
    with pytest.raises(ValueError):
        rh.build_servos(pins_text="rock=13")          # 가위 기본 13 과 겹침
    with pytest.raises(ValueError):
        rh.build_servos(pins_text="spare=40")


def test_equal_back_and_upright_pulse_is_rejected(rh):
    with pytest.raises(ValueError, match="같아요"):
        rh.build_servos(back_text="rock=1500")


def test_down_us_env_and_up_us_cli_set_back_and_upright(rh, monkeypatch):
    # Arrange: 이름은 예전 그대로 — HAND_DOWN_US 는 이제 '뒤로 눕힘(준비)'
    monkeypatch.setenv("HAND_DOWN_US", "rock=2200")

    # Act
    args = rh.parse_args(["--up-us", "paper=1450"])
    servos = {s.name: s for s in rh.build_servos(args.pins, args.down_us, args.up_us)}

    # Assert
    assert servos["rock"].back_us == 2200 and servos["paper"].up_us == 1450


def test_pulse_for_maps_up_and_back_and_rejects_anything_else(hm):
    servo = hm.ServoConfig("rock", 12, 600, 1500)

    assert (servo.pulse_for(hm.UP), servo.pulse_for(hm.BACK)) == (1500, 600)
    with pytest.raises(ValueError):
        servo.pulse_for("down")


@pytest.mark.parametrize("server,expected", [
    ("http://192.168.1.4:8000", "ws://192.168.1.4:8000/ws?role=hand"),
    ("http://192.168.1.4:8000/", "ws://192.168.1.4:8000/ws?role=hand"),
    ("https://example.test", "wss://example.test/ws?role=hand"),
    ("192.168.1.4:8000", "ws://192.168.1.4:8000/ws?role=hand"),
])
def test_server_url_becomes_hand_websocket_url(rh, server, expected):
    assert rh.to_ws_url(server) == expected


def test_bad_server_url_is_rejected(rh):
    with pytest.raises(ValueError):
        rh.to_ws_url("ftp://x")


# ---- 손 동작 (SPEC 21.9) ----

def pulses(lg):
    """끊기(0)를 뺀 펄스만 (gpio, µs) 순서대로."""
    return [(c[1], c[2]) for c in lg.servo_calls() if c[2]]


def test_home_stands_all_three_upright_one_at_a_time(rig):
    # Act
    rig.hand.home()

    # Assert
    assert rig.lg.servo_calls() == [("servo", 12, U), ("servo", 12, 0), ("servo", 13, U), ("servo", 13, 0),
                                    ("servo", 5, U), ("servo", 5, 0)]
    assert rig.lg.max_active == 1
    assert rig.sleep.calls == [SETTLE] * 3
    assert rig.hand.is_idle()


def test_ready_tilts_all_three_back_one_at_a_time_without_wiggle(rig):
    homed(rig)

    rig.hand.ready()

    assert rig.lg.servo_calls() == [("servo", 12, B), ("servo", 12, 0), ("servo", 13, B), ("servo", 13, 0),
                                    ("servo", 5, B), ("servo", 5, 0)]
    assert rig.sleep.calls == [SETTLE] * 3            # 까딱이는 짧은 펄스가 없다
    assert rig.hand.positions == {"rock": "back", "scissors": "back", "paper": "back"}


def test_reveal_from_ready_raises_only_that_pointer_without_pause(rig):
    homed(rig)
    rig.hand.ready()
    rig.lg.calls.clear()
    rig.sleep.calls.clear()

    rig.hand.reveal("scissors")

    assert rig.lg.servo_calls() == [("servo", 13, U), ("servo", 13, 0)]
    assert rig.sleep.calls == [SETTLE]
    assert rig.hand.positions == {"rock": "back", "scissors": "up", "paper": "back"}


def test_next_round_reveal_tilts_previous_back_pauses_then_raises_new(rig, hm):
    # Arrange: 앞 판에 바위를 냈고 다음 판 부르기 없이 아이가 바로 손을 냈다
    homed(rig)
    rig.hand.ready()
    rig.hand.reveal("rock")
    rig.lg.calls.clear()
    rig.sleep.calls.clear()

    # Act
    rig.hand.reveal("paper")

    # Assert
    assert rig.lg.servo_calls() == [("servo", 12, B), ("servo", 12, 0), ("servo", 5, U), ("servo", 5, 0)]
    assert rig.sleep.calls == [SETTLE, hm.REVEAL_PAUSE_SEC, SETTLE]
    assert rig.hand.positions == {"rock": "back", "scissors": "back", "paper": "up"}


def test_same_hand_twice_goes_back_and_up_again_so_the_new_throw_shows(rig, hm):
    homed(rig)
    rig.hand.ready()
    rig.hand.reveal("paper")
    rig.lg.calls.clear()
    rig.sleep.calls.clear()

    rig.hand.reveal("paper")

    assert rig.lg.servo_calls() == [("servo", 5, B), ("servo", 5, 0), ("servo", 5, U), ("servo", 5, 0)]
    assert rig.sleep.calls == [SETTLE, hm.REVEAL_PAUSE_SEC, SETTLE]
    assert hm.REVEAL_PAUSE_SEC == pytest.approx(0.3)


def test_reveal_from_idle_tilts_all_back_first_so_the_pointer_rises(rig, hm):
    # Arrange: 시작 메시지를 놓쳐 셋 다 서 있다
    homed(rig)

    # Act
    rig.hand.reveal("rock")

    # Assert
    assert pulses(rig.lg) == [(12, B), (13, B), (5, B), (12, U)]
    assert rig.sleep.calls == [SETTLE, SETTLE, SETTLE, hm.REVEAL_PAUSE_SEC, SETTLE]


def test_reveal_rejects_unknown_hand_without_moving(rig):
    homed(rig)

    with pytest.raises(ValueError):
        rig.hand.reveal("lizard")

    assert rig.lg.servo_calls() == []


def test_idle_after_reveal_stands_the_other_two_back_up(rig):
    homed(rig)
    rig.hand.ready()
    rig.hand.reveal("rock")
    rig.lg.calls.clear()

    rig.hand.idle()

    assert rig.lg.servo_calls() == [("servo", 13, U), ("servo", 13, 0), ("servo", 5, U), ("servo", 5, 0)]
    assert rig.hand.is_idle()


def test_only_one_servo_pulses_at_a_time_through_a_whole_game(rig):
    rig.hand.home()
    rig.hand.ready()
    rig.hand.reveal("rock")
    rig.hand.reveal("rock")
    rig.hand.reveal("scissors")
    rig.hand.idle()

    assert rig.lg.max_active == 1 and rig.lg.active == set()


def test_pulse_is_cut_even_when_shutdown_arrives_mid_move(rh):
    lg = FakeLgpio()
    servos = rh.build_servos()

    def interrupted_sleep(_sec):
        raise rh.Shutdown(15)

    hand = rh.Hand(servos, rh.LgpioServos(servos, lg), interrupted_sleep)

    with pytest.raises(rh.Shutdown):
        hand.reveal("rock")

    assert lg.active == set()


def test_close_frees_all_pins_without_stopping_never_pulsed_ones(rig):
    # Arrange
    rig.lg.calls.clear()

    # Act
    rig.driver.close()

    # Assert
    assert rig.lg.servo_calls() == []                 # 펄스를 낸 적 없는 핀에는 tx_servo 0 을 보내지 않는다
    assert {c[1] for c in rig.lg.calls if c[0] == "free"} == {12, 13, 5, 6}
    assert rig.lg.calls[-1] == ("close", 7)


def test_close_after_move_logs_no_bad_pwm_micros_cleanup_error(rh, capsys):
    # Arrange: 현장(--move 뒤 GPIO5/6 '정리 실패')처럼 안 쓴 핀의 tx_servo 0 을 거절하는 lgpio
    lg = FakeLgpio(strict_stop=True)
    servos = rh.build_servos()
    driver = rh.LgpioServos(servos, lg)
    rh.Hand(servos, driver, FakeSleep()).move_raw("rock", 1500)

    # Act
    driver.close()

    # Assert
    assert "정리 실패" not in capsys.readouterr().out
    assert lg.servo_calls() == [("servo", 12, 1500), ("servo", 12, 0)]
    assert {c[1] for c in lg.calls if c[0] == "free"} == {12, 13, 5, 6}
    assert lg.calls[-1] == ("close", 7)


def test_close_still_cuts_a_pulse_that_was_never_stopped(rh):
    # Arrange: 펄스를 내고 끊기 전에 멈춘 경우
    lg = FakeLgpio(strict_stop=True)
    servos = rh.build_servos()
    driver = rh.LgpioServos(servos, lg)
    driver.pulse(servos[0], 1500)

    # Act
    driver.close()

    # Assert
    assert [c for c in lg.servo_calls() if c[2] == 0] == [("servo", 12, 0)]
    assert lg.active == set()
    assert {c[1] for c in lg.calls if c[0] == "free"} == {12, 13, 5, 6}


def test_claim_failure_releases_already_claimed_pins(rh):
    lg = FakeLgpio(fail_claim_gpio=5)

    with pytest.raises(RuntimeError):
        rh.LgpioServos(rh.build_servos(), lg)

    assert {c[1] for c in lg.calls if c[0] == "free"} == {12, 13}
    assert lg.calls[-1] == ("close", 7)


def test_dry_run_prints_actions_without_lgpio(rh, capsys):
    servos = rh.build_servos()
    hand = rh.Hand(servos, rh.DryRunServos(), FakeSleep())

    hand.reveal("scissors")

    out = capsys.readouterr().out
    assert "가위(GPIO13) 1500 µs" in out and "가위(GPIO13) 600 µs" in out and "펄스 끊기" in out


def test_selftest_runs_upright_back_then_each_hand_then_upright(rig, rh, capsys):
    # Arrange: 켜질 때처럼 모두 선 채로 시작
    homed(rig)

    # Act
    rh.run_selftest(rig.hand, hold=0)

    # Assert: 세움 → 모두 뒤로 → 바위 세움 → (바위 뒤로) 가위 세움 → (가위 뒤로) 보 세움 → 모두 세움
    assert pulses(rig.lg) == [(12, B), (13, B), (5, B), (12, U), (12, B), (13, U), (13, B), (5, U), (12, U), (13, U)]
    assert rig.lg.active == set() and rig.hand.is_idle()
    out = capsys.readouterr().out
    for line in ("시험: 모두 세움(대기)", "시험: 모두 뒤로(준비)", "시험: 바위 세움", "시험: 가위 세움", "시험: 보 세움",
                 "시험 끝: 모두 세움"):
        assert line in out


# ---- 서버 메시지 ----

GAME = {"kind": "rps", "round": 0}


def robot(hand, shake=False, action="show_hand"):
    return json.dumps({"type": "robot", "action": action, "hand": hand, "shake": shake})


def state(game, **extra):
    return json.dumps({"type": "state", "state": {"game": game, "phase": "idle", **extra}})


def ready_rig(rig):
    homed(rig)
    rig.hand.ready()
    rig.lg.calls.clear()
    return rig


def test_game_start_message_tilts_all_back(rig, rh, capsys):
    homed(rig)

    rh.handle_message(rig.hand, robot(None, shake=True))

    assert pulses(rig.lg) == [(12, B), (13, B), (5, B)]
    assert "손: 모두 뒤로(준비)" in capsys.readouterr().out


def test_reveal_message_raises_that_pointer_and_logs_korean(rig, rh, capsys):
    ready_rig(rig)

    rh.handle_message(rig.hand, robot("scissors"))

    assert rig.lg.servo_calls() == [("servo", 13, U), ("servo", 13, 0)]
    assert "손: 가위 세움" in capsys.readouterr().out


def test_game_end_message_stands_all_upright(rig, rh, capsys):
    ready_rig(rig)
    rig.hand.reveal("paper")
    rig.lg.calls.clear()

    rh.handle_message(rig.hand, robot(None))

    assert rig.lg.servo_calls() == [("servo", 12, U), ("servo", 12, 0), ("servo", 13, U), ("servo", 13, 0)]
    assert rig.hand.is_idle()
    assert "손: 모두 세움" in capsys.readouterr().out


def test_next_round_start_after_reveal_tilts_the_revealed_pointer_back(rig, rh):
    ready_rig(rig)
    rig.hand.reveal("rock")
    rig.lg.calls.clear()

    rh.handle_message(rig.hand, robot(None, shake=True))      # "좋아! 가위, 바위, 보!"

    assert rig.lg.servo_calls() == [("servo", 12, B), ("servo", 12, 0)]
    assert rig.hand.is_ready()


def test_start_again_while_ready_does_not_move(rig, rh):
    ready_rig(rig)

    rh.handle_message(rig.hand, robot(None, shake=True))

    assert rig.lg.servo_calls() == []


def test_reveal_with_shake_true_still_just_reveals(rig, rh):
    # 서버는 hand 와 shake 를 같이 보내지 않지만, 오면 공개로 읽는다
    ready_rig(rig)

    rh.handle_message(rig.hand, robot("rock", shake=True))

    assert rig.lg.servo_calls() == [("servo", 12, U), ("servo", 12, 0)]


def test_unknown_hand_and_other_robot_actions_are_ignored(rig, rh):
    homed(rig)

    rh.handle_message(rig.hand, robot("lizard"))
    rh.handle_message(rig.hand, robot("rock", action="speak"))
    rh.handle_message(rig.hand, "not json")
    rh.handle_message(rig.hand, json.dumps([1, 2]))

    assert rig.lg.servo_calls() == []


def test_state_with_game_null_stands_pointers_upright(rig, rh, capsys):
    # Arrange: 끝 메시지를 놓친 채 가위가 서 있고 둘은 뒤로 (게임이 끝난 뒤 안전망)
    ready_rig(rig)
    rig.hand.reveal("scissors")
    rig.lg.calls.clear()

    # Act
    rh.handle_message(rig.hand, state(None))

    # Assert
    assert rig.lg.servo_calls() == [("servo", 12, U), ("servo", 12, 0), ("servo", 5, U), ("servo", 5, 0)]
    assert rig.hand.is_idle()
    assert "게임이 끝나 있어 지시봉을 모두 세워요" in capsys.readouterr().out


def test_state_with_game_null_when_already_upright_does_not_move(rig, rh):
    homed(rig)

    rh.handle_message(rig.hand, state(None).encode())

    assert rig.lg.servo_calls() == []


def test_state_without_game_key_or_odd_game_does_not_move(rig, rh):
    homed(rig)

    rh.handle_message(rig.hand, json.dumps({"type": "state", "state": {"phase": "idle"}}))
    rh.handle_message(rig.hand, json.dumps({"type": "state", "state": None}))
    rh.handle_message(rig.hand, state("rps"))

    assert rig.lg.servo_calls() == []


def test_state_mid_game_keeps_ready_and_revealed_poses(rig, rh):
    ready_rig(rig)

    rh.handle_message(rig.hand, state(GAME))
    rig.hand.reveal("rock")
    rig.lg.calls.clear()
    rh.handle_message(rig.hand, state(GAME))

    assert rig.lg.servo_calls() == []
    assert rig.hand.positions == {"rock": "up", "scissors": "back", "paper": "back"}


def test_state_mid_game_after_restart_tilts_all_back_to_ready(rig, rh, capsys):
    # Arrange: 게임 중에 손 프로그램이 다시 켜졌다 — home 으로 모두 선 뒤 받은 첫 상태에 게임이 있다
    homed(rig)

    # Act
    rh.handle_message(rig.hand, state(GAME))

    # Assert
    assert pulses(rig.lg) == [(12, B), (13, B), (5, B)]
    assert "게임 중이라 지시봉을 모두 뒤로 눕혀요(준비)" in capsys.readouterr().out


def test_server_order_state_then_robot_plays_a_whole_game(rig, rh):
    # Arrange: 서버는 같은 응답에서 상태를 먼저, 로봇 동작을 뒤에 보낸다 (main._broadcast)
    homed(rig)
    messages = [
        state(GAME), robot(None, shake=True),         # 시작: 상태가 먼저 눕히고 시작 메시지는 그대로
        state(GAME), robot("rock"),                   # 1판 공개
        state(GAME), robot("rock"),                   # 2판: 같은 손 — 눕혔다가 다시 세움
        state(GAME), robot(None, shake=True),         # "한 판 더" 부르기
        state(GAME), robot("paper"),                  # 3판 공개
        state(None), robot(None),                     # 끝: 상태가 먼저 세우고 끝 메시지는 그대로
    ]

    # Act
    for raw in messages:
        rh.handle_message(rig.hand, raw)

    # Assert
    assert pulses(rig.lg) == [(12, B), (13, B), (5, B), (12, U), (12, B), (12, U), (12, B), (5, U), (12, U), (13, U)]
    assert rig.hand.is_idle() and rig.lg.max_active == 1


# ---- 게임 중 돌아다님 (2026-12-18 보완: 돌아다닐 때는 모두 세움) ----

def moving(to="living", kind="go"):
    """서버 상태의 robot — 말로 시킨 이동(go)·원격 이동(moving_to 만)·따라가기(follow) 흉내."""
    return {"location": "home_base", "moving_to": to, "task": {"kind": kind, "to": to} if kind else None}


STILL = {"location": "living", "moving_to": None, "task": None}


@pytest.mark.parametrize("rb", [
    moving("living", "go"),                       # "거실로 가자"
    moving("toy_box1", "go_and_back"),            # "1번 바구니 갔다 와"
    moving(None, "follow"),                       # "따라와" — moving_to 없이 task 만
    moving("living", None),                       # 부모 원격 이동(remote_goto) — task 없이 moving_to 만
])
def test_moving_mid_game_stands_all_pointers_upright(rig, rh, capsys, rb):
    # Arrange: 게임 시작으로 모두 뒤로 눕힌 뒤 아이가 이동을 시켰다 — 게임은 서버에 그대로 열려 있다
    homed(rig)
    rh.handle_message(rig.hand, state(GAME))
    rig.lg.calls.clear()

    # Act
    rh.handle_message(rig.hand, state(GAME, robot=rb))

    # Assert
    assert pulses(rig.lg) == [(12, U), (13, U), (5, U)]
    assert rig.hand.is_idle()
    assert "돌아다니는 중이라 지시봉을 모두 세워요" in capsys.readouterr().out


def test_moving_after_a_reveal_stands_the_other_two_up(rig, rh):
    ready_rig(rig)
    rig.hand.reveal("rock")
    rig.lg.calls.clear()

    rh.handle_message(rig.hand, state(GAME, robot=moving()))

    assert pulses(rig.lg) == [(13, U), (5, U)]
    assert rig.hand.is_idle()


def test_look_turn_mid_game_is_not_roaming(rig, rh):
    # "날 봐" 는 제자리에서 도는 것 — 준비 자세 그대로
    ready_rig(rig)

    rh.handle_message(rig.hand, state(GAME, robot={"moving_to": None, "task": {"kind": "look"}}))

    assert rig.lg.servo_calls() == []
    assert rig.hand.is_ready()


def test_start_and_reveal_while_roaming_keep_pointers_upright(rig, rh, capsys):
    # Arrange: 이동 중에 게임 시작·손 판정이 와도 (서버는 이동 중 게임을 막지 않는다) 세운 채 둔다
    homed(rig)

    # Act
    for raw in (state(GAME, robot=moving()), robot(None, shake=True), state(GAME, robot=moving()), robot("paper")):
        rh.handle_message(rig.hand, raw)

    # Assert
    assert rig.lg.servo_calls() == []
    assert rig.hand.is_idle()
    assert "손: 돌아다니는 중이라 모두 세운 채 둬요" in capsys.readouterr().out


def test_end_message_while_roaming_still_stands_upright(rig, rh):
    ready_rig(rig)
    rig.hand.roaming = True                       # 상태를 받은 직후 같은 응답의 끝 메시지가 먼저 처리된 경우

    rh.handle_message(rig.hand, robot(None))

    assert pulses(rig.lg) == [(12, U), (13, U), (5, U)]


def test_stopping_with_the_game_still_open_tilts_back_to_ready(rig, rh, capsys):
    # Arrange: 이동 중이라 세워 둔 채 도착했다 — 게임은 아직 열려 있다
    homed(rig)
    rh.handle_message(rig.hand, state(GAME, robot=moving()))

    # Act
    rh.handle_message(rig.hand, state(GAME, robot=STILL))

    # Assert
    assert pulses(rig.lg) == [(12, B), (13, B), (5, B)]
    assert not rig.hand.roaming
    assert "게임 중이라 지시봉을 모두 뒤로 눕혀요(준비)" in capsys.readouterr().out


def test_game_then_walk_then_play_in_server_order(rig, rh):
    # Arrange: 서버 순서(상태 먼저) — 시작 → "거실로 가자" → 도착 → 1판 공개 → 끝
    homed(rig)
    messages = [
        state(GAME, robot=STILL), robot(None, shake=True),     # 시작: 모두 뒤로
        state(GAME, robot=moving()),                           # 이동 시작: 모두 세움
        state(GAME, robot=STILL),                              # 도착: 게임이 남아 있어 다시 준비
        state(GAME, robot=STILL), robot("scissors"),           # 1판 공개
        state(None, robot=STILL), robot(None),                 # 끝: 모두 세움
    ]

    # Act
    for raw in messages:
        rh.handle_message(rig.hand, raw)

    # Assert
    assert pulses(rig.lg) == [(12, B), (13, B), (5, B), (12, U), (13, U), (5, U),
                              (12, B), (13, B), (5, B), (13, U), (12, U), (5, U)]
    assert rig.hand.is_idle() and rig.lg.max_active == 1


def test_odd_robot_field_is_not_roaming(hm):
    assert hm.robot_roaming({"game": None}) is False
    assert hm.robot_roaming({"robot": None}) is False
    assert hm.robot_roaming({"robot": {"moving_to": None, "task": "go"}}) is False
    assert hm.robot_roaming({"robot": {"moving_to": "", "task": None}}) is False


# ---- 연결 ----

def test_backoff_doubles_to_thirty_seconds_and_resets(rh):
    b = rh.Backoff()

    waits = [b.next() for _ in range(7)]
    b.reset()

    assert waits == [1, 2, 4, 8, 16, 30, 30]
    assert b.next() == 1


class FakeConn:
    def __init__(self, items):
        self.items = list(items)
        self.sent = []
        self.closed = False

    def recv(self):
        item = self.items.pop(0) if self.items else ""
        if isinstance(item, BaseException):
            raise item
        return item

    def send(self, text):
        self.sent.append(text)

    def close(self):
        self.closed = True


def make_client(rh, script, got, sleep):
    """script: connect 를 부를 때마다 차례로 쓸 것 (Exception 이면 연결 실패, list 면 그 메시지들). 다 쓰면 멈춘다."""
    plan = list(script)
    conns = []

    def connect(url, timeout):
        assert url == "ws://h:8000/ws?role=hand"
        if not plan:
            client.stop_requested = True
            raise ConnectionRefusedError("마지막")
        step = plan.pop(0)
        if isinstance(step, Exception):
            raise step
        conns.append(FakeConn(step))
        return conns[-1]

    client = rh.HandClient("ws://h:8000/ws?role=hand", got.append, connect, sleep)
    return client, conns


def test_client_retries_with_backoff_and_resets_after_a_message(rh):
    got, sleep = [], FakeSleep()
    client, conns = make_client(rh, [ConnectionRefusedError("거절"), ConnectionRefusedError("거절"),
                                     ['{"type":"state"}'], ConnectionRefusedError("거절")], got, sleep)

    client.run()

    assert got == ['{"type":"state"}']
    assert sleep.calls == [1, 2, 1, 2]           # 메시지를 받은 뒤에는 1초부터 다시
    assert conns[0].closed


def test_client_closes_dropped_connection_before_waiting(rh):
    closed_when_sleeping = []
    holder = {}

    def sleep(_sec):
        closed_when_sleeping.append(holder["conns"][0].closed)

    client, conns = make_client(rh, [["x"]], [], sleep)
    holder["conns"] = conns

    client.run()

    assert closed_when_sleeping == [True]


def test_client_pings_on_silence_and_reconnects_after_second_silence(rh):
    got, sleep = [], FakeSleep()
    client, conns = make_client(rh, [[TimeoutError(), '{"type":"pong"}', TimeoutError(), TimeoutError()]], got, sleep)

    client.run()

    assert conns[0].sent == [rh.PING_MESSAGE, rh.PING_MESSAGE]
    assert got == ['{"type":"pong"}']
    assert conns[0].closed and sleep.calls[0] == 1


def run_hand_over_connections(rh, hand, connections):
    """connections: 연결마다 받을 메시지 목록(다 쓰면 끊기고, 목록이 끝나면 멈춘다). 손 장치처럼 handle_message 로 넘긴다."""
    client, conns = make_client(rh, connections, [], FakeSleep())
    client.on_message = lambda raw: rh.handle_message(hand, raw)
    client.run()
    return conns


def test_reconnect_without_game_stands_pointers_upright(rig, rh):
    # Arrange: 판 도중 끊겨 끝 메시지를 놓쳤고, 다시 붙으니 서버가 먼저 보낸 상태에 게임이 없다
    homed(rig)
    first = [state(GAME), robot(None, shake=True), state(GAME), robot("rock")]

    # Act
    run_hand_over_connections(rh, rig.hand, [first, [state(None)]])

    # Assert
    assert rig.hand.is_idle()
    assert pulses(rig.lg) == [(12, B), (13, B), (5, B), (12, U), (13, U), (5, U)]


def test_reconnect_mid_game_keeps_the_revealed_pointer(rig, rh):
    # Arrange: 같은 프로그램이 다시 붙었고(자세 기억은 그대로) 게임은 아직 하는 중
    homed(rig)
    first = [state(GAME), robot(None, shake=True), state(GAME), robot("rock")]

    # Act
    run_hand_over_connections(rh, rig.hand, [first, [state(GAME)]])

    # Assert: 다시 붙은 뒤에는 움직이지 않았다
    assert pulses(rig.lg) == [(12, B), (13, B), (5, B), (12, U)]
    assert rig.hand.positions == {"rock": "up", "scissors": "back", "paper": "back"}


def test_client_keeps_connection_when_message_handler_fails(rh, capsys):
    sleep = FakeSleep()
    seen = []

    def handler(raw):
        seen.append(raw)
        raise RuntimeError("서보 오류")

    client, _ = make_client(rh, [["a", "b"]], [], sleep)
    client.on_message = handler

    client.run()

    assert seen == ["a", "b"]
    assert "메시지 처리 실패" in capsys.readouterr().out


def test_shutdown_passes_through_client_loop(rh):
    def connect(url, timeout):
        raise rh.Shutdown(15)

    client = rh.HandClient("ws://h/ws?role=hand", lambda raw: None, connect, FakeSleep())

    with pytest.raises(rh.Shutdown):
        client.run()


def test_open_websocket_imports_lazily_and_maps_timeout(rh, monkeypatch):
    class FakeTimeout(Exception):
        pass

    class FakeWs:
        def recv(self):
            raise FakeTimeout()

    made = {}
    fake = types.ModuleType("websocket")
    fake.WebSocketTimeoutException = FakeTimeout
    fake.create_connection = lambda url, timeout: made.update(url=url, timeout=timeout) or FakeWs()
    monkeypatch.setitem(sys.modules, "websocket", fake)

    conn = rh.open_websocket("ws://h/ws?role=hand", 30.0)

    assert made == {"url": "ws://h/ws?role=hand", "timeout": 30.0}
    with pytest.raises(TimeoutError):
        conn.recv()


# ---- 실행 ----

def test_main_rejects_bad_pulse_config_before_touching_gpio(rh, capsys):
    rc = rh.main(["--dry-run", "--down-us", "3000"])

    assert rc == 2
    assert "허용 범위" in capsys.readouterr().out


def test_main_selftest_dry_run_runs_without_server_or_lgpio(rh, monkeypatch, capsys):
    monkeypatch.setattr(rh.time, "sleep", lambda _s: None)
    monkeypatch.setattr(rh, "install_signal_handlers", lambda: None)

    rc = rh.main(["--dry-run", "--selftest"])

    out = capsys.readouterr().out
    assert rc == 0
    assert "시험 끝: 모두 세움" in out and "모든 핀 놓기" in out


def test_main_stands_pointers_upright_before_connecting(rh, monkeypatch, capsys):
    # Arrange
    lg = FakeLgpio()
    monkeypatch.setitem(sys.modules, "lgpio", lg)
    monkeypatch.setitem(sys.modules, "websocket", types.ModuleType("websocket"))
    monkeypatch.setattr(rh.time, "sleep", lambda _s: None)
    monkeypatch.setattr(rh, "install_signal_handlers", lambda: None)
    moved_before_connect = []

    def fake_run(self):
        moved_before_connect.extend(pulses(lg))
        raise rh.Shutdown(15)

    monkeypatch.setattr(rh.HandClient, "run", fake_run)

    # Act
    rc = rh.main(["--server", "http://192.168.1.4:8000"])

    # Assert: 켜지면 서버에 붙기 전에 셋 다 세운다(대기)
    assert rc == 0
    assert moved_before_connect == [(12, U), (13, U), (5, U)]
    assert "손: 모두 세움 (시작)" in capsys.readouterr().out


def test_script_imports_hand_motion_from_its_own_folder(tmp_path):
    # Arrange · Act: Pi 처럼 스크립트로 실행 (작업 폴더와 상관없이 옆의 hand_motion.py 를 찾는다)
    r = subprocess.run([sys.executable, str(SCRIPT), "--help"], cwd=tmp_path, capture_output=True,
                       encoding="utf-8", timeout=60, env={"PATH": "/usr/bin:/bin", "PYTHONIOENCODING": "utf-8"})

    # Assert
    assert r.returncode == 0, r.stderr
    assert "--selftest" in r.stdout and "뒤로 눕힘" in r.stdout


def test_script_copied_without_hand_motion_exits_with_a_clear_message(tmp_path):
    # Arrange: rps_hand.py 만 복사하고 hand_motion.py 를 빠뜨렸다
    lone = tmp_path / "rps_hand.py"
    shutil.copy(SCRIPT, lone)

    # Act
    r = subprocess.run([sys.executable, str(lone), "--help"], cwd=tmp_path, capture_output=True,
                       encoding="utf-8", timeout=60, env={"PATH": "/usr/bin:/bin", "PYTHONIOENCODING": "utf-8"})

    # Assert
    assert r.returncode != 0
    assert "hand_motion.py" in r.stderr and "함께 복사" in r.stderr


def test_main_runs_hand_client_and_releases_pins_on_shutdown(rh, monkeypatch):
    lg = FakeLgpio()
    monkeypatch.setitem(sys.modules, "lgpio", lg)
    monkeypatch.setitem(sys.modules, "websocket", types.ModuleType("websocket"))
    monkeypatch.setattr(rh.time, "sleep", lambda _s: None)
    monkeypatch.setattr(rh, "install_signal_handlers", lambda: None)
    seen = {}

    def fake_run(self):
        seen["url"] = self.url
        raise rh.Shutdown(15)

    monkeypatch.setattr(rh.HandClient, "run", fake_run)

    rc = rh.main(["--server", "http://192.168.1.4:8000"])

    assert rc == 0
    assert seen["url"] == "ws://192.168.1.4:8000/ws?role=hand"
    assert lg.calls[-1] == ("close", 7) and lg.active == set()


def test_main_reads_server_and_pulses_from_env(rh, monkeypatch):
    monkeypatch.setenv("SERVER_URL", "http://10.0.0.9:8000")
    monkeypatch.setenv("HAND_UP_US", "rock=1700")

    args = rh.parse_args([])

    assert args.server == "http://10.0.0.9:8000"
    assert {s.name: s.up_us for s in rh.build_servos(args.pins, args.down_us, args.up_us)}["rock"] == 1700


def test_signal_handler_raises_shutdown(rh, monkeypatch):
    installed = {}
    monkeypatch.setattr(rh.signal, "signal", lambda sig, fn: installed.update({sig: fn}))

    rh.install_signal_handlers()

    assert set(installed) == {rh.signal.SIGTERM, rh.signal.SIGINT}
    with pytest.raises(rh.Shutdown):
        installed[rh.signal.SIGTERM](15, None)
    with pytest.raises(rh.Shutdown):          # 누가 삼켜도 받은 신호는 남는다
        rh.raise_if_shutdown()


# ---- 남의 코드가 Shutdown 을 삼켜도 끝낸다 (websocket-client close() 의 맨 except) ----

@pytest.fixture
def real_signal_handlers(rh):
    """진짜 SIGTERM·SIGINT 처리기를 깔고, 끝나면 원래 것으로 돌린다."""
    saved = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    rh.install_signal_handlers()
    yield
    for sig, handler in saved.items():
        signal.signal(sig, handler)


class SwallowingCloseConn:
    """조용히 끊긴 연결 + websocket-client close() 흉내: 닫기 답을 기다리는 사이 온 SIGTERM 을 맨 except 가 삼킨다."""

    def recv(self):
        raise ConnectionError("network lost")

    def send(self, text):
        pass

    def close(self):
        try:
            signal.raise_signal(signal.SIGTERM)
        except:  # noqa: E722 — 일부러 websocket-client 와 같은 모양
            pass


def stop_after(client_box, limit, make):
    """connect 흉내: 부른 횟수를 세고 limit 번째에 멈추게 한다 (고치기 전 코드가 끝없이 다시 붙지 않게)."""
    calls = []

    def connect(url, timeout):
        calls.append(url)
        if len(calls) >= limit:
            client_box["client"].stop_requested = True
        return make()

    return connect, calls


def test_sigterm_swallowed_inside_third_party_close_still_stops_client(rh, real_signal_handlers):
    # Arrange
    box = {}
    connect, calls = stop_after(box, 3, SwallowingCloseConn)
    box["client"] = rh.HandClient("ws://h/ws?role=hand", lambda raw: None, connect, FakeSleep())

    # Act / Assert
    with pytest.raises(rh.Shutdown):
        box["client"].run()
    assert calls == ["ws://h/ws?role=hand"]          # 다시 붙지 않았다


def test_client_does_not_connect_after_a_swallowed_signal(rh, monkeypatch):
    # Arrange
    monkeypatch.setattr(rh, "_shutdown_signal", signal.SIGTERM)
    sleep = FakeSleep()
    client, conns = make_client(rh, [["x"]], [], sleep)

    # Act / Assert
    with pytest.raises(rh.Shutdown):
        client.run()
    assert conns == [] and sleep.calls == []


def test_client_does_not_sleep_before_reconnect_after_a_swallowed_signal(rh, monkeypatch):
    # Arrange: 연결을 시도하는 사이 신호가 와서 어딘가에서 삼켜졌다
    sleep = FakeSleep()
    box = {}

    def connect(url, timeout):
        box["client"].stop_requested = True
        monkeypatch.setattr(rh, "_shutdown_signal", signal.SIGTERM)
        raise ConnectionRefusedError("거절")

    box["client"] = rh.HandClient("ws://h/ws?role=hand", lambda raw: None, connect, sleep)

    # Act / Assert
    with pytest.raises(rh.Shutdown):
        box["client"].run()
    assert sleep.calls == []                          # 30초까지 쉬지 않고 바로 끝낸다


def test_ws_connection_close_waits_at_most_one_second_for_close_reply(rh):
    # Arrange
    seen = {}

    class FakeWs:
        def close(self, **kwargs):
            seen.update(kwargs)

    conn = rh.WsConnection(FakeWs(), types.SimpleNamespace(WebSocketTimeoutException=TimeoutError))

    # Act
    conn.close()

    # Assert
    assert seen == {"timeout": rh.CLOSE_TIMEOUT_SEC} and rh.CLOSE_TIMEOUT_SEC <= 1.0


# ---- 보조배터리 깨우기 (SPEC 21.8) ----

class FakeClock:
    """KeepAlive 의 wait 흉내: 기다린 만큼 시계를 돌리고, until 초를 넘기면 멈추라고(True) 답한다."""

    def __init__(self, until):
        self.now = 0.0
        self.until = until
        self.waits = []

    def __call__(self, sec):
        self.waits.append(sec)
        self.now += sec
        return self.now > self.until


class RecordingPin:
    """깨우기 핀 흉내: 쓴 값을 (시각, 값) 으로 남긴다. fail 이면 쓰기마다 오류."""

    def __init__(self, clock=None, fail=False):
        self.clock = clock
        self.fail = fail
        self.writes = []
        self.closed = False

    def write(self, on):
        if self.fail:
            raise RuntimeError("GPIO write failed")
        self.writes.append((self.clock.now if self.clock else None, on))

    def close(self):
        self.closed = True


class CountingEvent(threading.Event):
    """clear() 를 몇 번 불렀는지 센다 — 공개 한 번(눕히기·쉬기·세우기)이 '움직이는 중' 한 덩어리인지 본다."""

    def __init__(self):
        super().__init__()
        self.clears = 0

    def clear(self):
        self.clears += 1
        super().clear()


def wait_until(pred, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.005)
    return False


def keepalive_thread_alive():
    return any(t.name == "hand-keepalive" and t.is_alive() for t in threading.enumerate())


def test_keepalive_is_off_by_default(rh):
    # Arrange
    args = rh.parse_args([])

    # Act
    cfg = rh.build_keepalive(args.keepalive_gpio, args.keepalive_every_sec, args.keepalive_on_sec, rh.build_servos())

    # Assert
    assert cfg is None


def test_keepalive_defaults_are_every_ten_seconds_for_one_second(rh, monkeypatch):
    monkeypatch.setenv("HAND_KEEPALIVE_GPIO", "26")
    args = rh.parse_args([])

    cfg = rh.build_keepalive(args.keepalive_gpio, args.keepalive_every_sec, args.keepalive_on_sec, rh.build_servos())

    assert cfg == rh.KeepAliveConfig(gpio=26, every_sec=10.0, on_sec=1.0)


@pytest.mark.parametrize("gpio,every,on", [
    ("28", "", ""),              # 40핀 헤더 밖
    ("abc", "", ""),
    ("12", "", ""),              # 바위 서보 핀
    ("6", "", ""),               # 예비 서보 핀
    ("26", "", "0.05"),          # 켜는 시간 0.1초 미만
    ("26", "", "3.5"),           # 켜는 시간 3초 넘음
    ("26", "3", "1"),            # 25 % 넘게 켜짐 (간격 < 켜는 시간 × 4)
    ("26", "61", ""),            # 간격 60초 넘음
    ("26", "x", ""),
    ("26", "nan", ""),
    ("26", "10", "inf"),
])
def test_bad_keepalive_config_is_rejected(rh, gpio, every, on):
    with pytest.raises(ValueError):
        rh.build_keepalive(gpio, every, on, rh.build_servos())


def test_keepalive_pin_must_not_be_a_moved_servo_pin(rh):
    servos = rh.build_servos(pins_text="spare=26")

    with pytest.raises(ValueError, match="겹쳐요"):
        rh.build_keepalive("26", "", "", servos)


def test_main_rejects_bad_keepalive_config_with_exit_2(rh, monkeypatch, capsys):
    # Arrange
    monkeypatch.setenv("HAND_KEEPALIVE_GPIO", "26")
    monkeypatch.setenv("HAND_KEEPALIVE_ON_SEC", "5")

    # Act
    rc = rh.main(["--dry-run", "--selftest"])

    # Assert
    out = capsys.readouterr().out
    assert rc == 2
    assert "설정 오류" in out and "보조배터리" in out


def test_main_rejects_keepalive_pin_on_a_servo_pin(rh, capsys):
    rc = rh.main(["--dry-run", "--selftest", "--keepalive-gpio", "13"])

    assert rc == 2
    assert "겹쳐요" in capsys.readouterr().out


@pytest.mark.parametrize("gpio", ["0", "1", "2", "3"])
def test_keepalive_pin_must_not_be_an_id_eeprom_or_ups_i2c_pin(rh, gpio):
    # GPIO0·1 은 HAT ID EEPROM, GPIO2·3 은 UPS(SPEC 22) 가 쓰는 I2C-1 — 출력으로 잡으면 UPS 읽기가 깨진다
    with pytest.raises(ValueError, match="이미 쓰는 핀"):
        rh.build_keepalive(gpio, "", "", rh.build_servos())


def test_main_rejects_keepalive_pin_on_ups_i2c_sda(rh, capsys):
    # Act: 26 을 2 로 잘못 적은 경우
    rc = rh.main(["--dry-run", "--selftest", "--keepalive-gpio", "2"])

    # Assert
    out = capsys.readouterr().out
    assert rc == 2
    assert "설정 오류" in out and "I2C" in out


def test_keepalive_pulses_on_for_on_sec_every_every_sec(rh):
    # Arrange
    clock = FakeClock(until=35)
    pin = RecordingPin(clock)
    ka = rh.KeepAlive(rh.KeepAliveConfig(26, 10.0, 1.0), pin, threading.Event(), wait=clock)

    # Act
    ka.run()

    # Assert: 10초마다(9·19·29초) 1초씩 켰다가 끈다
    assert pin.writes == [(9.0, True), (10.0, False), (19.0, True), (20.0, False), (29.0, True), (30.0, False)]


def test_keepalive_runs_in_a_daemon_thread_with_short_intervals(rh):
    # Arrange: 검사를 거치지 않고 짧은 간격으로 (진짜 스레드·진짜 시계)
    pin = RecordingPin()
    ka = rh.KeepAlive(rh.KeepAliveConfig(26, 0.04, 0.01), pin, threading.Event())

    # Act
    ka.start()
    assert wait_until(lambda: len(pin.writes) >= 4)
    ka.stop()

    # Assert
    values = [on for _, on in pin.writes]
    assert values[:4] == [True, False, True, False]
    assert values[-1] is False
    assert pin.closed
    assert ka.thread.daemon and not ka.thread.is_alive()


def test_keepalive_skips_a_pulse_while_a_servo_moves(rig, rh):
    # Arrange: 서보가 움직이는(펄스 뒤 기다리는) 사이에 깨우기 차례가 온다
    homed(rig)
    pin = RecordingPin()
    ka = rh.KeepAlive(rh.KeepAliveConfig(26, 10.0, 1.0), pin, rig.hand.moving, wait=lambda _sec: False)
    during = []
    rig.hand.sleep = lambda sec: during.append((sec, ka.tick()))

    # Act: 시작(모두 뒤로) → 공개 → 같은 손 다음 판(눕히기·0.3초 쉬기·세우기) → 끝(모두 세움)
    rig.hand.ready()
    rig.hand.reveal("rock")
    rig.hand.reveal("rock")
    rig.hand.idle()

    # Assert
    assert during and all(ok for _, ok in during)     # 건너뛰었을 뿐 깨우기를 멈추지는 않았다
    assert 0.3 in [sec for sec, _ in during]          # 공개 전 쉬는 사이에도 건너뛴다
    assert pin.writes == []
    assert not rig.hand.moving.is_set()
    ka.tick()                                         # 움직임이 끝나면 다시 켠다
    assert [on for _, on in pin.writes] == [True, False]


def test_one_reveal_with_pause_is_one_moving_period(rig, rh):
    # Arrange: 앞 판 손이 서 있어 눕히기·쉬기·세우기를 모두 하는 공개
    moving = CountingEvent()
    seen_moving = []
    hand = rh.Hand(tuple(rig.hand.by_name.values()), rig.driver, lambda _sec: seen_moving.append(moving.is_set()),
                   moving=moving)
    hand.home()
    hand.ready()
    hand.reveal("rock")
    moving.clears = 0
    seen_moving.clear()

    # Act
    hand.reveal("paper")

    # Assert: 서보 사이·쉬는 사이에 깃발이 내려가 깨우기가 끼어들 틈이 없다
    assert seen_moving and all(seen_moving)
    assert moving.clears == 1 and not moving.is_set()


def test_keepalive_stop_mid_pulse_drives_low_and_frees_pin(rh):
    # Arrange: 진짜 스레드, 첫 기다림만 건너뛰어 곧바로 켜게 한다
    lg = FakeLgpio()
    driver = rh.LgpioServos(rh.build_servos(), lg)
    pin = driver.open_keepalive_pin(26)
    holder = {}

    def wait(sec):
        holder.setdefault("n", 0)
        holder["n"] += 1
        return False if holder["n"] == 1 else holder["ka"].stop_event.wait(sec)

    ka = rh.KeepAlive(rh.KeepAliveConfig(26, 12.0, 3.0), pin, threading.Event(), wait=wait)
    holder["ka"] = ka
    ka.start()
    assert wait_until(lambda: ("write", 26, 1) in lg.calls)

    # Act: 3초 켜는 중에 끝낸다
    ka.stop()

    # Assert
    calls = lg.pin_calls(26)
    assert calls[0] == ("claim", 26, 0)
    assert calls[-2:] == [("write", 26, 0), ("free", 26)]
    assert not ka.thread.is_alive()


def test_servo_and_keepalive_lgpio_calls_all_hold_the_one_driver_lock(rh):
    # Arrange: 드라이버를 만든 뒤부터 모든 lgpio 호출이 드라이버 잠금 안에서인지 잰다
    lg = LockCheckingLgpio()
    driver = rh.LgpioServos(rh.build_servos(), lg)
    lg.lock = driver.lock
    pin = driver.open_keepalive_pin(26)
    hand = rh.Hand(driver.servos, driver, FakeSleep())

    # Act: 서보와 깨우기 핀을 번갈아 쓰고 모두 닫는다
    hand.reveal("rock")
    pin.write(True)
    hand.ready()
    pin.write(False)
    hand.idle()
    pin.close()
    driver.close()

    # Assert: 깨우기 스레드와 서보가 같은 칩 핸들을 쓰므로 한 잠금으로 한 줄로 서야 한다 (SPEC 21.8)
    kinds = {c[0] for c in lg.calls}
    assert {"claim", "servo", "write", "free", "close"} <= kinds
    assert lg.checked > 0 and lg.unlocked == []


def test_keepalive_low_write_failure_after_high_retries_low_and_frees_pin_at_once(rh, capsys):
    # Arrange: 켜기(HIGH)는 됐는데 끄기(LOW)만 한 번 실패한다
    lg = FakeLgpio(flaky_low_gpio=26)
    driver = rh.LgpioServos(rh.build_servos(), lg)
    pin = driver.open_keepalive_pin(26)
    clock = FakeClock(until=100)
    ka = rh.KeepAlive(rh.KeepAliveConfig(26, 10.0, 1.0), pin, threading.Event(), wait=clock)

    # Act
    ka.run()

    # Assert: 끝낼 때까지 기다리지 않고 바로 LOW 를 한 번 더 쓰고 놓는다 — 부하가 켜진 채 남지 않게
    assert lg.pin_calls(26) == [("claim", 26, 0), ("write", 26, 1), ("write", 26, 0), ("free", 26)]
    assert not pin.claimed
    assert clock.now < 20
    assert capsys.readouterr().out.count("깨우기를 멈춰요") == 1
    ka.stop()
    assert lg.pin_calls(26)[-1] == ("free", 26) and lg.calls.count(("free", 26)) == 1


def test_keepalive_stop_frees_pin_even_if_thread_is_stuck_mid_pulse(rh):
    # Arrange: 켠 뒤 기다림에서 돌아오지 않는 스레드
    lg = FakeLgpio()
    driver = rh.LgpioServos(rh.build_servos(), lg)
    pin = driver.open_keepalive_pin(26)
    gate = threading.Event()
    n = []

    def wait(_sec):
        n.append(1)
        if len(n) == 1:
            return False
        if len(n) == 2:
            gate.wait(5)
            return False
        return True

    ka = rh.KeepAlive(rh.KeepAliveConfig(26, 12.0, 3.0), pin, threading.Event(), wait=wait)
    ka.start()
    assert wait_until(lambda: ("write", 26, 1) in lg.calls)

    # Act
    ka.stop(join_timeout=0.05)
    freed_at = len(lg.pin_calls(26))
    gate.set()                                        # 늦게 깨어난 스레드가 끄려고(또는 켜려고) 해도
    ka.thread.join(2)

    # Assert
    calls = lg.pin_calls(26)
    assert calls[freed_at - 2:freed_at] == [("write", 26, 0), ("free", 26)]
    assert calls[freed_at:] == []                     # 놓은 핀은 다시 건드리지 않는다
    assert not ka.thread.is_alive()


def test_keepalive_write_failure_logs_once_and_stops_without_crashing(rh, capsys):
    # Arrange
    clock = FakeClock(until=100)
    pin = RecordingPin(clock, fail=True)
    ka = rh.KeepAlive(rh.KeepAliveConfig(26, 10.0, 1.0), pin, threading.Event(), wait=clock)

    # Act
    ka.run()                                          # 예외 없이 돌아온다
    ka.stop()

    # Assert
    out = capsys.readouterr().out
    assert out.count("깨우기를 멈춰요") == 1
    assert clock.now < 20                             # 첫 차례에서 멈췄다
    assert pin.closed


def test_lgpio_keepalive_pin_write_failure_still_tries_low_and_free_on_stop(rh, capsys):
    # Arrange
    lg = FakeLgpio(fail_write_gpio=26)
    driver = rh.LgpioServos(rh.build_servos(), lg)
    clock = FakeClock(until=100)
    ka = rh.KeepAlive(rh.KeepAliveConfig(26, 10.0, 1.0), driver.open_keepalive_pin(26), threading.Event(), wait=clock)

    # Act
    ka.run()
    ka.stop()
    driver.close()

    # Assert
    out = capsys.readouterr().out
    assert out.count("깨우기를 멈춰요") == 1
    assert lg.calls.count(("free", 26)) == 1 and lg.calls[-1] == ("close", 7)


def test_dry_run_keepalive_prints_only_the_first_pulse(rh, capsys):
    # Arrange
    clock = FakeClock(until=35)
    pin = rh.DryRunServos().open_keepalive_pin(26)
    ka = rh.KeepAlive(rh.KeepAliveConfig(26, 10.0, 1.0), pin, threading.Event(), wait=clock)

    # Act
    ka.run()
    ka.stop()

    # Assert
    out = capsys.readouterr().out
    assert "[dry-run] 보조배터리 깨우기 GPIO26 출력 LOW 로 잡기" in out
    assert out.count("HIGH") == 1 and "출력 생략" in out
    assert "GPIO26 LOW·놓기" in out


def run_main_until_shutdown(rh, monkeypatch, argv, lg=None, before_shutdown=None):
    """main 을 서버 모드로 돌리고, HandClient.run 에서 (before_shutdown 뒤) 끝내기 신호를 흉내 낸다."""
    if lg is not None:
        monkeypatch.setitem(sys.modules, "lgpio", lg)
    monkeypatch.setitem(sys.modules, "websocket", types.ModuleType("websocket"))
    monkeypatch.setattr(rh.time, "sleep", lambda _s: None)
    monkeypatch.setattr(rh, "install_signal_handlers", lambda: None)

    def fake_run(self):
        if before_shutdown is not None:
            before_shutdown()
        raise rh.Shutdown(15)

    monkeypatch.setattr(rh.HandClient, "run", fake_run)
    return rh.main(argv)


def test_main_without_keepalive_claims_only_servo_pins(rh, monkeypatch, capsys):
    lg = FakeLgpio()

    rc = run_main_until_shutdown(rh, monkeypatch, ["--server", "http://192.168.1.4:8000"], lg)

    assert rc == 0
    assert {c[1] for c in lg.calls if c[0] == "claim"} == {12, 13, 5, 6}
    assert [c for c in lg.calls if c[0] == "write"] == []
    assert "보조배터리" not in capsys.readouterr().out
    assert not keepalive_thread_alive()


def test_main_with_keepalive_logs_once_and_leaves_pin_low_and_free_on_shutdown(rh, monkeypatch, capsys):
    # Arrange: 짧은 간격(0.4초마다 0.1초)으로 켜질 때까지 기다렸다가 끝낸다
    lg = FakeLgpio()
    monkeypatch.setenv("HAND_KEEPALIVE_GPIO", "26")
    monkeypatch.setenv("HAND_KEEPALIVE_EVERY_SEC", "0.4")
    monkeypatch.setenv("HAND_KEEPALIVE_ON_SEC", "0.1")

    # Act
    rc = run_main_until_shutdown(rh, monkeypatch, ["--server", "http://192.168.1.4:8000"], lg,
                                 before_shutdown=lambda: wait_until(lambda: ("write", 26, 1) in lg.calls))

    # Assert
    out = capsys.readouterr().out
    calls = lg.pin_calls(26)
    assert rc == 0
    assert calls[0] == ("claim", 26, 0) and ("write", 26, 1) in calls
    assert calls[-2:] == [("write", 26, 0), ("free", 26)]
    assert lg.calls.index(("free", 26)) < lg.calls.index(("close", 7))
    assert out.count("보조배터리 깨우기: GPIO26 0.4초마다 0.1초") == 1
    assert not keepalive_thread_alive()


def test_main_gives_keepalive_the_hands_moving_flag(rh, monkeypatch):
    # Arrange: main 이 만든 손과 깨우기를 붙잡아 둔다
    made = {"hands": [], "keepalives": []}

    class SpyHand(rh.Hand):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            made["hands"].append(self)

    class SpyKeepAlive(rh.KeepAlive):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            made["keepalives"].append(self)

    monkeypatch.setattr(rh, "Hand", SpyHand)
    monkeypatch.setattr(rh, "KeepAlive", SpyKeepAlive)
    monkeypatch.setenv("HAND_KEEPALIVE_GPIO", "26")

    # Act
    rc = run_main_until_shutdown(rh, monkeypatch, ["--server", "http://192.168.1.4:8000"], FakeLgpio())

    # Assert: 같은 깃발이어야 서보가 움직이는 동안 깨우기가 그 차례를 건너뛴다
    [hand] = made["hands"]
    [ka] = made["keepalives"]
    assert rc == 0
    assert ka.moving is hand.moving
    assert not keepalive_thread_alive()


def test_main_dry_run_with_keepalive_prints_plan(rh, monkeypatch, capsys):
    monkeypatch.setenv("HAND_KEEPALIVE_GPIO", "26")

    rc = run_main_until_shutdown(rh, monkeypatch, ["--dry-run", "--server", "http://127.0.0.1:8011"])

    out = capsys.readouterr().out
    assert rc == 0
    assert "보조배터리 깨우기: GPIO26 10초마다 1초" in out
    assert "[dry-run] 보조배터리 깨우기 GPIO26 LOW·놓기" in out


def test_selftest_does_not_run_keepalive(rh, monkeypatch, capsys):
    monkeypatch.setenv("HAND_KEEPALIVE_GPIO", "26")
    monkeypatch.setattr(rh.time, "sleep", lambda _s: None)
    monkeypatch.setattr(rh, "install_signal_handlers", lambda: None)

    rc = rh.main(["--dry-run", "--selftest"])

    out = capsys.readouterr().out
    assert rc == 0
    assert "보조배터리 깨우기: GPIO" not in out and "[dry-run] 보조배터리" not in out
    assert not keepalive_thread_alive()


def test_move_does_not_claim_keepalive_pin(rh, monkeypatch, capsys):
    lg = FakeLgpio()
    monkeypatch.setitem(sys.modules, "lgpio", lg)
    monkeypatch.setenv("HAND_KEEPALIVE_GPIO", "26")
    monkeypatch.setattr(rh.time, "sleep", lambda _s: None)
    monkeypatch.setattr(rh, "install_signal_handlers", lambda: None)

    rc = rh.main(["--move", "rock=1500"])

    assert rc == 0
    assert lg.pin_calls(26) == []
    assert "보조배터리 깨우기: GPIO" not in capsys.readouterr().out
    assert not keepalive_thread_alive()


def test_main_keeps_running_the_hand_when_keepalive_pin_is_busy(rh, monkeypatch, capsys):
    # Arrange: 다른 프로그램이 GPIO26 을 잡고 있다
    lg = FakeLgpio(fail_claim_gpio=26)
    monkeypatch.setenv("HAND_KEEPALIVE_GPIO", "26")
    ran = []

    # Act
    rc = run_main_until_shutdown(rh, monkeypatch, ["--server", "http://192.168.1.4:8000"], lg,
                                 before_shutdown=lambda: ran.append(True))

    # Assert
    assert rc == 0 and ran == [True]                  # 손은 서버에 붙으러 갔다
    assert "깨우기 없이 계속해요" in capsys.readouterr().out
    assert lg.calls[-1] == ("close", 7) and not keepalive_thread_alive()
