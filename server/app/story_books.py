"""집에 있는 영어 그림책 두 권의 한국어 독서 퀴즈 (SPEC 4.4.2, 2026-12-18 사용자 결정).

- 질문·힌트·칭찬은 한국어로만 한다. 책 본문은 옮기지 않는다 — 문항은 우리가 쓴 짧은 한국어 사실(fact)에만 기댄다.
- 답(ref)·힌트·모의 채점 낱말은 서버가 가진다. LLM 은 문항마다 정해 둔 표현 셋 중 하나를 고르고, 채점은 정답 여부만 낸다.
- 『80일 세계일주』: 쥘 베른 원작의 널리 알려진 줄거리(내기·인도의 코끼리·하루를 벌어 이긴 결말). 어스본 64쪽 판에도 같은
  장면이 있는지는 팀이 실물 책으로 확인한다.
- 『산타가 어렸을 때』: 출판사·도서관 기록에서 줄거리와 장 수를 확인하지 못했다(확인된 것: Scholastic 2003, Hello Reader!
  Chapter Book, 산타클로스가 어렸을 때의 이야기, 쪽수 표기 없음). 그래서 열린 질문(open) — 책 이야기를 자기 말로 성의 있게 말하면
  정답으로 본다.
- 쪽수는 없다(인쇄 시연판만 쪽수가 있다) — 다시 읽기는 "그 부분만"으로 안내한다.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Optional

# 열린 질문에서 대답이 아닌 말 — 공백 없이 견준다
NON_ANSWER_WORDS = ("몰라", "모르", "몰랑", "글쎄", "기억안", "기억이안", "생각안", "생각이안", "까먹", "안읽", "못읽", "안봤", "못봤")
OPEN_MIN_CHARS = 2     # 열린 질문 대답의 최소 글자 수 (공백·문장부호 빼고) — "응"·"어" 같은 군말은 대답이 아니다
# 이 말 하나뿐이면 대답이 아니다 ("재미있는 게 없어"는 대답이다)
FILLER_ANSWERS = ("응", "어", "음", "아", "네", "예", "웅", "흠", "음음", "어어", "아니", "응응", "그냥", "없어", "없는데", "재미없어", "다", "몰라요")
# 모의 채점의 부정·망설임 (공백 없이): 낱말 바로 앞의 '안'·'못', 뒤의 '아니'·'않'·'못', 바로 뒤의 '는지'·'나'(이겼는지·이겼나)
NEGATION_BEFORE = ("안", "못")
NEGATION_AFTER = ("아니", "않", "못")
UNSURE_AFTER = ("는지", "나")


@dataclass(frozen=True)
class StoryTopic:
    ref: str                        # 채점용 참조 답 (아이에게 말하지 않음)
    hint: str
    fact: str                       # 채점 근거 — 우리가 쓴 한국어 사실 한 줄
    questions: tuple[str, ...]      # 첫 표현이 기본(LLM 실패 때)
    keywords: tuple[str, ...] = ()  # 모의 채점 낱말 (공백 없이)
    open: bool = False              # 열린 질문 — 성의 있는 대답이면 정답

    def render(self, question: str) -> dict:
        if question not in self.questions:
            raise ValueError("정해 두지 않은 퀴즈 문항")
        return {"q": question, "ref": self.ref, "hint": self.hint}


TOPICS: dict[str, tuple[StoryTopic, ...]] = {
    "80일 세계일주": (
        StoryTopic("친구들과 80일 안에 세계를 돌 수 있다고 내기를 했다", "이기면 돈을 받기로 하고 누구 말이 맞는지 겨루는 거야.",
                   "포그 아저씨는 클럽 친구들과 80일 안에 세계를 한 바퀴 돌 수 있다고 내기를 하고 여행을 떠났다.",
                   ("포그 아저씨가 세계 일주를 떠난 건 친구들과 무엇을 했기 때문일까?",
                    "포그 아저씨는 친구들이랑 뭘 하고 여행을 떠났어?",
                    "80일 안에 세계를 돌 수 있다고 말한 포그 아저씨는 친구들과 무엇을 했지?"),
                   ("내기", "겨루", "돈을걸", "돈걸")),
        StoryTopic("코끼리", "코가 아주 길고 귀가 커다란 동물이야.",
                   "포그 아저씨 일행은 인도에서 코끼리를 타고 숲을 지나갔다.",
                   ("인도에서 포그 아저씨는 어떤 동물을 타고 갔을까?",
                    "포그 아저씨가 인도에서 탄 동물은 뭐였어?",
                    "인도의 숲을 지날 때 포그 아저씨 일행은 어떤 커다란 동물을 탔지?"),
                   ("코끼리",)),
        StoryTopic("동쪽으로 돌아서 하루를 벌어 내기에서 이겼다", "해가 뜨는 동쪽으로 계속 가면 날짜가 하루 빨라져. 그래서 시간이 남았어!",
                   "런던에 돌아온 포그 아저씨는 하루 늦은 줄 알았지만, 동쪽으로 돌아서 하루를 벌었다는 걸 알고 내기에서 이겼다.",
                   ("포그 아저씨는 마지막에 내기에서 이겼을까, 졌을까?",
                    "하루 늦은 줄 알았던 포그 아저씨는 마지막에 어떻게 됐어?",
                    "늦은 줄 알았던 포그 아저씨가 내기에서 이길 수 있었던 까닭은 뭘까?"),
                   ("이겼", "이긴", "이김", "동쪽", "하루를벌", "하루벌", "하루가남", "하루빨")),
    ),
    "산타가 어렸을 때": (
        StoryTopic("책 속 어린 산타의 모습을 자기 말로", "책 속 그림을 떠올려 봐. 어린 산타는 뭘 하고 있었어?",
                   "산타클로스가 어렸을 때의 이야기다(줄거리는 확인하지 못함).",
                   ("어린 산타는 어떤 아이였어?",
                    "산타가 어렸을 때 어떤 아이였는지 말해 줄래?",
                    "책에서 어린 산타는 어떤 아이였는지, 기억나는 모습을 하나 말해 줄래?"),
                   open=True),
        StoryTopic("책에서 재미있었던 장면을 자기 말로", "그림이 제일 많이 기억나는 장면을 떠올려 봐.",
                   "산타클로스가 어렸을 때의 이야기다(줄거리는 확인하지 못함).",
                   ("이 책에서 제일 재미있었던 장면은 뭐야?",
                    "어떤 장면이 제일 재미있었어?",
                    "이 책에서 가장 기억에 남는 장면 하나를 골라서 말해 줄래?"),
                   open=True),
        StoryTopic("이야기의 끝을 자기 말로", "책의 맨 마지막 그림을 떠올려 봐.",
                   "산타클로스가 어렸을 때의 이야기다(줄거리는 확인하지 못함).",
                   ("이야기는 어떻게 끝났어?",
                    "마지막에 어떻게 됐는지 말해 줄래?",
                    "책 마지막 장면에서 어떤 일이 있었는지 말해 줄래?"),
                   open=True),
    ),
}


def _key(text: Optional[str]) -> str:
    s = unicodedata.normalize("NFC", text or "")
    return "".join(ch for ch in s if ch.isalnum()).lower()


def story_title(title: Optional[str]) -> Optional[str]:
    """띄어쓰기·책괄호가 달라도 같은 책으로. 부분 일치는 하지 않는다."""
    key = _key(title)
    return next((name for name in TOPICS if key and _key(name) == key), None)


def questions_for(title: str, forms: Optional[list[str]] = None) -> list[dict]:
    """정해 둔 문항. forms 가 없으면 기본 표현, 있으면 문항마다 그 표현(정해 둔 것만 — 아니면 ValueError)."""
    topics = TOPICS[title]
    if forms is None:
        forms = [t.questions[0] for t in topics]
    return [t.render(f) for t, f in zip(topics, forms, strict=True)]


def find_topic(title: Optional[str], question: str) -> Optional[StoryTopic]:
    book = story_title(title)
    if not book:
        return None
    return next((t for t in TOPICS[book] if question in t.questions), None)


def effort_answer(answer: str) -> bool:
    """열린 질문의 대답이 성의 있는 대답인가: 모르겠다·안 읽었다·군말이 아니고 두 글자 이상."""
    a = _key(answer)
    if len(a) < OPEN_MIN_CHARS or a in FILLER_ANSWERS:
        return False
    return not any(w in a for w in NON_ANSWER_WORDS)


def _keyword_said(answer: str, keyword: str) -> bool:
    """문항 낱말을 부정·망설임 없이 말했나 — "안 이겼어"·"못 이겼어"·"이긴 거 아니야"·"이겼는지"·"이겼나"는 아니다."""
    i = answer.find(keyword)
    while i >= 0:
        before, after = answer[max(0, i - 1):i], answer[i + len(keyword):]
        if before not in NEGATION_BEFORE and not after.startswith(UNSURE_AFTER) \
                and not any(w in after for w in NEGATION_AFTER):
            return True
        i = answer.find(keyword, i + 1)
    return False


def mock_correct(topic: StoryTopic, answer: str) -> bool:
    """모의 채점 (LLM 실패 때도): 열린 질문은 성의, 나머지는 문항 낱말 — 모르겠다는 말·부정한 낱말은 정답이 아니다."""
    if topic.open:
        return effort_answer(answer)
    a = _key(answer)
    if any(w in a for w in NON_ANSWER_WORDS):
        return False
    return any(_keyword_said(a, k) for k in topic.keywords)
