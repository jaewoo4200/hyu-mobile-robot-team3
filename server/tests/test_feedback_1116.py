"""SPEC 16 팀원 실기기 체크리스트 피드백 반영 (2026-11-16, 서버):
16.1 이유 없는 거절은 묻기만 · 16.2 퀘스트를 이름으로 제안(pending_offer.kind quest) · 16.3 안전 단어(word_prompt_until·
person_sensor) · 16.4 wake_heard → look turn · 16.7 /api/health.lan · 16.8 기록 파일·client_log. LLM·날씨는 mock(네트워크 없음)."""
import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import intents, lan, rules, wording
from app.clock import iso
from app.eventlog import EventLog
from app.llm import MockLLM
from app.main import Store, create_app
from app.state import _converse_context, apply
from app.weather import WeatherService
from tests.conftest import arrive, events_of, go, quest, start_book, start_toy

ASK_REASON = "오늘은 하기 싫어? 괜찮아, 이유를 알려 줄래?"
OFFER_TOY = "장난감 구조대부터 해볼까?"
OFFER_BOOK = "독서 퀴즈부터 해볼까?"
FIRST_OFFER = "오늘은 장난감 구조대랑 독서 퀴즈가 있어. " + OFFER_TOY
LOOK_KNOWN = "응, 보고 있어!"
LOOK_UNKNOWN = "응! 내 앞에 있으면 보고 있을게. 뒤에 있으면 '헤이 테미, 날 봐' 하고 불러 줘."   # 리뷰 뒤 보강: 실제로 통하는 말로


def says(res):
    return [e["text"] for e in events_of(res, "say")]


def acts(res, action=None):
    return [r for r in res.robot_actions if action is None or r["action"] == action]


async def say(store, text, role="temi"):
    return await go(store, "child_say", {"text": text}, role=role)


def offer(store):
    return store.state["dialog"]["pending_offer"]


def offer_cmds(store):
    return [(ch["label"], ch["payload"]) for ch in store.state["dialog"]["choices"] if ch.get("cmd") == "offer_answer"]


# ================================================================ 16.1 거절
@pytest.mark.parametrize("text, hint", [
    ("하기 싫어", None), ("싫어", None), ("안 해", None), ("나 오늘 진짜 하기 싫어", None), ("그만할래", None),
    ("하기싫어", None), ("하기 싫어요", None), ("안 할래", None), ("안 할 거야", None), ("그냥 하기 싫어", None),
    ("이거 하기 싫단 말이야", None), ("테미야 나 지금 하기 싫어", None), ("아 진짜 안 해", None), ("그만", None),
    ("독서 퀴즈 하기 싫어", None), ("아무것도 하기 싫어", None), ("몰라 하기 싫어", None), ("안 피곤해 그냥 하기 싫어", None),
    ("그냥", None), ("그냥 싫어", None), ("몰라 그냥", None), ("", None),
    ("피곤해서 하기 싫어", "tired"), ("졸려 안 할래", "tired"), ("힘들어서 못 하겠어", "tired"), ("피곤해", "tired"),
    ("쉬고 싶어", "tired"),
    ("뭐부터 할지 모르겠어 하기 싫어", "dont_know"), ("어떻게 하는지 몰라서 하기 싫어", "dont_know"),
    ("뭐부터 할지 모르겠어", "dont_know"), ("너무 어려워 안 할래", "dont_know"),
    ("책 재미없어서 하기 싫어", "other"), ("배고파서 못 하겠어", "other"), ("아파서 하기 싫어", "other"),
    ("놀고 싶어서 하기 싫어", "other"), ("게임하고 싶어 안 할래", "other"),
])
def test_refusal_reason_hint_table(text, hint):
    assert intents.refusal_reason_hint(text) == hint, text


@pytest.mark.parametrize("text, plain", [
    ("그냥", True), ("그냥 싫어", True), ("싫어", True), ("몰라 그냥", True), ("몰라", True), ("하기 싫어", True), ("안 해", True),
    ("응", False), ("음", False), ("배고파", False), ("피곤해", False), ("책이 재미없어", False),
])
def test_plain_refusal(text, plain):
    assert intents.plain_refusal(text) is plain, text


@pytest.mark.parametrize("text", ["하기 싫어", "안 해", "나 오늘 진짜 하기 싫어", "그만할래", "그만", "하기 싫어요", "안 할래"])
async def test_refusal_without_reason_only_asks_and_calls_no_llm(store, text):
    await arrive(store)
    await go(store, "robot_arrived", {"location": "entrance"})      # 서 있을 때의 '그만'은 멈춤이 아니라 거절 말 (12.5)
    calls = store.llm.calls
    res = await say(store, text)
    st = store.state
    assert says(res) == [ASK_REASON], text                       # 말은 한 번 — 이유 질문만
    assert res.llm_requests == [] and store.llm.calls == calls   # LLM 을 부르지 않는다
    assert st["overlay"] == "refusal" and st["refusal"]["mode"] is None and st["phase"] == "quest_select"
    assert st["dialog"]["thinking"] is False and st["dialog"]["listening"] is True
    assert [ch["payload"]["reason"] for ch in st["dialog"]["choices"]] == ["tired", "dont_know", "just_no"]
    assert st["dialog"]["pending_offer"] is None                  # 거절 화면이 열리면 퀘스트 제안은 지운다 (16.2)


@pytest.mark.parametrize("text", ["하기 싫어", "싫어", "아 싫어"])
async def test_refusal_without_reason_during_quest_stays_until_child_picks(store, text):
    await start_toy(store)
    calls = store.llm.calls
    res = await say(store, text)
    assert says(res) == [ASK_REASON] and store.llm.calls == calls
    assert store.state["overlay"] == "refusal" and store.state["refusal"]["mode"] is None
    res = await go(store, "refusal_reason", {"reason": "just_no"})    # 아이가 버튼으로 골라야 넘어간다
    assert store.state["refusal"]["mode"] == "tiny" and len(says(res)) == 1


async def test_refusal_with_tired_reason_goes_straight_to_break_with_one_line(store):
    await arrive(store)
    calls = store.llm.calls
    res = await say(store, "피곤해서 하기 싫어")
    st = store.state
    assert says(res) == ["피곤하구나. 5분만 쉬었다가 하자."]         # 이유를 다시 묻지 않는다
    assert st["phase"] == "break" and st["overlay"] == "refusal" and st["refusal"]["last_reason"] == "tired"
    assert st["refusal"]["count"] == 1 and store.llm.calls == calls


async def test_refusal_with_dont_know_reason_goes_straight_to_pick(store):
    await arrive(store)
    calls = store.llm.calls
    res = await say(store, "뭐부터 할지 모르겠어 하기 싫어")
    st = store.state
    assert len(says(res)) == 1 and says(res)[0].startswith("같이 골라보자.")
    assert st["overlay"] == "refusal" and st["refusal"]["mode"] == "pick" and store.llm.calls == calls


async def test_refusal_with_other_reason_shows_quiet_screen_then_llm_decides(store, clock):
    await arrive(store)
    now = clock.now()
    r1 = apply(store.state, "temi", "child_say", {"text": "책 재미없어서 하기 싫어"}, now)
    assert says(r1) == []                                           # 이유 질문을 말하지 않는다
    assert r1.state["overlay"] == "refusal" and r1.state["refusal"]["mode"] is None
    assert r1.state["dialog"]["temi_says"] == "그렇구나." and r1.state["dialog"]["thinking"] is True
    assert r1.state["dialog"]["pending_offer"] is None
    req = r1.llm_requests[0]
    assert [x["fn"] for x in r1.llm_requests] == ["classify_refusal"]
    assert req["ctx"]["turn"] == r1.state["dialog"]["turn"]
    r2 = apply(r1.state, "llm", req["then"], {"result": {"reason": "other", "action": "tiny_step",
                                                         "speech": "책이 재미없었구나. 그럼 딱 한 문제만 해볼까?"},
                                              "ctx": req["ctx"]}, now)
    assert says(r2) == ["책이 재미없었구나. 그럼 딱 한 문제만 해볼까?"] and r2.state["refusal"]["mode"] == "tiny"


async def test_late_classify_result_is_dropped_when_child_spoke_again(store, clock):
    await arrive(store)
    now = clock.now()
    r1 = apply(store.state, "temi", "child_say", {"text": "책 재미없어서 하기 싫어"}, now)
    req = r1.llm_requests[0]
    r2 = apply(r1.state, "temi", "child_say", {"text": "배가 좀 고파서 그래"}, now)   # 그 사이 아이가 또 말했다 (이유가 든 말 — 군말은 LLM 에 가지 않는다)
    late = apply(r2.state, "llm", req["then"], {"result": {"reason": "just_no", "action": "tiny_step", "speech": "그런 날도 있어."},
                                                "ctx": req["ctx"]}, now)
    assert says(late) == [] and late.state["refusal"]["mode"] is None          # 늦은 결과는 화면을 넘기지 않는다
    assert late.state["overlay"] == "refusal"
    req2 = r2.llm_requests[0]                                                   # 새 말의 결과는 받는다
    ok = apply(late.state, "llm", req2["then"], {"result": {"reason": "just_no", "action": "tiny_step"}, "ctx": req2["ctx"]}, now)
    assert ok.state["refusal"]["mode"] == "tiny" and len(says(ok)) == 1


async def test_late_classify_result_is_dropped_after_reason_button(store, clock):
    await arrive(store)
    now = clock.now()
    r1 = apply(store.state, "temi", "child_say", {"text": "책 재미없어서 하기 싫어"}, now)
    req = r1.llm_requests[0]
    r2 = apply(r1.state, "temi", "refusal_reason", {"reason": "tired"}, now)
    assert r2.state["phase"] == "break"
    late = apply(r2.state, "llm", req["then"], {"result": {"reason": "just_no", "action": "tiny_step"}, "ctx": req["ctx"]}, now)
    assert says(late) == [] and late.state["phase"] == "break" and late.state["refusal"]["mode"] is None


@pytest.mark.parametrize("text, mode, phase", [
    ("피곤해", None, "break"), ("졸려", None, "break"),
    ("뭐부터 할지 모르겠어", "pick", "quest_select"),
    ("그냥", "tiny", "quest_select"), ("그냥 싫어", "tiny", "quest_select"), ("싫어", "tiny", "quest_select"),
    ("몰라 그냥", "tiny", "quest_select"),
])
async def test_reason_by_voice_on_refusal_screen_uses_rules(store, text, mode, phase):
    await arrive(store)
    await go(store, "refuse")
    calls = store.llm.calls
    res = await say(store, text)
    st = store.state
    assert st["refusal"]["mode"] == mode and st["phase"] == phase, text
    assert len(says(res)) == 1 and res.llm_requests == [] and store.llm.calls == calls


async def test_other_words_on_refusal_screen_still_go_to_llm(store, clock):
    await arrive(store)
    await go(store, "refuse")
    r = apply(store.state, "temi", "child_say", {"text": "배가 좀 고파서 그래"}, clock.now())
    assert [x["fn"] for x in r.llm_requests] == ["classify_refusal"] and says(r) == []
    assert r.llm_requests[0]["ctx"]["turn"] == r.state["dialog"]["turn"]


# ================================================================ 16.2 퀘스트를 이름으로 제안
def test_quest_offer_wording():
    assert wording.quest_offer_line("enter", ["독서 퀴즈", "장난감 구조대"], "독서 퀴즈", False) == \
        "오늘은 독서 퀴즈랑 장난감 구조대가 있어. 독서 퀴즈부터 해볼까?"
    assert wording.quest_offer_line("enter", ["독서 퀴즈", "물감 가방에 넣기"], "독서 퀴즈", True) == \
        "이제 독서 퀴즈랑 물감 가방에 넣기가 남았어. 독서 퀴즈부터 해볼까?"
    assert wording.quest_offer_line("enter", ["장난감 구조대"], "장난감 구조대", True) == "이제 장난감 구조대만 남았어. 장난감 구조대 해볼까?"
    assert wording.quest_offer_line("enter", ["물감"], "물감", False) == "오늘은 물감이 있어. 물감 해볼까?"      # 받침 → 이
    assert wording.quest_offer_line("next", ["독서 퀴즈", "장난감 구조대"], "독서 퀴즈", False) == "그럼 독서 퀴즈부터 해볼까?"
    assert wording.quest_offer_line("accepted", ["독서 퀴즈", "장난감 구조대"], "독서 퀴즈", False) == \
        "좋아, 독서 퀴즈부터 하자! 바로 시작할까?"
    assert wording.quest_offer_line("status", ["장난감 구조대", "독서 퀴즈"], "장난감 구조대", False, score=30) == \
        "장난감 구조대랑 독서 퀴즈가 남았어. 지금 30점이야. 장난감 구조대부터 해볼까?"
    assert wording.offer_question("독서 퀴즈", only=False) == "독서 퀴즈부터 해볼까?"
    assert wording.offer_question("독서 퀴즈", only=True) == "독서 퀴즈 해볼까?"
    assert wording.order_choice_line(["장난감 구조대", "독서 퀴즈"]) == "알겠어, 네가 정하자! 장난감 구조대랑 독서 퀴즈 중에 뭐부터 할래?"


async def test_entering_quest_select_offers_first_quest_by_name(store):
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    res = await go(store, "supplies_choose", {"how": "none"})
    st = store.state
    assert says(res) == ["알겠어! " + FIRST_OFFER] and st["dialog"]["listening"] is True
    o = st["dialog"]["pending_offer"]
    assert (o["kind"], o["quest_id"], o["text"], o["declined"]) == ("quest", "q_toy", OFFER_TOY, [])
    assert offer_cmds(store) == [("응, 그거 할래", {"accept": True}), ("다른 거 할래", {"accept": False})]


@pytest.mark.parametrize("text", ["응", "좋아", "그래", "할래", "해볼래", "하자", "그거", "그거 할래", "시작", "응 그거 할래"])
async def test_yes_to_quest_offer_starts_it_like_a_voice_choice(store, text):
    await arrive(store)
    calls = store.llm.calls
    res = await say(store, text)
    st = store.state
    assert st["phase"] == "quest_running" and st["active_quest_id"] == "q_toy", text
    assert quest(store, "q_toy")["self_started"] is True and st["dialog"]["pending_offer"] is None
    assert len(says(res)) == 1 and store.llm.calls == calls      # 말 한 번, LLM 없이
    assert not any(ch.get("cmd") == "offer_answer" for ch in st["dialog"]["choices"])


async def test_offer_answer_button_accepts_quest_offer(store):
    await arrive(store)
    res = await go(store, "offer_answer", {"accept": True})
    assert store.state["active_quest_id"] == "q_toy" and len(says(res)) == 1
    assert quest(store, "q_toy")["self_started"] is True


@pytest.mark.parametrize("text", ["다른 거", "다른 거 할래", "아니", "그거 말고", "딴 거 할래", "싫어", "별로"])
async def test_no_to_quest_offer_offers_next_candidate(store, text):
    await arrive(store)
    calls = store.llm.calls
    res = await say(store, text)
    o = offer(store)
    assert says(res) == ["그럼 " + OFFER_BOOK], text
    assert (o["kind"], o["quest_id"], o["declined"]) == ("quest", "q_book", ["q_toy"])
    assert store.state["phase"] == "quest_select" and store.state["overlay"] is None and store.llm.calls == calls
    assert offer_cmds(store)


async def test_declining_every_candidate_clears_offer_and_asks_openly(store):
    await arrive(store)
    await say(store, "다른 거")
    res = await go(store, "offer_answer", {"accept": False})
    assert says(res) == ["그럼 하고 싶은 걸 말해 줘. 카드를 눌러도 돼."]
    assert offer(store) is None and offer_cmds(store) == [] and store.state["dialog"]["listening"] is True
    res = await say(store, "독서 할래")                              # 이름으로 고르기는 그대로
    assert store.state["active_quest_id"] == "q_book"


@pytest.mark.parametrize("text", ["하기 싫어", "안 할래", "아무것도 하기 싫어", "안 해"])
async def test_refusing_to_do_anything_during_offer_opens_refusal(store, text):
    await arrive(store)
    res = await say(store, text)
    st = store.state
    assert st["overlay"] == "refusal" and st["dialog"]["pending_offer"] is None and st["active_quest_id"] is None
    assert says(res) == [ASK_REASON] and offer_cmds(store) == []


async def test_naming_another_quest_during_offer_starts_that_quest(store):
    await arrive(store)
    await say(store, "독서 퀴즈 할래")
    assert store.state["active_quest_id"] == "q_book" and offer(store) is None


async def test_card_press_clears_offer_and_start_button_accepts_voice(store):
    await arrive(store)
    await go(store, "choose_quest", {"quest_id": "q_book"})
    assert offer(store) is None and offer_cmds(store) == []
    assert any(ch.get("cmd") == "start_quest" for ch in store.state["dialog"]["choices"])
    calls = store.llm.calls
    res = await say(store, "응")
    assert store.state["active_quest_id"] == "q_book" and store.llm.calls == calls and len(says(res)) == 1


@pytest.mark.parametrize("text", ["시작", "시작해", "할래", "응"])
async def test_start_button_voice_words(store, text):
    await arrive(store)
    await go(store, "choose_quest", {"quest_id": "q_toy"})
    await say(store, text)
    assert store.state["active_quest_id"] == "q_toy", text


async def test_rule_chat_keeps_offer_and_reasks_it(clock):
    store = Store(llm=MockLLM(), clock=clock, scenario="normal", weather=WeatherService(provider="mock", place="안산"))
    await arrive(store)
    before = dict(offer(store))
    res = await say(store, "내일 날씨 어때?")
    line = says(res)[-1]
    assert line.startswith("내일은 ") and line.endswith(OFFER_TOY)   # 대답 뒤에 제안을 짧게 다시
    assert offer(store) == before and offer_cmds(store)             # 제안·버튼은 그대로
    res = await say(store, "지금 몇 시야?")
    assert not says(res)[-1].endswith(OFFER_TOY) and offer(store) == before   # 바로 다음 대답에는 또 붙이지 않는다 (리뷰 뒤 보강: 꼬리 간격)
    assert offer_cmds(store)                                                  # 제안·버튼은 그대로
    await go(store, "offer_answer", {"accept": True})
    assert store.state["active_quest_id"] == "q_toy"


async def test_converse_chat_keeps_offer_and_reasks_it(store, monkeypatch):
    await arrive(store)

    async def converse(utterance, context):
        return {"intent": "chat", "speech": "우와, 그림 그렸구나!", "offer": "none"}

    monkeypatch.setattr(store.llm, "converse", converse)
    res = await say(store, "오늘 학교에서 그림 그렸어")
    assert says(res) == ["우와, 그림 그렸구나! " + OFFER_TOY]
    assert offer(store)["quest_id"] == "q_toy" and offer_cmds(store)
    await say(store, "응")
    assert store.state["active_quest_id"] == "q_toy"


async def test_yes_after_temi_asked_its_own_question_is_not_an_offer_answer(store, monkeypatch):
    await arrive(store)
    seen = []

    async def converse(utterance, context):
        seen.append(utterance)
        return {"intent": "chat", "speech": "그림 그렸구나. 뭘 그렸어?", "offer": "none"}

    monkeypatch.setattr(store.llm, "converse", converse)
    res = await say(store, "오늘 학교에서 그림 그렸어")
    assert says(res) == ["그림 그렸구나. 뭘 그렸어?"]                  # 물음표로 끝나면 제안을 붙이지 않는다
    assert offer(store)["quest_id"] == "q_toy" and offer_cmds(store)  # 그래도 제안·버튼은 남는다
    await say(store, "응 강아지")                                     # Temi 질문에 대한 대답이지 제안 수락이 아니다
    assert store.state["active_quest_id"] is None and seen[-1] == "응 강아지"
    res = await go(store, "offer_answer", {"accept": True})          # 버튼은 언제나 된다
    assert store.state["active_quest_id"] == "q_toy"


async def test_converse_context_carries_live_offer(store):
    await arrive(store)
    assert _converse_context(store.state)["offer"] == OFFER_TOY
    await go(store, "choose_quest", {"quest_id": "q_toy"})
    assert _converse_context(store.state)["offer"] is None


async def test_command_reply_keeps_offer_and_adds_tail_when_standing(store):
    await arrive(store)
    res = await say(store, "한 바퀴 돌아")                             # 귀가 맞이로 현관에 가는 중 — 이동 중 대답엔 붙이지 않는다
    assert says(res) == ["지금은 현관으로 가는 중이야. 도착하면 다시 말해 줘!"] and offer_cmds(store)
    await go(store, "robot_arrived", {"location": "entrance"})
    line = store.state["dialog"]["temi_says"]
    res = await say(store, "한 바퀴 돌아")
    assert says(res) == ["빙글!"] and store.state["dialog"]["temi_says"] == line   # 바로 끝나는 동작 대답엔 꼬리 없음 (리뷰 뒤 보강)
    res = await say(store, "고개 들어")
    assert says(res) == ["이렇게?"] and offer(store)["quest_id"] == "q_toy"   # 물음표로 끝난 대답엔 붙이지 않는다
    res = await say(store, "거실로 가")
    assert says(res) == ["응, 거실로 갈게!"]                          # 이동 중에는 붙이지 않는다 (들을 수 없다)
    res = await go(store, "robot_arrived", {"location": "living"})
    assert says(res) == ["거실이야! " + OFFER_TOY] and offer_cmds(store)
    await say(store, "응")
    assert store.state["active_quest_id"] == "q_toy"


async def test_status_answer_names_quests_and_offers_first(store):
    await arrive(store)
    await say(store, "다른 거")
    await say(store, "다른 거")                                       # 모두 거절 → 제안 없음
    assert offer(store) is None
    calls = store.llm.calls
    res = await say(store, "남은 거 뭐 있어?")
    assert says(res) == ["장난감 구조대랑 독서 퀴즈가 남았어. 지금 0점이야. " + OFFER_TOY]
    assert offer(store)["quest_id"] == "q_toy" and offer_cmds(store) and store.llm.calls == calls
    res = await say(store, "응")                                      # 팀원 메모 K8: '응'만 해도 시작돼야 한다
    assert store.state["active_quest_id"] == "q_toy" and store.llm.calls == calls


async def test_status_during_quest_or_start_button_does_not_offer(store):
    await arrive(store)
    await go(store, "choose_quest", {"quest_id": "q_toy"})
    res = await say(store, "남은 거 뭐 있어")
    assert "남았어" in says(res)[0] and offer(store) is None          # 「시작」 버튼이 떠 있으면 그 버튼을 지킨다
    assert any(ch.get("cmd") == "start_quest" for ch in store.state["dialog"]["choices"])
    await go(store, "start_quest", {"quest_id": "q_toy"})
    res = await say(store, "지금 뭐 해야 돼")
    assert offer(store) is None and "하는 중이야" in says(res)[0]


async def test_finishing_a_quest_offers_the_remaining_one(store):
    await start_book(store)
    qs = store.state["quiz"]["questions"]
    res = None
    for q in qs:
        res = await say(store, q["ref"])
    st = store.state
    assert quest(store, "q_book")["status"] == "done" and st["phase"] == "quest_select"
    assert says(res)[-1].endswith("이제 장난감 구조대만 남았어. 장난감 구조대 해볼까?")
    assert st["dialog"]["pending_offer"]["quest_id"] == "q_toy" and st["dialog"]["pending_offer"]["text"] == "장난감 구조대 해볼까?"
    await say(store, "응")
    assert store.state["active_quest_id"] == "q_toy"


async def test_order_suggestion_accept_offers_start_and_decline_asks_between_names(store):
    await arrive(store, mood="tired")
    assert store.state["refusal"]["pending_suggestion"] and offer(store) is None
    res = await say(store, "좋아")
    assert says(res) == ["좋아, 독서 퀴즈부터 하자! 바로 시작할까?"]
    assert offer(store)["quest_id"] == "q_book" and offer(store)["text"] == OFFER_BOOK
    await say(store, "응")
    assert store.state["active_quest_id"] == "q_book"


async def test_order_suggestion_decline_asks_between_names_without_offer(store):
    await arrive(store, mood="tired")
    res = await say(store, "싫어")
    assert says(res) == ["알겠어, 네가 정하자! 장난감 구조대랑 독서 퀴즈 중에 뭐부터 할래?"]
    assert offer(store) is None and store.state["refusal"]["pending_suggestion"] is None
    await say(store, "독서")
    assert store.state["active_quest_id"] == "q_book"


async def test_break_end_offers_again(store, clock):
    await arrive(store)
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "tired"})
    assert offer(store) is None
    res = await go(store, "break_done")
    assert store.state["phase"] == "quest_select" and len(says(res)) == 1
    assert says(res)[0].startswith("잘 쉬었어?") and says(res)[0].endswith("독서 퀴즈부터 해볼까?")   # 피곤 → 독서 먼저
    assert offer(store)["quest_id"] == "q_book"


async def test_offer_is_cleared_when_safety_or_call_screen_opens(store):
    await arrive(store)
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    assert store.state["overlay"] == "danger_door" and offer(store) is None and offer_cmds(store) == []
    store2 = Store(llm=MockLLM(), clock=store.clock, scenario="normal")
    await arrive(store2)
    await go(store2, "call_parent")
    assert store2.state["overlay"] == "call" and offer(store2) is None and offer_cmds(store2) == []


async def test_stale_quest_offer_answer_is_ignored_outside_quest_select(store):
    await arrive(store)
    stale = dict(offer(store))
    await go(store, "choose_quest", {"quest_id": "q_book"})
    await go(store, "start_quest", {"quest_id": "q_book"})
    store.state["dialog"]["pending_offer"] = stale                    # 있을 수 없는 상태를 억지로 — 그래도 다른 퀘스트를 시작하지 않는다
    res = await go(store, "offer_answer", {"accept": True})
    assert store.state["active_quest_id"] == "q_book" and store.state["dialog"]["pending_offer"] is None
    assert says(res) == []


async def test_call_offer_kind_still_works_during_quest(store):
    await start_toy(store)
    await say(store, "엄마가 이거 다른 데 두라고 했는데")
    o = offer(store)
    assert o["kind"] == "call" and o["who"] == "엄마"
    await say(store, "응")
    assert store.state["call"]["status"] == "ringing"


async def test_unclear_choice_falls_back_to_offer_not_open_question(store):
    await arrive(store)
    await say(store, "다른 거")
    await say(store, "다른 거")                                       # 제안 없음
    res = await say(store, "아무거나")
    assert says(res)[-1].endswith(OFFER_TOY) and offer(store)["quest_id"] == "q_toy"
    assert "어떤 걸 먼저 할래" not in says(res)[-1]


# ================================================================ 16.3 안전 단어
async def test_first_safety_word_sets_prompt_window_and_second_clears_it(store, clock):
    await start_toy(store)
    res = await say(store, "살려주세요")
    s = store.state["safety"]
    assert len(s["safety_word_hits"]) == 1 and store.state["overlay"] is None
    assert s["word_prompt_until"] == iso(clock.now() + timedelta(seconds=20))
    assert events_of(res, "safety_word_hint") and says(res) == []    # 크게 말하지 않는다 (4.8)
    clock.advance(seconds=5)
    res = await say(store, "살려줘요")
    s = store.state["safety"]
    assert store.state["overlay"] == "emergency" and s["emergency"]["active"] and s["word_prompt_until"] is None


async def test_safety_word_prompt_expires_after_20s_by_tick(store, clock):
    await start_toy(store)
    await say(store, "살려주세요")
    clock.advance(seconds=19)
    await go(store, "tick", {}, role="system")
    assert store.state["safety"]["word_prompt_until"] is not None
    clock.advance(seconds=2)
    await go(store, "tick", {}, role="system")
    assert store.state["safety"]["word_prompt_until"] is None
    assert len(store.state["safety"]["safety_word_hits"]) == 1      # 60초 창은 그대로


@pytest.mark.parametrize("sensor, present, counted", [
    ("unknown", False, True), ("off", False, True), ("on", False, False), ("on", True, True), ("unknown", True, True),
])
async def test_safety_word_person_condition_only_when_sensor_is_on(store, sensor, present, counted):
    assert store.state["safety"]["person_sensor"] == "unknown"      # 기본
    if sensor != "unknown":
        await go(store, "person_sensor", {"available": sensor == "on"})
    store.state["safety"]["person_present"] = present
    res = await say(store, "살려 주세요")
    s = store.state["safety"]
    assert s["person_sensor"] == sensor
    assert (len(s["safety_word_hits"]) == 1) is counted and (s["word_prompt_until"] is not None) is counted
    assert bool(events_of(res, "safety_word_hint")) is counted


async def test_safety_word_before_greeting_counts_on_real_robot_without_person_sensor(store):
    """실기기: 사람 감지가 켜지지 않는다(person detection:false) → 귀가 맞이 전(idle)에도 안전 단어를 센다."""
    await go(store, "person_sensor", {"available": False})
    await say(store, "살려주세요")
    await say(store, "살려주세요")
    assert store.state["overlay"] == "emergency"


async def test_person_sensor_cmd_roles_payload_and_sim_person(store):
    with pytest.raises(ValueError):
        await go(store, "person_sensor", {"available": False}, role="parent")
    with pytest.raises(ValueError):
        await go(store, "person_sensor", {"available": "yes"})
    with pytest.raises(ValueError):
        await go(store, "person_sensor", {})
    await go(store, "person_sensor", {"available": False}, role="sim")
    assert store.state["safety"]["person_sensor"] == "off"
    await go(store, "person_detected", {"present": False}, role="sim")   # 기기가 알린 "off"는 시뮬레이터 사람 감지가 덮지 않는다 (리뷰 뒤 보강)
    assert store.state["safety"]["person_sensor"] == "off" and store.state["safety"]["person_present"] is False
    fresh = Store(llm=MockLLM(), clock=store.clock, scenario="normal")    # 감지기 값을 아직 모를 때는: 시뮬레이터 사람 감지 = 감지기가 있다
    assert fresh.state["safety"]["person_sensor"] == "unknown"
    await go(fresh, "person_detected", {"present": False}, role="sim")
    assert fresh.state["safety"]["person_sensor"] == "on"


async def test_reset_keeps_person_sensor_but_clears_wake_and_prompt(store, clock):
    await go(store, "person_sensor", {"available": False})
    await go(store, "wake_heard", {"direction": 90})
    await say(store, "살려주세요")
    assert store.state["safety"]["word_prompt_until"]
    await go(store, "reset", {"scenario": "normal"}, role="sim")
    st = store.state
    assert st["safety"]["person_sensor"] == "off"                    # 기기 사실은 이어 간다
    assert st["robot"]["wake"] is None and st["safety"]["word_prompt_until"] is None and st["safety"]["safety_word_hits"] == []
    await store.reset("normal")                                      # REST 리셋 경로도 같다
    assert store.state["safety"]["person_sensor"] == "off"


def test_safety_words_include_polite_short_form():
    assert "살려줘요" in rules.SAFETY_WORDS


# ================================================================ 16.4 날 봐: 부른 쪽으로 돌기
@pytest.mark.parametrize("direction, turn", [(90, 90), (180, 180), (270, -90), (181, -179), (340, -20), (20, 20), (19, None),
                                              (350, None), (0, None)])
async def test_look_turns_toward_wake_direction(store, direction, turn):
    await go(store, "wake_heard", {"direction": direction})
    assert store.state["robot"]["wake"]["direction"] == direction and store.state["robot"]["wake"]["at"]
    res = await say(store, "날 봐")
    assert acts(res) == [{"action": "look", "turn": turn}], direction
    assert says(res) == [LOOK_KNOWN]                                 # 방향을 안다
    assert store.state["robot"]["task"]["kind"] == "look"


async def test_look_without_wake_has_no_turn_and_explains(store):
    assert store.state["robot"]["wake"] is None
    res = await say(store, "날 봐")
    assert acts(res) == [{"action": "look", "turn": None}] and says(res) == [LOOK_UNKNOWN]


async def test_look_ignores_stale_wake(store, clock):
    await go(store, "wake_heard", {"direction": 120})
    clock.advance(seconds=13)
    res = await say(store, "날 봐")
    assert acts(res) == [{"action": "look", "turn": None}] and says(res) == [LOOK_UNKNOWN]
    await go(store, "wake_heard", {"direction": 120})
    clock.advance(seconds=12)                                        # 12초까지는 쓴다
    res = await say(store, "이쪽 봐")
    assert acts(res) == [{"action": "look", "turn": 120}]


async def test_look_direction_sign_env(store, monkeypatch):
    monkeypatch.setenv("LOOK_DIR_SIGN", "-1")
    await go(store, "wake_heard", {"direction": 90})
    res = await say(store, "날 봐")
    assert acts(res) == [{"action": "look", "turn": -90}]
    monkeypatch.setenv("LOOK_DIR_SIGN", "이상한 값")                  # 모르는 값이면 기본 1
    await go(store, "wake_heard", {"direction": 90})
    res = await say(store, "날 봐")
    assert acts(res) == [{"action": "look", "turn": 90}]


async def test_wake_is_used_once_then_robot_already_faces_child(store):
    await go(store, "wake_heard", {"direction": 90})
    await say(store, "날 봐")
    res = await say(store, "날 봐")                                   # 이미 돌았다 — 같은 각도로 또 돌지 않는다
    assert acts(res) == [{"action": "look", "turn": None}] and says(res) == [LOOK_KNOWN]


async def test_wake_direction_is_forgotten_when_robot_moves_away(store):
    await go(store, "wake_heard", {"direction": 90})
    await say(store, "한 바퀴 돌아")
    assert store.state["robot"]["wake"] is None
    res = await say(store, "날 봐")
    assert acts(res) == [{"action": "look", "turn": None}]


@pytest.mark.parametrize("raw, norm", [(0, 0), (359, 359), (360, 0), (450, 90), (-90, 270), (90.4, 90), (179.6, 180)])
async def test_wake_heard_normalizes_direction(store, raw, norm):
    await go(store, "wake_heard", {"direction": raw}, role="sim")
    assert store.state["robot"]["wake"]["direction"] == norm


@pytest.mark.parametrize("bad", [None, "90", "abc", True, [90], float("nan"), float("inf")])
async def test_wake_heard_rejects_non_numbers(store, bad):
    with pytest.raises(ValueError):
        await go(store, "wake_heard", {"direction": bad})
    assert store.state["robot"]["wake"] is None


async def test_wake_heard_roles(store):
    with pytest.raises(ValueError):
        await go(store, "wake_heard", {"direction": 90}, role="parent")
    with pytest.raises(ValueError):
        await go(store, "wake_heard", {}, role="temi")


async def test_look_task_with_turn_lasts_longer(store, clock):
    await go(store, "wake_heard", {"direction": 150})
    await say(store, "날 봐")
    assert store.state["robot"]["task"]["turn"] == 150
    clock.advance(seconds=9)
    await go(store, "tick", {}, role="system")
    assert store.state["robot"]["task"] is not None                  # 돌고 나서 6초 본다 → 8초로는 모자라다
    clock.advance(seconds=4)
    await go(store, "tick", {}, role="system")
    assert store.state["robot"]["task"] is None


# ================================================================ 16.8 client_log · 기록 파일
def _lines(directory):
    files = sorted(directory.glob("events-*.jsonl"))
    return [json.loads(x) for f in files for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]


def make_logged(clock, tmp_path):
    return Store(llm=MockLLM(), clock=clock, scenario="normal", eventlog=EventLog(directory=tmp_path, enabled=True))


async def test_client_log_does_not_change_state_or_broadcast(store, monkeypatch):
    before = json.dumps(store.state, ensure_ascii=False, sort_keys=True)
    sent = []

    async def spy(result, changed):
        sent.append(changed)

    monkeypatch.setattr(store, "_broadcast", spy)
    res = await go(store, "client_log", {"kind": "listen_state", "data": {"on": False, "reason": "moving"}})
    assert json.dumps(store.state, ensure_ascii=False, sort_keys=True) == before
    assert sent == [] and res.events == [] and res.robot_actions == []
    await go(store, "client_log", {"kind": "wake", "data": {"direction": 90}}, role="sim")
    for role, payload in (("parent", {"kind": "x", "data": {}}), ("caller", {"kind": "x"}), ("temi", {"data": {}}),
                          ("temi", {"kind": "", "data": {}}), ("temi", {"kind": "x", "data": "글자"}), ("temi", {"kind": 3})):
        with pytest.raises(ValueError):
            await go(store, "client_log", payload, role=role)


def test_client_log_parent_is_http_400(clock):
    store = Store(llm=MockLLM(), clock=clock, scenario="normal")
    with TestClient(create_app(store=store, with_tick=False)) as client:
        r = client.post("/api/cmd", json={"role": "parent", "name": "client_log", "payload": {"kind": "x", "data": {}}})
        assert r.status_code == 400
        r = client.post("/api/cmd", json={"role": "temi", "name": "client_log", "payload": {"kind": "tts_done", "data": {"n": 1}}})
        assert r.status_code == 200 and r.json()["ok"] is True


async def test_event_log_writes_one_line_per_command(clock, tmp_path):
    store = make_logged(clock, tmp_path)
    await go(store, "child_detected")
    await go(store, "tick", {}, role="system")                       # tick 은 남기지 않는다
    await say(store, "오늘 기분 좋아")
    await go(store, "client_log", {"kind": "listen_state", "data": {"on": False, "reason": "moving"}})
    with pytest.raises(ValueError):
        await go(store, "set_mood", {"mood": "이상해"})
    rows = _lines(tmp_path)
    assert [r["cmd"] for r in rows] == ["child_detected", "child_say", "client_log", "set_mood"]
    assert (tmp_path / f"events-{clock.now().strftime('%Y%m%d')}.jsonl").exists()
    first = rows[0]
    assert first["role"] == "temi" and first["phase"] == "greeting" and first["overlay"] is None and first["ts"].startswith("2026-11-02T16:00:00")
    assert first["says"] == ["어서 와, 지우야! 오늘 기분은 어때?"] and first["robot"] == [{"action": "goto", "location": "entrance"}]
    assert rows[1]["payload"] == {"text": "오늘 기분 좋아"} and rows[1]["phase"] == "supplies"
    assert rows[2]["payload"] == {"kind": "listen_state", "data": {"on": False, "reason": "moving"}} and rows[2]["says"] == []
    assert "error" not in rows[0] and "mood" in rows[3]["error"] and rows[3]["phase"] == "supplies"


async def test_event_log_records_llm_followups_and_reset(clock, tmp_path):
    store = make_logged(clock, tmp_path)
    await arrive(store)
    await say(store, "독서 할래")                                     # parse_choice (LLM 후속 단계)
    await store.reset("normal")
    rows = _lines(tmp_path)
    cmds = [r["cmd"] for r in rows]
    assert "llm_parse_choice" in cmds and cmds[-1] == "reset"
    follow = next(r for r in rows if r["cmd"] == "llm_parse_choice")
    assert follow["role"] == "llm" and follow["phase"] == "quest_running" and follow["payload"]["result"]["quest_id"] == "q_book"


async def test_event_log_drops_photos_and_trims_long_text(clock, tmp_path):
    store = make_logged(clock, tmp_path)
    await start_book(store)
    store.state["quiz"]["cover_verified"] = False
    photo = "QUJDREVGRw" * 400
    await go(store, "book_cover", {"image_base64": photo, "auto": True})
    await say(store, "가" * 500)
    await go(store, "client_log", {"kind": "frame", "data": {"jpeg": "data:image/jpeg;base64," + photo, "note": "ok"}})
    await go(store, "client_log", {"kind": "big", "data": {"items": ["나" * 90 for _ in range(30)]}})
    raw = "".join(f.read_text(encoding="utf-8") for f in tmp_path.glob("events-*.jsonl"))
    assert "QUJDREVGRwQUJDREVGRw" not in raw                          # 사진·base64 는 남기지 않는다
    rows = _lines(tmp_path)
    cover = next(r for r in rows if r["cmd"] == "book_cover")
    assert cover["payload"]["auto"] is True and photo not in json.dumps(cover)
    long_say = next(r for r in rows if r["cmd"] == "child_say" and r["payload"]["text"].startswith("가가"))
    assert len(long_say["payload"]["text"]) <= 201                   # 200자 + 말줄임
    frame = next(r for r in rows if r["cmd"] == "client_log" and r["payload"]["kind"] == "frame")
    assert frame["payload"]["data"]["note"] == "ok"
    big = next(r for r in rows if r["cmd"] == "client_log" and r["payload"]["kind"] == "big")
    assert len(json.dumps(big["payload"]["data"], ensure_ascii=False)) <= 560   # 500자까지


async def test_event_log_off_writes_nothing_and_failures_do_not_break_server(clock, tmp_path, monkeypatch, caplog):
    off = Store(llm=MockLLM(), clock=clock, scenario="normal", eventlog=EventLog(directory=tmp_path / "off", enabled=False))
    await go(off, "child_detected")
    assert not (tmp_path / "off").exists()
    monkeypatch.setenv("EVENT_LOG", "off")
    assert EventLog(directory=tmp_path / "env").enabled is False     # env 로 끈다 (테스트 기본)
    monkeypatch.setenv("EVENT_LOG", "on")
    assert EventLog(directory=tmp_path / "env").enabled is True
    blocker = tmp_path / "file-not-dir"
    blocker.write_text("x", encoding="utf-8")
    broken = Store(llm=MockLLM(), clock=clock, scenario="normal", eventlog=EventLog(directory=blocker, enabled=True))
    with caplog.at_level("WARNING"):
        await go(broken, "child_detected")                           # 기록 실패가 서버 동작을 막지 않는다
        await go(broken, "set_mood", {"mood": "good"})
    assert broken.state["phase"] == "supplies"
    assert len([r for r in caplog.records if "기록" in r.getMessage()]) == 1   # 경고는 한 번만


def test_event_log_stops_at_size_cap(clock, tmp_path):
    log = EventLog(directory=tmp_path, enabled=True, max_bytes=300)
    for i in range(20):
        log.record(clock.now(), "temi", "child_say", {"text": f"말 {i}"}, phase="idle", overlay=None)
    path = next(tmp_path.glob("events-*.jsonl"))
    size = path.stat().st_size
    assert 0 < size <= 300 + 200                                     # 넘으면 그날은 더 쓰지 않는다
    log.record(clock.now(), "temi", "child_say", {"text": "더"}, phase="idle", overlay=None)
    assert path.stat().st_size == size


def test_event_log_skips_tick_and_clock(clock, tmp_path):
    log = EventLog(directory=tmp_path, enabled=True)
    log.record(clock.now(), "system", "tick", {}, phase="idle", overlay=None)
    assert list(tmp_path.glob("events-*.jsonl")) == []


# ================================================================ 16.7 /api/health.lan
def _health(clock, base_url, monkeypatch, ip="192.168.0.23", env=None):
    monkeypatch.setattr(lan, "local_ipv4", lambda: ip)
    monkeypatch.setattr(lan, "reachable", lambda host, port: True)   # 가짜 주소로 실제 연결을 시도하지 않는다 (리뷰 뒤 보강)
    if env is None:
        monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    else:
        monkeypatch.setenv("PUBLIC_BASE_URL", env)
    store = Store(llm=MockLLM(), clock=clock, scenario="normal")
    with TestClient(create_app(store=store, with_tick=False), base_url=base_url) as client:
        r = client.get("/api/health")
        assert r.status_code == 200 and r.json()["ok"] is True
        return r.json()["lan"]


def test_health_lan_from_localhost_uses_local_address_and_request_port(clock, monkeypatch):
    got = _health(clock, "http://127.0.0.1:8011", monkeypatch)
    assert got == {"ip": "192.168.0.23", "parent_url": "http://192.168.0.23:8011/parent/",
                   "temi_url": "http://192.168.0.23:8011/temi/", "sim_url": "http://192.168.0.23:8011/sim/"}
    assert _health(clock, "http://localhost:8000", monkeypatch)["temi_url"] == "http://192.168.0.23:8000/temi/"


def test_health_lan_uses_request_host_when_not_localhost(clock, monkeypatch):
    got = _health(clock, "http://172.17.69.4:8000", monkeypatch, ip=None)
    assert got["ip"] == "172.17.69.4" and got["parent_url"] == "http://172.17.69.4:8000/parent/"


def test_health_lan_public_base_url_wins(clock, monkeypatch):
    got = _health(clock, "http://127.0.0.1:8000", monkeypatch, env="http://10.0.0.5:9000/")
    assert got == {"ip": "10.0.0.5", "parent_url": "http://10.0.0.5:9000/parent/", "temi_url": "http://10.0.0.5:9000/temi/",
                   "sim_url": "http://10.0.0.5:9000/sim/"}
    bad = _health(clock, "http://127.0.0.1:8000", monkeypatch, env="javascript:alert(1)")   # 이상한 값은 무시
    assert bad["ip"] == "192.168.0.23"


def test_health_lan_is_null_when_address_unknown(clock, monkeypatch):
    got = _health(clock, "http://127.0.0.1:8000", monkeypatch, ip=None)
    assert got == {"ip": None, "parent_url": None, "temi_url": None, "sim_url": None}


def test_health_lan_ignores_strange_host_header(clock, monkeypatch):
    monkeypatch.setattr(lan, "local_ipv4", lambda: None)
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    assert lan.info("<script>alert(1)</script>", 8000)["ip"] is None
    assert lan.info("my-laptop.local", 8000)["parent_url"] == "http://my-laptop.local:8000/parent/"
    assert lan.info("192.168.1.9", None)["sim_url"] == "http://192.168.1.9/sim/"


def test_local_ipv4_sends_nothing_and_returns_none_or_ipv4(monkeypatch):
    import socket as _socket
    made = []

    class FakeSock:
        def __init__(self, family, kind):
            made.append((family, kind))

        def connect(self, addr):
            self.addr = addr

        def getsockname(self):
            return ("192.168.0.50", 54321)

        def send(self, *a):
            raise AssertionError("패킷을 보내면 안 된다")

        sendto = send

        def close(self):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.close()

    monkeypatch.setattr(lan.socket, "socket", FakeSock)
    assert lan.local_ipv4() == "192.168.0.50" and made == [(_socket.AF_INET, _socket.SOCK_DGRAM)]

    class Broken(FakeSock):
        def connect(self, addr):
            raise OSError("network unreachable")

    monkeypatch.setattr(lan.socket, "socket", Broken)
    assert lan.local_ipv4() is None

    class Loop(FakeSock):
        def getsockname(self):
            return ("127.0.0.1", 1)

    monkeypatch.setattr(lan.socket, "socket", Loop)
    assert lan.local_ipv4() is None


# ================================================================ 구현 중 보강 (2026-11-16)
async def test_disliking_only_the_offered_quest_offers_the_next_one(store):
    await arrive(store)
    calls = store.llm.calls
    res = await say(store, "장난감 싫어")                              # 제안한 퀘스트만 가리키는 거절 → 다음 후보
    assert says(res) == ["그럼 " + OFFER_BOOK] and offer(store)["declined"] == ["q_toy"]
    assert store.state["overlay"] is None and store.llm.calls == calls
    await go(store, "reset", {"scenario": "normal"}, role="sim")
    await arrive(store)
    await say(store, "독서 싫어")                                      # 제안하지 않은 퀘스트가 싫다는 말은 거절 화면으로 (지금처럼)
    assert store.state["overlay"] == "refusal" and offer(store) is None


async def test_other_thing_declines_even_after_chat_question(store, monkeypatch):
    await arrive(store)

    async def converse(utterance, context):
        return {"intent": "chat", "speech": "그림 그렸구나. 뭘 그렸어?", "offer": "none"}

    monkeypatch.setattr(store.llm, "converse", converse)
    await say(store, "오늘 학교에서 그림 그렸어")
    res = await say(store, "다른 거 할래")                             # '다른 거'는 Temi 의 마지막 말과 상관없이 제안의 거절
    assert says(res) == ["그럼 " + OFFER_BOOK] and offer(store)["quest_id"] == "q_book"


async def test_start_button_voice_only_right_after_the_prompt(store, monkeypatch):
    await arrive(store)
    await go(store, "choose_quest", {"quest_id": "q_toy"})

    async def converse(utterance, context):
        return {"intent": "chat", "speech": "그림 그렸구나. 뭘 그렸어?", "offer": "none"}

    monkeypatch.setattr(store.llm, "converse", converse)
    await say(store, "오늘 학교에서 그림 그렸어")
    assert any(ch.get("cmd") == "start_quest" for ch in store.state["dialog"]["choices"])   # 버튼은 남는다
    await say(store, "응")                                            # 잡담 되물음의 대답 — 퀘스트를 시작하지 않는다
    assert store.state["active_quest_id"] is None
    await go(store, "start_quest", {"quest_id": "q_toy"})             # 버튼은 언제나 된다
    assert store.state["active_quest_id"] == "q_toy"


async def test_dropped_classify_with_nothing_else_pending_asks_reason(store, clock):
    await arrive(store)
    now = clock.now()
    r1 = apply(store.state, "temi", "child_say", {"text": "책 재미없어서 하기 싫어"}, now)
    req = r1.llm_requests[0]
    r2 = apply(r1.state, "temi", "child_say", {"text": "다시 말해 줘"}, now)      # turn 만 오르고 새 분류 요청은 없다
    assert r2.llm_requests == [] and r2.state["dialog"]["temi_says"] == "그렇구나."
    late = apply(r2.state, "llm", req["then"], {"result": {"reason": "just_no", "action": "tiny_step"}, "ctx": req["ctx"]}, now)
    assert says(late) == [ASK_REASON] and late.state["refusal"]["mode"] is None      # 넘어가지 않고 이유를 묻는다
    assert late.state["dialog"]["listening"] is True and late.state["overlay"] == "refusal"


async def test_refusal_with_reason_keeps_listening_state(store):
    await start_toy(store)
    assert store.state["dialog"]["listening"] is True
    res = await say(store, "피곤해서 하기 싫어")
    assert store.state["phase"] == "break" and store.state["dialog"]["listening"] is True and len(says(res)) == 1


async def test_third_refusal_by_voice_notifies_parent_once(store):
    await start_toy(store)
    for _ in range(2):
        await say(store, "하기 싫어")
        await go(store, "refusal_reason", {"reason": "just_no"})
        await go(store, "refusal_tiny", {"option": "later"})
        await go(store, "break_done")
    res = await say(store, "하기 싫어")
    assert store.state["refusal"]["count"] == 3
    assert [e["title"] for e in events_of(res, "notify")] == ["거절이 계속돼요"]
    res = await say(store, "그냥 싫어")                                # 3회째의 '그냥 싫어' → 전화 제안 (기존 규칙)
    assert any(ch.get("cmd") == "call_parent" for ch in store.state["dialog"]["choices"]) and len(says(res)) == 1


async def test_yes_words_do_not_match_other_activities(store):
    await arrive(store)
    for text in ("숨바꼭질 하자", "게임 할래", "나중에 할래", "이따 하자", "그래서 말인데", "좋아하는 게 뭐야", "오늘 날씨 좋아"):
        await say(store, text)
        assert store.state["active_quest_id"] is None, text
        assert store.state["overlay"] is None, text


async def test_event_log_keeps_ticks_that_spoke_and_listening_flag(clock, tmp_path):
    store = make_logged(clock, tmp_path)
    await arrive(store)
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "tired"})
    await go(store, "tick", {}, role="system")                       # 아무 일 없는 tick → 남기지 않는다
    clock.advance(minutes=5, seconds=1)
    await go(store, "tick", {}, role="system")                       # 쉬는 시간 끝 → Temi 가 말했다 → 남긴다
    rows = _lines(tmp_path)
    ticks = [r for r in rows if r["cmd"] == "tick"]
    assert len(ticks) == 1 and ticks[0]["role"] == "system" and ticks[0]["says"][0].startswith("잘 쉬었어?")
    assert ticks[0]["listening"] is True and rows[0]["listening"] is True
    assert all("listening" in r for r in rows)


def test_health_reports_event_log_state(clock):
    store = Store(llm=MockLLM(), clock=clock, scenario="normal")
    with TestClient(create_app(store=store, with_tick=False)) as client:
        assert client.get("/api/health").json()["event_log"] is False     # 테스트는 EVENT_LOG=off


async def test_just_do_it_after_call_proposal_offers_quest_by_name(store):
    await arrive(store)
    for _ in range(3):
        await go(store, "refuse")
        await go(store, "refusal_reason", {"reason": "just_no"})
        if store.state["refusal"]["mode"] == "tiny":
            await go(store, "refusal_tiny", {"option": "later"})
            await go(store, "break_done")
    assert any(ch.get("cmd") == "call_parent" for ch in store.state["dialog"]["choices"])    # 3회째 → 전화 제안
    res = await go(store, "continue_quest")                              # [그냥 할게]
    assert says(res) == ["좋아! " + OFFER_TOY] and offer(store)["quest_id"] == "q_toy"
    await say(store, "응")
    assert store.state["active_quest_id"] == "q_toy"


async def test_long_other_thing_sentence_still_declines(store):
    await arrive(store)
    res = await say(store, "아니 그거 말고 다른 거 하고 싶어")
    assert says(res) == ["그럼 " + OFFER_BOOK] and offer(store)["declined"] == ["q_toy"]


async def test_bare_hesitation_sound_does_not_start_quest(store):
    await arrive(store)
    await say(store, "어")
    assert store.state["active_quest_id"] is None and offer(store)["quest_id"] == "q_toy"
    await say(store, "어 할래")
    assert store.state["active_quest_id"] == "q_toy"


@pytest.mark.parametrize("text, yes", [
    ("응", True), ("웅", True), ("네", True), ("좋아", True), ("그래", True), ("그거 할래", True), ("응 그거 할래", True), ("시작", True),
    ("시작해 줘", True), ("하자", True), ("해볼래", True), ("해 볼게", True), ("아무거나", True), ("테미야 그거 하자", True), ("OK", True),
    ("어", False), ("어...", False), ("숨바꼭질 하자", False), ("게임 할래", False), ("나중에 할래", False), ("이따 하자", False),
    ("그래서 말인데", False), ("좋아하는 게 뭐야", False), ("오늘 날씨 좋아", False), ("시작할까?", False), ("하나만", False),
    ("나도", False), ("", False), ("응 강아지", False), ("지금 몇 시야", False),
])
def test_voice_yes_rule(text, yes):
    assert intents.voice_yes(text) is yes, text
