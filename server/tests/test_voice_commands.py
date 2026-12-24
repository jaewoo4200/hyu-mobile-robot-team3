"""SPEC 12 말로 시키기(음성 명령)와 대화 맥락: 규칙 명령·converse(mock)·실행 허용 목록·robot.task·dialog.history."""
import pytest

from app.intents import parse, rule_command
from app.llm import MockLLM
from app.wording import LOOK_UNKNOWN_LINE
from tests.conftest import arrive, events_of, go, quest, start_book, start_toy


def acts(res, action=None):
    return [r for r in res.robot_actions if action is None or r["action"] == action]


def says(res):
    return [e["text"] for e in events_of(res, "say")]


def task(store):
    return store.state["robot"]["task"]


async def say(store, text):
    return await go(store, "child_say", {"text": text})


# ---------------------------------------------------------------- 규칙 명령 (LLM 없이)
async def test_stop_rule_stops_robot_and_clears_task(store):
    await say(store, "이리 와")
    assert task(store)["kind"] == "follow"
    llm_calls = store.llm.calls
    res = await say(store, "멈춰")
    assert [a["action"] for a in acts(res)] == ["stop"]
    assert says(res) == ["멈췄어."] and task(store) is None
    assert store.llm.calls == llm_calls                       # 규칙으로 바로 (LLM 호출 없음)


async def test_look_turn_head_rules(store):
    res = await say(store, "날 봐")
    # "헤이 테미"가 들린 방향을 모르면(robot.wake 없음) 돌지 않고 앞에 있을 때만 본다고 알려 준다 (SPEC 16.4)
    assert acts(res) == [{"action": "look", "turn": None}] and says(res) == [LOOK_UNKNOWN_LINE]
    assert task(store)["kind"] == "look"
    res = await say(store, "한 바퀴 돌아")
    assert acts(res, "turn")[0]["deg"] == 360 and says(res) == ["빙글!"] and task(store) is None
    res = await say(store, "뒤돌아")
    assert acts(res, "turn")[0]["deg"] == 180
    res = await say(store, "왼쪽으로 돌아")
    assert acts(res, "turn")[0]["deg"] == -90
    res = await say(store, "고개 들어")
    assert acts(res, "tilt")[0]["deg"] == 30 and says(res) == ["이렇게?"]
    res = await say(store, "고개 숙여")
    assert acts(res, "tilt")[0]["deg"] == -15


async def test_look_task_expires_after_a_few_seconds(store, clock):
    await say(store, "날 봐")
    assert task(store)["kind"] == "look"
    clock.advance(seconds=9)
    await store.dispatch("system", "tick", {})
    assert task(store) is None


async def test_repeat_says_last_line_without_changing_screen(store):
    await arrive(store)
    before = store.state["dialog"]["temi_says"]
    choices = list(store.state["dialog"]["choices"])
    res = await say(store, "다시 말해 줘")
    assert says(res) == [before]
    assert store.state["dialog"]["temi_says"] == before and store.state["dialog"]["choices"] == choices
    assert acts(res) == []


async def test_status_lists_remaining_quests_and_score(store):
    await arrive(store)
    res = await say(store, "남은 거 뭐 있어")
    # 퀘스트 고르기 화면: 이름·점수를 말하고 첫 퀘스트를 제안한다 — "응"만 해도 시작 (SPEC 16.2, 팀원 메모 K8)
    assert says(res) == ["장난감 구조대랑 독서 퀴즈가 남았어. 지금 0점이야. 장난감 구조대부터 해볼까?"]
    assert store.state["dialog"]["pending_offer"]["quest_id"] == "q_toy"
    await go(store, "choose_quest", {"quest_id": "q_toy"})
    await go(store, "start_quest", {"quest_id": "q_toy"})
    res = await say(store, "지금 뭐 해야 돼")
    assert says(res) == ["지금은 장난감 구조대 하는 중이야. 곰돌이를 1번 상자에 넣으면 돼. 그다음 독서 퀴즈가 남았어. 지금 0점이야. 목표는 60점!"]
    assert acts(res) == []


# ---------------------------------------------------------------- converse (mock 규칙) — 이동
async def test_go_and_arrive(store):
    res = await say(store, "거실로 가")
    assert [(a["action"], a.get("location")) for a in acts(res)] == [("goto", "living")]
    assert says(res) == ["응, 거실로 갈게!"]
    assert task(store)["kind"] == "go" and task(store)["to"] == "living" and store.state["robot"]["moving_to"] == "living"
    res = await go(store, "robot_arrived", {"location": "living"})
    assert says(res) == ["거실이야!"] and task(store) is None and store.state["robot"]["location"] == "living"
    res = await say(store, "거실로 가")
    assert acts(res) == [] and says(res) == ["여기가 벌써 거실이야!"]


async def test_go_and_back_full_cycle(store):
    res = await say(store, "입구로 갔다가 다시 와")
    assert [(a["action"], a.get("location")) for a in acts(res)] == [("mark_here", None), ("goto", "entrance")]
    assert says(res) == ["입구에 갔다가 금방 올게!"]
    t = task(store)
    assert t["kind"] == "go_and_back" and t["to"] == "entrance" and t["step"] == "going" and t["origin"] == "home_base"

    res = await go(store, "robot_arrived", {"location": "entrance"})
    assert [(a["action"], a.get("location")) for a in acts(res)] == [("goto_mark", "here")]
    assert task(store)["step"] == "returning" and store.state["robot"]["moving_to"] == "here"
    assert says(res) == ["입구 도착! 이제 돌아갈게."]

    res = await go(store, "robot_arrived", {"location": "here"})
    assert says(res) == ["다녀왔어!"] and task(store) is None
    assert store.state["robot"]["location"] == "home_base" and store.state["robot"]["moving_to"] is None


async def test_go_and_back_from_real_log_sentence(store):
    """실기기 로그 문장: 앞의 '날 봐'보다 '갔다가 여기로 다시 와'가 이긴다."""
    res = await say(store, "어디 보니 날 봐야지 그리고 거실 갔다가 여기로 다시 와")
    assert [a["action"] for a in acts(res)] == ["mark_here", "goto"] and task(store)["to"] == "living"


async def test_go_failure_ends_task_without_return(store):
    await say(store, "입구로 갔다가 다시 올래")
    res = await go(store, "robot_failed", {"location": "entrance", "reason": "timeout"})
    assert acts(res) == []                                   # 돌아오기 시도 안 함
    assert says(res) == ["거기까지 못 갔어. 길이 막혔나 봐."] and task(store) is None


async def test_return_failure_without_saved_position(store):
    await say(store, "입구 갔다 와")
    await go(store, "robot_arrived", {"location": "entrance"})
    res = await go(store, "robot_failed", {"location": "here", "reason": "no_position"})
    assert says(res) == ["아까 그 자리를 기억 못 했어. 여기 있을게."] and task(store) is None


async def test_come_follows_and_unknown_place_answers(store):
    res = await say(store, "이리 와")
    assert [a["action"] for a in acts(res)] == ["follow"] and says(res) == ["응, 따라갈게!"]
    res = await say(store, "놀이방 갔다가 와")
    assert acts(res) == [] and says(res) == ["거기는 아직 몰라. 거실·입구·아이 방은 갈 수 있어."]
    res = await say(store, "주방으로 가")
    assert acts(res) == [] and "위험" in says(res)[0]


async def test_here_is_report_only_location(store):
    await go(store, "remote_connect", {"on": True}, role="parent")
    with pytest.raises(ValueError):
        await go(store, "remote_goto", {"location": "here"}, role="parent")
    await go(store, "robot_arrived", {"location": "here"})   # 로봇 보고는 받는다
    assert store.state["robot"]["location"] == "here"


# ---------------------------------------------------------------- 허용 목록·거절
async def test_move_refused_during_quest_but_look_works(store):
    await start_toy(store)
    res = await say(store, "거실로 가")
    assert acts(res, "goto") == [] and task(store) is None
    assert says(res) == ["지금은 장난감 구조대 하는 중이라 여기 있을게. 다 하고 같이 가자!"]
    res = await say(store, "이리 와")
    assert acts(res, "follow") == []
    res = await say(store, "날 봐")
    assert [a["action"] for a in acts(res)] == ["look"]
    assert quest(store, "q_toy")["status"] == "active"


async def test_look_does_not_cut_server_guide_move(store):
    await arrive(store)
    await go(store, "choose_quest", {"quest_id": "q_toy"})
    await go(store, "start_quest", {"quest_id": "q_toy"})    # 곰돌이 집(toy_box1)으로 가는 중
    res = await say(store, "날 봐")
    assert acts(res) == [] and says(res) == ["지금은 1번 바구니로 가는 중이야. 도착하면 다시 말해 줘!"]
    assert store.state["robot"]["moving_to"] == "toy_box1"
    res = await say(store, "멈춰")                              # 멈춰는 된다
    assert [a["action"] for a in acts(res)] == ["stop"] and store.state["robot"]["moving_to"] is None


async def test_move_refused_during_parent_remote(store):
    await arrive(store)
    await go(store, "remote_connect", {"on": True}, role="parent")
    res = await say(store, "거실로 가")
    assert acts(res, "goto") == [] and says(res) == ["지금은 엄마가 나를 움직이고 있어."]


async def test_remote_goto_and_connect_clear_task(store):
    await say(store, "입구로 갔다가 다시 와")
    await go(store, "remote_connect", {"on": True}, role="parent")
    assert task(store) is None
    await go(store, "remote_connect", {"on": False}, role="parent")
    await say(store, "거실로 가")
    assert task(store)["kind"] == "go"
    await go(store, "remote_connect", {"on": True}, role="parent")
    assert task(store) is None


async def test_safety_overlay_blocks_everything_but_stop(store):
    await arrive(store)
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    assert store.state["overlay"] == "danger_door"
    temi_says = store.state["dialog"]["temi_says"]
    for t in ("한 바퀴 돌아", "날 봐", "거실로 가", "남은 거 뭐 있어"):
        res = await say(store, t)
        assert acts(res) == [] and says(res) == [], t
    res = await say(store, "멈춰")
    assert [a["action"] for a in acts(res)] == ["stop"] and says(res) == []   # 말 없이 멈춤만
    assert store.state["dialog"]["temi_says"] == temi_says and store.state["overlay"] == "danger_door"
    # 안전 화면 중에 도착한 LLM 대답도 움직이지 않는다
    res = await store.dispatch("llm", "llm_converse", {"result": {"intent": "go", "to": "living", "speech": "응"},
                                                       "ctx": {"turn": store.state["dialog"]["turn"]}})
    assert acts(res) == []


async def test_task_cleared_by_kitchen_door(store):
    await say(store, "거실로 가")
    assert task(store)["kind"] == "go"
    res = await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    assert task(store) is None and acts(res, "goto")[0]["location"] == "kitchen_watch"
    res = await go(store, "robot_arrived", {"location": "living"})
    assert "거실이야!" not in says(res)


async def test_task_cleared_by_server_guide_move(store):
    await arrive(store)
    await say(store, "입구로 갔다가 다시 와")
    assert task(store)["kind"] == "go_and_back"
    await go(store, "choose_quest", {"quest_id": "q_toy"})
    res = await go(store, "start_quest", {"quest_id": "q_toy"})   # 바구니 안내 이동(서버) → 말로 시킨 작업 끝
    assert acts(res, "goto")[0]["location"] == "toy_box1" and task(store) is None
    res = await go(store, "robot_arrived", {"location": "entrance"})
    assert acts(res, "goto_mark") == []


async def test_late_converse_result_is_dropped(store):
    await say(store, "거실로 가")                              # turn 1 → 실행됨
    await go(store, "robot_arrived", {"location": "living"})
    old = store.state["dialog"]["turn"]
    await say(store, "멈춰")                                  # turn 2
    res = await store.dispatch("llm", "llm_converse", {"result": {"intent": "go", "to": "entrance", "speech": "응"},
                                                       "ctx": {"turn": old}})
    assert acts(res) == []


async def test_llm_unknown_location_and_korean_name(store):
    res = await store.dispatch("llm", "llm_converse", {"result": {"intent": "go", "to": "kitchen_watch", "speech": "응"}, "ctx": {}})
    assert acts(res) == [] and "위험" in says(res)[0]
    res = await store.dispatch("llm", "llm_converse", {"result": {"intent": "go", "to": "거실", "speech": "응"}, "ctx": {}})
    assert acts(res, "goto")[0]["location"] == "living"
    res = await store.dispatch("llm", "llm_converse", {"result": {"intent": "turn", "deg": 45, "speech": "응"}, "ctx": {}})
    assert acts(res, "turn")[0]["deg"] == 90


# ---------------------------------------------------------------- 대답 대기를 먼저 (SPEC 12.5)
async def test_quiz_answer_is_not_hijacked(store):
    await start_book(store)
    assert store.state["quiz"]["listening"]
    res = await say(store, "날 봐")                             # 퀴즈 답을 듣는 중 → 답으로 채점 (look 아님)
    assert acts(res, "look") == [] and store.state["quiz"]["wrong_count"][0] == 1
    res = await say(store, "하늘로 둥실 떠올랐어")
    assert store.state["quiz"]["correct"] == 1 and acts(res, "look") == []


async def test_repeat_during_quiz_repeats_question_not_graded(store):
    await start_book(store)
    q1 = store.state["dialog"]["temi_says"]
    res = await say(store, "뭐라고?")
    assert says(res) == [q1] and store.state["quiz"]["wrong_count"][0] == 0 and store.state["quiz"]["listening"]


async def test_supplies_listening_is_not_hijacked(store):
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    await go(store, "supplies_choose", {"how": "voice"})
    res = await say(store, "날 봐 내일 색종이 가져가야 돼")
    assert acts(res) == [] and "색종이" in store.state["supplies"]["transcript"]
    res = await say(store, "한 바퀴 돌아")
    assert acts(res) == [] and "한 바퀴 돌아" in store.state["supplies"]["transcript"]


async def test_mini_question_answered_before_commands_and_choices_kept(store):
    await arrive(store)
    await go(store, "choose_quest", {"quest_id": "q_toy"})
    await go(store, "start_quest", {"quest_id": "q_toy", "mini": "one"})
    await go(store, "robot_arrived", {"location": "toy_box1"})
    from tests.conftest import rfid
    await rfid(store, "bear")
    choices = list(store.state["dialog"]["choices"])
    assert any(ch.get("cmd") == "finish_partial" for ch in choices)
    res = await say(store, "날 봐")                             # 질문 버튼은 그대로, 말만
    assert says(res) == [LOOK_UNKNOWN_LINE] and store.state["dialog"]["choices"] == choices
    res = await say(store, "그만")                              # '그만' = 여기까지 (멈춤 아님)
    assert quest(store, "q_toy")["status"] == "partial"


async def test_timeout_question_answered_by_voice(store, clock):
    await start_toy(store)
    clock.advance(seconds=301)
    await store.dispatch("system", "tick", {})
    assert store.state["toy_rescue"]["timeout_asked"]
    await say(store, "조금만 더")
    assert quest(store, "q_toy")["status"] == "active" and not store.state["toy_rescue"]["timeout_asked"]
    clock.advance(seconds=121)
    await store.dispatch("system", "tick", {})
    await say(store, "응 여기까지")
    assert quest(store, "q_toy")["status"] == "partial"


async def test_quest_select_move_goes_to_converse_but_choice_still_works(store):
    await arrive(store)
    res = await say(store, "거실로 가")
    assert acts(res, "goto")[0]["location"] == "living" and store.state["phase"] == "quest_select"
    await say(store, "장난감부터 할래")
    assert store.state["active_quest_id"] == "q_toy"


# ---------------------------------------------------------------- 대화 맥락
async def test_history_keeps_last_eight_and_reset_clears(store):
    for i in range(6):
        await say(store, f"오늘 그림 {i}장 그렸어")
    h = store.state["dialog"]["history"]
    assert len(h) == 8 and h[-1]["who"] == "temi" and h[-2] == {"who": "child", "text": "오늘 그림 5장 그렸어", "at": "16:00"}
    assert {x["who"] for x in h} == {"child", "temi"}
    await go(store, "reset", {"scenario": "normal"}, role="sim")
    assert store.state["dialog"]["history"] == [] and store.state["robot"]["task"] is None


async def test_chat_does_not_repeat_previous_line(store):
    res1 = await say(store, "오늘 학교에서 그림 그렸어")
    res2 = await say(store, "선생님이 칭찬해 줬어")
    assert says(res1) and says(res2) and says(res1)[0] != says(res2)[0]
    assert "퀘스트" not in says(res1)[0]                       # idle 에선 퀘스트로 끌고 가지 않는다


async def test_mock_converse_avoids_previous_temi_line():
    llm = MockLLM()
    first = await llm.converse("오늘 그림 그렸어", {"phase": "idle", "history": []})
    assert first["intent"] == "chat" and first["offer"] == "none"
    again = await llm.converse("오늘 그림 그렸어", {"phase": "idle", "history": [{"who": "temi", "text": first["speech"]}],
                                                  "last_temi": first["speech"]})
    assert again["speech"] != first["speech"]
    cmd = await llm.converse("입구로 갔다가 다시 와", {})
    assert cmd["intent"] == "go_and_back" and cmd["to"] == "entrance"
    call = await llm.converse("엄마가 이거 다른 데 두라고 했는데", {})
    assert call["offer"] == "call"


async def test_offer_call_still_works_via_converse(store):
    await store.dispatch("llm", "llm_converse", {"result": {"intent": "chat", "speech": "아빠한테 전화해서 물어볼까?", "offer": "call"},
                                                 "ctx": {}})
    off = store.state["dialog"]["pending_offer"]
    assert off and off["who"] == "아빠"


def test_rule_parser_never_reads_answers_as_commands():
    for t in ("구름빵", "색종이", "하늘로 둥실 떠올랐어", "버스에 갇힌 아빠", "독서부터 할래", "장난감부터 할래", "넣었어",
              "거기서 뭐해", "나 봐도 돼?", "멈추지 마", "가방 가져와", "와!", "엄마가 뭐라고 했는데"):
        assert rule_command(t) is None, t
        assert parse(t)["intent"] == "chat", t
    assert rule_command("그만") == {"intent": "stop", "weak": True}   # '그만'은 움직이는 중일 때만 멈춤
    assert parse("화장실 갔다 와도 돼?")["move"] is False
    assert parse("나 입구 갔다가 올게")["intent"] == "chat"         # 아이 자신의 말
