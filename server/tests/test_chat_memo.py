"""SPEC 14.5 보강: converse 놀이 기억(memo — 수수께끼 정답 등)과 '춤 춰 줘' 규칙.
실제 LLM 확인(2026-11-11)에서 fast 모델이 낸 수수께끼와 다음 차례에 말한 정답이 어긋나서 넣었다."""
import pytest

from app import intents
from app.llm import MockLLM
from app.state import CHAT_MEMO_MAX_AGE_SEC, _converse_context
from tests.conftest import arrive, events_of, go


def says(res):
    return [e["text"] for e in events_of(res, "say")]


async def converse(store, result, text):
    base = {"intent": "chat", "to": None, "deg": None, "dir": None, "stops": None, "back": False, "offer": "none", "who": None}
    return await store.dispatch("llm", "llm_converse", {"result": dict(base, **result), "ctx": {"text": text}})


async def test_memo_is_stored_and_passed_to_next_converse_not_spoken(store):
    await arrive(store)
    res = await converse(store, {"speech": "수수께끼! 밤하늘에서 반짝반짝 빛나는 작은 건 뭘까?", "memo": "수수께끼 정답: 별"},
                         "수수께끼 내줘")
    assert store.state["dialog"]["memo"]["text"] == "수수께끼 정답: 별"
    assert not any("정답: 별" in t for t in says(res))                 # 기억은 말하지 않는다
    ctx = _converse_context(store.state, store.clock.now())
    assert ctx["memo"] == "수수께끼 정답: 별"


async def test_memo_null_clears(store):
    await arrive(store)
    await converse(store, {"speech": "수수께끼! 뭘까?", "memo": "수수께끼 정답: 별"}, "수수께끼 내줘")
    await converse(store, {"speech": "맞아, 정답은 별이야!", "memo": None}, "별")
    assert store.state["dialog"]["memo"] is None
    assert _converse_context(store.state, store.clock.now())["memo"] is None


async def test_memo_expires_after_ten_minutes(store):
    await arrive(store)
    await converse(store, {"speech": "수수께끼! 뭘까?", "memo": "수수께끼 정답: 별"}, "수수께끼 내줘")
    store.clock.advance(seconds=CHAT_MEMO_MAX_AGE_SEC + 1)
    assert _converse_context(store.state, store.clock.now())["memo"] is None


async def test_memo_trimmed_and_blank_ignored(store):
    await arrive(store)
    await converse(store, {"speech": "응!", "memo": "   "}, "안녕")
    assert store.state["dialog"]["memo"] is None
    await converse(store, {"speech": "응!", "memo": "가" * 300}, "안녕")
    assert len(store.state["dialog"]["memo"]["text"]) == 80
    await converse(store, {"speech": "응!", "memo": 123}, "안녕")       # 문자열이 아니면 버린다
    assert store.state["dialog"]["memo"] is None


async def test_memo_kept_when_command_intent_runs(store):
    """수수께끼 중에 '한 바퀴 돌아'(명령)를 해도 정답 기억은 남는다 — 명령 결과는 memo 를 바꾸지 않는다."""
    await arrive(store)
    await converse(store, {"speech": "수수께끼! 뭘까?", "memo": "수수께끼 정답: 별"}, "수수께끼 내줘")
    await converse(store, {"intent": "turn", "deg": 360, "speech": "빙글!"}, "빙글 돌아 줘")
    assert store.state["dialog"]["memo"]["text"] == "수수께끼 정답: 별"


async def test_memo_survives_in_reset_seed_as_none(store):
    await arrive(store)
    await converse(store, {"speech": "뭘까?", "memo": "수수께끼 정답: 별"}, "수수께끼 내줘")
    await go(store, "reset", {"scenario": "normal"}, role="sim")
    assert store.state["dialog"]["memo"] is None


async def test_anthropic_converse_schema_and_prompt_have_memo(monkeypatch):
    """프롬프트·스키마에 memo 가 들어가고, 맥락의 memo 는 '상황' 덩어리가 아니라 따로 한 줄로 간다."""
    from app import llm as llm_mod
    seen = {}

    class Fake(llm_mod.AnthropicLLM):
        def __init__(self):
            pass

        async def _guarded(self, fn, run, fallback, keys):
            return await run()

        async def _emit(self, fn, system, content, schema, fast=False):
            seen.update(fn=fn, content=content, schema=schema)
            return {"intent": "chat", "speech": "응"}

    await Fake().converse("수수께끼 정답 뭐야?", {"memo": "수수께끼 정답: 별", "history": []})
    assert "memo" in seen["schema"]["properties"] and "memo" in seen["schema"]["required"]
    assert "Temi가 지난 차례에 기억해 둔 것(memo, 아이는 모름): 수수께끼 정답: 별" in seen["content"]
    assert "'memo': " not in seen["content"]                         # 상황(ctx) 덩어리에 섞이지 않는다


async def test_mock_riddle_sets_memo():
    r = await MockLLM().converse("수수께끼 내줘", {"history": []})
    assert r["intent"] == "chat" and r["memo"] and r["memo"].startswith("수수께끼 정답: ")


@pytest.mark.parametrize("text", ["춤 춰 줘", "춤춰", "춤 좀 춰 봐", "테미야 춤 춰 줘"])
def test_dance_is_rule_turn(text):
    assert intents.rule_command(text) == {"intent": "turn", "deg": 360}, text


@pytest.mark.parametrize("text", ["춤 추지 마", "춤 출 수 있어?", "어제 춤 췄어", "춤추는 거 좋아"])
def test_dance_rule_ignores_non_commands(text):
    assert intents.rule_command(text) is None, text


async def test_dance_runs_without_llm(store):
    await arrive(store)
    if store.state["robot"].get("moving_to"):                         # 귀가 맞이 이동이 끝난 뒤(서 있을 때)
        await go(store, "robot_arrived", {"location": store.state["robot"]["moving_to"]})
    calls = store.llm.calls
    res = await go(store, "child_say", {"text": "춤 춰 줘"})
    assert store.llm.calls == calls                                  # LLM 없이 바로
    assert any(a.get("action") == "turn" and a.get("deg") == 360 for a in res.robot_actions)
    assert says(res) == ["빙글빙글!"]      # 바로 끝나는 동작 대답에는 퀘스트 제안 꼬리를 붙이지 않는다 (SPEC 16 리뷰 뒤 보강)
