"""날씨·미세먼지 (SPEC 14.2) — 서버가 가져오는 유일한 바깥 정보.

- 공급자: env WEATHER_PROVIDER = open-meteo(기본, 키 없음) | mock(테스트·데모, 고정 값) | off(가져오지 않음).
- 좌표는 도시 단위(소수 둘째 자리)만 보낸다: env WEATHER_LAT / WEATHER_LON (기본 안산 37.30, 126.84), 이름 WEATHER_PLACE.
  요청에 아이 이름·주소 같은 개인 정보는 넣지 않는다.
- 값은 Open-Meteo 예보 모델 값이다(측정소 값과 다를 수 있다).
- fetch()는 상태 모양(SPEC 14.2 weather 의 now/today/tomorrow/air)의 dict 를 돌려주고, 실패하면 예외.
  reducer(state.py)는 순수 함수라 여기를 직접 부르지 않는다 — main.Store 가 부르고 결과를 내부 cmd(svc_weather_*)로 넘긴다.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import math
import os
from typing import Any, Optional

logger = logging.getLogger("temiquest.weather")

PROVIDERS = ("open-meteo", "mock", "off")
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
AIR_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
TIMEOUT_SEC = 4.0              # 요청 하나의 시간 초과 (아이가 기다리는 중일 수 있어 짧게)
REFRESH_SEC = 30 * 60          # 백그라운드 갱신 간격 (SPEC 14.2)
FRESH_SEC = 30 * 60            # 이보다 오래된 값이면 아이가 물을 때 다시 가져온다
MAX_AGE_SEC = 2 * 60 * 60      # 다시 못 가져왔을 때 이 안의 이전 값이면 그 값으로 답한다
RETRY_SEC = 60                 # 실패 직후 이 안에 또 물으면 다시 가져오지 않는다 (요청 폭주 방지)

# WMO 날씨 코드 → (말, 이어 말할 꼴 "~고") (SPEC 14.2)
_WMO: list[tuple[tuple[int, ...], str, str]] = [
    ((0,), "맑음", "맑고"),
    ((1,), "대체로 맑음", "대체로 맑고"),
    ((2,), "구름 조금", "구름이 조금 있고"),
    ((3,), "흐림", "흐리고"),
    ((45, 48), "안개", "안개가 끼고"),
    (tuple(range(51, 58)), "이슬비", "이슬비가 내리고"),
    (tuple(range(61, 68)), "비", "비가 오고"),
    (tuple(range(71, 78)), "눈", "눈이 오고"),
    ((80, 81, 82), "소나기", "소나기가 오고"),
    ((85, 86), "눈", "눈이 오고"),
    (tuple(range(95, 100)), "천둥번개", "천둥번개가 치고"),
]
RAIN_CODES = frozenset(range(51, 68)) | {80, 81, 82} | frozenset(range(95, 100))
SNOW_CODES = frozenset(range(71, 78)) | {85, 86}
AIR_GRADES = ("좋음", "보통", "나쁨", "매우 나쁨")
# 환경부 예보 등급 구간 (㎍/㎥): PM10 ≤30 / ≤80 / ≤150 / 그 위, PM2.5 ≤15 / ≤35 / ≤75 / 그 위
_PM10_CUTS = (30, 80, 150)
_PM25_CUTS = (15, 35, 75)

# mock 공급자의 기본 값 (SPEC 14.2 예시). 테스트는 WeatherService.mock_data 를 바꿔 쓴다.
MOCK_DATA: dict[str, Any] = {
    "now": {"temp": 5.9, "feels": 3.1, "code": 1, "text": "대체로 맑음", "precip_mm": 0.0, "wind_kmh": 10.5},
    "today": {"max": 14.8, "min": 5.5, "pop": 0, "code": 1, "text": "대체로 맑음"},
    "tomorrow": {"max": 16.0, "min": 7.0, "pop": 0, "code": 3, "text": "흐림"},
    "air": {"pm10": 49.8, "pm25": 39.3, "grade": "나쁨"},
}


def wmo_text(code: Any) -> str:
    """WMO 코드 → '대체로 맑음' 같은 말 (모르는 코드는 '날씨')."""
    try:
        c = int(code)
    except (TypeError, ValueError):
        return "날씨"
    for codes, text, _ in _WMO:
        if c in codes:
            return text
    return "날씨"


def wmo_clause(code: Any) -> str:
    """'흐리고'·'비가 오고' 처럼 문장을 이어 갈 꼴. 모르는 코드는 빈 문자열."""
    try:
        c = int(code)
    except (TypeError, ValueError):
        return ""
    for codes, _, clause in _WMO:
        if c in codes:
            return clause
    return ""


def _grade(v: Optional[float], cuts: tuple) -> Optional[int]:
    if v is None:
        return None
    for i, cut in enumerate(cuts):
        if v <= cut:
            return i
    return len(cuts)


def air_grade(pm10: Optional[float], pm25: Optional[float]) -> Optional[str]:
    """두 등급 중 나쁜 쪽 (SPEC 14.2). 둘 다 없으면 None."""
    g = [x for x in (_grade(pm10, _PM10_CUTS), _grade(pm25, _PM25_CUTS)) if x is not None]
    return AIR_GRADES[max(g)] if g else None


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) else f


def _at(seq: Any, i: int) -> Any:
    return seq[i] if isinstance(seq, list) and len(seq) > i else None


def _day(daily: dict, i: int) -> Optional[dict]:
    code = _at(daily.get("weather_code"), i)
    mx, mn = _num(_at(daily.get("temperature_2m_max"), i)), _num(_at(daily.get("temperature_2m_min"), i))
    if mx is None and mn is None and code is None:
        return None
    pop = _num(_at(daily.get("precipitation_probability_max"), i))
    return {"max": mx, "min": mn, "pop": int(round(pop)) if pop is not None else None,
            "code": int(code) if code is not None else None, "text": wmo_text(code)}


def parse_open_meteo(forecast: dict, air: Optional[dict]) -> dict:
    """Open-Meteo 응답(forecast, air-quality) → 상태 모양 {now, today, tomorrow, air}. 날씨 현재 값이 없으면 ValueError."""
    cur = (forecast or {}).get("current") or {}
    temp = _num(cur.get("temperature_2m"))
    if temp is None:
        raise ValueError("forecast.current.temperature_2m 없음")
    code = cur.get("weather_code")
    now = {"temp": temp, "feels": _num(cur.get("apparent_temperature")), "code": int(code) if code is not None else None,
           "text": wmo_text(code), "precip_mm": _num(cur.get("precipitation")), "wind_kmh": _num(cur.get("wind_speed_10m"))}
    daily = (forecast or {}).get("daily") or {}
    out = {"now": now, "today": _day(daily, 0), "tomorrow": _day(daily, 1), "air": None}
    acur = (air or {}).get("current") or {}
    pm10, pm25 = _num(acur.get("pm10")), _num(acur.get("pm2_5"))
    grade = air_grade(pm10, pm25)
    if grade:
        out["air"] = {"pm10": pm10, "pm25": pm25, "grade": grade}
    return out


def _coord(name: str, default: float) -> float:
    """좌표는 소수 둘째 자리까지만 쓴다 (도시 단위)."""
    try:
        return round(float(os.getenv(name, "") or default), 2)
    except ValueError:
        return default


class WeatherService:
    """날씨 공급자. main.Store 가 하나 갖고 백그라운드 갱신·아이 질문 때 fetch()를 부른다."""

    def __init__(self, provider: Optional[str] = None, place: Optional[str] = None,
                 lat: Optional[float] = None, lon: Optional[float] = None, timeout_sec: float = TIMEOUT_SEC):
        p = (provider or os.getenv("WEATHER_PROVIDER", "open-meteo") or "open-meteo").strip().lower()
        self.provider = p if p in PROVIDERS else "open-meteo"
        self.place = (place or os.getenv("WEATHER_PLACE", "안산") or "안산").strip()
        self.lat = round(lat, 2) if lat is not None else _coord("WEATHER_LAT", 37.30)
        self.lon = round(lon, 2) if lon is not None else _coord("WEATHER_LON", 126.84)
        self.timeout_sec = timeout_sec
        self.mock_data: dict = copy.deepcopy(MOCK_DATA)   # mock 공급자가 돌려줄 값 (테스트에서 바꾼다)
        self.mock_error: Optional[str] = None             # mock 공급자를 실패시키려면 문구를 넣는다
        self.calls = 0

    @property
    def enabled(self) -> bool:
        return self.provider != "off"

    async def fetch(self) -> dict:
        """{now, today, tomorrow, air}. 실패하면 예외."""
        self.calls += 1
        if self.provider == "off":
            raise RuntimeError("날씨 공급자 off")
        if self.provider == "mock":
            if self.mock_error:
                raise RuntimeError(self.mock_error)
            return copy.deepcopy(self.mock_data)
        return await self._fetch_open_meteo()

    async def _fetch_open_meteo(self) -> dict:
        import httpx

        common = {"latitude": f"{self.lat:.2f}", "longitude": f"{self.lon:.2f}", "timezone": "Asia/Seoul"}
        fparams = dict(common, current="temperature_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m",
                       daily="weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max", forecast_days="2")
        aparams = dict(common, current="pm10,pm2_5")
        timeout = httpx.Timeout(self.timeout_sec, connect=min(3.0, self.timeout_sec))
        async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": "temiquest-poc"}) as client:
            fr, ar = await asyncio.gather(client.get(FORECAST_URL, params=fparams), client.get(AIR_URL, params=aparams),
                                          return_exceptions=True)
        if isinstance(fr, BaseException):
            raise RuntimeError(f"forecast: {type(fr).__name__}: {fr}")
        fr.raise_for_status()
        air = None
        if isinstance(ar, BaseException):
            logger.warning("미세먼지 가져오기 실패(날씨는 씀): %s", ar)
        elif ar.status_code == 200:
            try:
                air = ar.json()
            except ValueError:
                air = None
        else:
            logger.warning("미세먼지 HTTP %s (날씨는 씀)", ar.status_code)
        return parse_open_meteo(fr.json(), air)


def make_weather(provider: Optional[str] = None) -> WeatherService:
    return WeatherService(provider=provider)
