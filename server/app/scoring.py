"""점수·보너스 (SPEC 4.2). 감점은 없다. 잠정 점수와 확정 점수를 구분한다."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from .clock import combine_today, hhmm
from .common import active_quest, log

TOY_POINTS = 10
QUIZ_POINTS = 10


def provisional_points(state: dict) -> int:
    """진행 중인 퀘스트의 아직 확정되지 않은 점수."""
    q = active_quest(state)
    if not q or q["status"] != "active":
        return 0
    rules = state["score"]["bonus_rules"]
    if q["type"] == "toy_rescue":
        return sum(TOY_POINTS for t in state["toys"] if t["id"] in q.get("toy_ids", []) and t["status"] == "rescued")
    if q["type"] == "reading_quiz":
        quiz = state["quiz"]
        pts = quiz["correct"] * QUIZ_POINTS
        pts += _no_hint_bonus(quiz, rules)
        return pts
    return 0


def _no_hint_bonus(quiz: dict, rules: dict) -> int:
    per = int(rules.get("no_hint_correct", 0) or 0)
    if per <= 0:
        return 0
    # 정답을 맞힌 문제(= idx 이전 문제) 중 힌트를 안 쓴 문제
    n = 0
    # idx는 정답일 때만 앞으로 가므로 idx 이전 문제는 모두 정답이다
    for i in range(min(quiz["idx"], len(quiz["questions"]))):
        if not quiz["hint_used"][i] and quiz["wrong_count"][i] == 0:
            n += 1
    return per * n


def recompute_today(state: dict) -> None:
    state["score"]["today"] = state["score"]["confirmed"] + provisional_points(state)


def finalize_quest(state: dict, quest: dict, status: str, now: datetime, reason: Optional[str] = None, full: bool = False) -> list[dict]:
    """퀘스트를 done/partial/hold로 닫고 점수를 확정한다. 돌려주는 값은 추가된 보너스 목록.
    full=True: 진행 기록과 상관없이 퀘스트 기본 점수 전부(부모가 진행 중이 아닌 퀘스트를 '완료로 인정'할 때 —
    퀴즈·구조대 진행 상태는 다른 퀘스트와 함께 쓰므로 그걸로 계산하면 남의 점수가 섞인다)."""
    rules = state["score"]["bonus_rules"]
    bonuses: list[dict] = []
    # 이미 확정됐던 점수(done/partial 뒤 부모 재확정 등)는 빼고 새 총점을 더한다 → 두 번 더해지지 않는다
    prev = int(quest.get("points_earned") or 0)
    if prev:
        state["score"]["bonus_log"] = [b for b in state["score"]["bonus_log"] if b.get("quest_id") != quest["id"]]
    base = 0
    if full:
        base = int(quest.get("points") or 0)
    elif quest["type"] == "toy_rescue":
        base = sum(TOY_POINTS for t in state["toys"] if t["id"] in quest.get("toy_ids", []) and t["status"] == "rescued")
    elif quest["type"] == "pack":
        base = int(quest.get("points") or 10) if status == "done" else 0
    elif quest["type"] == "reading_quiz":
        base = state["quiz"]["correct"] * QUIZ_POINTS
        if status == "done" and state.get("active_quest_id") == quest["id"]:
            nh = _no_hint_bonus(state["quiz"], rules)
            if nh:
                bonuses.append({"kind": "no_hint_correct", "points": nh, "at": hhmm(now)})

    if status == "done":
        if quest.get("self_started") and int(rules.get("self_start", 0) or 0) > 0:
            bonuses.append({"kind": "self_start", "points": int(rules["self_start"]), "at": hhmm(now)})
        if quest.get("deadline") and int(rules.get("before_deadline", 0) or 0) > 0:
            try:
                if now <= combine_today(quest["deadline"], now):
                    bonuses.append({"kind": "before_deadline", "points": int(rules["before_deadline"]), "at": hhmm(now)})
            except Exception:
                pass
        if state["score"].get("combo_ready") and int(rules.get("combo", 0) or 0) > 0:
            bonuses.append({"kind": "combo", "points": int(rules["combo"]), "at": hhmm(now)})
        state["score"]["combo_ready"] = True  # 다음 퀘스트도 쉬지 않고 끝내면 콤보

    for b in bonuses:
        b["quest_id"] = quest["id"]
    total = base + sum(b["points"] for b in bonuses)
    quest["points_earned"] = total
    quest["status"] = status
    quest["finished_at"] = hhmm(now)
    if reason:
        quest["partial_reason"] = reason
    state["score"]["bonus_log"].extend(bonuses)
    state["score"]["confirmed"] += total - prev
    if state.get("active_quest_id") == quest["id"]:
        state["active_quest_id"] = None
    recompute_today(state)
    log(state, now, "quest_" + status, f"{quest['title']} {status} · {total}점" + (f" ({reason})" if reason else ""))
    return bonuses


def unfinalize_quest(state: dict, quest: dict) -> int:
    """확정됐던 점수를 되돌린다(부모가 보류로 바꿀 때). 감점이 아니라 '미확정'. 되돌린 점수를 돌려준다."""
    prev = int(quest.get("points_earned") or 0)
    if not prev:
        return 0
    state["score"]["confirmed"] = max(0, state["score"]["confirmed"] - prev)
    state["score"]["bonus_log"] = [b for b in state["score"]["bonus_log"] if b.get("quest_id") != quest["id"]]
    quest["points_earned"] = 0
    quest["finished_at"] = None
    quest["partial_reason"] = None
    recompute_today(state)
    return prev


def break_taken(state: dict) -> None:
    """쉬는 시간을 가지면 콤보가 끊긴다."""
    state["score"]["combo_ready"] = False
