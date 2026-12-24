"""귀가 맞이는 현관문으로만 (2026-12-18 사용자 결정, 팀 확정 전 반영안).

"카메라로 얼굴 감지되는거는 애기랑 얘기중이다를 인식하는 지표로만 쓰고, 얼굴 인식될때마다 현관 가는건 좀 아닌것 같네!
현관문 센서로 애기 출입 인식이 맞는것 같아!"
- 현관문 닫힘 → 열림(대기 중) = 귀가 맞이. 사람 감지 조건은 없다.
- 카메라 사람 인식 = 앞에 아이가 있음(대화 지표, LLM 맥락 child_in_view)만. 귀가 맞이를 시작하지 않는다.
- Temi 사람 감지(person_detected) = 안전 단어 조건(person_present·person_sensor)만. 귀가 맞이를 시작하지 않는다.
- child_detected cmd(시뮬레이터 버튼)는 손으로 시작하는 귀가 맞이로 그대로.
"""
import pytest

from app import door_visitor as dv
from app.state import _converse_context, _llm_context
from tests.conftest import arrive, go


async def door(store, is_open):
    return await go(store, "door", {"door_id": "entrance", "open": is_open}, role="sim")


def goes_to_entrance(res):
    return any(a.get("action") == "goto" and a.get("location") == "entrance" for a in res.robot_actions)


def arrival_notes(store):
    return [n for n in store.state["parent"]["notifications"] if n.get("title") == "도착"]


# ---------------------------------------------------------------- 현관문 = 귀가 맞이
async def test_entrance_open_at_idle_starts_greeting_without_person(store):
    # Arrange: 대기 중, 사람 감지 없음
    assert store.state["phase"] == "idle" and store.state["safety"]["person_present"] is False
    # Act
    res = await door(store, True)
    # Assert: 인사·입구로 가기·부모 알림
    st = store.state
    assert st["phase"] == "greeting" and st["robot"]["moving_to"] == "entrance"
    assert goes_to_entrance(res)
    assert len(arrival_notes(store)) == 1
    assert st["safety"]["person_present"] is True                      # 귀가 맞이를 시작하면 아이가 있는 것으로 (child_detected 와 같음)


async def test_entrance_reopen_within_arrival_grace_is_same_arrival(store):
    # Arrange: 방금(dv.ARRIVAL_GRACE_SEC 안) 귀가 맞이를 시작해 퀘스트를 고르는 중 — 들어오며 문을 다시 여닫은 것으로 본다.
    # 60초가 지나면 현관 확인(door_visitor)이 열린다 (test_door_visitor.py)
    await arrive(store)
    phase = store.state["phase"]
    notes = len(arrival_notes(store))
    # Act
    res = await door(store, True)
    # Assert
    assert store.state["phase"] == phase and not goes_to_entrance(res)
    assert len(arrival_notes(store)) == notes


async def test_entrance_open_after_grace_never_greets_again(store):
    # Arrange: 귀가 맞이 뒤 60초가 지났다
    await arrive(store)
    store.clock.advance(seconds=dv.ARRIVAL_GRACE_SEC + 1)
    # Act
    await door(store, True)
    # Assert: 현관 확인은 열리지만 귀가 인사·「도착」 알림은 다시 하지 않는다
    assert store.state["phase"] == "quest_select" and len(arrival_notes(store)) == 1
    assert store.state["overlay"] == "door_visitor"


async def test_entrance_same_state_resend_at_idle_does_nothing(store):
    # Arrange: 문이 이미 열려 있다고 아는 대기 상태 (문 패널의 60초 다시 보내기)
    store.state["safety"]["door_entrance_open"] = True
    log_len = len(store.state["log"])
    # Act
    res = await door(store, True)
    # Assert
    assert store.state["phase"] == "idle" and res.robot_actions == [] and res.events == []
    assert len(store.state["log"]) == log_len


async def test_entrance_close_at_idle_does_nothing(store):
    store.state["safety"]["door_entrance_open"] = True
    res = await door(store, False)
    assert store.state["phase"] == "idle" and not goes_to_entrance(res)
    assert store.state["safety"]["door_entrance_open"] is False


@pytest.mark.parametrize("setup, reason", [
    ("emergency", "안전 상황"),
    ("remote", "원격 조종"),
    ("call", "다른 화면"),
])
async def test_entrance_open_blocked_is_logged_without_greeting(store, setup, reason):
    # Arrange
    st = store.state
    if setup == "emergency":
        st["safety"]["emergency"]["active"] = True
        st["overlay"] = "emergency"
    elif setup == "remote":
        st["robot"]["remote_connected"] = True
    else:
        st["overlay"] = "call"
    # Act
    res = await door(store, True)
    # Assert: 문 상태는 바뀌고, 귀가 맞이는 없고, 왜 안 했는지 기록
    st = store.state
    assert st["phase"] == "idle" and not goes_to_entrance(res) and arrival_notes(store) == []
    assert st["safety"]["door_entrance_open"] is True
    assert any(l.get("kind") == "arrival" and reason in (l.get("text") or "") for l in st["log"])


async def test_entrance_open_after_reset_with_door_left_open_does_not_greet(store):
    """리셋해도 현관문 상태(실제 문)는 잇는다 — 열린 채 리셋하면 패널이 다시 보낸 '열림'이 귀가 맞이를 다시 시작하지 않게."""
    # Arrange: 귀가 맞이 뒤 문이 열린 채로 리셋
    await door(store, True)
    await store.reset("normal")
    assert store.state["phase"] == "idle" and store.state["safety"]["door_entrance_open"] is True
    # Act: 패널의 60초 다시 보내기
    res = await door(store, True)
    # Assert
    assert store.state["phase"] == "idle" and not goes_to_entrance(res)
    # 닫았다가 다시 열면 귀가 맞이
    await door(store, False)
    res = await door(store, True)
    assert store.state["phase"] == "greeting" and goes_to_entrance(res)


# ---------------------------------------------------------------- 카메라 = 앞에 아이가 있음 (대화 지표)
async def test_camera_person_at_idle_only_records_presence(store):
    # Act
    res = await store.dispatch("system", "svc_camera_person", {"present": True, "faces": 1, "bodies": 1, "temi_connected": True})
    # Assert
    st = store.state
    assert st["phase"] == "idle" and res.robot_actions == [] and arrival_notes(store) == []
    cp = st["camera_person"]
    assert cp["present"] is True and cp["since"] and cp["faces"] == 1 and cp["bodies"] == 1
    assert st["safety"]["person_present"] is False                     # 안전 단어 조건은 건드리지 않는다


async def test_camera_person_ignores_auto_greet_even_if_turned_on(store):
    # Arrange: 예전 클라이언트가 auto_greet 를 켬 (호환용으로 받기만 한다)
    assert store.state["camera_person"]["auto_greet"] is False         # 기본은 꺼짐
    await go(store, "set_camera_person", {"auto_greet": True}, role="sim")
    # Act
    res = await store.dispatch("system", "svc_camera_person", {"present": True, "faces": 1})
    # Assert
    assert store.state["phase"] == "idle" and res.robot_actions == []


async def test_llm_context_child_in_view_follows_camera(store):
    assert _llm_context(store.state)["child_in_view"] is None          # 안 보임 = 모름 (리뷰 반영 — '없음'으로 단정하지 않는다)
    await store.dispatch("system", "svc_camera_person", {"present": True, "faces": 1})
    assert _llm_context(store.state)["child_in_view"] is True
    assert _converse_context(store.state)["child_in_view"] is True     # converse 맥락(상황)에도 들어간다
    await store.dispatch("system", "svc_camera_person", {"present": False})
    assert _llm_context(store.state)["child_in_view"] is None


# ---------------------------------------------------------------- Temi 사람 감지 = 안전 단어 조건만
async def test_temi_person_detected_at_idle_does_not_greet(store):
    res = await go(store, "person_detected", {"present": True}, role="sim")
    s = store.state["safety"]
    assert store.state["phase"] == "idle" and not goes_to_entrance(res) and arrival_notes(store) == []
    assert s["person_present"] is True and s["person_sensor"] == "on"
    await go(store, "person_detected", {"present": False}, role="sim")
    assert store.state["safety"]["person_present"] is False


# ---------------------------------------------------------------- 손으로 시작 (시뮬레이터 버튼)
async def test_child_detected_command_still_starts_greeting(store):
    res = await go(store, "child_detected")
    assert store.state["phase"] == "greeting" and goes_to_entrance(res) and len(arrival_notes(store)) == 1
