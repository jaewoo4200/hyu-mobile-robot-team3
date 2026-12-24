"""SPEC 13.x 주방 뒤 현관으로 안 감 (2026-12-18 사용자 결정, 팀 확정 전 반영안).

귀가 맞이로 현관에 가던 중(또는 현관에 서 있을 때) 주방 안전문이 열렸다 닫히면 Temi 가 "이제 나 따라와! 현관으로 가자."라고 했다.
현관·테스트 위치는 아이가 머무는 곳이 아니다 → rules.DANGER_NO_RETURN 에 넣어 다음 후보(서 있던 자리), 없으면 거실로 데려간다.
"""
import pytest

from app import rules
from tests.conftest import arrive, close_kitchen, go


async def kitchen_open(store):
    return await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")


def gotos(res):
    return [a["location"] for a in res.robot_actions if a.get("action") == "goto"]


def says(res):
    return [e["text"] for e in res.events if e.get("kind") == "say"]


def test_entrance_and_test_spot_are_never_lead_back_targets():
    assert "entrance" in rules.DANGER_NO_RETURN and "test_spot" in rules.DANGER_NO_RETURN


async def test_kitchen_during_greeting_trip_leads_back_to_living_not_entrance(store):
    # Arrange: 귀가 맞이로 현관에 가는 중 (충전대에서 출발)
    await go(store, "child_detected", role="sim")
    assert store.state["robot"]["moving_to"] == "entrance"
    # Act
    await kitchen_open(store)
    assert store.state["safety"]["danger"]["return_to"] == "living"     # 예전: entrance
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    res = await close_kitchen(store)
    # Assert: 거실로 앞장서고, 현관으로 가자고 하지 않는다
    assert gotos(res) == ["living"]
    assert not any("현관" in t for t in says(res)) and any("거실로 가자" in t for t in says(res))


@pytest.mark.parametrize("spot", ["entrance", "test_spot"])
async def test_standing_at_entrance_or_test_spot_falls_back_to_living(store, spot):
    await arrive(store)
    await go(store, "robot_arrived", {"location": spot})
    await kitchen_open(store)
    assert store.state["safety"]["danger"]["return_to"] == "living"


@pytest.mark.parametrize("robot, expected", [
    ({"location": "entrance", "moving_to": "reading"}, "reading"),         # 서버 이동(독서 구역)이면 그곳
    ({"location": "child_room", "moving_to": "entrance"}, "child_room"),   # 현관으로 가던 중이면 서 있던 자리
    ({"location": "test_spot", "moving_to": "entrance"}, "living"),        # 둘 다 빼면 거실
    ({"location": "entrance", "moving_to": None, "lead": {"to": "entrance"}}, "living"),
])
def test_return_to_candidates_skip_entrance(robot, expected):
    rb = {"lead": None, "task": None, "remote_connected": False, **robot}
    assert rules._danger_return_to({"robot": rb}) == expected
