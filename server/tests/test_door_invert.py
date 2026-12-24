"""현관 리드 스위치가 거꾸로 붙은 현장: DOOR_ENTRANCE_INVERT=1 이면 현관 보고만 뒤집는다 (2026-12-18)."""
import pytest
from fastapi.testclient import TestClient

from app.main import create_app

HEADERS = {"X-Device-Token": "change-this-token"}


@pytest.mark.parametrize("flag, sent, stored", [("1", False, True), ("1", True, False), ("", True, True), ("0", False, False)])
def test_entrance_report_is_flipped_only_when_asked(monkeypatch, flag, sent, stored):
    monkeypatch.setenv("DOOR_ENTRANCE_INVERT", flag)
    with TestClient(create_app()) as client:
        assert client.post("/api/device/door", json={"door_id": "entrance", "open": sent}, headers=HEADERS).status_code == 200
        assert client.get("/api/state").json()["safety"]["door_entrance_open"] is stored


def test_kitchen_report_is_never_flipped(monkeypatch):
    monkeypatch.setenv("DOOR_ENTRANCE_INVERT", "1")
    with TestClient(create_app()) as client:
        client.post("/api/device/door", json={"door_id": "kitchen", "open": False}, headers=HEADERS)
        state = client.get("/api/state").json()
        assert state["safety"]["door_kitchen_open"] is False and state["overlay"] is None
