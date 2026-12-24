"""독서 퀴즈: 표지 확인 → 문제 생성 → 정답 / 힌트 / 다시 읽기, 미등록 책 승인."""
from tests.conftest import events_of, go, quest, start_book


async def test_cover_verified_and_questions_generated(store):
    await start_book(store)
    st = store.state
    assert st["quiz"]["cover_verified"] is True
    assert len(st["quiz"]["questions"]) == 3
    assert st["quiz"]["listening"] is True
    assert st["dialog"]["listening"] is True
    assert st["robot"]["camera_on"] is False  # 문제 시작하면 카메라 끔
    assert "1번 문제" in st["dialog"]["temi_says"]


async def test_correct_answer_adds_points_and_no_hint_bonus(store):
    await start_book(store)
    res = await go(store, "child_say", {"text": "하늘로 둥실 떠올랐어"})
    st = store.state
    assert st["quiz"]["correct"] == 1 and st["quiz"]["idx"] == 1
    eff = events_of(res, "effect")[0]
    assert eff["name"] == "star" and eff["points"] == 13  # 10 + 힌트 없이 3
    assert st["score"]["today"] == 13
    assert "2번 문제" in st["dialog"]["temi_says"]


async def test_wrong_once_gives_hint_and_same_question(store):
    await start_book(store)
    res = await go(store, "child_say", {"text": "몰라 땅으로 갔어"})
    st = store.state
    assert st["quiz"]["idx"] == 0
    assert st["quiz"]["wrong_count"][0] == 1
    assert st["quiz"]["hint_used"][0] is True
    assert "힌트" in st["dialog"]["temi_says"]
    assert st["quiz"]["listening"] is True
    # 힌트 뒤 정답: 10점만 (보너스 없음)
    res = await go(store, "child_say", {"text": "하늘로 떠올랐어"})
    assert events_of(res, "effect")[0]["points"] == 10
    assert store.state["quiz"]["idx"] == 1


async def test_wrong_twice_requests_reread_then_reasks(store):
    await start_book(store)
    await go(store, "child_say", {"text": "몰라"})
    await go(store, "child_say", {"text": "진짜 몰라"})
    st = store.state
    assert st["quiz"]["reread_requested"] is True
    assert st["quiz"]["listening"] is False
    assert "다시 읽어볼까" in st["dialog"]["temi_says"]
    # 답을 말해도 채점하지 않음
    await go(store, "child_say", {"text": "하늘로 떠올랐어"})
    assert store.state["quiz"]["idx"] == 0
    await go(store, "reread_done")
    st = store.state
    assert st["quiz"]["reread_requested"] is False and st["quiz"]["listening"] is True
    assert "1번 문제" in st["dialog"]["temi_says"]
    await go(store, "child_say", {"text": "하늘로 떠올랐어"})
    assert store.state["quiz"]["idx"] == 1


async def test_request_hint_button(store):
    await start_book(store)
    await go(store, "request_hint")
    assert store.state["quiz"]["hint_used"][0] is True
    assert store.state["dialog"]["temi_says"].startswith("힌트")


async def test_three_correct_finishes_quest(store):
    await start_book(store)
    for ans in ("하늘로 둥실", "구름이야", "버스에 갇힌 아빠"):
        await go(store, "child_say", {"text": ans})
    q = quest(store, "q_book")
    assert q["status"] == "done"
    # 30 + 힌트없음 9 + 스스로 시작 5 + 마감 전 5 = 49
    assert q["points_earned"] == 49
    assert store.state["phase"] == "quest_select"


async def test_unregistered_book_creates_approval(store):
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    await go(store, "supplies_choose", {"how": "none"})
    await go(store, "choose_quest", {"quest_id": "q_book"})
    await go(store, "start_quest", {"quest_id": "q_book"})
    await go(store, "present_book", {"title": "수박 수영장"}, role="sim")
    st = store.state
    assert st["quiz"]["cover_verified"] is False
    ap = st["parent"]["approvals"][0]
    assert ap["type"] == "new_book_quest" and ap["status"] == "pending"
    assert "엄마한테 물어볼게" in st["dialog"]["temi_says"]
    await go(store, "approve", {"approval_id": ap["id"], "decision": "approved"}, role="parent")
    titles = [q.get("book_title") for q in store.state["quests"]]
    assert "수박 수영장" in titles
