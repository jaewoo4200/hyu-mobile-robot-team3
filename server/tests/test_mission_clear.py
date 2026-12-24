"""미션 클리어 → 승인 요청 → 보상, 부모 앱 명령(일정 변경·원격·통화·리포트·오버라이드)."""
from tests.conftest import events_of, go, quest, rfid, start_toy


async def finish_both(store):
    await start_toy(store)
    for t in ("bear", "dino", "rabbit"):
        await rfid(store, t)
    await go(store, "choose_quest", {"quest_id": "q_book"})
    await go(store, "start_quest", {"quest_id": "q_book"})
    await go(store, "present_book", {"title": "구름빵"}, role="sim")
    for ans in ("하늘로 둥실", "구름", "아빠"):
        await go(store, "child_say", {"text": ans})


async def test_mission_clear_then_approve_reward(store):
    await finish_both(store)
    st = store.state
    assert st["score"]["today"] >= st["score"]["goal"]
    assert st["phase"] == "mission_clear"
    ap = st["parent"]["approvals"][0]
    assert ap["type"] == "reward" and ap["status"] == "pending"
    assert "보상을 확인하고 있어" in st["dialog"]["temi_says"]
    res = await go(store, "approve", {"approval_id": ap["id"], "decision": "later"}, role="parent")
    assert store.state["score"]["reward_granted"] is False
    res = await go(store, "approve", {"approval_id": ap["id"], "decision": "approved"}, role="parent")
    assert store.state["score"]["reward_granted"] is True
    assert events_of(res, "reward_granted")
    assert "게임 20분" in store.state["dialog"]["temi_says"]
    assert any(e["level"] == "success" for e in events_of(res, "notify"))


async def test_set_delay_preview_and_apply(store):
    await go(store, "set_delay", {"delay_min": 40}, role="parent")
    st = store.state
    assert st["parent"]["eta"] == "19:40" and st["parent"]["delay_min"] == 40
    prev = st["parent"]["reorder_preview"]
    assert prev and "쉬는 시간 15분 추가" in prev["notes"]
    await go(store, "apply_reorder", role="parent")
    assert store.state["parent"]["reorder_preview"] is None
    assert quest(store, "q_book")["order"] == 1
    assert "늦어져서" in quest(store, "q_book")["reason_changed"]


async def test_remote_connect_goto_say(store):
    await go(store, "remote_connect", {"on": True}, role="parent")
    assert store.state["robot"]["remote_connected"] is True
    res = await go(store, "remote_goto", {"location": "child_room"}, role="parent")
    assert res.robot_actions[0] == {"action": "goto", "location": "child_room"}
    await go(store, "robot_arrived", {"location": "child_room"})
    assert store.state["robot"]["location"] == "child_room"
    res = await go(store, "remote_say", {"text": "지우야 엄마야"}, role="parent")
    assert events_of(res, "say")[0]["voice"] == "neutral"
    await go(store, "remote_connect", {"on": False}, role="parent")
    assert store.state["robot"]["remote_connected"] is False


async def test_call_flow_and_leave_message(store, clock):
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    await go(store, "supplies_choose", {"how": "none"})
    res = await go(store, "call_parent")
    assert store.state["call"]["status"] == "ringing" and store.state["overlay"] == "call"
    await go(store, "call_answer", {"accept": False}, role="parent")
    # SPEC 10.5: 엄마가 거절하면 아빠에게, 아빠도 거절하면 영상 메시지 단계
    assert store.state["call"]["status"] == "ringing" and store.state["call"]["with"] == "아빠"
    await go(store, "call_answer", {"accept": False}, role="parent")
    assert store.state["call"]["status"] == "message"
    assert [x["result"] for x in store.state["call"]["chain_log"]] == ["declined", "declined"]
    await go(store, "leave_message", {"text": "엄마 나 장난감 두 개 구했어!", "duration_sec": 24})
    st = store.state
    assert st["parent"]["messages"][0]["text"].startswith("엄마 나")
    assert st["overlay"] is None and st["call"]["status"] == "ended"
    await go(store, "mark_message_seen", {"message_id": st["parent"]["messages"][0]["id"]}, role="parent")
    assert store.state["parent"]["messages"][0]["seen"] is True
    # 다시 걸고 받으면 connected, 스티커
    await go(store, "call_parent")
    await go(store, "call_answer", {"accept": True}, role="parent")
    assert store.state["call"]["status"] == "connected"
    await go(store, "send_sticker", {"sticker": "👍"}, role="parent")
    assert store.state["call"]["stickers"][0]["sticker"] == "👍"
    await go(store, "end_call")
    assert store.state["call"]["status"] == "ended"
    # 부재중 타임아웃
    await go(store, "call_parent")
    clock.advance(seconds=31)
    await go(store, "tick", {}, role="system")
    assert store.state["call"]["status"] == "ringing" and store.state["call"]["with"] == "아빠"
    clock.advance(seconds=31)
    await go(store, "tick", {}, role="system")
    assert store.state["call"]["status"] == "message"


async def test_parent_override_and_report(store):
    await start_toy(store)
    await rfid(store, "bear")
    await go(store, "parent_override", {"quest_id": "q_toy", "status": "hold"}, role="parent")
    assert quest(store, "q_toy")["status"] == "hold" and store.state["phase"] == "quest_select"
    await go(store, "parent_override", {"quest_id": "q_toy", "status": "done"}, role="parent")
    assert quest(store, "q_toy")["status"] == "done"
    await go(store, "make_report", role="parent")
    rep = store.state["report"]
    assert rep and rep["summary"] and rep["completed"][0]["id"] == "q_toy"


async def test_upsert_and_delete_quest(store):
    await go(store, "upsert_quest", {"quest": {"type": "reading_quiz", "title": "독서 퀴즈 2", "book_title": "수박 수영장", "points": 30, "deadline": "18:30"}}, role="parent")
    assert len(store.state["quests"]) == 3
    new = store.state["quests"][-1]
    await go(store, "upsert_quest", {"quest": {"id": new["id"], "points": 20}}, role="parent")
    assert quest(store, new["id"])["points"] == 20
    await go(store, "delete_quest", {"quest_id": new["id"]}, role="parent")
    assert len(store.state["quests"]) == 2
