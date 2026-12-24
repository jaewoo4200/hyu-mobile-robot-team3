"""SPEC 11 바구니 안내 이동 — 리뷰에서 확인된 결함의 회귀 테스트.

질문('여기까지 할까?')이 다른 말에 지워진 뒤 남는 표시, 안전 해제 뒤 복귀, 안내 대상 유지, 측면 관찰 대기,
다른 화면(쉬는 시간·통화)·원격 조종 중 이동, 이동 취소 보고, 중복 도착 보고.
"""
from datetime import timedelta

from app.clock import iso
from app.state import TIMER_EXTEND_SEC
from tests.conftest import arrive, close_kitchen, events_of, go, make_store, quest, rfid, start_book, start_toy

QUESTION = ["finish_partial", "continue_quest"]


def gotos(res):
    return [r["location"] for r in res.robot_actions if r["action"] == "goto"]


def says(res):
    return [e["text"] for e in events_of(res, "say")]


def guide(store):
    return store.state["toy_rescue"]["guide"]


def choice_cmds(store):
    return [c.get("cmd") for c in store.state["dialog"]["choices"]]


async def kitchen(store, is_open):
    """열기는 바로, 닫기는 닫힌 채 2초 뒤 tick 해제까지 (SPEC 13.3)."""
    if not is_open:
        return await close_kitchen(store)
    return await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")


async def tick(store):
    return await go(store, "tick", {}, role="system")


async def timeout_question(store, clock):
    await start_toy(store)                                    # toy_box1 앞, 곰돌이 안내 중
    clock.advance(seconds=301)
    await tick(store)
    assert store.state["toy_rescue"]["timeout_asked"] is True and choice_cmds(store) == QUESTION


async def mini_one_asked(store):
    await arrive(store)
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "just_no"})
    await go(store, "refusal_tiny", {"option": "one"})
    await go(store, "robot_arrived", {"location": "toy_box1"})
    await rfid(store, "bear")
    assert quest(store, "q_toy")["mini"]["asked"] is True and choice_cmds(store) == QUESTION


# ---------------------------------------------------------------- 안전 해제 뒤 지워진 질문 (확인된 결함 2)
async def test_timeout_question_wiped_by_kitchen_door_is_asked_again(store, clock):
    await timeout_question(store, clock)
    await kitchen(store, True)
    assert choice_cmds(store) == []                           # 안전 말이 질문 버튼을 지움
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    res = await kitchen(store, False)
    # 바구니 복귀는 대답 전이라 움직이지 않는다 → 주방 앞에 남지 않고 return_to 로 앞장선다, 질문은 도착해서 (SPEC 13.3)
    assert gotos(res) == ["toy_box1"] and store.state["robot"]["lead"]["step"] == "going"
    assert says(res) == ["잘했어! 나와 줘서 고마워. 이제 나 따라와! 1번 바구니로 가자."]
    assert store.state["dialog"]["listening"] is False       # 이동 중에는 듣지 않는다
    res = await go(store, "robot_arrived", {"location": "toy_box1"})
    assert says(res) == ["여기서 하던 거 계속하자! 시간이 다 됐어. 여기까지 한 걸로 할까?"]
    assert choice_cmds(store) == QUESTION
    res = await go(store, "continue_quest")
    assert gotos(res) == []                                   # 이미 곰돌이 집 앞
    assert says(res) == ["좋아, 조금만 더 해 보자!"]
    assert store.state["toy_rescue"]["timeout_asked"] is False


async def test_mini_question_wiped_by_kitchen_door_is_asked_again(store):
    await mini_one_asked(store)                               # 곰돌이 구조 → '여기까지 할까, 더 할까?'
    await kitchen(store, True)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    res = await kitchen(store, False)
    assert gotos(res) == ["toy_box1"] and choice_cmds(store) == []   # 앞장서 돌아가기 (SPEC 13.3)
    res = await go(store, "robot_arrived", {"location": "toy_box1"})
    assert says(res) == ["여기서 하던 거 계속하자! 여기까지 할까, 더 할까?"] and choice_cmds(store) == QUESTION
    res = await go(store, "continue_quest")
    assert gotos(res) == ["toy_box2"] and says(res) == ["좋아! 다음은 공룡이야. 2번 상자로 갈게."]


# ---------------------------------------------------------------- 질문 중 구조·잘못 넣기 = 계속 (확인된 결함 3)
async def test_rescue_during_timeout_question_counts_as_continue(store, clock):
    await timeout_question(store, clock)
    res = await rfid(store, "bear")
    tr = store.state["toy_rescue"]
    assert tr["timeout_asked"] is False and gotos(res) == ["toy_box2"]
    assert tr["timer_ends_at"] == iso(clock.now() + timedelta(seconds=TIMER_EXTEND_SEC))
    res = await go(store, "robot_arrived", {"location": "toy_box2"})
    assert says(res) == ["여기가 공룡 집이야! 공룡을 넣어 줘."]   # 도착 멘트가 더 이상 막히지 않는다
    # 안전 해제 뒤 복귀도 막히지 않는다
    await kitchen(store, True)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    res = await kitchen(store, False)
    assert gotos(res) == ["toy_box2"]


async def test_timer_extended_after_rescue_during_timeout_question(store, clock):
    await timeout_question(store, clock)
    await rfid(store, "bear")
    clock.advance(seconds=TIMER_EXTEND_SEC - 5)
    await tick(store)
    assert store.state["toy_rescue"]["timeout_asked"] is False
    clock.advance(seconds=10)
    await tick(store)
    assert store.state["toy_rescue"]["timeout_asked"] is True   # 연장된 시간이 끝나면 다시 묻는다


async def test_wrong_box_during_timeout_question_counts_as_continue(store, clock):
    await timeout_question(store, clock)
    res = await rfid(store, "bear", reader="box2")
    assert store.state["toy_rescue"]["timeout_asked"] is False
    assert says(res) == ["곰돌이 집은 1번 상자야. 여기로 옮겨 줄래?"]


async def test_rescue_during_mini_question_counts_as_more(store):
    await mini_one_asked(store)
    res = await rfid(store, "dino")                           # 대답 대신 하나 더
    assert quest(store, "q_toy")["mini"] is None
    assert gotos(res) == ["toy_box3"]
    res = await go(store, "robot_arrived", {"location": "toy_box3"})
    assert says(res) == ["여기가 토끼 집이야! 토끼를 넣어 줘."]


async def test_take_out_during_question_keeps_the_question(store, clock):
    await timeout_question(store, clock)
    await rfid(store, "dino")                                 # 계속 → 질문 끝, 연장
    clock.advance(seconds=TIMER_EXTEND_SEC + 1)
    await tick(store)
    res = await rfid(store, "dino", present=False)
    assert says(res) == ["공룡이 다시 나왔네? 시간이 다 됐어. 여기까지 한 걸로 할까?"]
    assert choice_cmds(store) == QUESTION


# ---------------------------------------------------------------- 안전 중 '딱 하나만' 달성 (확인된 결함 4)
async def test_mini_target_reached_under_safety_is_asked_after_it(store):
    await arrive(store)
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "just_no"})
    await go(store, "refusal_tiny", {"option": "one"})
    await go(store, "robot_arrived", {"location": "toy_box1"})
    await kitchen(store, True)
    await rfid(store, "bear")                                 # 안전 화면 중: 칭찬만
    assert quest(store, "q_toy")["mini"]["asked"] is False
    res = await kitchen(store, False)
    assert gotos(res) == ["toy_box1"]                         # 다음 바구니가 아니라 원래 자리로 앞장선다 (SPEC 13.3)
    assert says(res) == ["잘했어! 나와 줘서 고마워. 이제 나 따라와! 1번 바구니로 가자."]
    res = await go(store, "robot_arrived", {"location": "toy_box1"})
    assert says(res) == ["여기서 하던 거 계속하자! 1마리 했어! 정말 잘했어. 여기까지 할까, 더 할까?"]
    assert choice_cmds(store) == QUESTION and quest(store, "q_toy")["mini"]["asked"] is True
    res = await go(store, "continue_quest")
    assert gotos(res) == ["toy_box2"]


# ---------------------------------------------------------------- 떠난 자리 기억 (확인된 결함 5)
async def test_left_spot_survives_door_closing_into_impact_question(store, impact_limits_1124):
    await start_toy(store)                                    # toy_box1 앞
    await go(store, "impact", {"g": 1.2}, role="sim")
    res = await kitchen(store, True)
    assert gotos(res) == ["kitchen_watch"]
    await kitchen(store, False)                               # 도착 전에 닫힘 → 때림 질문으로 돌아감
    assert store.state["overlay"] == "safety_hold"
    res = await go(store, "impact_response", {"choice": "no"})
    assert gotos(res) == ["toy_box1"]                         # 주방 쪽으로 떠났으니 다시 보낸다
    assert says(res) == ["알겠어, 괜찮아. 계속해 보자. 다시 곰돌이 집으로 갈게."]
    assert "left_spot" not in store.state["robot"]


async def test_left_spot_survives_door_closing_into_safety_mode(store, clock, impact_limits_1124):
    await start_toy(store)
    res = await go(store, "impact", {"g": 3.0}, role="sim")
    assert [r["action"] for r in res.robot_actions] == ["stop"] and store.state["robot"]["moving_to"] is None
    await kitchen(store, True)
    await kitchen(store, False)
    clock.advance(seconds=121)
    res = await tick(store)
    assert store.state["overlay"] is None and gotos(res) == ["toy_box1"]


# ---------------------------------------------------------------- 안내 대상 유지 (확인된 결함 6)
async def test_wrong_box_toy_stays_guide_after_other_rescue(store):
    await start_toy(store)
    res = await rfid(store, "dino", reader="box1")
    assert gotos(res) == ["toy_box2"]
    await go(store, "robot_arrived", {"location": "toy_box2"})
    res = await rfid(store, "rabbit")                         # 다른 장난감 구조
    assert gotos(res) == [] and guide(store) == {"toy_id": "dino", "box": "box2"}   # 약속한 바구니에서 기다린다
    assert says(res)[0].endswith("다음은 공룡이야!")


async def test_take_out_and_mini_continue_keep_current_guide(store):
    await mini_one_asked(store)                               # 곰돌이 구조 뒤 안내 대상 = 공룡, 로봇은 toy_box1 앞
    res = await rfid(store, "bear", present=False)            # 곰돌이를 다시 꺼냄 → 안내 대상은 공룡 그대로
    assert guide(store)["toy_id"] == "dino" and gotos(res) == []
    assert choice_cmds(store) == QUESTION                     # '더 할까?' 질문은 그대로
    res = await go(store, "continue_quest")                   # 목록 첫 장난감(곰돌이)으로 되돌아가지 않는다
    assert guide(store)["toy_id"] == "dino" and gotos(res) == ["toy_box2"]


# ---------------------------------------------------------------- 측면 관찰 대기 (확인된 결함 7, 미확인 7·8)
async def occluded_side_pending(clock):
    store = make_store(clock, "occlusion")
    await start_toy(store)
    for t in ("bear", "dino", "rabbit"):
        await rfid(store, t)
    assert store.state["toy_rescue"]["observation"] == {"step": "side", "result": None, "floor_toy_ids": []}
    assert store.state["robot"]["moving_to"] == "toy_box_side"
    return store


async def test_continue_quest_does_not_cancel_side_move(clock):
    store = await occluded_side_pending(clock)
    await rfid(store, "rabbit", present=False)
    clock.advance(seconds=301)
    await tick(store)
    res = await go(store, "continue_quest")
    assert gotos(res) == [] and store.state["robot"]["moving_to"] == "toy_box_side"
    # 측면에 도착했는데 토끼가 밖에 있다 → 완료로 보지 않고 토끼 집으로
    res = await go(store, "robot_arrived", {"location": "toy_box_side"})
    assert quest(store, "q_toy")["status"] == "active" and store.state["toy_rescue"]["observation"] is None
    assert gotos(res) == ["toy_box3"] and says(res) == ["토끼가 아직 밖에 있네? 토끼 집으로 갈게."]
    await go(store, "robot_arrived", {"location": "toy_box3"})
    res = await rfid(store, "rabbit")                         # 다시 모두 → 그 자리에서 정면(가림) → 측면으로
    assert gotos(res) == ["toy_box_side"]
    await go(store, "robot_arrived", {"location": "toy_box_side"})
    assert quest(store, "q_toy")["status"] == "done"


async def test_guide_at_box_does_not_cancel_side_move(clock):
    store = await occluded_side_pending(clock)
    await go(store, "refuse")
    res = await go(store, "refusal_reason", {"reason": "dont_know"})
    assert gotos(res) == [] and store.state["robot"]["moving_to"] == "toy_box_side"


async def test_rfid_reshuffle_does_not_cancel_side_move(clock):
    store = await occluded_side_pending(clock)
    await rfid(store, "bear", present=False)
    await rfid(store, "dino", present=False)
    res = await rfid(store, "bear")
    assert gotos(res) == [] and store.state["robot"]["moving_to"] == "toy_box_side"
    await rfid(store, "dino")
    await go(store, "robot_arrived", {"location": "toy_box_side"})
    assert quest(store, "q_toy")["status"] == "done"


async def test_abort_report_right_after_redirect_to_side_is_ignored(clock):
    store = make_store(clock, "occlusion")
    await start_toy(store)
    await rfid(store, "bear")
    await go(store, "robot_arrived", {"location": "toy_box2"})
    await rfid(store, "dino")                                 # → toy_box3 로 가는 중
    res = await rfid(store, "rabbit")                         # 도착 전에 마지막 → 측면으로 길을 바꿈
    assert gotos(res) == ["toy_box_side"]
    clock.advance(seconds=1)
    await go(store, "robot_failed", {"location": "toy_box_side", "reason": "abort"})   # 바뀐 앞 이동의 ABORT
    assert quest(store, "q_toy")["status"] == "active" and store.state["robot"]["moving_to"] == "toy_box_side"
    await go(store, "robot_arrived", {"location": "toy_box_side"})
    assert quest(store, "q_toy")["status"] == "done"


async def test_real_side_failure_still_finishes_partial(clock):
    store = make_store(clock, "occlusion")
    await start_toy(store)
    await rfid(store, "bear")
    await go(store, "robot_arrived", {"location": "toy_box2"})
    await rfid(store, "dino")
    await rfid(store, "rabbit")
    clock.advance(seconds=10)                                 # 길을 바꾼 지 오래 → 진짜 실패
    await go(store, "robot_failed", {"location": "toy_box_side", "reason": "abort"})
    assert quest(store, "q_toy")["status"] == "partial"


async def test_side_move_stopped_by_safety_is_resent_after(clock, impact_limits_1124):
    store = await occluded_side_pending(clock)
    await go(store, "impact", {"g": 3.0}, role="sim")
    await go(store, "robot_failed", {"location": "toy_box_side", "reason": "stopped"})
    assert quest(store, "q_toy")["status"] == "active"
    clock.advance(seconds=121)
    res = await tick(store)
    assert gotos(res) == ["toy_box_side"]
    await go(store, "robot_arrived", {"location": "toy_box_side"})
    assert quest(store, "q_toy")["status"] == "done"


# ---------------------------------------------------------------- 쉬는 시간·통화 화면 (미확인 1·2)
async def test_break_done_returns_robot_from_kitchen_watch(store):
    await start_toy(store)
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "tired"})
    assert store.state["phase"] == "break"
    await kitchen(store, True)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    res = await kitchen(store, False)
    assert store.state["overlay"] == "refusal"
    assert gotos(res) == ["toy_box1"]                         # 쉬는 시간 동안 주방 앞에 서 있지 않는다 (SPEC 13.3)
    res = await go(store, "break_done")
    assert gotos(res) == [] and store.state["robot"]["lead"] is None   # 가던 곳이 안내 바구니 → 바구니 안내가 이어받음
    assert says(res) == ["잘 쉬었어? 이제 다시 해 보자!"]
    res = await go(store, "robot_arrived", {"location": "toy_box1"})
    assert says(res) == ["여기가 곰돌이 집이야! 곰돌이를 넣어 줘."]


async def test_rescue_during_call_waits_until_call_ends(store):
    await start_toy(store)
    await go(store, "call_parent")
    await go(store, "call_answer", {"accept": True}, role="parent")
    assert store.state["overlay"] == "call"
    res = await rfid(store, "bear")
    assert gotos(res) == [] and guide(store)["toy_id"] == "dino"   # 통화 화면을 끌고 가지 않는다
    res = await go(store, "end_call", {}, role="parent")
    assert gotos(res) == ["toy_box2"]
    res = await go(store, "robot_arrived", {"location": "toy_box2"})
    assert says(res) == ["여기가 공룡 집이야! 공룡을 넣어 줘."]


# ---------------------------------------------------------------- 거절 → guide_at_box (미확인 3)
async def test_guide_at_box_start_speaks_once(store):
    await arrive(store)
    await go(store, "refuse")
    res = await go(store, "llm_classify_refusal", {"result": {"reason": "dont_know", "action": "guide_at_box"}}, role="llm")
    assert gotos(res) == ["toy_box1"] and quest(store, "q_toy")["status"] == "active"
    s = says(res)
    assert len(s) == 1 and "먼저 곰돌이 집으로 갈게!" in s[0] and s[0].endswith("곰돌이부터 넣어 볼까?")


async def test_guide_at_box_during_reading_quiz_does_not_drive_to_toy_box(store):
    await start_book(store)
    await go(store, "refuse")
    res = await go(store, "refusal_reason", {"reason": "dont_know"})
    assert gotos(res) == [] and store.state["refusal"]["mode"] == "tiny"
    assert "곰돌이" not in store.state["dialog"]["temi_says"]


# ---------------------------------------------------------------- 때림 대답 '퀘스트가 싫어서' (미확인 4·12)
async def test_upset_answer_does_not_drive_off(store, impact_limits_1124):
    await start_toy(store)
    await rfid(store, "bear")                                 # → toy_box2 로 가는 중
    res = await go(store, "impact", {"g": 1.5}, role="sim")
    assert store.state["robot"]["moving_to"] is None          # 멈췄으니 가던 곳 없음
    await go(store, "robot_failed", {"location": "toy_box2", "reason": "stopped"})   # 브리지 stopMovement 의 보고
    res = await go(store, "impact_response", {"choice": "upset_quest"})
    assert gotos(res) == [] and says(res) == ["퀘스트가 싫었구나. 그럼 잠깐 쉬었다가 할까?"]


# ---------------------------------------------------------------- '5분만'과 제한 시간이 같이 끝남 (미확인 5)
async def test_five_min_and_timer_together_then_more(store, clock):
    await arrive(store)
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "just_no"})
    await go(store, "refusal_tiny", {"option": "five_min"})
    await go(store, "robot_arrived", {"location": "toy_box1"})
    clock.advance(seconds=5 * 60 + 1)
    res = await tick(store)
    assert says(res) == ["5분 됐어! 여기까지 할까, 더 할까?"]   # 한 번만 묻는다
    await go(store, "continue_quest")
    tr = store.state["toy_rescue"]
    assert quest(store, "q_toy")["mini"] is None and not tr.get("timeout_asked")
    res = await tick(store)
    assert says(res) == []                                    # 제한 시간도 연장됐다
    await rfid(store, "bear")
    res = await go(store, "robot_arrived", {"location": "toy_box2"})
    assert says(res) == ["여기가 공룡 집이야! 공룡을 넣어 줘."]


# ---------------------------------------------------------------- 안전 해제가 없는 닫힘·대답 (미확인 10)
async def test_stray_kitchen_close_and_impact_answer_do_not_move(store):
    await start_toy(store)
    await rfid(store, "bear")                                 # → toy_box2
    await go(store, "robot_failed", {"location": "toy_box2", "reason": "abort"})   # toy_box1 앞에 남음, 안내 대상 공룡
    res = await kitchen(store, False)                         # 열린 적 없는 문의 '닫힘' (부팅 때 상태 보고 등)
    assert gotos(res) == [] and says(res) == []
    res = await go(store, "impact_response", {"choice": "no"})
    assert gotos(res) == [] and says(res) == []


# ---------------------------------------------------------------- 도착 멘트가 '엄마한테 전화해 볼까?'를 덮지 않음 (미확인 11)
async def test_arrival_keeps_propose_parent_call_choices(store):
    await arrive(store)
    await go(store, "choose_quest", {"quest_id": "q_toy"})
    await go(store, "start_quest", {"quest_id": "q_toy"})    # toy_box1 로 가는 중
    await go(store, "refuse")
    await go(store, "llm_classify_refusal", {"result": {"reason": "just_no", "action": "propose_parent_call"}}, role="llm")
    assert choice_cmds(store) == ["call_parent", "continue_quest"]
    res = await go(store, "robot_arrived", {"location": "toy_box1"})
    assert says(res) == [] and choice_cmds(store) == ["call_parent", "continue_quest"]


# ---------------------------------------------------------------- 같은 도착 보고 두 번 (미확인 13)
async def test_duplicate_arrival_speaks_once(store):
    await arrive(store)
    await go(store, "choose_quest", {"quest_id": "q_toy"})
    await go(store, "start_quest", {"quest_id": "q_toy"})
    res = await go(store, "robot_arrived", {"location": "toy_box1"})
    assert len(says(res)) == 1
    res = await go(store, "robot_arrived", {"location": "toy_box1"})
    assert says(res) == []


# ---------------------------------------------------------------- 엄마 원격 조종 (미확인 14)
async def test_guide_waits_while_parent_remote_controls(store):
    await start_toy(store)
    await go(store, "remote_connect", {"on": True}, role="parent")
    await go(store, "remote_goto", {"location": "living"}, role="parent")
    res = await rfid(store, "bear")
    assert gotos(res) == [] and store.state["robot"]["moving_to"] == "living"   # 엄마가 보낸 이동을 덮지 않는다
    res = await go(store, "remote_connect", {"on": False}, role="parent")
    assert gotos(res) == ["toy_box2"]
