"""안전 규칙 3종: 주방 안전문 / 때림 / 안전 단어. LLM 미사용."""
from tests.conftest import close_kitchen, events_of, go, start_toy


async def test_kitchen_door_pauses_and_resumes(store):
    await start_toy(store)
    res = await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    st = store.state
    assert st["overlay"] == "danger_door"
    assert st["safety"]["door_kitchen_open"] is True
    assert any(r["action"] == "goto" and r["location"] == "kitchen_watch" for r in res.robot_actions)
    assert any(e["level"] == "danger" for e in events_of(res, "notify"))
    assert st["call"]["status"] == "ringing"
    assert "위험해" in st["dialog"]["temi_says"]
    # 퀘스트 입력은 무시됨
    await go(store, "child_say", {"text": "다 했어"})
    assert store.state["toy_rescue"]["observation"] is None
    res = await close_kitchen(store)
    assert store.state["overlay"] is None
    assert store.state["phase"] == "quest_running"


async def test_impact_stage1_then_safety_mode(store, clock, impact_limits_1124):
    await start_toy(store)
    res = await go(store, "impact", {"g": 1.3}, role="sim")
    st = store.state
    assert st["overlay"] == "safety_hold" and st["safety"]["impact_stage"] == 1
    assert [r["action"] for r in res.robot_actions] == ["stop", "backoff"]
    assert "화났어" in st["dialog"]["temi_says"]
    await go(store, "impact_response", {"choice": "playing"})
    assert store.state["overlay"] is None
    clock.advance(minutes=2)
    await go(store, "impact", {"g": 1.1}, role="sim")
    assert store.state["safety"]["safety_mode"] is False
    await go(store, "impact_response", {"choice": "no"})
    clock.advance(minutes=3)
    res = await go(store, "impact", {"g": 1.4}, role="sim")  # 10분 안에 3회
    st = store.state
    assert st["safety"]["safety_mode"] is True and st["overlay"] == "safety_hold"
    assert any(e["level"] == "danger" for e in events_of(res, "notify"))
    assert "멈출게" in st["dialog"]["temi_says"]
    # 안전 모드 중 응답해도 유지, 쿨다운 뒤 해제
    await go(store, "impact_response", {"choice": "no"})
    assert store.state["safety"]["safety_mode"] is True
    clock.advance(minutes=2, seconds=1)
    await go(store, "tick", {}, role="system")
    assert store.state["safety"]["safety_mode"] is False and store.state["overlay"] is None


async def test_impacts_outside_window_do_not_count(store, clock, impact_limits_1124):
    await start_toy(store)
    await go(store, "impact", {"g": 1.0}, role="sim")
    await go(store, "impact_response", {"choice": "no"})
    clock.advance(minutes=11)
    await go(store, "impact", {"g": 1.0}, role="sim")
    await go(store, "impact_response", {"choice": "no"})
    clock.advance(minutes=1)
    await go(store, "impact", {"g": 1.0}, role="sim")
    assert store.state["safety"]["safety_mode"] is False


async def test_big_impact_immediate_safety_mode_and_call(store, impact_limits_1124):
    await start_toy(store)
    await go(store, "impact", {"g": 3.0}, role="sim")
    st = store.state
    assert st["safety"]["safety_mode"] is True
    assert st["call"]["status"] == "ringing"
    assert st["score"]["today"] == 0  # 감점 없음


async def test_safety_word_requires_person_and_two_hits(store, clock):
    await start_toy(store)
    # 사람 감지 조건은 감지기가 켜져 있을 때만 건다 (SPEC 16.3): 감지기가 있고(시뮬레이터 person_detected) 사람이 없으면 무시
    await go(store, "person_detected", {"present": False}, role="sim")
    assert store.state["safety"]["person_sensor"] == "on"
    await go(store, "child_say", {"text": "살려주세요"})
    assert store.state["safety"]["safety_word_hits"] == []
    await go(store, "person_detected", {"present": True}, role="sim")
    res = await go(store, "child_say", {"text": "살려주세요"})
    st = store.state
    assert len(st["safety"]["safety_word_hits"]) == 1
    assert st["overlay"] is None
    assert events_of(res, "safety_word_hint")  # 작은 확인 문구만, 크게 말하지 않음
    assert not events_of(res, "say")
    clock.advance(seconds=20)
    res = await go(store, "mic_text", {"text": "살려줘"}, role="sim")
    st = store.state
    assert st["overlay"] == "emergency"
    assert st["safety"]["emergency"]["active"] and st["safety"]["emergency"]["stage"] == 1
    assert events_of(res, "emergency")[0]["stage"] == 1
    assert st["robot"]["remote_connected"] is False
    # 부모 앱에는 알림을 남기지 않음
    assert not any("112" in n["body"] or "안전 단어" in n["title"] for n in st["parent"]["notifications"])
    # 112 역할이 받음 → stage 2, 원격 연결 차단
    await go(store, "call_answer", {"accept": True}, role="caller")
    assert store.state["safety"]["emergency"]["stage"] == 2
    try:
        await go(store, "remote_connect", {"on": True}, role="parent")
        assert False, "원격 연결이 차단돼야 함"
    except ValueError:
        pass
    await go(store, "end_emergency", role="caller")
    st = store.state
    assert st["overlay"] is None and st["safety"]["emergency"]["active"] is False
    assert next(q for q in st["quests"] if q["id"] == "q_toy")["status"] == "hold"


async def test_safety_word_hits_expire_after_60s(store, clock):
    await start_toy(store)
    await go(store, "child_say", {"text": "살려주세요"})
    clock.advance(seconds=61)
    await go(store, "child_say", {"text": "살려주세요"})
    assert store.state["overlay"] is None
    assert len(store.state["safety"]["safety_word_hits"]) == 1


async def test_emergency_connect_timeout_stage3(store, clock):
    await start_toy(store)
    await go(store, "child_say", {"text": "살려주세요"})
    await go(store, "child_say", {"text": "살려주세요"})
    clock.advance(seconds=31)
    res = await go(store, "tick", {}, role="system")
    assert store.state["safety"]["emergency"]["stage"] == 3
    assert any("제2보호자" in l["text"] for l in store.state["log"])
    # 화면(safety.js 3단계)과 같은 말이어야 한다 (SPEC 4.8 표)
    assert store.state["dialog"]["temi_says"] == "연결이 조금 늦네. 내가 옆에 있을게. 아빠한테도 문자를 보냈어."


async def test_emergency_lines_do_not_name_who_is_connected(store):
    """아이에게는 누구와 연결하는지 말하지 않는다(사용자 결정 2026-12-19). 112 가 모의라는 것은 로그에만 남긴다."""
    await start_toy(store)
    await go(store, "child_say", {"text": "살려주세요"})

    await go(store, "child_say", {"text": "살려주세요"})
    connecting = store.state["dialog"]["temi_says"]
    await go(store, "call_answer", {"accept": True}, role="caller")
    connected = store.state["dialog"]["temi_says"]

    assert connecting == "지금 도와줄 사람이랑 연결할게. 내가 옆에 있을게."
    assert connected == "연결됐어. 내가 옆에 있을게."
    logs = [entry["text"] for entry in store.state["log"] if "112" in entry["text"]]
    assert len(logs) == 2 and all("모의" in text for text in logs)
