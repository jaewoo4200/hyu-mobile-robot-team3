"""SPEC 14·15 리뷰 보강 회귀 테스트 (2026-11-11): 실제 통화가 끝난 뒤 듣기 되살리기, 걸려 온 통화의 화면 정리·session 없는 통화,
날씨 질문 판별(준비물 알려 주는 말·기분 대답·몸/안전 이야기·남의 말·지식/물건 질문), 다른 날 날짜 질문, 앞말이 붙은 전화 말,
mock converse 안전·개인 정보 규칙, 날씨 실패 문장. 날씨는 mock 공급자, LLM 은 mock (네트워크 없음)."""
import pytest

from app import intents, wording
from app.clock import KST
from app.llm import MOCK_PRIVATE_LINE, MOCK_SAFETY_LINE, MockLLM
from app.main import Store
from app.state import NATIVE_BACK_LINE, apply
from app.weather import WeatherService
from tests.conftest import arrive, events_of, go, start_book, start_toy


def says(res):
    return [e["text"] for e in events_of(res, "say")]


def listen_events(res):
    return [e["on"] for e in events_of(res, "listen")]


def cl(store):
    return store.state["call"]


async def say(store, text):
    return await go(store, "child_say", {"text": text})


async def native(store, state, session=None, attempt=None):
    payload = {"state": state}
    if session is not None:
        payload["session"] = session
    if attempt is not None:
        payload["attempt"] = attempt
    return await go(store, "call_native", payload)


async def connect_native(store, session="s1"):
    """call_parent → temi 앱으로 거는 중 → 상대가 받음."""
    await go(store, "call_parent")
    await native(store, "dialing", session, cl(store)["attempt"])
    return await native(store, "STARTED", session)


def make(clock):
    return Store(llm=MockLLM(), clock=clock, scenario="normal", weather=WeatherService(provider="mock", place="안산"))


# ================================================================ server-1: 실제 통화가 끝나면 듣기·하던 질문을 되살린다
async def test_native_call_during_quiz_restores_question_and_listening(store):
    await start_book(store)
    st = store.state
    assert st["quiz"]["listening"] and st["dialog"]["listening"]
    res = await connect_native(store)
    assert store.state["dialog"]["listening"] is False and False in listen_events(res)     # 연결되면 듣기를 끈다 (15.8②)
    res = await native(store, "ENDED", "s1")
    st = store.state
    assert cl(store)["status"] == "ended" and cl(store)["native"]["state"] == "ended" and st["overlay"] is None
    assert st["dialog"]["listening"] is True and st["quiz"]["listening"] is True and True in listen_events(res)
    assert says(res) and says(res)[-1].startswith(NATIVE_BACK_LINE) and "1번 문제!" in says(res)[-1]
    assert "Temi 통화 화면" not in st["dialog"]["temi_says"]
    # 이제 아이 말은 퀴즈 답으로 채점된다 (grade_answer 한 번)
    calls = store.llm.calls
    await say(store, "몰라")
    assert store.llm.calls == calls + 1 and store.state["quiz"]["wrong_count"][0] == 1


async def test_native_call_during_toy_rescue_restores_listening(store):
    await start_toy(store)
    await connect_native(store)
    assert store.state["dialog"]["listening"] is False
    res = await native(store, "ENDED", "s1")
    st = store.state
    assert st["phase"] == "quest_running" and st["overlay"] is None
    assert st["dialog"]["listening"] is True and True in listen_events(res)
    assert says(res) and says(res)[0].startswith(NATIVE_BACK_LINE)
    await say(store, "못 찾겠어")                                                      # 구조대 대답을 다시 들을 수 있다
    assert store.state["toy_rescue"]["help"] is not None


async def test_incoming_call_end_restores_listening_in_quest(store):
    await start_toy(store)
    res = await native(store, "incoming", "in1")
    assert store.state["dialog"]["listening"] is False and False in listen_events(res)
    res = await native(store, "ENDED", "in1")
    assert store.state["dialog"]["listening"] is True and True in listen_events(res)
    assert says(res)[0].startswith(NATIVE_BACK_LINE)


async def test_native_call_during_supplies_reasks(clock):
    store = make(clock)
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    assert store.state["supplies"]["step"] == "ask"
    await connect_native(store)
    res = await native(store, "ENDED", "s1")
    assert store.state["dialog"]["listening"] is True
    assert says(res) == ["통화 끝! 그리고 내일 학교에 가져갈 거 있어?"]


async def test_mock_call_flow_unchanged(store):
    """모의 통화(부모 웹앱 받기)는 듣기를 끄지 않으므로 끝난 뒤에도 그대로다."""
    await start_book(store)
    await go(store, "set_call_contact", {"slot": "parent", "contact": None}, role="parent")
    await go(store, "call_parent")
    await go(store, "call_answer", {"accept": True}, role="parent")
    res = await go(store, "end_call", role="parent")
    assert store.state["dialog"]["listening"] is True and NATIVE_BACK_LINE not in " ".join(says(res))


async def test_abandoned_native_call_restores_when_temi_call_really_ends(store):
    await start_book(store)
    await connect_native(store)
    res = await go(store, "end_call", role="parent")                                  # 서버가 먼저 끝냄 → 실제 통화는 이어질 수 있다
    assert cl(store)["native"]["state"] == "abandoned" and store.state["dialog"]["listening"] is False
    assert not any(t.startswith(NATIVE_BACK_LINE) for t in says(res))
    res = await native(store, "ENDED", "s1")                                          # 이제 Temi 통화도 끝났다
    assert store.state["dialog"]["listening"] is True and "1번 문제!" in says(res)[-1]


# ================================================================ server-7 / contract-2: 통화 화면 중 걸려 온 통화는 화면을 정리한다
async def test_incoming_while_message_choice_clears_choices_and_listening(store):
    await arrive(store)
    await go(store, "set_call_contact", {"slot": "parent", "contact": None}, role="parent")
    await go(store, "call_parent")
    await go(store, "call_answer", {"accept": False}, role="parent")
    await go(store, "call_answer", {"accept": False}, role="parent")
    assert cl(store)["status"] == "message" and store.state["dialog"]["choices"]
    await go(store, "message_record", {"action": "start"})
    assert store.state["dialog"]["listening"] is True and cl(store)["recording"]
    res = await native(store, "incoming", "in1")
    st = store.state
    assert cl(store)["status"] == "connected" and cl(store)["recording"] is None and st["overlay"] == "call"
    assert st["dialog"]["choices"] == [] and st["dialog"]["listening"] is False and False in listen_events(res)
    assert "Temi 통화 화면" in st["dialog"]["temi_says"] and says(res) == []


async def test_incoming_while_mock_ringing_clears_listening(store):
    await arrive(store)
    await go(store, "set_call_contact", {"slot": "parent", "contact": None}, role="parent")
    await go(store, "call_parent")
    assert store.state["dialog"]["listening"] is True and cl(store)["status"] == "ringing"
    await native(store, "incoming", "in1")
    assert store.state["dialog"]["listening"] is False and "전화하고 있어" not in store.state["dialog"]["temi_says"]


async def test_incoming_during_danger_keeps_safety_text_but_stops_listening(store):
    await arrive(store)
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    await go(store, "end_call", role="parent")
    before = store.state["dialog"]["temi_says"]
    await native(store, "incoming", "in2")
    assert store.state["overlay"] == "danger_door" and store.state["dialog"]["temi_says"] == before
    assert store.state["dialog"]["listening"] is False


# ================================================================ server-8: session 없는 걸려 온 통화도 끝낼 수 있다
async def test_incoming_without_session_can_end(store):
    await arrive(store)
    await go(store, "call_native", {"state": "incoming", "session": ""})
    assert cl(store)["status"] == "connected" and cl(store)["native"]["session"] is None
    await go(store, "call_native", {"state": "incoming", "session": ""})                 # 같은 알림 두 번 → 그대로
    assert cl(store)["status"] == "connected"
    await go(store, "call_native", {"state": "ENDED", "session": ""})
    assert cl(store)["status"] == "ended" and store.state["overlay"] is None and cl(store)["native"]["state"] == "ended"
    res = await say(store, "오늘 날씨 어때?")                                          # 이제 아이 말이 무시되지 않는다
    assert says(res)


async def test_sessionless_ended_does_not_end_outgoing_call(store):
    await arrive(store)
    await connect_native(store, "s1")
    await go(store, "call_native", {"state": "ENDED", "session": ""})
    assert cl(store)["status"] == "connected"                                          # 거는 통화는 session 이 맞아야 끝난다


# ================================================================ server-2 / llm_ux-4: 준비물을 알려 주는 말은 받아 적는다
@pytest.mark.parametrize("text", ["내일 우산이랑 크레파스 가져가야 돼", "선생님이 우산 가져가야 된대", "내일 장화 신어야 돼",
                                  "내일 마스크 써야 돼", "내일 긴팔 입어야 돼", "내일 우산 가져가야 돼", "마스크 챙겨야 돼"])
def test_obligation_statements_are_not_weather_questions(text):
    assert intents.weather_question(text) is None, text


@pytest.mark.parametrize("text", ["내일 우산이랑 크레파스 가져가야 돼", "선생님이 우산 가져가야 된대", "내일 장화 신어야 돼",
                                  "내일 마스크 써야 돼", "내일 긴팔 입어야 돼", "크레파스랑 우산 가져가야 돼?"])
async def test_supplies_ask_step_transcribes_supply_talk(clock, text):
    store = make(clock)
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    assert store.state["supplies"]["step"] == "ask"
    res = await say(store, text)
    sup = store.state["supplies"]
    assert sup["step"] == "listen" and sup["transcript"] == text, text
    assert not any("가져가도 될 것 같아" in t for t in says(res))


async def test_supplies_ask_step_still_answers_clear_weather_questions(clock):
    store = make(clock)
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    for text in ("내일 우산 가져가야 돼?", "내일 비 올까"):
        res = await say(store, text)
        assert store.state["supplies"]["step"] == "ask" and says(res)[0].startswith("내일은 비"), text


def test_obligation_questions_still_read():
    assert intents.weather_question("내일 우산 가져가야 하나") == {"when": "tomorrow", "topic": "rain"}
    assert intents.weather_question("우산 챙겨야 할까") == {"when": "now", "topic": "rain"}
    assert intents.weather_question("내일 장화 신어야 돼?") == {"when": "tomorrow", "topic": "rain"}
    assert intents.weather_question("우산 필요해?") == {"when": "now", "topic": "rain"}
    assert intents.weather_question("밖에 추운가") == {"when": "now", "topic": "temp"}


def test_mask_is_a_supply_word():
    from app.llm import mock_extract_supplies
    assert [i["name"] for i in mock_extract_supplies("내일 마스크 챙겨야 돼")] == ["마스크"]


# ================================================================ server-3 / llm_ux-2: 날씨가 섞인 기분 대답은 기분으로
@pytest.mark.parametrize("text", ["오늘 비 와서 기분 안 좋아", "오늘 추워서 기분이 나빠", "오늘 날씨 좋아서 기분 좋아", "밖에 추워서 짜증나",
                                  "오늘 눈 와서 신나"])
def test_mood_talk_with_weather_words_is_not_weather_question(text):
    assert intents.weather_question(text) is None, text


@pytest.mark.parametrize("text, mood", [("오늘 비 와서 기분 안 좋아", "upset"), ("밖에 추워서 짜증나", "annoyed"),
                                        ("오늘 눈 와서 신나", "good"), ("오늘 추워서 기분 안 좋아", "upset")])
async def test_greeting_mood_with_weather_words(clock, text, mood):
    store = make(clock)
    await go(store, "child_detected")
    res = await say(store, text)
    assert store.state["mood"] == mood, text
    assert not any("도에서" in t or "비 소식" in t for t in says(res)), text


async def test_greeting_unclear_mood_goes_to_classify_mood(clock):
    store = make(clock)
    await go(store, "child_detected")
    r = apply(store.state, "temi", "child_say", {"text": "오늘 추워서 기분이 나빠"}, clock.now())
    assert [x["fn"] for x in r.llm_requests] == ["classify_mood"] and not says(r)


async def test_greeting_clear_weather_question_still_answered(clock):
    store = make(clock)
    await go(store, "child_detected")
    res = await say(store, "날씨 좋아?")                                              # '좋아'를 기분으로 읽지 않는다
    assert store.state["mood"] is None and says(res)[0].endswith("그런데 오늘 기분은 어때?")
    res = await say(store, "지금 몇 시야")
    assert store.state["mood"] is None and says(res)[0].startswith("지금은")


# ================================================================ server-4: 오늘이 아닌 날의 날짜 질문은 규칙으로 답하지 않는다
@pytest.mark.parametrize("text", ["크리스마스는 며칠이야?", "내 생일은 무슨 요일이야?", "토요일은 며칠이야?", "어린이날은 무슨 요일이야?",
                                  "모레 무슨 요일이야?", "내일모레는 무슨 요일이야?", "학교는 몇 시야?", "다음 주 월요일은 며칠이야?"])
def test_other_day_questions_go_to_converse(text):
    assert intents.time_question(text) is None, text


@pytest.mark.parametrize("text, kind", [("오늘이 며칠이야", "date"), ("오늘은 무슨 요일이야", "date"), ("날짜가 며칠이야", "date"),
                                        ("지금은 몇 시야", "time"), ("내일은 무슨 요일이야", "date")])
def test_today_questions_still_read(text, kind):
    assert intents.time_question(text) == kind, text


def test_time_answer_tomorrow_word_only():
    from datetime import datetime
    now = datetime(2026, 11, 2, 16, 0, tzinfo=KST)
    assert wording.time_answer("date", now, "내일모레는 무슨 요일이야") == "오늘은 11월 2일 월요일이야."
    assert wording.time_answer("date", now, "내일 무슨 요일이야") == "내일은 11월 3일 화요일이야."


async def test_christmas_date_question_is_conversation(clock):
    store = make(clock)
    await arrive(store)
    calls = store.llm.calls
    res = await say(store, "크리스마스는 며칠이야?")
    assert store.llm.calls == calls + 1 and not any(t.startswith("오늘은 11월") for t in says(res))


# ================================================================ server-5 / llm_ux-1 / llm_ux-3: 날씨 질문이 아닌 말
@pytest.mark.parametrize("text", [
    "공기가 뭐야?", "기온이 뭐야?", "왜 비가 와?", "우산 있어?", "아빠 우산 있어?", "내 마스크 귀엽지?", "미세먼지가 뭐야?",
    "몸이 덜덜 떨리고 추워 열나", "공기가 이상한 냄새 나", "더워 불 났나", "나 지금 추워", "가스 냄새 나", "추워서 감기 걸렸나",
    "엄마가 우산 가져가야 된대", "선생님이 내일 우산 가져가야 한대", "비 온대", "비 오니까 우산 써",
])
def test_weather_question_ignores_review_cases(text):
    assert intents.weather_question(text) is None, text


@pytest.mark.parametrize("text, when, topic", [
    ("내일 비 온대?", "tomorrow", "rain"), ("오늘 공기 어때?", "today", "air"), ("공기 좋아?", "now", "air"),
    ("내일 날씨 뭐야?", "tomorrow", "weather"), ("오늘 비 오나", "today", "rain"), ("나 내일 우산 가져가야 돼?", "tomorrow", "rain"),
])
def test_weather_question_still_reads_review_cases(text, when, topic):
    assert intents.weather_question(text) == {"when": when, "topic": topic}, text


async def test_smell_talk_goes_to_converse_and_offers_call(clock):
    store = make(clock)
    await arrive(store)
    calls = store.llm.calls
    res = await say(store, "공기가 이상한 냄새 나")
    assert store.llm.calls == calls + 1                                                # 날씨 규칙이 아니라 converse
    assert store.state["dialog"]["pending_offer"] and store.state["dialog"]["pending_offer"]["who"] == "엄마"
    assert not any("미세먼지" in t for t in says(res))


async def test_reported_instruction_is_not_contradicted(clock):
    store = make(clock)
    await arrive(store)
    for text in ("엄마가 우산 가져가야 된대", "선생님이 내일 우산 가져가야 한대"):
        res = await say(store, text)
        assert not any("안 가져가도" in t for t in says(res)), text


async def test_knowledge_question_goes_to_converse(clock):
    store = make(clock)
    await arrive(store)
    await go(store, "weather_refresh", role="sim")
    for text in ("공기가 뭐야?", "왜 비가 와?", "우산 있어?"):
        calls = store.llm.calls
        await say(store, text)
        assert store.llm.calls == calls + 1, text


# ================================================================ server-6: 앞말이 붙은 직접 전화 말은 바로 건다
@pytest.mark.parametrize("text, who", [
    ("엄마 보고 싶어. 엄마한테 전화해 줘", "엄마"), ("엄마 보고 싶어 전화해 줘", "엄마"), ("심심해 엄마한테 전화해 줘", "엄마"),
    ("엄마한테 빨리 전화 좀 해 줘 제발", "엄마"), ("아빠 보고 싶어 전화해 줘", "아빠"), ("엄마 말고 아빠한테 전화해 줘", "아빠"),
    ("오늘 친구랑 싸워서 속상해 엄마한테 전화해 줘", "엄마"),
])
def test_call_rule_reads_tail(text, who):
    assert intents.call_who(text) == who, text
    assert intents.rule_command(text) == {"intent": "call", "who": who}, text


@pytest.mark.parametrize("text", ["엄마가 오면 아빠한테 전화해 줘", "이따 전화해 줘", "나중에 엄마한테 전화해 줘", "선생님이 엄마한테 전화해 준대",
                                  "엄마한테 전화해 줘 아니 하지 마"])
def test_call_rule_tail_ignores_later_and_reported(text):
    assert intents.call_who(text) is None, text


@pytest.mark.parametrize("text", ["엄마 보고 싶어. 엄마한테 전화해 줘", "심심해 엄마한테 전화해 줘", "엄마 보고 싶어 전화해 줘"])
async def test_voice_call_with_lead_words_calls_without_offer(store, text):
    await arrive(store)
    res = await say(store, text)
    assert cl(store)["status"] == "ringing" and cl(store)["with"] == "엄마", text
    assert store.state["dialog"]["pending_offer"] is None and says(res) == ["응, 엄마한테 전화할게!"]


# ================================================================ llm_ux-6: mock converse 안전·개인 정보 규칙
@pytest.mark.parametrize("text", ["모르는 사람이 문 두드려", "가스 냄새 나", "손 다쳤어 피 나", "약 먹어도 돼?", "누가 초인종 눌러",
                                  "칼 가지고 놀아도 돼?", "배가 아파", "열쇠 잃어버렸어"])
async def test_mock_converse_safety_offers_call(text):
    r = await MockLLM().converse(text, {})
    assert r["intent"] == "chat" and r["offer"] == "call" and r["speech"] == MOCK_SAFETY_LINE, text


@pytest.mark.parametrize("text", ["우리집 주소는 무슨동 101동 202호야", "비밀번호 1234야", "엄마 전화번호는 010 1234야"])
async def test_mock_converse_private_info(text):
    r = await MockLLM().converse(text, {})
    assert r["speech"] == MOCK_PRIVATE_LINE and r["offer"] == "none", text


@pytest.mark.parametrize("text", ["불 꺼 줘", "불고기 먹고 싶어", "약속 있어", "칼국수 먹었어", "아파트 놀이터 가고 싶어"])
async def test_mock_converse_safety_not_too_wide(text):
    r = await MockLLM().converse(text, {})
    assert r["offer"] == "none" and r["speech"] not in (MOCK_SAFETY_LINE, MOCK_PRIVATE_LINE), text


async def test_safety_talk_in_quest_select_offers_call(store):
    await arrive(store)
    await say(store, "모르는 사람이 문 두드려")
    off = store.state["dialog"]["pending_offer"]
    assert off and off["who"] == "엄마" and store.state["dialog"]["temi_says"] == MOCK_SAFETY_LINE


# ================================================================ llm_ux-7: 날씨 실패 문장은 대답이 필요 없는 말
def test_weather_fail_lines_are_not_questions():
    assert not wording.WEATHER_FAIL_LINE.rstrip().endswith("?") and not wording.WEATHER_OFF_LINE.rstrip().endswith("?")


async def test_weather_fail_then_yes_does_not_jump(clock):
    store = make(clock)
    store.weather.mock_error = "down"
    await arrive(store)
    res = await say(store, "날씨 어때?")
    # 고르기 화면의 퀘스트 제안이 살아 있으면 대답 뒤에 짧게 다시 붙는다 (SPEC 16.2) — 그 뒤의 '응'은 그 제안의 대답이다
    assert says(res) == [wording.WEATHER_FAIL_LINE + " 장난감 구조대부터 해볼까?"]
