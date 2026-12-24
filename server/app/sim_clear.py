"""시뮬레이터 「안전 상황만 풀기」·「걸린 상황 모두 풀기」 (2026-12-22 시연 당일 사용자 요청, 팀 확정 전 반영안).

시연이 막혔을 때 점수·퀘스트 진행(구조한 인형, 맞힌 문제, 승인)은 그대로 두고 지금 걸린 것만 푼다. 전체 초기화(reset)와 다르다.
- 안전만: 긴급(실제 통화는 temi 앱에서 끊는다) · 충격 1단계·안전 모드(10분 충격 수도 비움) · 주방 안내 · 안전 단어 기록 · 연습 벨.
- 모두: 안전 + 현관 확인 · 통화 화면 · 가위바위보 · 쉬는 시간 · 로봇 이동·작업 · 남은 버튼. 하던 퀘스트는 그대로 두고 다시 안내한다
  (바구니로 다시 가기·퀴즈 문제 다시 묻기 — 보류로 돌리면 화면 점수가 잠깐 0으로 보여 시연에서 헷갈린다).
실제 문이 열려 있으면 다음 문 보고에서 다시 걸린다(그게 맞다). 상태를 고치는 핸들러는 state.HANDLERS 에 등록된다 (state.py 끝에서 import).
"""
from __future__ import annotations

from typing import Any

from . import rules
from . import state as core

SAFE_LINE = "이제 괜찮아."
AGAIN_LINE = "자, 그럼 다시 해 보자."


def _need_sim(c: Any, name: str) -> None:
    if c.role != "sim":
        raise ValueError(f"{name} 은(는) 시뮬레이터(sim)만 보낼 수 있어요")


def _end_call(c: Any) -> bool:
    """울리거나 이어지는 통화 기록과 통화 화면을 끝낸다 (Temi 실제 통화 자체는 temi 앱에서 끊는다)."""
    st = c.st
    cl = st["call"]
    live = cl["status"] in ("ringing", "connected", "message")
    if live:
        cl.update(status="ended", auto=False, recording=None)
        c.events.append({"kind": "call", "status": "ended"})
    if st["overlay"] == "call":
        st["overlay"] = None
    return live


def clear_safety(c: Any) -> list:
    """안전 상황만 푼다. 푼 것 이름 목록을 돌려준다."""
    st = c.st
    s = st["safety"]
    done = []
    if s["emergency"]["active"]:
        rules.end_emergency(st, c.now, c.events, quiet=True)
        done.append("긴급")
    if s.get("safety_mode") or s.get("impact_stage"):
        done.append("충격·안전 모드")
    s.update(safety_mode=False, safety_mode_since=None, impact_stage=0, impacts=[])
    if s.get("door_kitchen_open") or s.get("danger"):
        done.append("주방 안내")
    s.update(door_kitchen_open=False, danger=None, safety_word_hits=[], word_prompt_until=None)
    cl = st["call"]
    if cl.get("auto") and cl["status"] == "ringing":          # 안전 상황의 연습 벨
        cl.update(status="ended", auto=False)
        c.events.append({"kind": "call", "status": "ended"})
        done.append("연습 벨")
    if rules.is_safety_overlay(st["overlay"]):
        st["overlay"] = None
        s["resume_phase"] = None
        st["dialog"]["choices"] = []
    return done


@core.handler("sim_clear_safety")
def h_sim_clear_safety(c: Any, p: dict) -> None:
    """「안전 상황만 풀기」 — 점수·퀘스트·현관 확인·통화는 그대로."""
    _need_sim(c, "sim_clear_safety")
    done = clear_safety(c)
    if not done:
        c.log("sim", "안전 상황만 풀기: 걸린 안전 상황 없음")
        return
    c.log("sim", "안전 상황만 풀기: " + " · ".join(done) + " (점수·퀘스트는 그대로)")
    c.say(SAFE_LINE, voice="neutral")


def _clear_rest(c: Any) -> list:
    """안전 밖의 걸린 것: 현관 확인 · 통화 · 놀이 · 쉬는 시간 · 로봇 이동 · 하던 퀘스트 · 남은 버튼."""
    st = c.st
    done = []
    v = core._visitor(st)
    if v:
        core._visitor_close_card(c, v, "closed", "cleared")
        core._visitor_end(c, v)
        done.append("현관 확인")
    if st["overlay"] == core.VISITOR_OVERLAY:
        st["overlay"] = None
    if _end_call(c):
        done.append("통화")
    if st.get("game"):
        core._game_end(c, "시뮬레이터 풀기", line=False)
        done.append("놀이")
    r = st["refusal"]
    if st["phase"] == "break" or st["overlay"] == "refusal":
        done.append("쉬는 시간")
        resume = r.get("resume_phase") or "quest_select"      # h_break_done 과 같이 쉬기 전 단계로
        st["phase"] = resume if resume in ("quest_select", "quest_running") else "quest_select"
        if st["phase"] == "quest_running" and not core.active_quest(st):
            st["phase"] = "quest_select"
    r.update(break_ends_at=None, resume_phase=None, break_kind=None, mode=None, pending_suggestion=None, pick=None, tiny=None)
    if st["overlay"] == "refusal":
        st["overlay"] = None
    rb = st["robot"]
    if rb.get("moving_to") or rb.get("task") or rb.get("lead"):
        c.robot_do("stop")
        done.append("로봇 이동")
    rb.update(moving_to=None, task=None, lead=None, wake=None)
    st["quiz"]["listening"] = False                            # 문제를 다시 묻게 (_resume_after_safety)
    d = st["dialog"]
    d.update(choices=[], pending_offer=None, thinking=False, dev_hint=None)
    return done


@core.handler("sim_clear_all")
def h_sim_clear_all(c: Any, p: dict) -> None:
    """「걸린 상황 모두 풀기」 — 안전 + 그 밖의 걸린 것. 점수·퀘스트 진행은 그대로, 하던 퀘스트는 다시 안내한다."""
    _need_sim(c, "sim_clear_all")
    st = c.st
    overlay_before = st["overlay"]
    done = clear_safety(c) + _clear_rest(c)
    c.log("sim", "걸린 상황 모두 풀기: " + (" · ".join(done) if done else "걸린 것 없음") + " (점수·퀘스트는 그대로)")
    if st["overlay"] is not None:
        return
    q = core.active_quest(st)
    if st["phase"] == "quest_running" and q and q["status"] == "active":
        c.say(SAFE_LINE, voice="neutral")
        if overlay_before is None:
            core._resume_after_safety(c)     # 화면이 내려간 게 아니면 apply 가 부르지 않는다 — 바구니 안내·문제를 다시
        return
    if st["phase"] == "quest_select":
        if core._offer_quest(c, kind="short", lead=f"{SAFE_LINE} {AGAIN_LINE}"):
            return
        c.say(f"{SAFE_LINE} 다음에 뭐 할까?", listen=True)
        return
    if done:
        c.say(SAFE_LINE, voice="neutral")
