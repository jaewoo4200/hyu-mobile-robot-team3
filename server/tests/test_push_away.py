"""SPEC 18 "뒤로 가"·"저리 가"·"너 싫어" 반응: 판별 규칙(오탐 표), 상황별 동작(대기·퀘스트 고르기·퀘스트 중·'더 할래?'·
거절 이유·준비물 듣기·안전 화면·부모 원격·따라가는 중·이동 중·통화 화면), 부모 알림(10분 안 3번, 10분에 한 번), LLM 경로."""
import pytest

from app import intents, wording
from app import state as st_mod
from app.intents import push_away, rule_command
from app.llm import AnthropicLLM, MockLLM
from app.main import Store
from tests.conftest import arrive, events_of, go, quest, rfid, start_book, start_toy

BACK = wording.BACK_LINE
AWAY = wording.AWAY_LINE
AWAY_DISLIKE = wording.AWAY_DISLIKE_LINE
STAY = wording.STAY_LINE
DISLIKE = wording.DISLIKE_LINES


def acts(res):
    return [a["action"] for a in res.robot_actions]


def says(res):
    return [e["text"] for e in events_of(res, "say")]


def notes(res):
    return [e for e in events_of(res, "notify") if e["level"] == "warning"]


async def say(store, text):
    return await go(store, "child_say", {"text": text})


async def standing_select(store):
    """귀가 → 퀘스트 고르기(이름 제안이 떠 있음), 로봇은 현관에 서 있음."""
    await arrive(store)
    await go(store, "robot_arrived", {"location": "entrance"})
    st = store.state
    assert st["phase"] == "quest_select" and st["dialog"]["pending_offer"]["kind"] == "quest"
    return st


# ================================================================ 1) 판별 규칙 (SPEC 18.1~18.3)
@pytest.mark.parametrize("text, move, dislike", [
    ("뒤로 가", "back", False), ("뒤로 가 줘", "back", False), ("뒤로 가 봐", "back", False), ("뒤로 좀 가 줘", "back", False),
    ("뒤로 좀 가", "back", False), ("한 발 뒤로", "back", False), ("한 걸음만 뒤로", "back", False), ("물러나", "back", False),
    ("물러서", "back", False), ("뒤로 빠져", "back", False), ("테미야 뒤로 가", "back", False), ("뒤로 가 줄래?", "back", False),
    ("뒤로 좀 물러나 줘", "back", False), ("뒤로가", "back", False),
    ("저리 가", "away", False), ("저리가", "away", False), ("저리 가 버려", "away", False), ("저리로 가", "away", False),
    ("저쪽으로 가", "away", False), ("가 버려", "away", False), ("꺼져", "away", False), ("오지 마", "away", False),
    ("따라오지 마", "away", False), ("오지 마세요", "away", False), ("이리 오지 마", "away", False), ("비켜", "away", False),
    ("저리 비켜", "away", False), ("떨어져", "away", False), ("나한테서 떨어져", "away", False), ("저리 가라고!", "away", False),
    ("아 진짜 저리 가", "away", False), ("저리 좀 가 줄래?", "away", False), ("싫어 저리 가", "away", False),
    ("너 싫어", None, True), ("테미 미워", None, True), ("너랑 안 놀아", None, True), ("니가 싫어", None, True),
    ("네가 싫어", None, True), ("너가 싫어", None, True), ("테미 짜증나", None, True), ("너 별로야", None, True),
    ("나 너 진짜 싫어", None, True), ("테미야 너 미워", None, True), ("너랑 다시는 안 놀 거야", None, True),
    ("너 꼴도 보기 싫어", None, True),
    ("저리 가 너 싫어", "away", True), ("저리 가, 너 싫어!", "away", True), ("뒤로 가 저리가 너 싫어", "away", True),
    ("너 싫어 저리 가", "away", True), ("뒤로 가 너 미워", "back", True),
])
def test_push_away_detects(text, move, dislike):
    r = push_away(text)
    assert r is not None, text
    assert (r["move"], r["dislike"]) == (move, dislike), text
    assert r["intent"] == (move or "dislike_temi")


@pytest.mark.parametrize("text", [
    "뒤로 돌아", "뒤돌아", "뒤로 갔다 왔어", "뒤로 갔다 와", "너무 싫어", "하기 싫어", "책 싫어", "저리 가자", "엄마가 저리 가래",
    "거실로 가", "너 좋아", "너무 미워", "숙제 싫어", "가방 뒤로 가져와", "비켜 줘서 고마워",
    "뒤로 가지 마", "저리 가지 마", "너 안 싫어", "너 싫어?", "너 하기 싫어?", "불 꺼져", "장난감 떨어져", "떨어졌어", "싫어",
    "짜증나", "너", "테미야", "오지 말래", "엄마가 오지 말래", "아까 뒤로 갔어", "물러났어", "꺼졌어", "그거 너 싫어하잖아",
    "테미야 싫어", "다 싫어", "저리 가면 뭐 있어", "저기 가 봐", "", "   ",
])
def test_push_away_ignores(text):
    assert push_away(text) is None, text


def test_turn_back_is_still_turn():
    assert rule_command("뒤로 돌아") == {"intent": "turn", "deg": 180}
    assert rule_command("뒤돌아") == {"intent": "turn", "deg": 180}


def test_dislike_search_for_llm_path():
    assert intents.dislike_temi_in("아 진짜 저쪽에 가 있어 너 싫어") is True
    assert intents.dislike_temi_in("저쪽에 가 있어") is False
    assert intents.dislike_temi_in("그거 너 싫어하잖아") is False
    assert intents.dislike_temi_in("너무 싫어") is False


# ================================================================ 2) 대기 (idle)
async def test_idle_away_backs_off_listens_and_counts(store):
    calls = store.llm.calls
    res = await say(store, "저리 가")
    assert acts(res) == ["backoff"] and says(res) == [AWAY]
    st = store.state
    assert st["dialog"]["listening"] is True and len(st["dialog"]["push_away"]) == 1
    assert store.llm.calls == calls                                  # 규칙으로 바로 (LLM 없음)


async def test_idle_back_backs_off_without_counting(store):
    res = await say(store, "뒤로 가")
    assert acts(res) == ["backoff"] and says(res) == [BACK]
    assert store.state["dialog"]["push_away"] == []                  # '뒤로 가'는 밀어내는 말로 세지 않는다 (18.4)


async def test_idle_dislike_empathy_rotates_without_moving(store):
    calls = store.llm.calls
    r1 = await say(store, "너 싫어")
    r2 = await say(store, "테미 미워")
    assert acts(r1) == [] and acts(r2) == []
    assert says(r1) == [DISLIKE[0]] and says(r2) == [DISLIKE[1]]    # 돌려 가며
    assert store.state["dialog"]["listening"] is True
    assert len(store.state["dialog"]["push_away"]) == 2 and store.llm.calls == calls


async def test_away_and_dislike_together_one_line_one_count(store):
    res = await say(store, "저리 가 너 싫어")
    assert acts(res) == ["backoff"] and says(res) == [AWAY_DISLIKE]
    assert len(store.state["dialog"]["push_away"]) == 1              # 한 번 한 말은 한 번만 센다


# ================================================================ 3) 퀘스트 고르기 (이름 제안이 떠 있음)
async def test_dislike_during_offer_keeps_offer_and_opens_no_refusal(store):
    st = await standing_select(store)
    offer, choices, temi_says = dict(st["dialog"]["pending_offer"]), list(st["dialog"]["choices"]), st["dialog"]["temi_says"]
    count, calls = st["refusal"]["count"], store.llm.calls
    res = await say(store, "너 싫어")
    st = store.state
    assert says(res) == [DISLIKE[0]] and acts(res) == []
    assert st["overlay"] is None and st["refusal"]["count"] == count          # 거절 화면·거절 횟수 없음 (18.3)
    assert st["dialog"]["pending_offer"] == offer and st["dialog"]["choices"] == choices   # 제안은 그대로
    assert st["dialog"]["temi_says"] == temi_says and store.llm.calls == calls
    assert quest(store, "q_toy")["status"] == "pending"


async def test_away_during_offer_backs_off_and_keeps_offer(store):
    st = await standing_select(store)
    offer = dict(st["dialog"]["pending_offer"])
    res = await say(store, "저리 가")
    assert acts(res) == ["backoff"] and says(res) == [AWAY]                  # 제안 꼬리("○○부터 해볼까?")를 붙이지 않는다
    assert store.state["dialog"]["pending_offer"] == offer and store.state["overlay"] is None


async def test_dislike_during_call_offer_is_not_no(store):
    await standing_select(store)
    await say(store, "엄마가 이거 다른 데 두라고 했는데")                  # 엄마에게 물어볼 일 → 전화 제안 (10.9)
    offer = store.state["dialog"]["pending_offer"]
    assert offer and offer["kind"] == "call"
    res = await say(store, "너 싫어")                                        # 전화 제안의 '싫어'(아니오)로 읽지 않는다
    assert says(res) == [DISLIKE[0]] and store.state["dialog"]["pending_offer"] == offer


async def test_plain_no_to_offer_still_declines(store):
    await standing_select(store)
    await say(store, "싫어")                                                  # 제안한 그 퀘스트가 싫다 → 다음 후보 (16.2 그대로)
    assert store.state["dialog"]["pending_offer"]["quest_id"] == "q_book"


# ================================================================ 4) 퀘스트 중
async def test_back_and_away_during_quest_keep_quest(store):
    await start_toy(store)
    temi_says = store.state["dialog"]["temi_says"]
    res = await say(store, "뒤로 가")
    assert acts(res) == ["backoff"] and says(res) == [BACK]
    res = await say(store, "저리 가")
    assert acts(res) == ["backoff"] and says(res) == [AWAY]
    st = store.state
    assert st["phase"] == "quest_running" and quest(store, "q_toy")["status"] == "active"
    assert st["dialog"]["temi_says"] == temi_says                            # 퀘스트 안내는 화면에 그대로


async def test_dislike_during_quiz_is_not_graded(store):
    await start_book(store)
    st = store.state
    assert st["quiz"]["listening"] and st["quiz"]["questions"]
    idx, calls = st["quiz"]["idx"], store.llm.calls
    res = await say(store, "너 싫어")
    st = store.state
    assert says(res) == [DISLIKE[0]] and store.llm.calls == calls           # 채점(grade_answer)을 부르지 않는다
    assert st["quiz"]["listening"] is True and st["quiz"]["idx"] == idx and st["overlay"] is None


async def test_dislike_while_asking_more_is_not_finish(store):
    await arrive(store)
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "just_no"})
    await go(store, "refusal_tiny", {"option": "one"})
    await go(store, "robot_arrived", {"location": "toy_box1"})
    await rfid(store, "bear")
    q = quest(store, "q_toy")
    assert q["mini"] and q["mini"].get("asked")
    choices = list(store.state["dialog"]["choices"])
    res = await say(store, "너 싫어")                                        # '더 하기 싫어'(여기까지)로 읽지 않는다
    q = quest(store, "q_toy")
    assert says(res) == [DISLIKE[0]] and q["status"] == "active" and q["mini"].get("asked")
    assert store.state["dialog"]["choices"] == choices
    res = await say(store, "저리 가")
    assert acts(res) == ["backoff"] and quest(store, "q_toy")["status"] == "active"


async def test_dislike_on_refusal_reason_screen_is_not_just_no(store):
    await standing_select(store)
    await say(store, "하기 싫어")
    r = store.state["refusal"]
    assert store.state["overlay"] == "refusal" and r["mode"] is None
    count, calls = r["count"], store.llm.calls
    res = await say(store, "너 싫어")
    r = store.state["refusal"]
    assert says(res) == [DISLIKE[0]] and store.state["overlay"] == "refusal"
    assert r["mode"] is None and r["count"] == count and store.llm.calls == calls


# ================================================================ 5) 내일 준비물 듣기
async def test_away_during_supplies_listen_is_not_transcribed(store):
    await arrive(store, supplies=None)
    await go(store, "robot_arrived", {"location": "entrance"})               # 귀가 맞이 이동이 끝나 서 있다
    assert store.state["phase"] == "supplies"
    await say(store, "내일 크레파스 가져가야 돼")
    sup = store.state["supplies"]
    assert sup["step"] == "listen"
    transcript = sup["transcript"]
    res = await say(store, "저리 가")
    assert acts(res) == ["backoff"] and says(res) == [AWAY]
    assert store.state["supplies"]["transcript"] == transcript and store.state["phase"] == "supplies"


# ================================================================ 6) 안전 화면·긴급·안전 모드·부모 원격: 움직이지 않고 말만
async def test_danger_door_speaks_only(store):
    await standing_select(store)
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    st = store.state
    assert st["overlay"] == "danger_door"
    temi_says, choices = st["dialog"]["temi_says"], list(st["dialog"]["choices"])
    res = await say(store, "저리 가")
    assert acts(res) == [] and says(res) == [STAY]
    st = store.state
    assert st["overlay"] == "danger_door" and st["dialog"]["temi_says"] == temi_says and st["dialog"]["choices"] == choices
    assert len(st["dialog"]["push_away"]) == 1


async def test_impact_question_keeps_choices_on_dislike(store, impact_limits_1124):
    await start_toy(store)
    await go(store, "impact", {"g": 1.2}, role="sim")
    st = store.state
    assert st["overlay"] == "safety_hold"
    choices = list(st["dialog"]["choices"])
    res = await say(store, "너 싫어")
    assert acts(res) == [] and says(res) == [DISLIKE[0]] and store.state["dialog"]["choices"] == choices
    res = await say(store, "뒤로 가")
    assert acts(res) == [] and says(res) == [STAY]


async def test_safety_mode_does_not_back_off(store, impact_limits_1124):
    await start_toy(store)
    await go(store, "impact", {"g": 3.0}, role="sim")
    assert store.state["safety"]["safety_mode"]
    res = await say(store, "뒤로 가")
    assert acts(res) == [] and says(res) == [STAY]


async def test_emergency_ignores(store, clock):
    await start_toy(store)
    await say(store, "살려주세요")
    clock.advance(seconds=5)
    await say(store, "살려주세요")
    assert store.state["overlay"] == "emergency"
    res = await say(store, "저리 가 너 싫어")
    assert acts(res) == [] and says(res) == []


async def test_parent_remote_speaks_only(store):
    await standing_select(store)
    await go(store, "remote_connect", {"on": True}, role="parent")
    res = await say(store, "저리 가")
    assert acts(res) == [] and says(res) == [STAY]


# ================================================================ 7) 움직이는 중: 먼저 멈추고 물러난다
async def test_away_while_following_stops_then_backs_off(store):
    await say(store, "이리 와")
    assert store.state["robot"]["task"]["kind"] == "follow"
    res = await say(store, "따라오지 마")
    assert acts(res) == ["stop", "backoff"] and says(res) == [AWAY]
    assert store.state["robot"]["task"] is None


async def test_back_while_child_move_stops_then_backs_off(store):
    await say(store, "거실로 가")
    rb = store.state["robot"]
    assert rb["task"]["kind"] == "go" and rb["moving_to"] == "living"
    res = await say(store, "뒤로 가")
    assert acts(res) == ["stop", "backoff"] and says(res) == [BACK]
    rb = store.state["robot"]
    assert rb["task"] is None and rb["moving_to"] is None


async def test_away_during_route_stops_patrol_then_backs_off(store):
    await say(store, "장난감 1번 2번 3번 순서대로 순찰 돌아줘")
    assert store.state["robot"]["task"]["kind"] == "route"
    res = await say(store, "저리 가")
    assert acts(res) == ["stop", "backoff"] and says(res) == [AWAY]
    assert store.state["robot"]["task"] is None and store.state["robot"]["moving_to"] is None


async def test_back_while_looking_stops_then_backs_off(store):
    await say(store, "날 봐")
    assert store.state["robot"]["task"]["kind"] == "look"
    res = await say(store, "물러나")
    assert acts(res) == ["stop", "backoff"] and store.state["robot"]["task"] is None


async def test_server_move_is_not_cut(store):
    await arrive(store)                                                       # 귀가 맞이로 현관에 가는 중 (서버 이동)
    assert store.state["robot"]["moving_to"] == "entrance" and store.state["robot"]["task"] is None
    res = await say(store, "저리 가")
    assert acts(res) == [] and says(res) == ["알겠어. 지금은 현관으로 가는 중이라 거기서 기다릴게."]   # 리뷰 뒤 문장 고침 (18.2 취지)
    assert store.state["robot"]["moving_to"] == "entrance" and len(store.state["dialog"]["push_away"]) == 1


# ================================================================ 8) 통화 화면: 부모에게 하는 말 (반응하지 않는다)
async def test_call_overlay_ignores(store):
    await standing_select(store)
    await go(store, "call_parent")
    st = store.state
    assert st["overlay"] == "call" and st["call"]["status"] == "ringing"
    res = await say(store, "저리 가 너 싫어")
    assert acts(res) == [] and says(res) == [] and store.state["dialog"]["push_away"] == []


# ================================================================ 9) 부모 알림 (SPEC 18.4)
NOTE_BODY = "지우가 Temi에게 '저리 가'·'싫어'라고 여러 번 했어요. 기분이 안 좋을 수 있어요."


async def test_parent_notice_after_three_in_ten_minutes_once_per_ten(store, clock):
    seen = []
    for minute, text in ((0, "저리 가"), (1, "너 싫어"), (2, "꺼져"), (3, "저리 가"), (14, "저리 가"), (15, "너 미워"), (16, "비켜")):
        clock.set_fixed(clock.now().replace(hour=16, minute=minute, second=0))
        res = await say(store, text)
        seen.append((minute, [n["body"] for n in notes(res)]))
    assert seen == [(0, []), (1, []), (2, [NOTE_BODY]), (3, []), (14, []), (15, []), (16, [NOTE_BODY])]
    bodies = [n["body"] for n in store.state["parent"]["notifications"] if n["body"] == NOTE_BODY]
    assert len(bodies) == 2


async def test_back_alone_never_notifies(store):
    for _ in range(4):
        res = await say(store, "뒤로 가")
        assert notes(res) == []


async def test_reset_clears_push_away(store):
    await say(store, "저리 가")
    await say(store, "너 싫어")
    assert len(store.state["dialog"]["push_away"]) == 2
    await go(store, "reset", {"scenario": "normal"}, role="sim")
    assert store.state["dialog"]["push_away"] == [] and store.state["dialog"]["push_away_notified_at"] is None


# ================================================================ 10) LLM 경로 (SPEC 18.5)
class PushLLM(MockLLM):
    """converse 가 언제나 같은 의도로 답하는 LLM (실제 모델이 규칙이 못 읽은 말을 back·away 로 고른 경우)."""

    def __init__(self, intent: str, speech: str = "알겠어!") -> None:
        super().__init__()
        self.intent, self.speech = intent, speech

    async def converse(self, utterance, context):
        self.calls += 1
        return {"intent": self.intent, "to": None, "deg": None, "dir": None, "stops": None, "back": False,
                "speech": self.speech, "offer": "none", "who": None, "memo": None}


async def test_llm_away_backs_off(clock):
    store = Store(llm=PushLLM("away"), clock=clock, scenario="normal")
    text = "나 혼자 있고 싶으니까 저쪽에 가 있어"
    assert push_away(text) is None                                            # 규칙이 아니라 converse 로
    res = await say(store, text)
    assert store.llm.calls == 1 and acts(res) == ["backoff"] and says(res) == [AWAY]
    assert len(store.state["dialog"]["push_away"]) == 1


async def test_llm_away_with_dislike_uses_joined_line(clock):
    store = Store(llm=PushLLM("away"), clock=clock, scenario="normal")
    res = await say(store, "아 진짜 저쪽에 가 있어 너 싫어")
    assert acts(res) == ["backoff"] and says(res) == [AWAY_DISLIKE]


async def test_llm_back_during_quest_is_allowed(clock):
    store = Store(llm=PushLLM("back"), clock=clock, scenario="normal")
    await start_toy(store)
    res = await say(store, "테미 조금만 더 뒤쪽으로 가 있을래")
    assert acts(res) == ["backoff"] and says(res) == [BACK] and quest(store, "q_toy")["status"] == "active"


@pytest.mark.parametrize("intent, text", [
    ("back", "아까 너 뒤로 갔잖아"), ("away", "엄마가 저리 가래"), ("away", "선생님이 친구한테 저리 가라고 했어"),
    ("away", "동생이 나한테 오지 말래"),
])
async def test_llm_push_for_past_or_reported_does_not_move(clock, intent, text):
    store = Store(llm=PushLLM(intent, speech="알겠어, 떨어져 있을게."), clock=clock, scenario="normal")
    res = await say(store, text)
    assert store.llm.calls == 1 and acts(res) == [] and says(res) == [st_mod.PAST_STORY_LINE]
    assert store.state["dialog"]["push_away"] == []


async def test_llm_away_for_lets_go_is_a_go_not_backoff(clock):
    store = Store(llm=PushLLM("away", speech="알겠어, 떨어져 있을게."), clock=clock, scenario="normal")
    res = await say(store, "저리 가자")
    assert acts(res) == [] and says(res) == [intents.UNKNOWN_PLACE_LINE]     # 같이 가자 → 어디인지 모르는 곳
    assert store.state["dialog"]["push_away"] == []


async def test_llm_away_during_safety_screen_ignored(clock):
    store = Store(llm=PushLLM("away"), clock=clock, scenario="normal")
    await arrive(store)
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    res = await store.dispatch("llm", "llm_converse", {"result": {"intent": "away", "speech": "응"},
                                                       "ctx": {"turn": store.state["dialog"]["turn"]}})
    assert acts(res) == [] and says(res) == []


@pytest.mark.parametrize("text, intent", [("저리 가", "away"), ("뒤로 가", "back"), ("저리 가 너 싫어", "away"),
                                          ("뒤로 돌아", "turn"), ("저리 가자", "chat")])
async def test_mock_converse_matches_rule(text, intent):
    r = await MockLLM().converse(text, {"history": []})
    assert r["intent"] == intent, text


async def test_mock_converse_dislike_is_empathy_chat():
    r = await MockLLM().converse("너 싫어", {"history": []})
    assert r["intent"] == "chat" and r["speech"] == DISLIKE[0] and r["offer"] == "none"


async def test_anthropic_converse_schema_and_prompt_have_back_away():
    seen = {}

    class Fake(AnthropicLLM):
        def __init__(self):
            pass

        async def _guarded(self, fn, run, fallback, keys):
            return await run()

        async def _emit(self, fn, system, content, schema, fast=False):
            seen.update(content=content, schema=schema)
            return {"intent": "chat", "speech": "응"}

    await Fake().converse("저쪽에 가 있어", {"history": []})
    enum = seen["schema"]["properties"]["intent"]["enum"]
    assert "back" in enum and "away" in enum and "dislike_temi" not in enum
    assert "back=" in seen["content"] and "away=" in seen["content"]
    assert "저리 가자" in seen["content"]                                     # 같이 가자는 말은 away 가 아니다


# ================================================================ 11) 리뷰 뒤 보강 — 밀어내는 말 대답 뒤의 짧은 '응'·'아니' (order-1)
# 공감 말("내가 뭘 서운하게 했어?")·물러나기 대답 바로 뒤의 짧은 대답은 그 말의 대답이다 — 예전 질문(전화 제안·'더 할래?'·
# 순서 제안·시간 초과·거절 고르기·측면 관찰·준비물)의 대답으로 읽지 않는다. 버튼과 낱말 대답('더 할래'·'여기까지')은 그대로.
async def _call_offer(store):
    await standing_select(store)
    await say(store, "엄마가 이거 다른 데 두라고 했는데")
    offer = store.state["dialog"]["pending_offer"]
    assert offer and offer["kind"] == "call"
    return offer


@pytest.mark.parametrize("answer", ["응", "아니"])
async def test_short_answer_after_dislike_is_not_call_offer_answer(store, answer):
    await _call_offer(store)
    await say(store, "너 싫어")
    await say(store, "테미 미워")
    calls = store.llm.calls
    res = await say(store, answer)
    st = store.state
    assert "call" not in acts(res) and st["call"]["status"] not in ("ringing", "connected") and st["overlay"] is None
    assert store.llm.calls == calls + 1                                      # 공감 말의 대답 → 대화(converse)로


async def test_short_answer_after_away_is_not_call_offer_answer(store):
    await _call_offer(store)
    await say(store, "저리 가")
    res = await say(store, "응")
    assert "call" not in acts(res) and store.state["call"]["status"] not in ("ringing", "connected")


async def test_button_still_answers_call_offer_after_dislike(store):
    await _call_offer(store)
    await say(store, "너 싫어")
    res = await go(store, "offer_answer", {"accept": True})
    assert "call" in acts(res)


async def _mini_asked(store):
    await arrive(store)
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "just_no"})
    await go(store, "refusal_tiny", {"option": "one"})
    await go(store, "robot_arrived", {"location": "toy_box1"})
    await rfid(store, "bear")
    assert quest(store, "q_toy")["mini"]["asked"]


@pytest.mark.parametrize("dislikes, answer", [(1, "아니"), (2, "응"), (1, "응"), (2, "아니")])
async def test_short_answer_after_dislike_is_not_more_answer(store, dislikes, answer):
    await _mini_asked(store)
    for text in ("너 싫어", "너 미워")[:dislikes]:
        await say(store, text)
    res = await say(store, answer)
    q = quest(store, "q_toy")
    assert q["status"] == "active" and q["mini"]["asked"] and "goto" not in acts(res)
    assert any(ch.get("cmd") == "finish_partial" for ch in store.state["dialog"]["choices"])


async def test_keyword_answer_after_dislike_still_answers_more(store):
    await _mini_asked(store)
    await say(store, "너 싫어")
    res = await say(store, "더 할래")
    q = quest(store, "q_toy")
    assert q["status"] == "active" and not (q.get("mini") or {}).get("asked") and "goto" in acts(res)


async def test_fresh_short_answer_still_answers_more(store):
    await _mini_asked(store)
    await say(store, "아니")
    assert quest(store, "q_toy")["status"] == "partial"


async def test_short_answer_after_dislike_is_not_timeout_answer(store, clock):
    await start_toy(store)
    clock.advance(seconds=301)
    await go(store, "tick", {}, role="system")
    assert store.state["toy_rescue"]["timeout_asked"] is True
    for text, answer in (("너 싫어", "응"), ("테미 미워", "아니")):
        await say(store, text)
        res = await say(store, answer)
        assert quest(store, "q_toy")["status"] == "active" and store.state["toy_rescue"]["timeout_asked"] is True
        assert "goto" not in acts(res)


async def test_short_answer_after_dislike_is_not_order_suggestion_answer(store):
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "tired"})
    if store.state["phase"] == "supplies":
        await go(store, "supplies_choose", {"how": "none"})
    sug = store.state["refusal"]["pending_suggestion"]
    assert sug
    await say(store, "너 싫어")
    await say(store, "응")
    assert store.state["refusal"]["pending_suggestion"] == sug


async def test_short_answer_after_dislike_is_not_refusal_tiny_pick(store):
    await standing_select(store)
    await say(store, "하기 싫어")
    await go(store, "refusal_reason", {"reason": "just_no"})
    assert store.state["refusal"]["mode"] == "tiny"
    await say(store, "너 싫어")
    res = await say(store, "응")
    assert "goto" not in acts(res) and store.state["active_quest_id"] is None
    assert store.state["overlay"] == "refusal" and store.state["refusal"]["mode"] == "tiny"
    assert says(res) == [st_mod.REFUSAL_WAIT_LINE]                           # 말없이 넘기지 않고 짧게 기다린다 (고르기는 그대로)


async def test_short_answer_after_dislike_is_not_side_paused_answer(store):
    await start_toy(store)
    await go(store, "camera_flags", {"occluded_front": True}, role="sim")
    for t in ("bear", "dino", "rabbit"):
        await rfid(store, t)
        if store.state["robot"]["moving_to"] and store.state["robot"]["moving_to"] != "toy_box_side":
            await go(store, "robot_arrived", {"location": store.state["robot"]["moving_to"]})
    await say(store, "멈춰")
    assert store.state["toy_rescue"]["observation"].get("paused")
    for text, answer in (("너 싫어", "응"), ("테미 미워", "아니")):
        await say(store, text)
        res = await say(store, answer)
        assert "goto" not in acts(res) and quest(store, "q_toy")["status"] == "active"


async def test_short_answer_after_dislike_is_not_supply_answer(store):
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    await go(store, "supplies_choose", {"how": "voice"})
    await say(store, "내일 크레파스 가져가야 돼")
    await go(store, "supplies_done_talking")
    assert store.state["supplies"]["step"] == "check"
    await say(store, "너 싫어")
    await say(store, "응")
    assert all(i["status"] == "unknown" for i in store.state["supplies"]["items"] if i["kind"] == "supply")


async def test_bare_no_after_dislike_does_not_open_refusal_when_offers_exhausted(store):
    await arrive(store)
    await say(store, "다른 거")
    await say(store, "다른 거")
    assert store.state["dialog"]["offer_exhausted"] is True
    await say(store, "너 싫어")
    await say(store, "아니")
    assert store.state["overlay"] is None and store.state["refusal"]["count"] == 0


def test_push_reply_lines_are_recognised():
    for line in DISLIKE + (BACK, AWAY, AWAY_DISLIKE, STAY, wording.push_moving_line("현관으로", False),
                           wording.push_moving_line("1번 바구니로", True)):
        assert wording.is_push_reply(line), line
    assert not wording.is_push_reply("엄마한테 전화해서 물어볼까?")


# ================================================================ 12) 리뷰 뒤 보강 — 조금 긴 "너 싫어" (order-2·korean_ux-1)
LONG_DISLIKE = ["너 싫어 바보야", "너 싫다고 했잖아", "너 진짜 싫어 짜증나게 하지 마", "너 싫다고 했지", "너 진짜 싫어 죽겠어"]


@pytest.mark.parametrize("text", LONG_DISLIKE)
async def test_long_dislike_during_offer_is_not_decline(store, text):
    st = await standing_select(store)
    offer = dict(st["dialog"]["pending_offer"])
    res = await say(store, text)
    st = store.state
    assert says(res) == [DISLIKE[0]] and st["dialog"]["pending_offer"] == offer and st["overlay"] is None
    assert st["refusal"]["count"] == 0 and len(st["dialog"]["push_away"]) == 1


@pytest.mark.parametrize("text", LONG_DISLIKE)
async def test_long_dislike_during_quest_is_not_refusal(store, text):
    await start_toy(store)
    res = await say(store, text)
    st = store.state
    assert says(res) == [DISLIKE[0]] and st["overlay"] is None and st["refusal"]["count"] == 0
    assert quest(store, "q_toy")["status"] == "active" and len(st["dialog"]["push_away"]) == 1


@pytest.mark.parametrize("text", LONG_DISLIKE + ["저리 가 너 싫어 미워"])
async def test_long_dislike_while_asking_more_is_not_finish(store, text):
    await _mini_asked(store)
    await say(store, text)
    q = quest(store, "q_toy")
    assert q["status"] == "active" and q["mini"]["asked"] and len(store.state["dialog"]["push_away"]) == 1


@pytest.mark.parametrize("text", ["너 싫다고 했지", "너 진짜 싫어 죽겠어", "너 싫어 바보야"])
async def test_long_dislike_during_call_offer_is_not_no(store, text):
    offer = await _call_offer(store)
    res = await say(store, text)
    assert says(res) == [DISLIKE[0]] and store.state["dialog"]["pending_offer"] == offer


async def test_long_dislike_during_quiz_is_not_graded(store):
    await start_book(store)
    idx, calls = store.state["quiz"]["idx"], store.llm.calls
    res = await say(store, "너 싫어 바보야")
    assert says(res) == [DISLIKE[0]] and store.llm.calls == calls and store.state["quiz"]["idx"] == idx


async def test_long_dislike_during_supplies_listen_is_not_transcribed(store):
    await arrive(store, supplies=None)
    await go(store, "robot_arrived", {"location": "entrance"})
    await say(store, "내일 크레파스 가져가야 돼")
    transcript = store.state["supplies"]["transcript"]
    res = await say(store, "너 싫어 바보야")
    assert says(res) == [DISLIKE[0]] and store.state["supplies"]["transcript"] == transcript


@pytest.mark.parametrize("text", ["너무 싫어", "하기 싫어", "너 싫어 하기 싫어", "너 싫어 하기도 싫어", "너 싫어 장난감 싫어"])
async def test_quest_refusal_with_or_without_dislike_still_refuses(store, text):
    await start_toy(store)
    await say(store, text)
    assert store.state["overlay"] == "refusal"


@pytest.mark.parametrize("text", ["그만 저리 가", "이제 그만 저리 가", "그만해 저리 가", "저리 가 그만"])
async def test_stop_word_with_away_is_away(store, text):
    assert push_away(text) == {"intent": "away", "move": "away", "dislike": False}, text
    st = await standing_select(store)
    offer = dict(st["dialog"]["pending_offer"])
    res = await say(store, text)
    assert acts(res) == ["backoff"] and says(res) == [AWAY] and store.state["dialog"]["pending_offer"] == offer


@pytest.mark.parametrize("text", ["그만", "그만해", "이제 그만"])
def test_stop_word_alone_is_not_push(text):
    assert push_away(text) is None


async def test_long_dislike_in_converse_is_counted_with_empathy(store):
    calls = store.llm.calls
    res = await say(store, "너 싫어 바보야")                                 # 대기 중의 긴 말은 converse 가 맥락으로 본다
    assert store.llm.calls == calls + 1 and acts(res) == [] and says(res) == [DISLIKE[0]]
    assert len(store.state["dialog"]["push_away"]) == 1


async def test_reported_dislike_in_converse_is_not_counted(store):
    await say(store, "친구가 너 싫다고 했어")
    assert store.state["dialog"]["push_away"] == []


# ================================================================ 13) 리뷰 뒤 보강 — 되풀이하는 명령 "저리 가라고 했지" (korean_ux-2)
@pytest.mark.parametrize("text, move", [
    ("저리 가라고 했지", "away"), ("오지 말라고 했잖아", "away"), ("뒤로 가라고 했잖아", "back"), ("따라오지 말라고 했지", "away"),
    ("저리 가랬지", "away"), ("오지 말랬잖아", "away"), ("저리 가라고 했잖아", "away"),
])
def test_self_repeated_command_is_push(text, move):
    r = push_away(text)
    assert r and r["move"] == move, text
    assert intents.push_story(text) is None and intents.push_repeat(text)


def test_repeat_with_story_after_is_not_repeat():
    assert not intents.push_repeat("저리 가라고 했잖아 그래서 갔어")
    assert not intents.push_repeat("엄마가 저리 가라고 했잖아")
    assert intents.push_repeat("저리 가라고 했잖아 바보야")


@pytest.mark.parametrize("text", ["엄마가 저리 가라고 했어", "엄마가 저리 가라고 했잖아", "오지 말래", "엄마가 오지 말래",
                                  "선생님이 친구한테 저리 가라고 했어"])
def test_reported_command_is_still_reported(text):
    assert push_away(text) is None, text
    assert intents.push_story(text) == "reported", text


async def test_llm_away_for_self_repeat_backs_off(clock):
    store = Store(llm=PushLLM("away"), clock=clock, scenario="normal")
    text = "저리 가라고 했잖아 바보야"
    assert push_away(text) is None
    res = await say(store, text)
    assert store.llm.calls == 1 and acts(res) == ["backoff"] and says(res) == [AWAY]


async def test_llm_away_for_reported_repeat_does_not_move(clock):
    store = Store(llm=PushLLM("away"), clock=clock, scenario="normal")
    res = await say(store, "엄마가 저리 가라고 했잖아")
    assert acts(res) == [] and says(res) == [st_mod.PAST_STORY_LINE]


# ================================================================ 14) 리뷰 뒤 보강 — '미워' 섞인 말·존댓말·다그치는 말·'너 때문에' (korean_ux-3·4·5)
@pytest.mark.parametrize("text, move, dislike", [
    ("미워 저리 가", "away", False), ("가 버려 미워", "away", False), ("저리 가 버려 미워", "away", False), ("꺼져 미워", "away", False),
    ("미워 미워 너 미워", None, True), ("저리 가 너 싫어 미워", "away", True),
    ("저리 가세요", "away", False), ("뒤로 가세요", "back", False), ("비키세요", "away", False), ("물러나세요", "back", False),
    ("물러서세요", "back", False), ("꺼지세요", "away", False), ("떨어지세요", "away", False), ("저리 가란 말이야", "away", False),
    ("뒤로 가란 말이야", "back", False), ("저리 가라니까", "away", False), ("뒤로 가라니까", "back", False), ("저리 가라구", "away", False),
    ("따라오지 말랬지", "away", False), ("비키라니까", "away", False), ("꺼지라니까", "away", False), ("가 버리세요", "away", False),
    ("너 때문에 짜증나", None, True), ("너 때문에 싫어", None, True), ("니 싫어", None, True), ("니 미워", None, True),
    ("니도 싫어", None, True), ("너 개싫어", None, True), ("테미 개싫어", None, True), ("너무너무 싫어 너", None, True),
    ("싫어 너", None, True), ("미워 너", None, True), ("너 미워 죽겠어", None, True), ("너 진심 싫어", None, True),
])
def test_push_away_detects_more(text, move, dislike):
    r = push_away(text)
    assert r is not None, text
    assert (r["move"], r["dislike"]) == (move, dislike), text


@pytest.mark.parametrize("text", [
    "너무 미워", "엄마 미워", "미워", "거실로 가세요", "아니 싫어", "언니 싫어", "할머니 미워", "싫어 테미야", "싫어 너무",
    "하기 싫어 너무", "니 거야", "너 개 싫어?", "아니", "싫어요",
])
def test_push_away_ignores_more(text):
    assert push_away(text) is None, text


def test_dislike_search_more():
    assert intents.dislike_temi_in("너 싫어 하기도 싫어") is True
    assert intents.dislike_temi_in("너 때문에 짜증나") is True
    assert intents.dislike_temi_in("그거 너 싫어하잖아") is False
    assert intents.dislike_temi_in("아니 싫어") is False
    assert intents.dislike_temi_in("언니 싫어") is False
    assert intents.dislike_temi_in("하기 싫어 너무") is False
    assert intents.dislike_temi_in("오늘 할머니 미워") is False


async def test_mixed_hate_away_during_supplies_listen_is_not_transcribed(store):
    await arrive(store, supplies=None)
    await go(store, "robot_arrived", {"location": "entrance"})
    await say(store, "내일 크레파스 가져가야 돼")
    transcript = store.state["supplies"]["transcript"]
    res = await say(store, "미워 저리 가")
    assert acts(res) == ["backoff"] and store.state["supplies"]["transcript"] == transcript


async def test_honorific_away_during_quiz_is_not_graded(store):
    await start_book(store)
    await go(store, "robot_arrived", {"location": "reading"})                # 서버 이동이 끝나 서 있다
    assert store.state["quiz"]["listening"] is True
    calls = store.llm.calls
    res = await say(store, "저리 가세요")
    assert acts(res) == ["backoff"] and store.llm.calls == calls and store.state["quiz"]["listening"] is True


async def test_blame_on_refusal_reason_screen_is_empathy(store):
    await standing_select(store)
    await say(store, "하기 싫어")
    assert store.state["overlay"] == "refusal" and store.state["refusal"]["mode"] is None
    res = await say(store, "너 때문에 짜증나")
    assert says(res) == [DISLIKE[0]] and store.state["refusal"]["mode"] is None and store.state["overlay"] == "refusal"


# ================================================================ 15) 리뷰 뒤 보강 — 서버 이동 중의 대답 (korean_ux-9)
async def test_server_move_reply_waits_there(store):
    await arrive(store)
    res = await say(store, "저리 가 너 싫어")
    line = says(res)[0]
    assert line == f"알겠어. 지금은 현관으로 가는 중이라 거기서 기다릴게. {wording.DISLIKE_TAIL}"
    assert line.count("말해 줘") == 1 and "도착하면" not in line
    assert store.state["robot"]["moving_to"] == "entrance"


@pytest.mark.parametrize("text", ["너 싫어 그만해", "그만해 너 미워"])
def test_stop_word_with_dislike_only_is_not_push(text):
    assert push_away(text) is None


@pytest.mark.parametrize("text, move, dislike", [("저리 가 있어 줄래?", "away", False), ("아 너 너무 싫어 저리 좀 가 있어 줄래", "away", True),
                                                 ("뒤로 가 있어 줘", "back", False)])
def test_go_and_stay_there_with_request_ending(text, move, dislike):
    r = push_away(text)
    assert r and (r["move"], r["dislike"]) == (move, dislike), text


async def test_mock_converse_long_dislike_is_empathy_but_command_wins():
    r = await MockLLM().converse("너 싫어 바보야", {"history": []})
    assert r["intent"] == "chat" and r["speech"] == DISLIKE[0]
    r = await MockLLM().converse("너 싫어 거실로 가", {"history": []})
    assert r["intent"] == "go" and r["to"] == "living"                      # 명령이 섞이면 명령을 따른다 (규칙과 같게)


@pytest.mark.parametrize("text", ["너 싫어 다 했어", "너 싫어 힌트 줘"])
async def test_long_dislike_with_quest_answer_is_read_as_answer(store, text):
    await start_toy(store)
    res = await say(store, text)
    assert says(res) != [DISLIKE[0]] and store.state["dialog"]["push_away"] == []
