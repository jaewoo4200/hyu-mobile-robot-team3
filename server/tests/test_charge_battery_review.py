"""SPEC 23 충전하러 가기·Temi 배터리 — 2026-12-08 리뷰에서 확인된 결함의 회귀 테스트.

1) 배터리 질문("충전 다 됐어"·"배터리 괜찮아")이 앞선 대답 대기(전화 제안·'더 할래?'·시간 초과 질문·순서 제안·퀘스트 제안·
   준비물 확인·기분 묻기·장난감 '못 찾겠어')에서 짧은 '아니'·'없어'로 읽혀 퀘스트가 끝나거나 준비물이 '없음'이 되던 것 — '?' 있이·없이.
2) "충전하러 홈베이스로 가"·"홈베이스로 충전하러 가"·"충전하러 홈으로 가"가 그냥 go home_base(순찰 두 곳)로 읽히던 것.
3) "배터리 없어 충전해"처럼 배터리 이야기 뒤의 충전하라는 말이 배터리 질문으로 읽혀 움직이지 않던 것.
4) 따라가기(follow)가 미뤄 둔 충전·배터리 부족 자동 복귀를 끝없이 막던 것.
5) AUTO_CHARGE_LEVEL 이 30 이상이면 배터리 값마다 자동 복귀 경고가 되풀이되던 것.
6) 홈베이스를 지나가는 갔다가 돌아오기·순찰 중의 충전 말이 "충전하러 가는 중이야!"라고 하고는 다시 떠나던 것.
7) LLM 재확인이 공손한 부탁("충전하러 갈 수 있어?"·"충전하러 가는 게 어때?"·"충전하러 안 갈래?")을 물음·부정으로 막던 것."""
import pytest

from app import battery, intents
from app.state import apply
from tests.conftest import arrive, go, quest, rfid, start_toy

BATTERY_QS = ["충전 다 됐어", "충전 다 됐어?", "배터리 괜찮아", "배터리 괜찮아?"]
ANSWER_50 = "지금 배터리 50%야. 충전하고 있어."
MORE_CHOICES = ["finish_partial", "continue_quest"]
GO_CHARGE_PHRASES = ["충전하러 홈베이스로 가", "홈베이스로 충전하러 가", "충전하러 홈으로 가"]
LOW_THEN_ORDER = ["배터리 없어 충전해", "배터리 없어 충전 좀 해", "배터리 다 됐어 충전해", "배터리 떨어졌어 충전해",
                  "배터리 부족해 충전 좀 해", "배터리 얼마 안 남았어 충전해", "배터리 없어. 충전해"]
SUPPLY_SAY = "선생님이 내일 크레파스랑 물감 가져오래."


@pytest.fixture(autouse=True)
def default_auto_level(monkeypatch):
    """poc/.env 의 AUTO_CHARGE_LEVEL 과 상관없이 기본 문턱(15)으로 본다 (test_charge_battery.py 와 같은 까닭)."""
    monkeypatch.setenv(battery.AUTO_LEVEL_ENV, str(battery.AUTO_LEVEL_DEFAULT))


def says(res):
    return [e["text"] for e in res.events if e.get("kind") == "say"]


def gotos(res):
    return [a for a in res.robot_actions if a.get("action") == "goto"]


def rb(store):
    return store.state["robot"]


def choice_cmds(store):
    return [c.get("cmd") for c in store.state["dialog"]["choices"]]


def notes(store):
    return [n for n in store.state["parent"]["notifications"] if n["title"] == battery.NOTE_TITLE]


async def say(store, text):
    return await go(store, "child_say", {"text": text})


async def level(store, value, charging=False):
    return await go(store, "battery", {"level": value, "charging": charging})


async def tick(store):
    return await go(store, "tick", {}, role="system")


async def leave_home_base(store, where="living"):
    await go(store, "robot_arrived", {"location": where})
    assert rb(store)["location"] == where


def answered_battery(res):
    return any(t.startswith(ANSWER_50) for t in says(res))


async def mini_one_asked(store):
    """거절 → 그냥 싫어 → 아주 조금만(하나만) → 곰돌이 구조 → '여기까지 할까, 더 할래?'."""
    await arrive(store)
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "just_no"})
    await go(store, "refusal_tiny", {"option": "one"})
    await go(store, "robot_arrived", {"location": "toy_box1"})
    await rfid(store, "bear")
    assert quest(store, "q_toy")["mini"]["asked"] is True and choice_cmds(store) == MORE_CHOICES


async def supplies_check(store):
    """귀가 → 기분 → 준비물 말하기 → 확인(check) 단계."""
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    await go(store, "supplies_choose", {"how": "voice"})
    await say(store, SUPPLY_SAY)
    await go(store, "supplies_done_talking")
    assert store.state["supplies"]["step"] == "check"


# ================================================================ 1) 배터리 질문은 대답 대기의 '아니'가 아니다 (23.4)
@pytest.mark.parametrize("text", BATTERY_QS)
async def test_battery_question_does_not_decline_call_offer(store, text):
    # Arrange: 퀘스트 중 전화 제안 "엄마한테 전화해서 물어볼까?"
    await start_toy(store)
    await level(store, 50, charging=True)
    await say(store, "엄마가 이거 다른 데 두라고 했는데")
    assert store.state["dialog"]["pending_offer"]["kind"] == "call"
    # Act
    res = await say(store, text)
    # Assert: 배터리를 답하고, 거절 대답("알겠어! 그럼 …")·전화·퀘스트 끝은 없다
    assert answered_battery(res) and not any(t.startswith("알겠어") for t in says(res))
    assert store.state["call"]["status"] == "none"
    assert store.state["phase"] == "quest_running" and store.state["active_quest_id"] == "q_toy"


@pytest.mark.parametrize("text", BATTERY_QS)
async def test_battery_question_does_not_end_quest_at_more_question(store, text):
    # Arrange: '여기까지 할까, 더 할래?'
    await mini_one_asked(store)
    await level(store, 50, charging=True)
    # Act
    res = await say(store, text)
    # Assert: 퀘스트는 그대로, 질문 버튼도 그대로
    assert answered_battery(res)
    assert quest(store, "q_toy")["status"] == "active" and store.state["phase"] == "quest_running"
    assert choice_cmds(store) == MORE_CHOICES


@pytest.mark.parametrize("text", BATTERY_QS)
async def test_battery_question_does_not_answer_timeout_question(store, clock, text):
    # Arrange: 시간 초과 "여기까지 한 걸로 할까?"
    await start_toy(store)
    clock.advance(seconds=301)
    await tick(store)
    assert store.state["toy_rescue"]["timeout_asked"] is True
    await level(store, 50, charging=True)
    # Act
    res = await say(store, text)
    # Assert: 끝내지도(응) 이어 하지도(아니) 않고 질문이 남는다
    assert answered_battery(res)
    assert quest(store, "q_toy")["status"] == "active" and store.state["toy_rescue"]["timeout_asked"] is True
    assert choice_cmds(store) == MORE_CHOICES


@pytest.mark.parametrize("text", BATTERY_QS)
async def test_battery_question_does_not_answer_order_suggestion(store, text):
    # Arrange: 피곤 → 순서 제안
    await arrive(store, mood="tired")
    sug = store.state["refusal"]["pending_suggestion"]
    assert sug
    await level(store, 50, charging=True)
    # Act
    res = await say(store, text)
    # Assert
    assert answered_battery(res) and store.state["refusal"]["pending_suggestion"] == sug


@pytest.mark.parametrize("text", BATTERY_QS)
async def test_battery_question_does_not_decline_fresh_quest_offer(store, text):
    # Arrange: "… 장난감 구조대부터 해볼까?"
    await arrive(store)
    offer = store.state["dialog"]["pending_offer"]
    assert offer["kind"] == "quest" and not offer.get("declined")
    await level(store, 50, charging=True)
    # Act
    res = await say(store, text)
    # Assert: 다음 후보("그럼 …부터 해볼까?")로 넘어가지 않고 제안·버튼이 남는다
    assert answered_battery(res) and not any(t.startswith("그럼") for t in says(res))
    now = store.state["dialog"]["pending_offer"]
    assert now["quest_id"] == offer["quest_id"] and not now.get("declined")
    assert "offer_answer" in choice_cmds(store)


async def test_battery_question_does_not_open_refusal_after_every_offer_declined(store):
    # Arrange: 제안을 모두 거절 → "그럼 하고 싶은 걸 말해 줘."
    await arrive(store)
    await say(store, "다른 거")
    await say(store, "다른 거")
    assert store.state["dialog"]["offer_exhausted"] is True
    await level(store, 50, charging=True)
    # Act
    res = await say(store, "충전 됐어")
    # Assert: 거절 화면(이유 묻기)이 아니라 배터리 대답
    assert answered_battery(res) and store.state["overlay"] is None


@pytest.mark.parametrize("text", BATTERY_QS + ["배터리 없어?", "배터리 있어?", "배터리 없어"])
async def test_battery_question_does_not_answer_supply_check(store, text):
    # Arrange
    await supplies_check(store)
    await level(store, 50, charging=True)
    before = [(i["name"], i["status"]) for i in store.state["supplies"]["items"]]
    # Act
    res = await say(store, text)
    # Assert: 준비물 있음/없음을 적지 않고, 배터리를 답한 뒤 준비물 질문을 다시 붙인다
    assert [(i["name"], i["status"]) for i in store.state["supplies"]["items"]] == before
    assert store.state["supplies"]["step"] == "check"
    assert answered_battery(res) and "크레파스" in says(res)[-1]


@pytest.mark.parametrize("text", ["배터리 없어", "배터리 없어?"])
async def test_battery_question_does_not_skip_supplies_at_ask(store, text):
    # Arrange: "내일 가져갈 거 있어?"
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    assert store.state["supplies"]["step"] == "ask"
    # Act
    await say(store, text)
    # Assert: '없어'(건너뛰기)로 읽지 않는다
    assert store.state["phase"] == "supplies" and store.state["supplies"]["step"] == "ask"


@pytest.mark.parametrize("text", BATTERY_QS)
async def test_battery_question_is_not_read_as_mood(store, text):
    # Arrange: "오늘 기분은 어때?"
    await go(store, "child_detected")
    await level(store, 50, charging=True)
    # Act
    res = await say(store, text)
    # Assert: 기분(괜찮아 → soso)으로 넘어가지 않고 배터리를 답한 뒤 기분을 다시 묻는다
    assert store.state["mood"] is None and store.state["phase"] == "greeting"
    assert answered_battery(res) and says(res)[-1].endswith("오늘 기분은 어때?")


@pytest.mark.parametrize("text", ["배터리 없어", "배터리 없어?"])
async def test_battery_question_does_not_give_up_toy(store, text):
    # Arrange: 장난감 구조대, 곰돌이 안내 중
    await start_toy(store)
    # Act
    await say(store, text)
    # Assert: '못 찾겠어'(없어)로 읽지 않는다
    assert all(t["status"] != "missing" for t in store.state["toys"])
    assert store.state["toy_rescue"].get("help") is None


# ================================================================ 2) 곳 이름이 붙은 "충전하러 가" (23.2)
@pytest.mark.parametrize("text", GO_CHARGE_PHRASES + ["충전하러 홈베이스로 갈래?", "테미야 홈베이스로 충전하러 가자"])
def test_charge_said_reads_place_around_charge_trip(text):
    assert intents.charge_said(text) is True
    assert intents.rule_command(text) == {"intent": "charge"}
    assert intents.parse(text)["intent"] == "charge"


@pytest.mark.parametrize("text", ["폰 충전하러 홈베이스로 가", "충전하러 홈베이스로 갔어", "충전하러 홈베이스로 가?"])
def test_charge_said_still_ignores_object_past_and_question_with_place(text):
    assert intents.charge_said(text) is False
    assert (intents.rule_command(text) or {}).get("intent") != "charge"


@pytest.mark.parametrize("text", ["충전하러 홈베이스로 가?", "폰 충전하러 홈베이스로 가"])
def test_charge_and_home_base_are_not_a_two_stop_route(text):
    # '충전'과 '홈베이스'는 같은 곳 — 순찰(그냥 go home_base)이 아니라 converse(LLM·서버 재확인)로
    assert intents.rule_route(text) is None


def test_real_two_stop_route_through_home_base_is_kept():
    r = intents.rule_route("홈베이스랑 입구 순찰해 줘")
    assert r and r["stops"] == ["home_base", "entrance"]


@pytest.mark.parametrize("text", GO_CHARGE_PHRASES)
async def test_place_charge_phrase_goes_to_charge_and_says_charge_start(store, text):
    # Arrange
    await leave_home_base(store)
    # Act
    res = await say(store, text)
    arrived = await go(store, "robot_arrived", {"location": "home_base"})
    # Assert
    assert gotos(res) == [{"action": "goto", "location": "home_base"}] and says(res) == [battery.GO_LINE]
    assert says(arrived) == [battery.ARRIVED_LINE]


@pytest.mark.parametrize("text", GO_CHARGE_PHRASES)
async def test_place_charge_phrase_is_deferred_during_quest(store, text):
    # Arrange
    await start_toy(store)
    # Act
    res = await say(store, text)
    # Assert: 거절("여기 있을게. 다 하고 같이 가자!")이 아니라 미룸
    assert gotos(res) == [] and says(res) == [battery.PENDING_LINE]
    assert rb(store)["charge_pending"]["by"] == "child"


@pytest.mark.parametrize("text", GO_CHARGE_PHRASES)
async def test_place_charge_phrase_while_charging_says_already(store, text):
    # Arrange: 홈베이스에서 충전 중
    await level(store, 70, charging=True)
    # Act
    res = await say(store, text)
    # Assert
    assert gotos(res) == [] and says(res) == [battery.ALREADY_LINE]


# ================================================================ 3) 배터리 이야기 + 충전하라는 말 (23.2·23.4)
@pytest.mark.parametrize("text", LOW_THEN_ORDER)
def test_low_battery_remark_then_order_is_charge_not_question(text):
    assert intents.battery_question(text) is False
    assert intents.rule_command(text) == {"intent": "charge"}


@pytest.mark.parametrize("text", ["배터리 엄청 조금 있어 충전해", "배터리 조금 있어 충전 좀 해"])
def test_any_battery_remark_ending_in_order_is_not_a_battery_question(text):
    assert intents.battery_question(text) is False


@pytest.mark.parametrize("text", ["배터리 없어", "배터리 없어?", "충전 다 됐어?", "배터리 없으면 충전해"])
def test_battery_remark_without_order_keeps_old_reading(text):
    # Arrange·Act
    cmd = intents.rule_command(text)
    # Assert: 질문은 질문으로, '없으면'(그러면 나중에)은 충전 명령이 아니다
    assert (cmd or {}).get("intent") != "charge"
    assert intents.battery_question(text) is (text != "배터리 없으면 충전해")


@pytest.mark.parametrize("text", LOW_THEN_ORDER)
async def test_low_battery_remark_then_order_sends_temi(store, text):
    # Arrange
    await leave_home_base(store)
    await level(store, 40)
    # Act
    res = await say(store, text)
    # Assert
    assert gotos(res) == [{"action": "goto", "location": "home_base"}] and says(res) == [battery.GO_LINE]
    assert rb(store)["task"]["charge"] is True


# ================================================================ 4) 따라가기는 미룬 충전·자동 복귀를 막지 않는다 (23.2·23.5)
async def test_low_battery_during_follow_goes_to_charge_at_once(store):
    # Arrange: 거실에서 따라오는 중
    await leave_home_base(store)
    await say(store, "따라와")
    assert rb(store)["task"]["kind"] == "follow"
    # Act
    res = await level(store, 12)
    # Assert: 미루지 않고 바로 — 따라가기는 충전하러 가는 이동이 이어받는다
    assert gotos(res) == [{"action": "goto", "location": "home_base"}] and says(res) == [battery.AUTO_GO_LINE]
    t = rb(store)["task"]
    assert t["kind"] == "go" and t["charge"] is True and t["by"] == "auto" and rb(store)["charge_pending"] is None


async def test_child_pending_is_flushed_on_tick_even_while_following(store):
    # Arrange: 퀘스트 중 미룬 충전 → 퀘스트 끝 → 바로 "따라와"
    await start_toy(store)
    await say(store, "충전해 줘")
    await go(store, "parent_override", {"quest_id": "q_toy", "status": "done"}, role="parent")
    await say(store, "따라와")
    assert rb(store)["task"]["kind"] == "follow" and rb(store)["charge_pending"]
    # Act
    res = await tick(store)
    # Assert
    assert gotos(res) == [{"action": "goto", "location": "home_base"}] and says(res) == [battery.LATER_GO_LINE]
    assert rb(store)["task"]["charge"] is True and rb(store)["charge_pending"] is None


async def test_child_trip_still_waits_for_a_place_move(store):
    # Arrange: 미룬 충전이 있고, 아이가 시킨 입구 이동 중
    await start_toy(store)
    await say(store, "충전해 줘")
    await go(store, "parent_override", {"quest_id": "q_toy", "status": "done"}, role="parent")
    store.state["robot"]["moving_to"] = "entrance"
    store.state["robot"]["task"] = {"kind": "go", "to": "entrance", "step": "going", "at": "2026-11-02T16:00:00+09:00"}
    # Act
    res = await tick(store)
    # Assert: 어디로 가는 이동은 끝날 때까지 기다린다(따라가기만 이어받는다)
    assert gotos(res) == [] and rb(store)["charge_pending"]


# ================================================================ 5) 문턱이 30 이상이어도 한 번만 (23.5)
@pytest.mark.parametrize("limit, expect", [(0, 30), (15, 30), (29, 30), (30, 31), (40, 41), (100, 101)])
def test_rearm_level_sits_above_threshold(limit, expect):
    assert battery.rearm_level(limit) == expect


async def test_auto_threshold_at_or_above_rearm_level_still_fires_once(store, monkeypatch):
    # Arrange: 문턱 40, 퀘스트 중(바쁨)
    monkeypatch.setenv(battery.AUTO_LEVEL_ENV, "40")
    await start_toy(store)
    await leave_home_base(store, "toy_box1")
    # Act: 35·35(웹이 같은 값을 다시 보냄)·34·33
    results = [await level(store, v) for v in (35, 35, 34, 33)]
    # Assert: 아이 말 한 번, 부모 알림 한 번
    lines = [t for r in results for t in says(r)]
    assert lines == [battery.AUTO_PENDING_LINE] and len(notes(store)) == 1


async def test_high_threshold_rearms_only_above_threshold(store, monkeypatch):
    # Arrange: 문턱 40, 한 번 일어남
    monkeypatch.setenv(battery.AUTO_LEVEL_ENV, "40")
    await start_toy(store)
    await leave_home_base(store, "toy_box1")
    await level(store, 35)
    # Act
    await level(store, 41)
    # Assert
    assert rb(store)["battery"]["auto_at"] is None


def test_updated_default_limit_keeps_spec_rearm_at_thirty():
    old = {"level": 14, "charging": False, "updated_at": "x", "auto_at": "y"}
    assert battery.updated(old, {"level": 29, "charging": False}, "z")["auto_at"] == "y"
    assert battery.updated(old, {"level": 30, "charging": False}, "z")["auto_at"] is None


# ================================================================ 6) 홈베이스를 지나가는 이동 중의 충전 말 (23.2)
async def test_charge_during_go_and_back_to_home_base_stays_to_charge(store):
    # Arrange: 홈베이스 갔다가 돌아오는 길(가는 중)
    await leave_home_base(store)
    await say(store, "홈베이스 갔다가 와")
    assert rb(store)["task"]["kind"] == "go_and_back" and rb(store)["moving_to"] == "home_base"
    # Act
    res = await say(store, "충전해")
    arrived = await go(store, "robot_arrived", {"location": "home_base"})
    # Assert: goto 를 다시 보내지 않고, 도착하면 돌아가지 않고 충전
    assert says(res) == [battery.GOING_LINE] and gotos(res) == []
    assert says(arrived) == [battery.ARRIVED_LINE]
    assert not any(a["action"] == "goto_mark" for a in arrived.robot_actions) and rb(store)["task"] is None


async def test_charge_during_route_stop_at_home_base_drops_remaining_stops(store):
    # Arrange: 홈베이스 → 입구 순찰, 지금 홈베이스로 가는 중
    await leave_home_base(store)
    await say(store, "홈베이스랑 입구 순찰해 줘")
    assert rb(store)["task"]["kind"] == "route" and rb(store)["moving_to"] == "home_base"
    # Act
    await say(store, "충전해")
    arrived = await go(store, "robot_arrived", {"location": "home_base"})
    # Assert
    assert says(arrived) == [battery.ARRIVED_LINE] and gotos(arrived) == []


async def test_parent_send_to_charge_during_go_and_back_stays_to_charge(store):
    # Arrange
    await leave_home_base(store)
    await say(store, "홈베이스 갔다가 와")
    # Act
    await go(store, "send_to_charge", {}, role="parent")
    t = rb(store)["task"]
    arrived = await go(store, "robot_arrived", {"location": "home_base"})
    # Assert
    assert t["kind"] == "go" and t["charge"] is True and t["by"] == "parent"
    assert says(arrived) == [battery.ARRIVED_LINE] and not any(a["action"] == "goto_mark" for a in arrived.robot_actions)


async def test_charge_while_returning_from_home_base_goes_back_to_charge(store):
    # Arrange: 홈베이스에 다녀와 돌아오는 중(아까 그 자리로)
    await leave_home_base(store)
    await say(store, "홈베이스 갔다가 와")
    await go(store, "robot_arrived", {"location": "home_base"})
    assert rb(store)["task"]["step"] == "returning"
    # Act
    res = await say(store, "충전해")
    # Assert: 다시 홈베이스로
    assert gotos(res) == [{"action": "goto", "location": "home_base"}] and rb(store)["task"]["charge"] is True


# ================================================================ 7) 공손한 부탁은 LLM 재확인이 막지 않는다 (23.2)
POLITE = ["충전하러 갈 수 있어?", "충전하러 가는 게 어때?", "충전하러 안 갈래?", "충전 좀 할 수 있어?", "충전하러 가면 어때?",
          "충전하러 가야 하지 않아?"]


@pytest.mark.parametrize("text", POLITE)
def test_charge_blocked_lets_polite_requests_through(text):
    assert intents.charge_blocked(text) is None


@pytest.mark.parametrize("text, why", [("충전하지 말고 안 갈래?", "negated"), ("충전하러 안 가", "negated"),
                                       ("충전하면 뭐가 좋아?", "question"), ("충전해?", "question")])
def test_charge_blocked_keeps_real_negation_and_questions(text, why):
    assert intents.charge_blocked(text) == why


@pytest.mark.parametrize("text", POLITE)
async def test_llm_charge_for_polite_request_sends_temi(store, text):
    # Arrange
    await leave_home_base(store)
    now = store.clock.now()
    r1 = apply(store.state, "temi", "child_say", {"text": text}, now)
    req = next(x for x in r1.llm_requests if x["fn"] == "converse")
    # Act
    res = apply(r1.state, "llm", req["then"], {"result": {"intent": "charge", "speech": "응, 충전하러 갈게!"}, "ctx": req["ctx"]}, now)
    # Assert
    assert gotos(res) == [{"action": "goto", "location": "home_base"}] and res.state["robot"]["task"]["charge"] is True
