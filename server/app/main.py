"""FastAPI 앱 — 정적 파일, REST, WebSocket, 오케스트레이터(LLM·바깥 서비스 2단계), 1초 tick, 날씨 30분 갱신, Firebase 미러,
진단 기록 파일(SPEC 16.8), 공기청정기 플러그(SPEC 20.6: 켜고 끄기·켠 뒤 소비 전력·60초 상태 맞추기)."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable, Optional

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import drive as drive_mod
from . import lan, person_cam
from . import plug as plug_mod
from .clock import Clock, default_clock
from .eventlog import ENV_CMD, EnvThinner, EventLog, clean_client_log, env_log_key, redact, redact_robot
from .firebase_sync import FirebaseMirror
from .game import hand_action
from .llm import MockLLM, make_llm
from .plug import PlugService, make_plug
from .seed import LOCATIONS, SCENARIOS, build_state, carry_over
from .state import PRIVATE_KEY, ApplyResult, apply
from .vision import recognize
from .weather import REFRESH_SEC as WEATHER_REFRESH_SEC
from .weather import WeatherService, make_weather

SERVER_DIR = Path(__file__).resolve().parent.parent
POC_DIR = SERVER_DIR.parent
WEB_DIR = POC_DIR / "web"
load_dotenv(POC_DIR / ".env")  # 없으면 무시. .env.example만 저장소에 있다.
logger = logging.getLogger("temiquest")

ROLES = ("temi", "parent", "sim", "caller")  # 외부 클라이언트가 쓸 수 있는 역할. llm/system은 서버 내부 전용.
INTERNAL_ROLES = ("llm", "system")
# WebSocket 듣기 전용 역할 (SPEC 21.3): 가위바위보 서보 손(Pi rps_hand.py). ROLES 에 넣지 않는다 — REST /api/cmd 의 role 로 쓸 수 없고,
# 이 연결로 온 cmd 는 처리하지 않는다
HAND_ROLE = "hand"
HAND_CMD_ERROR = "손 장치는 명령을 보낼 수 없어요"
CLOCK_KEYS = ("now", "now_iso", "day")
MIRROR_MIN_INTERVAL_SEC = 1.0
CAMERA_FRAME_MAX_AGE_SEC = 5.0     # latest.jpg 는 이보다 오래된 프레임을 주지 않는다 (SPEC 10.7)
AUTO_COVER_INTERVAL_SEC = 2.5      # 표지 단계에서 서버 쪽 자동 인식 간격
CAMERA_FRAME_MAX_BYTES = 3_000_000
CAMERA_STREAM_WAIT_SEC = 5.0       # 스트림: 새 프레임을 이만큼 기다리고, 없으면 연결이 살아 있는지 다시 본다
CAMERA_STREAM_BOXES_FRESH_SEC = 1.5  # 스트림에 사람 인식 상자를 그리는 것은 마지막 인식이 이보다 새로울 때만
CAMERA_LAG_MAX_SEC = 60.0          # 이보다 큰 X-Captured-At 차이는 시계가 어긋난 것으로 보고 버린다


def _without_clock(state: dict) -> dict:
    """변경 비교용: 매초 바뀌는 시각 필드를 뺀 얕은 복사본."""
    return {k: v for k, v in state.items() if k not in CLOCK_KEYS}


def check_external_cmd(role: str, name: str) -> None:
    """REST·WS로 들어온 cmd가 외부 역할·외부 cmd인지 확인한다 (SPEC 5절 목록 밖 내부 cmd 차단)."""
    if role not in ROLES:
        raise ValueError(f"role은 {'|'.join(ROLES)} 중 하나여야 해요")
    if name.startswith(("llm_", "svc_")) or name in ("tick",):
        raise ValueError(f"{name}은(는) 서버 내부 전용 cmd예요")


class CmdBody(BaseModel):
    role: str = "temi"
    name: str
    payload: dict[str, Any] = Field(default_factory=dict)


class CoverBody(BaseModel):
    image_base64: str


class Store:
    """서버의 유일한 진실. apply()로만 상태를 바꾸고, 바뀌면 모든 클라이언트에 브로드캐스트한다."""

    def __init__(self, llm: Optional[MockLLM] = None, clock: Optional[Clock] = None, scenario: str = "normal",
                 mirror: Optional[FirebaseMirror] = None, weather: Optional[WeatherService] = None,
                 eventlog: Optional[EventLog] = None, person: Optional[person_cam.PersonDetector] = None,
                 plug: Optional[PlugService] = None):
        self.clock = clock or default_clock
        self.llm = llm or make_llm()
        self.weather = weather or make_weather()
        self.mirror = mirror
        self.eventlog = eventlog or EventLog()      # 진단 기록 파일 (SPEC 16.8, env EVENT_LOG=off 로 끔)
        self.env_thinner = EnvThinner()             # 방 공기 값(몇 초마다) 기록 줄 솎기 (SPEC 20.12)
        self.state: dict = build_state(scenario, self.clock.now())
        # 서버 안에만 두는 값(가위바위보 Temi 의 다음 손, SPEC 19.2). apply 전에 붙이고 뒤에 떼어 둔다 — self.state(방송·/api/state·
        # Firebase 미러)에는 없다
        self.private: dict = {}
        self.state["llm"].update(self.llm.meta())
        # 날씨 공급자는 Store 가 가진 것이 기준 (env 와 다를 수 있다, 테스트)
        self.state["weather"].update({"status": "loading" if self.weather.enabled else "off", "place": self.weather.place})
        # 공기청정기 플러그 (SPEC 20.6): 공급자·설정 오류는 Store 가 가진 서비스가 기준 (계정 값은 상태에 넣지 않는다)
        self.plug = plug if plug is not None else make_plug()
        self.state["room_air"]["purifier"].update(self.plug.state_fields())
        self.power_check_delay = plug_mod.POWER_CHECK_SEC   # 켠 뒤 소비 전력을 읽기까지 (테스트는 0)
        self.confirm_delay = self.plug.confirm_sec          # 신호 모드: 2번을 바꾼 뒤 1번 전력을 읽기까지 (SPEC 20.13, 테스트는 0)
        self._confirm_seq = 0                               # 마지막 확인 번호 — 그사이 다시 바꿨으면 앞 확인은 읽지 않는다
        self.boot_delay = self.plug.boot_sec                # 신호 모드: 1번을 다시 켠 뒤 2번을 켜기까지 (SPEC 20.14, 테스트는 0)
        self.mono_clock: Callable[[], float] = time.monotonic   # 부팅 기다림을 재는 시계 (테스트가 바꾼다)
        self._meter_powered_at: Optional[float] = None      # 서버가 1번을 마지막으로 다시 켠 때 (mono_clock)
        self._switch_lock = asyncio.Lock()                  # 켜고 끄기 한 번(1번 → 부팅 기다림 → 2번)을 한 줄로 — 엇갈리면 앞 명령이 이긴다
        self._weather_task: Optional[asyncio.Task] = None
        self.lock = asyncio.Lock()
        self.clients: dict[WebSocket, dict] = {}
        self.drive = drive_mod.DriveRelay(self)             # 부모 앱 방향 조작 — 한 명령마다 기록·방송하지 않는다 (SPEC 26.1)
        self._bg: set[asyncio.Task] = set()
        self._last_minute: str = self.state["now"]
        self._mirror_last: float = 0.0
        self._mirror_task: Optional[asyncio.Task] = None
        self._mirror_dirty = False
        self.camera_frame: Optional[bytes] = None   # 최근 카메라 프레임 (Pi 웹캠 등, POST /api/camera/frame)
        self.camera_frame_at: float = 0.0
        self.camera_capture_lag: Optional[float] = None   # 웹캠이 잡은 시각 → 서버가 받은 시각 (Pi X-Captured-At, 시계 차 포함)
        self._frame_seq = 0
        self._frame_cond = asyncio.Condition()            # 새 프레임이 오면 스트림을 깨운다
        self._last_auto_cover: float = 0.0
        # 카메라 사람 인식 (SPEC 17): 검출기(env CAMERA_PERSON=off 또는 OpenCV 없음이면 꺼짐), 있음/없음 판단, 마지막 결과
        self.person = person if person is not None else person_cam.make_detector()
        self.person_tracker = person_cam.PersonTracker()
        self.person_last: Optional[dict] = None
        self._person_frame: Optional[bytes] = None
        self._person_det: Optional[person_cam.Detection] = None
        self._person_seen_at: float = 0.0

    def cover_stage_open(self) -> bool:
        st = self.state
        q = next((x for x in st["quests"] if x["id"] == st.get("active_quest_id")), None)
        # 말로 고른 책을 읽는 중('다 읽었어' 전)에는 자동 표지 인식을 쉰다 (SPEC 4.4.3). 자동 프레임 12장을 다 썼으면 멈춘다 (4.4.4)
        return bool(st["phase"] == "quest_running" and q and q["type"] == "reading_quiz" and not st["quiz"].get("cover_verified")
                    and not st["quiz"].get("reading_book") and not st["quiz"].get("auto_done")
                    and st["overlay"] is None and not st["dialog"].get("thinking"))

    async def put_camera_frame(self, jpeg: bytes, captured_at: Optional[float] = None) -> bool:
        """프레임 보관 + 표지 단계면 2.5초 간격으로 자동 인식(book_cover auto). 자동 인식을 시작했으면 True."""
        self.camera_frame = jpeg
        self.camera_frame_at = time.time()
        lag = self.camera_frame_at - captured_at if captured_at else None
        self.camera_capture_lag = round(lag, 3) if lag is not None and -1.0 <= lag <= CAMERA_LAG_MAX_SEC else None
        async with self._frame_cond:
            self._frame_seq += 1
            self._frame_cond.notify_all()
        if not self.cover_stage_open() or time.time() - self._last_auto_cover < AUTO_COVER_INTERVAL_SEC:
            return False
        self._last_auto_cover = time.time()
        b64 = base64.b64encode(jpeg).decode("ascii")
        try:
            await self.dispatch("temi", "book_cover", {"image_base64": b64, "auto": True}, wait_llm=False)
        except ValueError:
            return False
        return True

    # ---- 명령 처리 ----
    async def dispatch(self, role: str, name: str, payload: Optional[dict] = None, *, wait_llm: bool = True) -> ApplyResult:
        """apply → 커밋/브로드캐스트 → LLM 요청이 있으면 await 후 후속 apply (2단계). 처리한 명령은 기록 파일에 한 줄 (SPEC 16.8)."""
        if name == "client_log":
            return self._client_log(role, payload)
        if name == drive_mod.CMD:
            return await self.drive.handle(role, payload)
        if name == drive_mod.SYNC_CMD:
            return self.drive.sync(role, payload)
        async with self.lock:
            now = self.clock.now()
            full = {**self.state, PRIVATE_KEY: self.private} if self.private else self.state
            try:
                result = apply(full, role, name, payload or {}, now)
            except ValueError as e:
                self._record(now, role, name, payload, None, error=str(e))
                raise
            except OverflowError as e:       # 아주 큰 정수 값 등 — 잘못된 요청으로 다룬다(HTTP 400, 기록 파일에도 남는다)
                self._record(now, role, name, payload, None, error=f"숫자가 너무 커요: {e}")
                raise ValueError(f"{name} 의 숫자가 너무 커요") from e
            private = result.state.pop(PRIVATE_KEY, None)
            # 시각 필드(now/now_iso/day)만 바뀐 tick은 변경으로 치지 않는다 → 매초 전체 스냅샷 방송 방지
            changed = _without_clock(result.state) != _without_clock(self.state)
            self.state = result.state
            self.private = private if isinstance(private, dict) else {}
        self._record(now, role, name, payload, result)
        drive_end = self.drive.before_broadcast(name, payload, result)     # 다른 이동·긴급 → 누르던 방향 조작을 먼저 멈춘다
        await self._broadcast(result, changed or name != "tick")
        await self.drive.after_broadcast(drive_end)
        if name == "tick":
            await self._broadcast_clock()
        followups = [self._run_llm(req) for req in result.llm_requests] + [self._run_svc(req) for req in result.svc_requests]
        for coro in followups:
            if wait_llm:
                follow = await coro
                # 후속 단계의 이벤트·로봇 동작도 호출자에게 합쳐서 돌려준다 (REST 응답·테스트용)
                result.events.extend(follow.events)
                result.robot_actions.extend(follow.robot_actions)
                result.state = follow.state
            else:
                t = asyncio.create_task(coro)
                self._bg.add(t)
                t.add_done_callback(self._bg.discard)
        return result

    # ---- 진단 기록 (SPEC 16.8) ----
    def _record(self, now, role: str, name: str, payload: Optional[dict], result: Optional[ApplyResult],
                error: Optional[str] = None) -> None:
        st = result.state if result is not None else self.state
        says = [e.get("text", "") for e in result.events if e.get("kind") == "say"] if result is not None else []
        # temi 연락처의 사람 이름은 기록에 남기지 않는다 (가린 복사본을 넘긴다 — 상태·방송은 그대로)
        robot = redact_robot(result.robot_actions) if result is not None else []
        skipped = None
        if name == ENV_CMD:      # 방 공기 값은 등급·판단이 그대로면 60초에 한 줄만 (SPEC 20.12)
            notified = result is not None and any(e.get("kind") == "notify" for e in result.events)   # 플러그 없을 때의 부모 알림
            acted = bool(says or robot or notified or (result is not None and result.svc_requests))
            skipped = self.env_thinner.keep(now, env_log_key(st, error), acted)
            if skipped is None:
                return
        self.eventlog.record(
            now, role, name, redact(name, payload), says=says, robot=robot,
            phase=st.get("phase"), overlay=st.get("overlay"), listening=(st.get("dialog") or {}).get("listening"), error=error,
            skipped=skipped)

    def _client_log(self, role: str, payload: Optional[dict]) -> ApplyResult:
        """화면이 보낸 진단 기록 (브리지 이벤트·로봇 명령 결과). 상태를 바꾸지 않고 방송도 하지 않는다 — 기록만."""
        entry = clean_client_log(role, payload)     # 잘못된 요청은 ValueError → HTTP 400
        self._record(self.clock.now(), role, "client_log", entry, None)
        return ApplyResult(self.state)

    # ---- 바깥 서비스 (SPEC 14.2 날씨) ----
    async def fetch_weather(self) -> dict:
        """{"data": {...}} 또는 {"error": "..."}. 이미 가져오는 중이면 그 결과를 같이 기다린다(요청을 겹치지 않는다)."""
        if self._weather_task is None or self._weather_task.done():
            self._weather_task = asyncio.create_task(self._fetch_weather_once())
        return await asyncio.shield(self._weather_task)

    async def _fetch_weather_once(self) -> dict:
        try:
            data = await asyncio.wait_for(self.weather.fetch(), timeout=self.weather.timeout_sec + 3)
            return {"data": data}
        except Exception as e:  # 네트워크·시간 초과·응답 모양 — 이전 값을 두고 status=error (reducer)
            logger.warning("날씨 가져오기 실패: %s: %s", type(e).__name__, e)
            return {"error": f"{type(e).__name__}: {str(e)[:120]}"}

    async def _run_svc(self, req: dict) -> ApplyResult:
        if req.get("fn") in ("plug", "plug_mock"):
            return await self._run_plug(req)
        if req.get("fn") == "weather":
            res = await self.fetch_weather()
        else:
            res = {"error": f"모르는 서비스: {req.get('fn')}"}
        return await self.dispatch("system", req["then"], {**res, "ctx": req.get("ctx", {})})

    # ---- 공기청정기 플러그 (SPEC 20.6) ----
    async def _run_plug(self, req: dict) -> ApplyResult:
        """reducer 가 낸 플러그 요청: {"fn": "plug", "ctx": {want: on|off, by}} 또는 {"fn": "plug_mock", "ctx": {fail, power_w}}.
        결과는 svc_plug_result 로 상태에 들어간다. 켜기에 성공하면 몇 초 뒤 소비 전력을 읽는다(백그라운드).
        신호 모드(SPEC 20.13)면 2번을 바꾸고, 켜고 끌 때마다 PURIFIER_CONFIRM_SEC 뒤 1번 전력으로 확인한다."""
        ctx = req.get("ctx") or {}
        if req.get("fn") == "plug_mock":
            res, want = await self._set_plug_mock(ctx), "state"
        else:
            want = ctx.get("want")
            res = await self._switch_purifier(want == "on")
        follow = await self.dispatch("system", req["then"], {**res, "want": want, "by": ctx.get("by")})
        if res.get("ok"):
            self._after_plug(want)
        return follow

    async def _set_plug_mock(self, ctx: dict) -> dict:
        try:
            self.plug.set_mock(ctx.get("fail"), ctx.get("power_w"), ctx.get("routine"))
        except ValueError as e:
            logger.warning("mock 플러그 설정 실패: %s", e)
        res = await self.plug.get_state(self.plug.switch_target)
        return {**res, "mock": self.plug.mock_info()} if self.plug.provider == "mock" else res

    async def _switch_purifier(self, on: bool) -> dict:
        """공기청정기 켜고 끄기. 보통 모드: 공기청정기 플러그(1번). 신호 모드: 2번만 — 켤 때는 1번(공기청정기 전원)이 꺼져 있으면
        먼저 켜고(meter_fixed) 공기청정기가 부팅할 때까지 기다린다(20.14). 1번을 끄는 일은 없다.
        켜고 끄기 한 번을 통째로 잠근다 — 켜는 사이(1번 확인·부팅 기다림) 온 끄기가 2번에 먼저 닿으면 앞 명령(켜기)이 이긴다(20.14)."""
        async with self._switch_lock:
            if not self.plug.signal_mode:
                return await self.plug.set_on(on)
            fixed = on and (await self._keep_meter_on()).get("fixed") is True
            if on:
                await self._wait_purifier_boot()
            res = await self.plug.set_on(on, plug_mod.SIGNAL)
            return {**res, "meter_fixed": True} if fixed else res

    async def _keep_meter_on(self) -> dict:
        """1번이 꺼져 있으면 켠다. 켰으면 그 시각을 적는다 — 곧이어 오는 켜기가 부팅을 기다린다(폴링이 켠 것이어도)."""
        kept = await self.plug.keep_on(plug_mod.METER)
        if kept.get("fixed") is True:
            self._meter_powered_at = self.mono_clock()
        return kept

    async def _wait_purifier_boot(self) -> None:
        """1번을 다시 켠 지 boot_delay 초가 안 됐으면 남은 만큼 기다린다 — 공기청정기가 켜지고 스마트싱스에 다시 붙기 전에
        2번을 바꾸면 루틴 명령을 놓치고 '루틴을 확인해 주세요'로 잘못 알린다 (20.14, 실제 부팅 시간은 미측정)."""
        if self._meter_powered_at is None:
            return
        left = self.boot_delay - (self.mono_clock() - self._meter_powered_at)
        if left > 0:
            logger.info("공기청정기 전원(1번)을 방금 다시 켜서 %.0f초 기다렸다가 2번을 켜요", left)
            await asyncio.sleep(left)

    def _after_plug(self, want: Optional[str]) -> None:
        """켜고 끄기 성공 뒤: 신호 모드는 켜고 끌 때마다 확인, 보통 모드는 켰을 때 소비 전력. mock 을 바꾼 뒤(state)는 신호 모드면 1번 전력."""
        if not self.plug.signal_mode:
            if want == "on":
                self._spawn(self.check_purifier_power())
            return
        if want in ("on", "off"):
            self._confirm_seq += 1
            self._spawn(self.confirm_purifier(want, self._confirm_seq))
        elif want == "state":
            self._spawn(self.poll_meter())

    async def check_purifier_power(self) -> None:
        """켠 뒤 power_check_delay 초 지나 소비 전력을 읽는다 — 버튼식 공기청정기는 전원이 들어와도 대기일 수 있다 (SPEC 20.6)."""
        try:
            await asyncio.sleep(self.power_check_delay)
            res = await self.plug.read_power()
            await self.dispatch("system", "svc_plug_result", {**res, "want": "power", "min_w": self.plug.min_w}, wait_llm=False)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("공기청정기 소비 전력 확인 실패")

    async def confirm_purifier(self, expect: str, seq: Optional[int] = None) -> None:
        """신호 모드(SPEC 20.13): 2번을 켜고(끄고) confirm_delay 초 뒤 1번 전력을 읽어 공기청정기가 정말 켜졌는지(꺼졌는지) 본다.
        그사이 다시 켜고 껐으면(seq 가 바뀜) 읽지 않는다 — 새 확인이 본다. 다시 켜 보지는 않는다."""
        try:
            await asyncio.sleep(self.confirm_delay)
            if seq is not None and seq != self._confirm_seq:
                return
            res = await self.plug.read_power(plug_mod.METER)
            if seq is not None and seq != self._confirm_seq:
                return
            await self.dispatch("system", "svc_plug_result",
                                {**res, "want": "confirm", "expect": expect, "min_w": self.plug.min_w}, wait_llm=False)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("공기청정기 켜짐 확인 실패")

    async def read_meter(self) -> dict:
        """신호 모드의 1번: 꺼져 있으면 켜고(폴링마다 한 번까지) 소비 전력을 읽는다. 켰으면 meter_fixed."""
        kept = await self._keep_meter_on()
        if not kept.get("ok"):
            return kept
        res = await self.plug.read_power(plug_mod.METER)
        return {**res, "meter_fixed": True} if kept.get("fixed") else res

    async def poll_meter(self, first_read: bool = False) -> None:
        """first_read: 이 폴링이 서버가 켜진 뒤 2번 상태를 처음 읽은 것 — 2번이 켜져 있는데 안 돌면 정전 뒤로 본다(20.14)."""
        if not (self.plug.signal_mode and self.plug.usable):
            return
        res = await self.read_meter()
        extra = {"first_read": True} if first_read else {}
        await self.dispatch("system", "svc_plug_result", {**res, **extra, "want": "meter", "min_w": self.plug.min_w},
                            wait_llm=False)

    async def plug_poll_once(self) -> bool:
        """실제 플러그 상태를 한 번 읽어 맞춘다(플러그 버튼·Tapo 앱으로 바꿨을 수 있다). 공급자 off·설정 안 됨·계정 오류면 읽지 않고 False.
        신호 모드(SPEC 20.13): 2번 켜짐/꺼짐(= 공기청정기에 시킨 것)과 1번 전력(정말 도는지, 꺼져 있으면 켬)."""
        if not self.plug.usable:
            return False
        first_read = self.state["room_air"]["purifier"].get("state") == "unknown"
        res = await self.plug.get_state(self.plug.switch_target)
        await self.dispatch("system", "svc_plug_result", {**res, "want": "state"}, wait_llm=False)
        await self.poll_meter(first_read=first_read)
        return True

    async def plug_loop(self) -> None:
        """서버 시작 직후 1번, 그 뒤 60초마다 플러그 상태를 맞춘다 (SPEC 20.6). 계정 오류가 나면 멈춘다."""
        if not self.plug.usable:
            return
        while True:
            try:
                if not await self.plug_poll_once():
                    return
                await asyncio.sleep(plug_mod.POLL_SEC)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("공기청정기 플러그 상태 맞추기 실패")
                await asyncio.sleep(plug_mod.POLL_SEC)

    def _spawn(self, coro) -> None:
        t = asyncio.create_task(coro)
        self._bg.add(t)
        t.add_done_callback(self._bg.discard)

    async def weather_loop(self) -> None:
        """서버 시작 직후 1번, 그 뒤 30분마다 날씨를 가져온다 (SPEC 14.2). 공급자가 off 면 돌지 않는다."""
        if not self.weather.enabled:
            return
        while True:
            try:
                res = await self.fetch_weather()
                await self.dispatch("system", "svc_weather_update", res, wait_llm=False)
                await asyncio.sleep(WEATHER_REFRESH_SEC)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("날씨 갱신 실패")
                await asyncio.sleep(60)

    async def person_loop(self) -> None:
        """카메라 사람 인식 (SPEC 17): 최신 웹캠 프레임에서 사람을 찾고, 있음/없음이 바뀌면 svc_camera_person 을 보낸다.
        검출기가 없거나 못 쓰면 돌지 않는다. 프레임이 끊기면(웹캠 멈춤) 일정 시간 뒤 '없음'."""
        det = self.person
        if det is None or not det.available:
            return
        while True:
            try:
                await asyncio.sleep(person_cam.DETECT_INTERVAL_SEC)
                change = await self.person_step(time.time())
                if change is not None:
                    d = self.person_last or {}
                    await self.dispatch("system", "svc_camera_person",
                                        {"present": change, "faces": d.get("faces", 0), "bodies": d.get("bodies", 0),
                                         "temi_connected": self.temi_connected()}, wait_llm=False)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("카메라 사람 인식 실패")
                await asyncio.sleep(5)

    async def person_step(self, now: float) -> Optional[bool]:
        """한 번 보기. 있음/없음이 바뀌었으면 새 값, 아니면 None. 같은 프레임은 다시 보지 않는다."""
        det = self.person
        if det is None or not det.available:
            return None
        frame, at = self.camera_frame, self.camera_frame_at
        if not frame or now - at > person_cam.FRAME_MAX_AGE_SEC:
            return self.person_tracker.stale(now)
        if at == self._person_seen_at:
            return None
        self._person_seen_at = at
        res = await asyncio.to_thread(det.detect, frame)
        if res is None:
            return None
        self._person_frame, self._person_det = frame, res
        self.person_last = dict(res.as_dict(), at=at)
        return self.person_tracker.feed(res.hit, now)

    async def wait_frame(self, after_seq: int, timeout: float) -> tuple[Optional[bytes], int]:
        """after_seq 다음 프레임(이미 있으면 바로). 시간 안에 없으면 (None, after_seq)."""
        async with self._frame_cond:
            if self._frame_seq == after_seq or self.camera_frame is None:
                try:
                    await asyncio.wait_for(self._frame_cond.wait(), timeout)
                except asyncio.TimeoutError:
                    return None, after_seq
            return self.camera_frame, self._frame_seq

    async def stream_frame(self, frame: bytes) -> bytes:
        """스트림에 낼 그림: 마지막 사람 인식이 새로우면 그 상자를 그린 그림, 아니면 받은 그대로."""
        det, last = self.person, self.person_last
        if not (det and det.available and last and self._person_det and self._person_det.boxes
                and time.time() - last["at"] <= CAMERA_STREAM_BOXES_FRESH_SEC):
            return frame
        drawn = await asyncio.to_thread(det.annotate, frame, self._person_det)
        return drawn or frame

    async def client_gone(self, info: dict) -> None:
        """WebSocket 이 끊긴 뒤: 조종하던 휴대폰이면 멈추고, 로봇 Temi 화면이 모두 떨어졌으면 robot.bridge 를 비운다 (SPEC 26.1)."""
        await self.drive.client_gone(info.get("drive_client"))
        if info.get("bridge") and not any(other.get("bridge") for other in self.clients.values()):
            await self.dispatch("system", "svc_bridge_gone", {}, wait_llm=False)

    def temi_connected(self) -> bool:
        """Temi 화면이 WebSocket 으로 붙어 있는가 — 안 붙어 있으면 로봇 동작이 전달되지 않는다 (SPEC 17.3). 손 장치(hand)는 세지 않는다."""
        return any(info.get("role") == "temi" for info in self.clients.values())

    def hand_connected(self) -> bool:
        """가위바위보 서보 손(Pi rps_hand.py)이 듣기 전용으로 붙어 있는가 (SPEC 21.3)."""
        return any(info.get("role") == HAND_ROLE for info in self.clients.values())

    def person_info(self) -> dict:
        det = self.person
        last = self.person_last
        return {"enabled": det is not None, "available": bool(det and det.available),
                "reason": "CAMERA_PERSON=off" if det is None else det.reason,
                "present": self.person_tracker.present, "streak": self.person_tracker.streak,
                "last": {k: v for k, v in (last or {}).items() if k != "at"} if last else None,
                "last_age": round(time.time() - last["at"], 2) if last else None,
                # 웹캠 프레임 자체 (사람 인식과 상관없이): 마지막으로 받은 뒤 지난 시간, 잡은 뒤 받기까지 걸린 시간
                "frame_age": round(time.time() - self.camera_frame_at, 2) if self.camera_frame else None,
                "capture_lag": self.camera_capture_lag}

    async def _run_llm(self, req: dict) -> ApplyResult:
        fn = getattr(self.llm, req["fn"])
        try:
            data = await fn(**req["args"])
        except Exception as e:  # 어댑터가 이미 mock으로 대체하지만 혹시 모를 예외
            logger.exception("LLM %s 실패", req["fn"])
            self.llm.status = "error"
            self.llm.last_error = f"{req['fn']}: {e}"
            data = {}
        return await self.dispatch("llm", req["then"], {"result": data, "meta": self.llm.meta(), "ctx": req.get("ctx", {})})

    async def reset(self, scenario: str) -> dict:
        if scenario not in SCENARIOS:
            scenario = "normal"
        async with self.lock:
            # 게임 중이었으면 서보 손도 내린다 (SPEC 21.2 — 리셋도 게임 끝)
            robot_actions = [hand_action(None)] if self.state.get("game") else []
            self.state = carry_over(self.state, build_state(scenario, self.clock.now()))   # 날씨·temi 연락처 목록·pi_power 는 이어 간다
            self.private = {}
            self.state["llm"].update(self.llm.meta())
            self.state["log"].append({"at": self.state["now"], "kind": "reset", "text": f"시나리오 초기화: {scenario}"})
        self._record(self.clock.now(), "sim", "reset", {"scenario": scenario}, None)
        await self._broadcast(ApplyResult(self.state, robot_actions=robot_actions), True)
        return self.state

    # ---- 브로드캐스트 ----
    async def _broadcast(self, result: ApplyResult, state_changed: bool) -> None:
        msgs: list[str] = []
        if state_changed:
            msgs.append(json.dumps({"type": "state", "state": result.state}, ensure_ascii=False))
        for ev in result.events:
            msgs.append(json.dumps({"type": "event", "event": ev}, ensure_ascii=False))
        for ra in result.robot_actions:
            msgs.append(json.dumps({"type": "robot", **ra}, ensure_ascii=False))
        if not msgs:
            return
        for ws, info in list(self.clients.items()):
            for m in msgs:
                try:
                    info["queue"].put_nowait(m)
                except Exception:
                    pass
        if state_changed and self.mirror is not None and self.mirror.enabled:
            await self._mirror_push()

    async def _broadcast_clock(self) -> None:
        """분이 바뀔 때만 가벼운 clock 메시지 (화면 시계용, 전체 state 아님)."""
        if self.state["now"] == self._last_minute:
            return
        self._last_minute = self.state["now"]
        m = json.dumps({"type": "clock", "now": self.state["now"], "now_iso": self.state.get("now_iso"), "day": self.state["day"]})
        for info in list(self.clients.values()):
            try:
                info["queue"].put_nowait(m)
            except Exception:
                pass

    async def _mirror_push(self) -> None:
        """RTDB 미러는 1초에 최대 1회. 그 사이 변경은 모아서 뒤따라 한 번 쓴다 (미검증 경로: firebase_admin 미설치)."""
        loop = asyncio.get_running_loop()
        elapsed = loop.time() - self._mirror_last
        if elapsed >= MIRROR_MIN_INTERVAL_SEC and self._mirror_task is None:
            self._mirror_last = loop.time()
            await self.mirror.push(self.state)
            return
        self._mirror_dirty = True
        if self._mirror_task is None:
            async def trailing():
                try:
                    await asyncio.sleep(max(0.0, MIRROR_MIN_INTERVAL_SEC - elapsed))
                    if self._mirror_dirty:
                        self._mirror_dirty = False
                        self._mirror_last = loop.time()
                        await self.mirror.push(self.state)
                finally:
                    self._mirror_task = None
            self._mirror_task = asyncio.create_task(trailing())

    def snapshot_message(self) -> str:
        return json.dumps({"type": "state", "state": self.state}, ensure_ascii=False)

    async def tick_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(1)
                # Temi 화면이 붙어 있는가 — 미뤄 둔 귀가 맞이를 Temi 가 받을 수 있을 때 시작한다 (state._arrival_tick)
                await self.dispatch("system", "tick", {"temi_connected": self.temi_connected()}, wait_llm=False)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("tick 실패")


# ---------------------------------------------------------------- 앱
def create_app(store: Optional[Store] = None, with_tick: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.store = store or Store(mirror=FirebaseMirror())
        tasks = [asyncio.create_task(app.state.store.tick_loop()), asyncio.create_task(app.state.store.weather_loop()),
                 asyncio.create_task(app.state.store.person_loop()),
                 asyncio.create_task(app.state.store.plug_loop())] if with_tick else []
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass

    app = FastAPI(title="하원 후 할 일 퀘스트 Temi · PoC 서버", lifespan=lifespan)

    def get_store(request: Request) -> Store:
        return request.app.state.store

    # ---- REST ----
    @app.get("/api/health")
    async def health(request: Request, store: Store = Depends(get_store)):
        # lan: 휴대폰(부모 앱)·Temi 가 열 주소 — 시뮬레이터가 보여 준다 (SPEC 16.7). 포트는 이 요청의 포트.
        return {"ok": True, "now": store.clock.now().strftime("%H:%M:%S"), "llm": store.llm.meta(), "weather": store.weather.provider,
                "firebase": bool(store.mirror and store.mirror.enabled), "clients": len(store.clients),
                "scenario": store.state.get("scenario"), "event_log": store.eventlog.enabled,
                "camera_person": "off" if store.person is None else ("on" if store.person.available else "unavailable"),
                "hand_connected": store.hand_connected(),
                "plug": store.plug.public_info(),        # 공급자·설정됨·계정 오류로 막힘 (계정 값·주소 없음, SPEC 20.6)
                "lan": lan.info(request.url.hostname, request.url.port, request.url.scheme)}

    @app.get("/api/state")
    async def get_state(store: Store = Depends(get_store)):
        return store.state

    @app.get("/api/locations")
    async def get_locations():
        return {"locations": LOCATIONS}

    @app.post("/api/cmd")
    async def post_cmd(body: CmdBody, store: Store = Depends(get_store)):
        try:
            check_external_cmd(body.role, body.name)
            result = await store.dispatch(body.role, body.name, body.payload)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return {"ok": True, "name": body.name, "events": result.events, "robot": result.robot_actions, "state": store.state}

    @app.post("/api/reset")
    async def post_reset(scenario: str = Query("normal"), store: Store = Depends(get_store)):
        state = await store.reset(scenario)
        return {"ok": True, "scenario": state["scenario"], "state": state}

    def check_token(x_device_token: Optional[str] = Header(default=None)) -> None:
        expected = os.getenv("DEVICE_SHARED_TOKEN", "change-this-token") or "change-this-token"
        if x_device_token != expected:
            raise HTTPException(status_code=401, detail="X-Device-Token이 맞지 않아요")

    # ups: Pi UPS 배터리 (SPEC 22.2, pi/ups_status.py) · env: 방 공기 센서 (SPEC 20.2, firmware/d1_door_env_panel)
    DEVICE_CMDS = {"rfid": "rfid", "door": "door", "impact": "impact", "person": "person_detected", "ups": "ups_reading",
                   "env": "env_reading"}
    # 센서 보드가 플러그 응답(최대 몇 초)을 기다리지 않게 — 공기청정기 켜고 끄기는 뒤에서 한다
    DEVICE_NO_WAIT = ("env",)

    def _door_as_installed(payload: dict) -> dict:
        """현관 리드 스위치가 거꾸로 붙어 있으면(닫힘을 열림으로 보고) 여기서 뒤집는다. env DOOR_ENTRANCE_INVERT=1 (2026-12-18 현장)."""
        inverted = (os.getenv("DOOR_ENTRANCE_INVERT") or "").strip() == "1"
        if not inverted or payload.get("door_id") != "entrance" or "open" not in payload:
            return payload
        return {**payload, "open": not bool(payload["open"]), "inverted": True}

    @app.post("/api/device/{kind}")
    async def post_device(kind: str, request: Request, store: Store = Depends(get_store), _: None = Depends(check_token)):
        if kind not in DEVICE_CMDS:
            raise HTTPException(status_code=404, detail=f"{'|'.join(DEVICE_CMDS)} 중 하나")
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="JSON 객체가 필요해요")
        if kind == "door":
            # 문 패널 보고 표시(서버가 막 켜진 뒤 첫 보고는 기준으로만)와 Temi 화면 연결(안 붙어 있으면 귀가 맞이를 미룸) — state.h_door
            payload = {**_door_as_installed(payload), "panel": True, "temi_connected": store.temi_connected()}
        try:
            result = await store.dispatch("sim", DEVICE_CMDS[kind], payload, wait_llm=kind not in DEVICE_NO_WAIT)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return {"ok": True, "events": result.events, "phase": store.state["phase"], "overlay": store.state["overlay"]}

    @app.post("/api/vision/book-cover")
    async def post_book_cover(body: CoverBody, store: Store = Depends(get_store)):
        res = await recognize(store.llm, body.image_base64, store.state)
        if res.get("title"):
            await store.dispatch("llm", "llm_recognize_book_cover",
                                 {"result": {"title": res["title"], "confidence": res["confidence"], "matches_registered": res["registered"]},
                                  "meta": store.llm.meta(), "ctx": {}})
        return {"title": res.get("title", ""), "confidence": res.get("confidence", 0.0), "registered": res.get("registered", False)}

    # ---- 카메라 프레임 (SPEC 10.7: Pi 웹캠 등이 올리고, Temi 화면·부모 앱 원격 화면이 받아 본다) ----
    @app.post("/api/camera/frame")
    async def post_camera_frame(request: Request, store: Store = Depends(get_store), _: None = Depends(check_token)):
        ctype = request.headers.get("content-type", "")
        body = await request.body()
        if "json" in ctype:
            try:
                body = base64.b64decode(json.loads(body or b"{}").get("image_base64") or "", validate=False)
            except Exception:
                raise HTTPException(status_code=400, detail="JSON {image_base64} 형식이 아니에요")
        if not body or len(body) > CAMERA_FRAME_MAX_BYTES:
            raise HTTPException(status_code=400, detail="JPEG 본문이 비었거나 너무 커요(3MB 이하)")
        if not body.startswith(b"\xff\xd8"):
            raise HTTPException(status_code=400, detail="JPEG만 받아요")
        try:
            captured_at = float(request.headers.get("x-captured-at") or 0) or None
        except ValueError:
            captured_at = None
        auto = await store.put_camera_frame(body, captured_at)
        return {"ok": True, "bytes": len(body), "auto_cover": auto}

    @app.get("/api/camera/latest.jpg")
    async def get_camera_latest(store: Store = Depends(get_store)):
        age = time.time() - store.camera_frame_at
        if not store.camera_frame or age > CAMERA_FRAME_MAX_AGE_SEC:
            raise HTTPException(status_code=404, detail="최근 카메라 프레임이 없어요")
        headers = {"Cache-Control": "no-store", "X-Frame-Age": f"{age:.2f}"}
        if store.camera_capture_lag is not None:
            headers["X-Capture-Lag"] = f"{store.camera_capture_lag:.2f}"
        return Response(content=store.camera_frame, media_type="image/jpeg", headers=headers)

    @app.get("/api/camera/stream.mjpg")
    async def get_camera_stream(request: Request, store: Store = Depends(get_store)):
        """웹캠 영상을 받는 즉시 흘려보낸다(MJPEG, multipart/x-mixed-replace) — 사진을 몇 초마다 다시 받는 것보다 지연이 작다.
        Temi 화면 카메라 창(SPEC 17.4)이 쓴다. 사람 인식 상자는 마지막 인식이 새로울 때만 그린다."""
        async def frames():
            seq = -1
            while True:
                if await request.is_disconnected():
                    return
                frame, new_seq = await store.wait_frame(seq, CAMERA_STREAM_WAIT_SEC)
                if frame is None or new_seq == seq:
                    continue
                seq = new_seq
                jpg = await store.stream_frame(frame)
                yield b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n"
        return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame",
                                 headers={"Cache-Control": "no-store"})

    # ---- 카메라 사람 인식 (SPEC 17): 지금 판단과 마지막 결과, 검출 상자를 그린 프레임 (시뮬레이터에서 맞춰 보기용) ----
    @app.get("/api/camera/person")
    async def get_camera_person(store: Store = Depends(get_store)):
        return store.person_info()

    @app.get("/api/camera/person.jpg")
    async def get_camera_person_jpg(store: Store = Depends(get_store)):
        det = store.person
        if det is None or not det.available or not store._person_frame or not store.person_last \
                or time.time() - store.person_last["at"] > CAMERA_FRAME_MAX_AGE_SEC:
            raise HTTPException(status_code=404, detail="최근에 사람 인식을 한 프레임이 없어요")
        jpg = await asyncio.to_thread(det.annotate, store._person_frame, store._person_det)
        if not jpg:
            raise HTTPException(status_code=404, detail="프레임을 그리지 못했어요")
        return Response(content=jpg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    # ---- WebSocket ----
    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket, role: str = Query("temi")):
        store: Store = ws.app.state.store
        role = role if role in ROLES or role == HAND_ROLE else "temi"   # 모르는 role 은 temi, hand 만 따로 받는다 (SPEC 21.3)
        await ws.accept()
        queue: asyncio.Queue[str] = asyncio.Queue()
        store.clients[ws] = {"role": role, "queue": queue}

        async def sender():
            while True:
                m = await queue.get()
                await ws.send_text(m)

        send_task = asyncio.create_task(sender())
        try:
            await queue.put(store.snapshot_message())
            while True:
                raw = await ws.receive_text()
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    await queue.put(json.dumps({"type": "ack", "name": None, "ok": False, "error": "JSON 아님"}, ensure_ascii=False))
                    continue
                if msg.get("type") == "ping":
                    await queue.put(json.dumps({"type": "pong"}))
                    continue
                if msg.get("type") != "cmd" or not msg.get("name"):
                    continue
                name = msg["name"]
                if role == HAND_ROLE:
                    # 듣기 전용 연결: 메시지에 role 을 적어 보내도 처리하지 않는다 (SPEC 21.3)
                    await queue.put(json.dumps({"type": "ack", "name": name, "ok": False, "error": HAND_CMD_ERROR}, ensure_ascii=False))
                    continue
                try:
                    msg_role = msg.get("role") or role
                    check_external_cmd(msg_role, name)
                    if name == drive_mod.CMD:        # 이 연결이 끊기면 멈추려고 (client_gone)
                        store.clients[ws]["drive_client"] = (msg.get("payload") or {}).get("client")
                    elif name == "bridge_info" and role == "temi":
                        store.clients[ws]["bridge"] = True
                    # LLM 후속 처리는 백그라운드로 — 이 연결의 다음 메시지를 막지 않는다
                    await store.dispatch(msg_role, name, msg.get("payload") or {}, wait_llm=False)
                    await queue.put(json.dumps({"type": "ack", "name": name, "ok": True}, ensure_ascii=False))
                except ValueError as e:
                    await queue.put(json.dumps({"type": "ack", "name": name, "ok": False, "error": str(e)}, ensure_ascii=False))
                except Exception as e:
                    logger.exception("cmd %s 처리 실패", name)
                    await queue.put(json.dumps({"type": "ack", "name": name, "ok": False, "error": f"서버 오류: {e}"}, ensure_ascii=False))
        except WebSocketDisconnect:
            pass
        except Exception:
            logger.exception("ws 오류")
        finally:
            send_task.cancel()
            await store.client_gone(store.clients.pop(ws, None) or {})

    # ---- 정적 파일 (비어 있어도 서버는 뜬다) ----
    # 2026-11-10 실기기: Temi 웹뷰가 고친 app.js 대신 캐시된 옛 파일을 계속 썼다 → 화면 파일은 매번 다시 확인(no-cache, ETag 재검증)하게 한다.
    @app.middleware("http")
    async def no_cache_static(request, call_next):
        resp = await call_next(request)
        if request.url.path.startswith(("/temi/", "/parent/", "/sim/", "/shared/")):
            resp.headers["Cache-Control"] = "no-cache"
        return resp

    for name in ("temi", "parent", "sim", "shared"):
        d = WEB_DIR / name
        d.mkdir(parents=True, exist_ok=True)
        app.mount(f"/{name}", StaticFiles(directory=str(d), html=True, check_dir=False), name=name)

    @app.get("/")
    async def index():
        return JSONResponse({"temi": "/temi/", "parent": "/parent/", "sim": "/sim/", "api": ["/api/health", "/api/state", "/api/locations", "/api/cmd", "/api/reset"]})

    return app


app = create_app()
