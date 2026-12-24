"""하기 싫을 때: 이유별 행동, 거절 3회 알림, 쉬는 시간 종료, 순서 제안."""
from tests.conftest import arrive, events_of, go, quest, start_toy


async def test_tired_suggestion_reorders_book_first(store):
    await arrive(store, mood="tired")
    st = store.state
    assert st["phase"] == "quest_select"
    sug = st["refusal"]["pending_suggestion"]
    assert sug and sug["order"][0] == "q_book"
    assert st["dialog"]["thinking"] is False
    await go(store, "child_say", {"text": "좋아"})
    assert store.state["refusal"]["pending_suggestion"] is None
    assert quest(store, "q_book")["order"] == 1
    assert quest(store, "q_book")["reason_changed"]


async def test_voice_choice_starts_quest(store):
    await arrive(store)
    await go(store, "child_say", {"text": "독서부터 할래"})
    assert store.state["phase"] == "quest_running"
    assert store.state["active_quest_id"] == "q_book"
    assert quest(store, "q_book")["self_started"] is True


async def test_refuse_by_voice_opens_overlay_and_classifies(store):
    await arrive(store)
    res = await go(store, "child_say", {"text": "나 피곤해서 하기 싫어"})
    st = store.state
    # 거절 → 분류(tired) → 쉬는 시간
    assert st["refusal"]["count"] == 1
    assert st["refusal"]["last_reason"] == "tired"
    assert st["phase"] == "break" and st["overlay"] == "refusal"
    assert st["refusal"]["break_ends_at"]


async def test_dont_know_without_active_quest_picks_shortest(store):
    """SPEC 10.4: 진행 중 퀘스트가 없으면 '같이 골라보자' — 짧은 것(est_min) 추천, 고르면 바로 시작."""
    await arrive(store)
    await go(store, "refuse")
    assert store.state["overlay"] == "refusal"
    await go(store, "refusal_reason", {"reason": "dont_know"})
    r = store.state["refusal"]
    assert store.state["overlay"] == "refusal" and r["mode"] == "pick"
    assert r["pick"]["recommended"] == "q_toy" and [o["est_min"] for o in r["pick"]["options"]] == [5, 10]
    res = await go(store, "refusal_pick", {"quest_id": "q_book"})
    assert store.state["overlay"] is None and store.state["active_quest_id"] == "q_book"
    assert store.state["refusal"]["mode"] is None


async def test_dont_know_during_toy_guides_at_box(store):
    await start_toy(store)
    await go(store, "refuse")
    res = await go(store, "refusal_reason", {"reason": "dont_know"})
    # SPEC 11.3: 정리 구역 정면(toy_box) 대신 안내 바구니로. start_toy 가 이미 곰돌이 집(toy_box1) 앞이라 다시 보내지 않는다.
    assert not any(r["action"] == "goto" for r in res.robot_actions)
    assert store.state["toy_rescue"]["guide"] == {"toy_id": "bear", "box": "box1"}
    assert store.state["robot"]["location"] == "toy_box1"
    assert store.state["overlay"] is None
    assert store.state["active_quest_id"] == "q_toy"
    assert "곰돌이" in store.state["dialog"]["temi_says"]


async def test_three_refusals_notify_parent_and_propose_call(store):
    await arrive(store)
    for _ in range(2):
        await go(store, "refuse")
        await go(store, "refusal_reason", {"reason": "just_no"})
    assert not any(n["title"] == "거절이 계속돼요" for n in store.state["parent"]["notifications"])
    res = await go(store, "refuse")
    assert store.state["refusal"]["count"] == 3
    assert any(e["level"] == "warning" and "거절" in e["title"] for e in events_of(res, "notify"))
    await go(store, "refusal_reason", {"reason": "just_no"})
    assert any(c["id"] == "call" for c in store.state["dialog"]["choices"])


async def test_break_ends_by_tick(store, clock):
    await arrive(store)
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "tired"})
    assert store.state["phase"] == "break"
    clock.advance(minutes=5, seconds=1)
    await go(store, "tick", {}, role="system")
    assert store.state["phase"] == "quest_select"
    assert store.state["overlay"] is None
