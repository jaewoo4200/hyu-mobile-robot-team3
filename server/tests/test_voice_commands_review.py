"""SPEC 12 말로 시키기 — 2026-11-10 리뷰에서 찾은 결함의 회귀 테스트.
(퀘스트가 아이 이동을 이어받기·준비물 단계 명령·늦은 LLM 대답·부모 원격·'그만'·quest_select 대화·측면 관찰 멈춤 등)"""
from datetime import timedelta

from app import rules
from app.intents import DANGER_PLACE_LINE, UNKNOWN_PLACE_LINE
from app.state import apply
from app.wording import LOOK_UNKNOWN_LINE
from tests.conftest import arrive, events_of, go, quest, rfid, start_toy


def acts(res, action=None):
    return [r for r in res.robot_actions if action is None or r["action"] == action]


def says(res):
    return [e["text"] for e in events_of(res, "say")]


def task(store):
    return store.state["robot"]["task"]


async def say(store, text, **extra):
    return await go(store, "child_say", dict({"text": text}, **extra))


GUIDE_LINE = "여기가 곰돌이 집이야! 곰돌이를 넣어 줘."


# ---------------------------------------------------------------- 퀘스트 시작이 아이 이동을 이어받는다 (SPEC 12.1·12.2)
async def test_go_and_back_to_guide_basket_is_taken_over_by_toy_quest(store):
    await arrive(store)
    res = await say(store, "1번 바구니로 갔다가 와")
    assert [(a["action"], a.get("location")) for a in acts(res)] == [("mark_here", None), ("goto", "toy_box1")]
    await go(store, "choose_quest", {"quest_id": "q_toy"})
    res = await go(store, "start_quest", {"quest_id": "q_toy"})
    assert acts(res) == [] and task(store) is None                  # 같은 바구니로 가던 길을 안내 이동으로 이어받음
    assert store.state["robot"]["moving_to"] == "toy_box1"
    res = await go(store, "robot_arrived", {"location": "toy_box1"})
    assert acts(res) == []                                         # 돌아오기(goto_mark) 없음 — 퀘스트 중 이동 금지
    assert GUIDE_LINE in says(res) and "다녀왔어!" not in says(res)
    assert store.state["robot"]["location"] == "toy_box1"


async def test_plain_go_to_guide_basket_then_toy_quest_says_guide_line(store):
    await arrive(store)
    await say(store, "1번 바구니로 가")
    await go(store, "choose_quest", {"quest_id": "q_toy"})
    await go(store, "start_quest", {"quest_id": "q_toy"})
    res = await go(store, "robot_arrived", {"location": "toy_box1"})
    assert says(res) == [GUIDE_LINE]


async def test_late_task_arrival_during_quest_does_not_drive_back(store):
    """방어: 어떤 길로든 퀘스트 중에 남은 go_and_back 작업이 도착 보고를 받으면 돌아가지 않는다."""
    await start_toy(store)
    store.state["robot"]["task"] = {"kind": "go_and_back", "to": "toy_box1", "step": "going", "at": store.state["now_iso"]}
    res = await go(store, "robot_arrived", {"location": "toy_box1"})
    assert acts(res, "goto_mark") == [] and task(store) is None


async def _arrive_with_pack_quest(store):
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    assert store.state["phase"] == "supplies"
    await go(store, "supplies_text", {"text": "크레파스 가져가야 돼"}, role="sim")
    item = store.state["supplies"]["items"][0]
    await go(store, "supply_answer", {"item_id": item["id"], "have": True})
    await go(store, "supplies_next")
    assert store.state["phase"] == "quest_select"
    return next(q for q in store.state["quests"] if q["type"] == "pack")


async def test_child_move_is_stopped_when_a_quest_without_a_move_starts(store):
    pack = await _arrive_with_pack_quest(store)
    await say(store, "거실로 가")
    assert store.state["robot"]["moving_to"] == "living"
    res = await go(store, "start_quest", {"quest_id": pack["id"]})
    assert [a["action"] for a in acts(res)] == ["stop"]
    assert task(store) is None and store.state["robot"]["moving_to"] is None
    res = await go(store, "robot_failed", {"location": "living", "reason": "stopped"})
    assert says(res) == []                                         # "거기까지 못 갔어"로 퀘스트 안내를 덮지 않는다


async def test_follow_is_stopped_when_a_quest_starts(store):
    pack = await _arrive_with_pack_quest(store)
    await say(store, "따라와")
    assert task(store)["kind"] == "follow"
    res = await go(store, "start_quest", {"quest_id": pack["id"]})
    assert [a["action"] for a in acts(res)] == ["stop"] and task(store) is None


# ---------------------------------------------------------------- 멈춤 버튼·통화 중 '멈춰' (SPEC 12.5 보강)
async def test_stop_button_and_voice_stop_work_during_call(store):
    await arrive(store)
    await say(store, "따라와")
    await go(store, "call_parent")
    assert store.state["overlay"] == "call" and store.state["call"]["status"] == "ringing"
    res = await say(store, "멈춰", via="stop_button")
    assert [a["action"] for a in acts(res)] == ["stop"] and task(store) is None
    assert store.state["overlay"] == "call"                        # 통화 화면은 그대로


async def test_voice_stop_is_not_recorded_into_video_message(store):
    await arrive(store)
    await say(store, "따라와")
    await go(store, "call_parent")
    store.state["call"].update({"status": "message", "recording": {"text": "", "started_at": store.state["now_iso"], "max_sec": 30}})
    res = await say(store, "멈춰")
    assert [a["action"] for a in acts(res)] == ["stop"]
    assert "멈춰" not in store.state["call"]["recording"]["text"]


# ---------------------------------------------------------------- 준비물 단계에서도 명령·대화 (SPEC 12.5)
async def _greet(store):
    await go(store, "child_detected")
    if store.state["robot"]["moving_to"]:                            # 귀가 맞이 이동(입구) 도착
        await go(store, "robot_arrived", {"location": store.state["robot"]["moving_to"]})
    await go(store, "set_mood", {"mood": "good"})


async def _to_supplies_check(store):
    await _greet(store)
    await go(store, "supplies_text", {"text": "크레파스 가져가야 돼"}, role="sim")
    assert store.state["supplies"]["step"] == "check"
    return store.state["dialog"]["temi_says"]


async def test_supplies_ask_step_runs_commands_instead_of_dictation(store):
    await _greet(store)
    assert store.state["supplies"]["step"] == "ask"
    res = await say(store, "한 바퀴 돌아")
    assert acts(res, "turn")[0]["deg"] == 360 and says(res) == ["빙글!"]
    assert store.state["supplies"]["step"] == "ask" and not store.state["supplies"].get("transcript")


async def test_supplies_check_step_commands_and_status_are_not_answers(store):
    question = await _to_supplies_check(store)
    res = await say(store, "한 바퀴 돌아")
    assert acts(res, "turn") and says(res) == ["빙글!"]
    assert store.state["dialog"]["temi_says"] == question            # 준비물 질문은 화면에 남는다
    res = await say(store, "남은 거 뭐 있어")                          # '있어'를 대답으로 읽지 않는다
    assert says(res) and "남았어" in says(res)[0]
    assert store.state["supplies"]["items"][0]["status"] == "unknown"
    res = await say(store, "이리 와")
    assert acts(res, "follow") and says(res) == ["응, 따라갈게!"]
    res = await say(store, "있어")                                    # 대답은 그대로 받는다
    assert store.state["supplies"]["items"][0]["status"] == "have"


async def test_supplies_check_chat_gets_reply_and_question_again(store):
    await _to_supplies_check(store)
    res = await say(store, "오늘 학교에서 그림 그렸어")
    assert says(res) and says(res)[0].endswith("크레파스는 집에 있어?")
    assert store.state["dialog"]["listening"]


async def test_supplies_thinking_step_runs_commands(store):
    await _greet(store)
    store.state["supplies"]["step"] = "thinking"                      # LLM 정리 중 (WS 경로는 기다리지 않는다)
    res = await say(store, "한 바퀴 돌아")
    assert acts(res, "turn") and says(res) == ["빙글!"]


# ---------------------------------------------------------------- 늦은 converse 대답 (안전 상황 뒤)
async def test_pending_move_dropped_after_door_safety_came_and_went(store, clock):
    await arrive(store)
    now = clock.now()
    r1 = apply(store.state, "temi", "child_say", {"text": "거실로 가"}, now)
    req = r1.llm_requests[0]
    assert req["fn"] == "converse"
    r2 = apply(r1.state, "sim", "door", {"door_id": "kitchen", "open": True}, now)
    assert r2.state["overlay"] == "danger_door"
    r3 = apply(r2.state, "sim", "door", {"door_id": "kitchen", "open": False}, now)
    r3 = apply(r3.state, "system", "tick", {}, now + timedelta(seconds=rules.DANGER_CLOSE_GRACE_SEC))   # 닫힌 채 2초 → 해제 (SPEC 13.3)
    assert r3.state["overlay"] is None
    r4 = apply(r3.state, "llm", req["then"], {"result": {"intent": "go", "to": "living", "speech": "응, 거실로 갈게!"},
                                              "ctx": req["ctx"]}, now)
    assert acts(r4) == [] and says(r4) == [] and r4.state["robot"]["task"] is None


async def test_pending_move_dropped_after_impact_question_answered(store, clock, impact_limits_1124):
    await arrive(store)
    now = clock.now()
    r1 = apply(store.state, "temi", "child_say", {"text": "거실로 가"}, now)
    req = r1.llm_requests[0]
    r2 = apply(r1.state, "sim", "impact", {"g": 1.0}, now)
    assert r2.state["overlay"] == "safety_hold"
    r3 = apply(r2.state, "temi", "impact_response", {"choice": "upset_quest"}, now)
    r4 = apply(r3.state, "llm", req["then"], {"result": {"intent": "go", "to": "living", "speech": "응, 거실로 갈게!"},
                                              "ctx": req["ctx"]}, now)
    assert acts(r4, "goto") == [] and "응, 거실로 갈게!" not in says(r4)


async def test_pending_move_still_runs_without_safety_event(store, clock):
    await arrive(store)
    now = clock.now()
    r1 = apply(store.state, "temi", "child_say", {"text": "거실로 가"}, now)
    req = r1.llm_requests[0]
    r2 = apply(r1.state, "llm", req["then"], {"result": {"intent": "go", "to": "living", "speech": "응"}, "ctx": req["ctx"]}, now)
    assert acts(r2, "goto")[0]["location"] == "living"


# ---------------------------------------------------------------- 부모 원격 연결은 따라가기를 실제로 멈춘다
async def test_remote_connect_stops_follow_and_child_move(store):
    await arrive(store)
    await say(store, "따라와")
    res = await go(store, "remote_connect", {"on": True}, role="parent")
    # 머리 숙이기(웹캠이 앞바닥을 보게, 2026-12-22) 다음 멈춤
    assert [a["action"] for a in acts(res)] == ["tilt", "stop"] and task(store) is None
    await go(store, "remote_connect", {"on": False}, role="parent")
    await say(store, "입구로 갔다가 다시 와")
    res = await go(store, "remote_connect", {"on": True}, role="parent")
    assert [a["action"] for a in acts(res)] == ["tilt", "stop"]
    assert task(store) is None and store.state["robot"]["moving_to"] is None


async def test_remote_connect_without_child_task_sends_nothing(store):
    await arrive(store)
    res = await go(store, "remote_connect", {"on": True}, role="parent")
    assert [a["action"] for a in acts(res)] == ["tilt"]      # 머리 숙이기만 (2026-12-22), 멈춤은 없음


# ---------------------------------------------------------------- '그만'은 움직일 때만 멈춤 (SPEC 12.5)
async def test_weak_stop_while_idle_in_quest_is_refusal_not_stop(store):
    await start_toy(store)
    assert store.state["robot"]["moving_to"] is None and task(store) is None
    res = await say(store, "그만해")
    assert acts(res, "stop") == [] and "멈췄어." not in says(res)
    assert store.state["overlay"] == "refusal" and quest(store, "q_toy")["status"] in ("active", "hold")


async def test_weak_stop_while_idle_outside_quest_is_not_stop(store):
    res = await say(store, "그만")
    assert acts(res, "stop") == [] and "멈췄어." not in says(res)
    # 실제 LLM 이 '그만'을 stop 으로 골라도 서 있으면 멈춤으로 실행하지 않는다
    res = await store.dispatch("llm", "llm_converse", {"result": {"intent": "stop", "speech": "응, 멈출게!"},
                                                       "ctx": {"text": "그만해"}})
    assert acts(res) == [] and says(res) == ["알겠어!"]


async def test_weak_stop_while_moving_still_stops(store):
    await say(store, "거실로 가")
    res = await say(store, "그만")
    assert [a["action"] for a in acts(res)] == ["stop"] and says(res) == ["멈췄어."]


async def test_llm_stop_for_quit_sentence_opens_refusal_in_quest(store):
    await start_toy(store)
    res = await store.dispatch("llm", "llm_converse", {"result": {"intent": "stop", "speech": "응, 그만할게!"},
                                                       "ctx": {"text": "이제 그만 쉬고 싶어"}})
    assert acts(res, "stop") == [] and store.state["overlay"] == "refusal"


async def test_quit_sentence_is_refusal_in_quest(store):
    await start_toy(store)
    await say(store, "이제 그만할래")
    assert store.state["overlay"] == "refusal"


# ---------------------------------------------------------------- quest_select 의 이야기·이동은 converse 로
async def test_quest_select_chat_and_llm_only_moves_reach_converse(store, monkeypatch):
    await arrive(store)
    seen = []
    orig_converse, orig_choice = store.llm.converse, store.llm.parse_choice

    async def converse(utterance, context):
        seen.append(("converse", utterance))
        return await orig_converse(utterance, context)

    async def parse_choice(utterance, quests, age_band="lower"):
        seen.append(("parse_choice", utterance))
        return await orig_choice(utterance, quests, age_band)

    monkeypatch.setattr(store.llm, "converse", converse)
    monkeypatch.setattr(store.llm, "parse_choice", parse_choice)
    lines = []
    for t in ("오늘 학교에서 그림 그렸어", "선생님이 칭찬해 줬어", "똑같은 말을 계속 반복하는게 아니라 맥락에 맞춰서 대답을 해야지"):
        res = await say(store, t)
        lines += says(res)
    assert [f for f, _ in seen] == ["converse"] * 3
    assert len(set(lines)) == 3 and not any("어떤 걸 먼저 할래" in x for x in lines)
    res = await say(store, "거실로 움직여 봐")
    assert seen[-1] == ("converse", "거실로 움직여 봐") and acts(res, "goto")[0]["location"] == "living"
    await go(store, "robot_arrived", {"location": "living"})
    res = await say(store, "입구로 가줄 수 있어?")
    assert acts(res, "goto")[0]["location"] == "entrance"
    await say(store, "장난감부터 할래")                                  # 고르는 말은 그대로 parse_choice
    assert seen[-1][0] == "parse_choice" and store.state["active_quest_id"] == "q_toy"


async def test_parse_choice_does_not_repeat_same_prompt(store):
    # SPEC 16.2: 고르기 화면에는 퀘스트 제안이 살아 있어 "그거 할래"는 이제 제안한 퀘스트를 시작한다(test_feedback_1116).
    # 못 고른 말("뭐부터 하지")에는 "뭐부터 할래?"가 아니라 이름으로 제안하고, 같은 문장을 되풀이하지 않는다.
    await arrive(store)
    before = store.state["dialog"]["temi_says"]
    a = says(await say(store, "뭐부터 하지"))
    b = says(await say(store, "뭐부터 하지"))
    assert a and b and a[0] != b[0] and a[0] != before
    assert all(x[0].endswith("장난감 구조대부터 해볼까?") for x in (a, b))
    assert "장난감 구조대" in b[0] and "독서 퀴즈" in b[0]
    assert store.state["dialog"]["pending_offer"]["quest_id"] == "q_toy" and store.state["active_quest_id"] is None


# ---------------------------------------------------------------- 측면 관찰 이동을 멈춤 (SPEC 11)
async def _side_move(store):
    await start_toy(store)
    await go(store, "camera_flags", {"occluded_front": True}, role="sim")
    for t, loc in (("bear", "toy_box1"), ("dino", "toy_box2"), ("rabbit", "toy_box3")):
        await rfid(store, t)
        if store.state["robot"]["moving_to"] and store.state["robot"]["moving_to"] != "toy_box_side":
            await go(store, "robot_arrived", {"location": store.state["robot"]["moving_to"]})
    assert store.state["robot"]["moving_to"] == "toy_box_side"
    assert store.state["toy_rescue"]["observation"]["step"] == "side"


async def test_stop_during_side_move_asks_instead_of_partial(store):
    await _side_move(store)
    res = await say(store, "멈춰")
    assert [a["action"] for a in acts(res)] == ["stop"]
    assert says(res) == ["멈췄어. 옆에서 다시 볼까?"]
    res = await go(store, "robot_failed", {"location": "toy_box_side", "reason": "stopped"})   # 실기기 브리지의 멈춤 보고
    assert quest(store, "q_toy")["status"] == "active"
    assert not [n for n in store.state["parent"]["notifications"] if n["title"] == "부분 완료"]
    res = await say(store, "응")
    assert acts(res, "goto")[0]["location"] == "toy_box_side"
    res = await go(store, "robot_arrived", {"location": "toy_box_side"})
    assert quest(store, "q_toy")["status"] in ("done", "partial")      # 측면 관찰까지 마침


async def test_stop_during_side_move_then_finish_by_button(store):
    await _side_move(store)
    await say(store, "그만")                                           # 움직이는 중의 '그만' = 멈춤
    assert any(ch.get("cmd") == "finish_partial" for ch in store.state["dialog"]["choices"])
    await go(store, "finish_partial", {"reason": "측면 확인 이동을 멈춰서 여기까지 했어요"})
    assert quest(store, "q_toy")["status"] == "partial"


# ---------------------------------------------------------------- 명령 대답이 퀘스트 안내를 지우지 않는다
async def test_command_reply_keeps_quest_instruction_for_repeat(store):
    await start_toy(store)
    assert store.state["dialog"]["temi_says"] == GUIDE_LINE
    res = await say(store, "날 봐")
    # 부른 방향을 모를 때의 대답 (SPEC 16.4) — 화면의 퀘스트 안내는 그대로
    assert says(res) == [LOOK_UNKNOWN_LINE] and store.state["dialog"]["temi_says"] == GUIDE_LINE
    await say(store, "거실로 가")                                       # 퀘스트 중이라 거절 — 안내는 그대로
    assert store.state["dialog"]["temi_says"] == GUIDE_LINE
    res = await say(store, "다시 말해 줘")
    assert says(res) == [GUIDE_LINE]


# ---------------------------------------------------------------- 갈 수 없는 곳 대답
async def test_second_unknown_place_keeps_place_hint(store):
    res = await say(store, "안방으로 가")
    assert says(res) == [UNKNOWN_PLACE_LINE]
    res = await say(store, "베란다로 가 봐")
    assert says(res) and "거실·입구·아이 방은 갈 수 있어" in says(res)[0] and says(res)[0] != UNKNOWN_PLACE_LINE


async def test_danger_place_line_even_if_llm_says_unknown(store):
    res = await store.dispatch("llm", "llm_converse", {"result": {"intent": "chat", "speech": UNKNOWN_PLACE_LINE},
                                                       "ctx": {"text": "주방으로 가"}})
    assert says(res) == [DANGER_PLACE_LINE] and acts(res) == []


# ---------------------------------------------------------------- 되물으면 듣는다
async def test_followup_question_in_idle_turns_listening_on(store):
    assert store.state["phase"] == "idle" and not store.state["dialog"]["listening"]
    await store.dispatch("llm", "llm_converse", {"result": {"intent": "chat", "speech": "와, 그림 그렸구나! 어떤 그림 그렸어?"},
                                                 "ctx": {"text": "오늘 학교에서 그림 그렸어"}})
    assert store.state["dialog"]["listening"]
    await store.dispatch("llm", "llm_converse", {"result": {"intent": "chat", "speech": "멋지다."}, "ctx": {"text": "공룡"}})
    assert not store.state["dialog"]["listening"]
