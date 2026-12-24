"""서버 시각 (KST). 테스트에서 고정 시각을 주입할 수 있다."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

KST = timezone(timedelta(hours=9), name="KST")


class Clock:
    """now()는 항상 tz-aware KST datetime을 돌려준다.

    - 실제 운영: 시스템 시각.
    - 테스트: set_fixed()로 고정하거나 advance()로 전진.
    """

    def __init__(self, source: Optional[Callable[[], datetime]] = None):
        self._source = source
        self._fixed: Optional[datetime] = None

    def now(self) -> datetime:
        if self._fixed is not None:
            return self._fixed
        if self._source is not None:
            return self._source().astimezone(KST)
        return datetime.now(tz=KST)

    def set_fixed(self, value: datetime | str) -> None:
        """'HH:MM' 또는 'HH:MM:SS' 문자열(오늘 날짜 기준)이나 datetime으로 고정."""
        if isinstance(value, str):
            value = combine_today(value, self.now())
        if value.tzinfo is None:
            value = value.replace(tzinfo=KST)
        self._fixed = value

    def advance(self, seconds: int = 0, minutes: int = 0) -> datetime:
        base = self.now()
        self._fixed = base + timedelta(seconds=seconds, minutes=minutes)
        return self._fixed

    def clear(self) -> None:
        self._fixed = None


def hhmm(dt: datetime) -> str:
    return dt.astimezone(KST).strftime("%H:%M")


def hhmmss(dt: datetime) -> str:
    return dt.astimezone(KST).strftime("%H:%M:%S")


def iso(dt: datetime) -> str:
    return dt.astimezone(KST).isoformat(timespec="seconds")


def iso_exact(dt: datetime) -> str:
    """초 아래(마이크로초)까지 남긴 ISO — 몇 초 단위로 지금(now)과 견줄 시각용(방 공기 bad_since·last_bad_at, SPEC 20.12).
    초로 자른 시각을 초 아래까지 있는 지금과 견주면 자른 만큼(0~1초) 일찍 판단한다. 초 아래가 0 이면 iso() 와 같은 글."""
    return dt.astimezone(KST).isoformat()


def combine_today(hm: str, ref: datetime) -> datetime:
    """'HH:MM' 또는 'HH:MM:SS'를 ref와 같은 날짜의 KST datetime으로."""
    parts = [int(p) for p in hm.split(":")]
    while len(parts) < 3:
        parts.append(0)
    ref = ref.astimezone(KST)
    return ref.replace(hour=parts[0], minute=parts[1], second=parts[2], microsecond=0)


def parse_iso(s: str) -> datetime:
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt


# 모듈 기본 시계 (main에서 사용, 테스트는 자체 Clock을 만든다)
default_clock = Clock()
