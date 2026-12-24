"""방 공기·공기청정기 말 (SPEC 20.5) — LLM 없이 규칙으로 읽는다.

- purifier_command(text): "공기청정기 켜 줘/틀어 줘/꺼 줘" → True(켜기) | False(끄기) | None. 말끝이 부탁·명령일 때만이다:
  "켜져 있어?"(상태 묻기)·"켰어"(지난 일)·"켜래"·"켜라고 했어"(남의 말)·"켜지 마"(하지 말라는 말)는 아니다.
- purifier_question(text): "공기청정기 켜져 있어?"·"공기청정기 돌아가?" — 공기청정기 상태를 묻는 말.
- room_air_question(text): "방 공기 어때?"·"집 공기"·"여기 공기"·"안 공기" — 방 안 공기를 묻는 말(날씨 질문 꼴, 14.3).
  "공기 어때?"·"미세먼지 어때?"처럼 방·집·여기가 없으면 바깥 질문(14.3)이다.
- purifier_negated(text): "끄지 마"·"켜면 안 돼"·"안 켜도 돼" — 하지 말라는 말 (LLM purifier intent 도 이것으로 다시 본다).
- window_closed(text): "닫았어"·"닫았어요"·"닫았다"·"창문 닫았어"(앞에 "응"·"벌써"·"내가" 같은 대답 낱말은 된다) — "창문 닫아 줄래?"의
  대답 (3분 안인지는 state.py 가 본다). "현관문 닫았어"·"가방 닫았어"처럼 다른 것을 닫았다는 말은 아니다.
어떤 결과도 실행 지시가 아니다. 켜고 끌 수 있는지(플러그 연결·방 공기 등급)는 state.py 가 정한다.
"""
from __future__ import annotations

import re
from typing import Optional

from . import intents

_PURIFIER = r"(?:공기\s*청정기|청정기)"
_FILL = r"(?:(?:을|를|좀|다시|빨리|얼른|한\s*번|지금|이제)\s*)*"
_ON_VERB = r"(?:켜|틀어|돌려|작동\s*시켜)"
_OFF_VERB = r"(?:꺼|끄자|끌래)"
# 부탁·명령 말끝 ("켜 줘", "켜 줄래?", "켜 줄 수 있어?", "켜 주세요", "꺼 버려")
_TAIL = r"(?:\s*(?:줘요|줘|줄래요|줄래|주세요|주라|줄\s*수\s*있어요|줄\s*수\s*있어|줄\s*수\s*있니|줄\s*수\s*있을까|봐요|봐|라|자|요|버려))*"
_END = r"\s*[?!.~…]*\s*$"
_CMD = re.compile(_PURIFIER + r"\s*" + _FILL + r"(?P<verb>" + _ON_VERB + r"|" + _OFF_VERB + r")" + _TAIL + _END)
_STATE_ASK = re.compile(_PURIFIER + r"\s*(?:이|가|은|는|도)?\s*(?:지금\s*)?"
                        r"(?:켜져|꺼져|켜졌|꺼졌|돌아가|돌아\s*가|작동\s*(?:해|하|중|돼|되)|움직)")
_STATE_NOT = re.compile(r"있었|었어|었다|었는데|(?:대|래|래요|대요)\s*[?!.~]*\s*$|라고|랬|댔")
_ROOM = re.compile(r"(?:방|집|여기|실내|(?<![가-힣])안)(?:\s*안)?\s*(?:의|에|에서|은|는|이|도)?\s*"
                   r"(?:공기(?!\s*청정기)|미세\s*먼지|초미세\s*먼지|초미세)")
# "닫았어" 앞에는 대답 낱말("응"·"벌써"·"내가")과 창문·창만 온다 — "현관문 닫았어"·"가방 닫았어"·"주방 문 닫았어"는
# 창문 대답이 아니다(13.2 주방 문 안내·준비물 가방 퀘스트와 겹치지 않게).
_WINDOW_LEAD = r"(?:(?:응|어|웅|엉|네|예|그래|알았어|알겠어|지금|벌써|이미|방금|아까|다|내가|나|제가|저)[\s,.!~]*)*"
_WINDOW = re.compile(r"^\s*" + _WINDOW_LEAD + r"(?:(?:창문|창)\s*(?:을|를|도|은|다)?\s*)?(?:다\s*)?닫았(?:어요|어|다|지|는데|음)?"
                     r"\s*[!.~…]*\s*$")
# 켜지·끄지 말라는 말 ("공기청정기 끄지 마"·"켜면 안 돼"·"안 켜도 돼") — 규칙 명령도 LLM purifier intent 도 켜고 끄지 않는다
_NEGATED = re.compile(r"(?:켜|끄|꺼|틀|돌리)\s*지\s*(?:마|말)|(?:켜|끄|꺼|틀|돌리)\s*면\s*안\s*(?:돼|되)"
                      r"|(?:^|\s)(?:안|못)\s*(?:켜|꺼|끄|틀어|돌려)")
_WINDOW_NOT = re.compile(r"(?:안|못)\s*닫|아직|닫았어\s*\?|닫았니|닫았냐|닫았나")
WINDOW_MAX_LEN = 16           # "닫았어" 대답으로 읽는 말의 최대 길이(공백 뺀 글자 수) — 긴 이야기는 아니다


def _flat(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def purifier_negated(text: str) -> bool:
    """켜지·끄지 말라는 말인가 (규칙 명령과 LLM purifier intent 가 같은 정의를 쓴다, SPEC 20.5 "아이 명령과 같은 규칙")."""
    return bool(_NEGATED.search(text or ""))


def purifier_command(text: str) -> Optional[bool]:
    """켜기 True · 끄기 False · 아니면 None."""
    if purifier_negated(text):
        return None
    m = _CMD.search((text or "").strip())
    if not m:
        return None
    return not re.fullmatch(_OFF_VERB, m.group("verb"))


def purifier_question(text: str) -> bool:
    t = (text or "").strip()
    return bool(_STATE_ASK.search(t)) and not _STATE_NOT.search(t) and purifier_command(t) is None


def room_air_question(text: str) -> bool:
    """방 안 공기를 묻는 말: 14.3 의 미세먼지·공기 질문 꼴이고 방·집·여기·안 낱말이 공기·미세먼지 앞에 있다."""
    q = intents.weather_question(text)
    return bool(q and q.get("topic") == "air" and _ROOM.search(text or ""))


def window_closed(text: str) -> bool:
    t = (text or "").strip()
    if not t or len(_flat(t)) > WINDOW_MAX_LEN or _WINDOW_NOT.search(t):
        return False
    return bool(_WINDOW.search(t))
