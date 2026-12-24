"""시드 데이터와 데모 시나리오 (SPEC 8절)."""
from __future__ import annotations

import copy
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from . import battery, book_catalog, picture_books, pi_power, room_air
from . import toys as toy_config
from .clock import KST, hhmm, iso

SCENARIOS = ("normal", "occlusion", "missing_toy")

# 기존 호출 규약을 유지하되 두 시연판은 줄거리 대신 실제 쪽별 본문을 쓴다.
BOOK_SYNOPSIS = {title: picture_books.numbered_text(title) for title in picture_books.PAGES}
SEED_QUIZ = {title: picture_books.questions_for(title) for title in picture_books.TOPICS}
SEED_BOOK = "구름빵"     # 시드 독서 퀴즈의 기본 책 — 책 고르기(SPEC 4.4.2) 전에는 이 책으로 둔다 (고를 책에 없으면 첫 책)

LOCATIONS: list[dict[str, str]] = [
    {"id": "home_base", "label": "홈베이스"},
    {"id": "entrance", "label": "현관"},
    {"id": "toy_box", "label": "정리 구역 정면"},
    {"id": "toy_box_side", "label": "정리 구역 측면 관찰점"},
    # 바구니 1·2·3 앞 (SPEC 11.1): 위치 키 = "toy_" + 받침 reader_id
    {"id": "toy_box1", "label": "1번 바구니 앞"},
    {"id": "toy_box2", "label": "2번 바구니 앞"},
    {"id": "toy_box3", "label": "3번 바구니 앞"},
    {"id": "reading", "label": "독서 구역"},
    {"id": "kitchen_watch", "label": "주방 안전문 관찰 위치"},
    {"id": "living", "label": "거실"},
    {"id": "child_room", "label": "아이 방"},
    {"id": "test_spot", "label": "테스트 위치"},   # 2026-11-24 사용자가 Temi 에 저장한 시험용 위치
]
LOCATION_IDS = {loc["id"] for loc in LOCATIONS}
# "여기"로 돌아오기 (SPEC 12.3): 로봇 보고(robot_arrived/failed) 전용 위치. 부모 원격 이동 목록·아이 go 대상에는 없다.
HERE = "here"
HERE_LABEL = "아까 그 자리"
REPORT_LOCATION_IDS = LOCATION_IDS | {HERE}


def _load_tags() -> dict[str, str]:
    """장난감 태그 UID. 환경변수 TAG_<ID> 또는 config/tags.json 으로 교체 가능."""
    tags = {"bear": "04A1B2C3", "dino": "04D4E5F6", "rabbit": "04A7B8C9"}
    cfg = Path(__file__).resolve().parent.parent / "config" / "tags.json"
    if cfg.exists():
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
            for k, v in data.items():
                if k in tags and isinstance(v, str):
                    tags[k] = v.upper()
        except Exception:
            pass
    for k in list(tags):
        env = os.getenv(f"TAG_{k.upper()}")
        if env:
            tags[k] = env.upper()
    return tags


WEEKDAY_KO = "월화수목금토일"


def _date_label(d) -> str:
    return f"{d.month}월 {d.day}일 {WEEKDAY_KO[d.weekday()]}요일"


def _contact_env(name: str, default: Optional[str]) -> Optional[str]:
    """CALL_CONTACT_* 값. 비었거나 none/mock/off 면 None(실제 통화 안 함 → 모의, SPEC 15.2)."""
    raw = os.getenv(name)
    v = (raw if raw is not None else (default or "")).strip()
    if not v or v.lower() in ("none", "null", "mock", "off"):
        return None
    return v[:40]


def _call_contacts() -> dict[str, Optional[str]]:
    return {"parent": _contact_env("CALL_CONTACT_PARENT", "admin"), "second": _contact_env("CALL_CONTACT_SECOND", None)}


def initial_weather(provider: Optional[str] = None, place: Optional[str] = None) -> dict[str, Any]:
    """weather 초기 상태 (SPEC 14.2). 공급자가 off 면 status off, 아니면 첫 값을 기다리는 loading."""
    p = (provider or os.getenv("WEATHER_PROVIDER", "open-meteo") or "open-meteo").strip().lower()
    return {"status": "off" if p == "off" else "loading", "place": place or os.getenv("WEATHER_PLACE", "안산") or "안산",
            "updated_at": None, "now": None, "today": None, "tomorrow": None, "air": None, "error": None,
            "error_at": None}   # error_at: 마지막 실패 시각 — 실패 직후 또 물으면 다시 가져오지 않는다


PERSON_SENSOR_VALUES = ("unknown", "on", "off")
# safety.person_sensor 값이 어디서 왔는가: 기기가 알림(person_sensor cmd) | 감지 결과가 와서 미루어 앎(person_detected — 시뮬레이터 토글 등)
SENSOR_SRC_DEVICE = "device"
SENSOR_SRC_DETECT = "detect"


def carry_over(old: Optional[dict], fresh: dict) -> dict:
    """리셋해도 이어 가는 바깥 데이터: 날씨(SPEC 14.2), Temi 화면이 알린 temi 연락처 목록(call.available, SPEC 15.2),
    사람 감지기가 켜져 있는지(safety.person_sensor, SPEC 16.3 — 시나리오가 아니라 기기 사실), 라즈베리파이 UPS 배터리(pi_power, SPEC 22.2),
    Temi 배터리(robot.battery, SPEC 23.3 — 자동 복귀 표시 auto_at 만 지운다, 미룬 충전 charge_pending 은 잇지 않는다),
    방 공기·공기청정기 플러그 상태(room_air, SPEC 20.3 — pending_line·window_asked_at 은 지운다).
    감지기 값은 기기가 알린 것(person_sensor cmd)만 잇는다: 시뮬레이터 「사람 감지」로 생긴 "on"까지 이으면, 리셋 뒤 사람이
    없는 상태(person_present=false)에서 안전 단어가 통째로 무시된다 → "unknown"으로 되돌린다 (리뷰 뒤 보강).
    연락처 설정(call.contacts)은 env 값으로 다시 시작한다."""
    if isinstance(old, dict):
        if isinstance(old.get("weather"), dict):
            fresh["weather"] = copy.deepcopy(old["weather"])
        if isinstance(old.get("pi_power"), dict):
            fresh["pi_power"] = copy.deepcopy(old["pi_power"])
        bat = battery.carry((old.get("robot") or {}).get("battery"))
        if bat is not None:
            fresh["robot"]["battery"] = bat
        if isinstance((old.get("robot") or {}).get("bridge"), dict):      # 붙어 있는 로봇 화면은 리셋해도 그대로다 (SPEC 26)
            fresh["robot"]["bridge"] = copy.deepcopy(old["robot"]["bridge"])
        air = room_air.carry(old.get("room_air"))       # 방 공기·공기청정기 (SPEC 20.3) — 미룬 말·창문 질문만 지운다
        if air is not None:
            fresh["room_air"] = air
        avail = (old.get("call") or {}).get("available")
        if isinstance(avail, list):
            fresh["call"]["available"] = copy.deepcopy(avail)
        cam = old.get("camera_person") or {}
        for key in ("auto_greet", "preview"):             # 시험하는 사람이 정한 설정 — 리셋해도 잇는다 (SPEC 17)
            if isinstance(cam.get(key), bool):
                fresh["camera_person"][key] = cam[key]
        if cam.get("present") is True:
            # 웹캠 앞에 사람이 있음(기기 사실)도 잇는다 — 사람 인식 판단(Store.person_tracker)은 리셋되지 않아 계속 보이는 동안
            # 다시 알리지 않는다. 지우면 child_in_view 가 사람이 떠났다 돌아올 때까지 어긋난다 (2026-12-18 리뷰 반영)
            for key in ("present", "since", "faces", "bodies"):
                fresh["camera_person"][key] = cam.get(key)
        safety = old.get("safety") or {}
        if isinstance(safety.get("door_entrance_open"), bool):
            # 현관문은 실제 문 상태 — 리셋해도 잇는다. 잊으면 열린 채 리셋했을 때 문 패널이 다시 보낸 '열림'이
            # 닫힘 → 열림으로 보여 귀가 맞이가 저절로 시작된다 (2026-12-18, 귀가 맞이는 현관문으로만)
            fresh["safety"]["door_entrance_open"] = safety["door_entrance_open"]
        sensor = safety.get("person_sensor")
        if sensor in PERSON_SENSOR_VALUES and safety.get("person_sensor_src") == SENSOR_SRC_DEVICE:
            fresh["safety"]["person_sensor"] = sensor
            fresh["safety"]["person_sensor_src"] = SENSOR_SRC_DEVICE
    return fresh


def build_state(scenario: str = "normal", now: datetime | None = None) -> dict[str, Any]:
    """SPEC 4절 형식의 초기 상태(dict)를 만든다."""
    if scenario not in SCENARIOS:
        scenario = "normal"
    now = now or datetime.now(tz=KST)
    tomorrow = now.astimezone(KST).date() + timedelta(days=1)
    tags = _load_tags()
    child_name = os.getenv("DEMO_CHILD_NAME", "지우")
    goal = int(os.getenv("DEMO_GOAL_POINTS", "60") or 60)
    reward = os.getenv("DEMO_REWARD", "게임 20분")

    camera = {"occluded_front": False, "occluded_side": False, "floor_toy_ids": []}
    if scenario == "occlusion":
        camera["occluded_front"] = True
    elif scenario == "missing_toy":
        camera["floor_toy_ids"] = ["rabbit"]   # 3번 상자 장난감 — 이름은 설정을 따른다 (SPEC 24)

    st = _build(scenario, now, _toy_entries(tags, toy_config.load_toys()), child_name, goal, reward, camera, tomorrow)
    st["books"] = book_catalog.load_books()      # 집에 있는 책 목록 (SPEC 4.4.2) — 리셋하면 config/books.json 을 다시 읽는다
    st["quests"] = [_with_book_choices(q, book_catalog.default_titles(st)) for q in st["quests"]]
    from .wording import kid_title
    for q in st["quests"]:
        q["kid_title"] = kid_title(st, q)
    return st


def _with_book_choices(q: dict, choices: list[str]) -> dict:
    """시드 독서 퀴즈(q_book)에 고를 책을 붙인 새 dict (SPEC 4.4.2). 시작하면 Temi 가 이 중에 뭘 읽을지 묻는다.
    고를 책이 한 권이면 묻지 않고 그 책으로."""
    if q.get("id") != "q_book" or not choices:
        return q
    book = SEED_BOOK if SEED_BOOK in choices else choices[0]
    if len(choices) == 1:
        return dict(q, book_title=book, subtitle=f"『{book}』 읽고 퀴즈 3문제")
    return dict(q, book_title=book, book_choices=list(choices), subtitle=book_catalog.choice_subtitle(choices))


def _toy_entries(tags: dict[str, str], names: dict[str, dict]) -> list[dict[str, Any]]:
    """state.toys (SPEC 4·24): id·집 바구니는 고정, 이름·생김새는 toys.load_toys(config/toys.json·TOY_NAME_*)."""
    return [{"id": tid, "name": names[tid]["name"], "look": names[tid]["look"], "tag_uid": tags[tid],
             "home_box": toy_config.HOME_BOX[tid], "status": "waiting", "rescued_at": None}
            for tid in toy_config.TOY_IDS]


def _build(scenario, now, toys, child_name, goal, reward, camera, tomorrow) -> dict[str, Any]:
    return {
        "version": 1,
        "scenario": scenario,
        "day": now.astimezone(KST).date().isoformat(),
        "now": hhmm(now),
        "now_iso": iso(now),
        "seq": 0,
        "child": {"name": child_name, "age": int(os.getenv("DEMO_CHILD_AGE", "8") or 8),
                  "age_band": os.getenv("DEMO_AGE_BAND", "lower") if os.getenv("DEMO_AGE_BAND", "lower") in ("preschool", "lower", "upper") else "lower"},
        "phase": "idle",
        "overlay": None,
        "mood": None,
        "active_quest_id": None,
        "score": {
            "today": 0,
            "confirmed": 0,
            "goal": goal,
            "reward": reward,
            "reward_granted": False,
            "bonus_log": [],
            "bonus_rules": {"self_start": 5, "before_deadline": 5, "no_hint_correct": 3, "combo": 5},
            "combo_ready": False,
        },
        "quests": [
            {
                "id": "q_toy", "type": "toy_rescue", "title": "장난감 구조대",
                "subtitle": "친구 3마리를 상자로 구해 줘",
                "points": 30, "deadline": "17:00", "order": 1, "status": "pending",
                "reason_changed": None, "points_earned": 0, "started_at": None, "finished_at": None,
                "toy_ids": list(toy_config.TOY_IDS), "time_limit_sec": 300, "est_min": 5,
                "self_started": False, "partial_reason": None, "mini": None,
            },
            {
                "id": "q_book", "type": "reading_quiz", "title": "독서 퀴즈",
                "subtitle": "『구름빵』을 읽고 퀴즈 3문제",
                "points": 30, "deadline": "18:00", "order": 2, "status": "pending",
                "reason_changed": None, "points_earned": 0, "started_at": None, "finished_at": None,
                "book_title": "구름빵", "registered": True, "est_min": 10,
                "self_started": False, "partial_reason": None, "mini": None,
            },
        ],
        "toys": toys,
        "toy_rescue": {"rescued": 0, "total": 3, "timer_ends_at": None, "observation": None, "wrong_box_last": None,
                       "guide": None,   # 바구니 안내 대상 {"toy_id","box"} (SPEC 11.2)
                       "help": None},   # '못 찾겠어' 같이 찾기 중인 장난감 {"toy_id","at"} (SPEC 11.5)
        "quiz": {
            "book_title": "구름빵", "cover_verified": False, "questions": [],
            "idx": 0, "correct": 0, "hint_used": [False, False, False], "wrong_count": [0, 0, 0],
            "listening": False, "last_feedback": None, "reread_requested": False,
        },
        "refusal": {"count": 0, "last_reason": None, "break_ends_at": None, "pending_suggestion": None, "resume_phase": None,
                    "mode": None, "pick": None, "tiny": None, "break_kind": None, "mood_suggested": False,
                    "classify_turn": None,    # 가장 최근에 LLM 에 맡긴 거절 분류의 dialog.turn (SPEC 16.1)
                    "wait_turn": None},       # 이유 화면에서 "천천히 말해 줘"를 마지막으로 말한 dialog.turn (16.1 보강)
        "supplies": {"date": tomorrow.isoformat(), "date_label": _date_label(tomorrow), "step": None, "source": None,
                     "transcript": "", "told_at": None, "items": [], "notified": False},
        "robot": {"location": "home_base", "moving_to": None, "camera_on": False, "remote_connected": False, "remote_by": None,
                  "task": None,    # 말로 시킨 이동·동작 {"kind","to","step","at"} (SPEC 12.2)
                  "lead": None,    # 주방 안전문이 닫힌 뒤 앞장서 돌아가기 {"to","step":"pending"|"going","at","en_route"} (SPEC 13.3)
                  "wake": None,    # "헤이 테미"가 들린 방향 {"direction": 0~359, "at"} — '날 봐'가 그쪽으로 돈다 (SPEC 16.4, 실험)
                  # Temi 배터리 {level 0~100, charging, updated_at, auto_at} | None — 브리지 0.6 battery 이벤트 (SPEC 23.3).
                  # 실제 장치 값이라 리셋해도 이어 간다 (carry_over). auto_at: 배터리 부족 자동 복귀를 한 시각 (23.5)
                  "battery": None,
                  # 로봇 Temi 화면이 알린 앱 정보 {version, drive, call} | None(로봇 화면이 안 붙어 있음) — 기기 사실이라 리셋해도 잇는다 (SPEC 26)
                  "bridge": None,
                  # 부모 방향 조작: 누르기 시작·끝에만 바뀐다 {on, why, at} (SPEC 26.1, 한 명령마다 바뀌지 않는다)
                  "drive": {"on": False, "why": None, "at": None},
                  "charge_pending": None},   # 바빠서 미룬 충전하러 가기 {"by": child|parent|sim|auto, "at"} — 30분 지나면 버림 (23.2)
        "call": {"status": "none", "with": None, "started_at": None, "message_recorded": None, "stickers": [],
                 "chain": [], "chain_idx": 0, "chain_log": [], "recording": None, "auto": False,
                 # 실제 영상통화 (SPEC 15): 체인 자리별 temi 연락처("admin"|이름|None=모의), Temi 화면이 알린 연락처 목록,
                 # 지금 단계의 실제 통화 {session, who, state, at, attempt, …} | None, 울릴 때마다 1씩 느는 번호
                 "contacts": _call_contacts(), "available": [], "native": None, "attempt": 0,
                 # 누가 건 통화인가 child|parent|door_alert|auto|incoming (parent·door_alert 는 실제 통화만 — SPEC 26),
                 # outcome: 그 통화가 안 된 까닭 {result, reason, text} | None
                 "by": None, "outcome": None, "listen_before": None},
        "parent": {
            "eta": "19:00", "delay_min": 0,
            "approvals": [],
            "notifications": [],
            "messages": [],
            "reorder_preview": None,
            "second_guardian": "아빠",
            "settings": {"no_go_zone": "욕실", "danger_door": "주방 안전문", "safety_word": "살려주세요"},
        },
        # 카메라 사람 인식 (SPEC 17): present = 웹캠에 사람이 보이는가(서버가 판단) — 앞에 아이가 있음(대화 지표, LLM 맥락 child_in_view),
        # preview = Temi 화면 오른쪽 위에 카메라 미리보기를 보일지. auto_greet 는 호환용으로 남긴 값이고 쓰지 않는다
        # (2026-12-18 사용자 결정: 귀가 맞이는 현관문으로만, 카메라는 귀가 맞이를 시작하지 않는다)
        "camera_person": {"present": False, "since": None, "faces": 0, "bodies": 0, "auto_greet": False, "preview": True},
        "safety": {
            # 현관문 None = 서버가 막 켜져 아직 모름 — 문 패널의 첫 보고는 기준으로만 둔다 (h_door, 2026-12-18 리뷰 반영)
            "door_kitchen_open": False, "door_entrance_open": None, "person_present": False,
            "arrival_pending_at": None,    # 미뤄 둔 귀가 맞이(현관문이 열렸지만 그때 못 함)의 시각 — 풀리면 tick 이 시작, 10분 지나면 버림
            # 현관 확인 door_visitor (2026-12-18 사용자 결정): 아이가 집에 있는 동안 현관문이 열렸다 — {step: going|asking|waiting|alert,
            # started_at, approval_id, return_to, prev_overlay, quiet, heard, alert_at, alert_why, temi_connected, guard_due} | None
            # (state._visitor_start)
            "visitor": None,
            "arrived_at": None,            # 귀가 맞이를 시작한 시각 — 60초 안에 문이 다시 열리면 같은 귀가로 본다
            "leave_said_at": None,         # 아이가 "나갈게"·"놀이터 갔다 올게"라고 한 시각 — 60초 안에 문이 열리면 외출 알림
            "door_reopened_at": None,      # 귀가 맞이 60초 안에 문이 다시 열린 시각 — 그 뒤 60초 안의 "나갈게"도 외출 알림
            "child_out_at": None,          # 아이가 나간 시각 — 다음 열림은 낯선 방문이 아니라 같은 외출·돌아옴으로 본다
            "home_greeting": None,         # 안전 화면·통화 때문에 아직 못 한 엄마 귀가 인사 {text, at}
            # 사람 감지기가 실제로 켜져 있는가 "unknown"|"on"|"off" — "on"일 때만 안전 단어에 사람 감지 조건을 건다 (SPEC 16.3)
            "person_sensor": "unknown",
            "person_sensor_src": None,     # "device"(기기가 알림 — 리셋해도 이어 감) | "detect"(감지 결과로 미루어 앎) | None
            # 안전 단어 1회째 뒤 화면 띠·듣기를 이 시각(iso)까지 — 2회째·긴급·20초 뒤 None (SPEC 16.3)
            "word_prompt_until": None,
            "impacts": [], "impact_stage": 0, "safety_mode": False, "safety_mode_since": None,
            "safety_word_hits": [],
            "emergency": {"active": False, "stage": 0, "started_at": None, "connected": False},
            "resume_phase": None,
            # 주방 안전문 반복 안내 (SPEC 13.1): {started_at, arrived_at, reminders, last_at, out_at, return_to,
            #                                  moved, parent_notified, door_asked} | None
            "danger": None,
        },
        "camera": camera,
        # 가위바위보·묵찌빠 (SPEC 19.2): {kind, stage, round, score:{child,temi}, last:{child,temi,result}|None, attacker, idle_since}
        # | None. Temi 의 다음 손은 여기 넣지 않는다 — 서버 안(state.PRIVATE_KEY, Store.private)에만 둔다.
        "game": None,
        "weather": initial_weather(),   # 바깥 날씨·미세먼지 (SPEC 14.2) — 리셋해도 이어 간다 (carry_over)
        # 라즈베리파이 UPS 배터리 (SPEC 22.2): status off(값 없음)|ok|stale(10분 넘게 값 없음) — ok 가 아니면 화면에 "UPS 정보 없음".
        # 실제 장치 값이라 리셋해도 이어 간다 (carry_over)
        "pi_power": pi_power.initial(),
        # 방 공기 센서·공기청정기 플러그 (SPEC 20.3): status off(값 없음)|ok|stale(5분 넘게 값 없음). purifier.provider 는
        # main.Store 가 plug.PlugService 값으로 채운다. 바깥 데이터·실제 장치 상태라 리셋해도 이어 간다 (carry_over)
        "room_air": room_air.initial(),
        "dialog": {"temi_says": "지우가 오면 알려 줘!", "child_said": None, "listening": False, "thinking": False,
                   # pending_offer: 전화 제안 {"kind":"call","who","text"} (SPEC 10.9) |
                   #                퀘스트 제안 {"kind":"quest","quest_id","text","declined":[…],"line"} (SPEC 16.2)
                   "choices": [], "pending_offer": None, "praise_idx": {},
                   "offer_exhausted": False,    # 퀘스트 제안을 모두 거절했다 — 또 "아니"면 처음 제안을 되풀이하지 않고 이유를 묻는다
                   "offer_tail_turn": None,     # 대답 뒤에 제안 꼬리를 마지막으로 붙인 turn — 매 대답마다 재촉하지 않게 (16.2 보강)
                   "look_hint_at": None,        # '날 봐' 긴 안내("'헤이 테미, 날 봐' 하고 불러 줘")를 마지막으로 한 시각 (16.4 보강)
                   "push_away": [],             # "저리 가"·"너 싫어"를 들은 시각(iso) — 10분 안 3번이면 부모 알림 (SPEC 18.4)
                   "push_away_notified_at": None,   # 위 알림을 마지막으로 보낸 시각 — 10분에 한 번까지
                   "history": [],   # 최근 대화 8개 {who: child|temi, text, at} (SPEC 12.4)
                   "memo": None,    # converse 놀이 기억 {text, at} — 수수께끼 정답 등, 말하지 않음 (SPEC 14.5)
                   "turn": 0,       # 아이 말 번호(안전 상황·부모 원격이 시작될 때도 올린다) — 늦게 온 converse 결과를 버리는 데 쓴다
                   "dev_hint": "sim에서 '사람 감지'를 보내면 귀가 맞이가 시작돼요"},
        "llm": {"provider": os.getenv("LLM_PROVIDER", "anthropic"), "status": "ok", "last_error": None, "calls": 0},
        "log": [],
        "report": None,
    }
