"""라즈베리파이 UPS 배터리 표시 (SPEC 22) — 값 확인·대략 퍼센트·배터리 낮음 알림 판단. 상태는 고치지 않고 새 dict 를 돌려준다.

- initial(): 상태 `pi_power` 의 처음 값. status "off"(아직 값 없음) — 화면은 status 가 "ok" 가 아니면 "UPS 정보 없음".
- clean_reading(payload): `ups_reading`(POST /api/device/ups, 시뮬레이터 가짜 값) 확인 → 깨끗한 값. 잘못되면 ValueError(→ HTTP 400).
  전압 battery_mv·input_mv 는 필수(0~20000 mV), current_ma 는 있으면(−20000~20000 mA, 방전은 음수), charging·low·fail 은
  있으면 참/거짓(없으면 거짓).
- percent(battery_mv): 7400 mV → 0 %, 8400 mV → 100 % 직선(2S 18650, 대략값 — 화면에 "약"), 0~100 으로 자른다.
- updated(old, reading, now_iso): 새 값을 넣은 새 pi_power. on_battery 는 입력 전압 < 4500 mV.
  배터리가 다시 충전되면(charging) 또는 넉넉해지면(퍼센트 > 25 이고 low 표시 없음) 알림 표시(low_notified)를 지운다.
- should_notify(pp): 배터리 낮음(low 또는 퍼센트 ≤ 15)이 처음 됐고 충전 중이 아니고 아직 알리지 않았다 → True.
- stale(pp, now): 값이 10분 넘게 오지 않았다 → status 만 "stale" 로 바꾼 새 dict (값은 둔다), 아니면 None.
EP-0245(52Pi UPS Gen 6)는 읽기만 한다 — 서버는 장치에 아무것도 보내지 않는다.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from .clock import parse_iso
from .common import finite_number

MV_MAX = 20000                # 전압 값의 허용 범위 0~20000 mV (SPEC 22.2)
CURRENT_MAX_MA = 20000        # 전류 값의 허용 범위 −20000~20000 mA (부호 있음)
EMPTY_MV = 7400               # 2S 보호 전압·자동 켜짐 기준 → 0 % (SPEC 22.1)
FULL_MV = 8400                # 2S 완충 → 100 %
ON_BATTERY_INPUT_MV = 4500    # 입력 전압이 이보다 낮으면 배터리로 동작
LOW_PERCENT = 15              # 이 이하(또는 UPS 의 low 표시)면 배터리 낮음 → 부모 알림
RECOVER_PERCENT = 25          # 이보다 높아지면(또는 충전되면) 다시 알릴 수 있다
STALE_SEC = 600               # 10분 넘게 값이 없으면 "UPS 정보 없음"
NOTE_TITLE = "라즈베리파이 배터리"
FLAG_KEYS = ("charging", "low", "fail")


def initial() -> dict[str, Any]:
    """pi_power 처음 값 (SPEC 22.2 모양 + status·low_notified)."""
    return {"status": "off", "battery_mv": None, "input_mv": None, "current_ma": None,
            "charging": None, "low": None, "fail": None, "percent": None, "on_battery": None,
            "updated_at": None, "low_notified": False}


def _number(p: dict, key: str, lo: int, hi: int, required: bool) -> Optional[int]:
    v = p.get(key)
    if v is None and not required:
        return None
    if not finite_number(v):
        raise ValueError(f"ups_reading 의 {key} 는 숫자여야 해요")
    if not lo <= v <= hi:
        raise ValueError(f"ups_reading 의 {key} 는 {lo}~{hi} 사이여야 해요")
    return int(round(v))


def _flag(p: dict, key: str) -> bool:
    v = p.get(key, False)
    if v is None:
        return False
    if not isinstance(v, bool):
        raise ValueError(f"ups_reading 의 {key} 는 true|false 여야 해요")
    return v


def clean_reading(payload: Any) -> dict[str, Any]:
    """SPEC 22.2 값 확인. 알 수 없는 키(device_id 등)는 버린다."""
    if not isinstance(payload, dict):
        raise ValueError("ups_reading 은 JSON 객체여야 해요")
    out: dict[str, Any] = {
        "battery_mv": _number(payload, "battery_mv", 0, MV_MAX, required=True),
        "input_mv": _number(payload, "input_mv", 0, MV_MAX, required=True),
        "current_ma": _number(payload, "current_ma", -CURRENT_MAX_MA, CURRENT_MAX_MA, required=False),
    }
    for key in FLAG_KEYS:
        out[key] = _flag(payload, key)
    return out


def percent(battery_mv: Optional[int]) -> Optional[int]:
    if battery_mv is None:
        return None
    ratio = (battery_mv - EMPTY_MV) / (FULL_MV - EMPTY_MV)
    return int(round(min(1.0, max(0.0, ratio)) * 100))


def low_now(pp: dict) -> bool:
    pct = pp.get("percent")
    return bool(pp.get("low")) or (pct is not None and pct <= LOW_PERCENT)


def _recovered(pp: dict) -> bool:
    pct = pp.get("percent")
    return bool(pp.get("charging")) or (not pp.get("low") and pct is not None and pct > RECOVER_PERCENT)


def updated(old: Optional[dict], reading: dict, now_iso: str) -> dict[str, Any]:
    """새 값을 넣은 새 pi_power (old 는 고치지 않는다)."""
    base = {**initial(), **(old or {})}
    new = {**base, **reading, "status": "ok", "updated_at": now_iso,
           "percent": percent(reading["battery_mv"]), "on_battery": reading["input_mv"] < ON_BATTERY_INPUT_MV}
    if _recovered(new):
        new["low_notified"] = False
    return new


def should_notify(pp: dict) -> bool:
    return low_now(pp) and not pp.get("charging") and not pp.get("low_notified")


def low_note(pp: dict) -> str:
    """부모 알림 문장 (SPEC 22.2)."""
    pct = pp.get("percent")
    about = f"(약 {pct}%)" if pct is not None else ""
    return f"Temi 위 라즈베리파이 배터리가 얼마 안 남았어요{about}. 충전기를 꽂아 주세요."


def stale(pp: Optional[dict], now: datetime) -> Optional[dict]:
    """값이 STALE_SEC 넘게 안 왔으면 status 만 "stale" 로 바꾼 새 dict. 바꿀 것이 없으면 None."""
    if not pp or pp.get("status") != "ok" or not pp.get("updated_at"):
        return None
    try:
        age = (now - parse_iso(pp["updated_at"])).total_seconds()
    except (TypeError, ValueError):
        return None
    return {**pp, "status": "stale"} if age > STALE_SEC else None
