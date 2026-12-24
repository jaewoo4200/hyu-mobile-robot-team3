"""장난감 이름·생김새 설정 (SPEC 24). 기본값 → config/toys.json → 환경변수 TOY_NAME_<ID> 순으로 덮는다.

내부 id(bear·dino·rabbit)와 집 바구니(box1·box2·box3)는 바꾸지 않는다 — 태그(config/tags.json)·시험·화면이 id 를 쓴다.
아이에게 하는 말·부모 알림·LLM 맥락의 장난감 이름은 모두 state["toys"][i]["name"] 에서 온다(서버 코드에 이름을 적지 않는다).
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("temiquest.toys")

TOY_IDS = ("bear", "dino", "rabbit")                          # 이 순서가 퀘스트 안내 순서
HOME_BOX = {"bear": "box1", "dino": "box2", "rabbit": "box3"}
NAME_MAX = 12        # 이름 글자 수 상한 — Temi 화면 카드·말 한 줄에 들어가게
LOOK_MAX = 30        # 생김새 설명 글자 수 상한 — LLM 맥락에만 쓴다
# 설정 파일·환경변수가 없을 때 쓰는 이름(2026-12-18 전까지의 시연 이름). 현장 인형 이름은 config/toys.json 에 적는다.
DEFAULT_TOYS: dict[str, dict[str, Optional[str]]] = {
    "bear": {"name": "곰돌이", "look": None},
    "dino": {"name": "공룡", "look": None},
    "rabbit": {"name": "토끼", "look": None},
}
CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "toys.json"


class ToyConfigError(ValueError):
    """config/toys.json 형식 오류."""


def _defaults() -> dict[str, dict]:
    return {tid: dict(v) for tid, v in DEFAULT_TOYS.items()}


def clean_text(value: Any, limit: int) -> Optional[str]:
    """앞뒤 공백을 뗀 1~limit 글자 문자열이면 그 값, 아니면 None."""
    if not isinstance(value, str):
        return None
    s = value.strip()
    return s if 0 < len(s) <= limit else None


def _parse_entry(toy_id: str, entry: Any) -> dict:
    if not isinstance(entry, dict):
        raise ToyConfigError(f'{toy_id}: {{"name": "…", "look": "…"}} 꼴이어야 해요')
    name = clean_text(entry.get("name"), NAME_MAX)
    if name is None:
        raise ToyConfigError(f"{toy_id}.name: 1~{NAME_MAX}글자 문자열이어야 해요 ({entry.get('name')!r})")
    return {"name": name, "look": _parse_look(toy_id, entry.get("look"))}


def _parse_look(toy_id: str, raw_look: Any) -> Optional[str]:
    """look 은 선택 — 없거나 빈 문자열("", 공백뿐)이면 None (설명만 지운 것으로 보고 이름은 그대로 쓴다).
    문자열이 아니거나 LOOK_MAX 글자를 넘으면 ToyConfigError."""
    if raw_look is None or (isinstance(raw_look, str) and not raw_look.strip()):
        return None
    look = clean_text(raw_look, LOOK_MAX)
    if look is None:
        raise ToyConfigError(f"{toy_id}.look: 1~{LOOK_MAX}글자 문자열이어야 해요 ({raw_look!r})")
    return look


def _read_file(path: Path) -> dict[str, dict]:
    """config/toys.json → {id: {name, look}} (적은 장난감만). 형식이 틀리면 ToyConfigError.
    utf-8-sig 로 읽는다 — 윈도 메모장 등이 앞에 붙이는 BOM 이 있어도 읽힌다."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ToyConfigError(f"읽지 못했어요: {type(e).__name__}: {e}") from e
    if not isinstance(data, dict):
        raise ToyConfigError('맨 바깥은 {"bear": {…}, "dino": {…}, "rabbit": {…}} 객체여야 해요')
    unknown = sorted(k for k in data if k not in TOY_IDS)
    if unknown:
        raise ToyConfigError(f"모르는 장난감 id {unknown} — {'·'.join(TOY_IDS)} 만 써요")
    return {k: _parse_entry(k, v) for k, v in data.items()}


def _duplicate_name(toys: dict[str, dict]) -> Optional[str]:
    seen: set[str] = set()
    for tid in TOY_IDS:
        name = toys[tid]["name"]
        if name in seen:
            return name
        seen.add(name)
    return None


def _from_file(path: Path) -> dict[str, dict]:
    """기본값에 파일 값을 덮은 것. 파일이 없으면 기본값, 틀리면 경고 한 번 + 기본값."""
    base = _defaults()
    if not path.exists():
        return base
    try:
        merged = {**base, **_read_file(path)}
        dup = _duplicate_name(merged)
        if dup:
            raise ToyConfigError(f"이름 {dup!r} 이(가) 두 장난감에 겹쳐요")
        return merged
    except ToyConfigError as e:
        logger.warning("%s 를 쓰지 않고 기본 장난감 이름을 써요: %s", path.name, e)
        return base


def _with_env(toys: dict[str, dict]) -> dict[str, dict]:
    """TOY_NAME_<ID> 가 있으면 그 이름으로. 이름이 바뀌면 그 칸의 생김새(look)는 지운다 — 다른 인형일 수 있다.
    틀린 값은 그 장난감만 무시하고 경고한다. 빈 값은 없는 것으로 본다."""
    out = dict(toys)
    for tid in TOY_IDS:
        raw = os.getenv(f"TOY_NAME_{tid.upper()}")
        if raw is None or not raw.strip():
            continue
        name = clean_text(raw, NAME_MAX)
        if name is None:
            logger.warning("TOY_NAME_%s 를 쓰지 않아요: 1~%d글자여야 해요 (%r)", tid.upper(), NAME_MAX, raw)
            continue
        cur = out[tid]
        out[tid] = dict(cur, name=name, look=cur["look"] if name == cur["name"] else None)
    return out


def load_toys(path: Optional[Path] = None) -> dict[str, dict]:
    """{id: {"name", "look"}} — 기본값 → config/toys.json → 환경변수 TOY_NAME_<ID>.
    환경변수로 이름이 겹치게 되면 경고하고 환경변수를 쓰지 않는다."""
    from_file = _from_file(path or CONFIG_PATH)
    final = _with_env(from_file)
    dup = _duplicate_name(final)
    if dup:
        logger.warning("TOY_NAME_* 를 쓰지 않아요: 이름 %r 이(가) 두 장난감에 겹쳐요", dup)
        return from_file
    return final
