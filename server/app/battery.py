"""Temi 배터리·충전하러 가기 (SPEC 23) — 값 확인·질문 대답·자동 복귀 판단. 상태는 고치지 않고 새 dict 를 돌려준다.

- clean_reading(payload): 외부 cmd `battery {level, charging}`(Temi 화면 = 브리지 0.6 battery 이벤트, 시뮬레이터 가짜 값) 확인.
  level 은 0~100 정수(54.0 처럼 정수인 실수도 받는다), charging 은 참/거짓 — 둘 다 꼭 있어야 한다. 잘못되면 ValueError(→ 400/ack 거절).
- updated(old, reading, now_iso, limit): 새 값을 넣은 새 robot.battery = {level, charging, updated_at, auto_at}.
  auto_at 은 자동 복귀(23.5)가 일어난 시각 — 충전이 시작되거나 level ≥ rearm_level(limit) 이면 None(다시 판단할 수 있음).
  rearm_level 은 보통 REARM_LEVEL(30)이고, 문턱(limit)이 그 이상이면 문턱보다 1 높게 — 문턱과 30 사이 값마다 경고가 되풀이되지 않게.
- carry(old): 리셋해도 값은 이어 간다(실제 장치 값). auto_at 만 지운다 — 리셋이 지운 충전 대기(charge_pending)를 다음 값 때 다시 만들 수 있게.
- fresh(bat, now): 값이 STALE_SEC 안인가. answer_line(bat, now): 배터리 질문 대답(23.4).
- charging_now(bat, now): 지금 충전 중이라고 믿을 수 있는가(새 값이고 charging).
- auto_level(): env AUTO_CHARGE_LEVEL(기본 15, 0 이면 자동 복귀 끔). auto_due(bat, limit): 자동 복귀를 할 때인가.
LLM 을 쓰지 않는다. 움직일지(화면이 비었는지·안전 상황) 는 state.py 가 정한다.
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Any, Optional

from .clock import parse_iso
from .common import finite_number

LEVEL_MIN, LEVEL_MAX = 0, 100
STALE_SEC = 10 * 60               # 10분 넘은 값은 모르는 값 (SPEC 23.4)
AUTO_LEVEL_DEFAULT = 15           # 이 % 이하면 스스로 충전하러 (SPEC 23.5)
AUTO_LEVEL_ENV = "AUTO_CHARGE_LEVEL"
REARM_LEVEL = 30                  # 자동 복귀 뒤 이만큼 차거나 충전이 시작되면 다시 판단한다
PENDING_MAX_SEC = 30 * 60         # 충전 대기(charge_pending)는 30분 지나면 버린다 (SPEC 23.2)
HOME_BASE = "home_base"

NOTE_TITLE = "Temi 배터리"
GO_LINE = "응, 충전하러 갈게! 필요하면 불러 줘."            # 아이가 시켰다
SENT_LINE = "충전하러 갈게! 필요하면 불러 줘."               # 부모 앱·시뮬레이터 「충전하러 보내기」
AUTO_GO_LINE = "배터리가 얼마 안 남았어. 충전하러 갈게!"
PENDING_LINE = "이거 끝나면 충전하러 갈게!"
AUTO_PENDING_LINE = "배터리가 얼마 안 남았어. 이거 끝나면 충전하러 갈게."
LATER_GO_LINE = "이제 충전하러 갈게!"                        # 미뤄 둔 충전 — 화면이 비었다
ALREADY_LINE = "벌써 충전하고 있어!"
GOING_LINE = "응, 지금 충전하러 가는 중이야!"                # 이미 홈베이스로 가고 있다
ARRIVED_LINE = "충전 시작!"
FAILED_LINE = "충전하러 못 갔어. 길이 막혔나 봐."
UNKNOWN_LINE = "배터리는 지금 잘 몰라."
BY_LABEL = {"child": "아이 말", "parent": "부모 앱", "sim": "시뮬레이터", "auto": "배터리 부족"}


def _level(payload: dict) -> int:
    v = payload.get("level")
    if not finite_number(v) or (isinstance(v, float) and not v.is_integer()):
        raise ValueError("battery 의 level 은 0~100 정수여야 해요")
    if not LEVEL_MIN <= v <= LEVEL_MAX:
        raise ValueError("battery 의 level 은 0~100 사이여야 해요")
    return int(v)


def clean_reading(payload: Any) -> dict[str, Any]:
    """SPEC 23.3 값 확인. 알 수 없는 키는 버린다."""
    if not isinstance(payload, dict):
        raise ValueError("battery 는 JSON 객체여야 해요")
    charging = payload.get("charging")
    if not isinstance(charging, bool):
        raise ValueError("battery 의 charging 은 true|false 여야 해요")
    return {"level": _level(payload), "charging": charging}


def rearm_level(limit: int) -> int:
    """자동 복귀를 다시 판단할 수 있는 level (SPEC 23.5 '30 이상'). env 문턱이 30 이상이면(예: 40) 문턱보다 1 높게 —
    30 에서 다시 무장하면 문턱과 30 사이의 값이 올 때마다 아이 말·부모 알림이 되풀이된다 (2026-12-08 리뷰 반영)."""
    return max(REARM_LEVEL, limit + 1)


def updated(old: Optional[dict], reading: dict, now_iso: str, limit: int = AUTO_LEVEL_DEFAULT) -> dict[str, Any]:
    """새 값을 넣은 새 battery (old 는 고치지 않는다). 충전이 시작되거나 넉넉해지면 자동 복귀를 다시 할 수 있다.
    limit: 자동 복귀 문턱(auto_level()) — 다시 무장하는 level 을 정한다(rearm_level)."""
    auto_at = (old or {}).get("auto_at")
    if reading["charging"] or reading["level"] >= rearm_level(limit):
        auto_at = None
    return {"level": reading["level"], "charging": reading["charging"], "updated_at": now_iso, "auto_at": auto_at}


def carry(old: Any) -> Optional[dict]:
    """리셋 뒤 이어 갈 값 (값은 그대로, auto_at 만 지운다). 이어 갈 값이 없으면 None."""
    if not isinstance(old, dict) or not isinstance(old.get("level"), int):
        return None
    return {**old, "auto_at": None}


def age_sec(bat: Optional[dict], now: datetime) -> Optional[float]:
    if not bat or not bat.get("updated_at"):
        return None
    try:
        return max(0.0, (now - parse_iso(bat["updated_at"])).total_seconds())
    except (TypeError, ValueError):
        return None


def fresh(bat: Optional[dict], now: datetime) -> bool:
    age = age_sec(bat, now)
    return age is not None and age <= STALE_SEC


def charging_now(bat: Optional[dict], now: datetime) -> bool:
    return fresh(bat, now) and bool((bat or {}).get("charging"))


def answer_line(bat: Optional[dict], now: datetime) -> str:
    """배터리 질문 대답 (SPEC 23.4): "지금 배터리 54%야." + 충전 중이면 " 충전하고 있어." / 100% 충전 중이면 " 다 찼어!"."""
    if not fresh(bat, now):
        return UNKNOWN_LINE
    level = bat["level"]
    line = f"지금 배터리 {level}%야."
    if bat.get("charging"):
        return f"{line} {'다 찼어!' if level >= LEVEL_MAX else '충전하고 있어.'}"
    return line


def summary(bat: Optional[dict], now: Optional[datetime]) -> Optional[str]:
    """converse 맥락 한 줄 ("54% · 충전 중"). 모르면 None."""
    if now is None or not fresh(bat, now):
        return None
    return f"{bat['level']}%" + (" · 충전 중" if bat.get("charging") else "")


def auto_level() -> int:
    """env AUTO_CHARGE_LEVEL (0~100 정수). 없거나 이상하면 기본 15, 0 이면 자동 복귀 끔."""
    raw = (os.getenv(AUTO_LEVEL_ENV) or "").strip()
    try:
        v = int(raw)
    except ValueError:
        return AUTO_LEVEL_DEFAULT
    return v if LEVEL_MIN <= v <= LEVEL_MAX else AUTO_LEVEL_DEFAULT


def auto_due(bat: Optional[dict], limit: int) -> bool:
    """자동 복귀를 할 때인가 (SPEC 23.5): 켜져 있고(limit > 0), 문턱 이하, 충전 중이 아니고, 이번 고비에 아직 하지 않았다."""
    return bool(bat) and limit > 0 and bat["level"] <= limit and not bat.get("charging") and not bat.get("auto_at")


def low_note(level: int) -> str:
    """부모 알림 문장 (SPEC 23.5)."""
    return f"Temi 배터리가 {level}% 남아서 충전하러 가요."
