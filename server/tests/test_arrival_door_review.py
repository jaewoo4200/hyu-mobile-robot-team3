"""귀가 맞이 = 현관문 — 리뷰 반영 (2026-12-18, 팀 확정 전 반영안).

- Temi 화면이 브리지 person 이벤트로 보내는 child_detected(role temi, 감지기 "on"을 기기가 알린 뒤)는 사람 감지로만 본다.
  시뮬레이터 「child_detected 직접 보내기」는 role sim 으로 보내 손으로 시작하는 귀가 맞이 그대로.
- 서버가 막 켜지면 현관문 상태를 모른다(None). 문 패널의 첫 보고(panel)는 기준으로만 — 열린 채 켜도 귀가 맞이가 저절로 시작되지 않는다.
- 귀가 맞이를 지금 못 하면(안전·원격·다른 화면·Temi 화면이 안 붙음) 미뤄 두었다가 풀리면 tick 이 시작한다(10분 지나면 버림).
- 충전하러 가던 길에 귀가 맞이가 끼면 충전은 미룬 충전(charge_pending)으로 남는다.
- child_in_view: 카메라에 보이면 True, 아니면 None(모름). 카메라 '있음'은 리셋해도 잇는다(사람 인식 판단과 어긋나지 않게).
"""
import asyncio

import pytest
from fastapi.testclient import TestClient

from app import battery
from app import main as main_mod
from app.main import create_app
from app.state import ARRIVAL_PENDING_MAX_SEC, _llm_context
from tests.conftest import go, make_store

DEVICE_HEADERS = {"X-Device-Token": "change-this-token"}


def goes_to(res, location):
    return any(a.get("action") == "goto" and a.get("location") == location for a in res.robot_actions)


def arrival_notes(store):
    return [n for n in store.state["parent"]["notifications"] if n.get("title") == "도착"]


def arrival_logs(store):
    return [l.get("text") or "" for l in store.state["log"] if l.get("kind") == "arrival"]


async def door(store, is_open):
    """시뮬레이터 「현관문 열림」 토글 (사람이 누름)."""
    return await go(store, "door", {"door_id": "entrance", "open": is_open}, role="sim")


async def panel(store, is_open, temi_connected=True):
    """문 패널 보고 — POST /api/device/door 가 panel·temi_connected 를 붙여 보내는 것과 같다."""
    return await store.dispatch("sim", "door", {"door_id": "entrance", "open": is_open, "panel": True,
                                                "temi_connected": temi_connected})


async def tick(store, temi_connected=None):
    return await go(store, "tick", {} if temi_connected is None else {"temi_connected": temi_connected}, role="system")


def pending(store):
    return store.state["safety"].get("arrival_pending_at")


# ================================================================ 1) Temi 사람 감지는 귀가 맞이를 시작하지 않는다
async def test_temi_child_detected_while_temi_sensor_on_only_records_presence(store):
    # Arrange: Temi 화면이 브리지 person 이벤트(detection:true)로 감지기 "on"을 알림
    await go(store, "person_sensor", {"available": True})
    # Act: 같은 이벤트의 present:true → Temi 화면이 child_detected 를 보냄 (web/temi/app.js)
    res = await go(store, "child_detected")
    # Assert: 아이가 앞에 있다는 것만 — 입구로 가지 않고 부모 알림도 없다
    st = store.state
    assert st["phase"] == "idle" and not goes_to(res, "entrance") and arrival_notes(store) == []
    assert st["safety"]["person_present"] is True


async def test_sim_child_detected_button_still_starts_greeting_with_temi_sensor_on(store):
    await go(store, "person_sensor", {"available": True})
    res = await go(store, "child_detected", role="sim")
    assert store.state["phase"] == "greeting" and goes_to(res, "entrance") and len(arrival_notes(store)) == 1


async def test_door_still_greets_with_temi_sensor_on(store):
    await go(store, "person_sensor", {"available": True})
    res = await door(store, True)
    assert store.state["phase"] == "greeting" and goes_to(res, "entrance")


# ================================================================ 2) 서버가 막 켜진 뒤 문 패널 첫 보고 = 기준만
async def test_first_panel_report_after_server_start_is_only_a_baseline(store):
    # Arrange: 서버가 막 켜짐 = 현관문 상태를 모른다
    assert store.state["safety"]["door_entrance_open"] is None
    # Act: 문이 열린 채로(또는 자석이 떨어진 채로) 패널이 보낸 첫 '열림'
    res = await panel(store, True)
    # Assert: 문 상태만 맞추고 귀가 맞이는 없다
    st = store.state
    assert st["phase"] == "idle" and res.robot_actions == [] and arrival_notes(store) == []
    assert st["safety"]["door_entrance_open"] is True and pending(store) is None
    assert any(l.get("kind") == "door" and "처음" in (l.get("text") or "") for l in st["log"])
    # 60초 다시 보내기도 아무 일 없다, 닫았다가 열면 귀가 맞이
    assert (await panel(store, True)).robot_actions == []
    await panel(store, False)
    res = await panel(store, True)
    assert store.state["phase"] == "greeting" and goes_to(res, "entrance")


async def test_first_panel_report_closed_then_open_greets(store):
    await panel(store, False)
    res = await panel(store, True)
    assert store.state["phase"] == "greeting" and goes_to(res, "entrance") and len(arrival_notes(store)) == 1


async def test_sim_toggle_from_unknown_door_state_still_greets(store):
    assert store.state["safety"]["door_entrance_open"] is None
    res = await door(store, True)
    assert store.state["phase"] == "greeting" and goes_to(res, "entrance")


# ================================================================ 3) 못 하면 미뤄 두었다가 풀리면 시작
async def test_panel_open_without_temi_screen_waits_until_temi_connects(store):
    # Arrange
    await panel(store, False)
    # Act: Temi 화면이 아직 안 붙었는데 현관문 열림
    res = await panel(store, True, temi_connected=False)
    # Assert: 입구로 가라는 명령을 보내지 않는다(받을 곳이 없다 → moving_to 만 남는 문제, SPEC 17 11/24)
    st = store.state
    assert st["phase"] == "idle" and not goes_to(res, "entrance") and st["robot"]["moving_to"] is None
    assert pending(store) and any("Temi 화면" in t for t in arrival_logs(store))
    # 아직 안 붙어 있으면 그대로
    await tick(store, temi_connected=False)
    assert store.state["phase"] == "idle" and pending(store)
    # Temi 화면이 붙으면 다음 tick 에 시작
    res = await tick(store, temi_connected=True)
    assert store.state["phase"] == "greeting" and goes_to(res, "entrance") and len(arrival_notes(store)) == 1
    assert pending(store) is None


async def test_arrival_blocked_by_remote_control_starts_when_remote_ends(store):
    # Arrange
    await go(store, "remote_connect", {"on": True}, role="parent")
    # Act
    res = await door(store, True)
    assert store.state["phase"] == "idle" and not goes_to(res, "entrance") and pending(store)
    assert any("원격 조종" in t for t in arrival_logs(store))
    await tick(store)
    assert store.state["phase"] == "idle"                               # 원격 조종 중에는 계속 기다린다
    await go(store, "remote_connect", {"on": False}, role="parent")
    res = await tick(store)
    # Assert
    assert store.state["phase"] == "greeting" and goes_to(res, "entrance") and len(arrival_notes(store)) == 1


async def test_arrival_blocked_by_overlay_starts_after_overlay_closes(store):
    store.state["overlay"] = "call"
    await door(store, True)
    assert store.state["phase"] == "idle" and pending(store)
    store.state["overlay"] = None
    res = await tick(store)
    assert store.state["phase"] == "greeting" and goes_to(res, "entrance")


async def test_pending_arrival_is_dropped_after_ten_minutes(store, clock):
    store.state["overlay"] = "call"
    await door(store, True)
    clock.advance(seconds=ARRIVAL_PENDING_MAX_SEC + 1)
    store.state["overlay"] = None
    res = await tick(store)
    assert store.state["phase"] == "idle" and not goes_to(res, "entrance") and arrival_notes(store) == []
    assert pending(store) is None and any("버림" in t for t in arrival_logs(store))


async def test_manual_arrival_clears_pending_so_it_does_not_greet_twice(store):
    store.state["overlay"] = "call"
    await door(store, True)
    store.state["overlay"] = None
    await go(store, "child_detected", role="sim")
    assert store.state["phase"] == "greeting" and pending(store) is None
    res = await tick(store)
    assert not goes_to(res, "entrance") and len(arrival_notes(store)) == 1


async def test_reset_drops_pending_arrival(store):
    store.state["overlay"] = "call"
    await door(store, True)
    await store.reset("normal")
    assert pending(store) is None
    res = await tick(store)
    assert store.state["phase"] == "idle" and not goes_to(res, "entrance")


# ================================================================ 4) 충전하러 가던 길
async def test_arrival_during_auto_charge_trip_keeps_the_charge_for_later(store, monkeypatch):
    # Arrange: 거실에서 배터리 15% → 스스로 홈베이스로
    monkeypatch.setenv(battery.AUTO_LEVEL_ENV, str(battery.AUTO_LEVEL_DEFAULT))
    await go(store, "robot_arrived", {"location": "living"})
    await go(store, "battery", {"level": 15, "charging": False})
    rb = store.state["robot"]
    assert rb["task"]["charge"] is True and rb["moving_to"] == battery.HOME_BASE
    # Act: 충전하러 가는 길에 현관문 열림
    res = await door(store, True)
    # Assert: 귀가 맞이는 하고, 충전은 미룬 충전으로 남는다
    rb = store.state["robot"]
    assert store.state["phase"] == "greeting" and goes_to(res, "entrance")
    assert rb["task"] is None and rb["charge_pending"]["by"] == "auto"
    # 귀가 맞이가 끝나 화면이 비면 다시 충전하러 간다
    await go(store, "robot_arrived", {"location": "entrance"})
    await go(store, "set_mood", {"mood": "good"})
    if store.state["phase"] == "supplies":
        await go(store, "supplies_choose", {"how": "none"})
    res = await tick(store)
    assert goes_to(res, battery.HOME_BASE) and store.state["robot"]["task"]["charge"] is True


# ================================================================ 5) child_in_view = 보이면 True, 아니면 모름
async def test_child_in_view_is_unknown_not_false_when_camera_does_not_see(store):
    assert _llm_context(store.state)["child_in_view"] is None          # 카메라가 꺼졌거나 앞에 안 보임 — '없음'으로 단정하지 않는다
    await store.dispatch("system", "svc_camera_person", {"present": True, "faces": 1})
    assert _llm_context(store.state)["child_in_view"] is True
    await store.dispatch("system", "svc_camera_person", {"present": False})
    assert _llm_context(store.state)["child_in_view"] is None


@pytest.mark.parametrize("rest_reset", [False, True])
async def test_reset_keeps_camera_presence(store, rest_reset):
    # Arrange: 웹캠 앞에 아이가 있다 (사람 인식 판단도 '있음' — 계속 보이는 동안 다시 알리지 않는다)
    await store.dispatch("system", "svc_camera_person", {"present": True, "faces": 1, "bodies": 1})
    # Act
    if rest_reset:
        await store.reset("normal")
    else:
        await go(store, "reset", {"scenario": "normal"}, role="sim")
    # Assert
    cp = store.state["camera_person"]
    assert cp["present"] is True and cp["since"] and cp["faces"] == 1 and cp["bodies"] == 1
    assert _llm_context(store.state)["child_in_view"] is True


# ================================================================ 6) 서버 연결부 (main.py)
def test_device_door_route_marks_panel_and_temi_connection(clock):
    store = make_store(clock)
    with TestClient(create_app(store=store, with_tick=False)) as client:
        def send(is_open):
            r = client.post("/api/device/door", json={"door_id": "entrance", "open": is_open}, headers=DEVICE_HEADERS)
            assert r.status_code == 200
            return r.json()

        assert send(True)["phase"] == "idle"                       # 서버가 막 켜진 뒤 첫 보고 = 기준만
        send(False)
        assert send(True)["phase"] == "idle"                       # Temi 화면이 안 붙어 있다 → 미룸
        assert store.state["safety"]["arrival_pending_at"]
        send(False)
        with client.websocket_connect("/ws?role=temi") as ws:
            ws.receive_text()                                       # 스냅샷
            assert send(True)["phase"] == "greeting"               # 붙어 있으면 바로


async def test_tick_loop_tells_whether_temi_screen_is_connected(clock, monkeypatch):
    store = make_store(clock)
    store.clients[object()] = {"role": "temi", "queue": None}
    seen = []

    async def no_sleep(_sec):
        return None

    async def spy(role, name, payload=None, **_kw):
        seen.append((role, name, payload))
        raise asyncio.CancelledError

    monkeypatch.setattr(main_mod.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(store, "dispatch", spy)
    with pytest.raises(asyncio.CancelledError):
        await store.tick_loop()
    assert seen == [("system", "tick", {"temi_connected": True})]
