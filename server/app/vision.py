"""표지 인식: LLM 비전(book_cover 이미지) 또는 sim의 present_book(title) 경로."""
from __future__ import annotations

import base64
import io
from typing import Optional

from . import book_catalog, cover_fallback, picture_books
from .llm import MockLLM


def registered_titles(state: dict) -> list[str]:
    """등록된 독서 퀴즈 책 — 퀘스트의 book_title 과, 고를 수 있는 책(book_choices, SPEC 4.4.2). 겹치지 않게 순서대로."""
    out: list[str] = []
    for q in state["quests"]:
        if q.get("type") != "reading_quiz" or not q.get("registered", True):
            continue
        for t in [q.get("book_title"), *(q.get("book_choices") or [])]:
            if t and t not in out:
                out.append(t)
    return out


def match_registered(title: str, state: dict) -> Optional[str]:
    """시연판은 짧게 잘린 제목이나 후속권을 같은 책으로 보지 않는다.
    집에 있는 책의 영어 표지·별명은 먼저 한국어 제목으로 바꾼다 (book_catalog.resolve, SPEC 4.4.2)."""
    title = book_catalog.resolve(state, title) or title
    t = _norm(title)
    printed = picture_books.printed_title(title)
    for reg in registered_titles(state):
        edition = picture_books.printed_title(reg)
        if printed or edition:
            if printed == edition:
                return reg
            continue
        r = _norm(reg)
        if book_catalog.find(state, reg):
            if t and t == r:       # 집에 있는 책은 별명까지 resolve 가 맞췄다 — '세계'처럼 잘린 글자로 합치지 않는다
                return reg
            continue
        if t and (t == r or t in r or r in t):
            return reg
    return None


def _norm(s: str) -> str:
    return "".join(ch for ch in (s or "") if ch.isalnum()).lower()


def image_info(image_base64: str) -> dict:
    """이미지가 열리는지 확인(pillow). 실패해도 예외를 내지 않는다."""
    try:
        from PIL import Image

        raw = base64.b64decode(image_base64, validate=False)
        im = Image.open(io.BytesIO(raw))
        return {"ok": True, "width": im.width, "height": im.height, "format": im.format}
    except Exception as e:
        return {"ok": False, "error": str(e)[:120]}


async def recognize(llm: MockLLM, image_base64: str, state: dict) -> dict:
    """{title, confidence, registered}"""
    info = image_info(image_base64)
    titles = registered_titles(state)
    if not info.get("ok"):
        return {"title": "", "confidence": 0.0, "registered": False, "error": info.get("error", "bad image")}
    res = await llm.recognize_book_cover(image_base64, titles, covers=book_catalog.cover_hints(state))
    if cover_fallback.unseen(res):      # 모의 응답·호출 실패 — 사진을 보지 못했다 (SPEC 4.4.4)
        return {"title": "", "confidence": 0.0, "registered": False, "error": "vision unavailable"}
    title = str(res.get("title") or "")
    reg = match_registered(title, state)
    return {"title": reg or title, "confidence": float(res.get("confidence") or 0), "registered": bool(reg)}
