"""안전 규칙 3종 (SPEC 4.8) — LLM을 쓰지 않는다.
주방 안전문 / 때림(10분 창 집계) / 안전 단어(60초 내 2회, 사람 감지 조건은 감지기가 켜져 있을 때만 — SPEC 16.3).
각 함수는 state를 제자리에서 고치고 (events, robot_actions)를 채운다.
"""
from __future__ import annotations

import logging
import math
import os
import re
from datetime import datetime, timedelta
from typing import NamedTuple, Optional

from . import wording
from .clock import combine_today, hhmmss, iso, parse_iso
from .common import active_quest, choice, log, notify, robot, say, set_listen

logger = logging.getLogger("temiquest.rules")

IMPACT_WINDOW_SEC = 600
IMPACT_REPEAT_COUNT = 3   # 10분 안에 이만큼(기준을 넘은 충격만) → 안전 모드
# 충격 기준 g 기본값. env 같은 이름으로 바꾼다 — 센서·붙인 곳마다 같은 충격의 g 가 달라서 (2026-11-24 Nano 33 IoT).
# 2026-12-18 현장: 이동 중 4.19·2.53g 로 가던 이동이 멈추고, 시킨 움직임이 없을 때도 3.26·2.64g 로 안전 모드·자동 통화가
# 잘못 켜졌다 → 기준을 올리고 움직이는 중·직후는 따로 본다. 값은 현장 보정 전 (SPEC 4.8).
# 보드(Nano 33 IoT)는 |a| − 1g 가 1.2g 를 넘을 때만 보내므로 실제 보고는 늘 2.2g 이상이다 → 서 있을 때 최소는 그보다 높아야 뜻이 있다.
IMPACT_MIN_G = 3.5              # 서 있을 때 이보다 작으면 기록만 (작은 흔들림 — 12-18 서 있을 때 2.64·3.26g 오작동)
IMPACT_BIG_G = 6.0              # 서 있을 때 이 이상이면 바로 안전 모드 + 자동 통화 (2.5 → 6.0)
IMPACT_MOVING_MIN_G = 6.0       # 움직이는 중·직후의 최소 기준
IMPACT_MOVING_BIG_G = 9.0       # 움직이는 중·직후의 '큰 충격'
# 움직임이 바뀐(출발·멈춤·도착·취소) 뒤 이만큼은 움직이는 중으로 본다. 보드는 보내기에 실패하면 3초마다 다시 보내고
# 보고에 일어난 시각이 없다 → 한 번 다시 보낸 보고(흔들림 + 약 3~5초)까지 덮게 6초.
IMPACT_MOTION_GRACE_SEC = 6.0
SAFETY_WORD_WINDOW_SEC = 60
SAFETY_MODE_COOLDOWN_SEC = 120
EMERGENCY_CONNECT_TIMEOUT_SEC = 30
SAFETY_WORD_PROMPT_SEC = 20   # 1회째 뒤 화면 띠·듣기를 이만큼 (SPEC 16.3)
SAFETY_WORDS = ("살려주세요", "살려줘", "살려줘요", "살려 주세요", "살려 줘", "살려 줘요")
# 안전 overlay 우선순위 (높을수록 우선). 일반 overlay(refusal/call/remote)는 0.
SAFETY_OVERLAYS = ("emergency", "danger_door", "safety_hold")
OVERLAY_PRIORITY = {"emergency": 3, "danger_door": 2, "safety_hold": 1}
# 안전 overlay가 떠 있는 동안 거부하는 진행 cmd (SPEC 4.8: 모든 퀘스트 일시정지)
PROGRESS_CMDS = frozenset({
    "set_mood", "answer_suggestion", "choose_quest", "start_quest", "refuse", "refusal_reason", "break_done",
    "continue_quest", "finish_partial", "observe_result", "give_up_toy", "keep_looking", "request_hint", "quiz_answer", "reread_request", "reread_done",
    "book_cover", "present_book", "choose_book", "reading_done", "cover_book", "cover_skip", "cover_retry",
    "supplies_choose", "supplies_done_talking", "supplies_photo", "supplies_text", "supply_answer", "supplies_next",
    "pack_done", "refusal_pick", "refusal_tiny",
})
# 주방 안전문 반복 안내 (SPEC 13.2). 기준 = 관찰 위치 도착(도착 보고가 없으면 문 열림) 뒤 초.
DANGER_REMIND_AT = (10, 20, 30, 60, 90, 120)   # 10·20·30초, 그 뒤 30초마다 최대 2분
DANGER_NOTIFY_SEC = 30                        # 부모에게 "아직 열려 있어요" 알림
DANGER_MAX_SEC = 120                          # 2분이 지나면 더 말하지 않는다 (화면은 유지)
DANGER_LATE_SEC = 5                           # tick 지연 여유: 2분 + 5초 안에 밀린 안내는 한 번 말한다
DANGER_DOOR_ASK_SEC = 15                      # '나왔어' 뒤 이만큼 지나도 문이 열려 있으면 한 번 "닫아 줄래?"
DANGER_CLOSE_GRACE_SEC = 2                    # 문이 닫힌 채 이만큼 있어야 해제 (튕김·여닫기 반복에 로봇이 오가지 않게, SPEC 13.3)
# 데리고 돌아가지 않는 자리 (SPEC 13.1). 현관·테스트 위치도 뺀다 — 귀가 맞이로 현관에 가던 중 문이 열리면 닫힌 뒤
# "이제 나 따라와! 현관으로 가자."라고 했다 (2026-12-18 사용자 결정, SPEC 13.x 주방 뒤 현관으로 안 감)
DANGER_NO_RETURN = ("here", "kitchen_watch", "home_base", "entrance", "test_spot")
DANGER_ARRIVE_LINE = "나 여기 있어. 내 쪽으로 나와 줘! 나오면 '나왔어'라고 말해 줘."
DANGER_OUT_LINE = "고마워! 이제 문도 꼭 닫아 줄래?"
DANGER_DOOR_LINE = "문이 아직 열려 있어. 닫아 줄래?"
DANGER_CLOSED_LINE = "잘했어! 나와 줘서 고마워."
# '나왔어' 말 (공백을 지우고 비교). 부정('안 나왔어'·'못 나가'·'아직')이 섞이면 나온 걸로 보지 않는다.
DANGER_OUT_WORDS = ("나왔", "나갔", "밖이야", "밖에있", "밖에왔", "여기있어", "여기있다")
DANGER_NOT_OUT_WORDS = ("안나", "못나", "아직")


def _parse_hms(s: str, now: datetime) -> Optional[datetime]:
    try:
        return combine_today(s, now)
    except Exception:
        return None


def impacts_in_window(impacts: list[str], now: datetime, window_sec: int = IMPACT_WINDOW_SEC) -> int:
    """HH:MM:SS 목록 중 now 기준 window_sec 안에 있는 개수."""
    n = 0
    for s in impacts:
        t = _parse_hms(s, now)
        if t is None:
            continue
        delta = (now - t).total_seconds()
        if 0 <= delta <= window_sec:
            n += 1
    return n


def is_safety_overlay(overlay: Optional[str]) -> bool:
    return overlay in SAFETY_OVERLAYS


def safety_overlay_for(state: dict) -> Optional[str]:
    """안전 플래그만 보고 지금 떠 있어야 할 안전 overlay를 고른다 (emergency > danger_door > safety_hold)."""
    s = state["safety"]
    if s["emergency"]["active"]:
        return "emergency"
    if s["door_kitchen_open"] or (s.get("danger") or {}).get("closed_at"):   # 닫힌 뒤 확인 중(SPEC 13.3)도 위험 상황
        return "danger_door"
    if s["safety_mode"] or s.get("impact_stage") == 1:
        return "safety_hold"
    return None


def _pause_quests(state: dict, overlay: str) -> None:
    """위험 상황: 현재 phase를 기억하고 overlay를 올린다. 더 높은 안전 overlay가 떠 있으면 덮지 않는다."""
    cur = state["overlay"]
    if OVERLAY_PRIORITY.get(cur, 0) > OVERLAY_PRIORITY.get(overlay, 0):
        state["dialog"]["listening"] = False
        return
    if cur != overlay:
        state["safety"]["resume_phase"] = state["phase"]
    state["overlay"] = overlay
    state["dialog"]["listening"] = False


def _resume_quests(state: dict, overlay: str) -> bool:
    """자기 overlay일 때만 내린다. 내린 뒤 남아 있는 안전 플래그가 있으면 그 overlay를 복원한다."""
    if state["overlay"] != overlay:
        return False
    state["overlay"] = None
    state["safety"]["resume_phase"] = None
    restore_safety_overlay(state)
    return True


def restore_safety_overlay(state: dict, events: Optional[list] = None) -> Optional[str]:
    """안전 플래그(door_kitchen_open · emergency.active · safety_mode · impact_stage)가 남아 있는데
    overlay가 비어 있거나 낮은 우선순위면 해당 안전 overlay를 다시 올린다. 복원한 overlay를 돌려준다."""
    want = safety_overlay_for(state)
    if want is None:
        if state["phase"] == "break" and state["overlay"] is None:
            state["overlay"] = "refusal"  # 쉬는 시간(⑦) 화면 유지
        return None
    if OVERLAY_PRIORITY.get(state["overlay"], 0) >= OVERLAY_PRIORITY[want]:
        return None
    state["overlay"] = want
    state["dialog"]["listening"] = False
    if events is not None and want == "safety_hold" and state["safety"].get("impact_stage") == 1:
        say(state, "아야… 혹시 화났어?", events, choices=IMPACT_CHOICES)
    return want


def visitor_alert_open(state: dict) -> bool:
    """현관 확인이 경계 중이고 아직 부모가 풀지 않았나 (SPEC 25)."""
    return (state["safety"].get("visitor") or {}).get("step") == "alert"


def start_auto_call(state: dict, now: datetime, events: list) -> None:
    """안전 상황의 자동 통화(엄마 1명, 순서 없음). 아이가 걸어 둔 통화가 울리거나 연결돼 있으면 그대로 둔다.
    영상 메시지를 녹화하던 중이면 녹화는 버린다(자동 통화가 끝나며 메시지가 보내지지 않도록)."""
    if state["safety"]["emergency"]["active"]:
        return
    c = state["call"]
    if c["status"] in ("ringing", "connected"):
        return
    if c.get("recording"):
        log(state, now, "message", "안전 상황으로 영상 메시지 녹화 중단")
    c.update({"status": "ringing", "with": "엄마", "started_at": iso(now), "auto": True, "by": "auto", "outcome": None,
              "chain": ["엄마"], "chain_idx": 0, "chain_log": [], "recording": None})
    events.append({"kind": "call", "status": "ringing", "auto": True, "with": "엄마"})


def end_calls_for_emergency(state: dict, events: list) -> None:
    """안전 단어 긴급 연결이 시작되면 부모 통화(자동 포함)는 끝낸다 — 112 통화 위에 다른 말이 끼지 않게."""
    c = state["call"]
    if c["status"] in ("ringing", "connected", "message"):
        c.update({"status": "ended", "auto": False, "recording": None})
        events.append({"kind": "call", "status": "ended"})
    if state.get("overlay") == "call":
        state["overlay"] = None


# ---------- 1) 주방 안전문 ----------
def _danger_return_to(state: dict) -> str:
    """문이 열릴 때 아이를 데리고 돌아갈 자리 (SPEC 13.1). here·kitchen_watch·home_base(충전대)·entrance(현관)·test_spot 은
    빼고 다음 후보로, 없으면 거실 (현관은 아이가 머무는 곳이 아니다 — 2026-12-18 사용자 결정).
    - 앞장서 돌아가던 중이면 그 목적지.
    - 서버가 보낸 이동(독서 구역·바구니 안내 등) 중이면 가던 곳 — 서 있던 자리보다 하던 일의 자리라서. 현관 맞이 이동이면
      현관은 빼고 서 있던 자리(그것도 현관·충전대면 거실).
    - 아이가 말로 시킨 이동(go·go_and_back·route) 중이면 출발한 자리(task.origin, 없으면 location) — 심부름 목적지(현관 등)·순찰 지점으로
      데려가지 않는다. 그래서 origin 이 없을 때(출발 때 이동 중이었거나 자리를 떴음)·충전대일 때 location 이 그 이동의 목적지·순찰 지점
      (순찰은 도착마다 location 이 지난 곳으로 바뀐다)이면 그것도 쓰지 않고 거실로.
    - 엄마 원격 조종의 목적지도 쓰지 않는다(서 있던 자리)."""
    rb = state["robot"]
    lead = rb.get("lead") or {}
    task = rb.get("task") or {}
    child_move = task.get("kind") in ("go", "go_and_back", "route")
    server_move = None if child_move or rb.get("remote_connected") else rb.get("moving_to")
    errand = set(task.get("stops") or []) | {task.get("to")} if child_move else set()
    here = rb.get("location")
    for loc in (lead.get("to"), server_move, task.get("origin") if child_move else None, None if here in errand else here):
        if loc and loc not in DANGER_NO_RETURN:
            return loc
    return "living"


def _secs(at: Optional[str], now: datetime) -> float:
    try:
        return (now - parse_iso(at)).total_seconds()
    except Exception:
        return 0.0


def kitchen_door(state: dict, is_open: bool, now: datetime, events: list, robot_actions: list) -> None:
    s = state["safety"]
    rb = state["robot"]
    was_open = s["door_kitchen_open"]
    s["door_kitchen_open"] = bool(is_open)
    d = s.get("danger")
    if is_open and not was_open:
        if d and d.get("closed_at"):
            # 닫힌 지 DANGER_CLOSE_GRACE_SEC 안에 다시 열렸다(문 튕김·여닫기 반복) → 같은 위험 상황을 이어 간다 (SPEC 13.3):
            # 이동·말·부모 알림·자동 통화를 다시 하지 않고, 걸린 시간·반복 안내·30초 알림도 처음부터 다시 세지 않는다.
            d["closed_at"] = None
            log(state, now, "danger_door", f"주방 안전문 다시 열림 ({int(_secs(d['started_at'], now))}초) — 닫힌 지 "
                                           f"{DANGER_CLOSE_GRACE_SEC}초 안이라 같은 상황으로 이어 가요")
            return
        moved = not s["emergency"]["active"]   # 긴급 중에는 아이 곁을 지킨다 (SPEC 4.8)
        s["danger"] = {"started_at": iso(now), "arrived_at": None, "reminders": 0, "last_at": None, "out_at": None,
                       "return_to": _danger_return_to(state), "moved": moved, "parent_notified": False, "door_asked": False,
                       "closed_at": None}
        rb["lead"] = None
        _pause_quests(state, "danger_door")
        if moved:
            rb["moving_to"] = "kitchen_watch"
            robot(robot_actions, "goto", location="kitchen_watch")
        say(state, f"{wording.vocative(state['child']['name'])}, 거기는 위험해! 이쪽으로 와 줘.", events, voice="child",
            dev_hint="sim에서 주방 문을 닫으면 해제돼요")
        notify(state, now, "danger", "주방 안전문 열림", f"{state['child']['name']}가 주방 안전문을 열었어요. Temi가 이동 중이에요.", events)
        log(state, now, "danger_door", "주방 안전문 열림 → 퀘스트 일시정지, 제2보호자(" + state["parent"]["second_guardian"] + ") 알림")
        # 부모에게 자동 통화 시도
        start_auto_call(state, now, events)
    elif not is_open and was_open:
        if d:
            # 바로 풀지 않는다: DANGER_CLOSE_GRACE_SEC 동안 닫혀 있으면 tick 이 해제한다 (finish_kitchen_close, SPEC 13.3)
            d["closed_at"] = iso(now)
            log(state, now, "danger_door", f"주방 안전문 닫힘 ({int(_secs(d['started_at'], now))}초) — "
                                           f"{DANGER_CLOSE_GRACE_SEC}초 동안 닫혀 있으면 해제")
            return
        _close_kitchen(state, None, now, events)


def finish_kitchen_close(state: dict, now: datetime, events: list) -> bool:
    """닫힌 채 DANGER_CLOSE_GRACE_SEC 가 지났으면 위험 상황을 끝낸다 (SPEC 13.3). 1초 tick 마다 불린다. 끝냈으면 True."""
    s = state["safety"]
    d = s.get("danger")
    if not d or not d.get("closed_at") or s["door_kitchen_open"]:
        return False
    if _secs(d["closed_at"], now) < DANGER_CLOSE_GRACE_SEC:
        return False
    _close_kitchen(state, d, now, events)
    return True


def _close_kitchen(state: dict, d: Optional[dict], now: datetime, events: list) -> None:
    """주방 안전문 위험 상황 해제: 칭찬 + 부모 알림(success) + 앞장서 데리고 나오기 준비 (SPEC 13.3)."""
    s = state["safety"]
    rb = state["robot"]
    s["danger"] = None
    try:
        closed = parse_iso(d["closed_at"]) if d and d.get("closed_at") else now
    except Exception:
        closed = now
    secs = int(_secs(d.get("started_at"), closed)) if d else None   # 걸린 시간은 실제로 닫힌 때까지
    log(state, now, "danger_door", "주방 안전문 닫힘 확인" + (f" ({secs}초)" if secs is not None else ""))
    if state["call"].get("auto") and state["call"]["status"] == "ringing" and not visitor_alert_open(state):   # 현관 경계의 통화면 그대로
        state["call"]["status"] = "ended"
        state["call"]["auto"] = False
        events.append({"kind": "call", "status": "ended"})
    if d:
        notify(state, now, "success", "주방 안전문 닫힘", f"주방 안전문이 닫혔어요 ({secs}초)", events)
    if state["overlay"] == "danger_door":
        state["overlay"] = None
        state["safety"]["resume_phase"] = None
        rb["moving_to"] = None
        if d and d.get("moved"):
            # 앞장서 데리고 나오기 (SPEC 13.3). 실제 이동은 overlay 가 모두 내려간 뒤 state._resume_after_safety 가 정한다:
            # 장난감 구조대 바구니 복귀가 실제로 움직이면 그걸로 대신하고, 그 밖에는 return_to 로 앞장선다.
            rb["lead"] = {"to": d.get("return_to") or "living", "step": "pending", "at": iso(now),
                          "en_route": not d.get("arrived_at")}
        if restore_safety_overlay(state, events) is None:
            say(state, DANGER_CLOSED_LINE, events)


def is_danger_out(text: str) -> bool:
    """아이가 '나왔어'라고 했나 (SPEC 13.2, 규칙만)."""
    t = re.sub(r"\s+", "", text or "")
    return any(w in t for w in DANGER_OUT_WORDS) and not any(w in t for w in DANGER_NOT_OUT_WORDS)


def danger_quiet(state: dict) -> bool:
    """반복 안내·도착 말을 하지 않을 때: 긴급(안 함)·다른 안전 overlay·안전 모드(미룸) (SPEC 13.2)."""
    s = state["safety"]
    return bool(s["emergency"]["active"] or state["overlay"] != "danger_door" or s.get("safety_mode"))


def _danger_listen(state: dict) -> bool:
    return not state["robot"].get("moving_to")   # 실기기는 이동 중 듣기가 이동을 취소한다 (SPEC 12)


def danger_arrived(state: dict, now: datetime, events: list) -> bool:
    """kitchen_watch 도착 (SPEC 13.2). 위험 상황이었으면 True."""
    s = state["safety"]
    d = s.get("danger")
    if not d:   # 위험 상황(열림 또는 닫힘 확인 중)이 아니다
        return False
    if d.get("arrived_at"):
        return True
    d["arrived_at"] = iso(now)
    log(state, now, "danger_door", f"주방 관찰 위치 도착 ({int(_secs(d['started_at'], now))}초)")
    if s["door_kitchen_open"] and not danger_quiet(state) and not d.get("out_at"):   # 닫힘 확인 중이면 말하지 않는다
        d["last_at"] = iso(now)
        say(state, DANGER_ARRIVE_LINE, events, listen=True)
    return True


def danger_out(state: dict, now: datetime, events: list, via: str = "button") -> bool:
    """아이가 '나왔어' (말 또는 화면 버튼 danger_out, SPEC 13.2). 받아들였으면 True."""
    s = state["safety"]
    d = s.get("danger")
    if not d or not s["door_kitchen_open"]:
        log(state, now, "danger_door", "'나왔어' 무시: 주방 안전문이 열려 있지 않아요")
        return False
    if d.get("out_at"):
        log(state, now, "danger_door", "'나왔어' 다시 — 이미 나왔다고 했어요")
        return False
    d["out_at"] = iso(now)
    log(state, now, "danger_door", f"아이가 '나왔어' ({'말' if via == 'voice' else '버튼'}, {int(_secs(d['started_at'], now))}초)")
    if not s["emergency"]["active"]:
        d["last_at"] = iso(now)
        say(state, DANGER_OUT_LINE, events, listen=_danger_listen(state))
    return True


def _danger_line(state: dict, idx: int) -> str:
    name = wording.vocative(state["child"]["name"])
    lines = (f"{name}, 주방에서 나와 줘! 칼이랑 불은 위험해.", "얼른 나와 줘. 내가 여기서 기다릴게.",
             "엄마한테도 알렸어. 지금 바로 나와 줘!")
    return lines[idx] if idx < len(lines) else f"{name}, 나와 줘!"


def tick_danger(state: dict, now: datetime, events: list) -> None:
    """주방 안전문이 열려 있는 동안의 반복 안내 (SPEC 13.2). 1초 tick 마다 불린다. 한 tick 에 말은 최대 한 번."""
    s = state["safety"]
    d = s.get("danger")
    if not d or not s["door_kitchen_open"]:
        return
    el = _secs(d.get("arrived_at") or d["started_at"], now)
    notified_now = False
    if not d.get("parent_notified") and el >= DANGER_NOTIFY_SEC and not s["emergency"]["active"]:
        # 부모 알림은 안전 모드(말 미룸)와 상관없이 보낸다. 긴급 중에는 부모 앱에 남기지 않는다 (SPEC 4.8)
        d["parent_notified"] = notified_now = True
        name = state["child"]["name"]
        body = f"아직 주방 안전문이 열려 있어요 ({int(_secs(d['started_at'], now))}초)"
        if d.get("out_at"):
            body += f" · {wording.topic(name)} 나왔다고 했어요"
        notify(state, now, "danger", "주방 안전문", body, events)
        log(state, now, "danger_door", "주방 안전문 30초 → 부모 알림")
    if danger_quiet(state) or any(e.get("kind") == "say" for e in events):
        return
    if d.get("out_at"):
        # '나왔어' 뒤에는 반복 말을 멈추고, 15초 뒤에도 열려 있으면 한 번만 문 닫기를 부탁한다
        if not d.get("door_asked") and _secs(d["out_at"], now) >= DANGER_DOOR_ASK_SEC:
            d["door_asked"] = True
            d["last_at"] = iso(now)
            log(state, now, "danger_door", "나온 뒤 15초 → 문 닫기 부탁")
            say(state, DANGER_DOOR_LINE, events, listen=_danger_listen(state))
        return
    due = sum(1 for t in DANGER_REMIND_AT if el >= t)
    if due <= int(d.get("reminders") or 0):
        return
    d["reminders"] = due
    if el > DANGER_MAX_SEC + DANGER_LATE_SEC:
        log(state, now, "danger_door", f"반복 안내 {due}회째는 2분이 지나서 말하지 않아요")
        return
    d["last_at"] = iso(now)
    log(state, now, "danger_door", f"반복 안내 {due}회 ({int(el)}초)")
    say(state, _danger_line(state, 2 if notified_now else due - 1), events, listen=_danger_listen(state))


# ---------- 2) 때림 ----------
IMPACT_CHOICES = [
    choice("upset_quest", "퀘스트가 싫어서", "impact_response", {"choice": "upset_quest"}),
    choice("playing", "장난이야", "impact_response", {"choice": "playing"}),
    choice("no", "아니야", "impact_response", {"choice": "no"}),
]


class ImpactLimits(NamedTuple):
    """충격 기준 한 벌 (SPEC 4.8). 서 있을 때(min·big)와 움직이는 중·직후(moving_min·moving_big)."""
    min_g: float
    big_g: float
    moving_min_g: float
    moving_big_g: float
    grace_sec: float


IMPACT_DEFAULTS = ImpactLimits(IMPACT_MIN_G, IMPACT_BIG_G, IMPACT_MOVING_MIN_G, IMPACT_MOVING_BIG_G, IMPACT_MOTION_GRACE_SEC)
# ImpactLimits 칸 순서와 같은 env 이름
IMPACT_ENV_NAMES = ("IMPACT_MIN_G", "IMPACT_BIG_G", "IMPACT_MOVING_MIN_G", "IMPACT_MOVING_BIG_G", "IMPACT_MOTION_GRACE_SEC")
_impact_warned: set[str] = set()   # 이미 남긴 잘못된 env 경고 — 충격마다 되풀이하지 않는다


def _warn_once(msg: str) -> None:
    if msg not in _impact_warned:
        _impact_warned.add(msg)
        logger.warning(msg)


def _env_positive(name: str, default: float) -> float:
    """env 값(양의 유한한 실수). 비어 있으면 기본값, 잘못되면 경고 한 번 남기고 기본값."""
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        v = float(raw)
    except ValueError:
        v = math.nan
    if math.isfinite(v) and v > 0:
        return v
    _warn_once(f"{name}={raw!r} 는 양수가 아니라서 기본값 {default} 를 써요")
    return default


def impact_limits() -> ImpactLimits:
    """지금 충격 기준. 부를 때마다 env 를 읽는다(.env 는 import 뒤에 읽힌다). g 기준끼리 맞지 않으면
    (움직일 때 최소 < 서 있을 때 최소, 큰 충격 < 그 최소) g 기준 넷 모두 기본값 — 직후 여유 초는 따로 본다."""
    lim = ImpactLimits(*(_env_positive(n, d) for n, d in zip(IMPACT_ENV_NAMES, IMPACT_DEFAULTS)))
    if lim.moving_min_g >= lim.min_g and lim.big_g >= lim.min_g and lim.moving_big_g >= lim.moving_min_g:
        return lim
    _warn_once(f"충격 기준이 서로 맞지 않아요 (최소 {lim.min_g}·큰 충격 {lim.big_g}·움직일 때 최소 {lim.moving_min_g}·"
               f"움직일 때 큰 충격 {lim.moving_big_g}) — g 기준은 모두 기본값을 써요")
    return IMPACT_DEFAULTS._replace(grace_sec=lim.grace_sec)


def big_impact_g() -> float:
    """서 있을 때 '큰 충격'(바로 안전 모드) 기준 g (env IMPACT_BIG_G, 검사는 impact_limits)."""
    return impact_limits().big_g


def motion_note(state: dict, now: datetime, moving: bool | str, grace_sec: float) -> Optional[str]:
    """움직이는 중·직후면 그 설명, 서 있으면 None. moving 이 글이면 그 글이 설명(예 영상통화 중). robot.motion_changed_at 은
    state.apply 가 적는다 (출발·멈춤·도착·실패 때 지금, 돌기·보기는 끝날 무렵 — 그래서 앞날일 수 있다)."""
    if moving:
        return moving if isinstance(moving, str) else "움직이는 중"
    at = state["robot"].get("motion_changed_at")
    if not at:
        return None
    try:
        since = (now - parse_iso(at)).total_seconds()
    except (TypeError, ValueError):
        logger.warning("robot.motion_changed_at 을 읽을 수 없어요: %r — 서 있는 것으로 봐요", at)
        return None
    if since < 0:
        return "도는 중"
    return f"움직임 {since:.1f}초 뒤" if since < grace_sec else None


def handle_impact(state: dict, g: float, now: datetime, events: list, robot_actions: list,
                  moving: bool | str = False) -> None:
    """충격 보고 (SPEC 4.8). moving: 지금 가는 중·따라가는 중·영상통화 중이면 참 또는 그 설명(state._impact_motion). 움직이는 중·직후에는 기준을 올려
    Temi 자신의 출발·멈춤·돌기 흔들림을 때림으로 읽지 않는다. 기준 아래는 기록만 하고 10분 창 횟수에도 넣지 않는다."""
    lim = impact_limits()
    note = motion_note(state, now, moving, lim.grace_sec)
    min_g, big_g = (lim.moving_min_g, lim.moving_big_g) if note else (lim.min_g, lim.big_g)
    where = note or "서 있음"
    g = float(g or 0)
    if g < min_g:
        log(state, now, "impact", f"작은 흔들림 무시 {g}g (기준 {min_g}g, {where})")
        return
    s = state["safety"]
    s["impacts"] = (s["impacts"] + [hhmmss(now)])[-50:]
    count = impacts_in_window(s["impacts"], now)
    big = g >= big_g
    rule = "안전 모드(큰 충격)" if big else "안전 모드(반복)" if count >= IMPACT_REPEAT_COUNT else "1단계"
    log(state, now, "impact", f"충격 감지 {g}g → {rule} (기준 {min_g}g · 큰 충격 {big_g}g, {where}, 10분 내 {count}회)")
    if big or count >= IMPACT_REPEAT_COUNT:
        _impact_safety_mode(state, g, count, big, now, events, robot_actions)
    else:
        _impact_stage1(state, count, now, events, robot_actions)


def _impact_safety_mode(state: dict, g: float, count: int, big: bool, now: datetime, events: list, robot_actions: list) -> None:
    """3회 이상·큰 충격: 안전 모드 — 정지, 퀘스트 멈춤, 부모 알림(큰 충격이면 자동 통화)."""
    s = state["safety"]
    s["impact_stage"] = 3
    s["safety_mode"] = True
    s["safety_mode_since"] = iso(now)
    _pause_quests(state, "safety_hold")
    robot(robot_actions, "stop")
    state["robot"]["moving_to"] = None  # 멈췄으니 가던 곳은 없다 (해제 뒤 서버가 다시 보낸다)
    say(state, "잠깐 멈출게. 조금 쉬었다가 다시 이야기하자.", events, dev_hint="안전 모드: 2분 뒤 자동 해제")
    notify(state, now, "danger", "안전 모드", f"충격이 반복돼서 Temi가 잠시 멈췄어요. (10분 내 {count}회, 최대 {g}g)", events)
    if big:
        start_auto_call(state, now, events)


def _impact_stage1(state: dict, count: int, now: datetime, events: list, robot_actions: list) -> None:
    """1~2회: 1단계 — 정지, 한 걸음 물러남, 이유 묻기."""
    s = state["safety"]
    s["impact_stage"] = 1
    _pause_quests(state, "safety_hold")
    robot(robot_actions, "stop")
    robot(robot_actions, "backoff")
    state["robot"]["moving_to"] = None
    say(state, "아야… 혹시 화났어?", events, choices=IMPACT_CHOICES)
    if count == 2:
        notify(state, now, "warning", "충격 감지", "Temi가 두 번 부딪혔어요. 이유를 묻고 있어요.", events)


def impact_response(state: dict, choice_id: str, now: datetime, events: list, robot_actions: list) -> None:
    s = state["safety"]
    if s["safety_mode"]:
        say(state, "조금만 더 기다려 줘. 곧 다시 이야기하자.", events)
        return
    texts = {
        "upset_quest": "퀘스트가 싫었구나. 그럼 잠깐 쉬었다가 할까?",
        "playing": "장난은 살살! 다시 해 볼까?",
        "no": "알겠어, 괜찮아. 계속해 보자.",
    }
    log(state, now, "impact", f"때림 대응 선택: {choice_id}")
    s["impact_stage"] = 0
    _resume_quests(state, "safety_hold")
    say(state, texts.get(choice_id, texts["no"]), events)


def tick_safety(state: dict, now: datetime, events: list, robot_actions: list) -> None:
    """안전 모드 쿨다운, 안전 단어 창 정리, 긴급 연결 타임아웃."""
    s = state["safety"]
    if s["safety_mode"] and s.get("safety_mode_since"):
        try:
            since = datetime.fromisoformat(s["safety_mode_since"])
            if (now - since).total_seconds() >= SAFETY_MODE_COOLDOWN_SEC:
                s["safety_mode"] = False
                s["safety_mode_since"] = None
                s["impact_stage"] = 0
                _resume_quests(state, "safety_hold")
                if not is_safety_overlay(state["overlay"]):
                    # 주방 안전문·긴급 화면이 아직 떠 있으면 "다시 같이 해 볼까?"를 하지 않는다 (위험 안내가 이어 간다, SPEC 13.2)
                    # 현관 경계 중이면 퀘스트를 하자고 하지 않는다 — 바로 이어서 "나랑 같이 있자"(state._visitor_guard)
                    say(state, "이제 괜찮아." if visitor_alert_open(state) else "이제 괜찮아. 다시 같이 해 볼까?", events)
                log(state, now, "impact", "안전 모드 해제")
        except Exception:
            pass
    # 안전 단어 1회 기록은 60초가 지나면 버린다
    s["safety_word_hits"] = [h for h in s["safety_word_hits"] if _hit_recent(h, now)]
    # 1회째 뒤 화면 띠·듣기는 20초 (SPEC 16.3). 읽을 수 없는 값도 지운다.
    until = s.get("word_prompt_until")
    if until:
        try:
            expired = now >= parse_iso(until)
        except Exception:
            expired = True
        if expired:
            s["word_prompt_until"] = None
    e = s["emergency"]
    cl = state["call"]
    real_call = (cl.get("by") == "emergency" and cl.get("status") in ("ringing", "connected")) \
        or bool(e.get("call_unconfirmed"))      # remote_call.emergency_call_live · 걸렸는지 확인 못 한 실제 통화
    if e["active"] and e["stage"] == 1 and e.get("started_at") and not real_call:
        try:
            started = datetime.fromisoformat(e["started_at"])
            if (now - started).total_seconds() >= EMERGENCY_CONNECT_TIMEOUT_SEC:
                e["stage"] = 3
                events.append({"kind": "emergency", "stage": 3})
                log(state, now, "emergency", f"112 연결 실패(30초, 모의) → 제2보호자({state['parent']['second_guardian']}) 문자 발송 (시뮬)")
                say(state, "연결이 조금 늦네. 내가 옆에 있을게. 아빠한테도 문자를 보냈어.", events)
        except Exception:
            pass


def _hit_recent(h: str, now: datetime) -> bool:
    t = _parse_hms(h, now)
    return t is not None and 0 <= (now - t).total_seconds() <= SAFETY_WORD_WINDOW_SEC


# ---------- 3) 안전 단어 ----------
def contains_safety_word(text: str, state: dict) -> bool:
    t = re.sub(r"\s+", "", text or "")
    words = list(SAFETY_WORDS)
    custom = state["parent"]["settings"].get("safety_word")
    if custom:
        words.append(custom)
    return any(re.sub(r"\s+", "", w) in t for w in words)


def handle_safety_word(state: dict, now: datetime, events: list, robot_actions: list) -> bool:
    """안전 단어가 포함된 발화를 처리한다. 긴급 상태로 들어갔으면 True."""
    s = state["safety"]
    if s["emergency"]["active"]:
        return True
    # 사람 감지 조건(TV 오작동 방지)은 감지기가 실제로 켜져 있을 때만 (SPEC 16.3): 실기기는 사람 감지가 켜지지 않아
    # 이 조건이 귀가 맞이 전의 안전 단어를 모두 버렸다. "unknown"·"off"면 센다.
    if s.get("person_sensor") == "on" and not s.get("person_present"):
        log(state, now, "safety_word", "안전 단어 감지했지만 사람 감지가 없어 무시 (TV 오작동 방지)")
        return False
    s["safety_word_hits"] = [h for h in s["safety_word_hits"] if _hit_recent(h, now)]
    s["safety_word_hits"].append(hhmmss(now))
    log(state, now, "safety_word", f"안전 단어 감지 ({len(s['safety_word_hits'])}회)")
    if len(s["safety_word_hits"]) < 2:
        # 1회: 크게 말하지 않는다(4.8). 화면 띠 + 두 번째 말을 들을 수 있게 20초 동안 듣기를 원하는 것으로 친다 (SPEC 16.3, 화면이 처리)
        s["word_prompt_until"] = iso(now + timedelta(seconds=SAFETY_WORD_PROMPT_SEC))
        state["dialog"]["dev_hint"] = "도움이 필요하면 한 번 더 말해줘"
        events.append({"kind": "safety_word_hint", "text": "도움이 필요하면 한 번 더 말해줘"})
        return False
    # 60초 내 2회 → 긴급
    s["word_prompt_until"] = None
    e = s["emergency"]
    e.update({"active": True, "stage": 1, "started_at": iso(now), "connected": False, "call_unconfirmed": False})
    end_calls_for_emergency(state, events)
    _pause_quests(state, "emergency")
    state["robot"]["remote_connected"] = False
    state["robot"]["remote_by"] = None
    state["robot"]["moving_to"] = None
    robot(robot_actions, "stop")
    events.append({"kind": "emergency", "stage": 1})
    say(state, "지금 도와줄 사람이랑 연결할게. 내가 옆에 있을게.", events, voice="neutral")
    set_listen(state, False, events)
    # 부모 앱에는 알림을 남기지 않는다 (SPEC 4.8). 로그만.
    log(state, now, "emergency", "안전 단어 2회 → 112 연결 중 (모의, 실제로 걸지 않음) · 주소·사진 1장 전송 (시뮬) · 원격 연결 차단")
    return True


def emergency_connected(state: dict, now: datetime, events: list) -> None:
    e = state["safety"]["emergency"]
    if not e["active"]:
        return
    e["stage"] = 2
    e["connected"] = True
    events.append({"kind": "emergency", "stage": 2})
    say(state, "연결됐어. 내가 옆에 있을게.", events, voice="neutral")
    log(state, now, "emergency", "112 연결됨 (모의)")


def end_emergency(state: dict, now: datetime, events: list, quiet: bool = False) -> None:
    e = state["safety"]["emergency"]
    if not e["active"]:
        return
    e.update({"active": False, "stage": 0, "connected": False, "call_unconfirmed": False})
    cl = state["call"]
    if cl.get("by") == "emergency" and cl.get("status") in ("ringing", "connected"):
        # 긴급 영상통화 기록도 끝낸다 (서버에서 끊는 API 는 없어 실제 통화는 temi 앱에서 끊는다)
        cl.update({"status": "ended", "auto": False, "recording": None})
        events.append({"kind": "call", "status": "ended"})
    state["safety"]["safety_word_hits"] = []
    state["safety"]["word_prompt_until"] = None
    q = active_quest(state)
    if q and q["status"] == "active":
        q["status"] = "hold"
        q["partial_reason"] = "긴급 상황으로 잠시 멈췄어요"
        state["active_quest_id"] = None
    state["toy_rescue"]["timer_ends_at"] = None
    state["toy_rescue"]["observation"] = None
    state["quiz"]["listening"] = False
    state["refusal"]["break_ends_at"] = None
    if state["phase"] in ("quest_running", "break"):
        state["phase"] = "quest_select"
    if state["overlay"] == "emergency":
        state["overlay"] = None
    state["safety"]["resume_phase"] = None
    restore_safety_overlay(state, events)
    if not quiet:      # quiet: 시뮬레이터 「풀기」가 한 번에 말한다 (sim_clear)
        say(state, "이제 괜찮아. 내가 옆에 있을게.", events, voice="neutral")
    log(state, now, "emergency", "통화 종료 → 퀘스트 보류")
