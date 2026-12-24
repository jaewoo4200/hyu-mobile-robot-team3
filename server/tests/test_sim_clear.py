"""시뮬레이터 「안전 상황만 풀기」(sim_clear_safety)·「걸린 상황 모두 풀기」(sim_clear_all) — 2026-12-22 시연 당일 요청.

점수·구조한 인형·끝낸 퀘스트는 그대로 두고 지금 걸린 것만 푼다. 전체 초기화(reset)와 다르다.
"""
import pytest

from tests.conftest import events_of, go, quest, rfid, start_toy


def says(res):
    return [e["text"] for e in events_of(res, "say")]


def sf(store):
    return store.state["safety"]


async def clear_safety(store):
    return await go(store, "sim_clear_safety", {}, role="sim")


async def clear_all(store):
    return await go(store, "sim_clear_all", {}, role="sim")


async def toy_with_one_rescued(store):
    await start_toy(store)
    await rfid(store, "bear")
    assert quest(store, "q_toy")["status"] == "active"
    return store.state["score"]["today"], store.state["toy_rescue"]["rescued"]


async def test_clear_safety_releases_big_impact_safety_mode_and_keeps_score(store, clock):
    score, rescued = await toy_with_one_rescued(store)
    await go(store, "robot_arrived", {"location": store.state["robot"]["moving_to"] or "toy_box2"})
    clock.advance(seconds=7)                                       # 멈춘 지 6초 뒤라야 서 있을 때 기준 (SPEC 4.8)
    await go(store, "impact", {"g": 7.0}, role="sim")
    assert sf(store)["safety_mode"] is True and store.state["overlay"] == "safety_hold"
    assert store.state["call"]["auto"] is True                     # 큰 충격의 연습 벨
    res = await clear_safety(store)
    st = store.state
    assert sf(store)["safety_mode"] is False and sf(store)["impact_stage"] == 0 and sf(store)["impacts"] == []
    assert st["overlay"] is None and st["call"]["status"] == "ended"
    assert says(res)[0] == "이제 괜찮아."
    assert st["score"]["today"] == score and st["toy_rescue"]["rescued"] == rescued
    assert quest(store, "q_toy")["status"] == "active"             # 하던 퀘스트는 그대로 이어 간다


async def test_clear_safety_ends_mock_emergency_with_one_line(store):
    await toy_with_one_rescued(store)
    await go(store, "child_say", {"text": "살려주세요"})
    await go(store, "child_say", {"text": "살려주세요"})
    assert sf(store)["emergency"]["active"] is True
    res = await clear_safety(store)
    assert sf(store)["emergency"]["active"] is False and store.state["overlay"] is None
    assert "이제 괜찮아. 내가 옆에 있을게." not in says(res)          # end_emergency 의 말은 하지 않고 한 번만
    assert says(res)[0] == "이제 괜찮아."


async def test_clear_safety_releases_kitchen_danger(store):
    await toy_with_one_rescued(store)
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    assert store.state["overlay"] == "danger_door"
    await clear_safety(store)
    assert store.state["overlay"] is None and sf(store)["danger"] is None and sf(store)["door_kitchen_open"] is False


async def test_clear_safety_with_nothing_says_nothing(store):
    await start_toy(store)
    res = await clear_safety(store)
    assert says(res) == []


async def test_clear_all_keeps_running_quest_and_guides_again_keeping_progress(store):
    score, rescued = await toy_with_one_rescued(store)            # 2번 바구니로 가는 중
    res = await clear_all(store)
    st = store.state
    assert quest(store, "q_toy")["status"] == "active" and st["phase"] == "quest_running" and st["overlay"] is None
    assert st["score"]["today"] == score and st["toy_rescue"]["rescued"] == rescued
    assert says(res) and says(res)[0].startswith("이제 괜찮아.")       # 다시 안내하는 말과 한 문장으로 이어진다
    acts = [a["action"] for a in res.robot_actions]
    assert acts[0] == "stop" and "goto" in acts                     # 멈춘 뒤 남은 바구니로 다시 안내


async def test_clear_all_in_quest_select_offers_quest(store):
    await toy_with_one_rescued(store)
    await go(store, "child_say", {"text": "살려주세요"})
    await go(store, "child_say", {"text": "살려주세요"})              # 긴급 끝은 하던 퀘스트를 보류 → 고르기
    res = await clear_all(store)
    assert store.state["phase"] == "quest_select" and says(res)[0].startswith("이제 괜찮아.")


async def test_clear_all_ends_refusal_break(store):
    await toy_with_one_rescued(store)
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "tired"})
    assert store.state["phase"] in ("break", "quest_running", "quest_select")
    await clear_all(store)
    st = store.state
    assert st["phase"] in ("quest_select", "quest_running") and st["overlay"] is None
    assert st["refusal"]["break_ends_at"] is None


async def test_clear_all_closes_door_visitor(store):
    await start_toy(store)
    st = store.state
    st["safety"]["visitor"] = {"step": "alert", "approval_id": None, "temi_connected": True}
    st["overlay"] = "door_visitor"
    await clear_all(store)
    assert store.state["safety"]["visitor"] is None and store.state["overlay"] is None


@pytest.mark.parametrize("name", ["sim_clear_safety", "sim_clear_all"])
async def test_only_simulator_can_clear(store, name):
    await start_toy(store)
    with pytest.raises(ValueError):
        await go(store, name, {}, role="parent")
