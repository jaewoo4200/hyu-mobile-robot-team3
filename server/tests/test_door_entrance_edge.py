"""현관문은 바뀔 때만 움직인다 (2026-12-01, SPEC 20.10): 문 패널이 60초마다 같은 상태를 다시 보내도 기록·귀가 맞이를 되풀이하지 않는다."""
from app.seed import build_state
from app.state import apply


def _door(st, is_open, now):
    return apply(st, "sim", "door", {"door_id": "entrance", "open": is_open}, now)


def test_repeated_entrance_open_does_not_restart_greeting(clock):
    # Arrange: 아이가 있고 대기 중
    st = build_state(now=clock.now())
    st["safety"]["person_present"] = True
    first = _door(st, True, clock.now())
    assert first.state["phase"] == "greeting"
    log_len = len(first.state["log"])
    # Act: 같은 "열림"을 다시 받음 (60초 다시 보내기)
    again = _door(first.state, True, clock.now())
    # Assert: 상태만 맞추고 기록·말·로봇 동작이 없다
    assert again.state["safety"]["door_entrance_open"] is True
    assert len(again.state["log"]) == log_len
    assert again.events == [] and again.robot_actions == []


def test_entrance_change_after_reset_is_applied(clock):
    # Arrange: 서버가 다시 켜져 문 상태를 모름(None, 2026-12-18 리뷰 반영 — 전에는 닫힘으로 알아 첫 '열림'에 귀가 맞이가 시작됐다)
    st = build_state(now=clock.now())
    assert st["safety"]["door_entrance_open"] is None
    # Act: 패널이 다시 보낸 "열림" (POST /api/device/door 는 panel 표시를 붙인다)
    res = apply(st, "sim", "door", {"door_id": "entrance", "open": True, "panel": True}, clock.now())
    # Assert: 상태와 기록은 남고, 기준으로만 받아 귀가 맞이는 없다
    assert res.state["safety"]["door_entrance_open"] is True
    assert any(e.get("kind") == "door" for e in res.state["log"])
    assert res.state["phase"] == "idle" and res.robot_actions == []


def test_entrance_close_then_open_still_greets(clock):
    # Arrange
    st = build_state(now=clock.now())
    st["safety"]["person_present"] = True
    st["safety"]["door_entrance_open"] = True
    # Act: 닫혔다가 다시 열림
    closed = _door(st, False, clock.now())
    opened = _door(closed.state, True, clock.now())
    # Assert
    assert opened.state["phase"] == "greeting"
