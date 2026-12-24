"""거절 뒤 '다른 것부터' 갈래(reorder)의 퀘스트 제안 (SPEC 16.1·16.2 보강, 2026-11-16 실제 LLM 확인에서 발견).

발견한 일: "책이 재미없어서 하기 싫어" → LLM 이 reorder 를 고르고 "그럼 장난감 구조대부터 먼저 해볼까?"라고 말했는데
(1) 서버는 독서를 맨 앞으로 옮겼고(아이가 싫다고 한 바로 그것) (2) 제안(pending_offer)이 없어 "응"이 통하지 않았다.
고친 동작: 아이가 말에서 싫다고 한 퀘스트는 뒤로 미루고, 나머지 중 첫 퀘스트를 이름으로 제안한다 — "응"이면 그 퀘스트가 시작된다.
"""
from app.state import apply
from tests.conftest import arrive, events_of, go, quest


def says(res):
    return [e["text"] for e in events_of(res, "say")]


def order_ids(state):
    return [q["id"] for q in sorted(state["quests"], key=lambda q: q.get("order") or 99)]


async def refuse_with_reorder(store, clock, text, speech):
    """거절 말 → (LLM 요청) → reorder 결과를 넣은 뒤의 ApplyResult."""
    now = clock.now()
    r1 = apply(store.state, "temi", "child_say", {"text": text}, now)
    req = r1.llm_requests[0]
    assert req["fn"] == "classify_refusal"
    r2 = apply(r1.state, "llm", req["then"],
               {"result": {"reason": "other", "action": "reorder", "speech": speech}, "ctx": req["ctx"]}, now)
    store.state = r2.state
    return r2


async def test_reorder_offers_the_quest_the_child_did_not_reject(store, clock):
    await arrive(store)
    r = await refuse_with_reorder(store, clock, "책이 재미없어서 하기 싫어",
                                  "그랬구나, 책이 재미없었구나. 그럼 장난감 구조대부터 먼저 해볼까?")
    st = store.state
    assert st["overlay"] is None and st["phase"] == "quest_select"
    assert order_ids(st)[0] == "q_toy"                              # 싫다고 한 독서를 앞으로 옮기지 않는다
    off = st["dialog"]["pending_offer"]
    assert off and off["kind"] == "quest" and off["quest_id"] == "q_toy"
    line = says(r)
    assert len(line) == 1                                           # 말은 한 번
    assert line[0].startswith("그랬구나, 책이 재미없었구나.") and line[0].endswith("장난감 구조대부터 해볼까?")
    calls = store.llm.calls
    res = await go(store, "child_say", {"text": "응"})
    assert quest(store, "q_toy")["status"] == "active" and store.llm.calls == calls   # "응"이면 LLM 없이 시작


async def test_reorder_moves_rejected_quest_back_when_it_was_first(store, clock):
    """순서의 첫 퀘스트(장난감)를 싫다고 하면 뒤로 미루고 독서를 제안한다. 제안이 떠 있을 때는 제안 거절 규칙(16.2)이
    LLM 없이 같은 일을 하므로, 여기서는 제안이 없는 상태(카드만 보이는 고르기 화면)에서 본다."""
    await arrive(store)
    store.state["dialog"]["pending_offer"] = None
    store.state["dialog"]["choices"] = []
    r = await refuse_with_reorder(store, clock, "장난감 정리는 맨날 나만 해서 진짜 하기 싫단 말이야",
                                  "속상했겠다. 그럼 책부터 볼까?")
    st = store.state
    assert st["dialog"]["pending_offer"]["quest_id"] == "q_book"
    assert order_ids(st)[0] == "q_book"
    assert says(r)[0].startswith("속상했겠다.") and says(r)[0].endswith("독서 퀴즈부터 해볼까?")


async def test_reorder_without_named_quest_keeps_easy_first_and_offers_it(store, clock):
    await arrive(store)
    r = await refuse_with_reorder(store, clock, "오늘은 다 귀찮아서 하기 싫어", "그럴 때도 있지. 그럼 쉬운 것부터 해 볼까?")
    st = store.state
    assert order_ids(st)[0] == "q_book"                             # 싫다는 퀘스트를 말하지 않았으면 지금처럼 쉬운 것(독서) 먼저
    assert st["dialog"]["pending_offer"]["quest_id"] == "q_book"
    assert says(r)[0].endswith("독서 퀴즈부터 해볼까?")
    await go(store, "child_say", {"text": "응"})
    assert quest(store, "q_book")["status"] == "active"


async def test_reorder_lead_falls_back_when_llm_line_is_a_question_or_names_a_quest(store, clock):
    await arrive(store)
    r = await refuse_with_reorder(store, clock, "책이 재미없어서 하기 싫어", "그럼 독서 퀴즈 말고 장난감 구조대 할까?")
    assert says(r) == ["그렇구나. 그럼 장난감 구조대부터 해볼까?"]


async def test_reorder_when_only_rejected_quest_is_left_goes_to_tiny_step(store, clock):
    await arrive(store)
    quest(store, "q_toy")["status"] = "done"                         # 독서만 남았다
    store.state["dialog"]["pending_offer"] = None
    r = await refuse_with_reorder(store, clock, "책이 재미없어서 하기 싫어", "그럼 다른 것부터 해볼까?")
    st = store.state
    assert st["overlay"] == "refusal" and st["refusal"]["mode"] == "tiny"   # 미룰 곳이 없다 → '아주 조금만'
    assert len(says(r)) == 1 and "다른 것부터" not in says(r)[0]             # 행동을 바꿨으니 LLM 말은 버린다
