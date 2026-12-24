"""독서 퀴즈 보기: 4지선다와 O/X (2026-12-18 사용자 요청 — 화면의 보기를 누르거나 소리 내어 읽어서 답한다).

- 보기와 정답은 서버가 가진다. 보기를 고르면 LLM 없이 바로 채점한다.
- 보기에 없는 말("하늘로 날아갔어")은 None — 부른 쪽이 예전처럼 LLM 으로 채점한다.
- 문항 순서는 picture_books.TOPICS·story_books.TOPICS 와 같다. 『산타가 어렸을 때』는 줄거리를 확인하지 못해 보기를 만들지 않았다
  (말로 하는 열린 질문 그대로).
"""
from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass
from typing import Optional

OX_LABELS = ("O", "X")
GUIDE = {"choice": "보기에서 골라서 읽어 줘!", "ox": "맞으면 오, 틀리면 엑스!"}
MIN_SIMILAR = 0.62      # 음성 인식이 조금 틀려도 받아 주는 닮은 정도
MIN_MARGIN = 0.15       # 둘째로 닮은 보기와 이만큼은 차이 나야 한다


@dataclass(frozen=True)
class OptionSpec:
    kind: str                       # "choice" | "ox"
    options: tuple[str, ...]
    answer: int                     # options 의 자리 (0부터)
    ask: Optional[str] = None       # 보기에 맞춘 질문. 없으면 원래 질문 그대로

    def attach(self, question: dict) -> dict:
        extra = {"kind": self.kind, "options": list(self.options), "answer": self.answer, "tried": []}
        return {**question, **extra, **({"ask": self.ask} if self.ask else {})}


def _choice(options: tuple[str, ...], answer: int, ask: Optional[str] = None) -> OptionSpec:
    return OptionSpec("choice", options, answer, ask)


def _ox(statement: str, is_true: bool) -> OptionSpec:
    return OptionSpec("ox", OX_LABELS, 0 if is_true else 1, statement)


SPECS: dict[str, tuple[OptionSpec, ...]] = {
    "80일 세계일주": (
        _choice(("숨바꼭질", "내기", "노래자랑", "낚시"), 1),
        _choice(("낙타", "기린", "코끼리", "타조"), 2),
        _ox("포그 아저씨는 마지막에 내기에서 이겼다.", True),
    ),
    "구름빵": (
        _choice(("쿨쿨 잠이 들었어", "몸이 작아졌어", "노래를 불렀어", "하늘로 떠올랐어"), 3, "구름빵을 먹은 고양이 남매는 어떻게 됐을까?"),
        _ox("고양이 남매가 나뭇가지에서 가져온 건 풍선이다.", False),
        _choice(("아빠", "할머니", "선생님", "친구"), 0),
    ),
    "수박 수영장": (
        _choice(("사과 속", "수박 속", "호박 속", "참외 속"), 1),
        _choice(("종이배", "나뭇잎", "수박 씨앗", "커다란 공"), 2, "아이들이 튜브 대신 탄 건 뭐였을까?"),
        _ox("이 이야기는 추운 겨울에 일어난 일이다.", False),
    ),
}

_NUMBER_WORDS = (("1", "일", "첫", "첫번째", "하나"), ("2", "이", "두", "두번째", "둘"),
                 ("3", "삼", "세", "세번째", "셋"), ("4", "사", "네", "네번째", "넷"))
_NUMBER_TAIL = r"(?:번째|번)?(?:이야|이요|야|요|이에요|예요|입니다)?"
_O_WORDS = frozenset(("오", "오오", "o", "oo", "0", "5", "동그라미", "맞아", "맞아요", "맞다", "맞았어", "참", "응", "네", "예", "그래", "정답"))
_X_WORDS = frozenset(("엑스", "액스", "엑쓰", "x", "xx", "가위표", "곱하기", "틀려", "틀려요", "틀렸어", "틀렸어요", "틀리다", "거짓",
                      "아니", "아니야", "아니요", "아니에요", "아냐", "안맞아"))
_ENDING = re.compile(r"(?:이에요|예요|입니다|이요|이야|야|요)$")
_LEAD = re.compile(r"^(?:정답은|정답|답은|답|음+|어+|나는|난)")
_REJECT = ("말고", "아닌", "아니라", "몰라", "모르")


def attach(title: Optional[str], questions: list[dict]) -> list[dict]:
    """정해 둔 보기가 있는 책이면 문항마다 보기를 붙인 새 목록. 없으면 그대로."""
    specs = SPECS.get(title or "")
    if not specs or len(specs) != len(questions):
        return questions
    return [spec.attach(q) for spec, q in zip(specs, questions, strict=True)]


def ask_text(question: dict) -> str:
    return question.get("ask") or question["q"]


def spoken(question: dict) -> str:
    """Temi 가 읽을 질문: 질문 + 답하는 법."""
    guide = GUIDE.get(question.get("kind") or "")
    return f"{ask_text(question)} {guide}" if guide else ask_text(question)


def _key(text: Optional[str]) -> str:
    s = unicodedata.normalize("NFC", text or "").lower()
    return "".join(ch for ch in s if ch.isalnum())


def _pick_ox(said: str) -> Optional[int]:
    for word in (said, _ENDING.sub("", said)):
        if word in _O_WORDS:
            return 0
        if word in _X_WORDS:
            return 1
    return None


def _pick_number(said: str, count: int) -> Optional[int]:
    for i, words in enumerate(_NUMBER_WORDS[:count]):
        if any(re.fullmatch(re.escape(w) + _NUMBER_TAIL, said) for w in words):
            return i
    return None


def _pick_similar(said: str, keys: list[str]) -> Optional[int]:
    scores = sorted(((difflib.SequenceMatcher(None, said, k).ratio(), i) for i, k in enumerate(keys)), reverse=True)
    best, second = scores[0], scores[1]
    return best[1] if best[0] >= MIN_SIMILAR and best[0] - second[0] >= MIN_MARGIN else None


def pick(question: dict, text: Optional[str]) -> Optional[int]:
    """아이가 읽은 보기의 자리(0부터). 보기를 읽은 말이 아니거나 둘 이상이면 None."""
    options = question.get("options") or []
    said = _LEAD.sub("", _key(text)) or _key(text)
    if not options or not said:
        return None
    if question.get("kind") == "ox":
        return _pick_ox(said)
    if any(w in said for w in _REJECT):
        return None
    number = _pick_number(said, len(options))
    if number is not None:
        return number
    keys = [_key(o) for o in options]
    named = [i for i, k in enumerate(keys) if k in said]
    if named:
        return named[0] if len(named) == 1 else None
    return _pick_similar(_ENDING.sub("", said), keys)


def mark_tried(questions: list[dict], idx: int, option: int) -> list[dict]:
    """고른 오답을 표시한 새 목록 (화면이 흐리게 보여 준다)."""
    return [{**q, "tried": [*(q.get("tried") or []), option]} if i == idx else q for i, q in enumerate(questions)]
