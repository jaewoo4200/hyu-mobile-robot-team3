"""안전 단어 2회 긴급 → Temi 자체 영상통화(엄마 연락처)와 부모 원격 중 머리 숙이기 (2026-12-22 사용자 요청, 팀 확정 전 반영안).

- 긴급이 시작되면 모의 112 대신 실제 통화를 건다(by=emergency, say_first, emergency 표시). 긴급 화면은 그대로.
- 받으면(STARTED) 긴급 2단계 — 아이에게 누구인지 말하지 않고 말도 하지 않는다. 끝나면(ENDED) 긴급도 끝 ("이제 괜찮아").
- 안 받음·거절·못 걺이면 통화만 끝내고 긴급 화면은 둔다 — 모의 112의 '늦네' 안내(3단계)로.
- 실제 통화가 울리는 동안은 30초 모의 '늦네' 안내를 하지 않는다. 연락처·앱이 없으면 예전 모의 112 그대로.
- 부모 원격 연결 중에는 머리를 숙이고(웹캠이 앞바닥을 보게), 끝나면 세운다. 원격 이동에 위험구역(kitchen_watch).
"""
from app import remote_call as rc
from app.state import REMOTE_TILT_DEFAULT, REMOTE_TILT_REST
from tests.conftest import events_of, go, start_toy

BRIDGE = {"version": "temi-quest-shell/0.7 sdk/0.10.80", "drive": True, "call": True}
LATE = rc.EMERGENCY_LATE_LINE


def calls(res):
    return [a for a in res.robot_actions if a["action"] == "call"]


def tilts(res):
    return [a["deg"] for a in res.robot_actions if a["action"] == "tilt"]


def says(res):
    return [e["text"] for e in events_of(res, "say")]


def em(store):
    return store.state["safety"]["emergency"]


async def help_twice(store):
    await go(store, "child_say", {"text": "살려주세요"})
    return await go(store, "child_say", {"text": "살려주세요"})


async def native(store, state, session="s1", **kw):
    p = {"state": state, "session": session, **kw}
    if state in ("dialing", "failed"):
        p["attempt"] = store.state["call"]["attempt"]
    return await go(store, "call_native", p)


async def emergency_dialing(store):
    await start_toy(store)
    await go(store, "bridge_info", BRIDGE)
    res = await help_twice(store)
    await native(store, "dialing")
    return res


async def test_safety_word_twice_places_real_video_call(store):
    await start_toy(store)
    await go(store, "bridge_info", BRIDGE)
    res = await help_twice(store)
    assert calls(res) == [{"action": "call", "who": "엄마", "slot": "parent", "contact": "admin", "attempt": 1,
                           "by": "emergency", "say_first": True, "emergency": True}]
    assert says(res) == ["지금 도와줄 사람이랑 연결할게. 내가 옆에 있을게."]      # 누구에게 거는지는 말하지 않는다
    st = store.state
    assert st["overlay"] == "emergency" and em(store)["active"] and em(store)["stage"] == 1
    assert st["call"]["status"] == "ringing" and st["call"]["by"] == "emergency"


async def test_answered_call_is_stage2_without_speaking_then_end_finishes_emergency(store):
    await emergency_dialing(store)
    res = await native(store, "STARTED")
    assert says(res) == [] and em(store)["stage"] == 2 and em(store)["connected"] is True
    assert store.state["overlay"] == "emergency"
    assert store.state["dialog"]["temi_says"] == "연결됐어. 내가 옆에 있을게."
    res = await native(store, "ENDED")
    st = store.state
    assert em(store)["active"] is False and st["overlay"] is None
    assert st["call"]["status"] == "ended"
    assert says(res) == ["이제 괜찮아. 내가 옆에 있을게."]
    assert st["phase"] == "quest_select"
    assert next(q for q in st["quests"] if q["id"] == "q_toy")["status"] == "hold"


async def test_declined_call_keeps_emergency_and_says_late_line(store):
    await emergency_dialing(store)
    res = await native(store, "DECLINED")
    assert em(store)["active"] is True and em(store)["stage"] == 3
    assert store.state["overlay"] == "emergency" and store.state["call"]["status"] == "ended"
    assert says(res) == [LATE]
    assert not any("하던 거" in t for t in says(res))                          # 일반 통화의 '하던 거 계속하자'가 아니다


async def test_failed_dial_falls_back_to_mock_112(store):
    await start_toy(store)
    await go(store, "bridge_info", BRIDGE)
    await help_twice(store)
    res = await native(store, "failed")
    assert em(store)["active"] is True and em(store)["stage"] == 3 and says(res) == [LATE]
    await go(store, "call_answer", {"accept": True}, role="caller")         # 112 역할이 3단계에서도 받을 수 있다
    assert em(store)["stage"] == 2


async def test_unconfirmed_dial_waits_quietly_without_late_line(store, clock):
    """앱이 통화 화면에 가려져 걸렸는지 확인 못 함(unconfirmed) — 실제로는 울릴 수 있어 '늦네'를 통화 위에 말하지 않는다."""
    await start_toy(store)
    await go(store, "bridge_info", BRIDGE)
    await help_twice(store)
    res = await native(store, "failed", reason="unconfirmed")
    assert says(res) == [] and em(store)["stage"] == 1 and em(store)["call_unconfirmed"] is True
    clock.advance(seconds=31)
    res = await go(store, "tick", {}, role="system")
    assert em(store)["stage"] == 1 and LATE not in says(res)
    await go(store, "end_emergency", role="caller")                         # 시뮬레이터 「통화 종료」로 끝낸다
    assert em(store)["active"] is False and em(store)["call_unconfirmed"] is False
    await help_twice(store)                                                 # 다음 긴급은 처음부터 (30초 안내가 다시 산다)
    clock.advance(seconds=31)
    await native(store, "failed")
    assert em(store)["stage"] == 3


async def test_ringing_real_call_skips_30s_mock_timeout(store, clock):
    await emergency_dialing(store)
    clock.advance(seconds=31)
    res = await go(store, "tick", {}, role="system")
    assert em(store)["stage"] == 1 and LATE not in says(res)


async def test_without_bridge_keeps_mock_112(store, clock):
    await start_toy(store)
    res = await help_twice(store)                                           # bridge_info 없음 → 실제 통화 못 걺
    assert calls(res) == [] and em(store)["stage"] == 1
    clock.advance(seconds=31)
    res = await go(store, "tick", {}, role="system")
    assert em(store)["stage"] == 3 and LATE in says(res)


async def test_end_emergency_button_also_ends_real_call_record(store):
    await emergency_dialing(store)
    await native(store, "STARTED")
    await go(store, "end_emergency", role="caller")
    assert em(store)["active"] is False and store.state["call"]["status"] == "ended"


async def test_third_safety_word_does_not_dial_again(store):
    await emergency_dialing(store)
    res = await go(store, "child_say", {"text": "살려주세요"})
    assert calls(res) == []


# ---------------------------------------------------------------- 부모 원격: 머리 숙이기 · 위험구역
async def test_remote_connect_tilts_head_down_and_back(store):
    await start_toy(store)
    res = await go(store, "remote_connect", {"on": True}, role="parent")
    assert tilts(res) == [REMOTE_TILT_DEFAULT]
    res = await go(store, "remote_connect", {"on": False}, role="parent")
    assert tilts(res) == [REMOTE_TILT_REST]


async def test_remote_tilt_env_is_clamped(store, monkeypatch):
    monkeypatch.setenv("REMOTE_TILT_DEG", "-90")
    await start_toy(store)
    res = await go(store, "remote_connect", {"on": True}, role="parent")
    assert tilts(res) == [-25]
    monkeypatch.setenv("REMOTE_TILT_DEG", "abc")
    res = await go(store, "remote_connect", {"on": True}, role="parent")
    assert tilts(res) == [REMOTE_TILT_DEFAULT]


async def test_remote_goto_danger_zone(store):
    await start_toy(store)
    await go(store, "remote_connect", {"on": True}, role="parent")
    res = await go(store, "remote_goto", {"location": "kitchen_watch"}, role="parent")
    assert [a["location"] for a in res.robot_actions if a["action"] == "goto"] == ["kitchen_watch"]
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    assert store.state["robot"]["location"] == "kitchen_watch"
