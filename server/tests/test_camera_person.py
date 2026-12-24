"""카메라 사람 인식 (SPEC 17): 웹캠 프레임 → 있음/없음 판단 → 상태만 기록(앞에 아이가 있음, 대화 지표).
2026-12-18 사용자 결정으로 카메라는 귀가 맞이를 시작하지 않는다 — 귀가 맞이는 현관문으로만 (tests/test_arrival_door_only.py).

검출기 자체(OpenCV)는 실제 사람 사진 없이는 맞는지 시험할 수 없어서, 여기서는 (1) 있음/없음 판단(깜빡임 막기),
(2) Store 가 프레임을 한 번씩만 보는지, (3) 서버 상태 처리, (4) HTTP 를 가짜 검출기로 본다. OpenCV 가 있으면 빈 영상에서
아무것도 잡지 않는지만 본다.
"""
import asyncio

import pytest
from fastapi.testclient import TestClient

from app import person_cam
from app.llm import MockLLM
from app.main import Store, check_external_cmd, create_app
from app.person_cam import Detection, PersonTracker
from tests.conftest import go

JPEG = b"\xff\xd8\xff\xe0fake-jpeg"


class FakeDetector:
    """detect() 결과를 차례로 돌려주는 가짜 검출기."""

    def __init__(self, hits):
        self.available = True
        self.reason = ""
        self.hits = list(hits)
        self.calls = 0

    def detect(self, jpeg):
        self.calls += 1
        hit = self.hits.pop(0) if self.hits else False
        return Detection(faces=1 if hit else 0, bodies=0, width=640, height=480,
                         boxes=[{"kind": "face", "x": 1, "y": 2, "w": 50, "h": 50}] if hit else [])

    def annotate(self, jpeg, det):
        return JPEG


def make_store(clock, detector=None):
    return Store(llm=MockLLM(), clock=clock, scenario="normal", person=detector)


# ---------------------------------------------------------------- 있음/없음 판단
def test_tracker_needs_three_hits_in_a_row():
    t = PersonTracker(present_after=3, absent_after_sec=15)
    assert t.feed(True, 0.0) is None and t.feed(True, 0.7) is None
    assert t.feed(False, 1.4) is None                     # 끊기면 처음부터
    assert t.feed(True, 2.1) is None and t.feed(True, 2.8) is None
    assert t.feed(True, 3.5) is True and t.present is True
    assert t.feed(True, 4.2) is None                      # 이미 있음 — 다시 알리지 않는다


def test_tracker_goes_absent_only_after_quiet_period():
    t = PersonTracker(present_after=1, absent_after_sec=15)
    assert t.feed(True, 0.0) is True
    assert t.feed(False, 10.0) is None                    # 잠깐 안 보이는 것(고개 돌림)은 그대로 있음
    assert t.feed(False, 15.0) is False and t.present is False
    assert t.feed(False, 40.0) is None


def test_tracker_stale_frames_end_presence():
    t = PersonTracker(present_after=1, absent_after_sec=15)
    assert t.stale(0.0) is None                           # 없음일 때는 아무 일 없음
    t.feed(True, 1.0)
    assert t.stale(5.0) is None and t.stale(16.0) is False


# ---------------------------------------------------------------- Store: 프레임을 한 번씩만 본다
async def test_store_step_sees_each_frame_once_and_reports_change(clock):
    det = FakeDetector([True, True, True])
    store = make_store(clock, det)
    now = 1000.0
    assert await store.person_step(now) is None           # 프레임이 없다
    changes = []
    for i in range(3):
        store.camera_frame, store.camera_frame_at = JPEG, now + i
        changes.append(await store.person_step(now + i + 0.1))
        assert await store.person_step(now + i + 0.2) is None   # 같은 프레임은 다시 보지 않는다
    assert changes == [None, None, True] and det.calls == 3
    assert store.person_last["faces"] == 1 and store.person_last["hit"] is True


async def test_store_step_old_frame_ends_presence(clock):
    det = FakeDetector([True, True, True])
    store = make_store(clock, det)
    for i in range(3):
        store.camera_frame, store.camera_frame_at = JPEG, 100.0 + i
        await store.person_step(100.0 + i)
    assert store.person_tracker.present is True
    assert await store.person_step(110.0) is None                 # 웹캠이 멈춘 지 얼마 안 됨
    assert await store.person_step(117.5) is False                # 마지막으로 본 지 15초가 넘음


async def test_store_without_detector_does_nothing(clock):
    store = make_store(clock)                                     # conftest: CAMERA_PERSON=off
    assert store.person is None
    store.camera_frame, store.camera_frame_at = JPEG, 1.0
    assert await store.person_step(1.1) is None
    info = store.person_info()
    assert info["enabled"] is False and info["available"] is False and info["reason"] == "CAMERA_PERSON=off"


# ---------------------------------------------------------------- 상태: 기록만 (귀가 맞이는 현관문으로만, 2026-12-18)
async def test_camera_person_at_idle_records_presence_without_greeting(store):
    assert store.state["phase"] == "idle"
    res = await store.dispatch("system", "svc_camera_person", {"present": True, "faces": 1, "bodies": 0})
    st = store.state
    assert st["phase"] == "idle" and st["camera_person"]["present"] is True and st["camera_person"]["faces"] == 1
    assert res.robot_actions == [] and st["robot"].get("moving_to") is None
    assert st["safety"]["person_sensor"] == "unknown"            # 안전 단어 조건은 건드리지 않는다


async def test_camera_person_with_temi_disconnected_only_records(store):
    """temi_connected 는 예전 귀가 맞이 조건(2026-11-24 현장: 웹캠을 꽂는 사람 얼굴) — 지금은 연결과 상관없이 기록만 한다."""
    for connected in (False, True):
        res = await store.dispatch("system", "svc_camera_person", {"present": connected, "faces": 1, "temi_connected": connected})
        assert store.state["phase"] == "idle" and res.robot_actions == []
    assert store.state["camera_person"]["present"] is True


async def test_store_reports_temi_connection_with_camera_change(clock):
    store = make_store(clock, FakeDetector([]))
    assert store.temi_connected() is False
    store.clients[object()] = {"role": "parent", "queue": None}
    assert store.temi_connected() is False
    store.clients[object()] = {"role": "temi", "queue": None}
    assert store.temi_connected() is True


async def test_camera_person_does_not_restart_session(store):
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    phase = store.state["phase"]
    await store.dispatch("system", "svc_camera_person", {"present": True, "faces": 1})
    assert store.state["phase"] == phase


async def test_camera_person_absent_only_updates_state(store):
    await go(store, "child_detected")
    await store.dispatch("system", "svc_camera_person", {"present": True, "faces": 1})
    await store.dispatch("system", "svc_camera_person", {"present": False})
    cp = store.state["camera_person"]
    assert cp["present"] is False and cp["since"] is None and cp["faces"] == 0
    assert store.state["phase"] == "greeting"                     # 사라져도 하던 일은 그대로


async def test_auto_greet_is_kept_for_compat_but_ignored(store):
    assert store.state["camera_person"]["auto_greet"] is False    # 기본 꺼짐 (2026-12-18)
    await go(store, "set_camera_person", {"auto_greet": True}, role="sim")   # 예전 클라이언트가 켜도
    await store.dispatch("system", "svc_camera_person", {"present": True, "faces": 1})
    assert store.state["phase"] == "idle" and store.state["camera_person"]["present"] is True
    await store.reset("normal")
    assert store.state["camera_person"]["auto_greet"] is True     # 값은 저장·리셋해도 남는다(호환) — 귀가 맞이에는 쓰지 않는다
    assert store.state["camera_person"]["present"] is True       # 앞에 있음(기기 사실)도 잇는다 — 사람 인식 판단과 어긋나지 않게 (리뷰 반영)
    assert store.state["phase"] == "idle"


async def test_camera_person_not_during_emergency(store):
    store.state["safety"]["emergency"]["active"] = True
    store.state["overlay"] = "emergency"
    await store.dispatch("system", "svc_camera_person", {"present": True, "faces": 1})
    assert store.state["phase"] == "idle"


async def test_set_camera_person_roles_and_payload(store):
    with pytest.raises(ValueError):
        await go(store, "set_camera_person", {"auto_greet": False}, role="temi")
    with pytest.raises(ValueError):
        await go(store, "set_camera_person", {"auto_greet": "no"}, role="sim")
    with pytest.raises(ValueError):
        await go(store, "set_camera_person", {}, role="sim")
    await go(store, "set_camera_person", {"auto_greet": False}, role="parent")
    assert store.state["camera_person"]["auto_greet"] is False and store.state["camera_person"]["preview"] is True
    await go(store, "set_camera_person", {"preview": False}, role="sim")
    assert store.state["camera_person"]["preview"] is False and store.state["camera_person"]["auto_greet"] is False
    await store.reset("normal")
    assert store.state["camera_person"]["preview"] is False      # 리셋해도 남는다


def test_svc_camera_person_is_internal_only():
    with pytest.raises(ValueError):
        check_external_cmd("sim", "svc_camera_person")


# ---------------------------------------------------------------- HTTP
def test_http_person_endpoints_with_fake_detector(clock):
    det = FakeDetector([True])
    store = make_store(clock, det)
    with TestClient(create_app(store=store, with_tick=False)) as client:
        assert client.get("/api/health").json()["camera_person"] == "on"
        assert client.get("/api/camera/person.jpg").status_code == 404     # 아직 본 프레임이 없다
        r = client.post("/api/camera/frame", content=JPEG, headers={"Content-Type": "image/jpeg", "X-Device-Token": "change-this-token"})
        assert r.status_code == 200
    asyncio.run(store.person_step(store.camera_frame_at + 0.1))
    with TestClient(create_app(store=store, with_tick=False)) as client:
        info = client.get("/api/camera/person").json()
        assert info["available"] is True and info["last"]["faces"] == 1 and info["streak"] == 1 and info["present"] is False
        r = client.get("/api/camera/person.jpg")
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"


def test_http_health_when_off(clock):
    store = make_store(clock)
    with TestClient(create_app(store=store, with_tick=False)) as client:
        assert client.get("/api/health").json()["camera_person"] == "off"
        assert client.get("/api/camera/person").json()["enabled"] is False


# ---------------------------------------------------------------- 실제 OpenCV (있으면)
def test_real_detector_finds_nothing_in_blank_frame():
    det = person_cam.PersonDetector()
    if not det.available:
        pytest.skip(det.reason)
    import cv2
    import numpy as np
    blank = np.full((480, 640, 3), 128, np.uint8)
    ok, buf = cv2.imencode(".jpg", blank)
    res = det.detect(buf.tobytes())
    assert res is not None and res.hit is False and res.width == 640
    assert det.detect(b"not a jpeg") is None
    assert det.annotate(buf.tobytes(), res)[:2] == b"\xff\xd8"


def test_make_detector_respects_env(monkeypatch):
    monkeypatch.setenv("CAMERA_PERSON", "off")
    assert person_cam.make_detector() is None
    monkeypatch.setenv("CAMERA_PERSON", "on")
    d = person_cam.make_detector()
    assert d is not None and isinstance(d.available, bool)


# ---------------------------------------------------------------- 지연 줄이기 (2026-11-24): 잡은 시각·새 프레임 기다리기·스트림
def test_capture_lag_header_and_frame_age(clock):
    import time as _t
    store = make_store(clock)
    with TestClient(create_app(store=store, with_tick=False)) as client:
        hdr = {"Content-Type": "image/jpeg", "X-Device-Token": "change-this-token", "X-Captured-At": f"{_t.time() - 0.3:.3f}"}
        assert client.post("/api/camera/frame", content=JPEG, headers=hdr).status_code == 200
        r = client.get("/api/camera/latest.jpg")
        assert r.status_code == 200 and 0.2 <= float(r.headers["x-capture-lag"]) < 5
        info = client.get("/api/camera/person").json()
        assert info["frame_age"] is not None and info["frame_age"] < 5 and info["capture_lag"] is not None
        bad = dict(hdr, **{"X-Captured-At": "not-a-number"})          # 잘못된 값은 무시하고 프레임은 받는다
        assert client.post("/api/camera/frame", content=JPEG, headers=bad).status_code == 200
        assert "x-capture-lag" not in client.get("/api/camera/latest.jpg").headers
        old = dict(hdr, **{"X-Captured-At": f"{_t.time() - 3600:.3f}"})  # 시계가 크게 어긋나면 버린다
        client.post("/api/camera/frame", content=JPEG, headers=old)
        assert client.get("/api/camera/person").json()["capture_lag"] is None


async def test_wait_frame_returns_new_frames_in_order(clock):
    store = make_store(clock)
    frame, seq = await store.wait_frame(-1, 0.05)
    assert frame is None and seq == -1                               # 아직 프레임이 없다 → 기다리다 시간 초과
    await store.put_camera_frame(JPEG + b"1")
    frame, seq1 = await store.wait_frame(-1, 0.05)
    assert frame == JPEG + b"1" and seq1 == 1
    frame, seq = await store.wait_frame(seq1, 0.05)
    assert frame is None and seq == seq1                             # 같은 프레임은 다시 주지 않는다

    async def later():
        await asyncio.sleep(0.02)
        await store.put_camera_frame(JPEG + b"2")
    task = asyncio.ensure_future(later())
    frame, seq2 = await store.wait_frame(seq1, 1.0)                  # 새 프레임이 오면 바로 깬다
    await task
    assert frame == JPEG + b"2" and seq2 == seq1 + 1


async def test_stream_frame_draws_boxes_only_when_detection_is_fresh(clock):
    det = FakeDetector([True])
    store = make_store(clock, det)
    assert await store.stream_frame(JPEG + b"raw") == JPEG + b"raw"   # 아직 인식 결과가 없다 → 그대로
    import time as _t
    store.camera_frame, store.camera_frame_at = JPEG, _t.time()
    await store.person_step(_t.time())
    store.person_last["at"] = _t.time()
    assert await store.stream_frame(JPEG + b"raw") == JPEG          # 새 인식에 상자가 있다 → 그린 그림(가짜 annotate)
    store.person_last["at"] = _t.time() - 10
    assert await store.stream_frame(JPEG + b"raw") == JPEG + b"raw"   # 오래된 인식 → 그대로


async def test_stream_endpoint_yields_multipart_frame(clock):
    """스트림 함수가 내는 한 조각이 multipart JPEG 모양인지 (TestClient 대신 ASGI 를 직접 불러 첫 조각만 받고 끊는다)."""
    store = make_store(clock)
    app = create_app(store=store, with_tick=False)
    app.state.store = store
    await store.put_camera_frame(JPEG)
    sent = []
    done = asyncio.Event()

    async def receive():
        await done.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)
        if message["type"] == "http.response.body" and message.get("body"):
            done.set()

    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http",
             "path": "/api/camera/stream.mjpg", "raw_path": b"/api/camera/stream.mjpg", "query_string": b"",
             "headers": [(b"host", b"testserver")], "client": ("127.0.0.1", 1), "server": ("testserver", 80),
             "root_path": "", "app": app}
    task = asyncio.ensure_future(app(scope, receive, send))
    await asyncio.wait_for(done.wait(), 3.0)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass
    start = next(m for m in sent if m["type"] == "http.response.start")
    headers = dict((k.decode(), v.decode()) for k, v in start["headers"])
    assert start["status"] == 200 and headers["content-type"].startswith("multipart/x-mixed-replace")
    body = next(m["body"] for m in sent if m["type"] == "http.response.body" and m.get("body"))
    assert body.startswith(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: ") and JPEG in body


# ---------------------------------------------------------------- 큰 충격 기준을 .env 로 (2026-11-24 Nano 33 IoT 현장)
def test_big_impact_threshold_from_env(monkeypatch):
    """보드를 손가락으로 직접 치면 2.5~9.7g 가 나와 모두 '큰 충격'(안전 모드)이 됐다 — Temi 몸에 붙인 뒤 기준을 코드 수정 없이 맞추게."""
    from datetime import datetime
    from app import rules
    from app.clock import KST
    from app.seed import build_state
    now = datetime(2026, 11, 24, 17, 0, tzinfo=KST)

    def stage_after(g):
        st = build_state("normal", now)
        rules.handle_impact(st, g, now, [], [])
        return st["safety"]["impact_stage"]

    # 기본값은 2026-12-18 현장 뒤 2.5 → 6.0 (SPEC 4.8). 서 있을 때 최소 기준은 conftest 가 기본값 3.5 로 고정
    monkeypatch.delenv("IMPACT_BIG_G", raising=False)
    assert rules.big_impact_g() == 6.0 and stage_after(6.5) == 3 and stage_after(4.0) == 1 and stage_after(3.5) == 1
    monkeypatch.setenv("IMPACT_BIG_G", "5")
    assert rules.big_impact_g() == 5.0 and stage_after(4.0) == 1 and stage_after(5.5) == 3
    monkeypatch.setenv("IMPACT_BIG_G", "not-a-number")
    assert rules.big_impact_g() == 6.0


# ---------------------------------------------------------------- 새 위치 '테스트 위치' (2026-11-24 사용자가 Temi 에 저장)
def test_test_spot_location_is_known_everywhere():
    import json
    from pathlib import Path
    from app import intents, wording
    from app.seed import LOCATION_IDS
    assert "test_spot" in LOCATION_IDS and "test_spot" in intents.CHILD_GO_TARGETS
    assert intents.find_place("테스트 위치로 가")[0] == "test_spot"
    assert intents.find_place("테스트 장소 가 봐")[0] == "test_spot"
    assert intents.find_place("시험 테스트 해 볼래")[0] is None          # '테스트'만으로는 위치가 아니다
    assert wording.place_word("test_spot") == "테스트 위치"
    r = intents.parse("테스트 위치로 가")
    assert r["intent"] == "go" and r["to"] == "test_spot"
    assets = Path(__file__).resolve().parents[2] / "android" / "TemiQuestShell" / "app" / "src" / "main" / "assets" / "locations.json"
    assert json.loads(assets.read_text(encoding="utf-8"))["test_spot"] == "테스트 위치"


async def test_voice_go_to_test_spot_moves_robot(store):
    from tests.conftest import arrive
    await arrive(store)
    if store.state["robot"].get("moving_to"):
        await go(store, "robot_arrived", {"location": store.state["robot"]["moving_to"]})
    res = await go(store, "child_say", {"text": "테스트 위치로 가"})
    if res.llm_requests:                                               # 규칙이 아니라 converse 로 갔으면 mock 결과를 넣는다
        req = res.llm_requests[0]
        res = await store.dispatch("llm", req["then"], {"result": await store.llm.converse("테스트 위치로 가", req["args"]["context"]),
                                                       "ctx": req.get("ctx", {})})
    assert any(a.get("action") == "goto" and a.get("location") == "test_spot" for a in res.robot_actions)
