"""SPEC 20.14 신호 플러그 모드 보완 — 20.13 검토에서 확인된 결함들.

- 2번 주소가 1번과 같으면 설정 오류(아무것도 보내지 않는다 — 1번을 끄게 되므로).
- mock 1번은 처음부터 켜져 있다(현장처럼) — 서버를 켤 때마다 '1번 다시 켬'이 생기지 않게.
- 켜기(1번 → 부팅 기다림 → 2번)와 끄기가 엇갈려도 마지막 명령이 이긴다.
- 1번을 방금 다시 켰으면 공기청정기가 부팅·스마트싱스 재연결할 때까지 기다렸다가 2번을 켠다(PURIFIER_BOOT_SEC).
- 공기청정기가 전원을 잃었는데 2번이 켜져 있으면(1번 다시 켬·정전 뒤 첫 폴링) 2번을 꺼서 상태를 사실에 맞추고 부모에게 알린다.
- 확인 때 1번을 못 읽었으면(error) 다음 폴링 값으로 결과를 정하고 어긋나면 그때 알린다.
- 아이가 "켜 줘" 했는데 켜라고 해 둔 공기청정기가 안 돌면 "이미 켜져 있어"가 아니라 사실대로 + 부모 알림, LLM 맥락도 꺼짐.
플러그는 mock 또는 가짜 tapo 클라이언트만 — 실제 장치에 보내지 않는다.
"""
import asyncio
import json
import subprocess

import pytest

from app import main as main_mod
from app import plug as plug_mod
from app import room_air as air
from app import wording
from app.plug import METER, SIGNAL, PlugService
from tests.conftest import go
from tests.test_plug import PASSWORD, USER
from tests.test_purifier_signal_plug import (CARD_SCRIPT, METER_IP, NODE, POC, SIGNAL_IP, TwoPlugDevice, TwoPlugTapo,
                                             _card_state, parent_set, plug_notes, signal_plug, signal_store, switches,
                                             tapo_signal_store)
from tests.test_room_air import bad_twice, drain, env, make, notes, pur, say, says


class FakeMono:
    """Store.mono_clock 대신 — 부팅 기다림을 가짜 시각으로 잰다 (asyncio 의 시계는 건드리지 않는다)."""

    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


def record_sleeps(monkeypatch, store):
    """main 의 asyncio.sleep 을 가짜로: (기다린 초, 그때까지 보낸 켜기·끄기) 를 적고 바로 돌아온다."""
    waited = []

    async def fake_sleep(sec):
        waited.append((sec, switches(store)))

    monkeypatch.setattr(main_mod.asyncio, "sleep", fake_sleep)
    return waited


# ================================================================ 1) 2번 주소 = 1번 주소 → 설정 오류
@pytest.mark.parametrize("provider", ["tapo", "mock"])
def test_same_signal_and_meter_address_is_a_config_error(provider):
    # Arrange: .env 를 복사하다 2번 주소에 1번 주소를 그대로 넣었다 (앞뒤 공백·대소문자도 같은 주소로 본다)
    fake = TwoPlugTapo()
    # Act
    svc = PlugService(provider=provider, ip=f" {METER_IP}", signal_ip=f"{METER_IP} ", username=USER, password=PASSWORD,
                      client_factory=fake.factory)
    # Assert
    assert svc.configured is False and svc.usable is False
    assert svc.config_error() == plug_mod.SAME_IP_ERROR and "PLUG_SIGNAL_IP" in plug_mod.SAME_IP_ERROR
    assert svc.public_info()["configured"] is False
    assert METER_IP not in plug_mod.SAME_IP_ERROR


async def test_same_address_never_switches_any_plug(clock):
    # Arrange
    fake = TwoPlugTapo()
    svc = PlugService(provider="tapo", ip=METER_IP, signal_ip=METER_IP.upper(), username=USER, password=PASSWORD,
                      client_factory=fake.factory, confirm_sec=0)
    store = make(clock, plug=svc)
    # Act
    off = await svc.set_on(False, SIGNAL)
    polled = await store.plug_poll_once()
    await bad_twice(store)
    # Assert: 1번(공기청정기 전원)을 끄는 요청이 나가지 않는다 — 아무 플러그에도 보내지 않는다
    assert off["ok"] is False and off["error_kind"] == "config" and off["error"] == plug_mod.SAME_IP_ERROR
    assert polled is False and fake.ops == [] and fake.logins == 0 and fake.relay[METER_IP] is True
    assert pur(store)["error_kind"] == "config" and pur(store)["error"] == plug_mod.SAME_IP_ERROR
    with pytest.raises(ValueError, match="PLUG_SIGNAL_IP"):
        await go(store, "purifier_set", {"on": False}, role="parent")


def test_different_addresses_still_work():
    svc = PlugService(provider="tapo", ip=METER_IP, signal_ip=SIGNAL_IP, username=USER, password=PASSWORD)
    assert svc.configured is True and svc.signal_mode is True and svc.config_error() is None


# ================================================================ 2) mock 1번은 처음부터 켜져 있다
async def test_mock_meter_plug_starts_on_in_signal_mode(clock):
    # Arrange: 시뮬레이터처럼 PLUG_PROVIDER=mock PLUG_SIGNAL_IP=x 로 막 켠 서버
    store = make(clock, plug=signal_plug())
    store.boot_delay = 0
    # Act
    await store.plug_poll_once()
    await drain(store)
    # Assert: 일어나지 않은 '1번 다시 켬'이 없다
    assert store.plug.mock_on is True and switches(store) == []
    assert pur(store)["meter_off_fixed_at"] is None
    assert PlugService(provider="mock").mock_on is False            # 보통 모드는 예전처럼 꺼진 채 시작


# ================================================================ 3) 켜기·끄기가 엇갈려도 마지막 명령이 이긴다
class SlowDevice(TwoPlugDevice):
    async def _op(self, op):
        await asyncio.sleep(0.05)                                   # 실제 Tapo 처럼 요청마다 시간이 걸린다
        await super()._op(op)


class SlowTwoPlugTapo(TwoPlugTapo):
    async def p110(self, ip):
        self.logins += 1
        return SlowDevice(self, ip)


async def test_off_sent_while_on_is_switching_wins(clock):
    # Arrange
    fake = SlowTwoPlugTapo()
    store = tapo_signal_store(clock, fake)
    # Act: 부모가 켜고, 켜는 사이(1번 확인 중) 시뮬레이터가 끈다
    on_task = asyncio.create_task(go(store, "purifier_set", {"on": True}, role="parent"))
    await asyncio.sleep(0.025)
    await go(store, "purifier_set", {"on": False}, role="sim")
    await on_task
    await drain(store)
    # Assert
    signal_ops = [op for ip, op in fake.ops if ip == SIGNAL_IP and op in ("on", "off")]
    assert signal_ops == ["on", "off"]
    assert fake.relay[SIGNAL_IP] is False and fake.purifier_on is False
    p = pur(store)
    assert p["state"] == "off" and p["by"] == "sim" and p["pending"] is None


# ================================================================ 4) 1번을 다시 켰으면 부팅을 기다렸다가 2번
async def test_turning_on_waits_for_purifier_boot_after_powering_meter_plug(clock, monkeypatch):
    # Arrange: 1번이 꺼져 있었다 → 켜자마자 2번을 켜면 공기청정기가 아직 스마트싱스에 붙지 않아 루틴 명령을 놓친다
    store = signal_store(clock, meter_on=False)
    store.boot_delay = 30
    store.mono_clock = FakeMono()
    waited = record_sleeps(monkeypatch, store)
    # Act
    await parent_set(store, True)
    # Assert: 1번을 켠 뒤, 2번을 켜기 전에 30초
    assert (30, [(METER, True)]) in waited
    assert switches(store) == [(METER, True), (SIGNAL, True)] and pur(store)["confirm"] == "ok"


async def test_on_soon_after_poll_fix_waits_only_the_rest(clock, monkeypatch):
    # Arrange: 폴링이 1번을 다시 켰고(2번은 꺼져 있음) 20초 뒤 켜기 요청
    store = signal_store(clock, meter_on=False)
    store.boot_delay = 30
    mono = FakeMono()
    store.mono_clock = mono
    await store.plug_poll_once()
    mono.t += 20
    waited = record_sleeps(monkeypatch, store)
    # Act
    await parent_set(store, True)
    # Assert
    assert (10, [(METER, True)]) in waited and switches(store) == [(METER, True), (SIGNAL, True)]


async def test_on_without_recent_meter_fix_does_not_wait(clock, monkeypatch):
    store = signal_store(clock)
    store.boot_delay = 30
    store.mono_clock = FakeMono()
    waited = record_sleeps(monkeypatch, store)
    await parent_set(store, True)
    assert all(sec == 0 for sec, _ in waited)                        # 확인 기다림(0초)뿐
    assert switches(store) == [(SIGNAL, True)]


def test_boot_sec_env(monkeypatch):
    monkeypatch.delenv("PURIFIER_BOOT_SEC", raising=False)
    assert signal_plug().boot_sec == plug_mod.BOOT_SEC == 30.0
    monkeypatch.setenv("PURIFIER_BOOT_SEC", "12")
    assert signal_plug().boot_sec == 12.0
    for bad in ("abc", "-1", "46", "nan"):
        monkeypatch.setenv("PURIFIER_BOOT_SEC", bad)
        assert signal_plug().boot_sec == plug_mod.BOOT_SEC
    assert PlugService(provider="mock", signal_ip=SIGNAL_IP, boot_sec=5).boot_sec == 5


# ================================================================ 5) 전원을 잃은 공기청정기 — 2번을 꺼서 맞추고 알림
async def test_poll_meter_fix_while_on_resyncs_signal_off_then_auto_turns_on_again(clock):
    # Arrange: 자동으로 켜서 잘 돌던 공기청정기의 1번을 누가 껐다 → 공기청정기 전원이 끊겼다
    store = signal_store(clock)
    await bad_twice(store)
    store.plug.mock_on = False
    store.plug.mock_purifier_on = False
    # Act: 폴링이 1번을 다시 켠다 — 공기청정기는 저절로 켜지지 않는다
    await store.plug_poll_once()
    await drain(store)
    # Assert: 2번을 꺼서 '꺼짐'으로 맞춘다(사람이 끈 것이 아니라 자동 멈춤 없음) + 부모 알림 한 번
    p = pur(store)
    assert switches(store) == [(SIGNAL, True), (METER, True), (SIGNAL, False)]
    assert p["state"] == "off" and p["by"] == "auto" and p["auto_hold"] is None and p["meter_off_fixed_at"]
    assert plug_notes(store) == [air.power_lost_note(True)] and "1번" in air.power_lost_note(True)
    # Act 2: 방 공기가 아직 나쁘다 → 다음 값에서 다시 켠다 (2번이 바뀌어 루틴이 돈다)
    store.clock.advance(seconds=5)
    await env(store)
    await drain(store)
    # Assert 2
    p = pur(store)
    assert switches(store)[-1] == (SIGNAL, True) and store.plug.mock_purifier_on is True
    assert p["state"] == "on" and p["confirm"] == "ok" and p["running"] is True
    await store.plug_poll_once()                                     # 다음 폴링은 고칠 것이 없다
    await drain(store)
    assert plug_notes(store) == [air.power_lost_note(True)]


async def test_first_poll_after_outage_resyncs_signal_off(clock):
    # Arrange: 정전 뒤 서버가 켜졌다 — 2번은 켜짐으로 돌아왔는데 공기청정기는 꺼져 있다
    store = signal_store(clock)
    store.plug.mock_signal_on = True
    # Act
    await store.plug_poll_once()
    await drain(store)
    # Assert
    p = pur(store)
    assert switches(store) == [(SIGNAL, False)] and p["state"] == "off" and p["by"] == "auto" and p["auto_hold"] is None
    assert plug_notes(store) == [air.power_lost_note(False)]


async def test_first_poll_with_running_purifier_keeps_it_on(clock):
    store = signal_store(clock)
    store.plug.mock_signal_on = True
    store.plug.mock_purifier_on = True
    await store.plug_poll_once()
    await drain(store)
    assert switches(store) == [] and pur(store)["state"] == "on" and pur(store)["running"] is True and plug_notes(store) == []


async def test_remote_stop_without_power_loss_keeps_spec_behaviour(clock):
    # 리모컨으로 멈춘 것(1번 전원은 그대로)은 20.13 그대로 — 2번은 켜 둔 채, 부모 앱에서 끄고 다시 켠다
    store = signal_store(clock)
    await parent_set(store, True)
    store.plug.mock_purifier_on = False
    await store.plug_poll_once()
    await drain(store)
    assert switches(store) == [(SIGNAL, True)] and pur(store)["state"] == "on" and pur(store)["running"] is False


# ================================================================ 6) 확인 때 못 읽었으면(error) 다음 폴링이 결과를 정한다
async def test_poll_after_confirm_error_settles_no_power_and_notes_once(clock):
    # Arrange: 루틴이 안 도는데, 확인 때 1번이 잠깐 응답하지 않았다
    store = signal_store(clock)
    store.plug.set_mock(routine="broken")
    await go(store, "purifier_set", {"on": True}, role="parent")
    store.plug.mock_fail = "unreachable"
    await drain(store)
    assert pur(store)["confirm"] == "error" and plug_notes(store) == [air.METER_FAIL_NOTE]
    store.plug.mock_fail = "none"
    # Act
    for _ in range(3):
        await store.plug_poll_once()
        await drain(store)
    # Assert
    p = pur(store)
    assert p["confirm"] == "no_power" and p["running"] is False and p["meter_error"] is None
    assert plug_notes(store) == [air.NOT_ON_NOTE, air.METER_FAIL_NOTE] and switches(store) == [(SIGNAL, True)]   # 새 알림이 앞


async def test_poll_after_confirm_error_settles_ok_without_note(clock):
    store = signal_store(clock)
    await go(store, "purifier_set", {"on": True}, role="parent")
    store.plug.mock_fail = "unreachable"
    await drain(store)
    store.plug.mock_fail = "none"
    await store.plug_poll_once()
    assert pur(store)["confirm"] == "ok" and pur(store)["running"] is True
    assert plug_notes(store) == [air.METER_FAIL_NOTE]


async def test_poll_after_off_confirm_error_settles_still_on(clock):
    store = signal_store(clock)
    await parent_set(store, True)
    store.plug.set_mock(routine="broken")
    await go(store, "purifier_set", {"on": False}, role="parent")
    store.plug.mock_fail = "unreachable"
    await drain(store)
    store.plug.mock_fail = "none"
    await store.plug_poll_once()
    assert pur(store)["confirm"] == "still_on"
    assert plug_notes(store) == [air.NOT_OFF_NOTE, air.METER_FAIL_NOTE]


# ================================================================ 7) 아이 말·LLM 맥락이 '켜져 있다'고 하지 않는다
async def test_child_asking_to_turn_on_a_stopped_purifier_gets_honest_answer(clock):
    # Arrange: 루틴이 안 돌아 켜라고 했는데 안 돈다
    store = signal_store(clock)
    store.plug.set_mock(routine="broken")
    await bad_twice(store)
    before = len(notes(store))
    name = store.state["child"]["name"]
    # Act
    res = await say(store, "공기청정기 켜 줘")
    again = await say(store, "공기청정기 켜 줘")
    # Assert
    assert says(res) == [air.CHILD_NOT_RUNNING_LINE] == says(again)
    assert air.ALREADY_ON_LINE not in says(res)
    assert switches(store) == [(SIGNAL, True)]
    bodies = [n["body"] for n in notes(store)]
    new = bodies[:len(bodies) - before]                               # 새 알림이 앞에 쌓인다
    assert new == [air.child_stopped_note(wording.subject(name))]       # 10분에 한 번


async def test_child_turn_on_when_running_still_says_already_on(clock):
    store = signal_store(clock)
    await bad_twice(store)
    assert says(await say(store, "공기청정기 켜 줘")) == [air.ALREADY_ON_LINE]


async def test_converse_summary_says_purifier_not_on_when_it_does_not_run(clock):
    store = signal_store(clock)
    store.plug.set_mock(routine="broken")
    await bad_twice(store)
    assert air.summary(store.state["room_air"])["purifier_on"] is False
    ok = signal_store(clock)
    await bad_twice(ok)
    assert air.summary(ok.state["room_air"])["purifier_on"] is True


# ================================================================ 8) 부모 카드 (node, 화면 JS 그대로 — JS 는 바꾸지 않았다)
@pytest.mark.skipif(NODE is None, reason="node 가 없다")
async def test_parent_card_after_resync_and_after_settled_error(clock, tmp_path):
    # Arrange: (a) 1번을 다시 켜서 2번을 꺼 맞춘 뒤 (b) 확인 error 뒤 폴링이 no_power 로 정한 뒤
    lost = signal_store(clock)
    await parent_set(lost, True)
    lost.plug.mock_on = False
    lost.plug.mock_purifier_on = False
    await lost.plug_poll_once()
    await drain(lost)
    settled = signal_store(clock)
    settled.plug.set_mock(routine="broken")
    await go(settled, "purifier_set", {"on": True}, role="parent")
    settled.plug.mock_fail = "unreachable"
    await drain(settled)
    settled.plug.mock_fail = "none"
    await settled.plug_poll_once()
    cases = {"lost": _card_state(lost), "settled": _card_state(settled)}
    data = tmp_path / "cases.json"
    data.write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")
    script = tmp_path / "card.js"
    script.write_text(CARD_SCRIPT, encoding="utf-8")
    # Act
    out = subprocess.run([NODE, str(script), str(POC / "web"), str(data)], capture_output=True, text=True, timeout=30, check=True)
    cards = json.loads(out.stdout)
    # Assert
    assert "전원 플러그(1번)가 꺼져 있어서 다시 켰어요" in cards["lost"] and "켜라고 했는데" not in cards["lost"]
    assert "켜라고 했는데 전기를 안 써요" in cards["settled"] and "응답 없음" not in cards["settled"]
