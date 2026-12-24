"""집에 있는 책 목록 (SPEC 4.4.2, 2026-12-18 사용자 결정). 기본값 → config/books.json 순으로 덮는다.

- 독서 퀴즈는 하나: 기본은 default_choice 책들 중에서 아이가 고른다(『80일 세계일주』·『구름빵』).
- requestable 책(『산타가 어렸을 때』·『수박 수영장』)은 아이가 원한다고 하면 부모 승인 요청을 만든다 — 승인 전에는 추가하지 않는다.
- 아이에게 하는 말은 언제나 한국어 제목(title)으로. 영어 표지 표기(covers)는 표지 인식 결과를 한국어 제목으로 바꾸는 데만 쓴다.
- 상태에는 build_state 가 읽은 목록을 st["books"] 로 넣는다(리셋하면 파일을 다시 읽는다). 서버 코드는 catalog(st) 로만 본다.
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from pathlib import Path
from typing import Any, Optional

from . import picture_books

logger = logging.getLogger("temiquest.books")

KINDS = ("printed", "english")      # printed: 3조 인쇄 시연판(picture_books, 쪽수 있음) · english: 집에 있는 영어책
ID_RE = re.compile(r"^[a-z0-9_]{1,24}$")
TITLE_MAX = 30
ALIAS_MAX = 80
AUTHOR_MAX = 80
SUMMARY_MAX = 600
LONG_COVER_MIN = 12     # 이만큼 긴 표지 표기(영어 제목)는 인식 결과 속에 들어 있기만 해도 같은 책으로 본다 ("Usborne … Eighty Days")
CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "books.json"

# 줄거리는 우리가 쓴 짧은 한국어 요약(사실만, 책 본문 인용 없음). 퀴즈 문항·답은 story_books.py·picture_books.py 에 있다.
DEFAULT_BOOKS: tuple[dict[str, Any], ...] = (
    {"id": "around_world", "title": "80일 세계일주",
     "covers": ["Around the World in Eighty Days", "Around the World in 80 Days", "80일 세계일주", "80일간의 세계일주",
                "팔십일간의 세계일주"],
     "aliases": ["세계일주", "세계 일주", "80일간", "팔십일간", "around the world"],
     "short_aliases": ["80일", "팔십일", "팔십 일"],
     "author": "쥘 베른 원작 · 어스본 Young Reading(그림 Adam Stower)", "kind": "english",
     "default_choice": True, "requestable": False,
     "summary": "런던에 사는 신사 필리어스 포그는 클럽 친구들과 80일 안에 세계를 한 바퀴 돌 수 있다고 내기를 한다. "
                "하인 파스파르투와 함께 배와 기차를 갈아타며 떠나고, 형사 픽스는 포그를 은행 도둑으로 잘못 알고 뒤쫓는다. "
                "인도에서는 코끼리를 타고 숲을 지나다 아우다를 구해 함께 간다. 런던에 돌아와 하루 늦은 줄 알았지만, "
                "해가 뜨는 동쪽으로 돌아서 하루를 벌었다는 걸 알고 내기에서 이긴다."},
    {"id": "cloud_bread", "title": "구름빵", "covers": ["구름빵"], "aliases": ["구름 빵"], "short_aliases": [],
     "author": "3조 시연판(인쇄본, 쪽수 있음)", "kind": "printed", "default_choice": True, "requestable": False,
     "summary": "비 오는 아침 고양이 남매가 나뭇가지에 걸린 구름을 가져오고, 엄마가 구름으로 빵을 굽는다. "
                "구름빵을 먹은 남매는 하늘로 둥실 떠올라 버스에 갇힌 아빠에게 빵을 갖다 드린다."},
    {"id": "santa_kid", "title": "산타가 어렸을 때",
     "covers": ["When Santa Was a Kid", "산타가 어렸을 때"],
     "aliases": ["산타가 어렸을", "산타 어렸을", "산타 책", "when santa"],
     "short_aliases": ["산타"],
     "author": "Janice Leotti-Bachem 글 · Anthony Lewis 그림(Scholastic Hello Reader! Chapter Book)", "kind": "english",
     "default_choice": False, "requestable": True,
     "summary": "산타클로스가 어렸을 때의 이야기를 담은 그림이 있는 영어 초급 읽기책(Hello Reader! Chapter Book)이다. "
                "출판사·도서관 기록에서 줄거리와 장 수는 확인하지 못했다 — "
                "퀴즈는 아이가 기억하는 장면을 자기 말로 말하는 열린 질문으로 한다."},
    {"id": "watermelon_pool", "title": "수박 수영장", "covers": ["수박 수영장"], "aliases": ["수박수영장"],
     "short_aliases": ["수박"],
     "author": "3조 시연판(인쇄본, 쪽수 있음)", "kind": "printed", "default_choice": False, "requestable": True,
     "summary": "뜨거운 여름날 커다란 수박이 갈라지자 수박 속이 수영장이 된다. 아이들은 수박 속에서 헤엄치고 "
                "튜브 대신 까만 수박 씨앗을 타고 논다."},
)

# 말로 고를 때 (SPEC 4.4.2) — 책을 원한다는 말. 퀘스트 고르기 화면에서 짧은 별명('산타'·'수박'·'80일')은 이 말과 같이 있을 때만 책으로 본다
WANT_WORDS = ("책", "읽", "볼래", "볼게", "보고싶", "할래", "할게", "하자", "하고싶", "해볼래", "해볼게", "고를래")
NEGATION_WORDS = ("말고", "싫", "아니", "안읽", "안할", "안볼", "별로")
ORDINAL_WORDS = (("첫번째", "첫째", "1번", "일번", "처음거", "앞에거"), ("두번째", "둘째", "2번", "뒤에거"), ("세번째", "셋째", "3번"))
ANY_WORDS = ("아무거나", "아무거", "아무책", "니가골라", "네가골라", "너가골라")
ENGLISH_WORDS = ("영어책", "영어로된책", "영어로된거")
KOREAN_WORDS = ("한글책", "한국어책", "한국책")
ONLY_TITLE_EXTRA = 3     # 책 이름 밖에 이만큼까지 붙어도 이름만 말한 것으로 본다 ('요'·'응'·'이거')
# 책 고르기 질문에 이름만 대답할 때 이름 밖에 붙어도 되는 군말 (공백 없이, 앞뒤를 이어서) — "산타!"·"수박요"·"응 산타"
BARE_EXTRA = ("", "요", "이요", "응", "어", "음", "이거", "그거", "이거요", "그거요", "응이거", "이거야", "그거야")
AMBIGUOUS = "?"          # 여러 권을 말해서 어느 책인지 모름 — 다시 묻는다


class BookConfigError(ValueError):
    """config/books.json 형식 오류."""


def norm(text: Any) -> str:
    """NFC · 글자와 숫자만 · 소문자 — 표지 표기·말을 견줄 때 쓴다 (띄어쓰기·책괄호·문장부호 무시)."""
    s = unicodedata.normalize("NFC", str(text or ""))
    return "".join(ch for ch in s if ch.isalnum()).lower()


# ---------------------------------------------------------------- 불러오기
def defaults() -> list[dict]:
    return [dict(b, covers=list(b["covers"]), aliases=list(b["aliases"]), short_aliases=list(b["short_aliases"]))
            for b in DEFAULT_BOOKS]


def _text(entry: dict, key: str, limit: int, required: bool) -> Optional[str]:
    raw = entry.get(key)
    if raw is None and not required:
        return None
    if not isinstance(raw, str) or not raw.strip() or len(raw.strip()) > limit:
        raise BookConfigError(f"{entry.get('id')}.{key}: 1~{limit}글자 문자열이어야 해요 ({raw!r})")
    return raw.strip()


def _str_list(entry: dict, key: str, required: bool) -> list[str]:
    raw = entry.get(key, [] if not required else None)
    if not isinstance(raw, list) or (required and not raw):
        raise BookConfigError(f"{entry.get('id')}.{key}: 문자열 목록이어야 해요")
    out = []
    for x in raw:
        if not isinstance(x, str) or not norm(x) or len(x) > ALIAS_MAX:
            raise BookConfigError(f"{entry.get('id')}.{key}: 1~{ALIAS_MAX}글자 문자열만 ({x!r})")
        out.append(x.strip())
    return out


def _flag(entry: dict, key: str) -> bool:
    raw = entry.get(key, False)
    if not isinstance(raw, bool):
        raise BookConfigError(f"{entry.get('id')}.{key}: true/false 여야 해요 ({raw!r})")
    return raw


def _parse_entry(entry: Any) -> dict:
    if not isinstance(entry, dict):
        raise BookConfigError("책 하나는 {\"id\": …, \"title\": …} 객체여야 해요")
    book_id = entry.get("id")
    if not isinstance(book_id, str) or not ID_RE.match(book_id):
        raise BookConfigError(f"id 는 영문 소문자·숫자·_ 1~24글자 ({book_id!r})")
    kind = entry.get("kind")
    if kind not in KINDS:
        raise BookConfigError(f"{book_id}.kind: {'|'.join(KINDS)} 중 하나 ({kind!r})")
    title = _text(entry, "title", TITLE_MAX, required=True)
    if kind == "printed" and not picture_books.printed_title(title):
        raise BookConfigError(f"{book_id}: printed 책은 picture_books 의 시연판만 ({title!r})")
    return {"id": book_id, "title": title, "covers": _str_list(entry, "covers", required=True),
            "aliases": _str_list(entry, "aliases", required=False), "short_aliases": _str_list(entry, "short_aliases", required=False),
            "author": _text(entry, "author", AUTHOR_MAX, required=False), "kind": kind,
            "default_choice": _flag(entry, "default_choice"), "requestable": _flag(entry, "requestable"),
            "summary": _text(entry, "summary", SUMMARY_MAX, required=False)}


def _check_catalog(books: list[dict]) -> list[dict]:
    if not books:
        raise BookConfigError("책이 한 권도 없어요")
    for key in ("id", "title"):
        seen = [norm(b[key]) for b in books]
        if len(seen) != len(set(seen)):
            raise BookConfigError(f"{key} 가 겹쳐요")
    if not any(b["default_choice"] for b in books):
        raise BookConfigError("default_choice 가 true 인 책이 한 권은 있어야 해요")
    return books


def read_file(path: Path) -> list[dict]:
    """config/books.json → 책 목록. {"books": [...]} 또는 [...] 꼴. 형식이 틀리면 BookConfigError.
    utf-8-sig 로 읽는다 — 윈도 메모장 등이 앞에 붙이는 BOM 이 있어도 읽힌다."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise BookConfigError(f"읽지 못했어요: {type(e).__name__}: {e}") from e
    if isinstance(data, dict):
        data = data.get("books")
    if not isinstance(data, list):
        raise BookConfigError('맨 바깥은 {"books": [ … ]} 또는 [ … ] 이어야 해요')
    return _check_catalog([_parse_entry(x) for x in data])


def load_books(path: Optional[Path] = None) -> list[dict]:
    """기본 책 목록 → config/books.json(있으면 통째로 바꾼다). 파일이 틀리면 경고 한 번 + 기본값."""
    p = path or CONFIG_PATH
    if not p.exists():
        return defaults()
    try:
        return read_file(p)
    except BookConfigError as e:
        logger.warning("%s 를 쓰지 않고 기본 책 목록을 써요: %s", p.name, e)
        return defaults()


# ---------------------------------------------------------------- 찾기
def catalog(st: Optional[dict]) -> list[dict]:
    books = (st or {}).get("books")
    return books if isinstance(books, list) and books else defaults()


def find(st: Optional[dict], title: Any) -> Optional[dict]:
    """한국어 제목(띄어쓰기 무시)이 같은 책."""
    key = norm(title)
    return next((b for b in catalog(st) if key and norm(b["title"]) == key), None)


def default_titles(st: Optional[dict]) -> list[str]:
    return [b["title"] for b in catalog(st) if b["default_choice"]]


def resolve(st: Optional[dict], raw: Any) -> Optional[str]:
    """표지 인식 결과(영어 표지·한국어 제목·띄어쓰기 다름) → 목록의 한국어 제목. 모르면 None.
    같은 표기만 인정한다. 긴 표지 표기(covers)만 인식 결과 속에 들어 있어도 된다 — '구름빵 2'를 '구름빵'으로 보지 않는다.
    말로 부르는 별명(aliases)은 같을 때만 — 'around the world' 가 든 다른 책('Peppa Pig Around the World')을 합치지 않는다."""
    key = norm(raw)
    if not key:
        return None
    for b in catalog(st):
        names = [norm(x) for x in [b["title"], *b["covers"], *b["aliases"]]]
        covers = [norm(x) for x in b["covers"]]
        if key in names or any(len(n) >= LONG_COVER_MIN and n in key for n in covers):
            return b["title"]
    return None


def cover_hints(st: Optional[dict]) -> dict[str, list[str]]:
    """LLM 표지 인식에 넘기는 {한국어 제목: [표지 표기…]}."""
    return {b["title"]: list(b["covers"]) for b in catalog(st)}


# ---------------------------------------------------------------- 말로 고르기 (SPEC 4.4.2)
def _alias_spans(book: dict, said: str, short_ok: bool) -> list[tuple[int, int]]:
    words = [b for b in [book["title"], *book["covers"], *book["aliases"]] if norm(b)]
    if short_ok:
        words += book["short_aliases"]
    spans = []
    for w in {norm(x) for x in words if norm(x)}:
        i = said.find(w)
        if i >= 0:
            spans.append((i, i + len(w)))
    return spans


def named_books(st: Optional[dict], text: Any, short_ok: bool, extra: tuple = ()) -> list[tuple[str, int, int]]:
    """말 속에 나온 책 [(한국어 제목, 시작, 끝)] — 시작 순서. 짧은 별명('산타'·'수박'·'80일')은 short_ok 일 때만.
    extra: 목록에 없어도 찾을 제목(부모가 추가한 책 — 지금 퀴즈의 책, SPEC 4.4.4)."""
    said = norm(text)
    found = []
    others = [{"title": t, "covers": [], "aliases": [], "short_aliases": []} for t in extra if norm(t) and not find(st, t)]
    for b in [*catalog(st), *others]:
        spans = _alias_spans(b, said, short_ok)
        if spans:
            start = min(s for s, _ in spans)
            end = max(e for s, e in spans if s == start)
            found.append((b["title"], start, end))
    return sorted(found, key=lambda x: x[1])


def wants_book(text: Any) -> bool:
    """책을 원한다는 말이 들어 있나 ('읽을래'·'책'·'할래'·'보고 싶어' …)."""
    said = norm(text)
    return any(w in said for w in WANT_WORDS)


def only_title(text: Any, found: list[tuple[str, int, int]]) -> bool:
    """책 이름 하나만 말했나 ("구름빵!"·"산타가 어렸을 때요"·"응 구름빵") — 이름 밖의 글자가 3자 이하."""
    return len(found) == 1 and len(norm(text)) - (found[0][2] - found[0][1]) <= ONLY_TITLE_EXTRA


def bare_title(text: Any, found: list[tuple[str, int, int]]) -> bool:
    """책 이름 하나만 대답했나 — 이름 밖에는 '요'·'응'·'이거' 같은 군말만 ("산타!"·"수박요"·"응 산타").
    "수박 좋아"·"산타 언제 와"·"수박 먹고 싶어"는 이름만 말한 게 아니다 (책 고르는 중의 짧은 별명, SPEC 4.4.3)."""
    if len(found) != 1:
        return False
    said = norm(text)
    _, start, end = found[0]
    return said[:start] + said[end:] in BARE_EXTRA


def without_names(st: Optional[dict], text: Any, found: list[tuple[str, int, int]]) -> list[str]:
    """말에서 나온 책 이름·별명을 모두 뺀 나머지 조각 — "팔십일 세계일주요" → ["요"] (SPEC 4.4.4)."""
    rest = norm(text)
    for title, _, _ in found:
        b = find(st, title) or {}
        names = {norm(x) for x in [title, *b.get("covers", ()), *b.get("aliases", ()), *b.get("short_aliases", ())]}
        for name in sorted(names - {""}, key=len, reverse=True):
            rest = rest.replace(name, " ")
    return rest.split()


def pick_named(found: list[tuple[str, int, int]], text: Any) -> Optional[str]:
    """named_books 결과에서 아이가 고른 책: 한 권이면 그 책("구름빵 싫어"처럼 뒤에 싫다는 말이 오면 None),
    여러 권이면 "A 말고 B"·"A 싫어 B 할래"의 B, 그 밖에는 AMBIGUOUS. 없으면 None."""
    said = norm(text)
    if not found:
        return None
    if len(found) == 1:
        title, _, end = found[0]
        return None if any(w in said[end:] for w in NEGATION_WORDS) else title
    prev, last = found[-2], found[-1]
    neg_between = any(w in said[prev[2]:last[1]] for w in NEGATION_WORDS)
    neg_after = any(w in said[last[2]:] for w in NEGATION_WORDS)
    if len(found) == 2 and neg_between != neg_after:
        return last[0] if neg_between else prev[0]     # "A 말고 B" → B · "A 할래, B 말고" → A
    return AMBIGUOUS


def pick_from_choices(st: Optional[dict], choices: list[str], text: Any) -> Optional[str]:
    """책 고르기 질문의 대답 중 이름 없는 고르기: '첫 번째'·'두 번째', '아무거나', '영어책'·'한글책' → choices 의 제목."""
    said = norm(text)
    if any(w in said for w in NEGATION_WORDS):
        return None          # "첫 번째 말고"·"영어책 싫어" — 어느 쪽인지 단정하지 않는다
    for i, words in enumerate(ORDINAL_WORDS):
        if i < len(choices) and any(w in said for w in words):
            return choices[i]
    if any(w in said for w in ANY_WORDS):
        return choices[0] if choices else None
    for words, kind in ((ENGLISH_WORDS, "english"), (KOREAN_WORDS, "printed")):
        if any(w in said for w in words):
            hit = [t for t in choices if (find(st, t) or {}).get("kind") == kind]
            if len(hit) == 1:
                return hit[0]
    return None


def choice_subtitle(choices: list[str]) -> str:
    """퀘스트 카드 부제: "『80일 세계일주』·『구름빵』 중 골라 읽고 퀴즈 3문제"."""
    return "·".join(f"『{t}』" for t in choices) + " 중 골라 읽고 퀴즈 3문제"
