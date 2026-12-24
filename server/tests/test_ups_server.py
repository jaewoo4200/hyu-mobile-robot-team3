"""SPEC 22 라즈베리파이 UPS 배터리 표시 (서버): POST /api/device/ups → ups_reading, 값 확인(400), pi_power 계산(대략 퍼센트·
배터리로 동작), 배터리 낮음 부모 알림(다시 충전되거나 넉넉해질 때까지 한 번), 10분 넘게 값 없음(stale), 리셋해도 이어 감."""
import math

import pytest
from fastapi.testclient import TestClient

from app import pi_power
from app.llm import MockLLM
from app.main import Store, create_app
from app.seed import build_state
from tests.conftest import go

TOKEN = {"X-Device-Token": "change-this-token"}
MAINS = {"battery_mv": 8100, "input_mv": 5100, "current_ma": 350, "charging": True, "low": False, "fail": False}


def reading(**kw):
    return {**MAINS, **kw}


def battery_notes(store):
    return [n for n in store.state["parent"]["notifications"] if n["title"] == pi_power.NOTE_TITLE]


async def ups(store, **kw):
    return await go(store, "ups_reading", reading(**kw), role="sim")


def make_client(clock):
    store = Store(llm=MockLLM(), clock=clock, scenario="normal")
    return TestClient(create_app(store=store, with_tick=False)), store


# ================================================================ 1) 처음 값·계산
def test_seed_has_no_ups_info():
    pp = build_state("normal")["pi_power"]
    assert pp["status"] == "off" and pp["low_notified"] is False
    assert all(pp[k] is None for k in ("battery_mv", "input_mv", "current_ma", "percent", "on_battery", "updated_at"))


@pytest.mark.parametrize("mv, pct", [(7400, 0), (7900, 50), (8400, 100), (7000, 0), (9000, 100), (7520, 12), (0, 0)])
def test_percent_is_linear_and_clamped(mv, pct):
    assert pi_power.percent(mv) == pct


def test_updated_does_not_change_old_state():
    old = pi_power.initial()
    new = pi_power.updated(old, pi_power.clean_reading(reading()), "2026-11-02T16:00:00+09:00")
    assert old == pi_power.initial() and new["status"] == "ok" and new["percent"] == 70


# ================================================================ 2) 장치 입력 → 상태
def test_device_ups_updates_pi_power(clock):
    # Arrange
    client, store = make_client(clock)
    with client:
        # Act
        r = client.post("/api/device/ups", json={**reading(battery_mv=7900, input_mv=0, current_ma=-420, charging=False),
                                                 "device_id": "pi"}, headers=TOKEN)
        # Assert
        assert r.status_code == 200
        pp = client.get("/api/state").json()["pi_power"]
        assert pp["status"] == "ok" and pp["percent"] == 50 and pp["on_battery"] is True
        assert pp["battery_mv"] == 7900 and pp["input_mv"] == 0 and pp["current_ma"] == -420
        assert pp["charging"] is False and pp["low"] is False and pp["fail"] is False
        assert pp["updated_at"] == "2026-11-02T16:00:00+09:00" and "device_id" not in pp


def test_device_ups_needs_token(clock):
    client, _ = make_client(clock)
    with client:
        assert client.post("/api/device/ups", json=reading()).status_code == 401


async def test_input_voltage_decides_on_battery(store):
    await ups(store, input_mv=4499)
    assert store.state["pi_power"]["on_battery"] is True
    await ups(store, input_mv=4500)
    assert store.state["pi_power"]["on_battery"] is False


async def test_missing_flags_default_to_false_and_current_optional(store):
    await go(store, "ups_reading", {"battery_mv": 8000, "input_mv": 5000}, role="sim")
    pp = store.state["pi_power"]
    assert pp["charging"] is False and pp["low"] is False and pp["fail"] is False and pp["current_ma"] is None


BAD = [
    {},                                                    # 전압 없음
    {"input_mv": 5000},
    {"battery_mv": 8000},
    reading(battery_mv="8000"),                            # 숫자 아님
    reading(battery_mv=True),                              # 참/거짓은 숫자가 아니다
    reading(battery_mv=20001),                             # 범위 밖
    reading(input_mv=-1),
    reading(current_ma=20001),
    reading(current_ma="x"),
    reading(charging="yes"),                               # 참/거짓 아님
    reading(low=1),
    reading(fail="false"),
]


@pytest.mark.parametrize("body", BAD)
def test_device_ups_rejects_bad_values(clock, body):
    client, store = make_client(clock)
    with client:
        r = client.post("/api/device/ups", json=body, headers=TOKEN)
        assert r.status_code == 400
        assert store.state["pi_power"]["status"] == "off"


@pytest.mark.parametrize("key, value", [("battery_mv", 10 ** 400), ("input_mv", 10 ** 400), ("current_ma", -(10 ** 400))])
def test_device_ups_rejects_huge_integer_with_400(clock, key, value):
    # Arrange
    client, store = make_client(clock)
    with client:
        # Act: 아주 큰 정수도 OverflowError(500) 없이 범위 확인에서 400
        r = client.post("/api/device/ups", json=reading(**{key: value}), headers=TOKEN)
    # Assert
    assert r.status_code == 400 and "사이여야" in r.json()["detail"]
    assert store.state["pi_power"]["status"] == "off"


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_clean_reading_rejects_non_finite(value):
    with pytest.raises(ValueError):
        pi_power.clean_reading(reading(battery_mv=value))


def test_clean_reading_rejects_non_object():
    with pytest.raises(ValueError):
        pi_power.clean_reading([8000, 5000])


async def test_ups_reading_is_sim_role_only(store):
    for role in ("temi", "parent", "caller"):
        with pytest.raises(ValueError):
            await go(store, "ups_reading", reading(), role=role)
    assert store.state["pi_power"]["status"] == "off"


def test_rest_cmd_accepts_sim_ups_reading(clock):
    client, store = make_client(clock)
    with client:
        r = client.post("/api/cmd", json={"role": "sim", "name": "ups_reading", "payload": reading(battery_mv=8400)})
        assert r.status_code == 200 and store.state["pi_power"]["percent"] == 100
        r = client.post("/api/cmd", json={"role": "temi", "name": "ups_reading", "payload": reading()})
        assert r.status_code == 400


# ================================================================ 3) 배터리 낮음 부모 알림 (한 번)
async def test_low_battery_notifies_parent_once(store):
    # Arrange: 배터리로 동작하며 12 %
    low = {"battery_mv": 7520, "input_mv": 0, "charging": False}
    # Act
    res = await ups(store, **low)
    again = await ups(store, **low)
    # Assert
    notes = battery_notes(store)
    assert len(notes) == 1 and notes[0]["level"] == "warning"
    assert notes[0]["body"] == "Temi 위 라즈베리파이 배터리가 얼마 안 남았어요(약 12%). 충전기를 꽂아 주세요."
    assert any(e.get("kind") == "notify" for e in res.events)
    assert not any(e.get("kind") == "notify" for e in again.events)
    assert store.state["pi_power"]["low_notified"] is True


async def test_low_flag_from_ups_notifies_even_if_percent_high(store):
    await ups(store, battery_mv=8000, input_mv=0, charging=False, low=True)
    await ups(store, battery_mv=8000, input_mv=0, charging=False, low=True)      # low 표시가 있는 동안 다시 알리지 않는다
    assert len(battery_notes(store)) == 1


async def test_charging_rearms_low_battery_notice(store):
    await ups(store, battery_mv=7500, input_mv=0, charging=False)
    await ups(store, battery_mv=7500, input_mv=5100, charging=True)               # 충전기를 꽂았다
    assert store.state["pi_power"]["low_notified"] is False and len(battery_notes(store)) == 1
    await ups(store, battery_mv=7500, input_mv=0, charging=False)                 # 다시 뽑혔고 아직 낮다
    assert len(battery_notes(store)) == 2


async def test_percent_above_25_rearms_without_charging(store):
    await ups(store, battery_mv=7550, input_mv=0, charging=False)                 # 15 %
    await ups(store, battery_mv=7600, input_mv=0, charging=False)                 # 20 % — 아직 다시 알릴 때가 아니다
    assert store.state["pi_power"]["low_notified"] is True
    await ups(store, battery_mv=7700, input_mv=0, charging=False)                 # 30 % → 다시 알릴 수 있음
    assert store.state["pi_power"]["low_notified"] is False
    await ups(store, battery_mv=7540, input_mv=0, charging=False)
    assert len(battery_notes(store)) == 2


async def test_low_while_charging_does_not_notify(store):
    await ups(store, battery_mv=7450, input_mv=5100, charging=True)
    assert battery_notes(store) == [] and store.state["pi_power"]["low_notified"] is False


async def test_battery_at_16_percent_is_not_low(store):
    await ups(store, battery_mv=7560, input_mv=0, charging=False)
    assert store.state["pi_power"]["percent"] == 16 and battery_notes(store) == []


# ================================================================ 4) 10분 넘게 값 없음·리셋
async def test_stale_after_ten_minutes_keeps_values(store, clock):
    await ups(store, battery_mv=7900)
    clock.advance(seconds=pi_power.STALE_SEC)
    await go(store, "tick", {}, role="system")
    assert store.state["pi_power"]["status"] == "ok"
    clock.advance(seconds=1)
    await go(store, "tick", {}, role="system")
    pp = store.state["pi_power"]
    assert pp["status"] == "stale" and pp["percent"] == 50 and pp["battery_mv"] == 7900
    await ups(store, battery_mv=8000)
    assert store.state["pi_power"]["status"] == "ok"


async def test_no_reading_stays_off_on_tick(store, clock):
    clock.advance(seconds=pi_power.STALE_SEC * 2)
    await go(store, "tick", {}, role="system")
    assert store.state["pi_power"]["status"] == "off"


async def test_reset_keeps_pi_power(store):
    await ups(store, battery_mv=7520, input_mv=0, charging=False)
    before = dict(store.state["pi_power"])
    await go(store, "reset", {"scenario": "occlusion"}, role="sim")
    assert store.state["pi_power"] == before
    await store.reset("normal")
    assert store.state["pi_power"] == before and store.state["pi_power"]["low_notified"] is True
