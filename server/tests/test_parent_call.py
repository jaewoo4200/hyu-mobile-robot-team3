"""부모가 시킨 실제 영상통화(26.2)와 현관 경계의 실제 통화(26.3) — 서버 쪽 (SPEC 26, 팀 확정 전 반영안 · 실기기 미검증).

- parent_call: Temi 가 엄마 연락처로 실제 통화를 건다. 안 받음·거절·못 걺이면 그냥 끝(아빠·영상 메시지·연습 통화로 넘어가지 않음),
  긴급·안전 화면·통화 중·연락처 없음·로봇 화면 없음·옛 앱이면 까닭과 함께 거절.
- 현관 경계: 위험 알림이 먼저, 아이 곁에 도착하면(최대 20초) 실제 통화, 끝나면 경계 화면·말로 돌아온다.
  통화가 돌아가는 길을 끊어도(앱이 가려지면 Android 앱이 이동을 멈춘다) 통화가 끝난 뒤 다시 보낸다. 못 걸면 걸었다고 하지 않는다.
- 주방 안전문·충격 자동 통화는 연습 통화 그대로 (SPEC 15.1).
"""
import pytest

from app import door_visitor as dv
from app import remote_call as rc
from app.state import NATIVE_RING_TIMEOUT_SEC
from tests.conftest import arrive, close_kitchen, events_of, go, start_toy
from tests.test_door_visitor import answer, at_home, door, gotos, notes, says, tick, visitor

BRIDGE = {"version": "temi-quest-shell/0.7 sdk/0.10.80", "drive": True, "call": True}


def cl(store):
    return store.state["call"]


def calls(res):
    return [a for a in res.robot_actions if a["action"] == "call"]


def texts(store, *kinds):
    return [x["text"] for x in store.state["log"] if not kinds or x["kind"] in kinds]


async def bridge(store, **over):
    await go(store, "bridge_info", {**BRIDGE, **over})


async def ask(store, role="parent"):
    return await go(store, "parent_call", {}, role=role)


async def native(store, state, session="s1", **kw):
    p = {"state": state, "session": session, **kw}
    if state in ("dialing", "failed"):
        p["attempt"] = cl(store)["attempt"]
    return await go(store, "call_native", p)


# ================================================================ 1) 부모가 시킨 통화
async def test_parent_call_places_a_real_call_to_mother(store):
    await arrive(store)
    await bridge(store)
    res = await ask(store)
    assert calls(res) == [{"action": "call", "who": "엄마", "slot": "parent", "contact": "admin", "attempt": 1, "by": "parent", "say_first": True}]
    assert says(res) == ["엄마가 전화하고 싶대. 전화 걸게!"]
    c = cl(store)
    assert c["status"] == "ringing" and c["by"] == "parent" and c["chain"] == ["엄마"] and c["native"] is None
    assert store.state["overlay"] == "call" and store.state["dialog"]["listening"] is False
    assert not any("거는 중" in t or "발신" in t for t in texts(store, "call"))              # 아직 걸렸다고 적지 않는다
    assert notes(store, "영상통화") == []
    await native(store, "dialing")
    assert any("temi 앱으로 거는 중" in t for t in texts(store, "call"))


async def test_parent_call_connected_then_ended_goes_back_to_the_child(store):
    await arrive(store)
    await bridge(store)
    await ask(store)
    await native(store, "dialing")
    res = await native(store, "STARTED")
    assert cl(store)["status"] == "connected" and says(res) == []
    await native(store, "ENDED")
    assert cl(store)["status"] == "ended" and cl(store)["outcome"] is None and store.state["overlay"] is None


@pytest.mark.parametrize("report, result", [("ENDED", "missed"), ("DECLINED", "declined")])
async def test_no_answer_simply_ends(store, report, result):
    await arrive(store)
    await go(store, "set_call_contact", {"slot": "second", "contact": "아빠폰"}, role="parent")
    await bridge(store)
    await ask(store)
    await native(store, "dialing")
    res = await native(store, report)
    c = cl(store)
    assert c["status"] == "ended" and c["with"] == "엄마" and calls(res) == []                # 아빠에게 걸지 않는다
    assert c["outcome"]["result"] == result and store.state["overlay"] is None
    assert not any("메시지로 남겨" in s for s in says(res)) and c["recording"] is None


async def test_failed_real_call_is_not_turned_into_practice(store, clock):
    await start_toy(store)
    await bridge(store)
    await ask(store)
    res = await native(store, "failed", session=None, reason="no_contact")
    c = cl(store)
    assert c["status"] == "ended" and c["outcome"]["reason"] == "no_contact" and "연락처" in c["outcome"]["text"]
    n = notes(store, rc.FAIL_TITLE)
    assert len(n) == 1 and n[0]["level"] == "warning"
    assert says(res)[0].startswith("전화가 안 됐어. 하던 거 계속하자.")
    clock.advance(seconds=60)
    await tick(store)
    assert cl(store)["status"] == "ended" and not any("모의 통화로 진행" in t for t in texts(store, "call"))


async def test_silence_from_temi_is_reported_as_unknown_not_placed(store):
    await arrive(store)
    await bridge(store)
    await ask(store)
    await tick(store, rc.DIAL_REPORT_WAIT_SEC - 1)
    assert cl(store)["status"] == "ringing"                                                   # 모의 부재 30초에 걸리지 않는다
    await tick(store, 1)
    assert cl(store)["status"] == "ended" and cl(store)["outcome"]["reason"] == "no_reply"
    await native(store, "dialing", session="late")                                            # 늦은 보고는 버린다
    assert cl(store)["status"] == "ended"


async def test_dialing_without_result_ends_after_the_safety_timeout(store):
    await arrive(store)
    await bridge(store)
    await ask(store)
    await native(store, "dialing")
    await tick(store, NATIVE_RING_TIMEOUT_SEC)
    assert cl(store)["status"] == "ended" and cl(store)["outcome"]["result"] == "missed"


async def test_parent_call_refusals(store):
    await arrive(store)
    with pytest.raises(ValueError, match="로봇 Temi 화면이 서버에 연결돼 있지 않아요"):
        await ask(store)
    await bridge(store, call=False)
    with pytest.raises(ValueError, match="옛 버전"):
        await ask(store)
    await bridge(store)
    await go(store, "set_call_contact", {"slot": "parent", "contact": None}, role="parent")
    with pytest.raises(ValueError, match="연습 통화로 되어"):
        await ask(store)
    await go(store, "set_call_contact", {"slot": "parent", "contact": "admin"}, role="parent")
    with pytest.raises(ValueError, match="parent"):
        await ask(store, role="temi")
    assert cl(store)["status"] == "none" and cl(store)["attempt"] == 0
    await ask(store)
    with pytest.raises(ValueError, match="이미 통화 중"):
        await ask(store)


async def test_parent_call_refused_in_emergency_and_safety_screens(store):
    await arrive(store)
    await bridge(store)
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    await go(store, "end_call", role="parent")
    with pytest.raises(ValueError, match="안전 안내"):
        await ask(store)
    await close_kitchen(store)
    await go(store, "child_say", {"text": "살려주세요"})
    await go(store, "child_say", {"text": "살려주세요"})
    with pytest.raises(ValueError, match="긴급 상황 중"):
        await ask(store)


async def test_web_app_cannot_answer_a_real_only_call(store):
    await arrive(store)
    await bridge(store)
    await ask(store)
    with pytest.raises(ValueError, match="temi 앱에서 받아"):                                  # 거는 중 보고가 오기 전이라도
        await go(store, "call_answer", {"accept": True}, role="parent")


async def test_cancel_before_dialing_and_child_call_afterwards_is_unchanged(store):
    await arrive(store)
    await bridge(store)
    await ask(store)
    await go(store, "end_call")
    assert cl(store)["status"] == "ended"
    res = await go(store, "call_parent")
    assert cl(store)["by"] == "child" and cl(store)["chain"] == ["엄마", "아빠"] and "say_first" not in calls(res)[0]
    await native(store, "failed", session=None, reason="error")
    assert cl(store)["status"] == "ringing"                                                   # 아이가 거는 통화는 예전처럼 연습 통화로


async def test_listening_comes_back_after_a_connected_call(store):
    await start_toy(store)
    await bridge(store)
    await go(store, "child_say", {"text": "못 찾겠어"})
    before = store.state["dialog"]["listening"]
    await ask(store)
    await native(store, "dialing")
    await native(store, "STARTED")
    await native(store, "ENDED")
    assert store.state["dialog"]["listening"] is True or before is False


# ================================================================ 2) 현관 경계의 실제 통화
async def alert_at_entrance(store, **over):
    """현관에서 묻다가 확인 시간이 지나 경계 — 아이 곁(거실)으로 돌아가는 중."""
    await at_home(store)
    await bridge(store, **over)
    await door(store)
    await go(store, "robot_arrived", {"location": "entrance"})
    return await tick(store, 60)


async def test_alert_notifies_first_then_calls_on_arrival(store):
    res = await alert_at_entrance(store)
    assert gotos(res) == ["living"] and says(res) == [dv.ALERT_LINE] and calls(res) == []      # 먼저 돌아간다
    n = notes(store, dv.ALERT_TITLE)
    assert len(n) == 1 and n[0]["level"] == "danger" and "걸어 볼게요" in n[0]["body"] and "영상통화를 걸어요" not in n[0]["body"]
    assert cl(store)["status"] == "none" and visitor(store)["call"]["state"] == "waiting"
    res = await go(store, "robot_arrived", {"location": "living"})
    assert len(calls(res)) == 1 and calls(res)[0]["by"] == "door_alert" and calls(res)[0]["contact"] == "admin"
    assert store.state["overlay"] == "door_visitor" and cl(store)["by"] == "door_alert"
    assert events_of(res, "call")[0]["by"] == "door_alert"
    await tick(store, 1)
    assert len([t for t in texts(store, "call") if "걸어 보라고 함" in t]) == 1                  # 한 번만


async def test_alert_calls_right_away_when_already_beside_the_child(store):
    await at_home(store)
    await bridge(store)
    await door(store)
    await go(store, "robot_failed", {"location": "entrance", "reason": "stopped"})
    store.state["robot"].update(left_spot=False, location="living")                            # 거실에 서 있는 채로 경계
    res = await tick(store, 60)
    assert gotos(res) == [] and dv.ALERT_LINE in says(res)[-1] and len(calls(res)) == 1 and calls(res)[0]["say_first"] is True


async def test_alert_calls_after_the_maximum_wait_even_if_still_moving(store):
    await alert_at_entrance(store)
    res = await tick(store, rc.ALERT_CALL_WAIT_SEC - 1)
    assert calls(res) == []
    res = await tick(store, 1)
    assert len(calls(res)) == 1 and store.state["robot"]["moving_to"] == "living"


async def test_call_that_interrupts_the_return_is_followed_by_the_return(store):
    """가장 나쁜 경우: 통화 화면이 앱을 덮어 Android 앱이 이동을 멈춘다 → 통화가 끝나면 다시 아이 곁으로."""
    await alert_at_entrance(store)
    await tick(store, rc.ALERT_CALL_WAIT_SEC)
    await native(store, "dialing")
    res = await go(store, "robot_failed", {"location": "living", "reason": "stopped"})
    assert calls(res) == [] and store.state["robot"]["moving_to"] is None
    await native(store, "STARTED")
    assert store.state["overlay"] == "door_visitor"
    res = await native(store, "ENDED")
    assert gotos(res) == ["living"] and says(res) == [dv.ALERT_LINE]
    assert visitor(store)["step"] == "alert" and store.state["overlay"] == "door_visitor" and calls(res) == []


async def test_failed_return_calls_from_where_it_stands(store):
    await alert_at_entrance(store)
    res = await go(store, "robot_failed", {"location": "living", "reason": "abort"})
    assert len(calls(res)) == 1


@pytest.mark.parametrize("report, state", [("DECLINED", "declined"), ("ENDED", "missed"), ("failed", "failed")])
async def test_alert_screen_stays_after_an_unsuccessful_call(store, report, state):
    await alert_at_entrance(store)
    await go(store, "robot_arrived", {"location": "living"})
    if report == "failed":
        res = await native(store, "failed", session=None, reason="no_session")
        assert len(notes(store, rc.FAIL_TITLE)) == 1
    else:
        await native(store, "dialing")
        res = await native(store, report)
        assert "아이를 확인해 주세요" in notes(store, "영상통화")[0]["body"]
    v = visitor(store)
    assert v["step"] == "alert" and v["call"]["state"] == state and store.state["overlay"] == "door_visitor"
    assert cl(store)["status"] == "ended" and says(res) == [dv.ALERT_LINE] and store.state["dialog"]["listening"] is True
    assert len(notes(store, dv.ALERT_TITLE)) == 1
    await tick(store, 60)
    assert cl(store)["status"] == "ended"                                                     # 되풀이해서 걸지 않는다


async def test_unconfirmed_call_says_it_could_not_be_confirmed(store):
    await alert_at_entrance(store)
    await go(store, "robot_arrived", {"location": "living"})
    await native(store, "failed", session=None, reason="unconfirmed")
    assert "확인하지 못했어요" in notes(store, rc.FAIL_TITLE)[0]["body"]


async def test_clearing_the_alert_ends_the_ringing_call(store):
    await alert_at_entrance(store)
    await go(store, "robot_arrived", {"location": "living"})
    await native(store, "dialing")
    await answer(store, "clear")
    assert visitor(store) is None and cl(store)["status"] == "ended" and cl(store)["native"]["state"] == "abandoned"


async def test_alert_resolved_while_waiting_never_calls(store):
    await alert_at_entrance(store)
    await answer(store, "home")
    await go(store, "robot_arrived", {"location": "living"})
    await tick(store, 60)
    assert cl(store)["status"] == "none" and cl(store)["attempt"] == 0


async def test_parent_home_during_the_connected_call_keeps_the_call_screen(store):
    await alert_at_entrance(store)
    await go(store, "robot_arrived", {"location": "living"})
    await native(store, "dialing")
    await native(store, "STARTED")
    await answer(store, "home")
    assert cl(store)["status"] == "connected" and store.state["overlay"] == "call"
    await native(store, "ENDED")
    assert store.state["overlay"] is None and store.state["phase"] == "parent_home"


@pytest.mark.parametrize("setup, why", [("none", "연결돼 있지 않아요"), ("old", "옛 버전"), ("contact", "연습 통화로 되어")])
async def test_alert_without_a_possible_real_call_rings_the_parent_app_only(store, setup, why):
    await at_home(store)
    if setup == "old":
        await bridge(store, call=False)
    if setup == "contact":
        await bridge(store)
        await go(store, "set_call_contact", {"slot": "parent", "contact": None}, role="parent")
    await door(store)
    res = await tick(store, 60)
    body = notes(store, dv.ALERT_TITLE)[0]["body"]
    assert "실제 전화는 걸 수 없어요" in body and why in body and "걸어 볼게요" not in body
    assert calls(res) == [] and cl(store)["auto"] is True and cl(store)["by"] == "auto" and visitor(store)["call"]["state"] == "practice"


async def test_alert_while_parent_is_watching_remotely_does_not_call(store):
    await at_home(store)
    await bridge(store)
    await door(store)
    await go(store, "remote_connect", {"on": True}, role="parent")
    res = await tick(store, 60)
    assert calls(res) == [] and cl(store)["status"] == "none" and visitor(store)["call"]["state"] == "remote"
    assert len(notes(store, dv.ALERT_TITLE)) == 1                                             # 위험 알림은 그대로


async def test_parent_takes_remote_control_before_the_call_starts(store):
    await alert_at_entrance(store)
    await go(store, "remote_connect", {"on": True}, role="parent")
    res = await tick(store, rc.ALERT_CALL_WAIT_SEC)
    assert calls(res) == [] and visitor(store)["call"]["state"] == "remote"


async def test_kitchen_danger_before_the_call_keeps_the_safety_screen(store):
    await alert_at_entrance(store)
    res = await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    assert calls(res) == [] and cl(store)["auto"] is True                                     # 주방 자동 통화는 연습 통화 그대로 (15.1)
    res = await tick(store, rc.ALERT_CALL_WAIT_SEC)
    assert calls(res) == [] and store.state["overlay"] == "danger_door"


async def test_incoming_call_replaces_the_planned_one(store):
    await alert_at_entrance(store)
    await go(store, "call_native", {"state": "incoming", "session": "in1"})
    res = await go(store, "robot_arrived", {"location": "living"})
    await tick(store, rc.ALERT_CALL_WAIT_SEC)
    assert calls(res) == [] and cl(store)["by"] == "incoming" and cl(store)["attempt"] == 0


async def test_parent_call_during_waiting_alert_is_the_only_call(store):
    await alert_at_entrance(store)
    res = await ask(store)
    assert len(calls(res)) == 1 and cl(store)["by"] == "parent" and store.state["overlay"] == "door_visitor"
    await native(store, "dialing")
    await native(store, "ENDED")
    res = await go(store, "robot_arrived", {"location": "living"})
    await tick(store, rc.ALERT_CALL_WAIT_SEC)
    assert calls(res) == [] and cl(store)["attempt"] == 1 and store.state["overlay"] == "door_visitor"


async def test_impact_auto_call_stays_practice(store):
    await arrive(store)
    await bridge(store)
    res = await go(store, "impact", {"g": 9.5}, role="sim")      # 귀가 맞이로 움직이는 중 — 움직일 때의 큰 충격 기준
    assert calls(res) == [] and cl(store)["auto"] is True and cl(store)["by"] == "auto"
