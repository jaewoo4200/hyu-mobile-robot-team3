"""SPEC 20 방 공기 (서버): 센서 입력(env_reading·POST /api/device/env, 400), 등급·나쁨 연속 2번 자동 켜기·자동으로 켠 것만 '좋음'
10분 뒤 끄기, pending 중복 금지, 플러그 실패와 2분 뒤 재시도, provider off 말, stale, 말 미루기·10분 버림·30분 1번, 창문 "닫았어"(3분 안만),
방/바깥 공기 질문, 아이 켜기·끄기(나쁨이면 끄기 거절)·연결 안 됨, 부모·시뮬레이터 버튼, 켠 뒤 소비 전력(no_power), 60초 상태 맞추기,
계정 오류 막힘, 리셋 유지, 비밀값이 상태·로그·이벤트 기록·health 에 없음, LLM purifier intent 를 서버 규칙이 다시 봄.
플러그는 mock 또는 가짜 tapo 클라이언트만 쓴다 — 실제 장치에 보내지 않는다."""
import asyncio
import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import air_intents
from app import room_air as air
from app.eventlog import EventLog
from app.llm import AnthropicLLM, MockLLM
from app.main import Store, check_external_cmd, create_app
from app.plug import PlugService
from app.state import apply
from tests.conftest import arrive, go, start_toy
from tests.test_plug import IP, PASSWORD, USER, FakeTapo

TOKEN = {"X-Device-Token": "change-this-token"}
OLD_STEP_SEC = 30                # 예전 D1 간격 — 나쁨 두 값이 30초 떨어져 오면 두 번째 값에서 켠다 (SPEC 20.12 기준 약 10초를 넘음)
BAD = {"device_id": "panel1", "pm25": 41.0, "pm10": 55.0, "pm1": 30.0, "temp": 23.4, "hum": 41.0}
GOOD = {"device_id": "panel1", "pm25": 8.0, "pm10": 20.0}
NORMAL = {"device_id": "panel1", "pm25": 20.0, "pm10": 40.0}
OUT_BAD = {"now": {"temp": 5.9, "feels": 3.1, "code": 1, "text": "대체로 맑음", "precip_mm": 0.0, "wind_kmh": 10.5},
           "today": {"max": 14.8, "min": 5.5, "pop": 0, "code": 1, "text": "대체로 맑음"},
           "tomorrow": {"max": 16.0, "min": 7.0, "pop": 0, "code": 3, "text": "흐림"},
           "air": {"pm10": 49.8, "pm25": 39.3, "grade": "나쁨"}}


def make(clock, provider="mock", plug=None, **kw):
    store = Store(llm=MockLLM(), clock=clock, scenario="normal", plug=plug or PlugService(provider=provider), **kw)
    store.power_check_delay = 0
    return store


@pytest.fixture
def store(clock):
    return make(clock)


_real_sleep = asyncio.sleep   # 시험이 asyncio.sleep 을 가짜로 바꿔도(main_mod.asyncio.sleep) drain 은 진짜로 양보한다


async def drain(store):
    """백그라운드(켠 뒤 소비 전력 읽기 등)를 끝까지 기다린다. 한 바퀴마다 한 번 양보한다 — Python 3.12 의 gather 는 이미 끝난 작업만
    받으면 양보 없이 바로 끝나서, 끝난 작업을 _bg 에서 빼는 콜백(call_soon)이 돌 틈이 없으면 여기서 영영 돈다."""
    while store._bg:
        await asyncio.gather(*list(store._bg))
        await _real_sleep(0)


async def env(store, values=None, **kw):
    return await go(store, "env_reading", {**(values or BAD), **kw}, role="sim")


async def say(store, text):
    return await go(store, "child_say", {"text": text})


async def tick(store, seconds=0):
    if seconds:
        store.clock.advance(seconds=seconds)
    return await go(store, "tick", {}, role="system")


def says(res):
    return [e["text"] for e in res.events if e.get("kind") == "say"]


def pur(store):
    return store.state["room_air"]["purifier"]


def notes(store, title=None):
    return [n for n in store.state["parent"]["notifications"] if title is None or n["title"] == title]


async def bad_twice(store):
    """예전 30초 간격의 나쁨 두 값 — 두 번째 값에서 켠다 (30초가 자동 켜기 기준 시간을 넘어야 한다)."""
    assert OLD_STEP_SEC >= air.BAD_HOLD_SEC - air.BAD_HOLD_JITTER_SEC
    await env(store)
    store.clock.advance(seconds=OLD_STEP_SEC)
    res = await env(store)
    await drain(store)
    return res


# ================================================================ 1) 처음 값·입력 확인
def test_seed_room_air_is_off():
    ra = air.initial()
    assert ra["status"] == "off" and ra["grade"] is None and ra["bad_count"] == 0
    assert ra["purifier"]["provider"] == "off" and ra["purifier"]["state"] == "unknown"


def test_store_fills_provider_without_secrets(clock):
    fake = FakeTapo()
    store = make(clock, plug=PlugService(provider="tapo", ip="", username=USER, password="", client_factory=fake.factory))
    p = pur(store)
    assert p["provider"] == "tapo" and p["error_kind"] == "config" and p["error"].startswith("설정 안 됨")
    assert USER not in json.dumps(store.state, ensure_ascii=False)


@pytest.mark.parametrize("payload", [
    {"pm10": 55.0}, {"pm25": 41.0}, {"pm25": "41", "pm10": 55}, {"pm25": 41, "pm10": 1001},
    {"pm25": -1, "pm10": 5}, {"pm25": 41, "pm10": 55, "temp": 61}, {"pm25": 41, "pm10": 55, "hum": 101},
    {"pm25": True, "pm10": 55}, {"pm25": float("nan"), "pm10": 55}, {"pm25": 41, "pm10": 55, "device_id": 3},
])
async def test_bad_reading_is_rejected(store, payload):
    with pytest.raises(ValueError):
        await go(store, "env_reading", payload, role="sim")
    assert store.state["room_air"]["status"] == "off"


async def test_env_reading_only_from_sim(store):
    with pytest.raises(ValueError):
        await go(store, "env_reading", BAD, role="temi")


def test_device_env_route_validates_and_needs_token(clock):
    # Arrange
    store = make(clock)
    with TestClient(create_app(store=store, with_tick=False)) as client:
        # Act
        ok = client.post("/api/device/env", json=BAD, headers=TOKEN)
        bad = client.post("/api/device/env", json={"pm25": 41}, headers=TOKEN)
        no_token = client.post("/api/device/env", json=BAD)
        wrong_kind = client.post("/api/device/air", json=BAD, headers=TOKEN)
    # Assert
    assert ok.status_code == 200 and store.state["room_air"]["grade"] == "나쁨"
    assert bad.status_code == 400 and no_token.status_code == 401
    assert wrong_kind.status_code == 404 and "env" in wrong_kind.json()["detail"]


async def test_reading_sets_values_and_worse_grade(store):
    await env(store, {"pm25": 10.0, "pm10": 90.0, "temp": 22.0})
    ra = store.state["room_air"]
    assert ra["status"] == "ok" and ra["grade"] == "나쁨" and ra["pm10"] == 90.0 and ra["temp"] == 22.0 and ra["hum"] is None
    assert ra["bad_count"] == 1 and ra["updated_at"]
    await env(store, GOOD)
    assert store.state["room_air"]["grade"] == "좋음" and store.state["room_air"]["bad_count"] == 0


def test_updated_does_not_change_old_state():
    old = air.initial()
    new = air.updated(old, air.clean_reading(BAD), "2026-11-02T16:00:00+09:00")
    assert old == air.initial() and new["bad_count"] == 1 and new["grade"] == "나쁨"


# ================================================================ 2) 자동 켜기·끄기 (20.4)
async def test_two_bad_readings_turn_purifier_on(store):
    # Arrange
    first = await env(store)
    assert pur(store)["state"] == "unknown" and not says(first)      # 한 번은 기다린다
    # Act
    store.clock.advance(seconds=OLD_STEP_SEC)
    res = await env(store)
    await drain(store)
    # Assert
    p = pur(store)
    assert p["state"] == "on" and p["by"] == "auto" and p["pending"] is None and store.plug.mock_on is True
    assert says(res) == [air.LINE_ON_OUT_UNKNOWN]                      # 바깥 값을 모를 때의 말
    assert any(n["body"] == "방 공기가 나빠져서(초미세먼지 41) 공기청정기를 켰어요." for n in notes(store, air.NOTE_TITLE))
    assert store.state["room_air"]["announce_at"] and store.state["room_air"]["window_asked_at"]
    assert store.state["dialog"]["listening"] is True


@pytest.mark.parametrize("outdoor, line", [("나쁨", air.LINE_ON_OUT_BAD), ("보통", air.LINE_ON_OUT_OK)])
async def test_auto_on_line_depends_on_outdoor_air(store, outdoor, line):
    data = {**OUT_BAD, "air": {"pm10": 40.0, "pm25": 20.0, "grade": outdoor}}
    await go(store, "svc_weather_update", {"data": data}, role="system")
    res = await bad_twice(store)
    assert says(res) == [line]


async def test_auto_off_only_after_ten_good_minutes(store):
    await bad_twice(store)
    await env(store, GOOD)
    store.clock.advance(minutes=10)
    await env(store, GOOD)
    assert pur(store)["state"] == "on"                                 # 딱 10분은 아직
    store.clock.advance(seconds=1)
    await env(store, GOOD)
    await drain(store)
    assert pur(store)["state"] == "off" and pur(store)["by"] == "auto" and store.plug.mock_on is False


@pytest.mark.parametrize("role", ["parent", "sim"])
async def test_purifier_turned_on_by_person_is_not_auto_off(store, role):
    await go(store, "purifier_set", {"on": True}, role=role)
    assert pur(store)["state"] == "on" and pur(store)["by"] == role
    await env(store, GOOD)
    store.clock.advance(minutes=11)
    await env(store, GOOD)
    assert pur(store)["state"] == "on" and pur(store)["pending"] is None


async def test_child_turned_on_is_not_auto_off(store):
    res = await say(store, "공기청정기 켜 줘")
    assert says(res) == [air.CHILD_ON_LINE] and pur(store)["by"] == "child"
    await env(store, GOOD)
    store.clock.advance(minutes=11)
    await env(store, GOOD)
    assert pur(store)["state"] == "on"


def test_pending_request_is_not_sent_twice(clock):
    # 순수 reducer: 플러그 답을 기다리는 사이 또 나쁜 값이 와도 다시 보내지 않는다
    store = make(clock)
    now = clock.now()
    r1 = apply(store.state, "sim", "env_reading", BAD, now)
    now += timedelta(seconds=OLD_STEP_SEC)
    r2 = apply(r1.state, "sim", "env_reading", BAD, now)
    r3 = apply(r2.state, "sim", "env_reading", BAD, now + timedelta(seconds=5))
    assert [x["fn"] for x in r2.svc_requests] == ["plug"] and r2.svc_requests[0]["ctx"] == {"want": "on", "by": "auto"}
    assert r3.svc_requests == [] and r3.state["room_air"]["purifier"]["pending"] == "on"
    r4 = apply(r3.state, "sim", "purifier_set", {"on": True}, now)
    assert r4.svc_requests == []                                       # 같은 방향은 부모 버튼도 다시 보내지 않는다


async def test_plug_failure_keeps_state_and_retries_after_two_minutes(store):
    # Arrange
    store.plug.set_mock(fail="unreachable")
    await bad_twice(store)
    p = pur(store)
    assert p["state"] == "unknown" and p["error_kind"] == "unreachable" and p["pending"] is None
    assert [n["body"] for n in notes(store, air.PLUG_TITLE)] == ["공기청정기 플러그 응답 없음"]
    calls = store.plug.calls
    # Act: 2분 안의 값은 다시 시도하지 않고, 그 뒤의 값에서 다시 한다
    store.clock.advance(seconds=60)
    await env(store)
    assert store.plug.calls == calls
    store.plug.set_mock(fail="none")
    store.clock.advance(seconds=61)
    await env(store)
    await drain(store)
    # Assert
    assert pur(store)["state"] == "on" and pur(store)["error"] is None
    assert len(notes(store, air.PLUG_TITLE)) == 1                     # 같은 오류는 한 번만 알린다


async def test_provider_off_speaks_without_purifier_and_tells_parent(clock):
    store = make(clock, provider="off")
    res = await bad_twice(store)
    assert says(res) == [air.LINE_NO_PURIFIER] and store.plug.calls == 0
    assert [n["body"] for n in notes(store, air.NOTE_TITLE)] == ["방 공기가 나빠요(초미세먼지 41). 공기청정기 플러그가 연결돼 있지 않아요."]
    res = await env(store)                                             # 30분 안에는 다시 말하지도 알리지도 않는다
    assert not says(res) and len(notes(store, air.NOTE_TITLE)) == 1


async def test_stale_after_five_minutes_stops_decisions(store):
    await env(store)
    await tick(store, seconds=air.STALE_SEC)
    assert store.state["room_air"]["status"] == "ok"
    await tick(store, seconds=1)
    assert store.state["room_air"]["status"] == "stale" and store.state["room_air"]["bad_count"] == 0
    await env(store)                                                   # stale 뒤 첫 값은 연속 1번부터
    assert pur(store)["state"] == "unknown" and store.state["room_air"]["bad_count"] == 1


async def test_stale_keeps_plug_as_it_is(store):
    await bad_twice(store)
    await tick(store, seconds=air.STALE_SEC + 1)
    assert store.state["room_air"]["status"] == "stale" and pur(store)["state"] == "on" and store.plug.mock_on


# ================================================================ 3) 말 미루기·30분 1번 (20.5)
async def test_line_is_deferred_while_quest_runs_and_dropped_after_ten_minutes(store):
    # Arrange
    await start_toy(store)
    # Act
    res = await bad_twice(store)
    # Assert: 플러그는 바로 켜고 말은 미룬다
    assert pur(store)["state"] == "on" and air.LINE_ON_OUT_UNKNOWN not in says(res)
    assert store.state["room_air"]["pending_line"]["text"] == air.LINE_ON_OUT_UNKNOWN
    await tick(store, seconds=air.PENDING_LINE_MAX_SEC)
    assert store.state["room_air"]["pending_line"] is not None
    res = await tick(store, seconds=1)
    assert store.state["room_air"]["pending_line"] is None and air.LINE_ON_OUT_UNKNOWN not in says(res)
    assert store.state["room_air"]["announce_at"] is None
    assert any("버림" in x["text"] for x in store.state["log"])


async def test_deferred_line_is_said_when_screen_frees(store):
    await say(store, "가위바위보 하자")
    assert store.state["game"] is not None
    await bad_twice(store)
    assert store.state["room_air"]["pending_line"] is not None
    await say(store, "그만")
    assert store.state["game"] is None
    res = await tick(store, seconds=1)
    assert says(res) == [air.LINE_ON_OUT_UNKNOWN] and store.state["room_air"]["pending_line"] is None
    assert store.state["room_air"]["window_asked_at"] == store.state["room_air"]["announce_at"]


async def test_screen_busy_with_offer_defers_line(store):
    await go(store, "child_detected")
    await bad_twice(store)
    assert store.state["phase"] == "greeting" and store.state["room_air"]["pending_line"] is not None


async def test_air_talk_at_most_once_in_thirty_minutes(store):
    # Arrange: 자동으로 켜며 한 번 말했다. 부모가 끈 뒤 30초 뒤 '보통' 값이 와서 자동 켜기 멈춤(auto_hold)이 풀렸다 (20.12)
    await bad_twice(store)
    await go(store, "purifier_set", {"on": False}, role="parent")
    await readings(store, NORMAL, 1)
    # Act: 다시 나쁨 연속 2번
    res = await bad_twice(store)
    # Assert: 다시 켰지만 30분 안이라 말하지 않는다
    assert pur(store)["state"] == "on" and not says(res)
    await go(store, "purifier_set", {"on": False}, role="parent")
    await readings(store, NORMAL, 1)
    store.clock.advance(minutes=30)
    res = await bad_twice(store)
    assert says(res) == [air.LINE_ON_OUT_UNKNOWN]


# ================================================================ 4) 창문 "닫았어" (20.5)
@pytest.mark.parametrize("text", ["닫았어", "닫았어요", "닫았다", "창문 닫았어",
                                  "응 닫았어", "벌써 닫았어", "창문 다 닫았어", "창문을 닫았어", "내가 닫았어"])
async def test_window_closed_reply_within_three_minutes(store, text):
    await bad_twice(store)
    store.clock.advance(seconds=air.WINDOW_REPLY_SEC)
    res = await say(store, text)
    assert says(res) == [air.WINDOW_THANKS_LINE] and store.state["room_air"]["window_asked_at"] is None


@pytest.mark.parametrize("text", ["현관문 닫았어", "주방 문 닫았어", "가방 닫았어", "냉장고 닫았어"])
async def test_closing_something_else_is_not_a_window_reply(store, text):
    # Arrange: 창문 질문을 한 지 1분
    await bad_twice(store)
    asked = store.state["room_air"]["window_asked_at"]
    store.clock.advance(seconds=60)
    # Act
    res = await say(store, text)
    # Assert: 고맙다고 하지 않고, 진짜 창문 대답을 받을 3분도 남긴다
    assert air.WINDOW_THANKS_LINE not in says(res)
    assert store.state["room_air"]["window_asked_at"] == asked


async def test_window_closed_after_three_minutes_is_normal_talk(store):
    await bad_twice(store)
    store.clock.advance(seconds=air.WINDOW_REPLY_SEC + 1)
    calls = store.llm.calls
    res = await say(store, "닫았어")
    assert air.WINDOW_THANKS_LINE not in says(res) and store.llm.calls == calls + 1


# ================================================================ 5) 질문 (20.5)
async def test_room_question_answers_room_values(store):
    res = await say(store, "방 공기 어때?")
    assert says(res) == [air.ROOM_UNKNOWN_LINE]
    await bad_twice(store)
    res = await say(store, "방 공기 어때?")
    assert says(res)[0] == "방 공기는 '나쁨'이야(초미세먼지 41). 공기청정기가 돌아가고 있어."


async def test_room_question_when_stale_is_unknown(store):
    await env(store, NORMAL)
    await tick(store, seconds=air.STALE_SEC + 1)
    res = await say(store, "집 공기 어때?")
    assert says(res) == [air.ROOM_UNKNOWN_LINE]


async def test_outdoor_air_question_adds_indoor_line(store):
    await go(store, "svc_weather_update", {"data": OUT_BAD}, role="system")
    res = await say(store, "미세먼지 어때?")
    assert says(res) == ["지금 미세먼지는 '나쁨'이야. 밖에서는 마스크 쓰자."]        # 방 값이 없으면 바깥만
    await env(store, NORMAL)
    res = await say(store, "공기 어때?")
    assert says(res) == ["지금 미세먼지는 '나쁨'이야. 밖에서는 마스크 쓰자. 방 안은 '보통'이야."]


@pytest.mark.parametrize("state, line", [("on", air.PURIFIER_ON_LINE), ("off", air.PURIFIER_OFF_LINE),
                                         ("unknown", air.PURIFIER_UNKNOWN_LINE)])
async def test_purifier_state_question(store, state, line):
    if state != "unknown":
        await go(store, "purifier_set", {"on": state == "on"}, role="sim")
    res = await say(store, "공기청정기 켜져 있어?")
    assert says(res) == [line]


# ================================================================ 6) 아이 명령 (20.5)
async def test_child_off_is_refused_while_room_air_is_bad(store):
    await bad_twice(store)
    res = await say(store, "공기청정기 꺼 줘")
    assert says(res) == [air.CHILD_KEEP_LINE] and pur(store)["state"] == "on" and store.plug.mock_on


async def test_child_off_when_air_is_fine_and_already_lines(store):
    await env(store, NORMAL)
    await say(store, "공기청정기 켜 줘")
    res = await say(store, "공기청정기 켜 줘")
    assert says(res) == [air.ALREADY_ON_LINE]
    res = await say(store, "공기청정기 꺼 줘")
    assert says(res) == [air.CHILD_OFF_LINE] and pur(store)["state"] == "off" and pur(store)["by"] == "child"
    res = await say(store, "공기청정기 꺼")
    assert says(res) == [air.ALREADY_OFF_LINE]


async def test_child_command_without_plug_tells_parent_once_in_ten_minutes(clock):
    store = make(clock, provider="off")
    res = await say(store, "공기청정기 켜 줘")
    assert says(res) == [air.NOT_CONNECTED_LINE]
    await say(store, "공기청정기 꺼 줘")
    assert [n["body"] for n in notes(store, air.PLUG_TITLE)] == [
        "지우가 공기청정기를 켜 달라고 했는데, 공기청정기 플러그가 연결돼 있지 않아요."]
    store.clock.advance(seconds=air.NOTICE_EVERY_SEC)
    await say(store, "공기청정기 켜 줘")
    assert len(notes(store, air.PLUG_TITLE)) == 2


async def test_purifier_question_during_supplies_check_is_not_a_supply_answer(store):
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    await go(store, "supplies_text", {"text": "내일 크레파스 가져가야 해"})
    assert store.state["supplies"]["step"] == "check"
    res = await say(store, "공기청정기 켜져 있어?")
    item = next(i for i in store.state["supplies"]["items"] if i["kind"] == "supply")
    assert item["status"] == "unknown" and says(res)[0].startswith(air.PURIFIER_UNKNOWN_LINE)


# ================================================================ 7) 부모·시뮬레이터 버튼, mock 토글 (20.6·20.7)
async def test_purifier_set_roles_and_not_connected(clock):
    store = make(clock)
    with pytest.raises(ValueError):
        await go(store, "purifier_set", {"on": True}, role="temi")
    with pytest.raises(ValueError):
        await go(store, "purifier_set", {"on": "yes"}, role="parent")
    off = make(clock, provider="off")
    with pytest.raises(ValueError, match="연결"):
        await go(off, "purifier_set", {"on": True}, role="parent")


async def test_set_plug_mock_auth_blocks_and_is_sim_only(store):
    with pytest.raises(ValueError):
        await go(store, "set_plug_mock", {"fail": "auth"}, role="parent")
    with pytest.raises(ValueError):
        await go(store, "set_plug_mock", {"fail": "boom"}, role="sim")
    await go(store, "set_plug_mock", {"fail": "auth"}, role="sim")
    p = pur(store)
    assert p["error_kind"] == "auth" and p["mock"]["fail"] == "auth"
    assert notes(store, air.PLUG_TITLE)[0]["body"].startswith("Tapo 계정 확인 필요")
    res = await say(store, "공기청정기 켜 줘")
    assert says(res) == [air.NOT_CONNECTED_LINE]
    await go(store, "set_plug_mock", {"fail": "none"}, role="sim")
    assert pur(store)["error_kind"] is None


async def test_set_plug_mock_needs_mock_provider(clock):
    with pytest.raises(ValueError):
        await go(make(clock, provider="off"), "set_plug_mock", {"fail": "none"}, role="sim")


def test_svc_plug_result_cannot_come_from_outside(clock):
    with pytest.raises(ValueError):
        check_external_cmd("sim", "svc_plug_result")
    store = make(clock)
    with TestClient(create_app(store=store, with_tick=False)) as client:
        r = client.post("/api/cmd", json={"role": "sim", "name": "svc_plug_result", "payload": {"want": "on", "ok": True, "on": True}})
    assert r.status_code == 400 and pur(store)["state"] == "unknown"


# ================================================================ 8) 소비 전력·상태 맞추기 (20.6)
async def test_no_power_warning_once_until_turned_on_again(store):
    store.plug.set_mock(power_w=0)
    await bad_twice(store)
    assert pur(store)["power_w"] == 0 and pur(store)["warning"] == "no_power"
    assert [n["body"] for n in notes(store, air.PLUG_TITLE)] == [air.NO_POWER_NOTE]
    await store.check_purifier_power()
    assert len(notes(store, air.PLUG_TITLE)) == 1                      # 한 번만
    await go(store, "purifier_set", {"on": False}, role="parent")
    await go(store, "purifier_set", {"on": True}, role="parent")
    await drain(store)
    assert len(notes(store, air.PLUG_TITLE)) == 2                      # 다시 켜면 다시 본다


async def test_enough_power_has_no_warning(store):
    await bad_twice(store)
    assert pur(store)["power_w"] == 30.0 and pur(store)["warning"] is None


async def test_poll_matches_real_state_changed_outside(store):
    await go(store, "purifier_set", {"on": True}, role="parent")
    store.plug.mock_on = False                                         # 누가 플러그 버튼을 눌렀다
    assert await store.plug_poll_once() is True
    await drain(store)
    assert pur(store)["state"] == "off" and pur(store)["by"] is None


async def test_poll_skips_when_provider_off(clock):
    store = make(clock, provider="off")
    assert await store.plug_poll_once() is False and store.plug.calls == 0


# ================================================================ 9) 계정 오류 막힘 (20.6)
async def test_auth_error_stops_auto_poll_parent_and_child(clock):
    # Arrange: 가짜 tapo — 첫 로그인에서 계정 오류
    fake = FakeTapo()
    fake.login_errors = ["Tapo(HASH_MISMATCH)"]
    store = make(clock, plug=PlugService(provider="tapo", ip=IP, username=USER, password=PASSWORD, client_factory=fake.factory))
    # Act
    await bad_twice(store)
    # Assert
    assert pur(store)["error_kind"] == "auth" and fake.logins == 1
    assert await store.plug_poll_once() is False
    await store.plug_loop()                                            # 바로 끝난다 (폴링 멈춤)
    store.clock.advance(minutes=5)
    await env(store)
    await env(store)
    with pytest.raises(ValueError, match="Tapo 계정"):
        await go(store, "purifier_set", {"on": True}, role="parent")
    res = await say(store, "공기청정기 켜 줘")
    await drain(store)
    assert says(res) == [air.NOT_CONNECTED_LINE]
    assert fake.logins == 1 and fake.ops == []                         # 더는 보내지 않는다
    auth_notes = [n for n in notes(store, air.PLUG_TITLE) if n["body"].startswith("Tapo 계정 확인 필요")]
    assert len(auth_notes) == 1


# ================================================================ 10) 리셋·비밀값
async def test_reset_keeps_room_air_but_clears_pending_line_and_window(store):
    await start_toy(store)
    await bad_twice(store)
    assert store.state["room_air"]["pending_line"] is not None
    store.state["room_air"]["window_asked_at"] = store.state["now_iso"]
    await store.reset("normal")
    ra = store.state["room_air"]
    assert ra["grade"] == "나쁨" and ra["purifier"]["state"] == "on" and ra["purifier"]["provider"] == "mock"
    assert ra["pending_line"] is None and ra["window_asked_at"] is None
    await go(store, "reset", {}, role="sim")
    assert store.state["room_air"]["purifier"]["state"] == "on"


async def test_secrets_never_in_state_events_eventlog_or_health(clock, tmp_path, monkeypatch):
    # Arrange: env 에 가짜 계정 값, 라이브러리 오류 글에도 계정 값이 들어 있다
    monkeypatch.setenv("TAPO_USERNAME", USER)
    monkeypatch.setenv("TAPO_PASSWORD", PASSWORD)
    monkeypatch.setenv("PLUG_PURIFIER_IP", IP)
    fake = FakeTapo()
    fake.login_errors = [f"Tapo(Other) {USER} {PASSWORD}", f"HASH_MISMATCH {USER}:{PASSWORD}"]
    service = PlugService(provider="tapo", client_factory=fake.factory)
    store = make(clock, plug=service, eventlog=EventLog(directory=tmp_path, enabled=True))
    # Act
    events = (await bad_twice(store)).events
    await go(store, "purifier_set", {"on": True}, role="parent")
    events += (await say(store, "공기청정기 켜 줘")).events
    with TestClient(create_app(store=store, with_tick=False)) as client:
        health = client.get("/api/health").text
        state_text = client.get("/api/state").text
    # Assert
    logs = "".join(p.read_text(encoding="utf-8") for p in tmp_path.glob("*.jsonl"))
    blob = json.dumps(store.state, ensure_ascii=False) + json.dumps(events, ensure_ascii=False) + logs + health + state_text
    assert logs and fake.logins == 2 and pur(store)["error_kind"] == "auth"
    assert USER not in blob and PASSWORD not in blob
    assert json.loads(health)["plug"] == {"provider": "tapo", "configured": True, "auth_blocked": True}


# ================================================================ 11) LLM (20.5)
async def _converse_result(store, text, result):
    now = store.clock.now()
    r1 = apply(store.state, "temi", "child_say", {"text": text}, now)
    req = next(x for x in r1.llm_requests if x["fn"] == "converse")
    return r1, apply(r1.state, "llm", req["then"], {"result": result, "ctx": req["ctx"]}, now)


async def test_llm_purifier_off_is_rechecked_by_server_rules(store):
    await bad_twice(store)
    text = "이제 공기청정기 그만 돌아가게 하자"
    _, r = await _converse_result(store, text, {"intent": "purifier", "purifier_on": False, "speech": "껐어!"})
    assert says(r) == [air.CHILD_KEEP_LINE] and r.svc_requests == []      # LLM 말("껐어!")이 아니라 서버 규칙


async def test_llm_purifier_on_requests_plug(store):
    _, r = await _converse_result(store, "공기 좀 깨끗하게 해 주는 거 돌려 줄 수 있어", {"intent": "purifier", "purifier_on": True,
                                                                                   "speech": "응!"})
    assert says(r) == [air.CHILD_ON_LINE] and r.svc_requests[0]["ctx"] == {"want": "on", "by": "child"}


@pytest.mark.parametrize("text", ["아까 공기청정기 켰어", "엄마가 공기청정기 켜래"])
async def test_llm_purifier_guarded_for_past_and_reported(store, text):
    _, r = await _converse_result(store, text, {"intent": "purifier", "purifier_on": True, "speech": "켤게!"})
    assert r.svc_requests == [] and pur(store)["pending"] is None


@pytest.mark.parametrize("text, on", [("공기청정기 끄지 마", False), ("공기청정기 절대 끄면 안 돼", False),
                                      ("공기청정기 켜지 마", True), ("공기청정기 켜면 안 돼", True)])
async def test_llm_purifier_negated_request_does_not_switch(store, text, on):
    # Arrange: 방 공기 보통, 부모가 켜 둠 — 규칙 명령은 이 말을 받지 않는다
    await env(store, NORMAL)
    await go(store, "purifier_set", {"on": True}, role="parent")
    assert air_intents.purifier_command(text) is None
    # Act: LLM 이 켜기·끄기로 잘못 읽었다
    _, r = await _converse_result(store, text, {"intent": "purifier", "purifier_on": on, "speech": "알겠어!"})
    # Assert: 켜고 끄지 않고 지금 상태만 답한다
    assert r.svc_requests == [] and r.state["room_air"]["purifier"]["pending"] is None
    assert says(r) == [air.PURIFIER_ON_LINE]


async def test_llm_purifier_without_direction_answers_state(store):
    _, r = await _converse_result(store, "그 바람 나오는 거 지금 돌아가나", {"intent": "purifier", "purifier_on": None, "speech": "응"})
    assert says(r) == [air.PURIFIER_UNKNOWN_LINE] and r.svc_requests == []


async def test_converse_context_has_room_air_summary(store):
    r1, _ = await _converse_result(store, "오늘 재밌는 일 있었어", {"intent": "chat", "speech": "그렇구나!"})
    assert next(x for x in r1.llm_requests if x["fn"] == "converse")["args"]["context"]["room_air"] is None
    await bad_twice(store)
    r1, _ = await _converse_result(store, "오늘 재밌는 일 있었어", {"intent": "chat", "speech": "그렇구나!"})
    ctx = next(x for x in r1.llm_requests if x["fn"] == "converse")["args"]["context"]
    # 방 온도·습도도 함께 (SPEC 20.15 — LLM 맥락에 방 온습도)
    assert ctx["room_air"] == {"grade": "나쁨", "pm25": 41.0, "purifier_on": True, "purifier_connected": True,
                               "temp": 23.4, "hum": 41.0}


async def test_mock_converse_returns_purifier_intent():
    out = await MockLLM().converse("공기청정기 꺼 줘", {"history": []})
    assert out["intent"] == "purifier" and out["purifier_on"] is False
    out = await MockLLM().converse("공기청정기 돌아가?", {"history": []})
    assert out["intent"] == "purifier" and out["purifier_on"] is None
    out = await MockLLM().converse("오늘 공룡 봤어", {"history": []})
    assert out["intent"] == "chat" and out["purifier_on"] is None


async def test_anthropic_converse_schema_and_prompt_have_purifier():
    seen = {}

    class Fake(AnthropicLLM):
        def __init__(self):
            pass

        async def _guarded(self, fn, run, fallback, keys):
            return await run()

        async def _emit(self, fn, system, content, schema, fast=False):
            seen.update(content=content, schema=schema)
            return {"intent": "purifier", "purifier_on": True, "speech": "응!"}

    ctx = {"history": [], "room_air": {"grade": "나쁨", "pm25": 41.0, "purifier_on": False, "purifier_connected": True}}
    await Fake().converse("공기 좀 깨끗하게 해 줘", ctx)
    props = seen["schema"]["properties"]
    assert "purifier" in props["intent"]["enum"] and props["purifier_on"]["type"] == ["boolean", "null"]
    assert "purifier_on" in seen["schema"]["required"]
    assert "intent=purifier" in seen["content"] and "서버가 켜고 끈다" in seen["content"]
    assert "'grade': '나쁨'" in seen["content"]


# ================================================================ 12) 상태 로그는 값마다가 아니라 첫 값·등급이 바뀔 때만 (리뷰 뒤 보강)
READING_STEP_SEC = 30            # D1 패널은 30초마다 1번 보낸다 (SPEC 20.2)


def reading_lines(store):
    return [x for x in store.state["log"] if x["kind"] == "air" and x["text"].startswith("방 공기 ")
            and "(초미세먼지" in x["text"]]


async def readings(store, values, count):
    for _ in range(count):
        store.clock.advance(seconds=READING_STEP_SEC)
        await env(store, values)


async def test_arrival_log_survives_many_same_grade_env_readings(store):
    # Arrange
    await arrive(store)
    # Act: 같은 '보통' 값이 30초마다 100분
    await readings(store, NORMAL, 200)
    # Assert: 귀가 줄이 밀려나지 않고, 값 줄은 첫 값 하나뿐
    kinds = [x["kind"] for x in store.state["log"]]
    assert "arrival" in kinds
    assert [x["text"] for x in reading_lines(store)] == ["방 공기 보통 (초미세먼지 20, 미세먼지 40)"]


async def test_env_reading_logs_when_grade_changes(store):
    # Arrange
    await env(store, NORMAL)
    # Act
    await readings(store, BAD, 1)
    # Assert
    texts = [x["text"] for x in reading_lines(store)]
    assert len(texts) == 2 and texts[-1].startswith("방 공기 나쁨 (초미세먼지 41")


async def test_env_reading_log_is_limited_when_grade_hovers_at_boundary(store):
    # Arrange
    await env(store, NORMAL)
    # Act: '보통'과 '나쁨'을 30초마다 번갈아 20분
    for i in range(40):
        await readings(store, BAD if i % 2 == 0 else NORMAL, 1)
    # Assert: 첫 값 + 5분에 한 번까지
    limit = 1 + (40 * READING_STEP_SEC) // air.READING_LOG_GAP_SEC
    assert 2 <= len(reading_lines(store)) <= limit


async def test_first_reading_after_stale_is_logged_again(store):
    # Arrange
    await env(store, NORMAL)
    await tick(store, seconds=air.STALE_SEC + 1)
    before = len(reading_lines(store))
    # Act
    await env(store, NORMAL)
    # Assert
    assert len(reading_lines(store)) == before + 1


# ================================================================ 13) 플러그 없을 때 부모 알림은 화면이 바빠도 30분에 1번 (리뷰 뒤 보강)
async def test_provider_off_parent_note_once_per_30_min_even_while_screen_busy(clock):
    # Arrange: 플러그 없음, 퀘스트 중(화면이 바빠 말을 미루고 10분 뒤 버린다)
    store = make(clock, provider="off")
    await start_toy(store)
    note_times = []
    # Act: 나쁨이 30초마다 40분
    for _ in range(80):
        store.clock.advance(seconds=READING_STEP_SEC)
        await env(store)
        await tick(store)
        if len(notes(store, air.NOTE_TITLE)) > len(note_times):
            note_times.append(store.clock.now())
    # Assert
    assert store.state["phase"] == "quest_running"
    assert len(note_times) == 2
    assert (note_times[1] - note_times[0]).total_seconds() >= air.AIR_NOTE_EVERY_SEC


# ================================================================ 14) 미룬 말은 말할 때 다시 본다 (리뷰 뒤 보강)
async def start_game_and_defer(store):
    await say(store, "가위바위보 하자")
    await bad_twice(store)
    assert store.state["room_air"]["pending_line"] is not None


async def end_game_and_tick(store):
    await say(store, "그만")
    assert store.state["game"] is None
    return await tick(store, seconds=1)


async def test_deferred_line_dropped_when_air_turns_good_before_screen_frees(store):
    # Arrange
    await start_game_and_defer(store)
    await readings(store, GOOD, 2)
    # Act
    res = await end_game_and_tick(store)
    # Assert
    assert not says(res) and store.state["room_air"]["pending_line"] is None
    assert store.state["room_air"]["window_asked_at"] is None
    assert any("상황이 바뀌어서" in x["text"] for x in store.state["log"])


async def test_deferred_line_dropped_when_parent_turns_purifier_off(store):
    # Arrange
    await start_game_and_defer(store)
    await go(store, "purifier_set", {"on": False}, role="parent")
    await drain(store)
    assert pur(store)["state"] == "off" and store.state["room_air"]["pending_line"] is None
    # Act
    res = await end_game_and_tick(store)
    thanks = await say(store, "닫았어")
    # Assert: "켤게" 말도, 창문 질문도 없었으니 "닫았어"에 고맙다고 하지 않는다
    assert not says(res) and store.state["room_air"]["window_asked_at"] is None
    assert air.WINDOW_THANKS_LINE not in says(thanks)


async def test_deferred_line_after_plug_failure_leaves_out_purifier_words(store):
    # Arrange: 플러그가 답하지 않아 켜지지 않았다
    store.plug.set_mock(fail="unreachable")
    await start_game_and_defer(store)
    assert pur(store)["state"] == "unknown" and pur(store)["error_kind"] == "unreachable"
    # Act
    res = await end_game_and_tick(store)
    # Assert: 켰다고 하지 않고 창문만 부탁한다
    assert says(res) == [air.LINE_NO_PURIFIER]


# ================================================================ 15) 사람이 끈 것은 공기가 나쁜 동안 자동으로 다시 켜지 않는다 (리뷰 뒤 보강)
def on_notes(store):
    return [n for n in notes(store, air.NOTE_TITLE) if n["body"].endswith("공기청정기를 켰어요.")]


async def test_parent_off_while_bad_is_not_reversed_by_more_bad_readings(store):
    # Arrange: 자동으로 켜졌다
    await bad_twice(store)
    # Act: 부모가 끄고, 나쁜 값이 30초마다 5분 더 온다
    await go(store, "purifier_set", {"on": False}, role="parent")
    await readings(store, BAD, 10)
    await drain(store)
    # Assert
    p = pur(store)
    assert p["state"] == "off" and p["by"] == "parent" and p["auto_hold"] and store.plug.mock_on is False
    assert len(on_notes(store)) == 1


async def test_plug_button_off_seen_by_poll_is_not_reversed(store):
    # Arrange: 자동으로 켜졌고, 누가 플러그 버튼으로 껐다
    await bad_twice(store)
    store.plug.mock_on = False
    await store.plug_poll_once()
    assert pur(store)["state"] == "off" and pur(store)["by"] is None
    # Act
    await readings(store, BAD, 4)
    await drain(store)
    # Assert
    assert pur(store)["state"] == "off" and store.plug.mock_on is False and len(on_notes(store)) == 1


async def test_auto_on_works_again_after_air_recovers(store):
    # Arrange: 부모가 끈 뒤 '보통' 값이 왔다
    await bad_twice(store)
    await go(store, "purifier_set", {"on": False}, role="parent")
    await readings(store, NORMAL, 1)
    assert pur(store)["auto_hold"] is None
    # Act: 다시 나쁨 연속 2번
    await readings(store, BAD, 2)
    await drain(store)
    # Assert
    assert pur(store)["state"] == "on" and pur(store)["by"] == "auto" and len(on_notes(store)) == 2


async def test_startup_poll_off_does_not_hold_auto_on(store):
    # Arrange: 서버를 켜고 처음 읽은 실제 상태가 꺼짐 (unknown → off)
    assert await store.plug_poll_once() is True
    assert pur(store)["state"] == "off" and pur(store)["auto_hold"] is None
    # Act
    await bad_twice(store)
    # Assert
    assert pur(store)["state"] == "on" and pur(store)["by"] == "auto"


async def test_turning_on_clears_hold(store):
    # Arrange
    await bad_twice(store)
    await go(store, "purifier_set", {"on": False}, role="parent")
    assert pur(store)["auto_hold"]
    # Act
    await go(store, "purifier_set", {"on": True}, role="parent")
    # Assert
    assert pur(store)["state"] == "on" and pur(store)["auto_hold"] is None


# ================================================================ 16) 아주 큰 정수는 400 (리뷰 뒤 보강)
HUGE = 10 ** 400


def test_env_reading_rejects_huge_integer_with_400(clock):
    # Arrange
    store = make(clock)
    with TestClient(create_app(store=store, with_tick=False)) as client:
        # Act
        dev = client.post("/api/device/env", json={"pm25": HUGE, "pm10": 10}, headers=TOKEN)
        cmd = client.post("/api/cmd", json={"role": "sim", "name": "env_reading", "payload": {"pm25": 10, "pm10": -HUGE}})
    # Assert
    assert dev.status_code == 400 and cmd.status_code == 400
    assert store.state["room_air"]["status"] == "off"


def test_set_plug_mock_rejects_huge_power_w(clock):
    store = make(clock)
    with TestClient(create_app(store=store, with_tick=False)) as client:
        r = client.post("/api/cmd", json={"role": "sim", "name": "set_plug_mock", "payload": {"power_w": HUGE}})
    assert r.status_code == 400 and "power_w" in r.json()["detail"]


def test_overflow_anywhere_in_a_cmd_is_a_400_not_a_500(clock):
    # Arrange: 충격 세기 g 처럼 float() 로 바꾸는 곳도 넘치지 않고 잘못된 요청이 된다
    store = make(clock)
    with TestClient(create_app(store=store, with_tick=False)) as client:
        # Act
        r = client.post("/api/device/impact", json={"g": HUGE}, headers=TOKEN)
    # Assert
    assert r.status_code == 400 and "너무 커요" in r.json()["detail"]
