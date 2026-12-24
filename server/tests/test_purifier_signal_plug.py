"""SPEC 20.13 신호 플러그 모드 — 공기청정기(삼성 무풍큐브)는 전원이 돌아와도 저절로 켜지지 않아서, Tapo 플러그 둘을 쓴다.

- 1번(PLUG_PURIFIER_IP): 공기청정기를 꽂은 플러그. 늘 켜 두고 소비 전력만 읽는다 — 서버는 끄지 않는다(꺼져 있으면 켠다).
- 2번(PLUG_SIGNAL_IP): 아무것도 꽂지 않은 플러그. 스마트싱스 루틴이 "2번 켜짐 → 공기청정기 켜기 / 꺼짐 → 끄기"를 한다.
- PLUG_SIGNAL_IP 가 비면 지금(20.6)과 똑같다.

다루는 것: 모드 꺼짐 = 예전 그대로 · 켜고 끄기(자동·부모·시뮬레이터·아이 말)는 2번만 · 1번은 끄지 않고, 꺼져 있으면 다시 켬 ·
확인(ok / no_power / still_on / error, PURIFIER_CONFIRM_SEC 기다림) · 같은 알림 되풀이 없음 · 계정 오류 막힘은 두 플러그 같이 ·
60초 폴링의 전력·running · mock 루틴 고장 · 부모 앱·시뮬레이터 글자. 플러그는 mock 또는 가짜 tapo 클라이언트만 — 실제 장치에 보내지 않는다.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main as main_mod
from app import plug as plug_mod
from app import room_air as air
from app.main import create_app
from app.plug import METER, SIGNAL, PlugService
from tests.conftest import go
from tests.test_plug import PASSWORD, REAL_HASH_MISMATCH, USER, FakeInfo, FakePower
from tests.test_room_air import GOOD, bad_twice, drain, env, make, notes, pur, say

METER_IP = "10.255.255.11"       # 가짜 값 — 가짜 클라이언트만 받는다
SIGNAL_IP = "10.255.255.16"
POC = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")


def signal_plug(**kw) -> PlugService:
    return PlugService(provider="mock", signal_ip=SIGNAL_IP, **kw)


def signal_store(clock, plug=None, meter_on=True):
    """신호 모드 mock store. meter_on: 1번(공기청정기 전원)이 켜져 있다 — 평소 모습. 확인·부팅은 기다리지 않는다
    (confirm_delay·boot_delay 0 — 기다리는 시험은 따로 값을 넣는다)."""
    service = plug or signal_plug()
    if service.provider == "mock":
        service.mock_on = meter_on
    store = make(clock, plug=service)
    store.confirm_delay = 0
    store.boot_delay = 0
    return store


def switches(store):
    return list(store.plug.mock_switches)


def plug_notes(store):
    return [n["body"] for n in notes(store, air.PLUG_TITLE)]


def logs(store, word):
    return [x["text"] for x in store.state["log"] if word in x["text"]]


async def parent_set(store, on):
    res = await go(store, "purifier_set", {"on": on}, role="parent")
    await drain(store)
    return res


# ---------------------------------------------------------------- 가짜 tapo: 플러그 둘(주소마다 따로), 루틴이 2번을 따라간다
class TwoPlugDevice:
    def __init__(self, owner, ip):
        self.owner, self.ip = owner, ip

    async def _op(self, op):
        self.owner.ops.append((self.ip, op))
        if self.owner.op_errors:
            raise Exception(self.owner.op_errors.pop(0))

    async def get_device_info(self):
        await self._op("info")
        return FakeInfo(self.owner.relay[self.ip])

    async def on(self):
        await self._op("on")
        self.owner.flip(self.ip, True)

    async def off(self):
        await self._op("off")
        self.owner.flip(self.ip, False)

    async def get_current_power(self):
        await self._op("power")
        running = self.ip == METER_IP and self.owner.relay[METER_IP] and self.owner.purifier_on
        return FakePower(self.owner.purifier_w if running else 0.4)   # 대기 전력 0.4 W (PURIFIER_MIN_W=3 보다 작다)


class TwoPlugTapo:
    def __init__(self):
        self.relay = {METER_IP: True, SIGNAL_IP: False}
        self.purifier_on = False
        self.purifier_w = 23.0
        self.routine_ok = True
        self.logins = 0
        self.login_errors: list[str] = []
        self.op_errors: list[str] = []
        self.ops: list[tuple[str, str]] = []

    def factory(self, username, password, timeout):
        return self

    async def p110(self, ip):
        self.logins += 1
        if self.login_errors:
            raise Exception(self.login_errors.pop(0))
        return TwoPlugDevice(self, ip)

    def flip(self, ip, on):
        self.relay = {**self.relay, ip: on}
        if ip == SIGNAL_IP and self.routine_ok and self.relay[METER_IP]:
            self.purifier_on = on
        if ip == METER_IP and not on:
            self.purifier_on = False


def tapo_signal_store(clock, fake):
    service = PlugService(provider="tapo", ip=METER_IP, signal_ip=SIGNAL_IP, username=USER, password=PASSWORD,
                          client_factory=fake.factory, confirm_sec=0)
    return signal_store(clock, plug=service)


# ================================================================ 1) 모드 꺼짐 = 예전 그대로
def test_signal_mode_needs_signal_ip_and_a_real_provider():
    assert PlugService(provider="mock").signal_mode is False
    assert PlugService(provider="off", signal_ip=SIGNAL_IP).signal_mode is False
    assert signal_plug().signal_mode is True and signal_plug().switch_target == SIGNAL
    assert PlugService(provider="mock").switch_target == METER


def test_mode_off_state_and_health_keep_old_shape(clock):
    # Arrange
    store = make(clock)
    # Act
    with TestClient(create_app(store=store, with_tick=False)) as client:
        health = client.get("/api/health").json()
    # Assert
    p = pur(store)
    assert not {"mode", "running", "confirm", "meter_error", "meter_off_fixed_at"} & set(p)
    assert health["plug"] == {"provider": "mock", "configured": True, "auth_blocked": False}


async def test_mode_off_switches_the_one_plug_and_checks_power_as_before(clock):
    store = make(clock)
    await bad_twice(store)
    await parent_set(store, False)
    assert switches(store) == [(METER, True), (METER, False)]
    assert pur(store)["state"] == "off" and "confirm" not in pur(store) and "running" not in pur(store)


def test_env_settings(monkeypatch):
    monkeypatch.setenv("PLUG_SIGNAL_IP", SIGNAL_IP)
    monkeypatch.setenv("PURIFIER_CONFIRM_SEC", "35")
    service = PlugService(provider="mock")
    assert service.signal_mode is True and service.confirm_sec == 35.0
    for bad in ("abc", "-1", "301", "nan"):
        monkeypatch.setenv("PURIFIER_CONFIRM_SEC", bad)
        assert PlugService(provider="mock").confirm_sec == plug_mod.CONFIRM_SEC == 20.0
    monkeypatch.setenv("PLUG_SIGNAL_IP", "")
    assert PlugService(provider="mock").signal_mode is False


def test_signal_mode_state_and_health_have_no_addresses(clock):
    store = signal_store(clock)
    with TestClient(create_app(store=store, with_tick=False)) as client:
        health = client.get("/api/health")
        state = client.get("/api/state")
    p = pur(store)
    assert p["mode"] == "signal" and p["running"] is None and p["confirm"] is None and p["meter_off_fixed_at"] is None
    assert health.json()["plug"] == {"provider": "mock", "configured": True, "auth_blocked": False, "mode": "signal"}
    assert SIGNAL_IP not in health.text + state.text


# ================================================================ 2) 켜고 끄기는 2번만
async def test_auto_decision_switches_signal_plug_and_confirms_running(clock):
    # Arrange
    store = signal_store(clock)
    # Act
    await bad_twice(store)
    # Assert
    p = pur(store)
    assert switches(store) == [(SIGNAL, True)]
    assert p["state"] == "on" and p["by"] == "auto" and p["confirm"] == "ok" and p["running"] is True
    assert p["power_w"] == plug_mod.MOCK_POWER_W and p["warning"] is None
    assert plug_notes(store) == [] and logs(store, "공기청정기 켜짐 확인")


async def test_auto_off_after_good_air_switches_signal_plug_only(clock):
    store = signal_store(clock)
    await bad_twice(store)
    await env(store, GOOD)
    store.clock.advance(seconds=air.AUTO_OFF_GOOD_SEC + 1)
    await env(store, GOOD)
    await drain(store)
    p = pur(store)
    assert switches(store) == [(SIGNAL, True), (SIGNAL, False)]
    assert p["state"] == "off" and p["confirm"] == "ok" and p["running"] is False and p["power_w"] == 0


@pytest.mark.parametrize("role", ["parent", "sim"])
async def test_parent_and_sim_buttons_switch_signal_plug_only(clock, role):
    store = signal_store(clock)
    await go(store, "purifier_set", {"on": True}, role=role)
    await drain(store)
    await go(store, "purifier_set", {"on": False}, role=role)
    await drain(store)
    assert switches(store) == [(SIGNAL, True), (SIGNAL, False)]
    assert store.plug.mock_on is True                                   # 1번(공기청정기 전원)은 그대로 켜져 있다
    assert pur(store)["by"] == role and pur(store)["confirm"] == "ok"


async def test_child_voice_switches_signal_plug(clock):
    store = signal_store(clock)
    await say(store, "공기청정기 켜 줘")
    await drain(store)
    await say(store, "공기청정기 꺼 줘")
    await drain(store)
    assert switches(store) == [(SIGNAL, True), (SIGNAL, False)] and pur(store)["by"] == "child"


async def test_turning_on_powers_meter_plug_first_when_it_was_off(clock):
    # Arrange: 누가 1번을 꺼 두었다 — 공기청정기에 전원이 없으면 루틴이 돌아도 켜지지 않는다
    store = signal_store(clock, meter_on=False)
    # Act
    await parent_set(store, True)
    # Assert
    p = pur(store)
    assert switches(store) == [(METER, True), (SIGNAL, True)]
    assert p["meter_off_fixed_at"] == store.state["now_iso"] and p["running"] is True and p["confirm"] == "ok"
    assert logs(store, "전원 플러그(1번)가 꺼져 있어서 다시 켬")


async def test_meter_plug_is_never_switched_off(clock):
    store = signal_store(clock)
    await bad_twice(store)
    await parent_set(store, False)
    await say(store, "공기청정기 켜 줘")
    await drain(store)
    await env(store, GOOD)
    await say(store, "공기청정기 꺼 줘")
    await drain(store)
    await store.plug_poll_once()
    await drain(store)
    assert (METER, False) not in switches(store) and store.plug.mock_on is True


# ================================================================ 3) 확인 (PURIFIER_CONFIRM_SEC 뒤 1번 전력)
async def test_confirm_waits_purifier_confirm_sec_before_reading_meter(clock, monkeypatch):
    # Arrange: 가짜 sleep — 기다린 초를 적고 바로 돌아온다 (가짜 시계, 실제로 기다리지 않는다)
    waited = []

    async def fake_sleep(sec):
        waited.append(sec)

    store = signal_store(clock, plug=signal_plug(confirm_sec=25))
    store.confirm_delay = store.plug.confirm_sec
    monkeypatch.setattr(main_mod.asyncio, "sleep", fake_sleep)
    # Act
    await go(store, "purifier_set", {"on": True}, role="parent")
    assert pur(store)["confirm"] == air.CONFIRM_WAITING and pur(store)["running"] is None
    await drain(store)
    # Assert
    assert waited == [25] and pur(store)["confirm"] == "ok"


async def test_confirm_default_delay_is_twenty_seconds(clock, monkeypatch):
    monkeypatch.delenv("PURIFIER_CONFIRM_SEC", raising=False)
    store = make(clock, plug=signal_plug())
    assert store.confirm_delay == 20.0


async def test_routine_broken_gives_no_power_note_once_and_no_retry(clock):
    # Arrange: 스마트싱스 루틴이 안 돈다 → 2번은 켜졌는데 공기청정기는 전기를 안 쓴다
    store = signal_store(clock)
    store.plug.set_mock(routine="broken")
    # Act
    await bad_twice(store)
    # Assert
    p = pur(store)
    assert p["state"] == "on" and p["confirm"] == "no_power" and p["running"] is False and p["power_w"] == 0
    assert plug_notes(store) == [air.NOT_ON_NOTE] == ["공기청정기가 켜지지 않았어요. 스마트싱스 루틴을 확인해 주세요."]
    # 나쁨이 이어지고 폴링이 돌아도 다시 보내거나 다시 알리지 않는다
    for _ in range(3):
        store.clock.advance(seconds=air.RETRY_SEC + 1)
        await env(store)
        await store.plug_poll_once()
        await drain(store)
    assert switches(store) == [(SIGNAL, True)] and plug_notes(store) == [air.NOT_ON_NOTE]


async def test_no_power_is_told_to_child_instead_of_saying_it_runs(clock):
    store = signal_store(clock)
    store.plug.set_mock(routine="broken")
    await bad_twice(store)
    res = await say(store, "공기청정기 켜져 있어?")
    assert [e["text"] for e in res.events if e.get("kind") == "say"] == [air.NOT_RUNNING_LINE]


async def test_poll_clears_no_power_when_purifier_starts_later_without_new_note(clock):
    store = signal_store(clock)
    store.plug.set_mock(routine="broken")
    await bad_twice(store)
    store.plug.mock_purifier_on = True                                  # 누가 리모컨으로 켰다
    await store.plug_poll_once()
    p = pur(store)
    assert p["running"] is True and p["confirm"] == "ok" and p["power_w"] == plug_mod.MOCK_POWER_W
    assert plug_notes(store) == [air.NOT_ON_NOTE]


async def test_off_still_drawing_power_notes_once(clock):
    # Arrange: 켜기는 됐는데 끄는 루틴이 안 돈다
    store = signal_store(clock)
    await parent_set(store, True)
    store.plug.set_mock(routine="broken")
    # Act
    await parent_set(store, False)
    await store.plug_poll_once()
    await store.plug_poll_once()
    # Assert
    p = pur(store)
    assert p["state"] == "off" and p["confirm"] == "still_on" and p["running"] is True
    assert plug_notes(store) == [air.NOT_OFF_NOTE] and air.NOT_OFF_NOTE.startswith("공기청정기가 꺼지지 않았어요")


async def test_confirm_error_when_meter_cannot_be_read_notes_once(clock):
    store = signal_store(clock)
    await go(store, "purifier_set", {"on": True}, role="parent")
    store.plug.mock_fail = "unreachable"                                # 확인하기 전에 1번이 응답하지 않는다
    await drain(store)
    p = pur(store)
    assert p["confirm"] == "error" and p["running"] is None and p["meter_error"] == "unreachable"
    assert plug_notes(store) == [air.METER_FAIL_NOTE]
    await store.plug_poll_once()
    await store.plug_poll_once()
    assert plug_notes(store).count(air.METER_FAIL_NOTE) == 1


async def test_switching_again_before_confirm_skips_the_old_confirm(clock):
    store = signal_store(clock)
    store.plug.set_mock(routine="broken")
    await go(store, "purifier_set", {"on": True}, role="parent")
    store.plug.set_mock(routine="ok")
    await go(store, "purifier_set", {"on": False}, role="parent")       # 앞 확인이 돌기 전에 다시 바꿨다
    await drain(store)
    p = pur(store)
    assert p["state"] == "off" and p["confirm"] == "ok" and p["running"] is False
    assert air.NOT_ON_NOTE not in plug_notes(store)


async def test_late_confirm_for_other_state_only_updates_power(clock):
    store = signal_store(clock)
    await parent_set(store, True)
    await go(store, "svc_plug_result", {"want": "confirm", "expect": "off", "ok": True, "power_w": 0.2}, role="system")
    p = pur(store)
    assert p["state"] == "on" and p["confirm"] == "ok" and p["power_w"] == 0.2 and plug_notes(store) == []


# ================================================================ 4) 폴링: 2번 상태·1번 전력, 1번이 꺼져 있으면 켬
async def test_poll_reads_signal_state_and_meter_power(clock):
    store = signal_store(clock)
    await parent_set(store, True)
    store.plug.mock_purifier_on = False                                 # 공기청정기가 멈췄다 (리모컨)
    assert await store.plug_poll_once() is True
    p = pur(store)
    assert p["state"] == "on" and p["running"] is False and p["power_w"] == 0
    store.plug.mock_signal_on = False                                   # Tapo 앱으로 2번을 껐다
    await store.plug_poll_once()
    await drain(store)
    assert pur(store)["state"] == "off" and pur(store)["by"] is None and pur(store)["auto_hold"] is not None


async def test_poll_turns_meter_plug_back_on_once_and_notes_it(clock):
    # Arrange
    store = signal_store(clock, meter_on=False)
    # Act
    await store.plug_poll_once()
    first_fix = pur(store)["meter_off_fixed_at"]
    store.clock.advance(seconds=plug_mod.POLL_SEC)
    await store.plug_poll_once()
    # Assert
    assert switches(store) == [(METER, True)] and store.plug.mock_on is True
    assert first_fix is not None and pur(store)["meter_off_fixed_at"] == first_fix   # 두 번째 폴링은 고칠 것이 없다
    assert len(logs(store, "전원 플러그(1번)가 꺼져 있어서 다시 켬")) == 1


async def test_poll_meter_fix_is_logged_to_server_log(clock, caplog):
    store = signal_store(clock, meter_on=False)
    with caplog.at_level("WARNING", logger="temiquest.plug"):
        await store.plug_poll_once()
    assert any("1번" in r.getMessage() for r in caplog.records)


# ================================================================ 5) 계정 오류 막힘은 두 플러그 같이 (같은 Tapo 계정)
async def test_tapo_two_plugs_on_off_only_touch_signal_relay(clock):
    # Arrange
    fake = TwoPlugTapo()
    store = tapo_signal_store(clock, fake)
    # Act
    await bad_twice(store)
    await parent_set(store, False)
    # Assert
    meter_ops = {op for ip, op in fake.ops if ip == METER_IP}
    assert meter_ops <= {"info", "power"}                               # 1번은 읽기만
    assert [op for ip, op in fake.ops if ip == SIGNAL_IP and op in ("on", "off")] == ["on", "off"]
    assert pur(store)["confirm"] == "ok" and pur(store)["running"] is False and fake.logins == 2


async def test_tapo_auth_error_on_first_login_blocks_both_plugs(clock):
    fake = TwoPlugTapo()
    fake.login_errors = [REAL_HASH_MISMATCH]
    store = tapo_signal_store(clock, fake)
    await bad_twice(store)
    assert pur(store)["error_kind"] == "auth" and fake.logins == 1
    assert await store.plug_poll_once() is False
    with pytest.raises(ValueError, match="Tapo 계정"):
        await go(store, "purifier_set", {"on": True}, role="parent")
    assert (await store.plug.read_power(METER))["error_kind"] == "auth"
    assert (await store.plug.set_on(True, SIGNAL))["error_kind"] == "auth"
    assert fake.logins == 1 and fake.ops == []


async def test_tapo_auth_error_on_meter_during_confirm_blocks_signal_too(clock):
    # Arrange: 켜기까지는 되고, 확인(1번 전력)에서 계정 오류
    fake = TwoPlugTapo()
    store = tapo_signal_store(clock, fake)
    await go(store, "purifier_set", {"on": True}, role="parent")
    fake.op_errors = [REAL_HASH_MISMATCH]
    # Act
    await drain(store)
    # Assert
    p = pur(store)
    assert p["error_kind"] == "auth" and p["confirm"] == "error" and store.plug.auth_blocked is True
    ops_before = list(fake.ops)
    assert await store.plug_poll_once() is False
    with pytest.raises(ValueError, match="Tapo 계정"):
        await go(store, "purifier_set", {"on": False}, role="parent")
    assert fake.ops == ops_before
    assert len([b for b in plug_notes(store) if b.startswith("Tapo 계정 확인 필요")]) == 1


async def test_mock_auth_failure_blocks_both_plugs(clock):
    store = signal_store(clock)
    await go(store, "set_plug_mock", {"fail": "auth"}, role="sim")
    assert pur(store)["error_kind"] == "auth"
    assert (await store.plug.keep_on(METER))["error_kind"] == "auth"
    assert (await store.plug.set_on(True, SIGNAL))["error_kind"] == "auth"


async def test_secrets_and_addresses_never_logged(clock, caplog):
    fake = TwoPlugTapo()
    fake.login_errors = [f"HASH_MISMATCH {USER}:{PASSWORD}"]
    store = tapo_signal_store(clock, fake)
    with caplog.at_level("INFO"):
        await bad_twice(store)
    blob = caplog.text + json.dumps(store.state, ensure_ascii=False)
    assert USER not in blob and PASSWORD not in blob and SIGNAL_IP not in blob and METER_IP not in blob


# ================================================================ 6) mock 루틴·리셋
async def test_mock_signal_plug_follows_routine_only_when_it_changes(clock):
    service = signal_plug()
    service.mock_on = True
    await service.set_on(True, SIGNAL)
    service.mock_purifier_on = False                                    # 리모컨으로 껐다
    await service.set_on(True, SIGNAL)                                  # 이미 켜진 2번을 또 켜도 루틴은 돌지 않는다
    assert service.mock_purifier_on is False and service.mock_switches == [(SIGNAL, True)]
    assert (await service.read_power(SIGNAL))["power_w"] == 0.0         # 2번에는 아무것도 꽂지 않았다


async def test_set_plug_mock_routine_from_sim(clock):
    store = signal_store(clock)
    await go(store, "set_plug_mock", {"routine": "broken"}, role="sim")
    await drain(store)
    assert pur(store)["mock"]["routine"] == "broken" and store.plug.mock_routine == "broken"
    with pytest.raises(ValueError, match="routine"):
        await go(store, "set_plug_mock", {"routine": "maybe"}, role="sim")
    with pytest.raises(ValueError, match="routine"):
        await go(make(clock), "set_plug_mock", {"routine": "broken"}, role="sim")   # 보통 모드에는 루틴이 없다


async def test_reset_keeps_signal_mode_fields(clock):
    store = signal_store(clock)
    await bad_twice(store)
    await store.reset("normal")
    p = pur(store)
    assert p["mode"] == "signal" and p["state"] == "on" and p["running"] is True and p["confirm"] == "ok"


async def test_bad_power_value_from_meter_is_ignored(clock):
    store = signal_store(clock)
    await parent_set(store, True)
    await go(store, "svc_plug_result", {"want": "meter", "ok": True, "power_w": "lots"}, role="system")
    assert pur(store)["power_w"] == plug_mod.MOCK_POWER_W and pur(store)["running"] is True


# ================================================================ 7) 부모 앱·시뮬레이터 글자 (node, 화면 JS 를 그대로)
CARD_SCRIPT = r"""
'use strict';
const vm = require('vm'), fs = require('fs'), path = require('path');
const web = process.argv[2];
const cases = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const ctx = { console, JSON, Math, Date, String, Number, Array, Object, isNaN, isFinite, setTimeout() { return 0; }, clearTimeout() {},
  document: { querySelector() { return null; }, activeElement: null } };
ctx.window = ctx;
vm.createContext(ctx);
['shared/room_air.js', 'parent/room_air.js', 'sim/room_air.js'].forEach((f) => vm.runInContext(fs.readFileSync(path.join(web, f), 'utf8'), ctx, { filename: f }));
const out = {};
Object.keys(cases).forEach((k) => { out[k] = ctx.ParentRoomAir.card(cases[k]); });
const mock = ctx.ParentRoomAir.mockState();
out.preset = ctx.ParentRoomAir.mockPreset(mock, 'plug_signal_no_power') ? ctx.ParentRoomAir.card(mock) : '';
process.stdout.write(JSON.stringify(out));
"""


def _card_state(store):
    return {"now_iso": store.state["now_iso"], "room_air": store.state["room_air"]}


@pytest.mark.skipif(NODE is None, reason="node 가 없다")
async def test_parent_card_shows_running_and_no_power(clock, tmp_path):
    # Arrange: 진짜 서버 상태 — 루틴이 돈 것 / 안 돈 것 / 보통 모드
    ok = signal_store(clock)
    await parent_set(ok, True)
    broken = signal_store(clock)
    broken.plug.set_mock(routine="broken")
    await parent_set(broken, True)
    plain = make(clock)
    await parent_set(plain, True)
    cases = {"ok": _card_state(ok), "broken": _card_state(broken), "plain": _card_state(plain)}
    data = tmp_path / "cases.json"
    data.write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")
    script = tmp_path / "card.js"
    script.write_text(CARD_SCRIPT, encoding="utf-8")
    # Act
    out = subprocess.run([NODE, str(script), str(POC / "web"), str(data)], capture_output=True, text=True, timeout=30, check=True)
    cards = json.loads(out.stdout)
    # Assert
    assert "돌아가는 중 · 30 W" in cards["ok"] and "켜라고 했는데" not in cards["ok"]
    assert "켜라고 했는데 전기를 안 써요" in cards["broken"] and "돌아가는 중" not in cards["broken"]
    assert "돌아가는 중" not in cards["plain"] and "켜라고 했는데" not in cards["plain"]
    assert "켜라고 했는데 전기를 안 써요" in cards["preset"]


def test_temi_screen_does_not_read_signal_fields():
    temi = (POC / "web" / "temi" / "app.js").read_text(encoding="utf-8")
    shared = (POC / "web" / "shared" / "room_air.js").read_text(encoding="utf-8")
    for word in ("meter_error", "meter_off_fixed_at", ".running", "'signal'"):
        assert word not in temi and word not in shared                  # Temi 화면은 그대로 (20.13)


async def test_confirm_exception_is_logged_not_raised(clock, monkeypatch, caplog):
    # Arrange: 확인 중 예외 — 백그라운드 작업이 서버를 멈추지 않고 기록만 남긴다
    store = signal_store(clock)

    async def boom(*a, **kw):
        raise RuntimeError("boom")

    monkeypatch.setattr(store.plug, "read_power", boom)
    # Act
    with caplog.at_level("ERROR", logger="temiquest"):
        await store.confirm_purifier("on", store._confirm_seq)
    # Assert
    assert any("확인 실패" in r.getMessage() for r in caplog.records)
