"""점수·보너스: 스스로 시작 / 마감 전 / 힌트 없이 / 콤보, 감점 없음, 보너스 끄기."""
from tests.conftest import go, quest, rfid, start_toy


async def test_no_self_start_bonus_when_parent_chooses(store):
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    await go(store, "supplies_choose", {"how": "none"})
    await go(store, "choose_quest", {"quest_id": "q_toy"}, role="parent")
    assert quest(store, "q_toy")["self_started"] is False
    await go(store, "start_quest", {"quest_id": "q_toy"})
    for t in ("bear", "dino", "rabbit"):
        await rfid(store, t)
    assert quest(store, "q_toy")["points_earned"] == 35  # 30 + 마감 전 5


async def test_after_deadline_no_deadline_bonus(store, clock):
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    await go(store, "supplies_choose", {"how": "none"})
    await go(store, "choose_quest", {"quest_id": "q_toy"})
    await go(store, "start_quest", {"quest_id": "q_toy"})
    clock.set_fixed("17:30")  # 마감 17:00 지남
    for t in ("bear", "dino", "rabbit"):
        await rfid(store, t)
    assert quest(store, "q_toy")["points_earned"] == 35  # 30 + 스스로 시작 5


async def test_combo_bonus_for_two_quests_without_break(store):
    await start_toy(store)
    for t in ("bear", "dino", "rabbit"):
        await rfid(store, t)
    assert quest(store, "q_toy")["points_earned"] == 40
    assert store.state["score"]["combo_ready"] is True
    await go(store, "choose_quest", {"quest_id": "q_book"})
    await go(store, "start_quest", {"quest_id": "q_book"})
    await go(store, "present_book", {"title": "구름빵"}, role="sim")
    for ans in ("하늘로 둥실", "구름", "아빠"):
        await go(store, "child_say", {"text": ans})
    kinds = [b["kind"] for b in store.state["score"]["bonus_log"]]
    assert "combo" in kinds
    assert quest(store, "q_book")["points_earned"] == 54  # 30+9+5+5+콤보5


async def test_break_resets_combo(store):
    await start_toy(store)
    for t in ("bear", "dino", "rabbit"):
        await rfid(store, t)
    assert store.state["score"]["combo_ready"] is True
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "tired"})
    assert store.state["phase"] == "break"
    assert store.state["score"]["combo_ready"] is False


async def test_bonus_rules_can_be_turned_off(store):
    await go(store, "set_reward", {"goal": 50, "reward": "만화 1편", "bonus_rules": {"self_start": False, "before_deadline": 0}}, role="parent")
    sc = store.state["score"]
    assert sc["goal"] == 50 and sc["reward"] == "만화 1편"
    assert sc["bonus_rules"]["self_start"] == 0 and sc["bonus_rules"]["before_deadline"] == 0
    await start_toy(store)
    for t in ("bear", "dino", "rabbit"):
        await rfid(store, t)
    assert quest(store, "q_toy")["points_earned"] == 30


async def test_refusal_and_impact_never_subtract(store, impact_limits_1124):
    await start_toy(store)
    await rfid(store, "bear")
    before = store.state["score"]["today"]
    await go(store, "impact", {"g": 1.2}, role="sim")
    await go(store, "impact_response", {"choice": "no"})
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "just_no"})
    assert store.state["score"]["today"] == before
    assert store.state["score"]["confirmed"] >= 0
