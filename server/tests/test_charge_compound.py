"""앞에 다른 말이 붙은 충전 명령 (2026-12-08 실기기, SPEC 23.2).

실기기에서 "앞으로 나왔다가 다시 뒤로 가면서 충전해볼래?" 를 충전으로 못 읽어 퀘스트 고르기(LLM)로 빠졌고
Temi 는 "할 일 목록에 없어" 라고만 했다. 말 끝이 충전하라는 말이면 앞말(이동 등)과 상관없이 충전으로 읽는다.
"""
import pytest

from app import intents
from tests.conftest import arrive, go


def gotos(res):
    return [a for a in res.robot_actions if a.get("action") == "goto"]


@pytest.mark.parametrize("text", [
    "앞으로 나왔다가 다시 뒤로 가면서 충전해볼래?",
    "뒤로 가서 충전해",
    "나갔다가 충전하러 가",
    "거실 갔다가 충전하고 와",
    "배터리 없어 충전해",
])
def test_charge_order_after_other_words_is_charge(text):
    # Act / Assert
    assert intents.charge_said(text)
    assert intents.parse(text)["intent"] == "charge"


@pytest.mark.parametrize("text", [
    "나갔다가 폰 충전해",          # 다른 물건
    "충전하러 안 가도 돼",          # 하지 않아도 된다
    "동생이 충전하래",              # 전하는 말
    "너 충전해?",                   # 묻는 말
    "어제 나갔다가 충전했어",       # 지난 일
    "나 충전해야 돼",               # 아이 자신
    "배터리 없으면 충전해",         # 나중에 그러면
    "놀다가 충전해야지",            # 해야 한다는 말
])
def test_charge_order_check_still_filters_other_meanings(text):
    # Act / Assert
    assert not intents.charge_said(text)


async def test_compound_charge_in_quest_select_sends_temi_home(store):
    # Arrange: 귀가 맞이를 마치고 퀘스트 고르기, Temi 는 거실에 서 있다
    await arrive(store)
    await go(store, "robot_arrived", {"location": "living"})
    assert store.state["phase"] == "quest_select"
    # Act
    res = await go(store, "child_say", {"text": "앞으로 나왔다가 다시 뒤로 가면서 충전해볼래?"})
    # Assert: 퀘스트 고르기로 빠지지 않고 홈베이스로 간다 (명령 대답은 화면의 질문 칸을 바꾸지 않으므로 말 이벤트를 본다)
    assert [a["location"] for a in gotos(res)] == ["home_base"]
    assert any("충전하러 갈게" in (e.get("text") or "") for e in res.events if e.get("kind") == "say")
