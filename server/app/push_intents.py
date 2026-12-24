"""아이가 Temi 를 밀어내는 말 (SPEC 18) — "뒤로 가"(back)·"저리 가"(away)·"너 싫어"(dislike_temi). LLM 없이 규칙으로 읽는다.

- push_away(text): 말 **전체**가 이 말들과 군말("테미야"·"진짜"·"좀"…)로만 이루어져 있을 때만
  {"intent": "back"|"away"|"dislike_temi", "move": "back"|"away"|None, "dislike": bool}. 아니면 None.
  공백 없이 붙여 쓴 말("저리가너싫어")도 읽도록 공백·문장부호를 뺀 글자를 낱말 조각으로 끝까지 나눠 본다(조각 나누기).
  말 전체를 덮어야 하므로 "엄마가 저리 가래"(전하는 말)·"저리 가자"(같이 가자)·"비켜 줘서 고마워"·"뒤로 갔다 왔어"(지난 일)·
  "뒤로 돌아"(돌기 180, SPEC 12.2)·"너무 싫어"·"하기 싫어"(퀘스트 거절, 10.4)는 아니다.
  존댓말("저리 가세요")·다그치는 말("저리 가란 말이야"·"가라니까")·되풀이("저리 가라고 했지"·"오지 말랬잖아")도 읽는다.
- dislike_temi_in(text): 긴 말 속 어디든 "너 싫어"류가 있는가 ("너 싫어하잖아"·"언니가 싫어"·"하기 싫어 너무"는 아니다).
  규칙이 다 덮지 못한 조금 긴 말("너 싫어 바보야")을 대답 대기에서 거르고, LLM 경로의 대답·횟수를 고를 때 쓴다.
- push_repeat(text): 아이가 Temi 에게 한 말을 되풀이하는 꼴인가 ("저리 가라고 했지"·"너 싫다고 했잖아" — 주어 '엄마가' 같은 것이 없다).
- push_story(text): LLM 이 back·away 로 골랐어도 움직이지 않는 말: "reported"(남의 말을 전함) | "together"(같이 가자) | None.
  지난 일은 intents.past_story 가 따로 본다(되풀이하는 말은 지난 일로 보지 않는다 — state.py).
어떤 결과도 실행 지시가 아니다. 실행 여부(안전 화면·부모 원격·서버 이동)는 state.py 가 정한다.
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Optional

PUSH_MAX_LEN = 30            # 규칙으로 읽는 말의 최대 길이(공백·문장부호 뺀 글자 수). 긴 말은 converse(LLM)가 맥락으로 본다
PUSH_KINDS = ("back", "away", "dislike")
# '?'가 붙어도 부탁하는 말이면 명령이다 ("뒤로 가 줄래?"). 그 밖의 물음("너 싫어?")은 아니다.
REQUEST_ENDS = ("줄래", "줄래요", "볼래", "볼래요", "줄수있어", "줄수있니", "줄수있을까", "주세요")

# 조각에 붙는 꼬리: 부탁·명령·존댓말·다그치는 말·되풀이 말끝 (정규식이 끝까지 맞춰 보므로 순서는 상관없다)
_E = (r"(?:세요|셔요|란말이야|라니까|라구|라고했지|라고했잖아|랬지|랬잖아|"
      r"줘요|줘라|줘|줄래요|줄래|주세요|주라|줄수있어|줄수있니|줄수있을까|봐요|봐줘|봐|볼래|라|요|버려라|버려요|버려)?")
# 뒤로·저리 앞뒤의 꾸밈말: "좀"·"조금만"·"한 발"·"한 걸음만"
_MOD = r"(?:(?:좀|조금|살짝|더|빨리|얼른|(?:한|두|세)(?:발짝|발|걸음|칸))만?)"
# '-지 마' 쪽 다그치는·되풀이 말끝: 오지 말랬지·오지 말라니까·오지 말라고 했잖아
_DONT = r"(?:말랬지|말랬잖아|말라니까|말란말이야|말라고했지|말라고했잖아|마세요|마요|마라|마|말라고|말아줘|말아줄래|말아요|말아)"
_BACK = (
    rf"{_MOD}*뒤로{_MOD}*(?:(?:가|빠져|물러나|물러서|이동해|움직여){_E}|가있어{_E})?",   # 뒤로 (좀) 가 줘·한 발 뒤로·뒤로 빠져
    rf"물러(?:나|서|가){_E}",                                                                 # 물러나·물러서·물러나세요
    rf"후진(?:해)?{_E}",
)
_AWAY = (
    rf"(?:저리|저리로|저쪽|저쪽으로|멀리|저멀리){_MOD}*"
    rf"(?:(?:가|꺼져|비켜|떨어져){_E}|가있어{_E}|가라고|꺼지라고|비키라고|떨어지라고|"
    r"꺼지세요|비키세요|떨어지세요|가버리세요)",                                                   # 저리 가 (버려)·저쪽으로 가·저리 가세요
    r"가버려(?:라|요)?|가버리라고|가버리세요",
    r"꺼져(?:라|요|버려|줄래)?|꺼지라고|꺼지세요|꺼지라니까|꺼지란말이야",
    r"(?:따라|쫓아|다가|가까이|이리|이리로|이쪽으로|여기로|나한테|내옆에|옆에|내쪽으로)?오지" + _DONT,   # 오지 마·따라오지 마
    rf"(?:저리|좀)?(?:비켜{_E}|비키라고|비키세요|비키라니까|비키란말이야)",
    rf"(?:나한테서|나에게서|나랑|내옆에서|좀|멀리|저만치)?"
    rf"(?:떨어져(?:있어(?:라|요)?|{_E})|떨어지라고|떨어지세요|떨어지라니까)",
)
# 너·니가·네가·테미 + (진짜·너무·개…) + 싫어·미워·짜증나·별로야 (+ 죽겠어) / 너 때문에 짜증나 / 싫어 너 / 너랑 안 놀아
# 따로 쓴 '니'·'니도'는 _NI 가 '너'·'너도'로 바꿔 둔다 ("언니"·"아니"의 '니'는 그대로)
_SUBJ = r"(?:너는|너가|너도|너를|너|넌|니가|니는|네가|테미가|테미는|테미도|테미를|테미|temi가|temi)"
_INTENS = r"(?:진짜로|정말로|진짜|정말|진심|너무너무|너무|완전|되게|엄청|제일|이제|아주|좀|짱|개)*"
_DISLIKE_VERB = (r"(?:싫어요|싫어졌어|싫어|싫다니까|싫다고|싫다|싫거든|싫단말이야|미워요|미워|밉다|짜증나요|짜증난다|짜증나|"
                 r"별로예요|별로야|별로다|별로|꼴도보기싫어|꼴보기싫어|보기싫어)")
_DISLIKE_SUBJ = _SUBJ + _INTENS + _DISLIKE_VERB + r"(?:죽겠어|죽겠다)?"
_DISLIKE_BECAUSE = (r"(?:너|테미|temi)때문에" + _INTENS
                    + r"(?:짜증나요|짜증나|짜증난다|싫어|미워|화나|화났어|화가나|속상해)")
_DISLIKE_PLAY = (r"(?:너|니|테미|temi)(?:이랑|랑|하고|와)(?:이제|진짜|정말|다시는|절대|앞으로|더)*"
                 r"(?:안놀(?:아줄거야|거야|꺼야|아요|아|래)|놀기싫어|노는거싫어|절교(?:야|할거야|해)?)")
# 동사가 앞: "싫어 너"·"미워 너" — '너' 바로 뒤에 글자가 붙으면("싫어 너무") 아니다. "싫어 테미(야)"는 제안 거절일 수 있어 뺀다
_DISLIKE_REV = r"(?:싫어|미워)너|미워테미"
_DISLIKE_FWD = (_DISLIKE_SUBJ, _DISLIKE_BECAUSE, _DISLIKE_PLAY)
# 군말: 부르는 말·느낌 말·꾸밈말. 군말만으로는 아무것도 아니다(조각 하나는 꼭 있어야 한다).
_FILLER = (r"(?:테미야|테미|temi야|temi|야|아|어|으|에이|흥|칫|아이참|진짜로|정말로|진짜|정말|좀|빨리|얼른|제발|그냥|이제|당장|"
           r"지금|너는|너|넌|나는|나|난|저는|저|아니야|아니|아냐|너무|완전|됐어|됐다)")
# 짜증 말: 밀어내는 말과 함께일 때만 군말이다 ("싫어, 저리 가"·"미워 저리 가"). 혼자면 퀘스트 거절(10.4)이나 기분 말(10.2)이다 —
# 조각 나누기는 밀어내는 말 조각이 하나는 있어야 맞다고 본다.
_EMO = r"(?:싫어|싫다고|싫다니까|싫단말이야|다싫어|짜증나|짜증난다|귀찮아|미워요|미워|밉다)"
# '그만': 물러나라는 말(뒤로 가·저리 가)과 함께일 때만 군말이다 ("그만 저리 가"). "너 싫어 그만해"는 '그만'(여기까지·멈춤, 12.5)이
# 들어 있어 밀어내는 말로 보지 않는다.
_HALT = r"(?:그만하고|그만해|그만)"

_TOKENS: tuple[tuple[str, "re.Pattern[str]"], ...] = tuple(
    [("dislike", re.compile(p)) for p in _DISLIKE_FWD + (_DISLIKE_REV,)] + [("away", re.compile(p)) for p in _AWAY]
    + [("back", re.compile(p)) for p in _BACK]
    + [("filler", re.compile(_FILLER)), ("emo", re.compile(_EMO)), ("halt", re.compile(_HALT))])
_DISLIKE_FWD_RX = re.compile("|".join(_DISLIKE_FWD))
_DISLIKE_REV_RX = re.compile(_DISLIKE_REV)
_ATTACHED_DO = "하해했"      # "싫어하잖아"·"싫어해"·"싫어했어" — 남이 싫어한다는 말
_HANGUL = re.compile(r"[가-힣]")

# 따로 쓴 '니'·'니도'·'니 때문에' → '너' ("니 싫어"·"니도 미워") — 낱말 속 '니'("언니"·"아니"·"할머니")는 그대로
_NI = re.compile(r"(?<![가-힣])니(?=도?(?:[\s.!?~,…]|$)|\s*때문)")
_SKIP = r"[\s.!?~,…·'\"“”‘’]"
_SKIP_RX = re.compile(_SKIP)

# LLM 경로의 거르기 (SPEC 18.5): 남의 말을 전함 / 같이 가자
_REPORTED_SUBJ = re.compile(r"(?:엄마|아빠|선생님|할머니|할아버지|이모|고모|삼촌|누나|언니|오빠|형|동생|친구)\s*(?:가|이|께서)\s")
_REPORTED_END = re.compile(r"(?:대|대요|랬어|랬는데|랬잖아|댔어|라던데|다던데|라는데|다는데|란다)$|라고(?:했|그랬|말했)")
# 아이가 Temi 에게 한 말을 되풀이: "저리 가라고 했지"·"너 싫다고 했잖아"·"오지 말랬잖아" (주어가 없을 때만).
# 뒤에는 부르는 말·다그치는 말("바보야"·"진짜")만 붙을 수 있다 — "가라고 했잖아 그래서 갔어"는 지난 일 이야기다
_REPEAT_TRAIL = r"(?:바보야|바보|멍청아|진짜|정말|제발|좀|테미야|테미|너|빨리|얼른|당장|알았어|알겠어)*"
_SELF_REPEAT_END = re.compile(r"(?:(?:라고|다고|라니까|다니까)(?:했지|했잖아|그랬지|그랬잖아|말했지|말했잖아)|랬(?:지|잖아))"
                              + _REPEAT_TRAIL + "$")
_RAE_END = re.compile(r"(.)래요?$")
_RIEUL = 8                   # 한글 종성 번호: ㄹ
_TOGETHER_ENDS = ("가자", "갈까", "가볼까", "가보자")


def _norm(text: str) -> str:
    return _NI.sub("너", (text or "").lower())


def _flat(text: str) -> str:
    return re.sub(rf"{_SKIP}+", "", _norm(text))


def _best(flat: str) -> Optional[frozenset]:
    """flat 을 조각(밀어내는 말·군말)으로 끝까지 나눈 것 중 밀어내는 말의 갈래가 가장 많은 것. 나눌 수 없으면 None."""

    @lru_cache(maxsize=None)
    def rest(pos: int) -> Optional[frozenset]:
        if pos == len(flat):
            return frozenset()
        best: Optional[frozenset] = None
        for end in range(len(flat), pos, -1):          # 긴 조각부터
            for kind, rx in _TOKENS:
                if not rx.fullmatch(flat, pos, end):
                    continue
                tail = rest(end)
                if tail is None:
                    continue
                kinds = tail | {kind}
                if best is None or len(kinds & set(PUSH_KINDS)) > len(best & set(PUSH_KINDS)):
                    best = kinds
        return best

    return rest(0)


def push_away(text: str) -> Optional[dict]:
    """SPEC 18.1~18.3. {"intent", "move", "dislike"} 또는 None. move 는 "저리 가"가 있으면 away, "뒤로 가"만 있으면 back."""
    raw = (text or "").strip()
    flat = _flat(raw)
    if not flat or len(flat) > PUSH_MAX_LEN:
        return None
    if "?" in raw and not flat.endswith(REQUEST_ENDS):
        return None                                   # "너 싫어?"·"저리 가?"는 묻는 말
    kinds = _best(flat)
    if not kinds or not kinds & set(PUSH_KINDS):
        return None
    move = "away" if "away" in kinds else "back" if "back" in kinds else None
    if "halt" in kinds and not move:
        return None                                   # "너 싫어 그만해" — '그만'은 물러나라는 말과 함께일 때만
    dislike = "dislike" in kinds
    return {"intent": move or "dislike_temi", "move": move, "dislike": dislike}


def dislike_temi_in(text: str) -> bool:
    """긴 말 속 어디든 "너 싫어"·"테미 미워"·"너 때문에 짜증나"·"싫어 너"·"너랑 안 놀아"가 있는가.
    공백을 본다: 앞 글자에 붙어 있으면("언니가 싫어"·"하기싫어 너") 아니고, "싫어"에 '하'가 바로 붙으면("너 싫어하잖아" — 남이
    싫어한다는 말) 아니고, "싫어 너"의 '너'에 글자가 붙으면("싫어 너무") 아니다. "너 싫어 하기도 싫어"는 맞다(띄어 썼다)."""
    raw = _norm(text)
    pos = [i for i, ch in enumerate(raw) if not _SKIP_RX.match(ch)]   # flat 글자 → 원래 글자 자리
    flat = "".join(raw[i] for i in pos)

    def joined(k: int) -> bool:
        """flat 의 k-1 번째와 k 번째 글자가 띄어 쓰지 않고 붙어 있는가."""
        return 0 < k < len(flat) and pos[k] == pos[k - 1] + 1

    for start in range(len(flat)):
        if joined(start) and _HANGUL.match(flat[start - 1]):
            continue                                  # 낱말 가운데서 시작 — "언니가"의 '니가'
        m = _DISLIKE_FWD_RX.match(flat, start)
        if m and not (joined(m.end()) and flat[m.end()] in _ATTACHED_DO):
            return True
        m = _DISLIKE_REV_RX.match(flat, start)
        if m and not (joined(m.end()) and _HANGUL.match(flat[m.end()])):
            return True
    return False


def push_repeat(text: str) -> bool:
    """아이가 Temi 에게 한 말을 되풀이하는 꼴인가: "저리 가라고 했지"·"오지 말랬잖아"·"너 싫다고 했잖아".
    "엄마가 저리 가라고 했잖아"(주어가 있다)·"저리 가라고 했어"(지난 일·전하는 말일 수 있다)는 아니다."""
    clean = re.sub(r"\s+", " ", re.sub(r"[.!?~,…]+", " ", text or "")).strip()
    return bool(clean) and not _REPORTED_SUBJ.search(clean + " ") and bool(_SELF_REPEAT_END.search(_flat(clean)))


def _reported_rae(flat: str) -> bool:
    """말끝 '-래'가 남의 말을 전하는 꼴인가: "가래"·"하래"·"오지 말래"(-라고 해) — "갈래"·"있을래"·"줄래"(ㄹ래: 하고 싶다·부탁)는 아니다."""
    m = _RAE_END.search(flat)
    if not m:
        return False
    ch = m.group(1)
    code = ord(ch) - 0xAC00
    return ch == "말" or not (0 <= code < 11172 and code % 28 == _RIEUL)


def push_story(text: str) -> Optional[str]:
    """LLM 이 back·away 로 골랐어도 Temi 에게 시키는 말이 아닌 것: "reported"("엄마가 저리 가래"·"동생이 오지 말래") |
    "together"("저리 가자" — 같이 가자, 이동 명령으로 다시 본다) | None. 되풀이하는 말("저리 가라고 했잖아")은 None."""
    clean = re.sub(r"\s+", " ", re.sub(r"[.!?~,…]+", " ", text or "")).strip()
    flat = _flat(clean)
    if not flat or push_repeat(clean):
        return None
    if _REPORTED_SUBJ.search(clean + " ") or _reported_rae(flat) or (_REPORTED_END.search(flat) and not flat.endswith(REQUEST_ENDS)):
        return "reported"
    if flat.endswith(_TOGETHER_ENDS):
        return "together"
    return None
