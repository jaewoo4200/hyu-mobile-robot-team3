"""가위바위보·묵찌빠 미니 게임 (SPEC 19) — 서버 규칙 게임. 판정에 LLM 을 쓰지 않는다.

- start_kind(text, loose=False): 게임을 하자는 말 → "rps"(가위바위보) | "mjb"(묵찌빠) | None.
  기본은 분명한 꼴만("가위바위보 하자/할래/해/하고 싶어", "묵찌빠 하자") — 말 전체가 부르는 말·게임 이름·하자는 말로만 이루어질 때.
  loose=True 는 mock converse 용: 게임 이름이 있고 싫다는 말·지난 일·남의 말이 아니면 ("우리 가위바위보 한 판 붙자").
- read_hand(text): 아이 손 → "rock" | "scissors" | "paper" | None. 가위·찌 / 바위·묵·주먹 / 보·빠·보자기.
  말 전체가 손·"낼게" 같은 말·군말로만 이루어질 때만 읽는다("바위에 앉았어"·"가방 봐"·"보자"는 아니다). 손이 둘 이상이면 마지막 것.
  '보'는 짧은 말(공백 뺀 6자 이하)이거나 "보 낼게"·"난 보"처럼 손을 말하는 꼴일 때만.
- end_said / no_said / again_said / filler: 끝 말("그만"·"안 할래"·"끝"·"재미없어"), "한 판 더?"의 아니·응, 머뭇거리는 말("음").
- stop_said: 게임 중의 그만하자는 말 — 싫다·안 해·그만·재미없·안 놀·다른 거 낱말이 든 짧은 말("더 안 할래"·"한 판 더 안 해").
- chant_only: 외치는 말만("가위바위보!"·"하나 둘 셋") — 게임 중이면 지금 게임의 다음 판 부르기다(시작 말이 아니다).
- judge(child, temi), new_game(kind, now_iso), touch(g, now_iso), play(g, child, temi), public(g): 상태 모양은 SPEC 19.2 그대로.
  game 은 고치지 않고 새 dict 를 돌려준다. round 는 판정한 판 수(시작 0), stage 는 게임이 살아 있는 동안 "ready"(끝나면 game=None).
- pick_hand(): Temi 의 손(secrets.choice). 라운드가 시작될 때(아이 말 전) state.py 가 뽑아 서버 안에만 둔다(state.PRIVATE_KEY).
- hand_action(hand, shake): 서보 손 로봇 동작 모양 (SPEC 21.2) — 언제 내보낼지는 state.py 가 정한다(공개 전에는 hand 를 넣지 않는다).
어떤 결과도 실행 지시가 아니다. 언제 시작·끝낼지(퀘스트 중·통화·안전 화면)는 state.py 가 정한다.
"""
from __future__ import annotations

import re
import secrets
from typing import Optional

from .intents import past_story
from .push_intents import push_story

KINDS = ("rps", "mjb")
HANDS = ("rock", "scissors", "paper")
BEATS = {"rock": "scissors", "scissors": "paper", "paper": "rock"}   # 바위>가위, 가위>보, 보>바위
WHO = ("child", "temi")
IDLE_END_SEC = 120            # 이만큼 아무 말이 없으면 게임 끝 (SPEC 19.5)
START_MAX_LEN = 24            # 시작 말로 읽는 말의 최대 길이(공백·문장부호 뺀 글자 수)
SHORT_PAPER_LEN = 6           # '보'만 말해도 손으로 읽는 말의 최대 길이 (SPEC 19.4)
ANSWER_MAX_LEN = 12           # 끝 말·응·아니·머뭇거림으로 읽는 말의 최대 길이
STOP_MAX_LEN = 16             # 게임 중 그만하자는 말로 읽는 말의 최대 길이(공백 뺀 글자 수) — 더 긴 말은 state.py 가 본다

_SKIP = re.compile(r"[.!?~,…·'\"“”‘’()\[\]]+")
# 손을 내기 전에 같이 외치는 말 — 지우고 읽는다 ("가위바위보 보!" → 보)
_CHANT = re.compile(r"안\s*내면\s*(?:진\s*(?:거야|거|다)|술래)|가위\s*바위\s*보|묵\s*찌\s*빠|하나\s*둘\s*셋")

# ---- 손 읽기 ---------------------------------------------------------------
_SUF_DO = r"낼래요|낼게요|낼래|낼게|낼께|낸다|낼거야|낼꺼야|냈어|냈지|할래요|할게요|할래|할게|할께|할거야"
_SUF_LONG = rf"(?:이야|이요|이다|이지|요|야|다|지|으로|로|을|를|내요|내|{_SUF_DO})"       # 가위·바위·주먹·보자기
_SUF_MUK = rf"(?:이야|이요|이다|이지|요|야|으로|을|{_SUF_DO})"                             # 묵 ('묵다'·'묵지'는 아님)
_SUF_SHORT = rf"(?:요|야|로|를|{_SUF_DO})"                                                  # 보·빠·찌 ('보다'·'보내'·'빠지'는 아님)
_PRE = r"(?:나는|난|내가|저는|제가|나도|이번엔|이번에는|이번에도)"
_HAND_WORDS = (
    ("scissors", re.compile(rf"({_PRE})?가위({_SUF_LONG})?")),
    ("scissors", re.compile(rf"({_PRE})?찌({_SUF_SHORT})?")),
    ("rock", re.compile(rf"({_PRE})?(?:바위|주먹)({_SUF_LONG})?")),
    ("rock", re.compile(rf"({_PRE})?묵({_SUF_MUK})?")),
    ("paper", re.compile(rf"({_PRE})?보자기({_SUF_LONG})?")),
    ("paper", re.compile(rf"({_PRE})?빠({_SUF_SHORT})?")),
    ("paper", re.compile(rf"({_PRE})?보({_SUF_SHORT})?")),
)
# 손 뒤에 따로 오는 말: "가위 낼래"·"보 낼 거야"
_VERB = re.compile(rf"(?:{_SUF_DO}|낼|거야|꺼야|거예요|냈다|내요|내|이야|야|요|이다|다|이지|지|이요|줄게|내야지|지롱|이지롱)")
# 손을 말하는 꼴의 표시: "난 보"·"이번엔 보"
_MARK = re.compile(r"(?:나는|난|나|내가|저는|전|저|제가|나도|이번엔|이번에는|이번에도|이번에|이번)")
_FILL = re.compile(r"(?:음+|으음|어+|엄|흠+|아+|에|에이|에잇|얍|짠|자|자자|그럼|그러면|좋아|좋았어|오케이|테미야|테미|하나|둘|셋|"
                   r"다시|또|한번|아니|아니야|아냐|아니다|말고|그냥|진짜|정말|이걸로|이거로|뭐|응|웅|그래|와|우와|간다|받아라|"
                   r"건데|거든)")
# 손 뒤에 오면 그 손이 아니라는 말: "가위 아니야"·"보 말고" (앞에 오면 고쳐 말하기 — "가위 아니 바위")
_NEG_AFTER = re.compile(r"(?:아니|아니야|아냐|아니다|아니고|아닌데|아니거든|아니지|말고)")
# Temi 손을 말하는 표시: "너는 가위"(맞히기) — 그 뒤 손은 아이 손이 아니다. 테미·테미야는 부르는 말이라 군말(_FILL)
_YOU = re.compile(r"(?:너|넌|너는|너도|네가|니가)")

# ---- 시작 말 ---------------------------------------------------------------
_GAME = r"(가위바위보|묵찌빠)"
_START_PRE = (r"(?:테미야|테미|temi야|temi|우리|나랑|저랑|나하고|저하고|같이|그럼|그러면|이제|있잖아|심심해|심심한데|심심하다|심심해서|"
              r"음|어|아|야|빨리|얼른|또|다시|한번더|한판더|한번만|한판만|너랑|테미랑|나|저|우리같이)*")
_START_POST = (r"(?:게임|놀이|한판|한번|한게임|좀|도|를|을|이나|나|같이|다시|또|한판더|한번더|한판만|한번만)*"
               r"(?:하자|하자요|할래|할래요|해|해요|해줘|해줄래|해주세요|하고싶어|하고싶어요|하고싶다|하고싶은데|해볼래|해보자|해볼까|"
               r"할까|할까요|하고놀자|놀자|시작|시작하자|시작해)?")
_START_RX = re.compile(_START_PRE + _GAME + _START_POST)
_START_NOT = re.compile(r"싫|안\s*(?:해|할|하|놀)|하지\s*(?:마|말)|말고|그만|재미\s*없|못\s*해|지겨|지루|몰라|모르")
# 남이 하자고 한 말을 전함: "동생이 가위바위보 하재"·"하자고 했어"
_START_REPORTED = re.compile(r"하재요?$|하자고|하자는데|하자던데|한대요?$|하래요?$|한다던데")

# ---- 끝·응·아니·머뭇거림 ------------------------------------------------------
_END_FILL = r"(?:이제|테미야|테미|아|음|어|나|난|나는|진짜|정말|그냥|게임|놀이|요|우리|좀|다|에이|흥)*"
_END = re.compile(_END_FILL + r"(?:그만(?:할래요|할래|하자|해요|해|할게|하고싶어|둘래|두자|하자요)?|그만그만|"
                  r"끝(?:내자|낼래|낼게|이야|야|났어|났다)?|안할래(?:요)?|안해(?:요)?|안할거야|안하고싶어|하기싫어|"
                  r"재미없어(?:요)?|재미없다|재미없음|지겨워|지루해|이제됐어|됐어)" + _END_FILL)
_NO = re.compile(r"(?:아니|아니야|아냐|아니요|싫어|싫어요|됐어|별로|노|안해|괜찮아)+")
_AGAIN = re.compile(r"(?:응+|웅|어|네|예|좋아|그래|콜|오케이|ok|한판더|한번더|한판|한번|더|또|다시|계속|하자|할래|해|고고|그럼|"
                    r"테미야|테미|빨리|얼른)+")
_AGAIN_CORE = re.compile(r"응|웅|어|네|예|좋아|그래|콜|오케이|ok|한판|한번|더|또|다시|계속|하자|할래|해|고고")
# 게임 중 그만하자는 말에 든 낱말 (stop_said). '끝'은 end_said 가 본다("끝말잇기"·"어디가 끝이야?"는 아니다)
_STOP_WORD = re.compile(r"싫|안\s*(?:하|할|해|놀)|그만|재미\s*없|됐어|지겨|지루|(?:다른|딴)\s*(?:거|걸|것|게임|놀이)")
_THINK = re.compile(r"(?:음+|으+음|어+|엄+|흠+|흐음|아+|에|글쎄|글쎄요|잠깐|잠깐만|잠시만|기다려|뭐낼까|뭘낼까|뭐내지|뭐낼지|뭐내|"
                    r"고민중|고민돼|고민|생각중|생각)*")


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", _SKIP.sub(" ", (text or "").lower())).strip()


def _flat(text: str) -> str:
    return re.sub(r"\s+", "", _clean(text))


def _unchanted(text: str) -> str:
    return re.sub(r"\s+", " ", _CHANT.sub(" ", _clean(text))).strip()


def _hand_word(word: str) -> Optional[tuple[str, bool]]:
    """낱말 하나가 손인가 → (손, 꾸밈이 붙었나). '보'·'빠'·'찌'처럼 짧은 손은 꾸밈이 붙으면 손을 말하는 꼴이다."""
    for hand, rx in _HAND_WORDS:
        m = rx.fullmatch(word)
        if m:
            return hand, bool(m.group(1) or m.group(2))
    return None


def _cut_chant(words: list[str]) -> bool:
    """외치다 잘린 말: 마지막 두 손 낱말이 꾸밈 없이 나란히 '가위 바위'("가위 바위" — '보' 앞에서 음성 인식이 끊겼다)."""
    return len(words) >= 2 and words[-2:] == ["가위", "바위"]


def read_hand(text: str) -> Optional[str]:
    """SPEC 19.4. 말 전체가 손·손 내는 말·군말로만 이루어질 때 마지막 손. 아니면 None.
    마지막 손 뒤에 아니라는 말("가위 아니야"·"보 말고"), 마지막 손이 Temi 손 맞히기("너는 가위"), 잘린 외침("가위 바위")도 None."""
    rest = _unchanted(text)
    words = rest.split()
    if not words or _cut_chant(words):
        return None
    short = len(rest.replace(" ", "")) <= SHORT_PAPER_LEN
    marked = any(_VERB.fullmatch(w) or _MARK.fullmatch(w) for w in words)
    hands: list[tuple[str, bool]] = []                 # (손, Temi 손을 말하는 중인가)
    you = False
    negated = False
    for w in words:
        hit = _hand_word(w)
        if hit and hit[0] == "paper" and w == "보" and not (short or marked):
            hit = None                                 # 긴 말 속 '보' 하나는 손이 아닐 수 있다 ("음 그럼 테미야 보")
        if hit:
            hands.append((hit[0], you))
            negated = False
        elif _YOU.fullmatch(w):
            you = True
        elif _MARK.fullmatch(w):
            you = False                                # "너는 가위 나는 바위" — 다시 아이 손
        elif _NEG_AFTER.fullmatch(w):
            negated = bool(hands)
        elif not (_VERB.fullmatch(w) or _FILL.fullmatch(w)):
            return None                                # 손 이야기가 아닌 낱말이 있다 ("바위에 앉았어"·"가방 봐")
    if not hands or negated or hands[-1][1]:
        return None
    return hands[-1][0]


def start_kind(text: str, loose: bool = False) -> Optional[str]:
    """SPEC 19.3 게임 시작 말 → "rps" | "mjb" | None. 싫다는 말·지난 일·남의 말은 아니다."""
    flat = _flat(text)
    if not flat or not re.search(_GAME, flat) or _START_NOT.search(_clean(text)):
        return None
    if past_story(text) or push_story(text) == "reported" or _START_REPORTED.search(flat):
        return None
    kind = "mjb" if "묵찌빠" in flat else "rps"
    if loose:
        return kind
    return kind if len(flat) <= START_MAX_LEN and _START_RX.fullmatch(flat) else None


def start_blocked(text: str) -> bool:
    """LLM 이 game 으로 골랐어도 시작하지 않는 말: 싫다는 말("가위바위보 싫어")·하지 말라는 말."""
    return bool(_START_NOT.search(_clean(text)))


def _answer_flat(text: str) -> str:
    flat = re.sub(r"\s+", "", _unchanted(text))
    return flat if len(flat) <= ANSWER_MAX_LEN else ""


def end_said(text: str) -> bool:
    """끝 말: "그만"·"그만할래"·"안 할래"·"끝"·"재미없어" (군말과 게임 이름은 함께 있어도 된다). "끝말잇기"·"어디가 끝이야?"는 아니다."""
    flat = _answer_flat(text)
    return bool(flat) and bool(_END.fullmatch(flat))


def no_said(text: str) -> bool:
    """"한 판 더?"에 대한 '아니'."""
    flat = _answer_flat(text)
    return bool(flat) and bool(_NO.fullmatch(flat))


def again_said(text: str) -> bool:
    """"한 판 더?"에 대한 '응'·"한 판 더"·"또 하자"."""
    flat = _answer_flat(text)
    return bool(flat) and bool(_AGAIN.fullmatch(flat)) and bool(_AGAIN_CORE.search(flat))


def stop_said(text: str) -> bool:
    """게임 중의 그만하자는 말 (19.5 보강): 손이 없고 짧고(공백 뺀 STOP_MAX_LEN 자 이하) 싫다·안 해·그만·재미없·안 놀·다른 거 낱말이 있다.
    지난 일("어제 그거 싫었어")·남의 말("동생이 하기 싫대")은 아니다."""
    rest = _unchanted(text)
    flat = rest.replace(" ", "")
    if not flat or len(flat) > STOP_MAX_LEN or read_hand(text) or not _STOP_WORD.search(rest):
        return False
    return not (past_story(text) or push_story(text) == "reported" or _START_REPORTED.search(flat))


def chant_only(text: str) -> bool:
    """외치는 말만("가위바위보!"·"가위 바위 보"·"하나 둘 셋") — 군말("음")이 함께 있어도 된다."""
    return bool(_CHANT.search(_clean(text))) and filler(text)


def filler(text: str) -> bool:
    """손이 아닌 짧은 말: "음"·"어"·"잠깐만"·"뭐 낼까" · 외치는 말만("가위바위보!")."""
    if not _clean(text):
        return False
    flat = re.sub(r"\s+", "", _unchanted(text))
    return len(flat) <= ANSWER_MAX_LEN and bool(_THINK.fullmatch(flat))


# ---- 진행 ------------------------------------------------------------------
def pick_hand() -> str:
    """Temi 의 손. 라운드가 시작될 때(아이 말을 듣기 전) 한 번 뽑는다."""
    return secrets.choice(HANDS)


def hand_action(hand: Optional[str] = None, shake: bool = False) -> dict:
    """서보 손 로봇 동작 (SPEC 21.2): hand 지시봉만 올리고 나머지는 내린다(None 이면 모두 내림).
    shake: 내리기 전에 세 지시봉을 짧게 두 번 흔든다("가위, 바위, 보!" 부르기와 같이). 손 이름은 rock|scissors|paper 만."""
    if hand is not None and hand not in HANDS:
        raise ValueError(f"show_hand 의 hand 는 {'|'.join(HANDS)} 또는 null 이어야 해요")
    return {"action": "show_hand", "hand": hand, "shake": bool(shake)}


def judge(child: str, temi: str) -> str:
    """가위바위보 판정: "child" | "temi" | "draw"."""
    if child == temi:
        return "draw"
    return "child" if BEATS[child] == temi else "temi"


def new_game(kind: str, now_iso: str) -> dict:
    return {"kind": kind if kind in KINDS else "rps", "stage": "ready", "round": 0, "score": {"child": 0, "temi": 0},
            "last": None, "attacker": None, "idle_since": now_iso}


def touch(g: dict, now_iso: str) -> dict:
    """아이가 말했다 → 2분 세기를 다시 (새 dict)."""
    return {**g, "idle_since": now_iso}


def play(g: dict, child: str, temi: str) -> tuple[dict, dict]:
    """한 판. (새 game, outcome) — outcome = {"phase": "rps"|"attack", "result", "point": None|"child"|"temi", "before", "after"}.
    가위바위보: 이긴 쪽 1점. 묵찌빠: 공격이 없으면 가위바위보로 공격을 정하고(비기면 다시), 공격 중 같은 손이면 공격한 쪽이 1점·새 판,
    다르면 그 판을 이긴 쪽이 공격."""
    before = g.get("attacker") if g.get("kind") == "mjb" else None
    point: Optional[str] = None
    if before in WHO:
        phase = "attack"
        if child == temi:
            result, point, after = before, before, None
        else:
            result = judge(child, temi)
            after = result
    else:
        phase = "rps"
        result = judge(child, temi)
        if g.get("kind") == "mjb":
            after = None if result == "draw" else result
        else:
            after = None
            point = None if result == "draw" else result
    score = dict(g["score"])
    if point:
        score[point] = int(score.get(point) or 0) + 1
    new = {**g, "stage": "ready", "round": int(g.get("round") or 0) + 1, "score": score,
           "last": {"child": child, "temi": temi, "result": result}, "attacker": after}
    return new, {"phase": phase, "result": result, "point": point, "before": before, "after": after}


def public(g: Optional[dict]) -> Optional[dict]:
    """converse(LLM) 맥락에 넣는 모양 — 이미 공개한 것만."""
    if not g:
        return None
    return {k: g.get(k) for k in ("kind", "round", "score", "last", "attacker")}
