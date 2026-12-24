"""SPEC 13 위험구역(주방 안전문) 대응 보완: 도착 말·반복 안내 일정(1초 tick)·'나왔어'(버튼·말)·30초 부모 알림·2분 상한·
긴급/안전 모드 중 억제·문 닫힘 칭찬과 앞장서 데리고 나오기(return_to)·장난감 구조대면 바구니 복귀(goto 한 번)·리셋."""
from datetime import datetime, timedelta

from app import quiz_options
from app import rules
from app.clock import KST, iso
from app.seed import build_state
from tests.conftest import arrive, close_kitchen, events_of, go, start_book, start_toy

OPEN_LINE = "지우야, 거기는 위험해! 이쪽으로 와 줘."
R1 = "지우야, 주방에서 나와 줘! 칼이랑 불은 위험해."
R2 = "얼른 나와 줘. 내가 여기서 기다릴게."
R3 = "엄마한테도 알렸어. 지금 바로 나와 줘!"
R4 = "지우야, 나와 줘!"


def says(res):
    return [e["text"] for e in events_of(res, "say")]


def gotos(res):
    return [r["location"] for r in res.robot_actions if r["action"] == "goto"]


def notes(res, level=None):
    return [e for e in events_of(res, "notify") if level is None or e["level"] == level]


def danger(store):
    return store.state["safety"]["danger"]


async def kitchen(store, is_open):
    """열기는 바로, 닫기는 닫힌 채 2초 뒤 tick 해제까지 (SPEC 13.3)."""
    if not is_open:
        return await close_kitchen(store)
    return await door_raw(store, True)


async def door_raw(store, is_open):
    """센서 보고 한 번만 (닫힘 확인 tick 없이)."""
    return await go(store, "door", {"door_id": "kitchen", "open": is_open}, role="sim")


async def tick(store):
    return await go(store, "tick", {}, role="system")


async def run_ticks(store, clock, seconds):
    """1초씩 tick. {경과초: [말]} 과 부모 알림 목록을 돌려준다. 한 tick 에 말은 최대 한 번."""
    spoken, notified = {}, []
    for i in range(1, seconds + 1):
        clock.advance(seconds=1)
        res = await tick(store)
        s = says(res)
        assert len(s) <= 1, (i, s)
        if s:
            spoken[i] = s[0]
        notified += [(i, n) for n in notes(res)]
    return spoken, notified


async def at_living(store):
    """귀가 → 순서 고르기, 로봇은 거실에 서 있음."""
    await arrive(store)
    await go(store, "robot_arrived", {"location": "living"})
    assert store.state["phase"] == "quest_select" and store.state["robot"]["location"] == "living"


# ---------------------------------------------------------------- 문 열림·도착 (13.1·13.2)
async def test_open_creates_danger_and_keeps_48_behaviour(store, clock):
    await at_living(store)
    res = await kitchen(store, True)
    st = store.state
    assert says(res) == [OPEN_LINE]
    assert gotos(res) == ["kitchen_watch"] and st["robot"]["moving_to"] == "kitchen_watch"
    assert st["overlay"] == "danger_door" and st["call"]["status"] == "ringing"
    assert [n["title"] for n in notes(res, "danger")] == ["주방 안전문 열림"]
    d = danger(store)
    assert d["started_at"] == iso(clock.now()) and d["arrived_at"] is None and d["reminders"] == 0
    assert d["out_at"] is None and d["return_to"] == "living"


async def test_arrival_line_listens_and_marks_arrived(store, clock):
    await at_living(store)
    await kitchen(store, True)
    clock.advance(seconds=4)
    res = await go(store, "robot_arrived", {"location": "kitchen_watch"})
    assert says(res) == [rules.DANGER_ARRIVE_LINE]
    assert store.state["dialog"]["listening"] is True and danger(store)["arrived_at"] == iso(clock.now())
    res = await go(store, "robot_arrived", {"location": "kitchen_watch"})   # 같은 도착 보고 두 번 → 말 안 함
    assert says(res) == []


# ---------------------------------------------------------------- 반복 안내 일정 (1초 tick)
async def test_reminder_schedule_after_arrival_with_parent_notice_and_2min_cap(store, clock):
    await at_living(store)
    await kitchen(store, True)
    clock.advance(seconds=3)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    spoken, notified = await run_ticks(store, clock, 200)
    assert spoken == {10: R1, 20: R2, 30: R3, 60: R4, 90: R4, 120: R4}   # 2분 뒤로는 말하지 않는다
    assert [(i, n["level"], n["body"]) for i, n in notified] == [(30, "danger", "아직 주방 안전문이 열려 있어요 (33초)")]
    assert danger(store)["reminders"] == 6 and store.state["overlay"] == "danger_door"   # 화면은 유지


async def test_schedule_counts_from_open_when_no_arrival_report(store, clock):
    await at_living(store)
    await kitchen(store, True)
    spoken, notified = await run_ticks(store, clock, 35)
    assert spoken == {10: R1, 20: R2, 30: R3}
    assert [i for i, _ in notified] == [30]


async def test_late_arrival_rebases_without_repeating_first_line(store, clock):
    await at_living(store)
    await kitchen(store, True)
    spoken, _ = await run_ticks(store, clock, 12)
    assert spoken == {10: R1}
    clock.advance(seconds=3)                                   # 문 열린 뒤 15초에 도착
    res = await go(store, "robot_arrived", {"location": "kitchen_watch"})
    assert says(res) == [rules.DANGER_ARRIVE_LINE]
    spoken, _ = await run_ticks(store, clock, 21)
    assert spoken == {20: R2}                                  # 도착 + 20초 (① 을 다시 하지 않음)


def test_one_line_per_tick_when_tick_already_spoke():
    now = datetime(2026, 11, 2, 16, 0, 0, tzinfo=KST)
    st = build_state("normal", now)
    st["overlay"] = "danger_door"
    st["safety"]["door_kitchen_open"] = True
    st["safety"]["danger"] = {"started_at": iso(now), "arrived_at": None, "reminders": 0, "last_at": None, "out_at": None,
                              "return_to": "living", "moved": True, "parent_notified": False, "door_asked": False}
    later = now + timedelta(seconds=10)
    events = [{"kind": "say", "text": "이번 tick 에 이미 한 말"}]
    rules.tick_danger(st, later, events)
    assert len(events) == 1 and st["safety"]["danger"]["reminders"] == 0   # 다음 tick 으로 미룸
    events = []
    rules.tick_danger(st, later + timedelta(seconds=1), events)
    assert [e["text"] for e in events if e["kind"] == "say"] == [R1]


# ---------------------------------------------------------------- '나왔어' (버튼·말)
async def test_danger_out_button_stops_reminders_and_asks_door_once(store, clock):
    await at_living(store)
    await kitchen(store, True)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    clock.advance(seconds=12)
    await tick(store)                                          # ① 함
    res = await go(store, "danger_out")                        # 안전 overlay 중에도 받는다
    assert says(res) == [rules.DANGER_OUT_LINE] and danger(store)["out_at"] == iso(clock.now())
    assert store.state["overlay"] == "danger_door"
    spoken, notified = await run_ticks(store, clock, 120)
    assert spoken == {15: rules.DANGER_DOOR_LINE}             # 반복 말 없음, 15초 뒤 한 번만 문 닫기 부탁
    # 30초 부모 알림은 문이 열려 있으니 그대로 (나왔다고 한 것도 같이)
    assert [n["body"] for _, n in notified] == ["아직 주방 안전문이 열려 있어요 (30초) · 지우는 나왔다고 했어요"]
    res = await go(store, "danger_out")                        # 다시 눌러도 말 안 함
    assert says(res) == []


async def test_danger_out_by_voice(store, clock):
    await at_living(store)
    await kitchen(store, True)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    res = await go(store, "child_say", {"text": "안 나왔어"})  # 부정은 나온 걸로 보지 않는다
    assert says(res) == [] and danger(store)["out_at"] is None
    res = await go(store, "child_say", {"text": "나 밖에 나왔어"})
    assert says(res) == [rules.DANGER_OUT_LINE] and danger(store)["out_at"] is not None
    assert res.llm_requests == []                              # 규칙만 (LLM 미사용, 4.8)


async def test_safety_word_still_first_during_danger(store):
    await at_living(store)
    await kitchen(store, True)
    await go(store, "child_say", {"text": "살려주세요 나왔어"})
    assert len(store.state["safety"]["safety_word_hits"]) == 1 and danger(store)["out_at"] is None


async def test_danger_out_ignored_when_door_closed(store):
    await at_living(store)
    res = await go(store, "danger_out")
    assert says(res) == [] and danger(store) is None


# ---------------------------------------------------------------- 더 높은 안전 상황
async def test_emergency_suppresses_reminders_and_parent_notice(store, clock):
    await at_living(store)                                     # child_detected → 사람 감지 true
    await kitchen(store, True)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    await go(store, "child_say", {"text": "살려주세요"})
    await go(store, "child_say", {"text": "살려주세요"})
    assert store.state["overlay"] == "emergency"
    spoken, notified = await run_ticks(store, clock, 40)
    assert [t for t in spoken.values() if t in (R1, R2, R3, R4)] == []
    assert not any("아직 주방 안전문" in n["body"] for _, n in notified)
    res = await go(store, "danger_out")                        # 긴급 중: 기록만, 말 안 함
    assert says(res) == [] and danger(store)["out_at"] is not None


async def test_reminders_resume_after_short_emergency(store, clock):
    await at_living(store)
    await kitchen(store, True)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    await go(store, "child_say", {"text": "살려주세요"})
    await go(store, "child_say", {"text": "살려주세요"})
    spoken, _ = await run_ticks(store, clock, 12)
    assert spoken == {}
    await go(store, "end_emergency", role="caller")
    assert store.state["overlay"] == "danger_door"            # 문이 아직 열려 있음
    spoken, _ = await run_ticks(store, clock, 9)
    assert spoken == {1: R1, 8: R2}                            # 밀린 ① 한 번, 그 뒤 일정대로(도착 + 20초)


async def test_safety_mode_postpones_reminders_but_not_parent_notice(store, clock, impact_limits_1124):
    await at_living(store)
    await kitchen(store, True)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    clock.advance(seconds=5)
    await go(store, "impact", {"g": 3.0}, role="sim")         # 때림 3단계(안전 모드) — 화면은 주방 안전문 유지
    assert store.state["safety"]["safety_mode"] is True and store.state["overlay"] == "danger_door"
    spoken, notified = await run_ticks(store, clock, 119)      # 도착 + 124초까지 안전 모드
    assert spoken == {}
    assert [(i, n["body"]) for i, n in notified] == [(25, "아직 주방 안전문이 열려 있어요 (30초)")]
    spoken, _ = await run_ticks(store, clock, 1)               # 도착 + 125초: 안전 모드 풀림 → 밀린 안내 한 번
    assert spoken == {1: R4} and store.state["safety"]["safety_mode"] is False
    spoken, _ = await run_ticks(store, clock, 60)
    assert spoken == {}                                        # 2분이 지났으니 더 말하지 않는다


# ---------------------------------------------------------------- 문 닫힘 → 데리고 나오기 (13.3)
async def test_close_praises_notifies_and_leads_back(store, clock):
    await at_living(store)
    await kitchen(store, True)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    clock.advance(seconds=25)
    res = await kitchen(store, False)
    st = store.state
    assert st["overlay"] is None and st["safety"]["danger"] is None and st["call"]["status"] == "ended"
    assert says(res) == ["잘했어! 나와 줘서 고마워. 이제 나 따라와! 거실로 가자."]
    assert gotos(res) == ["living"] and st["robot"]["moving_to"] == "living"
    assert [(n["level"], n["body"]) for n in notes(res)] == [("success", "주방 안전문이 닫혔어요 (25초)")]
    assert st["robot"]["lead"]["step"] == "going" and st["dialog"]["listening"] is False   # 이동 중엔 듣지 않는다
    spoken, _ = await run_ticks(store, clock, 40)
    assert spoken == {}                                        # 닫힌 뒤 반복 안내 없음
    res = await go(store, "robot_arrived", {"location": "living"})
    assert says(res) == ["여기서 하던 거 계속하자! 장난감 구조대부터 해볼까?"]    # 퀘스트를 이름으로 제안 (SPEC 16.2)
    assert store.state["dialog"]["pending_offer"]["quest_id"] == "q_toy"
    assert store.state["robot"]["lead"] is None and store.state["dialog"]["listening"] is True
    res = await go(store, "robot_arrived", {"location": "living"})   # 같은 도착 다시 → 말 안 함
    assert says(res) == []


async def test_arrival_line_only_for_lead_back_move(store):
    await at_living(store)
    await kitchen(store, True)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    await kitchen(store, False)
    res = await go(store, "child_say", {"text": "멈춰"})      # 앞장서 가다가 아이가 세움 → 앞장서기 끝
    assert [r["action"] for r in res.robot_actions] == ["stop"] and store.state["robot"]["lead"] is None
    res = await go(store, "robot_arrived", {"location": "living"})
    assert "여기서 하던 거 계속하자!" not in " ".join(says(res))


async def test_close_before_arrival_leads_back_with_redirect_guard(store):
    await at_living(store)
    await kitchen(store, True)                                 # 관찰 위치로 가는 중
    res = await kitchen(store, False)
    assert gotos(res) == ["living"]
    # Temi 가 바뀐 앞 이동(kitchen_watch)의 취소를 새 위치 이름으로 보고해도 앞장서기는 계속
    await go(store, "robot_failed", {"location": "living", "reason": "abort"})
    assert store.state["robot"]["moving_to"] == "living" and store.state["robot"]["lead"]["step"] == "going"
    res = await go(store, "robot_arrived", {"location": "living"})
    assert says(res)[0].startswith("여기서 하던 거 계속하자!")


async def test_reopen_while_leading_back_keeps_original_return_to(store):
    await at_living(store)
    await kitchen(store, True)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    await kitchen(store, False)                                # → living 으로 앞장서는 중 (location 은 아직 kitchen_watch)
    res = await kitchen(store, True)
    assert gotos(res) == ["kitchen_watch"] and danger(store)["return_to"] == "living"
    assert store.state["robot"]["lead"] is None


async def test_toy_quest_close_uses_basket_resume_single_goto(store):
    await start_toy(store)                                     # toy_box1 앞, 곰돌이 안내 중
    await kitchen(store, True)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    res = await kitchen(store, False)
    assert gotos(res) == ["toy_box1"]                          # return_to 로 가는 goto 를 따로 보내지 않는다
    assert says(res) == ["잘했어! 나와 줘서 고마워. 다시 곰돌이 집으로 갈게."]
    assert store.state["robot"]["lead"] is None
    res = await go(store, "robot_arrived", {"location": "toy_box1"})
    assert says(res) == ["여기가 곰돌이 집이야! 곰돌이를 넣어 줘."]


async def test_reading_quiz_leads_back_then_asks_again_on_arrival(store):
    await start_book(store)
    await go(store, "robot_arrived", {"location": "reading"})
    q0 = quiz_options.spoken(store.state["quiz"]["questions"][0])
    await kitchen(store, True)
    assert danger(store)["return_to"] == "reading"
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    res = await kitchen(store, False)
    assert says(res) == ["잘했어! 나와 줘서 고마워. 이제 나 따라와! 책 읽는 곳으로 가자."]   # 이동 중엔 문제를 내지 않는다
    assert gotos(res) == ["reading"]
    res = await go(store, "robot_arrived", {"location": "reading"})
    assert says(res) == [f"여기서 하던 거 계속하자! 1번 문제! {q0}"]
    assert store.state["quiz"]["listening"] is True


async def test_close_into_impact_question_leads_back_after_answer(store, impact_limits_1124):
    await at_living(store)
    await go(store, "impact", {"g": 1.2}, role="sim")          # 때림 1단계 질문 중
    await kitchen(store, True)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    res = await kitchen(store, False)
    assert store.state["overlay"] == "safety_hold" and gotos(res) == []   # 때림 질문으로 돌아감, 아직 이동 안 함
    assert [n["level"] for n in notes(res)] == ["success"]
    res = await go(store, "impact_response", {"choice": "no"})
    assert gotos(res) == ["living"]
    assert says(res) == ["알겠어, 괜찮아. 계속해 보자. 이제 나 따라와! 거실로 가자."]


async def test_close_during_break_leads_back_without_waiting_for_break_end(store):
    await at_living(store)
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "tired"})
    assert store.state["phase"] == "break"
    await kitchen(store, True)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    res = await kitchen(store, False)
    assert store.state["overlay"] == "refusal"                 # 쉬는 시간 화면으로 돌아감
    assert gotos(res) == ["living"]
    assert says(res) == ["잘했어! 나와 줘서 고마워. 이제 나 따라와! 거실로 가자."]
    res = await go(store, "robot_arrived", {"location": "living"})
    assert says(res) == [] and store.state["robot"]["lead"] is None   # 쉬는 시간 화면 중이라 말하지 않음
    res = await go(store, "break_done")
    assert gotos(res) == []


async def test_door_open_during_emergency_does_not_lead_back(store):
    await at_living(store)
    await go(store, "child_say", {"text": "살려주세요"})
    await go(store, "child_say", {"text": "살려주세요"})
    res = await kitchen(store, True)
    assert gotos(res) == [] and danger(store)["moved"] is False   # 긴급 중에는 아이 곁 (4.8)
    await go(store, "end_emergency", role="caller")
    assert store.state["overlay"] == "danger_door"
    res = await kitchen(store, False)
    assert gotos(res) == [] and says(res) == [rules.DANGER_CLOSED_LINE]


# ---------------------------------------------------------------- 리셋
async def test_reset_clears_danger_and_lead(store):
    await at_living(store)
    await kitchen(store, True)
    assert danger(store) is not None
    await go(store, "reset", {"scenario": "normal"}, role="sim")
    assert danger(store) is None and store.state["robot"]["lead"] is None and store.state["safety"]["door_kitchen_open"] is False
    await at_living(store)
    await kitchen(store, True)
    await kitchen(store, False)
    assert store.state["robot"]["lead"] is not None
    await go(store, "reset", {"scenario": "normal"}, role="sim")
    assert store.state["robot"]["lead"] is None


def test_out_words():
    for t in ("나왔어", "나왔어요", "나 나갔어", "밖이야", "밖에 있어", "여기 있어"):
        assert rules.is_danger_out(t), t
    for t in ("안 나왔어", "못 나가", "아직이야", "싫어", "주방이야"):
        assert not rules.is_danger_out(t), t
