"""SPEC 20.15 방 온습도 행동 (2026-12-18 사용자 결정, 팀 확정 전 반영안) — 주방 D1 SHT31 값 room_air.temp·hum (3초마다).

1) 말로 묻기: "방 몇 도야?"·"방 온도 알려줘"·"방 습해?"·"방 건조해?"·"습도 몇이야?" → 규칙 대답("지금 방은 23도, 습도 23%야. 조금 건조해."),
   값이 없으면 센서가 연결 안 됐다고. LLM 맥락(room_air)에 temp·hum.
2) 건조(습도 < 30%) → "방이 건조해. 물 한 컵 마시자!" + 부모 알림(가습기)
3) 더움(≥ 28℃) → "덥다! 물 마시고 시원하게 있자", 추움(≤ 18℃) → "쌀쌀해, 겉옷 입자" + 부모 알림
4) 눅눅(습도 ≥ 70%)이고 바깥 공기가 좋음·보통 → "방이 눅눅해. 창문 열고 환기할까?" — 바깥이 나쁘거나 모르면 말하지 않는다
규칙: 조건이 60초 넘게 이어져야(값 하나로는 안 함), 종류마다 1시간에 한 번(CLIMATE_EVERY_SEC), 화면이 바쁘면 방 공기 이야기처럼 미룸,
안전 상황(주방 안전문 등) 중에는 말하지 않음. 기준은 env CLIMATE_DRY_HUM·CLIMATE_HUMID_HUM·CLIMATE_HOT_C·CLIMATE_COLD_C.
"""
import json
import pytest

from app import climate as clim
from app.eventlog import EventLog, env_log_key
from app.llm import MockLLM
from app.main import Store
from app.plug import PlugService
from tests.conftest import arrive, go, start_toy

STEP = 3                                         # D1 이 보내는 간격 (SPEC 20.12)
PM_OK = {"device_id": "kitchen-d1", "pm25": 8.0, "pm10": 20.0}
DRY = {**PM_OK, "temp": 23.0, "hum": 23.0}
HUMID = {**PM_OK, "temp": 24.0, "hum": 75.0}
HOT = {**PM_OK, "temp": 29.0, "hum": 45.0}
COLD = {**PM_OK, "temp": 17.0, "hum": 45.0}
FINE = {**PM_OK, "temp": 23.0, "hum": 45.0}
OUTDOOR = {"now": {"temp": 5.9, "feels": 3.1, "code": 1, "text": "맑음", "precip_mm": 0.0, "wind_kmh": 3.0},
           "today": {"max": 9.0, "min": 1.0, "pop": 0, "code": 1, "text": "맑음"},
           "tomorrow": {"max": 9.0, "min": 1.0, "pop": 0, "code": 1, "text": "맑음"}}


def make(clock, **kw):
    return Store(llm=MockLLM(), clock=clock, scenario="normal", plug=PlugService(provider="off"), **kw)


@pytest.fixture
def store(clock):
    return make(clock)


async def env(store, values):
    return await go(store, "env_reading", dict(values), role="sim")


async def feed(store, values, seconds, step=STEP):
    """0초부터 seconds 초까지 step 초마다 값을 보낸다. 모든 결과의 말을 모아 돌려준다."""
    out = []
    for i in range(seconds // step + 1):
        if i:
            store.clock.advance(seconds=step)
        out.append(await env(store, values))
    return out


async def tick(store, seconds=0):
    if seconds:
        store.clock.advance(seconds=seconds)
    return await go(store, "tick", {}, role="system")


async def outdoor(store, grade):
    await go(store, "svc_weather_update", {"data": {**OUTDOOR, "air": {"pm10": 30.0, "pm25": 15.0, "grade": grade}}}, role="system")


def says(res):
    return [e["text"] for e in res.events if e.get("kind") == "say"]


def all_says(results):
    return [t for r in results for t in says(r)]


async def free(store):
    """아이가 집에 있고 화면이 빈 때 — 귀가 맞이 뒤 할 일을 다 끝냄(미션 클리어, 대답 기다리는 질문·제안 없음)."""
    await arrive(store)
    await go(store, "robot_arrived", {"location": "entrance"})
    for q in ("q_toy", "q_book"):
        await go(store, "parent_override", {"quest_id": q, "status": "done"}, role="parent")
    assert store.state["phase"] == "mission_clear" and store.state["dialog"]["pending_offer"] is None


def notes(store):
    return [n for n in store.state["parent"]["notifications"] if n["title"] == clim.NOTE_TITLE]


def climate(store):
    return store.state["room_air"]["climate"]


# ================================================================ 1) 말로 묻기
@pytest.mark.parametrize("text, kind", [
    ("방 몇 도야?", "temp"), ("방 온도 알려줘", "temp"), ("방 습해?", "hum"), ("방 건조해?", "hum"), ("습도 몇이야?", "hum"),
    ("방 온습도 알려줘", "both"), ("여기 습도 어때", "hum"), ("내방 추워?", "temp"),
    ("몇 도야?", None), ("오늘 추워?", None), ("밖에 몇 도야", None), ("방금 몇 도였어?", None), ("방 공기 어때?", None),
    ("가방 무거워", None), ("습도", None), ("몇 도 돌 수 있어?", None),
    # '안'·'안녕'·'안산'은 방 낱말이 아니고, 집 밖·오가는 길은 바깥이다
    ("오늘 안 추워?", None), ("안녕, 오늘 추워?", None), ("안 추워?", None), ("안산은 몇 도야?", None), ("나 안 추워", None),
    ("집밖은 몇 도야?", None), ("엄마 집에 오는 길 추워?", None), ("집에 갈 때 추워?", None),
    ("방 안 더워?", "temp"), ("집 안은 몇 도야?", "temp"),
    # 준비물을 알려 주는 말은 질문이 아니다
    ("집에서 따뜻한 물 가져오래", None), ("안에 입을 따뜻한 옷 가져오래", None), ("안 추운 겉옷이랑 크레파스 가져가야 돼", None),
    ("실내화랑 따뜻한 옷 가져가야 돼", None), ("집에서 온도계 가져오래", None), ("집에서 따뜻한 물", None),
])
def test_question_kind(text, kind):
    assert clim.question(text) == kind


@pytest.mark.parametrize("ra, kind, line", [
    ({"status": "ok", "temp": 23.4, "hum": 23.0}, "hum", "지금 방은 23도, 습도 23%야. 조금 건조해."),
    ({"status": "ok", "temp": 23.4, "hum": 45.0}, "hum", "지금 방은 23도, 습도 45%야. 딱 알맞아."),
    ({"status": "ok", "temp": 29.0, "hum": 75.0}, "both", "지금 방은 29도, 습도 75%야. 조금 더워. 조금 눅눅해."),
    ({"status": "ok", "temp": 17.6, "hum": None}, "temp", "지금 방은 18도야. 조금 쌀쌀해."),
    # 물은 쪽은 괜찮아도 같이 말한 다른 쪽이 벗어났으면 "딱 알맞아"라고 하지 않는다
    ({"status": "ok", "temp": 23.0, "hum": 23.0}, "temp", "지금 방은 23도, 습도 23%야. 조금 건조해."),
    ({"status": "ok", "temp": 23.0, "hum": 75.0}, "temp", "지금 방은 23도, 습도 75%야. 조금 눅눅해."),
    ({"status": "ok", "temp": 29.0, "hum": 45.0}, "hum", "지금 방은 29도, 습도 45%야. 조금 더워."),
    ({"status": "ok", "temp": 23.0, "hum": 45.0}, "both", "지금 방은 23도, 습도 45%야. 딱 알맞아."),
    ({"status": "ok", "temp": None, "hum": 72.0}, "temp", "지금 방 습도는 72%야."),
    ({"status": "stale", "temp": 23.0, "hum": 40.0}, "temp", clim.UNKNOWN_LINE),
    ({"status": "off", "temp": None, "hum": None}, "both", clim.UNKNOWN_LINE),
])
def test_answer_line(ra, kind, line):
    assert clim.answer_line(ra, kind, clim.DEFAULTS) == line


async def test_voice_question_answers_from_room_sensor(store):
    await arrive(store)
    await env(store, DRY)
    res = await go(store, "child_say", {"text": "방 몇 도야?"})
    assert says(res)[0].startswith("지금 방은 23도, 습도 23%야. 조금 건조해.") and res.llm_requests == []


@pytest.mark.parametrize("text", ["오늘 안 추워?", "안녕, 오늘 추워?", "집밖은 몇 도야?"])
async def test_outdoor_questions_get_the_weather_not_the_room(store, text):
    await arrive(store)
    await outdoor(store, "좋음")
    await env(store, FINE)
    res = await go(store, "child_say", {"text": text})
    assert says(res) and not says(res)[0].startswith("지금 방은")


async def test_supplies_with_warm_words_are_written_down(store):
    # Arrange: "내일 학교에 뭐 가져가?" 대답을 기다리는 중
    await go(store, "child_detected", role="sim")
    await go(store, "set_mood", {"mood": "good"})
    await env(store, FINE)
    assert store.state["supplies"]["step"] == "ask"
    # Act
    await go(store, "child_say", {"text": "집에서 따뜻한 물 가져오래"})
    # Assert
    assert store.state["supplies"]["step"] == "listen" and store.state["supplies"]["transcript"] == "집에서 따뜻한 물 가져오래"


async def test_voice_question_without_sensor_says_not_connected(store):
    await arrive(store)
    res = await go(store, "child_say", {"text": "습도 몇이야?"})
    assert says(res)[0].startswith(clim.UNKNOWN_LINE) and res.llm_requests == []


async def test_room_question_at_greeting_does_not_become_a_mood(store):
    await go(store, "child_detected", role="sim")
    await env(store, FINE)
    res = await go(store, "child_say", {"text": "방 습해"})
    assert store.state["phase"] == "greeting" and says(res)[0].startswith("지금 방은 23도, 습도 45%야.")


async def test_converse_context_has_room_temp_and_humidity(store):
    await arrive(store)
    await env(store, FINE)
    r = await store.dispatch("temi", "child_say", {"text": "오늘 재밌는 일 있었어"}, wait_llm=False)
    ctx = next(x for x in r.llm_requests if x["fn"] == "converse")["args"]["context"]
    assert ctx["room_air"]["temp"] == 23.0 and ctx["room_air"]["hum"] == 45.0


# ================================================================ 2) 건조 — 60초, 1시간에 한 번, 부모 알림
async def test_dry_room_speaks_after_sixty_seconds_once(store):
    # Arrange: 고르기 화면(말해도 되는 화면)
    await free(store)
    # Act: 3초마다 건조 57초 → 아직, 60초 값에서 말한다
    early = await feed(store, DRY, 57)
    assert all_says(early) == [] and notes(store) == []
    store.clock.advance(seconds=STEP)
    res = await env(store, DRY)
    # Assert
    assert says(res) == [clim.LINES["dry"]] and store.state["dialog"]["listening"] is True
    n = notes(store)
    assert len(n) == 1 and "가습기" in n[0]["body"] and "23%" in n[0]["body"]
    # 계속 건조해도 1시간 안에는 다시 말하지 않는다
    later = await feed(store, DRY, 600, step=30)
    assert all_says(later) == [] and len(notes(store)) == 1


async def test_dry_repeats_after_an_hour(store):
    await free(store)
    await feed(store, DRY, 60)
    store.clock.advance(seconds=3600)
    await env(store, DRY)                                  # 한 시간 넘게 지난 값 — 이어진 시간을 다시 센다
    again = await feed(store, DRY, 60)
    assert all_says(again) == [clim.LINES["dry"]] and len(notes(store)) == 2


async def test_one_noisy_reading_does_not_speak(store):
    await free(store)
    await env(store, DRY)
    res = await feed(store, FINE, 90)
    assert all_says(res) == [] and climate(store)["since"]["dry"] is None


async def test_gap_in_readings_restarts_the_hold(store):
    await free(store)
    await env(store, DRY)
    store.clock.advance(seconds=6 * 60)                    # 센서가 6분 끊겼다 다시 옴
    res = await env(store, DRY)
    assert says(res) == [] and climate(store)["streak"]["dry"] == 1


async def test_sim_readings_need_two_in_a_row(store):
    await free(store)
    r1 = await env(store, {**DRY, "device_id": "sim"})
    r2 = await env(store, {**DRY, "device_id": "sim"})
    assert says(r1) == [] and says(r2) == [clim.LINES["dry"]]


# ================================================================ 3) 더움·추움
@pytest.mark.parametrize("values, kind, word", [(HOT, "hot", "29도로 높아요"), (COLD, "cold", "17도로 낮아요")])
async def test_hot_and_cold(store, values, kind, word):
    await free(store)
    res = await feed(store, values, 60)
    assert all_says(res) == [clim.LINES[kind]]
    assert len(notes(store)) == 1 and word in notes(store)[0]["body"]


async def test_two_kinds_at_once_are_one_sentence(store):
    await free(store)
    res = await feed(store, {**PM_OK, "temp": 29.0, "hum": 20.0}, 60)
    assert all_says(res) == [clim.LINES["hot"] + " " + clim.LINES["dry"]] and len(notes(store)) == 2


async def test_env_thresholds(store, monkeypatch):
    monkeypatch.setenv("CLIMATE_HOT_C", "25")
    monkeypatch.setenv("CLIMATE_DRY_HUM", "50")
    await free(store)
    res = await feed(store, FINE, 60)                       # 23도·45% → 기본으론 괜찮지만 건조 기준 50%면 건조
    assert all_says(res) == [clim.LINES["dry"]]


@pytest.mark.parametrize("env", [{"CLIMATE_DRY_HUM": "80"}, {"CLIMATE_COLD_C": "30"}, {"CLIMATE_HOT_C": "abc"}])
def test_bad_threshold_env_falls_back(monkeypatch, env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    lim = clim.limits()
    assert (lim.dry_hum, lim.humid_hum, lim.hot_c, lim.cold_c) == (30.0, 70.0, 28.0, 18.0)


def test_every_sec_env(monkeypatch):
    monkeypatch.setenv("CLIMATE_EVERY_SEC", "600")
    assert clim.limits().every_sec == 600


# ================================================================ 4) 눅눅 — 바깥 공기가 괜찮을 때만
@pytest.mark.parametrize("grade, spoken", [("좋음", True), ("보통", True), ("나쁨", False), ("매우 나쁨", False), (None, False)])
async def test_humid_needs_ok_outdoor_air(store, grade, spoken):
    await free(store)
    if grade:
        await outdoor(store, grade)
    res = await feed(store, HUMID, 60)
    assert all_says(res) == ([clim.LINES["humid"]] if spoken else [])
    assert notes(store) == []                              # 눅눅함은 Temi 말만


async def test_humid_not_when_room_air_is_bad(store):
    await free(store)
    await outdoor(store, "좋음")
    res = await feed(store, {**HUMID, "pm25": 60.0, "pm10": 90.0}, 60)
    assert clim.LINES["humid"] not in " ".join(all_says(res))


async def test_humid_waits_after_asking_to_close_the_window(clock):
    """방 공기가 나빠 "창문 닫아 줄래?"라고 했으면 공기가 나아져도 곧바로 "창문 열고 환기할까?"라고 하지 않는다."""
    store = Store(llm=MockLLM(), clock=clock, scenario="normal", plug=PlugService(provider="mock"))
    await free(store)
    await outdoor(store, "좋음")
    bad = await feed(store, {**HUMID, "pm25": 60.0, "pm10": 90.0}, 12)
    assert "닫아 줄래?" in " ".join(all_says(bad))
    store.clock.advance(seconds=STEP)
    res = await feed(store, {**HUMID, "pm25": 20.0, "pm10": 40.0}, 120)
    assert clim.LINES["humid"] not in all_says(res)


@pytest.mark.parametrize("ra, ok", [
    ({"grade": "보통", "purifier": {"state": "off"}}, True),
    ({"grade": "보통", "purifier": {"state": "on"}}, False),
    ({"grade": "보통", "purifier": {"state": "off", "pending": "on"}}, False),
    ({"grade": "보통", "pending_line": {"text": "공기청정기 켤게!"}}, False),
    ({"grade": "나쁨"}, False),
])
def test_humid_line_never_contradicts_the_purifier(clock, ra, ok):
    assert clim._humid_ok(ra, True, clock.now()) is ok


# ================================================================ 5) 미루기·안전 상황
async def test_busy_screen_defers_then_speaks_when_free(store):
    # Arrange: 장난감 구조대 중 (말하지 않는 화면)
    await start_toy(store)
    res = await feed(store, DRY, 60)
    assert all_says(res) == [] and climate(store)["pending"]["kinds"] == ["dry"]
    assert len(notes(store)) == 1                           # 부모 알림은 미루지 않는다
    # Act: 퀘스트를 보류해 고르기 화면으로
    await go(store, "parent_override", {"quest_id": "q_toy", "status": "hold"}, role="parent")
    res = await tick(store, 10)
    # Assert
    assert says(res) == [clim.LINES["dry"]] and climate(store)["pending"] is None


async def test_deferred_line_dropped_after_ten_minutes(store):
    await start_toy(store)
    await feed(store, DRY, 60)
    await tick(store, clim.PENDING_MAX_SEC + 1)
    assert climate(store)["pending"] is None
    assert any("10분 안에 못 해서 버림" in l["text"] for l in store.state["log"])


async def test_dropped_line_is_not_queued_again_right_away(store):
    # 버린 뒤 다음 값이 곧바로 또 미루면 '미룸·버림'이 기록을 채운다 — 1시간에 한 번만
    await start_toy(store)
    for _ in range(60):
        store.clock.advance(seconds=60)
        await env(store, DRY)
        await tick(store)
    lines = [l for l in store.state["log"] if "온습도 이야기" in l["text"]]
    assert len(lines) == 2 and climate(store)["pending"] is None


async def test_idle_keeps_one_pending_line_until_the_child_comes(store):
    # Arrange: 아이가 없는 건조한 방 3시간
    for _ in range(180):
        store.clock.advance(seconds=60)
        await env(store, DRY)
        await tick(store)
    lines = [l["text"] for l in store.state["log"] if "온습도 이야기" in l["text"]]
    assert len(lines) == 1 and "아이가 아직 집에 없어서" in lines[0] and climate(store)["pending"]["kinds"] == ["dry"]
    # Act: 아이가 와서 화면이 비면
    await free(store)
    res = await tick(store, 1)
    # Assert
    assert says(res) == [clim.LINES["dry"]]


async def test_deferred_line_dropped_when_no_longer_true(store):
    await start_toy(store)
    await feed(store, DRY, 60)
    await env(store, FINE)
    await go(store, "parent_override", {"quest_id": "q_toy", "status": "hold"}, role="parent")
    res = await tick(store, 10)
    assert says(res) == [] and climate(store)["pending"] is None


async def test_never_during_kitchen_danger(store):
    await free(store)
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    res = await feed(store, HOT, 60)
    assert clim.LINES["hot"] not in " ".join(all_says(res))
    assert climate(store)["pending"]["kinds"] == ["hot"]


async def test_not_right_after_room_air_talk(store):
    # 미세먼지 이야기를 막 했으면 10초 뒤에
    await free(store)
    await feed(store, DRY, 57)
    store.state["room_air"]["announce_at"] = store.clock.now().isoformat()
    store.clock.advance(seconds=STEP)
    res = await env(store, DRY)
    assert says(res) == [] and climate(store)["pending"]["kinds"] == ["dry"]
    res = await tick(store, clim.AFTER_AIR_SEC)
    assert says(res) == [clim.LINES["dry"]]


async def test_idle_without_child_only_notifies_parent(store):
    # 아이가 아직 없다(대기) — 물 마시자는 말은 미루고(10분 안에 아이가 오면 그때), 부모 알림은 보낸다
    res = await feed(store, DRY, 60)
    assert all_says(res) == [] and climate(store)["pending"]["kinds"] == ["dry"] and len(notes(store)) == 1
    assert "Temi가" not in notes(store)[0]["body"]          # 말하지 않았으니 아이에게 말했다고 쓰지 않는다


async def test_reset_keeps_said_times_but_drops_pending(store):
    await start_toy(store)
    await feed(store, DRY, 60)
    said_before = climate(store)["said_at"]
    await store.reset("normal")
    assert climate(store)["pending"] is None and climate(store)["note_at"]["dry"] is not None
    assert climate(store)["said_at"] == said_before


# ================================================================ 6) 진단 기록 솎기 (SPEC 20.12)
async def test_climate_talk_line_is_kept_in_event_log(clock, tmp_path):
    store = make(clock, eventlog=EventLog(directory=tmp_path, enabled=True))
    await free(store)
    await feed(store, DRY, 60)
    lines = [json.loads(x) for f in tmp_path.glob("*.jsonl") for x in f.read_text(encoding="utf-8").splitlines()]
    env_lines = [x for x in lines if x.get("cmd") == "env_reading"]
    assert any(x.get("says") == [clim.LINES["dry"]] for x in env_lines)    # 말한 값은 60초 솎기와 상관없이 남는다
    assert len(env_lines) <= 3


def test_env_log_key_sees_deferred_climate_talk():
    base = {"room_air": {"status": "ok", "grade": "좋음", "purifier": {}, "climate": clim.initial()}}
    later = {"room_air": {**base["room_air"], "climate": {**clim.initial(), "pending": {"kinds": ["dry"], "at": "2026-11-02T16:01:00+09:00"}}}}
    assert env_log_key(base, None) != env_log_key(later, None)
