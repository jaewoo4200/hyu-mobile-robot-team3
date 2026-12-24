"""귀가 맞이 기분을 말로 고르기 (2026-11-10 실기기 피드백)."""
from app import wording
from tests.conftest import go


async def greet(store):
    await go(store, "child_detected", {}, role="sim")
    await go(store, "robot_arrived", {"location": "entrance"})
    assert store.state["phase"] == "greeting"


def test_mood_rules():
    cases = {"좋아": "good", "완전 신나": "good", "그냥 그래": "soso", "별로야": "soso", "안 좋아": "upset",
             "너무 피곤해": "tired", "졸려": "tired", "배고파": "hungry", "속상해": "upset", "짜증나": "annoyed",
             "오늘 학교에서 그림 그렸어": None}
    for text, want in cases.items():
        assert wording.mood_from_text(text) == want, text


async def test_voice_mood_advances(store):
    await greet(store)
    await go(store, "child_say", {"text": "오늘 기분 좋아"})
    assert store.state["mood"] == "good"
    assert store.state["phase"] != "greeting"


async def test_voice_tired_advances(store):
    await greet(store)
    await go(store, "child_say", {"text": "너무 피곤해"})
    assert store.state["mood"] == "tired"
    assert store.state["phase"] != "greeting"


async def test_unrelated_reply_asks_again_with_choices(store):
    await greet(store)
    await go(store, "child_say", {"text": "오늘 학교에서 그림 그렸어"})
    assert store.state["phase"] == "greeting"
    assert store.state["mood"] is None
    assert {ch["cmd"] for ch in store.state["dialog"]["choices"]} == {"set_mood"}
    assert "기분" in store.state["dialog"]["temi_says"]
