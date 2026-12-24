"""Firebase RTDB 미러 (선택). FIREBASE_DATABASE_URL이 비어 있으면 완전히 비활성.
firebase_admin은 선택 의존성이라 import에 실패해도 서버는 뜬다. 쓰기 실패도 서버를 멈추지 않는다.
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Optional

logger = logging.getLogger("temiquest.firebase")


class FirebaseMirror:
    def __init__(self) -> None:
        self.enabled = False
        self.path = os.getenv("FIREBASE_MIRROR_PATH", "temiQuest") or "temiQuest"
        self.last_error: Optional[str] = None
        self._ref = None
        url = (os.getenv("FIREBASE_DATABASE_URL") or "").strip()
        if not url:
            return
        try:
            import firebase_admin  # type: ignore
            from firebase_admin import credentials, db  # type: ignore

            sa = (os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON") or "").strip()
            cred = credentials.Certificate(sa) if sa else credentials.ApplicationDefault()
            if not firebase_admin._apps:
                firebase_admin.initialize_app(cred, {"databaseURL": url})
            self._ref = db.reference(self.path)
            self.enabled = True
            logger.info("Firebase 미러 활성: %s/%s", url, self.path)
        except Exception as e:
            self.last_error = f"{type(e).__name__}: {e}"
            logger.warning("Firebase 미러 비활성 (%s)", self.last_error)

    async def push(self, state: dict[str, Any]) -> None:
        if not self.enabled or self._ref is None:
            return
        try:
            await asyncio.to_thread(self._ref.set, state)
        except Exception as e:
            self.last_error = f"{type(e).__name__}: {e}"
            logger.warning("Firebase set 실패: %s", self.last_error)
