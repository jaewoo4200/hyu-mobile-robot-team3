"""진단 기록 파일 (SPEC 16.8) — 서버가 처리한 명령을 `server/logs/events-YYYYMMDD.jsonl` 에 한 줄씩 남긴다.

실기기 시험 뒤 "그때 무슨 일이 있었나"를 보려고 둔다(상태의 log 는 리셋·재시작으로 사라진다).
- 한 줄: {ts, role, cmd, payload, says[], robot[], phase, overlay, listening, error?}.
  tick·시계는 남기지 않는다 — 다만 말·로봇 동작을 낸 tick(쉬는 시간 끝·반복 안내·통화 부재 등)은 그 말을 놓치지 않게 남긴다.
- 사진·base64 는 빼고, 긴 글자는 200자까지만. 파일 하나가 20 MB 를 넘으면 그날은 더 쓰지 않는다.
- env EVENT_LOG=off 로 끈다(테스트는 끔). 기록 실패는 서버 동작을 막지 않는다(경고는 한 번만).
- 아이 이름과 아이가 한 말이 들어 있다 → 이 컴퓨터에만 두고 바깥에 올리지 않는다(.gitignore).
- temi 연락처의 사람 이름은 남기지 않는다: call_contacts 는 개수만, 통화 연결·통화 동작의 연락처는 "admin" 이 아니면 가린다
  (redact·redact_robot — main.Store._record 가 기록 직전에 부른다).
- 방 공기 값 env_reading 은 몇 초마다 와서(SPEC 20.12) 솎는다(EnvThinner): 등급·공기청정기 판단이 바뀌었거나, 말·로봇 동작·플러그
  요청을 냈거나, 앞 줄에서 60초가 지났을 때만 한 줄. 남긴 줄의 skipped 는 그 사이 건너뛴 값의 수. 다른 cmd 는 그대로 다 남긴다.
"""
from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional

from .clock import KST

logger = logging.getLogger("temiquest.eventlog")

DEFAULT_DIR = Path(__file__).resolve().parent.parent / "logs"
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_TEXT = 200                 # 긴 글자는 여기까지
MAX_ITEMS = 20                 # 목록·사전은 항목 이만큼까지
MAX_DEPTH = 5
SKIP_CMDS = frozenset({"tick", "clock"})
CLIENT_LOG_ROLES = ("temi", "sim")
CLIENT_LOG_MAX = 500           # client_log data 는 JSON 글자 수로 여기까지 (SPEC 16.8)
CLIENT_KIND_MAX = 40
OFF_VALUES = frozenset({"off", "0", "false", "no"})
ENV_CMD = "env_reading"
ENV_LOG_EVERY_SEC = 60         # 방 공기 값은 등급·판단이 그대로면 이만큼에 한 줄만 (SPEC 20.12)
# 사진이 들어 있는 키 (book_cover·supplies_photo 의 image_base64, 카메라 프레임 등)
_PHOTO_KEY = re.compile(r"base64|image|jpeg|jpg|png|photo|frame|picture", re.I)
_BASE64_RUN = re.compile(r"[A-Za-z0-9+/=_-]{120,}")


def _is_photo(key: str, value: Any) -> bool:
    if not isinstance(value, (str, bytes, bytearray)):
        return False
    if isinstance(value, (bytes, bytearray)):
        return True
    return bool(_PHOTO_KEY.search(key or "") and len(value) > 64) or value.startswith("data:") or bool(_BASE64_RUN.search(value))


def sanitize(value: Any, key: str = "", depth: int = 0) -> Any:
    """기록에 넣어도 되는 모양으로: 사진·base64 는 표시만 남기고, 긴 글자는 200자, 깊이·개수 제한."""
    if _is_photo(key, value):
        return f"(사진 뺌 · {len(value)}자)"
    if isinstance(value, str):
        return value if len(value) <= MAX_TEXT else value[:MAX_TEXT] + "…"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if depth >= MAX_DEPTH:
        return "(생략)"
    if isinstance(value, dict):
        return {str(k)[:60]: sanitize(v, str(k), depth + 1) for k, v in list(value.items())[:MAX_ITEMS]}
    if isinstance(value, (list, tuple)):
        return [sanitize(v, key, depth + 1) for v in list(value)[:MAX_ITEMS]]
    return sanitize(str(value), key, depth)


NAME_HIDDEN = "(이름 가림)"
OPEN_CONTACTS = frozenset({"admin"})       # 사람 이름이 아닌 연락처 값 — 그대로 남긴다


def _hide_contact(value: Any) -> Any:
    return value if value is None or value in OPEN_CONTACTS else NAME_HIDDEN


def redact(cmd: str, payload: Optional[dict]) -> dict:
    """기록에 남길 payload — temi 연락처의 사람 이름을 가린 새 dict (받은 payload 는 고치지 않는다).
    call_contacts 는 개수만, set_call_contact 는 "admin" 이 아닌 이름을, call_native 는 상대 표시 이름(name)을 가린다.
    그 밖의 cmd 는 그대로."""
    p = payload or {}
    if not isinstance(p, dict):
        return {}
    if cmd == "call_contacts":
        contacts = p.get("contacts")
        return {"count": len(contacts) if isinstance(contacts, list) else 0}
    if cmd == "set_call_contact":
        return {**p, "contact": _hide_contact(p.get("contact"))}
    if cmd == "call_native" and p.get("name"):
        return {**p, "name": NAME_HIDDEN}       # 통화 상대 표시 이름 (지금 화면은 보내지 않지만 서버는 받는다)
    return p


def redact_robot(actions: Iterable[dict]) -> list:
    """기록에 남길 로봇 동작 — 통화(call) 동작의 연락처 이름을 가린 새 목록 (화면에 보내는 동작은 고치지 않는다)."""
    return [{**a, "contact": _hide_contact(a.get("contact"))} if isinstance(a, dict) and a.get("action") == "call" and "contact" in a
            else a for a in actions]


def clean_client_log(role: str, payload: Optional[dict]) -> dict:
    """client_log {kind, data} 확인 (SPEC 16.8): temi·sim 만, kind 는 글자, data 는 객체(없으면 {}), 500자까지.
    돌려주는 값이 기록에 남는 payload. 잘못된 요청은 ValueError(→ HTTP 400)."""
    if role not in CLIENT_LOG_ROLES:
        raise ValueError("client_log 는 temi·sim 만 보낼 수 있어요")
    p = payload or {}
    kind = p.get("kind")
    if not isinstance(kind, str) or not kind.strip():
        raise ValueError("client_log 에는 kind(글자)가 필요해요")
    data = p.get("data", {})
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ValueError("client_log 의 data 는 객체여야 해요")
    data = sanitize(data)
    text = json.dumps(data, ensure_ascii=False, default=str)
    if len(text) > CLIENT_LOG_MAX:
        data = {"_truncated": text[:CLIENT_LOG_MAX]}
    return {"kind": kind.strip()[:CLIENT_KIND_MAX], "data": data}


def env_log_key(state: Optional[dict], error: Optional[str]) -> tuple:
    """env_reading 줄을 솎을 때 '바뀌었나'를 보는 값: 오류 글, 값 상태·등급, 공기청정기 상태·보낸 요청·자동 켜기 멈춤·플러그 오류,
    미룬 공기 이야기(만든 시각 — 플러그가 없거나 계정 오류일 때 화면이 바빠 말을 미룬 자동 판단도 남게),
    미룬 온습도 이야기(만든 시각, SPEC 20.15 — 화면이 바빠 미룬 건조·더움 판단도 남게)."""
    ra = (state or {}).get("room_air") or {}
    pur = ra.get("purifier") or {}
    pending_line = ra.get("pending_line")
    cl_pending = (ra.get("climate") or {}).get("pending") if isinstance(ra.get("climate"), dict) else None
    return (error, ra.get("status"), ra.get("grade"), pur.get("state"), pur.get("pending"), bool(pur.get("auto_hold")),
            pur.get("error_kind"), pending_line.get("at") if isinstance(pending_line, dict) else pending_line,
            cl_pending.get("at") if isinstance(cl_pending, dict) else None)


class EnvThinner:
    """방 공기 값 env_reading 줄 솎기 (SPEC 20.12). keep() 이 None 이면 이 줄은 건너뛰고, 숫자면 남기며 그 앞에서 건너뛴 줄 수다.
    남기는 때: 첫 줄, key(env_log_key)가 앞에 남긴 줄과 다름, acted(말·로봇 동작·플러그 요청·부모 알림을 냄), 앞 줄에서 every_sec 지남
    (시계가 뒤로 가도 남긴다)."""

    def __init__(self, every_sec: float = ENV_LOG_EVERY_SEC):
        self.every_sec = every_sec
        self._last_at: Optional[datetime] = None
        self._last_key: Optional[tuple] = None
        self._skipped = 0

    def keep(self, now: datetime, key: tuple, acted: bool) -> Optional[int]:
        quiet = (not acted and self._last_at is not None and key == self._last_key
                 and 0 <= (now - self._last_at).total_seconds() < self.every_sec)
        if quiet:
            self._skipped += 1
            return None
        skipped, self._skipped = self._skipped, 0
        self._last_at, self._last_key = now, key
        return skipped


class EventLog:
    """하루에 파일 하나. record() 는 예외를 내지 않는다."""

    def __init__(self, directory: Optional[Path] = None, enabled: Optional[bool] = None, max_bytes: int = MAX_FILE_BYTES):
        self.directory = Path(directory) if directory is not None else DEFAULT_DIR
        if enabled is None:
            enabled = (os.getenv("EVENT_LOG") or "on").strip().lower() not in OFF_VALUES
        self.enabled = bool(enabled)
        self.max_bytes = int(max_bytes)
        self._warned = False
        self._sizes: dict[str, int] = {}      # 파일 이름 → 지금까지 쓴 크기 (매번 stat 하지 않게)

    def path_for(self, now: datetime) -> Path:
        return self.directory / f"events-{now.astimezone(KST).strftime('%Y%m%d')}.jsonl"

    def record(self, now: datetime, role: str, cmd: str, payload: Optional[dict] = None, *, says: Iterable[str] = (),
               robot: Iterable[dict] = (), phase: Optional[str] = None, overlay: Optional[str] = None,
               listening: Optional[bool] = None, error: Optional[str] = None, skipped: Optional[int] = None) -> None:
        """skipped: 이 줄 앞에서 솎아 낸 같은 cmd 줄 수 (EnvThinner, 1 이상일 때만 남긴다)."""
        if not self.enabled:
            return
        says, robot = list(says), list(robot)
        if cmd in SKIP_CMDS and not (says or robot or error):
            return                           # 1초마다 도는 tick 은 한 일이 있을 때만
        try:
            row: dict[str, Any] = {
                "ts": now.astimezone(KST).isoformat(timespec="milliseconds"), "role": role, "cmd": cmd,
                "payload": sanitize(payload or {}), "says": [sanitize(str(s)) for s in says],
                "robot": [sanitize(r) for r in robot], "phase": phase, "overlay": overlay,
            }
            if listening is not None:
                row["listening"] = bool(listening)   # 서버가 듣기를 원하는가 (dialog.listening) — '다시 듣기' 진단용
            if error:
                row["error"] = sanitize(str(error))
            if skipped:
                row["skipped"] = int(skipped)
            self._append(self.path_for(now), json.dumps(row, ensure_ascii=False, default=str) + "\n")
        except Exception as e:   # 기록은 진단용이다 — 실패해도 서버 동작을 막지 않는다
            if not self._warned:
                self._warned = True
                logger.warning("진단 기록 파일에 쓰지 못했어요 (이후 같은 경고는 생략): %s: %s", type(e).__name__, e)

    def _append(self, path: Path, line: str) -> None:
        name = path.name
        size = self._sizes.get(name)
        if size is None:
            self.directory.mkdir(parents=True, exist_ok=True)
            size = path.stat().st_size if path.exists() else 0
        if size >= self.max_bytes:
            self._sizes[name] = size
            return                           # 그날은 더 쓰지 않는다
        with path.open("a", encoding="utf-8") as f:
            f.write(line)
        self._sizes[name] = size + len(line.encode("utf-8"))
