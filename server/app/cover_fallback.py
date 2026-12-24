"""표지를 카메라로 확인하지 못할 때의 규칙 (SPEC 4.4.4, 2026-12-18) — 상태를 바꾸지 않는 값·판단만. 흐름은 state.py.

표지 단계(책은 정했고 표지 확인 전) → 25초 또는 자동 프레임 12장 동안 못 알아봤거나 표지 인식을 쓸 수 없으면
"무슨 책이야? 제목을 말해 줘." → 못 알아들었거나 15초 대답이 없으면 책 버튼 + 「그냥 시작」.
"""
from __future__ import annotations

import re
from typing import Optional

from .book_catalog import norm

AUTO_MAX_TRIES = 12        # 표지 단계마다 자동 프레임을 LLM 에 보내는 횟수 (Temi 화면 COVER_MAX 와 같은 값)
WATCH_SEC = 25             # 이만큼 카메라로 확인하지 못하면 제목을 묻는다
TITLE_WAIT_SEC = 15        # 제목을 물은 뒤 이만큼 대답이 없으면 책 버튼
MOVE_WAIT_SEC = 60         # 독서 구역으로 가는 동안은 세지 않는다 — 도착 보고가 빠져도 이만큼 지나면 센다

ASK_TITLE = "title"        # quiz.cover_ask: 제목을 물은 상태
ASK_BUTTONS = "buttons"    # quiz.cover_ask: 책 버튼을 보인 상태

ASK_LINE = "무슨 책이야? 제목을 말해 줘."
PICK_LINE = "책 버튼을 눌러 줘. 그냥 시작해도 돼!"
MISHEARD_LINE = "잘 못 들었어."
UNSEEN_LINE = "표지가 잘 안 보여."
SKIP_LABEL = "그냥 시작"

# 말로 한 대답은 아는 말로만 이루어졌을 때만 알아들은 것으로 본다 (공백 없이) — 낱말이 들어 있기만 하면 "건너뛰지 마"·"언제 시작해?"·
# "그냥 해적 책이야"·"구름빵 먹고 싶어"까지 대답으로 읽는다. 못 알아들은 말은 책 버튼이 받는다.
FILLER_WORDS = ("응", "어", "음", "아", "네", "그럼", "그러면", "이제", "그냥", "바로", "빨리", "얼른", "테미야", "우리", "나", "내",
                "이거", "그거", "이건", "그건", "책", "표지", "퀴즈", "문제", "이", "은", "는", "가", "을", "를", "도", "요", "좀")
SKIP_WORDS = ("건너뛰자", "건너뛰어", "건너뛰고", "건너뛰고싶어", "건너뛸래", "건너뛸게", "건너뛸까", "넘어가", "넘어가자", "넘어갈래",
              "넘어갈게", "넘어갈까", "그냥시작", "그냥해", "그냥해줘", "그냥하자", "그냥할래", "그냥할게", "바로시작", "바로하자", "바로할래", "시작해",
              "시작해줘", "시작해도돼", "시작하자", "시작하고싶어", "시작할래", "시작할게", "시작할까")
NO_COVER_WORDS = ("없어", "없어서", "없으니까", "없이", "안보여", "안보여서", "못찾겠어", "몰라", "모르겠어")    # "책이 없어 그냥 시작해"
ANSWER_WORDS = ("야", "예요", "에요", "입니다", "라고", "라는", "인데", "인", "것", "거", "같아", "이름", "제목", "로", "으로", "다", "방금",
                "아까", "지금", "오늘", "끝까지", "읽은", "읽었어", "봤어", "할래", "할게", "하자", "하고싶어", "시작", "재밌었어", "재미있었어", "었어", "였어",
                "동안", "동안의")
SWITCH_WORDS = ("말고", "아니고", "아니라", "아니야", "아니", "싫어")     # "구름빵 말고 세계일주" — 책을 여러 권 말했을 때만
ASK_LEAVE_ENDS = ("돼", "돼요", "까", "까요")
LEAD_NO_RE = re.compile(r"^(?:아니야|아니요|아니|아냐)+")                  # "아니 그냥 시작해" — 맨 앞의 '아니'는 앞말을 고치는 말

# quiz.cover_how: 표지를 어떻게 확인했나 → 부모 알림 문장
HOW_NOTICE = {
    "camera": "{name} 표지를 카메라로 확인했어요.",
    "voice": "표지 대신 아이가 말한 제목으로 확인했어요: {name}",
    "manual": "표지 대신 Temi 화면의 책 버튼으로 확인했어요: {name}",
    "skipped": "표지를 확인하지 않고 {name} 퀴즈를 시작했어요.",
    "sim": "{name} 표지를 확인했어요. (시뮬레이터)",
}


def vision_down(llm: dict) -> bool:
    """표지를 볼 수 있는 LLM 이 없다: 모의 공급자(API 키 없음 포함)이거나 마지막 호출이 실패했다."""
    return llm.get("provider") == "mock" or llm.get("status") == "error"


def unseen(result: Optional[dict]) -> bool:
    """사진을 실제로 보지 못한 결과인가 — 모의 응답·호출 실패 대체(seen=False)이거나 빈 결과."""
    return not result or result.get("seen") is False


def made_of(said: str, words: tuple) -> bool:
    """said(공백 없는 말)가 words 를 이어 붙인 말인가."""
    ok = [True] + [False] * len(said)
    for end in range(1, len(ok)):
        ok[end] = any(ok[end - len(w)] and said.startswith(w, end - len(w)) for w in words if len(w) <= end)
    return ok[-1]


def skip_said(text: str) -> bool:
    """"그냥 시작해"·"건너뛰자"·"아니 그냥 시작해"·"책이 없어 그냥 시작해". "건너뛰지 마"·"언제 시작해?"·"시작하기 싫어"는 아니다."""
    said = LEAD_NO_RE.sub("", norm(text))
    if "?" in text and not said.endswith(ASK_LEAVE_ENDS):
        return False                                   # "시작해?"는 묻는 말, "그냥 시작해도 돼?"·"건너뛸까?"는 건너뛰자는 말
    return made_of(said, FILLER_WORDS + NO_COVER_WORDS + SKIP_WORDS) and any(w in said for w in SKIP_WORDS)


def title_said(rest: list[str], several: bool) -> bool:
    """"무슨 책이야?"에 책 이름으로 대답했나 — 책 이름을 뺀 나머지(book_catalog.without_names)가 군말뿐인가. "산타야"·"구름빵 다 읽었어"·
    "세계일주로 시작하자"는 맞고 "구름빵 먹고 싶어"·"구름빵 책이 없어"는 아니다. several: 책을 여러 권 말했다."""
    words = FILLER_WORDS + ANSWER_WORDS + SKIP_WORDS + (SWITCH_WORDS if several else ())
    return all(made_of(LEAD_NO_RE.sub("", part) if i == 0 else part, words) for i, part in enumerate(rest))


def notice(how: str, name: str) -> str:
    return HOW_NOTICE[how].format(name=name)
