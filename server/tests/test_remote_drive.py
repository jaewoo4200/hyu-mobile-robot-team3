"""부모 앱 방향 조작 — 누르는 동안만 움직이기 (SPEC 26.1, 팀 확정 전 반영안 · 실기기 미검증). 서버 쪽.

- DriveGate: 번호(seq)·누르기(hold) 판단 — 늦게 온 명령, 멈춤이 이김, 끝난 누르기, 다른 휴대폰, 잠깐 끊김.
- Store: 한 명령마다 기록·전체 방송을 하지 않음(시작·끝만), Temi 화면에만 보냄, 부모 역할·원격 연결·긴급·옛 앱·통화 중 거절,
  goto 와 겹칠 때(나중 것이 이김), 긴급·원격 끄기·Temi 쪽 문제·연결 끊김·명령 끊김으로 끝남, 충격 기준이 움직이는 중으로 봄.
- WebSocket: 조종하던 부모 앱이 끊기면 멈춤, 로봇 화면이 끊기면 robot.bridge 가 비고 거절.
Android 쪽 안전장치(500 ms)는 test_android_drive_hold.py, 화면 쪽은 test_web_drive_call.py.
"""
import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from app import drive, rules
from app.eventlog import EventLog
from app.llm import MockLLM
from app.main import Store, create_app
from tests.conftest import arrive, go


# ---------------------------------------------------------------- 돕는 것
class FakeSocket:
    """Store.clients 에 넣는 가짜 연결 — 보낸 글자만 모은다."""

    def __init__(self, store, role):
        self.q = asyncio.Queue()
        store.clients[self] = {"role": role, "queue": self.q}

    def take(self):
        out = []
        while not self.q.empty():
            out.append(json.loads(self.q.get_nowait()))
        return out

    def drives(self):
        return [m for m in self.take() if m["type"] == "robot" and m["action"] in ("drive", "drive_stop")]


class Phone:
    """부모 앱이 보내는 번호 규칙 그대로."""

    def __init__(self, store, client="phone-a"):
        self.store, self.client, self.hold, self.seq = store, client, 0, 0

    async def send(self, direction, **over):
        self.seq += 1
        p = {"client": self.client, "hold": self.hold, "seq": self.seq, "dir": direction, "at": self.store.drive.mono() * 1000, **over}
        return await self.store.dispatch("parent", "remote_drive", p)

    async def press(self, direction="forward"):
        self.hold += 1
        return await self.send(direction)


BRIDGE = {"version": "temi-quest-shell/0.7 sdk/0.10.80", "drive": True, "call": True}


@pytest.fixture
def now_mono(store):
    t = {"now": 100.0}
    store.drive.mono = lambda: t["now"]
    return t


async def connected(store, bridge=BRIDGE):
    if bridge:
        await go(store, "bridge_info", bridge)
    await go(store, "remote_connect", {"on": True}, role="parent")
    return Phone(store), FakeSocket(store, "temi")


def rb(store):
    return store.state["robot"]


def logs(store, kind="remote"):
    return [x["text"] for x in store.state["log"] if x["kind"] == kind]


# ================================================================ 1) 번호 판단 (순수)
def c(seq, direction="forward", hold=1, client="a", at=None):
    return drive.DriveCmd(client, hold, seq, direction, at)


def test_gate_start_go_stop():
    g = drive.DriveGate()
    assert [g.take(c(1), 0), g.take(c(2, "left"), 0.2), g.take(c(3, "stop"), 0.3)] == ["start", "go", "stop"]
    assert g.active is None


def test_stale_sequence_after_stop_never_restarts():
    g = drive.DriveGate()
    g.take(c(1), 0)
    g.take(c(5, "stop"), 0.1)                       # 멈춤(5)이 먼저 왔다
    assert [g.take(c(n), 0.2) for n in (2, 3, 4, 5)] == ["stale"] * 4
    assert g.active is None
    assert g.take(c(6), 0.2) == "dead"              # 번호가 커도 이미 뗀 누르기는 안 된다
    assert g.take(c(7, hold=2), 0.3) == "start"     # 다시 누르면 된다


def test_stop_before_the_first_command_wins():
    g = drive.DriveGate()
    assert g.take(c(2, "stop"), 0) == "idle"
    assert g.take(c(1), 0.1) == "stale" and g.take(c(3), 0.1) == "dead" and g.active is None


def test_same_number_twice_is_stale():
    g = drive.DriveGate()
    g.take(c(1), 0)
    assert g.take(c(1), 0) == "stale"


def test_ended_hold_needs_a_new_press():
    g = drive.DriveGate()
    g.take(c(1), 0)
    assert g.end() is True and g.end() is False
    assert g.take(c(2), 0) == "dead" and g.take(c(3, hold=2), 0) == "start"


def test_short_gap_expires_but_fresh_command_continues():
    g = drive.DriveGate()
    g.take(c(1), 0)
    assert g.expire(drive.EXPIRE_SEC - 0.01) is False and g.expire(drive.EXPIRE_SEC) is True
    assert g.take(c(2), 1.0) == "start"             # 손을 뗀 것이 아니라 잠깐 끊긴 것
    assert g.take(c(1), 1.0) == "stale"


def test_second_phone_is_busy_until_the_first_lets_go():
    g = drive.DriveGate()
    g.take(c(1), 0)
    assert g.take(c(1, client="b"), 0) == "busy"
    assert g.take(c(2, "stop", client="b"), 0) == "idle" and g.active == ("a", 1)     # 남의 멈춤은 내 것을 끝내지 않는다
    g.take(c(2, "stop"), 0)
    assert g.take(c(3, hold=2, client="b"), 0) == "start"


def test_gate_remembers_only_a_few_phones():
    g = drive.DriveGate()
    for i in range(drive.MAX_CLIENTS + 5):
        g.take(c(1, "stop", client=f"p{i}"), 0)
    assert len(g._seen) == drive.MAX_CLIENTS


@pytest.mark.parametrize("bad", [
    {}, {"client": "", "hold": 1, "seq": 1, "dir": "forward"}, {"client": "x" * 41, "hold": 1, "seq": 1, "dir": "forward"},
    {"client": "a", "hold": 0, "seq": 1, "dir": "forward"}, {"client": "a", "hold": 1, "seq": -1, "dir": "forward"},
    {"client": "a", "hold": 1, "seq": True, "dir": "forward"}, {"client": "a", "hold": 1, "seq": "3", "dir": "forward"},
    {"client": "a", "hold": 1, "seq": float("nan"), "dir": "forward"}, {"client": "a", "hold": 1, "seq": float("inf"), "dir": "forward"},
    {"client": "a", "hold": 1, "seq": 1.5, "dir": "forward"}, {"client": "a", "hold": 1, "seq": 1, "dir": "up"}, {"client": "a", "hold": 1, "seq": 1}, None,
])
def test_bad_payload_is_rejected(bad):
    with pytest.raises(ValueError):
        drive.clean(bad)


# ================================================================ 2) Store: 넘기기와 상태
async def test_hold_relays_to_temi_only_and_changes_state_twice(store, now_mono, tmp_path):
    store.eventlog = EventLog(directory=tmp_path, enabled=True)
    phone, temi = await connected(store)
    parent_ws = FakeSocket(store, "parent")
    temi.take()
    await phone.press("forward")
    for _ in range(20):
        await phone.send("forward")
    await phone.send("stop")
    sent = temi.take()
    robots = [m for m in sent if m["type"] == "robot"]
    assert [m["action"] for m in robots] == ["drive"] * 21 + ["drive_stop"]
    assert [m["seq"] for m in robots] == sorted({m["seq"] for m in robots})              # 늘 커지는 번호
    assert len([m for m in sent if m["type"] == "state"]) == 2                            # 시작·끝만
    seen_by_parent = parent_ws.take()
    assert [m["type"] for m in seen_by_parent] == ["state", "state"]                       # 부모 앱에는 drive 가 가지 않는다
    lines = [json.loads(x) for p in tmp_path.iterdir() for x in p.read_text(encoding="utf-8").splitlines()]
    assert [x["cmd"] for x in lines if "drive" in x["cmd"]] == ["svc_drive", "svc_drive"]
    assert rb(store)["drive"]["on"] is False and rb(store)["drive"]["why"] == "released"
    assert len([t for t in logs(store) if "방향 조작" in t]) == 2


async def test_only_parent_role(store):
    await connected(store)
    for role in ("temi", "sim", "caller"):
        with pytest.raises(ValueError, match="부모 앱"):
            await store.dispatch(role, "remote_drive", {"client": "a", "hold": 1, "seq": 1, "dir": "forward"})


async def test_needs_remote_connection(store):
    await go(store, "bridge_info", BRIDGE)
    temi = FakeSocket(store, "temi")
    with pytest.raises(ValueError, match="원격 연결이 꺼져"):
        await Phone(store).press()
    assert temi.drives() == []


async def test_without_robot_screen_or_with_old_app_says_so(store):
    phone, temi = await connected(store, bridge=None)
    with pytest.raises(ValueError, match="연결돼 있지 않아요"):
        await phone.press()
    await go(store, "bridge_info", {"version": "temi-quest-shell/0.6 sdk/0.10.80", "drive": False, "call": True})
    with pytest.raises(ValueError, match="업데이트해야"):
        await phone.press()
    assert temi.drives() == [] and rb(store)["drive"]["on"] is False


async def test_refused_during_emergency_and_hold_stays_dead(store, now_mono):
    phone, temi = await connected(store)
    await phone.press()
    temi.take()
    await go(store, "child_say", {"text": "살려주세요"})
    await go(store, "child_say", {"text": "살려주세요"})
    sent = [m for m in temi.take() if m["type"] == "robot"]
    # 조종을 먼저 끝낸 뒤 긴급 정지, 그다음 Temi 영상통화 (안전 단어 긴급의 실제 통화, 2026-12-22)
    assert [m["action"] for m in sent] == ["drive_stop", "stop", "call"]
    assert rb(store)["drive"]["on"] is False and rb(store)["remote_connected"] is False
    with pytest.raises(ValueError, match="긴급"):
        await phone.send("forward")
    await go(store, "end_emergency", role="caller")
    await go(store, "remote_connect", {"on": True}, role="parent")
    temi.take()
    await phone.send("forward")                                            # 긴급 전부터 누르고 있던 것 → 다시 눌러야 한다
    assert temi.drives() == []
    await phone.press()
    assert [m["action"] for m in temi.drives()] == ["drive"]


async def test_refused_while_real_call_is_up(store, now_mono):
    phone, temi = await connected(store)
    await phone.press()
    await go(store, "call_native", {"state": "incoming", "session": "s1"})
    assert rb(store)["drive"] == {"on": False, "why": "blocked", "at": rb(store)["drive"]["at"]}
    with pytest.raises(ValueError, match="temi 앱에서 조종"):
        await phone.press()


# ================================================================ 3) goto 와 겹칠 때
async def test_drive_takes_over_a_running_goto(store, now_mono):
    phone, temi = await connected(store)
    await go(store, "remote_goto", {"location": "living"}, role="parent")
    assert rb(store)["moving_to"] == "living"
    temi.take()
    await phone.press("left")
    r = rb(store)
    assert r["moving_to"] is None and r["task"] is None and r["left_spot"] is True and r["drive"]["on"] is True
    assert [m["action"] for m in temi.take() if m["type"] == "robot"] == ["drive"]
    await go(store, "robot_failed", {"location": "living", "reason": "stopped"})           # 앱이 앞 이동을 멈췄다는 소식이 와도
    assert rb(store)["drive"]["on"] is True and rb(store)["moving_to"] is None


async def test_goto_during_drive_wins_and_needs_a_new_press(store, now_mono):
    phone, temi = await connected(store)
    await phone.press()
    temi.take()
    await go(store, "remote_goto", {"location": "entrance"}, role="parent")
    assert [m["action"] for m in temi.take() if m["type"] == "robot"] == ["drive_stop", "goto"]
    await phone.send("forward")                                            # 아직 손을 안 뗀 휴대폰이 보낸 것
    assert temi.drives() == []
    assert rb(store)["moving_to"] == "entrance" and rb(store)["drive"]["why"] == "move"
    await phone.send("stop")
    assert rb(store)["moving_to"] == "entrance"                            # 손을 떼도 goto 는 그대로


async def test_kitchen_danger_takes_over_the_drive(store, now_mono):
    await arrive(store)
    phone, temi = await connected(store)
    await phone.press()
    temi.take()
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    assert [m["action"] for m in temi.take() if m["type"] == "robot"] == ["drive_stop", "goto"]


async def test_child_stop_button_stops_the_drive(store, now_mono):
    phone, temi = await connected(store)
    await phone.press()
    temi.take()
    await go(store, "child_say", {"text": "멈춰", "via": "stop_button"})
    assert [m["action"] for m in temi.take() if m["type"] == "robot"] == ["drive_stop", "stop"]
    assert rb(store)["drive"]["why"] == "move"


# ================================================================ 4) 끝나는 길
async def test_remote_off_stops(store, now_mono):
    phone, temi = await connected(store)
    await phone.press()
    temi.take()
    await go(store, "remote_connect", {"on": False}, role="parent")
    assert [m["action"] for m in temi.drives()] == ["drive_stop"] and rb(store)["drive"]["on"] is False


async def test_temi_side_problem_ends_the_hold(store, now_mono):
    phone, temi = await connected(store)
    await phone.press()
    await go(store, "drive_report", {"on": False, "reason": "background"})
    assert rb(store)["drive"]["why"] == "temi"
    temi.take()
    await phone.send("forward")
    assert temi.drives() == []
    with pytest.raises(ValueError):
        await go(store, "drive_report", {"reason": "error"}, role="parent")


async def test_silence_ends_the_hold_on_the_server_too(store):
    phone, temi = await connected(store)
    await phone.press()                                                    # 실제 시계: EXPIRE_SEC 뒤 _watch_loop 가 끝낸다
    await asyncio.wait_for(store.drive._watch, timeout=5)
    assert rb(store)["drive"]["on"] is False and rb(store)["drive"]["why"] == "timeout"
    assert [m["action"] for m in temi.drives()] == ["drive", "drive_stop"]


async def test_internal_cmds_are_not_external(store):
    with TestClient(create_app(store, with_tick=False)) as client:
        for name in ("svc_drive", "svc_bridge_gone"):
            assert client.post("/api/cmd", json={"role": "parent", "name": name, "payload": {"on": True}}).status_code == 400


# ================================================================ 5) 충격 기준 (SPEC 4.8)
async def test_driving_counts_as_moving_for_impacts(store, clock, now_mono):
    phone, _ = await connected(store)
    await phone.press()
    await go(store, "impact", {"g": 4.2}, role="sim")
    assert store.state["overlay"] is None and any("부모가 조종하는 중" in t for t in logs(store, "impact"))
    clock.advance(seconds=30)
    await phone.send("stop")
    clock.advance(seconds=rules.IMPACT_MOTION_GRACE_SEC - 1)
    await go(store, "impact", {"g": 4.2}, role="sim")                      # 멈춘 직후 여유
    assert store.state["overlay"] is None
    clock.advance(seconds=2)
    await go(store, "impact", {"g": 4.2}, role="sim")
    assert store.state["overlay"] == "safety_hold"


async def test_bridge_info_survives_reset_and_needs_temi_role(store):
    await go(store, "bridge_info", BRIDGE)
    await store.reset("normal")
    assert rb(store)["bridge"] == BRIDGE and rb(store)["drive"]["on"] is False
    with pytest.raises(ValueError):
        await go(store, "bridge_info", BRIDGE, role="parent")


# ================================================================ 6) 실제 WebSocket
def _ws_cmd(ws, name, payload):
    ws.send_text(json.dumps({"type": "cmd", "name": name, "payload": payload}))
    while True:
        m = ws.receive_json()
        if m["type"] == "ack" and m["name"] == name:
            return m


def _until(ws, want):
    while True:
        m = ws.receive_json()
        if want(m):
            return m


def test_parent_socket_closing_while_driving_stops_the_robot(clock):
    store = Store(llm=MockLLM(), clock=clock)
    with TestClient(create_app(store, with_tick=False)) as client, client.websocket_connect("/ws?role=temi") as temi:
        _ws_cmd(temi, "bridge_info", BRIDGE)
        with client.websocket_connect("/ws?role=parent") as parent:
            _ws_cmd(parent, "remote_connect", {"on": True})
            assert _ws_cmd(parent, "remote_drive", {"client": "p", "hold": 1, "seq": 1, "dir": "forward", "at": store.drive.mono() * 1000})["ok"] is True
            assert _until(temi, lambda m: m.get("action") == "drive")["dir"] == "forward"
        _until(temi, lambda m: m.get("action") == "drive_stop")
        last = _until(temi, lambda m: m["type"] == "state" and not m["state"]["robot"]["drive"]["on"])
        assert last["state"]["robot"]["drive"]["why"] in ("lost", "timeout")


def test_robot_screen_closing_clears_bridge_and_drive_is_refused(clock):
    store = Store(llm=MockLLM(), clock=clock)
    with TestClient(create_app(store, with_tick=False)) as client, client.websocket_connect("/ws?role=parent") as parent:
        with client.websocket_connect("/ws?role=temi") as temi:
            _ws_cmd(temi, "bridge_info", BRIDGE)
            _ws_cmd(parent, "remote_connect", {"on": True})
            _ws_cmd(parent, "remote_drive", {"client": "p", "hold": 1, "seq": 1, "dir": "forward", "at": store.drive.mono() * 1000})
        gone = _until(parent, lambda m: m["type"] == "state" and m["state"]["robot"]["bridge"] is None and not m["state"]["robot"]["drive"]["on"])
        assert gone["state"]["robot"]["drive"]["why"] in ("blocked", "timeout")
        ack = _ws_cmd(parent, "remote_drive", {"client": "p", "hold": 2, "seq": 9, "dir": "forward", "at": store.drive.mono() * 1000})
        assert ack["ok"] is False and "연결돼 있지 않아요" in ack["error"]
