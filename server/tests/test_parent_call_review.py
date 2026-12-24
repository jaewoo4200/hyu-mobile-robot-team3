"""부모가 시킨 통화·현관 경계 통화 리뷰 반영 (SPEC 26.5, 팀 확정 전 반영안 · 실기기 미검증). 서버 쪽.

- 경계 전화 계획은 지나가는 일(안전 화면·다른 통화가 울림·화면이 잠깐 끊김)로 없어지지 않는다 — 끝나면 다시 건다. 끝내 못 걸면 부모에게 고쳐 알린다.
- 말하는 사이 안전 화면이 떠서 걸지 않은 통화(reason safety), 통화가 끊은 이동(귀가 맞이·충전)은 통화가 끝난 뒤 이어 간다.
- 울리는 동안 듣기를 켜지 않고, 안전 안내가 켠 듣기를 통화 끝이 끄지 않는다.
- 웹앱에서 끊었지만 temi 앱에서는 이어지는 통화 중이면 새로 걸지 않는다. 끝난 경계의 전화는 남지도, 경고하지도 않는다.
"""
import pytest

from app import door_visitor as dv
from app import remote_call as rc
from app.state import NATIVE_RING_TIMEOUT_SEC
from tests.conftest import arrive, close_kitchen, go
from tests.test_door_visitor import answer, at_home, door, gotos, notes, says, tick, visitor
from tests.test_parent_call import alert_at_entrance, ask, bridge, calls, cl, native, texts


async def kitchen(store, is_open=True):
    return await go(store, "door", {"door_id": "kitchen", "open": is_open}, role="sim")


async def ticks(store, n):
    out = []
    for _ in range(n):
        out += (await tick(store, 1)).robot_actions
    return out


# ================================================================ 경계 전화가 잠깐의 방해로 없어지지 않는다
async def test_alert_call_waits_out_a_kitchen_danger_and_then_calls(store):
    await alert_at_entrance(store)
    await kitchen(store)                                               # 주방 연습 벨이 울린다
    assert cl(store)["auto"] is True
    moved = await ticks(store, 3)
    assert visitor(store)["call"]["state"] == "waiting" and not any(a["action"] == "call" for a in moved)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    res = await close_kitchen(store)
    assert gotos(res) == ["living"] and calls(res) == []                # 먼저 아이 곁으로 돌아간다
    res = await go(store, "robot_arrived", {"location": "living"})
    assert len(calls(res)) == 1 and calls(res)[0]["by"] == "door_alert" and visitor(store)["call"]["state"] == "dialing"


async def test_held_alert_call_does_not_change_the_state_every_second(store):
    await alert_at_entrance(store)
    await kitchen(store)
    await tick(store, 1)
    held = dict(visitor(store)["call"])
    n = len([t for t in texts(store, "door_visitor") if "미룸" in t])
    await ticks(store, 5)
    assert visitor(store)["call"] == held and n == 1 and len([t for t in texts(store, "door_visitor") if "미룸" in t]) == 1


async def test_alert_call_waits_out_a_first_impact(store):
    await alert_at_entrance(store)
    store.state["robot"].update(moving_to=None, location="living", motion_changed_at=None)
    store.state["robot"].pop("left_spot", None)
    await go(store, "impact", {"g": 4.2}, role="sim")
    assert store.state["overlay"] == "safety_hold"
    await ticks(store, 2)
    assert visitor(store)["call"]["state"] == "waiting" and cl(store)["by"] != "door_alert"
    await go(store, "impact_response", {"answer": "mistake"})
    assert store.state["overlay"] == "door_visitor"
    await ticks(store, rc.ALERT_CALL_WAIT_SEC + 1)
    assert cl(store)["by"] == "door_alert" and cl(store)["attempt"] == 1


async def test_unanswered_parent_call_does_not_replace_the_alert_call(store):
    await at_home(store)
    await bridge(store)
    await door(store)
    await go(store, "robot_arrived", {"location": "entrance"})
    await tick(store, 40)
    await ask(store)
    await native(store, "dialing")
    await tick(store, 20)                                              # 확인 시간 60초 — 부모 통화가 아직 울린다
    assert visitor(store)["step"] == "alert" and visitor(store)["call"]["state"] == "waiting"
    await native(store, "ENDED")
    res = await go(store, "robot_arrived", {"location": "living"})
    assert len(calls(res)) == 1 and calls(res)[0]["by"] == "door_alert"


async def test_connected_call_still_settles_the_alert_plan(store):
    await alert_at_entrance(store)
    await go(store, "call_native", {"state": "incoming", "session": "in1"})
    await tick(store, 1)
    assert visitor(store)["call"]["state"] == "talking"


async def test_short_screen_drop_keeps_the_plan_and_a_long_one_is_corrected(store):
    await alert_at_entrance(store)
    store.state["robot"].update(moving_to=None, bridge=None)
    await tick(store, 5)
    assert visitor(store)["call"]["state"] == "waiting" and notes(store, rc.FAIL_TITLE) == []
    await tick(store, rc.ALERT_CALL_WAIT_SEC)
    assert visitor(store)["call"]["state"] == "practice" and cl(store)["auto"] is True
    n = notes(store, rc.FAIL_TITLE)                                     # "걸어 볼게요"라고 했던 알림을 고친다
    assert len(n) == 1 and "연결돼 있지 않아요" in n[0]["body"] and "아이를 확인" in n[0]["body"]


# ================================================================ 말하는 사이 안전 화면이 떠서 걸지 않음
async def test_call_dropped_for_a_safety_screen_ends_honestly(store):
    await arrive(store)
    await bridge(store)
    await ask(store)
    await kitchen(store)
    await native(store, "failed", session=None, reason="safety")
    assert cl(store)["status"] == "ended" and cl(store)["outcome"]["reason"] == "safety" and "안전 안내" in cl(store)["outcome"]["text"]
    assert store.state["overlay"] == "danger_door" and store.state["robot"]["moving_to"] == "kitchen_watch"


async def test_alert_call_dropped_for_a_safety_screen_is_placed_afterwards(store):
    await alert_at_entrance(store)
    await go(store, "robot_arrived", {"location": "living"})
    await kitchen(store)
    await native(store, "failed", session=None, reason="safety")
    assert visitor(store)["call"]["state"] == "waiting" and notes(store, rc.FAIL_TITLE) == []
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    await close_kitchen(store)
    res = await go(store, "robot_arrived", {"location": "living"})
    assert len(calls(res)) == 1 and cl(store)["attempt"] == 2


# ================================================================ 통화가 끊은 이동을 이어 간다
async def test_greeting_trip_cut_by_the_call_is_resumed_with_the_question(store):
    await go(store, "child_detected")
    await bridge(store)
    await ask(store)
    await native(store, "dialing")
    await go(store, "robot_failed", {"location": "entrance", "reason": "stopped"})
    res = await native(store, "ENDED")
    assert store.state["phase"] == "greeting" and gotos(res) == ["entrance"] and store.state["robot"]["moving_to"] == "entrance"
    assert "기분은 어때" in says(res)[-1] and any(x["cmd"] == "set_mood" for x in store.state["dialog"]["choices"])


async def test_greeting_question_comes_back_even_when_the_trip_was_not_cut(store):
    await go(store, "child_detected")
    await go(store, "robot_arrived", {"location": "entrance"})
    await bridge(store)
    await ask(store)
    await native(store, "dialing")
    await native(store, "STARTED")
    res = await native(store, "ENDED")
    assert gotos(res) == [] and "기분은 어때" in says(res)[-1]


async def test_charge_trip_cut_by_the_call_goes_again_without_a_false_line(store):
    await bridge(store)
    await go(store, "battery", {"level": 12, "charging": False})
    assert store.state["robot"]["moving_to"] == "home_base" or store.state["robot"]["location"] == "home_base"
    if store.state["robot"]["moving_to"] != "home_base":                # 처음 자리가 충전대라 다른 곳에서 다시
        store.state["robot"]["location"] = "living"
        await go(store, "battery", {"level": 11, "charging": False})
    assert store.state["robot"]["moving_to"] == "home_base"
    await ask(store)
    await native(store, "dialing")
    res = await go(store, "robot_failed", {"location": "home_base", "reason": "stopped"})
    assert says(res) == [] and store.state["robot"]["charge_pending"]["by"] == "auto"
    await native(store, "ENDED")
    res = await tick(store, 1)
    assert gotos(res) == ["home_base"] and store.state["robot"]["task"]["charge"] is True


async def test_trip_failure_without_a_call_is_unchanged(store):
    store.state["robot"]["location"] = "living"
    await go(store, "battery", {"level": 12, "charging": False})
    res = await go(store, "robot_failed", {"location": "home_base", "reason": "stopped"})
    assert says(res) and store.state["robot"]["charge_pending"] is None


# ================================================================ 듣기
async def test_arrival_during_dialing_does_not_open_the_microphone(store):
    await alert_at_entrance(store)
    await tick(store, rc.ALERT_CALL_WAIT_SEC)                            # 아직 돌아가는 중에 걸기 시작
    assert cl(store)["status"] == "ringing" and store.state["dialog"]["listening"] is False
    await go(store, "robot_arrived", {"location": "living"})
    assert store.state["dialog"]["listening"] is False


async def test_failed_return_during_dialing_does_not_open_the_microphone(store):
    await alert_at_entrance(store)
    await tick(store, rc.ALERT_CALL_WAIT_SEC)
    await go(store, "robot_failed", {"location": "living", "reason": "stopped"})
    assert store.state["dialog"]["listening"] is False


async def test_call_end_keeps_listening_that_the_kitchen_guidance_turned_on(store):
    await alert_at_entrance(store)
    await go(store, "robot_arrived", {"location": "living"})
    assert cl(store)["listen_before"] is False
    await native(store, "dialing")
    await kitchen(store)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    assert store.state["dialog"]["listening"] is True                   # "나오면 '나왔어'라고 말해 줘"
    await native(store, "ENDED")
    assert cl(store)["status"] == "ended" and store.state["overlay"] == "danger_door" and store.state["dialog"]["listening"] is True


# ================================================================ 이미 통화 중 — 웹앱에서만 끊은 통화
async def test_call_hung_up_only_in_the_web_app_blocks_a_second_call(store):
    await arrive(store)
    await bridge(store)
    await ask(store)
    await native(store, "dialing")
    await native(store, "STARTED")
    await go(store, "end_call", role="parent")
    assert cl(store)["native"]["state"] == "abandoned"
    with pytest.raises(ValueError, match="이미 통화 중"):
        await ask(store)
    await native(store, "ENDED")                                        # 앞 통화의 끝을 알아본다
    assert cl(store)["native"]["state"] == "ended"
    assert len(calls(await ask(store))) == 1


@pytest.mark.parametrize("answered, limit", [(False, NATIVE_RING_TIMEOUT_SEC), (True, rc.LEFTOVER_CALL_SEC)])
async def test_lost_end_report_does_not_block_calls_forever(store, clock, answered, limit):
    await arrive(store)
    await bridge(store)
    await ask(store)
    await native(store, "dialing")
    if answered:
        await native(store, "STARTED")
    await go(store, "end_call", role="parent")
    clock.advance(seconds=limit - 1)
    with pytest.raises(ValueError, match="이미 통화 중"):
        await ask(store)
    clock.advance(seconds=1)
    assert len(calls(await ask(store))) == 1


# ================================================================ 끝난 경계
async def test_alert_call_ends_with_the_alert_even_during_kitchen_danger(store):
    await alert_at_entrance(store)
    await go(store, "robot_arrived", {"location": "living"})
    await native(store, "dialing")
    await kitchen(store)
    await answer(store, "home")
    assert visitor(store) is None and store.state["phase"] == "parent_home" and cl(store)["status"] == "ended"
    await native(store, "ENDED")
    assert notes(store, "영상통화") == []                                # 이미 집에 온 엄마에게 "아이를 확인해 주세요"라고 하지 않는다


async def test_kitchen_practice_ring_survives_the_end_of_the_alert(store):
    await alert_at_entrance(store)
    await kitchen(store)
    assert cl(store)["auto"] is True
    await answer(store, "home")
    assert cl(store)["status"] == "ringing" and cl(store)["auto"] is True


async def test_unanswered_alert_call_still_warns_while_the_alert_is_open(store):
    await alert_at_entrance(store)
    await go(store, "robot_arrived", {"location": "living"})
    await native(store, "dialing")
    await native(store, "ENDED")
    assert len(notes(store, "영상통화")) == 1 and visitor(store)["step"] == "alert" and len(notes(store, dv.ALERT_TITLE)) == 1
