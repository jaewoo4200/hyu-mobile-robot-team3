"""SPEC 16 리뷰 뒤 보강 (2026-11-16, 서버) — 확인된 결함의 회귀 테스트.
거절 화면의 군말 · 사람 감지기 값 · 제안 중 이유 있는 거절 · "싫어, 책 할래" · 순서 제안과 퀘스트 제안 · 늦은 parse_choice ·
short_answer 의 부정/나중 · 테스트 env 고정 · 모두 거절 뒤 순환 · 제안 꼬리 간격 · 날 봐 안내 · 조사 · 기록의 연락처 이름 · lan 주소.
LLM·날씨는 mock(네트워크 없음)."""
import json
import os
import socket

import pytest

from app import eventlog, intents, lan, llm, state, wording
from app.eventlog import EventLog
from app.llm import AnthropicLLM, MockLLM, short_answer
from app.main import Store
from app.state import apply
from tests.conftest import arrive, events_of, go, quest, start_toy

ASK_REASON = "오늘은 하기 싫어? 괜찮아, 이유를 알려 줄래?"
WAIT_LINE = "응, 천천히 말해 줘. 버튼을 눌러도 돼."
OFFER_TOY = "장난감 구조대부터 해볼까?"
OFFER_BOOK = "독서 퀴즈부터 해볼까?"
FIRST_OFFER = "오늘은 장난감 구조대랑 독서 퀴즈가 있어. " + OFFER_TOY
OFFER_NONE = "그럼 하고 싶은 걸 말해 줘. 카드를 눌러도 돼."
PICK_GUIDE = "천천히 골라도 돼. 마음에 드는 카드를 눌러 줘."
LOOK_KNOWN = "응, 보고 있어!"
REASONS = ["tired", "dont_know", "just_no"]


def says(res):
    return [e["text"] for e in events_of(res, "say")]


def acts(res, action=None):
    return [r for r in res.robot_actions if action is None or r["action"] == action]


async def say(store, text, role="temi"):
    return await go(store, "child_say", {"text": text}, role=role)


def offer(store):
    return store.state["dialog"]["pending_offer"]


def offer_cmds(store):
    return [ch["payload"] for ch in store.state["dialog"]["choices"] if ch.get("cmd") == "offer_answer"]


def reason_choices(st):
    return [ch["payload"].get("reason") for ch in st["dialog"]["choices"] if ch.get("cmd") == "refusal_reason"]


def order(store):
    return [(q["id"], q["order"], q.get("reason_changed")) for q in store.state["quests"]]


# ================================================================ server-1 · ux_safety-2: 거절 이유 화면의 군말
@pytest.mark.parametrize("text", ["음", "응", "아니", "어", "네", "테미야", "엄마", "잠깐만", "잠시만", "기다려 봐"])
async def test_non_reason_words_on_reason_screen_do_not_advance(store, text):
    await arrive(store)
    await say(store, "하기 싫어")
    assert store.state["refusal"]["mode"] is None and store.state["dialog"]["temi_says"] == ASK_REASON
    calls = store.llm.calls
    res = await say(store, text)
    st = store.state
    assert res.llm_requests == [] and store.llm.calls == calls, text          # LLM 을 부르지 않는다
    assert st["overlay"] == "refusal" and st["refusal"]["mode"] is None and st["phase"] == "quest_select", text
    assert reason_choices(st) == REASONS and st["dialog"]["temi_says"] == ASK_REASON   # 화면은 그대로
    assert says(res) == [WAIT_LINE] and st["dialog"]["listening"] is True, text
    res = await say(store, text)                                              # 같은 군말을 또 → 같은 말을 되풀이하지 않는다
    assert says(res) == [] and store.llm.calls == calls and store.state["refusal"]["mode"] is None
    assert store.state["refusal"]["count"] == 1


async def test_wait_line_is_repeated_only_every_few_fillers(store):
    await arrive(store)
    await say(store, "하기 싫어")
    lines = [says(await say(store, "음")) for _ in range(5)]
    assert lines == [[WAIT_LINE], [], [], [WAIT_LINE], []]                    # 군말·주변 소리마다 되풀이하지 않는다
    assert store.state["refusal"]["mode"] is None and store.state["dialog"]["temi_says"] == ASK_REASON
    await go(store, "refusal_reason", {"reason": "just_no"})
    await go(store, "refusal_tiny", {"option": "later"})
    await go(store, "break_done")
    await say(store, "하기 싫어")                                             # 거절 화면이 새로 열리면 다시 처음부터
    assert says(await say(store, "음")) == [WAIT_LINE]


async def test_non_reason_words_on_reason_screen_during_quest(store):
    await start_toy(store)
    await say(store, "하기 싫어")
    calls = store.llm.calls
    res = await say(store, "음")
    st = store.state
    assert st["overlay"] == "refusal" and st["refusal"]["mode"] is None and st["phase"] == "quest_running"
    assert store.llm.calls == calls and says(res) == [WAIT_LINE] and reason_choices(st) == REASONS


async def test_reason_screen_still_reads_real_answers_after_a_filler(store):
    await arrive(store)
    await say(store, "하기 싫어")
    await say(store, "음")
    res = await say(store, "피곤해")                                          # 버튼 글자와 같은 뜻의 말은 지금처럼 규칙으로
    assert store.state["phase"] == "break" and len(says(res)) == 1


async def test_filler_while_llm_is_classifying_asks_reason_once(store, clock):
    await arrive(store)
    now = clock.now()
    r1 = apply(store.state, "temi", "child_say", {"text": "책 재미없어서 하기 싫어"}, now)   # other → "그렇구나." + LLM
    req = r1.llm_requests[0]
    r2 = apply(r1.state, "temi", "child_say", {"text": "음"}, now)
    assert r2.llm_requests == [] and says(r2) == [ASK_REASON] and r2.state["refusal"]["mode"] is None
    late = apply(r2.state, "llm", req["then"], {"result": {"reason": "just_no", "action": "tiny_step"}, "ctx": req["ctx"]}, now)
    assert says(late) == [] and late.state["refusal"]["mode"] is None and reason_choices(late.state) == REASONS


@pytest.mark.parametrize("mode_text, mode", [("뭐부터 할지 모르겠어서 하기 싫어", "pick"), ("그냥 싫어", "tiny")])
async def test_pick_and_tiny_screens_do_not_call_llm_for_other_words(store, mode_text, mode):
    await arrive(store)
    await say(store, "하기 싫어")
    await say(store, mode_text)
    assert store.state["refusal"]["mode"] == mode
    calls = store.llm.calls
    res = await say(store, "음 글쎄 뭐가 좋을까")
    assert res.llm_requests == [] and store.llm.calls == calls and store.state["refusal"]["mode"] == mode


async def test_llm_unclear_result_stays_on_reason_screen(store, clock):
    await arrive(store)
    await go(store, "refuse")
    now = clock.now()
    r1 = apply(store.state, "temi", "child_say", {"text": "아까 공룡 책을 봤는데"}, now)        # 이유일 수도 있는 말 → LLM
    req = r1.llm_requests[0]
    assert req["fn"] == "classify_refusal"
    r2 = apply(r1.state, "llm", req["then"], {"result": {"reason": "unclear", "action": "tiny_step", "speech": "그럼 조금만 해볼까?"},
                                              "ctx": req["ctx"]}, now)
    st = r2.state
    assert st["overlay"] == "refusal" and st["refusal"]["mode"] is None and st["phase"] == "quest_select"
    assert says(r2) == [WAIT_LINE] and reason_choices(st) == REASONS and st["dialog"]["listening"] is True


async def test_llm_unclear_result_on_quiet_screen_asks_reason(store, clock):
    await arrive(store)
    now = clock.now()
    r1 = apply(store.state, "temi", "child_say", {"text": "게임하고 싶어 안 할래"}, now)       # 거절 + 이유일 수 있는 말 → "그렇구나."
    assert r1.state["dialog"]["temi_says"] == "그렇구나."
    req = r1.llm_requests[0]
    r2 = apply(r1.state, "llm", req["then"], {"result": {"reason": "unclear", "action": "tiny_step", "speech": ""}, "ctx": req["ctx"]}, now)
    assert says(r2) == [ASK_REASON] and r2.state["refusal"]["mode"] is None and reason_choices(r2.state) == REASONS


@pytest.mark.parametrize("text, reason", [
    ("음 그러니까", "unclear"), ("아까 공룡 책을 봤는데", "unclear"), ("테미야 있잖아", "unclear"),
    ("배가 좀 고파서 그래", "just_no"), ("책 재미없어서 하기 싫어", "just_no"), ("재미없어", "just_no"), ("그냥 싫어", "just_no"),
    ("피곤해", "tired"), ("뭐부터 할지 모르겠어", "dont_know"),
])
async def test_mock_classify_refusal_marks_non_reasons_unclear(text, reason):
    out = await MockLLM().classify_refusal(text, {"refusal_count": 0})
    assert out["reason"] == reason, text


async def test_real_llm_refusal_schema_allows_unclear():
    real = AnthropicLLM.__new__(AnthropicLLM)
    MockLLM.__init__(real)
    seen = {}

    async def fake_emit(fn, system_extra, content, schema, fast=False):
        seen.update(schema=schema, content=content)
        return {"reason": "unclear", "action": "tiny_step", "speech": ""}

    real._emit = fake_emit
    out = await real.classify_refusal("음", {"child": {"age_band": "lower"}})
    assert "unclear" in seen["schema"]["properties"]["reason"]["enum"] and out["reason"] == "unclear"
    assert "unclear" in seen["content"]                                       # 언제 unclear 인지 프롬프트에 적혀 있다


@pytest.mark.parametrize("text", ["잠깐만", "잠시만", "기다려 봐", "잠깐만 기다려"])
def test_wait_words_are_not_refusal_reasons(text):
    assert intents.refusal_reason_hint(text) is None and intents.plain_refusal(text) is False


# ================================================================ server-2 · contract-1 · ux_safety-1: 사람 감지기 값
async def test_sim_person_toggle_does_not_override_device_off(store):
    await go(store, "person_sensor", {"available": False})                   # 실기기: 감지 모드가 켜지지 않는다
    await go(store, "person_detected", {"present": True}, role="sim")         # 시뮬레이터 「사람 감지」
    s = store.state["safety"]
    # 사람 감지는 귀가 맞이를 시작하지 않는다 — 귀가 맞이는 현관문으로만 (2026-12-18 사용자 결정)
    assert s["person_sensor"] == "off" and s["person_present"] is True and store.state["phase"] == "idle"
    await go(store, "person_detected", {"present": False}, role="sim")        # 체크를 풀어도
    assert store.state["safety"]["person_sensor"] == "off"
    res = await say(store, "살려주세요")
    assert store.state["safety"]["word_prompt_until"] and events_of(res, "safety_word_hint")
    await go(store, "person_sensor", {"available": True})                     # 다시 켜는 것은 감지기 사실(person_sensor)만
    assert store.state["safety"]["person_sensor"] == "on"


@pytest.mark.parametrize("rest_reset", [False, True])
async def test_device_off_then_sim_person_then_reset_still_counts_safety_word(store, rest_reset):
    await go(store, "person_sensor", {"available": False})
    await go(store, "person_detected", {"present": True}, role="sim")
    if rest_reset:
        await store.reset("normal")
    else:
        await go(store, "reset", {"scenario": "normal"}, role="sim")
    s = store.state["safety"]
    assert s["person_sensor"] == "off" and s["person_present"] is False
    await say(store, "살려주세요")
    assert store.state["safety"]["word_prompt_until"] is not None             # 귀가 맞이 전에도 1회에 띠
    await say(store, "살려주세요")
    assert store.state["overlay"] == "emergency"


@pytest.mark.parametrize("rest_reset", [False, True])
async def test_sim_made_on_is_not_carried_over_reset(store, rest_reset):
    await go(store, "person_detected", {"present": True}, role="sim")         # 감지기 값을 못 받은 채(unknown) 시뮬레이터 토글
    assert store.state["safety"]["person_sensor"] == "on"
    if rest_reset:
        await store.reset("normal")
    else:
        await go(store, "reset", {"scenario": "normal"}, role="sim")
    assert store.state["safety"]["person_sensor"] == "unknown"                # 시뮬레이터가 만든 "on"은 잇지 않는다
    await say(store, "살려주세요")
    await say(store, "살려주세요")
    assert store.state["overlay"] == "emergency"


async def test_device_reported_on_is_carried_over_reset(store):
    await go(store, "person_sensor", {"available": True})                     # 감지기가 실제로 켜져 있다고 기기가 알림
    await go(store, "person_detected", {"present": True}, role="sim")
    await go(store, "reset", {"scenario": "normal"}, role="sim")
    assert store.state["safety"]["person_sensor"] == "on"                     # 기기 사실은 이어 간다
    await say(store, "살려주세요")
    assert store.state["safety"]["safety_word_hits"] == []                    # 켜져 있고 사람이 없으면 무시 (TV 오작동 방지)


# ================================================================ server-3: 제안 중 이유가 든 거절
@pytest.mark.parametrize("text", ["피곤해서 싫어", "졸려서 싫어", "피곤해서 싫은데"])
async def test_tired_refusal_during_offer_goes_straight_to_break(store, text):
    await arrive(store)
    calls = store.llm.calls
    res = await say(store, text)
    st = store.state
    assert st["phase"] == "break" and st["overlay"] == "refusal", text
    assert says(res) == ["피곤하구나. 5분만 쉬었다가 하자."] and store.llm.calls == calls and st["refusal"]["count"] == 1
    assert offer(store) is None


@pytest.mark.parametrize("text", ["어려워서 싫어", "뭐부터 할지 몰라서 싫어"])
async def test_dont_know_refusal_during_offer_goes_straight_to_pick(store, text):
    await arrive(store)
    calls = store.llm.calls
    res = await say(store, text)
    st = store.state
    assert st["overlay"] == "refusal" and st["refusal"]["mode"] == "pick", text
    assert len(says(res)) == 1 and says(res)[0].startswith("같이 골라보자.") and store.llm.calls == calls


async def test_plain_dislike_and_tired_talk_during_offer_unchanged(store):
    await arrive(store)
    res = await say(store, "싫어")                                            # 이유 없는 '싫어'는 그 퀘스트만 거절 (지금처럼)
    assert says(res) == ["그럼 " + OFFER_BOOK] and store.state["overlay"] is None
    await go(store, "reset", {"scenario": "normal"}, role="sim")
    await arrive(store)
    await say(store, "피곤해")                                                # 거절 낱말이 없으면 대화 (지금처럼)
    assert store.state["overlay"] is None and store.state["phase"] == "quest_select"


# ================================================================ server-4: "싫어, 책 할래"
@pytest.mark.parametrize("text", ["싫어 책 할래", "싫어, 책 할래", "장난감 싫어 책 할래", "장난감 말고 책 할래", "안 해 책 할래",
                                  "그거 말고 독서 퀴즈"])
async def test_declining_offer_and_naming_another_quest_starts_that_quest(store, text):
    await arrive(store)
    assert offer(store)["quest_id"] == "q_toy"
    calls = store.llm.calls
    res = await say(store, text)
    st = store.state
    assert st["active_quest_id"] == "q_book" and st["phase"] == "quest_running", text
    assert st["refusal"]["count"] == 0 and st["overlay"] is None and store.llm.calls == calls
    assert len(says(res)) == 1 and quest(store, "q_book")["self_started"] is True and offer(store) is None


@pytest.mark.parametrize("text, picked", [
    ("싫어 책 할래", "q_book"), ("아니 책", "q_book"), ("싫어 구름빵 읽을래", "q_book"), ("아니 책을 먼저 할래", "q_book"),
    ("장난감 싫어 독서 퀴즈 하자", "q_book"),
    ("아니 책 재미없어", None), ("아니 책은 어디 있어", None), ("독서 싫어", None), ("책 할래", None), ("싫어", None),
    ("책 말고 장난감 할래", None), ("싫어 책 할래?", None),
])
async def test_other_quest_chosen_rule(store, text, picked):
    await arrive(store)
    got = state._other_quest_chosen(store.state, offer(store), text)
    assert (got or {}).get("id") == picked, text


async def test_disliking_a_quest_that_was_not_offered_still_opens_refusal(store):
    await arrive(store)
    await say(store, "독서 싫어")                                             # 이름 뒤에 싫다는 말 → 고른 것이 아니다 (지금처럼)
    assert store.state["overlay"] == "refusal" and store.state["active_quest_id"] is None


# ================================================================ server-5: 순서 제안 위에 나온 퀘스트 제안
@pytest.mark.parametrize("first", ["아무거나", "뭐부터 하지"])
async def test_quest_offer_ends_live_order_suggestion(store, first):
    await arrive(store, mood="tired")
    assert store.state["refusal"]["pending_suggestion"]
    before = order(store)
    res = await say(store, first)
    assert says(res)[-1].endswith(OFFER_TOY) and offer(store)["quest_id"] == "q_toy"
    assert store.state["refusal"]["pending_suggestion"] is None               # 살아 있는 질문은 하나만
    await say(store, "응")
    assert store.state["active_quest_id"] == "q_toy"                          # Temi 가 방금 이름을 부른 퀘스트가 시작된다
    assert [(i, r) for i, _, r in order(store)] == [(i, r) for i, _, r in before]   # 순서 변경 기록 없음


async def test_declined_call_offer_then_yes_starts_offered_quest_not_suggestion(store):
    await arrive(store, mood="tired")
    await say(store, "엄마가 책 먼저 읽으라고 했는데")
    assert offer(store)["kind"] == "call"
    res = await say(store, "아니")
    assert says(res) == ["알겠어! 그럼 " + OFFER_TOY] and store.state["refusal"]["pending_suggestion"] is None
    await say(store, "응")
    assert store.state["active_quest_id"] == "q_toy" and quest(store, "q_book")["reason_changed"] is None


# ================================================================ server-6: 늦게 온 parse_choice
LATE_RESULTS = [{"quest_id": None, "wants_refuse": False, "speech": "어떤 걸 먼저 할래?"},
                {"quest_id": "q_toy", "wants_refuse": False, "speech": "좋아!"},
                {"quest_id": None, "wants_refuse": True, "speech": "하기 싫어?"}]


def _pending_choice(store, clock, text="뭐부터 하지"):
    r1 = apply(store.state, "temi", "child_say", {"text": text}, clock.now())
    req = r1.llm_requests[0]
    assert req["fn"] == "parse_choice" and req["ctx"]["turn"] == r1.state["dialog"]["turn"]
    return r1, req


def _late(state_, req, result, clock):
    return apply(state_, "llm", req["then"], {"result": result, "ctx": req["ctx"]}, clock.now())


@pytest.mark.parametrize("result", LATE_RESULTS)
async def test_late_parse_choice_is_dropped_after_child_refused_by_voice(store, clock, result):
    await arrive(store)
    r1, req = _pending_choice(store, clock)
    r2 = apply(r1.state, "temi", "child_say", {"text": "하기 싫어"}, clock.now())
    late = _late(r2.state, req, result, clock)
    st = late.state
    assert says(late) == [] and st["overlay"] == "refusal" and st["refusal"]["mode"] is None
    assert reason_choices(st) == REASONS and st["active_quest_id"] is None and st["refusal"]["count"] == 1
    assert st["dialog"]["temi_says"] == ASK_REASON


@pytest.mark.parametrize("result", LATE_RESULTS)
async def test_late_parse_choice_is_dropped_after_refuse_button(store, clock, result):
    await arrive(store)
    r1, req = _pending_choice(store, clock)
    r2 = apply(r1.state, "temi", "refuse", {}, clock.now())                   # 버튼은 turn 을 올리지 않는다
    late = _late(r2.state, req, result, clock)
    st = late.state
    assert says(late) == [] and st["overlay"] == "refusal" and reason_choices(st) == REASONS
    assert st["active_quest_id"] is None and st["refusal"]["count"] == 1


@pytest.mark.parametrize("result", LATE_RESULTS[:2])
async def test_late_parse_choice_is_dropped_after_card_press(store, clock, result):
    await arrive(store)
    r1, req = _pending_choice(store, clock)
    r2 = apply(r1.state, "temi", "choose_quest", {"quest_id": "q_book"}, clock.now())
    late = _late(r2.state, req, result, clock)
    st = late.state
    assert says(late) == [] and st["active_quest_id"] is None
    assert [ch["payload"] for ch in st["dialog"]["choices"] if ch.get("cmd") == "start_quest"] == [{"quest_id": "q_book"}]


async def test_late_parse_choice_does_not_start_a_quest_declined_meanwhile(store, clock):
    await arrive(store)
    r1, req = _pending_choice(store, clock, "장난감 할까")
    r2 = apply(r1.state, "temi", "offer_answer", {"accept": False}, clock.now())     # [다른 거 할래] → 독서 제안
    assert r2.state["dialog"]["pending_offer"]["quest_id"] == "q_book"
    late = _late(r2.state, req, LATE_RESULTS[1], clock)
    assert says(late) == [] and late.state["active_quest_id"] is None
    assert late.state["dialog"]["pending_offer"]["quest_id"] == "q_book"


async def test_parse_choice_on_time_still_works_with_start_button_on_screen(store, clock):
    await arrive(store)
    await go(store, "choose_quest", {"quest_id": "q_toy"})                     # 「시작」 버튼이 떠 있는 채로
    await say(store, "아니 독서 할래")                                         # 다른 퀘스트를 말로 고른다 (지금처럼)
    assert store.state["active_quest_id"] == "q_book"


# ================================================================ server-7: short_answer 의 떨어진 부정·나중
@pytest.mark.parametrize("text, ans", [
    ("나중에 할래", None), ("이따 할래", None), ("있다가 할게", None), ("내일 할래", None),
    ("전화 안 할래", "no"), ("지금은 안 할래", "no"), ("난 안 할래", "no"), ("전화 안 걸어", "no"), ("안 할래", "no"),
    ("전화 안 해", "no"), ("안 좋아", "no"),
    ("응 전화해 줘", "yes"), ("걸어 줘", "yes"), ("할래", "yes"), ("응", "yes"), ("좋아", "yes"), ("아니", "no"), ("싫어", "no"),
    ("못 찾겠어", None), ("안 보여", None), ("응 내일 필요해", "yes"),
])
def test_short_answer_reads_separated_negation_and_later(text, ans):
    assert short_answer(text) == ans, text


async def test_later_on_pick_screen_does_not_start_a_quest(store):
    await arrive(store)
    await say(store, "뭐부터 할지 모르겠어서 하기 싫어")
    assert store.state["refusal"]["mode"] == "pick"
    await say(store, "나중에 할래")
    assert store.state["active_quest_id"] is None and store.state["phase"] == "quest_select"


@pytest.mark.parametrize("text", ["전화 안 할래", "지금은 안 할래", "나중에 할래"])
async def test_negated_or_later_answer_to_call_offer_does_not_call(store, text):
    await start_toy(store)
    await say(store, "엄마가 이거 다른 데 두라고 했는데")
    assert offer(store)["kind"] == "call"
    res = await say(store, text)
    st = store.state
    assert st["call"]["status"] == "none" and st["overlay"] != "call" and acts(res, "call") == [], text
    assert offer(store) is None


async def test_negated_answer_to_order_suggestion_is_not_an_accept(store):
    await arrive(store, mood="tired")
    before = order(store)
    res = await say(store, "지금은 안 할래")
    assert order(store) == before and not any(x.startswith("좋아,") for x in says(res))


# ================================================================ server-8: 테스트 env 고정
def test_conftest_pins_env_so_dotenv_cannot_change_test_defaults(tmp_path):
    from dotenv import load_dotenv
    keys = ("LOOK_DIR_SIGN", "PUBLIC_BASE_URL", "CALL_CONTACT_PARENT", "CALL_CONTACT_SECOND")
    saved = {k: os.environ.get(k) for k in keys}
    fake = tmp_path / "fake.env"
    fake.write_text("LOOK_DIR_SIGN=-1\nPUBLIC_BASE_URL=http://10.9.9.9:1234\nCALL_CONTACT_PARENT=someone\nCALL_CONTACT_SECOND=other\n",
                    encoding="utf-8")
    try:
        load_dotenv(fake, override=False)        # app.main 이 poc/.env 를 이렇게 읽는다 — 이미 있는 값은 덮지 않는다
        assert state._look_dir_sign() == 1
        assert lan._public_base() is None
        from app.seed import _call_contacts
        assert _call_contacts() == {"parent": "admin", "second": None}
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


# ================================================================ ux_safety-3: 모두 거절한 뒤의 순환
async def test_no_after_every_offer_declined_opens_refusal_instead_of_looping(store):
    await arrive(store)
    r1 = await say(store, "아니")
    r2 = await say(store, "아니")
    assert says(r1) == ["그럼 " + OFFER_BOOK] and says(r2) == [OFFER_NONE] and offer(store) is None
    calls = store.llm.calls
    r3 = await say(store, "아니")
    st = store.state
    assert st["overlay"] == "refusal" and st["refusal"]["count"] == 1 and says(r3) == [ASK_REASON]
    assert not any(FIRST_OFFER in x for x in says(r3))                        # 두 턴 전에 거절한 제안을 되풀이하지 않는다
    assert store.llm.calls == calls and reason_choices(st) == REASONS


async def test_voice_no_after_button_declines_opens_refusal(store):
    await arrive(store)
    await go(store, "offer_answer", {"accept": False})
    await go(store, "offer_answer", {"accept": False})
    assert offer(store) is None
    res = await say(store, "음 별로")
    assert store.state["overlay"] == "refusal" and store.state["refusal"]["count"] == 1 and says(res) == [ASK_REASON]


async def test_repeated_no_reaches_parent_notice_instead_of_endless_offers(store):
    await arrive(store)
    seen = []
    for _ in range(12):
        res = await say(store, "아니")
        seen.extend(says(res))
        if store.state["overlay"] == "refusal":
            await go(store, "refusal_reason", {"reason": "just_no"})
            if store.state["refusal"]["mode"] == "tiny":
                await go(store, "refusal_tiny", {"option": "later"})
                await go(store, "break_done")
        if store.state["refusal"]["count"] >= 3:
            break
    assert store.state["refusal"]["count"] >= 3
    assert any(n["title"] == "거절이 계속돼요" for n in store.state["parent"]["notifications"])


async def test_choosing_words_after_every_offer_declined_offer_again(store):
    await arrive(store)
    await say(store, "다른 거")
    await say(store, "다른 거")
    res = await say(store, "아무거나 할래")
    assert says(res)[-1].endswith(OFFER_TOY) and offer(store)["quest_id"] == "q_toy" and store.state["overlay"] is None


async def test_ack_after_every_offer_declined_does_not_repeat_first_offer(store):
    await arrive(store)
    await say(store, "다른 거")
    await say(store, "다른 거")
    res = await say(store, "응")                                              # '말해 줘'에 대한 대답 — 다시 제안하지 않는다
    assert says(res) == [PICK_GUIDE] and offer(store) is None and store.state["overlay"] is None
    res = await say(store, "독서 할래")                                        # 이름으로 고르기는 그대로
    assert store.state["active_quest_id"] == "q_book"


async def test_card_press_after_every_offer_declined_clears_exhausted_state(store):
    await arrive(store)
    await say(store, "다른 거")
    await say(store, "다른 거")
    assert store.state["dialog"]["offer_exhausted"] is True
    await go(store, "choose_quest", {"quest_id": "q_book"})
    assert store.state["dialog"]["offer_exhausted"] is False
    await say(store, "아니")                                                  # 「시작」 화면의 '아니'는 거절 화면을 열지 않는다
    assert store.state["overlay"] is None


# ================================================================ ux_safety-4: 제안 꼬리 간격
async def test_offer_tail_on_first_reply_then_rests_two_turns(store, monkeypatch):
    await arrive(store)
    n = {"i": 0}

    async def converse(utterance, context):
        n["i"] += 1
        return {"intent": "chat", "speech": f"우와, {n['i']}번째 이야기구나!", "offer": "none"}

    monkeypatch.setattr(store.llm, "converse", converse)
    lines = []
    for text in ("오늘 학교에서 그림 그렸어", "친구랑 놀았어", "급식에 카레 나왔어", "체육 시간에 달리기 했어", "선생님이 칭찬해 줬어"):
        lines.append(says(await say(store, text))[-1])
    assert [x.endswith(OFFER_TOY) for x in lines] == [True, False, False, True, False]
    assert offer(store)["quest_id"] == "q_toy" and offer_cmds(store)          # 제안과 버튼은 계속 남는다


async def test_yes_after_reply_without_tail_is_chat_but_button_still_accepts(store, monkeypatch):
    await arrive(store)
    heard = []

    async def converse(utterance, context):
        heard.append(utterance)
        return {"intent": "chat", "speech": f"그랬구나, {len(heard)}!", "offer": "none"}

    monkeypatch.setattr(store.llm, "converse", converse)
    await say(store, "오늘 학교에서 그림 그렸어")                              # 꼬리 붙음
    await say(store, "친구랑 놀았어")                                          # 꼬리 없음
    await say(store, "응")                                                    # 제안의 대답이 아니다 → 대화
    assert store.state["active_quest_id"] is None and heard[-1] == "응"
    await go(store, "offer_answer", {"accept": True})
    assert store.state["active_quest_id"] == "q_toy"


async def test_immediate_action_replies_have_no_offer_tail(store):
    await arrive(store)
    await go(store, "robot_arrived", {"location": "entrance"})
    for text, line in (("한 바퀴 돌아", "빙글!"), ("멈춰", "멈췄어."), ("고개 들어", "이렇게?"), ("뒤로 돌아", "뒤로 돌게!")):
        res = await say(store, text)
        assert says(res) == [line], text
    res = await say(store, "날 봐")
    assert says(res) == [wording.LOOK_UNKNOWN_LINE]
    assert offer(store)["quest_id"] == "q_toy" and offer_cmds(store)


async def test_arrival_line_after_child_move_still_carries_offer(store):
    await arrive(store)
    await go(store, "robot_arrived", {"location": "entrance"})
    await say(store, "거실로 가")
    res = await go(store, "robot_arrived", {"location": "living"})
    assert says(res) == ["거실이야! " + OFFER_TOY]
    await say(store, "응")
    assert store.state["active_quest_id"] == "q_toy"


def test_mock_keep_talking_lines_are_questions():
    assert llm.CHAT_DEFAULT[0].endswith("?") and state.CHAT_ALT[0].endswith("?")
    assert all("더 얘기해 줘." not in x for x in llm.CHAT_DEFAULT + state.CHAT_ALT)


async def test_yes_after_mock_keep_talking_line_does_not_start_quest(store):
    await arrive(store)
    res = await say(store, "오늘 친구가 넘어졌어")
    assert says(res)[-1].endswith("?") and OFFER_TOY not in says(res)[-1]     # 되물음에는 제안을 붙이지 않는다
    res = await say(store, "응")
    assert store.state["active_quest_id"] is None and acts(res, "goto") == []


# ================================================================ ux_safety-5: 날 봐 안내
def test_look_unknown_line_names_a_phrase_that_works():
    assert "'헤이 테미, 날 봐'" in wording.LOOK_UNKNOWN_LINE


async def test_look_hint_is_said_once_then_short_reply(store, clock):
    res = await say(store, "날 봐")
    assert says(res) == [wording.LOOK_UNKNOWN_LINE] and acts(res) == [{"action": "look", "turn": None}]
    clock.advance(seconds=10)
    res = await say(store, "날 봐")
    assert says(res) == [LOOK_KNOWN] and acts(res) == [{"action": "look", "turn": None}]
    clock.advance(seconds=state.LOOK_HINT_AGAIN_SEC + 1)
    res = await say(store, "날 봐")
    assert says(res) == [wording.LOOK_UNKNOWN_LINE]                           # 한참 뒤에는 다시 안내


async def test_hint_then_hey_temi_look_turns_toward_child(store, clock):
    await say(store, "날 봐")
    clock.advance(seconds=5)
    await go(store, "wake_heard", {"direction": 150})                         # "헤이 테미, 날 봐"
    res = await say(store, "날 봐")
    assert acts(res) == [{"action": "look", "turn": 150}] and says(res) == [LOOK_KNOWN]


# ================================================================ ux_safety-6: 숫자·영문·괄호로 끝나는 제목의 조사
@pytest.mark.parametrize("fn, word, out", [
    (wording.with_, "숙제 1", "숙제 1이랑"), (wording.subject, "숙제 1", "숙제 1이"), (wording.with_, "숙제 2", "숙제 2랑"),
    (wording.subject, "숙제 2", "숙제 2가"), (wording.subject, "숙제 3", "숙제 3이"), (wording.subject, "숙제 10", "숙제 10이"),
    (wording.with_, "Reading", "Reading이랑"), (wording.subject, "Piano", "Piano가"), (wording.obj, "Book", "Book을"),
    (wording.with_, "방 정리(10분)", "방 정리(10분)이랑"), (wording.subject, "수학 익힘책!", "수학 익힘책!이"),
    (wording.toward, "바구니 1", "바구니 1로"), (wording.toward, "바구니 2", "바구니 2로"), (wording.toward, "바구니 3", "바구니 3으로"),
    (wording.toward, "Hall", "Hall로"),
    (wording.with_, "독서 퀴즈", "독서 퀴즈랑"), (wording.with_, "물감", "물감이랑"), (wording.toward, "거실", "거실로"),
    (wording.toward, "부엌", "부엌으로"), (wording.copula, "1번 상자", "1번 상자야"), (wording.subject, "", "가"),
])
def test_josa_for_digits_english_and_brackets(fn, word, out):
    assert fn(word) == out


def test_quest_offer_line_with_numbered_titles():
    assert wording.quest_offer_line("enter", ["숙제 1", "숙제 2"], "숙제 1", False) == "오늘은 숙제 1이랑 숙제 2가 있어. 숙제 1부터 해볼까?"
    assert wording.quest_offer_line("enter", ["숙제 1"], "숙제 1", False) == "오늘은 숙제 1이 있어. 숙제 1 해볼까?"
    assert wording.quest_offer_line("status", ["Reading", "독서 퀴즈"], "Reading", False, score=0) == \
        "Reading이랑 독서 퀴즈가 남았어. 지금 0점이야. Reading부터 해볼까?"


# ================================================================ ux_safety-7: 기록 파일의 연락처 이름
def _rows(directory):
    return [json.loads(x) for f in sorted(directory.glob("events-*.jsonl")) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]


async def test_event_log_keeps_contact_names_out_of_the_file(clock, tmp_path):
    store = Store(llm=MockLLM(), clock=clock, scenario="normal", eventlog=EventLog(directory=tmp_path, enabled=True))
    contacts = [{"name": "홍길동", "role": 1, "admin": True}, {"name": "김영희 교수", "role": 2, "admin": False}]
    await go(store, "call_contacts", {"contacts": contacts})
    await go(store, "set_call_contact", {"slot": "second", "contact": "김영희 교수"}, role="parent")
    await go(store, "set_call_contact", {"slot": "parent", "contact": "admin"}, role="parent")
    await arrive(store)
    res = await say(store, "아빠한테 전화해 줘")
    assert acts(res, "call") and acts(res, "call")[0]["contact"] == "김영희 교수"    # 화면에 가는 동작은 그대로
    assert [x["name"] for x in store.state["call"]["available"]] == ["홍길동", "김영희 교수"]   # 상태도 그대로
    raw = "".join(f.read_text(encoding="utf-8") for f in tmp_path.glob("events-*.jsonl"))
    assert "홍길동" not in raw and "김영희" not in raw
    rows = _rows(tmp_path)
    assert next(r for r in rows if r["cmd"] == "call_contacts")["payload"] == {"count": 2}
    sets = [r["payload"] for r in rows if r["cmd"] == "set_call_contact"]
    assert sets == [{"slot": "second", "contact": eventlog.NAME_HIDDEN}, {"slot": "parent", "contact": "admin"}]
    call = next(a for r in rows for a in r["robot"] if a.get("action") == "call")
    assert call["contact"] == eventlog.NAME_HIDDEN
    assert contacts[1]["name"] == "김영희 교수"                                # 받은 payload 를 고치지 않는다


def test_event_log_redact_helpers_do_not_mutate_inputs():
    payload = {"contacts": [{"name": "홍길동"}]}
    assert eventlog.redact("call_contacts", payload) == {"count": 1} and payload == {"contacts": [{"name": "홍길동"}]}
    assert eventlog.redact("call_contacts", {"contacts": "이상한 값"}) == {"count": 0}
    assert eventlog.redact("set_call_contact", {"slot": "second", "contact": None}) == {"slot": "second", "contact": None}
    assert eventlog.redact("child_say", {"text": "안녕"}) == {"text": "안녕"}
    assert eventlog.redact("call_native", {"state": "STARTED", "session": "s1", "name": "홍길동"}) == \
        {"state": "STARTED", "session": "s1", "name": eventlog.NAME_HIDDEN}
    assert eventlog.redact("call_native", {"state": "dialing", "session": "s1"}) == {"state": "dialing", "session": "s1"}
    actions = [{"action": "call", "contact": "홍길동", "who": "아빠"}, {"action": "call", "contact": "admin"}, {"action": "goto", "location": "living"}]
    out = eventlog.redact_robot(actions)
    assert out == [{"action": "call", "contact": eventlog.NAME_HIDDEN, "who": "아빠"}, {"action": "call", "contact": "admin"},
                   {"action": "goto", "location": "living"}]
    assert actions[0]["contact"] == "홍길동"


# ================================================================ ux_safety-8: 이 컴퓨터에서만 열린 서버의 주소
def _listening_socket():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    return s, s.getsockname()[1]


def test_lan_reachable_checks_a_local_tcp_port():
    lan.clear_reach_cache()
    s, port = _listening_socket()
    try:
        assert lan.reachable("127.0.0.1", port) is True
    finally:
        s.close()
    lan.clear_reach_cache()
    assert lan.reachable("127.0.0.1", port) is False                          # 닫힌 포트


def test_lan_info_is_null_with_note_when_server_is_loopback_only(monkeypatch):
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    monkeypatch.setattr(lan, "local_ipv4", lambda: "192.168.0.23")
    asked = []

    def closed(ip, port):
        asked.append((ip, port))
        return False

    monkeypatch.setattr(lan, "reachable", closed)
    got = lan.info("127.0.0.1", 8010)
    assert got == {"ip": None, "parent_url": None, "temi_url": None, "sim_url": None, "note": "loopback_only"}
    assert asked == [("192.168.0.23", 8010)]
    monkeypatch.setattr(lan, "reachable", lambda ip, port: True)
    assert lan.info("localhost", 8010) == {"ip": "192.168.0.23", "parent_url": "http://192.168.0.23:8010/parent/",
                                           "temi_url": "http://192.168.0.23:8010/temi/", "sim_url": "http://192.168.0.23:8010/sim/"}


def test_lan_info_does_not_probe_request_host_or_public_base(monkeypatch):
    def boom(ip, port):
        raise AssertionError("확인할 필요가 없는 주소예요")

    monkeypatch.setattr(lan, "reachable", boom)
    monkeypatch.setattr(lan, "local_ipv4", lambda: "192.168.0.23")
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    assert lan.info("172.17.69.4", 8000)["ip"] == "172.17.69.4"               # 그 주소로 이미 열렸다
    assert lan.info("127.0.0.1", None)["ip"] == "192.168.0.23"                # 포트를 모르면 확인하지 않는다
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://10.0.0.5:9000")
    assert lan.info("127.0.0.1", 8000)["ip"] == "10.0.0.5"
