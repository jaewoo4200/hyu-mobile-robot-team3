"""아이에게 보이는·들리는 말 (SPEC 10.6·10.8). 연령대별 낱말, 칭찬 순환, 아이용 퀘스트 제목.

부모 앱에 보이는 이름(quest.title)은 바꾸지 않는다. Temi 화면은 quest.kid_title을 쓴다.
"""
from __future__ import annotations

import re
from typing import Optional

AGE_BANDS = ("preschool", "lower", "upper")
AGE_BAND_LABEL = {"preschool": "어린이집·유치원", "lower": "초등 저학년", "upper": "초등 고학년"}

# LLM 시스템 프롬프트에 붙는 어휘 수준 안내
AGE_BAND_PROMPT = {
    "preschool": "듣는 아이는 어린이집·유치원생(5~7살)이다. 아주 쉬운 낱말만 쓰고 한 문장은 짧게, 한자어·어려운 말(예: 구조, 확인, 완료)은 피한다.",
    "lower": "듣는 아이는 초등 저학년(7~9살)이다. 쉬운 낱말로 짧게 말한다.",
    "upper": "듣는 아이는 초등 고학년(10~12살)이다. 아기 취급하지 말고 친구처럼 자연스럽게 말한다.",
}

MOODS = ("good", "soso", "tired", "hungry", "upset", "annoyed")
MOOD_LABEL = {"good": "좋아", "soso": "그냥 그래", "tired": "피곤해", "hungry": "배고파", "upset": "속상해", "annoyed": "짜증나"}

# 귀가 맞이 "오늘 기분은 어때?"에 말로 한 대답 → 기분 (2026-11-10 실기기 피드백: 버튼 말고 말로도 넘어가야).
# 부정·구체적인 기분을 먼저 보고, '좋아'는 마지막에 본다 ("안 좋아"가 good 이 되지 않게).
_MOOD_RULES = (
    ("upset", ("안 좋", "안좋", "속상", "슬퍼", "슬펐", "슬프", "울었", "울고", "우울", "서운", "기분 나빠", "기분나빠")),
    ("annoyed", ("짜증", "화나", "화났", "열받", "빡쳐", "약올라")),
    ("tired", ("피곤", "졸려", "졸리", "힘들", "힘든", "지쳤", "지쳐", "피로")),
    ("hungry", ("배고", "배 고", "출출", "간식", "밥 먹고", "뭐 먹고")),
    ("soso", ("그냥", "보통", "그저", "그럭저럭", "별로", "몰라", "모르겠", "애매", "괜찮")),
    ("good", ("좋아", "좋았", "좋은", "좋지", "신나", "신났", "행복", "재밌", "재미있", "최고", "기뻐", "기분 좋", "굿", "짱")),
)


def mood_from_text(text: str) -> str | None:
    t = (text or "").strip()
    if not t:
        return None
    for mood, words in _MOOD_RULES:
        if any(w in t for w in words):
            return mood
    return None

PRAISE = ("맞아! 대단한데?", "와, 정확해!", "역시 잘 기억하네!", "최고야, 딱 맞았어!", "우와, 책을 꼼꼼히 읽었구나!")
TOY_PRAISE = ("잘했어!", "좋아, 빠르다!", "우와, 멋져!", "하나 더 해냈네!")
WRONG_CHEER = ("괜찮아, 거의 다 왔어!", "좋은 생각이야, 조금만 더 떠올려 볼까?", "아깝다! 힌트 줄게.")


def age_band(st: dict) -> str:
    band = (st.get("child") or {}).get("age_band")
    return band if band in AGE_BANDS else "lower"


def school_word(st: dict) -> str:
    return "유치원" if age_band(st) == "preschool" else "학교"


def kid_title(st: dict, q: dict) -> str:
    """아이용 퀘스트 제목. 부모가 바꾼 제목은 그대로 둔다."""
    title = q.get("title") or ""
    if q.get("type") == "toy_rescue" and title in ("장난감 구조대", "") and age_band(st) == "preschool":
        return "장난감 집에 데려다주기"
    return title


def subject(name: str) -> str:
    """'곰돌이' → '곰돌이가', '벨리곰' → '벨리곰이' (받침에 따라 이/가)."""
    return name + _josa(name, "이", "가")


def obj(name: str) -> str:
    """'크레파스' → '크레파스를', '물감' → '물감을'."""
    return name + _josa(name, "을", "를")


def topic(name: str) -> str:
    return name + _josa(name, "은", "는")


def copula(name: str) -> str:
    """'벨리곰' → '벨리곰이야', '오리' → '오리야', '1번 상자' → '1번 상자야'."""
    return name + _josa(name, "이야", "야")


def toward(name: str) -> str:
    """방향 조사: '2번 상자' → '2번 상자로', '거실' → '거실로'(ㄹ 받침), '부엌' → '부엌으로', '바구니 1' → '바구니 1로'(일)."""
    if _batchim(name) == "ㄹ":
        return name + "로"
    return name + _josa(name, "으로", "로")


def vocative(name: str) -> str:
    """부르는 말: '지우' → '지우야', '민준' → '민준아'."""
    return name + _josa(name, "아", "야")


def with_(name: str) -> str:
    """'독서 퀴즈' → '독서 퀴즈랑', '물감' → '물감이랑'."""
    return name + _josa(name, "이랑", "랑")


def join_and(names: list) -> str:
    """['독서 퀴즈', '장난감 구조대'] → '독서 퀴즈랑 장난감 구조대'."""
    names = [n for n in names if n]
    return " ".join([with_(n) for n in names[:-1]] + names[-1:])


# Temi가 말할 때 쓰는 곳 이름 (SPEC 12.2). 화면 라벨(seed.LOCATIONS)과 달리 아이에게 하는 말투.
PLACE_WORD = {
    "home_base": "홈베이스", "entrance": "현관", "living": "거실", "child_room": "네 방", "reading": "책 읽는 곳",
    "toy_box1": "1번 바구니", "toy_box2": "2번 바구니", "toy_box3": "3번 바구니", "toy_box": "장난감 정리하는 곳",
    "toy_box_side": "바구니 옆", "kitchen_watch": "주방 앞", "here": "아까 그 자리", "test_spot": "테스트 위치",
}


def place_word(loc: Optional[str]) -> str:
    return PLACE_WORD.get(loc or "", loc or "거기")


_TRAILING_MARKS = re.compile(r"[\s)\]}>\"'’”」』.!?~…,·:;-]+$")   # 끝의 닫는 괄호·따옴표·문장부호는 건너뛰고 본다
_RIEUL_INDEX = 8                                                   # 한글 종성 번호: ㄹ
# 숫자는 읽는 소리로: 영·일·삼·육·칠·팔은 받침이 있고(일·칠·팔은 ㄹ), 이·사·오·구는 없다
_DIGIT_BATCHIM = {"0": "ㅇ", "1": "ㄹ", "3": "ㅁ", "6": "ㄱ", "7": "ㄹ", "8": "ㄹ"}
_LATIN_BATCHIM = {"l": "ㄹ", "m": "ㅁ", "n": "ㄴ", "b": "ㅂ", "k": "ㄱ", "p": "ㅂ", "t": "ㅅ", "c": "ㄱ"}


def _batchim(word: str) -> Optional[str]:
    """낱말 끝소리의 받침: "ㄹ" | 그 밖의 받침(글자 하나) | None(받침 없음).
    부모가 적은 퀘스트 제목은 숫자·영문·괄호로 끝날 수 있다 ('숙제 1'·'Reading'·'방 정리(10분)')."""
    core = _TRAILING_MARKS.sub("", word or "")
    if not core:
        return None
    ch = core[-1]
    if "가" <= ch <= "힣":
        idx = (ord(ch) - 0xAC00) % 28
        return None if idx == 0 else ("ㄹ" if idx == _RIEUL_INDEX else "받침")
    if ch.isdigit():
        return _DIGIT_BATCHIM.get(ch)
    low = core.lower()
    if low.endswith("ng"):
        return "ㅇ"
    return _LATIN_BATCHIM.get(low[-1])


def _josa(word: str, with_batchim: str, without: str) -> str:
    return with_batchim if _batchim(word) else without


def _next(st: dict, key: str, seq: tuple[str, ...]) -> str:
    counters = st.setdefault("dialog", {}).setdefault("praise_idx", {})
    i = int(counters.get(key, 0) or 0)
    counters[key] = i + 1
    return seq[i % len(seq)]


def praise(st: dict) -> str:
    return _next(st, "quiz", PRAISE)


def toy_praise(st: dict) -> str:
    return _next(st, "toy", TOY_PRAISE)


def wrong_cheer(st: dict) -> str:
    return _next(st, "wrong", WRONG_CHEER)


# "뒤로 가"·"저리 가"·"너 싫어" (SPEC 18)
BACK_LINE = "응, 뒤로 갈게!"
AWAY_LINE = "알겠어, 조금 떨어져 있을게. 필요하면 불러 줘."
AWAY_DISLIKE_LINE = "알겠어, 조금 떨어져 있을게. 내가 서운하게 했으면 말해 줘."
STAY_LINE = "지금은 여기 있을게."          # 안전 화면·긴급·안전 모드·부모 원격 중 — 움직이지 않는다
DISLIKE_TAIL = "내가 서운하게 했으면 말해 줘."
DISLIKE_LINES = ("그랬구나… 내가 뭘 서운하게 했어? 말해 주면 고칠게.", "속상한 일이 있었어? 나는 여기서 기다릴게.")


PUSH_MOVING_END = "가는 중이라 거기서 기다릴게."
PUSH_REPLY_LINES = DISLIKE_LINES + (BACK_LINE, AWAY_LINE, AWAY_DISLIKE_LINE, STAY_LINE)


def dislike_line(st: dict) -> str:
    """"너 싫어"에 공감하는 말 — 돌려 가며 (SPEC 18.3)."""
    return _next(st, "dislike", DISLIKE_LINES)


def push_moving_line(toward_place: str, dislike: bool) -> str:
    """서버가 보낸 이동(바구니 안내·귀가 맞이) 중의 "저리 가"·"뒤로 가" 대답 — 이동은 끊지 않고, 이미 가고 있으니 거기서 기다린다.
    toward_place 는 '현관으로'처럼 조사까지 붙인 곳. '도착하면 다시 말해 줘'(밀어내는 말을 또 하라는 뜻)는 쓰지 않는다."""
    line = f"알겠어. 지금은 {toward_place} {PUSH_MOVING_END}"
    return f"{line} {DISLIKE_TAIL}" if dislike else line


def is_push_reply(line: str) -> bool:
    """Temi 의 이 말이 밀어내는 말(SPEC 18)의 대답인가 — 그 바로 뒤의 짧은 '응'·'아니'는 이 말의 대답이지, 그 전에 열려 있던
    질문(전화 제안·'더 할래?' 등)의 대답이 아니다."""
    s = re.sub(r"\s+", " ", line or "").strip()
    return s in PUSH_REPLY_LINES or (s.startswith("알겠어. 지금은 ") and PUSH_MOVING_END in s)


def push_away_note(name: str) -> str:
    """부모 앱 알림 글 (SPEC 18.4)."""
    return f"{subject(name)} Temi에게 '저리 가'·'싫어'라고 여러 번 했어요. 기분이 안 좋을 수 있어요."


# 가위바위보·묵찌빠 (SPEC 19). 손 이름: 가위바위보 판은 가위·바위·보, 묵찌빠 공격 판은 묵·찌·빠
GAME_NAME = {"rps": "가위바위보", "mjb": "묵찌빠"}
HAND_WORD = {"rock": "바위", "scissors": "가위", "paper": "보"}
MJB_HAND_WORD = {"rock": "묵", "scissors": "찌", "paper": "빠"}
RPS_CALL = "가위, 바위, 보!"
MJB_CALL = "묵, 찌, 빠!"
GAME_MORE = "한 판 더?"
GAME_LATER_LINE = "이거 끝나고 하자!"             # 퀘스트 중 (SPEC 19.3)
GAME_FIRST_LINE = "좋아, 이거 먼저 하고 하자!"     # 귀가 맞이 기분 질문·준비물 중
GAME_STOP_EARLY_LINE = "알겠어, 다음에 또 하자!"   # 한 판도 안 하고 끝
# Temi 의 마지막 말이 게임 말인가 — 그 뒤의 '응'·'아니'·'음'은 게임의 대답이다
GAME_LINE_ENDS = ("하나, 둘, 셋!", "중에 하나 말해 줘!", GAME_MORE, RPS_CALL, MJB_CALL)


def game_start_line(kind: str) -> str:
    if kind == "mjb":
        return "좋아, 묵찌빠! 먼저 가위바위보로 공격을 정하자. 가위, 바위, 보 중에 하나 말해 줘. 하나, 둘, 셋!"
    return "좋아, 가위바위보! 가위, 바위, 보 중에 하나 말해 줘. 하나, 둘, 셋!"


def _game_attacking(g: dict) -> bool:
    return g.get("kind") == "mjb" and g.get("attacker") in ("child", "temi")


def game_ask_line(g: dict) -> str:
    """손이 아닌 짧은 말("음")에 한 번 다시 묻는 말."""
    return "묵, 찌, 빠 중에 하나 말해 줘!" if _game_attacking(g) else "가위, 바위, 보 중에 하나 말해 줘!"


def game_again_line(g: dict) -> str:
    """"한 판 더?"에 '응' — 다음 판을 부른다."""
    return f"좋아! {MJB_CALL if _game_attacking(g) else RPS_CALL}"


def game_not_now_line(kind: str) -> str:
    """쉬는 시간처럼 게임을 시작하지 않는 때."""
    return f"{topic(GAME_NAME.get(kind, '가위바위보'))} 조금 있다가 하자!"


def _game_score(g: dict, name: str) -> str:
    sc = g.get("score") or {}
    return f"({name} {int(sc.get('child') or 0)} : 나 {int(sc.get('temi') or 0)})"


def _game_who(who: str, name: str) -> str:
    return "내가" if who == "temi" else subject(name)


def game_result_line(g: dict, out: dict, name: str) -> str:
    """한 판 결과 (SPEC 19.4) — g 는 판정 뒤의 game, out 은 game.play 의 outcome.
    예: "나는 바위! 지우는 가위. 내가 이겼다! (지우 0 : 나 1) 한 판 더?" / "… 이제 내가 공격! 묵, 찌, 빠!" / "… 묵찌빠! 지우 승리! …"."""
    last = g["last"]
    words = MJB_HAND_WORD if out.get("phase") == "attack" else HAND_WORD
    mine, theirs = words[last["temi"]], words[last["child"]]
    head = f"나는 {mine}! " + (f"{name}도 {theirs}." if last["child"] == last["temi"] else f"{topic(name)} {theirs}.")
    result = out.get("result")
    if g.get("kind") != "mjb":
        verdict = "비겼다!" if result == "draw" else f"{_game_who(result, name)} 이겼다!"
        return f"{head} {verdict} {_game_score(g, name)} {GAME_MORE}"
    if out.get("phase") == "rps":
        if result == "draw":
            return f"{head} 비겼다! 다시, {RPS_CALL}"
        who = _game_who(result, name)
        return f"{head} {who} 이겼다! 이제 {who} 공격! {MJB_CALL}"
    point = out.get("point")
    if point:
        verdict = "묵찌빠! 내가 이겼다!" if point == "temi" else f"묵찌빠! {name} 승리!"
        return f"{head} {verdict} {_game_score(g, name)} {GAME_MORE}"
    lead = "이번에도" if out.get("after") == out.get("before") else "이제"
    return f"{head} {lead} {_game_who(out.get('after'), name)} 공격! {MJB_CALL}"


def game_end_line(g: dict, name: str) -> str:
    """끝 말에 대한 대답 (SPEC 19.5): "재밌었다! 지우 2승, 나 1승."."""
    if not int(g.get("round") or 0):
        return GAME_STOP_EARLY_LINE
    sc = g.get("score") or {}
    return f"재밌었다! {name} {int(sc.get('child') or 0)}승, 나 {int(sc.get('temi') or 0)}승."


def is_game_line(line: str) -> bool:
    s = re.sub(r"\s+", " ", line or "").strip()
    return any(s.endswith(x) for x in GAME_LINE_ENDS)


def ask_order_line(st: dict) -> str:
    return "오늘은 뭐부터 할래? 카드를 누르거나 말로 알려 줘."


# ---------------------------------------------------------------- 퀘스트를 이름으로 제안 (SPEC 16.2)
OFFER_NONE_LINE = "그럼 하고 싶은 걸 말해 줘. 카드를 눌러도 돼."     # 제안한 것을 모두 거절했을 때
OFFER_YES_LABEL = "응, 그거 할래"
OFFER_NO_LABEL = "다른 거 할래"
OFFER_KINDS = ("enter", "next", "accepted", "status", "short")


def offer_question(title: str, only: bool = False) -> str:
    """짧은 제안 — 잡담·명령 대답 뒤에 다시 붙이는 말이기도 하다. 하나 남았으면 '부터' 없이."""
    return f"{title} 해볼까?" if only else f"{title}부터 해볼까?"


def quest_offer_line(kind: str, left: list, title: str, done_any: bool, score: Optional[int] = None) -> str:
    """남은 퀘스트 이름을 말하고 하나를 제안하는 문장. left = 남은 퀘스트 아이용 제목(순서대로), title = 제안할 퀘스트.
    kind: enter(고르기로 들어갈 때·퀘스트가 끝난 뒤) | next(거절 뒤 다른 후보) | accepted(10.2 순서 제안을 받아들임)
          | status("남은 거 뭐 있어" 대답) | short(앞말 뒤에 짧게)."""
    only = len(left) <= 1
    ask = offer_question(title, only)
    names = join_and(left) or title
    if kind == "next":
        return f"그럼 {title}부터 해볼까?"
    if kind == "accepted":
        return f"좋아, {title}부터 하자! 바로 시작할까?"
    if kind == "status":
        return f"{subject(names)} 남았어. 지금 {int(score or 0)}점이야. {ask}"
    if kind == "short":
        return ask
    if only:
        return f"이제 {title}만 남았어. {ask}" if done_any else f"오늘은 {subject(title)} 있어. {ask}"
    return f"이제 {subject(names)} 남았어. {ask}" if done_any else f"오늘은 {subject(names)} 있어. {ask}"


def order_choice_line(left: list) -> str:
    """10.2 순서 제안을 거절했을 때 — 제안 없이 이름을 대고 묻는다 (SPEC 16.2)."""
    names = [n for n in left if n]
    if len(names) >= 2:
        return f"알겠어, 네가 정하자! {join_and(names)} 중에 뭐부터 할래?"
    return "알겠어, 네가 정하자! 하고 싶을 때 카드를 눌러 줘."


# ---------------------------------------------------------------- 날 봐 (SPEC 16.4)
LOOK_KNOWN_LINE = "응, 보고 있어!"
# 부른 방향을 모를 때의 안내 — "헤이 테미"만 부르면 방향만 적히고 돌지 않으므로, 실제로 통하는 말('헤이 테미, 날 봐')을 알려 준다
LOOK_UNKNOWN_LINE = "응! 내 앞에 있으면 보고 있을게. 뒤에 있으면 '헤이 테미, 날 봐' 하고 불러 줘."


def mood_reply(mood: str, name: str) -> Optional[str]:
    return {
        "good": "좋아! 기분 좋은 날이네.",
        "soso": "그렇구나. 같이 하면 금방 기분 좋아질 거야.",
        "tired": "피곤하구나. 쉬운 것부터 천천히 하자.",
        "hungry": "배고프구나! 간식 먹고 와서 같이 하자.",
        "upset": "속상한 일이 있었구나. 내가 옆에 있을게.",
        "annoyed": "짜증 나는 날도 있지. 쉬운 것부터 해 볼까?",
    }.get(mood)


# ---------------------------------------------------------------- 날씨·시각 대답 (SPEC 14.3·14.4) — 규칙 템플릿, LLM 없음
WEEKDAY_KO = "월화수목금토일"


def _round(v) -> int:
    import math
    return int(math.floor(float(v) + 0.5))


def deg(v) -> str:
    """5.9 → '6도', -3.2 → '영하 3도'."""
    n = _round(v)
    return f"영하 {-n}도" if n < 0 else f"{n}도"


def feel_word(v) -> str:
    n = _round(v)
    if n <= 0:
        return "많이 추워"
    if n <= 12:
        return "쌀쌀해"
    if n <= 20:
        return "선선해"
    if n <= 26:
        return "따뜻해"
    return "더워"


def clock_text(now) -> str:
    """'오후 4시 35분' (아이 말투: 새벽·오전·낮·오후·저녁·밤)."""
    h, m = now.hour, now.minute
    part = "밤" if h == 0 or h >= 21 else "새벽" if h < 6 else "오전" if h < 12 else "낮" if h == 12 else "오후" if h < 18 else "저녁"
    h12 = h % 12 or 12
    return f"{part} {h12}시" + (f" {m}분" if m else "")


def date_text(d) -> str:
    return f"{d.month}월 {d.day}일 {WEEKDAY_KO[d.weekday()]}요일"


def now_text(now) -> str:
    """converse 맥락의 지금 시각 (SPEC 14.5): '11월 11일 수요일 오후 4시 35분'."""
    return f"{date_text(now)} {clock_text(now)}"


def hm_text(hm: str) -> str:
    """'19:30' → '7시 30분', '19:00' → '7시'."""
    try:
        h, m = (int(x) for x in str(hm).split(":")[:2])
    except ValueError:
        return str(hm)
    return f"{h % 12 or 12}시" + (f" {m}분" if m else "")


def weather_summary(w: Optional[dict]) -> Optional[str]:
    """converse 맥락의 날씨 한 줄 (SPEC 14.5). 값이 없으면 None."""
    if not w or not w.get("now"):
        return None
    now, today, tom, air = w["now"], w.get("today") or {}, w.get("tomorrow") or {}, w.get("air")
    parts = [f"{w.get('place') or ''} 지금 {now.get('text') or '날씨'} {_round(now['temp'])}도"
             + (f"(체감 {_round(now['feels'])}도)" if now.get("feels") is not None else "")]
    for word, d in (("오늘", today), ("내일", tom)):
        if d and d.get("max") is not None and d.get("min") is not None:
            parts.append(f"{word} " + (f"{d['text']} " if word == "내일" and d.get("text") else "")
                         + f"{_round(d['min'])}~{_round(d['max'])}도" + (f" 강수 {d['pop']}%" if d.get("pop") is not None else ""))
    parts.append(f"미세먼지 {air['grade']}" if air and air.get("grade") else "미세먼지 모름")
    return ", ".join(parts).strip()


_AIR_ADVICE = {"좋음": "밖에서 놀아도 괜찮아.", "보통": "밖에서 놀아도 괜찮아.", "나쁨": "밖에서는 마스크 쓰자.",
               "매우 나쁨": "오늘은 밖에 나가지 말고 안에서 놀자."}


def _clothes_advice(v) -> str:
    n = _round(v)
    if n <= 5:
        return "패딩이나 두꺼운 겉옷 입자!"
    if n <= 12:
        return "겉옷 하나 챙기자."
    if n >= 25:
        return "더우니까 반팔도 괜찮아."
    return "긴팔 하나면 될 것 같아."


def _rain_line(pop, dayword: str) -> str:
    if pop is None:
        return f"{dayword} 비 소식은 잘 모르겠어."
    if pop >= 50:
        return f"{dayword}은 비 올 확률이 {pop}%래. 우산 챙기자!"
    if pop >= 20:
        return f"{dayword}은 비가 조금 올 수도 있어. 작은 우산 있으면 챙기자."
    return f"{dayword}은 비 소식이 없어. 우산 안 가져가도 될 것 같아."


def weather_answer(w: dict, q: dict, now) -> str:
    """날씨 질문 대답 1~2문장 (SPEC 14.3). w = state.weather (값이 있을 때만 부른다), q = intents.weather_question 결과."""
    from .weather import RAIN_CODES, SNOW_CODES, wmo_clause
    place = w.get("place") or "우리 동네"
    cur = w.get("now") or {}
    today, tom, air = w.get("today") or {}, w.get("tomorrow") or {}, w.get("air")
    when, kind = q.get("when") or "now", q.get("topic") or "weather"
    day = tom if when == "tomorrow" else today
    dayword = "내일" if when == "tomorrow" else "오늘"
    temp, feels = cur.get("temp"), cur.get("feels")
    if kind == "air":
        if not air or not air.get("grade"):
            return "미세먼지는 지금 몰라."
        pre = "내일 미세먼지는 아직 몰라. " if when == "tomorrow" else ""
        return f"{pre}지금 미세먼지는 '{air['grade']}'이야. {_AIR_ADVICE.get(air['grade'], '')}".strip()
    if kind == "rain":
        code = cur.get("code")
        if when != "tomorrow" and ((cur.get("precip_mm") or 0) > 0 or code in RAIN_CODES or code in SNOW_CODES):
            if code in SNOW_CODES:
                return "지금 눈이 오고 있어. 따뜻하게 입고 우산도 챙기자!"
            return "지금 비가 오고 있어. 우산 꼭 챙기자!"
        return _rain_line(day.get("pop"), dayword)
    if kind == "temp":
        if when == "now" and temp is not None:
            if feels is not None and abs(feels - temp) >= 1.5:
                return f"지금 {deg(temp)}야. 느낌은 {deg(feels)}쯤이라 {feel_word(feels)}."
            return f"지금 {deg(temp)}라서 {feel_word(temp)}."
        if day.get("min") is not None and day.get("max") is not None:
            return f"{dayword}은 {deg(day['min'])}에서 {deg(day['max'])}까지야."
        return f"{dayword} 기온은 잘 모르겠어."
    if kind == "clothes":
        if when == "tomorrow" and tom.get("min") is not None:
            return f"내일은 제일 추울 때 {deg(tom['min'])}야. {_clothes_advice(tom['min'])}"
        base = feels if feels is not None else temp
        if base is None:
            return "지금 기온을 몰라서 잘 모르겠어."
        return f"지금 느낌은 {deg(base)}쯤이야. {_clothes_advice(base)}"
    # weather
    if when == "now" and temp is not None:
        clause = wmo_clause(cur.get("code"))
        s = f"지금 {topic(place)} {clause} {deg(temp)}야." if clause else f"지금 {topic(place)} {deg(temp)}야."
        mx = today.get("max")
        if mx is not None and now.hour < 15 and _round(temp) < _round(mx):
            s += f" 오늘은 {deg(mx)}까지 올라가."
        if (today.get("pop") or 0) >= 50:
            s += " 오늘 비 올 수도 있대."
        elif air and air.get("grade") in ("나쁨", "매우 나쁨"):
            s += " 미세먼지가 나빠서 밖에선 마스크 쓰자."
        elif (feels if feels is not None else temp) <= 5:
            s += " 쌀쌀하니까 겉옷 입자."
        return s
    if day.get("min") is None or day.get("max") is None:
        return f"{dayword} 날씨는 아직 몰라."
    clause = wmo_clause(day.get("code"))
    s = f"{dayword}은 {clause}, {deg(day['min'])}에서 {deg(day['max'])}야." if clause else \
        f"{dayword}은 {deg(day['min'])}에서 {deg(day['max'])}야."
    pop = day.get("pop")
    if pop is not None and pop >= 50:
        s += f" 눈 올 확률이 {pop}%래. 따뜻하게 입자!" if day.get("code") in SNOW_CODES else f" 비 올 확률이 {pop}%래. 우산 꼭 챙기자!"
    else:
        s += " 비 소식은 없어."
    return s


# 대답이 필요 없는 문장으로 — '창밖을 같이 볼까?'는 받는 처리가 없어 '응'이 엉뚱한 데로 갔다 (2026-11-11 리뷰 보강)
WEATHER_FAIL_LINE = "지금은 날씨를 못 가져왔어. 창밖을 한번 봐 봐!"
WEATHER_OFF_LINE = "지금은 날씨를 몰라. 창밖을 한번 봐 봐!"


def time_answer(kind: str, now, text: str = "") -> str:
    """시각·날짜 대답 (SPEC 14.4). eta 는 state 가 parent 정보로 만든다."""
    if kind == "time":
        return f"지금은 {clock_text(now)}이야." if now.minute else f"지금은 {clock_text(now)}야."
    from datetime import timedelta
    if re.search(r"(?<![가-힣])내일(?!\s*모레)", text or ""):      # '내일모레'는 내일이 아니다
        return f"내일은 {date_text(now + timedelta(days=1))}이야."
    return f"오늘은 {date_text(now)}이야."


def eta_answer(who: str, first: str, eta: Optional[str], delay_min: int, passed: bool) -> Optional[str]:
    """'엄마는 7시쯤 온대.' — eta 는 첫째 보호자(부모 앱 사용자)의 도착 예정. 없으면 None(→ converse)."""
    if not eta:
        return None
    when = hm_text(eta)
    if passed:
        line = f"{topic(first)} {when}쯤 온다고 했어. 곧 올 거야!"
    elif delay_min and delay_min > 0:
        line = f"{topic(first)} 조금 늦는대서 {when}쯤 온대."
    else:
        line = f"{topic(first)} {when}쯤 온대."
    if who != first:
        return f"{subject(who)} 언제 오는지는 몰라. {line}"
    return line
