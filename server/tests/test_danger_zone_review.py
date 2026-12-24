"""SPEC 13 위험구역 — 2026-11-10 리뷰에서 확인된 결함의 회귀 테스트.

1) 장난감 구조대 중 바구니 복귀가 움직이지 않으면(대답 대기 질문·'퀘스트가 싫어서') 앞장서 돌아가기가 사라져 로봇이 주방 앞에 남음
2) 앞장서 돌아가기가 멈춤·실패로 끝나면 독서 퀴즈 문제를 다시 묻지 않고, 화면은 '듣고 있어요'인데 마이크는 꺼져 있음
3) return_to 가 아이가 시킨 심부름 목적지(현관)·엄마 원격 목적지를 따라감
4) 문 튕김·여닫기 반복에 로봇이 오가고 말·부모 알림이 되풀이되며 30초 알림이 계속 미뤄짐 → 닫힌 채 2초 뒤 해제
5) 사람 감지 전(idle, 충전대)에 열리면 충전대로 데려가고 "여기서 하던 거 계속하자!"
"""
from app import quiz_options
from app import rules
from tests.conftest import arrive, close_kitchen, events_of, go, start_book, start_toy

OPEN_LINE = "지우야, 거기는 위험해! 이쪽으로 와 줘."


def says(res):
    return [e["text"] for e in events_of(res, "say")]


def gotos(res):
    return [r["location"] for r in res.robot_actions if r["action"] == "goto"]


def notes(res, level=None):
    return [e for e in events_of(res, "notify") if level is None or e["level"] == level]


def danger(store):
    return store.state["safety"]["danger"]


def choice_cmds(store):
    return [c.get("cmd") for c in store.state["dialog"]["choices"]]


async def door(store, is_open):
    """센서 보고 한 번 (닫힘 확인 tick 없이)."""
    return await go(store, "door", {"door_id": "kitchen", "open": is_open}, role="sim")


async def tick(store):
    return await go(store, "tick", {}, role="system")


async def at_living(store):
    await arrive(store)
    await go(store, "robot_arrived", {"location": "living"})
    assert store.state["phase"] == "quest_select" and store.state["robot"]["location"] == "living"


# ---------------------------------------------------------------- 1) 장난감 구조대: 바구니 복귀가 안 움직이면 앞장선다
async def test_toy_timeout_question_door_close_leads_back_instead_of_staying_at_kitchen(store, clock):
    await start_toy(store)                                    # toy_box1 앞
    clock.advance(seconds=301)
    await tick(store)
    assert store.state["toy_rescue"]["timeout_asked"] is True
    await door(store, True)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    res = await close_kitchen(store)
    assert gotos(res) == ["toy_box1"]                         # 예전: goto 없음, lead 버림 → 주방 앞에 남음
    assert says(res) == ["잘했어! 나와 줘서 고마워. 이제 나 따라와! 1번 바구니로 가자."]
    assert store.state["robot"]["lead"] == {"to": "toy_box1", "step": "going", "at": store.state["robot"]["lead"]["at"]}
    res = await go(store, "robot_arrived", {"location": "toy_box1"})
    assert says(res) == ["여기서 하던 거 계속하자! 시간이 다 됐어. 여기까지 한 걸로 할까?"]
    res = await go(store, "child_say", {"text": "응"})       # 여기까지 → 퀘스트 끝
    assert store.state["phase"] == "quest_select" and store.state["robot"]["location"] == "toy_box1"


async def test_toy_impact_upset_answer_after_door_still_leads_back(store, impact_limits_1124):
    await start_toy(store)
    await go(store, "impact", {"g": 1.2}, role="sim")         # 때림 1단계 질문 중
    await door(store, True)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    res = await close_kitchen(store)
    assert store.state["overlay"] == "safety_hold" and gotos(res) == []
    res = await go(store, "impact_response", {"choice": "upset_quest"})   # resume_push=False: 바구니로는 안 간다
    assert gotos(res) == ["toy_box1"]                         # 그래도 주방 앞에 남지 않는다
    assert says(res) == ["퀘스트가 싫었구나. 그럼 잠깐 쉬었다가 할까? 이제 나 따라와! 1번 바구니로 가자."]


async def test_toy_break_door_close_leads_back_during_break(store):
    await start_toy(store)
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "tired"})
    assert store.state["phase"] == "break"
    await door(store, True)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    res = await close_kitchen(store)
    assert store.state["overlay"] == "refusal" and gotos(res) == ["toy_box1"]   # 쉬는 시간 5분 동안 주방 앞에 서 있지 않는다
    res = await go(store, "robot_arrived", {"location": "toy_box1"})
    assert says(res) == []                                    # 쉬는 시간 화면 중이라 말하지 않음
    res = await go(store, "break_done")
    assert gotos(res) == []                                   # 이미 곰돌이 집 앞


async def test_toy_basket_resume_that_moves_still_sends_one_goto(store):
    await start_toy(store)
    await door(store, True)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    res = await close_kitchen(store)
    assert gotos(res) == ["toy_box1"] and store.state["robot"]["lead"] is None
    assert says(res) == ["잘했어! 나와 줘서 고마워. 다시 곰돌이 집으로 갈게."]


# ---------------------------------------------------------------- 2) 앞장서기가 멈춤·실패로 끝나면 문제를 다시
async def _quiz_leading_back(store):
    await start_book(store)
    await go(store, "robot_arrived", {"location": "reading"})
    assert store.state["quiz"]["listening"] is True
    await door(store, True)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    res = await close_kitchen(store)
    assert gotos(res) == ["reading"] and store.state["robot"]["lead"]["step"] == "going"
    # 이동 중: 화면이 '듣고 있어요'를 띄우지 않고 마이크도 끈다
    assert store.state["quiz"]["listening"] is False and store.state["dialog"]["listening"] is False
    return quiz_options.spoken(store.state["quiz"]["questions"][0])


async def test_quiz_lead_stopped_by_button_asks_question_again(store):
    q0 = await _quiz_leading_back(store)
    res = await go(store, "child_say", {"text": "멈춰", "via": "stop_button"})
    assert [r["action"] for r in res.robot_actions] == ["stop"] and store.state["robot"]["lead"] is None
    assert says(res) == [f"멈췄어. 다시 해 볼까? 1번 문제! {q0}"]   # 한 문장으로
    st = store.state
    assert st["quiz"]["listening"] is True and st["dialog"]["listening"] is True and st["robot"]["moving_to"] is None
    assert {"kind": "listen", "on": True} in res.events
    res = await go(store, "robot_failed", {"location": "reading", "reason": "stopped"})   # 멈춤 뒤 Temi 보고 → 두 번 묻지 않음
    assert says(res) == []


async def test_quiz_lead_failed_asks_question_again(store):
    q0 = await _quiz_leading_back(store)
    res = await go(store, "robot_failed", {"location": "reading", "reason": "abort"})
    assert says(res) == [f"다시 해 볼까? 1번 문제! {q0}"]
    assert store.state["quiz"]["listening"] is True and store.state["dialog"]["listening"] is True


async def test_quiz_lead_cancelled_by_remote_asks_again_when_remote_ends(store):
    q0 = await _quiz_leading_back(store)
    await go(store, "remote_connect", {"on": True}, role="parent")
    await go(store, "remote_goto", {"location": "living"}, role="parent")
    assert store.state["robot"]["lead"] is None
    await go(store, "robot_arrived", {"location": "living"})
    res = await go(store, "remote_connect", {"on": False}, role="parent")
    assert says(res) == [f"다시 해 볼까? 1번 문제! {q0}"]


async def test_quest_select_lead_stopped_asks_again_with_listening(store):
    await at_living(store)
    await door(store, True)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    await close_kitchen(store)
    res = await go(store, "child_say", {"text": "멈춰"})
    assert says(res) == ["멈췄어. 장난감 구조대부터 해볼까?"]                  # 퀘스트를 이름으로 제안 (SPEC 16.2)
    assert store.state["dialog"]["listening"] is True


# ---------------------------------------------------------------- 3) return_to: 심부름·원격 목적지가 아니라 있던 자리
async def test_return_to_ignores_child_errand_destination(store):
    await at_living(store)
    await go(store, "child_say", {"text": "입구로 갔다가 다시 와"})
    t = store.state["robot"]["task"]
    assert t["kind"] == "go_and_back" and t["origin"] == "living" and store.state["robot"]["moving_to"] == "entrance"
    await door(store, True)
    assert danger(store)["return_to"] == "living"            # 예전: entrance
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    res = await close_kitchen(store)
    assert gotos(res) == ["living"] and says(res) == ["잘했어! 나와 줘서 고마워. 이제 나 따라와! 거실로 가자."]


async def test_return_to_on_errand_return_leg_is_origin(store):
    await at_living(store)
    await go(store, "child_say", {"text": "입구로 갔다가 다시 와"})
    await go(store, "robot_arrived", {"location": "entrance"})   # 돌아오는 중 (moving_to=here, location=entrance)
    assert store.state["robot"]["task"]["step"] == "returning"
    await door(store, True)
    assert danger(store)["return_to"] == "living"


async def test_return_to_for_plain_go_is_where_robot_stood(store):
    await at_living(store)
    await go(store, "child_say", {"text": "입구로 가"})
    assert store.state["robot"]["moving_to"] == "entrance"
    await door(store, True)
    assert danger(store)["return_to"] == "living"


async def test_return_to_ignores_parent_remote_target(store):
    await at_living(store)
    await go(store, "remote_connect", {"on": True}, role="parent")
    await go(store, "remote_goto", {"location": "entrance"}, role="parent")
    await door(store, True)
    assert danger(store)["return_to"] == "living"


async def test_return_to_keeps_server_activity_destination(store):
    await start_book(store)                                   # 독서 구역으로 가는 중 (서버가 보낸 이동)
    assert store.state["robot"]["moving_to"] == "reading"
    await door(store, True)
    assert danger(store)["return_to"] == "reading"


# ---------------------------------------------------------------- 4) 닫힘 확인 2초 (튕김·여닫기 반복)
async def test_close_waits_grace_then_releases_once(store, clock):
    await at_living(store)
    await door(store, True)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    clock.advance(seconds=25)
    res = await door(store, False)
    assert says(res) == [] and gotos(res) == [] and notes(res) == []
    assert store.state["overlay"] == "danger_door" and danger(store)["closed_at"] is not None
    clock.advance(seconds=1)
    res = await tick(store)
    assert says(res) == [] and store.state["overlay"] == "danger_door"   # 아직 확인 중
    clock.advance(seconds=1)
    res = await tick(store)
    assert store.state["overlay"] is None and danger(store) is None
    assert says(res) == ["잘했어! 나와 줘서 고마워. 이제 나 따라와! 거실로 가자."] and gotos(res) == ["living"]
    assert [(n["level"], n["body"]) for n in notes(res)] == [("success", "주방 안전문이 닫혔어요 (25초)")]   # 닫힌 때까지
    res = await tick(store)
    assert says(res) == [] and gotos(res) == []


async def test_door_bounce_does_not_thrash_robot_or_repeat_lines(store, clock):
    await at_living(store)
    first = await door(store, True)
    started = danger(store)["started_at"]
    acts, lines, notices = [], [], []
    for is_open in (False, True, False, True):               # 0.2초 간격의 튕김
        clock.advance(seconds=0.2)
        res = await door(store, is_open)
        acts += gotos(res)
        lines += says(res)
        notices += notes(res)
    assert gotos(first) == ["kitchen_watch"] and says(first) == [OPEN_LINE]
    assert acts == [] and lines == [] and notices == []       # 다시 가거나 말하거나 알리지 않는다
    assert danger(store)["started_at"] == started and store.state["overlay"] == "danger_door"
    assert store.state["robot"]["lead"] is None


async def test_repeated_open_close_does_not_starve_30s_parent_notice(store, clock):
    await at_living(store)
    await door(store, True)
    found = []
    for _ in range(4):                                        # 10초 열림 + 1초 닫힘 반복
        for _ in range(10):
            clock.advance(seconds=1)
            found += [n["body"] for n in notes(await tick(store)) if "아직 주방 안전문" in n["body"]]
        await door(store, False)
        clock.advance(seconds=1)
        found += [n["body"] for n in notes(await tick(store)) if "아직 주방 안전문" in n["body"]]
        res = await door(store, True)
        assert notes(res) == [] and gotos(res) == []
    assert len(found) == 1                                    # 30초 알림이 처음부터 다시 세어지지 않는다


async def test_arrival_during_close_grace_is_recorded_without_line(store, clock):
    await at_living(store)
    await door(store, True)                                   # 관찰 위치로 가는 중
    await door(store, False)
    res = await go(store, "robot_arrived", {"location": "kitchen_watch"})
    assert says(res) == [] and danger(store)["arrived_at"] is not None
    clock.advance(seconds=rules.DANGER_CLOSE_GRACE_SEC)
    res = await tick(store)
    assert gotos(res) == ["living"] and "redirect" not in store.state["robot"]   # 도착했으니 이동 취소 보고 대비는 필요 없음


async def test_emergency_end_during_close_grace_keeps_danger_screen(store, clock):
    await at_living(store)
    await door(store, True)
    await door(store, False)
    await go(store, "child_say", {"text": "살려주세요"})
    await go(store, "child_say", {"text": "살려주세요"})
    assert store.state["overlay"] == "emergency"
    await go(store, "end_emergency", role="caller")
    assert store.state["overlay"] == "danger_door"            # 닫힘 확인 중도 위험 상황
    clock.advance(seconds=rules.DANGER_CLOSE_GRACE_SEC)
    await tick(store)
    assert store.state["overlay"] is None and danger(store) is None


# ---------------------------------------------------------------- 5) idle(사람 감지 전): 충전대로 데려가지 않고 도착 말 없음
async def test_idle_on_dock_leads_to_living_and_skips_arrival_line(store):
    st = store.state
    assert st["phase"] == "idle" and st["robot"]["location"] == "home_base"
    await door(store, True)
    assert danger(store)["return_to"] == "living"            # 예전: home_base
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    res = await close_kitchen(store)
    assert gotos(res) == ["living"] and says(res) == ["잘했어! 나와 줘서 고마워. 이제 나 따라와! 거실로 가자."]
    res = await go(store, "robot_arrived", {"location": "living"})
    assert says(res) == [] and store.state["phase"] == "idle" and store.state["robot"]["lead"] is None
