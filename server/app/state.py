"""상태 머신 — 순수 reducer (SPEC 4·5절).

단일 진입점:
    apply(state, role, name, payload, now) -> ApplyResult(state, events, robot_actions, llm_requests)

- state는 dict(SPEC 4절 JSON과 동일). 입력 state는 바꾸지 않고 깊은 복사본을 고쳐서 돌려준다.
- LLM이 필요한 cmd는 llm_requests에 {"fn","args","then","ctx"}를 넣어 돌려준다.
  main의 오케스트레이터가 await 한 뒤 apply(state, "llm", then, {"result","meta","ctx"}, now)를 다시 부른다(2단계).
  LLM을 기다리는 동안 dialog.thinking=True 로 표시한다.
- 안전 규칙은 rules.py, 점수는 scoring.py 에 있다.
- 바깥 서비스(날씨, SPEC 14.2)도 같은 2단계: svc_requests에 {"fn","then","ctx"}를 넣으면 main이 가져온 뒤
  apply(state, "system", then, {"data"|"error", "ctx"}, now)를 부른다. svc_ 로 시작하는 cmd는 서버 내부 전용이다.
- 공기청정기 플러그(SPEC 20.6)도 같은 2단계: svc_requests 에 {"fn": "plug"|"plug_mock", "ctx"}를 넣으면 main 이 plug.PlugService 로
  보낸 뒤 apply(state, "system", "svc_plug_result", {want, ok, on?, power_w?, error?, error_kind?, by?}, now)를 부른다.
- 충전하러 가기·Temi 배터리(SPEC 23): 외부 cmd battery(temi·sim)·send_to_charge(parent·sim), robot.battery·robot.charge_pending,
  미룬 충전은 tick 이 화면이 비면 보낸다(_charge_tick). 값 확인·대답 문장은 battery.py, 말 규칙은 charge_intents.py.
- state[PRIVATE_KEY] 는 서버 안에만 두는 값(가위바위보 Temi 의 다음 손, SPEC 19.2). main.Store 가 apply 전에 붙이고 뒤에 떼어
  따로 보관한다 — 방송·/api/state·Firebase 미러·기록에는 나가지 않는다.
"""
from __future__ import annotations

import copy
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Optional

from . import air_intents, battery, book_catalog, game, intents, picture_books, quiz_options, rules, scoring, story_books, wording
from . import climate as clim
from . import cover_fallback as cover
from . import door_visitor as dv
from . import pi_power as ups
from . import room_air as air
from . import weather as wx
from .clock import KST, combine_today, hhmm, iso, iso_exact, parse_iso
from .common import (active_quest, choice, effect, finite_number, log, next_id, notify, pending_quests, quest_by_id, remember,
                     robot, say, set_listen, set_order, sorted_quests, speak_only, toy_by_id, toy_by_uid)
from .llm import NO_WORDS, REFUSE_WORDS, YES_WORDS, _has, mentions_parent_question, mock_extract_supplies, short_answer
from .seed import (BOOK_SYNOPSIS, HERE, LOCATION_IDS, REPORT_LOCATION_IDS, SCENARIOS, SENSOR_SRC_DETECT, SENSOR_SRC_DEVICE,
                   build_state, carry_over)
from .vision import match_registered

PRIVATE_KEY = "_private"   # 서버 안에만 두는 값 (SPEC 19.2 Temi 손) — main.Store 가 상태에서 떼어 보관한다
BREAK_MIN = 5
LATER_MIN = 10            # "나중에 할래" 뒤 다시 물어볼 때까지 (SPEC 10.4)
FIVE_MIN = 5              # "5분만 해볼게"
CALL_RING_TIMEOUT_SEC = 30
NATIVE_RING_TIMEOUT_SEC = 90   # 실제 통화(Temi 텔레프레즌스)가 결과를 알리지 않을 때의 안전장치 (SPEC 15.3)
MESSAGE_MAX_SEC = 30      # 영상 메시지 최대 길이 (SPEC 10.5)
PACK_POINTS = 10
EST_MIN_DEFAULT = {"toy_rescue": 5, "reading_quiz": 10, "pack": 2}
TIMER_EXTEND_SEC = 120
TIMEOUT_LINE = "시간이 다 됐어. 여기까지 한 걸로 할까?"
MINI_LINE = "여기까지 할까, 더 할까?"
# 아이 대답을 기다리는 질문의 버튼. 이 버튼이 떠 있으면 도착 멘트·안내 이동으로 덮지 않는다 (SPEC 11.3)
QUESTION_CMDS = frozenset({"finish_partial", "continue_quest", "call_parent", "offer_answer", "keep_looking",
                           "choose_book",                    # 독서 퀴즈 책 고르기 (SPEC 4.4.2)
                           "cover_book", "cover_skip"})      # 표지 대신 책 버튼·그냥 시작 (SPEC 4.4.4)
REDIRECT_GRACE_SEC = 5    # 가던 이동을 바꾼 직후 이 안에 온 '새 위치 이동 실패'는 앞 이동의 취소 보고로 본다
FIRM_FAIL_REASONS = ("unknown_location", "timeout", "stopped", "bridge_error", "backoff_unsupported", "sim")
BOX_LABEL = {"box1": "1번 상자", "box2": "2번 상자", "box3": "3번 상자"}
MOOD_CHOICES = [choice(m, wording.MOOD_LABEL[m], "set_mood", {"mood": m}) for m in wording.MOODS]
# 귀가 맞이에서 기분 이야기로 보는 낱말 — '?' 없는 이 말은 날씨 규칙으로 보내지 않고 classify_mood 로 (2026-11-11 리뷰 보강)
MOOD_TALK_RE = re.compile(r"기분|짜증|속상|슬퍼|슬프|화나|화났|신나|신났|좋아서|나빠|나쁘|우울|행복|재밌|재미있|심심|피곤|졸려|힘들|무서")
REFUSAL_CHOICES = [
    choice("tired", "피곤해", "refusal_reason", {"reason": "tired"}),
    choice("dont_know", "뭐부터 할지 모르겠어", "refusal_reason", {"reason": "dont_know"}),
    choice("just_no", "그냥 싫어", "refusal_reason", {"reason": "just_no"}),
]


@dataclass
class ApplyResult:
    state: dict
    events: list = field(default_factory=list)
    robot_actions: list = field(default_factory=list)
    llm_requests: list = field(default_factory=list)
    svc_requests: list = field(default_factory=list)   # 바깥 서비스 요청 (날씨, SPEC 14.2)


class Ctx:
    """핸들러에 넘기는 작업 묶음 (state + 수집 중인 events/robot/llm)."""

    def __init__(self, st: dict, now: datetime, role: str):
        self.st = st
        self.now = now
        self.role = role
        self.events: list = []
        self.robot: list = []
        self.llm: list = []
        self.svc: list = []       # 바깥 서비스 요청 (날씨, SPEC 14.2) — main 이 가져온 뒤 then cmd 로 돌아온다
        self.own: list = []       # 아이 명령 실행기(SPEC 12)가 낸 로봇 동작 — 그 밖의 이동은 robot.task 를 지운다 (apply)
        self.lead: list = []      # 주방 안전문 뒤 앞장서 돌아가기(SPEC 13.3)가 낸 goto — 그 밖의 이동은 robot.lead 를 지운다 (apply)
        self.resume_push = True   # False: overlay가 내려가도 안내 이동·문제 다시 내기를 하지 않는다 (_resume_after_safety)

    def say(self, text: str, choices: Optional[list] = None, voice: str = "child", listen: Optional[bool] = None,
            dev_hint: Optional[str] = None) -> None:
        say(self.st, text, self.events, choices=choices, voice=voice, listen=listen, dev_hint=dev_hint)

    def notify(self, level: str, title: str, body: str, link: Optional[str] = None) -> dict:
        return notify(self.st, self.now, level, title, body, self.events, link=link)

    def log(self, kind: str, text: str) -> None:
        log(self.st, self.now, kind, text)

    def robot_do(self, action: str, **kw: Any) -> None:
        robot(self.robot, action, **kw)

    def task_do(self, action: str, **kw: Any) -> None:
        """아이가 말로 시킨 동작 (SPEC 12.2). robot_do 와 같지만 robot.task 를 지우지 않는다."""
        robot(self.robot, action, **kw)
        self.own.append(self.robot[-1])

    def ask_llm(self, fn: str, args: dict, then: str, ctx: Optional[dict] = None) -> None:
        self.st["dialog"]["thinking"] = True
        self.llm.append({"fn": fn, "args": args, "then": then, "ctx": ctx or {}})

    def ask_svc(self, fn: str, then: str, ctx: Optional[dict] = None, thinking: bool = False) -> None:
        """바깥 서비스 요청 (SPEC 14.2). thinking: 아이가 답을 기다린다(dialog.thinking)."""
        if thinking:
            self.st["dialog"]["thinking"] = True
        self.svc.append({"fn": fn, "then": then, "ctx": ctx or {}})

    def effect(self, name: str, points: int, label: str) -> None:
        effect(self.events, name, points, label)


Handler = Callable[[Ctx, dict], None]
HANDLERS: dict[str, Handler] = {}


def handler(*names: str):
    def deco(fn: Handler) -> Handler:
        for n in names:
            HANDLERS[n] = fn
        return fn
    return deco


# ============================================================ 공용 내부 동작
def _llm_context(st: dict) -> dict:
    guide = toy_by_id(st, (st["toy_rescue"].get("guide") or {}).get("toy_id") or "")  # 지금 안내 중인 장난감 먼저 (SPEC 11)
    first_toy = guide["name"] if guide else next((t["name"] for t in st["toys"] if t["status"] in ("waiting", "on_floor")), None)
    return {
        "child": st["child"], "mood": st["mood"], "phase": st["phase"],
        "quests": [{k: q.get(k) for k in ("id", "type", "title", "status", "order", "deadline", "points", "est_min")} for q in sorted_quests(st)],
        "score": {"today": st["score"]["today"], "goal": st["score"]["goal"]},
        "refusal_count": st["refusal"]["count"], "first_toy_name": first_toy,
        "toys": _toys_for_llm(st),
        "parent_eta": st["parent"]["eta"],
        # 웹캠에 아이가 보이는가 = 지금 Temi 앞에서 이야기하는 중 (대화 지표만, 2026-12-18 — 귀가 맞이는 현관문으로만).
        # 보이면 True, 아니면 None(모름): 카메라가 꺼졌거나 프레임이 끊겼을 수 있고 앞만 보므로 '없음'으로 단정하지 않는다
        "child_in_view": True if (st.get("camera_person") or {}).get("present") else None,
    }


def _toys_for_llm(st: dict) -> list[dict]:
    """LLM 이 장난감을 설정된 이름으로만 부르게 (SPEC 24): 이름·집 바구니·상태, 생김새(look)가 있으면 그것도."""
    return [dict({"name": t["name"], "box": _box_label(t["home_box"]), "status": t["status"]},
                 **({"look": t["look"]} if t.get("look") else {}))
            for t in st["toys"]]


def _first_toy_name(st: dict) -> str:
    """맨 앞(1번 상자) 장난감 이름 — 이름을 코드에 적지 않고 설정을 따른다 (SPEC 24)."""
    return st["toys"][0]["name"] if st.get("toys") else "장난감"


def _quest_summaries(st: dict) -> list[dict]:
    return [{"id": q["id"], "type": q["type"], "title": q["title"], "kid_title": wording.kid_title(st, q), "status": q["status"],
             "item_name": q.get("item_name"), "book_title": q.get("book_title"), "book_choices": q.get("book_choices")}
            for q in sorted_quests(st)]


def _after_quest_end(c: Ctx) -> None:
    """퀘스트가 done/partial/hold로 닫힌 뒤 다음 phase 결정."""
    st = c.st
    tr = st["toy_rescue"]
    tr["timer_ends_at"] = None
    tr["guide"] = None
    tr["help"] = None
    tr.pop("timeout_asked", None)
    for q in st["quests"]:
        if q.get("mini") and q["status"] != "active":
            q["mini"] = None
    if st["overlay"] == "refusal":  # 거절 화면(같이 골라보자·아주 조금만)이 떠 있는 채 퀘스트가 끝났으면 닫는다
        st["overlay"] = None
        st["refusal"]["mode"] = None
        st["refusal"]["resume_phase"] = None
    st["quiz"]["listening"] = False
    set_listen(st, False, c.events)
    if st["robot"]["camera_on"]:
        st["robot"]["camera_on"] = False
        c.robot_do("camera", on=False)
    scoring.recompute_today(st)
    if _should_request_reward(st):
        _mission_clear(c)
        return
    if pending_quests(st):
        st["phase"] = "quest_select"
        # 남은 퀘스트를 이름으로 제안 — 완료 말과 한 문장으로 (SPEC 16.2). 다른 화면이 떠 있으면 예전 말로.
        if not _offer_quest(c, merge=True):
            c.say("다음엔 뭐 할래? 말로 알려 줘도 되고, 카드를 눌러도 돼.", listen=True, dev_hint="카드를 눌러 다음 퀘스트를 시작해요")
    elif _reward_pending(st):
        st["phase"] = "mission_clear"
        c.say("오늘 할 일 끝! 엄마가 보상을 확인하고 있어.")
    else:
        st["phase"] = "done"
        c.say("오늘 할 일 끝! 정말 잘했어.")


def _reward_pending(st: dict) -> Optional[dict]:
    return next((a for a in st["parent"]["approvals"] if a["type"] == "reward" and a["status"] in ("pending", "later")), None)


def _should_request_reward(st: dict) -> bool:
    """목표 도달 + 아직 보상 승인 요청을 만든 적 없을 때만 (중복 요청 방지)."""
    sc = st["score"]
    if sc["today"] < sc["goal"] or sc["reward_granted"]:
        return False
    return not any(a["type"] == "reward" for a in st["parent"]["approvals"])


def _request_reward(c: Ctx) -> None:
    """보상 승인 카드·부모 알림 (4.7). 말·단계는 바꾸지 않는다 — 미션 클리어와 엄마 귀가(parent_home)가 함께 쓴다."""
    st = c.st
    sc = st["score"]
    done = [q for q in st["quests"] if q["status"] in ("done", "partial")]
    bonus_total = sum(b["points"] for b in sc["bonus_log"])
    base_detail = " + ".join(f"{q['title']} {q['points_earned']}" for q in done)
    if bonus_total:
        base_detail += f" · 보너스 +{bonus_total} 포함"
    ap = {"id": next_id(st, "a"), "type": "reward",
          "title": f"{sc['today']}점을 모았어요! {sc['reward']}을 줄까요?",
          "detail": base_detail, "status": "pending", "created_at": hhmm(c.now), "options": ["나중에", "승인하기"]}
    st["parent"]["approvals"].insert(0, ap)
    c.notify("success", "목표 달성", f"{st['child']['name']}가 {sc['today']}점을 모았어요. 보상 승인을 기다려요.")
    c.log("mission_clear", f"목표 {sc['goal']}점 달성 → 보상 승인 요청")


def _mission_clear(c: Ctx) -> None:
    st = c.st
    st["phase"] = "mission_clear"
    sc = st["score"]
    _request_reward(c)
    c.effect("clear", sc["today"], "미션 클리어!")
    rest = pending_quests(st)
    c.say(f"와, {sc['today']}점을 모았어! 엄마가 보상을 확인하고 있어." + (" 남은 퀘스트도 할 수 있어." if rest else ""),
          choices=[choice("next", "남은 퀘스트 하기", "choose_quest", {"quest_id": rest[0]["id"]})] if rest else None,
          dev_hint="부모 앱 ⑦에서 승인하면 보상 문구로 바뀌어요")


def _finish_quest(c: Ctx, quest: dict, status: str, reason: Optional[str] = None) -> None:
    bonuses = scoring.finalize_quest(c.st, quest, status, c.now, reason)
    if status == "done":
        combo = next((b for b in bonuses if b["kind"] == "combo"), None)
        if combo:
            c.effect("combo", combo["points"], "콤보!")
        c.say(f"{wording.kid_title(c.st, quest)} 완료! 정말 잘했어. +{quest['points_earned']}점")
    elif status == "partial":
        c.say(f"{wording.kid_title(c.st, quest)}는 여기까지 한 걸로 할게. 조금이라도 해서 멋져! +{quest['points_earned']}점")
    _after_quest_end(c)


def _resume_after_safety(c: Ctx) -> None:
    """화면을 덮던 overlay(안전·쉬는 시간·통화)가 내려간 뒤 퀘스트를 이어 간다 (SPEC 11.3).
    apply()가 이번 cmd에서 overlay가 닫혔을 때 부른다(엄마 원격 조종이 끝날 때도).
    - 장난감 구조대: _resume_toy. 바구니 복귀가 실제로 움직이지 않으면 기다리던 앞장서 돌아가기를 보낸다 (_settle_lead).
    - c.resume_push=False(때림 대답 '퀘스트가 싫어서'): 쉬자는 말 바로 뒤에 바구니로 가거나 문제를 다시 내지 않는다.
    - 주방 안전문이 닫힌 뒤 앞장서 돌아가기(robot.lead pending, SPEC 13.3): 그 밖에는 return_to 로 앞장선다.
      독서 퀴즈 문제는 도착한 뒤 다시 묻는다(_lead_arrived)."""
    st = c.st
    if st["overlay"] is not None:
        return
    if _visitor_holds(c):
        return       # 현관 경계가 안 풀렸다 — 퀘스트 대신 Temi 가 다시 아이 곁을 지킨다 (SPEC 25.1)
    if st["phase"] == "parent_home":
        _settle_parent_home(c)
        return
    q = active_quest(st)
    running = bool(st["phase"] == "quest_running" and q and q["status"] == "active")
    if running and q["type"] == "toy_rescue":
        n = len(c.robot)
        _resume_toy(c, q)
        _settle_lead(c, n)
        return
    led = _lead_back(c)
    if not running:
        if not led and c.resume_push:
            _say_held_suggestion(c)
        return
    if q["type"] == "reading_quiz":
        if led:
            return   # 앞장서 가는 중 — 이동 중에는 들을 수 없으니 도착해서 다시 묻는다 (_lead_arrived)
        if _hold_for_answer(c, q) or not c.resume_push:
            return
        quiz = st["quiz"]
        if quiz.get("questions") and quiz["idx"] < len(quiz["questions"]) and not quiz.get("listening") and not quiz.get("reread_requested"):
            _ask_question(c, lead="다시 해 볼까?")


def _resume_toy(c: Ctx, q: dict) -> None:
    """장난감 구조대 재개 (SPEC 11.3): 모두 구조됐는데 관찰 전이면 관찰. 대답을 기다리는 질문('여기까지 할까?')이 있으면
    이동하지 않고 그 질문을 지킨다(안전 말 등으로 화면에서 지워졌으면 다시 묻고, 그 사이 때가 된 질문은 지금 묻는다).
    측면 관찰 대기면 측면 관찰점으로, 아니면 남은 장난감 바구니 앞으로 다시 간다.
    주방 앞에서 앞장서 돌아가기를 기다리는데 바구니로 가지 않을 거면(질문 대기·'퀘스트가 싫어서') 질문보다 앞장서기가 먼저 —
    이동 중에는 들을 수 없으니 질문은 도착해서 다시 묻는다 (_lead_arrived, SPEC 13.3)."""
    st = c.st
    tr = st["toy_rescue"]
    obs = tr.get("observation")
    if tr["rescued"] >= tr["total"] > 0 and (not obs or obs.get("result") == "floor_toys"):
        _start_observation(c, "front")
        return
    if _lead_pending(st) and (not c.resume_push or _would_hold(st, q, c.now)) and _lead_back(c):
        return
    if _hold_for_answer(c, q) or not c.resume_push:
        return
    if _side_pending(st):
        _resume_side(c)
        return
    g = _set_guide(c, q, prefer=(tr.get("guide") or {}).get("toy_id"))
    moved = _goto_guide(c, g) if g else "blocked"
    if moved == "moved":
        _say_more(c, f"다시 {_toy_name(st, g)} 집으로 갈게.", listen=True)
    elif moved == "going":
        rb = st["robot"]
        lead = rb.get("lead")
        if lead and lead.get("step") == "going" and lead.get("to") == rb.get("moving_to"):
            # 쉬는 시간 중 앞장서 가던 곳이 바로 안내 바구니 → 바구니 안내가 이어받는다(도착하면 "여기가 곰돌이 집이야!")
            rb["lead"] = None
            c.log("danger_door", "앞장서 가던 곳이 안내 바구니라 바구니 안내로 이어 가요")


# ============================================================ 주방 안전문 뒤 데리고 나오기 (SPEC 13.3)
LEAD_ARRIVE_LINE = "여기서 하던 거 계속하자!"


def _lead_pending(st: dict) -> bool:
    lead = st["robot"].get("lead")
    return bool(lead and lead.get("step") == "pending")


def _would_hold(st: dict, q: dict, now: datetime) -> bool:
    """_hold_for_answer 가 이동을 막을지 — 말하지 않고 본다."""
    return bool(_question_on_screen(st) or st["dialog"].get("pending_offer") or _stop_question(st, q)
                or _mini_due(st, q, _five_min_over(q, now))
                or (q["type"] == "toy_rescue" and _timer_over(st["toy_rescue"], now)))


def _settle_lead(c: Ctx, n: int) -> None:
    """장난감 구조대 재개 뒤: 바구니 복귀·관찰 이동(goto)이 실제로 나갔으면 기다리던 앞장서기는 버린다(goto 를 두 번 보내지 않게).
    나가지 않았으면(질문 대기·안내할 바구니 없음·관찰로 끝남 등) return_to 로 앞장선다 — 주방 앞에 서 있지 않게 (SPEC 13.3)."""
    if not _lead_pending(c.st):
        return
    if any(a.get("action") == "goto" for a in c.robot[n:]):
        c.st["robot"]["lead"] = None
        c.log("danger_door", "앞장서 돌아가기 대신 바구니 안내로 이어 가요")
        return
    _lead_back(c)


def _lead_back(c: Ctx) -> bool:
    """기다리던 앞장서 돌아가기(robot.lead pending)를 보낸다. 보냈으면 True.
    장난감 구조대 진행 중에는 _resume_toy 가 바구니 복귀를 먼저 정하고, 실제로 움직이지 않을 때만 여기로 온다 (_settle_lead).
    쉬는 시간 화면은 이동을 막지 않는다(주방 앞에 5분 서 있지 않게). 다른 화면·안전 상황·원격 조종 중이면 그대로 기다린다.
    독서 퀴즈 문제를 듣던 중이면 듣기를 내려 둔다 — 이동 중에는 들을 수 없고, 도착하거나 앞장서기가 끝나면 다시 묻는다."""
    st = c.st
    rb = st["robot"]
    if not _lead_pending(st):
        return False
    lead = rb["lead"]
    screen_free = st["overlay"] is None or (st["overlay"] == "refusal" and st["phase"] == "break")
    if not screen_free or _safety_up(st) or st["robot"].get("remote_connected"):
        return False
    to = lead.get("to") if lead.get("to") in LOCATION_IDS else "living"
    _send_goto(c, to)
    c.lead.append(c.robot[-1])
    if lead.get("en_route"):
        # 관찰 위치로 가던 중에 문이 닫혔다: Temi 가 앞 이동의 취소를 새 위치 이름으로 보고할 수 있다 (h_robot_failed)
        rb["redirect"] = {"location": to, "at": iso(c.now)}
    rb["lead"] = {"to": to, "step": "going", "at": iso(c.now)}
    q = active_quest(st)
    if q and q["status"] == "active" and q["type"] == "reading_quiz" and st["quiz"].get("listening"):
        st["quiz"]["listening"] = False   # 화면이 '듣고 있어요'를 띄우지 않게 — 문제는 _lead_continue 가 다시 묻는다
    c.log("danger_door", f"앞장서 돌아가기 → {to}")
    _say_more(c, f"이제 나 따라와! {wording.toward(wording.place_word(to))} 가자.", listen=False)
    return True


def _lead_arrived(c: Ctx) -> None:
    """앞장서 돌아간 자리에 도착 → "여기서 하던 거 계속하자!" + 하던 단계의 질문을 다시 (SPEC 13.3)."""
    _lead_continue(c, LEAD_ARRIVE_LINE, "도착")


def _lead_ended(c: Ctx, why: str) -> None:
    """앞장서 돌아가기가 도착 전에 끝났다(멈춤·이동 실패) → 도착 말 없이 하던 단계의 질문을 다시 묻는다 (SPEC 13.3).
    실기기는 이동 중 듣기가 이동을 취소하므로(SPEC 12) 로봇이 서 있을 때만. 원격 조종 중이면 끝날 때 _resume_after_safety 가 잇는다."""
    if c.st["robot"].get("moving_to") or c.st["robot"].get("remote_connected"):
        c.log("danger_door", f"앞장서 돌아가기 {why} (아직 움직이는 중이라 묻지 않음)")
        return
    _lead_continue(c, "", why)


def _lead_continue(c: Ctx, line: str, why: str) -> None:
    """앞장서 돌아가기가 끝난 뒤 하던 단계의 질문을 다시 묻는다. line: 도착 말(멈춤·실패면 "")."""
    st = c.st
    if st["overlay"] is not None or _safety_up(st):
        c.log("danger_door", f"앞장서 돌아가기 {why} (다른 화면 중이라 말하지 않음)")
        return
    phase = st["phase"]
    q = active_quest(st)
    if phase in ("idle", "parent_home"):
        # 사람 감지 전(충전대 대기 등)에 문이 열렸었다·엄마가 와서 하루가 끝났다 — 이어 갈 일이 없으니 "하던 거 계속하자"를 하지 않는다
        c.log("danger_door", f"앞장서 돌아가기 {why} (하던 일이 없어 말하지 않음)")
        return
    if phase == "quest_running" and q and q["status"] == "active":
        if q["type"] == "reading_quiz":
            quiz = st["quiz"]
            if not _waiting_answer(st, q) and not _stop_question(st, q) and quiz.get("questions") \
                    and quiz["idx"] < len(quiz["questions"]) and not quiz.get("reread_requested"):
                _ask_question(c, lead=line or "다시 해 볼까?", merge=True)
                return
        if line:
            _say_more(c, line)
        _hold_for_answer(c, q)   # 대답을 기다리던 질문('여기까지 할까?' 등)은 이어서 다시 묻는다
        return
    if phase == "greeting":
        _say_more(c, f"{line} 오늘 기분은 어때?".strip(), choices=MOOD_CHOICES, listen=True)
        return
    if phase == "supplies":
        sq = _supplies_question(st)
        text = f"{line} {sq}".strip() if sq else line
        if text:
            _say_more(c, text, listen=True)
        return
    if phase == "quest_select" and pending_quests(st):
        sug = st["refusal"].get("pending_suggestion")
        if sug and sug.get("text"):
            _say_more(c, f"{line} {sug['text']}".strip(), listen=True)
        elif not _offer_quest(c, kind="short", lead=line, merge=True):   # 이름으로 제안 (SPEC 16.2)
            _say_more(c, f"{line} {wording.ask_order_line(st)}".strip(), listen=True)
        return
    if line:
        _say_more(c, line)


def _reorder_book_first(c: Ctx, reason: str) -> None:
    """쉬운 퀘스트(독서) 먼저. 실제로 바뀌었을 때만 reason_changed 기록."""
    st = c.st
    pend = pending_quests(st)
    if not pend:
        return
    books = [q["id"] for q in pend if q["type"] == "reading_quiz"]
    if not books or pend[0]["id"] == books[0]:
        return
    set_order(st, books)
    quest_by_id(st, books[0])["reason_changed"] = reason
    c.log("reorder", reason)


# ============================================================ 귀가 맞이·순서
@handler("child_detected")
def h_child_detected(c: Ctx, p: dict) -> None:
    """손으로 시작하는 귀가 맞이 (시뮬레이터 「child_detected 직접 보내기」 = role sim, Temi 화면 개발 막대).
    Temi 화면은 브리지 person 이벤트(present:true)에도 이 cmd 를 보낸다(web/temi/app.js) — 감지기가 켜졌다고 기기가 알린 뒤
    (person_sensor "on", device) role temi 로 온 것은 Temi 사람 감지로 보고 아이가 앞에 있다는 것만 적는다
    (2026-12-18 사용자 결정: 얼굴·사람 감지는 대화 지표, 귀가 맞이는 현관문으로만 — h_door)."""
    s = c.st["safety"]
    if c.role == "temi" and s.get("person_sensor") == "on" and s.get("person_sensor_src") == SENSOR_SRC_DEVICE:
        s["person_present"] = True
        c.log("person", "Temi 사람 감지 (귀가 맞이는 현관문으로만)")
        return
    _start_arrival(c)


def _keep_charge_for_later(c: Ctx, why: str = "귀가 맞이로") -> None:
    """충전하러 가던 길(task charge)을 귀가 맞이·현관 확인 이동이 끊는다 → 미룬 충전으로 남겨 화면이 비면 다시 간다 (SPEC 23.2·23.5).
    남기지 않으면 자동 복귀 표시(battery.auto_at)가 남아 배터리가 더 내려가도 다시 가지 않는다."""
    rb = c.st["robot"]
    t = rb.get("task") or {}
    if not t.get("charge") or rb.get("charge_pending"):
        return
    rb["charge_pending"] = {"by": t.get("by") or "auto", "at": iso(c.now)}
    c.log("charge", f"{why} 충전하러 가기를 미룸 (화면이 비면 다시 감)")


def _start_arrival(c: Ctx) -> None:
    """귀가 맞이: greeting·입구로 가기·부모 알림 「도착」 (현관문 h_door·미뤄 둔 귀가 맞이 _arrival_tick·손으로 child_detected)."""
    st = c.st
    st["safety"]["person_present"] = True
    st["safety"]["arrival_pending_at"] = None     # 미뤄 둔 귀가 맞이는 이것으로 끝 (두 번 인사하지 않게)
    if st["phase"] != "idle":
        c.log("person", "사람 감지 (이미 진행 중)")
        return
    _keep_charge_for_later(c)
    st["phase"] = "greeting"
    st["safety"]["arrived_at"] = iso(c.now)       # 60초 안에 문이 다시 열리면 같은 귀가로 (현관 확인 안 함, dv.ARRIVAL_GRACE_SEC)
    name = st["child"]["name"]
    c.robot_do("goto", location="entrance")
    st["robot"]["moving_to"] = "entrance"
    c.say(f"어서 와, {name}야! 오늘 기분은 어때?", choices=MOOD_CHOICES, listen=True, dev_hint="기분 버튼 또는 말로 답해요")
    n = len(pending_quests(st))
    c.log("arrival", f"{name}가 집에 왔어요")
    c.notify("info", "도착", f"{name}가 집에 왔어요 {hhmm(c.now)} · 오늘 퀘스트 {n}개, 목표 {st['score']['goal']}점")


@handler("set_mood")
def h_set_mood(c: Ctx, p: dict) -> None:
    st = c.st
    mood = p.get("mood")
    if mood not in wording.MOODS:
        raise ValueError("mood must be " + "|".join(wording.MOODS))
    if st["phase"] not in ("greeting", "quest_select", "supplies"):
        raise ValueError("set_mood는 greeting 단계에서만")
    st["mood"] = mood
    set_listen(st, False, c.events)
    name = st["child"]["name"]
    c.log("mood", f"기분: {wording.MOOD_LABEL[mood]}")
    if mood == "hungry":
        c.notify("info", "기분", f"{name}가 배고프대요. 간식을 먹고 시작하라고 했어요.")
    elif mood == "upset":
        c.notify("warning", "기분", f"{name}가 오늘 속상하대요. 집에 오시면 이야기를 들어 주세요.")
    reply = wording.mood_reply(mood, name) or "그렇구나."
    if st["supplies"].get("step") is None:
        _enter_supplies(c, lead=reply)
    else:
        _enter_quest_select(c, lead=reply)


def _enter_quest_select(c: Ctx, lead: str = "") -> None:
    """quest_select로 들어간다. 피곤해·짜증나면 한 번만 순서 제안(plan_order)을 띄운다 (SPEC 10.2)."""
    st = c.st
    st["phase"] = "quest_select"
    r = st["refusal"]
    if st["mood"] in ("tired", "annoyed") and not r.get("mood_suggested") and pending_quests(st):
        r["mood_suggested"] = True
        c.say((lead + " " if lead else "") + "잠깐만, 순서를 생각해 볼게.", dev_hint="LLM plan_order 호출 중")
        c.ask_llm("plan_order", {"context": _llm_context(st)}, "llm_plan_order")
        return
    if _offer_quest(c, lead=lead):   # 남은 퀘스트 이름을 말하고 첫 퀘스트를 제안 — "응"만 해도 시작 (SPEC 16.2)
        return
    c.say((lead + " " if lead else "") + wording.ask_order_line(st), listen=True,
          dev_hint="카드를 누르거나 '독서부터 할래'처럼 말해요")


@handler("llm_plan_order")
def h_llm_plan_order(c: Ctx, p: dict) -> None:
    st = c.st
    if _safety_up(st):
        return
    res = p.get("result") or {}
    order = [q for q in (res.get("order") or []) if quest_by_id(st, q)]
    if not order:
        if st["mood"] == "tired":
            order = [q["id"] for q in sorted(pending_quests(st), key=lambda q: (0 if q["type"] == "reading_quiz" else 1, q.get("est_min") or 99))]
        else:
            order = [q["id"] for q in sorted(pending_quests(st), key=lambda q: q.get("est_min") or 99)]
    speech = res.get("speech") or "피곤하다고 했지? 쉬운 것부터 하면 어때?"
    reason = res.get("reason") or "피곤하다고 해서 쉬운 퀘스트를 먼저 했어요."
    if st["phase"] != "quest_select":
        return
    held = st["overlay"] == VISITOR_OVERLAY    # 현관 확인 중에는 말하지 않고 두었다가 끝나면 묻는다 (_say_held_suggestion)
    st["refusal"]["pending_suggestion"] = {"text": speech, "order": order, "reason": reason, **({"held": True} if held else {})}
    if held:
        c.log("reorder", "현관 확인 중이라 순서 제안을 미룸")
        return
    c.say(speech, choices=_suggestion_choices(), listen=True)


def _suggestion_choices() -> list:
    return [choice("yes", "좋아", "answer_suggestion", {"accept": True}), choice("no", "싫어", "answer_suggestion", {"accept": False})]


def _say_held_suggestion(c: Ctx) -> None:
    """현관 확인 중에 와서 미뤄 둔 순서 제안을 화면이 내려간 뒤 묻는다 (h_llm_plan_order)."""
    r = c.st["refusal"]
    sug = r.get("pending_suggestion")
    if c.st["phase"] != "quest_select" or not (sug or {}).get("held"):
        return
    r["pending_suggestion"] = {k: v for k, v in sug.items() if k != "held"}
    _say_more(c, sug["text"], choices=_suggestion_choices(), listen=True)


@handler("answer_suggestion")
def h_answer_suggestion(c: Ctx, p: dict) -> None:
    st = c.st
    sug = st["refusal"]["pending_suggestion"]
    st["refusal"]["pending_suggestion"] = None
    if not sug:
        return
    if p.get("accept"):
        set_order(st, sug["order"])
        first = quest_by_id(st, sug["order"][0]) if sug["order"] else None
        if first:
            first["reason_changed"] = sug.get("reason") or "피곤하다고 해서 독서를 먼저 했어요."
        c.log("reorder", first["reason_changed"] if first else "순서 제안 수락")
        # "좋아, ○○부터 하자! 바로 시작할까?" — "응"이면 바로 시작 (SPEC 16.2)
        if not _offer_quest(c, kind="accepted"):
            c.say(f"좋아, {wording.kid_title(st, first) if first else '쉬운 것'}부터 하자! 카드를 눌러 시작해.", listen=True)
    else:
        c.log("reorder", "순서 제안 거절")
        # 제안 없이 이름을 대고 묻는다 (SPEC 16.2)
        c.say(wording.order_choice_line([wording.kid_title(st, q) for q in pending_quests(st)]), listen=True)


@handler("choose_quest")
def h_choose_quest(c: Ctx, p: dict) -> None:
    st = c.st
    q = quest_by_id(st, p.get("quest_id"))
    if not q or q["status"] not in ("pending", "hold"):
        raise ValueError("고를 수 없는 퀘스트")
    if st["phase"] not in ("quest_select", "greeting", "mission_clear"):
        raise ValueError("quest_select 단계에서만 고를 수 있어요")
    _mark_chosen(c, q)
    c.say(f"{wording.kid_title(st, q)}! {START_PROMPT_END}", choices=[choice("start", "시작", "start_quest", {"quest_id": q["id"]})])


def _mark_chosen(c: Ctx, q: dict) -> None:
    """퀘스트를 골랐다(카드·말·제안 수락): 순서 맨 앞으로, 아이가 골랐으면 스스로 시작 보너스 후보."""
    st = c.st
    if st["phase"] != "mission_clear":
        st["phase"] = "quest_select"
    set_order(st, [q["id"]])
    if c.role in ("temi", "sim", "llm"):
        q["self_started"] = True  # 아이가 먼저 골랐다 → 스스로 시작 보너스 후보
    st["refusal"]["pending_suggestion"] = None
    st["dialog"]["offer_exhausted"] = False
    c.log("choose", f"{q['title']} 선택")


@handler("start_quest")
def h_start_quest(c: Ctx, p: dict) -> None:
    st = c.st
    q = quest_by_id(st, p.get("quest_id"))
    if not q or q["status"] not in ("pending", "hold"):
        raise ValueError("시작할 수 없는 퀘스트")
    if st["phase"] not in ("quest_select", "greeting", "mission_clear"):
        raise ValueError("quest_select 단계에서만 시작할 수 있어요")
    if active_quest(st):
        raise ValueError("이미 진행 중인 퀘스트가 있어요")
    if rules.is_safety_overlay(st["overlay"]):
        raise ValueError("안전 상황 중에는 퀘스트를 시작할 수 없어요")
    # 퀘스트 중에는 아이 이동 명령을 하지 않는다 (SPEC 12.1) → 말로 시킨 작업은 여기서 끝. 가던 이동은 퀘스트가
    # 이어받거나(같은 바구니로 가는 안내) 다른 곳으로 보내고, 아무도 이어받지 않으면 아래에서 멈춘다.
    child_move = _end_child_task(c, "퀘스트 시작")
    n_acts = len(c.robot)
    set_order(st, [q["id"]])
    q["status"] = "active"
    q["started_at"] = hhmm(c.now)
    q["mini"] = _make_mini(st, q, p.get("mini"), c.now)
    st["active_quest_id"] = q["id"]
    st["phase"] = "quest_running"
    if not rules.is_safety_overlay(st["overlay"]):
        st["overlay"] = None
    st["refusal"]["pending_suggestion"] = None
    st["refusal"]["mode"] = None
    c.log("quest_start", f"{q['title']} 시작" + (f" (조금만: {q['mini']['kind']})" if q.get("mini") else ""))
    if q["type"] == "pack":
        c.say(f"{wording.obj(q.get('item_name') or '준비물')} 가방에 넣어 줘! 다 넣으면 '넣었어'라고 알려 줘.",
              choices=[choice("pack_done", "가방에 넣었어", "pack_done")], listen=True)
    elif q["type"] == "toy_rescue":
        tr = st["toy_rescue"]
        tr["total"] = _toy_total(st, q)
        tr["rescued"] = sum(1 for t in st["toys"] if t["id"] in q["toy_ids"] and t["status"] == "rescued")
        tr["timer_ends_at"] = iso(c.now + timedelta(seconds=int(q.get("time_limit_sec") or 300)))
        tr["observation"] = None
        tr["wrong_box_last"] = None
        tr.pop("timeout_asked", None)
        homes = ", ".join(f"{t['name']} 집은 {_box_label(t['home_box'])}" for t in st["toys"] if t["id"] in q["toy_ids"])
        text = "장난감 친구들을 집에 데려다줘!" + (f" {wording.copula(homes)}." if homes else "")
        g = _set_guide(c, q)
        if g:  # 첫 장난감의 바구니 앞으로 (SPEC 11.3)
            moved = _goto_guide(c, g)
            name = _toy_name(st, g)
            if moved in ("moved", "going"):
                text += f" 먼저 {name} 집으로 갈게!"
            elif moved == "here":
                text += f" 여기가 {name} 집이야. {wording.obj(name)} 먼저 넣어 줘!"
        elif _can_move(st):  # 남은 장난감이 없으면(모두 구조된 채 다시 시작) 예전처럼 정면 관찰점으로
            _send_goto(c, "toy_box")
        c.say(text, dev_hint=f"sim: 받침 RFID(box1/{_first_toy_name(st)}…)를 올려요", listen=True)
        if tr["rescued"] >= tr["total"] > 0:
            _start_observation(c, "front")
    elif q["type"] == "reading_quiz":
        _start_reading(c, q, p.get("book"))
    took_over = any(a.get("action") == "goto" for a in c.robot[n_acts:]) \
        or (q["type"] == "toy_rescue" and child_move == _guide_loc(st["toy_rescue"].get("guide")))
    if child_move and not took_over:
        _halt_child_move(c, child_move)
    scoring.recompute_today(st)


def _make_mini(st: dict, q: dict, kind: Optional[str], now: datetime) -> Optional[dict]:
    """'딱 하나만' / '5분만' (SPEC 10.4). base = 시작 시점의 진행 개수."""
    if kind not in ("one", "five_min"):
        return None
    base = 0
    if q["type"] == "toy_rescue":
        base = sum(1 for t in st["toys"] if t["id"] in q.get("toy_ids", []) and t["status"] == "rescued")
    elif q["type"] == "reading_quiz":
        base = 0  # 퀴즈는 시작할 때 새로 만든다
    mini = {"kind": kind, "target": 1, "base": base, "asked": False, "ends_at": None}
    if kind == "five_min":
        mini["ends_at"] = iso(now + timedelta(minutes=FIVE_MIN))
    return mini


def _mini_progress(st: dict, q: dict) -> int:
    if q["type"] == "toy_rescue":
        return sum(1 for t in st["toys"] if t["id"] in q.get("toy_ids", []) and t["status"] == "rescued") - int(q["mini"].get("base") or 0)
    if q["type"] == "reading_quiz":
        return int(st["quiz"].get("correct") or 0)
    return 0


def _mini_due(st: dict, q: dict, force: bool = False) -> bool:
    """'딱 하나만' 목표를 채웠거나(force: 5분이 지남) 아직 계속할지 묻지 않았으면 True."""
    mini = q.get("mini")
    if not mini or mini.get("asked"):
        return False
    return force or (mini["kind"] == "one" and _mini_progress(st, q) >= int(mini.get("target") or 1))


def _mini_choices() -> list:
    return [choice("finish", "여기까지", "finish_partial", {"reason": "하기 싫다고 해서 조금만 했어요"}),
            choice("more", "더 할래", "continue_quest")]


def _timeout_choices() -> list:
    return [choice("finish", "응, 여기까지", "finish_partial"), choice("more", "조금만 더", "continue_quest")]


def _mini_check(c: Ctx, q: dict, force: bool = False, merge: bool = False) -> bool:
    """'딱 하나만' 목표를 채웠거나(또는 5분이 지났으면 force) 계속할지 묻는다. 물었으면 True.
    merge: 이번 처리에서 먼저 한 말(안전 해제 말 등)과 한 문장으로 묻는다."""
    if not _mini_due(c.st, q, force):
        return False
    mini = q["mini"]
    n = _mini_progress(c.st, q)
    mini["asked"] = True
    unit = {"toy_rescue": "마리", "reading_quiz": "문제"}.get(q["type"], "개")
    head = f"{n}{unit} 했어! 정말 잘했어." if n > 0 else ("5분 됐어!" if force else "")
    text = f"{head} {MINI_LINE}".strip()
    if merge:
        _say_more(c, text, choices=_mini_choices(), listen=True)
    else:
        c.say(text, choices=_mini_choices(), listen=True)
    return True


def _five_min_over(q: dict, now: datetime) -> bool:
    mini = q.get("mini") or {}
    if mini.get("kind") != "five_min" or mini.get("asked") or not mini.get("ends_at"):
        return False
    try:
        return now >= parse_iso(mini["ends_at"])
    except Exception:
        return False


def _timer_over(tr: dict, now: datetime) -> bool:
    if not tr.get("timer_ends_at"):
        return False
    try:
        return now >= parse_iso(tr["timer_ends_at"])
    except Exception:
        return False


# ============================================================ 발화 해석
@handler("child_say", "mic_text")
def h_child_say(c: Ctx, p: dict) -> None:
    st = c.st
    text = str(p.get("text") or "").strip()
    if not text:
        return
    d = st["dialog"]
    d["child_said"] = text
    d["turn"] = int(d.get("turn") or 0) + 1
    remember(st, "child", text, hhmm(c.now))
    c.log("child_say", text + (" (멈춤 버튼)" if p.get("via") == "stop_button" else ""))
    if st.get("game"):
        st["game"] = game.touch(st["game"], iso(c.now))     # 아이가 말했다 → 2분 세기를 다시 (SPEC 19.5)

    # 1) 안전 단어 — 모든 단계에서 먼저 검사 (규칙, LLM 미사용)
    if rules.contains_safety_word(text, st):
        was_emergency = st["safety"]["emergency"]["active"]
        if rules.handle_safety_word(st, c.now, c.events, c.robot) and not was_emergency:
            remote_call.emergency_dial(c)     # Temi 자체 영상통화로 엄마에게 (못 걸면 모의 112 그대로, 2026-12-22)
        return
    if st["overlay"] == "emergency":
        return
    # 짧고 분명한 명령 (SPEC 12.1)과 여러 곳을 순서대로(분명한 꼴만, SPEC 12.6) — 규칙으로 바로. 실행은 아래 순서에서
    cmd = intents.rule_command(text, second=_second(st)) or intents.rule_route(text)   # + 말로 전화 걸기 (SPEC 15.5)
    if not cmd and not _game_chant(st, text):
        # "가위바위보 하자" — 규칙 명령과 같은 자리(아래 3-0)에서 시작한다 (SPEC 19.6). 게임 중의 외침("가위바위보!")은
        # 시작 말이 아니라 지금 게임의 다음 판 부르기다(아래 1-1b3) — 묵찌빠 점수를 말없이 버리지 않게 (리뷰 뒤 보강)
        kind = game.start_kind(text)
        cmd = {"intent": "game", "game_kind": kind} if kind else None
    weak_idle = bool(cmd and cmd.get("weak") and not _robot_busy(st))
    if weak_idle:
        cmd = None                        # '그만'은 움직이는 중일 때만 '멈춰'. 아니면 끝내기·거절 말로 본다 (아래 4)
    push = intents.push_away(text)        # "뒤로 가"·"저리 가"·"너 싫어" (SPEC 18) — 실행은 아래 1-1b2 (안전 화면이면 바로 아래)
    if not push and _dislike_aside(st, text):
        push = DISLIKE_ONLY               # 조금 긴 "너 싫어 바보야"·"너 싫다고 했잖아" — 대답·거절로 읽지 않는다 (SPEC 18.3·18.5)
    # Temi 가 방금 한 말이 밀어내는 말의 대답(공감 말 "내가 뭘 서운하게 했어?" 등)이면 짧은 '응'·'아니'는 그 말의 대답이다 —
    # 그 전에 열려 있던 질문(전화 제안·'더 할래?'·순서 제안·시간 초과·거절 고르기·측면 관찰·준비물)의 대답으로 읽지 않는다.
    # 버튼과 낱말 대답('더 할래'·'여기까지'·'있어')은 그대로 (리뷰 뒤 보강)
    push_reply = wording.is_push_reply(_last_temi(st))
    # "가위바위보 할래"의 '할래'는 전화·퀘스트 제안의 '응'이 아니다 (SPEC 19.6). "충전 해 줘"의 '해 줘'도 (SPEC 23.2)
    # 배터리 질문("충전 다 됐어"·"배터리 괜찮아")의 '됐어'·'괜찮아'도 '아니'가 아니다 — 대답 대기들을 건너 아래 5-2 규칙이 답한다
    # (SPEC 23.4 '날씨 규칙과 같은 자리', 2026-12-08 리뷰 반영: 실기기 ASR 은 '?'를 거의 붙이지 않는다)
    bq = intents.battery_question(text)
    short = None if push_reply or bq or (cmd and cmd["intent"] in ("game", "charge")) else short_answer(text)
    if st["safety"]["safety_mode"] or st["overlay"] in ("danger_door", "safety_hold"):
        # 주방 안전문: "나왔어"(나왔다·나갔어·밖이야·여기 있어) → 반복 안내를 멈추고 문 닫기 부탁 (SPEC 13.2, 규칙만)
        if st["overlay"] == "danger_door" and st["safety"].get("danger") and rules.is_danger_out(text):
            rules.danger_out(st, c.now, c.events, via="voice")
            return
        # 안전 화면 중에는 '멈춰'만 실행한다 — 말 없이(화면의 안전 질문을 지우지 않게) (SPEC 12.1)
        if cmd and cmd["intent"] == "stop":
            _cmd_stop(c, quiet=True)
            return
        if push:                          # 움직이지 않고 말만, 화면은 그대로 (SPEC 18.1)
            return _run_push_away(c, push)
        if cmd and cmd["intent"] == "charge":   # 충전하러 가지 않고 미루지도 않는다 — 말만, 화면은 그대로 (SPEC 23.2)
            c.log("charge", "충전하러 가기 거절: 안전 상황")
            speak_only(st, wording.STAY_LINE, c.events)
            return
        if st["safety"]["safety_mode"]:
            c.say("잠깐 쉬는 중이야. 조금만 기다려 줘.")
        return
    # 1-0) 움직이는 중의 '멈춰'(스톱·거기 서)는 녹화·통화 화면보다도 먼저 (SPEC 12.5 보강): 따라오는 채로 통화·녹화가
    #      시작될 수 있고, Temi 화면의 멈춤 버튼(이동 중엔 듣기를 못 켜서)도 이 말을 보낸다. 어떤 질문의 답도 될 수 없는 말이다.
    if cmd and cmd["intent"] == "stop" and not cmd.get("weak") and _robot_busy(st):
        return _cmd_stop(c)
    # 1-0b) 현관 확인 중 (door_visitor, 2026-12-18 사용자 결정): "엄마 왔어"·"나갈게"·그 밖의 말 — 퀘스트 대답·이동 명령으로 읽지 않는다.
    #       확인 중이 아니어도 "나갈게"의 시각은 여기서 적는다(60초 안에 현관문이 열리면 외출 알림)
    if _visitor_heard(c, text):
        return

    # 1-1) 영상 메시지 녹화 중 → 말한 내용을 메시지에 이어 붙인다 (SPEC 10.5)
    cl = st["call"]
    rec = cl.get("recording")
    if rec is not None and cl.get("status") == "message":
        rec["text"] = (rec.get("text", "") + " " + text).strip()
        return
    # 1-1b) 통화 화면(거는 중·통화 중·메시지 고르는 중)에서 한 말은 부모에게 하는 말 → 퀘스트 입력으로 쓰지 않는다.
    #       모의 통화일 때만 "끊어"·"전화 끊어"는 통화 끝 (SPEC 15.3). 실제 통화 중엔 Temi 통화 화면이 앞에 있어 우리 듣기를 쓰지 않는다.
    if st["overlay"] == "call" and cl.get("status") in ("ringing", "connected", "message"):
        if intents.hangup(text) and not _native_live(st):
            c.log("call", "아이가 '끊어'라고 해서 통화 끝")
            h_end_call(c, {})
        return
    # 1-1b2) "뒤로 가"·"저리 가"·"너 싫어" (SPEC 18.5): 어떤 질문의 대답도 아니다 — 대답 대기(전화·퀘스트 제안, 준비물, '더 할래',
    #       거절 이유, 퀴즈 답)보다 먼저 본다. "너 싫어"가 제안의 '싫어'나 '더 하기 싫어'로 읽히면 안 된다.
    if push:
        return _run_push_away(c, push)
    # 1-1b3) 가위바위보·묵찌빠 중의 손 말·끝 말 (SPEC 19.6): 18절 다음, 다른 대답 대기(제안·준비물·거절·퀴즈)보다 먼저.
    #       짧은 명령(멈춰·날 봐·게임 시작 말 등)은 아래 순서대로. 손도 끝 말도 아닌 말은 평소대로 처리하고 게임은 그대로 둔다.
    if st.get("game") and not cmd and _game_turn(c, text):
        return
    # 1-1c) 대답 대기보다 먼저 보는 명령: '다시 말해 줘'(퀴즈 문제를 다시 듣고 싶을 때 답으로 채점하지 않게, SPEC 12.5 보강).
    #       움직이는 중의 '멈춰'는 위 1-0에서 먼저 처리했다.
    if cmd and cmd["intent"] == "repeat":
        return _cmd_repeat(c)
    # 1-2) Temi가 전화를 제안하고 대답을 기다리는 중 (SPEC 10.9). 짧은 대답만 예/아니오로 읽는다.
    #      퀘스트 제안(kind quest, SPEC 16.2)의 대답은 아래 2-0에서 본다(고르기 화면일 때만).
    call_offer = st["dialog"].get("pending_offer")
    if call_offer and call_offer.get("kind") != "quest":
        ans = short
        if ans:
            return h_offer_answer(c, {"accept": ans == "yes"})
    # 1-2b) "창문 닫아 줄래?"(방 공기, SPEC 20.5) 뒤 3분 안의 "닫았어" — 대답 대기들과 같은 자리 (날씨 규칙 앞)
    if _window_reply(c, text):
        return

    phase = st["phase"]
    q = active_quest(st)
    # 1-3) 내일 준비물 단계 (SPEC 10.3). 듣기(listen)는 모든 말을 받아 적는다. 준비물 대답이 아닌 말(명령·대화)은 아래로.
    #      방 공기·공기청정기 말("공기청정기 켜져 있어?")은 준비물 대답('있어')으로 읽지 않는다 (SPEC 20.5)
    if phase == "supplies" and _supplies_heard(c, text, cmd or (AIR_SAID if _air_said(text) else None), short):
        return
    # 1-3b) 측면 관찰 이동을 멈춘 뒤 "옆에서 다시 볼까?"에 대한 짧은 대답 (SPEC 11)
    if phase == "quest_running" and q and q["type"] == "toy_rescue" and _side_paused(st):
        ans = short
        if ans == "yes" or _has(text, ("다시 봐", "다시 가", "옆에서")):
            return h_continue_quest(c, {})
        if ans == "no" or _has(text, ("여기까지", "끝낼", "끝내")):
            return h_finish_partial(c, {"reason": SIDE_STOP_REASON})
    # 1-4) "여기까지 할까, 더 할까?"에 대한 대답 (거절 낱말보다 먼저: '더 하기 싫어' = 여기까지)
    if phase == "quest_running" and q and q.get("mini") and q["mini"].get("asked"):
        ans = short
        if ans == "no" or _has(text, ("여기까지", "그만", "끝낼", "싫")):
            return h_finish_partial(c, {"reason": "하기 싫다고 해서 조금만 했어요"})
        if ans == "yes" or _has(text, ("더 할", "계속", "더할")):
            return h_continue_quest(c, {})
    # 1-5) "시간이 다 됐어. 여기까지 한 걸로 할까?"에 대한 대답 ('싫어'는 아래 거절로)
    if phase == "quest_running" and q and q["type"] == "toy_rescue" and st["toy_rescue"].get("timeout_asked") \
            and not (q.get("mini") or {}).get("asked") and not _has(text, ("싫",)):
        ans = short
        if _has(text, ("조금만 더", "더 할", "더할", "계속")):
            return h_continue_quest(c, {})
        if ans == "yes" or _has(text, ("여기까지", "그만", "끝낼", "끝내")):
            return h_finish_partial(c, {})
        if ans == "no":       # "아니" = 끝내지 않는다
            return h_continue_quest(c, {})
    # 2) 순서 제안 대답
    if phase == "quest_select" and st["refusal"]["pending_suggestion"]:
        ans = short
        if ans:
            return h_answer_suggestion(c, {"accept": ans == "yes"})
    # 2-0) 퀘스트 제안 "○○부터 해볼까?"의 대답 (SPEC 16.2). '응'·'아니'는 Temi 의 마지막 말이 그 제안일 때만 대답으로 읽는다
    #      (버튼은 언제나). "하기 싫어"·"안 할래"(하기 자체를 거절)는 아래 4)로, 다른 퀘스트 이름만 말하면 6)으로 간다.
    #      "싫어, 책 할래"(제안은 싫고 다른 퀘스트를 이름으로 고름)는 여기서 규칙으로 바로 그 퀘스트, "피곤해서 싫어"(이유가 든
    #      거절)는 다음 후보가 아니라 16.1의 그 갈래로 (리뷰 뒤 보강).
    qoffer = _offer_alive(st)
    if qoffer:
        other = None if cmd or weak_idle else _other_quest_chosen(st, qoffer, text)
        if other:               # "싫어, 책 할래" — 제안한 것은 싫고 다른 퀘스트를 이름으로 골랐다 → 그 퀘스트 (거절 화면이 아니다)
            c.log("offer", f"제안 대신 이름으로 고름 → {other['title']}")
            return _start_chosen(c, other, book=_choice_book_in(st, other, text))
        ans = _offer_reply(st, qoffer, text, cmd, weak_idle)
        if ans == "refuse":     # "피곤해서 싫어" — 이유가 든 거절은 말 한 번에 그 갈래로 (SPEC 16.1)
            return _refuse_by_voice(c, text)
        if ans:
            return _answer_quest_offer(c, qoffer, ans == "yes")
    # 2-0b) 카드를 눌러 고른 뒤 「시작」 버튼이 떠 있을 때 "응"·"시작"·"할래" → 시작 (SPEC 16.2)
    start_id = _start_on_screen(st)
    if start_id and not cmd and not weak_idle and _voice_yes(st, text):
        return h_start_quest(c, {"quest_id": start_id})
    # 2-0c) 제안을 모두 거절한 뒤("그럼 하고 싶은 걸 말해 줘.") 또 짧게 싫다고만 하면 → 처음 제안을 되풀이하지 않고 이유를 묻는다
    #       (거절 횟수도 세어 3회째에는 부모 알림 — 4.6). 퀘스트 이름·고르는 말이 들어 있으면 아래 6)에서 고른다. (리뷰 뒤 보강)
    if phase == "quest_select" and st["overlay"] is None and d.get("offer_exhausted") and not qoffer and not cmd and not weak_idle \
            and not push_reply and not bq and not st.get("game") and _bare_no(st, text):
        c.log("offer", "제안을 모두 거절한 뒤 또 싫다고 함 → 이유를 물어요")
        _open_refusal(c)
        return
    # 3) 거절 화면에서 고르는 중 (같이 골라보자 / 아주 조금만). 싫다는 말이 섞이면 고른 걸로 보지 않는다.
    r = st["refusal"]
    negative = _has(text, NO_WORDS + REFUSE_WORDS)
    if st["overlay"] == "refusal" and phase != "break" and r.get("mode") == "pick" and r.get("pick") and not negative:
        opts = r["pick"]["options"]
        hit = next((o for o in opts if (o["type"] == "reading_quiz" and _has(text, ("독서", "책", "퀴즈")))
                    or (o["type"] == "toy_rescue" and _has(text, ("장난감", "구조", "인형", "데려")))
                    or (o["type"] == "pack" and _has(text, ("가방", "챙기", "준비물")))), None)
        if hit or short == "yes" or _has(text, ("이거 할", "이거할")):
            return h_refusal_pick(c, {"quest_id": (hit or opts[0])["quest_id"]})
    if st["overlay"] == "refusal" and phase != "break" and r.get("mode") == "tiny" and not negative:
        if _has(text, ("5분", "오분")):
            return h_refusal_tiny(c, {"option": "five_min"})
        if _has(text, ("나중", "이따", "있다가")):
            return h_refusal_tiny(c, {"option": "later"})
        if _has(text, ("하나만", "1문제", "한 문제", "한문제", "딱", "한 마리", "한마리", "이것만")) or short == "yes":
            return h_refusal_tiny(c, {"option": "one"})
    # 2-1) 귀가 맞이 "오늘 기분은 어때?"에 말로 대답 → 기분 고르기 (2026-11-10 실기기 피드백: 버튼 없이 말로도 넘어가야).
    #      규칙으로 바로, 못 고르면 LLM classify_mood. 짧은 명령(날 봐·멈춰 등)은 아래 3-0으로.
    if phase == "greeting" and not cmd and not _safety_up(st) and st["overlay"] is None:
        # 날씨·시각 질문("오늘 날씨 어때?")은 기분 대답이 아니다 → 규칙으로 답하고 기분을 다시 묻는다 (SPEC 14.3, 2026-11-11 보강).
        # 단 날씨가 섞인 기분 대답("오늘 비 와서 기분 안 좋아", "밖에 추워서 짜증나")은 기분으로 읽는다 (2026-11-11 리뷰 보강):
        # 분명한 질문 꼴('?'·어때·올까·몇 시…)만 기분보다 먼저 보고, 기분 낱말이 있는 말은 날씨 규칙으로 보내지 않는다.
        # ("날씨 좋아?"는 '좋아' 때문에 기분 good 으로 읽히므로 질문 꼴을 먼저 본다)
        # 배터리 질문("배터리 괜찮아")도 '?' 없이 기분(괜찮아 → soso)으로 읽지 않는다 (SPEC 23.4, 2026-12-08 리뷰 반영)
        if (bq or intents.clear_question(text) or intents.time_question(text, _second(st))) and _chat_rule(c, text):
            return
        mood = wording.mood_from_text(text)
        if mood:
            return h_set_mood(c, {"mood": mood})
        if not MOOD_TALK_RE.search(text) and _chat_rule(c, text):
            return
        c.ask_llm("classify_mood", {"utterance": text, "age_band": wording.age_band(st)}, "llm_classify_mood",
                  ctx={"turn": st["dialog"].get("turn"), "text": text})
        return
    # 3-0) 짧은 명령(멈춰·날 봐·돌아·고개·남은 거)·여러 곳 순서대로(route, 12.6) — 대답 대기(제안·준비물·'더 할래'·고르기·퀴즈 답) 다음 (SPEC 12.5)
    #      퀘스트 중의 순찰 말은 어차피 거절이라, 퀘스트 대답('다 넣었어'·'못 찾겠어' 등, 아래 5)을 먼저 본 뒤 거절한다 (SPEC 12.1)
    route_later = bool(cmd and cmd["intent"] == "route" and phase == "quest_running" and q)
    if cmd and not route_later and not _quiz_waiting(st):
        if _run_intent(c, cmd, text):
            return
    # 3-1) 거절 이유를 기다리는 중 (SPEC 16.1): 버튼 글자와 같은 뜻의 말은 규칙으로 바로 — 피곤 낱말 → tired, 모르겠 낱말 →
    #      dont_know, "그냥"·"그냥 싫어"·"싫어" 같은 이유 없는 말 → just_no. 이유가 들어 있을 수 있는 말(hint other)만 LLM 이 분류한다.
    #      이유도 거절도 아닌 말("음"·"응"·"아니"·"잠깐만"·옆 사람 말)은 화면을 넘기지 않는다 — 팀원 메모 H2 "선택 안 했는데 넘어감"
    #      (리뷰 뒤 보강). 같이 골라보자·아주 조금만 화면(mode 있음)에서 못 읽은 말도 LLM 에 보내지 않는다(결과가 어차피 버려진다).
    if st["overlay"] == "refusal" and phase != "break":
        if not r.get("mode"):
            hint = intents.refusal_reason_hint(text)
            if hint in ("tired", "dont_know"):
                return h_refusal_reason(c, {"reason": hint})
            if intents.plain_refusal(text):
                return h_refusal_reason(c, {"reason": "just_no"})
            if hint == "other":
                _ask_refusal_reason(c, text)
            else:
                _refusal_stay(c)
        elif push_reply and short_answer(text):
            # 공감 말("내가 뭘 서운하게 했어?")에 대한 짧은 대답 — 고르기로 읽지 않고(위 3), 말없이 넘기지도 않는다 (SPEC 18)
            speak_only(st, REFUSAL_WAIT_LINE, c.events)
            set_listen(st, True, c.events)
        return
    # 4-0) 독서 퀴즈 표지 단계의 책 고르기·원하는 책 (SPEC 4.4.2) — 거절 말보다 먼저: "구름빵 싫어 세계일주 할래"는 고르는 말이다.
    #      책 이름 하나에 싫다는 말만 붙은 "구름빵 싫어"는 아래 거절로.
    if phase == "quest_running" and q and q["type"] == "reading_quiz" and st["overlay"] is None and not cmd \
            and _book_said_in_reading(c, q, text):
        return
    # 4-0b) 퀘스트 고르기의 "구름빵 싫어 세계일주 할래"(책 + 싫다는 말 + 다른 책)도 거절 말보다 먼저 — 4-0 과 같은 규칙 (SPEC 4.4.3).
    #       책 이름 하나에 싫다는 말만 붙은 "구름빵 싫어"는 고르지 않으므로 아래 거절로.
    if phase == "quest_select" and st["overlay"] is None and not cmd and not weak_idle and not st.get("game") \
            and _has(text, REFUSE_WORDS) and _book_said_at_select(c, text):
        return
    # 4) 거절 표현. 로봇이 서 있을 때의 '그만'·'그만해'도 여기 — 멈춤이 아니라 '여기까지'·거절 말 (SPEC 12.5)
    #    이유 없는 "하기 싫어"는 이유만 묻는다 — LLM 을 부르지 않고, 아이가 고를 때까지 화면이 넘어가지 않는다 (SPEC 16.1)
    if phase in ("quest_select", "quest_running") and (_has(text, REFUSE_WORDS) or weak_idle):
        if st.get("game"):
            # 게임 중의 싫다는 말(1-1b3 가 못 읽은 긴 말)은 게임을 끝내는 말이다 — 퀘스트 거절 화면을 열지 않는다 (SPEC 19.5, 리뷰 뒤 보강)
            return _game_end(c, "끝 말")
        return _refuse_by_voice(c, text)
    # 5) 퀘스트 진행 중
    if phase == "quest_running" and q:
        if q["type"] == "reading_quiz":
            quiz = st["quiz"]
            if quiz.get("reading_book") and _read_done_said(text):
                return _finish_book_reading(c)     # 고른 책을 다 읽었다 → 표지 단계 (SPEC 4.4.3)
            if quiz["reread_requested"]:
                if _read_done_said(text):
                    return h_reread_done(c, {})
                return  # 책을 펴는 동안 답·힌트로 채점을 재개하지 않는다.
            if _has(text, ("힌트",)) and quiz["questions"]:
                return h_request_hint(c, {})
            if quiz["listening"] and quiz["questions"] and quiz["idx"] < len(quiz["questions"]):
                quiz["listening"] = False
                set_listen(st, False, c.events)
                cur = quiz["questions"][quiz["idx"]]
                option = quiz_options.pick(cur, text)      # 화면의 보기를 읽었다 → LLM 없이 바로 채점
                if option is not None:
                    return _grade_option(c, q, option)
                c.ask_llm("grade_answer", {"question": cur["q"], "ref": cur["ref"], "answer": text, "book_title": quiz["book_title"],
                                           "age_band": wording.age_band(st)},
                          "llm_grade_answer", ctx={"idx": quiz["idx"], "quest_id": q["id"]})
                return
        elif q["type"] == "pack":
            if _has(text, ("넣었", "챙겼", "다 했", "다했", "했어")) and not _has(text, ("안 ", "안넣", "안 넣", "못 ", "못넣", "아직", "아니")):
                return h_pack_done(c, {})
        elif q["type"] == "toy_rescue":
            helping = st["toy_rescue"].get("help")
            if helping and _has(text, ("찾아볼", "찾을게", "찾아 볼", "다시 찾", "찾아봐")) and not _has(text, ("못 찾", "못찾")):
                return h_keep_looking(c, {"toy_id": helping["toy_id"]})
            if not bq and _has(text, ("못 찾", "못찾", "없어", "안 보여", "안보여")):   # "배터리 없어?"는 못 찾겠다는 말이 아니다
                # 같이 찾던 장난감 → 안내 중인 장난감 → 바닥 → 기다리는 장난감 순 (SPEC 11.5)
                ids = [x for x in ((helping or {}).get("toy_id"), (st["toy_rescue"].get("guide") or {}).get("toy_id")) if x]
                toy = next((t for t in (toy_by_id(st, i) for i in ids) if t and t["status"] not in ("rescued", "missing")), None) \
                    or next((t for t in st["toys"] if t["id"] in q["toy_ids"] and t["status"] == "on_floor"), None) \
                    or next((t for t in st["toys"] if t["id"] in q["toy_ids"] and t["status"] in ("waiting", "wrong_box")), None)
                if toy:
                    return h_give_up_toy(c, {"toy_id": toy["id"]})
            if _has(text, ("다 했", "다했", "끝났", "다 넣었", "다넣었")):
                left = [t["name"] for t in st["toys"] if t["id"] in q["toy_ids"] and t["status"] != "rescued"]
                if left:
                    c.say(f"{'·'.join(left)} 친구가 아직 상자에 없어. 찾아볼까?", listen=True)
                else:
                    _start_observation(c, "front")
                return
    # 5-0) 퀘스트 대답이 아니었던 순찰 말 → 규칙대로 거절 (3-0에서 미룬 것, SPEC 12.1·12.6)
    if route_later and not _quiz_waiting(st) and _run_intent(c, cmd, text):
        return
    # 5-1) 엄마·아빠에게 물어볼 일 → 전화 제안 (SPEC 10.9). 퀴즈 답을 듣는 중에는 하지 않는다.
    who = mentions_parent_question(text)
    if who and phase in ("quest_select", "quest_running") and st["overlay"] is None and not st["quiz"].get("listening"):
        return _offer_call(c, who)
    # 5-2) 날씨·미세먼지·시각·날짜·엄마 오는 시각 — 규칙으로 바로 (SPEC 14.1·14.3·14.4). 대답 대기·퀘스트 대답(퀴즈 답 채점 포함)
    #      다음, 퀘스트 고르기(6)·converse(7) 앞. 날씨가 오래됐으면 가져온 뒤 답한다(svc_weather_answer).
    if _chat_rule(c, text):
        return
    # 5-3) 표지 대신 "무슨 책이야?"라고 물었는데 책 이름으로 알아듣지 못했다 → 책 버튼 (SPEC 4.4.4)
    if st["quiz"].get("cover_ask") == cover.ASK_TITLE and st["overlay"] is None and _cover_quest(st):
        _show_cover_buttons(c, "제목을 못 알아들음", cover.MISHEARD_LINE)
        return
    # 6) 퀘스트 고르기 — 퀘스트를 고르는 말(퀘스트·장난감·책 낱말, '이거 할래', '아무거나', 응/아니)일 때만.
    #    "거실로 가"처럼 이동하라는 말(퀘스트 낱말 없이, 또는 정확한 위치)과 그 밖의 이야기는 대화·명령으로 (SPEC 12.1·12.4)
    if phase == "quest_select":
        mv = intents.parse(text)
        is_move = mv["move"] and (mv["to"] in intents.CHILD_GO_TARGETS or not _mentions_quest(st, text))
        # 제안은 살아 있는데 Temi 의 마지막 말이 그 제안이 아니다(잡담 대답이 되물음으로 끝남) → 짧은 '응'은 그 되물음의 대답이다 (SPEC 16.2)
        # 밀어내는 말의 대답(공감 말) 뒤의 짧은 '응'·'아니'도 그 말의 대답이라 고르기로 보내지 않는다 (SPEC 18)
        other_question = bool(qoffer and not _offer_fresh(st, qoffer)) or push_reply
        chat_answer = other_question and not _mentions_quest(st, text) and not _has(text, CHOICE_WORDS)
        # 책 이름으로 고르기·원하는 책 부모 승인 요청 (SPEC 4.4.2) — "구름빵 읽을래"·"산타 책 읽고 싶어"·"When Santa Was a Kid"
        if not is_move and not chat_answer and _book_said_at_select(c, text):
            return
        if not is_move and not chat_answer and _choice_like(st, text):
            # ctx: 늦게 온 결과를 버리는 데 쓴다 — 그 사이 아이가 또 말했거나(turn) 카드·제안 버튼을 눌렀으면(screen) 화면을 덮지 않는다
            c.ask_llm("parse_choice", {"utterance": text, "quests": _quest_summaries(st), "age_band": wording.age_band(st)}, "llm_parse_choice",
                      ctx={"turn": d.get("turn"), "text": text, "screen": _choice_screen(st)})
            return
    # 7) 대화·명령 (SPEC 12.4) — 예전 small_talk 자리
    _ask_converse(c, text)


def _safety_up(st: dict) -> bool:
    return rules.is_safety_overlay(st["overlay"]) or st["safety"]["emergency"]["active"]


def _screen_taken(st: dict) -> bool:
    """안전 상황이나 현관 확인(door_visitor)이 화면을 쓰는 중 — 늦게 온 LLM 결과·관찰·고르기 제안이 그 위에서 말하지 않는다."""
    return _safety_up(st) or st["overlay"] == VISITOR_OVERLAY


def _robot_held(st: dict) -> bool:
    """아이 명령을 실행하지 않는 상황: 안전 overlay·긴급·안전 모드(때림)·부모 원격 조종."""
    return _safety_up(st) or bool(st["safety"].get("safety_mode")) or bool(st["robot"].get("remote_connected"))


OFFER_PICK_GUIDE = "천천히 골라도 돼. 마음에 드는 카드를 눌러 줘."


def _choice_screen(st: dict) -> dict:
    """고르기 화면에서 아이가 버튼으로 바꿀 수 있는 것: 「시작」 버튼의 퀘스트, 살아 있는 제안과 거절한 것들.
    parse_choice 를 맡길 때 적어 두고, 결과가 왔을 때 달라졌으면(그 사이 카드·제안 버튼을 눌렀다) 그 결과를 버린다."""
    start = next((x for x in st["dialog"].get("choices") or [] if x.get("cmd") == "start_quest"), None)
    o = _offer_alive(st) or {}
    return {"start": ((start or {}).get("payload") or {}).get("quest_id"), "offer": o.get("quest_id"),
            "declined": list(o.get("declined") or [])}


@handler("llm_parse_choice")
def h_llm_parse_choice(c: Ctx, p: dict) -> None:
    st = c.st
    res = p.get("result") or {}
    ctx = p.get("ctx") or {}
    if st["phase"] != "quest_select" or _safety_up(st) or st["overlay"] is not None:
        return      # 다른 화면(거절·통화·안전)이 열렸다 — 늦은 결과로 그 화면을 덮거나 닫지 않는다
    if ctx.get("turn") is not None and ctx.get("turn") != st["dialog"].get("turn"):
        c.log("choose", "늦게 온 고르기 결과 버림 (그 사이 아이가 또 말함)")
        return
    if isinstance(ctx.get("screen"), dict) and ctx["screen"] != _choice_screen(st):
        c.log("choose", "늦게 온 고르기 결과 버림 (그 사이 카드·제안 버튼을 누름)")
        return
    if res.get("wants_refuse"):
        _open_refusal(c)
        return
    q = quest_by_id(st, res.get("quest_id"))
    if q and q["status"] in ("pending", "hold") and not active_quest(st):
        # 고르기 + 시작을 한 번에, 말은 시작 안내 한 번만. 말 속에 고를 책 이름이 있으면 그 책으로 (SPEC 4.4.2)
        _start_chosen(c, q, book=_choice_book_in(st, q, str(ctx.get("text") or "")))
        return
    said = str(ctx.get("text") or st["dialog"].get("child_said") or "")
    if st["dialog"].get("offer_exhausted") and not _choosing_words(st, said):
        # 제안을 모두 거절한 뒤의 "응"·딴 말 — 거절한 제안을 처음부터 되풀이하지 않는다 (리뷰 뒤 보강)
        guide = OFFER_PICK_GUIDE if not _same_line(_last_temi(st), OFFER_PICK_GUIDE) else wording.OFFER_NONE_LINE
        c.say(guide, listen=True, dev_hint="카드를 누르거나 퀘스트 이름을 말해요")
        return
    # 못 골랐다 → "뭐부터 할래?"라고만 묻지 않고 이름으로 제안한다 (SPEC 16.2). 바로 앞과 같은 말이면 짧게 바꿔서.
    alive = _offer_alive(st)
    declined = list((alive or {}).get("declined") or [])
    left = pending_quests(st)
    if left and all(x["id"] in declined for x in left):
        declined = []
    cand = next((x for x in left if x["id"] not in declined), None)
    if cand and st["overlay"] is None:
        titles = [wording.kid_title(st, x) for x in left]
        done_any = any(x["status"] in ("done", "partial") for x in st["quests"])
        first = wording.quest_offer_line("enter", titles, wording.kid_title(st, cand), done_any)
        again = _last_temi(st).rstrip().endswith(first)
        if _offer_quest(c, kind="short" if again else "enter", lead="천천히 골라도 돼." if again else "", declined=declined):
            return
    speech = str(res.get("speech") or "").strip() or "어떤 걸 먼저 할래? 카드를 눌러도 돼."
    if _same_line(speech, _last_temi(st)):   # 같은 질문을 되풀이하지 않는다 (SPEC 12.4) — 남은 퀘스트 이름으로 바꿔 묻는다
        left = [wording.kid_title(st, x) for x in pending_quests(st)]
        speech = f"{wording.join_and(left)} 중에 뭐부터 할까? 카드를 눌러도 돼." if left else "다음엔 뭐 할까?"
        if _same_line(speech, _last_temi(st)):
            speech = OFFER_PICK_GUIDE
    c.say(speech, listen=True)


@handler("llm_small_talk")
def h_llm_small_talk(c: Ctx, p: dict) -> None:
    st = c.st
    res = p.get("result") or {}
    if _safety_up(st) or st["overlay"] == "call":
        return
    if res.get("offer") == "call" and st["overlay"] is None and st["call"]["status"] not in ("ringing", "connected"):
        speech = res.get("speech") or ""
        # Temi가 말한 사람에게 건다: 말 속 '아빠한테'가 있으면 아빠, 아니면 아이 말에서, 그래도 없으면 엄마
        second = st["parent"].get("second_guardian") or "아빠"
        who = next((w for w in (second, "아빠", "엄마") if w in speech), None) \
            or mentions_parent_question(st["dialog"].get("child_said") or "") or "엄마"
        return _offer_call(c, who, speech=speech or None)
    c.say(res.get("speech") or "그렇구나!", listen=st["phase"] in ("greeting", "quest_select", "quest_running"))


# ============================================================ 말로 시키기·대화 맥락 (SPEC 12)
LOOK_TASK_SEC = 8            # Android look()은 6초 뒤 스스로 멈춘다 → 그 뒤엔 task 를 지운다
LOOK_TURN_TASK_SEC = 12      # 부른 쪽으로 돈 뒤(최대 4초) 6초 본다 → turn 이 있으면 넉넉히 (SPEC 16.4)
LOOK_WAKE_FRESH_SEC = 12     # "헤이 테미"가 들린 방향(robot.wake)을 이 안에서만 쓴다
LOOK_TURN_MIN_DEG = 20       # 이보다 작은 각도는 돌지 않는다(앞에 있다)
LOOK_HINT_AGAIN_SEC = 180    # 부른 방향을 모를 때의 긴 안내("'헤이 테미, 날 봐' 하고 불러 줘")는 이 시간에 한 번만
# 이 동작이 나가면 몸 방향이 바뀐다 → 깨움 방향(robot.wake)은 더 맞지 않는다
WAKE_CLEAR_ACTIONS = frozenset({"goto", "goto_mark", "follow", "backoff", "turn"})
HEAD_TILT = {"up": 30, "down": -15}
REMOTE_TILT_DEFAULT = -20     # 부모 원격 중 머리 각도 (Temi 가동 범위 약 -25~55, 앱이 자른다). env REMOTE_TILT_DEG 로 바꾼다
REMOTE_TILT_REST = 0          # 원격이 끝나면 정면


def remote_tilt_deg() -> int:
    """부모 원격 중 머리(화면) 각도 — 웹캠이 앞바닥·아이를 보게 숙인다. 잘못된 값이면 기본값."""
    raw = os.environ.get("REMOTE_TILT_DEG", "").strip()
    try:
        deg = int(float(raw)) if raw else REMOTE_TILT_DEFAULT
    except ValueError:
        return REMOTE_TILT_DEFAULT
    return max(-25, min(55, deg))
TURN_LINE = {360: "빙글!", -360: "빙글!", 180: "뒤로 돌게!", -180: "뒤로 돌게!", 90: "오른쪽으로 돌게!", -90: "왼쪽으로 돌게!"}
# 이 동작이 아이 명령 실행기 밖에서 나가면(안전·바구니 안내·부모 원격·귀가 맞이 등) robot.task 를 지운다 (apply)
ROBOT_MOVE_ACTIONS = frozenset({"goto", "backoff", "stop", "mark_here", "goto_mark", "follow", "look", "turn"})
CHAT_ALT = ("응, 듣고 있어! 더 얘기해 줄래?", "그렇구나. 그래서 어떻게 됐어?", "우와, 그랬구나!")
# 정해진 대답(갈 수 없는 곳 등)을 바로 또 말해야 할 때의 다른 문장 — 잡담 문장으로 바꾸면 갈 수 있는 곳 안내가 사라진다
FIXED_ALT = {
    intents.UNKNOWN_PLACE_LINE: "거기도 아직 몰라. " + intents.KNOWN_PLACES_LINE,
    intents.DANGER_PLACE_LINE: "거기도 위험해서 안 가. " + intents.KNOWN_PLACES_LINE,
    intents.WHICH_BASKET_LINE: "1번, 2번, 3번 바구니 중에 어디로 갈까?",
}
# 퀘스트 종류를 가리키는 낱말 — 말 속에 있으면 퀘스트를 고르는 말일 수 있다
QUEST_TYPE_WORDS = {"reading_quiz": ("독서", "책", "퀴즈", "읽"), "toy_rescue": ("장난감", "구조", "정리", "인형", "데려"),
                    "pack": ("가방", "챙기", "준비물")}
QUEST_WORDS = tuple(w for words in QUEST_TYPE_WORDS.values() for w in words)
# quest_select 에서 퀘스트를 고르는 말로 보는 낱말 — 이 밖의 말은 parse_choice 가 아니라 converse 로 (SPEC 12.4)
CHOICE_WORDS = ("아무거나", "아무거", "골라", "뭐부터", "뭐 먼저", "뭐먼저", "먼저 할", "부터 할", "부터 하", "첫 번째", "첫번째",
                "두 번째", "두번째", "세 번째", "세번째", "이거", "그거", "저거", "할래", "할게", "하자", "해볼래", "해 볼래", "시작", "추천",
                "뭐 할지", "뭘 할지", "뭐할지", "뭐 하지", "뭐하지")
CHILD_MOVE_KINDS = ("go", "go_and_back", "route")   # 아이가 말로 시킨 '어디로 가기' 작업 (SPEC 12.2·12.6)
ROUTE_ALL_FAILED_LINE = "길이 막혔나 봐. 여기 있을게."
# LLM converse 가 몸을 움직이는 의도로 답해도 아이 말 끝이 지난 일 꼴이면 대화로 본다 (SPEC 12.6)
PAST_GUARD_INTENTS = ("go", "go_and_back", "route", "come", "look", "turn", "head", "back", "away", "game", "purifier", "charge")
PAST_STORY_LINE = "그랬구나! 얘기해 줘서 고마워."
# LLM converse 가 call 로 답해도 걸지 않는 말: 부정·'전화기'·남의 말 (SPEC 15.5, 규칙)
CALL_NOT_RE = re.compile(r"지\s*마|지\s*말|(?:^|\s)(?:안|못)\s*(?:해|할|걸|하)|전화기|전화\s*번호|"
                         r"(?:엄마|아빠|할머니|할아버지|선생님)\s*(?:가|는|도|께서)\s.*(?:대|래|했어|했다|했는데|그랬)\s*$")
# 순찰 중 이 이유의 robot_failed 는 '그곳에 못 감'이 아니라 '로봇이 멈춤' → 다음 곳으로 가지 않고 끝낸다 (SPEC 12.6)
ROUTE_HALT_REASONS = ("stopped", "robot_not_ready")
ROUTE_HALT_LINE = {"stopped": "순찰을 멈췄어. 여기 있을게.", "robot_not_ready": "지금은 움직일 수가 없어. 여기 있을게."}
ROUTE_WHERE_LINE = "어디 어디 갈까? 거실·입구·아이 방이랑 1번, 2번, 3번 바구니에 갈 수 있어."
SIDE_STOP_LINE = "옆에서 다시 볼까?"
SIDE_STOP_REASON = "측면 확인 이동을 멈춰서 여기까지 했어요"
PUSH_AWAY_WINDOW_SEC = 10 * 60        # "저리 가"·"너 싫어"를 이 안에
PUSH_AWAY_NOTIFY_COUNT = 3            # 이만큼 들으면 부모 앱 알림 (SPEC 18.4)
PUSH_AWAY_NOTIFY_EVERY_SEC = 10 * 60  # 알림은 이 간격에 한 번까지
DISLIKE_ONLY = {"intent": "dislike_temi", "move": None, "dislike": True}
# 조금 긴 "너 싫어" 말이라도 이 낱말이 있으면 대답·거절 말일 수 있다 → 공감 말로 가로채지 않는다 (h_child_say 의 대답 읽기로)
DISLIKE_ASIDE_NOT_WORDS = ("여기까지", "그만", "끝낼", "끝내", "더 할", "더할", "계속", "하기도 싫", "하기도싫",
                           "다 했", "다했", "끝났", "다 넣었", "다넣었", "못 찾", "못찾", "힌트")


def _robot_busy(st: dict) -> bool:
    rb = st["robot"]
    return bool(rb.get("moving_to") or rb.get("task") or _parent_driving(st))


def _choice_like(st: dict, text: str) -> bool:
    """quest_select 의 말이 퀘스트 고르기인가: 퀘스트·책·준비물 낱말, 고르는 말('이거 할래'·'아무거나'), 짧은 응/아니.
    ("곰돌이 그렸어"처럼 장난감 이름만 나온 이야기는 고르기로 보지 않는다.)"""
    return _mentions_quest(st, text) or _has(text, CHOICE_WORDS) or short_answer(text) is not None


def _same_line(a: str, b: str) -> bool:
    return re.sub(r"\s+", " ", a or "").strip() == re.sub(r"\s+", " ", b or "").strip()


def _side_paused(st: dict) -> bool:
    """측면 관찰점으로 가다가 아이가 멈췄다 → "옆에서 다시 볼까?" 대답을 기다린다."""
    return _side_pending(st) and bool((st["toy_rescue"].get("observation") or {}).get("paused"))


def _side_paused_choices() -> list:
    return [choice("yes", "응, 다시 봐", "continue_quest"),
            choice("no", "여기까지 할래", "finish_partial", {"reason": SIDE_STOP_REASON})]


def _end_child_task(c: Ctx, why: str) -> Optional[str]:
    """퀘스트 시작·부모 원격 연결: 아이가 말로 시킨 작업을 끝낸다 (SPEC 12.1·12.2). 따라가기는 멈춘다.
    아이가 시킨 이동(go·go_and_back·route)이 아직 가는 중이면 그 위치를 돌려준다 — 부른 쪽이 이어받거나 멈춘다."""
    rb = c.st["robot"]
    t = rb.get("task")
    if not t:
        return None
    moving = rb.get("moving_to") if _child_moving(c.st) else None
    rb["task"] = None
    if t.get("kind") == "follow":
        c.robot_do("stop")          # beWithMe 는 멈출 때까지 계속 따라간다 → 서버가 잊기 전에 실제로 멈춘다
        rb["left_spot"] = True
    c.log("command", f"{why}: 말로 시킨 작업({t.get('kind')}) 끝")
    return moving


def _halt_child_move(c: Ctx, loc: Optional[str]) -> None:
    """_end_child_task 가 돌려준 이동을 아무도 이어받지 않았으면 멈춘다."""
    rb = c.st["robot"]
    if loc and rb.get("moving_to") == loc:
        c.robot_do("stop")
        rb["moving_to"] = None
        rb.pop("redirect", None)
        rb["left_spot"] = True
        c.log("command", f"말로 시킨 이동({loc}) 멈춤")


def _quiz_waiting(st: dict) -> bool:
    """독서 퀴즈 답을 듣는 중 — 이때 한 말은 명령보다 답으로 먼저 본다 (SPEC 12.1)."""
    q = active_quest(st)
    quiz = st["quiz"]
    return bool(st["phase"] == "quest_running" and q and q["type"] == "reading_quiz" and quiz.get("listening")
                and quiz.get("questions") and quiz["idx"] < len(quiz["questions"]))


def _mentions_quest(st: dict, text: str) -> bool:
    words = QUEST_WORDS + tuple(x for q in st["quests"] for x in (q.get("item_name"), q.get("book_title"), q.get("title")) if x)
    return _has(text, words) or _mentions_book(st, text)


def _mentions_book(st: dict, text: str) -> bool:
    """집에 있는 책 이름(한국어 제목·영어 표지·별명)이 나오나 (SPEC 4.4.2) — "세계일주 할래"를 다른 퀘스트 제안의 '응'으로 읽지 않게.
    짧은 별명은 독서 퀴즈의 고를 책 것만('80일') — '산타'·'수박'만으로는 퀘스트 이야기로 보지 않는다."""
    choice_books = {t for q in st["quests"] for t in _book_choices(q)}
    found = book_catalog.named_books(st, text, short_ok=False)
    if found:
        return True
    return any(t in choice_books for t, _, _ in book_catalog.named_books(st, text, short_ok=True))


def _last_temi(st: dict) -> str:
    h = st["dialog"].get("history") or []
    return next((x.get("text") or "" for x in reversed(h) if x.get("who") == "temi"), st["dialog"].get("temi_says") or "")


def _cmd_reply(c: Ctx, text: str, tail: bool = True) -> None:
    """명령 대답. 화면에 선택지(대답을 기다리는 질문)가 있거나, 퀴즈 답을 듣는 중이거나, 퀘스트·준비물·통화 중이면
    화면(temi_says)은 그대로 두고 말만 한다 — 퀘스트 안내·준비물 질문이 사라지지 않고 '다시 말해 줘'도 그 안내를 다시 말한다.
    tail=False: 바로 끝나는 동작(돌기·멈춤·고개·날 봐)의 대답 — 퀘스트 제안 꼬리를 붙이지 않는다("빙글! ○○부터 해볼까?"는 재촉이다)."""
    st = c.st
    if tail:
        text = _with_offer_tail(st, text, standing=True)   # 살아 있는 퀘스트 제안을 뒤에 짧게 다시 (SPEC 16.2)
    if st["dialog"].get("choices") or _quiz_waiting(st) or st["phase"] in ("quest_running", "supplies") or st["overlay"] == "call":
        speak_only(st, text, c.events)
    else:
        c.say(text)


def _set_task(c: Ctx, kind: str, to: Optional[str] = None, **extra: Any) -> dict:
    t = {"kind": kind, "to": to, "step": "going", "at": iso(c.now)}
    t.update(extra)
    c.st["robot"]["task"] = t
    return t


def _child_moving(st: dict) -> bool:
    """지금 이동이 아이가 시킨 이동(go·go_and_back·route)인가."""
    rb = st["robot"]
    t = rb.get("task")
    return bool(t and t.get("kind") in CHILD_MOVE_KINDS and rb.get("moving_to") and rb["moving_to"] in (t.get("to"), HERE))


def _drop_move(c: Ctx) -> None:
    """가던 이동을 놓는다(새 명령이 이어받음). 위치는 더 믿지 않는다."""
    rb = c.st["robot"]
    if rb.get("moving_to"):
        rb["left_spot"] = True
    rb["moving_to"] = None
    rb.pop("redirect", None)


def _cmd_stop(c: Ctx, quiet: bool = False) -> None:
    """멈춰: 정지 + 진행 중 명령 작업 취소 (SPEC 12.2). quiet: 안전 화면 중이라 말하지 않는다."""
    st = c.st
    rb = st["robot"]
    t = rb.get("task")
    side = rb.get("moving_to") == "toy_box_side" and _side_pending(st)
    if rb.get("moving_to") or (t and t.get("kind") == "follow"):
        rb["left_spot"] = True
    c.task_do("stop")
    rb["moving_to"] = None
    rb.pop("redirect", None)
    rb["task"] = None
    c.log("command", "멈춰 → 정지" + (" (안전 화면 중)" if quiet else ""))
    if side and not quiet:
        # 측면 관찰점으로 가다가 멈췄다 → 이동 실패(부분 완료)로 끝내지 않고 다시 볼지 묻는다 (SPEC 11·12.2)
        st["toy_rescue"]["observation"]["paused"] = True
        c.log("observe", "측면 관찰 이동을 아이가 멈춤 → 다시 볼지 물어요")
        c.say(f"멈췄어. {SIDE_STOP_LINE}", choices=_side_paused_choices(), listen=True)
        return
    if not quiet:
        _cmd_reply(c, "멈췄어.", tail=False)


def _cmd_repeat(c: Ctx) -> None:
    """마지막 Temi 말을 다시 (화면·듣기 상태는 그대로)."""
    text = c.st["dialog"].get("temi_says") or ""
    c.log("command", "다시 말해 줘")
    if text:
        speak_only(c.st, text, c.events)


# ---------------------------------------------------------------- "뒤로 가"·"저리 가"·"너 싫어" (SPEC 18)
def _run_push_away(c: Ctx, push: dict) -> None:
    """push = {"move": "back"|"away"|None, "dislike": bool} (intents.push_away, 또는 LLM 의 back·away).
    - back·away: 따라가기·바라보기·말로 시킨 이동이면 먼저 멈추고 backoff(제자리에서 조금 뒤로). 퀘스트·제안·질문은 그대로.
      안전 화면·긴급·안전 모드·부모 원격 중이면 움직이지 않고 말만, 서버가 보낸 이동(바구니 안내·귀가 맞이)은 끊지 않는다.
    - dislike(너 싫어): 움직이지 않고 공감하는 말(돌려 가며). 거절 화면·거절 횟수 없음, 열려 있던 질문은 지우지 않는다.
    - away·dislike 는 부모 알림을 위해 센다(18.4). 대답은 화면에 질문이 있으면 말만 한다(_cmd_reply) — 제안 꼬리는 붙이지 않는다."""
    st = c.st
    rb = st["robot"]
    move, dislike = push.get("move"), bool(push.get("dislike"))
    if move == "away" or dislike:
        _count_push_away(c)
    if _robot_held(st):
        # 안전 질문·안내가 화면에 남도록 화면(temi_says·버튼)과 듣기 상태는 바꾸지 않고 말만 한다
        c.log("push_away", f"{move or '싫어'} — 안전 상황·부모 원격 중이라 움직이지 않음")
        speak_only(st, wording.STAY_LINE if move else wording.dislike_line(st), c.events)
        return
    if move and rb.get("moving_to") and not _child_moving(st):
        # 서버가 보낸 이동(바구니 안내·귀가 맞이·앞장서 돌아가기)을 끊지 않는다 — '날 봐'·'돌아'와 같다 (SPEC 12.2).
        # 대답은 이미 가고 있으니 거기서 기다리겠다는 말 — '도착하면 다시 말해 줘'(밀어내는 말을 또 하라는 뜻)는 쓰지 않는다
        c.log("push_away", f"{move} — 서버 이동({rb['moving_to']}) 중이라 물러나지 않음")
        _cmd_reply(c, wording.push_moving_line(wording.toward(wording.place_word(rb["moving_to"])), dislike), tail=False)
        return
    if move:
        _halt_for_backoff(c)
        c.task_do("backoff")
        c.log("push_away", f"{'저리 가' if move == 'away' else '뒤로 가'}{' + 싫어' if dislike else ''} → 물러나기")
        line = wording.AWAY_DISLIKE_LINE if dislike else wording.AWAY_LINE if move == "away" else wording.BACK_LINE
    else:
        c.log("push_away", "너 싫어 → 공감 (거절 화면 없음)")
        line = wording.dislike_line(st)
    _cmd_reply(c, line, tail=False)
    if move == "away" or dislike:
        set_listen(st, True, c.events)      # 다시 부를 수 있게 듣기는 켜 둔다 (SPEC 18.2·18.3)


def _answer_phase(st: dict) -> bool:
    """아이 말을 대답·거절·퀘스트 말로 먼저 읽는 때: 귀가 맞이 기분 질문·준비물·퀘스트 고르기·퀘스트 중·거절 화면·전화 제안.
    이때 조금 긴 "너 싫어"는 그 대답으로 읽히기 쉽다. 그 밖(대기·끝난 뒤·쉬는 중)은 converse(LLM)가 맥락으로 본다 (SPEC 18.5)."""
    offer = st["dialog"].get("pending_offer") or {}
    return (st["phase"] in ("greeting", "supplies", "quest_select", "quest_running")
            or (st["overlay"] == "refusal" and st["phase"] != "break") or offer.get("kind") == "call")


def _dislike_aside(st: dict, text: str) -> bool:
    """규칙(push_away)이 다 덮지 못한 조금 긴 "너 싫어" 말("너 싫어 바보야"·"너 싫다고 했잖아"·"너 진짜 싫어 죽겠어")을
    대답 대기·퀘스트 단계에서 "너 싫어"로 본다 — 퀘스트 제안·'더 할래?'의 '싫어'나 거절(10.4)로 읽지 않는다 (SPEC 18.3·18.5).
    퀘스트 이름·끝내기·계속 말·하기 자체를 거절하는 말("너 싫어 하기 싫어")이 함께 있으면 아니다(대답·거절로 읽는다)."""
    if not _answer_phase(st) or not intents.dislike_said(text):
        return False
    return not (_mentions_quest(st, text) or _has(text, DISLIKE_ASIDE_NOT_WORDS) or intents.total_refusal(text))


def _halt_for_backoff(c: Ctx) -> None:
    """물러나기 전에 따라가기·바라보기·말로 시킨 이동을 멈춘다 (서버 이동은 부르는 쪽이 먼저 걸렀다)."""
    rb = c.st["robot"]
    t = rb.get("task")
    if not t and not rb.get("moving_to"):
        return
    if rb.get("moving_to") or (t and t.get("kind") == "follow"):
        rb["left_spot"] = True
    c.task_do("stop")
    rb["moving_to"] = None
    rb.pop("redirect", None)
    rb["task"] = None


def _count_push_away(c: Ctx) -> None:
    """"저리 가"·"너 싫어"를 들은 시각을 쌓고, 10분 안에 3번이면 부모 앱 알림 (10분에 한 번까지, SPEC 18.4)."""
    d = c.st["dialog"]
    heard = [a for a in d.get("push_away") or [] if _secs_since(a, c.now) <= PUSH_AWAY_WINDOW_SEC] + [iso(c.now)]
    d["push_away"] = heard
    if len(heard) < PUSH_AWAY_NOTIFY_COUNT:
        return
    last = d.get("push_away_notified_at")
    if last and _secs_since(last, c.now) < PUSH_AWAY_NOTIFY_EVERY_SEC:
        return
    d["push_away_notified_at"] = iso(c.now)
    name = (c.st.get("child") or {}).get("name") or "아이"
    c.notify("warning", "기분 확인", wording.push_away_note(name))
    c.log("push_away", f"10분 안에 {len(heard)}번 → 부모 알림")


# ---------------------------------------------------------------- 가위바위보·묵찌빠 (SPEC 19)
GAME_PHASES = ("idle", "quest_select", "done", "mission_clear", "parent_home")   # 게임을 할 수 있는 단계 (19.3, 엄마 귀가 뒤도)


def _game_open(st: dict) -> bool:
    """게임을 시작·이어 갈 수 있는가: 대기·퀘스트 고르기·끝난 뒤이고 다른 화면(통화·안전·거절)·안전 모드가 없을 때."""
    return (st["phase"] in GAME_PHASES and st["overlay"] is None and not _safety_up(st)
            and not st["safety"].get("safety_mode") and not active_quest(st))


def _game_deal(st: dict, g: dict) -> None:
    """다음 판 Temi 손을 지금(아이 말 전에) 정해 서버 안에만 둔다 (19.2)."""
    st.setdefault(PRIVATE_KEY, {})["game"] = {"round": int(g["round"]) + 1, "hand": game.pick_hand()}


def _game_forget(st: dict) -> None:
    priv = st.get(PRIVATE_KEY)
    if priv and "game" in priv:
        priv.pop("game")
        if not priv:
            st.pop(PRIVATE_KEY)


def _game_temi_hand(c: Ctx, g: dict) -> str:
    """미리 정해 둔 이번 판 Temi 손. 없으면(서버 밖에서 상태를 만든 경우) 지금 정한다 — 손은 기록에 남기지 않는다."""
    sec = (c.st.get(PRIVATE_KEY) or {}).get("game") or {}
    if sec.get("round") == int(g["round"]) + 1 and sec.get("hand") in game.HANDS:
        return sec["hand"]
    c.log("game", "미리 정한 Temi 손이 없어 지금 정함")
    return game.pick_hand()


def _game_name(st: dict) -> str:
    return (st.get("child") or {}).get("name") or "친구"


def _game_say(c: Ctx, line: str, listen: bool = True) -> None:
    """게임 말. 화면의 다른 버튼(「시작」·남은 퀘스트 하기)은 두고 제안(응/다른 거·전화 응/아니)은 지운다 — 게임 중에 재촉하지 않는다."""
    keep = [ch for ch in c.st["dialog"].get("choices") or [] if ch.get("cmd") != "offer_answer"]
    c.say(line, choices=keep or None, listen=listen)


def _show_hand(c: Ctx, hand: Optional[str] = None, shake: bool = False) -> None:
    """가위바위보 서보 손 (SPEC 21.2): 시작·다음 판 부르기 → (None, 흔들기), 판정 → Temi 손, 끝 → None.
    Temi 손은 판정 때(아이 손을 들은 뒤)만 넣는다 — 공개 전에는 손 장치에도 보내지 않는다 (19.2·21.1)."""
    c.robot.append(game.hand_action(hand, shake))


def _game_chant(st: dict, text: str) -> bool:
    """게임 중의 외침만("가위바위보!"·"하나 둘 셋") — 지금 게임의 다음 판 부르기. 묵찌빠도 공격을 가위바위보로 정하니
    "가위바위보!"는 묵찌빠의 외침이다. 가위바위보 중의 "묵찌빠!"만 바꾸자는 말(시작 말)로 둔다."""
    g = st.get("game")
    if not g or not game.chant_only(text):
        return False
    kind = game.start_kind(text)
    return kind is None or kind == g["kind"] or g["kind"] == "mjb"


def _game_again(c: Ctx, g: dict) -> None:
    """다음 판 부르기 ("좋아! 가위, 바위, 보!"). 바로 앞에 같은 말을 했으면 되풀이하지 않고 손을 말해 달라고 묻는다 (SPEC 12)."""
    line = wording.game_again_line(g)
    if _same_line(_last_temi(c.st), line):
        line = wording.game_ask_line(g)
    _game_say(c, line)
    _show_hand(c, None, shake=True)


def _mjb_rps_throw(st: dict, g: dict, kind: str) -> bool:
    """묵찌빠의 공격 정하기 판에 "가위바위보 하자" — Temi 가 막 가위바위보를 부른 뒤라 지금 판을 같이 하자는 말이다."""
    last = _last_temi(st).rstrip()
    return (g["kind"] == "mjb" and kind == "rps" and g.get("attacker") is None
            and wording.is_game_line(last) and not last.endswith(wording.GAME_MORE))


def _game_start(c: Ctx, kind: Optional[str]) -> bool:
    """SPEC 19.3. 시작했거나 지금은 못 한다고 답했으면 True. 거절 이유 화면·통화·안전 화면이면 False(그 화면의 말로 읽는다).
    게임 중에 다른 게임을 하자 → 하던 게임의 끝 말("재밌었다! …")을 먼저 하고 바꾼다 — 점수를 말없이 버리지 않는다."""
    st = c.st
    kind = kind if kind in game.KINDS else "rps"
    if st["overlay"] == "call" or _safety_up(st) or (st["overlay"] == "refusal" and st["phase"] != "break"):
        return False
    q = active_quest(st)
    if st["phase"] == "quest_running" and q:
        c.log("game", "퀘스트 중이라 게임은 끝나고")
        _cmd_reply(c, wording.GAME_LATER_LINE, tail=False)
        return True
    if not _game_open(st):
        if st["phase"] in ("greeting", "supplies"):
            tail = _question_tail(st)
            _cmd_reply(c, f"{wording.GAME_FIRST_LINE} {tail}" if tail else wording.GAME_FIRST_LINE, tail=False)
        else:
            _cmd_reply(c, wording.game_not_now_line(kind), tail=False)
        c.log("game", f"지금은 게임을 시작하지 않음 ({st['phase']})")
        return True
    old = st.get("game")
    if old and (old["kind"] == kind or _mjb_rps_throw(st, old, kind)):
        c.log("game", "게임 중에 또 하자 → 다음 판 부르기")
        _game_again(c, old)
        return True
    lead = ""
    if old:
        c.log("game", f"{wording.GAME_NAME[old['kind']]} → {wording.GAME_NAME[kind]} 바꿈")
        lead = wording.game_end_line(old, _game_name(st)) if int(old.get("round") or 0) else ""
    g = game.new_game(kind, iso(c.now))
    st["game"] = g
    _game_deal(st, g)
    c.log("game", f"{wording.GAME_NAME[kind]} 시작")
    _game_say(c, f"{lead} {wording.game_start_line(kind)}".strip())
    _show_hand(c, None, shake=True)      # 다른 게임으로 바꿀 때도 이 한 동작이 하던 게임의 손을 내린다 (hand None)
    return True


def _game_play(c: Ctx, hand: str) -> None:
    st = c.st
    g = st["game"]
    temi = _game_temi_hand(c, g)
    new, out = game.play(g, hand, temi)
    st["game"] = new
    _game_deal(st, new)                  # 다음 판 Temi 손을 바로 새로 정한다 (19.4)
    name = _game_name(st)
    c.log("game", f"{wording.GAME_NAME[new['kind']]} {new['round']}판: {name} {wording.HAND_WORD[hand]} / "
                  f"Temi {wording.HAND_WORD[temi]} → {out['result']}" + (f" (점수 {out['point']})" if out["point"] else ""))
    _game_say(c, wording.game_result_line(new, out, name))
    _show_hand(c, temi)                  # 공개 — 결과 말과 같은 응답 (21.2)


def _game_after_silence(c: Ctx) -> None:
    """2분 동안 말이 없어 말 없이 끝낸 뒤의 화면 (19.5 보강): 게임 말("… 한 판 더?")을 남기지 않는다.
    고르기 화면이면 퀘스트 제안을 말 없이 되살리고(버튼·듣기), 아니면 게임 말을 지우고 듣기를 끈다."""
    st = c.st
    if st["phase"] == "quest_select" and _offer_quest(c, quiet=True):
        return
    if wording.is_game_line(st["dialog"].get("temi_says") or ""):
        st["dialog"]["temi_says"] = ""
    set_listen(st, False, c.events)


def _game_end(c: Ctx, why: str, line: bool = True) -> None:
    """게임 끝. line: 끝 말에 대한 대답("재밌었다! 지우 2승, 나 1승.") — 고르기 화면이면 이어서 퀘스트를 다시 제안한다."""
    st = c.st
    g = st.get("game")
    st["game"] = None
    _game_forget(st)
    if not g:
        return
    c.log("game", f"{wording.GAME_NAME.get(g.get('kind'), '게임')} 끝: {why}")
    _show_hand(c, None)                  # 어떻게 끝나든 한 번 — 올려 둔 지시봉을 내린다 (21.2)
    if not line:
        return
    end = wording.game_end_line(g, _game_name(st))
    if st["phase"] == "quest_select" and _offer_quest(c, lead=end):
        return
    _game_say(c, end, listen=False)


def _game_turn(c: Ctx, text: str) -> bool:
    """게임 중의 아이 말 (19.4·19.5): 손 → 판정, 끝 말·그만하자는 말("더 안 할래") → 끝, 외침만("가위바위보!") → 다음 판 부르기.
    Temi 의 마지막 말이 게임 말이면 '아니' → 끝, '응'·"한 판 더" → 다음 판, "음" 같은 짧은 말 → 한 번 다시 묻기.
    처리했으면 True, 그 밖의 말(질문·명령·이야기)은 False → 평소대로. 그만하자는 말에 퀘스트 이름이 있으면("그만하고 책 할래")
    여기서 끝내지 않고 아래 고르기로 보낸다(그 퀘스트가 시작되면 게임은 말 없이 끝난다)."""
    st = c.st
    g = st["game"]
    hand = game.read_hand(text)
    if hand:
        _game_play(c, hand)
        return True
    if game.end_said(text) or (game.stop_said(text) and not _mentions_quest(st, text)):
        _game_end(c, "끝 말")
        return True
    if game.chant_only(text):
        _game_again(c, g)
        return True
    last = _last_temi(st)
    if not wording.is_game_line(last):
        return False
    if game.no_said(text):
        _game_end(c, "한 판 더 → 아니")
        return True
    if game.again_said(text):
        _game_again(c, g)
        return True
    ask = wording.game_ask_line(g)
    if game.filler(text) and not _same_line(last, ask):
        _game_say(c, ask)
        return True
    return False


def _status_line(st: dict) -> str:
    """남은 퀘스트 kid_title·점수·목표로 규칙 답 (SPEC 12.2 status)."""
    sc = st["score"]
    act = active_quest(st)
    act = act if act and act["status"] == "active" else None
    left = [wording.kid_title(st, q) for q in pending_quests(st)]
    parts = []
    if act:
        parts.append(f"지금은 {wording.kid_title(st, act)} 하는 중이야.")
        g = st["toy_rescue"].get("guide") if act["type"] == "toy_rescue" else None
        if g:
            parts.append(f"{wording.obj(_toy_name(st, g))} {_box_label(g['box'])}에 넣으면 돼.")
    if left:
        parts.append(("그다음 " if act else "") + f"{wording.subject(wording.join_and(left))} 남았어.")
    elif not act:
        parts.append("오늘 할 일은 다 끝났어!")
    today, goal = sc["today"], sc["goal"]
    parts.append(f"지금 {today}점이야." + (f" 목표는 {goal}점!" if today < goal else " 목표 점수를 다 모았어!"))
    return " ".join(parts)


def _run_intent(c: Ctx, res: dict, text: str) -> bool:
    """의도를 서버 허용 목록대로만 실행한다 (SPEC 12.1·12.2). 실행했거나 안 되는 이유를 답했으면 True, chat 이면 False.
    안전 화면 중에는 부르지 않는다(멈춤만 h_child_say·h_llm_converse 가 따로 처리)."""
    st = c.st
    rb = st["robot"]
    intent = res.get("intent")
    if intent not in intents.INTENTS or intent == "chat":
        return False
    if intent == "stop":
        _cmd_stop(c)
        return True
    if intent == "repeat":
        _cmd_repeat(c)
        return True
    if intent == "status":
        c.log("command", "남은 할 일 묻기")
        if not _offer_status(c):     # 퀘스트 고르기 화면이면 이름을 말하고 첫 퀘스트를 제안한다 (SPEC 16.2)
            _cmd_reply(c, _status_line(st))
        return True
    if intent == "call":
        return _run_call(c, res.get("who"))
    if intent == "charge":                  # 충전하러 홈베이스로 (SPEC 23.2) — 퀘스트 중이면 미루고, 안전 상황·원격이면 안 간다
        return _run_charge(c, "child")
    if intent == "purifier":                # 공기청정기 (SPEC 20.5) — 아이 명령과 같은 규칙으로 서버가 다시 본다
        on = res.get("purifier_on")
        c.log("air", "LLM: 공기청정기 " + ("켜기" if on is True else "끄기" if on is False else "상태 묻기"))
        _purifier_by_child(c, on if isinstance(on, bool) else None)
        return True
    if intent == "game":                    # 가위바위보·묵찌빠 (SPEC 19.3) — 시작하지 못하는 화면이면 False (아래 순서대로)
        return _game_start(c, res.get("game_kind"))
    if intent in intents.PUSH_INTENTS:      # 뒤로 가·저리 가 (SPEC 18) — 퀘스트 중에도 된다(제자리에서 조금)
        _run_push_away(c, {"move": intent, "dislike": intents.dislike_temi_in(text)})
        return True
    if intent == "head":
        d = res.get("dir") if res.get("dir") in HEAD_TILT else "up"
        c.robot_do("tilt", deg=HEAD_TILT[d])
        c.log("command", f"고개 {d}")
        _cmd_reply(c, "이렇게?", tail=False)
        return True
    if intent in intents.MOVE_INTENTS:
        if rb.get("remote_connected"):
            c.log("command", f"이동 명령 거절({intent}): 부모 원격 조종 중")
            _cmd_reply(c, f"지금은 {wording.subject(rb.get('remote_by') or '엄마')} 나를 움직이고 있어.")
            return True
        q = active_quest(st)
        if st["phase"] == "quest_running" and q:
            c.log("command", f"이동 명령 거절({intent}): 퀘스트 중")
            _cmd_reply(c, f"지금은 {wording.kid_title(st, q)} 하는 중이라 여기 있을게. 다 하고 같이 가자!")
            return True
    if intent in ("look", "turn"):
        if rb.get("moving_to") and not _child_moving(st):
            # 서버가 보낸 이동(바구니 안내·귀가 맞이·부모 원격)을 끊지 않는다
            _cmd_reply(c, f"지금은 {wording.toward(wording.place_word(rb['moving_to']))} 가는 중이야. 도착하면 다시 말해 줘!")
            return True
        _drop_move(c)
        if intent == "look":
            known, turn = _look_turn(c)      # "헤이 테미"가 들린 쪽으로 (SPEC 16.4, 실험)
            c.task_do("look", turn=turn)
            _set_task(c, "look", **({"turn": turn} if turn is not None else {}))
            c.log("command", "날 봐 → look" + (f" (부른 쪽으로 {turn}도)" if turn is not None else "" if known else " (부른 방향 모름)"))
            _cmd_reply(c, _look_line(c, known), tail=False)
        else:
            deg = intents.normalize_deg(res.get("deg"))
            c.task_do("turn", deg=deg)
            rb["task"] = None
            c.log("command", f"돌기 {deg}도" + (" (춤)" if "춤" in (text or "") else ""))
            _cmd_reply(c, "빙글빙글!" if "춤" in (text or "") else TURN_LINE[deg], tail=False)   # "춤 춰 줘" → 한 바퀴 (SPEC 14.5)
        return True
    if intent == "come":
        _drop_move(c)
        c.task_do("follow")
        _set_task(c, "follow")
        rb["left_spot"] = True   # 따라다니면 저장 위치 이름은 더 맞지 않는다
        c.log("command", "이리 와 → follow")
        _cmd_reply(c, "응, 따라갈게!")
        return True
    if intent == "route":
        return _run_route(c, res, text)
    # go / go_and_back
    to = intents.place_key(res.get("to")) or intents.parse(text).get("to")
    if to not in intents.CHILD_GO_TARGETS:
        c.log("command", f"갈 수 없는 곳: {res.get('to')!r}")
        _cmd_reply(c, _no_place_line({to}))
        return True
    return _run_go(c, intent, to, text)


def _no_place_line(keys: set) -> str:
    """갈 수 있는 곳이 없을 때의 대답: 위험한 곳 > 번호 없는 바구니 > 모르는 곳."""
    if keys & {"?danger", "kitchen_watch"}:
        return intents.DANGER_PLACE_LINE
    if keys & {"?basket", "toy_box"}:
        return intents.WHICH_BASKET_LINE
    return intents.UNKNOWN_PLACE_LINE


def _stop_word(loc: str, text: str) -> str:
    """Temi 가 말할 곳 이름. 아이가 '입구'라고 했으면 현관 대신 '입구'."""
    return "입구" if loc == "entrance" and "입구" in (text or "") else wording.place_word(loc)


def _run_go(c: Ctx, intent: str, to: str, text: str, note: str = "") -> bool:
    """go / go_and_back 실행 (SPEC 12.2). note: 덧붙일 말(순찰에서 뺀 곳 안내 등)."""
    rb = c.st["robot"]
    word = _stop_word(to, text)
    tail = f" {note}" if note else ""
    if rb.get("location") == to and not rb.get("moving_to") and not rb.get("left_spot"):
        rb["task"] = None
        _cmd_reply(c, f"여기가 벌써 {wording.copula(word)}!{tail}")
        return True
    origin = rb.get("location") if not rb.get("moving_to") and not rb.get("left_spot") else None
    if intent == "go_and_back":
        c.task_do("mark_here")
        _send_goto(c, to, own=True)
        _set_task(c, "go_and_back", to, word=word, origin=origin)
        c.log("command", f"{to} 갔다가 돌아오기")
        _cmd_reply(c, f"{word}에 갔다가 금방 올게!{tail}")
    else:
        _send_goto(c, to, own=True)
        _set_task(c, "go", to, word=word)
        c.log("command", f"{to}(으)로 가기")
        _cmd_reply(c, f"응, {wording.toward(word)} 갈게!{tail}")
    return True


# ---------------------------------------------------------------- 여러 곳을 순서대로 (SPEC 12.6)
def _route_names(stops: list, words: list) -> str:
    """'1번, 2번, 3번 바구니' (모두 바구니) 또는 '거실, 입구'."""
    if all(s.startswith("toy_box") and s[-1].isdigit() for s in stops):
        return ", ".join(f"{s[-1]}번" for s in stops) + " 바구니"
    return ", ".join(words)


def _route_drop_note(dropped: list, single: bool) -> str:
    """빼는 곳 안내: "주방은 위험해서 빼고 갈게." (한 곳만 남아 go 가 되면 "… 안 가.")."""
    if not dropped:
        return ""
    names: list[str] = []
    for key, w in dropped:
        n = w or wording.PLACE_WORD.get(key) or "거기"
        if n not in names:
            names.append(n)
    reasons = {intents.ROUTE_DROP_REASON.get(k, "못 가는 곳이라") for k, _ in dropped}
    reason = reasons.pop() if len(reasons) == 1 else "못 가는 곳이라"
    return f"{wording.topic(wording.join_and(names))} {reason} {'안 가' if single else '빼고 갈게'}."


def _run_route(c: Ctx, res: dict, text: str) -> bool:
    """route {stops, back} 실행 (SPEC 12.6). 허용 목록만 남기고(빼는 곳은 말해 준다) 2곳 미만이면 go/go_and_back 또는 거절.
    이미 첫 곳에 서 있으면 "○○ 확인!" 하고 다음 곳으로. back 이면 출발 전에 mark_here (끝나고 goto_mark)."""
    st = c.st
    rb = st["robot"]
    raw, words, back = res.get("stops"), res.get("words"), bool(res.get("back"))
    if not isinstance(raw, list) or not raw:
        r = intents.rule_route(text)          # LLM 이 곳 목록을 주지 않았다 → 규칙으로 한 번 더
        raw, words, back = (r["stops"], r["words"], back or r["back"]) if r else ([], None, back)
    plan = intents.route_plan(raw, words)
    back = back or plan["back"]
    stops = plan["stops"]
    if not stops:
        c.log("command", f"순찰: 갈 수 있는 곳이 없음 {raw!r}")
        _cmd_reply(c, _no_place_line({k for k, _ in plan["dropped"]}) if plan["dropped"] else ROUTE_WHERE_LINE)
        return True
    if len(stops) < intents.ROUTE_MIN:
        c.log("command", f"순찰: 갈 수 있는 곳이 한 곳뿐 → {'go_and_back' if back else 'go'} {stops[0]}")
        return _run_go(c, "go_and_back" if back else "go", stops[0], text, note=_route_drop_note(plan["dropped"], True))
    words_said = [_stop_word(s, text) for s in stops]
    origin = rb.get("location") if not rb.get("moving_to") and not rb.get("left_spot") else None
    i, done, first = 0, [], ""
    if origin == stops[0]:
        i, done, first = 1, [0], f"{words_said[0]} 확인!"   # 이미 첫 곳 → 알리고 다음 곳으로
    if back:
        c.task_do("mark_here")
    _send_goto(c, stops[i], own=True)
    _set_task(c, "route", stops[i], stops=stops, i=i, back=back, words=words_said, origin=origin, done=done, failed=[])
    c.log("command", f"순찰 {' → '.join(stops)}" + (" → 아까 그 자리" if back else "") + (f" (뺀 곳 {plan['dropped']})" if plan["dropped"] else ""))
    parts = [f"응! {_route_names(stops, words_said)} 순서대로 {'돌고 다시 올게' if back else '돌게'}!",
             _route_drop_note(plan["dropped"], False), "다섯 곳까지만 갈게." if plan["truncated"] else "", first]
    _cmd_reply(c, " ".join(x for x in parts if x))
    return True


def _route_next(c: Ctx, t: dict, j: int, line: str) -> None:
    """순찰의 다음 곳(j)으로. 말과 이동을 한 번에 (SPEC 12.6). 끝이면 "순찰 끝!" (back 이면 아까 그 자리로)."""
    rb = c.st["robot"]
    stops = t.get("stops") or []
    if j < len(stops):
        t.update(i=j, to=stops[j], step="going", at=iso(c.now))
        _send_goto(c, stops[j], own=True)
        c.log("command", f"순찰 다음: {stops[j]} ({j + 1}/{len(stops)})")
        _cmd_reply(c, line)
        return
    if not t.get("done"):
        rb["task"] = None
        c.log("command", "순찰: 한 곳도 못 감")
        _cmd_reply(c, ROUTE_ALL_FAILED_LINE)
        return
    if t.get("back"):
        c.task_do("goto_mark", location=HERE)
        rb["moving_to"] = HERE
        t.update(step="returning", at=iso(c.now))
        c.log("command", "순찰 끝 → 아까 그 자리로")
        _cmd_reply(c, f"{line} 순찰 끝! 이제 돌아갈게.".strip())
        return
    rb["task"] = None
    c.log("command", "순찰 끝")
    _cmd_reply(c, f"{line} 순찰 끝!".strip())


def _route_word(t: dict, i: int) -> str:
    words = t.get("words") or []
    return words[i] if i < len(words) else wording.place_word((t.get("stops") or [None] * (i + 1))[i])


def _route_stale(st: dict, loc: Optional[str]) -> bool:
    """순찰 중 이미 지난 곳의 늦은 도착·실패 보고인가 — 순찰을 앞당기지도, 가는 중인 이동을 지우지도 않는다 (SPEC 12.6)."""
    rb = st["robot"]
    t = rb.get("task")
    if not t or t.get("kind") != "route" or not loc:
        return False
    returning = t.get("step") == "returning"
    expect = HERE if returning else t.get("to")
    if loc == expect or rb.get("moving_to") != expect:
        return False
    stops = t.get("stops") or []
    passed = stops if returning else stops[: int(t.get("i") or 0)]
    return loc in passed


def _task_arrived(c: Ctx, loc: str) -> bool:
    """robot_arrived 로 말로 시킨 이동을 이어 간다 (SPEC 12.2·12.6). 처리했으면 True."""
    st = c.st
    rb = st["robot"]
    t = rb.get("task")
    if not t or t.get("kind") not in CHILD_MOVE_KINDS:
        return False
    if st["phase"] == "quest_running" and active_quest(st):
        # 퀘스트 중에는 아이 이동 명령을 잇지 않는다(돌아오기 이동 금지, SPEC 12.1) — 도착은 퀘스트(바구니 안내 등)가 받는다
        rb["task"] = None
        c.log("command", f"퀘스트 중이라 말로 시킨 이동은 여기서 끝: {loc}")
        return False
    if t["kind"] == "route" and t.get("step") == "going":
        if loc != t.get("to"):
            return False
        i = int(t.get("i") or 0)
        t.setdefault("done", []).append(i)
        _route_next(c, t, i + 1, f"{_route_word(t, i)} 확인!")   # 도착 말 + 다음 곳 이동을 한 번에
        return True
    word = t.get("word") or wording.place_word(t.get("to"))
    if t.get("step") == "going" and loc == t.get("to"):
        if t["kind"] == "go":
            rb["task"] = None
            c.log("command", f"도착: {loc}" + (" (충전하러)" if t.get("charge") else ""))
            if t.get("charge"):
                _cmd_reply(c, battery.ARRIVED_LINE, tail=False)   # "홈베이스야!" 대신 (SPEC 23.2)
            else:
                _cmd_reply(c, f"{wording.copula(word)}!")
        else:
            c.task_do("goto_mark", location=HERE)
            rb["moving_to"] = HERE
            t["step"] = "returning"
            t["at"] = iso(c.now)
            c.log("command", f"{loc} 도착 → 아까 그 자리로")
            _cmd_reply(c, f"{word} 도착! 이제 돌아갈게.")
        return True
    if t["kind"] in ("go_and_back", "route") and t.get("step") == "returning" and loc == HERE:
        rb["task"] = None
        if t.get("origin"):
            rb["location"] = t["origin"]   # 출발할 때 이름 있는 자리에 서 있었으면 그 이름으로
        c.log("command", "다녀왔어")
        _cmd_reply(c, "다녀왔어!")
        return True
    return False


def _task_failed(c: Ctx, loc: Optional[str], reason: str) -> bool:
    """robot_failed 로 말로 시킨 이동이 끝났다 (going 실패면 돌아오기 시도 안 함, SPEC 12.2). 처리했으면 True.
    순찰(route)은 한 곳을 못 가도 다음 곳으로 이어 간다 (SPEC 12.6)."""
    rb = c.st["robot"]
    t = rb.get("task")
    if not t or t.get("kind") not in CHILD_MOVE_KINDS:
        return False
    if t["kind"] == "route" and t.get("step") == "going":
        if loc != t.get("to"):
            return False
        i = int(t.get("i") or 0)
        t.setdefault("failed", []).append(i)
        rb["left_spot"] = True
        if reason.startswith(ROUTE_HALT_REASONS):
            # 그곳에 못 가는 게 아니라 로봇이 멈췄다(앱이 가려져 Temi 가 이동을 멈춤 — 서버의 멈춤은 task 를 먼저 지운다) 또는
            # 움직일 준비가 안 됐다 → 다음 곳으로 가지 않고 순찰을 끝낸다 (SPEC 12.6)
            rb["task"] = None
            c.log("command", f"순찰 멈춤: {loc} ({reason})")
            _cmd_reply(c, ROUTE_HALT_LINE.get(reason.split(":")[0], ROUTE_HALT_LINE["stopped"]))
            return True
        word = _route_word(t, i)
        last = i + 1 >= len(t.get("stops") or [])
        c.log("command", f"순찰: {loc} 못 감 ({reason})")
        _route_next(c, t, i + 1, f"{word}에는 못 갔어." if last else f"{word}에는 못 갔어. 다음으로 갈게.")
        return True
    if not ((t.get("step") == "going" and loc == t.get("to")) or (t.get("step") == "returning" and loc == HERE)):
        return False
    rb["task"] = None
    rb["left_spot"] = True
    if loc == HERE and reason.startswith("no_position"):
        line = "아까 그 자리를 기억 못 했어. 여기 있을게."
    elif reason.startswith("unsupported"):
        line = "아직 그건 못 해. 여기 있을게."
    elif t.get("charge"):
        line = battery.FAILED_LINE
    else:
        line = "거기까지 못 갔어. 길이 막혔나 봐."
    c.log("command", f"말로 시킨 이동 실패: {loc} ({reason})")
    _cmd_reply(c, line)
    return True


def _converse_context(st: dict, now: Optional[datetime] = None) -> dict:
    """converse 맥락 = _llm_context + 최근 대화 + 로봇 위치·이동·작업 (SPEC 12.4) + 지금 시각·날씨 한 줄 (SPEC 14.5)."""
    ctx = _llm_context(st)
    rb = st["robot"]
    if now is None:
        try:
            now = parse_iso(st.get("now_iso") or "")
        except Exception:
            now = None
    ctx["now_text"] = wording.now_text(now) if now else None
    w = st.get("weather") or {}
    age = _weather_age(w, now) if now else None
    ctx["weather"] = wording.weather_summary(w) if age is not None and age <= wx.MAX_AGE_SEC else None
    ctx["second_guardian"] = _second(st)
    ctx["memo"] = _chat_memo(st, now)
    ctx["quests"] = [dict(x, kid_title=wording.kid_title(st, q)) for x, q in zip(ctx["quests"], sorted_quests(st))]
    # 살아 있는 퀘스트 제안(SPEC 16.2)은 따로 한 줄로 알리고, 대화 기록의 Temi 말에서는 뒤에 붙였던 제안 꼬리를 뗀다
    # — LLM 이 같은 제안을 되풀이하지 않게(서버가 대답 뒤에 다시 붙인다).
    offer = _offer_alive(st)
    ctx["offer"] = offer["text"] if offer else None
    ctx["history"] = [dict(h, text=_without_offer_tail(st, h.get("text") or "")) if h.get("who") == "temi" else dict(h)
                      for h in st["dialog"].get("history") or []]
    ctx["last_temi"] = _without_offer_tail(st, _last_temi(st))
    ctx["robot"] = {"location": rb.get("location"), "moving_to": rb.get("moving_to"), "task": rb.get("task"),
                    "remote_connected": bool(rb.get("remote_connected"))}
    ctx["game"] = game.public(st.get("game"))   # 진행 중인 가위바위보·묵찌빠 — 공개한 것만 (다음 판 Temi 손은 넣지 않는다, SPEC 19.8)
    ctx["room_air"] = air.summary(st.get("room_air"))   # 방 공기 등급·초미세먼지·공기청정기 (값이 없거나 stale 이면 None, SPEC 20.5)
    ctx["battery"] = battery.summary(rb.get("battery"), now)   # "54% · 충전 중" (모르면 None, SPEC 23.4)
    return ctx


CHAT_MEMO_MAX_AGE_SEC = 10 * 60   # 놀이 기억(수수께끼 정답 등)은 10분 동안만 맥락에 넣는다
CHAT_MEMO_MAX_LEN = 80


def _chat_memo(st: dict, now: Optional[datetime]) -> Optional[str]:
    """converse 가 지난 차례에 적어 둔 놀이 기억(수수께끼 정답 등, 아이에게 말하지 않음). 10분이 지났으면 None (SPEC 14.5)."""
    m = st["dialog"].get("memo")
    if not m or not m.get("text") or now is None:
        return None
    return m["text"] if _secs_since(m.get("at"), now) <= CHAT_MEMO_MAX_AGE_SEC else None


def _set_chat_memo(c: Ctx, memo: Any) -> None:
    text = re.sub(r"\s+", " ", memo).strip()[:CHAT_MEMO_MAX_LEN] if isinstance(memo, str) else ""
    c.st["dialog"]["memo"] = {"text": text, "at": iso(c.now)} if text else None


def _ask_converse(c: Ctx, text: str) -> None:
    c.ask_llm("converse", {"utterance": text, "context": _converse_context(c.st, c.now)}, "llm_converse",
              ctx={"turn": c.st["dialog"].get("turn"), "text": text})


def _fresh_line(st: dict, speech: str) -> str:
    """바로 앞 Temi 말과 같은 문장이면 다른 문장으로 (SPEC 12.4). 정해진 안내(갈 수 없는 곳 등)는 안내를 살린 다른 문장으로."""
    last = _without_offer_tail(st, _last_temi(st))   # 뒤에 붙였던 제안 꼬리(SPEC 16.2)는 빼고 견준다
    if not _same_line(speech, last):
        return speech
    alt = FIXED_ALT.get(re.sub(r"\s+", " ", speech).strip())
    if alt:
        return alt
    last = re.sub(r"\s+", " ", last).strip()
    return next((x for x in CHAT_ALT if x != last), CHAT_ALT[0])


def _supplies_question(st: dict) -> Optional[str]:
    """준비물 확인 중 아직 대답하지 않은 준비물 질문 — 잡담·명령 대답 뒤에 다시 붙인다 (SPEC 10.3)."""
    sup = st["supplies"]
    if st["phase"] != "supplies" or sup.get("step") != "check":
        return None
    item = next((i for i in sup["items"] if i["kind"] == "supply" and i["status"] == "unknown"), None)
    return f"{wording.topic(item['name'])} 집에 있어?" if item else None


# ============================================================ 일상 대화: 날씨·시각 규칙 (SPEC 14)
def _weather_age(w: dict, now: Optional[datetime]) -> Optional[float]:
    """날씨 값이 몇 초 전 것인가. 값이 없으면 None."""
    if not w or not w.get("updated_at") or not w.get("now") or now is None:
        return None
    age = _secs_since(w["updated_at"], now)
    return None if age == float("inf") else max(0.0, age)


def _tomorrow_rain(st: dict, now: datetime, min_pop: int = 60) -> bool:
    """내일 비 (SPEC 14.6): 2시간 이내 날씨 값에서 내일 강수확률 ≥ min_pop."""
    w = st.get("weather") or {}
    age = _weather_age(w, now)
    pop = (w.get("tomorrow") or {}).get("pop")
    return age is not None and age <= wx.MAX_AGE_SEC and pop is not None and pop >= min_pop


def _question_tail(st: dict) -> Optional[str]:
    """규칙 대답 뒤에 다시 붙이는, 지금 기다리는 질문 (SPEC 14.3): 남은 준비물 · 준비물 묻기 · 오늘 기분 · 독서 퀴즈 책 고르기(4.4.2)."""
    if _choosing(st):
        return _choose_line(_choosing(st))
    if _cover_question(st):                 # 표지 대신 물은 "무슨 책이야?"·책 버튼 (4.4.4)
        return _cover_question(st)[0]
    sq = _supplies_question(st)
    if sq:
        return sq
    if st["phase"] == "supplies" and st["supplies"].get("step") == "ask":
        return f"그리고 내일 {wording.school_word(st)}에 가져갈 거 있어?"
    if st["phase"] == "greeting" and not st.get("mood"):
        return "그런데 오늘 기분은 어때?"
    return None


def _chat_say(c: Ctx, speech: str) -> None:
    """규칙 대답 말하기 — 12.4 converse 대답과 같다: 화면 선택지 유지(제안 응/아니 제외), 대화 중인 단계면 듣기,
    기다리는 질문(남은 준비물 등)을 뒤에 붙인다. dialog.history 에 쌓인다 (SPEC 14.3)."""
    st = c.st
    tail = _question_tail(st)
    if tail and tail not in speech:
        speech = f"{speech} {tail}"
    speech = _with_offer_tail(st, speech)    # 퀘스트 제안이 살아 있으면 뒤에 짧게 다시 (SPEC 16.2)
    listen = st["phase"] in ("greeting", "quest_select", "quest_running", "supplies") or speech.rstrip().endswith("?")
    c.say(speech, choices=_keep_choices(st), listen=listen)


def _time_line(c: Ctx, kind: str, text: str) -> Optional[str]:
    st = c.st
    if kind in ("time", "date"):
        return wording.time_answer(kind, c.now, text)
    par = st["parent"]
    eta = par.get("eta")
    if not eta:
        return None
    try:
        passed = c.now >= combine_today(eta, c.now)
    except Exception:
        passed = False
    who = intents.who_in(text, _second(st)) or "엄마"
    return wording.eta_answer(who, "엄마", eta, int(par.get("delay_min") or 0), passed)


def _chat_rule(c: Ctx, text: str) -> bool:
    """날씨·시각·날짜·엄마 오는 시각 질문이면 LLM 없이 답한다(또는 날씨를 가져오기 시작한다). 처리했으면 True (SPEC 14.1).
    방 공기 질문·공기청정기 질문·명령(SPEC 20.5)을 먼저 본다 — "방 공기 어때?"는 바깥 미세먼지 질문이 아니다."""
    st = c.st
    ck = clim.question(text)
    if ck:    # "방 몇 도야?"·"방 습해?"·"습도 몇이야?" (SPEC 20.15) — 바깥 날씨("몇 도야?")보다 먼저
        c.log("air", f"방 온습도 질문({ck})")
        _chat_say(c, clim.answer_line(st.get("room_air"), ck, clim.limits()))
        return True
    if _air_rule(c, text):
        return True
    if intents.battery_question(text):     # "배터리 얼마야?"·"충전 다 됐어?" (SPEC 23.4) — 날씨 규칙과 같은 자리
        c.log("charge", "배터리 질문")
        _chat_say(c, battery.answer_line(st["robot"].get("battery"), c.now))
        return True
    wq = intents.weather_question(text)
    if wq:
        _answer_weather(c, wq, text)
        return True
    tq = intents.time_question(text, _second(st))
    if tq:
        line = _time_line(c, tq, text)
        if line:
            c.log("chat", f"시각 질문({tq})")
            _chat_say(c, line)
            return True
    return False


def _with_indoor(st: dict, q: dict, line: str) -> str:
    """바깥 미세먼지 대답 뒤에 방 안 값(ok 일 때만)을 덧붙인다 (SPEC 20.5 — "공기 어때?"는 바깥 답 + "방 안은 '보통'이야.")."""
    tail = air.indoor_tail(st.get("room_air")) if q.get("topic") == "air" else None
    return f"{line} {tail}" if tail else line


def _weather_reply(c: Ctx, q: dict) -> None:
    """지금 가진 날씨 값으로 답한다. 2시간 넘게 된 값이거나 없으면 '못 가져왔어' (SPEC 14.2)."""
    st = c.st
    w = st["weather"]
    if w.get("status") == "off":
        _chat_say(c, _with_indoor(st, q, wording.WEATHER_OFF_LINE))
        return
    age = _weather_age(w, c.now)
    if age is None or age > wx.MAX_AGE_SEC:
        c.log("weather", "날씨 값이 없어서 못 답함")
        _chat_say(c, _with_indoor(st, q, wording.WEATHER_FAIL_LINE))
        return
    c.log("weather", f"날씨 질문({q.get('when')}·{q.get('topic')})" + (f" — {int(age // 60)}분 전 값" if age > wx.FRESH_SEC else ""))
    _chat_say(c, _with_indoor(st, q, wording.weather_answer(w, q, c.now)))


def _answer_weather(c: Ctx, q: dict, text: str) -> None:
    """날씨 질문 (SPEC 14.3). 값이 30분 안이면 바로, 아니면 가져온 뒤(svc_weather_answer) 답한다.
    방금 실패했으면(1분 안) 다시 가져오지 않고 이전 값(2시간 안)이나 '못 가져왔어'로 답한다."""
    st = c.st
    w = st["weather"]
    if w.get("status") == "off":
        _chat_say(c, _with_indoor(st, q, wording.WEATHER_OFF_LINE))
        return
    age = _weather_age(w, c.now)
    if age is not None and age <= wx.FRESH_SEC:
        return _weather_reply(c, q)
    if w.get("error_at") and _secs_since(w["error_at"], c.now) < wx.RETRY_SEC:
        return _weather_reply(c, q)
    if not w.get("now"):
        w["status"] = "loading"
    c.log("weather", "날씨 값이 " + ("없어서" if age is None else "오래돼서") + " 가져온 뒤 답해요")
    c.ask_svc("weather", "svc_weather_answer", ctx={"turn": st["dialog"].get("turn"), "text": text, "q": dict(q)}, thinking=True)


def _apply_weather(c: Ctx, p: dict) -> None:
    w = c.st["weather"]
    data = p.get("data")
    if isinstance(data, dict) and isinstance(data.get("now"), dict) and data["now"].get("temp") is not None:
        for k in ("now", "today", "tomorrow", "air"):
            w[k] = copy.deepcopy(data.get(k))
        w.update({"status": "ok", "updated_at": iso(c.now), "error": None, "error_at": None})
        c.log("weather", f"날씨 갱신: {wording.weather_summary(w)}")
        return
    w["status"] = "error"
    w["error"] = str(p.get("error") or "날씨 응답이 비었어요")[:160]
    w["error_at"] = iso(c.now)
    c.log("weather", f"날씨 가져오기 실패 — {w['error']}")


@handler("svc_weather_update")
def h_svc_weather_update(c: Ctx, p: dict) -> None:
    """백그라운드 갱신·weather_refresh 결과 (SPEC 14.2). 말은 하지 않는다."""
    _apply_weather(c, p)


@handler("svc_weather_answer")
def h_svc_weather_answer(c: Ctx, p: dict) -> None:
    """아이 날씨 질문을 위해 가져온 결과. 기다리는 사이 아이가 또 말했거나(turn) 안전·통화 화면이면 값만 두고 답은 버린다."""
    st = c.st
    _apply_weather(c, p)
    st["dialog"]["thinking"] = False
    ctx = p.get("ctx") or {}
    if ctx.get("turn") is not None and ctx.get("turn") != st["dialog"].get("turn"):
        c.log("weather", "늦게 온 날씨 대답 버림")
        return
    if _safety_up(st) or st["overlay"] == "call" or st["safety"].get("safety_mode"):
        return
    q = ctx.get("q") if isinstance(ctx.get("q"), dict) else {"when": "now", "topic": "weather"}
    _weather_reply(c, q)


@handler("weather_refresh")
def h_weather_refresh(c: Ctx, p: dict) -> None:
    """개발용: 날씨를 바로 다시 가져온다 (sim·parent, SPEC 14.2)."""
    if c.role not in ("sim", "parent", "system"):
        raise ValueError("weather_refresh 는 sim·parent 만 보낼 수 있어요")
    w = c.st["weather"]
    if w.get("status") == "off":
        raise ValueError("날씨 공급자가 꺼져 있어요 (WEATHER_PROVIDER=off)")
    if not w.get("now"):
        w["status"] = "loading"
    c.log("weather", "날씨 새로 고침")
    c.ask_svc("weather", "svc_weather_update")


@handler("llm_classify_mood")
def h_llm_classify_mood(c: Ctx, p: dict) -> None:
    """귀가 맞이 기분 대답(LLM). 기다리는 사이 단계가 바뀌었거나 아이가 또 말했으면 버린다."""
    st = c.st
    res = p.get("result") or {}
    ctx = p.get("ctx") or {}
    if st["phase"] != "greeting" or _safety_up(st) or st["overlay"] is not None:
        return
    if ctx.get("turn") is not None and ctx.get("turn") != st["dialog"].get("turn"):
        return
    mood = res.get("mood")
    if mood in wording.MOODS:
        return h_set_mood(c, {"mood": mood})
    c.say(res.get("speech") or "그렇구나! 오늘 기분은 어때? 하나 골라 줄래?", choices=MOOD_CHOICES, listen=True)


@handler("llm_converse")
def h_llm_converse(c: Ctx, p: dict) -> None:
    st = c.st
    res = p.get("result") or {}
    ctx = p.get("ctx") or {}
    intent = res.get("intent") if res.get("intent") in intents.INTENTS else "chat"
    if ctx.get("turn") is not None and ctx.get("turn") != st["dialog"].get("turn"):
        # 기다리는 사이 아이가 또 말했거나 안전 상황·부모 원격이 시작됐다(apply 가 turn 을 올림) → 늦은 대답으로 움직이지 않는다
        c.log("command", f"늦게 온 대답 버림: {intent}")
        return
    if _safety_up(st):
        if intent == "stop" and not st["safety"]["emergency"]["active"]:
            _cmd_stop(c, quiet=True)
        return
    if st["overlay"] == "call":
        return
    text = str(ctx.get("text") or st["dialog"].get("child_said") or "")
    speech = str(res.get("speech") or "").strip()
    if intent in ("charge", "go", "go_and_back") and _charge_word(intent, res, text) and intents.charge_blocked(text):
        # "엄마 폰 충전해야 돼"·"충전기 가져와"·"충전하지 마"·"엄마가 충전하래"·물음 — LLM 이 charge(또는 충전 말의 go home_base)로
        # 읽어도 홈베이스로 가지 않는다 (규칙, SPEC 23.2). 물음("충전 다 됐어?")은 지난 일 꼴이어도 배터리 대답(23.4)
        why = intents.charge_blocked(text)
        c.log("command", f"충전하라는 말이 아니라서 가지 않음 ({why})")
        if why == "question":
            return _chat_say(c, battery.answer_line(st["robot"].get("battery"), c.now))
        intent = "chat"
        speech = PAST_STORY_LINE if why == "reported" else "알겠어!" if not speech or "충전" in speech else speech
    elif intent in PAST_GUARD_INTENTS + ("call",) and intents.past_story(text) \
            and not (intent in intents.PUSH_INTENTS and intents.push_repeat(text)):
        # "거실 갔다가 입구 갔다 왔어"·"돌아다녔어"는 아이가 한 일 이야기 — LLM 이 명령으로 읽어도 움직이지 않는다 (규칙, SPEC 12.6)
        # "엄마한테 전화했어"도 지난 일이다 — 전화를 걸지 않는다 (SPEC 15.5)
        c.log("command", f"지난 일 이야기라 움직이지 않음: {intent}")
        intent, speech = "chat", PAST_STORY_LINE
    elif intent in intents.PUSH_INTENTS and intents.push_story(text):
        # "엄마가 저리 가래"(전하는 말)는 Temi 에게 시키는 말이 아니다. "저리 가자"(같이 가자)는 물러나기가 아니라
        # 이동 명령으로 다시 본다 — 곳을 모르면 갈 수 있는 곳을, 퀘스트 중이면 '다 하고 같이 가자'를 답한다 (SPEC 18.5, 규칙)
        story = intents.push_story(text)
        c.log("command", f"{intent} 아님: {'남의 말' if story == 'reported' else '같이 가자는 말'}")
        if story == "reported":
            intent, speech = "chat", PAST_STORY_LINE
        else:
            intent = "go"
    elif intent == "game" and (game.start_blocked(text) or intents.push_story(text) == "reported"):
        # "가위바위보 싫어"·"엄마가 가위바위보 하재" — LLM 이 game 으로 읽어도 시작하지 않는다 (규칙, SPEC 19.3)
        c.log("command", "게임을 하자는 말이 아니라서 시작하지 않음")
        speech = PAST_STORY_LINE if intents.push_story(text) == "reported" else "알겠어!"
        intent = "chat"
    elif intent == "purifier" and intents.push_story(text) == "reported":
        # "엄마가 공기청정기 켜래" — 남의 말을 전하는 말은 켜고 끄라는 말이 아니다 (규칙, SPEC 20.5)
        c.log("command", "공기청정기: 남의 말이라 켜고 끄지 않음")
        intent, speech = "chat", PAST_STORY_LINE
    elif intent == "purifier" and res.get("purifier_on") is not None and air_intents.purifier_negated(text):
        # "공기청정기 끄지 마"·"켜면 안 돼" — 규칙 명령이 받지 않는 말은 LLM 이 켜기·끄기로 읽어도 켜고 끄지 않고 지금 상태만 답한다
        # (규칙, SPEC 20.5 "아이 명령과 같은 규칙")
        c.log("command", "공기청정기: 하지 말라는 말이라 켜고 끄지 않음")
        res = dict(res, purifier_on=None)
    elif intent == "call" and CALL_NOT_RE.search(text):
        # "전화하지 마"·"엄마가 전화한대"·"전화기" — LLM 이 call 로 읽어도 걸지 않는다 (규칙, SPEC 15.5)
        c.log("command", "전화하라는 말이 아니라서 걸지 않음")
        intent = "chat"
        if not speech or "전화" in speech:
            speech = "알겠어!"
    elif intent in ("go", "go_and_back") and _charge_word(intent, res, text):
        # "충전하러 가"가 go home_base 로 읽혀도 같은 동작이 되게 charge 로 통일한다 (SPEC 23.2)
        intent = "charge"
    elif intent in ("go", "go_and_back") and isinstance(res.get("stops"), list) and len(res["stops"]) >= intents.ROUTE_MIN:
        # 두 곳 이상을 주고 go 로 답했다 → 첫 곳만 가고 나머지를 말없이 빼지 않게 route 로 (SPEC 12.6)
        res = dict(res, back=bool(res.get("back")) or intent == "go_and_back")
        intent = "route"
    if intent == "stop" and not _robot_busy(st) and intents.stop_kind(text) != "strong":
        # '그만'·'이제 그만할래'는 움직이는 중일 때만 멈춤 (SPEC 12.5). 서 있으면 '여기까지'·거절 말 — "멈췄어."라고 하지 않는다
        if st["phase"] in ("quest_select", "quest_running") and st["overlay"] is None:
            _refuse_by_voice(c, text)    # 이유 없는 말이면 이유만 묻는다 (SPEC 16.1)
            return
        intent = "chat"
        if not speech or "멈" in speech:
            speech = "알겠어!"
    if intent == "game" and res.get("game_kind") not in game.KINDS:
        # 모르는 종류는 지금 하는 게임, 게임이 없으면 말에서, 그래도 없으면 가위바위보 (게임 중에 말없이 바꾸지 않는다)
        cur = (st.get("game") or {}).get("kind")
        res = dict(res, game_kind=cur or game.start_kind(text, loose=True) or "rps")
    if intent != "chat" and _run_intent(c, dict(res, intent=intent), text):
        return
    if intent == "game":
        speech = wording.game_not_now_line(res.get("game_kind"))   # 시작하지 못하는 화면 — LLM 이 판정·손을 지어내지 않게
    if res.get("offer") == "call" and st["overlay"] is None and st["call"]["status"] not in ("ringing", "connected"):
        speech = res.get("speech") or ""
        second = st["parent"].get("second_guardian") or "아빠"
        who = next((w for w in (second, "아빠", "엄마") if w in speech), None) \
            or mentions_parent_question(st["dialog"].get("child_said") or "") or "엄마"
        return _offer_call(c, who, speech=speech or None)
    if intents.dislike_said(text):
        _count_push_away(c)              # 규칙이 다 덮지 못한 긴 "너 싫어"도 부모 알림 횟수에 넣는다 (SPEC 18.4)
    mv = intents.parse(text)
    if mv["move"] and mv["to"] == "?danger":
        speech = intents.DANGER_PLACE_LINE   # 주방·욕실은 '모르는 곳'이 아니라 위험해서 안 가는 곳 (LLM 이 모르는 곳으로 답해도)
    speech = _fresh_line(st, speech or "그렇구나!")
    _set_chat_memo(c, res.get("memo"))   # 수수께끼 정답 등 — 다음 차례 맥락에만 넣고 말하지 않는다 (SPEC 14.5)
    choosing = _choosing(st)             # 독서 퀴즈 책을 고르는 중이면 그 질문을 다시 붙인다 (SPEC 4.4.2)
    asked = _cover_question(st)          # 표지 대신 물은 "무슨 책이야?"도 (SPEC 4.4.4)
    tail = _choose_line(choosing) if choosing else asked[0] if asked else _supplies_question(st)
    if tail and tail not in speech:
        speech = f"{speech} {tail}"
    speech = _with_offer_tail(st, speech)    # 퀘스트 제안이 살아 있고 대답이 물음표로 끝나지 않으면 뒤에 짧게 다시 (SPEC 16.2)
    # 화면의 선택지(전화 제안 응/아니 제외)는 남긴다 — 잡담 한마디로 대답 버튼이 사라지지 않게. 전화 제안은 10.9대로 끝나고,
    # 퀘스트 제안(16.2)은 버튼과 함께 남는다.
    # 대화 중인 단계이거나, Temi가 되물었으면(idle·끝난 뒤에도) 아이 대답을 듣는다 (SPEC 12.4)
    listen = st["phase"] in ("greeting", "quest_select", "quest_running", "supplies") or speech.rstrip().endswith("?")
    c.say(speech, choices=_keep_choices(st), listen=listen)


# ============================================================ 제안 대기 (SPEC 10.9)
def _offer_call(c: Ctx, who: str, speech: Optional[str] = None) -> None:
    st = c.st
    st["dialog"]["pending_offer"] = {"kind": "call", "who": who, "text": speech or f"{who}한테 전화해서 물어볼까?"}
    c.log("offer", f"{who}에게 전화 제안")
    c.say(st["dialog"]["pending_offer"]["text"],
          choices=[choice("yes", "응, 전화해 줘", "offer_answer", {"accept": True}), choice("no", "아니", "offer_answer", {"accept": False})],
          listen=True)


@handler("offer_answer")
def h_offer_answer(c: Ctx, p: dict) -> None:
    st = c.st
    offer = st["dialog"].get("pending_offer")
    if offer and offer.get("kind") == "quest":      # 퀘스트 제안 (SPEC 16.2)
        return _answer_quest_offer(c, offer, bool(p.get("accept")))
    st["dialog"]["pending_offer"] = None
    if not offer:
        return
    if p.get("accept"):
        c.log("offer", "제안 수락 → 통화")
        h_call_parent(c, {"first": offer.get("who")})
    else:
        c.log("offer", "제안 거절")
        # 퀘스트 고르기 화면이면 "계속하자" 대신 퀘스트를 이름으로 다시 제안한다 (SPEC 16.2)
        if _offer_quest(c, kind="short", lead="알겠어! 그럼"):
            return
        choosing = _choosing(st)   # 독서 퀴즈 책을 고르는 중이면 그 질문·책 버튼을 되살린다 (SPEC 4.4.3)
        if choosing:
            _say_choose_again(c, "알겠어! 그럼 계속하자.", choosing)
        elif _cover_question(st):
            _say_in_cover(c, "알겠어! 그럼 계속하자.")
        else:
            c.say("알겠어! 그럼 계속하자.", listen=True)


# ============================================================ 퀘스트를 이름으로 제안 (SPEC 16.2)
def _quest_offer_choices() -> list:
    return [choice("yes", wording.OFFER_YES_LABEL, "offer_answer", {"accept": True}),
            choice("no", wording.OFFER_NO_LABEL, "offer_answer", {"accept": False})]


def _offer_alive(st: dict) -> Optional[dict]:
    """지금 살아 있는 퀘스트 제안: 고르기 화면이고 다른 화면이 없고 제안한 퀘스트가 아직 남아 있을 때만."""
    o = st["dialog"].get("pending_offer")
    if not o or o.get("kind") != "quest" or st["phase"] != "quest_select" or st["overlay"] is not None:
        return None
    q = quest_by_id(st, o.get("quest_id"))
    return o if q and q["status"] in ("pending", "hold") else None


def _offer_fresh(st: dict, o: dict) -> bool:
    """Temi 가 마지막으로 한 말이 이 제안으로 끝났는가. 그때만 '응'·'아니'를 제안의 대답으로 읽는다 —
    잡담 대답이 "뭘 그렸어?"처럼 되물음으로 끝났으면 그 뒤의 '응'은 되물음의 대답이다."""
    last = _last_temi(st).rstrip()
    return any(x and last.endswith(x) for x in (o.get("text"), o.get("line")))


def _without_offer_tail(st: dict, line: str) -> str:
    """대답 뒤에 붙였던 제안 꼬리("… ○○부터 해볼까?")를 뗀 말. 제안 문장 자체는 그대로."""
    o = _offer_alive(st)
    tail = (o or {}).get("text") or ""
    line = line or ""
    if tail and line.rstrip().endswith(tail) and line.strip() != tail and line.strip() != (o.get("line") or ""):
        return line.rstrip()[: -len(tail)].rstrip()
    return line


def _moving_now(st: dict) -> bool:
    rb = st["robot"]
    t = rb.get("task") or {}
    return bool(rb.get("moving_to") or t.get("kind") in ("follow",) + CHILD_MOVE_KINDS or _parent_driving(st))


def _parent_driving(st: dict) -> bool:
    """부모가 방향 버튼을 누르고 있어 Temi 가 움직이는 중 (SPEC 26.1)."""
    return bool((st["robot"].get("drive") or {}).get("on"))


OFFER_TAIL_EVERY_TURNS = 3     # 제안 꼬리를 다시 붙이기까지 쉬는 아이 말 횟수 — 매 대답마다 "○○부터 해볼까?"로 재촉하지 않는다


def _with_offer_tail(st: dict, speech: str, standing: bool = False) -> str:
    """살아 있는 퀘스트 제안을 대답 뒤에 짧게 다시 붙인다 (SPEC 16.2, 14.3 '기다리는 질문') — 대답이 물음표로 끝나면 붙이지 않는다.
    standing: 명령 대답 — 로봇이 가는 중·따라가는 중이면 붙이지 않는다(이동 중엔 들을 수 없다, 도착 말에 붙는다).
    간격: 제안 뒤 첫 대답에는 붙이고, 한 번 붙였으면 아이 말 OFFER_TAIL_EVERY_TURNS 번 뒤에야 다시 붙인다 (리뷰 뒤 보강 —
    버튼과 '추천' 표시는 화면에 남아 있다). 붙이지 않은 대답 뒤의 '응'은 제안의 대답으로 읽지 않는다(_offer_fresh)."""
    o = _offer_alive(st)
    if not o or not speech or speech.rstrip().endswith("?") or o["text"] in speech:
        return speech
    if standing and _moving_now(st):
        return speech
    d = st["dialog"]
    turn = int(d.get("turn") or 0)
    last = d.get("offer_tail_turn")
    if last is not None and 0 <= turn - int(last) < OFFER_TAIL_EVERY_TURNS:
        return speech
    d["offer_tail_turn"] = turn
    return f"{speech} {o['text']}"


def _keep_choices(st: dict) -> Optional[list]:
    """잡담·규칙 대답 뒤에도 남길 화면 선택지: 전화 제안(10.9)의 응/아니는 빼고, 퀘스트 제안(16.2)의 버튼은 남긴다."""
    keep_offer = _offer_alive(st) is not None
    return [ch for ch in (st["dialog"].get("choices") or []) if keep_offer or ch.get("cmd") != "offer_answer"] or None


def _offer_quest(c: Ctx, kind: str = "enter", lead: str = "", declined: Optional[list] = None, merge: bool = False,
                 quiet: bool = False) -> bool:
    """남은 퀘스트 이름을 말하고 순서의 첫 퀘스트를 제안한다 — 아이는 "응"만 해도 시작된다 (SPEC 16.2).
    말했으면 True. 고르기 화면이 아니거나 다른 화면·안전 상황이거나 남은 퀘스트가 없으면 아무것도 하지 않고 False(부른 쪽이 예전 말로).
    declined: 이번 고르기에서 아이가 "다른 거"라고 한 퀘스트 — 그다음 후보를 제안하고, 후보가 없으면 제안 없이 열린 질문.
    merge: 이번 처리에서 먼저 한 말(완료 말 등)과 한 문장으로. quiet: 말하지 않고 화면 글·버튼·듣기만 (게임 2분 끝 뒤)."""
    st = c.st
    d = st["dialog"]
    left = pending_quests(st)
    if st["phase"] != "quest_select" or st["overlay"] is not None or _safety_up(st) or not left:
        return False

    def speak(text: str, choices: Optional[list], hint: str) -> None:
        if quiet:
            _show_quiet(c, text, choices, hint)
        elif merge:
            _say_more(c, text, choices=choices, listen=True, dev_hint=hint)
        else:
            c.say(text, choices=choices, listen=True, dev_hint=hint)

    ids = [q["id"] for q in left]
    declined = [x for x in (declined or []) if x in ids]
    cands = [q for q in left if q["id"] not in declined]
    # 살아 있는 질문은 하나만: 10.2 순서 제안이 남아 있으면 여기서 끝낸다 — 안 그러면 방금 이름을 부른 퀘스트에 대한 "응"을
    # 순서 제안의 대답이 먼저 가로채 다른 퀘스트로 순서가 바뀐다 (리뷰 뒤 보강)
    st["refusal"]["pending_suggestion"] = None
    if not cands:
        d["pending_offer"] = None
        d["offer_exhausted"] = True      # 모두 거절했다 — 또 "아니"라고 하면 처음 제안을 되풀이하지 않고 이유를 묻는다 (h_child_say 2-0c)
        c.log("offer", "퀘스트 제안을 모두 거절 → 제안 없이 묻기")
        speak(f"{lead} {wording.OFFER_NONE_LINE}".strip(), None, "카드를 누르거나 퀘스트 이름을 말해요")
        return True
    q = cands[0]
    title = wording.kid_title(st, q)
    done_any = any(x["status"] in ("done", "partial") for x in st["quests"])
    line = wording.quest_offer_line(kind if kind in wording.OFFER_KINDS else "enter", [wording.kid_title(st, x) for x in left],
                                    title, done_any, score=st["score"]["today"])
    text = f"{lead} {line}".strip()
    d["offer_exhausted"] = False
    d["offer_tail_turn"] = None      # 새 제안 — 다음 대답 뒤에는 꼬리를 붙여도 된다 (_with_offer_tail)
    d["pending_offer"] = {"kind": "quest", "quest_id": q["id"], "text": wording.offer_question(title, len(left) <= 1),
                          "declined": declined, "line": line}
    c.log("offer", f"퀘스트 제안: {q['title']}" + (f" (거절한 것 {declined})" if declined else ""))
    speak(text, _quest_offer_choices(), "'응'이라고 하면 시작해요 · 카드를 눌러도 돼요")
    return True


def _offer_status(c: Ctx) -> bool:
    """"남은 거 뭐 있어" 대답이 퀘스트 고르기 화면이면 남은 이름·점수를 말하고 첫 퀘스트를 제안한다 (SPEC 16.2).
    순서 제안(10.2)·「시작」 버튼처럼 다른 질문이 화면에 있으면 하지 않는다(그 버튼을 지킨다). 제안했으면 True."""
    st = c.st
    alive = _offer_alive(st)
    if st["phase"] != "quest_select" or st["refusal"].get("pending_suggestion") or (st["dialog"].get("choices") and not alive):
        return False
    left = pending_quests(st)
    declined = list((alive or {}).get("declined") or [])
    if left and all(q["id"] in declined for q in left):
        declined = []
    return bool(left) and _offer_quest(c, kind="status", declined=declined)


def _voice_yes(st: dict, text: str) -> bool:
    return intents.voice_yes(text, _second(st))


def _quest_named(q: dict, text: str, st: Optional[dict] = None) -> bool:
    """말 속에 이 퀘스트를 가리키는 낱말(종류 낱말·제목·책·준비물 이름)이 있는가."""
    flat = re.sub(r"\s+", "", text or "").lower()
    return any(w in flat for w in _quest_words(q, st))


OTHER_QUEST_NEGATIONS = ("싫", "말고", "안해", "안할", "별로", "아니")    # 공백 없이 견준다
# 퀘스트 이름 뒤에 와도 '그걸 하겠다'로 읽는 말(공백 없이): 없음·조사·"할래"·"하자"·"먼저 할게" … ("재미없어"·"어디 있어"는 아니다)
_CHOOSE_TAIL = re.compile(r"(?:을|를|이|가|은|는|도|으로|로)?(?:부터|먼저)?"
                          r"(?:할래|할게|하자|할거야|할까|해볼래|해볼게|해보자|볼래|볼게|읽을래|읽을게|하고싶어|하고싶다|시작해|시작하자|시작|해)?요?")


def _quest_words(q: dict, st: Optional[dict] = None) -> list[str]:
    """이 퀘스트를 가리키는 낱말(종류 낱말·제목·책·준비물 이름, 고를 책의 이름·별명 SPEC 4.4.2) — 공백 없이, 소문자로."""
    raw = QUEST_TYPE_WORDS.get(q.get("type"), ()) + tuple(x for x in (q.get("item_name"), q.get("book_title"), q.get("title")) if x)
    raw += tuple(_choice_book_words(q, st))
    return [w for w in (re.sub(r"\s+", "", str(x)).lower() for x in raw) if w]


def _choice_book_words(q: dict, st: Optional[dict]) -> list[str]:
    """독서 퀴즈의 고를 책 이름·별명 (st 가 없으면 기본 책 목록)."""
    books = {b["title"]: b for b in book_catalog.catalog(st)}
    out: list[str] = []
    for t in _book_choices(q):
        b = books.get(t) or {}
        out += [t, *b.get("aliases", []), *b.get("short_aliases", [])]
    return out


def _other_quest_chosen(st: dict, offer: dict, text: str) -> Optional[dict]:
    """제안한 퀘스트는 싫고 다른 퀘스트를 이름으로 고른 말인가: "싫어, 책 할래"·"장난감 말고 책 할래" → 그 퀘스트 (SPEC 16.2
    "다른 퀘스트 이름을 말하면 그 퀘스트", 리뷰 뒤 보강). 제안한 것 말고 꼭 하나가 불렸고, 그 이름 앞에는 싫다는 말이 있고
    뒤에는 하겠다는 말뿐일 때만 — "독서 싫어"(이름 뒤에 싫다)·"아니 책 재미없어"는 고른 말이 아니다."""
    if "?" in (text or ""):
        return None
    flat = re.sub(r"[\s.!?~,…]+", "", text or "").lower()
    if not flat or len(flat) > intents.OFFER_NO_LEN:
        return None
    named = [(q, min(flat.find(w) for w in _quest_words(q, st) if w in flat)) for q in pending_quests(st)
             if q["id"] != offer.get("quest_id") and any(w in flat for w in _quest_words(q, st))]
    if len(named) != 1:
        return None
    q, start = named[0]
    head, tail = flat[:start], flat[start:]
    if not any(w in head for w in OTHER_QUEST_NEGATIONS):
        return None
    words = sorted(_quest_words(q, st), key=len, reverse=True)
    while not _CHOOSE_TAIL.fullmatch(tail):      # 이름 낱말을 앞에서부터 떼어 가며, 나머지가 '하겠다'는 말뿐인지 본다
        lead = next((w for w in words if tail.startswith(w)), None)
        if not lead:
            return None
        tail = tail[len(lead):]
    return q


def _offer_reply(st: dict, offer: dict, text: str, cmd: Optional[dict], weak_idle: bool) -> Optional[str]:
    """퀘스트 제안에 대한 말 대답: "yes" | "no" | "refuse"(이유가 든 거절 → 4)의 거절로) | None(대답이 아니다 → 거절·이름으로
    고르기·명령·대화로) (SPEC 16.2).
    - 짧은 명령, 서 있을 때의 "그만", 질문(배터리 질문 "충전 다 됐어"는 '?'가 없어도)은 대답이 아니다.
    - 제안한 퀘스트만 가리키며 싫다는 말("장난감 싫어"·"장난감 말고")은 그 퀘스트의 거절 → 다음 후보. 다른 퀘스트 이름이 든 말은 6)에서 고른다.
    - 퀘스트 이름 없이 하기 자체를 거절하는 말("하기 싫어"·"안 할래")은 4)의 거절로.
    - "다른 거"·"말고"는 언제나 거절로 읽고, '응'·'아니' 같은 짧은 대답은 Temi 의 마지막 말이 이 제안일 때만 읽는다."""
    if cmd or weak_idle or "?" in (text or "") or intents.battery_question(text):
        return None
    flat = re.sub(r"[\s.!?~,…]+", "", text or "")
    if not flat or len(flat) > intents.OFFER_NO_LEN:
        return None
    if _mentions_quest(st, text):
        named = [q["id"] for q in pending_quests(st) if _quest_named(q, text, st)]
        negative = _has(text, intents.OFFER_NO_WORDS + ("싫", "별로")) or intents.total_refusal(text)
        return "no" if named == [offer.get("quest_id")] and negative else None
    if intents.total_refusal(text):
        return None
    if intents.refusal_reason_hint(text) in ("tired", "dont_know") and (_has(text, REFUSE_WORDS) or "싫" in text):
        return "refuse"     # "피곤해서 싫어"·"어려워서 싫어" — 그 퀘스트만 싫다는 말이 아니라 이유가 든 거절 (SPEC 16.1 그 갈래로)
    if _has(text, intents.OFFER_NO_WORDS):
        return "no"
    if len(flat) > intents.OFFER_SHORT_LEN or not _offer_fresh(st, offer):
        return None
    if short_answer(text) == "no" and not _has(text, ("괜찮",)):
        return "no"
    return "yes" if _voice_yes(st, text) else None


BARE_NO_MAX_LEN = 6      # "아니"·"음 별로"·"아니야 싫어" — 이보다 긴 말은 이야기일 수 있다("오늘 급식 별로였어")


def _choosing_words(st: dict, text: str) -> bool:
    """퀘스트를 고르려는 말인가: 퀘스트·책·준비물 낱말 또는 고르는 말('아무거나'·'이거 할래'·'뭐부터')."""
    return _mentions_quest(st, text) or _has(text, CHOICE_WORDS)


def _bare_no(st: dict, text: str) -> bool:
    """고르는 말 없이 짧게 싫다고만 한 말인가: "아니"·"음 별로"·"싫어" ("아니 책 할래"·"괜찮아"는 아니다)."""
    flat = re.sub(r"[\s.!?~,…]+", "", text or "")
    if "?" in (text or "") or len(flat) > BARE_NO_MAX_LEN or _choosing_words(st, text) or _has(text, ("괜찮",)):
        return False
    return short_answer(text) == "no" or _has(text, ("별로",))


START_PROMPT_END = "시작을 눌러 줘."     # h_choose_quest 의 말 끝 — 이 말 바로 뒤의 '응'만 시작으로 읽는다


def _start_on_screen(st: dict) -> Optional[str]:
    """카드를 눌러 고른 뒤 떠 있는 「시작」 버튼의 퀘스트 — 지금 시작할 수 있고, Temi 의 마지막 말이 "… 시작을 눌러 줘."일 때만
    (그 뒤 잡담이 오갔으면 '응'은 그 잡담의 대답일 수 있다)."""
    if st["overlay"] is not None or st["phase"] not in ("quest_select", "mission_clear") or active_quest(st):
        return None
    ch = next((x for x in st["dialog"].get("choices") or [] if x.get("cmd") == "start_quest"), None)
    q = quest_by_id(st, ((ch or {}).get("payload") or {}).get("quest_id"))
    if not q or q["status"] not in ("pending", "hold") or not _last_temi(st).rstrip().endswith(START_PROMPT_END):
        return None
    return q["id"]


def _start_chosen(c: Ctx, q: dict, book: Optional[str] = None) -> None:
    """말·제안으로 고른 퀘스트를 바로 시작한다: 카드 누르기(choose_quest) + 시작(start_quest)을 한 번에.
    "○○! 시작을 눌러 줘."는 말하지 않는다 — 시작 안내 한 번만 (말하는 도중 화면이 넘어가지 않게, SPEC 16.1·16.2).
    book: 말 속에 독서 퀴즈의 고를 책 이름이 있었다("세계일주 읽을래") — 책을 다시 묻지 않는다 (SPEC 4.4.2)."""
    _mark_chosen(c, q)
    c.st["dialog"]["pending_offer"] = None
    h_start_quest(c, {"quest_id": q["id"], "book": book})


def _choice_book_in(st: dict, q: dict, text: str) -> Optional[str]:
    """퀘스트를 고르는 말 속에 그 독서 퀴즈의 고를 책 이름이 하나 있으면 그 책 (SPEC 4.4.2)."""
    choices = _book_choices(q)
    if not choices or not text:
        return None
    picked = book_catalog.pick_named(book_catalog.named_books(st, text, short_ok=True), text)
    return picked if picked in choices else None


def _answer_quest_offer(c: Ctx, offer: dict, accept: bool) -> None:
    """퀘스트 제안의 대답 (버튼 offer_answer 또는 말, SPEC 16.2). 응 → 그 퀘스트 시작, 아니 → 다음 후보 제안."""
    st = c.st
    st["dialog"]["pending_offer"] = None
    if st["phase"] != "quest_select" or st["overlay"] is not None or _safety_up(st) or active_quest(st):
        st["dialog"]["choices"] = [ch for ch in st["dialog"].get("choices") or [] if ch.get("cmd") != "offer_answer"]
        c.log("offer", "퀘스트 제안 대답 무시: 고르기 화면이 아니에요")
        return
    q = quest_by_id(st, offer.get("quest_id"))
    declined = list(offer.get("declined") or [])
    if accept and q and q["status"] in ("pending", "hold"):
        c.log("offer", f"퀘스트 제안 수락 → {q['title']}")
        _start_chosen(c, q)
        return
    if not accept and q and q["id"] not in declined:
        declined.append(q["id"])
        c.log("offer", f"퀘스트 제안 거절: {q['title']}")
    _offer_quest(c, kind="next" if not accept else "enter", declined=declined)


# ============================================================ 거절 (⑦)
REFUSAL_ASK_LINE = "오늘은 하기 싫어? 괜찮아, 이유를 알려 줄래?"
REFUSAL_QUIET_LINE = "그렇구나."     # 이유가 들어 있는 거절 말 — 이유 질문은 말하지 않고 화면 글만 (SPEC 16.1)
REFUSAL_WAIT_LINE = "응, 천천히 말해 줘. 버튼을 눌러도 돼."   # 이유 화면에서 군말("음"·"응"·"잠깐만")을 들었을 때 — 화면은 그대로
REFUSAL_WAIT_EVERY_TURNS = 3     # 위 말을 다시 하기까지 쉬는 아이 말 횟수


def _open_refusal(c: Ctx, ask: bool = True) -> bool:
    """거절 화면을 연다. 열었으면 True (안전·통화 화면 중이면 횟수만 적고 False).
    ask=False: 이유 질문을 말하지 않는다 — 아이가 이미 이유를 말했다(규칙·LLM 이 바로 그 갈래로 넘긴다, SPEC 16.1)."""
    st = c.st
    r = st["refusal"]
    if rules.is_safety_overlay(st["overlay"]) or st["overlay"] == "call":
        r["count"] += 1
        c.log("refuse", f"거절 {r['count']}회 (안전·통화 화면 중이라 기록만)")
        return False
    r["count"] += 1
    if st["overlay"] != "refusal":
        r["resume_phase"] = st["phase"]
    st["overlay"] = "refusal"
    r["mode"] = None
    r["pick"] = None
    r["tiny"] = None
    r["wait_turn"] = None
    c.log("refuse", f"거절 {r['count']}회")
    if ask:
        c.say(REFUSAL_ASK_LINE, choices=REFUSAL_CHOICES, listen=True)
    else:
        st["dialog"].update({"temi_says": REFUSAL_QUIET_LINE, "choices": list(REFUSAL_CHOICES), "dev_hint": None,
                             "pending_offer": None})
    if r["count"] >= 3:
        c.notify("warning", "거절이 계속돼요", f"{st['child']['name']}가 오늘 {r['count']}번 거절했어요. 통화가 필요할 수 있어요.")
    return True


def _ask_refusal_reason(c: Ctx, text: str) -> None:
    """거절 이유를 LLM 이 분류하게 한다. 결과가 올 때 아이가 또 말했으면(turn) 버린다 (SPEC 16.1).
    refusal.classify_turn: 가장 최근에 맡긴 분류의 turn — 그 결과마저 버려지면 화면이 "그렇구나."에 멈추지 않게 이유를 묻는다."""
    st = c.st
    turn = st["dialog"].get("turn")
    st["refusal"]["classify_turn"] = turn
    c.ask_llm("classify_refusal", {"utterance": text, "context": _llm_context(st)}, "llm_classify_refusal",
              ctx={"turn": turn, "text": text})


def _refusal_stay(c: Ctx) -> None:
    """거절 이유를 기다리는 화면에서 이유도 거절도 아닌 말을 들었다 → 화면을 넘기지 않는다 (SPEC 16 리뷰 뒤 보강).
    이유를 아직 묻지 않았으면("그렇구나.") 지금 묻고, 물었으면 화면은 그대로 두고 짧게 달랜다 — 군말·주변 소리마다 되풀이하지 않게
    아이 말 REFUSAL_WAIT_EVERY_TURNS 번에 한 번만(그 사이는 말없이 기다린다)."""
    st = c.st
    r = st["refusal"]
    if st["dialog"].get("temi_says") == REFUSAL_QUIET_LINE:
        c.say(REFUSAL_ASK_LINE, choices=REFUSAL_CHOICES, listen=True)
        return
    turn = int(st["dialog"].get("turn") or 0)
    last = r.get("wait_turn")
    if last is None or not 0 <= turn - int(last) < REFUSAL_WAIT_EVERY_TURNS:
        r["wait_turn"] = turn
        speak_only(st, REFUSAL_WAIT_LINE, c.events)
    set_listen(st, True, c.events)
    c.log("refuse", "이유가 아닌 말 → 거절 화면에서 그대로 기다려요")


def _refuse_by_voice(c: Ctx, text: str) -> None:
    """말로 한 거절 (SPEC 16.1, 팀원 메모 "선택 안 했는데 그냥 넘어감"):
    - 이유 없는 거절("하기 싫어"·"싫어"·"안 해"·"그만할래") → 거절 화면을 열고 이유만 묻는다. LLM 을 부르지 않는다 —
      아이가 버튼이나 말로 고를 때까지 화면이 넘어가지 않는다.
    - 피곤·모르겠 낱말 → 이유를 다시 묻지 않고 규칙으로 바로 그 갈래(말은 한 번만).
    - 그 밖에 이유가 들어 있을 수 있는 말 → 이유 질문은 말하지 않고 LLM 이 분류한다(결과가 오면 그 갈래로)."""
    hint = intents.refusal_reason_hint(text)
    if hint is None:
        _open_refusal(c)
        return
    if not _open_refusal(c, ask=False):
        return
    if hint in ("tired", "dont_know"):
        h_refusal_reason(c, {"reason": hint})
        return
    _ask_refusal_reason(c, text)


@handler("refuse")
def h_refuse(c: Ctx, p: dict) -> None:
    if c.st["phase"] not in ("quest_select", "quest_running", "greeting"):
        raise ValueError("지금은 거절할 퀘스트가 없어요")
    if c.st["overlay"] == "call":
        raise ValueError("통화 중에는 거절 화면을 열 수 없어요")
    _open_refusal(c)


@handler("refusal_reason")
def h_refusal_reason(c: Ctx, p: dict) -> None:
    reason = p.get("reason")
    if reason not in ("tired", "dont_know", "just_no", "other"):
        raise ValueError("reason must be tired|dont_know|just_no")
    if c.st["overlay"] != "refusal":
        _open_refusal(c)
    action = {"tired": "offer_break", "dont_know": "pick_for_child", "just_no": "tiny_step", "other": "tiny_step"}[reason]
    if reason in ("just_no", "other") and c.st["refusal"]["count"] >= 3:
        action = "propose_parent_call"
    _apply_refusal_action(c, reason, action, None)


@handler("llm_classify_refusal")
def h_llm_classify_refusal(c: Ctx, p: dict) -> None:
    res = p.get("result") or {}
    ctx = p.get("ctx") or {}
    rf = c.st["refusal"]
    newest = ctx.get("turn") is None or rf.get("classify_turn") == ctx.get("turn")
    if newest:
        rf["classify_turn"] = None
    if ctx.get("turn") is not None and ctx.get("turn") != c.st["dialog"].get("turn"):
        # 기다리는 사이 아이가 또 말했거나 안전 상황이 시작됐다(apply 가 turn 을 올림) → 늦은 결과로 화면을 넘기지 않는다 (SPEC 16.1)
        c.log("refuse", "늦게 온 거절 분류 버림")
        waiting = c.st["overlay"] == "refusal" and c.st["phase"] != "break" and not rf.get("mode")
        if newest and waiting and c.st["dialog"].get("temi_says") == REFUSAL_QUIET_LINE:
            # 더 올 분류가 없는데 이유를 아직 묻지 않았다 → 화면이 "그렇구나."에 멈춰 있지 않게 이유를 묻는다
            c.say(REFUSAL_ASK_LINE, choices=REFUSAL_CHOICES, listen=True)
        return
    reason = res.get("reason") if res.get("reason") in ("tired", "dont_know", "just_no", "other", "unclear") else "other"
    action = res.get("action")
    allowed = ("offer_break", "guide_at_box", "split_task", "propose_parent_call", "reorder", "pick_for_child", "tiny_step")
    if action not in allowed:  # 서버 허용 목록 밖이면 규칙으로
        action = {"tired": "offer_break", "dont_know": "pick_for_child"}.get(reason, "tiny_step")
    r = c.st["refusal"]
    if c.st["overlay"] != "refusal" or c.st["phase"] == "break" or r.get("mode"):
        return  # 그 사이 아이가 이유 버튼을 눌러 이미 정해졌다
    if reason == "unclear":
        # 거절도 이유도 아닌 말(딴 이야기·옆 사람 말) → 화면을 넘기지 않고 이유를 기다린다 (SPEC 16 리뷰 뒤 보강)
        _refusal_stay(c)
        return
    _apply_refusal_action(c, reason, action, res.get("speech"), llm_action=action,
                          said=str(ctx.get("text") or c.st["dialog"].get("child_said") or ""))


REFUSAL_LEAD_DEFAULT = "그렇구나."
REFUSAL_LEAD_MAX = 40        # LLM 말의 첫 문장을 앞말로 쓰는 길이 한도


def _refusal_lead(st: dict, speech: Optional[str]) -> str:
    """'다른 것부터' 제안 앞에 붙일 공감하는 말: LLM 말의 첫 문장만 쓴다. 물음이거나, 퀘스트 이름이 들었거나(뒤의 제안과
    어긋날 수 있다), 길면 기본 말로."""
    first = re.split(r"(?<=[.!?])\s+", (speech or "").strip(), maxsplit=1)[0].strip()
    if not first or "?" in first or len(first) > REFUSAL_LEAD_MAX:
        return REFUSAL_LEAD_DEFAULT
    if any(wording.kid_title(st, q) in first for q in pending_quests(st)):
        return REFUSAL_LEAD_DEFAULT
    return first if first[-1] in ".!" else first + "."


def _apply_refusal_action(c: Ctx, reason: str, action: str, speech: Optional[str], llm_action: Optional[str] = None,
                          said: Optional[str] = None) -> None:
    """said: 아이가 한 거절 말(LLM 분류를 거친 경우) — '다른 것부터'(reorder)에서 싫다고 한 퀘스트를 가려내는 데 쓴다."""
    st = c.st
    r = st["refusal"]
    r["last_reason"] = reason
    resume = r.get("resume_phase") or "quest_select"
    first_toy = next((t["name"] for t in st["toys"] if t["status"] in ("waiting", "on_floor")), _first_toy_name(st))
    aq0 = active_quest(st)
    # 진행 중 퀘스트가 있으면 '같이 골라보자'는 의미가 없다 → 그 자리에서 하나씩 안내 (기존 동작)
    if action == "pick_for_child" and aq0:
        action = "guide_at_box"
    if action == "guide_at_box" and aq0 and aq0["type"] != "toy_rescue":
        action = "tiny_step"  # 독서 퀴즈·가방 챙기기 중에는 정리 구역으로 가지 않는다 → '아주 조금만'
    if action == "split_task":
        action = "tiny_step"
    # '다른 것부터'(reorder): 아이가 말에서 싫다고 한 퀘스트는 뒤로 미룬다. 그 퀘스트만 남았으면 미룰 곳이 없으니 '아주 조금만'
    # (2026-11-16 실제 LLM 확인: "책이 재미없어서 하기 싫어"에 독서를 맨 앞으로 옮기고 있었다)
    avoid: list = []
    if action == "reorder" and not aq0:
        pend0 = pending_quests(st)
        avoid = [q["id"] for q in pend0 if _quest_named(q, said or "", st)]
        if pend0 and len(avoid) == len(pend0):
            action = "tiny_step"
    if action in ("pick_for_child", "tiny_step") and not (active_quest(st) or pending_quests(st)):
        action = "offer_break"
    if llm_action and action != llm_action:
        speech = None  # 서버가 행동을 바꿨으면 LLM 말도 버린다 (말과 행동이 어긋나지 않게)
    c.log("refusal_action", f"{reason} → {action}")
    if action == "pick_for_child":
        opts = sorted(pending_quests(st), key=lambda q: (q.get("est_min") or 99, q.get("order") or 99))
        r["mode"] = "pick"
        r["pick"] = {"recommended": opts[0]["id"],
                     "options": [{"quest_id": q["id"], "title": wording.kid_title(st, q), "type": q["type"],
                                  "est_min": q.get("est_min") or EST_MIN_DEFAULT.get(q["type"], 5), "points": q["points"]} for q in opts]}
        first = opts[0]
        c.say(speech or f"같이 골라보자. 짧은 것부터 하면 금방 끝나. {wording.kid_title(st, first)}부터 해볼까? "
                        f"{r['pick']['options'][0]['est_min']}분이면 끝나.",
              choices=[choice("pick", "이거 할래", "refusal_pick", {"quest_id": first["id"]})], listen=True)
        return
    if action == "tiny_step":
        q = active_quest(st) or pending_quests(st)[0]
        one = {"reading_quiz": ("딱 1문제만", "하나만 풀고 끝"), "toy_rescue": ("딱 1마리만", "하나만 데려다주고 끝"),
               "pack": ("이것만 넣기", "가방에 넣으면 끝")}.get(q["type"], ("딱 하나만", "하나만 하고 끝"))
        r["mode"] = "tiny"
        r["tiny"] = {"quest_id": q["id"], "title": wording.kid_title(st, q), "type": q["type"], "options": [
            {"id": "one", "label": one[0], "sub": one[1], "points": PACK_POINTS if q["type"] == "pack" else 10},
            {"id": "five_min", "label": f"{FIVE_MIN}분만 해볼게", "sub": "타이머 끝나면 멈춰도 돼", "points": None},
            {"id": "later", "label": "나중에 할래", "sub": "조금 있다 다시 물어봐", "points": None},
        ]}
        c.say(speech or f"그런 날도 있어. 그럼 아주 조금만 해볼까? {one[0]} 하면 바로 10점!",
              choices=[choice("one", one[0], "refusal_tiny", {"option": "one"}),
                       choice("five", f"{FIVE_MIN}분만", "refusal_tiny", {"option": "five_min"}),
                       choice("later", "나중에", "refusal_tiny", {"option": "later"})], listen=True)
        return
    if action == "offer_break":
        st["phase"] = "break"
        r["mode"] = None
        r["break_kind"] = "rest"
        r["break_ends_at"] = iso(c.now + timedelta(minutes=BREAK_MIN))
        scoring.break_taken(st)
        _reorder_book_first(c, "피곤하다고 해서 독서를 먼저 했어요.")
        c.say(speech or f"피곤하구나. {BREAK_MIN}분만 쉬었다가 하자.", choices=[choice("break_done", "다 쉬었어", "break_done")],
              dev_hint="5분 뒤 자동으로 돌아와요")
        return
    if st["overlay"] == "refusal":
        st["overlay"] = None
    r["resume_phase"] = None
    st["phase"] = resume if resume in ("quest_select", "quest_running") else "quest_select"
    if st["phase"] == "quest_running" and not active_quest(st):
        st["phase"] = "quest_select"
    rules.restore_safety_overlay(st, c.events)
    if action == "guide_at_box":
        q = quest_by_id(st, "q_toy")
        if st["phase"] == "quest_select" and q and q["status"] in ("pending", "hold"):
            h_start_quest(c, {"quest_id": q["id"]})
        aq = active_quest(st)
        toy_aq = aq if aq and aq["type"] == "toy_rescue" else None
        g = _set_guide(c, toy_aq, prefer=(st["toy_rescue"].get("guide") or {}).get("toy_id")) if toy_aq else None
        if g:  # 정리 구역 정면 대신 지금 넣을 장난감의 바구니 앞으로 (SPEC 11.3)
            _goto_guide(c, g)
            first_toy = _toy_name(st, g)
        elif toy_aq and _can_move(st) and not _side_pending(st) and st["robot"].get("moving_to") != "toy_box":
            _send_goto(c, "toy_box")
        # 방금 퀘스트를 시작했으면 시작 안내와 한 문장으로 (두 번 말하면 앞 말이 끊긴다)
        _say_more(c, speech or f"같이 가서 하나씩 해 보자. {first_toy}부터 넣어 볼까?", listen=True)
    elif action == "propose_parent_call":
        c.say(speech or "그럼 엄마한테 전화해 볼까?",
              choices=[choice("call", "엄마랑 통화", "call_parent"), choice("go", "그냥 할게", "continue_quest")], listen=True)
    elif action == "reorder":
        if avoid:
            pend = pending_quests(st)
            keep = [q["id"] for q in pend if q["id"] not in avoid]
            if keep and pend[0]["id"] in avoid:
                set_order(st, keep)
                quest_by_id(st, keep[0])["reason_changed"] = "아이가 싫다고 한 퀘스트를 뒤로 미뤘어요."
                c.log("reorder", "아이가 싫다고 한 퀘스트를 뒤로 미뤘어요.")
        else:
            _reorder_book_first(c, "아이가 싫다고 해서 쉬운 것을 먼저 했어요.")
        # LLM 말이 퀘스트를 권해도 제안(pending_offer)이 없으면 "응"이 통하지 않는다 → LLM 말은 첫 문장(공감)만 쓰고
        # 제안은 서버가 이름으로 한다: "… 그럼 ○○부터 해볼까?" — "응"이면 시작 (SPEC 16.2)
        if not _offer_quest(c, kind="next", lead=_refusal_lead(st, speech), declined=avoid):
            c.say(speech or "그럼 쉬운 것부터 해 볼까?", listen=True)
    else:  # split_task
        c.say(speech or f"그럼 {first_toy} 하나만 먼저 해 볼까?", listen=True)


@handler("break_done")
def h_break_done(c: Ctx, p: dict) -> None:
    st = c.st
    if st["phase"] != "break":
        return
    r = st["refusal"]
    resume = r.get("resume_phase") or "quest_select"
    st["phase"] = resume if resume in ("quest_select", "quest_running") else "quest_select"
    if st["phase"] == "quest_running" and not active_quest(st):
        st["phase"] = "quest_select"
    if st["overlay"] == "refusal":
        st["overlay"] = None
    r["break_ends_at"] = None
    r["resume_phase"] = None
    kind = r.get("break_kind")
    r["break_kind"] = None
    r["mode"] = None
    c.log("break", "쉬는 시간 끝" if kind != "later" else "나중에 → 다시 물어봄")
    if rules.restore_safety_overlay(st, c.events) is None and st["overlay"] is None:
        # 고르기 화면으로 돌아왔으면 퀘스트를 이름으로 제안한다 — "응"이면 시작 (SPEC 16.2)
        lead = "이제 다시 해 볼 시간이야! 아주 조금만 해도 괜찮아." if kind == "later" else "잘 쉬었어? 이제 다시 해 보자!"
        if _offer_quest(c, kind="short", lead=lead):
            return
        if kind == "later":
            c.say("이제 해 볼까? 아주 조금만 해도 괜찮아.", listen=True)
        else:
            c.say("잘 쉬었어? 이제 다시 해 보자!", listen=True)


@handler("refusal_pick")
def h_refusal_pick(c: Ctx, p: dict) -> None:
    """'같이 골라보자'에서 고른 퀘스트를 바로 시작 (SPEC 10.4)."""
    st = c.st
    q = quest_by_id(st, p.get("quest_id"))
    if not q or q["status"] not in ("pending", "hold"):
        raise ValueError("고를 수 없는 퀘스트")
    _close_refusal(c)
    if active_quest(st):
        raise ValueError("이미 진행 중인 퀘스트가 있어요")
    st["phase"] = "quest_select"
    set_order(st, [q["id"]])
    q["self_started"] = True
    c.log("refusal_pick", f"같이 골라보자 → {q['title']}")
    h_start_quest(c, {"quest_id": q["id"]})


@handler("refusal_tiny")
def h_refusal_tiny(c: Ctx, p: dict) -> None:
    """'그런 날도 있어' → 딱 하나만 / 5분만 / 나중에 (SPEC 10.4)."""
    st = c.st
    r = st["refusal"]
    opt = p.get("option")
    if opt not in ("one", "five_min", "later"):
        raise ValueError("option must be one|five_min|later")
    tiny = r.get("tiny") or {}
    q = quest_by_id(st, tiny.get("quest_id")) or active_quest(st) or (pending_quests(st)[0] if pending_quests(st) else None)
    if opt == "later":
        st["phase"] = "break"
        r["break_kind"] = "later"
        r["mode"] = None
        r["break_ends_at"] = iso(c.now + timedelta(minutes=LATER_MIN))
        scoring.break_taken(st)
        c.log("refusal_tiny", f"나중에 할래 → {LATER_MIN}분 뒤 다시 물어봄")
        c.say(f"알겠어, {LATER_MIN}분 뒤에 다시 물어볼게. 그동안 쉬고 있어.",
              choices=[choice("now", "지금 할래", "break_done")], dev_hint=f"{LATER_MIN}분 뒤 자동으로 돌아와요")
        return
    if not q:
        _close_refusal(c)
        return
    c.log("refusal_tiny", f"{opt} → {q['title']}")
    if q["status"] == "active":
        q["mini"] = _make_mini(st, q, opt, c.now)
        _close_refusal(c)
        st["phase"] = "quest_running"
        c.say("좋아, 조금만 해 보자! " + ("하나만 하면 돼." if opt == "one" else f"{FIVE_MIN}분만 하고 멈춰도 돼."), listen=True)
        return
    _close_refusal(c)
    st["phase"] = "quest_select"
    set_order(st, [q["id"]])
    h_start_quest(c, {"quest_id": q["id"], "mini": opt})


def _close_refusal(c: Ctx) -> None:
    st = c.st
    r = st["refusal"]
    if st["overlay"] == "refusal":
        st["overlay"] = None
    r["mode"] = None
    r["resume_phase"] = None
    rules.restore_safety_overlay(st, c.events)


@handler("continue_quest")
def h_continue_quest(c: Ctx, p: dict) -> None:
    st = c.st
    tr = st["toy_rescue"]
    q = active_quest(st)
    toy_q = q if q and q["type"] == "toy_rescue" and q["status"] == "active" else None
    # 시간 초과 질문에 '조금만 더' — 또는 같은 때 끝난 '5분만' 질문에 '더 할래' → 제한 시간도 연장 (SPEC 10.4)
    timed_out = bool(tr.get("timeout_asked")) or bool(toy_q and _timer_over(tr, c.now))
    if timed_out:
        tr["timer_ends_at"] = iso(c.now + timedelta(seconds=TIMER_EXTEND_SEC))
        tr["timeout_asked"] = False
    prefer = (tr.get("guide") or {}).get("toy_id")   # 지금 안내 중인 장난감 유지 (SPEC 11.2)
    if toy_q and _side_paused(st) and not (q.get("mini") or {}).get("asked"):
        # 측면 관찰 이동을 멈춘 뒤 "옆에서 다시 볼까?" → 응: 측면 관찰점으로 다시
        tr["observation"].pop("paused", None)
        c.log("observe", "측면 관찰 다시 하기")
        if not _can_move(st):
            c.say("좋아! 조금 있다가 옆으로 가서 볼게.", listen=True)
            return
        c.say("좋아!")
        _resume_side(c)
        return
    if q and q.get("mini"):
        q["mini"] = None
        c.log("mini", "조금만 → 계속하기")
        if q["type"] == "reading_quiz" and st["quiz"]["questions"] and st["quiz"]["idx"] < len(st["quiz"]["questions"]):
            c.say("좋아, 계속하자!")
            _ask_question(c)
            return
        g = _set_guide(c, toy_q, prefer=prefer) if toy_q else None
        if g:  # '딱 하나만' 뒤 "더 할래" → 다음 장난감 바구니로 (SPEC 11.3)
            c.say(f"좋아! {_next_guide_line(st, g, _goto_guide(c, g), calm=True)}", listen=True)
            return
        c.say("좋아, 계속하자! 정말 멋져.", listen=True)
        return
    # 진행 중인 퀘스트 없이 고르기 화면에서 "그냥 할게"(전화 제안 대신) → 퀘스트를 이름으로 제안한다 (SPEC 16.2)
    if not q and _offer_quest(c, kind="short", lead="좋아!"):
        return
    # 그 밖의 "계속하기"(시간 연장·그냥 할게)도 구조대 중이면 안내 바구니로 (이미 그 앞이면 이동 없음)
    g = _set_guide(c, toy_q, prefer=prefer) if toy_q else None
    moved = _goto_guide(c, g) if g else "blocked"
    tail = f" {_toy_name(st, g)} 집으로 갈게." if moved == "moved" else ""
    c.say(("좋아, 조금만 더 해 보자!" if timed_out else "좋아, 계속하자!") + tail, listen=True)


@handler("finish_partial")
def h_finish_partial(c: Ctx, p: dict) -> None:
    q = active_quest(c.st)
    if not q:
        return
    _finish_quest(c, q, "partial", p.get("reason") or "제한 시간이 끝나서 여기까지 했어요")
    c.notify("warning", "부분 완료", f"{q['title']}: 제한 시간이 끝나 {q['points_earned']}점으로 마무리했어요.")


# ============================================================ 바구니 안내 이동 (SPEC 11)
def _box_label(box: str) -> str:
    return BOX_LABEL.get(box, box)


def _toy_name(st: dict, g: Optional[dict]) -> str:
    t = toy_by_id(st, (g or {}).get("toy_id") or "")
    return t["name"] if t else "장난감"


def _guide_for(st: dict, q: Optional[dict], prefer: Optional[str] = None) -> Optional[dict]:
    """SPEC 11.2: 진행 중 장난감 퀘스트의 toy_ids 순서에서 rescued·missing 이 아닌 첫 장난감과 그 home_box.
    prefer(장난감 id)가 아직 남아 있으면 그 장난감(다른 바구니에 넣은 장난감, 이미 안내 중인 장난감)."""
    if not q or q.get("type") != "toy_rescue" or q.get("status") != "active":
        return None
    left = [t for t in (toy_by_id(st, tid) for tid in q.get("toy_ids", [])) if t and t["status"] not in ("rescued", "missing")]
    if not left:
        return None
    t = next((x for x in left if x["id"] == prefer), left[0])
    return {"toy_id": t["id"], "box": t["home_box"]}


def _set_guide(c: Ctx, q: Optional[dict], prefer: Optional[str] = None) -> Optional[dict]:
    g = _guide_for(c.st, q, prefer)
    c.st["toy_rescue"]["guide"] = g
    return g


def _guide_loc(g: Optional[dict]) -> Optional[str]:
    """위치 키 = "toy_" + reader_id (SPEC 11.1). 서버 허용 목록에 없으면 None."""
    loc = ("toy_" + str(g["box"])) if g and g.get("box") else None
    return loc if loc in LOCATION_IDS else None


def _can_move(st: dict) -> bool:
    """서버가 안내·관찰 이동을 내도 되는가. 안전·긴급 상황, 다른 화면(쉬는 시간·통화 등), 엄마 원격 조종 중에는 안 된다.
    화면이 내려가거나 원격이 끝나면 _resume_after_safety 가 이어서 보낸다."""
    return not _safety_up(st) and st["overlay"] is None and not st["robot"].get("remote_connected")


def _side_pending(st: dict) -> bool:
    """모두 구조 → 정면이 가려 측면 관찰점으로 가는 중(관찰 전)."""
    obs = st["toy_rescue"].get("observation")
    return bool(obs and obs.get("step") == "side" and obs.get("result") is None)


def _send_goto(c: Ctx, loc: str, own: bool = False) -> None:
    """own=True: 아이가 말로 시킨 이동 (SPEC 12). 그 밖의 서버 이동은 진행 중인 robot.task 를 지운다 (apply)."""
    rb = c.st["robot"]
    prev = rb.get("moving_to")
    (c.task_do if own else c.robot_do)("goto", location=loc)
    rb["moving_to"] = loc
    rb.pop("left_spot", None)
    if prev and prev != loc:
        # 가던 이동을 바꿨다: Temi가 앞 이동의 취소(ABORT)를 새 위치 이름으로 보고할 수 있다 (h_robot_failed)
        rb["redirect"] = {"location": loc, "at": iso(c.now)}
    else:
        rb.pop("redirect", None)


def _goto_guide(c: Ctx, g: Optional[dict]) -> str:
    """안내 바구니 앞으로 보낸다 (SPEC 11.2).
    'moved'(goto 보냄) | 'going'(이미 그리로 가는 중) | 'here'(이미 그 앞) | 'blocked'(이동 불가·측면 관찰 대기·모르는 위치).
    robot.left_spot: 주방문 관찰 위치로 보내졌었다 → 도착 보고 없이 바구니 앞을 떴을 수 있으니 location 만 믿지 않는다."""
    st = c.st
    loc = _guide_loc(g)
    if not loc or not _can_move(st) or _side_pending(st):  # 측면 관찰 대기 중이면 측면으로 가던 길을 지킨다
        return "blocked"
    rb = st["robot"]
    if rb.get("moving_to") == loc:
        if _child_moving(st):
            # 아이가 말로 시킨 같은 바구니 이동을 안내 이동으로 이어받는다 — 도착하면 안내 말, 돌아오기는 없음 (SPEC 12.2)
            rb["task"] = None
            c.log("command", f"말로 시킨 이동({loc})을 바구니 안내로 이어받음")
        return "going"
    if not rb.get("moving_to") and rb.get("location") == loc and not rb.get("left_spot"):
        return "here"
    _send_goto(c, loc)
    c.log("guide", f"{_toy_name(st, g)} 집({loc})으로 안내 이동")
    return "moved"


def _next_guide_line(st: dict, g: dict, moved: str, calm: bool = False) -> str:
    """다른 바구니로 가면 "다음은 벨리곰! 2번 상자로 갈게.", 같은 바구니(이미 그 앞·가는 중)면 "다음은 벨리곰이야!"."""
    name = _toy_name(st, g)
    if moved == "moved":
        lead = f"다음은 {wording.copula(name)}." if calm else f"다음은 {name}!"
        return f"{lead} {wording.toward(_box_label(g['box']))} 갈게."
    return f"다음은 {wording.copula(name)}" + ("." if calm else "!")


def _question_on_screen(st: dict) -> bool:
    return any(ch.get("cmd") in QUESTION_CMDS for ch in st["dialog"].get("choices") or [])


def _waiting_answer(st: dict, q: dict) -> bool:
    """아이 대답을 기다리는 질문(조금만 '더 할까?'·시간 초과·전화 제안·'엄마한테 전화해 볼까?')이 있으면 True — 안내 말로 덮지 않는다."""
    return bool((q.get("mini") or {}).get("asked") or st["toy_rescue"].get("timeout_asked") or st["dialog"].get("pending_offer")
                or _question_on_screen(st))


def _stop_question(st: dict, q: dict) -> Optional[tuple]:
    """이미 물어 놓고 대답을 기다리는 '여기까지 할까?' 질문의 (말, 선택지). 없으면 None."""
    if (q.get("mini") or {}).get("asked"):
        return MINI_LINE, _mini_choices()
    if q["type"] == "toy_rescue" and st["toy_rescue"].get("timeout_asked"):
        return TIMEOUT_LINE, _timeout_choices()
    if q["type"] == "toy_rescue" and _side_paused(st):
        return SIDE_STOP_LINE, _side_paused_choices()
    if q["type"] == "reading_quiz" and _choosing(st):     # 독서 퀴즈 책 고르기 (SPEC 4.4.2)
        return _choose_line(_choosing(st)), _choose_buttons(_choosing(st))
    if q["type"] == "reading_quiz":                       # 표지 대신 물은 "무슨 책이야?"·책 버튼 (SPEC 4.4.4)
        return _cover_question(st)
    return None


def _hold_for_answer(c: Ctx, q: dict) -> bool:
    """overlay가 내려간 뒤: 대답을 기다리는 질문이 있으면 이동하지 않고 그 질문을 지킨다 (True).
    안전 말 등이 질문 버튼을 지웠으면 다시 묻고, 화면이 떠 있는 동안 때가 된 질문('딱 하나만' 목표·5분·제한 시간)은 지금 묻는다."""
    st = c.st
    tr = st["toy_rescue"]
    if _question_on_screen(st) or st["dialog"].get("pending_offer"):
        return True
    held = _stop_question(st, q)
    if held:
        _say_more(c, held[0], choices=held[1], listen=True)
        return True
    if _mini_check(c, q, force=_five_min_over(q, c.now), merge=True):
        return True
    if q["type"] == "toy_rescue" and _timer_over(tr, c.now):
        tr["timeout_asked"] = True
        _say_more(c, TIMEOUT_LINE, choices=_timeout_choices(), listen=True)
        return True
    return False


def _continue_by_doing(c: Ctx, q: dict, what: str) -> None:
    """'여기까지 할까?'에 대답하지 않고 장난감을 또 넣었다 → 계속하는 걸로 본다.
    (다음 말이 질문 버튼을 지우므로 질문 표시를 남겨 두면 도착 멘트·안전 해제 뒤 이동이 계속 막힌다)"""
    tr = c.st["toy_rescue"]
    hit = False
    if (q.get("mini") or {}).get("asked"):
        q["mini"] = None
        hit = True
    if tr.get("timeout_asked"):
        tr["timeout_asked"] = False
        tr["timer_ends_at"] = iso(c.now + timedelta(seconds=TIMER_EXTEND_SEC))
        hit = True
    if hit:
        c.log("mini", f"'여기까지 할까?' 대답 대신 {what} → 계속하는 걸로")


def _say_more(c: Ctx, text: str, choices: Optional[list] = None, listen: Optional[bool] = None,
              dev_hint: Optional[str] = None) -> None:
    """이번 처리에서 이미 한 말(선택지 없음)이 있으면 한 문장으로 이어 말한다 (TTS가 끊기지 않게)."""
    prev = next((e for e in reversed(c.events) if e.get("kind") == "say"), None)
    if prev is not None and not prev.get("choices") and not c.st["dialog"].get("choices"):
        c.events.remove(prev)
        h = c.st["dialog"].get("history") or []
        if h and h[-1].get("who") == "temi" and h[-1].get("text") == prev["text"]:
            h.pop()   # 한 문장으로 다시 말하므로 앞 말은 대화 기록에서 뺀다
        text = f"{prev['text']} {text}"
    c.say(text, choices=choices, listen=listen, dev_hint=dev_hint)


def _observe_from_side(c: Ctx) -> None:
    """측면 관찰점 도착. 그 사이 다시 꺼낸 장난감이 있으면 관찰로 끝내지 않고 그 장난감 바구니로 안내한다."""
    st = c.st
    tr = st["toy_rescue"]
    if tr["rescued"] >= tr["total"]:
        _start_observation(c, "side")
        return
    tr["observation"] = None   # 다시 모두 넣으면 그 자리에서 정면 관찰부터 (h_rfid)
    q = active_quest(st)
    g = _set_guide(c, q, prefer=(tr.get("guide") or {}).get("toy_id"))
    c.log("observe", "측면 관찰 취소: 그 사이 다시 나온 장난감이 있어요")
    if not g:
        return
    name = _toy_name(st, g)
    moved = _goto_guide(c, g)
    c.say(f"{wording.subject(name)} 아직 밖에 있네? " + (f"{name} 집으로 갈게." if moved == "moved" else f"{wording.obj(name)} 넣어 줘."),
          listen=True)


def _resume_side(c: Ctx) -> None:
    """측면 관찰 대기 중 overlay가 내려갔다 → 측면 관찰점으로 다시 보내거나, 그 사이 도착했으면 지금 관찰."""
    st = c.st
    rb = st["robot"]
    if rb.get("moving_to") == "toy_box_side" or not _can_move(st):
        return
    if rb.get("location") == "toy_box_side" and not rb.get("moving_to") and not rb.get("left_spot"):
        _observe_from_side(c)
        return
    _send_goto(c, "toy_box_side")
    c.log("observe", "측면 관찰점으로 다시 이동")
    _say_more(c, "다시 옆으로 가서 볼게.")


def _arrived_at_guide(c: Ctx, loc: str) -> None:
    """안내 바구니 앞에 도착 → "여기가 곰돌이 집이야! 곰돌이를 넣어 줘." (SPEC 11.3)"""
    st = c.st
    q = active_quest(st)
    tr = st["toy_rescue"]
    g = tr.get("guide")
    if not g or loc != _guide_loc(g) or not q or q["type"] != "toy_rescue" or q["status"] != "active" \
            or st["phase"] != "quest_running" or st["overlay"] is not None or _waiting_answer(st, q):
        return
    toy = toy_by_id(st, g["toy_id"])
    if not toy or toy["status"] in ("rescued", "missing"):
        return
    obs = tr.get("observation")
    keep = [choice("give_up", "못 찾겠어", "give_up_toy", {"toy_id": toy["id"]})] \
        if obs and obs.get("result") == "floor_toys" else None  # 바닥 장난감 안내 중이면 '못 찾겠어'를 남긴다
    c.say(f"여기가 {toy['name']} 집이야! {wording.obj(toy['name'])} 넣어 줘.", choices=keep, listen=True)


# ============================================================ 장난감 구조대
@handler("rfid")
def h_rfid(c: Ctx, p: dict) -> None:
    st = c.st
    reader = str(p.get("reader_id") or "")
    uid = str(p.get("tag_uid") or "")
    present = bool(p.get("present", True))
    toy = toy_by_uid(st, uid)
    rescue_line: Optional[str] = None   # 구조 칭찬 — 다음 안내와 한 번에 말한다
    if not toy:
        c.log("rfid_unknown", f"모르는 태그 {uid} @ {reader} (present={present})")
        return
    q = active_quest(st)
    active = bool(q and q["type"] == "toy_rescue" and q["status"] == "active" and toy["id"] in q.get("toy_ids", []))
    tr = st["toy_rescue"]
    cur_guide = (tr.get("guide") or {}).get("toy_id")   # 지금 안내 중인 장난감은 남아 있는 한 유지 (SPEC 11.2)
    if present:
        if toy["home_box"] == reader:
            if toy["status"] != "rescued":
                if toy["status"] == "on_floor" and toy["id"] in st["camera"]["floor_toy_ids"]:
                    # 바닥에 있다고 판정된 뒤 아이가 실제로 넣었다 → 시뮬 플래그도 치운다
                    st["camera"]["floor_toy_ids"].remove(toy["id"])
                toy["status"] = "rescued"
                toy["rescued_at"] = hhmm(c.now)
                if (tr.get("help") or {}).get("toy_id") == toy["id"]:
                    tr["help"] = None   # 같이 찾던 장난감을 찾았다
                c.log("rescue", f"{toy['name']} 구조 ({reader})")
                if active:
                    _continue_by_doing(c, q, f"{toy['name']} 구조")
                    c.effect("rescue", scoring.TOY_POINTS, f"{wording.subject(toy['name'])} 집에 왔어!")
                    rescue_line = f"{wording.toy_praise(st)} {wording.subject(toy['name'])} 집에 왔어! +{scoring.TOY_POINTS}점"
        else:
            toy["status"] = "wrong_box"
            tr["wrong_box_last"] = {"toy_id": toy["id"], "reader_id": reader}
            c.log("wrong_box", f"{wording.subject(toy['name'])} {reader}에 들어감 (집은 {toy['home_box']})")
            if active:
                _continue_by_doing(c, q, f"{wording.obj(toy['name'])} 다른 상자에 넣음")
                # 그 장난감을 안내 대상으로 → 집 바구니 앞으로 (SPEC 11.3)
                moved = _goto_guide(c, _set_guide(c, q, prefer=toy["id"]))
                tail = {"moved": "내가 거기 가 있을게, 옮겨 줄래?", "going": "내가 거기 가 있을게, 옮겨 줄래?",
                        "here": "여기로 옮겨 줄래?"}.get(moved, "옮겨 줄래?")
                c.say(f"{toy['name']} 집은 {wording.copula(_box_label(toy['home_box']))}. {tail}", listen=True)
    else:
        if toy["status"] == "rescued":
            toy["status"] = "waiting"
            toy["rescued_at"] = None
            c.log("unrescue", f"{wording.subject(toy['name'])} 다시 나옴 (잠정 점수 회수)")
            if active:
                _set_guide(c, q, prefer=cur_guide)  # 다시 계산만, 이동 안 함 (흔들림 방지)
                line = f"{wording.subject(toy['name'])} 다시 나왔네?"
                held = _stop_question(st, q)   # 대답을 기다리던 '여기까지 할까?'는 버튼째 남긴다
                c.say(f"{line} {held[0]}" if held else line, choices=held[1] if held else None, listen=True)
        elif toy["status"] == "wrong_box":
            toy["status"] = "waiting"
            tr["wrong_box_last"] = None
            if active:  # 다른 바구니에서 꺼냄 → 집으로 옮기는 중이니 안내 대상은 그대로
                _set_guide(c, q, prefer=(tr.get("guide") or {}).get("toy_id"))
    if q and q["type"] == "toy_rescue":
        tr["rescued"] = sum(1 for t in st["toys"] if t["id"] in q["toy_ids"] and t["status"] == "rescued")
        tr["total"] = _toy_total(st, q)
    scoring.recompute_today(st)
    obs = tr.get("observation")
    safety = rules.is_safety_overlay(st["overlay"]) or st["overlay"] == VISITOR_OVERLAY
    # 다른 화면(안전·쉬는 시간·통화)이 떠 있으면 질문·이동은 미룬다 → 화면이 내려가면 _resume_after_safety 가 묻거나 보낸다
    busy = st["overlay"] is not None
    # 모두 구조됐고, 아직 관찰 전이거나 바닥 장난감 판정 뒤 다시 넣은 경우 → 관찰(정면), 그 자리에서 바로
    # (안전 상황·현관 확인 중이면 관찰도 미룬다 — 화면이 내려가면 _resume_toy 가 관찰한다)
    if active and tr["rescued"] >= tr["total"] and (not obs or obs.get("result") == "floor_toys") and not safety:
        tr["guide"] = None
        if rescue_line:
            c.say(rescue_line, listen=True)
        _start_observation(c, "front")
    elif rescue_line:
        g = _set_guide(c, q, prefer=cur_guide)
        if not busy and _mini_due(st, q):
            # '딱 하나만' 질문이 먼저: 다음 안내 말·이동은 "더 할래"(continue_quest) 뒤에
            c.say(rescue_line, listen=True)
            _mini_check(c, q)
        elif g and not busy:
            c.say(f"{rescue_line}. {_next_guide_line(st, g, _goto_guide(c, g))}", listen=True)
        else:
            c.say(rescue_line, listen=True)


def _judge_observation(st: dict, step: str) -> tuple[str, list[str]]:
    cam = st["camera"]
    q = active_quest(st)
    ids = q.get("toy_ids", []) if q else []
    if cam.get(f"occluded_{step}"):
        return "occluded", []
    floor = [t for t in (cam.get("floor_toy_ids") or []) if t in ids]
    if floor:
        return "floor_toys", floor
    return "ok", []


def _start_observation(c: Ctx, step: str) -> None:
    st = c.st
    tr = st["toy_rescue"]
    tr["observation"] = {"step": step, "result": None, "floor_toy_ids": []}
    tr["guide"] = None  # 모두 구조 → 안내 대상 없음 (SPEC 11.3)
    if not st["robot"]["camera_on"]:
        st["robot"]["camera_on"] = True
        c.robot_do("camera", on=True)
    if step == "front":
        c.say("바닥에 남은 친구 없는지 확인할게.", dev_hint="sim 카메라 플래그로 판정 (occluded_front / floor_toy_ids)")
    else:
        c.say("옆에서 다시 볼게.")
    set_listen(st, False, c.events)
    result, floor = _judge_observation(st, step)
    _apply_observation(c, step, result, floor)


def _apply_observation(c: Ctx, step: str, result: str, floor_ids: list[str]) -> None:
    st = c.st
    tr = st["toy_rescue"]
    q = active_quest(st)
    if not q or q["type"] != "toy_rescue":
        return
    tr["observation"] = {"step": step, "result": result, "floor_toy_ids": list(floor_ids)}
    c.log("observe", f"관찰({step}) → {result} {floor_ids or ''}")
    if result == "ok":
        missing = [t["name"] for t in st["toys"] if t["id"] in q.get("toy_ids", []) and t["status"] == "missing"]
        if missing:   # 못 찾은 장난감을 빼고 나머지는 다 정리했다 (SPEC 11.5)
            _finish_quest(c, q, "partial", f"{'·'.join(missing)} 인형을 못 찾았어요")
        else:
            _finish_quest(c, q, "done")
    elif result == "occluded":
        if step == "front":
            c.say("잘 안 보이네. 옆에서 같이 볼까?", dev_hint="로봇이 측면 관찰점으로 이동 → robot_arrived 후 2단계 관찰")
            if _can_move(st):  # 못 가면(통화 화면·원격 조종 중) 대기로 두고 화면이 내려갈 때 보낸다 (_resume_side)
                _send_goto(c, "toy_box_side")
            tr["observation"] = {"step": "side", "result": None, "floor_toy_ids": []}
        else:
            _finish_quest(c, q, "partial", "측면에서도 확인하지 못함")
            c.notify("warning", "부분 완료", f"{q['title']}: 바닥 확인이 어려워 {q['points_earned']}점으로 마무리했어요. 사진을 확인해 주세요.")
    elif result == "floor_toys":
        names = []
        for tid in floor_ids:
            t = toy_by_id(st, tid)
            if t:
                t["status"] = "on_floor"
                t["rescued_at"] = None
                names.append(t["name"])
        tr["rescued"] = sum(1 for t in st["toys"] if t["id"] in q["toy_ids"] and t["status"] == "rescued")
        scoring.recompute_today(st)
        first = floor_ids[0] if floor_ids else None
        # 바닥에 남은 장난감을 안내 대상으로 → 그 바구니 앞이 아니면 그리로 (측면 관찰점에서 판정된 경우 등)
        _goto_guide(c, _set_guide(c, q, prefer=first))
        c.say(f"{'·'.join(names)} 친구가 아직 밖에 있네? 상자에 넣어 줄래?",
              choices=[choice("give_up", "못 찾겠어", "give_up_toy", {"toy_id": first})] if first else None,
              listen=True, dev_hint="sim: 해당 장난감 RFID를 다시 올리거나 '못 찾겠어'")


@handler("observe_result")
def h_observe_result(c: Ctx, p: dict) -> None:
    step = p.get("step") if p.get("step") in ("front", "side") else "front"
    result = p.get("result") if p.get("result") in ("ok", "occluded", "floor_toys") else "ok"
    _apply_observation(c, step, result, list(p.get("floor_toy_ids") or []))


def _toy_total(st: dict, q: dict) -> int:
    """구조대 목표 수: 못 찾은(missing) 장난감은 뺀다 (SPEC 11.5). 나중에 찾아 넣으면 다시 센다."""
    return sum(1 for t in (toy_by_id(st, tid) for tid in q.get("toy_ids", [])) if t and t["status"] != "missing")


@handler("give_up_toy")
def h_give_up_toy(c: Ctx, p: dict) -> None:
    """'못 찾겠어' 2단계 (SPEC 11.5, 2026-11-10 실기기 피드백: 한 번 누르면 퀘스트가 통째로 끝나 '그냥 넘어가는' 것 같았다).
    1) 처음: 같이 찾기 안내 + [찾아볼게 / 그래도 못 찾겠어]. 2) 다시(confirm 또는 같은 장난감): 그 장난감만 '못 찾음'으로 빼고
    남은 장난감을 계속 안내한다. 남은 게 없을 때만 부분 완료로 끝낸다."""
    st = c.st
    q = active_quest(st)
    if not q or q["type"] != "toy_rescue":
        raise ValueError("장난감 구조대 진행 중이 아니에요")
    tr = st["toy_rescue"]
    toy = toy_by_id(st, p.get("toy_id") or "")
    if not toy or toy["id"] not in q.get("toy_ids", []) or toy["status"] in ("rescued", "missing"):
        toy = next((t for t in st["toys"] if t["id"] in q["toy_ids"] and t["status"] not in ("rescued", "missing")), None)
    if not toy:
        return
    helping = tr.get("help") or {}
    if not p.get("confirm") and helping.get("toy_id") != toy["id"]:
        tr["help"] = {"toy_id": toy["id"], "at": iso(c.now)}
        c.log("give_up", f"{toy['name']} 못 찾겠대요 → 같이 찾기 안내")
        c.say(f"괜찮아, 같이 찾아보자! {wording.topic(toy['name'])} 소파 밑이나 침대 옆, 이불 속에 잘 숨어. "
              f"찾으면 {_box_label(toy['home_box'])}에 넣어 줘.",
              choices=[choice("look", "찾아볼게", "keep_looking", {"toy_id": toy["id"]}),
                       choice("give_up", "그래도 못 찾겠어", "give_up_toy", {"toy_id": toy["id"], "confirm": True})],
              listen=True)
        return
    tr["help"] = None
    toy["status"] = "missing"
    toy["rescued_at"] = None
    if toy["id"] in st["camera"].get("floor_toy_ids", []):
        st["camera"]["floor_toy_ids"].remove(toy["id"])
    reason = f"{toy['name']} 인형을 못 찾겠어"
    c.log("give_up", reason)
    tr["rescued"] = sum(1 for t in st["toys"] if t["id"] in q["toy_ids"] and t["status"] == "rescued")
    tr["total"] = _toy_total(st, q)
    scoring.recompute_today(st)
    g = _set_guide(c, q)
    if not g:   # 남은 장난감이 없다 → 찾은 만큼 부분 완료
        _finish_quest(c, q, "partial", reason)
        c.notify("warning", "부분 완료", f"{q['title']}: \"{reason}\" → {q['points_earned']}점으로 마무리했어요.")
        return
    child = st.get("child", {}).get("name") or "아이"
    c.notify("warning", "못 찾은 장난감", f"{wording.subject(child)} {wording.obj(toy['name'])} 못 찾았어요. 나머지 장난감은 계속 정리하고 있어요.")
    moved = _goto_guide(c, g)
    c.say(f"괜찮아, {wording.topic(toy['name'])} 나중에 같이 찾자. {_next_guide_line(st, g, moved)}", listen=True)


@handler("keep_looking")
def h_keep_looking(c: Ctx, p: dict) -> None:
    """'찾아볼게' → 같이 찾기 안내를 닫고 계속 (못 찾음으로 빼지 않는다)."""
    st = c.st
    q = active_quest(st)
    if not q or q["type"] != "toy_rescue":
        raise ValueError("장난감 구조대 진행 중이 아니에요")
    tr = st["toy_rescue"]
    toy = toy_by_id(st, p.get("toy_id") or (tr.get("help") or {}).get("toy_id") or "")
    tr["help"] = None
    if toy and toy["status"] not in ("rescued", "missing"):
        c.say(f"좋아, 천천히 찾아봐! 찾으면 {_box_label(toy['home_box'])}에 넣어 줘.", listen=True)
    else:
        c.say("좋아, 천천히 해 보자!", listen=True)


# ============================================================ 독서 퀴즈
READ_PROMPT = "책을 보여줘! 화면 네모 안에 표지가 보이게 들어 줘."
BOOK_REQUEST_LINE = "이 책은 엄마한테 물어볼게."
BOOK_UNSURE_WORDS = ("몰라", "모르겠", "글쎄", "고민", "뭐가 좋", "뭘 읽", "뭐 읽")   # 고르는 중의 이 말 → 천천히 다시 묻는다
SHORT_BOOK_REPLY = 6     # 책 고르기 대답으로 짧은 별명('산타'·'수박'·'80일')만 말해도 되는 길이 (공백 없이)
READ_DONE_LEAD = "다 읽었구나!"
SHOW_COVER_PROMPT = "이제 표지를 보여 줘. 화면 네모 안에 표지가 보이게 들어 줘."
READING_DONE_TODAY_LINE = "독서 퀴즈는 오늘 벌써 했어!"
LIVE_QUEST_STATUSES = ("pending", "hold", "active")
LIVE_BOOK_REQUEST = ("pending", "later")   # 부모가 아직 승인할 수 있는 책 요청 (부모 앱이 '나중에'도 다시 승인하게 둔다)


def _start_reading(c: Ctx, q: dict, book: Optional[str]) -> None:
    """독서 퀴즈 시작 (4.4·4.4.2): 카메라·독서 구역으로 가기. 고를 책이 있고 아직 안 골랐으면 고를 책을 묻는다 —
    말 한 번에 이미 골랐거나("구름빵 읽을래") 책이 한 권인 퀴즈(부모가 추가·승인한 책, SPEC 4.4.4)면 그 책을 읽는 단계로."""
    st = c.st
    choices = _book_choices(q)
    if book in choices:
        q["book_title"] = book
    choosing = choices if choices and book not in choices else []
    reading = bool(q.get("book_title")) and not choosing
    n = 3
    st["quiz"] = {
        "book_title": None if choosing else q.get("book_title"), "choosing": choosing or None,
        "cover_verified": False, "questions": [], "idx": 0, "correct": 0,
        "hint_used": [False] * n, "wrong_count": [0] * n, "listening": False, "last_feedback": None, "reread_requested": False,
        "reading_book": reading,   # 책을 읽는 중 — '다 읽었어' 전에는 자동 표지 인식을 쉰다 (SPEC 4.4.3·4.4.4)
    }
    st["robot"]["camera_on"] = True
    c.robot_do("camera", on=True)
    c.robot_do("goto", location="reading")
    st["robot"]["moving_to"] = "reading"
    hint = f"sim: present_book '{q.get('book_title')}' 또는 카메라"
    if choosing:
        c.say(_choose_line(choosing), choices=_choose_buttons(choosing), listen=True,
              dev_hint="책 버튼 · 말('세계일주'·'구름빵'·'첫 번째') · sim present_book")
    elif reading:
        c.say(_picked_line(q["book_title"]), dev_hint=hint)
    else:
        _open_cover_stage(c, "", READ_PROMPT)


def _book_name(title: Optional[str]) -> str:
    return f"『{title}』"


def _picked_line(title: str) -> str:
    return f"좋아, {wording.obj(_book_name(title))} 읽자! 다 읽으면 '다 읽었어!' 하고 표지를 보여 줘."


def _book_choices(q: Optional[dict]) -> list[str]:
    """이 독서 퀴즈에서 고를 수 있는 책 — 두 권 이상일 때만 (SPEC 4.4.2)."""
    choices = [t for t in (q or {}).get("book_choices") or [] if isinstance(t, str) and t]
    return choices if len(choices) >= 2 else []


def _choosing(st: dict) -> list[str]:
    """지금 독서 퀴즈 책을 고르는 중이면 고를 책들, 아니면 []."""
    q = active_quest(st)
    if st["phase"] != "quest_running" or not q or q["type"] != "reading_quiz":
        return []
    return list(st["quiz"].get("choosing") or [])


def _choose_line(choices: list[str]) -> str:
    """예: 『80일 세계일주』랑 『구름빵』 중에 뭐 읽을래?"""
    return f"{wording.join_and([_book_name(t) for t in choices])} 중에 뭐 읽을래?"


def _choose_buttons(choices: list[str]) -> list:
    return [choice(f"book{i}", _book_name(t), "choose_book", {"title": t}) for i, t in enumerate(choices, 1)]


def _say_choose_again(c: Ctx, lead: str, choices: list[str]) -> None:
    """앞말 + 고를 책 질문(버튼·듣기)을 한 번에."""
    c.say(f"{lead} {_choose_line(choices)}".strip(), choices=_choose_buttons(choices), listen=True)


def _pick_book(c: Ctx, q: dict, title: str, how: str, speak: bool = True) -> None:
    """독서 퀴즈 책을 정한다. speak=True: 읽는 단계로 — '다 읽었어'(말·버튼) 전에는 자동 표지 인식을 쉰다 (SPEC 4.4.3).
    speak=False: 표지로 골라 바로 확인 말을 할 때."""
    st = c.st
    q["book_title"] = title
    st["quiz"]["book_title"] = title
    st["quiz"]["choosing"] = None
    st["quiz"]["reading_book"] = speak
    c.log("book_choice", f"『{title}』 고름 ({how})")
    if speak:
        # 「다 읽었어!」 버튼은 Temi 화면이 quiz.reading_book 을 보고 그린다 (대화 한마디로 버튼이 지워지지 않게)
        c.say(_picked_line(title), dev_hint=f"말 '다 읽었어' 또는 버튼 reading_done → 표지 (sim present_book '{title}' 은 바로 확인)")


def _read_done_said(text: str) -> bool:
    """'다 읽었어'·'읽고 왔어' (다시 읽기 4.4·고른 책 읽기 4.4.3 공통). "아직 못 읽었어"는 아니다."""
    return _has(text, ("읽었", "읽고 왔")) and not _has(text, ("아직", "안 읽", "못 읽", "안 다 읽", "못 다 읽", "덜 읽", "조금 읽",
                                                           "조금만 읽", "반만 읽"))


def _finish_book_reading(c: Ctx) -> None:
    """고른 책을 다 읽었다 → 표지 단계 (자동 표지 인식을 다시 켠다, SPEC 4.4.3)."""
    quiz = c.st["quiz"]
    quiz["reading_book"] = False
    c.log("book_choice", f"『{quiz.get('book_title')}』 다 읽음 → 표지 기다림")
    _open_cover_stage(c, READ_DONE_LEAD, SHOW_COVER_PROMPT)


@handler("reading_done")
def h_reading_done(c: Ctx, p: dict) -> None:
    """Temi 화면의 「다 읽었어!」 버튼 (고른 책을 읽는 중일 때만, SPEC 4.4.3)."""
    st = c.st
    q = active_quest(st)
    if st["phase"] != "quest_running" or not q or q["type"] != "reading_quiz" or not st["quiz"].get("reading_book"):
        raise ValueError("지금은 책을 읽는 중이 아니에요")
    _finish_book_reading(c)


@handler("choose_book")
def h_choose_book(c: Ctx, p: dict) -> None:
    """Temi 화면의 책 버튼 (SPEC 4.4.2)."""
    choices = _choosing(c.st)
    title = str(p.get("title") or "")
    if not choices:
        raise ValueError("지금은 책을 고를 때가 아니에요")
    if title not in choices:
        raise ValueError("고를 수 없는 책")
    _pick_book(c, active_quest(c.st), title, "버튼")


def _reading_quest_for(st: dict, title: str) -> Optional[dict]:
    """이 책을 읽는(또는 고를 수 있는) 독서 퀴즈 퀘스트 — 남은(진행 중) 퀘스트를 먼저."""
    found = [x for x in st["quests"] if x.get("type") == "reading_quiz"
             and (x.get("book_title") == title or title in _book_choices(x))]
    return next((x for x in found if x["status"] in LIVE_QUEST_STATUSES), None) or next(iter(found), None)


def _finished_book_line(st: dict, title: str) -> Optional[str]:
    """이 책의 독서 퀴즈가 이미 끝났으면 그 말 (SPEC 4.4.3). 고를 수 있던 다른 책을 읽고 끝났으면 「독서 퀴즈는 오늘 벌써 했어!」
    — 읽지 않은 책을 '벌써 했어'라고 하지 않는다. 남은 퀘스트이거나 퀘스트가 없으면 None."""
    has = _reading_quest_for(st, title)
    if not has or has["status"] in LIVE_QUEST_STATUSES:
        return None
    if has.get("book_title") == title:
        return f"{wording.topic(_book_name(title))} 오늘 벌써 했어!"
    return READING_DONE_TODAY_LINE


def _asked_line(title: str) -> str:
    return f"{wording.topic(_book_name(title))} 엄마한테 벌써 물어봤어. 조금만 기다려 줘!"


def _book_said_in_reading(c: Ctx, q: dict, text: str) -> bool:
    """독서 퀴즈 표지 단계에서 책 이름을 말했다 (SPEC 4.4.2). 처리했으면 True.
    - 고를 책 → 그 책으로 (고르는 중이 아니어도 표지 전이면 바꾼다). "첫 번째"·"아무거나"·"영어책"은 고르는 중에만.
    - 집에 있는 다른 책(산타·수박) → 부모 승인 요청(이미 퀘스트가 있으면 그건 따로 하자고), 고르는 중이면 다시 묻는다.
    - 여러 권을 말했거나 "몰라"·"응"이면(고르는 중) 다시 묻는다. 그 밖의 말은 아래(거절·대화)로."""
    st = c.st
    quiz = st["quiz"]
    if quiz.get("cover_verified") or quiz.get("questions") or quiz.get("reread_requested"):
        return False
    if _cover_question(st):
        return _cover_answer(c, q, text)      # "무슨 책이야? 제목을 말해 줘."의 대답 (SPEC 4.4.4)
    choosing = _choosing(st)
    wants = book_catalog.wants_book(text)
    short_ok = wants or bool(choosing and len(book_catalog.norm(text)) <= SHORT_BOOK_REPLY)
    found = book_catalog.named_books(st, text, short_ok=short_ok)
    picked = book_catalog.pick_named(found, text)
    if picked is None and choosing:
        picked = book_catalog.pick_from_choices(st, choosing, text)
    if picked is None:
        if choosing and not _has(text, REFUSE_WORDS) and (_has(text, BOOK_UNSURE_WORDS) or short_answer(text) == "yes"):
            _say_choose_again(c, "천천히 골라도 돼.", choosing)
            return True
        return False
    if picked == book_catalog.AMBIGUOUS:
        if choosing:
            _say_choose_again(c, "한 권만 골라 줘!", choosing)
        return bool(choosing)
    if picked == q.get("book_title") and not choosing:
        return False          # 지금 읽는 책 이야기("구름빵 다 읽었어") — 표지를 기다린다
    if picked in _book_choices(q):
        _pick_book(c, q, picked, "말")
        return True
    # 고를 책이 아닌 책은 원하는 말이 있거나, 고르는 중에 이름만 대답했을 때("산타!")만 — "수박 먹고 싶어"·"산타 언제 와"는 대화 (SPEC 4.4.3)
    if not (wants or (choosing and book_catalog.bare_title(text, found))):
        return False
    line = _wish_line(c, picked, "voice")
    if not line:
        return False
    if choosing:
        _say_choose_again(c, line, choosing)
    else:
        c.say(line)
    return True


def _book_said_at_select(c: Ctx, text: str) -> bool:
    """퀘스트 고르기에서 책 이름을 말했다 (SPEC 4.4.2): 그 책 독서 퀴즈가 남아 있으면 그 책으로 바로 시작("구름빵 읽을래"),
    집에 있는 다른 책이면 부모 승인 요청("산타 책 읽고 싶어"). 짧은 별명은 원하는 말('읽을래'·'책'·'할래')과 같이 있을 때만,
    긴 이름도 원하는 말이 있거나 이름만 말했을 때만 — "수박 수영장 재밌었어"는 대화다. 처리했으면 True."""
    st = c.st
    wants = book_catalog.wants_book(text)
    found = book_catalog.named_books(st, text, short_ok=wants)
    picked = book_catalog.pick_named(found, text)
    if not picked or picked == book_catalog.AMBIGUOUS or not (wants or book_catalog.only_title(text, found)):
        return False
    q = next((x for x in pending_quests(st) if x["type"] == "reading_quiz"
              and (x.get("book_title") == picked or picked in _book_choices(x))), None)
    if q and not active_quest(st):
        c.log("choose", f"책 이름으로 고름 → {q['title']} 『{picked}』")
        _start_chosen(c, q, book=picked if picked in _book_choices(q) else None)
        return True
    line = _wish_line(c, picked, "voice")
    if not line:
        return False
    _chat_say(c, line)
    return True


def _wish_line(c: Ctx, title: str, via: str) -> Optional[str]:
    """아이가 원한 집에 있는 책(SPEC 4.4.2): 퀘스트가 이미 있으면 그 말, 원할 수 있는 책(requestable)이면 부모 승인 요청을 만들고
    "이 책은 엄마한테 물어볼게.", 그 밖에는 None(말로는 요청하지 않는다 — 표지를 보여 주면 예전처럼 승인 요청)."""
    st = c.st
    name = _book_name(title)
    has = _reading_quest_for(st, title)
    if has:
        if has["status"] in LIVE_QUEST_STATUSES:
            return f"{wording.topic(name)} 따로 퀴즈가 있어. 이거 하고 나서 해 보자!"
        return _finished_book_line(st, title)
    book = book_catalog.find(st, title)
    if not book or not book.get("requestable"):
        return None
    if not _request_book(c, title, via):
        return _asked_line(title)
    return f"{wording.obj(name)} 읽고 싶구나! {BOOK_REQUEST_LINE}"


def _book_request(st: dict, title: str, statuses: tuple) -> Optional[dict]:
    """이 책의 퀴즈 추가 요청(new_book_quest) 중 상태가 statuses 인 것."""
    return next((a for a in st["parent"]["approvals"] if a["type"] == "new_book_quest" and a["status"] in statuses
                 and (a.get("data") or {}).get("book_title") == title), None)


def _book_quest_exists(st: dict, title: str) -> bool:
    """이 책(book_title)의 독서 퀴즈 퀘스트가 이미 있나 — 같은 책 요청을 두 번 승인해도 퀘스트·점수를 두 번 만들지 않게."""
    return any(x.get("type") == "reading_quiz" and x.get("book_title") == title for x in st["quests"])


def _request_book(c: Ctx, title: str, via: str) -> bool:
    """책 퀴즈 추가 부모 승인 요청 new_book_quest (4.4). 같은 책의 요청이 아직 승인될 수 있으면(기다림·나중에) 만들지 않고 False.
    via: cover(모르는 책 표지) | known_cover(집에 있는 책 표지) | voice(말로 원함, SPEC 4.4.2)."""
    st = c.st
    if _book_request(st, title, LIVE_BOOK_REQUEST):
        return False
    child = st["child"]["name"]
    what = {"cover": f"{child}가 등록되지 않은 책을 보여줬어요.",
            "known_cover": f"{child}가 {_book_name(title)} 표지를 보여 줬어요.",
            "voice": f"{child}가 {wording.obj(_book_name(title))} 읽고 싶대요."}[via]
    ap = {"id": next_id(st, "a"), "type": "new_book_quest", "title": f"『{title}』 퀴즈를 추가할까요?",
          "detail": f"{what} 승인하면 독서 퀴즈(30점)가 추가돼요.",
          "status": "pending", "created_at": hhmm(c.now), "options": ["나중에", "승인하기"], "data": {"book_title": title, "via": via}}
    st["parent"]["approvals"].insert(0, ap)
    c.notify("info", "새 책", f"『{title}』 퀴즈 추가 승인을 기다려요.")
    return True


def _book_synopsis(st: dict, book: str) -> Optional[str]:
    """퀴즈 만들 때 LLM 에 주는 줄거리: 인쇄 시연판은 쪽별 본문, 집에 있는 책은 목록의 한국어 요약 (SPEC 4.4.2)."""
    return BOOK_SYNOPSIS.get(book) or (book_catalog.find(st, book) or {}).get("summary")


def _after_book_decision(c: Ctx, line: str, new_q: Optional[dict]) -> None:
    """부모가 책 퀴즈 요청에 답한 뒤 Temi 의 말 (SPEC 4.4.2). 책을 고르는 중이면 고를 책을 다시 묻고(버튼이 지워지지 않게),
    퀘스트 고르기 화면에서 집에 있는 책이 추가됐으면 그 퀘스트를 맨 앞으로 해 제안한다("응"이면 시작)."""
    st = c.st
    choosing = _choosing(st)
    if choosing and st["overlay"] is None and not _safety_up(st):
        _say_choose_again(c, f"{line} 그 책은 이거 하고 나서 하자." if new_q else line, choosing)
        return
    if _cover_question(st) and st["overlay"] is None and not _safety_up(st):
        _say_in_cover(c, f"{line} 그 책은 이거 하고 나서 하자." if new_q else line)
        return
    card_pressed = any(x.get("cmd") == "start_quest" for x in st["dialog"].get("choices") or [])
    if new_q and st["phase"] == "quest_select" and not card_pressed and st["overlay"] is None and not _safety_up(st):
        set_order(st, [new_q["id"]])
        if _offer_quest(c, kind="short", lead=line):
            return
    c.say(line)


@handler("present_book")
def h_present_book(c: Ctx, p: dict) -> None:
    _handle_book_title(c, str(p.get("title") or ""), 1.0, how="sim")


AUTO_COVER_MIN_CONF = 0.6      # 실시간 자동 프레임은 이 신뢰도 이상일 때만 반응 (SPEC 10.7)
AUTO_NEW_BOOK_MIN_CONF = 0.85  # 자동 프레임으로 미등록 책 승인 요청을 만들려면


@handler("book_cover")
def h_book_cover(c: Ctx, p: dict) -> None:
    from .vision import registered_titles
    img = str(p.get("image_base64") or "")
    if not img:
        raise ValueError("image_base64가 비어 있어요")
    auto = bool(p.get("auto"))
    q = active_quest(c.st)
    quiz = c.st["quiz"]
    if auto and not (q and q["type"] == "reading_quiz" and not quiz.get("cover_verified") and not quiz.get("reading_book")):
        return  # 표지 단계가 아니면(고른 책을 읽는 중 포함, SPEC 4.4.3) 자동 프레임은 무시
    if auto and (c.st["dialog"].get("thinking") or quiz.get("auto_done") or c.st["overlay"] is not None):
        return  # 자동 프레임 12장을 다 썼으면 LLM 을 부르지 않는다 — 「다시 보기」(cover_retry)가 다시 센다 (SPEC 4.4.4)
    if not auto and _cover_done(c.st):
        c.log("book_cover", "이미 표지를 확인해서 사진을 보지 않음")     # 촬영 화면이 떠 있는 사이 말·버튼으로 확인했다
        return
    if not auto:
        c.say("표지를 보고 있어…", dev_hint="LLM 비전 호출 중")
    # 책을 고르는 중의 프레임(그때는 책 버튼이 이미 있다)과 독서 구역으로 가는 중의 프레임은 세지 않는다
    if auto and _cover_quest(c.st) and not _cover_moving(c.st, c.now):
        quiz["auto_tries"] = int(quiz.get("auto_tries") or 0) + 1
        quiz["auto_done"] = quiz["auto_tries"] >= cover.AUTO_MAX_TRIES
    titles = registered_titles(c.st)
    if q and q.get("book_title") in titles:  # 지금 퀴즈 책을 맨 앞에 (mock 수동 인식이 첫 책을 고르므로)
        titles = [q["book_title"]] + [t for t in titles if t != q["book_title"]]
    c.ask_llm("recognize_book_cover", {"image_base64": img, "registered_titles": titles, "auto": auto,
                                       "covers": book_catalog.cover_hints(c.st)},   # 집에 있는 책의 영어 표지 (SPEC 4.4.2)
              "llm_recognize_book_cover", ctx={"auto": auto})


@handler("llm_recognize_book_cover")
def h_llm_recognize_book_cover(c: Ctx, p: dict) -> None:
    res = p.get("result") or {}
    auto = bool((p.get("ctx") or {}).get("auto"))
    late = "다른 화면이 떠 있음" if c.st["overlay"] is not None or _safety_up(c.st) else "이미 확인함" if _cover_done(c.st) else None
    if late:       # 인식은 1~4초 걸린다 — 그사이 안전 안내·거절·통화 화면이 떴거나 말·버튼으로 확인했으면 말하지도 다시 만들지도 않는다
        c.log("book_cover", f"늦게 온 표지 결과를 쓰지 않음 ({late})")
        return
    if cover.unseen(res):
        _cover_unseen(c, auto)
        return
    _handle_book_title(c, str(res.get("title") or ""), float(res.get("confidence") or 0), auto=auto)
    _cover_check(c)       # 12번째 프레임까지 못 알아봤으면(또는 그사이 25초가 지났으면) 제목을 묻는다 (SPEC 4.4.4)


def _handle_book_title(c: Ctx, title: str, confidence: float, auto: bool = False, how: str = "camera") -> None:
    """표지 인식 결과 (4.4·4.4.2). 집에 있는 책의 영어 표지·별명은 먼저 한국어 제목으로 바꾼다(book_catalog.resolve).
    책을 고르는 중(또는 표지 전)에 고를 책의 표지를 보이면 그 책으로 고르고 바로 확인한다."""
    st = c.st
    q = active_quest(st)
    known = book_catalog.resolve(st, title)
    name = known or title
    reg = match_registered(name, st)
    if auto and (not title or confidence < AUTO_COVER_MIN_CONF or (not (reg or known) and confidence < AUTO_NEW_BOOK_MIN_CONF)):
        return  # 실시간 프레임은 확실할 때만 말한다 (2.5초마다 "안 보여"를 반복하지 않도록). 집에 있는 책은 등록 책 기준
    reading = bool(q and q["type"] == "reading_quiz" and q["status"] == "active")
    if auto and reading and (st["quiz"].get("cover_verified") or st["quiz"].get("reading_book")):
        return   # 말로 고른 책을 읽는 중('다 읽었어' 전)에 늦게 온 자동 프레임도 버린다 (SPEC 4.4.3)
    c.log("book_cover", f"표지: {name or '(인식 실패)'} (신뢰도 {confidence:.2f}) → {'등록' if reg else '미등록'}" + (" · 자동" if auto else ""))
    choosing = _choosing(st)
    if not title:
        if choosing:
            _say_choose_again(c, "표지가 잘 안 보여. 조금 더 가까이 보여 줄래?", choosing)
        else:
            _say_in_cover(c, "표지가 잘 안 보여. 조금 더 가까이 보여 줄래?")
        return
    if reading and reg and _cover_picks_book(c, q, reg, choosing, auto, how):
        return
    if _cover_said_before(st, name, auto):
        return   # 자동 프레임은 표지 단계마다 같은 책에 한 번만 말한다 — 2.5초마다 같은 말·승인 요청을 되풀이하지 않게 (SPEC 4.4.3)
    if reading and reg:
        if choosing:
            _say_choose_again(c, f"{wording.topic(_book_name(reg))} 따로 퀴즈가 있어. 이번엔", choosing)
        else:
            _say_in_cover(c, f"그 책은 {wording.copula(_book_name(reg))}. 지금은 {_book_name(q.get('book_title'))} 퀴즈 중이야.")
        return
    if reg:
        c.say(_finished_book_line(st, reg) or f"{wording.topic(_book_name(reg))} 독서 퀴즈를 시작한 다음에 보여 줘!")
        return
    _cover_request(c, name, bool(known), choosing, auto)


def _cover_picks_book(c: Ctx, q: dict, reg: str, choosing: list[str], auto: bool, how: str = "camera") -> bool:
    """독서 퀴즈 중에 고를 책·읽는 책의 표지를 보였다: 그 책으로 고르고, 지금 책이면 확인한다. 처리했으면 True.
    자동 프레임은 고르는 중이면 고르기만 하고 읽는 단계로 — 책을 들어 보였다고 읽기 전에 퀴즈를 시작하지 않는다 (SPEC 4.4.3)."""
    st = c.st
    if auto and choosing and reg in choosing:
        _pick_book(c, q, reg, "표지")
        return True
    if reg in _book_choices(q) and reg != q.get("book_title") and not st["quiz"].get("cover_verified"):
        _pick_book(c, q, reg, "표지", speak=False)     # 고를 책의 표지 — 마음을 바꿔 다른 책을 보여 줘도 그 책으로
    elif choosing and reg in choosing:
        _pick_book(c, q, reg, "표지", speak=False)
    if reg == q.get("book_title") and not _choosing(st):
        if not _cover_done(st):      # 이미 확인한 책을 또 보여 줬으면(sim) 그대로 — 다시 만들면 풀던 문제와 점수가 지워진다
            _verify_cover(c, q, reg, how)
        return True
    return False


def _cover_said_before(st: dict, name: str, auto: bool) -> bool:
    """이 표지 단계에서 같은 책에 이미 말했나 (자동 프레임만 True — 사람이 누른 「지금 찍어 보내기」·sim 은 언제나 답한다).
    처음 보는 책이면 적어 둔다. 기록은 독서 퀴즈를 새로 시작하면(_start_reading) 지워진다."""
    quiz = st["quiz"]
    said = list(quiz.get("covers_said") or [])
    if name in said:
        return auto
    quiz["covers_said"] = [*said, name]
    return False


def _cover_request(c: Ctx, name: str, known: bool, choosing: list[str], auto: bool) -> None:
    """표지로 본 등록 안 된 책 → 부모 승인 요청 (4.4, 집에 있는 책이면 한국어 제목으로). 같은 책 요청이 아직 승인될 수 있으면
    새로 만들지 않고 「벌써 물어봤어」, 부모가 거절한 책은 자동 프레임으로 다시 묻지 않는다 (SPEC 4.4.3)."""
    if auto and _book_request(c.st, name, ("declined",)):
        return
    if _request_book(c, name, "known_cover" if known else "cover"):
        line = BOOK_REQUEST_LINE
    else:
        line = _asked_line(name) if known else "그 책은 엄마한테 벌써 물어봤어. 조금만 기다려 줘!"
    if choosing:
        _say_choose_again(c, line, choosing)
    else:
        _say_in_cover(c, line, dev_hint="부모 앱 ⑦ 승인 요청")


# ---- 표지를 카메라로 확인하지 못할 때: 제목 묻기 → 책 버튼 → 그냥 시작 (SPEC 4.4.4)
def _cover_quest(st: dict) -> Optional[dict]:
    """표지 단계(책은 정했고 표지 확인 전)면 그 독서 퀴즈 퀘스트, 아니면 None. 고르는 중·읽는 중은 아니다."""
    q = active_quest(st)
    quiz = st["quiz"]
    if st["phase"] != "quest_running" or not q or q["type"] != "reading_quiz" or q["status"] != "active":
        return None
    if any(quiz.get(k) for k in ("cover_verified", "reading_book", "choosing", "questions")):
        return None
    return q


def _cover_done(st: dict) -> bool:
    """진행 중인 독서 퀴즈의 표지를 이미 확인했나 — 그 뒤의 사진·늦은 인식 결과는 쓰지 않는다."""
    q = active_quest(st)
    return bool(st["quiz"].get("cover_verified") and st["phase"] == "quest_running" and q and q["type"] == "reading_quiz"
                and q["status"] == "active")


def _cover_books(q: dict) -> list[str]:
    """표지 대신 고를 수 있는 책: 지금 고른 책을 맨 앞에, 이 퀴즈에서 고를 수 있던 다른 책."""
    title = q.get("book_title")
    return [title, *[t for t in _book_choices(q) if t != title]]


def _cover_question(st: dict) -> Optional[tuple]:
    """표지 대신 물어 놓은 질문의 (말, 버튼). 묻지 않았으면 None."""
    q = _cover_quest(st)
    step = st["quiz"].get("cover_ask")
    if not q or not step:
        return None
    if step == cover.ASK_TITLE:
        return cover.ASK_LINE, []
    books = [choice(f"cover{i}", _book_name(t), "cover_book", {"title": t}) for i, t in enumerate(_cover_books(q), 1)]
    return cover.PICK_LINE, [*books, choice("skip", cover.SKIP_LABEL, "cover_skip")]


def _open_cover_stage(c: Ctx, lead: str, prompt: str) -> None:
    """표지 단계를 연다(다시 연다). 표지를 볼 수 있는 LLM 이 없으면 기다리지 않고 바로 제목을 묻는다."""
    st = c.st
    quiz = st["quiz"]
    quiz.update({"auto_tries": 0, "auto_done": False, "cover_ask": None, "cover_since": iso(c.now)})
    if cover.vision_down(st["llm"]):
        _ask_cover_title(c, "표지 인식을 쓸 수 없음", lead)
        return
    c.say(f"{lead} {prompt}".strip(), dev_hint=f"sim: present_book '{quiz.get('book_title')}' 또는 카메라")


def _ask_cover_title(c: Ctx, why: str, lead: str = "") -> None:
    _cover_ask(c, cover.ASK_TITLE, f"표지 대신 제목을 물어요 ({why})", lead)


def _show_cover_buttons(c: Ctx, why: str, lead: str = "") -> None:
    _cover_ask(c, cover.ASK_BUTTONS, f"표지 대신 책 버튼을 보여요 ({why})", lead)


def _cover_ask(c: Ctx, step: str, note: str, lead: str) -> None:
    quiz = c.st["quiz"]
    quiz["cover_ask"] = step
    quiz["cover_since"] = iso(c.now)
    c.log("book_cover", note)
    line, buttons = _cover_question(c.st)
    _say_more(c, f"{lead} {line}".strip(), choices=buttons or None, listen=True,
              dev_hint=f"말로 책 제목 · '그냥 시작' · sim present_book '{quiz.get('book_title')}'")


def _say_in_cover(c: Ctx, line: str, dev_hint: Optional[str] = None) -> None:
    """표지 단계에서 하는 말. 표지 대신 물어 놓은 질문이 있으면 버튼째 뒤에 다시 붙이고, 기다리는 시간은 새로 센다."""
    st = c.st
    held = _cover_question(st)
    if held:
        c.say(f"{line} {held[0]}", choices=held[1] or None, listen=True, dev_hint=dev_hint)
    else:
        c.say(line, dev_hint=dev_hint)
    if _cover_quest(st):
        st["quiz"]["cover_since"] = iso(c.now)


def _cover_moving(st: dict, now: datetime) -> bool:
    """Temi 가 가는 중 — 이번 출발(robot.motion_changed_at)부터 최대 60초. 도착 보고가 빠져도 표지 단계에 갇히지 않게."""
    rb = st["robot"]
    return bool(rb.get("moving_to")) and _secs_since(rb.get("motion_changed_at"), now) < cover.MOVE_WAIT_SEC


def _cover_held(st: dict, q: dict, now: datetime) -> bool:
    """지금은 표지 단계의 시간을 세지 않는다: 다른 화면·원격 조종·대답을 기다리는 다른 질문·가는 중(_cover_moving)."""
    if st["overlay"] is not None or _safety_up(st) or st["robot"].get("remote_connected") or _waiting_answer(st, q):
        return True
    return _cover_moving(st, now)


def _cover_check(c: Ctx, failed: bool = False) -> None:
    """표지 단계에 갇히지 않게 — tick 과 표지 인식 결과 뒤에 부른다. 25초·자동 프레임 12장·인식 실패(failed) → 제목 묻기,
    제목을 묻고 15초 대답이 없으면 → 책 버튼. 책 버튼이 다른 말에 지워졌으면 15초 뒤 다시 보인다."""
    st = c.st
    quiz = st["quiz"]
    q = _cover_quest(st)
    if not q or st["dialog"].get("thinking"):
        return                                  # 생각 중이면 결과가 온 뒤(또는 다음 tick)에 본다
    if _cover_held(st, q, c.now):               # 책 버튼이 떠 있을 때도 여기(_question_on_screen) — 더 할 일이 없다
        quiz["cover_since"] = None
        return
    if not quiz.get("cover_since"):
        quiz["cover_since"] = iso(c.now)
    waited = _secs_since(quiz["cover_since"], c.now)
    step = quiz.get("cover_ask")
    if step is None:
        if failed or quiz.get("auto_done") or waited >= cover.WATCH_SEC:
            why = "표지 인식 실패" if failed else "자동 프레임을 다 씀" if quiz.get("auto_done") else f"{cover.WATCH_SEC}초 동안 확인 못 함"
            _ask_cover_title(c, why)
    elif waited >= cover.TITLE_WAIT_SEC:
        _show_cover_buttons(c, "대답이 없음" if step == cover.ASK_TITLE else "버튼이 지워짐")


def _cover_unseen(c: Ctx, auto: bool) -> None:
    """모의 응답이거나 호출이 실패해 사진을 보지 못했다 — 첫 책으로 넘겨짚어 확인하지 않고 바로 제목·책 버튼으로."""
    st = c.st
    if auto:
        _cover_check(c, failed=True)
    elif not _cover_quest(st):
        _handle_book_title(c, "", 0.0)
    elif st["quiz"].get("cover_ask"):
        _show_cover_buttons(c, "표지 인식 실패", cover.UNSEEN_LINE)
    else:
        _ask_cover_title(c, "표지 인식 실패", cover.UNSEEN_LINE)


def _cover_answer(c: Ctx, q: dict, text: str) -> bool:
    """"무슨 책이야?"·책 버튼 질문에 말로 대답했다. 처리했으면 True — 못 알아들은 말·거절·대화는 아래로 (False)."""
    st = c.st
    books = _cover_books(q)
    # 제목을 물었으니 '80일'·'수박'만 말해도 된다. 목록에 없는 책(부모가 추가)도 지금 퀴즈의 책이면 제목으로 찾는다
    found = book_catalog.named_books(st, text, short_ok=True, extra=books)
    if not found:             # 책 이름이 있으면 건너뛰는 말이 아니다 — "세계일주 시작해"는 그 책으로
        buttons = st["quiz"].get("cover_ask") == cover.ASK_BUTTONS
        picked = book_catalog.pick_from_choices(st, books, text) if buttons else None     # 버튼을 보고 "첫 번째"
        if not picked and not cover.skip_said(text):
            return False
        _confirm_cover(c, q, picked or q["book_title"], "voice" if picked else "skipped")
        return True
    picked = book_catalog.pick_named(found, text)
    if picked in (None, book_catalog.AMBIGUOUS):
        return False
    answered = cover.title_said(book_catalog.without_names(st, text, found), several=len(found) > 1)
    if picked in books:
        if answered or _read_done_said(text):
            _confirm_cover(c, q, picked, "voice")
        elif _has(text, ("읽",)) and not _has(text, ("그만",)):      # "구름빵 다 못 읽었어"·"세계일주 읽을래" → 그 책을 읽는 단계로
            _pick_book(c, q, picked, "아직 읽는 중")
        else:
            return False      # "구름빵 먹고 싶어"·"구름빵 책이 없어"는 책 이름 대답이 아니다
        return True
    if not (book_catalog.wants_book(text) or answered):
        return False          # "수박 먹고 싶어"도 마찬가지
    line = _wish_line(c, picked, "voice") or f"{wording.topic(_book_name(picked))} 지금 퀴즈 책이 아니야."
    _show_cover_buttons(c, f"다른 책 『{picked}』을(를) 말함", line)
    return True


def _confirm_cover(c: Ctx, q: dict, title: str, how: str) -> None:
    """카메라 대신 말·버튼·건너뛰기로 책을 확인하고 퀴즈로. 이 퀴즈에서 고를 수 있던 다른 책이면 그 책으로 바꾼다."""
    if title != q.get("book_title"):
        _pick_book(c, q, title, "표지 대신 말·버튼", speak=False)
    _verify_cover(c, q, title, how)


@handler("cover_book")
def h_cover_book(c: Ctx, p: dict) -> None:
    """표지 대신 누른 책 버튼 (SPEC 4.4.4)."""
    q = _cover_quest(c.st)
    title = str(p.get("title") or "")
    if not q:
        raise ValueError("지금은 표지를 확인할 때가 아니에요")
    if title not in _cover_books(q):
        raise ValueError("이 퀴즈의 책이 아니에요")
    _confirm_cover(c, q, title, "manual")


@handler("cover_skip")
def h_cover_skip(c: Ctx, p: dict) -> None:
    """「그냥 시작」 — 표지 확인 없이 고른 책으로 퀴즈 (SPEC 4.4.4)."""
    q = _cover_quest(c.st)
    if not q:
        raise ValueError("지금은 표지를 확인할 때가 아니에요")
    _confirm_cover(c, q, q["book_title"], "skipped")


@handler("cover_retry")
def h_cover_retry(c: Ctx, p: dict) -> None:
    """Temi 화면의 「다시 보기」 — 자동 프레임 횟수와 시간을 새로 센다 (SPEC 4.4.4)."""
    if not _cover_quest(c.st):
        raise ValueError("지금은 표지를 확인할 때가 아니에요")
    _open_cover_stage(c, "", READ_PROMPT)


def _cover_line(name: str, how: str) -> str:
    if how == "skipped":
        return f"좋아, {name} 퀴즈를 바로 시작하자! 퀴즈를 만들고 있어."
    if how in ("voice", "manual"):
        return f"{wording.obj(name)} 읽었구나, 멋져! 퀴즈를 만들고 있어."
    return f"{name} 맞네! 끝까지 읽었구나, 멋져. 퀴즈를 만들고 있어."


def _verify_cover(c: Ctx, q: dict, reg: str, how: str = "camera") -> None:
    """표지 확인 → 퀴즈 만들기. 시연판은 쪽별 본문, 집에 있는 영어책은 한국어 요약을 근거로 (4.4.1·4.4.2).
    how: 어떻게 확인했나 camera|voice|manual|skipped|sim → quiz.cover_how·부모 알림 (SPEC 4.4.4)."""
    st = c.st
    st["quiz"]["cover_verified"] = True
    st["quiz"]["reading_book"] = False
    st["quiz"].update({"cover_how": how, "cover_ask": None, "cover_since": None})
    c.log("book_cover", f"{_book_name(reg)} cover_verified={how}")
    c.notify("info", "독서 퀴즈", cover.notice(how, _book_name(reg)))
    c.say(_cover_line(_book_name(reg), how), listen=False, dev_hint="LLM generate_quiz 호출 중")
    book = picture_books.printed_title(reg) or story_books.story_title(reg) or reg
    c.ask_llm("generate_quiz", {"book_title": book, "synopsis": _book_synopsis(st, book), "age_band": wording.age_band(st)},
              "llm_generate_quiz", ctx={"quest_id": q["id"]})


@handler("llm_generate_quiz")
def h_llm_generate_quiz(c: Ctx, p: dict) -> None:
    st = c.st
    q = active_quest(st)
    if not q or q["type"] != "reading_quiz" or q["id"] != (p.get("ctx") or {}).get("quest_id"):
        return
    res = p.get("result") or {}
    book = picture_books.printed_title(q.get("book_title"))
    story = None if book else story_books.story_title(q.get("book_title"))
    if book or story:
        # 대체 어댑터도 쪽수·답·힌트를 임의로 보내지 못하게 인쇄본(영어책은 정해 둔 한국어 문항, 4.4.2) 기준으로 복원한다.
        build = picture_books.questions_for if book else story_books.questions_for
        rows = res.get("questions") if isinstance(res, dict) else None
        forms = [row.get("q") for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
        try:
            qs = build(book or story, forms)
        except ValueError:
            qs = build(book or story)
    else:
        qs = [{"q": x["q"], "ref": x.get("ref", ""), "hint": x.get("hint", "")}
              for x in (res.get("questions") or []) if isinstance(x, dict) and x.get("q")][:3]
    if not qs:
        return
    quiz = st["quiz"]
    quiz["questions"] = quiz_options.attach(book or story, qs)      # 4지선다·O/X 보기 (2026-12-18)
    n = len(quiz["questions"])
    quiz["hint_used"] = [False] * n
    quiz["wrong_count"] = [0] * n
    quiz["idx"] = 0
    quiz["correct"] = 0
    if st["robot"]["camera_on"]:
        st["robot"]["camera_on"] = False
        c.robot_do("camera", on=False)
    if st["overlay"] is not None or _safety_up(st):
        quiz["listening"] = False  # 문제는 준비해 두고, 안전 상황·현관 확인·거절·통화 화면이 끝나면 묻는다
        return
    _ask_question(c)


def _ask_question(c: Ctx, lead: str = "", merge: bool = False) -> None:
    """merge: 이번 처리에서 먼저 한 말(선택지 없는 '멈췄어.' 등)과 한 문장으로 묻는다."""
    st = c.st
    quiz = st["quiz"]
    i = quiz["idx"]
    if i >= len(quiz["questions"]):
        return
    cur = quiz["questions"][i]
    quiz["listening"] = True
    quiz["reread_requested"] = False
    if not lead and i == 0:
        lead = "좋아, 같이 풀어 보자!"
    text = f"{lead + ' ' if lead else ''}{i + 1}번 문제! {quiz_options.spoken(cur)}"
    hint = [choice("hint", "힌트", "request_hint")]
    if merge:
        _say_more(c, text, choices=hint, listen=True, dev_hint=f"참조 답: {cur['ref']}")
    else:
        c.say(text, choices=hint, listen=True, dev_hint=f"참조 답: {cur['ref']}")


def _grade_option(c: Ctx, q: dict, option: int) -> None:
    """고른 보기를 바로 채점한다. 이미 고른 오답이면 세지 않고 다시 듣는다."""
    quiz = c.st["quiz"]
    i = quiz["idx"]
    cur = quiz["questions"][i]
    if option in (cur.get("tried") or []):
        quiz["listening"] = True
        c.say("그건 아까 골랐어. 다른 걸 골라 볼까?", listen=True, dev_hint=f"참조 답: {cur['ref']}")
        return
    correct = option == cur["answer"]
    if not correct:
        quiz["questions"] = quiz_options.mark_tried(quiz["questions"], i, option)
    quiz["listening"] = False
    set_listen(c.st, False, c.events)
    h_llm_grade_answer(c, {"result": {"correct": correct, "feedback": ""}, "ctx": {"idx": i, "quest_id": q["id"]}})


@handler("quiz_answer")
def h_quiz_answer(c: Ctx, p: dict) -> None:
    """Temi 화면의 보기를 눌렀다. p.option = 보기 자리(0부터)."""
    quiz = c.st["quiz"]
    q = active_quest(c.st)
    if not q or q["type"] != "reading_quiz" or quiz["idx"] >= len(quiz["questions"]) or quiz["reread_requested"]:
        raise ValueError("지금은 고를 보기가 없어요")
    option = p.get("option")
    options = quiz["questions"][quiz["idx"]].get("options") or []
    if isinstance(option, bool) or not isinstance(option, int) or not 0 <= option < len(options):
        raise ValueError("option 은 보기의 자리(0부터)")
    if c.st["dialog"].get("thinking"):
        return      # 방금 한 말을 채점하는 중 — 두 번 세지 않는다
    _grade_option(c, q, option)


@handler("llm_grade_answer")
def h_llm_grade_answer(c: Ctx, p: dict) -> None:
    st = c.st
    q = active_quest(st)
    quiz = st["quiz"]
    ctx = p.get("ctx") or {}
    if (not q or q["type"] != "reading_quiz" or q["id"] != ctx.get("quest_id")
            or ctx.get("idx") != quiz["idx"] or quiz["idx"] >= len(quiz["questions"]) or quiz["reread_requested"]):
        return
    if _screen_taken(st):
        return  # 안전 상황·현관 확인이 끝나면 _resume_after_safety 가 같은 문제를 다시 묻는다
    res = p.get("result") or {}
    i = quiz["idx"]
    cur = quiz["questions"][i]
    feedback = res.get("feedback") or ""
    if res.get("correct"):
        # 칭찬을 바꿔 가며 (mock 고정 문구 "맞아! 정답이야."는 순환 칭찬으로 바꾼다) — SPEC 10.8
        if not feedback or feedback.startswith("맞아! 정답이야"):
            feedback = wording.praise(st)
    else:
        cheer = wording.wrong_cheer(st)
        feedback = cheer if (not feedback or feedback.startswith("음, 조금 달라")) else feedback
    quiz["last_feedback"] = feedback
    if res.get("correct"):
        quiz["correct"] += 1
        no_hint = not quiz["hint_used"][i] and quiz["wrong_count"][i] == 0
        pts = scoring.QUIZ_POINTS + (int(st["score"]["bonus_rules"].get("no_hint_correct", 0) or 0) if no_hint else 0)
        quiz["idx"] += 1
        scoring.recompute_today(st)
        c.effect("star", pts, "정답!")
        c.log("quiz_correct", f"{i + 1}번 정답 (+{pts})")
        if quiz["idx"] >= len(quiz["questions"]):
            c.say(feedback)
            _finish_quest(c, q, "done")
        elif _mini_check(c, q):
            pass
        else:
            _ask_question(c, lead=feedback)
        return
    quiz["wrong_count"][i] += 1
    c.log("quiz_wrong", f"{i + 1}번 오답 {quiz['wrong_count'][i]}회")
    # 인쇄본은 재독 후에도 두 번씩 기회를 준다. 누적 오답 수와 보너스 계산은 유지한다.
    if quiz["wrong_count"][i] == 1 or (cur.get("page") and quiz["wrong_count"][i] % 2 == 1):
        quiz["hint_used"][i] = True
        hint = cur.get("hint") or res.get("hint") or ""
        quiz["listening"] = True
        c.say(f"{feedback} 힌트: {hint}", listen=True, dev_hint=f"참조 답: {cur['ref']}")
    else:
        _prompt_reread(c, "괜찮아!")


@handler("request_hint")
def h_request_hint(c: Ctx, p: dict) -> None:
    st = c.st
    quiz = st["quiz"]
    q = active_quest(st)
    if not q or q["type"] != "reading_quiz" or quiz["idx"] >= len(quiz["questions"]) or quiz["reread_requested"]:
        raise ValueError("지금은 힌트를 줄 문제가 없어요")
    i = quiz["idx"]
    quiz["hint_used"][i] = True
    quiz["listening"] = True
    c.log("hint", f"{i + 1}번 힌트")
    c.say(f"힌트: {quiz['questions'][i].get('hint', '')}", listen=True)


def _prompt_reread(c: Ctx, lead: str) -> None:
    quiz = c.st["quiz"]
    q = active_quest(c.st)
    if not q or q["type"] != "reading_quiz" or quiz["idx"] >= len(quiz["questions"]):
        return
    cur = quiz["questions"][quiz["idx"]]
    page = cur.get("page")
    where = f"책 {page}쪽을" if page else "그 부분만"
    quiz["reread_requested"] = True
    quiz["listening"] = False
    c.say(f"{lead} {where} 다시 읽어볼까? 다 읽으면 알려 줘.",
          choices=[choice("reread_done", "다 읽었어", "reread_done")], listen=False)


@handler("reread_request")
def h_reread_request(c: Ctx, p: dict) -> None:
    _prompt_reread(c, "좋아!")


@handler("reread_done")
def h_reread_done(c: Ctx, p: dict) -> None:
    quiz = c.st["quiz"]
    if not quiz["reread_requested"] or quiz["idx"] >= len(quiz["questions"]):
        return
    quiz["reread_requested"] = False
    c.log("reread", "다시 읽기 완료 → 같은 문제 재출제")
    _ask_question(c)


# ============================================================ 내일 준비물 (SPEC 10.3)
SUPPLY_DONE_WORDS = ("다 했어", "다했어", "다 말했", "끝났어", "그게 다야", "그게 끝", "이게 다야")
SKIP_WORDS = ("없어", "없대", "없어요", "안 가져가", "그냥 넘어")


def _enter_supplies(c: Ctx, lead: str = "") -> None:
    st = c.st
    sup = st["supplies"]
    st["phase"] = "supplies"
    sup["step"] = "ask"
    school = wording.school_word(st)
    c.say(f"{lead + ' ' if lead else ''}그런데 내일 {school}에 뭐 가져가? 선생님이 알려 준 거 있으면 말해 줘.",
          listen=True, dev_hint="말로 알려줄게 / 알림장 보여줄게 / 내일은 없어")


def _supply_by_id(st: dict, item_id: Optional[str]) -> Optional[dict]:
    return next((i for i in st["supplies"]["items"] if i["id"] == item_id), None)


def _supplies_heard(c: Ctx, text: str, cmd: Optional[dict], short: Optional[str]) -> bool:
    """supplies 단계의 아이 말: ask → 바로 말로 시작/건너뛰기, listen → 이어 붙이기, check → 첫 미응답 준비물에 있어/없어.
    처리했으면 True. 준비물 대답이 아닌 말(짧은 명령 cmd, 이동 명령, check·thinking 중의 다른 말)은 False → 명령·대화로 (SPEC 12.5).
    듣기(listen) 중에는 모든 말을 받아 적는다(준비물 듣기가 먼저).
    short: 부른 쪽이 읽은 짧은 대답 short_answer — 밀어내는 말의 대답 바로 뒤면 None (SPEC 18)."""
    st = c.st
    sup = st["supplies"]
    step = sup.get("step")
    if step in ("ask", "check") and intents.battery_question(text):
        # "배터리 얼마야?"·"배터리 없어?"·"충전 다 됐어"는 준비물 이야기·'있어/없어' 대답이 아니다 → 규칙 대답 (SPEC 23.4).
        # '없어'(건너뛰기 말·없음 대답)보다 먼저 본다 (2026-12-08 리뷰 반영)
        return False
    if step == "ask":
        if _has(text, SKIP_WORDS) and len(text) <= 12:
            h_supplies_choose(c, {"how": "none"})
            return True
        if _has(text, ("알림장", "사진")):
            c.say("알림장을 화면 앞에 펼쳐서 보여 줘! '알림장 보여줄게'를 눌러도 돼.", listen=True)
            return True
        if cmd or intents.parse(text)["move"]:
            return False                  # "한 바퀴 돌아"·"거실로 가"는 준비물 이야기의 시작이 아니다
        if intents.time_question(text, _second(st)):
            return False                  # "지금 몇 시야?"는 준비물 이야기가 아니다 → 규칙 대답 (SPEC 14.4)
        if intents.weather_question(text):
            # "내일 비 와?"는 규칙 대답 (SPEC 14.3). 단 Temi가 방금 '뭐 가져가?'라고 물었으니 준비물을 알려 주는 말
            # ("내일 우산이랑 크레파스 가져가야 돼", "마스크 챙겨야 돼")은 받아 적는다 (2026-11-11 리뷰 보강):
            # '?'가 있으면 준비물 낱말이 하나 이하일 때만, 없으면 분명한 질문 꼴이고 준비물 낱말이 없을 때만 날씨로 넘긴다.
            items = [i for i in mock_extract_supplies(text) if i["kind"] == "supply"]
            if ("?" in text and len(items) <= 1) or (not items and intents.clear_question(text)):
                return False
        sup["step"] = "listen"
        sup["source"] = "voice"
    if sup.get("step") == "listen":
        if _has(text, SUPPLY_DONE_WORDS) and len(text) <= 12:
            h_supplies_done_talking(c, {})
            return True
        if _has(text, SKIP_WORDS) and len(text) <= 12 and not sup.get("transcript"):
            h_supplies_choose(c, {"how": "none"})
            return True
        sup["transcript"] = (sup.get("transcript", "") + " " + text).strip()
        c.log("supplies", f"들음: {text}")
        set_listen(st, True, c.events)
        st["dialog"]["dev_hint"] = "다 말하면 '다 했어'"
        return True
    if step == "check":
        if cmd:
            return False                  # "남은 거 뭐 있어"의 '있어'를 대답으로 읽지 않는다
        item = next((i for i in sup["items"] if i["kind"] == "supply" and i["status"] == "unknown"), None)
        if item and ("없" in text or short == "no"):
            h_supply_answer(c, {"item_id": item["id"], "have": False})
            return True
        if item and (_has(text, ("있어", "있는", "있지", "있다")) or short == "yes"):
            h_supply_answer(c, {"item_id": item["id"], "have": True})
            return True
        if not item and (_has(text, ("다음", "다 했")) or short == "yes"):
            h_supplies_next(c, {})
            return True
        return False
    # thinking(정리 중) 등 → 명령·대화로
    return False


@handler("supplies_choose")
def h_supplies_choose(c: Ctx, p: dict) -> None:
    st = c.st
    if st["phase"] != "supplies":
        raise ValueError("내일 준비물 단계가 아니에요")
    how = p.get("how")
    sup = st["supplies"]
    if how == "none":
        sup["step"] = "skipped"
        c.log("supplies", "내일 준비물 없음")
        # 내일 비면 한마디만 (퀘스트는 만들지 않는다, SPEC 14.6)
        _enter_quest_select(c, lead="알겠어! 참, 내일 비 온대. 우산 챙기는 거 잊지 마!" if _tomorrow_rain(st, c.now) else "알겠어!")
        return
    if how == "voice":
        sup["step"] = "listen"
        sup["source"] = "voice"
        c.say("듣고 있어. 선생님이 뭐 가져오라고 했어? 다 말하면 '다 했어'를 눌러 줘.", listen=True)
        return
    if how == "photo":
        sup["source"] = "photo"
        c.say("알림장을 화면 앞에 펼쳐서 보여 줘!", dev_hint="카메라가 없으면 sim '알림장 글 보내기'")
        return
    raise ValueError("how must be voice|photo|none")


def _ask_extract(c: Ctx, text: Optional[str], image: Optional[str]) -> None:
    st = c.st
    sup = st["supplies"]
    sup["step"] = "thinking"
    set_listen(st, False, c.events)
    c.say("잠깐만, 정리해 볼게.", dev_hint="LLM extract_supplies 호출 중")
    c.ask_llm("extract_supplies", {"text": text, "image_base64": image, "age_band": wording.age_band(st)}, "llm_extract_supplies")


@handler("supplies_done_talking")
def h_supplies_done_talking(c: Ctx, p: dict) -> None:
    st = c.st
    sup = st["supplies"]
    if st["phase"] != "supplies":
        raise ValueError("내일 준비물 단계가 아니에요")
    if not sup.get("transcript"):
        sup["step"] = "listen"
        c.say("아직 아무것도 못 들었어. 선생님이 뭐 가져오라고 했어?", listen=True)
        return
    _ask_extract(c, sup["transcript"], None)


@handler("supplies_photo")
def h_supplies_photo(c: Ctx, p: dict) -> None:
    st = c.st
    img = str(p.get("image_base64") or "")
    if not img:
        raise ValueError("image_base64가 비어 있어요")
    if st["phase"] != "supplies":
        raise ValueError("내일 준비물 단계가 아니에요")
    st["supplies"]["source"] = "photo"
    _ask_extract(c, st["supplies"].get("transcript") or None, img)


@handler("supplies_text")
def h_supplies_text(c: Ctx, p: dict) -> None:
    """sim: 알림장 사진 대신 글(또는 아이 말)을 통째로 넣는다."""
    st = c.st
    text = str(p.get("text") or "").strip()
    if not text:
        raise ValueError("text가 비어 있어요")
    if st["phase"] != "supplies":
        raise ValueError("내일 준비물 단계가 아니에요")
    sup = st["supplies"]
    sup["source"] = sup.get("source") or "text"
    sup["transcript"] = (sup.get("transcript", "") + " " + text).strip()
    _ask_extract(c, sup["transcript"], None)


@handler("llm_extract_supplies")
def h_llm_extract_supplies(c: Ctx, p: dict) -> None:
    st = c.st
    sup = st["supplies"]
    if st["phase"] != "supplies" or sup.get("step") != "thinking":
        return
    res = p.get("result") or {}
    quiet = _screen_taken(st)
    raw = [x for x in (res.get("items") or []) if isinstance(x, dict) and str(x.get("name") or "").strip()]
    if not raw:
        # 못 알아들었으면 처음 고르는 화면(말로/알림장/내일은 없어)으로 돌아간다 — 듣기 화면에 갇히지 않게
        sup["transcript"] = ""
        sup["step"] = "ask"
        if not quiet:
            c.say((res.get("speech") or "잘 못 알아들었어.") + " 다시 말해 줘도 되고, 없으면 '내일은 없어'를 눌러 줘.", listen=True)
        return
    have_names = {i["name"] for i in sup["items"]}
    for x in raw[:8]:
        name = str(x["name"]).strip()[:30]
        if name in have_names:
            continue
        have_names.add(name)
        kind = "notice" if x.get("kind") == "notice" else "supply"
        item = {"id": next_id(st, "s"), "kind": kind, "name": name, "detail": str(x.get("detail") or "")[:60]}
        if kind == "supply":
            item.update({"status": "unknown", "quest_id": None, "parent_status": None})
        else:
            item.update({"acked": False})
        sup["items"].append(item)
    sup["step"] = "check"
    sup["told_at"] = sup.get("told_at") or hhmm(c.now)
    rain_lead = ""
    if _tomorrow_rain(st, c.now) and not any(re.search(r"우산|우비", i["name"]) for i in sup["items"]):
        # 내일 비 (강수확률 ≥60) → 우산을 준비물로 덧붙인다 (SPEC 14.6). 이후는 다른 준비물과 같다(집에 있어 → 챙기기 퀘스트)
        sup["items"].append({"id": next_id(st, "s"), "kind": "supply", "name": "우산", "detail": "", "status": "unknown",
                             "quest_id": None, "parent_status": None, "source": "weather"})
        rain_lead = "내일 비 온대서 우산도 넣었어. "
    names = [i["name"] for i in sup["items"]]
    c.log("supplies", "준비물·공지: " + ", ".join(names) + (" (우산은 날씨로 추가)" if rain_lead else ""))
    unknown = [i for i in sup["items"] if i["kind"] == "supply" and i["status"] == "unknown"]
    speech = rain_lead + (res.get("speech") or ("이거 집에 있어?" if unknown else "알려 줘서 고마워! 엄마 아빠한테도 알려 줄게."))
    if not quiet:
        c.say(speech + (" 있으면 퀘스트로 넣고, 없으면 엄마 아빠한테 부탁할게." if unknown else ""), listen=True,
              dev_hint="준비물마다 집에 있어/없어")


def _create_pack_quest(c: Ctx, item: dict, added_by: str) -> dict:
    st = c.st
    existing = quest_by_id(st, item.get("quest_id")) if item.get("quest_id") else None
    if existing:
        return existing
    q = dict(_QUEST_DEFAULT)
    q.update({"id": next_id(st, "q_pack"), "type": "pack", "title": f"{item['name']} 가방에 넣기",
              "subtitle": f"내일 {wording.school_word(st)} 준비물", "points": PACK_POINTS, "deadline": "21:00",
              "order": len(st["quests"]) + 1, "status": "pending", "item_id": item["id"], "item_name": item["name"],
              "est_min": EST_MIN_DEFAULT["pack"], "added_by": added_by, "mini": None})
    st["quests"].append(q)
    item["quest_id"] = q["id"]
    c.log("quest_upsert", f"챙기기 퀘스트 추가: {q['title']} ({'아이' if added_by == 'child' else '부모'})")
    return q


def _remove_pack_quest(c: Ctx, item: dict) -> None:
    st = c.st
    q = quest_by_id(st, item.get("quest_id"))
    if q and q["status"] in ("pending", "hold"):
        st["quests"] = [x for x in st["quests"] if x["id"] != q["id"]]
        item["quest_id"] = None


@handler("supply_answer")
def h_supply_answer(c: Ctx, p: dict) -> None:
    st = c.st
    sup = st["supplies"]
    item = _supply_by_id(st, p.get("item_id"))
    if not item or item["kind"] != "supply":
        raise ValueError("없는 준비물")
    have = p.get("have")
    if have is None:
        _remove_pack_quest(c, item)
        item["status"] = "unknown"
        c.say(f"{wording.topic(item['name'])} 집에 있어?", listen=True)
        return
    if have:
        item["status"] = "have"
        _create_pack_quest(c, item, "child")
        line = f"좋아, {wording.obj(item['name'])} 챙기기 퀘스트에 넣었어! +{PACK_POINTS}점"
    else:
        _remove_pack_quest(c, item)
        item["status"] = "need"
        line = f"{wording.topic(item['name'])} 엄마 아빠한테 부탁할게."
    nxt = next((i for i in sup["items"] if i["kind"] == "supply" and i["status"] == "unknown"), None)
    if nxt:
        c.say(f"{line} {wording.topic(nxt['name'])} 집에 있어?", listen=True)
    else:
        n_have = sum(1 for i in sup["items"] if i["kind"] == "supply" and i["status"] == "have")
        n_need = sum(1 for i in sup["items"] if i["kind"] == "supply" and i["status"] == "need")
        tail = []
        if n_have:
            tail.append(f"챙기기 퀘스트 {n_have}개")
        if n_need:
            tail.append(f"엄마 아빠한테 부탁 {n_need}개")
        c.say(f"{line} " + (" · ".join(tail) + "! " if tail else "") + "다음을 눌러 줘.",
              choices=[choice("next", "다음", "supplies_next")], listen=True)


@handler("supplies_next")
def h_supplies_next(c: Ctx, p: dict) -> None:
    st = c.st
    sup = st["supplies"]
    if st["phase"] != "supplies":
        raise ValueError("내일 준비물 단계가 아니에요")
    if any(i["kind"] == "supply" and i["status"] == "unknown" for i in sup["items"]):
        raise ValueError("아직 집에 있는지 안 알려 준 준비물이 있어요")
    sup["step"] = "done"
    name = st["child"]["name"]
    need = [i["name"] for i in sup["items"] if i["kind"] == "supply" and i["status"] == "need"]
    notices = [i["name"] for i in sup["items"] if i["kind"] == "notice"]
    have = [i["name"] for i in sup["items"] if i["kind"] == "supply" and i["status"] == "have"]
    if need:
        title = f"{name}가 내일 {', '.join(need)}{_josa_igaa(need[-1])} 필요하대요"
        body = "집에 없다고 해서 부탁드려요."
    else:
        title = f"{name}가 내일 준비물을 알려 줬어요"
        body = (f"{', '.join(have)}은(는) 집에 있어서 챙기기 퀘스트로 넣었어요." if have else "")
    if notices:
        body = (body + " " if body else "") + f"{' · '.join(notices)} 공지도 있어요."
    if _tomorrow_rain(st, c.now):
        body = (body + " " if body else "") + "내일 비 소식이 있어 우산도 챙기게 했어요."   # SPEC 14.6
    if sup["items"]:
        c.notify("warning" if need else "info", title, body.strip(), link="supplies")
        sup["notified"] = True
    c.log("supplies", f"준비물 정리 끝 · 부탁 {need} · 공지 {notices} · 챙기기 {have}")
    _enter_quest_select(c, lead="고마워! 엄마 아빠한테 알려 둘게.")


def _josa_igaa(word: str) -> str:
    return wording.subject(word)[len(word):]


@handler("supply_parent")
def h_supply_parent(c: Ctx, p: dict) -> None:
    st = c.st
    item = _supply_by_id(st, p.get("item_id"))
    action = p.get("action")
    if not item or action not in ("bought", "had", "ack"):
        raise ValueError("item_id와 action(bought|had|ack)이 필요해요")
    if action == "ack":
        if item["kind"] != "notice":
            raise ValueError("공지만 확인할 수 있어요")
        item["acked"] = True
        c.log("supplies", f"부모 공지 확인: {item['name']}")
        return
    if item["kind"] != "supply":
        raise ValueError("준비물만 사 왔어요/집에 있었어요를 고를 수 있어요")
    item["parent_status"] = action
    q = _create_pack_quest(c, item, "parent")
    c.log("supplies", f"부모: {item['name']} {'사 옴' if action == 'bought' else '집에 있었음'} → {q['title']}")
    if rules.is_safety_overlay(st["overlay"]):
        return  # 안전 상황 중에는 말하지 않는다 (퀘스트만 추가)
    if st["phase"] in ("done", "mission_clear") and not active_quest(st):
        st["phase"] = "quest_select"  # 다 끝난 뒤 추가된 챙기기 퀘스트도 고를 수 있게
    verb = "사 왔대" if action == "bought" else "집에 있었대"
    c.say(f"엄마가 {wording.obj(item['name'])} {verb}! 가방에 넣어 줄래? 퀘스트에 넣어 뒀어.", voice="neutral",
          listen=st["phase"] == "quest_select")


@handler("pack_done")
def h_pack_done(c: Ctx, p: dict) -> None:
    st = c.st
    q = quest_by_id(st, p.get("quest_id")) if p.get("quest_id") else active_quest(st)
    if not q or q["type"] != "pack" or q["status"] != "active":
        raise ValueError("진행 중인 챙기기 퀘스트가 없어요")
    q["self_report"] = True
    c.effect("rescue", PACK_POINTS, f"{q.get('item_name') or '준비물'} 챙기기 완료!")
    c.log("pack", f"{q['title']} — 아이가 넣었다고 함(자기 보고)")
    _finish_quest(c, q, "done")


@handler("set_child")
def h_set_child(c: Ctx, p: dict) -> None:
    st = c.st
    band = p.get("age_band")
    if band not in wording.AGE_BANDS:
        raise ValueError("age_band must be preschool|lower|upper")
    st["child"]["age_band"] = band
    if p.get("age") is not None:
        st["child"]["age"] = int(p["age"])
    c.log("settings", f"연령대: {wording.AGE_BAND_LABEL[band]}")


# ============================================================ 영상통화·메시지
def _second(st: dict) -> str:
    """둘째 보호자 이름 (기본 아빠, SPEC 10.5)."""
    return st["parent"].get("second_guardian") or "아빠"


def _native_live(st: dict) -> bool:
    """지금 단계가 실제 통화(Temi 텔레프레즌스)로 울리는 중이거나 연결돼 있다 (SPEC 15.3)."""
    nat = st["call"].get("native") or {}
    return nat.get("state") in ("dialing", "connected")


def _call_slot(st: dict, who: str) -> str:
    """체인 자리: 첫째 보호자(엄마=부모 앱 사용자) → parent, 둘째 보호자 → second (SPEC 15.2)."""
    return "second" if who == _second(st) and who != "엄마" else "parent"


def _ring_native(c: Ctx, who: str) -> None:
    """체인 단계가 울리기 시작할 때마다: 실제 통화 시도 로봇 동작 (SPEC 15.3). contact 가 None 이면 화면은 걸지 않는다(모의)."""
    cl = c.st["call"]
    cl["attempt"] = int(cl.get("attempt") or 0) + 1
    cl["native"] = None
    slot = _call_slot(c.st, who)
    contact = (cl.get("contacts") or {}).get(slot)
    why = "연락처 설정 없음"
    if contact and (rules.is_safety_overlay(c.st["overlay"]) or c.st["safety"]["emergency"]["active"]):
        # 안전 화면 중에는 실제 통화 화면(Temi 런처)이 안전 안내를 덮지 않게 모의로 (SPEC 15.1 자동 통화와 같은 이유, 2026-11-11 보강)
        contact, why = None, "안전 화면 중"
    c.robot_do("call", who=who, slot=slot, contact=contact, attempt=cl["attempt"])
    c.log("call", f"{who} 단계 #{cl['attempt']}: " + (f"실제 통화 시도({contact})" if contact else f"{why} → 모의 통화"))


def _start_call(c: Ctx, first: Optional[str], line: Optional[str] = None) -> None:
    """엄마 → 아빠 → 영상 메시지 순서로 건다 (SPEC 10.5). first='아빠'면 아빠부터. line: Temi 첫 말(말로 걸 때, SPEC 15.5)."""
    st = c.st
    cl = st["call"]
    second = _second(st)
    chain = ["엄마", second]
    if first == second and second != "엄마":
        chain = [second, "엄마"]
    st["dialog"]["pending_offer"] = None
    cl.update({"status": "ringing", "with": chain[0], "started_at": iso(c.now), "message_recorded": None, "auto": False,
               "by": "child", "outcome": None, "listen_before": None,
               "chain": chain, "chain_idx": 0, "chain_log": [], "recording": None})
    if st["overlay"] in (None, "refusal"):
        st["overlay"] = "call"
    c.events.append({"kind": "call", "status": "ringing", "with": chain[0]})
    c.say(line or f"{chain[0]}한테 전화하고 있어…", dev_hint="부모 앱 ⑩(또는 sim 9번)에서 받기/거절 · 실기기는 temi 앱")
    c.notify("info", "영상통화", f"{st['child']['name']}가 {chain[0]}에게 영상통화를 걸었어요.")
    c.log("call", f"영상통화 발신: {chain[0]}")
    _ring_native(c, chain[0])


@handler("call_parent")
def h_call_parent(c: Ctx, p: dict) -> None:
    """엄마 → 아빠 → 영상 메시지 순서로 건다 (SPEC 10.5). p.first='아빠'면 아빠부터."""
    st = c.st
    cl = st["call"]
    if st["safety"]["emergency"]["active"]:
        raise ValueError("긴급 상황 중에는 영상통화를 걸 수 없어요")
    if cl["status"] in ("ringing", "connected") or (cl["status"] == "message" and st["overlay"] == "call"):
        return
    _start_call(c, p.get("first"))


def _run_call(c: Ctx, who: Optional[str]) -> bool:
    """말로 전화 걸기 (SPEC 15.5). 제안(10.9) 없이 바로 건다. 퀘스트 중에도 된다(통화 화면이 가린다)."""
    st = c.st
    cl = st["call"]
    if st["safety"]["emergency"]["active"] or rules.is_safety_overlay(st["overlay"]):
        c.log("command", "전화 말: 안전 상황이라 걸지 않음")
        return True
    if cl["status"] in ("ringing", "connected") or (cl["status"] == "message" and st["overlay"] == "call"):
        _cmd_reply(c, "지금 전화하고 있어.")
        return True
    second = _second(st)
    who = who if who in ("엄마", second) else "엄마"
    c.log("command", f"말로 전화 걸기: {who}")
    _start_call(c, who, line=f"응, {who}한테 전화할게!")
    return True


def _call_next(c: Ctx, result: str) -> None:
    """지금 사람이 거절/부재 → 다음 사람, 모두 안 받으면 영상 메시지 단계."""
    st = c.st
    cl = st["call"]
    if cl.get("by") in remote_call.REAL_ONLY:     # 부모가 시킨 통화·현관 경계 통화는 여기서 끝 (SPEC 26)
        return remote_call.over(c, result)
    who = cl.get("with") or "엄마"
    cl.setdefault("chain_log", []).append({"who": who, "result": result})
    if st["overlay"] != "call" or st["safety"]["emergency"]["active"]:
        # 통화 화면이 안전 화면 등으로 바뀐 뒤에는 다음 사람에게 몰래 걸지 않고 여기서 끝낸다
        cl["status"] = result
        cl["recording"] = None
        c.log("call", f"{who} {result} → 통화 화면이 아니라서 다음으로 넘기지 않음")
        return
    chain = cl.get("chain") or [who]
    idx = int(cl.get("chain_idx") or 0) + 1
    if idx < len(chain):
        cl.update({"status": "ringing", "with": chain[idx], "chain_idx": idx, "started_at": iso(c.now)})
        c.events.append({"kind": "call", "status": "ringing", "with": chain[idx]})
        c.say(f"{who}가 안 받아서 {chain[idx]}에게 걸어 볼게.")
        c.notify("info", "영상통화", f"{who}가 받지 않아 {chain[idx]}에게 거는 중이에요.")
        c.log("call", f"{who} {result} → {chain[idx]}에게 발신")
        _ring_native(c, chain[idx])
        return
    cl["status"] = "message"
    cl["chain_idx"] = idx
    c.events.append({"kind": "call", "status": "message"})
    both = " ".join(chain) if len(chain) > 1 else who
    c.say(f"{both} 둘 다 안 받아서, 메시지로 남겨둘게." if len(chain) > 1 else f"{who}가 안 받아서, 메시지로 남겨둘게.",
          choices=[choice("cancel", "안 남길래", "message_record", {"action": "cancel"}),
                   choice("start", "녹화 시작", "message_record", {"action": "start"})])
    c.log("call", f"{who} {result} → 영상 메시지 단계")


@handler("message_record")
def h_message_record(c: Ctx, p: dict) -> None:
    st = c.st
    cl = st["call"]
    action = p.get("action")
    if action not in ("start", "reset", "send", "cancel"):
        raise ValueError("action must be start|reset|send|cancel")
    if action == "cancel":
        cl["recording"] = None
        c.log("message", "영상 메시지 안 남김")
        return h_end_call(c, {})
    if cl.get("status") not in ("message", "declined", "missed", "ended"):
        raise ValueError("지금은 메시지를 남길 수 없어요")
    if st["safety"]["emergency"]["active"] or rules.is_safety_overlay(st["overlay"]):
        raise ValueError("안전 상황 중에는 메시지를 남길 수 없어요")
    if action in ("start", "reset"):
        cl["status"] = "message"
        cl["recording"] = {"started_at": iso(c.now), "text": "", "max_sec": MESSAGE_MAX_SEC}
        c.log("message", "영상 메시지 녹화 " + ("시작" if action == "start" else "다시"))
        c.say("하고 싶은 말을 해 봐. 다 했으면 보내기를 눌러 줘.",
              choices=[choice("reset", "다시 찍기", "message_record", {"action": "reset"}),
                       choice("send", "보내기", "message_record", {"action": "send"})], listen=True)
        return
    _send_recording(c)


def _send_recording(c: Ctx) -> None:
    st = c.st
    cl = st["call"]
    rec = cl.get("recording")
    if not rec:
        raise ValueError("녹화 중이 아니에요")
    dur = 0
    try:
        dur = int(min(MESSAGE_MAX_SEC, max(1, (c.now - parse_iso(rec["started_at"])).total_seconds())))
    except Exception:
        dur = 0
    cl["recording"] = None
    h_leave_message(c, {"text": rec.get("text") or "(영상 메시지)", "duration_sec": dur, "video": True})


@handler("call_answer")
def h_call_answer(c: Ctx, p: dict) -> None:
    st = c.st
    e = st["safety"]["emergency"]
    if c.role == "caller":  # 112 역할 휴대폰만 긴급 연결을 받는다 (부모 앱의 받기는 일반 통화)
        if p.get("accept", True) and e["active"] and e["stage"] in (1, 3):
            rules.emergency_connected(st, c.now, c.events)
        return
    cl = st["call"]
    if cl["status"] != "ringing":
        raise ValueError("걸려 온 통화가 없어요")
    if cl.get("by") in remote_call.REAL_ONLY or (_native_live(st) and not cl.get("auto")):
        # 실제 통화(temi 앱)로 울리는 중 — 부모 웹앱·시뮬레이터의 받기/거절과 실제 통화가 어긋나지 않게 (SPEC 15.3)
        raise ValueError("휴대폰 temi 앱에서 받아 주세요")
    who = cl.get("with") or "엄마"
    if p.get("accept"):
        _call_connected(c, who)
    else:
        if cl.get("auto"):
            cl["status"] = "declined"
            c.events.append({"kind": "call", "status": "declined"})
            cl["auto"] = False
            c.log("call", "자동 통화 거절됨")
            return
        c.events.append({"kind": "call", "status": "declined", "with": who})
        _call_next(c, "declined")


def _call_connected(c: Ctx, who: str, native: bool = False) -> None:
    """받았다 (부모 웹앱 받기 또는 실제 통화 STARTED). 실제 통화 중엔 Temi 통화 화면이 소리를 쓰므로 말하지 않고 화면 글만."""
    st = c.st
    cl = st["call"]
    cl["status"] = "connected"
    cl["auto"] = False
    cl.setdefault("chain_log", []).append({"who": who, "result": "connected"})
    if cl.get("by") == remote_call.EMERGENCY:
        # 긴급 영상통화: 긴급 화면을 두고 2단계(연결됨)로 — 아이에게 누구인지 말하지 않는다 (SPEC 4.8)
        c.events.append({"kind": "call", "status": "connected", "with": who, "native": True})
        _show_line(c, "연결됐어. 내가 옆에 있을게.")
        remote_call.emergency_connected(c)
        return
    if st["overlay"] in (None, "refusal"):
        st["overlay"] = "call"
    c.events.append({"kind": "call", "status": "connected", "with": who, **({"native": True} if native else {})})
    if native:
        if cl.get("native"):
            cl["native"]["listen_before"] = bool(st["dialog"].get("listening") or cl.get("listen_before"))   # 통화가 끝나면 되살린다 (_after_native_call)
        _show_line(c, f"{who}랑 연결됐어! Temi 통화 화면에서 이야기해.")
    else:
        c.say(f"{who}랑 연결됐어!", voice="neutral")
    c.log("call", f"통화 연결: {who}" + (" (실제 통화)" if native else ""))


def _show_line(c: Ctx, text: str) -> None:
    """화면 글만 바꾼다 (say 이벤트 없음) — 실제 통화 중 Temi TTS 가 통화 소리에 섞이지 않게 (SPEC 15.3)."""
    d = c.st["dialog"]
    d["temi_says"] = text
    d["choices"] = []
    d["pending_offer"] = None
    set_listen(c.st, False, c.events)
    remember(c.st, "temi", text)


def _show_quiet(c: Ctx, text: str, choices: Optional[list], hint: Optional[str]) -> None:
    """말(say 이벤트) 없이 화면 글·버튼을 바꾸고 듣기를 켠다 — 화면에 보이는 말이라 대화 기록에도 남긴다(_last_temi)."""
    d = c.st["dialog"]
    d["temi_says"] = text
    d["choices"] = choices or []
    d["dev_hint"] = hint
    remember(c.st, "temi", text)
    set_listen(c.st, True, c.events)


NATIVE_STATES = ("dialing", "failed", "STARTED", "DECLINED", "ENDED", "incoming")
NATIVE_FAIL_REASONS = ("no_contact", "not_ready", "error", "no_session", "unconfirmed",   # 뒤의 둘: 브리지 0.7 (SPEC 26.2)
                       "safety")                                                 # 말하는 사이 안전 화면이 떠서 걸지 않음 (SPEC 26.5)


CALL_END_LINE = "통화 끝!"
BACK_TO_IT = "하던 거 계속하자."
NATIVE_BACK_LINE = f"{CALL_END_LINE} {BACK_TO_IT}"


def _native_ended(c: Ctx, nat: dict) -> None:
    """연결돼 있던 실제 통화가 끝났다(ENDED) → 통화 끝 처리 + 듣기·하던 질문 되살리기."""
    nat["state"] = "ended"
    if c.st["call"].get("by") == remote_call.EMERGENCY:
        return remote_call.emergency_ended(c)      # 긴급 영상통화가 끝났다 → 긴급도 끝 ("이제 괜찮아")
    c.log("call", "실제 통화 끝")
    h_end_call(c, {"native": True})
    _after_native_call(c, bool(nat.get("listen_before")))


def _after_native_call(c: Ctx, listen_before: bool, end: str = CALL_END_LINE) -> None:
    """실제 통화가 끝난 뒤: 연결될 때 끈 듣기(_show_line)를 되살리고 하던 단계의 질문을 다시 묻는다 (2026-11-11 리뷰 보강).
    모의 통화는 듣기를 끄지 않아서 이 일이 없다. 서버가 먼저 끝낸 통화(abandoned)에는 하지 않는다 — 실제 통화가 이어질 수 있다.
    퀘스트 고르기·귀가 맞이는 h_end_call 이 이미 "자, 그럼 다시 해 볼까?"(듣기)를 말했다. 통화 화면이 내려갔으므로 apply 가 이어서
    _resume_after_safety(바구니 안내·대답 기다리던 질문)를 부르고, 그 말은 이 말과 한 문장으로 이어진다(_say_more)."""
    st = c.st
    d = st["dialog"]
    back_line = f"{end} {BACK_TO_IT}"
    if st["overlay"] == VISITOR_OVERLAY:
        return                                    # 현관 확인 말·듣기는 h_end_call(_visitor_after_call)이 이미 정했다
    if st["overlay"] is not None or _safety_up(st) or st["safety"].get("safety_mode"):
        # 안전 화면 등은 글을 두고 듣기만 되돌린다 (그 흐름이 이어서 말한다). 통화 사이에 그 흐름이 켠 듣기("나왔어"를 기다림)는 끄지 않는다
        set_listen(st, listen_before or bool(d.get("listening")), c.events)
        return
    phase = st["phase"]
    if phase in ("quest_select", "greeting"):
        return
    q = active_quest(st)
    if phase == "quest_running" and q and q["status"] == "active":
        quiz = st["quiz"]
        if q["type"] == "reading_quiz" and not _waiting_answer(st, q) and not _stop_question(st, q) \
                and quiz.get("questions") and quiz["idx"] < len(quiz["questions"]) and not quiz.get("reread_requested"):
            _ask_question(c, lead=back_line)                 # 지금 문제를 다시 묻고 듣는다
            return
        c.say(back_line, listen=True)
        return
    if phase == "supplies":
        step = st["supplies"].get("step")
        if step == "listen":
            c.say(f"{end} 내일 가져갈 거 계속 말해 줘.", listen=True)
            return
        tail = _question_tail(st)
        c.say(f"{end} {tail}" if tail else back_line, listen=step in ("ask", "check") or listen_before)
        return
    c.say(end, listen=listen_before or d.get("listening"))


@handler("call_native")
def h_call_native(c: Ctx, p: dict) -> None:
    """Temi 화면(브리지)이 알린 실제 통화 상태 (SPEC 15.3·15.4). 지금 단계(attempt)·통화(session)와 다르면 버리고 로그만."""
    st = c.st
    cl = st["call"]
    if c.role not in ("temi", "sim"):
        raise ValueError("call_native 는 Temi 화면(temi)·시뮬레이터(sim)만 보낼 수 있어요")
    state = p.get("state")
    if state not in NATIVE_STATES:
        raise ValueError("state must be " + "|".join(NATIVE_STATES))
    session = str(p.get("session") or "")[:80] or None
    nat = cl.get("native")
    attempt = p.get("attempt")
    try:
        attempt = int(attempt) if attempt is not None else None
    except (TypeError, ValueError):
        attempt = None
    if state == "incoming":
        return _native_incoming(c, session)
    if state in ("dialing", "failed"):
        if attempt != int(cl.get("attempt") or 0):
            c.log("call", f"실제 통화 {state} 버림: 지난 단계(#{attempt}, 지금 #{cl.get('attempt')})"
                  + (" — Temi 통화 화면에서 끊어 줘" if state == "dialing" else ""))
            return
        if cl["status"] != "ringing" or cl.get("auto") or (nat and nat.get("state") in ("dialing", "connected")):
            c.log("call", f"실제 통화 {state} 버림: 지금 울리는 단계가 아님({cl['status']})"
                  + (" — Temi 통화 화면에서 끊어 줘" if state == "dialing" else ""))
            return
        who = cl.get("with") or "엄마"
        if state == "dialing":
            if not session:
                raise ValueError("dialing 에는 session 이 필요해요")
            cl["native"] = {"session": session, "who": who, "state": "dialing", "at": iso(c.now), "attempt": attempt,
                            "name": str(p.get("name") or "")[:40] or None}
            c.log("call", f"temi 앱으로 거는 중: {who} (session {session[:8]}…)")
            return
        reason = p.get("reason") if p.get("reason") in NATIVE_FAIL_REASONS else "error"
        cl["native"] = {"session": None, "who": who, "state": "failed", "reason": reason, "at": iso(c.now), "attempt": attempt}
        if cl.get("by") in remote_call.REAL_ONLY:
            return remote_call.over(c, "failed", reason)     # 연습 통화로 바꾸지 않는다 (SPEC 26.2)
        c.log("call", f"실제 통화를 못 걸어서 모의 통화로 진행 ({reason})")
        return
    # session 없이 걸려 온 통화(CallEventModel.getSessionId()가 null → 화면이 ""를 보냄)의 끝 — session 없는 ENDED 로만 끝낼 수 있다
    #   (끝을 알 수 없는 연결이 남아 아이 말을 모두 무시하지 않게, 2026-11-11 리뷰 보강)
    if state == "ENDED" and not session and nat and nat.get("incoming") and nat.get("session") is None \
            and nat.get("state") == "connected" and cl["status"] == "connected":
        c.log("call", "걸려 온 통화 끝 (session 없음)")
        return _native_ended(c, nat)
    # STARTED / DECLINED / ENDED — 지금 실제 통화와 같은 session 일 때만
    if not nat or not session or nat.get("session") != session or (attempt is not None and nat.get("attempt") not in (None, attempt)):
        c.log("call", f"실제 통화 {state} 버림: 모르는 통화(session {str(session)[:8]})")
        return
    ns = nat.get("state")
    who = nat.get("who") or cl.get("with") or "엄마"
    if state == "STARTED":
        if ns == "dialing" and cl["status"] == "ringing":
            nat["state"] = "connected"
            nat["connected_at"] = iso(c.now)
            _call_connected(c, who, native=True)
        else:
            c.log("call", f"실제 통화 연결 보고({ns}) — 통화 화면은 이미 끝남, Temi 통화 화면에서 끊어 줘")
        return
    if state == "DECLINED":
        if ns == "dialing" and cl["status"] == "ringing":
            nat["state"] = "declined"
            c.events.append({"kind": "call", "status": "declined", "with": who})
            c.log("call", f"{who}가 temi 앱에서 거절")
            _call_next(c, "declined")
        else:
            nat["state"] = "ended"
        return
    # ENDED
    if ns == "dialing" and cl["status"] == "ringing":
        nat["state"] = "missed"
        c.events.append({"kind": "call", "status": "missed", "with": who})
        c.log("call", f"{who}가 temi 앱에서 안 받음")
        _call_next(c, "missed")
        return
    if ns == "connected" and cl["status"] == "connected":
        return _native_ended(c, nat)
    nat["state"] = "ended"
    c.log("call", "실제 통화 끝 (통화 화면은 이미 끝나 있었음)")
    if ns == "abandoned" and cl["status"] not in ("ringing", "connected") and st["overlay"] is None \
            and not _safety_up(st) and not st["safety"].get("safety_mode"):
        # 서버가 먼저 끝낸 통화(끊기 등)가 Temi 에서도 이제 끝났다 → 그때 꺼 둔 듣기·하던 질문을 되살린다
        _after_native_call(c, bool(nat.get("listen_before")))


def _native_incoming(c: Ctx, session: Optional[str]) -> None:
    """부모가 temi 앱으로 로봇에 걸어 Temi가 받았다 (SPEC 15.4). 누가 걸었는지 SDK 이벤트에 없어서 첫째 보호자(엄마)."""
    st = c.st
    cl = st["call"]
    if st["safety"]["emergency"]["active"]:
        c.log("call", "긴급 중 걸려 온 temi 통화 — 상태는 바꾸지 않음")
        return
    nat = cl.get("native") or {}
    if nat.get("state") == "connected" and cl["status"] == "connected" and nat.get("session") == session \
            and (session or nat.get("incoming")):
        return                               # 같은 통화를 두 번 알림 (session 없는 걸려 온 통화 포함)
    who = "엄마"
    if cl.get("recording"):
        c.log("message", "걸려 온 통화로 영상 메시지 녹화 중단")
    listen_before = bool(st["dialog"].get("listening"))
    cl.update({"status": "connected", "with": who, "started_at": iso(c.now), "auto": False, "by": "incoming", "outcome": None,
               "listen_before": None, "chain": [who], "chain_idx": 0,
               "chain_log": [{"who": who, "result": "connected"}], "recording": None,
               "native": {"session": session, "who": who, "state": "connected", "incoming": True, "at": iso(c.now),
                          "attempt": None, "connected_at": iso(c.now), "listen_before": listen_before}})
    if st["overlay"] in (None, "refusal"):
        st["overlay"] = "call"
    if st["overlay"] == "call":
        # 원래 통화 화면(모의로 울리는 중·메시지 고르기·녹화 중)이었어도 화면 글·선택지·제안·듣기를 정리한다 —
        # 남은 '안 남길래'·듣기가 실제 통화 중에 쓰이지 않게 (SPEC 15.8②, 2026-11-11 리뷰 보강)
        _show_line(c, f"{who}가 전화했어! Temi 통화 화면에서 이야기해.")
    else:
        set_listen(st, False, c.events)      # 안전 화면은 안내 글을 두고 듣기만 끈다 (Temi 통화 화면이 앞에 있다)
    c.events.append({"kind": "call", "status": "connected", "with": who, "native": True, "incoming": True})
    c.log("call", f"{who}가 temi 앱으로 걸어 옴")


@handler("set_call_contact")
def h_set_call_contact(c: Ctx, p: dict) -> None:
    """영상통화 연결 (SPEC 15.2): 체인 자리(parent|second)에 걸 temi 연락처 — "admin" | 연락처 이름 | null(모의)."""
    if c.role not in ("parent", "sim"):
        raise ValueError("set_call_contact 는 parent·sim 만 보낼 수 있어요")
    slot = p.get("slot")
    if slot not in ("parent", "second"):
        raise ValueError("slot must be parent|second")
    raw = p.get("contact")
    if raw is not None and not isinstance(raw, str):
        raise ValueError("contact 는 문자열 또는 null 이에요")
    contact = (raw or "").strip()[:40] or None
    c.st["call"].setdefault("contacts", {"parent": None, "second": None})[slot] = contact
    label = "엄마" if slot == "parent" else _second(c.st)
    known = {x.get("name") for x in c.st["call"].get("available") or []}
    note = "" if contact in (None, "admin") or not known or contact in known else " (Temi 연락처 목록에 없는 이름)"
    c.log("settings", f"영상통화 연결: {label} → {contact or '연습 통화(모의)'}{note}")


@handler("call_contacts")
def h_call_contacts(c: Ctx, p: dict) -> None:
    """Temi 화면이 알린 temi 연락처 (SPEC 15.2). 이름·역할·관리자 여부만 둔다(userId 는 받지도 두지도 않는다)."""
    if c.role not in ("temi", "sim"):
        raise ValueError("call_contacts 는 Temi 화면(temi)·시뮬레이터(sim)만 보낼 수 있어요")
    raw = p.get("contacts")
    if not isinstance(raw, list):
        raise ValueError("contacts 는 [{name, role, admin}] 목록이에요")
    out: list = []
    seen: set = set()
    for x in raw[:30]:
        if not isinstance(x, dict):
            continue
        name = str(x.get("name") or "").strip()[:40]
        if not name or name in seen:
            continue
        seen.add(name)
        role = x.get("role")
        out.append({"name": name, "role": role if isinstance(role, int) and not isinstance(role, bool) else None,
                    "admin": bool(x.get("admin"))})
    c.st["call"]["available"] = out
    c.log("call", f"temi 연락처 {len(out)}개" + ("" if out else " — temi 앱에서 로봇에 가족을 초대해 주세요"))


@handler("end_call")
def h_end_call(c: Ctx, p: dict) -> None:
    st = c.st
    cl = st["call"]
    if cl["status"] in ("none", "ended"):
        if st["overlay"] == "call":
            st["overlay"] = None
        return
    cl["status"] = "ended"
    cl["auto"] = False
    cl["recording"] = None
    if st["overlay"] == "call":
        st["overlay"] = None
    c.events.append({"kind": "call", "status": "ended"})
    c.log("call", "통화 종료")
    if _visitor_after_call(c):
        return       # 현관 확인 중 — 고르기 제안("다시 해 볼까?") 대신 확인·경계 말 (SPEC 25.1)
    if remote_call.greet_again(c):
        return       # 귀가 맞이 중이었다 — 끊긴 현관 이동과 기분 질문을 이어 간다 (SPEC 26.5)
    if st["phase"] in ("quest_select", "greeting") and not _safety_up(st):
        # 고르기 화면이면 퀘스트를 이름으로 제안한다 — "다시 해 볼까?"에 "응"이 갈 곳이 없었다 (SPEC 16.2)
        if not _offer_quest(c, kind="short", lead="자, 그럼 다시 해 보자."):
            c.say("자, 그럼 다시 해 볼까?", listen=True)


@handler("leave_message")
def h_leave_message(c: Ctx, p: dict) -> None:
    st = c.st
    text = str(p.get("text") or "").strip() or "(영상 메시지)"
    msg = {"id": next_id(st, "m"), "text": text, "at": hhmm(c.now), "duration_sec": int(p.get("duration_sec") or 0), "seen": False,
           "video": bool(p.get("video")), "to": " · ".join(st["call"].get("chain") or ["엄마"])}
    st["call"]["recording"] = None
    st["parent"]["messages"].insert(0, msg)
    st["call"]["message_recorded"] = text
    st["call"]["status"] = "ended"
    if st["overlay"] == "call":
        st["overlay"] = None
    c.events.append({"kind": "call", "status": "ended"})
    c.notify("info", "영상 메시지", text)
    c.log("message", f"영상 메시지: {text}")
    c.say("메시지를 남겼어. 엄마 아빠가 보면 알려 줄게!")


@handler("send_sticker")
def h_send_sticker(c: Ctx, p: dict) -> None:
    st = c.st
    known = {"best": ("⭐", "최고야!"), "good": ("👍", "잘했어"), "love": ("🧡", "사랑해")}
    raw = str(p.get("sticker") or "love")
    sticker, label = known.get(raw, (raw, str(p.get("label") or "")))
    label = str(p.get("label") or label or "")
    st["call"]["stickers"].append({"sticker": sticker, "label": label, "at": hhmm(c.now)})
    c.events.append({"kind": "sticker", "sticker": sticker, "label": label})
    who = st["call"].get("with") or "엄마"
    c.say(f"{who}가 '{label}' 스티커를 보냈어!" if label else f"{who}가 스티커를 보냈어!")


@handler("mark_message_seen")
def h_mark_message_seen(c: Ctx, p: dict) -> None:
    for m in c.st["parent"]["messages"]:
        if m["id"] == p.get("message_id"):
            m["seen"] = True


# ============================================================ 로봇 보고
@handler("robot_arrived")
def h_robot_arrived(c: Ctx, p: dict) -> None:
    st = c.st
    loc = p.get("location")
    if loc not in REPORT_LOCATION_IDS:   # 'here'(아까 그 자리)는 로봇 보고용으로만 받는다 (SPEC 12.3)
        raise ValueError("모르는 위치")
    rb = st["robot"]
    if _route_stale(st, loc):   # 순찰 중 이미 지난 곳의 늦은 도착 보고 — 가는 중인 다음 곳 이동을 지우지 않는다 (SPEC 12.6)
        c.log("robot", f"도착 보고 무시: {loc} — 순찰에서 이미 지난 곳")
        return
    # 이미 그 자리로 보고됐고 가는 중도 아닌데 또 왔다(브리지 없는 화면의 시뮬 도착 + 실제 도착 등) → 도착 멘트를 두 번 하지 않는다
    again = rb.get("moving_to") is None and rb.get("location") == loc
    rb["location"] = loc
    rb["moving_to"] = None
    rb.pop("redirect", None)
    if loc != "kitchen_watch":
        rb.pop("left_spot", None)
    c.log("robot", f"도착: {loc}")
    if loc == "kitchen_watch" and not again and rules.danger_arrived(st, c.now, c.events):   # 주방 관찰 위치 (SPEC 13.2)
        return
    lead = rb.get("lead")
    if lead and lead.get("step") == "going" and loc == lead.get("to"):   # 앞장서 돌아가기 도착 (SPEC 13.3)
        rb["lead"] = None
        _lead_arrived(c)
        return
    if _visitor_arrived(c, loc):   # 현관 확인: 현관 도착 → "누구세요?" (door_visitor, 2026-12-18)
        return
    if _task_arrived(c, loc):   # 말로 시킨 이동 (SPEC 12.2)
        return
    if loc == "toy_box_side" and _side_pending(st) and not rules.is_safety_overlay(st["overlay"]):
        _observe_from_side(c)
        return
    if not again:
        _arrived_at_guide(c, loc)


def _secs_since(at: Optional[str], now: datetime) -> float:
    try:
        return (now - parse_iso(at)).total_seconds()
    except Exception:
        return float("inf")


@handler("robot_failed")
def h_robot_failed(c: Ctx, p: dict) -> None:
    st = c.st
    loc = p.get("location")
    reason = str(p.get("reason") or "")
    rb = st["robot"]
    if _route_stale(st, loc):   # 순찰 중 이미 지난 곳의 늦은 실패 보고 (SPEC 12.6)
        c.log("robot", f"이동 실패 보고 무시: {loc} ({reason}) — 순찰에서 이미 지난 곳")
        return
    red = rb.pop("redirect", None)
    if red and red.get("location") == loc and rb.get("moving_to") == loc and not reason.startswith(FIRM_FAIL_REASONS) \
            and _secs_since(red.get("at"), c.now) <= REDIRECT_GRACE_SEC:
        # 가던 이동을 바꾼 직후: Temi는 바뀐 앞 이동의 ABORT를 새 위치 이름으로 보고할 수 있다(TemiController) → 이동은 계속 중으로 본다
        c.log("robot", f"이동 실패 보고 무시: {loc} ({reason}) — 바로 전에 가던 길을 바꿔서 앞 이동의 취소로 봐요")
        return
    if remote_call.trip_cut(c, loc, reason):     # 통화 화면이 이동을 멈춤 — 통화가 끝난 뒤 이어 간다 (SPEC 26.5)
        return
    rb["moving_to"] = None
    lead = rb.get("lead")
    if lead and lead.get("step") == "going" and loc == lead.get("to"):
        rb["lead"] = None   # 앞장서 돌아가기 실패 (SPEC 13.3)
        rb["left_spot"] = True
        c.log("danger_door", f"앞장서 돌아가기 실패: {loc} ({reason})")
        _lead_ended(c, "실패")   # 멈춘 자리에서 하던 단계의 질문을 다시 (독서 퀴즈 문제 등)
        return
    if _visitor_failed(c, loc, reason):   # 현관 확인: 현관으로 못 감 → 부모 앱 확인을 기다림 (door_visitor)
        return
    if _task_failed(c, loc, reason):   # 말로 시킨 이동 (SPEC 12.2)
        return
    tr = st["toy_rescue"]
    guide_fail = bool(loc and loc == _guide_loc(tr.get("guide")))
    # 바구니 안내 이동 실패는 기록만 — 퀘스트는 계속(RFID로 진행 가능, SPEC 11.3)
    c.log("robot", f"이동 실패: {loc} ({reason})" + (" · 바구니 안내 없이 계속" if guide_fail else ""))
    q = active_quest(st)
    if loc == "toy_box_side" and q and q["type"] == "toy_rescue" and _side_pending(st):
        if not _can_move(st):  # 안전 상황 등으로 멈췄다 → 화면이 내려가면 _resume_after_safety 가 측면으로 다시 보낸다
            c.log("observe", "측면 관찰 대기 유지 (이동이 멈춘 동안)")
            return
        if _side_paused(st):   # 아이가 '멈춰'로 세웠다 → "옆에서 다시 볼까?" 대답을 기다린다 (_cmd_stop)
            c.log("observe", "측면 관찰 대기 유지 (아이가 멈춤)")
            return
        _finish_quest(c, q, "partial", "측면에서도 확인하지 못함")
        c.notify("warning", "부분 완료", f"{q['title']}: 측면 관찰점으로 이동하지 못해 {q['points_earned']}점으로 마무리했어요.")


# ============================================================ 안전 (규칙 호출)
@handler("door")
def h_door(c: Ctx, p: dict) -> None:
    st = c.st
    door = p.get("door_id")
    is_open = bool(p.get("open"))
    if door == "kitchen":
        rules.kitchen_door(st, is_open, c.now, c.events, c.robot)
        if is_open and st["robot"].get("moving_to") == "kitchen_watch":
            # 바구니 앞을 떠났다 — 도착 보고 전에 문이 닫히거나(rules 가 moving_to 를 지움) 멈춰도 나중에 다시 보낸다 (_goto_guide)
            st["robot"]["left_spot"] = True
        # 닫힘은 DANGER_CLOSE_GRACE_SEC 동안 닫혀 있어야 해제된다 → h_tick(rules.finish_kitchen_close)이 끝내고,
        # 안전 화면이 내려가면 apply()가 _resume_after_safety 로 이어 간다 (SPEC 13.3)
    elif door == "entrance":
        known = st["safety"].get("door_entrance_open")     # None = 서버가 막 켜져 아직 모름 (seed)
        st["safety"]["door_entrance_open"] = is_open
        if known is None and p.get("panel"):
            # 서버가 켜진 뒤 문 패널의 첫 보고(부팅 보고·60초 다시 보내기)는 바뀐 것인지 알 수 없다 → 기준으로만 둔다.
            # 열린 채(또는 자석이 떨어진 채) 서버를 켜도 귀가 맞이가 저절로 시작되지 않게 (2026-12-18 리뷰 반영)
            c.log("door", f"현관문 처음 상태 {'열림' if is_open else '닫힘'} (문 패널 — 기준으로만, 귀가 맞이 아님)")
            return
        if bool(known) == is_open:
            return    # 같은 상태를 다시 받음(문 패널의 60초 다시 보내기, SPEC 20.10) — 기록·인사를 되풀이하지 않는다
        c.log("door", f"현관문 {'열림' if is_open else '닫힘'}")
        # 귀가 맞이는 현관문(닫힘 → 열림, 대기 중)으로만 시작한다 — 사람 감지 조건 없음 (2026-12-18 사용자 결정).
        # 카메라 사람 인식·Temi 사람 감지는 귀가 맞이를 시작하지 않는다 (h_svc_camera_person·h_person_detected)
        if not is_open:
            return     # 닫힘은 기록만 — 현관 확인 중이어도 그대로 이어 간다
        if st["phase"] != "idle":
            _visitor_door_opened(c, p.get("temi_connected"))   # 아이가 집에 있는 동안 열림 = 현관 확인 (door_visitor, 2026-12-18 사용자 결정)
            return
        blocked = _arrival_blocked(st, p.get("temi_connected"))
        if blocked:
            # 문은 한 번만 열린다 — 잊으면 귀가 맞이가 영영 없다. 미뤄 두고 풀리면 tick 이 시작한다 (_arrival_tick, 10분 지나면 버림)
            st["safety"]["arrival_pending_at"] = iso(c.now)
            c.log("arrival", f"현관문이 열렸지만 지금은 {blocked} — 귀가 맞이를 미룸 (풀리면 시작)")
            return
        _start_arrival(c)
    else:
        raise ValueError("door_id must be entrance|kitchen")


ARRIVAL_PENDING_MAX_SEC = 10 * 60   # 미뤄 둔 귀가 맞이는 10분 지나면 버린다 (그 뒤에는 손으로 child_detected)


def _arrival_blocked(st: dict, temi_connected: Optional[bool] = None) -> Optional[str]:
    """귀가 맞이를 지금 시작하면 안 되는 까닭 (없으면 None) — 예전 카메라 귀가 맞이와 같은 조건.
    temi_connected 는 서버가 알려 준다(문 패널 경로 POST /api/device/door·tick). False 면 '입구로 가'를 받을 곳이 없어
    robot.moving_to 만 남고 Temi 가 듣지 않는다 (SPEC 17 2026-11-24 현장). 모르면(None — 시뮬레이터·시험) 보지 않는다."""
    if _safety_up(st):
        return "안전 상황"
    if st["robot"].get("remote_connected"):
        return "부모 원격 조종"
    if st["overlay"] is not None:
        return f"다른 화면({st['overlay']})"
    if temi_connected is False:
        return "Temi 화면이 서버에 붙어 있지 않음"
    return None


def _arrival_tick(c: Ctx, p: dict) -> None:
    """미뤄 둔 귀가 맞이 (h_door): 대기 중이 아니면 지우고, 10분 지나면 버리고, 막던 것이 풀리면 시작한다."""
    st = c.st
    at = st["safety"].get("arrival_pending_at")
    if not at:
        return
    if st["phase"] != "idle":
        st["safety"]["arrival_pending_at"] = None
        return
    if _secs_since(at, c.now) > ARRIVAL_PENDING_MAX_SEC:
        st["safety"]["arrival_pending_at"] = None
        c.log("arrival", "미뤄 둔 귀가 맞이를 10분 안에 시작하지 못해 버림")
        return
    if _arrival_blocked(st, p.get("temi_connected")) is None:
        c.log("arrival", "미뤄 둔 귀가 맞이 시작")
        _start_arrival(c)


# ============================================================ 현관 확인 door_visitor (2026-12-18 사용자 결정, 팀 확정 전 반영안)
# 아이가 집에 있는 동안 현관문이 열리면: Temi 가 현관으로 가서 "누구세요? 엄마예요?" · 부모 앱 확인 카드 → 엄마 귀가(parent_home)
# 또는 경계(alert). 말·낱말·시간 판단은 door_visitor.py, 흐름은 여기. 화면은 overlay door_visitor (퀘스트는 다른 화면처럼 멈춘다).
VISITOR_OVERLAY = "door_visitor"
VISITOR_OFF_PHASES = ("idle", "parent_home")   # 아이가 아직 없다(문 = 귀가 맞이) · 엄마가 이미 집에 있다 → 현관 확인 안 함


def _visitor(st: dict) -> Optional[dict]:
    return st["safety"].get("visitor")


def _visitor_block_reason(st: dict) -> Optional[str]:
    """현관 확인을 열지 않고 부모에게만 알리는 까닭 (없으면 None). "emergency"(112 긴급)는 알림도 남기지 않는다 (SPEC 4.8).
    주방 안전문·충격 안전 상황이 먼저다 — Temi 는 아이 곁을 지킨다. 원격 조종·통화 중이면 부모가 이미 붙어 있다."""
    if st["safety"]["emergency"]["active"]:
        return "emergency"
    if rules.is_safety_overlay(st["overlay"]) or st["safety"].get("safety_mode") or st["safety"].get("danger"):
        return "안전 상황을 보고 있어서"
    if st["robot"].get("remote_connected"):
        return "원격 연결 중이라"
    if _call_live(st):
        return "통화 중이라"
    return None


def _visitor_door_opened(c: Ctx, temi_connected: Optional[bool] = None) -> None:
    """아이가 집에 있는 동안 현관문이 열림 (h_door). 엄마가 집에 있음·이미 확인 중·긴급은 기록만, 나간다는 말 뒤면 외출 알림(귀가 맞이
    직후라도), 나간 뒤의 열림은 같은 외출이거나 돌아옴, 귀가 맞이 직후는 기록만, 안전 상황·원격·통화 중이면 부모 알림만,
    그 밖에는 현관 확인을 연다. temi_connected False(문 패널 경로): Temi 화면이 붙어 있지 않다 → 이동을 보내지 않는다."""
    st = c.st
    s = st["safety"]
    if st["phase"] == "parent_home":
        c.log("door_visitor", "현관문 열림 — 엄마가 집에 있어서 확인하지 않아요")
        return
    if _visitor(st):
        c.log("door_visitor", "현관문 다시 열림 — 이미 확인 중이라 그대로")
        return
    why = _visitor_block_reason(st)
    if why == "emergency":     # 외출·돌아옴 알림보다 먼저 — 긴급 중에는 어떤 알림도 남기지 않는다
        c.log("door_visitor", "현관문 열림 — 긴급 상황 중이라 기록만 (부모 알림 없음, SPEC 4.8)")
        return
    if _secs_since(s.get("leave_said_at"), c.now) <= dv.LEAVE_WINDOW_SEC:
        _child_went_out(c)
        return
    if s.get("child_out_at"):
        if _secs_since(s["child_out_at"], c.now) <= dv.LEAVE_WINDOW_SEC:
            c.log("door_visitor", f"나간 지 {dv.LEAVE_WINDOW_SEC}초 안에 다시 열림 — 같은 외출로 봐요")
        else:
            _child_came_back(c, quiet=why is not None)
        return
    if _secs_since(s.get("arrived_at"), c.now) <= dv.ARRIVAL_GRACE_SEC:
        s["door_reopened_at"] = iso(c.now)      # 이 열림 바로 뒤의 "나갈게"는 외출이다 (_visitor_heard)
        c.log("door_visitor", f"귀가 맞이 {dv.ARRIVAL_GRACE_SEC}초 안에 다시 열림 — 같은 귀가로 봐요")
        return
    if why:
        c.notify("warning", dv.NOTE_TITLE, dv.blocked_note(hhmm(c.now), why))
        c.log("door_visitor", f"현관문 열림 — {why} 현관 확인 없이 부모에게만 알림")
        return
    _visitor_start(c, temi_connected)


def _visitor_start(c: Ctx, temi_connected: Optional[bool] = None) -> None:
    """현관 확인 시작: 부모 앱 확인 카드·알림, 화면 door_visitor, Temi 는 현관으로("잠깐 누가 왔는지 보고 올게") —
    이미 현관에 서 있으면 바로 "누구세요? 엄마예요?". 돌아올 자리는 주방 안전문과 같은 규칙(현관·주방 앞·충전대 빼고, 없으면 거실).
    Temi 화면이 붙어 있지 않으면(False) 이동을 보내지 않고(받을 곳이 없어 moving_to 만 남는다) 부모 앱 확인을 기다린다(waiting)."""
    st = c.st
    rb = st["robot"]
    secs = dv.timeout_sec()
    at_entrance = rb.get("location") == "entrance" and not rb.get("moving_to")
    going = not at_entrance and temi_connected is not False
    ap = dv.approval(next_id(st, "a"), hhmm(c.now), secs, going=going or at_entrance)
    st["parent"]["approvals"].insert(0, ap)
    st["safety"]["visitor"] = {"step": "asking" if at_entrance else "going" if going else "waiting", "started_at": iso(c.now),
                               "approval_id": ap["id"], "return_to": rules._danger_return_to(st), "prev_overlay": st["overlay"],
                               "quiet": False, "heard": None, "alert_at": None, "alert_why": None,
                               "temi_connected": temi_connected, "guard_due": False}
    st["overlay"] = VISITOR_OVERLAY
    st["dialog"]["turn"] = int(st["dialog"].get("turn") or 0) + 1   # 기다리던 LLM 대답(converse)이 늦게 와서 움직이지 않게
    st["quiz"]["listening"] = False
    c.notify("warning", dv.NOTE_TITLE, dv.open_note(hhmm(c.now)), link="approvals")
    c.log("door_visitor", f"현관문 열림 (아이가 집에 있음) → 현관 확인 · 부모 앱 확인 요청 ({secs}초 기다림)")
    if at_entrance:
        c.say(dv.ASK_LINE, listen=True)
        return
    if not going:
        c.log("door_visitor", "Temi 화면이 서버에 붙어 있지 않아 현관으로 보내지 않음 — 부모 앱 확인을 기다려요")
        c.say(dv.WAIT_LINE, listen=not rb.get("moving_to"))
        return
    _keep_charge_for_later(c, "현관 확인으로")     # 충전하러 가던 길이면 확인이 끝난 뒤 다시 간다 (SPEC 23.2)
    _send_goto(c, "entrance")
    c.say(dv.GO_LINE, listen=False)


def _visitor_restore_overlay(st: dict, v: dict) -> None:
    """현관 확인 화면을 내린다. 부모와 통화 중이면 통화 화면으로(끝날 때까지 퀘스트가 통화 위에서 말하지 않게), 쉬는 시간·거절 고르기
    화면 위였고 그 화면이 아직 뜻이 있으면 그리로 돌아간다."""
    if st["overlay"] != VISITOR_OVERLAY:
        return
    if _call_talking(st):
        st["overlay"] = "call"
        return
    back = v.get("prev_overlay") == "refusal" and (st["phase"] == "break" or st["refusal"].get("mode"))
    st["overlay"] = "refusal" if back else None


def _visitor_live(c: Ctx) -> Optional[dict]:
    """Temi 가 직접 확인하는 중이면 그 visitor, 아니면 None. 안전 상황(주방 안전문·충격·긴급)이 화면을 가져갔거나 부모가 원격으로
    붙었으면 그때부터 부모 앱으로만 이어 간다(quiet) — Temi 는 현관 확인 말·이동을 하지 않는다 (주방 안전문이 먼저)."""
    st = c.st
    v = _visitor(st)
    if not v or v.get("quiet"):
        return None
    if st["overlay"] == VISITOR_OVERLAY and not _robot_held(st):
        return v
    v["quiet"] = True
    _visitor_restore_overlay(st, v)
    c.log("door_visitor", "안전 상황·원격 조종이 먼저 — 현관 확인은 부모 앱으로만 이어 가요")
    return None


def _visitor_away(rb: dict) -> bool:
    """현관 확인 때문에(또는 그 사이 주방 앞에) Temi 가 아이 곁을 떠나 있나 — 현관으로 가다 멈추거나 실패해 복도에 섰으면
    location 은 옛 자리라서 left_spot 으로 본다 (_visitor_failed)."""
    if rb.get("moving_to"):
        return rb["moving_to"] == "entrance"
    return rb.get("location") in ("entrance", "kitchen_watch") or bool(rb.get("left_spot"))


def _visitor_forget_move(rb: dict) -> None:
    """Temi 화면이 끊겨 도착·실패 보고가 오지 않을 이동을 지운다 — 남으면 Temi 가 계속 듣지 않고 충전도 못 간다 (_arrival_blocked)."""
    if rb.get("moving_to"):
        rb["moving_to"] = None
        rb["left_spot"] = True
        rb.pop("redirect", None)


def _visitor_guard(c: Ctx) -> None:
    """경계 중 Temi 가 아이 곁을 지킨다: 현관·주방 앞에 있으면 아이 곁으로 돌아가며 "나랑 같이 있자". 부모와 통화 중이면 말·이동·듣기를
    하지 않는다(통화가 끝나면 _visitor_after_call). 앞장서 돌아가기가 걸려 있었으면 그 자리로 이어받는다.
    Temi 화면이 끊겨 있으면 이동을 보내지 않고 다시 붙을 때(guard_due, _visitor_tick) 한다."""
    st = c.st
    rb = st["robot"]
    v = _visitor(st)
    if _call_talking(st):
        return
    lead = rb.get("lead")
    if lead:
        rb["lead"] = None
        v["return_to"] = lead.get("to") or v.get("return_to")
    v["guard_due"] = v.get("temi_connected") is False
    if v["guard_due"]:
        _visitor_forget_move(rb)
    elif _visitor_away(rb):
        to = v.get("return_to") or "living"
        _send_goto(c, to)
        if lead and lead.get("en_route"):
            rb["redirect"] = {"location": to, "at": iso(c.now)}    # 앞 이동의 취소가 새 위치 이름으로 올 수 있다 (_lead_back 과 같음)
    _say_more(c, dv.ALERT_LINE, listen=not rb.get("moving_to"))


def _visitor_take_back(c: Ctx) -> None:
    """경계 중인데 안전 상황·원격·통화 화면 때문에 부모 앱으로만 이어 가던(quiet) 확인을, Temi 가 자유로워지면 다시 맡는다."""
    st = c.st
    v = _visitor(st)
    if not v.get("quiet") or _robot_held(st) or st["overlay"] not in (None, "refusal"):
        return
    v.update(quiet=False, prev_overlay=st["overlay"])
    st["overlay"] = VISITOR_OVERLAY
    c.log("door_visitor", "경계가 아직 안 풀려서 Temi 가 다시 아이 곁을 지켜요")
    _visitor_guard(c)


def _visitor_holds(c: Ctx) -> bool:
    """화면이 내려간 뒤 퀘스트를 이어 가면 안 되나 — 현관 경계가 안 풀렸으면 True(Temi 가 맡을 수 있으면 여기서 맡는다)."""
    _visitor_tick(c, {})
    return rules.visitor_alert_open(c.st)


def _visitor_after_call(c: Ctx) -> bool:
    """통화가 끝났다 (h_end_call). 현관 확인 중이면 경계는 다시 "나랑 같이 있자", 확인 중이면 기다리는 말 — 고르기 제안은 하지 않는다."""
    v = _visitor_live(c)
    if not v:
        return _visitor_holds(c)
    if v["step"] == "alert":
        _visitor_guard(c)
    else:
        c.say(dv.WAIT_LINE, listen=not c.st["robot"].get("moving_to"))
    return True


def _visitor_close_card(c: Ctx, v: dict, status: str, result: str) -> None:
    """부모 앱 확인 카드 닫기 — 이미 답한 카드(예: [아니에요] 뒤 [제가 왔어요])는 상태를 두고 결과만 적는다."""
    ap = next((a for a in c.st["parent"]["approvals"] if a.get("id") == v.get("approval_id")), None)
    if not ap:
        return
    if ap.get("status") in ("pending", "later"):
        ap["status"] = status
        ap["decided_at"] = hhmm(c.now)
    ap["result"] = result


def _visitor_end(c: Ctx, v: dict) -> None:
    """현관 확인 끝: 상태를 지우고 화면을 내린다. 경계 때 건 통화가 아직 울리면 끝낸다 — 연습 벨은 주방 안전문이 열려 있으면 그쪽 것이라 그대로."""
    st = c.st
    st["safety"]["visitor"] = None
    if v.get("temi_connected") is False:
        _visitor_forget_move(st["robot"])
    _visitor_restore_overlay(st, v)
    cl = st["call"]
    if v.get("alert_at") and cl["status"] == "ringing" and (cl.get("by") == "door_alert" or (cl.get("auto") and not st["safety"].get("danger"))):
        cl.update(status="ended", auto=False)
        c.events.append({"kind": "call", "status": "ended"})


def _end_day_for_parent(c: Ctx) -> None:
    """엄마가 왔다 — 하던 퀘스트는 한 만큼(점수가 있으면 부분 완료, 없으면 보류)으로 닫고 쉬는 시간·거절 화면·제안·듣기를 정리한 뒤
    phase parent_home (오늘 마무리)."""
    st = c.st
    q = active_quest(st)
    if q and q["status"] == "active":
        if scoring.provisional_points(st) > 0:
            scoring.finalize_quest(st, q, "partial", c.now, dv.PARENT_HOME_REASON)
        else:
            q["status"] = "hold"
            q["partial_reason"] = dv.PARENT_HOME_REASON
            st["active_quest_id"] = None
    for x in st["quests"]:
        if x.get("mini"):
            x["mini"] = None
    tr = st["toy_rescue"]
    tr.update(timer_ends_at=None, observation=None, guide=None, help=None)
    tr.pop("timeout_asked", None)
    st["quiz"]["listening"] = False
    st["refusal"].update(break_ends_at=None, mode=None, resume_phase=None, pending_suggestion=None, break_kind=None)
    if st["overlay"] == "refusal":
        st["overlay"] = None
    st["dialog"]["pending_offer"] = None
    set_listen(st, False, c.events)
    if st["robot"]["camera_on"]:
        st["robot"]["camera_on"] = False
        c.robot_do("camera", on=False)
    st["phase"] = "parent_home"
    scoring.recompute_today(st)
    if _should_request_reward(st):
        _request_reward(c)      # 방금 닫은 퀘스트 점수로 목표에 닿았다 — 단계는 그대로 두고 승인 카드·알림만 (SPEC 4.7)


HOME_GREETING_MAX_SEC = 10 * 60   # 못 한 귀가 인사는 10분 지나면 버린다


def _home_greeting(c: Ctx) -> None:
    """안전 화면·통화 때문에 못 한 "엄마 왔다! …" 인사를 화면이 비면 한다 (_visitor_parent_home 이 적어 둠)."""
    st = c.st
    s = st["safety"]
    g = s.get("home_greeting")
    if not g:
        return
    if st["phase"] != "parent_home" or _secs_since(g.get("at"), c.now) > HOME_GREETING_MAX_SEC:
        s["home_greeting"] = None
        return
    if _safety_up(st) or s.get("safety_mode") or _call_talking(st):
        return
    s["home_greeting"] = None
    _say_more(c, g["text"], listen=False)


def _settle_parent_home(c: Ctx) -> None:
    """엄마가 온 뒤 안전 화면·통화가 끝났다: 하던 퀘스트 자리로 앞장서지 않고 거실로만 물러나고, 못 한 인사를 한다."""
    st = c.st
    rb = st["robot"]
    lead = rb.get("lead")
    if _lead_pending(st) and _can_move(st):
        rb["lead"] = None
        _send_goto(c, "living")
        if lead.get("en_route"):
            rb["redirect"] = {"location": "living", "at": iso(c.now)}
    _home_greeting(c)


def _visitor_parent_home(c: Ctx, who: str, via: str) -> None:
    """엄마(아빠) 귀가 — 부모 앱 [제가 왔어요] 또는 귀가 예정 ±20분 안의 "엄마 왔어"(via voice). 오늘 한 일을 말하고 마무리."""
    st = c.st
    v = _visitor(st)
    _visitor_close_card(c, v, "approved", "parent_home")
    _visitor_end(c, v)
    _end_day_for_parent(c)
    done = sum(1 for q in st["quests"] if q["status"] in ("done", "partial"))
    today = int(st["score"]["today"])
    c.notify("success", dv.HOME_TITLE, dv.home_note(hhmm(c.now), via == "voice", done, today))
    c.log("door_visitor", f"{who} 귀가 확인 ({'아이 말' if via == 'voice' else '부모 앱'}) → 오늘 마무리 (parent_home, {today}점·퀘스트 {done}개)")
    line = dv.home_line(who, st["child"]["name"], done, today)
    if _safety_up(st) or _call_talking(st):
        st["safety"]["home_greeting"] = {"text": line, "at": iso(c.now)}     # 화면이 비면 한다 (_home_greeting)
        return
    c.say(line, listen=False)


def _visitor_alert(c: Ctx, why: str) -> None:
    """경계 ([아니에요] = not_parent · 확인 시간 초과 = timeout): 부모 위험 알림 + 자동 영상통화(SPEC 15, 112 는 모의 — 기록만).
    Temi 가 움직일 수 있으면 아이 곁(확인 전 자리, 주방 앞·현관·충전대는 빼고 없으면 거실)으로 돌아가 같이 있자고 한다.
    안전 상황·원격 중이면 끝난 뒤에 맡는다(_visitor_take_back). 112 긴급 중에는 부르지 않는다(_visitor_tick·_visitor_answer).
    끝: 부모가 [제가 왔어요]·경계 풀기로만 — 아이나 문 앞 사람의 말로는 풀리지 않는다."""
    st = c.st
    v = _visitor(st)
    live = _visitor_live(c)
    v.update(step="alert", alert_at=iso(c.now), alert_why=why)
    plan, tail = remote_call.alert_plan(st)      # 전화는 아이 곁에 간 뒤 실제 통화로, 못 걸면 연습 벨 (SPEC 26.3)
    c.notify("danger", dv.ALERT_TITLE, dv.alert_note(hhmm(c.now), why == "not_parent", tail), link="approvals")
    c.log("door_visitor", f"경계 ({'부모가 아니라고 함' if why == 'not_parent' else '확인 시간 초과'}) → 부모 위험 알림"
                          " · 112 는 모의(기록만, 실제로 걸지 않음)")
    remote_call.alert_begin(c, plan)
    if live:
        _visitor_guard(c)
    else:
        _visitor_take_back(c)
    remote_call.alert_due(c)                     # 이미 아이 곁이면 지금 (말이 끝난 뒤 화면이 건다)


def _visitor_clear(c: Ctx) -> None:
    """부모가 현관 확인(경계)을 푼다 — 카드를 닫고 Temi 는 하던 일로. 현관 쪽에 있었으면 확인 전 자리로 앞장서 돌아간다
    (주방 안전문 뒤 앞장서기와 같은 robot.lead — 독서 퀴즈 문제는 도착해서 다시 묻는다, SPEC 13.3)."""
    st = c.st
    v = _visitor(st)
    live = _visitor_live(c)
    _visitor_close_card(c, v, "closed", "cleared")
    rb = st["robot"]
    if live and _visitor_away(rb) and v.get("temi_connected") is not False:
        rb["lead"] = {"to": v.get("return_to") or "living", "step": "pending", "at": iso(c.now), "en_route": bool(rb.get("moving_to"))}
    _visitor_end(c, v)
    c.log("door_visitor", "부모가 현관 확인을 풀었어요")
    if live and not _call_talking(st):
        c.say(dv.CLEAR_LINE)


def _child_went_out(c: Ctx) -> None:
    """"나갈게"·"놀이터 갔다 올게"와 현관문 열림이 60초 안 — 방문이 아니라 아이 외출. 부모에게 알리고 확인 중이었으면 끝낸다."""
    st = c.st
    name = st["child"]["name"]
    st["safety"].update(leave_said_at=None, door_reopened_at=None, child_out_at=iso(c.now))   # 다음 열림은 같은 외출·돌아옴 (_visitor_door_opened)
    c.notify("warning", dv.OUT_TITLE, dv.out_note(name, hhmm(c.now)))
    c.log("door_visitor", f"{wording.subject(name)} 나간다고 한 앞뒤로 현관문이 열림 → 외출로 부모 알림 (현관 확인 안 함)")
    v = _visitor(st)
    if v:
        _visitor_close_card(c, v, "closed", "child_out")
        _visitor_end(c, v)


def _child_came_back(c: Ctx, quiet: bool) -> None:
    """나간 뒤(60초 넘어) 현관문이 열림 — 낯선 방문이 아니라 아이가 돌아온 것으로 본다. 부모에게 알리고 짧게 인사한다.
    quiet: 안전 상황·원격·통화 중이면 말은 하지 않는다. 그 뒤 60초 안의 다시 열림은 귀가 맞이처럼 같은 귀가."""
    st = c.st
    st["safety"].update(child_out_at=None, arrived_at=iso(c.now))
    c.notify("warning", dv.BACK_TITLE, dv.back_note(st["child"]["name"], hhmm(c.now)))
    c.log("door_visitor", f"나갔던 {wording.subject(st['child']['name'])} 돌아온 것으로 봄 → 부모 알림 (현관 확인 안 함)")
    if not quiet:
        speak_only(st, dv.BACK_LINE, c.events)     # 화면에 떠 있던 질문·버튼은 그대로


def _visitor_answer(c: Ctx, answer: str, via: str) -> None:
    """부모 앱의 답: home(제가 왔어요) · not_home(아니에요 — 이미 경계 중이면 카드만 닫는다) · clear(경계 풀기)."""
    v = _visitor(c.st)
    if answer == "home":
        _visitor_parent_home(c, "엄마", via)
    elif answer == "clear":
        _visitor_clear(c)
    elif v["step"] == "alert":
        _visitor_close_card(c, v, "declined", "not_parent")
        c.log("door_visitor", "부모: 아니에요 (이미 경계 중 — [제가 왔어요]·경계 풀기로 끝나요)")
    elif c.st["safety"]["emergency"]["active"]:
        _visitor_close_card(c, v, "declined", "not_parent")
        v["alert_why"] = "not_parent"          # 긴급이 끝나면 _visitor_tick 이 경계로 (그동안 부모 알림 없음, SPEC 4.8)
        c.log("door_visitor", "부모: 아니에요 — 긴급 상황 중이라 기록만, 끝나면 경계")
    else:
        _visitor_close_card(c, v, "declined", "not_parent")
        _visitor_alert(c, "not_parent")


def _visitor_heard(c: Ctx, text: str) -> bool:
    """현관 확인 중 아이(또는 문 앞 사람)의 말 (h_child_say 1-0b). 처리했으면 True.
    - 확인 중이 아니면: 나간다는 말("나갈게")의 시각만 적는다(60초 안에 현관문이 열리면 외출) — 평소대로 처리(False).
    - 문이 열린 뒤 60초 안의 나간다는 말(경계 전): 외출 — 부모 알림, 확인 끝.
    - 부모와 통화 중: 부모에게 하는 말 — 듣기만 하고 대답하지 않는다(모의 통화의 "끊어"는 통화 끝, 1-1b 와 같다).
    - "엄마 왔어"·"아빠야": 경계 전이고 귀가 예정 ±20분 안이면 엄마 귀가, 밖이면 말만으로는 확인하지 않고 부모 앱을 기다린다.
      경계 중에는 말로 풀리지 않는다 — 부모가 앱에서 [아니에요]를 눌렀을 수 있다.
    - 그 밖: 날씨·시각·방 온습도 같은 규칙 대답, 아니면 "엄마한테 물어보고 있어"(경계 중에는 "같이 있자") — 퀘스트 대답·이동 명령으로
      읽지 않는다. 부모 앱으로만 이어 가는 중(quiet)이면 외출 말만 보고 평소대로 처리한다."""
    st = c.st
    v = _visitor(st)
    leaving = dv.leaving_words(text)
    if not v:
        s = st["safety"]
        if leaving and st["phase"] not in VISITOR_OFF_PHASES:
            if _secs_since(s.get("door_reopened_at"), c.now) <= dv.LEAVE_WINDOW_SEC:
                _child_went_out(c)           # 귀가 맞이 직후 다시 열린 문 — 들어오던 것이 아니라 바로 나간 것
                return False
            s["leave_said_at"] = iso(c.now)
            c.log("door_visitor", f"나간다는 말 — {dv.LEAVE_WINDOW_SEC}초 안에 현관문이 열리면 외출로 알려요")
        elif s.get("child_out_at") and _secs_since(s["child_out_at"], c.now) > dv.LEAVE_WINDOW_SEC:
            s["child_out_at"] = None         # 나갔다던 아이 말이 들린다 = 집에 있다 → 다음 열림은 평소대로 확인한다
            c.log("door_visitor", "아이 말이 들려서 외출 표시를 지움")
        return False
    live = _visitor_live(c)
    talking = _call_talking(st)
    if leaving and v["step"] != "alert" and _secs_since(v.get("started_at"), c.now) <= dv.LEAVE_WINDOW_SEC:
        _child_went_out(c)
        if live is None:
            return False
        c.resume_push = False      # 나간다는데 바구니로 가거나 문제를 다시 내지 않는다
        if not talking:
            c.say(dv.LEAVE_REPLY_LINE)
        return True
    if live is None:
        return False
    v["heard"] = text[:dv.HEARD_MAX]
    if talking:
        if intents.hangup(text) and not _native_live(st):
            c.log("call", "아이가 '끊어'라고 해서 통화 끝")
            h_end_call(c, {})
        return True
    who = dv.parent_words(text)
    if who and v["step"] != "alert" and dv.within_eta(st["parent"].get("eta"), c.now):
        _visitor_parent_home(c, who, "voice")
        return True
    if who and v["step"] == "alert":
        c.log("door_visitor", f"'{who} 왔어' — 경계 중이라 말만으로는 풀지 않아요 (부모 앱 [제가 왔어요]·경계 풀기)")
    elif who:
        c.log("door_visitor", f"'{who} 왔어' — 귀가 예정 {st['parent'].get('eta')} ±{dv.ETA_WINDOW_MIN}분 밖이라 말만으로는 확인하지 않아요")
    elif _chat_rule(c, text):
        return True
    speak_only(st, dv.ALERT_STAY_LINE if v["step"] == "alert" else dv.WAIT_LINE, c.events)
    if not st["robot"].get("moving_to"):
        set_listen(st, True, c.events)
    return True


def _visitor_arrived(c: Ctx, loc: str) -> bool:
    """현관 도착 → "누구세요? 엄마예요?" · 경계 중 아이 곁 도착 → 다시 듣기 (h_robot_arrived). 처리했으면 True."""
    v = _visitor_live(c)
    if not v:
        return False
    if _call_talking(c.st):        # 부모와 통화 중에는 말·듣기를 하지 않는다 — 통화가 끝나면 _visitor_after_call 이 말한다
        if v["step"] == "going" and loc == "entrance":
            v["step"] = "waiting"
        c.log("door_visitor", f"{loc} 도착 (통화 중이라 말하지 않음)")
        return True
    if v["step"] == "going" and loc == "entrance":
        v["step"] = "asking"
        c.log("door_visitor", "현관 도착 → 누구세요?")
        c.say(dv.ASK_LINE, listen=True)
        return True
    if v["step"] == "alert" and loc == v.get("return_to"):
        c.log("door_visitor", f"경계 중 아이 곁({loc}) 도착")
        if not remote_call.alert_due(c) and not remote_call.placing(c.st):     # 도착했으니 실제 통화 (SPEC 26.3) — 걸지 않으면 다시 듣기
            set_listen(c.st, True, c.events)
        return True
    return False


def _visitor_failed(c: Ctx, loc: Optional[str], reason: str) -> bool:
    """현관으로 가다 멈춤·실패 → 묻지 않고 부모 앱 확인을 기다린다 (시간이 지나면 경계). 경계 중 아이 곁으로 돌아가다 실패 → 그 자리에서.
    둘 다 아이 말("나갈게"·"엄마 왔어")은 들을 수 있게 듣기를 켠다 — 서 있으니 듣기가 이동을 끊지 않는다. 처리했으면 True."""
    v = _visitor_live(c)
    if not v:
        return False
    if v["step"] == "going" and loc == "entrance":
        v["step"] = "waiting"
        c.log("door_visitor", f"현관으로 못 감 ({reason}) — 부모 앱 확인을 기다려요")
    elif v["step"] == "alert" and loc == v.get("return_to"):
        c.log("door_visitor", f"경계 중 아이 곁({loc})으로 못 감 ({reason}) — 선 자리에서 듣기")
    else:
        return False
    c.st["robot"]["left_spot"] = True      # 떠난 뒤 중간에 섰을 수 있다 — location(옛 자리)을 믿지 않는다 (_visitor_away)
    if not remote_call.alert_due(c) and not _call_talking(c.st) and not remote_call.placing(c.st):
        set_listen(c.st, True, c.events)
    return True


def _visitor_tick(c: Ctx, p: dict) -> None:
    """1초 tick: 안전 상황·원격이 화면을 가져갔으면 부모 앱으로만, 확인 시간(DOOR_VISITOR_TIMEOUT_SEC)이 지나면 경계. 경계 중이면 Temi 가
    자유로워졌을 때 다시 맡고, 끊겼던 Temi 화면이 다시 붙으면 못 보낸 돌아오기를 한다 (p.temi_connected: tick_loop 가 알려 줌).
    112 긴급 중에는 경계로 넘기지 않는다(부모 앱 알림·통화를 할 수 없다, SPEC 4.8) — 끝나면 바로 넘어간다."""
    v = _visitor(c.st)
    if not v:
        return
    if "temi_connected" in p:
        v["temi_connected"] = p["temi_connected"]
    live = _visitor_live(c)
    if v["step"] == "alert":
        _visitor_take_back(c)
        if live and v.get("guard_due") and v.get("temi_connected") is not False:
            _visitor_guard(c)
        remote_call.alert_due(c)                 # 도착이 늦으면 시간이 지나 건다 (SPEC 26.3)
        return
    if c.st["safety"]["emergency"]["active"]:
        return
    if v.get("alert_why") or _secs_since(v.get("started_at"), c.now) >= dv.timeout_sec():
        _visitor_alert(c, v.get("alert_why") or "timeout")


@handler("door_visitor")
def h_door_visitor(c: Ctx, p: dict) -> None:
    """부모 앱 현관 확인 (2026-12-18): answer home(제가 왔어요) | not_home(아니에요) | clear(경계 풀기). 확인 중일 때만."""
    _need_role(c, "door_visitor", ("parent", "sim"))
    answer = p.get("answer")
    if answer not in dv.ANSWERS:
        raise ValueError("answer 는 " + "|".join(dv.ANSWERS) + " 중 하나여야 해요")
    if not _visitor(c.st):
        raise ValueError("지금 확인할 현관문 열림이 없어요")
    c.log("door_visitor", f"부모 앱: {answer}")
    _visitor_answer(c, answer, "button")


@handler("danger_out")
def h_danger_out(c: Ctx, p: dict) -> None:
    """Temi 화면 [나왔어] 버튼 (SPEC 13.2). 안전 overlay 중에도 받는다 (rules.PROGRESS_CMDS 에 없음)."""
    rules.danger_out(c.st, c.now, c.events, via=str(p.get("via") or "button"))


@handler("impact")
def h_impact(c: Ctx, p: dict) -> None:
    g = float(p.get("g") or 1.0)
    if not finite_number(g) or g < 0:
        raise ValueError("g 는 0 이상의 숫자여야 해요")
    rules.handle_impact(c.st, g, c.now, c.events, c.robot, moving=_impact_motion(c.st) or False)


# 몸이 움직이기 시작하는 로봇 동작 — 그 앞뒤 흔들림을 때림으로 읽지 않게 시각을 적는다 (SPEC 4.8, 2026-12-18 현장)
MOTION_START_ACTIONS = frozenset({"goto", "goto_mark", "backoff", "follow"})
MOTION_REPORT_CMDS = ("robot_arrived", "robot_failed")   # 도착·실패(멈춤·취소 포함) 보고 = 멈췄다
TURN_MOTION_SEC = 4   # 돌기는 끝 보고가 없다 — 도는 데 최대 4초로 본다 (LOOK_TURN_TASK_SEC 메모)
IMPACT_CALL_NOTE = "영상통화 중(원격 조종될 수 있음)"


def _impact_motion(st: dict) -> Optional[str]:
    """충격 기준용 '지금 움직이는 중' 설명, 아니면 None. 가는 중·따라가는 중 말고도 temi 앱 영상통화가 연결돼 있으면
    부모(로봇 관리자 계정)가 temi 폰 앱으로 몰 수 있는데 서버는 그 조종을 보지 못한다 → 움직이는 중으로 본다 (SPEC 4.8)."""
    if _parent_driving(st):
        return "부모가 조종하는 중"
    if _moving_now(st):
        return "움직이는 중"
    if (st["call"].get("native") or {}).get("state") == "connected":
        return IMPACT_CALL_NOTE
    return None


def _motion_sec(a: dict) -> Optional[float]:
    """로봇 동작 하나가 몸을 움직이면 움직임이 끝날 무렵까지의 초(출발은 0), 아니면 None. 끝 보고가 없는 돌기·보기는 끝날 무렵.
    look('날 봐'): Android 가 (부른 쪽으로 최대 4초 돈 뒤) constraintBeWith 로 6초 몸을 돌리며 아이를 본다 → 작업 수명과 같게 본다."""
    kind = a.get("action")
    if kind == "turn":
        return TURN_MOTION_SEC
    if kind == "look":
        return LOOK_TURN_TASK_SEC if a.get("turn") is not None else LOOK_TASK_SEC
    return 0 if kind in MOTION_START_ACTIONS else None


def _later_motion(prev: Optional[str], at: datetime, now: datetime) -> datetime:
    """움직임 시각은 앞당기지 않는다 — 돌기·보기가 적어 둔 끝날 무렵을 뒤이은 도착·실패 보고가 덮어 직후 여유가 일찍 끝나지 않게.
    읽을 수 없거나 적을 수 있는 가장 먼 앞날(지금 + LOOK_TURN_TASK_SEC)보다 멀면(시계가 뒤로 감) 새 시각을 쓴다."""
    try:
        old = parse_iso(prev) if prev else None
    except (TypeError, ValueError):
        old = None
    if old and at < old <= now + timedelta(seconds=LOOK_TURN_TASK_SEC):
        return old
    return at


def _note_motion(c: Ctx, name: str, was_moving: bool) -> None:
    """이번 cmd 로 몸 움직임이 바뀌었으면 robot.motion_changed_at 을 적는다 — 출발·돌기·보기·멈춤(움직이던 중)·도착·실패 보고.
    돌기·보기는 끝 보고가 없어서 끝날 무렵(_motion_sec)을 적는다. rules.handle_impact 가 이 시각으로 직후 여유를 본다."""
    secs = [s for s in map(_motion_sec, c.robot) if s is not None]
    stopped = was_moving and any(a.get("action") == "stop" for a in c.robot)
    if not (secs or stopped or name in MOTION_REPORT_CMDS):
        return
    at = c.now + timedelta(seconds=max(secs, default=0))
    rb = c.st["robot"]
    rb["motion_changed_at"] = iso_exact(_later_motion(rb.get("motion_changed_at"), at, c.now))


@handler("impact_response")
def h_impact_response(c: Ctx, p: dict) -> None:
    s = c.st["safety"]
    ch = str(p.get("choice") or "no")
    if not s.get("safety_mode") and s.get("impact_stage") != 1:
        c.log("impact", f"때림 대답 무시 ({ch}): 묻고 있는 게 없어요")  # 두 번 누름 등
        return
    rules.impact_response(c.st, ch, c.now, c.events, c.robot)
    if ch == "upset_quest":
        c.resume_push = False  # "잠깐 쉬었다가 할까?" 바로 뒤에 바구니로 떠나지 않는다
    # safety_hold 가 내려가면 apply()가 _resume_after_safety 로 이어 간다


@handler("person_detected")
def h_person_detected(c: Ctx, p: dict) -> None:
    st = c.st
    present = bool(p.get("present", True))
    s = st["safety"]
    s["person_present"] = present
    if s.get("person_sensor") == "unknown":
        # 감지 결과가 온다 = 감지기가 있다 (시뮬레이터·장치, SPEC 16.3). 다만 Temi 화면이 알린 값(person_sensor cmd, 기기 사실)은
        # 덮지 않는다: 실기기는 감지가 켜지지 않아 "off"인데, 귀가를 시키려고 누른 시뮬레이터 「사람 감지」가 "on"으로 바꾸면
        # 리셋 뒤(사람 없음) 안전 단어가 다시 통째로 무시된다 (리뷰 뒤 보강). 이렇게 생긴 "on"은 리셋 때 잇지 않는다(seed.carry_over).
        s["person_sensor"] = "on"
        s["person_sensor_src"] = SENSOR_SRC_DETECT
    c.log("person", f"사람 감지: {present}")
    # 사람 감지는 안전 단어 조건(person_present·person_sensor)에만 쓴다 — 귀가 맞이는 현관문으로만 (2026-12-18 사용자 결정, h_door)


@handler("svc_camera_person")
def h_svc_camera_person(c: Ctx, p: dict) -> None:
    """카메라 사람 인식 결과가 바뀜 (SPEC 17, 서버 내부 전용). 상태만 바꾼다 — 앞에 아이가 있음(대화 지표, LLM 맥락
    `child_in_view`). 귀가 맞이는 시작하지 않는다: 귀가는 현관문으로만 (2026-12-18 사용자 결정, h_door). auto_greet 는 보지 않는다.
    안전 단어의 사람 조건(person_sensor)도 건드리지 않는다 (카메라는 앞만 본다 — 로봇 뒤의 아이를 '없음'으로 만들면 안 된다).
    payload 의 temi_connected 는 예전 귀가 맞이 조건이었고 지금은 쓰지 않는다."""
    st = c.st
    cam = st.setdefault("camera_person", {"present": False, "since": None, "faces": 0, "bodies": 0, "auto_greet": False, "preview": True})
    present = bool(p.get("present"))
    cam["present"] = present
    cam["since"] = iso(c.now) if present else None
    cam["faces"] = int(p.get("faces") or 0) if present else 0
    cam["bodies"] = int(p.get("bodies") or 0) if present else 0
    c.log("camera", f"카메라 사람 인식: {'있음' if present else '없음'}" + (f" (얼굴 {cam['faces']}·몸 {cam['bodies']})" if present else ""))


@handler("set_camera_person")
def h_set_camera_person(c: Ctx, p: dict) -> None:
    """카메라 사람 인식 설정 (SPEC 17): preview = Temi 화면 오른쪽 위 카메라 미리보기를 보일지. 둘 중 하나 이상.
    auto_greet 는 예전 클라이언트 호환용으로 받아 저장만 한다 — 카메라는 귀가 맞이를 시작하지 않는다 (2026-12-18, 귀가는 현관문으로만)."""
    _need_role(c, "set_camera_person", ("sim", "parent"))
    keys = [k for k in ("auto_greet", "preview") if k in p]
    if not keys or any(not isinstance(p[k], bool) for k in keys):
        raise ValueError("auto_greet·preview 는 true|false (하나 이상)")
    cam = c.st.setdefault("camera_person", {"present": False, "since": None, "faces": 0, "bodies": 0, "auto_greet": False, "preview": True})
    for k in keys:
        cam[k] = p[k]
    c.log("camera", " · ".join(f"{'자동 귀가 맞이(쓰지 않음, 귀가는 현관문)' if k == 'auto_greet' else '화면 미리보기'} {'켬' if p[k] else '끔'}"
                               for k in keys))


def _need_role(c: Ctx, name: str, roles: tuple) -> None:
    if c.role not in roles:
        raise ValueError(f"{name} 은(는) {'·'.join(roles)} 만 보낼 수 있어요")


@handler("person_sensor")
def h_person_sensor(c: Ctx, p: dict) -> None:
    """사람 감지기가 실제로 켜져 있는가 (Temi 화면이 브리지 person 이벤트의 detection 값으로 알린다, SPEC 16.3).
    "on"일 때만 안전 단어에 사람 감지 조건(TV 오작동 방지)을 건다 — 실기기는 감지가 켜지지 않아 "off"가 온다."""
    _need_role(c, "person_sensor", ("temi", "sim"))
    available = p.get("available")
    if not isinstance(available, bool):
        raise ValueError("available(true|false)이 필요해요")
    value = "on" if available else "off"
    s = c.st["safety"]
    s["person_sensor_src"] = SENSOR_SRC_DEVICE     # 기기가 알린 값 — 시뮬레이터 「사람 감지」가 덮지 않고, 리셋해도 이어 간다
    if s.get("person_sensor") != value:
        s["person_sensor"] = value
        c.log("person", f"사람 감지기: {'켜짐' if available else '꺼짐 — 안전 단어는 사람 감지 없이도 세요'}")


# ---------------------------------------------------------------- 라즈베리파이 UPS 배터리 (SPEC 22)
@handler("ups_reading")
def h_ups_reading(c: Ctx, p: dict) -> None:
    """Pi UPS 값 (POST /api/device/ups 또는 시뮬레이터 가짜 값, SPEC 22.2). 값을 확인해 pi_power 를 새로 만들고,
    배터리가 처음 낮아지면 부모에게 한 번 알린다(다시 충전되거나 넉넉해질 때까지). 말은 하지 않는다."""
    _need_role(c, "ups_reading", ("sim",))
    reading = ups.clean_reading(p)                     # 잘못된 값은 ValueError → HTTP 400
    pp = ups.updated(c.st.get("pi_power"), reading, iso(c.now))
    if ups.should_notify(pp):
        pp = {**pp, "low_notified": True}
        c.notify("warning", ups.NOTE_TITLE, ups.low_note(pp))
        c.log("ups", f"라즈베리파이 배터리 낮음 (약 {pp['percent']}%) → 부모 알림")
    c.st["pi_power"] = pp


def _ups_stale(c: Ctx) -> None:
    """10분 넘게 UPS 값이 없으면 status 만 stale — 값은 두고 화면이 "UPS 정보 없음"을 보인다 (SPEC 22.2)."""
    pp = ups.stale(c.st.get("pi_power"), c.now)
    if pp is not None:
        c.st["pi_power"] = pp
        c.log("ups", "UPS 값이 10분 넘게 오지 않음")


# ---------------------------------------------------------------- 충전하러 가기·Temi 배터리 (SPEC 23)
CHARGE_FREE_PHASES = ("idle", "quest_select", "done", "mission_clear", "parent_home")   # 바로 충전하러 가도 되는 단계 (23.2)
CHARGE_BY_SENDERS = ("parent", "sim")    # 「충전하러 보내기」 버튼 — 거절은 말 대신 400/ack 이유


def _charge_word(intent: str, res: dict, text: str) -> bool:
    """LLM 의 이 intent 가 충전하러 가라는 뜻인가: charge, 또는 '충전'이 든 말의 go·go_and_back home_base (SPEC 23.2 통일)."""
    if intent == "charge":
        return True
    to = intents.place_key(res.get("to")) or intents.find_place(text)[0]
    return to == battery.HOME_BASE and "충전" in (text or "")


def _call_talking(st: dict) -> bool:
    """부모와 연결돼 이야기하는 중 (모의·실제 통화)."""
    return st["call"].get("status") == "connected"


def _call_live(st: dict) -> bool:
    return st["overlay"] == "call" or st["call"].get("status") in ("ringing", "connected", "message")


def _charge_block_reason(st: dict) -> Optional[str]:
    """충전하러 가지도 미루지도 않는 상황 (SPEC 23.2): 안전 화면·긴급·안전 모드·통화·부모 원격 조종. 부모 앱에 보일 까닭 | None."""
    if st["safety"]["emergency"]["active"]:
        return "긴급 상황 중이라 지금은 충전하러 보낼 수 없어요"
    if rules.is_safety_overlay(st["overlay"]):
        return "안전 확인 중이라 지금은 충전하러 보낼 수 없어요"
    if st["safety"].get("safety_mode"):
        return "Temi 가 안전 모드(쉬는 중)라 지금은 충전하러 보낼 수 없어요"
    if _call_live(st):
        return "통화 중이라 지금은 충전하러 보낼 수 없어요"
    if st["robot"].get("remote_connected"):
        return "원격 조종 중이라 충전하러 보낼 수 없어요 — 원격 화면에서 홈베이스로 보내 주세요"
    return None


def _charge_busy(st: dict) -> bool:
    """지금 바로 떠나지 않고 미룰 때 (SPEC 23.2): 퀘스트 중·귀가 맞이·준비물 등 다른 단계, 다른 화면(거절·쉬는 시간), 게임,
    대답 대기(전화 제안·순서 제안), 서버가 보낸 이동(바구니 안내·앞장서 돌아가기). 아이가 시킨 이동·따라가기는 새 명령이 이어받는다."""
    rb = st["robot"]
    offer = st["dialog"].get("pending_offer") or {}
    server_move = (bool(rb.get("moving_to")) and not _child_moving(st)) or bool(rb.get("lead"))
    return (st["phase"] not in CHARGE_FREE_PHASES or st["overlay"] is not None or bool(st.get("game"))
            or offer.get("kind") == "call" or bool(st["refusal"].get("pending_suggestion")) or server_move)


def _charge_screen_free(st: dict) -> bool:
    """미뤄 둔 충전·자동 복귀를 지금 해도 되는가: 화면이 비었고(23.2 단계·오버레이·게임·대답 대기 없음) 어디로 가는 중도 아니다.
    따라가기(follow)는 '이동 중'으로 치지 않는다 — '멈춰' 전에는 서버에서 끝나지 않아, 막으면 배터리가 모자라도 홈베이스로 가지
    못하고 30분 뒤 버려진다. 아이의 새 충전 말이 따라가기를 이어받듯(_charge_busy) 충전하러 가는 이동이 이어받는다
    (2026-12-08 리뷰 반영, SPEC 23.2 '이동 없음'·23.5)."""
    rb = st["robot"]
    going = bool(rb.get("moving_to")) or (rb.get("task") or {}).get("kind") in CHILD_MOVE_KINDS
    return _charge_block_reason(st) is None and not _charge_busy(st) and not going


def _at_home_base(rb: dict) -> bool:
    return rb.get("location") == battery.HOME_BASE and not rb.get("moving_to") and not rb.get("left_spot")


def _charge_go(c: Ctx, by: str, line: str) -> None:
    """홈베이스로 (Temi 가 스스로 충전대에 붙는다, SPEC 23.1). 말로 시킨 이동(12.2)과 같은 길: task kind go — 따라가기·바라보기는
    새 이동이 이어받고, 도착하면 "충전 시작!". 이미 홈베이스에 있어도 다시 보낸다(충전대에 다시 붙게)."""
    rb = c.st["robot"]
    rb["charge_pending"] = None
    _send_goto(c, battery.HOME_BASE, own=True)
    _set_task(c, "go", battery.HOME_BASE, word=wording.place_word(battery.HOME_BASE), charge=True, by=by)
    c.log("charge", f"충전하러 홈베이스로 ({battery.BY_LABEL.get(by, by)})")
    _cmd_reply(c, line, tail=False)


def _charge_defer(c: Ctx, by: str, line: str) -> None:
    """바쁠 때: 화면이 비면 간다 (robot.charge_pending, 30분 지나면 버림). 대답은 화면(질문·퀘스트 안내)을 덮지 않는다."""
    c.st["robot"]["charge_pending"] = {"by": by, "at": iso(c.now)}
    c.log("charge", f"지금은 바빠서 충전하러 가기를 미룸 ({battery.BY_LABEL.get(by, by)})")
    _cmd_reply(c, line, tail=False)


def _charge_on_home_trip(c: Ctx, by: str) -> None:
    """홈베이스로 가는 중인 아이 이동을 충전하러 가는 이동으로 (SPEC 23.2). 그냥 가기(go)는 표시만 더하고, 갔다가 돌아오기·순찰이
    지금 홈베이스로 가는 중이면 돌아오기·남은 곳을 버리고 그냥 가기(go + charge)로 바꾼다 — 도착하면 "충전 시작!"이고 다시 떠나지
    않는다 (2026-12-08 리뷰 반영: 전에는 "충전하러 가는 중이야!"라고 하고 도착하면 돌아가거나 다음 곳으로 떠났다).
    Temi 는 이미 홈베이스로 가고 있으니 goto 는 다시 보내지 않는다. 서버가 보낸 이동(task 없음)은 그대로."""
    t = c.st["robot"].get("task")
    if not t or t.get("kind") not in CHILD_MOVE_KINDS or t.get("to") != battery.HOME_BASE or t.get("step") != "going":
        return
    if t["kind"] == "go":
        t.update(charge=True, by=t.get("by") or by)
        return
    _set_task(c, "go", battery.HOME_BASE, word=wording.place_word(battery.HOME_BASE), charge=True, by=by)
    c.log("charge", f"{'갔다가 돌아오기' if t['kind'] == 'go_and_back' else '순찰'}를 멈추고 홈베이스에서 충전하기로")


def _run_charge(c: Ctx, by: str) -> bool:
    """충전하러 가기 (SPEC 23.2) — 아이 말(by child)·LLM charge·「충전하러 보내기」(by parent|sim).
    안전 상황·통화·원격이면 가지도 미루지도 않는다(아이에겐 "지금은 여기 있을게.", 버튼은 400/ack 이유). 이미 충전 중이면 그대로,
    홈베이스로 가는 중이면 그 이동이 충전하러 가는 것, 바쁘면 미루고, 아니면 바로 간다."""
    st = c.st
    rb = st["robot"]
    sender = by in CHARGE_BY_SENDERS
    reason = _charge_block_reason(st)
    if reason:
        if sender:
            raise ValueError(reason)
        c.log("charge", f"충전하러 가기 거절: {reason}")
        _cmd_reply(c, wording.STAY_LINE, tail=False)
        return True
    if battery.charging_now(rb.get("battery"), c.now):
        if sender:
            raise ValueError("Temi 가 이미 충전 중이에요")
        rb["charge_pending"] = None
        c.log("charge", "이미 충전 중")
        _cmd_reply(c, battery.ALREADY_LINE, tail=False)
        return True
    if rb.get("moving_to") == battery.HOME_BASE:
        # 이미 홈베이스로 가는 중 — 다시 보내지 않는다(같은 곳 goTo 를 또 보내면 앞 이동의 취소가 실패로 보고될 수 있다)
        _charge_on_home_trip(c, by)
        rb["charge_pending"] = None
        c.log("charge", "이미 홈베이스로 가는 중")
        _cmd_reply(c, battery.GOING_LINE, tail=False)
        return True
    if _charge_busy(st):
        _charge_defer(c, by, battery.PENDING_LINE)
        return True
    _charge_go(c, by, battery.GO_LINE if by == "child" else battery.SENT_LINE)
    return True


def _charge_tick(c: Ctx) -> None:
    """미룬 충전 (SPEC 23.2): 30분 지나면 버리고, 화면이 비면 "이제 충전하러 갈게!" 하고 간다."""
    rb = c.st["robot"]
    pend = rb.get("charge_pending")
    if not pend:
        return
    if _secs_since(pend.get("at"), c.now) > battery.PENDING_MAX_SEC:
        rb["charge_pending"] = None
        c.log("charge", "30분 안에 화면이 비지 않아 충전하러 가기를 버림")
        return
    if _charge_screen_free(c.st):
        _charge_go(c, pend.get("by") or "child", battery.LATER_GO_LINE)


@handler("send_to_charge")
def h_send_to_charge(c: Ctx, p: dict) -> None:
    """부모 앱·시뮬레이터 「충전하러 보내기」 (SPEC 23.2): 말과 같은 규칙(바쁘면 미룸). 갈 수 없으면 400/ack 거절과 이유."""
    _need_role(c, "send_to_charge", CHARGE_BY_SENDERS)
    _run_charge(c, c.role)


@handler("battery")
def h_battery(c: Ctx, p: dict) -> None:
    """Temi 배터리 값 (Temi 화면 = 브리지 0.6 battery 이벤트, 시뮬레이터 가짜 값, SPEC 23.3). 값을 확인해 robot.battery 를
    새로 만들고, 충전이 시작됐으면 미룬 충전을 지우고, 배터리가 모자라면 스스로 충전하러 간다(23.5)."""
    _need_role(c, "battery", ("temi", "sim"))
    reading = battery.clean_reading(p)                  # 잘못된 값은 ValueError → HTTP 400 / ack 거절
    rb = c.st["robot"]
    old = rb.get("battery")
    new = battery.updated(old, reading, iso(c.now), battery.auto_level())
    rb["battery"] = new
    if not old or bool(old.get("charging")) != new["charging"]:
        c.log("battery", f"Temi 배터리 {new['level']}%" + (" · 충전 중" if new["charging"] else ""))
    if new["charging"] and rb.get("charge_pending"):
        rb["charge_pending"] = None
        c.log("charge", "충전이 시작돼서 미뤄 둔 충전하러 가기를 지움")
    _auto_charge(c)


def _auto_charge(c: Ctx) -> None:
    """배터리 부족이면 스스로 충전하러 (SPEC 23.5, env AUTO_CHARGE_LEVEL): 이번 고비에 한 번만 — 충전이 시작되거나 30% 이상(문턱이 30 이상이면
    문턱보다 높게, battery.rearm_level)이 되면 다시 판단한다(battery.updated). 홈베이스로 가는 중·홈베이스에 있으면 하지 않고, 안전·긴급·통화·원격 중이면 다음 값 때 다시 본다.
    화면이 비면 바로, 아니면 미루고 한 번만 알린다. 부모 알림도 한 번."""
    st = c.st
    rb = st["robot"]
    bat = rb["battery"]
    if not battery.auto_due(bat, battery.auto_level()):
        return
    if rb.get("moving_to") == battery.HOME_BASE or _at_home_base(rb):
        return
    reason = _charge_block_reason(st)
    if reason:
        c.log("charge", f"배터리 {bat['level']}% — {reason} (다음 값 때 다시)")
        return
    rb["battery"] = {**bat, "auto_at": iso(c.now)}
    c.notify("warning", battery.NOTE_TITLE, battery.low_note(bat["level"]))
    c.log("charge", f"배터리 {bat['level']}% → 스스로 충전하러 (부모 알림)")
    if _charge_screen_free(st):
        _charge_go(c, "auto", battery.AUTO_GO_LINE)
    else:
        _charge_defer(c, "auto", battery.AUTO_PENDING_LINE)


# ---------------------------------------------------------------- 방 공기·공기청정기 플러그 (SPEC 20)
AIR_FREE_PHASES = ("idle", "quest_select", "done", "mission_clear", "parent_home")   # 미뤄 둔 공기 이야기를 해도 되는 단계 (20.5)
PLUG_WANTS = ("on", "off", "state", "power", "confirm", "meter")
METER_WANTS = ("confirm", "meter")   # 신호 모드의 1번 전력: 2번을 바꾼 뒤 확인 · 60초 폴링 (SPEC 20.13)
PLUG_ERROR_KINDS = ("auth", "session", "unreachable", "other", "config")
PURIFIER_BY = ("auto", "parent", "child", "sim")
PURIFIER_BY_LABEL = {"auto": "자동", "parent": "부모 앱", "child": "아이 말", "sim": "시뮬레이터"}
AIR_SAID = {"intent": "purifier"}    # 방 공기·공기청정기 말 — 준비물 대답으로 읽지 않게 cmd 자리에 넘긴다


@handler("env_reading")
def h_env_reading(c: Ctx, p: dict) -> None:
    """방 공기 센서 값 (POST /api/device/env 또는 시뮬레이터 가짜 값, SPEC 20.2). 값을 확인해 room_air 를 새로 만들고
    규칙으로 공기청정기를 켜고 끈다(20.4). 잘못된 값은 ValueError → HTTP 400."""
    _need_role(c, "env_reading", ("sim",))
    reading = air.clean_reading(p)
    old = c.st.get("room_air")
    ra = air.updated(old, reading, iso(c.now), iso_exact(c.now))   # 나쁨 시각은 초 아래까지 (20.12)
    c.st["room_air"] = ra
    _air_reading_log(c, old, ra)
    _air_decide(c)
    _climate_reading(c, old, reading)     # 방 온습도 행동 (SPEC 20.15)


def _air_reading_log(c: Ctx, old: Optional[dict], ra: dict) -> None:
    """값을 상태 로그에 남기는 것은 첫 값·등급이 바뀐 때만 (몇 초마다 쌓여 귀가·퀘스트 기록이 밀려나지 않게).
    진단 기록 파일(events-*.jsonl, env_reading cmd)에는 등급·판단이 바뀔 때와 60초에 한 줄 남는다 (SPEC 20.12).
    나쁨이 이어진 정도는 횟수가 아니라 시간으로 적는다("나쁨 3분째") — 보내는 간격이 바뀌어도 뜻이 같게."""
    kind = air.reading_log_kind(old, ra, c.now)
    if kind is None:
        return
    ra["logged_grade"] = ra["grade"]
    if kind == "change":
        ra["grade_logged_at"] = iso(c.now)
    tail = air.bad_for_text(ra, c.now)
    c.log("air", f"방 공기 {ra['grade']} (초미세먼지 {ra['pm25']:g}, 미세먼지 {ra['pm10']:g})" + (f" · {tail}" if tail else ""))


def _air_decide(c: Ctx) -> None:
    """자동 판단 (SPEC 20.4·20.12): 나쁨 이상 연속 2번·10초 → 켜기(플러그가 없으면 말·부모 알림만), 자동으로 켠 것만 '좋음' 10분 → 끄기.
    실패 뒤 자동 재시도는 다음 값이 올 때, 마지막 시도에서 2분 뒤."""
    ra = c.st["room_air"]
    pur = ra["purifier"]
    want = air.auto_want(ra, c.now)
    if want == "on" and not air.ready(pur):
        _air_announce(c, air.LINE_NO_PURIFIER)
        if air.note_due(ra, c.now):          # 부모 알림은 말 미루기·버리기와 따로 30분에 1번 (화면이 바빠도 더 자주 알리지 않는다)
            ra["air_note_at"] = iso(c.now)
            c.notify("warning", air.NOTE_TITLE, air.no_purifier_note(ra, pur))
        return
    if want is None or not air.ready(pur) or air.retry_wait(pur, c.now):
        return
    _air_request(c, want, "auto")
    if want == "on":
        _air_announce(c, air.announce_line(True, _air_outdoor_grade(c)))


def _air_outdoor_grade(c: Ctx) -> Optional[str]:
    """믿을 만한(2시간 안) 바깥 미세먼지 등급, 모르면 None (SPEC 20.5 말 고르기)."""
    w = c.st.get("weather") or {}
    age = _weather_age(w, c.now)
    grade = (w.get("air") or {}).get("grade")
    return grade if age is not None and age <= wx.MAX_AGE_SEC and w.get("status") != "off" else None


def _air_request(c: Ctx, want: str, by: str) -> None:
    """플러그에 켜기·끄기를 보낸다 (main 이 plug.PlugService 로 보내고 svc_plug_result 로 돌아온다)."""
    pur = c.st["room_air"]["purifier"]
    pur.update(pending=want, pending_by=by, last_try_at=iso(c.now))
    c.ask_svc("plug", "svc_plug_result", ctx={"want": want, "by": by})
    c.log("air", f"공기청정기 {'켜기' if want == 'on' else '끄기'} 요청 ({PURIFIER_BY_LABEL[by]})")


def _air_screen_free(st: dict) -> bool:
    """공기 이야기를 지금 해도 되는 화면 (SPEC 20.5): 대기·고르기·끝난 뒤이고 다른 화면·게임·이동·대답 대기·안전 상황·통화가 없다."""
    d = st["dialog"]
    return (st["phase"] in AIR_FREE_PHASES and st["overlay"] is None and not st.get("game") and not _moving_now(st)
            and not d.get("pending_offer") and not d.get("thinking") and not st["refusal"].get("pending_suggestion")
            and not _robot_held(st) and st["call"].get("status") not in ("ringing", "connected", "message"))


def _air_say(c: Ctx, line: str) -> None:
    ra = c.st["room_air"]
    ra["announce_at"] = ra["window_asked_at"] = iso(c.now)
    c.say(line, choices=_keep_choices(c.st), listen=True)
    c.log("air", "방 공기 이야기")


def _air_announce(c: Ctx, line: str) -> bool:
    """공기 이야기 (30분에 1번까지). 화면이 바쁘면 pending_line 에 두었다가 화면이 비면 말한다. 새로 만들었으면 True."""
    ra = c.st["room_air"]
    if not air.announce_due(ra, c.now):
        return False
    if _air_screen_free(c.st):
        _air_say(c, line)
    else:
        ra["pending_line"] = {"text": line, "at": iso(c.now)}
        c.log("air", "화면이 바빠서 공기 이야기를 미룸")
    return True


def _air_tick(c: Ctx) -> None:
    """5분 넘게 값이 없으면 stale(자동 판단 멈춤, 플러그는 그대로), 답이 사라진 플러그 기다림 풀기, 미룬 말 하기·버리기."""
    s = air.stale(c.st.get("room_air"), c.now)
    if s is not None:
        c.st["room_air"] = s
        c.log("air", "방 공기 센서 값이 5분 넘게 안 옴 — 자동 판단 멈춤")
    ra = c.st["room_air"]
    pur = ra["purifier"]
    if air.pending_stale(pur, c.now):
        c.log("air", f"공기청정기 플러그 답이 없어 기다림을 풀었어요 ({pur['pending']})")
        pur.update(pending=None, pending_by=None)
    pl = ra.get("pending_line")
    if not pl:
        return
    if air.secs_since(pl.get("at"), c.now) > air.PENDING_LINE_MAX_SEC:
        ra["pending_line"] = None
        c.log("air", "미뤄 둔 공기 이야기를 10분 안에 못 해서 버림")
    elif _air_screen_free(c.st):
        ra["pending_line"] = None
        line = air.deferred_line(ra, _air_outdoor_grade(c))   # 미룬 사이 공기가 좋아졌거나 플러그가 실패했으면 그대로 말하지 않는다
        if line is None:
            c.log("air", "상황이 바뀌어서 미뤄 둔 공기 이야기를 버림")
        else:
            _air_say(c, line)


@handler("svc_plug_result")
def h_svc_plug_result(c: Ctx, p: dict) -> None:
    """플러그 결과 (SPEC 20.6): want on|off(켜고 끄기) · state(60초 폴링·mock 바꾼 뒤) · power(켠 뒤 5초 소비 전력).
    신호 모드(20.13): on|off·state 는 2번 플러그, confirm(2번을 바꾸고 20초 뒤)·meter(60초 폴링)는 1번 전력.
    meter_fixed: 1번이 꺼져 있어서 서버가 켰다."""
    want = p.get("want")
    if want not in PLUG_WANTS:
        raise ValueError(f"svc_plug_result 의 want 는 {'|'.join(PLUG_WANTS)} 중 하나")
    pur = c.st["room_air"]["purifier"]
    if isinstance(p.get("mock"), dict):
        pur["mock"] = _plug_mock_view(p["mock"])
    if p.get("meter_fixed") is True:
        _air_meter_fixed(c)
    if want == "power":
        return _air_power(c, p)
    if want in METER_WANTS:
        return _air_meter(c, p, want)
    if want == pur.get("pending"):
        pur.update(pending=None, pending_by=None)
    if p.get("ok") is True:
        _air_plug_ok(c, p, want)
    else:
        _air_plug_failed(c, p, want)


def _plug_mock_view(m: dict) -> dict:
    """상태 purifier.mock: 실패·전력, 신호 모드(20.13)면 루틴(ok|broken)도 — 보통 모드는 예전 모양 그대로."""
    view = {"fail": m.get("fail"), "power_w": m.get("power_w")}
    return {**view, "routine": m["routine"]} if m.get("routine") in air.MOCK_ROUTINES else view


def _air_plug_ok(c: Ctx, p: dict, want: str) -> None:
    ra = c.st["room_air"]
    pur = ra["purifier"]
    pur.update(error=None, error_kind=None)
    state = "on" if p.get("on") is True else "off"
    if want == "state":
        if pur.get("pending") or pur.get("state") == state:
            return                       # 켜고 끄는 중이면 그 결과가 맞춘다
        c.log("air", f"공기청정기 실제 상태에 맞춤: {'켜짐' if state == 'on' else '꺼짐'} (플러그 버튼·Tapo 앱)")
        # 켜져 있던 것이 꺼졌다 = 누가 플러그 버튼·Tapo 앱으로 껐다. 처음 읽은 꺼짐(unknown→off)은 멈추지 않는다(서버 켤 때마다 막히지 않게)
        _air_state_changed(c, state, by_person=pur.get("state") == "on")
        pur.update(state=state, by=None, since=iso(c.now), **_air_switch_reset(pur, requested=False))
        return
    by = p.get("by") if p.get("by") in PURIFIER_BY else None
    changed = pur.get("state") != state
    _air_state_changed(c, state, by_person=by in ("parent", "child", "sim"))
    # 켜고 끌 때마다 소비 전력을 지운다 — 켰으면 main 이 몇 초 뒤 다시 읽는다 (no_power 알림은 한 번만, 다시 켤 때까지)
    pur.update(state=state, by=by, since=iso(c.now) if changed else pur.get("since"), **_air_switch_reset(pur, requested=True))
    c.log("air", f"공기청정기 {'켜짐' if state == 'on' else '꺼짐'} ({PURIFIER_BY_LABEL.get(by or '', '?')})")
    if changed and state == "on" and by == "auto":
        c.notify("info", air.NOTE_TITLE, air.on_note(ra))


def _air_switch_reset(pur: dict, requested: bool) -> dict:
    """켜고 끈 뒤(requested) 또는 바깥에서 바뀐 것을 맞춘 뒤 고칠 값. 보통 모드: 소비 전력·대기 경고를 지운다(켰으면 main 이 다시 읽는다).
    신호 모드(20.13): 1번 전력(power_w)은 사실 값이라 둔다. 켜고 끈 것이면 확인을 기다리고(running 은 모름), 바깥에서 바뀐 것이면
    확인할 요청이 없다(같은 폴링의 1번 전력이 running 을 채운다)."""
    if not air.signal_mode(pur):
        return {"power_w": None, "warning": None}
    if requested:
        return {"warning": None, "confirm": air.CONFIRM_WAITING, "running": None}
    return {"warning": None, "confirm": None}


def _air_state_changed(c: Ctx, state: str, by_person: bool) -> None:
    """켜짐: 자동 켜기 멈춤을 푼다. 꺼짐: 미뤄 둔 "켤게" 말을 버리고, 사람이 끈 것이면 방 공기가 나쁜 동안 자동으로 다시 켜지
    않는다(auto_hold — 나쁘지 않은 값이 마지막 나쁨 값에서 10초 넘게 이어지면 room_air.updated 가 푼다, 20.12). SPEC 20.4 는 사람이 켠 것만 지키고 사람이 끈 것은 말이 없다 —
    부모 앱 끄기 버튼이 30초 뒤 다음 값에 뒤집히지 않게 더했다(팀 확정 전 보완)."""
    ra = c.st["room_air"]
    pur = ra["purifier"]
    if state == "on":
        pur["auto_hold"] = None
        return
    if ra.get("pending_line"):
        ra["pending_line"] = None
        c.log("air", "공기청정기가 꺼져서 미뤄 둔 공기 이야기를 버림")
    if by_person and not pur.get("auto_hold"):
        pur["auto_hold"] = iso(c.now)
        c.log("air", "사람이 꺼서 방 공기가 나쁜 동안은 자동으로 다시 켜지 않음")


def _air_plug_failed(c: Ctx, p: dict, want: str) -> None:
    """플러그 실패: 상태는 그대로 두고 error 를 적는다. 새 오류일 때만 부모 알림(같은 오류가 이어지면 다시 알리지 않는다)."""
    pur = c.st["room_air"]["purifier"]
    kind = _plug_error_kind(p)
    err = str(p.get("error") or air.PLUG_FAIL_NOTE)[:160]
    fresh = pur.get("error_kind") != kind or not pur.get("error")
    pur.update(error=err, error_kind=kind)
    c.log("air", f"공기청정기 플러그 실패 ({want}, {kind})")
    if fresh and kind != "config":
        c.notify("warning", air.PLUG_TITLE, err if kind == "auth" else air.PLUG_FAIL_NOTE)


def _plug_error_kind(p: dict) -> str:
    return p.get("error_kind") if p.get("error_kind") in PLUG_ERROR_KINDS else "other"


def _plug_min_w(p: dict) -> float:
    return p.get("min_w") if isinstance(p.get("min_w"), (int, float)) else air.DEFAULT_MIN_W


def _air_power(c: Ctx, p: dict) -> None:
    """켠 뒤 소비 전력 (SPEC 20.6): PURIFIER_MIN_W 보다 작으면 warning no_power + 부모 알림 한 번 (다시 켤 때까지)."""
    pur = c.st["room_air"]["purifier"]
    w = p.get("power_w")
    if p.get("ok") is not True or air.power_value(w) is None:
        c.log("air", "공기청정기 소비 전력을 못 읽음")
        return
    pur["power_w"] = air.power_value(w)
    min_w = _plug_min_w(p)
    if pur.get("state") != "on":
        return
    if w >= min_w:
        pur["warning"] = None
    elif pur.get("warning") != "no_power":
        pur["warning"] = "no_power"
        c.notify("warning", air.PLUG_TITLE, air.NO_POWER_NOTE)
        c.log("air", f"공기청정기 소비 전력 {w:g} W — 대기 상태일 수 있음")


# ---- 신호 플러그 모드: 1번(공기청정기 전원) 전력으로 정말 도는지 (SPEC 20.13) ----
def _air_meter(c: Ctx, p: dict, want: str) -> None:
    """1번 소비 전력: running = PURIFIER_MIN_W 이상. confirm(2번을 바꾼 뒤)은 결과를 정하고 어긋나면 부모 알림 한 번,
    meter(60초 폴링)는 값을 고치고, 공기청정기가 전원을 잃었으면 2번을 꺼서 맞추고(_air_power_lost), 확인 실패를 다시 본다
    (_air_late_verdict — 늦게 맞으면 ok 로 풀 뿐 알리지 않는다, 확인 때 못 읽었으면 지금 값으로 정한다, 20.14)."""
    if p.get("ok") is not True:
        return _air_meter_failed(c, p, want)
    w = air.power_value(p.get("power_w"))
    if w is None:
        c.log("air", "공기청정기 소비 전력을 못 읽음 (1번)")
        return
    pur = c.st["room_air"]["purifier"]
    is_running = w >= _plug_min_w(p)
    pur.update(power_w=w, running=is_running, meter_error=None)
    if want == "confirm":
        return _air_confirm(c, p.get("expect"), is_running, w)
    if not _air_power_lost(c, p, is_running):
        _air_late_verdict(c, is_running, w)


def _air_power_lost(c: Ctx, p: dict, is_running: bool) -> bool:
    """60초 폴링 (20.14): 2번은 켜져 있는데(state on) 공기청정기가 전원을 잃어 멈췄다 — 이 폴링이 1번을 다시 켰거나(meter_fixed)
    서버가 켜진 뒤 처음 읽은 2번이 켜져 있었는데 돌지 않는다(first_read, 정전 뒤). 무풍큐브는 전원이 돌아와도 저절로 켜지지 않고,
    2번이 이미 켜져 있으면 다음 켜기 요청이 2번을 바꾸지 못해 루틴이 돌지 않는다. 그래서 2번을 꺼서 상태를 사실에 맞춘다
    (자동 — 사람이 끈 것이 아니라 auto_hold 없음, 방 공기가 나쁘면 다음 값에서 다시 켠다) + 부모 알림 한 번. 맞췄으면 True.
    리모컨으로 멈춘 것(1번 전원은 그대로)은 20.13 그대로 둔다."""
    pur = c.st["room_air"]["purifier"]
    fixed = p.get("meter_fixed") is True
    lost = fixed or p.get("first_read") is True
    if not lost or is_running or pur.get("state") != "on" or pur.get("pending") \
            or pur.get("confirm") == air.CONFIRM_WAITING:
        return False
    c.log("air", "공기청정기가 전원을 잃어 멈춤 — 2번을 꺼서 '꺼짐'으로 맞춤")
    _air_request(c, "off", "auto")
    c.notify("warning", air.PLUG_TITLE, air.power_lost_note(fixed))
    return True


def _air_late_verdict(c: Ctx, is_running: bool, w: float) -> None:
    """60초 폴링이 확인 실패를 다시 본다. 이제 맞으면 ok 로 풀 뿐 알리지 않는다(20.13). 확인 때 1번을 못 읽었으면(error) 지금 읽은
    값으로 결과를 정하고, 어긋나면 그때 못 한 알림을 한 번 보낸다 — 'error' 로 남아 부모 카드에 '1번 응답 없음'만 보이지 않게(20.14)."""
    pur = c.st["room_air"]["purifier"]
    conf, state = pur.get("confirm"), pur.get("state")
    if conf not in air.CONFIRM_FAILS or state not in ("on", "off"):
        return
    verdict = air.confirm_verdict(state, is_running)
    if verdict == air.CONFIRM_OK:
        pur["confirm"] = air.CONFIRM_OK
        c.log("air", f"공기청정기가 이제 {'도는' if is_running else '멈춘'} 것을 확인 ({w:g} W, 1번 폴링)")
        return
    if conf != air.CONFIRM_ERROR:
        return                                 # no_power·still_on 은 그대로 (알림은 이미 한 번 보냈다)
    pur["confirm"] = verdict
    c.log("air", f"공기청정기 {'켜짐' if state == 'on' else '꺼짐'} 확인을 1번 폴링으로 마침: {w:g} W — 스마트싱스 루틴 확인 필요")
    if not pur.get("pending"):                 # 이미 바꾸는 중이면 지난 요청 일은 알리지 않는다
        c.notify("warning", air.PLUG_TITLE, air.CONFIRM_NOTES[verdict])


def _air_confirm(c: Ctx, expect: Any, is_running: bool, w: float) -> None:
    """2번을 켜고 끈 뒤의 확인. 기다리던 확인이고 지금 상태와 같을 때만 결과를 정한다(그사이 바깥에서 바뀌었으면 전력 값만).
    어긋나면 부모 알림 — 확인은 켜고 끌 때마다 한 번뿐이라 알림도 한 번. 다시 켜 보지는 않는다."""
    pur = c.st["room_air"]["purifier"]
    if pur.get("confirm") != air.CONFIRM_WAITING or expect != pur.get("state"):
        c.log("air", f"공기청정기 확인이 지금 상태와 맞지 않아 전력 값만 고침 ({w:g} W)")
        return
    verdict = air.confirm_verdict(expect, is_running)
    pur["confirm"] = verdict
    what = "켜짐" if expect == "on" else "꺼짐"
    if verdict == air.CONFIRM_OK:
        c.log("air", f"공기청정기 {what} 확인 ({w:g} W)")
        return
    c.log("air", f"공기청정기 {what} 확인 실패: {w:g} W — 스마트싱스 루틴 확인 필요")
    if not pur.get("pending"):                 # 이미 반대로 바꾸는 중이면 지난 요청 일은 알리지 않는다
        c.notify("warning", air.PLUG_TITLE, air.CONFIRM_NOTES[verdict])


def _air_meter_failed(c: Ctx, p: dict, want: str) -> None:
    """1번을 못 읽음. 계정 오류·설정 안 됨은 보통 실패와 같이(두 플러그가 같은 계정 — 막힘, 부모 알림 한 번).
    그 밖(응답 없음 등)은 running 을 모름으로, 확인 기다리던 것은 error 로(계정 오류여도 — '확인하는 중'으로 남지 않게).
    부모 알림은 새 오류일 때만(폴링마다 되풀이하지 않는다)."""
    kind = _plug_error_kind(p)
    pur = c.st["room_air"]["purifier"]
    if want == "confirm" and pur.get("confirm") == air.CONFIRM_WAITING:
        pur["confirm"] = air.CONFIRM_ERROR
    if kind in air.NOT_READY_KINDS:
        return _air_plug_failed(c, p, want)
    fresh = pur.get("meter_error") != kind
    pur.update(running=None, power_w=None, meter_error=kind)
    c.log("air", f"공기청정기 전력 확인 플러그(1번) 실패 ({want}, {kind})")
    if fresh:
        c.notify("warning", air.PLUG_TITLE, air.METER_FAIL_NOTE)


def _air_meter_fixed(c: Ctx) -> None:
    """1번이 꺼져 있어서 서버가 켰다 (폴링 또는 켜기 전, 한 번에 한 번). 공기청정기는 전원이 돌아와도 저절로 켜지지 않는다."""
    c.st["room_air"]["purifier"]["meter_off_fixed_at"] = iso(c.now)
    c.log("air", "공기청정기 전원 플러그(1번)가 꺼져 있어서 다시 켬 — 공기청정기는 저절로 켜지지 않아요")


@handler("purifier_set")
def h_purifier_set(c: Ctx, p: dict) -> None:
    """부모 앱(by parent)·시뮬레이터(by sim)의 공기청정기 켜기·끄기 버튼 (SPEC 20.7). 연결이 안 됐으면 400."""
    _need_role(c, "purifier_set", ("parent", "sim"))
    on = p.get("on")
    if not isinstance(on, bool):
        raise ValueError("on(true|false)이 필요해요")
    pur = c.st["room_air"]["purifier"]
    if not air.ready(pur):
        raise ValueError(pur.get("error") or "공기청정기 플러그가 연결돼 있지 않아요 (PLUG_PROVIDER=off)")
    want = "on" if on else "off"
    if pur.get("pending") == want:
        c.log("air", f"공기청정기 {'켜기' if on else '끄기'}는 이미 보냈어요")
        return
    _air_request(c, want, c.role)


@handler("set_plug_mock")
def h_set_plug_mock(c: Ctx, p: dict) -> None:
    """시뮬레이터: mock 플러그 응답 실패·계정 오류·공기청정기 대기(0 W) (SPEC 20.6), 신호 모드면 스마트싱스 루틴 고장(routine
    ok|broken, 20.13). 바꾼 뒤 상태를 다시 읽는다."""
    _need_role(c, "set_plug_mock", ("sim",))
    pur = c.st["room_air"]["purifier"]
    if pur.get("provider") != "mock":
        raise ValueError("mock 플러그가 아니에요 (PLUG_PROVIDER=mock 일 때만)")
    fail, w, routine = p.get("fail"), p.get("power_w"), p.get("routine")
    if fail is not None and fail not in air.MOCK_FAILS:
        raise ValueError(f"fail 은 {'|'.join(air.MOCK_FAILS)} 중 하나")
    if w is not None and (not finite_number(w) or not 0 <= w <= air.MOCK_POWER_MAX_W):
        raise ValueError(f"power_w 는 0~{air.MOCK_POWER_MAX_W:g} 사이 숫자여야 해요")
    if routine is not None and (routine not in air.MOCK_ROUTINES or not air.signal_mode(pur)):
        raise ValueError(f"routine 은 신호 플러그 모드(PLUG_SIGNAL_IP)에서 {'|'.join(air.MOCK_ROUTINES)} 중 하나")
    if fail is None and w is None and routine is None:
        raise ValueError("fail 이나 power_w(신호 모드면 routine) 가 필요해요")
    c.ask_svc("plug_mock", "svc_plug_result", ctx={"fail": fail, "power_w": w, "routine": routine})
    tail = f" · 루틴 {routine}" if routine else ""
    c.log("air", f"mock 플러그: 실패 {fail or '그대로'} · 전력 {'그대로' if w is None else f'{w:g} W'}{tail}")


# ---- 아이 말 (SPEC 20.5) ----
def _air_said(text: str) -> bool:
    """방 공기·공기청정기 말인가 (준비물 대답으로 읽지 않게)."""
    return air_intents.room_air_question(text) or air_intents.purifier_question(text) \
        or air_intents.purifier_command(text) is not None or clim.question(text) is not None


def _air_rule(c: Ctx, text: str) -> bool:
    """방 공기 질문·공기청정기 질문·명령 — 날씨 규칙과 같은 자리 (SPEC 20.5). 처리했으면 True."""
    ra = c.st["room_air"]
    if air_intents.room_air_question(text):
        c.log("air", "방 공기 질문")
        _chat_say(c, air.room_line(ra))
        return True
    if air_intents.purifier_question(text):
        c.log("air", "공기청정기 상태 질문")
        _chat_say(c, air.purifier_line(ra["purifier"]))
        return True
    on = air_intents.purifier_command(text)
    if on is None:
        return False
    _purifier_by_child(c, on)
    return True


def _purifier_by_child(c: Ctx, on: Optional[bool]) -> None:
    """아이의 공기청정기 켜기·끄기 (규칙·LLM 같은 규칙). on=None 은 상태 묻기. 연결이 안 되면 말하고 부모 알림(10분에 한 번)."""
    ra = c.st["room_air"]
    pur = ra["purifier"]
    if on is None:
        return _chat_say(c, air.purifier_line(pur))
    want = "on" if on else "off"
    if not air.ready(pur):
        _chat_say(c, air.NOT_CONNECTED_LINE)
        return _air_child_notice(c, on)
    if on and not pur.get("pending") and air.not_running(pur):
        # 신호 모드: 켜라고 해 뒀는데(2번 켜짐) 안 돈다 — "이미 켜져 있어"라고 하지 않는다. 2번은 이미 켜져 있어 다시 보내도
        # 루틴이 돌지 않으니 부모에게 알린다(10분에 한 번, 20.14)
        c.log("air", "아이가 켜 달라고 했지만 켜라고 해 둔 공기청정기가 안 돎 — 부모에게 알림")
        _chat_say(c, air.CHILD_NOT_RUNNING_LINE)
        return _air_child_notice(c, on, stopped=True)
    if pur.get("pending") == want or (not pur.get("pending") and pur.get("state") == want):
        return _chat_say(c, air.ALREADY_ON_LINE if on else air.ALREADY_OFF_LINE)
    if not on and air.known(ra) and air.is_bad(ra.get("grade")):
        c.log("air", "아이가 끄자고 했지만 방 공기가 나빠서 켜 둠")
        return _chat_say(c, air.CHILD_KEEP_LINE)
    _air_request(c, want, "child")
    _chat_say(c, air.CHILD_ON_LINE if on else air.CHILD_OFF_LINE)


def _air_child_notice(c: Ctx, on: bool, stopped: bool = False) -> None:
    """아이가 공기청정기를 찾았다는 부모 알림 (10분에 한 번). stopped: 연결은 됐는데 켜라고 해 둔 것이 안 돈다(20.14)."""
    pur = c.st["room_air"]["purifier"]
    if air.secs_since(pur.get("notice_at"), c.now) < air.NOTICE_EVERY_SEC:
        return
    pur["notice_at"] = iso(c.now)
    who = wording.subject((c.st.get("child") or {}).get("name") or "아이")
    c.notify("warning", air.PLUG_TITLE, air.child_stopped_note(who) if stopped else air.child_ask_note(who, on))


def _window_reply(c: Ctx, text: str) -> bool:
    """"창문 닫아 줄래?" 뒤 3분 안의 "닫았어" (SPEC 20.5). 대답했으면 True."""
    ra = c.st["room_air"]
    if not air.window_reply_due(ra, c.now) or not air_intents.window_closed(text):
        return False
    ra["window_asked_at"] = None
    c.log("air", "아이가 창문을 닫았다고 함")
    _chat_say(c, air.WINDOW_THANKS_LINE)
    return True


# ---- 방 온습도 행동 (SPEC 20.15, 2026-12-18 사용자 결정 — 팀 확정 전 반영안) ----
def _climate_reading(c: Ctx, old: Optional[dict], reading: dict) -> None:
    """env_reading 마다: 온습도 조건(건조·눅눅·더움·추움)이 시작된 시각·연속 횟수를 새로 적고, 60초 넘게 이어진 것이 있으면
    말한다(화면이 바쁘면 방 공기 이야기처럼 미룬다). 판단은 규칙(climate.py), LLM 은 쓰지 않는다."""
    ra = c.st["room_air"]
    lim = clim.limits()
    ra["climate"] = clim.updated((old or {}).get("climate"), (old or {}).get("updated_at"), reading, c.now, iso_exact(c.now), lim)
    _climate_decide(c, lim)


def _climate_outdoor_ok(c: Ctx) -> bool:
    """창문을 열자고 해도 되는 바깥 공기 — 방 공기 창문 안내와 같은 바깥 등급(_air_outdoor_grade)이 좋음·보통. 모르면 아니다."""
    grade = _air_outdoor_grade(c)
    return grade is not None and not air.is_bad(grade)


def _climate_screen_free(c: Ctx) -> bool:
    """온습도 이야기를 지금 해도 되나 — 방 공기 이야기와 같은 화면 조건(20.5: 고르기·끝난 뒤, 다른 화면·안전 상황·통화·대답 대기
    없음) + 아이가 집에 있다(대기 idle 은 아니다 — 물 마시자·겉옷 입자는 아이에게 하는 말) + 이번 처리에 다른 말이 없고
    방 공기 이야기 바로 뒤(10초)가 아니다(말이 겹치지 않게)."""
    ra = c.st["room_air"]
    return (c.st["phase"] != "idle" and _air_screen_free(c.st) and not any(e.get("kind") == "say" for e in c.events)
            and clim.secs_since(ra.get("announce_at"), c.now) >= clim.AFTER_AIR_SEC)


def _climate_decide(c: Ctx, lim: clim.Limits) -> None:
    """부모 알림(건조·더움·추움 — 종류마다 1시간에 한 번, 말과 따로)과 Temi 말(종류마다 1시간에 한 번, 화면이 바쁘면 미룸)."""
    st = c.st
    ra = st["room_air"]
    cl = ra["climate"]
    if not st["safety"]["emergency"]["active"] and ra.get("status") == "ok":     # 긴급 중에는 부모 앱에 남기지 않는다 (SPEC 4.8)
        for k in clim.KINDS:
            body = clim.note(k, ra) if clim.held(cl, k, c.now, ra.get("device_id")) and clim.note_due(cl, k, c.now, lim) else None
            if body:
                cl["note_at"] = {**cl["note_at"], k: iso(c.now)}
                c.notify("info", clim.NOTE_TITLE, body)
    kinds = clim.due(cl, ra, c.now, lim, _climate_outdoor_ok(c))     # 미뤄 둔 종류·버린 지 1시간 안인 종류는 빠진다
    if not kinds:
        return
    if _climate_screen_free(c):
        _climate_say(c, kinds)
        return
    prev = (cl.get("pending") or {}).get("kinds") or []
    cl["pending"] = {"kinds": [k for k in clim.KINDS if k in kinds or k in prev], "at": iso(c.now)}
    why = "아이가 아직 집에 없어서" if st["phase"] == "idle" else "화면이 바빠서"
    c.log("air", f"{why} 온습도 이야기를 미룸 ({'·'.join(kinds)})")


def _climate_say(c: Ctx, kinds: list) -> None:
    cl = c.st["room_air"]["climate"]
    cl["said_at"] = {**cl["said_at"], **{k: iso(c.now) for k in kinds}}
    cl["pending"] = None
    c.say(clim.line(kinds), choices=_keep_choices(c.st), listen=True)
    c.log("air", f"온습도 이야기 ({'·'.join(kinds)})")


def _climate_tick(c: Ctx) -> None:
    """미룬 온습도 이야기: 10분 지나면 버리고(1시간 동안 다시 미루지 않는다), 화면이 비면 지금 값으로 다시 골라 말한다(더는 맞지 않으면
    버린다). 아이가 아직 집에 없으면(대기) 그대로 두고 10분은 아이가 온 때부터 센다 — 버리고 다시 미루기를 되풀이해 기록을 채우지 않게."""
    ra = c.st["room_air"]
    cl = ra.get("climate") or {}
    pend = cl.get("pending")
    if not pend:
        return
    if c.st["phase"] == "idle":
        return
    waited = min(clim.secs_since(at, c.now) for at in (pend.get("at"), c.st["safety"].get("arrived_at")))
    if waited > clim.PENDING_MAX_SEC:
        ra["climate"] = clim.dropped(cl, iso(c.now))
        c.log("air", "미뤄 둔 온습도 이야기를 10분 안에 못 해서 버림")
        return
    if not _climate_screen_free(c):
        return
    kinds = clim.still(pend.get("kinds") or [], ra, cl, _climate_outdoor_ok(c), c.now)
    if not kinds:
        cl["pending"] = None
        c.log("air", "상황이 바뀌어서 미뤄 둔 온습도 이야기를 버림")
        return
    _climate_say(c, kinds)


@handler("wake_heard")
def h_wake_heard(c: Ctx, p: dict) -> None:
    """"헤이 테미"가 들린 방향(도) (Android WakeupWordListener → 화면 → 서버, SPEC 16.4 — 실험, 방향 값의 기준·부호는 실기기 미확인).
    '날 봐'가 LOOK_WAKE_FRESH_SEC 안이면 그쪽으로 돈다 (_look_turn)."""
    _need_role(c, "wake_heard", ("temi", "sim"))
    raw = p.get("direction")
    if not finite_number(raw):
        raise ValueError("direction(도, 숫자)이 필요해요")
    direction = int(round(raw)) % 360
    c.st["robot"]["wake"] = {"direction": direction, "at": iso(c.now)}
    c.log("robot", f"깨움 말이 들린 방향: {direction}도")


def _look_line(c: Ctx, known: bool) -> str:
    """'날 봐' 대답 (SPEC 16.4). 부른 방향을 모르면 "'헤이 테미, 날 봐' 하고 불러 줘"라고 알려 주되, 그 긴 안내는
    LOOK_HINT_AGAIN_SEC 에 한 번만 — 노트북 화면·이어 듣기처럼 방향을 알 길이 없을 때 매번 되풀이하지 않는다 (리뷰 뒤 보강)."""
    if known:
        return wording.LOOK_KNOWN_LINE
    d = c.st["dialog"]
    if d.get("look_hint_at") and 0 <= _secs_since(d["look_hint_at"], c.now) < LOOK_HINT_AGAIN_SEC:
        return wording.LOOK_KNOWN_LINE
    d["look_hint_at"] = iso(c.now)
    return wording.LOOK_UNKNOWN_LINE


def _look_dir_sign() -> int:
    """env LOOK_DIR_SIGN (기본 1): Temi 가 주는 방향 값이 서버 각도(+가 오른쪽)와 반대면 -1 (SPEC 16.4)."""
    return -1 if (os.getenv("LOOK_DIR_SIGN") or "1").strip() == "-1" else 1


def _look_turn(c: Ctx) -> tuple[bool, Optional[int]]:
    """'날 봐'가 돌 각도 (SPEC 16.4): (부른 방향을 아는가, 돌 각도 또는 None).
    robot.wake 가 LOOK_WAKE_FRESH_SEC 안이면 deg = 부호 × (direction ≤ 180 ? direction : direction − 360), |deg| ≥ 20 일 때만 돈다.
    한 번 쓴 방향으로 또 돌지 않는다(이미 그쪽을 본다)."""
    w = c.st["robot"].get("wake")
    if not w:
        return False, None
    age = _secs_since(w.get("at"), c.now)
    if not (-1 <= age <= LOOK_WAKE_FRESH_SEC):
        return False, None
    if w.get("used"):
        return True, None
    w["used"] = True
    try:
        d = int(w.get("direction") or 0) % 360
    except (TypeError, ValueError):
        return False, None
    deg = _look_dir_sign() * (d if d <= 180 else d - 360)
    return True, (deg if abs(deg) >= LOOK_TURN_MIN_DEG else None)


@handler("end_emergency")
def h_end_emergency(c: Ctx, p: dict) -> None:
    rules.end_emergency(c.st, c.now, c.events)


@handler("camera_flags")
def h_camera_flags(c: Ctx, p: dict) -> None:
    cam = c.st["camera"]
    for k in ("occluded_front", "occluded_side"):
        if k in p:
            cam[k] = bool(p[k])
    if "floor_toy_ids" in p:
        cam["floor_toy_ids"] = [t for t in (p.get("floor_toy_ids") or []) if toy_by_id(c.st, t)]
    c.log("camera", f"카메라 플래그: {cam}")


# ============================================================ 부모 앱
_QUEST_DEFAULT = {"reason_changed": None, "points_earned": 0, "started_at": None, "finished_at": None, "self_started": False,
                  "partial_reason": None, "mini": None}


@handler("upsert_quest")
def h_upsert_quest(c: Ctx, p: dict) -> None:
    st = c.st
    data = p.get("quest") or {}
    qid = data.get("id")
    q = quest_by_id(st, qid) if qid else None
    if q is None:
        qtype = data.get("type")
        if qtype not in ("toy_rescue", "reading_quiz"):
            raise ValueError("type must be toy_rescue|reading_quiz")
        q = dict(_QUEST_DEFAULT)
        q.update({"id": qid or next_id(st, "q_"), "type": qtype, "title": data.get("title") or ("장난감 구조대" if qtype == "toy_rescue" else "독서 퀴즈"),
                  "subtitle": data.get("subtitle") or "", "points": int(data.get("points") or 30), "deadline": data.get("deadline") or "18:00",
                  "order": len(st["quests"]) + 1, "status": "pending",
                  "est_min": int(data.get("est_min") or EST_MIN_DEFAULT.get(qtype, 5))})
        if qtype == "toy_rescue":
            q["toy_ids"] = list(data.get("toy_ids") or [t["id"] for t in st["toys"]])
            q["time_limit_sec"] = int(data.get("time_limit_sec") or 300)
        else:
            q["book_title"] = data.get("book_title") or ""
            q["registered"] = True
            if not q["subtitle"]:
                q["subtitle"] = f"{wording.obj(_book_name(q['book_title']))} 읽고 퀴즈 3문제"
        st["quests"].append(q)
        c.log("quest_upsert", f"퀘스트 추가: {q['title']}")
    else:
        if q["status"] == "active":
            raise ValueError("진행 중인 퀘스트는 수정할 수 없어요")
        if data.get("type") and data["type"] != q["type"]:
            raise ValueError("종류는 바꿀 수 없어요. 새로 만들어 주세요")
        for k in ("title", "subtitle", "points", "deadline", "toy_ids", "book_title", "time_limit_sec", "est_min"):
            if k in data and data[k] is not None:
                q[k] = data[k]
        if data.get("book_title") and q.get("book_choices") and data["book_title"] not in q["book_choices"]:
            q.pop("book_choices")      # 부모가 다른 책으로 바꿨다 — 책 고르기 없이 그 책으로 (SPEC 4.4.2)
            if "subtitle" not in data:
                q["subtitle"] = f"{wording.obj(_book_name(q['book_title']))} 읽고 퀴즈 3문제"
        c.log("quest_upsert", f"퀘스트 수정: {q['title']}")
    st["dialog"]["dev_hint"] = "퀘스트 목록이 바뀌었어요"


@handler("delete_quest")
def h_delete_quest(c: Ctx, p: dict) -> None:
    st = c.st
    q = quest_by_id(st, p.get("quest_id"))
    if not q:
        raise ValueError("없는 퀘스트")
    if q["status"] == "active":
        raise ValueError("진행 중인 퀘스트는 삭제할 수 없어요")
    st["quests"] = [x for x in st["quests"] if x["id"] != q["id"]]
    c.log("quest_delete", f"퀘스트 삭제: {q['title']}")


@handler("set_reward")
def h_set_reward(c: Ctx, p: dict) -> None:
    sc = c.st["score"]
    if p.get("goal") is not None:
        sc["goal"] = int(p["goal"])
    if p.get("reward"):
        sc["reward"] = str(p["reward"])
    rules_in = p.get("bonus_rules") or {}
    defaults = {"self_start": 5, "before_deadline": 5, "no_hint_correct": 3, "combo": 5}
    for k, v in rules_in.items():
        if k not in defaults:
            continue
        if isinstance(v, bool):
            sc["bonus_rules"][k] = defaults[k] if v else 0
        else:
            sc["bonus_rules"][k] = max(0, int(v or 0))
    c.log("reward", f"목표 {sc['goal']}점 · 보상 {sc['reward']} · 보너스 {sc['bonus_rules']}")


@handler("approve")
def h_approve(c: Ctx, p: dict) -> None:
    st = c.st
    ap = next((a for a in st["parent"]["approvals"] if a["id"] == p.get("approval_id")), None)
    if not ap:
        raise ValueError("없는 승인 요청")
    decision = p.get("decision")
    if decision not in ("approved", "declined", "later"):
        raise ValueError("decision must be approved|declined|later")
    if ap["status"] not in ("pending", "later"):
        raise ValueError("이미 처리된 승인 요청이에요")
    if ap["type"] == dv.APPROVAL_TYPE and decision == "later":
        raise ValueError("현관 확인은 '제가 왔어요' 또는 '아니에요'로 답해 주세요")
    ap["status"] = decision
    ap["decided_at"] = hhmm(c.now)
    c.log("approval", f"{ap['type']} → {decision}")
    if ap["type"] == "reward":
        if decision == "approved":
            st["score"]["reward_granted"] = True
            c.events.append({"kind": "reward_granted", "reward": st["score"]["reward"]})
            c.effect("clear", st["score"]["today"], f"{st['score']['reward']} 받았어!")
            c.notify("success", "보상 승인", f"{st['score']['reward']} 보상을 승인했어요.")
            if st["phase"] == "mission_clear" and pending_quests(st):
                st["phase"] = "quest_select"
                # 남은 퀘스트를 이름으로 제안 — "응"이면 시작 (SPEC 16.2). 다른 화면이 떠 있으면 예전 말로.
                if not _offer_quest(c, lead=f"{st['score']['reward']} 받았어! 엄마 고마워!"):
                    c.say(f"{st['score']['reward']} 받았어! 엄마 고마워! 남은 퀘스트도 해 볼까?", dev_hint="보상 뒤 남은 퀘스트 → 카드를 눌러 시작")
            else:
                c.say(f"{st['score']['reward']} 받았어! 엄마 고마워!")
        elif decision == "later":
            c.say("엄마가 나중에 확인한대. 조금만 기다리자.")
        else:
            c.say("오늘은 보상이 어렵대. 그래도 정말 잘했어!")
    elif ap["type"] == "new_book_quest":
        if decision == "approved":
            title = (ap.get("data") or {}).get("book_title") or "새 책"
            if _book_quest_exists(st, title):        # 같은 책을 두 번 승인 — 퀘스트·점수를 두 번 만들지 않는다 (SPEC 4.4.3)
                c.log("approval", f"『{title}』 퀴즈는 이미 있어서 새로 만들지 않음")
                c.notify("info", "새 책", f"『{title}』 퀴즈는 이미 있어요.")
                return
            known = book_catalog.find(st, title)    # 집에 있는 책은 제목에 책 이름 — "독서 퀴즈랑 독서 퀴즈"가 되지 않게 (SPEC 4.4.2)
            h_upsert_quest(c, {"quest": {"type": "reading_quiz", "title": f"『{title}』 퀴즈" if known else "독서 퀴즈",
                                         "book_title": title, "points": 30, "deadline": "18:30"}})
            _after_book_decision(c, f"엄마가 허락했어! 『{title}』 퀴즈가 추가됐어.", st["quests"][-1] if known else None)
        else:
            _after_book_decision(c, "그 책은 다음에 하자!", None)
    elif ap["type"] == dv.APPROVAL_TYPE:
        # 현관 확인 카드 [제가 왔어요]·[아니에요] (2026-12-18) — 끝난 확인의 카드면 상태만 남는다
        v = _visitor(st)
        if v and v.get("approval_id") == ap["id"]:
            _visitor_answer(c, "home" if decision == "approved" else "not_home", "button")
    elif ap["type"] == "deadline_change" and decision == "approved":
        d = ap.get("data") or {}
        q = quest_by_id(st, d.get("quest_id"))
        if q and d.get("deadline"):
            q["deadline"] = d["deadline"]


@handler("set_delay")
def h_set_delay(c: Ctx, p: dict) -> None:
    st = c.st
    par = st["parent"]
    base_eta = par.get("base_eta") or par["eta"]
    par["base_eta"] = base_eta
    if p.get("eta"):
        new_eta = str(p["eta"])
        delay = int((combine_today(new_eta, c.now) - combine_today(base_eta, c.now)).total_seconds() // 60)
    else:
        delay = int(p.get("delay_min") or 0)
        new_eta = hhmm(combine_today(base_eta, c.now) + timedelta(minutes=delay))
    par["delay_min"] = max(0, delay)
    par["eta"] = new_eta
    c.log("delay", f"부모 도착 예정 {new_eta} (+{delay}분)")
    c.ask_llm("reorder_for_delay", {"context": _llm_context(st), "delay_min": par["delay_min"]}, "llm_reorder_for_delay")


@handler("llm_reorder_for_delay")
def h_llm_reorder_for_delay(c: Ctx, p: dict) -> None:
    st = c.st
    res = p.get("result") or {}
    order = [q for q in (res.get("order") or []) if quest_by_id(st, q)]
    st["parent"]["reorder_preview"] = {"order": order, "notes": list(res.get("notes") or []), "speech": res.get("speech") or ""}


@handler("apply_reorder")
def h_apply_reorder(c: Ctx, p: dict) -> None:
    st = c.st
    prev = st["parent"]["reorder_preview"]
    if not prev:
        raise ValueError("미리보기가 없어요. set_delay 먼저")
    if prev.get("order"):
        set_order(st, prev["order"])
        first = quest_by_id(st, prev["order"][0])
        if first:
            first["reason_changed"] = f"엄마 퇴근이 {st['parent']['delay_min']}분 늦어져서 순서를 바꿨어요."
    st["parent"]["reorder_preview"] = None
    c.log("reorder", f"일정 변경 적용: {prev.get('order')} {prev.get('notes')}")
    c.say(prev.get("speech") or "엄마가 조금 늦는대. 천천히 해도 괜찮아.", voice="neutral")
    c.notify("info", "일정 변경", "퀘스트 순서를 바꿨어요. " + " · ".join(prev.get("notes") or []))


@handler("remote_connect")
def h_remote_connect(c: Ctx, p: dict) -> None:
    st = c.st
    on = bool(p.get("on"))
    if on and st["safety"]["emergency"]["active"]:
        raise ValueError("긴급 상황 중에는 원격 연결이 차단돼요")
    st["robot"]["remote_connected"] = on
    st["robot"]["remote_by"] = "엄마" if on else None
    c.log("remote", "원격 연결 " + ("시작" if on else "종료"))
    # 머리(화면)에 붙은 웹캠이 앞바닥·아이 쪽을 보게 원격 중에는 숙이고, 끝나면 바로 세운다 (2026-12-22 사용자 요청)
    c.robot_do("tilt", deg=remote_tilt_deg() if on else REMOTE_TILT_REST)
    if on:
        # 엄마가 조종한다 — 아이 명령의 남은 단계(돌아오기 등)를 하지 않고, 따라가기·말로 시킨 이동은 실제로 멈춘다 (SPEC 12.2).
        # (작업만 지우면 Temi 는 계속 아이를 따라가는데 서버는 서 있다고 봐서 '그만'도 멈춤으로 읽지 못한다)
        _halt_child_move(c, _end_child_task(c, "부모 원격 연결"))
    if on:
        c.say("엄마가 Temi로 연결했어.", voice="neutral")
    else:
        _resume_after_safety(c)  # 원격 조종 중 멈춰 둔 바구니 안내를 이어 간다 (SPEC 11.3)


@handler("remote_goto")
def h_remote_goto(c: Ctx, p: dict) -> None:
    st = c.st
    loc = p.get("location")
    if loc not in LOCATION_IDS:
        raise ValueError("모르는 위치")
    if not st["robot"]["remote_connected"]:
        raise ValueError("원격 연결이 꺼져 있어요")
    st["robot"]["moving_to"] = loc
    c.robot_do("goto", location=loc)
    c.log("remote", f"원격 이동: {loc}")


@handler("remote_say")
def h_remote_say(c: Ctx, p: dict) -> None:
    text = str(p.get("text") or "").strip()
    if not text:
        raise ValueError("text가 비어 있어요")
    if c.st["safety"]["emergency"]["active"]:
        raise ValueError("긴급 상황 중에는 Temi로 말할 수 없어요")
    c.log("remote", f"엄마 말: {text}")
    c.say(text, voice="neutral")


@handler("parent_override")
def h_parent_override(c: Ctx, p: dict) -> None:
    st = c.st
    q = quest_by_id(st, p.get("quest_id"))
    status = p.get("status")
    if not q or status not in ("done", "hold"):
        raise ValueError("quest_id와 status(done|hold)가 필요해요")
    was_active = q["status"] == "active"
    if status == "done":
        if q["status"] in ("done",):
            return
        q["status"] = "active" if was_active else q["status"]
        # 한 번도 시작 안 한 퀘스트는 기본 점수 전부 (공유 진행 상태로 계산하면 다른 퀘스트 점수가 섞인다)
        scoring.finalize_quest(st, q, "done", c.now, "부모가 완료로 인정", full=not was_active and not q.get("started_at"))
        c.log("override", f"{q['title']} 완료로 인정")
        c.say(f"엄마가 {q['title']}를 완료로 인정했어!", voice="neutral")
        if was_active:
            _after_quest_end(c)
        else:
            scoring.recompute_today(st)
            if st["phase"] in ("quest_select", "done") and _should_request_reward(st):
                _mission_clear(c)
            elif st["phase"] == "parent_home" and _should_request_reward(st):
                _request_reward(c)        # 하루가 끝난 뒤 완료로 인정해서 목표에 닿음 — 승인 카드만 (SPEC 25.1)
    else:
        if q["status"] == "hold":
            return
        scoring.unfinalize_quest(st, q)  # done/partial이었다면 확정 점수를 되돌린다 (감점이 아니라 미확정)
        q["status"] = "hold"
        q["partial_reason"] = "부모가 보류로 바꿨어요"
        if was_active:
            st["active_quest_id"] = None
            st["phase"] = "quest_select"
            st["toy_rescue"]["observation"] = None
            st["toy_rescue"]["timer_ends_at"] = None
            st["quiz"]["listening"] = False
            q["mini"] = None
            set_listen(st, False, c.events)
            if st["robot"]["camera_on"]:
                st["robot"]["camera_on"] = False
                c.robot_do("camera", on=False)
        c.log("override", f"{q['title']} 보류")
        c.say(f"{q['title']}는 잠깐 보류할게.", voice="neutral")


@handler("make_report")
def h_make_report(c: Ctx, p: dict) -> None:
    st = c.st
    c.ask_llm("daily_report", {"log": st["log"], "quests": st["quests"], "score": st["score"]}, "llm_daily_report")


@handler("llm_daily_report")
def h_llm_daily_report(c: Ctx, p: dict) -> None:
    st = c.st
    res = p.get("result") or {}
    st["report"] = {
        "summary": res.get("summary") or "", "praise_request": res.get("praise_request") or "",
        "completed": [{"id": q["id"], "title": q["title"], "status": q["status"], "points_earned": q["points_earned"], "reason": q.get("partial_reason")}
                      for q in st["quests"] if q["status"] in ("done", "partial")],
        "bonus": list(st["score"]["bonus_log"]),
        "score": {"today": st["score"]["today"], "goal": st["score"]["goal"]},
        "made_at": hhmm(c.now),
    }
    c.log("report", "하루 리포트 생성")


# ============================================================ 시계·리셋
@handler("tick")
def h_tick(c: Ctx, p: dict) -> None:
    st = c.st
    now = c.now
    r = st["refusal"]
    if st["phase"] == "break" and r.get("break_ends_at") and st["overlay"] != VISITOR_OVERLAY:   # 현관 확인 중이면 끝난 뒤에
        try:
            if now >= parse_iso(r["break_ends_at"]):
                h_break_done(c, {})
        except Exception:
            pass
    tr = st["toy_rescue"]
    q = active_quest(st)
    # '5분만'이 끝났으면 그 질문 먼저. 대답을 기다리는 질문이 있으면 다른 질문으로 덮지 않는다
    # (같은 때 끝난 제한 시간은 '더 할래'(continue_quest)가 함께 연장한다, SPEC 10.4)
    if q and st["overlay"] is None and st["phase"] == "quest_running" and _five_min_over(q, now) and not _waiting_answer(st, q):
        _mini_check(c, q, force=True)
    if q and q["type"] == "toy_rescue" and not tr.get("timeout_asked") and st["overlay"] is None \
            and _timer_over(tr, now) and not _waiting_answer(st, q):
        tr["timeout_asked"] = True
        c.say(TIMEOUT_LINE, choices=_timeout_choices(), listen=True)
    cl = st["call"]
    nat = cl.get("native") or {}
    if cl["status"] == "ringing" and nat.get("state") == "dialing" and not st["safety"]["emergency"]["active"]:
        # 실제 통화로 울리는 중: 30초 모의 부재 대신 90초 안전장치 (SPEC 15.3)
        if _secs_since(nat.get("at"), now) >= NATIVE_RING_TIMEOUT_SEC:
            nat["state"] = "missed"
            c.log("call", "Temi가 통화 결과를 알리지 않음 → 부재로 보고 다음 단계")
            c.events.append({"kind": "call", "status": "missed", "with": cl.get("with")})
            _call_next(c, "missed")
    elif cl.get("by") in remote_call.REAL_ONLY:
        remote_call.tick(c)       # 실제 통화만 하는 통화 — 30초 모의 부재가 아니라 Temi 의 보고를 기다린다 (SPEC 26)
    elif cl["status"] == "ringing" and cl.get("started_at") and not st["safety"]["emergency"]["active"]:
        try:
            if (now - parse_iso(cl["started_at"])).total_seconds() >= CALL_RING_TIMEOUT_SEC:
                if cl.get("auto"):
                    cl["status"] = "missed"
                    c.events.append({"kind": "call", "status": "missed"})
                    c.log("call", "부재중 (자동 통화)")
                    cl["auto"] = False
                else:
                    c.events.append({"kind": "call", "status": "missed", "with": cl.get("with")})
                    _call_next(c, "missed")
        except Exception:
            pass
    rec = cl.get("recording")
    if rec and rec.get("started_at") and cl.get("status") == "message":
        try:
            if (now - parse_iso(rec["started_at"])).total_seconds() >= int(rec.get("max_sec") or MESSAGE_MAX_SEC):
                c.log("message", "영상 메시지 30초 → 자동 보내기")
                _send_recording(c)
        except Exception:
            pass
    task = st["robot"].get("task")
    look_sec = LOOK_TURN_TASK_SEC if task and task.get("turn") else LOOK_TASK_SEC   # 부른 쪽으로 돈 뒤 6초 본다 (SPEC 16.4)
    if task and task.get("kind") == "look" and _secs_since(task.get("at"), now) >= look_sec:
        st["robot"]["task"] = None   # 'look'은 Temi가 6초 뒤 스스로 멈춘다 (SPEC 12.2)
    g = st.get("game")
    if g and _secs_since(g.get("idle_since"), now) >= game.IDLE_END_SEC:
        _game_end(c, "2분 동안 말이 없음", line=False)     # 말 없이 끝 (SPEC 19.5)
        _game_after_silence(c)
    _ups_stale(c)
    _air_tick(c)                                   # 방 공기 stale·미룬 말 (SPEC 20.3·20.5)
    _climate_tick(c)                               # 미룬 온습도 이야기 (SPEC 20.15)
    _arrival_tick(c, p)                            # 미뤄 둔 귀가 맞이 — 막던 것이 풀리면 시작 (p.temi_connected: tick_loop 가 알려 줌)
    _visitor_tick(c, p)                            # 현관 확인 — 확인 시간이 지나면 경계 (door_visitor)
    _home_greeting(c)                              # 안전 화면·통화 때문에 못 한 엄마 귀가 인사 (SPEC 25.1)
    _cover_check(c)                                # 표지 단계에 갇히지 않게 — 제목 묻기·책 버튼 (SPEC 4.4.4)
    _charge_tick(c)                                # 미룬 충전하러 가기 — 화면이 비면 출발, 30분 지나면 버림 (SPEC 23.2)
    rules.tick_safety(st, now, c.events, c.robot)  # 안전 모드가 풀리면 apply()가 _resume_after_safety 로 이어 간다
    if rules.finish_kitchen_close(st, now, c.events) and st["overlay"] == "refusal" and not _visitor_holds(c):   # 닫힌 채 2초 → 해제 (SPEC 13.3)
        _lead_back(c)   # 쉬는 시간 화면으로 돌아갔다 — 주방 앞에서 기다리지 않고 앞장서 돌아간다
    rules.tick_danger(st, now, c.events)           # 주방 안전문 반복 안내 (SPEC 13.2) — 이번 tick 에 이미 한 말이 있으면 다음 tick 으로


@handler("reset")
def h_reset(c: Ctx, p: dict) -> None:
    scenario = p.get("scenario") or c.st.get("scenario") or "normal"
    if c.st.get("game"):
        _show_hand(c, None)              # 리셋도 게임 끝 — 서보 손을 내린다 (SPEC 21.2)
    fresh = carry_over(c.st, build_state(scenario if scenario in SCENARIOS else "normal", c.now))   # 날씨·temi 연락처 목록은 이어 간다
    c.st.clear()
    c.st.update(fresh)
    c.log("reset", f"시나리오 초기화: {scenario}")


# ============================================================ 진입점
def apply(state: dict, role: str, name: str, payload: Optional[dict], now: datetime) -> ApplyResult:
    """순수 reducer. 모르는 cmd나 잘못된 payload는 ValueError."""
    if name not in HANDLERS:
        raise ValueError(f"unknown cmd: {name}")
    role = role or "temi"
    if name.startswith("llm_") and role != "llm":
        raise ValueError(f"{name}은(는) 서버 내부(LLM 후속 단계) 전용이에요")
    if name.startswith("svc_") and role != "system":
        raise ValueError(f"{name}은(는) 서버 내부(바깥 서비스 후속 단계) 전용이에요")
    if name == "tick" and role != "system":
        raise ValueError("tick은 서버 내부 전용이에요")
    if name == "reset" and role not in ("sim", "system"):
        raise ValueError("reset은 sim 역할만 보낼 수 있어요")
    if name in rules.PROGRESS_CMDS and rules.is_safety_overlay(state["overlay"]):
        raise ValueError(f"안전 상황({state['overlay']}) 중에는 {name}을(를) 할 수 없어요")
    if name in rules.PROGRESS_CMDS and state["overlay"] == VISITOR_OVERLAY:
        raise ValueError(f"현관 확인 중에는 {name}을(를) 할 수 없어요")
    if now.tzinfo is None:
        now = now.replace(tzinfo=KST)
    st = copy.deepcopy(state)
    c = Ctx(st, now, role)
    if name.startswith("llm_"):
        st["dialog"]["thinking"] = False
        meta = (payload or {}).get("meta")
        if isinstance(meta, dict):
            st["llm"].update({k: meta[k] for k in ("provider", "status", "last_error", "calls") if k in meta})
    overlay_before = st["overlay"]
    held_before = _robot_held(st)
    moving_before = _moving_now(st)
    HANDLERS[name](c, payload or {})
    if _robot_held(st) and not held_before:
        # 안전 상황·부모 원격 조종이 시작됐다 → 기다리던 LLM 대답(converse)은 늦은 대답이다: 그 전에 시킨 이동을
        # 상황이 끝난 뒤에 하지 않는다 (SPEC 12.2 '안전 overlay가 시작되면 명령 취소'를 아직 대답 전인 명령에도)
        st["dialog"]["turn"] = int(st["dialog"].get("turn") or 0) + 1
    if overlay_before is not None and st["overlay"] is None:
        # 안전·쉬는 시간·통화 화면이 이번에 내려갔다 → 바구니 안내·기다리던 질문을 이어 간다 (SPEC 11.3)
        _resume_after_safety(c)
    rb = st["robot"]
    if rb.get("task") and (rules.is_safety_overlay(st["overlay"]) or st["safety"]["emergency"]["active"]
                           or any(a.get("action") in ROBOT_MOVE_ACTIONS and not any(a is o for o in c.own) for a in c.robot)):
        # 안전 overlay 가 떴거나 서버가 직접 로봇을 움직였다(안전·바구니 안내·부모 원격·귀가 맞이) → 말로 시킨 작업은 끝 (SPEC 12.2)
        rb["task"] = None
        c.log("command", "서버 이동·안전 상황으로 말로 시킨 작업 취소")
    others = [a for a in c.robot if a.get("action") in ROBOT_MOVE_ACTIONS and not any(a is o for o in c.lead)]
    if rb.get("lead") and others:
        # 다른 이동·정지(새 안전 상황·바구니 안내·말로 시킨 이동·멈춰·부모 원격)가 있었다 → 앞장서 돌아가기는 끝 (SPEC 13.3)
        going = rb["lead"].get("step") == "going"
        rb["lead"] = None
        c.log("danger_door", "다른 이동으로 앞장서 돌아가기 취소")
        if going and all(a.get("action") == "stop" for a in others):
            _lead_ended(c, "멈춤")   # '멈춰'로 섰다 → 하던 단계의 질문을 다시 (서 있으니 들을 수 있다)
    aq = active_quest(st)
    if not (aq and aq["type"] == "toy_rescue" and aq["status"] == "active"):
        st["toy_rescue"]["guide"] = None  # 진행 중인 구조대가 없으면 안내 대상도 없다 (보류·긴급 종료 등)
        st["toy_rescue"]["help"] = None
    if rb.get("wake") and any(a.get("action") in WAKE_CLEAR_ACTIONS for a in c.robot):
        rb["wake"] = None   # 몸이 움직였다 → "헤이 테미"가 들린 방향은 더 맞지 않는다 (SPEC 16.4)
    po = st["dialog"].get("pending_offer")
    if po and po.get("kind") == "quest":
        # 퀘스트 제안(SPEC 16.2)은 퀘스트가 시작되거나, quest_select 를 벗어나거나, 다른 화면(거절·통화·안전)이 열리거나,
        # 제안 버튼이 화면에서 사라지면 끝난다 — 늦게 온 '응'이 엉뚱한 때 퀘스트를 시작하지 않게.
        on_screen = any(ch.get("cmd") == "offer_answer" for ch in st["dialog"].get("choices") or [])
        if _offer_alive(st) is None or not on_screen:
            st["dialog"]["pending_offer"] = None
            st["dialog"]["choices"] = [ch for ch in st["dialog"].get("choices") or [] if ch.get("cmd") != "offer_answer"]
    if st.get("game") and not _game_open(st):
        # 퀘스트가 시작됐거나 통화·안전·거절 화면이 열렸거나 귀가 맞이 등 다른 단계로 갔다 → 게임은 말 없이 끝 (SPEC 19.5)
        _game_end(c, f"다른 단계·화면 ({st['phase']}, {st['overlay']})", line=False)
    elif not st.get("game"):
        _game_forget(st)
    if st["dialog"].get("offer_exhausted") and (st["phase"] != "quest_select" or st["overlay"] is not None):
        st["dialog"]["offer_exhausted"] = False     # '모두 거절' 상태는 고르기 화면에서만 뜻이 있다
    nat = st["call"].get("native")
    if nat and nat.get("state") in ("dialing", "connected") and st["call"]["status"] not in ("ringing", "connected"):
        # 서버가 상태로 통화를 끝냈다(끊기·안전 화면·긴급·리셋 등) — SDK 0.10.80 에는 우리 쪽에서 끊는 API 가 없어서
        # 실제 통화는 이어질 수 있다 (SPEC 15.1). 화면이 "Temi 통화 화면에서 끊어 줘"를 보이게 표시한다.
        nat["state"] = "abandoned"
        c.log("call", "통화 화면은 끝났지만 실제 통화가 이어질 수 있어요 — Temi 통화 화면에서 끊어 주세요")
    _note_motion(c, name, moving_before)   # 충격 기준용 움직임 시각 (SPEC 4.8) — 이번 cmd 의 로봇 동작을 다 모은 뒤
    st["now"] = hhmm(now)
    st["now_iso"] = iso(now)
    st["day"] = now.astimezone(KST).date().isoformat()
    for q in st["quests"]:
        q["kid_title"] = wording.kid_title(st, q)
    scoring.recompute_today(st)
    return ApplyResult(st, c.events, c.robot, c.llm, c.svc)


# 핸들러 등록 (SPEC 26: 부모가 시킨 실제 통화·현관 경계 통화·방향 조작 상태). 위의 이름들을 쓰므로 맨 끝에서 import 한다
from . import remote_call  # noqa: E402
from . import sim_clear  # noqa: E402,F401  시뮬레이터 「안전 상황만 풀기」·「걸린 상황 모두 풀기」 (2026-12-22)
