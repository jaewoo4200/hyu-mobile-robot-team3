"""공기청정기 스마트플러그 (SPEC 20.6) — 서버 안에서만 부르는 플러그 하나(공기청정기)의 켜기·끄기·상태·소비 전력.

- 공급자: env PLUG_PROVIDER = off(기본 — 아무것도 보내지 않는다) | mock(메모리 안의 가짜 플러그, 테스트·시뮬레이터) | tapo(Tapo P110M).
- tapo 설정: PLUG_PURIFIER_IP(공유기 DHCP 예약 주소), TAPO_USERNAME(플러그를 등록한 TP-Link 계정 이메일)·TAPO_PASSWORD,
  PLUG_TIMEOUT_SEC(기본 5), PURIFIER_MIN_W(기본 3 — 켠 뒤 이보다 적게 쓰면 공기청정기가 대기 상태일 수 있다).
  계정 값은 poc/.env 에만 둔다. 이 모듈은 계정 값을 상태·로그·예외·repr·/api/health 에 내보내지 않는다(오류 글에서도 지운다).
- `tapo` 패키지(tapo==0.13.0, SPEC 20.9)는 provider 가 tapo 일 때 처음 부를 때만 import 한다 — 없어도 서버는 뜬다.
- set_on(bool)·get_state()·read_power() 는 비동기, PLUG_TIMEOUT_SEC 시간 제한, 한 번에 하나(asyncio.Lock). 예외를 내지 않고
  {"ok": True, "on": bool, ...} 또는 {"ok": False, "error": 글, "error_kind": auth|session|unreachable|other} 를 돌려준다.
- 계정 오류(auth)가 한 번 나면 이 프로세스에서는 다시 보내지 않는다(TPAP 는 비밀번호가 여러 번 틀리면 플러그가 로그인을 잠근다).
  세션 만료(session)는 세션을 새로 열고 한 번만 다시 한다. 연결 오류·시간 초과는 unreachable.
reducer(state.py)는 순수 함수라 여기를 직접 부르지 않는다 — main.Store 가 부르고 결과를 내부 cmd svc_plug_result 로 넘긴다.

신호 플러그 모드 (SPEC 20.13, PLUG_SIGNAL_IP 가 있을 때만 — 비우면 위와 똑같다):
- 1번(METER, PLUG_PURIFIER_IP): 공기청정기를 꽂은 플러그. 늘 켜 두고 소비 전력만 읽는다 — 서버는 끄지 않는다(keep_on 만).
- 2번(SIGNAL, PLUG_SIGNAL_IP): 아무것도 꽂지 않은 플러그. 스마트싱스 루틴("2번 켜짐 → 공기청정기 켜기", "2번 꺼짐 → 끄기")이 따라온다.
- 두 플러그는 같은 Tapo 계정 → 계정 오류 막힘(auth_blocked)·잠금(asyncio.Lock)·ApiClient 를 같이 쓴다. 세션(장치)만 플러그마다.
- PURIFIER_CONFIRM_SEC(기본 20): 2번을 켜고 끈 뒤 1번 전력을 읽기까지(루틴 + 팬이 도는 시간). main 이 쓴다.
- PURIFIER_BOOT_SEC(기본 30, 0~45, SPEC 20.14): 1번을 다시 켠 뒤 2번을 켜기까지(공기청정기 부팅 + 스마트싱스 재연결). main 이 쓴다.
- 2번 주소가 1번과 같으면 설정 오류(SAME_IP_ERROR) — 2번을 끄는 것이 공기청정기 전원을 끄는 것이 되므로 아무것도 보내지 않는다(20.14).
- mock 1번은 신호 모드에서 처음부터 켜져 있다(현장처럼 늘 켜 둔다, 20.14).
"""
from __future__ import annotations

import asyncio
import logging
import math
import os
import re
from typing import Any, Awaitable, Callable, Optional

logger = logging.getLogger("temiquest.plug")

PROVIDERS = ("off", "mock", "tapo")
MOCK_FAILS = ("none", "unreachable", "auth")
METER = "meter"                 # 1번: 공기청정기를 꽂은 플러그 (보통 모드에서는 이것 하나로 켜고 끈다)
SIGNAL = "signal"               # 2번: 신호 플러그 (SPEC 20.13, 신호 모드에서만)
TARGETS = (METER, SIGNAL)
SIGNAL_MODE = "signal"          # 상태 purifier.mode 값 (신호 모드일 때만 있는 키)
CONFIRM_SEC = 20.0              # 신호 모드: 2번을 켜고 끈 뒤 1번 전력을 읽기까지 (스마트싱스 루틴 + 팬이 도는 시간)
CONFIRM_SEC_MAX = 300.0
BOOT_SEC = 30.0                 # 신호 모드: 1번을 다시 켠 뒤 2번을 켜기까지 (공기청정기 부팅 + 스마트싱스 재연결 — Claude 제안, 실기기 미측정)
BOOT_SEC_MAX = 45.0             # 켜기 요청 기다림(reducer PENDING_STALE_SEC 60초)이 풀리기 전에 끝나게
MOCK_ROUTINES = ("ok", "broken")  # mock 스마트싱스 루틴: ok = 2번을 따라 공기청정기가 켜지고 꺼진다, broken = 따라오지 않는다
TIMEOUT_SEC = 5.0               # 요청 하나(세션 열기 포함)의 시간 제한 (SPEC 20.6)
MIN_W = 3.0                     # 켠 뒤 소비 전력이 이보다 작으면 공기청정기가 대기 상태일 수 있다
POWER_CHECK_SEC = 5.0           # 켠 뒤 이만큼 지나 소비 전력을 읽는다
POLL_SEC = 60.0                 # 실제 상태 맞추기 간격 (플러그 버튼·Tapo 앱으로 바꿨을 수 있다)
MOCK_POWER_W = 30.0             # mock 공기청정기가 켜져 있을 때 쓰는 전력
MOCK_POWER_MAX_W = 4000.0
ERROR_TEXT_MAX = 160
CONFIG_ERROR = "설정 안 됨: PLUG_PURIFIER_IP·TAPO_USERNAME·TAPO_PASSWORD 를 .env 에 채우고 서버를 다시 켜 주세요"
SAME_IP_ERROR = ("설정 오류: PLUG_SIGNAL_IP(2번)가 PLUG_PURIFIER_IP(1번)와 같아요 — 2번(신호) 플러그 주소를 따로 적고 "
                 "서버를 다시 켜 주세요")
AUTH_ERROR = ("Tapo 계정 확인 필요 — Tapo 앱 「나 → 서드파티 서비스 → 서드파티 호환성」을 확인하고 서버를 다시 켜 주세요")
UNREACHABLE_ERROR = "공기청정기 플러그 응답 없음"
OTHER_ERROR = "공기청정기 플러그 오류"
# 오류 갈래를 정하는 낱말 (tapo 0.13.0 의 예외는 일반 Exception 이라 글로 나눈다, SPEC 20.6·20.9).
# tapo 0.13.0 은 계정 오류와 세션 만료를 모두 같은 겉 이름 Unauthorized 로 싼다:
#   Tapo(Unauthorized { kind: "SESSION_TIMEOUT", description: "Session has expired. Re-authentication is required." })
#   Tapo(Unauthorized { kind: "HASH_MISMATCH", description: "..." })
# 그래서 kind 값을 먼저 읽는다. kind 가 없으면 낱말로: 뚜렷한 계정 낱말 > 세션 낱말 > 겉 이름 Unauthorized(계정) 순 —
# 애매하면 다시 보내지 않는 쪽(계정)이 플러그 잠김을 막는다.
KIND_RE = re.compile(r'kind:\s*"([A-Z_]+)"')
AUTH_KINDS = ("HASH_MISMATCH", "TPAP_HASH_MISMATCH", "TPAP_CREDENTIALS", "TPAP_AUTH_ATTEMPTS_LIMIT", "FORBIDDEN", "LOGIN")
SESSION_KINDS = ("SESSION_TIMEOUT", "SESSION_EXPIRED", "TPAP_SESSION_INVALID")
AUTH_WORDS = ("HASH_MISMATCH", "TPAP_CREDENTIALS", "TPAP_AUTH_ATTEMPTS_LIMIT", "FORBIDDEN", "LOGIN",
              "InvalidCredentials", "HashMismatch", "AuthAttemptsLimit", "Forbidden")
SESSION_WORDS = SESSION_KINDS + ("SessionTimeout", "SessionExpired", "SessionInvalid")
AUTH_WRAPPER_WORD = "Unauthorized"   # kind 도 세션 낱말도 없이 겉 이름만 있으면 계정 오류로 본다
UNREACHABLE_WORDS = ("ConnectError", "Connect,", "Connection refused", "ConnectionRefused", "connection", "timed out", "Timeout",
                     "TimedOut", "unreachable", "Unreachable", "No route", "os error", "dns error", "HostUnreachable")
ERROR_TEXT = {"auth": AUTH_ERROR, "unreachable": UNREACHABLE_ERROR, "session": OTHER_ERROR, "other": OTHER_ERROR}


def _env_float(name: str, default: float, lo: float, hi: float) -> float:
    try:
        v = float(os.getenv(name, "") or default)
    except ValueError:
        return default
    return v if math.isfinite(v) and lo <= v <= hi else default


def classify_error(message: str) -> tuple[str, Optional[str]]:
    """예외 글 → (error_kind, 찾은 낱말). 라이브러리의 kind 값이 있으면 그것으로(세션 만료가 Unauthorized 로 싸여 와도 session),
    없으면 낱말로 auth > session > auth(겉 이름 Unauthorized) > unreachable > other."""
    text = message or ""
    m = KIND_RE.search(text)
    if m and m.group(1) in SESSION_KINDS:
        return "session", m.group(1)
    if m and m.group(1) in AUTH_KINDS:
        return "auth", m.group(1)
    for kind, words in (("auth", AUTH_WORDS), ("session", SESSION_WORDS), ("auth", (AUTH_WRAPPER_WORD,)),
                        ("unreachable", UNREACHABLE_WORDS)):
        hit = next((w for w in words if w in text), None)
        if hit:
            return kind, hit
    return "other", None


def _tapo_client(username: str, password: str, timeout_sec: float) -> Any:
    """tapo.ApiClient (지연 임포트, SPEC 20.9). 없으면 ImportError."""
    from tapo import ApiClient

    return ApiClient(username, password, timeout_s=max(1, int(math.ceil(timeout_sec))))


class PlugService:
    """공기청정기 플러그 (보통: 하나, 신호 모드: 1번·2번 둘). main.Store 가 하나 갖는다. 계정 값은 밖으로 내보내지 않는다(repr 포함)."""

    def __init__(self, provider: Optional[str] = None, ip: Optional[str] = None, username: Optional[str] = None,
                 password: Optional[str] = None, timeout_sec: Optional[float] = None, min_w: Optional[float] = None,
                 client_factory: Optional[Callable[[str, str, float], Any]] = None, signal_ip: Optional[str] = None,
                 confirm_sec: Optional[float] = None, boot_sec: Optional[float] = None):
        p = (provider or os.getenv("PLUG_PROVIDER", "off") or "off").strip().lower()
        self.provider = p if p in PROVIDERS else "off"
        meter_ip = (ip if ip is not None else os.getenv("PLUG_PURIFIER_IP", "")).strip()
        sig_ip = (signal_ip if signal_ip is not None else os.getenv("PLUG_SIGNAL_IP", "")).strip()
        self.__ips = {METER: meter_ip, SIGNAL: sig_ip}
        self.__username = username if username is not None else os.getenv("TAPO_USERNAME", "")
        self.__password = password if password is not None else os.getenv("TAPO_PASSWORD", "")
        self.timeout_sec = timeout_sec if timeout_sec is not None else _env_float("PLUG_TIMEOUT_SEC", TIMEOUT_SEC, 1.0, 60.0)
        self.min_w = min_w if min_w is not None else _env_float("PURIFIER_MIN_W", MIN_W, 0.0, 500.0)
        self.confirm_sec = confirm_sec if confirm_sec is not None \
            else _env_float("PURIFIER_CONFIRM_SEC", CONFIRM_SEC, 0.0, CONFIRM_SEC_MAX)
        self.boot_sec = boot_sec if boot_sec is not None else _env_float("PURIFIER_BOOT_SEC", BOOT_SEC, 0.0, BOOT_SEC_MAX)
        self._client_factory = client_factory or _tapo_client
        self._client: Any = None
        self._devices: dict[str, Any] = {}   # 플러그마다 연 세션 (같은 계정·같은 ApiClient)
        self._lock = asyncio.Lock()
        self.auth_blocked = False        # 계정 오류가 한 번 났다 → 이 프로세스에서는 두 플러그 모두 다시 보내지 않는다
        self.calls = 0                   # 실제로 플러그(또는 mock)에 보낸 요청 수
        self.mock_on = self.signal_mode  # mock 1번(보통 모드에서는 하나뿐인 플러그) 켜짐 — 신호 모드의 1번은 늘 켜 두므로 켜진 채 시작
        self.mock_power_w = MOCK_POWER_W
        self.mock_fail = "none"
        self.mock_signal_on = False      # mock 2번 켜짐 (신호 모드)
        self.mock_purifier_on = False    # mock 공기청정기가 도는가 (신호 모드 — 루틴이 2번을 따라 바꾼다)
        self.mock_routine = "ok"
        self.mock_switches: list[tuple[str, bool]] = []   # mock 에 보낸 켜기·끄기 (플러그, 켜기?) — 시험이 본다
        if self._same_ips:
            logger.warning("공기청정기 플러그 설정 오류: 2번(PLUG_SIGNAL_IP) 주소가 1번과 같아요 — 아무 플러그에도 보내지 않아요")

    def __repr__(self) -> str:
        return f"PlugService(provider={self.provider!r}, configured={self.configured}, auth_blocked={self.auth_blocked})"

    # ---- 설정·공개 정보 ----
    @property
    def _same_ips(self) -> bool:
        """2번 주소가 1번과 같은가 (.env 복사 실수 — 앞뒤 공백·대소문자는 같은 주소로 본다). 같으면 2번을 끄는 것이 공기청정기
        전원(1번)을 끄는 것이 되어 20.13 의 "1번은 끄지 않는다"가 깨진다 → 설정 오류 (20.14)."""
        sig = self.__ips[SIGNAL].lower()
        return bool(sig) and sig == self.__ips[METER].lower()

    @property
    def configured(self) -> bool:
        if self.provider in ("mock", "tapo") and self._same_ips:
            return False
        if self.provider == "tapo":
            return bool(self.__ips[METER] and self.__username and self.__password)
        return self.provider == "mock"

    @property
    def signal_mode(self) -> bool:
        """신호 플러그 모드인가 (SPEC 20.13): PLUG_SIGNAL_IP 가 있고 공급자가 mock·tapo."""
        return bool(self.__ips[SIGNAL]) and self.provider in ("mock", "tapo")

    @property
    def switch_target(self) -> str:
        """공기청정기를 켜고 끌 때 바꾸는 플러그: 신호 모드면 2번, 아니면 1번(하나뿐인 플러그)."""
        return SIGNAL if self.signal_mode else METER

    @property
    def usable(self) -> bool:
        """지금 플러그에 보낼 수 있는가: 공급자가 켜져 있고 설정됐고 계정 오류로 막히지 않았다."""
        return self.provider != "off" and self.configured and not self.auth_blocked

    def config_error(self) -> Optional[str]:
        if self.provider in ("mock", "tapo") and self._same_ips:
            return SAME_IP_ERROR
        return CONFIG_ERROR if self.provider == "tapo" and not self.configured else None

    def state_fields(self) -> dict:
        """상태 room_air.purifier 에 넣는 처음 값 (계정 값·주소 없음). 신호 모드면 그 키들(20.13)도 — 아니면 예전과 똑같다."""
        err = self.config_error()
        base = {"provider": self.provider, "error": err, "error_kind": "config" if err else None,
                "mock": self.mock_info() if self.provider == "mock" else None}
        if not self.signal_mode:
            return base
        return {**base, "mode": SIGNAL_MODE, "running": None, "confirm": None, "meter_error": None, "meter_off_fixed_at": None}

    def public_info(self) -> dict:
        """/api/health 용 (계정 값·주소 없음)."""
        info = {"provider": self.provider, "configured": self.configured, "auth_blocked": self.auth_blocked}
        return {**info, "mode": SIGNAL_MODE} if self.signal_mode else info

    def mock_info(self) -> dict:
        info = {"fail": self.mock_fail, "power_w": self.mock_power_w}
        return {**info, "routine": self.mock_routine} if self.signal_mode else info

    def set_mock(self, fail: Optional[str] = None, power_w: Optional[float] = None, routine: Optional[str] = None) -> dict:
        """시뮬레이터의 mock 실패·대기(0 W) 토글 (SPEC 20.6), 시험용 루틴 고장(20.13). mock 에서 fail 을 none 으로 돌리면
        계정 오류 막힘도 풀린다(시험용)."""
        if self.provider != "mock":
            raise ValueError("mock 플러그가 아니에요 (PLUG_PROVIDER=mock 일 때만)")
        if routine is not None and routine not in MOCK_ROUTINES:
            raise ValueError(f"routine 은 {'|'.join(MOCK_ROUTINES)} 중 하나")
        if fail is not None:
            self.mock_fail = fail
            if fail != "auth":
                self.auth_blocked = False
        if power_w is not None:
            self.mock_power_w = float(power_w)
        if routine is not None:
            self.mock_routine = routine
        return self.mock_info()

    # ---- 플러그 요청 (target: METER 1번 · SIGNAL 2번, 기본 1번 = 보통 모드의 하나뿐인 플러그) ----
    async def set_on(self, on: bool, target: str = METER) -> dict:
        """지금 상태를 먼저 읽고 다를 때만 켜고 끈다. 성공하면 {"ok": True, "on": on}."""
        return await self._run(target, lambda dev: self._set(dev, bool(on)), lambda: self._mock_set(target, bool(on)))

    async def get_state(self, target: str = METER) -> dict:
        """실제 켜짐/꺼짐 {"ok": True, "on": bool}."""
        return await self._run(target, self._state, lambda: self._mock_state(target))

    async def read_power(self, target: str = METER) -> dict:
        """지금 소비 전력 {"ok": True, "power_w": float}."""
        return await self._run(target, self._power, lambda: self._mock_power(target))

    async def keep_on(self, target: str = METER) -> dict:
        """꺼져 있으면 켠다 — 끄지는 않는다 (신호 모드의 1번 = 공기청정기 전원, 20.13).
        {"ok": True, "on": True, "fixed": 꺼져 있어서 지금 켰는가}."""
        res = await self._run(target, self._ensure_on, lambda: self._mock_ensure_on(target))
        if res.get("fixed"):
            logger.warning("공기청정기 전원 플러그(1번)가 꺼져 있어서 켰어요 — 공기청정기는 전원이 돌아와도 저절로 켜지지 않아요")
        return res

    async def _run(self, target: str, op: Callable[[Any], Awaitable[dict]], mock_op: Callable[[], dict]) -> dict:
        if target not in TARGETS:
            raise ValueError(f"target 은 {'|'.join(TARGETS)} 중 하나")
        if self.provider == "off":
            return {"ok": False, "error": "공기청정기 플러그가 꺼져 있어요 (PLUG_PROVIDER=off)", "error_kind": "config"}
        if not self.configured or (target == SIGNAL and not self.signal_mode):
            return {"ok": False, "error": self.config_error() or CONFIG_ERROR, "error_kind": "config"}
        if self.auth_blocked:
            return self._fail("auth", "blocked")
        async with self._lock:
            if self.auth_blocked:             # 기다리는 사이 앞 요청이 계정 오류를 냈다
                return self._fail("auth", "blocked")
            if self.provider == "mock":
                return mock_op()
            return await self._run_tapo(target, op)

    def _drop_device(self, target: str) -> None:
        self._devices = {k: v for k, v in self._devices.items() if k != target}

    async def _run_tapo(self, target: str, op: Callable[[Any], Awaitable[dict]]) -> dict:
        for attempt in (1, 2):
            try:
                return await asyncio.wait_for(self._with_device(target, op), timeout=self.timeout_sec)
            except asyncio.TimeoutError:
                self._drop_device(target)
                return self._fail("unreachable", "timeout")
            except ImportError:
                logger.warning("tapo 패키지가 없어요 — pip install tapo==0.13.0")
                return {"ok": False, "error": "tapo 패키지가 없어요 (pip install tapo==0.13.0)", "error_kind": "other"}
            except Exception as e:  # tapo 는 일반 Exception(글)을 낸다 — 글로 갈래를 나눈다
                kind, word = classify_error(str(e))
                self._drop_device(target)
                if kind == "session" and attempt == 1:
                    logger.info("플러그 세션 만료(%s) — 새로 열고 한 번 다시", word)
                    continue
                logger.warning("플러그 요청 실패 [%s] %s", self._label(target, kind), self._scrub(f"{type(e).__name__}: {e}"))
                if kind == "auth":            # 같은 계정 — 두 플러그 모두 막고 세션을 버린다
                    self.auth_blocked = True
                    self._client = None
                    self._devices = {}
                return self._fail(kind, word)
        return self._fail("session", None)

    def _label(self, target: str, kind: str) -> str:
        """로그 머리: 보통 모드는 예전처럼 갈래만, 신호 모드는 어느 플러그인지도 (주소는 넣지 않는다)."""
        return f"{'1번' if target == METER else '2번'}·{kind}" if self.signal_mode else kind

    async def _with_device(self, target: str, op: Callable[[Any], Awaitable[dict]]) -> dict:
        dev = self._devices.get(target)
        if dev is None:
            if self._client is None:
                self._client = self._client_factory(self.__username, self.__password, self.timeout_sec)
            self.calls += 1
            dev = await self._client.p110(self.__ips[target])
            self._devices = {**self._devices, target: dev}
        return await op(dev)

    @staticmethod
    async def _device_on(dev: Any) -> bool:
        """켜짐 여부. 원시 JSON 의 device_on 만 본다 — 펌웨어마다 항목이 달라(1.2.2 는 charging_status 없음, 2026-12-18)
        tapo 0.13.0 의 엄격한 get_device_info() 가 읽다가 실패하기 때문. JSON 읽기가 없는 가짜 플러그는 예전 방식."""
        get_json = getattr(dev, "get_device_info_json", None)
        if callable(get_json):
            info = await get_json()
            return bool(info.get("device_on")) if isinstance(info, dict) else False
        info = await dev.get_device_info()
        return bool(info.device_on)

    async def _set(self, dev: Any, on: bool) -> dict:
        self.calls += 1
        if await self._device_on(dev) != on:
            self.calls += 1
            await (dev.on() if on else dev.off())
        return {"ok": True, "on": on}

    async def _state(self, dev: Any) -> dict:
        self.calls += 1
        return {"ok": True, "on": await self._device_on(dev)}

    async def _power(self, dev: Any) -> dict:
        self.calls += 1
        res = await dev.get_current_power()
        return {"ok": True, "power_w": float(res.current_power)}

    async def _ensure_on(self, dev: Any) -> dict:
        self.calls += 1
        if await self._device_on(dev):
            return {"ok": True, "on": True, "fixed": False}
        self.calls += 1
        await dev.on()
        return {"ok": True, "on": True, "fixed": True}

    # ---- mock (신호 모드: 1번 mock_on · 2번 mock_signal_on · 공기청정기 mock_purifier_on, 루틴 mock_routine) ----
    def _mock_fail(self) -> Optional[dict]:
        self.calls += 1
        if self.mock_fail == "unreachable":
            return self._fail("unreachable", "mock")
        if self.mock_fail == "auth":
            self.auth_blocked = True
            return self._fail("auth", "mock")
        return None

    def _mock_relay(self, target: str) -> bool:
        return self.mock_signal_on if target == SIGNAL else self.mock_on

    def _mock_switch(self, target: str, on: bool) -> None:
        """플러그 하나를 켜고 끈다. 2번: 루틴이 되면(1번 전원도 있으면) 공기청정기가 따라간다. 1번을 끄면 공기청정기 전원이 끊긴다 —
        다시 켜도 공기청정기는 저절로 켜지지 않는다 (무풍큐브, 20.13)."""
        self.mock_switches = [*self.mock_switches, (target, on)]
        if target == SIGNAL:
            self.mock_signal_on = on
            if self.mock_routine == "ok" and self.mock_on:
                self.mock_purifier_on = on
            return
        self.mock_on = on
        if not on:
            self.mock_purifier_on = False

    def _mock_set(self, target: str, on: bool) -> dict:
        """tapo 의 _set 처럼 지금과 다를 때만 바꾼다 — 스마트싱스 루틴은 2번이 '바뀔 때' 돈다(이미 켜진 2번을 또 켜도 따라오지 않는다)."""
        failed = self._mock_fail()
        if failed:
            return failed
        if self._mock_relay(target) != on:
            self._mock_switch(target, on)
        return {"ok": True, "on": on}

    def _mock_ensure_on(self, target: str) -> dict:
        failed = self._mock_fail()
        if failed:
            return failed
        if self._mock_relay(target):
            return {"ok": True, "on": True, "fixed": False}
        self._mock_switch(target, True)
        return {"ok": True, "on": True, "fixed": True}

    def _mock_state(self, target: str) -> dict:
        return self._mock_fail() or {"ok": True, "on": self._mock_relay(target)}

    def _mock_running(self) -> bool:
        """mock 공기청정기가 전기를 쓰는가: 보통 모드는 플러그가 켜졌으면, 신호 모드는 1번이 켜졌고 공기청정기가 돌면."""
        return self.mock_on and (self.mock_purifier_on if self.signal_mode else True)

    def _mock_power(self, target: str) -> dict:
        w = self.mock_power_w if target == METER and self._mock_running() else 0.0   # 2번에는 아무것도 꽂지 않았다
        return self._mock_fail() or {"ok": True, "power_w": w}

    # ---- 오류 글 ----
    def _fail(self, kind: str, word: Optional[str]) -> dict:
        text = ERROR_TEXT.get(kind, OTHER_ERROR) + (f" ({word})" if word and kind != "auth" else "")
        if kind == "auth" and word and word not in ("blocked", "mock"):
            text = f"{AUTH_ERROR} ({word})"
        return {"ok": False, "error": text[:ERROR_TEXT_MAX], "error_kind": kind}

    def _scrub(self, text: str) -> str:
        """서버 로그에 남기는 예외 글에서 계정 값을 지운다."""
        out = text or ""
        for secret in (self.__password, self.__username):
            if secret:
                out = out.replace(secret, "***")
        return out[:300]


def make_plug(provider: Optional[str] = None) -> PlugService:
    return PlugService(provider=provider)
