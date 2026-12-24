"""현관 확인 door_visitor (2026-12-18 사용자 결정, 팀 확정 전 반영안) — 말·낱말 규칙·시간 판단만. 상태는 고치지 않는다.

아이가 집에 있는 동안(phase 가 idle·parent_home 이 아님) 현관문이 닫힘 → 열림이면 state.py 가 이 흐름을 연다:
Temi 가 "잠깐 누가 왔는지 보고 올게"라고 하고 현관으로 가서 "누구세요? 엄마예요?"라고 묻고, 부모 앱에는 확인 카드
(approval type door_visitor, [아니에요] [제가 왔어요])가 간다. 부모가 [제가 왔어요]를 누르거나, 귀가 예정 시각 ±20분 안에
"엄마 왔어"·"아빠야" 같은 말을 들으면 엄마 귀가(parent_home), [아니에요]이거나 DOOR_VISITOR_TIMEOUT_SEC(기본 60초) 안에
확인이 없으면 경계(alert): 아이 곁으로 돌아가 같이 있자고 하고 부모에게 위험 알림 + 자동 영상통화(112 는 모의).
경계는 말로 풀리지 않는다 — 부모 앱의 [제가 왔어요]·[경계 풀기]로만 끝난다.
"나갈게"·"놀이터 갔다 올게"를 문이 열리기 전후 60초 안에 들으면 방문이 아니라 아이 외출로 부모에게만 알린다.
"""
from __future__ import annotations

import logging
import math
import os
import re
from datetime import datetime
from typing import Optional

from . import wording
from .clock import combine_today

logger = logging.getLogger("temiquest.door_visitor")

APPROVAL_TYPE = "door_visitor"
ANSWERS = ("home", "not_home", "clear")      # 부모 cmd door_visitor {answer}
STEPS = ("going", "asking", "waiting", "alert")
TIMEOUT_ENV = "DOOR_VISITOR_TIMEOUT_SEC"
DEFAULT_TIMEOUT_SEC = 60
ETA_WINDOW_MIN = 20          # 말만으로 엄마 귀가로 보는 때: 귀가 예정 시각 ±20분
LEAVE_WINDOW_SEC = 60        # "나갈게"와 현관문 열림이 이 안이면 아이 외출
ARRIVAL_GRACE_SEC = 60       # 귀가 맞이를 시작한 뒤 이 안에 문이 다시 열리면 같은 귀가로 본다 (드나들며 문을 다시 여닫음)
HEARD_MAX = 40               # 부모 앱에 보이는 '들은 말' 길이

GO_LINE = "잠깐 누가 왔는지 보고 올게, 여기 있어!"
ASK_LINE = "누구세요? 엄마예요?"
WAIT_LINE = "엄마한테 물어보고 있어. 조금만 기다려 줘."
ALERT_LINE = "어른이 올 때까지 나랑 같이 있자. 문 쪽으로 가지 마."
ALERT_STAY_LINE = "엄마가 확인해 줄 때까지 나랑 같이 있자."
CLEAR_LINE = "엄마가 괜찮대! 이제 하던 거 하자."
LEAVE_REPLY_LINE = "알았어, 조심히 다녀와!"

BACK_LINE = "어서 와! 잘 다녀왔어?"

NOTE_TITLE = "현관문"
HOME_TITLE = "귀가 확인"
OUT_TITLE = "외출"
BACK_TITLE = "외출 뒤 귀가"
ALERT_TITLE = "현관문 확인 안 됨"
CARD_OPTIONS = ["아니에요", "제가 왔어요"]
PARENT_HOME_REASON = "엄마가 와서 여기까지 했어요"
RESULT_LABEL = {"parent_home": "집에 왔어요", "not_parent": "아니라고 함", "child_out": "아이가 나갔어요", "cleared": "경계를 풀었어요"}

# "엄마 왔어"·"엄마야"·"아빠예요"·"엄마 오셨어"·"엄마다" — 왔다고 잘라 말하는 끝말만 받는다(허용 목록). 실기기 음성 인식은 '?'를
# 거의 붙이지 않으므로 "엄마 왔으면 좋겠어"·"엄마 왔나 봐"·"엄마 왔을까"·"엄마 오셨니"는 끝말로 거른다. "엄마다"는 붙여 쓴 것만 —
# "엄마 다 했어"의 '다'는 다른 말이다. 부정("엄마 안 왔어")·지난 일("엄마 왔다 갔어")·남의 엄마·물음도 아니다.
_WHO = re.compile(r"(엄마|아빠|어머니|아버지)")
_ARRIVED = re.compile(
    r"(?:엄마|아빠|어머니|아버지)(?:"
    r"\s*(?:가|께서|이)?\s*(?:(?:돌아|다녀)?\s*(?:왔|오셨)(?:어|어요|다|네|네요|구나|습니다)|와써|와써요|오심)(?![가-힣])"
    r"|\s*(?:야|이야|예요|에요|이에요|입니다)(?![가-힣])"
    r"|요(?![가-힣])|다\s*(?:$|[.!~,]))")
_NOT_ARRIVED = re.compile(r"아니|안\s*왔|안\s*와|못\s*와|못\s*왔|아직|올\s*거|오래|온대|온다고|오면|와야|다고|라고|왔대|"
                          r"갔|아까|어제|언제|어디|좋겠|친구|옆집|\?")
# "나갈게"·"놀이터 갔다 올게"·"다녀올게"·"밖에 나갔다 올게" — 지금 자기가 나간다고 잘라 말하는 꼴만 받는다(허용 목록).
# 바람("나가서 놀고 싶어"·"나갈래")·허락("나가서 놀아도 돼")·남의 이야기("택배 아저씨 나간다")·나중 일("내일 …")·부정·물음은 아니다
_COME_BACK = r"(?:올게|올께|오겠)"
_LEAVE = re.compile(rf"나갈게|나갈께|^(?:(?:나|나는|난)\s+)?(?:(?:이제|지금)\s+)?나간다[.!~\s]*$|나갔다\s*{_COME_BACK}|"
                    rf"(?:나가서|놀이터\s*(?:에\s*)?가서)\s*(?:놀게|놀께|놀(?:다가?|고)\s*{_COME_BACK})|다녀올게|다녀올께|다녀오겠습니다|"
                    rf"놀이터\s*(?:에\s*)?(?:갈게|갈께|갔다\s*{_COME_BACK})|"
                    rf"밖에\s*놀러\s*(?:갈게|갈께|갔다\s*{_COME_BACK})")
_NOT_LEAVE = re.compile(r"(?:안|못)\s*나(?:가|갈|간|갔)|나가지\s*마|나가면\s*안|안\s*갈|못\s*가|주방|부엌|방에서|화장실|"
                        r"방\s*(?:에\s*)?(?:다녀|갔다)|(?<!집)에서\s*나(?:가|갈|간|갔)|게임|싶|돼|라고|면\s*나갈|내일|모레|이따|나중|주말|\?")
_warned: set[str] = set()


def _warn_once(msg: str) -> None:
    if msg not in _warned:
        _warned.add(msg)
        logger.warning(msg)


def timeout_sec() -> int:
    """확인을 기다리는 초 (env DOOR_VISITOR_TIMEOUT_SEC, 기본 60). 부를 때마다 읽는다(.env 는 import 뒤에 읽힌다).
    양의 유한한 숫자가 아니면 경고 한 번 남기고 기본값."""
    raw = (os.getenv(TIMEOUT_ENV) or "").strip()
    if not raw:
        return DEFAULT_TIMEOUT_SEC
    try:
        v = float(raw)
    except ValueError:
        v = math.nan
    if math.isfinite(v) and v >= 1:
        return int(round(v))
    _warn_once(f"{TIMEOUT_ENV}={raw!r} 는 1 이상의 숫자가 아니라서 기본값 {DEFAULT_TIMEOUT_SEC} 를 써요")
    return DEFAULT_TIMEOUT_SEC


def wait_text(secs: int) -> str:
    """60 → '1분', 90 → '90초', 120 → '2분'."""
    return f"{secs // 60}분" if secs % 60 == 0 else f"{secs}초"


def parent_words(text: str) -> Optional[str]:
    """엄마·아빠가 왔다는 말이면 "엄마"|"아빠", 아니면 None (어머니→엄마, 아버지→아빠)."""
    t = (text or "").strip()
    if not t or _NOT_ARRIVED.search(t) or not _ARRIVED.search(t):
        return None
    who = _WHO.search(t).group(1)
    return "아빠" if who in ("아빠", "아버지") else "엄마"


def leaving_words(text: str) -> bool:
    """아이가 밖에 나간다는 말인가 (규칙만, 보수적으로)."""
    t = (text or "").strip()
    return bool(t and _LEAVE.search(t) and not _NOT_LEAVE.search(t))


def within_eta(eta: Optional[str], now: datetime, window_min: int = ETA_WINDOW_MIN) -> bool:
    """귀가 예정 시각(parent.eta "HH:MM", 늦어짐 포함) ±window_min 분 안인가. 모르면 False (말만으로는 확인하지 않는다)."""
    if not eta:
        return False
    try:
        at = combine_today(str(eta), now)
    except (TypeError, ValueError):
        return False
    return abs((now - at).total_seconds()) <= window_min * 60


def approval(ap_id: str, at_hm: str, secs: int, going: bool = True) -> dict:
    """부모 앱 확인 카드 (approvals 맨 앞). 버튼은 기존 승인 카드 그대로: 첫 버튼 declined(아니에요), 둘째 approved(제가 왔어요).
    going=False: Temi 화면이 서버에 붙어 있지 않아 현관에 보내지 못했다."""
    now = "Temi가 현관에 가서 확인하고 있어요." if going else "Temi와 연결이 끊겨서 현관에 가지 못했어요."
    return {"id": ap_id, "type": APPROVAL_TYPE, "title": f"현관문이 열렸어요 {at_hm}. 지금 오셨어요?",
            "detail": f"{now} {wait_text(secs)} 안에 확인이 안 되면 아이 곁을 지키고 전화를 걸어요.",
            "status": "pending", "created_at": at_hm, "options": list(CARD_OPTIONS), "result": None}


def open_note(at_hm: str) -> str:
    return f"현관문이 열렸어요 {at_hm}. 지금 오셨어요?"


def blocked_note(at_hm: str, why: str) -> str:
    return f"현관문이 열렸어요 {at_hm}. Temi는 지금 {why} 현관에 가지 않았어요."


def alert_note(at_hm: str, declined: bool, tail: str) -> str:
    """tail: 전화를 어떻게 하는지 — 걸지 않은 전화를 걸었다고 하지 않는다 (remote_call.alert_plan, SPEC 26.3)."""
    why = "아니라고 하셔서" if declined else "확인이 없어서"
    return f"현관문이 열렸는데 확인이 안 돼요 ({at_hm}, {why}). {tail}"


def out_note(name: str, at_hm: str) -> str:
    return f"{wording.subject(name)} 나갔어요 {at_hm}"


def back_note(name: str, at_hm: str) -> str:
    """외출한 뒤의 열림 — 누구인지 본 것은 아니라서 '것 같아요'."""
    return f"현관문이 열렸어요 {at_hm}. {wording.subject(name)} 돌아온 것 같아요."


def home_line(who: str, name: str, done_n: int, today: int) -> str:
    """엄마 귀가 인사 + 오늘 한 일 (부모에게 하는 말이라 높임말)."""
    head = f"{who} 왔다! 다녀오셨어요!"
    if done_n <= 0:
        return f"{head} 오늘은 아직 끝낸 퀘스트가 없어요."
    return f"{head} 오늘 {wording.topic(name)} 퀘스트 {done_n}개를 해서 {today}점을 모았어요."


def home_note(at_hm: str, by_voice: bool, done_n: int, today: int) -> str:
    how = " (아이 말로 확인)" if by_voice else ""
    return f"{at_hm} 집에 오신 걸 확인했어요{how}. 오늘 {today}점 · 퀘스트 {done_n}개"
