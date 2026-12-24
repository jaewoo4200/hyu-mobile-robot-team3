"""방 온습도 (SPEC 20.15, 2026-12-18 사용자 결정, 팀 확정 전 반영안) — 주방 D1 SHT31 값(room_air.temp·hum, 3초마다)으로
아이 질문에 답하고, 건조·눅눅·더움·추움이면 Temi 가 한마디 한다. 상태는 고치지 않고 새 dict 를 돌려준다.

- question(text): "방 몇 도야?"·"방 온도 알려줘"·"방 습해?"·"방 건조해?"·"습도 몇이야?" → "temp" | "hum" | "both" | None.
  방·집·여기 낱말이 없는 "몇 도야?"·"추워?"는 바깥 날씨 질문(SPEC 14.3)으로 둔다. 습도는 바깥 값이 없어서 "습도 몇이야?"도 방으로.
- answer_line(ra, kind, lim): "지금 방은 23도, 습도 23%야. 조금 건조해." — 값이 없거나 5분 넘게 안 왔으면(stale) 센서가 연결 안 됐다고.
  "딱 알맞아"는 말한 온도·습도가 모두 괜찮을 때만.
- updated(old, ra_before, reading, now_iso, lim): room_air.climate 새 값 — 종류마다 조건이 시작된 시각(since)과 연속 횟수(streak).
  값 사이가 5분(room_air.STALE_SEC)보다 길면 처음부터 다시 센다.
- due(cl, ra, now, lim, outdoor_ok): 지금 말할 종류 — 조건이 60초 넘게 이어졌고(시뮬레이터 값 sim 은 연속 2번) 그 종류를 1시간 안에
  말하지 않았고, 미뤄 둔 말에도 없고, 1시간 안에 10분을 넘겨 버린 말도 아니다. 눅눅함은 바깥 공기가 좋음·보통이고 방 공기가 나쁘지
  않고 공기청정기·"창문 닫아 줄래?"와 엇갈리지 않을 때만(창문을 열자고 하므로, _humid_ok).
- line(kinds) · note(kind, ra): Temi 말 · 부모 알림 글.
조건 기준은 env CLIMATE_DRY_HUM(30)·CLIMATE_HUMID_HUM(70)·CLIMATE_HOT_C(28)·CLIMATE_COLD_C(18), 종류마다 말 간격 CLIMATE_EVERY_SEC(3600).
"""
from __future__ import annotations

import copy
import logging
import math
import os
import re
from datetime import datetime
from typing import Any, NamedTuple, Optional

from . import wording
from .clock import parse_iso

logger = logging.getLogger("temiquest.climate")

KINDS = ("hot", "cold", "dry", "humid")       # 같이 말할 때의 순서
HOLD_SEC = 60                  # 조건이 이만큼 이어져야 말한다 (값 하나가 튀어도 말하지 않게)
SIM_STREAK = 2                 # 시뮬레이터 값(device_id sim)은 시간 대신 연속 2번 (room_air.bad_held 와 같은 단축)
SIM_DEVICE_ID = "sim"
GAP_RESET_SEC = 5 * 60         # 값 사이가 이보다 길면(센서가 끊겼다 다시 옴) 이어진 시간을 처음부터 센다 = room_air.STALE_SEC
PENDING_MAX_SEC = 10 * 60      # 화면이 바빠 미룬 말은 10분 안에만 (room_air.PENDING_LINE_MAX_SEC 와 같다)
AFTER_AIR_SEC = 10             # 방 공기(미세먼지) 이야기 바로 뒤에는 이만큼 기다렸다 말한다 — 말이 겹치지 않게
CLOSE_ASK_HOLD_SEC = 30 * 60   # "창문 닫아 줄래?"(방 공기 이야기) 뒤 이만큼은 "창문 열고 환기할까?"를 하지 않는다 (방 공기 이야기 간격과 같다)
NOTE_TITLE = "방 온습도"
UNKNOWN_LINE = "방 온도랑 습도는 지금 몰라. 온습도 센서가 연결 안 돼 있어."
LINES = {"hot": "덥다! 물 마시고 시원하게 있자.", "cold": "쌀쌀해, 겉옷 입자.",
         "dry": "방이 건조해. 물 한 컵 마시자!", "humid": "방이 눅눅해. 창문 열고 환기할까?"}
ENV_NAMES = ("CLIMATE_DRY_HUM", "CLIMATE_HUMID_HUM", "CLIMATE_HOT_C", "CLIMATE_COLD_C", "CLIMATE_EVERY_SEC")


class Limits(NamedTuple):
    dry_hum: float      # 습도 이보다 낮으면 건조 (<)
    humid_hum: float    # 습도 이 이상이면 눅눅 (≥)
    hot_c: float        # 온도 이 이상이면 더움 (≥)
    cold_c: float       # 온도 이 이하면 추움 (≤)
    every_sec: float    # 종류마다 말·부모 알림 간격


DEFAULTS = Limits(30.0, 70.0, 28.0, 18.0, 3600.0)
_warned: set[str] = set()


def _warn_once(msg: str) -> None:
    if msg not in _warned:
        _warned.add(msg)
        logger.warning(msg)


def _env_number(name: str, default: float, lo: float, hi: float) -> float:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        v = float(raw)
    except ValueError:
        v = math.nan
    if math.isfinite(v) and lo <= v <= hi:
        return v
    _warn_once(f"{name}={raw!r} 는 {lo:g}~{hi:g} 숫자가 아니라서 기본값 {default:g} 를 써요")
    return default


def limits() -> Limits:
    """지금 기준. 부를 때마다 env 를 읽는다. 건조 < 눅눅, 추움 < 더움 이 아니면 습도·온도 기준 넷 모두 기본값(간격은 따로)."""
    lim = Limits(_env_number("CLIMATE_DRY_HUM", DEFAULTS.dry_hum, 0, 100),
                 _env_number("CLIMATE_HUMID_HUM", DEFAULTS.humid_hum, 0, 100),
                 _env_number("CLIMATE_HOT_C", DEFAULTS.hot_c, -20, 60),
                 _env_number("CLIMATE_COLD_C", DEFAULTS.cold_c, -20, 60),
                 _env_number("CLIMATE_EVERY_SEC", DEFAULTS.every_sec, 60, 7 * 24 * 3600))
    if lim.dry_hum < lim.humid_hum and lim.cold_c < lim.hot_c:
        return lim
    _warn_once(f"온습도 기준이 서로 맞지 않아요 (건조 {lim.dry_hum}·눅눅 {lim.humid_hum}·추움 {lim.cold_c}·더움 {lim.hot_c}) — 기본값을 써요")
    return DEFAULTS._replace(every_sec=lim.every_sec)


def initial() -> dict[str, Any]:
    """room_air.climate 처음 값. since: 조건이 시작된 시각 · streak: 연속 값 수 · said_at: 그 종류를 말한 시각 ·
    note_at: 그 종류의 부모 알림을 보낸 시각 · dropped_at: 미룬 말을 10분 안에 못 해서 버린 시각 ·
    pending: 화면이 바빠 미룬 말 {"kinds": [...], "at"} | None."""
    return {"since": {k: None for k in KINDS}, "streak": {k: 0 for k in KINDS},
            "said_at": {k: None for k in KINDS}, "note_at": {k: None for k in KINDS},
            "dropped_at": {k: None for k in KINDS}, "pending": None}


def _num(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def conditions(temp: Any, hum: Any, lim: Limits) -> set[str]:
    """지금 값으로 맞는 종류 (값이 없으면 그 쪽은 없음)."""
    t, h = _num(temp), _num(hum)
    out: set[str] = set()
    if t is not None and t >= lim.hot_c:
        out.add("hot")
    if t is not None and t <= lim.cold_c:
        out.add("cold")
    if h is not None and h < lim.dry_hum:
        out.add("dry")
    if h is not None and h >= lim.humid_hum:
        out.add("humid")
    return out


def secs_since(at: Optional[str], now: datetime) -> float:
    if not at:
        return float("inf")
    try:
        return (now - parse_iso(at)).total_seconds()
    except (TypeError, ValueError):
        return float("inf")


def _base(old: Any) -> dict[str, Any]:
    base = initial()
    if isinstance(old, dict):
        for key in ("since", "streak", "said_at", "note_at", "dropped_at"):
            if isinstance(old.get(key), dict):
                base[key] = {k: old[key].get(k, base[key][k]) for k in KINDS}
        base["pending"] = copy.deepcopy(old.get("pending")) if isinstance(old.get("pending"), dict) else None
    return base


def updated(old: Any, prev_updated_at: Optional[str], reading: dict, now: datetime, now_iso: str, lim: Limits) -> dict[str, Any]:
    """새 값을 넣은 새 climate (old 는 고치지 않는다). prev_updated_at: 이 값 앞의 room_air.updated_at — 너무 오래됐으면 다시 센다."""
    base = _base(old)
    gap = secs_since(prev_updated_at, now) > GAP_RESET_SEC
    hit = conditions(reading.get("temp"), reading.get("hum"), lim)
    since = {k: ((base["since"][k] if not gap and base["since"][k] else now_iso) if k in hit else None) for k in KINDS}
    streak = {k: ((0 if gap else int(base["streak"][k] or 0)) + 1 if k in hit else 0) for k in KINDS}
    return {**base, "since": since, "streak": streak}


def held(cl: dict, kind: str, now: datetime, device_id: Optional[str]) -> bool:
    """조건이 이어졌나: 60초 넘게 (시뮬레이터 값은 연속 2번)."""
    if int((cl.get("streak") or {}).get(kind) or 0) < 1:
        return False
    if device_id == SIM_DEVICE_ID:
        return int(cl["streak"][kind]) >= SIM_STREAK
    since = (cl.get("since") or {}).get(kind)
    s = secs_since(since, now)
    return since is not None and math.isfinite(s) and s >= HOLD_SEC


def _humid_ok(ra: dict, outdoor_ok: bool, now: datetime) -> bool:
    """눅눅함을 말해도 되나 — 창문을 열자고 하므로 바깥 공기가 좋음·보통이고 방 공기(미세먼지)가 나쁘지 않을 때만.
    공기청정기가 돌거나(켜는 중 포함) 방금(30분 안) "창문 닫아 줄래?"라고 했거나 그 말을 미뤄 뒀으면 하지 않는다 — 앞뒤가 어긋난다."""
    pur = ra.get("purifier") or {}
    if pur.get("state") == "on" or pur.get("pending") == "on" or ra.get("pending_line"):
        return False
    if min(secs_since(ra.get(k), now) for k in ("announce_at", "window_asked_at")) < CLOSE_ASK_HOLD_SEC:
        return False
    return outdoor_ok and ra.get("grade") not in ("나쁨", "매우 나쁨")


def due(cl: dict, ra: dict, now: datetime, lim: Limits, outdoor_ok: bool) -> list[str]:
    """지금 말할 종류 (KINDS 순서). 값이 ok 가 아니면 없음."""
    if ra.get("status") != "ok":
        return []
    pend = set(((cl.get("pending") or {}).get("kinds")) or [])
    out = []
    for k in KINDS:
        if k in pend or not held(cl, k, now, ra.get("device_id")):
            continue
        if min(secs_since((cl.get(key) or {}).get(k), now) for key in ("said_at", "dropped_at")) < lim.every_sec:
            continue
        if k == "humid" and not _humid_ok(ra, outdoor_ok, now):
            continue
        out.append(k)
    return out


def note_due(cl: dict, kind: str, now: datetime, lim: Limits) -> bool:
    """부모 알림(건조·더움·추움)을 보내도 되나 — 종류마다 1시간에 한 번, 말을 미루거나 버려도 따로 센다."""
    return kind != "humid" and secs_since((cl.get("note_at") or {}).get(kind), now) >= lim.every_sec


def dropped(cl: dict, now_iso: str) -> dict[str, Any]:
    """미룬 말을 버린 새 climate (cl 은 고치지 않는다) — 버린 종류는 시각을 적어 다음 값이 곧바로 또 미루지 않게 한다 (due)."""
    base = _base(cl)
    kinds = (base["pending"] or {}).get("kinds") or []
    return {**base, "dropped_at": {**base["dropped_at"], **{k: now_iso for k in KINDS if k in kinds}}, "pending": None}


def still(kinds: list, ra: dict, cl: dict, outdoor_ok: bool, now: datetime) -> list[str]:
    """미뤄 둔 종류 중 지금 값으로도 맞는 것 (화면이 비었을 때 다시 고른다 — 맞지 않는 말은 하지 않는다)."""
    if ra.get("status") != "ok":
        return []
    return [k for k in KINDS if k in kinds and int((cl.get("streak") or {}).get(k) or 0) > 0
            and (k != "humid" or _humid_ok(ra, outdoor_ok, now))]


def line(kinds: list) -> str:
    return " ".join(LINES[k] for k in KINDS if k in kinds)


def _deg(t: float) -> str:
    return wording.deg(t)


def _pct(h: float) -> str:
    return f"{int(math.floor(h + 0.5))}%"


def note(kind: str, ra: dict) -> Optional[str]:
    """부모 알림 글 (건조·더움·추움). 눅눅함은 Temi 말만. 알림은 말과 따로 나가므로(아이가 없거나 화면이 바쁘면 말은 안 한다)
    "Temi가 …라고 했어요"는 쓰지 않는다."""
    t, h = _num(ra.get("temp")), _num(ra.get("hum"))
    if kind == "dry" and h is not None:
        return f"방 습도가 {_pct(h)}로 낮아요. 가습기를 켜 주시면 좋아요."
    if kind == "hot" and t is not None:
        return f"방 온도가 {_deg(t)}로 높아요."
    if kind == "cold" and t is not None:
        return f"방 온도가 {_deg(t)}로 낮아요."
    return None


# ---------------------------------------------------------------- 아이 질문 (규칙)
# '방'은 낱말 앞이거나 '우리방'·'내방'일 때만 ('방금'·'가방'·'방송'은 아니다). '안'은 방 낱말로 보지 않는다 —
# "오늘 안 추워?"·"안녕, 오늘 추워?"·"안산은 몇 도야?"는 바깥 날씨다("방 안"·"집 안"은 방·집으로 읽는다). '실내화'·'온도계'도 아니다
_ROOM = r"(?:(?:(?<![가-힣])|(?<=우리)|(?<=[내네]))방(?!금|법|향|송|학|귀)|집|여기|실내(?!화)|거실)"
_TEMP_W = r"(?:몇\s*도|온도(?!계)|기온|더워|더운|덥|추워|추운|춥|쌀쌀|따뜻)"
_HUM_W = r"(?:습도|습해|습하|습한|건조|눅눅|축축|온습도)"
_ROOM_TEMP = re.compile(_ROOM + r"[^.!?]{0,8}?" + _TEMP_W)
_ROOM_HUM = re.compile(_ROOM + r"[^.!?]{0,8}?" + _HUM_W)
_HUM_ONLY = re.compile(r"습도|온습도")
_ASK = re.compile(r"\?|몇|어때|어떄|어떻|알려|말해|가르쳐|궁금")
# 바깥·오가는 길 이야기와, 준비물을 알려 주는 말("집에서 따뜻한 물 가져오래")은 방 온습도 질문이 아니다
_NOT = re.compile(r"몇\s*도\s*(?:돌|회전|기울)|각도|물\s*온도|목욕|샤워|체온|열\s*(?:이\s*)?나|어제|아까|지난|"
                  r"[가오]는\s*길|[갈올]\s*때|(?<![가-힣])밖|(?:집|방|문)\s*밖|바깥|날씨|내일|"
                  r"가져|챙기|챙겨|준비물|(?:따뜻한|더운|추운|쌀쌀한)\s*(?:물|옷|겉옷|음료|차|밥|국|양말|장갑)(?![가-힣]*\?)")


def question(text: str) -> Optional[str]:
    """방 온습도 질문이면 "temp" | "hum" | "both", 아니면 None."""
    t = (text or "").strip()
    if not t or len(re.sub(r"\s+", "", t)) > 30 or _NOT.search(t):
        return None
    both = "온습도" in t
    temp = bool(_ROOM_TEMP.search(t))
    hum = bool(_ROOM_HUM.search(t)) or bool(_HUM_ONLY.search(t) and _ASK.search(t))
    if both or (temp and hum):
        return "both"
    if hum:
        return "hum"
    if temp:
        return "temp"
    return None


def known(ra: Optional[dict]) -> bool:
    return bool(ra and ra.get("status") == "ok" and (_num(ra.get("temp")) is not None or _num(ra.get("hum")) is not None))


def answer_line(ra: Optional[dict], kind: str, lim: Limits) -> str:
    """방 온습도 대답 — 값이 있는 것만, 물은 쪽의 한마디(덥다·쌀쌀·건조·눅눅). 물은 쪽이 괜찮으면 같이 말한 다른 쪽을 보고,
    둘 다 괜찮을 때만 '딱 알맞아' — "습도 23%야. 딱 알맞아."라고 하지 않는다."""
    if not known(ra):
        return UNKNOWN_LINE
    t, h = _num(ra.get("temp")), _num(ra.get("hum"))
    if t is not None and h is not None:
        head = f"지금 방은 {_deg(t)}, 습도 {_pct(h)}야."
    elif t is not None:
        head = f"지금 방은 {_deg(t)}야."
    else:
        head = f"지금 방 습도는 {_pct(h)}야."
    hit = conditions(t, h, lim)
    temp_word = "조금 더워." if "hot" in hit else "조금 쌀쌀해." if "cold" in hit else ""
    hum_word = "조금 건조해." if "dry" in hit else "조금 눅눅해." if "humid" in hit else ""
    asked = [w for k, v, w in (("temp", t, temp_word), ("hum", h, hum_word)) if kind in (k, "both") and v is not None]
    if not asked:
        return head                      # 물은 쪽 값이 없다 — 있는 값만 말한다
    tail = " ".join(w for w in asked if w) or temp_word or hum_word or "딱 알맞아."
    return f"{head} {tail}"


def summary(ra: Optional[dict]) -> dict[str, Any]:
    """LLM 맥락용 {"temp", "hum"} (있는 것만, 값이 ok 일 때만)."""
    if not known(ra):
        return {}
    out = {}
    for key in ("temp", "hum"):
        v = _num(ra.get(key))
        if v is not None:
            out[key] = v
    return out


def carry(old: Any) -> dict[str, Any]:
    """리셋해도 잇는 climate — 미룬 말·버린 기록만 지운다(말한 시각은 둬서 리셋해도 1시간 안에 다시 말하지 않는다)."""
    return {**_base(old), "dropped_at": initial()["dropped_at"], "pending": None}
