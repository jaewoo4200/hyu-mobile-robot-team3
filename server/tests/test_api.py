"""REST·WebSocket 스모크: health/state/locations/reset/cmd/device 토큰/ws 스냅샷·브로드캐스트."""
import json

from fastapi.testclient import TestClient

from app.main import Store, create_app
from app.llm import MockLLM


def make_client(clock):
    store = Store(llm=MockLLM(), clock=clock, scenario="normal")
    app = create_app(store=store, with_tick=False)
    return TestClient(app), store


def test_rest_flow(clock):
    client, store = make_client(clock)
    with client:
        r = client.get("/api/health")
        assert r.status_code == 200 and r.json()["ok"] is True and r.json()["llm"]["status"] == "mock"
        assert client.get("/api/state").json()["phase"] == "idle"
        assert len(client.get("/api/locations").json()["locations"]) == 12  # + toy_box1..3 (SPEC 11.1) + test_spot (2026-11-24)
        r = client.post("/api/reset?scenario=occlusion")
        assert r.json()["scenario"] == "occlusion"
        assert client.get("/api/state").json()["camera"]["occluded_front"] is True
        r = client.post("/api/cmd", json={"role": "temi", "name": "child_detected", "payload": {}})
        assert r.status_code == 200 and r.json()["state"]["phase"] == "greeting"
        r = client.post("/api/cmd", json={"role": "temi", "name": "set_mood", "payload": {"mood": "tired"}})
        assert r.json()["state"]["phase"] == "supplies"
        r = client.post("/api/cmd", json={"role": "temi", "name": "supplies_choose", "payload": {"how": "none"}})
        st = r.json()["state"]
        assert st["phase"] == "quest_select" and st["refusal"]["pending_suggestion"]
        r = client.post("/api/cmd", json={"role": "temi", "name": "set_mood", "payload": {"mood": "weird"}})
        assert r.status_code == 400
        r = client.post("/api/cmd", json={"role": "temi", "name": "nope", "payload": {}})
        assert r.status_code == 400
        # 정적 경로가 비어 있어도 마운트는 되어 있다
        assert client.get("/shared/tokens.css").status_code == 200


def test_device_token(clock):
    client, store = make_client(clock)
    with client:
        r = client.post("/api/device/person", json={"present": True})
        assert r.status_code == 401
        r = client.post("/api/device/person", json={"present": True}, headers={"X-Device-Token": "change-this-token"})
        assert r.status_code == 200 and r.json()["phase"] == "idle"      # 사람 감지는 귀가 맞이를 시작하지 않는다 (2026-12-18)
        assert client.get("/api/state").json()["safety"]["person_present"] is True
        with client.websocket_connect("/ws?role=temi") as ws:           # Temi 화면이 붙어 있어야 바로 귀가 맞이 (안 붙으면 미룸)
            ws.receive_text()
            r = client.post("/api/device/door", json={"door_id": "entrance", "open": False}, headers={"X-Device-Token": "change-this-token"})
            assert r.status_code == 200 and r.json()["phase"] == "idle"   # 서버가 켜진 뒤 첫 보고 = 기준만
            r = client.post("/api/device/door", json={"door_id": "entrance", "open": True}, headers={"X-Device-Token": "change-this-token"})
            assert r.status_code == 200 and r.json()["phase"] == "greeting"  # 귀가 맞이는 현관문으로만
        r = client.post("/api/device/rfid", json={"reader_id": "box1", "tag_uid": "04A1B2C3", "present": True}, headers={"X-Device-Token": "change-this-token"})
        assert r.status_code == 200
        assert client.get("/api/state").json()["toys"][0]["status"] == "rescued"
        assert client.post("/api/device/bogus", json={}, headers={"X-Device-Token": "change-this-token"}).status_code == 404


def test_vision_endpoint_rejects_bad_image(clock):
    client, store = make_client(clock)
    with client:
        r = client.post("/api/vision/book-cover", json={"image_base64": "not-an-image"})
        assert r.status_code == 200 and r.json()["registered"] is False


def test_websocket_snapshot_and_broadcast(clock):
    client, store = make_client(clock)
    with client:
        with client.websocket_connect("/ws?role=temi") as temi, client.websocket_connect("/ws?role=parent") as parent:
            snap = json.loads(temi.receive_text())
            assert snap["type"] == "state" and snap["state"]["phase"] == "idle"
            json.loads(parent.receive_text())
            temi.send_text(json.dumps({"type": "cmd", "name": "child_detected", "payload": {}}))
            got = []
            while True:
                m = json.loads(temi.receive_text())
                got.append(m)
                if m["type"] == "ack":
                    break
            types = [g["type"] for g in got]
            assert "state" in types and "event" in types and "robot" in types and got[-1]["ok"] is True
            pst = json.loads(parent.receive_text())
            assert pst["type"] == "state" and pst["state"]["phase"] == "greeting"
            temi.send_text(json.dumps({"type": "cmd", "name": "set_mood", "payload": {"mood": "nope"}}))
            m = json.loads(temi.receive_text())
            assert m["type"] == "ack" and m["ok"] is False
