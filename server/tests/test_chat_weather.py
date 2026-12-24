"""SPEC 14 일상 대화·날씨: 날씨 질문 판별·템플릿·오래된 값 다시 가져오기·실패·미세먼지 등급·converse 맥락·준비물 우산·
시각/날짜/엄마 오는 시각·mock 놀이. 날씨는 mock 공급자(네트워크 없음)."""
from datetime import datetime

import pytest

from app import intents, wording
from app.clock import KST
from app.llm import MockLLM
from app.main import Store, check_external_cmd
from app.state import _converse_context, apply
from app.weather import MOCK_DATA, WeatherService, air_grade, parse_open_meteo, wmo_text
from tests.conftest import arrive, events_of, go, start_book


def says(res):
    return [e["text"] for e in events_of(res, "say")]


async def say(store, text):
    return await go(store, "child_say", {"text": text})


def make(clock, provider="mock"):
    return Store(llm=MockLLM(), clock=clock, scenario="normal", weather=WeatherService(provider=provider, place="안산"))


# ---------------------------------------------------------------- 질문 판별 (규칙)
@pytest.mark.parametrize("text, when, topic", [
    ("오늘 날씨 어때?", "today", "weather"),
    ("날씨 어때", "now", "weather"),
    ("내일 날씨는", "tomorrow", "weather"),
    ("내일 우산 가져가야 돼?", "tomorrow", "rain"),
    ("내일 비 와?", "tomorrow", "rain"),
    ("내일 비 와", "tomorrow", "rain"),            # 음성 인식이 '?'를 빼도 때 낱말 + 말끝이면 질문
    ("비 와?", "now", "rain"),
    ("오늘 비 올까", "today", "rain"),
    ("밖에 추워?", "now", "temp"),
    ("밖에 추워", "now", "temp"),
    ("몇 도야?", "now", "temp"),
    ("미세먼지 어때?", "now", "air"),
    ("마스크 써야 돼?", "now", "air"),
    ("뭐 입어야 돼?", "now", "clothes"),
    ("패딩 입어야 돼?", "now", "clothes"),
    ("눈 와?", "now", "weather"),
])
def test_weather_question_reads_questions(text, when, topic):
    assert intents.weather_question(text) == {"when": when, "topic": topic}, text


@pytest.mark.parametrize("text", [
    "비 오는 그림 그렸어", "어제 눈 왔어", "눈사람 만들었어", "비 오는 날 좋아", "비 오는 이야기 해 줘", "비 맞았어",
    "우산 챙겼어", "나 추워", "더워", "날씨 좋다", "공기놀이 하자", "비행기 와?", "나비 와?", "눈이 아파", "눈 감아 봐",
    "모레 비 와?", "엄마 언제 와?", "지금 몇 시야?", "구름빵", "하늘로 둥실 떠올랐어",
    "우산 어디 있어?", "마스크 찾아 줘", "몇 도 돌 수 있어?", "엄마 우산 가져갔어?",
])
def test_weather_question_ignores_stories_and_other_talk(text):
    assert intents.weather_question(text) is None, text


@pytest.mark.parametrize("text, kind", [
    ("지금 몇 시야?", "time"), ("몇 시야", "time"), ("지금 시간 알려 줘", "time"),
    ("오늘 며칠이야?", "date"), ("무슨 요일이야", "date"), ("내일 무슨 요일이야", "date"), ("오늘 날짜 알려 줘", "date"),
    ("엄마 언제 와?", "eta"), ("엄마 몇 시에 와", "eta"), ("아빠 언제 와", "eta"), ("엄마는 언제 오는데", "eta"),
])
def test_time_question(text, kind):
    assert intents.time_question(text) == kind, text


@pytest.mark.parametrize("text", ["엄마 언제 왔어?", "몇 시간 남았어?", "어제 몇 시에 잤어?", "나 몇 시에 자야 돼?", "며칠 남았어", "오늘 날씨 어때?"])
def test_time_question_ignores(text):
    assert intents.time_question(text) is None, text


# ---------------------------------------------------------------- 날씨 데이터 (공급자·파서)
def test_wmo_text_and_air_grade():
    assert [wmo_text(c) for c in (0, 1, 2, 3, 45, 53, 63, 75, 81, 86, 96, 42)] == \
        ["맑음", "대체로 맑음", "구름 조금", "흐림", "안개", "이슬비", "비", "눈", "소나기", "눈", "천둥번개", "날씨"]
    assert air_grade(20, 10) == "좋음"
    assert air_grade(49.8, 39.3) == "나쁨"            # PM2.5 39 → 나쁨이 PM10 보통보다 나쁨
    assert air_grade(81, None) == "나쁨"
    assert air_grade(None, 76) == "매우 나쁨"
    assert air_grade(30, 15) == "좋음" and air_grade(31, 15) == "보통"
    assert air_grade(None, None) is None


def test_parse_open_meteo_shape():
    forecast = {"current": {"time": "2026-11-11T16:30", "temperature_2m": 5.9, "apparent_temperature": 3.1, "precipitation": 0.0,
                            "weather_code": 1, "wind_speed_10m": 10.5},
                "daily": {"time": ["2026-11-11", "2026-11-12"], "weather_code": [1, 61], "temperature_2m_max": [14.8, 16.0],
                          "temperature_2m_min": [5.5, 7.0], "precipitation_probability_max": [0, 70]}}
    air = {"current": {"time": "2026-11-11T16:00", "pm10": 49.8, "pm2_5": 39.3}}
    w = parse_open_meteo(forecast, air)
    assert w["now"] == {"temp": 5.9, "feels": 3.1, "code": 1, "text": "대체로 맑음", "precip_mm": 0.0, "wind_kmh": 10.5}
    assert w["today"] == {"max": 14.8, "min": 5.5, "pop": 0, "code": 1, "text": "대체로 맑음"}
    assert w["tomorrow"]["text"] == "비" and w["tomorrow"]["pop"] == 70
    assert w["air"] == {"pm10": 49.8, "pm25": 39.3, "grade": "나쁨"}
    assert parse_open_meteo(forecast, None)["air"] is None       # 미세먼지 실패해도 날씨는 쓴다
    with pytest.raises(ValueError):
        parse_open_meteo({"current": {}}, None)


def test_weather_service_rounds_coordinates(monkeypatch):
    monkeypatch.setenv("WEATHER_LAT", "37.30123")
    monkeypatch.setenv("WEATHER_LON", "126.84567")
    w = WeatherService(provider="open-meteo")
    assert (w.lat, w.lon) == (37.3, 126.85)                     # 도시 단위(소수 둘째 자리)만
    assert WeatherService(provider="이상한값").provider == "open-meteo"


# ---------------------------------------------------------------- 템플릿 (SPEC 14.3)
def test_weather_templates():
    w = dict(MOCK_DATA, place="안산")
    am = datetime(2026, 11, 11, 10, 0, tzinfo=KST)
    assert wording.weather_answer(w, {"when": "now", "topic": "weather"}, am) == \
        "지금 안산은 대체로 맑고 6도야. 오늘은 15도까지 올라가. 미세먼지가 나빠서 밖에선 마스크 쓰자."
    assert wording.weather_answer(w, {"when": "tomorrow", "topic": "weather"}, am) == "내일은 흐리고, 7도에서 16도야. 비 소식은 없어."
    assert wording.weather_answer(w, {"when": "now", "topic": "temp"}, am) == "지금 6도야. 느낌은 3도쯤이라 쌀쌀해."
    assert wording.weather_answer(w, {"when": "now", "topic": "air"}, am) == "지금 미세먼지는 '나쁨'이야. 밖에서는 마스크 쓰자."
    assert wording.weather_answer(w, {"when": "now", "topic": "clothes"}, am) == "지금 느낌은 3도쯤이야. 패딩이나 두꺼운 겉옷 입자!"
    rainy = dict(w, tomorrow={"max": 16.0, "min": 7.0, "pop": 70, "code": 61, "text": "비"}, air=None)
    assert wording.weather_answer(rainy, {"when": "tomorrow", "topic": "weather"}, am) == \
        "내일은 비가 오고, 7도에서 16도야. 비 올 확률이 70%래. 우산 꼭 챙기자!"
    assert wording.weather_answer(rainy, {"when": "tomorrow", "topic": "rain"}, am) == "내일은 비 올 확률이 70%래. 우산 챙기자!"
    some = dict(w, today=dict(w["today"], pop=30))
    assert wording.weather_answer(some, {"when": "today", "topic": "rain"}, am) == "오늘은 비가 조금 올 수도 있어. 작은 우산 있으면 챙기자."
    assert wording.weather_answer(rainy, {"when": "now", "topic": "air"}, am) == "미세먼지는 지금 몰라."
    cold = dict(rainy, now=dict(w["now"], temp=-3.4, feels=-7.9))
    assert wording.weather_answer(cold, {"when": "now", "topic": "temp"}, am) == "지금 영하 3도야. 느낌은 영하 8도쯤이라 많이 추워."
    # 덧붙이는 말은 하나만: 강수확률 ≥50 > 미세먼지 나쁨 > 쌀쌀
    wet = dict(w, today=dict(w["today"], pop=60))
    assert wording.weather_answer(wet, {"when": "now", "topic": "weather"}, am).endswith("오늘 비 올 수도 있대.")


# ---------------------------------------------------------------- 서버 흐름
async def test_weather_question_fetches_once_then_uses_fresh_value(clock):
    store = make(clock)
    assert store.state["weather"]["status"] == "loading" and store.weather.calls == 0
    res = await say(store, "날씨 어때?")
    w = store.state["weather"]
    assert store.weather.calls == 1 and w["status"] == "ok" and w["updated_at"] and w["air"]["grade"] == "나쁨"
    # 오후 3시가 지나면 '오늘은 N도까지 올라가'는 붙이지 않는다 (시계 16:00)
    assert says(res) == ["지금 안산은 대체로 맑고 6도야. 미세먼지가 나빠서 밖에선 마스크 쓰자."]
    assert store.state["dialog"]["thinking"] is False and store.llm.calls == 0      # LLM 없이
    clock.advance(minutes=10)
    await say(store, "밖에 추워?")
    assert store.weather.calls == 1                                              # 30분 안이면 다시 가져오지 않는다
    clock.advance(minutes=25)
    store.weather.mock_data["now"]["temp"] = 9.2
    store.weather.mock_data["now"]["feels"] = 8.8
    res = await say(store, "밖에 추워?")
    assert store.weather.calls == 2 and says(res) == ["지금 9도라서 쌀쌀해."]       # 오래됐으면 가져온 뒤 답


async def test_weather_failure_uses_recent_value_or_says_cannot(clock):
    store = make(clock)
    store.weather.mock_error = "network down"
    res = await say(store, "오늘 날씨 어때?")
    w = store.state["weather"]
    assert w["status"] == "error" and w["error"] and w["now"] is None
    assert says(res) == [wording.WEATHER_FAIL_LINE]
    res = await say(store, "오늘 날씨 어때?")                                      # 방금 실패 → 다시 안 가져온다
    assert store.weather.calls == 1 and says(res) == [wording.WEATHER_FAIL_LINE]
    store.weather.mock_error = None
    clock.advance(seconds=61)
    await say(store, "날씨 어때")
    assert store.state["weather"]["status"] == "ok" and store.weather.calls == 2
    # 40분 뒤 실패: 2시간 이내 이전 값으로 답한다
    clock.advance(minutes=40)
    store.weather.mock_error = "timeout"
    res = await say(store, "내일 날씨 어때?")
    assert store.state["weather"]["status"] == "error" and says(res) == ["내일은 흐리고, 7도에서 16도야. 비 소식은 없어."]
    # 2시간이 넘은 값은 쓰지 않는다
    clock.advance(minutes=90)
    res = await say(store, "내일 날씨 어때?")
    assert says(res) == [wording.WEATHER_FAIL_LINE]


async def test_weather_off_provider(clock):
    store = make(clock, provider="off")
    assert store.state["weather"]["status"] == "off"
    res = await say(store, "날씨 어때?")
    assert says(res) == [wording.WEATHER_OFF_LINE] and store.weather.calls == 0
    with pytest.raises(ValueError):
        await go(store, "weather_refresh", role="sim")


async def test_weather_refresh_and_internal_cmds_are_blocked(clock):
    store = make(clock)
    await go(store, "weather_refresh", role="sim")
    assert store.state["weather"]["status"] == "ok" and store.weather.calls == 1
    with pytest.raises(ValueError):
        await go(store, "weather_refresh", role="temi")
    for name in ("svc_weather_update", "svc_weather_answer"):
        with pytest.raises(ValueError):
            check_external_cmd("sim", name)
        with pytest.raises(ValueError):
            apply(store.state, "temi", name, {"data": MOCK_DATA}, clock.now())


async def test_reset_keeps_weather(clock):
    store = make(clock)
    await go(store, "weather_refresh", role="sim")
    before = store.state["weather"]["updated_at"]
    await store.reset("normal")
    assert store.state["weather"]["status"] == "ok" and store.state["weather"]["updated_at"] == before
    await go(store, "reset", {"scenario": "occlusion"}, role="sim")
    assert store.state["weather"]["updated_at"] == before and store.state["scenario"] == "occlusion"


async def test_late_weather_answer_is_dropped_when_child_spoke_again(clock):
    store = make(clock)
    st = store.state
    r1 = apply(st, "temi", "child_say", {"text": "날씨 어때?"}, clock.now())
    assert r1.svc_requests and r1.svc_requests[0]["then"] == "svc_weather_answer" and r1.state["dialog"]["thinking"] is True
    r2 = apply(r1.state, "temi", "child_say", {"text": "안녕"}, clock.now())     # 기다리는 사이 또 말함 (converse 요청)
    r3 = apply(r2.state, "system", "svc_weather_answer", {"data": MOCK_DATA, "ctx": r1.svc_requests[0]["ctx"]}, clock.now())
    assert says(r3) == [] and r3.state["weather"]["status"] == "ok"            # 값은 두고 대답은 버린다


async def test_weather_answer_dropped_during_safety(clock):
    store = make(clock)
    r1 = apply(store.state, "temi", "child_say", {"text": "날씨 어때?"}, clock.now())
    r2 = apply(r1.state, "sim", "door", {"door_id": "kitchen", "open": True}, clock.now())
    r3 = apply(r2.state, "system", "svc_weather_answer", {"data": MOCK_DATA, "ctx": r1.svc_requests[0]["ctx"]}, clock.now())
    assert not any("안산" in t for t in says(r3))


async def test_weather_at_greeting_keeps_mood_question(clock):
    store = make(clock)
    await go(store, "child_detected")
    res = await say(store, "오늘 날씨 어때?")
    st = store.state
    assert st["phase"] == "greeting" and st["mood"] is None
    assert says(res)[0].startswith("오늘은 대체로 맑고") and says(res)[0].endswith("그런데 오늘 기분은 어때?")
    assert [c["cmd"] for c in st["dialog"]["choices"]] == ["set_mood"] * 6 and st["dialog"]["listening"] is True
    await say(store, "좋아")
    assert store.state["mood"] == "good"


async def test_weather_in_quest_select_and_quiz_answer_still_graded(clock):
    store = make(clock)
    await arrive(store)
    res = await say(store, "내일 우산 가져가야 돼?")
    # 고르기 화면: 규칙 대답 뒤에 살아 있는 퀘스트 제안을 짧게 다시 붙인다 (SPEC 16.2)
    assert says(res) == ["내일은 비 소식이 없어. 우산 안 가져가도 될 것 같아. 장난감 구조대부터 해볼까?"] and store.state["phase"] == "quest_select"
    assert store.state["dialog"]["listening"] is True
    await start_book(store)
    qz = store.state["quiz"]
    assert qz["listening"]
    await say(store, "비 와?")                                                   # 퀴즈 답을 듣는 중 → 답으로 채점 (SPEC 14.1)
    assert store.state["quiz"]["wrong_count"][0] == 1 or store.state["quiz"]["idx"] == 1


async def test_supplies_ask_step_weather_question_is_not_a_supply(clock):
    store = make(clock)
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    assert store.state["supplies"]["step"] == "ask"
    res = await say(store, "내일 비 와?")
    sup = store.state["supplies"]
    assert sup["step"] == "ask" and sup["transcript"] == ""
    assert says(res)[0].startswith("내일은 비 소식이 없어") and "가져갈 거 있어?" in says(res)[0]
    await go(store, "supplies_choose", {"how": "voice"})
    await say(store, "내일 비 와?")                                              # 듣는 중에는 모두 받아 적는다 (10.3)
    assert store.state["supplies"]["transcript"] == "내일 비 와?"


async def test_supplies_adds_umbrella_when_tomorrow_rain(clock):
    store = make(clock)
    store.weather.mock_data["tomorrow"] = {"max": 12.0, "min": 6.0, "pop": 70, "code": 61, "text": "비"}
    await go(store, "weather_refresh", role="sim")
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    await go(store, "supplies_choose", {"how": "voice"})
    await say(store, "크레파스 가져오래")
    res = await go(store, "supplies_done_talking")
    items = store.state["supplies"]["items"]
    assert [i["name"] for i in items] == ["크레파스", "우산"]
    umb = items[1]
    assert umb["kind"] == "supply" and umb["status"] == "unknown" and umb["source"] == "weather"
    assert says(res)[-1].startswith("내일 비 온대서 우산도 넣었어.")
    for it in items:
        await go(store, "supply_answer", {"item_id": it["id"], "have": it["name"] == "우산"})
    pack = [q for q in store.state["quests"] if q["type"] == "pack"]
    assert [q["item_name"] for q in pack] == ["우산"]                            # 집에 있어 → 챙기기 퀘스트 (10.3 그대로)
    await go(store, "supplies_next")
    n = store.state["parent"]["notifications"][0]
    assert "우산도 챙기게 했어요" in n["body"]


async def test_supplies_does_not_double_umbrella_and_skips_when_dry(clock):
    store = make(clock)
    store.weather.mock_data["tomorrow"]["pop"] = 80
    await go(store, "weather_refresh", role="sim")
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    await go(store, "supplies_choose", {"how": "voice"})
    await say(store, "우산이랑 물감 챙겨 오래")
    await go(store, "supplies_done_talking")
    assert [i["name"] for i in store.state["supplies"]["items"]].count("우산") == 1
    # 준비물 없음인데 내일 비 → 한마디만, 퀘스트는 안 만든다
    store2 = make(clock)
    store2.weather.mock_data["tomorrow"]["pop"] = 80
    await go(store2, "weather_refresh", role="sim")
    await go(store2, "child_detected")
    await go(store2, "set_mood", {"mood": "good"})
    res = await go(store2, "supplies_choose", {"how": "none"})
    assert "내일 비 온대. 우산 챙기는 거 잊지 마!" in says(res)[0]
    assert not [q for q in store2.state["quests"] if q["type"] == "pack"]
    # 맑으면 우산을 넣지 않는다
    store3 = make(clock)
    await go(store3, "weather_refresh", role="sim")
    await go(store3, "child_detected")
    await go(store3, "set_mood", {"mood": "good"})
    await go(store3, "supplies_choose", {"how": "voice"})
    await say(store3, "크레파스 가져오래")
    await go(store3, "supplies_done_talking")
    assert [i["name"] for i in store3.state["supplies"]["items"]] == ["크레파스"]


async def test_time_date_and_eta_answers(clock):
    store = make(clock)
    clock.set_fixed(datetime(2026, 11, 11, 16, 35, tzinfo=KST))
    assert says(await say(store, "지금 몇 시야?")) == ["지금은 오후 4시 35분이야."]
    assert says(await say(store, "오늘 며칠이야?")) == ["오늘은 11월 11일 수요일이야."]
    assert says(await say(store, "내일 무슨 요일이야")) == ["내일은 11월 12일 목요일이야."]
    assert says(await say(store, "엄마 언제 와?")) == ["엄마는 7시쯤 온대."]
    assert says(await say(store, "아빠 언제 와")) == ["아빠가 언제 오는지는 몰라. 엄마는 7시쯤 온대."]
    await go(store, "set_delay", {"delay_min": 30}, role="parent")
    assert says(await say(store, "엄마 언제 와?")) == ["엄마는 조금 늦는대서 7시 30분쯤 온대."]
    assert store.llm.calls == 1                                                   # set_delay 의 reorder 만 (대답은 규칙)
    store.state["parent"]["eta"] = None
    res = await say(store, "엄마 언제 와?")                                       # eta 가 없으면 converse 로
    assert store.llm.calls == 2 and says(res)


async def test_converse_context_has_now_text_and_weather(clock):
    store = make(clock)
    now = datetime(2026, 11, 11, 16, 35, tzinfo=KST)
    ctx = _converse_context(store.state, now)
    assert ctx["now_text"] == "11월 11일 수요일 오후 4시 35분" and ctx["weather"] is None and ctx["second_guardian"] == "아빠"
    clock.set_fixed(now)
    await go(store, "weather_refresh", role="sim")
    ctx = _converse_context(store.state, now)
    assert ctx["weather"] == "안산 지금 대체로 맑음 6도(체감 3도), 오늘 6~15도 강수 0%, 내일 흐림 7~16도 강수 0%, 미세먼지 나쁨"
    clock.advance(minutes=121)
    assert _converse_context(store.state, clock.now())["weather"] is None        # 2시간 넘은 값은 맥락에 넣지 않는다


class SpyLLM(MockLLM):
    def __init__(self):
        super().__init__()
        self.ctx = None

    async def converse(self, utterance, context):
        self.ctx = context
        return await super().converse(utterance, context)


async def test_converse_receives_weather_context(clock):
    llm = SpyLLM()
    store = Store(llm=llm, clock=clock, scenario="normal", weather=WeatherService(provider="mock", place="안산"))
    await go(store, "weather_refresh", role="sim")
    await say(store, "오늘 학교에서 그림 그렸어")
    assert llm.ctx and llm.ctx["weather"].startswith("안산 지금") and llm.ctx["now_text"].startswith("11월 2일 월요일")


# ---------------------------------------------------------------- mock 놀이 (SPEC 14.5)
async def test_mock_riddle_story_dance_facts(clock):
    store = make(clock)
    res = await say(store, "수수께끼 내 줘")
    assert says(res)[0].startswith("수수께끼 낼게!") and "뭘까?" in says(res)[0]
    q = says(res)[0]
    res = await say(store, "의자" if "다리" in q else "몰라")
    assert "정답은" in says(res)[0] and says(res)[0].endswith("하나 더 낼까?")
    res = await say(store, "응")
    assert says(res)[0].startswith("수수께끼 낼게!") and says(res)[0] != q        # 다른 문제
    res = await say(store, "이야기 해 줘")
    assert says(res)[0].startswith("옛날에") or says(res)[0].startswith("숲속에")
    assert says(res)[0].count(".") + says(res)[0].count("!") <= 4
    res = await say(store, "춤 춰 줘")
    assert [a for a in res.robot_actions if a["action"] == "turn"][0]["deg"] == 360 and says(res) == ["빙글빙글!"]
    res = await say(store, "공룡 얘기 해 줘")
    assert "사우루스" in says(res)[0]
    res = await say(store, "우주 알려 줘")
    assert "우주" in says(res)[0] or "태양" in says(res)[0]


async def test_mock_converse_returns_who_field():
    llm = MockLLM()
    r = await llm.converse("오늘 그림 그렸어", {})
    assert r["intent"] == "chat" and r["who"] is None
