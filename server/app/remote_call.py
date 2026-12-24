"""부모가 시킨 실제 영상통화·현관 경계의 실제 통화, 방향 조작의 상태 쪽 (SPEC 26, 팀 확정 전 반영안 · 실기기 미검증).

SPEC 15 의 실제 통화(로봇 동작 call → Temi 화면 → call_native)를 그대로 쓰되, 아이가 거는 통화와 다른 점:
- `call.by` 가 "parent"(부모 앱 「Temi에게 영상통화 걸기」) 또는 "door_alert"(현관 확인 경계)면 **실제 통화만** 한다(REAL_ONLY):
  다음 사람(아빠)·영상 메시지로 넘어가지 않고, 못 걸면 연습 통화로 바꾸지 않고 부모에게 못 걸었다고 알린다.
- Temi 가 "거는 중"(call_native dialing)이라고 알리기 전에는 걸었다고 적거나 보이지 않는다.
- 로봇 동작 call 에 say_first: 화면이 Temi 말이 끝난 뒤(최대 몇 초) 건다 — 통화 화면이 앱을 덮으면 하던 말이 끊기므로.
상태를 고치는 핸들러는 state.HANDLERS 에 등록된다 (state.py 끝에서 import).
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any, Optional

from . import rules
from . import state as core
from .clock import iso, iso_exact
from .common import set_listen

EMERGENCY = "emergency"             # 안전 단어 2회 긴급 — Temi 자체 영상통화로 엄마에게 (2026-12-22 사용자 요청, 팀 확정 전 반영안)
REAL_ONLY = ("parent", "door_alert", EMERGENCY)
EMERGENCY_LATE_LINE = "연결이 조금 늦네. 내가 옆에 있을게. 아빠한테도 문자를 보냈어."   # rules 의 30초 안내와 같은 말 (모의 문자)
MAYBE_RINGING = ("unconfirmed",)    # 못 걸었다는 보고지만 실제로는 걸렸을 수 있는 까닭 (브리지 0.7, 앱이 통화 화면에 가려짐)
MOTHER = "엄마"
SLOT = "parent"                     # 걸 상대는 늘 엄마(부모 앱 사용자) 연락처
DIAL_REPORT_WAIT_SEC = 40           # Temi 가 걸었는지 알려 주기까지 (말 끝나기 6초 + 2026-11-17 startTelepresence 21초 + 늦은 세션 8초)
ALERT_CALL_WAIT_SEC = 20            # 경계: 아이 곁에 도착하기를 이만큼까지 기다렸다가 건다
LEFTOVER_CALL_SEC = 10 * 60         # 웹앱에서만 끊은 실제 통화(abandoned)는 끝 소식이 없으면 이만큼까지 이어지는 것으로 본다 (SDK 에 끊기가 없다).
#                                     연결 전에 끊었으면 벨이 울릴 수 있는 시간(state.NATIVE_RING_TIMEOUT_SEC)까지만
PARENT_LINE = "엄마가 전화하고 싶대. 전화 걸게!"
MOOD_AGAIN = "오늘 기분은 어때?"
CALL_OFF_LINE = "전화가 안 됐어."     # 안 받음·거절·못 걸음 뒤 (뒤에 "하던 거 계속하자."가 붙는다)
CALL_TITLE = "영상통화"
FAIL_TITLE = "실제 통화를 걸지 못했어요"
FAIL_TEXT = {
    "no_contact": "Temi에서 엄마 연락처를 찾지 못했어요. 설정 「영상통화 연결」을 확인해 주세요.",
    "not_ready": "Temi가 아직 준비되지 않았어요. 잠시 뒤 다시 해 주세요.",
    "no_session": "Temi가 통화를 시작하지 못했어요. temi 앱에서 로봇에게 걸어 주세요.",
    "unconfirmed": "Temi가 전화를 걸었는지 확인하지 못했어요. 휴대폰 temi 앱이 울리지 않으면 temi 앱에서 로봇에게 걸어 주세요.",
    "no_reply": "Temi가 전화를 걸었는지 알려 주지 않았어요. temi 앱에서 로봇에게 걸어 주세요.",
    "safety": "Temi가 안전 안내를 하느라 전화를 걸지 않았어요. 안내가 끝난 뒤 다시 해 주세요.",
    "error": "Temi에서 오류가 났어요. temi 앱에서 로봇에게 걸어 주세요.",
}


def _busy(st: dict) -> bool:
    cl = st["call"]
    return cl.get("status") in ("ringing", "connected") or (cl.get("status") == "message" and st["overlay"] == "call")


def _leftover(st: dict, now: Any) -> bool:
    """웹앱에서는 끊었지만 temi 앱에서는 아직 이어지고 있을 실제 통화가 있나 (끝 소식 ENDED 가 오면 풀린다)."""
    nat = st["call"].get("native") or {}
    limit = LEFTOVER_CALL_SEC if nat.get("connected_at") else core.NATIVE_RING_TIMEOUT_SEC
    return nat.get("state") == "abandoned" and core._secs_since(nat.get("connected_at") or nat.get("at"), now) < limit


def placing(st: dict) -> bool:
    """실제 통화를 거는 중 — 아직 연결 전. 이때 듣기를 켜면 Temi 듣기 화면이 거는 통화 위에 뜬다."""
    return st["call"].get("status") == "ringing" and st["call"].get("by") in REAL_ONLY


def cannot_dial(st: dict) -> Optional[str]:
    """실제 통화를 걸 수 없는 까닭 (부모에게 보인다), 걸 수 있으면 None. 안전 화면 중에는 Temi 통화 화면이 안내를 덮으므로 걸지 않는다 (15.1)."""
    if st["safety"]["emergency"]["active"]:
        return "긴급 상황 중이에요"
    if rules.is_safety_overlay(st["overlay"]) or st["safety"].get("safety_mode"):
        return "Temi가 안전 안내를 하는 중이에요"
    if not (st["call"].get("contacts") or {}).get(SLOT):
        return "설정 「영상통화 연결」에서 엄마가 연습 통화로 되어 있어요"
    bridge = st["robot"].get("bridge")
    if not bridge:
        return "로봇 Temi 화면이 서버에 연결돼 있지 않아요"
    if bridge.get("call") is not True:
        return "Temi 앱이 옛 버전이라 전화를 걸 수 없어요"
    return None


def _dial(c: Any, by: str, line: Optional[str]) -> None:
    """엄마 연락처로 실제 통화를 시킨다. 걸렸는지는 Temi 가 call_native 로 알려 준다 — 그 전에는 '걸었다'고 하지 않는다."""
    st = c.st
    cl = st["call"]
    if cl.get("recording"):
        c.log("message", "실제 통화를 걸려고 영상 메시지 녹화 중단")
    attempt = int(cl.get("attempt") or 0) + 1
    cl.update({"status": "ringing", "with": MOTHER, "started_at": iso(c.now), "message_recorded": None, "auto": False, "by": by,
               "outcome": None, "chain": [MOTHER], "chain_idx": 0, "chain_log": [], "recording": None, "native": None,
               "attempt": attempt, "listen_before": bool(st["dialog"].get("listening"))})
    st["dialog"]["pending_offer"] = None
    if st["overlay"] in (None, "refusal"):
        st["overlay"] = "call"
    c.events.append({"kind": "call", "status": "ringing", "with": MOTHER, "by": by})
    if line:
        c.say(line, listen=False)
    set_listen(st, False, c.events)
    c.robot_do("call", who=MOTHER, slot=SLOT, contact=cl["contacts"][SLOT], attempt=attempt, by=by, say_first=True)
    c.log("call", f"실제 통화를 걸어 보라고 함 #{attempt} ({'부모 앱' if by == 'parent' else '현관 경계'}) — 걸렸는지는 Temi 가 알려 줘요")


# ============================================================ 안전 단어 긴급의 실제 영상통화 (2026-12-22 사용자 요청)
def emergency_call_live(st: dict) -> bool:
    """안전 단어 긴급으로 건 실제 통화가 울리는 중이거나 연결돼 있다 — 이때는 30초 모의 '연결 실패' 안내를 하지 않는다 (rules)."""
    cl = st["call"]
    return cl.get("by") == EMERGENCY and cl.get("status") in ("ringing", "connected")


def emergency_dial(c: Any) -> bool:
    """안전 단어 2회로 긴급이 막 시작됐다 → 112(모의) 대신 Temi 자체 영상통화로 엄마 연락처에 실제로 건다.
    아이에게는 누구에게 거는지 말하지 않는다 (SPEC 4.8 — Temi 는 이미 "도와줄 사람이랑 연결할게"라고 했다).
    긴급 화면은 그대로 두고, Temi 화면은 그 말이 끝난 뒤 건다(say_first). 걸 수 없으면 False — 모의 112 흐름 그대로."""
    st = c.st
    cl = st["call"]
    contact = (cl.get("contacts") or {}).get(SLOT)
    bridge = st["robot"].get("bridge") or {}
    if not contact or bridge.get("call") is not True:
        c.log("emergency", "실제 영상통화를 걸 수 없어 모의 연결로 (엄마 연락처 또는 Temi 앱 확인)")
        return False
    attempt = int(cl.get("attempt") or 0) + 1
    cl.update({"status": "ringing", "with": MOTHER, "started_at": iso(c.now), "message_recorded": None, "auto": False, "by": EMERGENCY,
               "outcome": None, "chain": [MOTHER], "chain_idx": 0, "chain_log": [], "recording": None, "native": None,
               "attempt": attempt, "listen_before": False})
    st["dialog"]["pending_offer"] = None
    c.events.append({"kind": "call", "status": "ringing", "with": MOTHER, "by": EMERGENCY})
    c.robot_do("call", who=MOTHER, slot=SLOT, contact=contact, attempt=attempt, by=EMERGENCY, say_first=True, emergency=True)
    c.log("emergency", f"긴급 → Temi 영상통화로 엄마에게 거는 중 #{attempt} (실제 통화) — 걸렸는지는 Temi 가 알려 줘요")
    return True


def emergency_connected(c: Any) -> None:
    """긴급 영상통화를 엄마가 받았다 — 긴급 2단계(연결됨). Temi 통화 화면이 소리를 쓰므로 말하지 않는다."""
    e = c.st["safety"]["emergency"]
    if not e["active"]:
        return
    e["stage"] = 2
    e["connected"] = True
    c.events.append({"kind": "emergency", "stage": 2})
    c.log("emergency", "긴급 영상통화 연결됨 (엄마, 실제 통화)")


def emergency_ended(c: Any) -> None:
    """연결됐던 긴급 영상통화가 끝났다 → 긴급을 끝낸다 ("이제 괜찮아", 하던 퀘스트는 보류 — 시뮬레이터 「통화 종료」와 같다)."""
    st = c.st
    cl = st["call"]
    cl.update({"status": "ended", "auto": False, "recording": None})
    c.events.append({"kind": "call", "status": "ended"})
    c.log("call", "긴급 영상통화 끝")
    rules.end_emergency(st, c.now, c.events)


def _emergency_over(c: Any, result: str, reason: Optional[str]) -> None:
    """긴급 영상통화를 안 받음·거절·못 걺: 통화만 끝내고 긴급 화면은 둔다. 아직 연결 전이면 모의 112의 '늦네' 안내(3단계)로."""
    st = c.st
    cl = st["call"]
    cl.setdefault("chain_log", []).append({"who": cl.get("with") or MOTHER, "result": result})
    cl["outcome"] = {"result": result, "reason": reason, "text": None}
    cl.update({"status": "ended", "auto": False, "recording": None})
    c.events.append({"kind": "call", "status": "ended"})
    c.log("emergency", f"긴급 영상통화 {result}" + (f" ({reason})" if reason else "") + " — 긴급 화면은 그대로")
    e = st["safety"]["emergency"]
    if reason in MAYBE_RINGING:
        # 앱이 통화 화면에 가려져 걸렸는지 확인 못 함 — 실제로는 울리거나 연결돼 있을 수 있다(2026-12-22 아침 부모 통화가 이랬다).
        # '늦네' 안내를 통화 위에 하지 않고 기다린다. 끝내기는 시뮬레이터 「통화 종료」(end_emergency).
        e["call_unconfirmed"] = True
        c.log("emergency", "걸렸는지 확인 못 함 — temi 앱에서 이어질 수 있어 안내 없이 기다림 (끝내기: 시뮬레이터 통화 종료)")
        return
    if e["active"] and e["stage"] == 1:
        e["stage"] = 3
        c.events.append({"kind": "emergency", "stage": 3})
        c.log("emergency", f"제2보호자({st['parent']['second_guardian']}) 문자 발송 (시뮬)")
        c.say(EMERGENCY_LATE_LINE, voice="neutral", listen=False)


# ============================================================ 부모 앱 「Temi에게 영상통화 걸기」 (26.2)
@core.handler("parent_call")
def h_parent_call(c: Any, p: dict) -> None:
    """Temi 가 엄마 연락처로 실제 통화를 건다 → 부모 휴대폰의 temi 앱이 울린다. 못 걸 때는 까닭과 함께 거절(400/ack)."""
    core._need_role(c, "parent_call", ("parent", "sim"))
    st = c.st
    if st["safety"]["emergency"]["active"]:
        raise ValueError("긴급 상황 중에는 영상통화를 걸 수 없어요")
    if _busy(st):
        raise ValueError("이미 통화 중이에요. 지금 통화가 끝난 뒤에 걸어 주세요")
    if _leftover(st, c.now):
        raise ValueError("이미 통화 중이에요. 앞 통화가 temi 앱에서 아직 이어지고 있을 수 있어요 — temi 앱에서 끊은 뒤에 걸어 주세요")
    why = cannot_dial(st)
    if why:
        raise ValueError(f"실제 통화를 걸 수 없어요 — {why}")
    v = core._visitor(st)
    if v and (v.get("call") or {}).get("state") == "waiting":
        v["call"] = {"state": "asked"}      # 경계 전화를 기다리던 중 — 부모가 먼저 걸라고 했으니 두 번 걸지 않는다
    _dial(c, "parent", PARENT_LINE)


# ============================================================ 실제 통화만 하는 통화의 끝 (state._call_next·h_call_native·tick 이 부른다)
def over(c: Any, result: str, reason: Optional[str] = None) -> None:
    """안 받음(missed)·거절(declined)·못 걸음(failed): 여기서 끝낸다 — 다음 사람·영상 메시지·연습 통화로 넘기지 않는다.
    현관 경계 중이면 h_end_call 이 경계 화면·말로 돌아간다 (state._visitor_after_call)."""
    st = c.st
    cl = st["call"]
    if cl.get("by") == EMERGENCY:
        return _emergency_over(c, result, reason)
    door = cl.get("by") == "door_alert"
    cl.setdefault("chain_log", []).append({"who": cl.get("with") or MOTHER, "result": result})
    text = FAIL_TEXT.get(reason or "error", FAIL_TEXT["error"]) if result == "failed" else \
        "전화를 거절해서 통화를 끝냈어요." if result == "declined" else "전화를 받지 않아서 통화를 끝냈어요."
    cl["outcome"] = {"result": result, "reason": reason, "text": text}
    v = core._visitor(st)
    later = bool(door and v) and reason == "safety"      # 말하는 사이 안전 화면이 떠서 걸지 않았다 → 끝나면 다시 (alert_due)
    if door and v:
        v["call"] = {"state": "waiting", "due_at": None} if later else {"state": result, "text": text}
    if result == "failed":
        if not later:
            c.notify("warning", FAIL_TITLE, text)
    elif door and v:                                     # 경계가 이미 풀렸으면 확인해 달라고 하지 않는다
        c.notify("warning", CALL_TITLE, f"현관문 확인 전화를 {'거절하셨어요' if result == 'declined' else '받지 않으셨어요'}. 아이를 확인해 주세요.", link="approvals")
    c.log("call", f"실제 통화 끝: {result}" + (f" ({reason})" if reason else "") + " — 다음 사람·영상 메시지 없음")
    listen_before = bool(cl.get("listen_before"))
    core.h_end_call(c, {})
    core._after_native_call(c, listen_before, end=CALL_OFF_LINE)


def trip_cut(c: Any, loc: Optional[str], reason: str) -> bool:
    """통화 화면이 앱을 덮어(onStop → stopMovement) 가던 이동이 멈췄다 — 길이 막힌 것이 아니다. 충전하러 가던 길은 미룬 충전으로,
    귀가 맞이는 통화가 끝난 뒤 다시 현관으로(greet_again). 바구니 안내·경계 돌아가기는 원래 이어진다. 처리했으면 True (h_robot_failed)."""
    st = c.st
    rb = st["robot"]
    live = st["call"].get("status") in ("ringing", "connected") and (st["call"].get("by") in REAL_ONLY or core._native_live(st))
    if not live or not reason.startswith("stopped") or rb.get("moving_to") != loc:
        return False
    if (rb.get("task") or {}).get("charge"):
        core._keep_charge_for_later(c, "통화로")
        rb["task"] = None
    elif st["phase"] == "greeting" and loc == "entrance":
        rb["greet_cut"] = True
    else:
        return False
    rb.update(moving_to=None, left_spot=True)
    c.log("robot", f"통화로 이동이 멈춤: {loc} — 통화가 끝나면 이어 가요")
    return True


def greet_again(c: Any) -> bool:
    """귀가 맞이 중의 통화가 끝났다: 통화가 덮은 기분 질문을 다시 하고, 이동이 끊겼으면 현관으로 다시 간다 (h_end_call). 했으면 True."""
    st = c.st
    rb = st["robot"]
    if st["phase"] != "greeting" or st["overlay"] is not None or core._safety_up(st) \
            or not (rb.get("greet_cut") or st["call"].get("by") == "parent"):
        return False
    cut = rb.pop("greet_cut", None)
    if cut:
        core._send_goto(c, "entrance")
    c.say(f"이제 현관으로 갈게. {MOOD_AGAIN}" if cut else MOOD_AGAIN, choices=core.MOOD_CHOICES, listen=True, dev_hint="기분 버튼 또는 말로 답해요")
    return True


def tick(c: Any) -> None:
    """Temi 가 걸었는지(dialing·failed) 끝내 알려 주지 않으면 못 건 것으로 끝낸다 (화면이 꺼짐·옛 화면)."""
    cl = c.st["call"]
    if cl.get("status") != "ringing" or cl.get("by") not in REAL_ONLY or core._native_live(c.st):
        return
    if core._secs_since(cl.get("started_at"), c.now) >= DIAL_REPORT_WAIT_SEC:
        over(c, "failed", "no_reply")


# ============================================================ 현관 경계의 전화 (26.3, state._visitor_* 가 부른다)
def alert_plan(st: dict) -> tuple[str, str]:
    """경계에 들어갈 때 전화를 어떻게 할지 (상태를 고치지 않는다) → (talking|remote|practice|waiting, 부모 위험 알림에 붙일 말)."""
    if core._call_talking(st):
        return "talking", "지금 통화로 아이와 확인해 주세요."
    if st["robot"].get("remote_connected"):
        return "remote", "지금 연결된 Temi 화면으로 아이를 확인해 주세요."
    why = cannot_dial(st)
    if why:
        return "practice", f"Temi가 아이 곁에 있어요. 실제 전화는 걸 수 없어요({why}). 아이를 확인해 주세요."
    return "waiting", "Temi가 아이 곁에서 temi 앱으로 전화를 걸어 볼게요."


def alert_begin(c: Any, plan: str) -> None:
    """계획을 적는다. waiting 이면 아이 곁에 도착한 뒤(최대 ALERT_CALL_WAIT_SEC) alert_due 가 건다 — 통화 화면이 앱을 덮으면
    Android 앱이 이동을 멈추므로(onStop → stopMovement, 2026-11-24 걸려 온 통화에서 0.3초 만에 가려짐) 먼저 돌아가게 한다."""
    st = c.st
    v = core._visitor(st)
    if plan == "waiting":
        v["call"] = {"state": "waiting", "due_at": iso(c.now + timedelta(seconds=ALERT_CALL_WAIT_SEC))}
        c.log("door_visitor", f"아이 곁에 도착하면(최대 {ALERT_CALL_WAIT_SEC}초) temi 앱으로 실제 통화를 걸어요")
        return
    if plan == "practice":
        _practice(c, v)
        return
    v["call"] = {"state": plan}
    c.log("door_visitor", "전화는 걸지 않음 — " + ("이미 통화 중" if plan == "talking" else "부모가 원격으로 보고 있음"))


def _practice(c: Any, v: dict, promised: bool = False) -> None:
    """실제로 걸 수 없다 → 부모 앱 연습 벨만 (rules.start_auto_call). 걸었다고 적지 않는다.
    promised: 위험 알림에 "걸어 볼게요"라고 이미 했다 → 걸지 못했다고 고쳐 알린다."""
    why = cannot_dial(c.st) or "알 수 없음"
    v["call"] = {"state": "practice", "text": why}
    c.log("door_visitor", f"실제 통화를 걸 수 없음 ({why}) → 부모 앱 연습 벨만")
    if promised:
        c.notify("warning", FAIL_TITLE, f"{why}. 아이를 확인해 주세요.", link="approvals")
    rules.start_auto_call(c.st, c.now, c.events)


def _hold_reason(st: dict) -> Optional[str]:
    """경계 전화를 지금 걸지 않고 미룰 까닭 — 곧 지나가는 일. 연습 벨(auto)만 울리는 것은 통화가 아니라서 미루지 않는다."""
    if core._safety_up(st) or st["safety"].get("safety_mode"):
        return "Temi 가 안전 안내를 하는 중"
    if _busy(st) and not st["call"].get("auto"):
        return "다른 통화가 울리는 중"
    return None


def alert_due(c: Any) -> bool:
    """경계 전화를 걸 때가 됐으면 건다 (도착·이동 실패·1초 tick). 걸라고 했으면 True.
    안전 화면·다른 통화로 잠깐 못 거는 동안은 계획을 그대로 두고, 풀리면 기다리는 시간을 처음부터 다시 센다(아이 곁으로 먼저 돌아가게).
    시간이 지났는데 아직 돌아가는 중이면 그래도 건다 — 통화가 이동을 멈추면 통화가 끝난 뒤 _visitor_guard 가 다시 보낸다."""
    st = c.st
    v = core._visitor(st)
    plan = (v or {}).get("call") or {}
    if not v or v.get("step") != "alert" or plan.get("state") != "waiting":
        return False
    if core._call_talking(st):
        v["call"] = {"state": "talking"}
        c.log("door_visitor", "이미 통화 중이라 경계 전화를 따로 걸지 않음")
        return False
    hold = _hold_reason(st)
    if hold:
        if plan.get("due_at"):       # 처음 한 번만 적는다 — 1초마다 상태가 바뀌지 않게
            plan["due_at"] = None
            c.log("door_visitor", f"경계 전화를 미룸 — {hold} (끝나면 걸어요)")
        return False
    if st["robot"].get("remote_connected"):
        v["call"] = {"state": "remote"}
        c.log("door_visitor", "부모가 원격으로 보고 있어서 경계 전화를 걸지 않음")
        return False
    if not plan.get("due_at"):
        plan["due_at"] = iso(c.now + timedelta(seconds=ALERT_CALL_WAIT_SEC))
    waiting = core._secs_since(plan["due_at"], c.now) < 0
    cant = cannot_dial(st)
    if waiting and (st["robot"].get("moving_to") or cant):       # cant: Temi 화면이 잠깐 끊긴 것일 수 있다 — 시간이 다 될 때까지 본다
        return False
    if cant:
        _practice(c, v, promised=True)
        return False
    v["call"] = {"state": "dialing"}
    _dial(c, "door_alert", None)
    return True


# ============================================================ Temi 화면이 알리는 앱 정보 (26.1·26.2)
@core.handler("bridge_info")
def h_bridge_info(c: Any, p: dict) -> None:
    """Temi 화면(브리지가 있을 때만)이 서버에 붙을 때마다: 앱 버전과 할 수 있는 일. 값이 없으면 로봇 화면이 붙어 있지 않은 것."""
    core._need_role(c, "bridge_info", ("temi", "sim"))
    info = {"version": str(p.get("version") or "").strip()[:60] or None, "drive": p.get("drive") is True, "call": p.get("call") is True}
    if c.st["robot"].get("bridge") != info:
        c.st["robot"]["bridge"] = info
        c.log("robot", f"Temi 앱 {info['version'] or '(버전 모름)'} · 방향 조작 {'됨' if info['drive'] else '안 됨 — 앱 업데이트 필요'}")


@core.handler("svc_bridge_gone")
def h_svc_bridge_gone(c: Any, p: dict) -> None:
    """로봇 Temi 화면의 연결이 끊겼다 (main.ws_endpoint)."""
    if c.st["robot"].get("bridge"):
        c.st["robot"]["bridge"] = None
        c.log("robot", "로봇 Temi 화면 연결 끊김")


# ============================================================ 방향 조작 상태 (26.1 — 명령 하나하나는 drive.py)
DRIVE_WHY = {"released": "손을 뗌", "timeout": "명령이 끊김", "lost": "부모 앱 연결 끊김", "move": "다른 이동이 이어받음",
             "blocked": "조종할 수 없는 상태", "temi": "Temi 가 멈춤"}
DRIVE_FAULTS = ("background", "not_ready", "error", "unsupported", "paused", "stopped", "page", "late")


@core.handler("svc_drive")
def h_svc_drive(c: Any, p: dict) -> None:
    """누르기 시작·끝만 상태에 적는다(한 명령마다 아님). 시작하면 가던 이동·작업을 이어받는다 — 로봇 쪽은 앱이 앞 이동을 멈춘다.
    움직인 시각을 적어 충격 기준(SPEC 4.8)이 움직이는 중·직후로 본다."""
    rb = c.st["robot"]
    on = p.get("on") is True
    was_on = bool((rb.get("drive") or {}).get("on"))
    why = None if on else (p.get("why") if p.get("why") in DRIVE_WHY else "released")
    # client: 조종하는 휴대폰 — 다른 휴대폰 화면이 "다른 휴대폰에서 조종하고 있어요"를 보인다 (SPEC 26.5)
    rb["drive"] = {"on": on, "why": why, "at": iso(c.now), **({"client": p.get("client")} if on else {})}
    if not on and not was_on:
        c.log("remote", f"방향 조작이 시작되지 않음 ({DRIVE_WHY[why]})")      # 움직이지 않았으니 움직인 시각은 그대로
        return
    rb["motion_changed_at"] = iso_exact(core._later_motion(rb.get("motion_changed_at"), c.now, c.now))
    if not on:
        c.log("remote", f"방향 조작 끝 ({DRIVE_WHY[why]})")
        return
    taken = rb.get("moving_to") or (rb.get("task") or {}).get("kind")
    rb.update(moving_to=None, task=None, lead=None, wake=None, left_spot=True)
    rb.pop("redirect", None)
    c.log("remote", "방향 조작 시작" + (f" — 하던 이동({taken})을 이어받음" if taken else ""))


@core.handler("drive_report")
def h_drive_report(c: Any, p: dict) -> None:
    """Temi 화면: 조종할 수 없었다 {reason}. 누르기는 main 이 끝낸다(drive.before_broadcast) — 여기서는 기록만."""
    core._need_role(c, "drive_report", ("temi", "sim"))
    reason = p.get("reason") if p.get("reason") in DRIVE_FAULTS else "error"
    c.log("remote", f"Temi 가 방향 조작을 못 함 ({reason})")
