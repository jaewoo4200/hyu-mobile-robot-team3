"""'못 찾겠어' 2단계 (SPEC 11.5, 2026-11-10 실기기 피드백)."""
from tests.conftest import events_of, go, quest, rfid, start_toy, toy


def robot_gotos(res):
    return [r["location"] for r in res.robot_actions if r["action"] == "goto"]


async def test_first_press_helps_and_keeps_quest(store):
    await start_toy(store)
    res = await go(store, "give_up_toy", {"toy_id": "bear"})
    assert quest(store, "q_toy")["status"] == "active"
    assert toy(store, "bear")["status"] == "waiting"
    assert store.state["toy_rescue"]["help"]["toy_id"] == "bear"
    says = store.state["dialog"]["temi_says"]
    assert "같이 찾아보자" in says and "1번 상자" in says
    cmds = {ch["cmd"] for ch in store.state["dialog"]["choices"]}
    assert cmds == {"keep_looking", "give_up_toy"}
    assert not events_of(res, "notify")


async def test_keep_looking_closes_help(store):
    await start_toy(store)
    await go(store, "give_up_toy", {"toy_id": "bear"})
    await go(store, "keep_looking", {"toy_id": "bear"})
    assert store.state["toy_rescue"]["help"] is None
    assert toy(store, "bear")["status"] == "waiting"
    assert "천천히 찾아봐" in store.state["dialog"]["temi_says"]


async def test_second_press_skips_only_that_toy_and_guides_next(store):
    await start_toy(store)
    await go(store, "give_up_toy", {"toy_id": "bear"})
    res = await go(store, "give_up_toy", {"toy_id": "bear", "confirm": True})
    q = quest(store, "q_toy")
    assert q["status"] == "active"                       # 퀘스트는 계속
    assert toy(store, "bear")["status"] == "missing"
    assert store.state["toy_rescue"]["total"] == 2
    assert store.state["toy_rescue"]["guide"]["toy_id"] == "dino"
    assert "toy_box2" in robot_gotos(res)                # 다음 바구니로
    assert "다음은 공룡" in store.state["dialog"]["temi_says"]
    assert events_of(res, "notify")[0]["level"] == "warning"


async def test_rest_rescued_after_missing_ends_partial(store):
    await start_toy(store)
    await go(store, "give_up_toy", {"toy_id": "bear"})
    await go(store, "give_up_toy", {"toy_id": "bear", "confirm": True})
    await rfid(store, "dino")
    await rfid(store, "rabbit")
    q = quest(store, "q_toy")
    assert q["status"] == "partial"
    assert "곰돌이" in q["partial_reason"]
    assert q["points_earned"] >= 20


async def test_voice_twice_confirms(store):
    await start_toy(store)
    await go(store, "child_say", {"text": "곰돌이 못 찾겠어"})
    assert store.state["toy_rescue"]["help"]["toy_id"] == "bear"
    await go(store, "child_say", {"text": "진짜 못 찾겠어"})
    assert toy(store, "bear")["status"] == "missing"
    assert quest(store, "q_toy")["status"] == "active"


async def test_found_after_help_clears_help(store):
    await start_toy(store)
    await go(store, "give_up_toy", {"toy_id": "bear"})
    await rfid(store, "bear")
    assert store.state["toy_rescue"]["help"] is None
    assert toy(store, "bear")["status"] == "rescued"


async def test_missing_toy_found_later_counts_again(store):
    await start_toy(store)
    await go(store, "give_up_toy", {"toy_id": "bear"})
    await go(store, "give_up_toy", {"toy_id": "bear", "confirm": True})
    await rfid(store, "bear")                            # 나중에 찾아서 넣음
    assert toy(store, "bear")["status"] == "rescued"
    assert store.state["toy_rescue"]["total"] == 3
