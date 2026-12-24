"""방향 조작 리뷰 반영 (SPEC 26.5, 팀 확정 전 반영안 · 실기기 미검증). 서버 쪽.

- 묵은 명령: 휴대폰이 보낸 시각(at, 서버 시계로 맞춘 ms)이 0.5초 넘게 지났으면 움직이지 않는다 — 막혔다 한꺼번에 온 명령이 다시 출발시키지 않게.
- 시계 맞추기 drive_sync: 물어본 역할의 화면에만 답하고 상태·기록은 그대로.
- 안전 화면·안전 모드 중에는 조종하지 않고, 조종 중에 시작되면 "다른 이동"이 아니라 blocked 로 끝낸다.
- 다른 휴대폰이 조종하는 동안 누른 것은 끝난 누르기다 — 앞사람이 손을 떼도 저절로 움직이지 않는다.
"""
import json

import pytest

from app import drive
from app.eventlog import EventLog
from tests.conftest import arrive, close_kitchen, go
from tests.test_remote_drive import FakeSocket, Phone, c, connected, logs, now_mono, rb  # noqa: F401  (now_mono: fixture)


def actions(sock):
    return [m["action"] for m in sock.take() if m["type"] == "robot"]


# ================================================================ 묵은 명령 (보낸 시각)
def test_gate_drops_old_and_impossible_times():
    g = drive.DriveGate()
    assert g.take(c(1, at=10_000), 10.0) == "start"
    assert g.take(c(2, at=10_000), 10.4) == "go"                     # 0.4초 — 아직 새것
    assert g.take(c(3, at=10_000), 10.6) == "late"
    assert g.take(c(4, at=12_000), 10.7) == "late"                   # 앞날의 시각 = 시계가 안 맞음
    assert g.take(c(4, at=10_700), 10.7) == "stale"                  # 버린 번호도 이미 본 번호다
    assert g.take(c(5, "stop"), 99.0) == "stop"                      # 멈춤은 시각을 보지 않는다


def test_late_commands_do_not_keep_the_hold_alive():
    g = drive.DriveGate()
    g.take(c(1, at=0), 0.0)
    assert g.take(c(2, at=0), 0.55) == "late"
    assert g.expire(drive.EXPIRE_SEC) is True


async def test_burst_after_a_phone_stall_never_restarts_the_robot(store, now_mono):
    """휴대폰 Wi-Fi 가 8초 막혔다 풀려 밀린 명령 40개가 멈춤보다 먼저 온다."""
    phone, temi = await connected(store)
    await phone.press()
    pressed_at = now_mono["now"] * 1000
    now_mono["now"] += 8
    await store.drive._watch                                          # 서버는 0.6초 뒤 스스로 끝냈다
    assert [m["action"] for m in temi.drives()] == ["drive", "drive_stop"] and rb(store)["drive"]["why"] == "timeout"
    for i in range(1, 37):
        await phone.send("forward", at=pressed_at + i * 200)            # 0.2초마다 보낸 것 — 가장 새것도 0.8초 묵었다
    await phone.send("stop")
    assert temi.drives() == [] and store.drive.gate.active is None and rb(store)["drive"]["on"] is False


async def test_old_commands_only_show_a_slow_link_once_and_are_not_motion(store, now_mono):
    phone, temi = await connected(store)
    before = rb(store).get("motion_changed_at")
    temi.take()
    phone.hold += 1
    for _ in range(5):
        await phone.send("forward", at=now_mono["now"] * 1000 - 3000)     # 늘 3초 느린 연결
    sent = temi.take()
    assert [m for m in sent if m["type"] == "robot"] == [] and len([m for m in sent if m["type"] == "state"]) == 1
    assert rb(store)["drive"]["on"] is False and rb(store)["drive"]["why"] == "timeout"
    assert rb(store).get("motion_changed_at") == before                 # 움직이지 않았다 — 충격 기준을 느슨하게 하지 않는다
    await phone.send("forward")                                         # 연결이 풀리면 같은 누르기로 움직인다
    assert [m["action"] for m in temi.drives()] == ["drive"]


async def test_direction_without_a_time_is_refused_but_stop_is_not(store, now_mono):
    phone, temi = await connected(store)
    await phone.press()
    temi.take()
    with pytest.raises(ValueError, match="새로 고쳐"):
        await phone.send("forward", at=None)
    await phone.send("stop", at=None)
    assert [m["action"] for m in temi.drives()] == ["drive_stop"]


@pytest.mark.parametrize("bad", ["1", True, float("nan"), float("inf")])
def test_bad_time_is_rejected(bad):
    with pytest.raises(ValueError):
        drive.clean({"client": "a", "hold": 1, "seq": 1, "dir": "forward", "at": bad})


async def test_every_relayed_drive_carries_the_server_time(store, now_mono):
    phone, temi = await connected(store)
    await phone.press()
    now_mono["now"] += 0.2
    await phone.send("forward")
    assert [m["at"] for m in temi.drives()] == [100_000, 100_200]


async def test_sync_answers_only_the_asking_role_without_state_or_log(store, now_mono, tmp_path):
    store.eventlog = EventLog(directory=tmp_path, enabled=True)
    parent, temi = FakeSocket(store, "parent"), FakeSocket(store, "temi")
    await store.dispatch("parent", "drive_sync", {"id": "p1", "t": 123.0})
    assert parent.take() == [{"type": "robot", "action": "drive_sync", "id": "p1", "t": 123.0, "at": 100_000}] and temi.take() == []
    await store.dispatch("temi", "drive_sync", {"id": "t1", "t": 5})
    assert [m["id"] for m in temi.take()] == ["t1"] and parent.take() == []
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("role, payload", [("sim", {"id": "a", "t": 1}), ("parent", {"id": "", "t": 1}), ("parent", {"id": "a"}),
                                           ("temi", {"id": "a", "t": "x"}), ("temi", None)])
async def test_bad_sync_is_rejected(store, role, payload):
    with pytest.raises(ValueError):
        await store.dispatch(role, "drive_sync", payload)


# ================================================================ 안전 화면·안전 모드
async def test_impact_stops_the_drive_as_blocked_and_refuses_the_next_press(store, now_mono):
    await arrive(store)
    phone, temi = await connected(store)
    await phone.press()
    temi.take()
    await go(store, "impact", {"g": 30.0}, role="sim")
    assert store.state["safety"]["safety_mode"] is True
    assert actions(temi)[0] == "drive_stop" and rb(store)["drive"]["why"] == "blocked"
    with pytest.raises(ValueError, match="안전"):
        await phone.press()
    assert actions(temi) == []


async def test_kitchen_danger_trip_survives_a_tap_on_the_pad(store, clock, now_mono):
    await arrive(store)
    phone, temi = await connected(store)
    await phone.press()
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    assert rb(store)["drive"]["why"] == "blocked"
    with pytest.raises(ValueError, match="안전"):
        await phone.press()
    assert rb(store)["moving_to"] == "kitchen_watch"
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    await close_kitchen(store)
    temi.take()
    await phone.press()                                                 # 안전 안내가 끝나면 다시 조종할 수 있다
    assert "drive" in actions(temi)


# ================================================================ 다른 휴대폰
async def test_refused_second_phone_does_not_take_over_when_the_first_lets_go(store, now_mono):
    a, temi = await connected(store)
    b = Phone(store, "phone-b")
    await a.press()
    assert rb(store)["drive"]["client"] == "phone-a"                    # 다른 휴대폰 화면이 "조종 중"을 보일 수 있게
    with pytest.raises(ValueError, match="다른 휴대폰"):
        await b.press("left")
    await a.send("stop")
    assert "client" not in rb(store)["drive"]
    temi.take()
    await b.send("left")                                                # 아직 누르고 있는 B
    assert temi.drives() == [] and rb(store)["drive"]["on"] is False
    await b.press("left")
    assert [m["action"] for m in temi.drives()] == ["drive"]
