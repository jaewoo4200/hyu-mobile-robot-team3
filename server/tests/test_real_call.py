"""SPEC 15 실제 영상통화(Temi 텔레프레즌스): 로봇 동작 call, call_native 상태 기계(attempt·session 확인), 실패 → 모의,
native 중 부모 받기 거부, 90초 안전장치, 걸려 오는 통화, 연락처 설정, 말로 전화 걸기(15.5)."""
import pytest

from app import intents
from app.state import NATIVE_RING_TIMEOUT_SEC
from tests.conftest import arrive, close_kitchen, events_of, go, start_toy


def says(res):
    return [e["text"] for e in events_of(res, "say")]


def calls(res):
    return [a for a in res.robot_actions if a["action"] == "call"]


def cl(store):
    return store.state["call"]


async def native(store, state, session=None, attempt=None, **kw):
    payload = {"state": state, **kw}
    if session is not None:
        payload["session"] = session
    if attempt is not None:
        payload["attempt"] = attempt
    return await go(store, "call_native", payload)


async def dial(store, session="s1"):
    """지금 울리는 단계를 temi 앱으로 거는 중으로."""
    return await native(store, "dialing", session, cl(store)["attempt"])


# ---------------------------------------------------------------- 로봇 동작 call
async def test_seed_contacts_and_call_action(store):
    c = cl(store)
    assert c["contacts"] == {"parent": "admin", "second": None} and c["available"] == [] and c["native"] is None and c["attempt"] == 0
    await arrive(store)
    res = await go(store, "call_parent")
    assert calls(res) == [{"action": "call", "who": "엄마", "slot": "parent", "contact": "admin", "attempt": 1}]


async def test_next_person_action_carries_its_contact(store):
    await go(store, "set_call_contact", {"slot": "second", "contact": "아빠폰"}, role="parent")
    await arrive(store)
    await go(store, "call_parent")
    res = await go(store, "call_answer", {"accept": False}, role="parent")       # 모의(native 없음) 거절 → 아빠
    assert calls(res) == [{"action": "call", "who": "아빠", "slot": "second", "contact": "아빠폰", "attempt": 2}]
    assert cl(store)["with"] == "아빠" and cl(store)["native"] is None


async def test_call_parent_first_second_guardian(store):
    await arrive(store)
    res = await go(store, "call_parent", {"first": "아빠"})
    assert cl(store)["chain"] == ["아빠", "엄마"] and calls(res)[0]["slot"] == "second" and calls(res)[0]["contact"] is None


async def test_call_during_safety_overlay_is_mock(store):
    """안전 화면 중에 울리기 시작하는 단계는 contact=None(모의) — 실제 통화 화면이 안전 안내를 덮지 않게 (2026-11-11 보강)."""
    await arrive(store)
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    await go(store, "end_call", role="parent")                                    # 자동 통화를 끈 뒤
    res = await go(store, "call_parent", role="parent")
    assert cl(store)["status"] == "ringing" and calls(res)[0]["contact"] is None and store.state["overlay"] == "danger_door"


async def test_native_cmds_roles(store):
    await arrive(store)
    await go(store, "call_parent")
    with pytest.raises(ValueError):
        await go(store, "call_native", {"state": "dialing", "session": "x", "attempt": 1}, role="parent")
    with pytest.raises(ValueError):
        await go(store, "call_contacts", {"contacts": []}, role="parent")
    await go(store, "call_native", {"state": "dialing", "session": "x", "attempt": 1}, role="sim")   # 시뮬레이터 dev 버튼
    assert cl(store)["native"]["state"] == "dialing"


async def test_auto_call_stays_mock(store):
    """주방 안전문 자동 통화는 모의 그대로 — 실제 통화 화면이 안전 안내를 덮지 않게 (SPEC 15.1)."""
    await arrive(store)
    res = await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    assert cl(store)["status"] == "ringing" and cl(store)["auto"] is True and calls(res) == []


# ---------------------------------------------------------------- call_native 상태 기계
async def test_dialing_started_ended(store):
    await arrive(store)
    await go(store, "call_parent")
    await dial(store, "abc")
    assert cl(store)["native"]["state"] == "dialing" and cl(store)["native"]["session"] == "abc" and cl(store)["status"] == "ringing"
    res = await native(store, "STARTED", "abc")
    c = cl(store)
    assert c["status"] == "connected" and c["native"]["state"] == "connected" and c["chain_log"] == [{"who": "엄마", "result": "connected"}]
    assert says(res) == []                                                        # 실제 통화 중에는 Temi TTS 를 쓰지 않는다
    assert "Temi 통화 화면" in store.state["dialog"]["temi_says"] and store.state["overlay"] == "call"
    assert any(e.get("status") == "connected" and e.get("native") for e in events_of(res, "call"))
    await native(store, "ENDED", "abc")
    c = cl(store)
    assert c["status"] == "ended" and c["native"]["state"] == "ended" and store.state["overlay"] is None


async def test_dialing_declined_goes_to_next_person(store):
    await arrive(store)
    await go(store, "call_parent")
    await dial(store, "s1")
    res = await native(store, "DECLINED", "s1")
    c = cl(store)
    assert c["status"] == "ringing" and c["with"] == "아빠" and c["chain_log"] == [{"who": "엄마", "result": "declined"}]
    assert c["native"] is None and calls(res)[0]["who"] == "아빠" and calls(res)[0]["attempt"] == 2


async def test_dialing_ended_is_missed_then_message(store):
    await arrive(store)
    await go(store, "call_parent")
    await dial(store, "s1")
    await native(store, "ENDED", "s1")                                            # 받기 전에 끝남 = 안 받음
    assert cl(store)["with"] == "아빠" and cl(store)["chain_log"][-1] == {"who": "엄마", "result": "missed"}
    await dial(store, "s2")
    res = await native(store, "ENDED", "s2")
    c = cl(store)
    assert c["status"] == "message" and [x["result"] for x in c["chain_log"]] == ["missed", "missed"]
    assert any(ch["cmd"] == "message_record" for ch in store.state["dialog"]["choices"]) and calls(res) == []


async def test_attempt_and_session_mismatch_ignored(store):
    await arrive(store)
    await go(store, "call_parent")
    await native(store, "dialing", "old", attempt=99)                             # 지난 단계 → 버림
    assert cl(store)["native"] is None
    await dial(store, "s1")
    await native(store, "STARTED", "other")                                       # 다른 통화 → 버림
    assert cl(store)["status"] == "ringing" and cl(store)["native"]["state"] == "dialing"
    await native(store, "STARTED", "s1", attempt=5)                               # 같은 통화라도 다른 단계 번호 → 버림
    assert cl(store)["status"] == "ringing"
    # 거절 뒤 앞 단계의 늦은 ENDED 는 새 단계를 건드리지 않는다
    await native(store, "DECLINED", "s1")
    assert cl(store)["with"] == "아빠"
    await native(store, "ENDED", "s1")
    assert cl(store)["status"] == "ringing" and cl(store)["with"] == "아빠"
    log = " ".join(x["text"] for x in store.state["log"])
    assert "버림" in log
    with pytest.raises(ValueError):
        await native(store, "weird", "s1")


async def test_failed_keeps_mock_flow(store, clock):
    await arrive(store)
    await go(store, "call_parent")
    await native(store, "failed", attempt=1, reason="no_contact")
    c = cl(store)
    assert c["native"]["state"] == "failed" and c["native"]["reason"] == "no_contact" and c["status"] == "ringing"
    clock.advance(seconds=31)
    await go(store, "tick", {}, role="system")                                    # 모의 30초 부재 (울리기 시작한 때부터)
    assert cl(store)["with"] == "아빠" and cl(store)["chain_log"][-1]["result"] == "missed"
    await go(store, "call_answer", {"accept": True}, role="parent")              # 모의라면 부모 웹앱 받기 됨
    assert cl(store)["status"] == "connected"


async def test_parent_answer_rejected_while_native(store):
    await arrive(store)
    await go(store, "call_parent")
    await dial(store, "s1")
    for accept in (True, False):
        with pytest.raises(ValueError, match="temi 앱"):
            await go(store, "call_answer", {"accept": accept}, role="parent")
    assert cl(store)["status"] == "ringing"
    await native(store, "STARTED", "s1")
    with pytest.raises(ValueError):
        await go(store, "call_answer", {"accept": True}, role="parent")


async def test_end_call_during_native_marks_abandoned(store):
    await arrive(store)
    await go(store, "call_parent")
    await dial(store, "s1")
    await native(store, "STARTED", "s1")
    await go(store, "end_call", role="parent")                                    # 받되, 실제 통화는 이어질 수 있다
    c = cl(store)
    assert c["status"] == "ended" and c["native"]["state"] == "abandoned"
    assert any("Temi 통화 화면에서 끊어" in x["text"] for x in store.state["log"])
    await native(store, "ENDED", "s1")                                            # 나중에 실제 통화가 끝남
    assert cl(store)["native"]["state"] == "ended" and cl(store)["status"] == "ended"


async def test_safety_word_emergency_abandons_native(store):
    await arrive(store)
    await go(store, "person_detected", {"present": True}, role="sim")
    await go(store, "call_parent")
    await dial(store, "s1")
    await go(store, "child_say", {"text": "살려주세요"})
    await go(store, "child_say", {"text": "살려주세요"})
    assert store.state["overlay"] == "emergency" and cl(store)["status"] == "ended" and cl(store)["native"]["state"] == "abandoned"
    await native(store, "STARTED", "s1")                                          # 긴급 중 늦게 받아도 통화 상태로 돌아가지 않는다
    assert cl(store)["status"] == "ended" and store.state["overlay"] == "emergency"


async def test_native_ring_timeout_90s(store, clock):
    await arrive(store)
    await go(store, "call_parent")
    await dial(store, "s1")
    clock.advance(seconds=31)
    await go(store, "tick", {}, role="system")                                    # 실제 통화 중엔 30초 모의 부재를 쓰지 않는다
    assert cl(store)["status"] == "ringing" and cl(store)["with"] == "엄마"
    clock.advance(seconds=NATIVE_RING_TIMEOUT_SEC - 31)
    res = await go(store, "tick", {}, role="system")
    assert cl(store)["with"] == "아빠" and cl(store)["chain_log"][-1] == {"who": "엄마", "result": "missed"}
    assert calls(res)[0]["who"] == "아빠"
    assert any("통화 결과를 알리지 않음" in x["text"] for x in store.state["log"])


async def test_dialing_after_call_ended_is_ignored(store):
    await arrive(store)
    await go(store, "call_parent")
    await go(store, "end_call")
    await native(store, "dialing", "late", attempt=1)
    assert cl(store)["native"] is None and cl(store)["status"] == "ended"


# ---------------------------------------------------------------- 걸려 오는 통화 (15.4)
async def test_incoming_call(store):
    await start_toy(store)
    res = await native(store, "incoming", "in1")
    c = cl(store)
    assert c["status"] == "connected" and c["with"] == "엄마" and c["native"]["incoming"] is True and c["native"]["state"] == "connected"
    assert store.state["overlay"] == "call" and says(res) == []
    await native(store, "incoming", "in1")                                        # 같은 알림 두 번 → 그대로
    assert cl(store)["status"] == "connected"
    await native(store, "ENDED", "in1")
    assert cl(store)["status"] == "ended" and store.state["overlay"] is None
    assert store.state["phase"] == "quest_running"


async def test_incoming_ignored_during_emergency(store):
    await arrive(store)
    await go(store, "person_detected", {"present": True}, role="sim")
    await go(store, "child_say", {"text": "살려주세요"})
    await go(store, "child_say", {"text": "살려주세요"})
    await native(store, "incoming", "in1")
    assert cl(store)["status"] != "connected" and store.state["overlay"] == "emergency"


async def test_incoming_during_danger_keeps_safety_overlay(store):
    await arrive(store)
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    await go(store, "end_call", role="parent")                                    # 자동 통화는 끄고
    await native(store, "incoming", "in2")
    assert cl(store)["status"] == "connected" and store.state["overlay"] == "danger_door"


# ---------------------------------------------------------------- 연락처 (15.2)
async def test_set_call_contact(store):
    await go(store, "set_call_contact", {"slot": "parent", "contact": "김엄마"}, role="parent")
    await go(store, "set_call_contact", {"slot": "second", "contact": "  "}, role="sim")
    assert cl(store)["contacts"] == {"parent": "김엄마", "second": None}
    with pytest.raises(ValueError):
        await go(store, "set_call_contact", {"slot": "parent", "contact": "x"}, role="temi")
    with pytest.raises(ValueError):
        await go(store, "set_call_contact", {"slot": "third", "contact": "x"}, role="parent")
    with pytest.raises(ValueError):
        await go(store, "set_call_contact", {"slot": "parent", "contact": 3}, role="parent")
    await go(store, "set_call_contact", {"slot": "parent", "contact": None}, role="parent")
    await arrive(store)
    res = await go(store, "call_parent")
    assert calls(res)[0]["contact"] is None                                       # 연습 통화(모의)


async def test_call_contacts_list_and_reset(store):
    await go(store, "call_contacts", {"contacts": [
        {"name": "김엄마", "role": 0, "admin": True, "userId": "secret-id"},
        {"name": "김엄마", "role": 2, "admin": False},
        {"name": "아빠", "role": 2, "admin": False},
        {"name": ""}, "junk",
    ]})
    av = cl(store)["available"]
    assert av == [{"name": "김엄마", "role": 0, "admin": True}, {"name": "아빠", "role": 2, "admin": False}]
    assert "secret-id" not in str(store.state)                                    # userId 는 상태에 두지 않는다
    await go(store, "set_call_contact", {"slot": "second", "contact": "아빠"}, role="parent")
    await go(store, "reset", {"scenario": "normal"}, role="sim")
    c = cl(store)
    assert c["contacts"] == {"parent": "admin", "second": None} and c["available"] == av   # 설정은 env 로, 목록은 이어 간다
    with pytest.raises(ValueError):
        await go(store, "call_contacts", {"contacts": "nope"})


async def test_contacts_from_env(monkeypatch, clock):
    from tests.conftest import make_store
    monkeypatch.setenv("CALL_CONTACT_PARENT", "")
    monkeypatch.setenv("CALL_CONTACT_SECOND", "아빠폰")
    st = make_store(clock).state
    assert st["call"]["contacts"] == {"parent": None, "second": "아빠폰"}


# ---------------------------------------------------------------- 통화 화면의 "끊어" (15.3)
async def test_hangup_words_end_mock_call_only(store):
    await arrive(store)
    await go(store, "call_parent")
    await go(store, "call_answer", {"accept": True}, role="parent")
    await go(store, "child_say", {"text": "끊지 마"})
    assert cl(store)["status"] == "connected"
    await go(store, "child_say", {"text": "전화 끊어"})
    assert cl(store)["status"] == "ended" and store.state["overlay"] is None
    await go(store, "call_parent")
    await dial(store, "s9")
    await go(store, "child_say", {"text": "끊어"})                               # 실제 통화 중엔 우리 듣기로 끊지 않는다
    assert cl(store)["status"] == "ringing"


# ---------------------------------------------------------------- 말로 전화 걸기 (15.5)
@pytest.mark.parametrize("text, who", [
    ("엄마한테 전화해 줘", "엄마"), ("아빠랑 영상통화 하고 싶어", "아빠"), ("전화 걸어 줘", "엄마"), ("영상통화 하자", "엄마"),
    ("아빠한테 전화 좀 해 줄래?", "아빠"), ("엄마랑 통화할래", "엄마"), ("테미야 엄마한테 전화해 줘", "엄마"),
])
def test_call_rule_reads_direct_requests(text, who):
    assert intents.rule_command(text) == {"intent": "call", "who": who}, text


@pytest.mark.parametrize("text", [
    "전화하지 마", "엄마한테 전화했어", "엄마가 전화했어", "엄마가 전화한대", "엄마가 전화하래", "전화기 어딨어", "엄마 전화기 고장났어",
    "엄마한테 전화 안 해", "엄마한테 전화해서 물어볼래", "전화번호 알려 줘", "엄마가 오면 전화해 줘", "엄마 보고 싶어",
    "아빠한테 전화해 줬어", "엄마랑 통화했어",
])
def test_call_rule_ignores(text):
    assert intents.call_who(text) is None, text
    r = intents.rule_command(text)
    assert not r or r["intent"] != "call", text


def test_call_rule_second_guardian_name():
    assert intents.call_who("할머니한테 전화해 줘") is None
    assert intents.call_who("할머니한테 전화해 줘", "할머니") == "할머니"


async def test_voice_call_starts_without_offer(store):
    await arrive(store)
    llm_calls = store.llm.calls
    res = await go(store, "child_say", {"text": "엄마한테 전화해 줘"})
    c = cl(store)
    assert c["status"] == "ringing" and c["with"] == "엄마" and store.state["dialog"]["pending_offer"] is None
    assert says(res) == ["응, 엄마한테 전화할게!"] and store.state["overlay"] == "call"
    assert calls(res)[0]["contact"] == "admin" and store.llm.calls == llm_calls  # 규칙으로 바로


async def test_voice_call_second_guardian(store):
    store.state["parent"]["second_guardian"] = "할머니"
    await arrive(store)
    res = await go(store, "child_say", {"text": "할머니한테 전화해 줘"})
    assert cl(store)["chain"] == ["할머니", "엄마"] and calls(res)[0]["slot"] == "second"
    assert says(res) == ["응, 할머니한테 전화할게!"]


async def test_voice_call_during_quest(store):
    await start_toy(store)
    await go(store, "child_say", {"text": "아빠랑 영상통화 하고 싶어"})
    assert cl(store)["status"] == "ringing" and cl(store)["with"] == "아빠" and store.state["overlay"] == "call"
    assert store.state["phase"] == "quest_running"


@pytest.mark.parametrize("text", ["전화하지 마", "엄마한테 전화했어", "엄마가 전화했어", "엄마가 전화한대"])
async def test_voice_not_a_call(store, text):
    await arrive(store)
    await go(store, "child_say", {"text": text})
    assert cl(store)["status"] == "none", text


async def test_indirect_talk_keeps_offer(store):
    await start_toy(store)
    await go(store, "child_say", {"text": "엄마가 이거 다른 데 두라고 했는데"})
    assert store.state["dialog"]["pending_offer"] and cl(store)["status"] == "none"
    await go(store, "offer_answer", {"accept": False})
    await arrive_select(store)
    await go(store, "child_say", {"text": "엄마한테 전화해서 물어볼래"})
    assert store.state["dialog"]["pending_offer"]["who"] == "엄마" and cl(store)["status"] == "none"


async def arrive_select(store):
    if store.state["phase"] != "quest_select":
        await go(store, "finish_partial", {})


async def test_voice_call_blocked_in_safety_and_when_already_calling(store):
    await arrive(store)
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    await go(store, "end_call", role="parent")
    await go(store, "child_say", {"text": "엄마한테 전화해 줘"})
    assert cl(store)["status"] == "ended" and store.state["overlay"] == "danger_door"
    await close_kitchen(store)
    await go(store, "call_parent")
    attempt = cl(store)["attempt"]
    await go(store, "child_say", {"text": "아빠한테 전화해 줘"})                   # 통화 화면의 말은 부모에게 하는 말
    assert cl(store)["with"] == "엄마" and cl(store)["attempt"] == attempt


async def test_llm_converse_call_intent_and_guard(store):
    await arrive(store)
    await store.dispatch("llm", "llm_converse", {"result": {"intent": "call", "who": "아빠", "speech": "응, 아빠한테 전화할게!"},
                                                 "ctx": {"text": "아빠 목소리 듣고 싶어 걸어 줄 수 있어?"}})
    assert cl(store)["status"] == "ringing" and cl(store)["with"] == "아빠"
    await go(store, "end_call")
    for text in ("엄마한테 전화하지 마", "엄마가 전화한대", "엄마한테 전화했어"):
        res = await store.dispatch("llm", "llm_converse", {"result": {"intent": "call", "who": "엄마", "speech": "응, 엄마한테 전화할게!"},
                                                           "ctx": {"text": text}})
        assert cl(store)["status"] == "ended", text
        assert not any("전화할게" in t for t in says(res)), text


async def test_mock_converse_call_intent():
    from app.llm import MockLLM
    r = await MockLLM().converse("엄마한테 전화해 줘", {})
    assert r["intent"] == "call" and r["who"] == "엄마"
    r = await MockLLM().converse("할머니랑 통화하고 싶어", {"second_guardian": "할머니"})
    assert r["intent"] == "call" and r["who"] == "할머니"
    r = await MockLLM().converse("엄마가 이거 다른 데 두라고 했는데", {})
    assert r["intent"] == "chat" and r["offer"] == "call"
