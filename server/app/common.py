"""reducer·rules·scoring가 함께 쓰는 작은 도우미. 모두 state(dict)를 제자리에서 고친다."""
from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Optional

from .clock import hhmm

MAX_LOG = 200
MAX_HISTORY = 8   # dialog.history (SPEC 12.4)


def finite_number(v: Any) -> bool:
    """JSON 숫자 값 확인: bool 이 아닌 int, 또는 유한한 float. 아주 큰 정수(10**400)도 float 로 바꾸지 않고 보므로
    OverflowError 가 나지 않는다 — 범위 확인은 부르는 쪽이 한다(정수와 실수 비교는 넘치지 않는다)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    return not isinstance(v, float) or math.isfinite(v)


def next_id(state: dict, prefix: str) -> str:
    state["seq"] = int(state.get("seq", 0)) + 1
    return f"{prefix}{state['seq']}"


def log(state: dict, now: datetime, kind: str, text: str) -> None:
    state["log"].append({"at": hhmm(now), "kind": kind, "text": text})
    if len(state["log"]) > MAX_LOG:
        del state["log"][: len(state["log"]) - MAX_LOG]


def notify(state: dict, now: datetime, level: str, title: str, body: str, events: list, link: Optional[str] = None) -> dict:
    """부모 앱 알림을 상태에 쌓고 notify 이벤트도 보낸다. link = 부모 앱 화면 키(누르면 그 화면으로, SPEC 10.10)."""
    item = {"id": next_id(state, "n"), "level": level, "title": title, "body": body, "at": hhmm(now)}
    ev = {"kind": "notify", "level": level, "title": title, "body": body}
    if link:
        item["link"] = link
        ev["link"] = link
    state["parent"]["notifications"].insert(0, item)
    events.append(ev)
    return item


def say(state: dict, text: str, events: list, choices: Optional[list] = None, voice: str = "child",
        listen: Optional[bool] = None, dev_hint: Optional[str] = None) -> None:
    """Temi 발화: dialog 갱신 + say 이벤트 (+ 선택지, 듣기 요청)."""
    d = state["dialog"]
    d["temi_says"] = text
    d["choices"] = choices or []
    d["dev_hint"] = dev_hint
    # 제안(응/아니) 버튼이 화면에서 사라지면 제안도 끝난 것 (SPEC 10.9): 늦게 온 '응'이 엉뚱하게 전화를 걸지 않도록
    if d.get("pending_offer") and not any(c.get("cmd") == "offer_answer" for c in (choices or [])):
        d["pending_offer"] = None
    ev: dict[str, Any] = {"kind": "say", "text": text, "voice": voice}
    if choices:
        ev["choices"] = choices
    events.append(ev)
    remember(state, "temi", text)
    if listen is not None:
        set_listen(state, listen, events)


def speak_only(state: dict, text: str, events: list, voice: str = "child") -> None:
    """화면(dialog)은 그대로 두고 말만 한다 — 대답을 기다리는 질문·버튼을 지우지 않는 짧은 명령 대답 (SPEC 12)."""
    events.append({"kind": "say", "text": text, "voice": voice})
    remember(state, "temi", text)


def remember(state: dict, who: str, text: str, at: Optional[str] = None) -> None:
    """최근 대화 기록 dialog.history 에 쌓는다 (최대 MAX_HISTORY개, SPEC 12.4)."""
    d = state.setdefault("dialog", {})
    h = d.get("history")
    if not isinstance(h, list):
        h = d["history"] = []
    h.append({"who": who, "text": text, "at": at or state.get("now")})
    if len(h) > MAX_HISTORY:
        del h[: len(h) - MAX_HISTORY]


def set_listen(state: dict, on: bool, events: list) -> None:
    if state["dialog"]["listening"] != on:
        events.append({"kind": "listen", "on": on})
    state["dialog"]["listening"] = on


def effect(events: list, name: str, points: int, label: str) -> None:
    events.append({"kind": "effect", "name": name, "points": points, "label": label})


def robot(robot_actions: list, action: str, **kw: Any) -> None:
    robot_actions.append({"action": action, **kw})


def choice(id_: str, label: str, cmd: Optional[str] = None, payload: Optional[dict] = None) -> dict:
    """화면이 그대로 보낼 수 있도록 cmd/payload를 함께 넣은 선택지."""
    c: dict[str, Any] = {"id": id_, "label": label}
    if cmd:
        c["cmd"] = cmd
        c["payload"] = payload or {}
    return c


def quest_by_id(state: dict, quest_id: Optional[str]) -> Optional[dict]:
    for q in state["quests"]:
        if q["id"] == quest_id:
            return q
    return None


def active_quest(state: dict) -> Optional[dict]:
    return quest_by_id(state, state.get("active_quest_id"))


def toy_by_id(state: dict, toy_id: str) -> Optional[dict]:
    for t in state["toys"]:
        if t["id"] == toy_id:
            return t
    return None


def toy_by_uid(state: dict, uid: str) -> Optional[dict]:
    uid = (uid or "").upper()
    for t in state["toys"]:
        if t["tag_uid"].upper() == uid:
            return t
    return None


def sorted_quests(state: dict) -> list[dict]:
    return sorted(state["quests"], key=lambda q: q.get("order", 99))


def pending_quests(state: dict) -> list[dict]:
    return [q for q in sorted_quests(state) if q["status"] in ("pending", "hold")]


def set_order(state: dict, order: list[str]) -> None:
    """order에 있는 퀘스트를 앞으로, 나머지는 기존 순서대로 뒤에."""
    rank = {qid: i for i, qid in enumerate(order)}
    rest = [q for q in sorted_quests(state) if q["id"] not in rank]
    i = 1
    for qid in order:
        q = quest_by_id(state, qid)
        if q:
            q["order"] = i
            i += 1
    for q in rest:
        q["order"] = i
        i += 1
