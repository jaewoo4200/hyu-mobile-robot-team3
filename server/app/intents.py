"""말로 시키기 규칙 (SPEC 12). LLM 없이 아이 말에서 Temi 명령을 읽는다.

- rule_command(text): 짧고 분명한 명령만(멈춰·날 봐·돌아·고개·남은 거·다시 말해). 서버가 LLM 없이 바로 실행한다 (SPEC 12.1).
- parse(text): mock converse 가 쓰는 넓은 규칙(위치 낱말 + 동사, SPEC 12.4). 실제 LLM 이 없을 때·실패할 때 대신한다.
- rule_route(text): 여러 곳을 순서대로 (SPEC 12.6). 분명한 꼴(위치 낱말 2곳 이상·바구니 번호 나열·N번부터 M번까지·바구니 다)만
  규칙으로 읽어 LLM 없이도 된다. route_plan(stops)은 허용 목록·중복·최대 개수를 정리한다.
- 위치는 4.1 위치 키로만 돌려준다. 모르는 곳은 "?unknown", 위험한 곳은 "?danger", 번호 없는(또는 없는 번호의) 바구니는 "?basket".
- call_who(text, second): 말로 전화 걸기 (SPEC 15.5) — "엄마한테 전화해 줘"·"영상통화 하자". 부정·지난 일·남의 말·'전화기'는 아니다.
  rule_command 가 먼저 본다(intent "call"). hangup(text): 통화 화면의 "끊어" (SPEC 15.3).
- weather_question(text) / time_question(text): 날씨·시각 질문 (SPEC 14.3·14.4). 질문 꼴일 때만, 지난 일·이야기는 아니다.
- refusal_reason_hint(text): 거절 말에 이유가 들어 있는가 (SPEC 16.1) — 이유 없는 "하기 싫어"는 LLM 없이 이유만 묻는다.
  plain_refusal(text): 이유 없는 거절 말("그냥"·"싫어"), total_refusal(text): 하기 자체를 거절하는 말("하기 싫어"·"안 할래").
- voice_yes(text): 퀘스트 제안·「시작」 버튼에 대한 짧은 '응' 말 (SPEC 16.2) — "숨바꼭질 하자"·질문·'나중에'는 아니다.
- push_away(text)·dislike_temi_in(text)·push_repeat(text)·push_story(text): "뒤로 가"·"저리 가"·"너 싫어" (SPEC 18) — push_intents.py 에 있고
  여기서 다시 내보낸다. intent back·away 는 converse(LLM)도 고를 수 있다(INTENTS). dislike_said(text): 지난 일·남의 말이 아닌 "너 싫어".
- charge_said(text)·charge_blocked(text)·battery_question(text): 충전하러 가기·배터리 질문 (SPEC 23.2·23.4) — charge_intents.py 에 있고
  여기서 다시 내보낸다. rule_command·parse 는 "충전해"·"충전하러 가"를 intent charge 로 읽는다("충전하러 가"도 go 가 아니라 charge 로 통일).
어떤 결과도 실행 지시가 아니다. 실행 여부(퀘스트 중·원격·안전 화면)는 state.py 가 정한다.
"""
from __future__ import annotations

import re
from typing import Optional

from .push_intents import dislike_temi_in, push_away, push_repeat, push_story  # noqa: F401  (SPEC 18, 다시 내보냄)
from .charge_intents import battery_question, charge_blocked, charge_said, mentions_object  # noqa: F401  (SPEC 23, 다시 내보냄)

INTENTS = ("go", "go_and_back", "route", "come", "look", "stop", "turn", "head", "status", "repeat", "call", "back", "away",
           "game", "purifier", "charge", "chat")   # game: 가위바위보·묵찌빠 시작 (SPEC 19 — 판정은 서버 game.py)
#                                        # purifier: 공기청정기 켜기·끄기·상태 묻기 (SPEC 20.5 — 켜고 끄는 것은 서버 규칙)
#                                        # charge: 충전하러 홈베이스로 (SPEC 23.2 — 미루기·안 가기는 서버 규칙)
PUSH_INTENTS = ("back", "away")   # 뒤로 가·저리 가 (SPEC 18) — 제자리에서 조금 물러나기라 이동 금지(12.1)에 걸리지 않는다
MOVE_INTENTS = ("go", "go_and_back", "route", "come")
ROUTE_MIN, ROUTE_MAX = 2, 5   # 여러 곳을 순서대로 (SPEC 12.6): 2~5곳
# 아이 명령으로 갈 수 있는 곳 (SPEC 12.2). kitchen_watch·toy_box_side·toy_box·here 는 아이 명령 대상이 아니다.
CHILD_GO_TARGETS = ("home_base", "entrance", "living", "child_room", "reading", "toy_box1", "toy_box2", "toy_box3", "test_spot")
TURN_DEGS = (90, -90, 180, -180, 360, -360)
RULE_MAX_LEN = 12          # 규칙 명령으로 읽는 말의 최대 길이(공백·문장부호 뺀 글자 수). 긴 말은 LLM 이 맥락으로 판단한다.

KNOWN_PLACES_LINE = "거실·입구·아이 방은 갈 수 있어."
UNKNOWN_PLACE_LINE = "거기는 아직 몰라. " + KNOWN_PLACES_LINE
DANGER_PLACE_LINE = "거기는 위험해서 안 가. " + KNOWN_PLACES_LINE
WHICH_BASKET_LINE = "몇 번 바구니로 갈까? 1번, 2번, 3번이 있어."

_NUM = {"1": 1, "일": 1, "하나": 1, "한": 1, "첫": 1,
        "2": 2, "이": 2, "둘": 2, "두": 2,
        "3": 3, "삼": 3, "셋": 3, "세": 3}

# (정규식, 위치) — 앞에서부터 먼저 맞는 것. '#'은 바구니 번호 자리.
_PLACES: list[tuple[str, str]] = [
    (r"주방|부엌|욕실|화장실", "?danger"),
    (r"안방|베란다|다용도실|서재|옷방|계단|이층|2층", "?unknown"),
    (r"테스트\s*(?:위치|자리|장소)", "test_spot"),          # 2026-11-24 Temi 에 저장한 시험용 위치 ('테스트'만으로는 아님)
    (r"입구|현관|대문|문\s*앞", "entrance"),
    (r"거실", "living"),
    (r"장난감\s*([1-3])(?!\d)", "toy_box#"),
    (r"(?:바구니|상자|통)\s*([1-3])(?!\d)\s*번?", "toy_box#"),
    (r"(?:바구니|상자|통)\s*(일|이|삼|하나|둘|셋)\s*번", "toy_box#"),
    (r"([1-3]|일|이|삼|한|두|세|첫)\s*번\s*(?:째\s*)?(?:장난감\s*)?(?:바구니|상자|통)", "toy_box#"),
    (r"바구니|장난감\s*(?:상자|통)", "?basket"),
    (r"홈\s*베이스|충전|(?<![가-힣])홈(?=으로|에|까지|$|\s)", "home_base"),
    (r"독서\s*(?:구역|하는\s*곳|하는\s*데)?|책\s*읽는\s*(?:곳|데)", "reading"),
    (r"(?:내|네|아이|우리)\s*방|(?<![가-힣])방(?=으로|에|까지|$|\s)", "child_room"),
]
# 위치 뒤 이동 동사: "거실로 가", "거실 가 봐", "입구로 와 줘", "충전하러 가" ("가방"의 '가'는 아님)
_GO_VERB = re.compile(r"^\s*(?:하러|으로|로|에|에게|까지|쪽으로|쪽)?\s*(?:좀\s*|한\s*번\s*|빨리\s*|얼른\s*|먼저\s*)?"
                      r"(?:가|와|이동(?:해)?|출발|갈래|갈까|올래|가볼래|가\s*볼래|와\s*볼래|움직여|움직일래)"
                      r"(?:\s*(?:봐|줘|자|라|요|서|볼래|볼까|줄래|줘라|보자|봐줘|봐\s*줘|줄\s*수\s*(?:있어|있니|있을까)))?\s*(?:$|[\s!?.,~])")
_GO_BACK = re.compile(r"갔다\s*(?:가|와|오)|다녀\s*(?:와|오|올)|찍고\s*(?:와|오)")
_RETURN = re.compile(r"와|올래|오자|돌아\s*오|돌아올")   # "올게"(내가 다녀올게)는 아이 자신의 말이라 넣지 않는다
_COME = re.compile(r"이리\s*(?:로\s*)?와|일루\s*와|따라\s*(?:와|올래|오)|(?:여기|이쪽)\s*(?:로|으로)?\s*(?:다시\s*)?와|"
                   r"(?:나한테|내\s*옆에|내\s*옆으로|옆으로)\s*와|^(?:다시\s*|빨리\s*)?돌아\s*와")
# "거기서 뭐해"의 '거기서', "가만히 앉아서 …"는 멈춤이 아니다 → 말 끝에 올 때만
_STOP_STRONG = re.compile(r"멈춰|멈추(?!지)|스톱|stop|정지(?!하지)|거기\s*서\s*(?:봐|라|줘)?$|가만히\s*(?:있어|있어봐|있어라|좀)?$|"
                          r"그만\s*(?:가|와|따라|돌|움직)", re.I)
_STOP_EXACT = {"서", "서봐", "서라", "서줘"}
_STOP_WEAK = re.compile(r"^그만(?:해|하자|해줘|둬|해라)?$")      # 움직이는 중일 때만 '멈춰'로 본다 (아니면 거절·끝내기일 수 있음)
_LOOK = re.compile(r"(?:^|\s)(?:날|나를|나|이쪽|이쪽을|여기|여기를)\s*(?:좀\s*)?(?:봐|쳐다\s*봐|바라\s*봐)(?!도|서)")
_HEAD_UP = re.compile(r"고개\s*(?:좀\s*)?(?:들|올려|위)|^(?:위|위를|위쪽)\s*(?:좀\s*)?봐")
_HEAD_DOWN = re.compile(r"고개\s*(?:좀\s*)?(?:숙|내려|아래|떨궈)|^(?:아래|아래를|아래쪽)\s*(?:좀\s*)?봐")
_STATUS = re.compile(r"남은\s*(?:거|것|게|건|퀘스트|할\s*일)?\s*(?:뭐|몇|있)|뭐\s*남았|몇\s*개\s*남|뭐\s*해야|"
                     r"할\s*일\s*(?:이\s*)?(?:뭐|몇|있|남)|몇\s*점|점수\s*(?:몇|얼마|알려|좀)")
_REPEAT = re.compile(r"다시\s*(?:한\s*번\s*)?(?:말해|얘기해|말\s*해)|한\s*번\s*더\s*(?:말해|얘기)|뭐라고|뭐라구|못\s*들었|안\s*들려")
_NEGATED = re.compile(r"지\s*마|지\s*말|하지\s*말")
_ASKING = re.compile(r"(?:와|가|해|봐|돌아|있어)도\s*(?:돼|되|될)|될까")   # "화장실 갔다 와도 돼?"는 허락을 묻는 말


def _flat(text: str) -> str:
    return re.sub(r"[\s.!?~,…]+", "", text or "")


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[.!?~,…]+", " ", (text or "").strip())).strip()


def find_place(text: str) -> tuple[Optional[str], Optional[str], int]:
    """(위치 키 또는 '?unknown'·'?danger'·'?basket', 아이가 쓴 낱말, 낱말 끝 위치). 없으면 (None, None, -1)."""
    t = text or ""
    for pat, loc in _PLACES:
        m = re.search(pat, t)
        if not m:
            continue
        if "#" in loc:
            n = _NUM.get(re.sub(r"\s+", "", m.group(1)))
            if not n:
                continue
            loc = loc.replace("#", str(n))
        return loc, m.group(0).strip(), m.end()
    return None, None, -1


def place_key(raw: Optional[str]) -> Optional[str]:
    """LLM 이 돌려준 to(위치 키 또는 한국어 이름)를 위치 키로. 모르면 None."""
    if not raw:
        return None
    raw = str(raw).strip()
    if raw in CHILD_GO_TARGETS or raw in ("toy_box", "toy_box_side", "kitchen_watch", "here"):
        return raw
    loc, _, _ = find_place(raw)
    return loc


DANCE_RE = re.compile(r"춤\s*(?:좀\s*)?(?:춰|출래|춰\s*줘|춰\s*봐|보여)")


def turn_deg(text: str) -> Optional[int]:
    t = _clean(text)
    if re.search(r"돌아\s*(?:와|가|오|올|갈)|돌고\s*(?:와|오)", t):
        return None                                            # 돌아오기·돌아가기는 회전이 아니다
    if re.search(r"한\s*바퀴|빙글|빙그르", t) or DANCE_RE.search(t):
        return 360                                             # "춤 춰 줘" → 한 바퀴 (SPEC 14.5)
    if re.search(r"뒤\s*(?:로|를|쪽으로)?\s*돌", t):
        return 180
    if re.search(r"왼쪽|왼편", t) and "돌" in t:
        return -90
    if re.search(r"오른쪽|오른편", t) and "돌" in t:
        return 90
    if _flat(t) in ("돌아", "돌아봐", "돌아줘", "돌아라", "돌아볼래", "돌아줄래", "돌래", "돌아돌아"):
        return 360
    return None


def normalize_deg(deg) -> int:
    """LLM 이 준 각도를 허용 각도(±90·±180·±360)로. 없거나 0이면 360."""
    try:
        d = int(deg)
    except (TypeError, ValueError):
        return 360
    if d in TURN_DEGS:
        return d
    if not d:
        return 360
    a = abs(d)
    return (-1 if d < 0 else 1) * (360 if a > 270 else 180 if a > 135 else 90)


def _head_dir(text: str) -> Optional[str]:
    t = _clean(text)
    if _HEAD_DOWN.search(t):
        return "down"
    if _HEAD_UP.search(t):
        return "up"
    return None


def _stop_kind(text: str) -> Optional[str]:
    """'strong'(멈춰·스톱·거기 서) | 'weak'(그만 — 움직이는 중일 때만) | None."""
    t = _clean(text)
    if _STOP_STRONG.search(t) or _flat(t) in _STOP_EXACT:
        return "strong"
    if _STOP_WEAK.match(_flat(t)):
        return "weak"
    return None


def stop_kind(text: str) -> Optional[str]:
    """멈춤 말의 세기 (state.py 가 LLM stop 을 다시 확인할 때): 'strong' | 'weak' | None."""
    return _stop_kind(text)


def _is_repeat(text: str) -> bool:
    t = _clean(text)
    # "엄마가 뭐라고 했는데"는 부모 이야기(SPEC 10.9) — 다시 말해 달라는 게 아니다
    return bool(_REPEAT.search(t)) and not re.search(r"엄마|아빠|선생님|할머니|할아버지", t)


def rule_command(text: str, second: Optional[str] = None) -> Optional[dict]:
    """짧고 분명한 명령만 (SPEC 12.1). 이동(go·go_and_back·come)은 여기서 읽지 않는다 — converse 몫.
    {"intent": "stop", "weak": bool} | {"intent": "repeat"|"look"|"status"} | {"intent": "head", "dir"} | {"intent": "turn", "deg"}
    | {"intent": "call", "who"} (SPEC 15.5, second = 둘째 보호자 이름) | {"intent": "charge"} (SPEC 23.2) | None"""
    t = _clean(text)
    if not t:
        return None
    who = call_who(text, second)          # 앞말이 붙은 전화 말도 꼬리로 읽는다 (길이 한도는 call_who 안에서)
    if who:
        return {"intent": "call", "who": who}
    if charge_said(text):                 # "충전해"·"충전하러 가" (SPEC 23.2, 길이 한도는 charge_said 안에서)
        return {"intent": "charge"}
    if len(_flat(t)) > RULE_MAX_LEN:
        return None
    stop = _stop_kind(t)
    if stop:
        return {"intent": "stop", "weak": stop == "weak"}
    if _NEGATED.search(t) or _ASKING.search(t):                # "돌지 마", "나 봐도 돼?" 는 명령이 아니다
        return None
    if _is_repeat(t):
        return {"intent": "repeat"}
    d = _head_dir(t)
    if d:
        return {"intent": "head", "dir": d}
    deg = turn_deg(t)
    if deg is not None:
        return {"intent": "turn", "deg": deg}
    if _LOOK.search(t):
        return {"intent": "look"}
    if _STATUS.search(t):
        return {"intent": "status"}
    return None


# ---------------------------------------------------------------- 여러 곳을 순서대로 (SPEC 12.6)
# 숫자만 있는 'N번'을 바구니로 읽는 맥락 (이 집에서 번호가 붙은 곳은 바구니뿐)
_BASKET_CTX = re.compile(r"장난감|바구니|상자|순서대로|차례로|차례대로|순찰")
_RANGE = re.compile(r"(?:(?:장난감|바구니|상자)\s*)?(\d{1,2})\s*번?\s*(?:바구니|상자)?\s*(?:에서\s*부터|에서|부터)\s*"
                    r"(?:(?:장난감|바구니|상자)\s*)?(\d{1,2})\s*번?\s*(?:바구니|상자)?\s*까지")
# "바구니 다/전부/모두", "모든 바구니", "바구니 세 개" ('다음·다른·다녀·다시'의 '다'는 아니다.
#  "상자 다 넣었어"·"바구니 다 찼어"의 '다'는 넣기·채우기를 꾸미는 말이라 아니다)
_ALL_BASKETS = re.compile(r"(?:장난감\s*)?(?:바구니|상자)\s*(?:들)?\s*(?:을|를)?\s*"
                          r"(?:다(?!음|른|르|녀|니|섯|시|가|들|\s*(?:넣|담|치우|치웠|정리|했|됐|찼|채|모았|끝))|전부|모두|싹|"
                          r"(?:세|3)\s*(?:개|군데)\s*(?:다|전부|모두)?)|"
                          r"(?:모든|(?:세|3)\s*(?:개|군데)\s*(?:의)?)\s*(?:장난감\s*)?(?:바구니|상자)")
_NUM_ITEMS = (
    re.compile(r"(?<!\d)(\d{1,2})\s*번(?!\s*째)(?:\s*(?:바구니|상자))?"),                       # "2번", "2번 바구니"
    re.compile(r"(?<!\d)(\d{1,2})(?=\s*(?:[,，]|(?:이랑|랑|하고|그리고)?\s*\d))"),               # "1, 2, 3번"의 1·2
)
# 말 끝이 이동하라는 말이어야 한다 (공백 뺀 글자에서): "돌아줘"·"가 봐"·"다시 와"·"순찰해 줘"·"순서대로" …
# 지난 일("돌아다녔어"·"갔다 왔어")·설명("바구니에 넣었어")은 여기서 걸러진다.
_ROUTE_END = re.compile(
    r"(?:가|와|돌아|순찰|순찰해|들러|이동|이동해|출발|출발해|갈래|올래|돌래|가자|돌자|오자|확인해|둘러봐|살펴봐|"
    r"순서대로|차례로|차례대로)"
    r"(?:봐|줘|자|라|요|볼래|볼까|줄래|줘라|보자|봐줘|줘요|주세요|줄수있어|줄수있니|줄수있을까)?$")
_BARE_RANGE = re.compile(r"^(?:장난감|바구니|상자)?\d{1,2}번?(?:바구니|상자)?(?:에서부터|에서|부터)(?:장난감|바구니|상자)?\d{1,2}번?"
                         r"(?:바구니|상자)?까지(?:다|전부|모두)?$")
# 말 끝(마지막 곳 뒤)의 '돌아오기': "다시 와"·"돌아와"·"제자리로"·"여기로 와"·"갔다 와"·"돌고 와"·"보고 와"
_ROUTE_BACK = re.compile(r"다시\s*(?:(?:여기|이리)\s*(?:로|으로)?\s*)?(?:와|오|올)|돌아\s*(?:와|오|올)|제자리|원래\s*자리|처음\s*자리|"
                         r"(?:여기|이리)\s*(?:로|으로)?\s*(?:다시\s*)?(?:와|오|올)|(?:갔다|다녀|돌고|들렀다)\s*(?:가\s*)?(?:와|오|올)|(?:보고|찍고|확인하고|둘러보고|살펴보고)\s*(?:와|오|올)")
# 고르는 말·비교·빼기는 규칙으로 읽지 않는다 ("1번 말고 2번으로 가", "거실이랑 입구 중에 어디가 좋아") → converse.
# '○○ 가기 전에 △△ 가'는 말한 순서와 갈 순서가 거꾸로라 규칙으로 읽지 않는다.
_ROUTE_NOT = re.compile(r"말고|아니고|아니라|대신|빼고|중에|전에")
_ROUTE_NOT_END = re.compile(r"(?:어디|누|뭐|엄마|아빠)가$")
# 안 하겠다는 말: "거실이랑 입구 안 가"·"못 가"·"안 갈래"·"1번 안 가고 2번 3번 가" → converse
_ROUTE_NEG = re.compile(r"(?:^|\s)(?:안|못)\s*(?:가|와|오|갈|올|돌|들르|들러|들렀|이동|출발|순찰|확인|둘러|살펴)")
# 말 끝 '가/와'가 가져오기·데려오기의 일부: "바구니 다 가져와"·"1번 2번 바구니 들고 와" — 그곳에 들르라는 말이 아니다
_CARRY_BEFORE_END = ("가져", "데려", "들고", "갖고", "가지고", "데리고", "사다", "챙겨", "꺼내", "따라")
# 지난 일 꼴(종성 ㅆ + 끝말): "왔어"·"갔어"·"돌아다녔어"·"넣었으니까" … '있어'(갈 수 있어)·'겠어'(갔으면 좋겠어)는 아니다
_PAST_TAILS = ("어요", "어", "는데", "거든", "잖아", "으니까", "니까", "으니", "니", "지", "네", "다")
_PAST_TAILS_MID = ("어요", "어", "는데", "거든", "잖아", "으니까", "니까", "으니")   # 말 가운데는 '갔다 와'의 '갔다'를 빼고


def _ss_syllable(ch: str) -> bool:
    """종성이 ㅆ 인 한글 음절인가 (있·겠 제외)."""
    code = ord(ch) - 0xAC00
    return 0 <= code < 11172 and code % 28 == 20 and ch not in "있겠"


def _past_word(word: str, tails: tuple[str, ...]) -> bool:
    for tail in tails:
        if word.endswith(tail) and len(word) > len(tail) and _ss_syllable(word[-len(tail) - 1]):
            return True
    return False


def past_story(text: str) -> bool:
    """말 끝이 지난 일 꼴인가 ("거실 갔다가 입구 갔다 왔어"·"거실이랑 방 돌아다녔어"·"엄마가 가 보라고 했어").
    아이가 이미 한 일·남의 말을 전하는 말이라 Temi 를 움직이라는 명령이 아니다 (SPEC 12.4·12.6). 규칙만."""
    words = _clean(text).split()
    return bool(words) and _past_word(words[-1], _PAST_TAILS)


def dislike_said(text: str) -> bool:
    """말 속에 Temi 가 싫다는 말("너 싫어 바보야"·"너 싫다고 했잖아")이 있고, 묻는 말·남의 말을 전함("친구가 너 싫다고 했어")·
    지난 일이 아닌가 — 아이가 되풀이하는 말("너 싫다고 했지")은 지난 일 꼴이어도 맞다 (SPEC 18.3·18.5, 규칙)."""
    if "?" in (text or "") or not dislike_temi_in(text) or push_story(text) == "reported":
        return False
    return not past_story(text) or push_repeat(text)


def _has_past_clause(t: str) -> bool:
    """말 속에 지난 일 꼴의 낱말이 있다 ("엄마 현관에 왔어 거실로 와"·"다 넣었어 바구니 다 확인해 줘")."""
    return any(_past_word(w, _PAST_TAILS_MID) for w in t.split())
ROUTE_DROP_REASON = {"?danger": "위험해서", "kitchen_watch": "위험해서", "?unknown": "아직 몰라서", "?basket": "어딘지 몰라서",
                     "toy_box": "어딘지 몰라서", "toy_box_side": "못 가는 곳이라"}


def _basket(n: int) -> tuple[str, str]:
    return (f"toy_box{n}" if 1 <= n <= 3 else "?basket"), f"{n}번 바구니"


def _overlaps(s: int, e: int, spans) -> bool:
    return any(s < b and e > a for a, b, *_ in spans)


def _route_spans(t: str) -> list[tuple[int, int, list[tuple[str, str]]]]:
    """말 속 위치 언급을 나온 순서대로 [(시작, 끝, [(위치 키, 낱말)…])]. '○○에서'(출발한 곳)는 들를 곳이 아니라서 뺀다.
    1) 범위("1번부터 3번까지")·'바구니 다'·위치 낱말(거실·입구…)을 먼저 잡는다(겹치면 앞이 이긴다).
    2) 바구니 번호는 **번호 낱말 하나가 바구니 하나**다: "1번 바구니 2번 바구니"에서 '바구니 2번'(앞 바구니 + 뒤 번호)처럼
       여러 꼴이 같은 번호에 걸려도 번호 자리로 묶는다 — 어느 꼴을 먼저 보느냐에 따라 번호를 잃거나 순서가 바뀌지 않게.
    3) 번호에 붙은 '바구니'·'상자' 낱말은 그 번호의 일부다. 번호 없이 남은 '바구니'만 "?basket".
    4) 번호를 하나라도 말했으면(범위 포함) '바구니 다/전부/모두'는 그 번호들을 꾸미는 말이다 ("1번 2번 3번 바구니 다 돌아봐" →
       1·2·3 한 번씩, 1·2·1·2·3 이 아니다)."""
    fixed: list[tuple[int, int, list[tuple[str, str]]]] = []      # 범위·위치 낱말 (겹치면 앞이 이긴다)

    def add(s: int, e: int, items: list[tuple[str, str]]) -> bool:
        if items and not _overlaps(s, e, fixed):
            fixed.append((s, e, items))
            return True
        return False

    ranges = 0
    for m in _RANGE.finditer(t):
        a, b = int(m.group(1)), int(m.group(2))
        step = 1 if b >= a else -1
        ranges += add(m.start(), m.end(), [_basket(n) for n in range(a, b + step, step)][:10])
    alls = [(m.start(), m.end()) for m in _ALL_BASKETS.finditer(t) if not _overlaps(m.start(), m.end(), fixed)]
    for pat, loc in _PLACES:
        if "#" in loc or loc == "?basket":
            continue
        for m in re.finditer(pat, t):
            if not _overlaps(m.start(), m.end(), alls):
                add(m.start(), m.end(), [(loc, m.group(0).strip())])

    # 바구니 번호: 번호 낱말 자리(시작)마다 하나. 범위·바구니 다·위치 낱말 안의 번호는 뺀다.
    nums: dict[int, dict] = {}

    def num(m: re.Match, key: str, word: Optional[str]) -> None:
        ns, ne = m.start(1), m.end(1)
        if _overlaps(ns, ne, fixed) or _overlaps(ns, ne, alls):
            return
        x = nums.setdefault(ns, {"s": m.start(), "e": m.end(), "key": key, "word": word})
        x["s"], x["e"] = min(x["s"], m.start()), max(x["e"], m.end())
        if word and (not x["word"] or len(word) > len(x["word"])):
            x["word"] = word

    for pat, loc in _PLACES:
        if "#" not in loc:
            continue
        for m in re.finditer(pat, t):
            n = _NUM.get(re.sub(r"\s+", "", m.group(1)))
            if n:
                num(m, loc.replace("#", str(n)), m.group(0).strip())
    if _BASKET_CTX.search(t):
        for pat in _NUM_ITEMS:
            for m in pat.finditer(t):
                k, w = _basket(int(m.group(1)))
                num(m, k, w)
    # 번호 하나의 끝은 다음 번호 앞까지만 ('바구니 2번'의 '바구니'는 앞 번호의 꼬리이기도 하다) — '○○에서'·돌아오기 말을 볼 자리
    order = sorted(nums)
    spans = list(fixed)
    for j, ns in enumerate(order):
        x = nums[ns]
        nxt = order[j + 1] if j + 1 < len(order) else len(t)
        spans.append((ns, max(min(x["e"], nxt), ns + 1), [(x["key"], x["word"] or f"{x['key'][-1]}번 바구니")]))
    covered = [(x["s"], x["e"]) for x in nums.values()] + fixed
    if nums or ranges:
        covered += alls                               # 번호를 꾸미는 '바구니 다' — 따로 곳을 더하지 않는다
    else:
        spans += [(s, e, [_basket(1), _basket(2), _basket(3)]) for s, e in alls]
        covered += alls
    for pat, loc in _PLACES:
        if loc != "?basket":
            continue
        for m in re.finditer(pat, t):
            if not _overlaps(m.start(), m.end(), covered):
                spans.append((m.start(), m.end(), [(loc, m.group(0).strip())]))
                covered.append((m.start(), m.end()))
    spans.sort(key=lambda x: x[0])
    return [x for x in spans if not re.match(r"\s*에서(?!\s*부터)", t[x[1]:])]


def _charge_home_only(items: list) -> bool:
    """'충전'과 '홈베이스'를 두 곳으로 읽었을 뿐인가 ("충전하러 홈베이스로 가?") — 순찰이 아니다. 충전하라는 말인지는
    charge_said(규칙)나 converse(LLM, 서버가 charge 로 통일·재확인)가 본다 (SPEC 23.2, 2026-12-08 리뷰 반영)."""
    return {k for k, _ in items} == {"home_base"} and any("충전" in (w or "") for _, w in items)


def rule_route(text: str) -> Optional[dict]:
    """여러 곳을 순서대로 (SPEC 12.6) — 분명한 꼴만 규칙으로. LLM 없이 바로 실행한다(규칙 우선).
    위치 언급이 2곳 이상(바구니 범위·'바구니 다'는 한 번에 여러 곳)이고 말 끝이 이동하라는 말이면
    {"intent": "route", "stops": [위치 키 또는 '?…'], "words": [아이가 쓴 낱말], "back": bool, "move": True}. 아니면 None.
    한 곳 + "갔다가 … 와"는 여기서 읽지 않는다(지금처럼 go_and_back). 허용 목록 정리는 route_plan."""
    t = _clean(text)
    if not t or _NEGATED.search(t) or _ASKING.search(t) or _ROUTE_NOT.search(t) or _ROUTE_NEG.search(t):
        return None
    if _has_past_clause(t):                  # "엄마 현관에 왔어 거실로 와"의 현관은 들를 곳이 아니다 → converse
        return None
    f = _flat(t)
    if _ROUTE_NOT_END.search(f):
        return None
    spans = _route_spans(t)
    items = [x for _, _, xs in spans for x in xs]
    if len(items) < ROUTE_MIN or _charge_home_only(items):
        return None
    end = _ROUTE_END.search(f)
    if end and f[:end.start()].endswith(_CARRY_BEFORE_END):
        end = None                           # "바구니 다 가져와" — 가져오기
    if not (end or _BARE_RANGE.match(f)):
        return None
    back = bool(_ROUTE_BACK.search(t[spans[-1][1]:]))
    return {"intent": "route", "stops": [k for k, _ in items], "words": [w for _, w in items], "back": back, "move": True}


def route_key(raw) -> str:
    """route 의 한 곳(위치 키·한국어 이름·'2번')을 위치 키 또는 '?danger'·'?unknown'·'?basket' 로."""
    s = str(raw or "").strip()
    m = re.fullmatch(r"(?:(?:장난감|바구니|상자)\s*)?(\d{1,2})\s*번?\s*(?:바구니|상자)?", s)
    if m:
        return _basket(int(m.group(1)))[0]
    if s.startswith("?"):
        return s if s in ("?danger", "?unknown", "?basket") else "?unknown"
    return place_key(s) or "?unknown"


def route_plan(stops, words=None) -> dict:
    """route 의 곳 목록 정리 (SPEC 12.6): 아이 명령 허용 목록(CHILD_GO_TARGETS)만 남기고, 이어서 같은 곳은 하나로, 최대 ROUTE_MAX곳.
    {"stops": [위치 키], "dropped": [(키, 아이 낱말 또는 None)], "truncated": bool, "back": bool}.
    맨 끝의 'here'(아까 그 자리)는 곳이 아니라 '돌아와'로 읽는다(back)."""
    raw = list(stops) if isinstance(stops, (list, tuple)) else []
    words = list(words) if isinstance(words, (list, tuple)) else []
    keep: list[str] = []
    dropped: list[tuple[str, Optional[str]]] = []
    back = False
    for i, r in enumerate(raw):
        key = route_key(r)
        if key == "here":
            back = back or i == len(raw) - 1
            continue
        if key not in CHILD_GO_TARGETS:
            w = words[i] if i < len(words) and words[i] else (str(r).strip() if re.search(r"[가-힣]", str(r)) else None)
            dropped.append((key, w))
            continue
        if keep and keep[-1] == key:
            continue
        keep.append(key)
    return {"stops": keep[:ROUTE_MAX], "dropped": dropped, "truncated": len(keep) > ROUTE_MAX, "back": back}


def parse(text: str) -> dict:
    """mock converse 규칙 (SPEC 12.4). {"intent", "to", "deg", "dir", "word", "move", "speech"?}.
    move=True 면 이동하라는 말(모르는 곳 포함). speech 는 intent=chat 인데 정해진 대답(모르는 곳 등)이 있을 때만.
    여러 곳을 순서대로(SPEC 12.6)면 intent=route + stops·words·back (to 는 첫 곳)."""
    t = _clean(text)
    out: dict = {"intent": "chat", "to": None, "deg": None, "dir": None, "word": None, "move": False}
    if not t or _ASKING.search(t):
        return out
    if charge_said(text):                 # "충전하러 가"도 go home_base 가 아니라 charge (SPEC 23.2)
        out.update(intent="charge", to="home_base", word="충전", move=True)
        return out
    r = rule_route(t)
    if r:
        out.update(r, to=r["stops"][0], word=r["words"][0])
        return out
    loc, word, end = find_place(t)
    m = _GO_BACK.search(t)
    back = bool(m) and (m.group(0)[-1] in "와오올" or bool(_RETURN.search(t[m.end():])))
    go = bool(loc) and bool(_GO_VERB.search(t[end:]))
    if back or go:
        if not loc or loc.startswith("?"):          # "○○ 갔다가 와" 인데 ○○를 모름
            out.update(move=True, word=word, to=loc or "?unknown",
                       speech={"?danger": DANGER_PLACE_LINE, "?basket": WHICH_BASKET_LINE}.get(loc or "", UNKNOWN_PLACE_LINE))
            return out
        out.update(intent="go_and_back" if back else "go", to=loc, word=word, move=True)
        return out
    if _COME.search(t) and not _NEGATED.search(t):
        out.update(intent="come", move=True)
        return out
    stop = _stop_kind(t)
    if stop == "strong":
        out["intent"] = "stop"
        return out
    if _NEGATED.search(t):
        return out
    if _is_repeat(t):
        out["intent"] = "repeat"
        return out
    d = _head_dir(t) or ("up" if "고개" in t else None)
    if d:
        out.update(intent="head", dir=d)
        return out
    deg = turn_deg(t)
    if deg is not None:
        out.update(intent="turn", deg=deg)
        return out
    if _LOOK.search(t):
        out["intent"] = "look"
        return out
    if _STATUS.search(t):
        out["intent"] = "status"
        return out
    if stop == "weak":
        out["intent"] = "stop"
    return out


# ---------------------------------------------------------------- 말로 전화 걸기 (SPEC 15.5)
CALL_MAX_LEN = 22          # 전화 말은 "엄마한테 전화 좀 걸어 줄래요"처럼 길어도 된다(공백 뺀 글자 수)
PARENT_NAMES = ("엄마", "아빠")
_CALL_PREFIX = r"(?:테미야|테미|temi야|temi|나|저|우리|그럼|그러면|이제|빨리|얼른|지금|있잖아|음|저기)*"
_CALL_JOSA = r"(?:한테|에게|께|랑|이랑|하고|와|과)?"
_CALL_FILL = r"(?:좀|지금|빨리|얼른|한번|다시|당장)*"
_CALL_NOUN = r"(?:영상통화|화상통화|영통|전화|통화)"
_CALL_TAIL = (r"(?:를|을)?" + _CALL_FILL +
              r"(?:(?:해|걸어)(?:줘|줄래|주세요|줘요|주라|줘라|봐|볼래|줄수있어|줄수있니|줄수있을까|줄래요|요)?|"
              r"하고싶어|하고싶다|하고싶어요|하고싶은데|할래|할래요|하자|걸자|걸래|해볼래|걸어볼래|해야겠어)"
              r"(?:제발|응|빨리|얼른|당장|지금)*")      # "엄마한테 빨리 전화 좀 해 줘 제발"
CALL_TEXT_MAX = 60         # 앞에 다른 말이 붙은 전화 말("엄마 보고 싶어 전화해 줘")도 읽는 말 전체의 최대 길이(공백 뺀 글자 수)
# 앞말이 '나중에·~하면' 이면 지금 걸어 달라는 말이 아니다 ("엄마가 오면 아빠한테 전화해 줘", "이따 전화해 줘")
_CALL_LATER = re.compile(r"면(?:\s|$)|이따|나중|있다가|다음에|내일|모레|끝나고|때(?:\s|$)")
# 앞말이 한 문장으로 끝났다 ("엄마 보고 싶어 / 전화해 줘", "심심해 / 전화해 줘")
_CALL_SENT_END = re.compile(r"(?:어|아|해|워|와|야|다|요|지|네|져)$")
_HANGUP = re.compile(r"끊(?:어|을래|자|을게|을까|는다)")
_HANGUP_NOT = re.compile(r"끊지\s*마|끊지\s*말|안\s*끊|못\s*끊")


def _who_alt(second: Optional[str]) -> list[str]:
    names = list(PARENT_NAMES)
    sec = re.sub(r"\s+", "", second or "")
    if sec and sec not in names:
        names.insert(0, sec)        # '할머니' 처럼 긴 이름을 먼저
    return names


def _call_tails(raw: str, names: list[str]):
    """전화 말로 읽어 볼 (꼬리, 앞말) 후보: 말 전체 → 마지막 문장(문장부호 뒤) → 보호자 이름으로 시작하는 낱말부터 끝까지·
    한 문장이 끝난 뒤의 나머지 ("엄마 보고 싶어 전화해 줘"·"심심해 엄마한테 전화해 줘", SPEC 15.5 — 2026-11-11 리뷰 보강)."""
    yield raw, ""
    parts = [x for x in re.split(r"[.!?,~…]+", raw) if x.strip()]
    if len(parts) > 1:
        yield parts[-1], " ".join(parts[:-1])
    words = _clean(raw).split()
    for i in range(len(words) - 1, 0, -1):
        if any(words[i].startswith(n) for n in names) or _CALL_SENT_END.search(words[i - 1]):
            yield " ".join(words[i:]), " ".join(words[:i])


def _last_who(text: str, names: list[str]) -> Optional[str]:
    hits = [(text.rfind(n), n) for n in names if n in (text or "")]
    return max(hits)[1] if hits else None


def call_who(text: str, second: Optional[str] = None) -> Optional[str]:
    """바로 걸어 달라는 말이면 누구에게("엄마"|"아빠"|둘째 보호자 이름), 아니면 None (SPEC 15.5).
    사람 없이 "전화 걸어 줘"·"영상통화 하자"는 엄마(앞말에 보호자가 나오면 그 사람: "아빠 보고 싶어 전화해 줘" → 아빠).
    말 전체나 말 끝(꼬리, _call_tails)이 이 꼴일 때만 읽는다 — "엄마가 전화한대"(남의 말), "엄마한테 전화했어"(지난 일),
    "전화하지 마"·"전화 안 해"(부정), "전화기"(물건), "전화해서 물어볼래"(간접 → 10.9 제안), "엄마가 오면 전화해 줘"(나중)는 아니다."""
    raw = (text or "").strip()
    if not raw or len(_flat(raw)) > CALL_TEXT_MAX:
        return None
    names = _who_alt(second)
    who = "|".join(re.escape(n) for n in names)
    pat = re.compile(_CALL_PREFIX + rf"(?:({who})(?:(?:랑|이랑|하고)?(?:{who}))?" + _CALL_JOSA + ")?"
                     + _CALL_FILL + _CALL_NOUN + _CALL_TAIL)
    for tail, before in _call_tails(raw, names):
        f = _flat(tail).lower()
        if not f or len(f) > CALL_MAX_LEN or (before and _CALL_LATER.search(_clean(before))):
            continue
        m = pat.fullmatch(f)
        if m:
            return m.group(1) or _last_who(before, names) or "엄마"
    return None


def hangup(text: str) -> bool:
    """통화 화면의 "끊어"·"전화 끊어"·"그만 끊을래" (SPEC 15.3). "끊지 마"·"안 끊어"는 아니다."""
    t = _clean(text)
    return bool(t) and len(_flat(t)) <= 14 and bool(_HANGUP.search(t)) and not _HANGUP_NOT.search(t)


def who_in(text: str, second: Optional[str] = None) -> Optional[str]:
    """말 속 첫 보호자 낱말 (엄마·아빠·둘째 보호자 이름)."""
    t = text or ""
    hits = [(t.find(n), n) for n in _who_alt(second) if n in t]
    return min(hits)[1] if hits else None


# ---------------------------------------------------------------- 날씨·시각 질문 (SPEC 14.3·14.4)
# 비·눈 앞 글자: 낱말 맨 앞이거나 '오늘비'처럼 붙여 쓴 때만 ('나비 와'·'비행기'는 아니다)
_PRE = r"(?:(?<![가-힣])|(?<=오늘|내일|지금|밖에|바깥))"
_WQ_RAIN_SKY = re.compile(_PRE + r"비\s*(?:가|는|도)?\s*(?:와|올|오|온|내리|내릴|그쳤|그칠|소식|예보|안\s*와|안\s*올)")
_WQ_RAIN_GEAR = re.compile(r"우산|우비|장화")
_WQ_SNOW = re.compile(_PRE + r"눈\s*(?:이|은|도)?\s*(?:와|올|오|온|내리|내릴|소식|안\s*와|안\s*올)")
_WQ_TEMP = re.compile(r"추워|추울|추운|춥|더워|더울|더운|덥|몇\s*도|기온|온도")
# '공기'는 "공기 어때·좋아·나빠·탁해" 꼴일 때만 ("공기가 이상한 냄새 나"·"공기가 뭐야?"는 아니다, 2026-11-11 리뷰 보강)
_WQ_AIR_SKY = re.compile(r"미세\s*먼지|초미세|황사|공기\s*(?:가|는|질)?\s*(?:어때|어떄|어떻|좋|나빠|나쁘|탁|괜찮|깨끗|더러)")
_WQ_AIR_GEAR = re.compile(r"마스크")
_WQ_CLOTHES = re.compile(r"뭐\s*입|뭘\s*입|무엇을\s*입|겉옷|패딩|외투|반팔|긴팔|잠바|점퍼|코트")
_WQ_WEATHER = re.compile(r"날씨")
# 물건 낱말(우산·마스크·장화)만 있으면 챙기기·쓰기를 묻는 말일 때만 날씨 질문 ("우산 있어?"·"내 마스크 귀엽지?"는 아니다)
_WQ_GEAR_VERB = re.compile(r"가져가|가져\s*가|챙겨|챙길|챙기|써야|쓸까|쓰고\s*가|신어|신을|신고\s*가|입어|입을|필요|들고\s*가")
# 의무 꼴(가져가야·챙겨야…)은 질문 말끝이 붙을 때만 묻는 말이다 — "내일 우산 가져가야 돼"는 아이가 알려 주는 말 (2026-11-11 리뷰 보강)
_WQ_MUST = r"(?:가져가야|가져\s*가야|챙겨야|입어야|써야|신어야|들고\s*가야)"
# 질문 꼴 (SPEC 14.3) — 말 속 어디에 있어도 되는 것. 음성 인식은 '?'를 빼고 줄 때가 많다.
_WQ_ASK = re.compile(r"어때|어떄|어떨까|어떻|올까|오나|오니(?!까)|오냐|와\s*안\s*와|알려\s*줘|알려\s*줄래|말해\s*줘|가르쳐|궁금|"
                     r"(?:얘기|이야기)\s*해\s*줘|가져갈까|챙길까|입을까|쓸까|신을까|몇\s*도|"
                     + _WQ_MUST + r"\s*(?:(?:하|되|돼)\s*)?(?:나요|나|니|냐|까|할까|될까)(?![가-힣])")
# 질문 말끝 — 날씨 낱말이 들어 있는 마지막 절에만 본다. 맨 '나'는 '오나·있나'처럼 묻는 꼴만 ('열나·짜증나·신나'는 아니다)
_WQ_END = re.compile(r"(?:(?<!언|머)니|냐|나요|(?<!니)까|(?:오|와|가|하|되|돼|있|없|그쳤|내리|춥|덥|오려|올려)나|(?:운|은|는|인)가)\s*$")
# '?' 없이도 질문으로 보는 꼴: 때·곳 낱말(오늘·내일·지금·밖) + 지금 날씨를 말하는 말끝 ("내일 비 와", "밖에 추워")
_WQ_WHEN_WORD = re.compile(r"오늘|내일|지금|밖|바깥")
_WQ_PLAIN_END = re.compile(r"(?:와|와요|오네|올래|추워|추워요|더워|더워요|춥다|덥다|맑아|흐려|많아|나빠|좋아|어때요)\s*$")
# 절 나누기: "오늘 비 와서 / 기분 안 좋아", "밖에 추워서 / 짜증나"
_WQ_CLAUSE = re.compile(r"(?:서|니까|는데|은데|지만|면|고)\s+")
_WQ_NOT = re.compile(r"어제|그제|그저께|아까|모레|글피|주말|다음\s*주|이번\s*주|지난|그렸|만들었|봤어|봤다|놀았|"
                     r"어디|어딨|찾아|찾았|잃어버|고장|"          # "우산 어딨어?"·"마스크 찾아 줘"는 물건 이야기
                     r"몇\s*도\s*(?:돌|회전|기울)|각도|"          # "몇 도 돌 수 있어?"는 회전 이야기
                     # 몸·안전 이야기는 converse 로 (위험·건강 → 엄마 아빠 전화 제안, SPEC 14.5) — 2026-11-11 리뷰 보강
                     r"열\s*(?:이\s*)?(?:나|났)|땀\s*(?:이\s*)?(?:나|났)|냄새|연기|(?<![가-힣])불\s*(?:이\s*)?(?:나|났|붙)|가스|"
                     r"아파|아프|떨려|떨리|어지러|다쳤|다쳐|(?<![가-힣])피\s*(?:가\s*)?(?:나|났)|감기|기침|콧물|숨\s*(?:이\s*)?(?:막|차)|"
                     # 지식 질문은 converse 로 ("왜 비가 와?", "미세먼지가 무슨 뜻이야?")
                     r"(?<![가-힣])왜|무슨\s*뜻|어떻게\s*(?:생겨|생기|만들|되는|돼)|"
                     # 남이 한 말을 전하는 꼴 — 선생님·엄마 지시를 날씨로 뒤집지 않게 ("엄마가 우산 가져가야 된대")
                     r"(?:엄마|아빠|선생님|할머니|할아버지|이모|고모|삼촌|누나|언니|오빠|형)\s*(?:가|이|께서)\s")
_WQ_REPORTED = re.compile(r"(?:(?<!올)래|대|래요|대요|랬어|랬는데|댔어|라던데|다던데|라는데|다는데)\s*$|라고|랬|댔")
_WQ_WHAT = re.compile(r"뭐야|뭐예요|뭔데|뭐지|뭐니|뭐냐")     # "공기가 뭐야?"·"기온이 뭐야?"는 지식 질문 (때 낱말·'날씨' 없을 때)
_WQ_SELF = re.compile(r"^(?:나|난|나는|내가|저|전|저는|제가)\s")  # "나 지금 추워"는 바깥 날씨가 아니라 내 몸 느낌
_WQ_STORY = re.compile(r"그림|그려|그리|노래|이야기|얘기|동화|영화|만화|책|놀이|게임|흉내")
_WQ_ADNOMINAL = re.compile(r"(?:오는|내리는|온)\s*(?:날|그림|노래|이야기|얘기)")
WEATHER_TOPICS = ("weather", "rain", "temp", "air", "clothes")


def _has_wx_word(s: str) -> bool:
    return any(p.search(s) for p in (_WQ_RAIN_SKY, _WQ_RAIN_GEAR, _WQ_SNOW, _WQ_TEMP, _WQ_AIR_SKY, _WQ_AIR_GEAR,
                                     _WQ_CLOTHES, _WQ_WEATHER))


def _last_wx_clause(t: str) -> str:
    """날씨 낱말이 들어 있는 마지막 절이 말의 마지막 절이면 그 절, 아니면 '' (말끝 규칙은 그 절에만 본다)."""
    last = _WQ_CLAUSE.split(t)[-1].strip()
    return last if _has_wx_word(last) else ""


def clear_question(text: str) -> bool:
    """분명한 질문 꼴인가: '?' · 어때·올까·알려 줘·몇 도 · 날씨 낱말이 든 마지막 절의 질문 말끝(니·냐·까·오나…).
    "내일 비 와"처럼 때 낱말 + 지금 꼴 말끝(질문일 수도, 알려 주는 말일 수도 있음)은 넣지 않는다 (2026-11-11 리뷰 보강)."""
    raw = (text or "").strip()
    t = _clean(raw)
    if not t:
        return False
    if "?" in raw or _WQ_ASK.search(t):
        return True
    last = _last_wx_clause(t)
    return bool(last and _WQ_END.search(last))


def _is_question(raw: str, t: str) -> bool:
    if clear_question(raw):
        return True
    last = _last_wx_clause(t)
    return bool(last and _WQ_WHEN_WORD.search(t) and _WQ_PLAIN_END.search(last))


def weather_question(text: str) -> Optional[dict]:
    """날씨 질문이면 {"when": "now"|"today"|"tomorrow", "topic": "weather"|"rain"|"temp"|"air"|"clothes"}, 아니면 None (SPEC 14.3).
    지난 일·이야기("어제 비 왔어", "비 오는 그림 그렸어", "눈사람 만들었어"), 모레·주말처럼 모르는 날, 몸·안전 이야기("열나"·"냄새 나"),
    지식 질문("왜 비가 와?"), 남이 한 말("선생님이 우산 가져가야 된대"), 물건 이야기("우산 있어?")는 None(→ converse)."""
    raw = (text or "").strip()
    t = _clean(raw)
    if not t or len(_flat(t)) > 30:
        return None
    asked = "?" in raw
    if _WQ_NOT.search(t) or past_story(t) or (not asked and _WQ_REPORTED.search(t)):
        return None
    has_weather_word = bool(_WQ_WEATHER.search(t))
    if _WQ_WHAT.search(t) and not has_weather_word and not _WQ_WHEN_WORD.search(t):
        return None
    gear_only = False
    if _WQ_AIR_SKY.search(t):
        topic = "air"
    elif _WQ_CLOTHES.search(t):
        topic = "clothes"
    elif _WQ_RAIN_SKY.search(t):
        topic = "rain"
    elif _WQ_AIR_GEAR.search(t):
        topic, gear_only = "air", True
    elif _WQ_RAIN_GEAR.search(t):
        topic, gear_only = "rain", True
    elif _WQ_SNOW.search(t):
        topic = "weather"
    elif _WQ_TEMP.search(t):
        topic = "temp"
    elif has_weather_word:
        topic = "weather"
    else:
        return None
    if gear_only and not has_weather_word and not _WQ_GEAR_VERB.search(t):
        return None                       # "우산 있어?", "내 마스크 귀엽지?"
    if topic == "temp" and not asked and _WQ_SELF.search(t):
        return None                       # "나 지금 추워"
    if not has_weather_word and (_WQ_STORY.search(t) or (_WQ_ADNOMINAL.search(t) and not _WQ_WHEN_WORD.search(t))):
        return None                       # "비 오는 이야기 해 줘", "비 오는 날 좋아"
    # '날씨'만 있는 짧은 말("오늘 날씨", "내일 날씨는")은 묻는 말로 본다
    bare = has_weather_word and re.fullmatch(r"(?:오늘|내일|지금|바깥|밖)?\s*(?:의\s*)?날씨(?:는|가|요)?", t)
    if not (bare or _is_question(raw, t)):
        return None
    when = "tomorrow" if "내일" in t else "today" if "오늘" in t else "now"
    return {"when": when, "topic": topic}


_TQ_TIME = re.compile(r"몇\s*시(?!\s*간)(?!\s*에)(?:\s*몇\s*분)?\s*(?:야|이야|예요|에요|니|냐|지|인지|인가|게|인데|쯤이야|$)|"
                      r"지금\s*시간|시간\s*(?:좀\s*)?(?:알려|몇)|몇\s*분이야")
_TQ_DATE = re.compile(r"며칠\s*(?:이야|이니|이지|인지|이냐|야|$)|몇\s*월\s*며칠|몇\s*월이|무슨\s*요일|몇\s*요일|"
                      r"오늘\s*날짜|날짜\s*(?:좀\s*)?(?:알려|뭐|가\s*뭐)|오늘\s*몇\s*일")
# 오늘(내일)이 아닌 날·남의 일정을 묻는 말은 규칙으로 답하지 않는다 ("크리스마스는 며칠이야?", "모레 무슨 요일이야?", 2026-11-11 리뷰 보강)
_TQ_NOT = re.compile(r"남았|걸려|동안|뒤에|후에|어제|그제|지난|잤|일어났|아까|"
                     r"모레|글피|다음\s*주|이번\s*주|주말|생일|크리스마스|방학|명절|추석|설날|개학|소풍|"
                     r"[월화수목금토일]요일\s*(?:은|는|이|가|에)|[가-힣]날\s*(?:은|는|이|가|에)")
# "○○는 며칠이야?"·"학교는 몇 시야?" — 물은 것이 오늘·지금이 아니면 converse 로
_TQ_SUBJECT = re.compile(r"([가-힣]+?)\s*(?:은|는|이|가)\s*(?:몇\s*월|며칠|무슨\s*요일|몇\s*요일|몇\s*시)")
_TQ_OK_SUBJECT = ("오늘", "내일", "지금", "이제", "날짜", "오늘날짜", "시간", "지금시간")


def time_question(text: str, second: Optional[str] = None) -> Optional[str]:
    """"time" | "date" | "eta" | None (SPEC 14.4). '몇 시'·'며칠'·'무슨 요일'·'언제 와' 자체가 질문 꼴이다.
    "몇 시간 남았어", "어제 몇 시에 잤어", "엄마 언제 왔어"(지난 일), "크리스마스는 며칠이야"(다른 날)는 아니다."""
    t = _clean(text)
    if not t or len(_flat(t)) > 24 or past_story(t) or _TQ_NOT.search(t):
        return None
    who = "|".join(re.escape(n) for n in _who_alt(second))
    if re.search(rf"(?:{who})\s*(?:는|가|은|이|도)?\s*(?:오늘\s*)?(?:언제|몇\s*시(?:\s*쯤)?(?:\s*에)?)\s*"
                 r"(?:쯤\s*)?(?:집에\s*)?(?:와|오|올|들어와|들어오|도착|퇴근)", t):
        return "eta"
    m = _TQ_SUBJECT.search(t)
    if m and re.sub(r"\s+", "", m.group(1)) not in _TQ_OK_SUBJECT:
        return None
    if _TQ_TIME.search(t):
        return "time"
    if _TQ_DATE.search(t):
        return "date"
    return None


# ---------------------------------------------------------------- 거절 말과 이유 (SPEC 4.6·16.1)
# 거절·피곤·모르겠 낱말 (공백은 무시하고 본다). llm.py 의 mock 분류도 같은 낱말을 쓴다 (llm.REFUSE_WORDS·TIRED_WORDS·DONT_KNOW_WORDS).
REFUSE_WORDS = ("싫어", "안 해", "안해", "하기 싫", "안할", "안 할", "싫다", "안 하고", "그만할래", "그만 할래", "그만하고 싶", "그만 하고 싶")
TIRED_WORDS = ("피곤", "졸려", "힘들", "지쳤", "쉬고", "자고 싶")
DONT_KNOW_WORDS = ("몰라", "모르겠", "어떻게", "뭐부터", "어디서", "어려워")
REASON_MIN_LEN = 3          # 거절 낱말·군말을 뺀 나머지가 이만큼이면 이유가 들어 있을 수 있는 말
# 거절 말 자체: "하기 싫어"·"싫단"·"안 해"·"안 할 거야"·"안 하고 싶어"·"못 하겠어"·"그만할래"·"그만하고 싶어"·"하고 싶지 않아"
_REFUSE_PHRASE = re.compile(
    r"(?:하기\s*|하고\s*)?싫[가-힣]*"
    r"|(?<![가-힣])안\s*(?:해|할|하|한)[가-힣]*(?:\s*(?:거야|건데|거라고|거예요|거에요|싶[가-힣]*))?"
    r"|(?<![가-힣])못\s*(?:해|하)[가-힣]*"
    r"|그만\s*[가-힣]*(?:\s*싶[가-힣]*)?"
    r"|하고\s*싶지\s*않[가-힣]*")
# "안 피곤해"·"피곤하지 않아"는 피곤하다는 말이 아니다
_NOT_TIRED = re.compile(r"(?<![가-힣])안\s*(?:피곤|졸려|졸리|힘들|지쳤)[가-힣]*|(?:피곤|졸리|힘들|지치)[가-힣]*지(?:는|도)?\s*않[가-힣]*")
# 이유가 아닌 군말 — 어디에 있어도 뺀다(두 글자 이상) / 낱말 하나로 있을 때만 뺀다(짧은 말은 다른 낱말의 일부일 수 있다: '아파'의 '아')
_REFUSE_FILL_ANY = re.compile(r"테미야|테미|오늘은|오늘|지금은|지금|이제|진짜로|진짜|정말로|정말|그냥|너무|완전|하나도|"
                              r"이거|이건|이것|그거|그건|그것|저거|아무\s*것도|아무거도|말이야|말야|말했잖아|그랬잖아|했잖아|"
                              r"몰라요|몰라|퀘스트|독서|퀴즈|장난감|구조대|"
                              r"잠깐만요?|잠깐|잠시만요?|잠시|기다려\s*(?:봐|줘)?|있잖아")   # 기다려 달라는 말·부르는 말은 이유가 아니다
_REFUSE_FILL_WORDS = frozenset({"나", "난", "나는", "나도", "저", "전", "저는", "더", "안", "못", "좀", "잘", "막", "아", "아니", "아냐", "음", "어",
                                "에이", "다", "책", "정리", "숙제", "공부", "할래", "하기", "요", "은", "는", "이", "가", "도", "을", "를",
                                "고", "라고", "다고"})
# 하기 자체를 거절하는 말 — 퀘스트 제안("○○부터 해볼까?")에 "싫어"·"아니"는 그 퀘스트만 싫다는 말이지만 이 말은 거절이다 (SPEC 16.2)
_TOTAL_REFUSAL = re.compile(r"하기\s*싫|(?<![가-힣])안\s*(?:해|할|하|한)|그만\s*(?:할|하|해|둘|둬)|아무\s*것도|아무거도|"
                            r"(?<![가-힣])다\s*싫|하고\s*싶지\s*않|(?<![가-힣])못\s*하겠")


def _has_any(text: str, words: tuple[str, ...]) -> bool:
    f = re.sub(r"\s+", "", text or "")
    return any(re.sub(r"\s+", "", w) in f for w in words)


def _reason_rest(t: str) -> str:
    """거절 말·군말을 뺀 나머지(공백 없이)."""
    rest = _REFUSE_FILL_ANY.sub(" ", _REFUSE_PHRASE.sub(" ", t))
    return "".join(w for w in rest.split() if w not in _REFUSE_FILL_WORDS)


def _says_dont_know(t: str) -> bool:
    """'모르겠'·'뭐부터'·'어떻게' … 다만 '몰라'뿐인 말("몰라"·"나도 몰라"·"몰라 그냥")은 이유가 아니다.
    무엇을 모르는지 있으면("뭐 할지 몰라")·까닭 꼴이면("몰라서") 모르겠다는 이유다."""
    if _has_any(t, tuple(w for w in DONT_KNOW_WORDS if w != "몰라")):
        return True
    if "몰라" not in t:
        return False
    if re.search(r"몰라\s*(?:서|가지고)", t):
        return True
    return len(_reason_rest(t)) >= 2       # '몰라'는 군말로 빠진다 → 남은 말이 있으면 무엇을 모르는지 말한 것


def refusal_reason_hint(text: str) -> Optional[str]:
    """거절 말에 들어 있는 이유 (SPEC 16.1, 규칙만):
    "tired"(피곤 낱말) | "dont_know"(모르겠 낱말) | "other"(거절 낱말·군말을 뺀 나머지가 3자 이상 — 이유가 들어 있을 수 있는 말)
    | None(이유 없는 거절: "하기 싫어"·"싫어"·"안 해"·"그만할래"·"나 오늘 진짜 하기 싫어")."""
    t = _NOT_TIRED.sub(" ", _clean(text))
    if not t.strip():
        return None
    if _has_any(t, TIRED_WORDS):
        return "tired"
    if _says_dont_know(t):
        return "dont_know"
    return "other" if len(_reason_rest(t)) >= REASON_MIN_LEN else None


def plain_refusal(text: str) -> bool:
    """이유 없는 거절 말인가: "그냥"·"그냥 싫어"·"싫어"·"몰라 그냥"·"하기 싫어" (거절 화면의 '그냥 싫어' 버튼과 같은 뜻, SPEC 16.1).
    "응"·"음"처럼 거절도 이유도 아닌 말은 아니다."""
    t = _clean(text)
    if not t or refusal_reason_hint(t) is not None:
        return False
    return bool(_REFUSE_PHRASE.search(t) or "그냥" in t or "몰라" in t)


def total_refusal(text: str) -> bool:
    """하기 자체를 거절하는 말인가: "하기 싫어"·"안 할래"·"안 해"·"아무것도 하기 싫어"·"그만할래" (SPEC 16.2).
    "싫어"·"아니"·"별로"만으로는 아니다(제안한 그 퀘스트가 싫다는 말일 수 있다)."""
    return bool(_TOTAL_REFUSAL.search(_clean(text)))


# ---------------------------------------------------------------- 퀘스트 제안의 대답 (SPEC 16.2)
OFFER_SHORT_LEN = 12        # 제안 대답으로 읽는 말의 최대 길이(공백·문장부호 뺀 글자 수) — 긴 말은 대화로
OFFER_NO_LEN = 24           # "다른 거"·"말고"가 든 말은 조금 길어도 거절로 읽는다
OFFER_NO_WORDS = ("다른 거", "다른 걸", "다른 것", "딴 거", "딴 걸", "말고")
OFFER_LATER_WORDS = ("나중", "이따", "있다가", "조금 있다", "좀 있다", "내일")
# '응'으로 읽는 말: 아래 낱말로만 이루어져 있고("숨바꼭질 하자"는 아님) 그중 뜻 있는 낱말(_OFFER_YES_CORE)이 하나는 있어야 한다
_OFFER_YES_RE = re.compile(
    r"응+|웅+|넵|네|예|어|좋아요?|그래요?|알겠어요?|알았어요?|오케이|okay|ok|콜|그럴래|그러자|그렇게\s*하자|"
    r"해\s*볼래요?|해\s*볼게요?|해\s*보자|시작해\s*줘|시작하자|시작할래|시작할게|시작해|시작|할래요?|할게요?|하자|해요?|"
    r"그거|그걸로|그걸|그것|이거|이걸로|아무\s*거나|아무\s*거|"
    r"그럼|바로|지금|먼저|부터|빨리|얼른|한\s*번|테미야|테미|나|도|요", re.I)
# 혼자 쓰인 "어"는 머뭇거리는 소리("어…")일 수 있어 뜻 있는 낱말로 치지 않는다("어 할래"는 된다)
_OFFER_YES_CORE = re.compile(r"응|웅|넵|네|예|좋아|그래|알겠|알았|오케이|ok|콜|그럴래|그러자|하자|볼래|볼게|보자|시작|할래|할게|해|"
                             r"그거|그걸|그것|이거|이걸|아무", re.I)


def voice_yes(text: str, second: Optional[str] = None) -> bool:
    """짧은 '응' 말인가 ("응"·"좋아"·"그거 할래"·"시작"·"하자") — 퀘스트 제안·「시작」 버튼의 대답 (SPEC 16.2).
    다른 일을 하자는 말("숨바꼭질 하자")·질문("오늘 날씨 좋아"·"몇 시야")·나중("이따 할래")·머뭇거림("어")은 아니다."""
    if "?" in (text or "") or _has_any(text, OFFER_LATER_WORDS):
        return False
    if weather_question(text) or time_question(text, second):
        return False
    flat = _flat(text).lower()
    if not flat or len(flat) > OFFER_SHORT_LEN:
        return False
    return _OFFER_YES_RE.sub("", flat) == "" and bool(_OFFER_YES_CORE.search(flat))
