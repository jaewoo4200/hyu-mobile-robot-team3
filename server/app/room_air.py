"""방 공기 (SPEC 20) — 센서 값 확인·등급·연속 횟수·자동 켜고 끄기 판단·Temi 말·부모 알림 글. 상태는 고치지 않고 새 dict 를 돌려준다.

- initial(): 상태 `room_air` 의 처음 값 (20.3 모양 + pm1·device_id, purifier 에 pending_by·error_kind·power_w·warning·notice_at·mock).
- clean_reading(payload): `env_reading`(POST /api/device/env, 시뮬레이터 가짜 값) 확인 → 깨끗한 값. 잘못되면 ValueError(→ HTTP 400).
  pm25·pm10 필수(0~1000), pm1 은 있으면(0~1000), temp(−20~60)·hum(0~100)은 있으면.
- updated(old, reading, now_iso, exact_iso): 새 값을 넣은 새 room_air — 등급은 14.2 air_grade(나쁜 쪽), 나쁨 이상 연속 횟수와 시작 시각(bad_since),
  마지막 나쁨 값 시각(last_bad_at — 이 둘은 초 아래까지, exact_iso), 좋음이 시작된 시각. 나쁨이 아닌 값이 마지막 나쁨 값에서 10초 넘게 이어지면 사람이 끈 뒤의
  자동 켜기 멈춤(purifier.auto_hold)을 푼다(hold_lifts, 20.12).
- reading_log_kind(old, new, now): 이 값을 상태 로그(200줄)에 남길까 — 첫 값·등급이 바뀐 때만(몇 초마다 쌓이지 않게).
- auto_want(ra, now): 규칙 판단(20.4) "on" | "off" | None — 플러그가 준비됐는지는 보지 않는다(state.py 가 본다).
  켜기는 나쁨 연속 2번 + 10초(bad_held — 보내는 간격 3초·5초·30초와 상관없이 약 10초, 20.12 — 사용자 결정 2026-12-15).
  사람(부모·아이·시뮬레이터·플러그 버튼)이 끈 뒤 방 공기가 나쁜 동안은 자동으로 다시 켜지 않는다(auto_hold, 20.4 보완 —
  나쁘지 않은 값이 10초 넘게 이어져야 풀린다, 20.12).
- bad_for_text(ra, now): 상태 로그 꼬리 "나쁨 10초째"·"나쁨 3분째" (연속 횟수는 보내는 간격에 따라 뜻이 달라서 시간으로).
- stale(ra, now): 5분 넘게 값이 안 왔으면 status "stale"(연속 횟수·나쁨 시작·좋음 시각은 지운다), 아니면 None.
- deferred_line(ra, outdoor_grade): 화면이 비었을 때 미뤄 둔 공기 이야기를 지금 상태로 다시 고른다(더는 맞지 않으면 None).
- carry(old): 리셋해도 이어 가는 값(바깥 데이터·실제 장치 상태) — pending_line·window_asked_at·로그 표시만 지운다.
판단은 규칙이고 LLM 은 켜고 끄지 않는다. 플러그 요청은 main.Store 가 plug.PlugService 로 한다.
"""
from __future__ import annotations

import copy
from datetime import datetime
from typing import Any, Optional

from . import climate as clim
from .clock import parse_iso
from .common import finite_number
from .plug import MIN_W as DEFAULT_MIN_W  # noqa: F401  (state.py 가 씀)
from .plug import MOCK_FAILS, MOCK_POWER_MAX_W, MOCK_ROUTINES, SIGNAL_MODE, UNREACHABLE_ERROR  # noqa: F401
from .weather import air_grade

PM_MAX = 1000.0               # pm 값의 허용 범위 0~1000 ㎍/㎥ (SPEC 20.2)
TEMP_MIN, TEMP_MAX = -20.0, 60.0
HUM_MIN, HUM_MAX = 0.0, 100.0
DEVICE_ID_MAX = 40
STALE_SEC = 5 * 60            # 마지막 값이 이보다 오래되면 stale — 자동 판단을 멈춘다 (SPEC 20.3)
BAD_STREAK = 2                # 나쁨 이상이 이만큼 연속으로 오고 (SPEC 20.4)
BAD_HOLD_SEC = 10             # 첫 나쁨 값부터 이만큼 이어지면 켠다 — 보내는 간격(3초·5초·30초)과 상관없이 약 10초
                              # (SPEC 20.12, 사용자 결정 2026-12-15 — 예전 30초)
BAD_HOLD_JITTER_SEC = 1       # 보내는 시각이 조금 흔들려도(보드 타이머·네트워크) 봐주는 폭 — 3초 간격이면 0·3·6·9초
                              # 값의 9초 값에서, 5초 간격이면 10초 값에서, 30초 간격이면 예전처럼 두 번째 값에서 켠다.
                              # 시각은 초 아래까지 잰다(bad_since·last_bad_at 은 clock.iso_exact) — 9초가 안 돼서는 켜지 않고,
                              # 9초 값이 첫 값에서 9초가 안 돼 도착하면(네트워크로 조금 일찍) 그다음 값(12초)에서 켠다
SIM_DEVICE_ID = "sim"         # 시뮬레이터 가짜 값 — 시간 조건 없이 연속 2번이면 켠다(「나쁨 2번 보내기」 단축 버튼, 20.7·20.12)
HOLD_LIFT_SEC = BAD_HOLD_SEC  # 사람이 끈 뒤 멈춤은 마지막 나쁨 값에서 이만큼(흔들림 1초 봐줌) 나쁘지 않아야 푼다 — 나쁘다고 볼 때와
                              # 같은 길이로 나아졌다고 본다 (20.12, Claude 제안 — 사용자 미확인: 3초 간격이면 부모가 끈 뒤
                              # 약 21초 만에 다시 자동으로 켜질 수 있다, 예전 30초 기준이면 약 57초)
AUTO_OFF_GOOD_SEC = 10 * 60   # 자동으로 켠 것은 '좋음'이 이보다 오래 이어지면 끈다
RETRY_SEC = 2 * 60            # 플러그가 실패한 뒤 자동 재시도는 이만큼 지나서 (다음 값이 올 때)
PENDING_STALE_SEC = 60        # 플러그 답을 이보다 오래 못 받았으면 기다림(pending)을 푼다 (결과가 사라진 경우 대비)
ANNOUNCE_EVERY_SEC = 30 * 60  # 공기 이야기는 30분에 1번까지 (SPEC 20.5)
AIR_NOTE_EVERY_SEC = ANNOUNCE_EVERY_SEC  # 플러그 없이 "방 공기가 나빠요" 부모 알림도 30분에 1번까지 (말 미루기·버리기와 따로 센다)
PENDING_LINE_MAX_SEC = 10 * 60  # 화면이 바빠 미룬 말은 10분 안에만, 그 뒤엔 버린다
READING_LOG_GAP_SEC = 5 * 60  # '등급이 바뀜' 로그 줄은 이만큼에 한 번까지 (등급 경계에서 오르내려도 상태 로그 200줄이 넘치지 않게)
WINDOW_REPLY_SEC = 3 * 60     # "창문 닫아 줄래?" 뒤 이 안의 "닫았어"만 대답한다
NOTICE_EVERY_SEC = 10 * 60    # 아이가 공기청정기를 찾았는데 연결이 안 될 때의 부모 알림은 10분에 한 번까지
BAD_GRADES = ("나쁨", "매우 나쁨")
GOOD_GRADE = "좋음"
READY_PROVIDERS = ("mock", "tapo")
NOT_READY_KINDS = ("auth", "config")
NOTE_TITLE = "방 공기"
PLUG_TITLE = "공기청정기"
PLUG_FAIL_NOTE = UNREACHABLE_ERROR     # "공기청정기 플러그 응답 없음" (SPEC 20.4)

# Temi 말 (SPEC 20.5)
LINE_ON_OUT_BAD = "방 공기가 조금 답답해. 공기청정기 켤게! 밖에도 미세먼지가 많아서 창문 닫아 줄래?"
LINE_ON_OUT_UNKNOWN = "방 공기가 조금 답답해. 공기청정기 켤게! 창문이 열려 있으면 닫아 줄래?"
LINE_ON_OUT_OK = "방 공기가 조금 답답해. 공기청정기 켤게! 창문이 열려 있으면 닫아 줄래? 공기청정기가 더 잘 돌아."
LINE_NO_PURIFIER = "방 공기가 조금 답답해. 창문이 열려 있으면 닫아 줄래?"
WINDOW_THANKS_LINE = "고마워! 이제 공기가 금방 깨끗해질 거야."
ROOM_UNKNOWN_LINE = "방 공기는 아직 몰라. 공기 센서가 연결되면 알려 줄게."
PURIFIER_ON_LINE = "응, 켜져 있어!"
PURIFIER_OFF_LINE = "아니, 꺼져 있어."
PURIFIER_UNKNOWN_LINE = "공기청정기가 켜졌는지 지금은 몰라."
CHILD_ON_LINE = "공기청정기 켤게!"
CHILD_OFF_LINE = "공기청정기 끌게!"
CHILD_KEEP_LINE = "아직 공기가 안 좋아서 조금 더 켜 둘게. 좋아지면 끌게!"
ALREADY_ON_LINE = "이미 켜져 있어!"
ALREADY_OFF_LINE = "이미 꺼져 있어!"
NOT_CONNECTED_LINE = "공기청정기는 지금 연결이 안 돼 있어. 엄마 아빠한테 말해 둘게."
# 부모 알림 (SPEC 20.4·20.6)
NO_POWER_NOTE = ("플러그는 켰는데 공기청정기가 전기를 거의 안 써요. 공기청정기 전원 버튼을 한 번 눌러 두면 다음부터 플러그로 켜져요"
                 "(버튼식 공기청정기는 전원이 들어와도 대기 상태일 수 있어요).")
# 신호 플러그 모드 (SPEC 20.13): 2번을 켜고 끈 뒤 1번 전력으로 확인한 결과 purifier.confirm
CONFIRM_WAITING = "waiting"            # 2번을 바꿨고 PURIFIER_CONFIRM_SEC 뒤 1번 전력을 읽을 차례
CONFIRM_OK = "ok"                      # 켜라고 했더니 전기를 쓴다 / 끄라고 했더니 안 쓴다
CONFIRM_NO_POWER = "no_power"          # 켜라고 했는데 전기를 안 쓴다 (루틴이 안 돌았거나 공기청정기 전원이 없다)
CONFIRM_STILL_ON = "still_on"          # 끄라고 했는데 아직 전기를 쓴다
CONFIRM_ERROR = "error"                # 1번 전력을 못 읽었다
CONFIRM_FAILS = (CONFIRM_NO_POWER, CONFIRM_STILL_ON, CONFIRM_ERROR)
NOT_ON_NOTE = "공기청정기가 켜지지 않았어요. 스마트싱스 루틴을 확인해 주세요."
NOT_OFF_NOTE = "공기청정기가 꺼지지 않았어요. 스마트싱스 루틴을 확인해 주세요."
CONFIRM_NOTES = {CONFIRM_NO_POWER: NOT_ON_NOTE, CONFIRM_STILL_ON: NOT_OFF_NOTE}
METER_FAIL_NOTE = f"{UNREACHABLE_ERROR} (1번, 전력 확인용) — 공기청정기가 정말 도는지 알 수 없어요."
NOT_RUNNING_LINE = "공기청정기를 켜라고 했는데 아직 안 도는 것 같아."
# 20.14: 아이가 켜 달라는데 켜라고 해 둔 공기청정기가 안 돈다 ("이미 켜져 있어"라고 하지 않는다)
CHILD_NOT_RUNNING_LINE = "공기청정기를 켜라고 해 뒀는데 안 도는 것 같아. 엄마 아빠한테 말해 둘게."


def initial_purifier(provider: str = "off") -> dict[str, Any]:
    """auto_hold: 사람이 끈 시각(ISO) — 방 공기가 나쁘지 않은 값이 10초 넘게 이어질 때까지 자동으로 다시 켜지 않는다 (20.4 보완·20.12)."""
    return {"provider": provider, "state": "unknown", "by": None, "since": None, "pending": None, "pending_by": None,
            "error": None, "error_kind": None, "last_try_at": None, "power_w": None, "warning": None, "notice_at": None,
            "mock": None, "auto_hold": None}


def initial(provider: str = "off") -> dict[str, Any]:
    """room_air 처음 값 (SPEC 20.3). status off = 아직 값 없음.
    bad_since: 지금 이어지는 나쁨 이상이 시작된 시각(자동 켜기 10초, 20.12) · last_bad_at: 마지막 나쁨 이상 값의 시각(사람이 끈
    멈춤 풀기 10초, 20.12) · air_note_at: 플러그 없이 "방 공기가 나빠요" 부모 알림을
    보낸 시각 · logged_grade·grade_logged_at: 상태 로그에 마지막으로 남긴 등급과 '등급이 바뀜' 줄을 남긴 시각 (reading_log_kind)."""
    return {"status": "off", "pm25": None, "pm10": None, "pm1": None, "temp": None, "hum": None, "grade": None,
            "device_id": None, "updated_at": None, "bad_count": 0, "bad_since": None, "last_bad_at": None,
            "good_since": None, "purifier": initial_purifier(provider), "window_asked_at": None, "announce_at": None, "pending_line": None,
            "air_note_at": None, "logged_grade": None, "grade_logged_at": None,
            "climate": clim.initial()}   # 방 온습도 행동 (SPEC 20.15) — 조건 시작 시각·말한 시각·미룬 말


def _number(p: dict, key: str, lo: float, hi: float, required: bool) -> Optional[float]:
    v = p.get(key)
    if v is None and not required:
        return None
    if not finite_number(v):                # 아주 큰 정수도 OverflowError 없이 아래 범위 확인에서 400
        raise ValueError(f"env_reading 의 {key} 는 숫자여야 해요")
    if not lo <= v <= hi:
        raise ValueError(f"env_reading 의 {key} 는 {lo:g}~{hi:g} 사이여야 해요")
    return round(float(v), 1)


def clean_reading(payload: Any) -> dict[str, Any]:
    """SPEC 20.2 값 확인. 알 수 없는 키는 버린다."""
    if not isinstance(payload, dict):
        raise ValueError("env_reading 은 JSON 객체여야 해요")
    dev = payload.get("device_id")
    if dev is not None and not isinstance(dev, str):
        raise ValueError("env_reading 의 device_id 는 글자여야 해요")
    return {"device_id": (dev or "").strip()[:DEVICE_ID_MAX] or None,
            "pm25": _number(payload, "pm25", 0, PM_MAX, required=True),
            "pm10": _number(payload, "pm10", 0, PM_MAX, required=True),
            "pm1": _number(payload, "pm1", 0, PM_MAX, required=False),
            "temp": _number(payload, "temp", TEMP_MIN, TEMP_MAX, required=False),
            "hum": _number(payload, "hum", HUM_MIN, HUM_MAX, required=False)}


def is_bad(grade: Optional[str]) -> bool:
    return grade in BAD_GRADES


def _parse_or_none(at: Any) -> Optional[datetime]:
    try:
        return parse_iso(at)
    except (TypeError, ValueError):
        return None


def _bad_since(base: dict, grade: Optional[str], now_iso: str) -> Optional[str]:
    """나쁨 이상이 시작된 시각. 나쁨이 아니면 None. 앞 값도 나쁨이었으면 그 시작 시각을 잇되, 그 시각이 없거나 읽을 수 없거나
    지금보다 뒤면(시계가 뒤로 감) 지금부터 다시 센다 — 이상한 값이 자동 켜기를 앞당기지 않게."""
    if not is_bad(grade):
        return None
    prev, now = _parse_or_none(base.get("bad_since")), _parse_or_none(now_iso)
    if int(base.get("bad_count") or 0) > 0 and prev is not None and now is not None and prev <= now:
        return base["bad_since"]
    return now_iso


def _last_bad_at(base: dict, grade: Optional[str], now_iso: str) -> Optional[str]:
    """마지막 나쁨 이상 값의 시각. 나쁨이면 지금, 아니면 앞 값을 잇는다(나쁨을 본 적 없으면 None). 앞 시각을 읽을 수 없거나
    지금보다 뒤면(시계가 뒤로 감) 지금부터 다시 센다 — 이상한 값이 사람이 끈 멈춤을 앞당겨 풀지 않게."""
    prev = base.get("last_bad_at")
    if is_bad(grade):
        return now_iso
    if prev is None:
        return None
    at, now = _parse_or_none(prev), _parse_or_none(now_iso)
    return prev if at is not None and now is not None and at <= now else now_iso


def hold_lifts(grade: Optional[str], last_bad_at: Optional[str], device_id: Optional[str], now_iso: str) -> bool:
    """사람이 끈 뒤 자동 켜기 멈춤(auto_hold)을 풀까 (20.11·20.12): 나쁨이 아닌 값이고 마지막 나쁨 값에서 10초(흔들림 1초 봐줌)가
    지났다. 30초 간격이면 예전처럼 나쁨이 아닌 첫 값에서, 3·5초 간격이면 경계에서 한 번 잠깐 내려간 값으로는 풀지 않는다.
    나쁨을 본 적 없거나 시뮬레이터 값(sim, 「좋음 보내기」)이면 바로 푼다."""
    if is_bad(grade):
        return False
    if last_bad_at is None or device_id == SIM_DEVICE_ID:
        return True
    at, now = _parse_or_none(last_bad_at), _parse_or_none(now_iso)
    return at is not None and now is not None and (now - at).total_seconds() >= HOLD_LIFT_SEC - BAD_HOLD_JITTER_SEC


def updated(old: Optional[dict], reading: dict, now_iso: str, exact_iso: Optional[str] = None) -> dict[str, Any]:
    """새 값을 넣은 새 room_air (old 는 고치지 않는다). stale 뒤의 첫 값은 연속 횟수·나쁨 시작을 새로 센다(stale 이 지웠다).
    나쁨이 아닌 값이 마지막 나쁨 값에서 10초 넘게 이어지면 사람이 끈 뒤의 자동 켜기 멈춤(auto_hold)을 푼다(hold_lifts) —
    다음 나쁨 연속 2번·10초부터 다시 자동으로 켠다.
    exact_iso: 같은 지금을 초 아래까지 적은 글(clock.iso_exact, 없으면 now_iso) — bad_since·last_bad_at 과 멈춤 풀기는 이것으로
    잰다. 초로 자른 시각을 초 아래까지 있는 지금(c.now)과 견주면 자른 만큼(0~1초) 일찍 켜고 일찍 풀기 때문 (20.12)."""
    exact = exact_iso or now_iso
    base = copy.deepcopy(old) if old else initial()
    grade = air_grade(reading["pm10"], reading["pm25"])
    good_since = (base.get("good_since") or now_iso) if grade == GOOD_GRADE else None
    last_bad_at = _last_bad_at(base, grade, exact)
    pur = base.get("purifier") or initial_purifier()
    if hold_lifts(grade, last_bad_at, reading.get("device_id"), exact):
        pur = {**pur, "auto_hold": None}
    return {**base, **reading, "status": "ok", "grade": grade, "updated_at": now_iso,
            "bad_count": int(base.get("bad_count") or 0) + 1 if is_bad(grade) else 0,
            "bad_since": _bad_since(base, grade, exact), "last_bad_at": last_bad_at, "good_since": good_since,
            "purifier": pur}


def reading_log_kind(old: Optional[dict], new: dict, now: datetime) -> Optional[str]:
    """새 값을 상태 로그(state.log, 200줄 — 부모 앱 귀가 표시·하루 보고·LLM 이 읽는다)에 남길까. 값은 몇 초마다 오므로(20.12)
    값마다 남기면 금방 공기 줄만 남는다. "first": 첫 값·stale 뒤 첫 값 · "change": 마지막으로 남긴 등급과 다르고
    앞의 '바뀜' 줄에서 5분이 지났다 · None: 남기지 않는다. 진단 기록 파일(events-*.jsonl)에는 등급·판단이 바뀔 때와 60초에 한 줄
    따로 남는다(eventlog.EnvThinner, 20.12)."""
    if not old or old.get("status") != "ok":
        return "first"
    if new.get("grade") == old.get("logged_grade") or secs_since(old.get("grade_logged_at"), now) < READING_LOG_GAP_SEC:
        return None
    return "change"


def secs_since(at: Optional[str], now: datetime) -> float:
    if not at:
        return float("inf")
    try:
        return (now - parse_iso(at)).total_seconds()
    except (TypeError, ValueError):
        return float("inf")


def stale(ra: Optional[dict], now: datetime) -> Optional[dict]:
    """값이 STALE_SEC 넘게 안 왔으면 status 만 stale 로 바꾸고 연속 판단 값을 지운 새 dict. 바꿀 것이 없으면 None."""
    if not ra or ra.get("status") != "ok" or secs_since(ra.get("updated_at"), now) <= STALE_SEC:
        return None
    return {**copy.deepcopy(ra), "status": "stale", "bad_count": 0, "bad_since": None, "good_since": None}


def bad_secs(ra: dict, now: datetime) -> float:
    """나쁨 이상이 이어진 초. 시작 시각이 없거나 읽을 수 없거나 지금보다 뒤면 0 (secs_since 와 달리 '아주 오래'로 보지 않는다)."""
    at = _parse_or_none(ra.get("bad_since"))
    if at is None:
        return 0.0
    try:
        return max(0.0, (now - at).total_seconds())
    except TypeError:
        return 0.0


def bad_held(ra: dict, now: datetime) -> bool:
    """자동 켜기 조건 (SPEC 20.4·20.12): 나쁨 이상 연속 2번 이상이고, 첫 나쁨 값부터 10초(흔들림 1초 봐줌) 넘게 이어졌다.
    30초 간격이면 예전처럼 두 번째 값에서, 5초 간격이면 10초 값에서, 3초 간격이면 9초 값에서 켠다. 시뮬레이터 가짜 값(device_id sim)은 시간 조건 없이
    연속 2번 — 「나쁨 2번 보내기」 단축 버튼이 두 값을 한꺼번에 보낸다."""
    if int(ra.get("bad_count") or 0) < BAD_STREAK:
        return False
    if ra.get("device_id") == SIM_DEVICE_ID:
        return True
    return bad_secs(ra, now) >= BAD_HOLD_SEC - BAD_HOLD_JITTER_SEC


def bad_for_text(ra: dict, now: datetime) -> Optional[str]:
    """상태 로그 줄 꼬리 — "나쁨 10초째"·"나쁨 3분째". 나쁨이 아니거나 방금 시작했으면 None."""
    if not is_bad(ra.get("grade")):
        return None
    secs = int(bad_secs(ra, now))
    if secs < 1:
        return None
    return f"나쁨 {secs}초째" if secs < 60 else f"나쁨 {secs // 60}분째"


def ready(pur: dict) -> bool:
    """플러그에 보낼 수 있는가: provider mock·tapo 이고 설정 안 됨·계정 오류가 아니다."""
    return pur.get("provider") in READY_PROVIDERS and pur.get("error_kind") not in NOT_READY_KINDS


def auto_want(ra: dict, now: datetime) -> Optional[str]:
    """규칙 판단 (SPEC 20.4). "on": 나쁨 이상 연속 2번·10초(bad_held)이고 켜져 있지도 켜는 중도 아니고, 사람이 끈 뒤 멈춤(auto_hold)도
    아님. "off": 자동으로 켠 것이고 '좋음'이 10분 넘게 이어짐(끄는 중 아님). 값이 ok 가 아니면 None."""
    if ra.get("status") != "ok":
        return None
    pur = ra["purifier"]
    if bad_held(ra, now) and pur.get("state") != "on" and pur.get("pending") != "on" and not pur.get("auto_hold"):
        return "on"
    if pur.get("by") == "auto" and pur.get("state") == "on" and pur.get("pending") != "off" \
            and ra.get("grade") == GOOD_GRADE and secs_since(ra.get("good_since"), now) > AUTO_OFF_GOOD_SEC:
        return "off"
    return None


def retry_wait(pur: dict, now: datetime) -> bool:
    """앞 시도가 실패했고 아직 2분이 안 됐다 → 자동 재시도는 기다린다 (SPEC 20.4)."""
    return bool(pur.get("error")) and secs_since(pur.get("last_try_at"), now) < RETRY_SEC


def pending_stale(pur: dict, now: datetime) -> bool:
    return bool(pur.get("pending")) and secs_since(pur.get("last_try_at"), now) > PENDING_STALE_SEC


def announce_due(ra: dict, now: datetime) -> bool:
    """새 공기 이야기를 해도 되는가: 미뤄 둔 말이 없고 마지막 이야기에서 30분이 지났다."""
    return not ra.get("pending_line") and secs_since(ra.get("announce_at"), now) >= ANNOUNCE_EVERY_SEC


def note_due(ra: dict, now: datetime) -> bool:
    """플러그 없이 "방 공기가 나빠요" 부모 알림을 보내도 되는가 (30분에 1번 — 화면이 바빠 말을 미루고 버려도 다시 알리지 않는다)."""
    return secs_since(ra.get("air_note_at"), now) >= AIR_NOTE_EVERY_SEC


def announce_line(ready_now: bool, outdoor_grade: Optional[str]) -> str:
    """자동으로 켤 때의 말 (SPEC 20.5). 플러그가 없으면 공기청정기 말을 뺀다. outdoor_grade: 믿을 만한 바깥 등급 또는 None."""
    if not ready_now:
        return LINE_NO_PURIFIER
    if outdoor_grade is None:
        return LINE_ON_OUT_UNKNOWN
    return LINE_ON_OUT_BAD if is_bad(outdoor_grade) else LINE_ON_OUT_OK


def signal_mode(pur: dict) -> bool:
    """신호 플러그 모드인가 (SPEC 20.13 — 상태 purifier.mode 는 이 모드일 때만 있다)."""
    return pur.get("mode") == SIGNAL_MODE


def power_value(w: Any) -> Optional[float]:
    """플러그가 알린 소비 전력(W) — 0~MOCK_POWER_MAX_W 숫자면 소수 한 자리, 아니면 None."""
    if not finite_number(w) or not 0 <= w <= MOCK_POWER_MAX_W:
        return None
    return round(float(w), 1)


def confirm_verdict(expect: Optional[str], is_running: bool) -> str:
    """2번을 켜고(on)·끈(off) 뒤 1번 전력으로 본 결과 (SPEC 20.13)."""
    if expect == "on":
        return CONFIRM_OK if is_running else CONFIRM_NO_POWER
    return CONFIRM_STILL_ON if is_running else CONFIRM_OK


def not_running(pur: dict) -> bool:
    """신호 모드에서 켜라고 했는데(state on) 1번 전력으로 보면 안 돈다(running False, 확인 기다리는 중 아님).
    보통 모드에는 running 키가 없어 늘 False."""
    return pur.get("state") == "on" and pur.get("running") is False and pur.get("confirm") != CONFIRM_WAITING


def running(pur: dict) -> bool:
    """공기청정기가 켜졌거나 켜는 중이다 (연결돼 있고 앞 시도가 실패하지 않았다)."""
    return ready(pur) and not pur.get("error") and (pur.get("state") == "on" or pur.get("pending") == "on")


def deferred_line(ra: dict, outdoor_grade: Optional[str]) -> Optional[str]:
    """화면이 비었을 때 미뤄 둔 공기 이야기를 지금 상태로 다시 고른다 (SPEC 20.5 — 맞지 않는 말은 하지 않는다, 20.1).
    방 공기가 더는 나쁘지 않거나 값을 모르면(stale) None(버린다). 공기청정기가 켜졌거나 켜는 중이면 "켤게" 말,
    아니면(연결 안 됨·플러그 실패) 공기청정기 말을 뺀 말."""
    if not known(ra) or not is_bad(ra.get("grade")):
        return None
    return announce_line(running(ra.get("purifier") or {}), outdoor_grade)


def window_reply_due(ra: dict, now: datetime) -> bool:
    return secs_since(ra.get("window_asked_at"), now) <= WINDOW_REPLY_SEC


def known(ra: Optional[dict]) -> bool:
    return bool(ra and ra.get("status") == "ok" and ra.get("grade"))


def _pm(v: Optional[float]) -> str:
    return str(int(round(v))) if v is not None else "?"


def room_line(ra: Optional[dict]) -> str:
    """"방 공기 어때?" 대답 (SPEC 20.5). 값이 없거나 stale 이면 모른다고."""
    if not known(ra):
        return ROOM_UNKNOWN_LINE
    line = f"방 공기는 '{ra['grade']}'이야(초미세먼지 {_pm(ra.get('pm25'))})."
    pur = ra.get("purifier") or {}
    if not_running(pur):                    # 신호 모드: 켜라고 했는데 전기를 안 쓴다 (20.13) — 돌아간다고 지어내지 않는다
        return f"{line} {NOT_RUNNING_LINE}"
    if pur.get("state") == "on":
        return f"{line} 공기청정기가 돌아가고 있어."
    if pur.get("state") == "off" and ready(pur):
        return f"{line} 공기청정기는 꺼져 있어."
    return line


def indoor_tail(ra: Optional[dict]) -> Optional[str]:
    """바깥 미세먼지 대답 뒤에 붙이는 방 안 한 줄 (값이 ok 일 때만)."""
    return f"방 안은 '{ra['grade']}'이야." if known(ra) else None


def purifier_line(pur: dict) -> str:
    if not_running(pur):
        return NOT_RUNNING_LINE
    state = pur.get("state")
    return PURIFIER_ON_LINE if state == "on" else PURIFIER_OFF_LINE if state == "off" else PURIFIER_UNKNOWN_LINE


def summary(ra: Optional[dict]) -> Optional[dict]:
    """converse 맥락 (SPEC 20.5): 등급·초미세먼지·공기청정기 켜짐. 값이 없거나 stale 이면 None.
    신호 모드에서 켜라고 했는데 안 돌면(not_running) 켜짐이 아니다 — LLM 이 돌아간다고 말하지 않게 (20.13·20.14)."""
    if not known(ra):
        return None
    pur = ra.get("purifier") or {}
    on = False if not_running(pur) else {"on": True, "off": False}.get(pur.get("state"))
    # 방 온도·습도(있는 것만, SPEC 20.15) — LLM 이 방 온습도를 물으면 이 값만 쓴다
    return {"grade": ra["grade"], "pm25": ra.get("pm25"), "purifier_on": on, "purifier_connected": ready(pur), **clim.summary(ra)}


def on_note(ra: dict) -> str:
    return f"방 공기가 나빠져서(초미세먼지 {_pm(ra.get('pm25'))}) 공기청정기를 켰어요."


def no_purifier_note(ra: dict, pur: dict) -> str:
    """플러그가 없거나 쓸 수 없을 때 방 공기가 나쁘다는 부모 알림 (SPEC 20.4)."""
    why = "Tapo 계정 확인이 필요해서 공기청정기를 켜지 못했어요." if pur.get("error_kind") == "auth" \
        else "공기청정기 플러그가 연결돼 있지 않아요."
    return f"방 공기가 나빠요(초미세먼지 {_pm(ra.get('pm25'))}). {why}"


def child_ask_note(who: str, on: bool) -> str:
    """who: 조사까지 붙은 아이 이름 ("지우가")."""
    return f"{who} 공기청정기를 {'켜' if on else '꺼'} 달라고 했는데, 공기청정기 플러그가 연결돼 있지 않아요."


def child_stopped_note(who: str) -> str:
    """신호 모드(20.14): 아이가 켜 달라고 했는데 켜라고 해 둔(2번 켜짐) 공기청정기가 1번 전력으로 보면 안 돈다."""
    return (f"{who} 공기청정기를 켜 달라고 했는데, 켜라고 해 둔 공기청정기가 돌지 않아요. "
            "부모 앱에서 끄고 다시 켜 주세요(그래도 안 되면 스마트싱스 루틴을 확인해 주세요).")


def power_lost_note(meter_fixed: bool) -> str:
    """신호 모드(20.14): 2번은 켜져 있는데 공기청정기가 전원을 잃어 멈췄다 → 서버가 2번을 꺼서 '꺼짐'으로 맞췄다.
    meter_fixed: 1번이 꺼져 있어서 서버가 다시 켰다 / 아니면 서버가 켜진 뒤 처음 읽었을 때 이미 멈춰 있었다(정전 뒤)."""
    why = "전원 플러그(1번)가 꺼져 있어서 다시 켰어요." if meter_fixed \
        else "2번 플러그는 켜져 있는데 공기청정기가 돌지 않아요(정전 뒤일 수 있어요)."
    return (f"{why} 공기청정기는 전원이 돌아와도 저절로 켜지지 않아서 '꺼짐'으로 맞췄어요. "
            "필요하면 다시 켜 주세요(방 공기가 나쁘면 자동으로도 켜요).")


def carry(old: Optional[dict]) -> Optional[dict]:
    """리셋해도 잇는 room_air (SPEC 20.3) — pending_line·window_asked_at 을 지운 새 dict. 없으면 None.
    리셋은 상태 로그도 비우므로 로그 표시(logged_grade·grade_logged_at)도 지운다 — 다음 값이 지금 등급을 한 줄 남긴다.
    air_note_at 은 둔다(리셋해도 부모에게 30분 안에 다시 알리지 않는다)."""
    if not isinstance(old, dict):
        return None
    return {**copy.deepcopy(old), "pending_line": None, "window_asked_at": None, "logged_grade": None,
            "grade_logged_at": None, "climate": clim.carry(old.get("climate"))}   # 온습도 미룬 말도 지운다 (20.15)
