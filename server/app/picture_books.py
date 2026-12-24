"""3조 시연판 그림책. 쪽수는 표지와 뒤표지를 빼고 본문 아래에 찍힌 1~6쪽이다.

원본은 output/demo-print/2026-12-17/그림책/02·03의 읽는 순서 PDF.
질문 표현은 바뀌어도 진행표(04)의 순서·답·복습 쪽수는 그대로 둔다.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass

PAGES = {
    "구름빵": (
        "톡, 토독! 비 오는 아침, 고양이 남매가 길을 나섰어요. “어? 저 나무에 하늘이 걸렸어!” 빗방울 사이로 하얀 게 보였어요.",
        "살금살금, 사뿐사뿐. 나뭇가지에 걸린 건 작은 구름이었어요. “구름아, 우리 집에 가자.” 남매는 구름을 살포시 안고 집으로 왔어요.",
        "킁킁, 무슨 냄새지? 엄마가 구름을 넣어 빵을 구웠어요. “아빠는 아침도 못 드시고 나가셨잖아.” 남매는 가장 통통한 빵을 남겨 두었어요.",
        "한 입, 두 입, 둥실! 구름빵을 먹자 발이 땅에서 떨어졌어요. 고양이 남매가 하늘로 둥실 떠올랐어요. “우리, 아빠한테 빵을 갖다 드리자!”",
        "어디 계세요, 아빠? 자동차들이 꼬리에 꼬리를 물고 섰어요. 출근길 아빠도 버스에 갇혀 있었어요. “찾았다! 저기, 파란 버스야!”",
        "똑똑, 아빠! 남매가 버스 안의 아빠에게 빵을 건넸어요. “아빠도 한 입 드셔 보세요!” 아빠의 넥타이가 먼저 둥실 떠올랐어요.",
    ),
    "수박 수영장": (
        "맴맴, 매애앰! 매미 소리도 뜨거운 여름날이에요. “수박은 좋겠다. 속이 시원하잖아.” 그때 수박밭에서 이상한 소리가 났어요.",
        "쩌어억! 커다란 수박이 반으로 갈라졌어요. 빨간 수박 속에 파란 물이 찰랑찰랑. “와, 수박 수영장이 열렸다!”",
        "첨벙! 어푸어푸! 아이들은 수박 속에서 수영을 했어요. “저쪽까지 헤엄쳐 갈까?” “잠깐만, 난 벌써 팔이 아픈걸.”",
        "뽀글뽀글, 쏙! 까만 수박 씨앗이 물 위로 떠올랐어요. “어라? 꾹 눌러도 다시 뜨네?” “그럼 우리도 태워 줄 수 있을까?”",
        "하나, 둘! 하나, 둘! 아이들은 튜브 대신 수박 씨앗을 탔어요. 손으로 물을 저으니 씨앗 배가 쌩쌩! “저쪽 끝까지 같이 가자!”",
        "해가 수박처럼 빨개졌어요. 두 친구가 나란히 수박을 한 입 베어 물었어요. “앗, 내일 탈 배를 찾았어!” 조그만 까만 씨앗 하나가 반짝였어요.",
    ),
}


@dataclass(frozen=True)
class Topic:
    page: int
    ref: str
    hint: str
    questions: tuple[str, ...]  # 첫 표현은 인쇄한 진행표 및 모의 서버용
    keywords: tuple[str, ...]  # 모의 채점에서 '버스', '수박'만으로 엉뚱한 답을 인정하지 않는다.

    def render(self, question: str) -> dict:
        if question not in self.questions:
            raise ValueError("인쇄본에서 확인되지 않은 퀴즈 문항")
        return {"q": question, "ref": self.ref, "hint": self.hint, "page": self.page}


TOPICS = {
    "구름빵": (
        Topic(4, "하늘로 둥실 떠올랐다", "빵을 먹으면 몸이 가벼워져서… 어디로 갔을까?",
              ("구름빵을 먹은 아이들은 어떻게 됐을까?", "빵을 먹자 고양이들이 어디로 떠올랐어?",
               "남매가 구름빵을 먹고 나서 몸에 어떤 변화가 생겼을까?"),
              ("하늘", "둥실", "떠올", "떠오", "떴", "날아", "날았")),
        Topic(2, "구름", "하늘에 떠 있는 하얗고 폭신한 거야.",
              ("고양이 남매가 나뭇가지에서 가져온 건 뭐였을까?", "나뭇가지에 뭐가 걸려 있었어?",
               "남매가 집에 가자고 말하며 살포시 안은 건 뭐였지?"),
              ("구름",)),
        Topic(6, "버스에 갇힌 아빠", "출근하다가 버스 안에 갇힌 사람이야.",
              ("아이들은 떠오른 뒤에 누구한테 빵을 가져다줬을까?", "남매가 누구한테 빵을 줬어?",
               "버스 안에서 남매가 건넨 빵을 받은 사람은 누구였지?"),
              ("아빠", "아버지")),
    ),
    "수박 수영장": (
        Topic(3, "수박 속", "아주 커다란 여름 과일이야.",
              ("아이들은 어디에서 수영을 했을까?", "어떤 과일 속에서 헤엄쳤어?",
               "두 친구가 어푸어푸 헤엄친 곳은 어디였지?"),
              ("수박",)),
        Topic(5, "수박 씨앗", "수박 안에 까맣게 박혀 있는 거야.",
              ("아이들이 튜브 대신 탄 건 뭐였을까?", "두 친구가 튜브 대신 뭘 탔어?",
               "아이들이 손으로 물을 저으며 탄 배는 무엇으로 만든 거였지?"),
              ("씨앗", "수박씨", "씨배")),
        Topic(1, "여름", "수박이 제일 맛있는 더운 계절이야.",
              ("이 이야기는 어느 계절 이야기일까?", "매미가 울던 날은 무슨 계절이었어?",
               "매미 소리도 뜨겁다고 한 날은 어느 계절일까?"),
              ("여름",)),
    ),
}


def printed_title(title: str) -> str | None:
    """표지 인식 결과에 공백·책괄호가 달라도 같은 판본으로 연결한다. 부분 일치는 금지."""
    normalized = unicodedata.normalize("NFC", title or "")
    key = "".join(ch for ch in normalized if ch.isalnum())
    return next((name for name in PAGES if name.replace(" ", "") == key), None)


def numbered_text(title: str) -> str:
    return "\n".join(f"본문 {i}쪽  {line}" for i, line in enumerate(PAGES[title], 1))


def questions_for(title: str, forms: list[str] | None = None) -> list[dict]:
    topics = TOPICS[title]
    if forms is None:
        forms = [topic.questions[0] for topic in topics]
    return [topic.render(form) for topic, form in zip(topics, forms, strict=True)]


def find_topic(title: str, question: str) -> Topic | None:
    book = printed_title(title)
    if book:
        return next((t for t in TOPICS[book] if question in t.questions), None)
    return None
