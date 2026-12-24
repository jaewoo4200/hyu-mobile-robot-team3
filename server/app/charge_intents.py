"""충전하러 가기·배터리 질문 말 (SPEC 23.2·23.4) — LLM 없이 규칙으로 읽는다. intents.py 가 다시 내보낸다.

- charge_said(text): Temi 에게 충전하러 가라는 말인가 — "충전해(줘)"·"충전 좀 해"·"충전하러 가(자/라)"·"배터리 충전해"·
  "충전기로 가"·"충전하고 와"·"가서 충전해"·"홈베이스 가서 충전해"·"충전하러 홈베이스로 가"·"홈베이스로 충전하러 가"·
  "배터리 없어 충전해"(앞에 배터리가 모자란다는 말). 말 **전체**가 이 꼴과 군말("테미야"·"이제"·"빨리"…)일 때만이라
  다른 물건("엄마 폰 충전해야 돼"·"패드 충전해 줘"), 지난 일("어제 충전했어"), 질문("충전 다 됐어?" → battery_question),
  가져오기("충전기 가져와")는 아니다. 부탁하는 물음("충전하러 갈래?")은 된다. "밥 먹으러 가"는 넣지 않는다.
- charge_blocked(text): LLM 이 charge(또는 '충전' 이 든 go home_base)로 골랐어도 움직이지 않는 까닭 — 서버가 다시 본다:
  "object"(다른 물건 낱말이 같은 절에) | "carry"(충전기 가져와·어딨어) | "negated"(충전하지 마·안 해도 돼) | "reported"(엄마가 충전하래)
  | "question"(부탁이 아닌 물음 — "충전하러 갈 수 있어?"·"충전하러 가는 게 어때?"·"충전하러 안 갈래?"는 부탁) | None.
  지난 일은 state.py 가 intents.past_story 로 따로 본다(다른 명령과 같다).
- battery_question(text): "배터리 얼마야?"·"배터리 얼마나 남았어?"·"충전 다 됐어?"·"충전 중이야?" — Temi 배터리를 묻는 말.
  다른 물건의 배터리("패드 배터리 얼마야")·충전하라는 말("배터리 없어 충전해" — 끝이 충전하라는 말)은 아니다.
어떤 결과도 실행 지시가 아니다. 실제로 갈지(퀘스트 중이면 미루기, 안전 상황이면 안 가기)는 state.py 가 정한다.
"""
from __future__ import annotations

import re

from .push_intents import push_story

CHARGE_MAX_LEN = 28          # 규칙으로 읽는 말의 최대 길이(공백·문장부호 뺀 글자 수). 긴 말은 converse(LLM)가 맥락으로 본다
BATTERY_Q_MAX_LEN = 24
# 다른 물건 — 이 낱말이 충전과 같은 절에 있으면 Temi 를 충전하라는 말이 아니다 (SPEC 23.2)
OBJECT_WORDS = ("폰", "핸드폰", "휴대폰", "전화기", "패드", "아이패드", "태블릿", "닌텐도", "게임기", "노트북", "시계", "장난감",
                "자동차", "건전지")
_OBJECT = re.compile("|".join(sorted(OBJECT_WORDS, key=len, reverse=True)))

_BAT_NOUN = r"(?:배터리|밧데리|베터리|빳데리)"
_LEAD_WORDS = r"(?:테미야|테미|temi야|temi|너|넌|너는|이제|그럼|그러면|빨리|얼른|지금|어서|당장|우리|좀|자|응|그래|알았어)*"
# 충전하라는 말 앞의 배터리 이야기 — "배터리 없어 충전해"·"배터리 다 됐어 충전하러 가"는 배터리 질문이 아니라 충전하라는 말이다.
# "배터리 없으면 충전해"(나중에 그러면)는 넣지 않는다 (2026-12-08 리뷰 반영)
_BAT_LOW = (_BAT_NOUN + r"(?:가|이|도)?(?:거의|다|벌써|이제|좀|진짜|너무|많이)*"
            r"(?:없어|없네|없대|없잖아|없으니까|없는데|없어서|다됐어|다됐네|다됐으니까|떨어졌어|떨어졌네|떨어졌으니까|떨어져서|떨어져가|"
            r"부족해|부족하네|부족하니까|부족해서|얼마안남았어|얼마안남았네|얼마안남았으니까|조금밖에안남았어|조금남았어|별로없어|"
            r"다돼가|다되가|낮아|낮네)")
_LEAD = _LEAD_WORDS + r"(?:" + _BAT_LOW + _LEAD_WORDS + r")?"
_HOME = r"(?:홈베이스|홈|충전기|충전대)(?:로|으로|에|쪽으로)?"                       # 홈베이스(로)·충전대에
_PLACE = r"(?:" + _HOME + r"가서)?"                                                 # "홈베이스 가서 충전해"
_GO_FIRST = r"(?:가서)?"                                                            # "가서 충전해"
_BATTERY = r"(?:배터리(?:를|도|좀)?)?"
_CHARGE = r"충전(?:을|도|좀|빨리|얼른|지금|먼저)*"
_GO = r"(?:가|갈래|갈까|가자|가라|가줘|가줄래|가요|가세요|가봐|가볼래|가렴|가야지|가야돼|가야겠다)"
_DO = (r"(?:해(?:줘|줄래|주세요|줘요|줘라|주라|라|요|봐|볼래|둬|놔|야지|야돼|야해|야겠다)?|하자|할래|할까|"
       r"하러" + _GO + r"|"
       r"하고(?:와|와줘|와라|와요|와줄래|오자|올래|오세요|오렴))")
_TAIL = r"(?:제발|응|빨리|얼른|지금|당장|좀|알았지|알겠지)*"
_CHARGE_RE = re.compile(_LEAD + _PLACE + _GO_FIRST + _BATTERY + _CHARGE + _DO + _TAIL)
# 곳 이름이 '충전하러'의 앞이나 뒤에: "홈베이스로 충전하러 가"·"충전하러 홈베이스로 가"·"충전하러 홈으로 가" (2026-12-08 리뷰 반영 —
# 지금까지는 '충전'과 '홈베이스'를 두 곳으로 읽어 그냥 go home_base 가 됐다)
_GO_CHARGE_RE = re.compile(_LEAD + r"(?:" + _HOME + r")?" + _BATTERY + _CHARGE + r"하러" + r"(?:" + _HOME + r")?"
                           + r"(?:좀|빨리|얼른|어서)*" + _GO + _TAIL)
_DOCK_RE = re.compile(_LEAD + r"(?:충전기|충전대)(?:로|으로|쪽으로|앞으로|에)(?:좀|빨리|얼른|어서)*"
                      r"(?:가|가줘|가줄래|가자|가라|갈래|갈까|가요|가세요|가봐|가볼래|이동해|가있어|가렴)" + _TAIL)
# '?'가 붙어도 부탁하는 말이면 명령이다 ("충전하러 갈래?", "충전해 줄래?", "충전하러 갈 수 있어?", "충전하러 가는 게 어때?")
_REQUEST_END = re.compile(r"(?:줄래|줄래요|갈래|갈까|할래|할까|볼래|볼까|올래|줄수있어|줄수있니|줄수있을까|"
                          r"(?:갈|할|와줄|가줄|해줄)수(?:있어|있니|있을까|있어요|있나)|(?:는게|면)어때요?|"
                          r"(?:가|해)야(?:하|되|돼)지않아)$")
# 끝이 충전하라는 말인가 ("배터리 엄청 조금 있어 충전해") — 앞말이 배터리 이야기여도 배터리 질문이 아니다 (2026-12-08 리뷰 반영)
_ORDER_END = re.compile(_BATTERY + _CHARGE + _DO + _TAIL + r"$")

_CARRY = re.compile(r"충전기\s*(?:좀|를|을|도)?\s*(?:가져|갖다|갖고|가지고|찾아|찾았|어디|어딨|줘|빌려|꽂아|뽑아|사|있어|있니|없어)")
_NEGATED = re.compile(r"지\s*마|지\s*말|면\s*안\s*(?:돼|되)|(?:^|\s)(?:안|못)\s*(?:해|하|할|가|갈|와|올)|안\s*해도|필요\s*없")
# "충전하러 안 갈래?"·"충전 안 할래?" — 물음표로 끝나는 권하는 말은 하지 말라는 말이 아니다 (2026-12-08 리뷰 반영)
_INVITE = re.compile(r"안\s*(?:갈래|할래|갈까|할까)\s*요?\s*\?+\s*$")
_CLAUSE = re.compile(r"(?:서|니까|는데|은데|지만|면|고)\s+|[.!?,]")

# 배터리 질문 (SPEC 23.4)
_BAT_Q = re.compile(_BAT_NOUN + r"\s*(?:가|는|이|은|도)?\s*(?:지금\s*|아직\s*|다\s*)?"
                    r"(?:얼마|몇|남았|남은|있어|있니|있나|없어|없니|괜찮|충분|어때|어떄|어떻|다\s*됐|떨어졌|떨어져|부족|많이|조금|좀\s*있)")
_CHARGE_Q = re.compile(r"충전\s*(?:은|이|도)?\s*(?:지금\s*|다\s*|거의\s*|얼마나\s*|많이\s*|좀\s*)*"
                       r"(?:됐|되었|돼\s*있|되어\s*있|된\s*거|되고\s*있|하는\s*중|중|몇|얼마|"
                       r"하고\s*있(?:어\s*\?|어요\s*\?|니|나|냐|는\s*거))")   # "충전하고 있어"(그대로 있어)는 묻는 꼴일 때만
_BAT_Q_NOT = re.compile(r"어제|그제|그저께|지난|해야|하러|하자|해\s*줘")


def _flat(text: str) -> str:
    return re.sub(r"[\s.!?~,…]+", "", text or "").lower()


def _clauses(text: str) -> list[str]:
    return [x.strip() for x in _CLAUSE.split(text or "") if x and x.strip()]


def mentions_object(text: str) -> bool:
    """'충전'과 같은 절에 다른 물건 낱말이 있다 ("엄마 폰 충전해야 돼") — 다른 절("장난감 다 치웠으니까 충전하러 가")은 괜찮다."""
    return any(_OBJECT.search(c) for c in _clauses(text) if "충전" in c)


def charge_said(text: str) -> bool:
    """Temi 에게 충전하러 가라는 말인가 (SPEC 23.2, 규칙)."""
    raw = (text or "").strip()
    flat = _flat(raw)
    if not flat or len(flat) > CHARGE_MAX_LEN or "충전" not in flat or _OBJECT.search(flat):
        return False
    if "?" in raw and not _REQUEST_END.search(flat):
        return False                     # "충전해?" — 묻는 말
    if _CHARGE_RE.fullmatch(flat) or _GO_CHARGE_RE.fullmatch(flat) or _DOCK_RE.fullmatch(flat):
        return True
    return _then_charge(raw, flat)


# 앞의 동작에 이어 충전하라는 말: "앞으로 나왔다가 다시 뒤로 가면서 충전해볼래?"·"뒤로 가서 충전해"·"나갔다가 충전하러 가".
# 2026-12-08 실기기: 이런 말을 놓쳐 퀘스트 고르기(LLM)로 빠졌다. 앞말은 이어지는 동작(~다가·~서·~고·~면서)일 때만 받는다 —
# "배터리 없으면 충전해"(나중에 그러면)·"나 충전해야 돼"(아이 자신)는 아니다.
_THEN_BEFORE = re.compile(r"(?:다가|서|고|면서|가지고)(?:다시|그리고|그다음|그다음에|또|이제|바로|얼른|빨리)*$")
_OBLIGATION_END = re.compile(r"(?:야지|야돼|야해|야겠다)" + _TAIL + r"$")


def _then_charge(raw: str, flat: str) -> bool:
    m = _ORDER_END.search(flat)
    if not m or not _THEN_BEFORE.search(flat[:m.start()]) or _OBLIGATION_END.search(flat):
        return False
    return _order_end(raw, flat) and charge_blocked(raw) is None


def _order_end(raw: str, flat: str) -> bool:
    """말 끝이 충전하라는 말인가 ("배터리 없어 충전해"·"… 충전 좀 해") — 물음표가 있으면 부탁하는 물음일 때만."""
    return bool(_ORDER_END.search(flat)) and ("?" not in raw or bool(_REQUEST_END.search(flat)))


def charge_blocked(text: str) -> str | None:
    """LLM 의 charge 를 다시 볼 때 움직이지 않는 까닭 (SPEC 23.2 "서버가 같은 규칙으로 다시 본다")."""
    raw = (text or "").strip()
    if mentions_object(raw):
        return "object"
    if _CARRY.search(raw):
        return "carry"
    if _NEGATED.search(_INVITE.sub(" ", raw)):     # "충전하러 안 갈래?"(권하는 물음)는 빼고 본다
        return "negated"
    if push_story(raw) == "reported":
        return "reported"
    if "?" in raw and not _REQUEST_END.search(_flat(raw)):
        return "question"
    return None


def battery_question(text: str) -> bool:
    """Temi 배터리를 묻는 말인가 (SPEC 23.4)."""
    raw = (text or "").strip()
    flat = _flat(raw)
    if not flat or len(flat) > BATTERY_Q_MAX_LEN or charge_said(raw) or _OBJECT.search(raw) or _BAT_Q_NOT.search(raw):
        return False
    if _order_end(raw, flat):
        return False                     # "배터리 엄청 조금 있어 충전해" — 배터리 이야기 뒤의 충전하라는 말 (2026-12-08 리뷰 반영)
    return bool(_BAT_Q.search(raw) or _CHARGE_Q.search(raw))
