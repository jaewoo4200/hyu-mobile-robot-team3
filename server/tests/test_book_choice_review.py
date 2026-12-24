"""독서 퀴즈 책 고르기 리뷰 반영 (SPEC 4.4.3, 2026-12-18).

- 자동 표지 프레임은 같은 책에 한 번만 말하고, '나중에'·거절한 요청을 되살리지 않는다. 같은 책 퀘스트는 두 번 만들지 않는다.
- 말·버튼으로 고른 책은 '다 읽었어' 전까지 자동 표지 인식을 쉰다(읽기 전에 퀴즈가 시작되지 않게).
- 고르는 중의 짧은 별명('산타'·'수박')은 원하는 말이 있거나 이름만 대답했을 때만 승인 요청.
"""
import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app import book_catalog, story_books
from app.llm import MockLLM
from tests.conftest import REPO_BOOKS_CONFIG, arrive, go, quest, vision_on
from tests.test_book_choice import (CHOOSE_LINE, CLOUD, MELON, SANTA, WORLD, _fixed_cover, approve_first, book_approvals,
                                    say, says, start_choosing)

AUTO = {"image_base64": "aGVsbG8=", "auto": True}
JPEG = b"\xff\xd8\xff\xe0fake-jpeg"


async def auto_frame(store):
    return await go(store, "book_cover", AUTO)


async def drain(store):
    """put_camera_frame 이 뒤에서 부른 표지 인식(LLM)이 끝날 때까지."""
    while store._bg:
        await asyncio.gather(*list(store._bg))


def live_book_requests(store):
    return [(a["id"], a["status"]) for a in book_approvals(store)]


# ================================================================ 자동 프레임: 같은 책에 한 번만, 거절·나중에 뒤 다시 묻지 않기
async def test_auto_known_cover_speaks_once_while_choosing(store):
    await start_choosing(store)
    store.llm.recognize_book_cover = _fixed_cover("When Santa Was a Kid", 0.7)
    spoken = [says(await auto_frame(store)) for _ in range(4)]
    assert spoken[0] == [f"이 책은 엄마한테 물어볼게. {CHOOSE_LINE}"]
    assert spoken[1:] == [[], [], []]                                     # 2.5초마다 되풀이하지 않는다
    assert len(book_approvals(store)) == 1


@pytest.mark.parametrize("decision", ["declined", "later"])
async def test_auto_frame_does_not_reopen_answered_request(store, decision):
    await start_choosing(store)
    store.llm.recognize_book_cover = _fixed_cover("When Santa Was a Kid", 0.9)
    await auto_frame(store)
    await approve_first(store, decision)
    res = await auto_frame(store)
    assert says(res) == [] and live_book_requests(store) == [(book_approvals(store)[0]["id"], decision)]
    assert not [e for e in res.events if e.get("kind") == "notify" and e.get("title") == "새 책"]


async def test_auto_frame_after_decline_in_new_stage_stays_quiet(store):
    """다른 독서 단계에서도 부모가 거절한 책은 자동 프레임으로 다시 묻지 않는다 (손으로 보여 주면 다시 묻는다)."""
    await start_choosing(store)
    store.llm.recognize_book_cover = _fixed_cover("When Santa Was a Kid", 0.9)
    await auto_frame(store)
    await approve_first(store, "declined")
    store.state["quiz"]["covers_said"] = []                               # 새 표지 단계처럼
    await auto_frame(store)
    assert [a["status"] for a in book_approvals(store)] == ["declined"]
    res = await go(store, "present_book", {"title": "When Santa Was a Kid"}, role="sim")
    assert [a["status"] for a in book_approvals(store)] == ["pending", "declined"]
    assert says(res)[-1] == f"이 책은 엄마한테 물어볼게. {CHOOSE_LINE}"


async def test_manual_cover_repeat_says_already_asked(store):
    await start_choosing(store)
    await go(store, "present_book", {"title": "When Santa Was a Kid"}, role="sim")
    res = await go(store, "present_book", {"title": "When Santa Was a Kid"}, role="sim")
    assert says(res)[-1] == f"『{SANTA}』는 엄마한테 벌써 물어봤어. 조금만 기다려 줘! {CHOOSE_LINE}"
    assert len(book_approvals(store)) == 1


# ================================================================ '나중에' 뒤 다시 원함 · 같은 책 두 번 승인
async def test_later_request_is_not_duplicated(store):
    await arrive(store)
    await say(store, "산타 책 읽고 싶어")
    await approve_first(store, "later")
    res = await say(store, "산타 책 읽고 싶어")
    assert len(book_approvals(store)) == 1 and "벌써 물어봤어" in says(res)[0]


async def test_approving_same_book_twice_adds_one_quest(store):
    await arrive(store)
    await say(store, "산타 책 읽고 싶어")
    first = book_approvals(store)[0]
    copy = dict(first, id="a_dup", data=dict(first["data"]))               # 예전에 생긴 같은 책 요청 두 장
    store.state["parent"]["approvals"].append(copy)
    await go(store, "approve", {"approval_id": first["id"], "decision": "approved"}, role="parent")
    res = await go(store, "approve", {"approval_id": "a_dup", "decision": "approved"}, role="parent")
    santa = [q for q in store.state["quests"] if q.get("book_title") == SANTA]
    assert len(santa) == 1 and says(res) == []
    assert any(e.get("kind") == "notify" and "이미 있어요" in e.get("body", "") for e in res.events)


# ================================================================ 고르는 중의 짧은 별명
@pytest.mark.parametrize("text", ["수박 먹고 싶어", "수박 좋아", "산타 언제 와", "산타 올까?"])
async def test_short_alias_chat_while_choosing_is_not_a_request(store, text):
    await start_choosing(store)
    res = await say(store, text)
    assert not book_approvals(store) and store.state["quiz"]["choosing"] == [WORLD, CLOUD]
    assert says(res)[-1].endswith(CHOOSE_LINE)


@pytest.mark.parametrize("text, title", [("산타요", SANTA), ("응 산타", SANTA), ("수박!", MELON), ("산타 책", SANTA)])
async def test_bare_short_alias_while_choosing_is_a_request(store, text, title):
    await start_choosing(store)
    await say(store, text)
    assert [a["data"]["book_title"] for a in book_approvals(store)] == [title]


def test_bare_title_helper():
    found = book_catalog.named_books(None, "수박 좋아", short_ok=True)
    assert not book_catalog.bare_title("수박 좋아", found)
    assert book_catalog.bare_title("수박요", book_catalog.named_books(None, "수박요", short_ok=True))


# ================================================================ 고른 책을 읽는 동안 자동 표지 인식 쉬기
async def test_voice_pick_pauses_auto_cover_until_read(store):
    vision_on(store)
    await start_choosing(store)
    res = await say(store, "구름빵")
    assert "'다 읽었어!'" in says(res)[0] and store.state["quiz"]["reading_book"] is True
    assert not store.cover_stage_open()
    store.llm.recognize_book_cover = _fixed_cover(CLOUD, 0.9)
    calls = store.llm.calls
    await auto_frame(store)
    assert not store.state["quiz"]["cover_verified"] and store.llm.calls == calls     # 자동 프레임은 LLM 도 부르지 않는다
    res = await say(store, "구름빵 다 읽었어")
    assert says(res) == ["다 읽었구나! 이제 표지를 보여 줘. 화면 네모 안에 표지가 보이게 들어 줘."]
    assert store.state["quiz"]["reading_book"] is False and store.cover_stage_open()
    await auto_frame(store)
    assert store.state["quiz"]["cover_verified"] and len(store.state["quiz"]["questions"]) == 3


async def test_not_yet_read_keeps_reading(store):
    await start_choosing(store)
    await go(store, "choose_book", {"title": WORLD})
    await say(store, "아직 다 못 읽었어")
    assert store.state["quiz"]["reading_book"] is True


async def test_reading_done_button(store):
    await start_choosing(store)
    with pytest.raises(ValueError):
        await go(store, "reading_done")                                   # 고르기 전에는 거부
    await go(store, "choose_book", {"title": WORLD})
    await go(store, "reading_done")
    assert store.state["quiz"]["reading_book"] is False
    with pytest.raises(ValueError):
        await go(store, "reading_done")


async def test_late_auto_result_during_reading_is_dropped(store):
    """말로 고르기 전에 보낸 프레임의 결과가 고른 뒤에 와도 퀴즈를 시작하지 않는다."""
    await start_choosing(store)
    await say(store, "구름빵")
    await go(store, "llm_recognize_book_cover", {"result": {"title": CLOUD, "confidence": 0.9}, "ctx": {"auto": True}}, role="llm")
    assert not store.state["quiz"]["cover_verified"]


async def test_auto_cover_while_choosing_picks_without_quiz(store):
    await start_choosing(store)
    store.llm.recognize_book_cover = _fixed_cover("Around the World in Eighty Days", 0.6)
    res = await auto_frame(store)
    quiz = store.state["quiz"]
    assert quiz["book_title"] == WORLD and quiz["choosing"] is None and quiz["reading_book"] is True
    assert not quiz["cover_verified"] and "읽자!" in says(res)[0]


async def test_manual_cover_during_reading_still_verifies(store):
    await start_choosing(store)
    await say(store, "구름빵")
    await go(store, "present_book", {"title": CLOUD}, role="sim")
    assert store.state["quiz"]["cover_verified"] and store.state["quiz"]["reading_book"] is False


async def test_pi_frames_pause_while_reading(store):
    await start_choosing(store)
    store.llm.recognize_book_cover = _fixed_cover("When Santa Was a Kid", 0.1)
    assert await store.put_camera_frame(JPEG) is True
    await drain(store)
    await say(store, "구름빵")
    store._last_auto_cover = 0.0
    assert await store.put_camera_frame(JPEG) is False
    await say(store, "다 읽었어")
    store._last_auto_cover = 0.0
    assert await store.put_camera_frame(JPEG) is True


async def test_named_at_select_starts_reading_stage(store):
    await arrive(store)
    await say(store, "세계일주 읽을래")
    assert store.state["quiz"]["reading_book"] is True and not store.cover_stage_open()


async def test_single_book_quest_starts_with_reading_step(store):
    """고를 책이 없는 독서 퀴즈(부모가 정한 책)도 읽는 단계부터 — 다 읽어야 표지 단계 (SPEC 4.4.4 리뷰 반영)."""
    await go(store, "upsert_quest", {"quest": {"id": "q_book", "book_title": "강아지똥"}}, role="parent")
    await start_choosing(store)
    assert store.state["quiz"]["reading_book"] is True and not store.cover_stage_open()
    await go(store, "reading_done")
    assert store.state["quiz"]["reading_book"] is False and store.cover_stage_open()


# ================================================================ 전화 제안 거절 뒤 고르기 질문
@pytest.mark.parametrize("by_button", [False, True])
async def test_call_offer_decline_restores_book_question(store, by_button):
    await start_choosing(store)
    await say(store, "엄마한테 물어봐도 돼?")
    assert store.state["dialog"]["pending_offer"]["kind"] == "call"
    res = await (go(store, "offer_answer", {"accept": False}) if by_button else say(store, "아니"))
    assert says(res) == [f"알겠어! 그럼 계속하자. {CHOOSE_LINE}"]
    assert [c["cmd"] for c in store.state["dialog"]["choices"]] == ["choose_book", "choose_book"]


# ================================================================ 퀘스트 고르기의 "A 싫어 B 할래"
@pytest.mark.parametrize("text, picked", [("구름빵 싫어 세계일주 할래", WORLD), ("세계일주 싫어 구름빵 할래", CLOUD),
                                          ("구름빵 싫어 세계일주 읽을래", WORLD)])
async def test_book_swap_with_refusal_word_at_select(store, text, picked):
    await arrive(store)
    await say(store, text)
    st = store.state
    assert st["overlay"] is None and st["active_quest_id"] == "q_book" and st["quiz"]["book_title"] == picked


async def test_single_book_refusal_at_select_still_refuses(store):
    await arrive(store)
    await say(store, "구름빵 싫어")
    assert store.state["overlay"] == "refusal"


# ================================================================ 독서 퀴즈가 끝난 뒤의 다른 고를 책
async def finish_world_quiz(store):
    await start_choosing(store)
    await say(store, "세계일주")
    await go(store, "present_book", {"title": "Around the World in Eighty Days"}, role="sim")
    for text in ("친구들이랑 내기를 했어", "코끼리", "동쪽으로 가서 하루를 벌어서 이겼어"):
        await say(store, text)
    assert quest(store, "q_book")["status"] == "done" and store.state["phase"] == "quest_select"


async def test_unread_choice_after_quiz_done(store):
    await finish_world_quiz(store)
    res = await say(store, "구름빵 읽을래")
    assert says(res)[0].startswith("독서 퀴즈는 오늘 벌써 했어!")
    res = await go(store, "present_book", {"title": CLOUD}, role="sim")
    assert says(res)[-1] == "독서 퀴즈는 오늘 벌써 했어!"
    res = await say(store, "세계일주 읽을래")
    assert says(res)[0].startswith(f"『{WORLD}』는 오늘 벌써 했어!")


# ================================================================ 표지 이름 맞추기 · 모의 채점 · 책 요약
@pytest.mark.parametrize("raw, title", [
    ("Peppa Pig Around the World", None), ("Around the World Cookbook", None),
    ("Usborne Young Reading: Around the World in Eighty Days", WORLD), ("Around the world", WORLD),
    ("Peppa Pig Around the World in 80 Days", WORLD),
])
def test_resolve_contains_only_long_covers(raw, title):
    assert book_catalog.resolve(None, raw) == title


@pytest.mark.parametrize("answer, ok", [
    ("안 이겼어", False), ("못 이겼어", False), ("이겼는지 몰라", False), ("안이겼어", False), ("몰라 이겼나?", False),
    ("이긴 거 아니야", False), ("이겼나?", False), ("이겼어", True), ("내기에서 이겼어", True), ("안 졌어 이겼어", True),
])
async def test_mock_grading_ignores_negated_keywords(answer, ok):
    q = story_books.questions_for(WORLD)[2]
    assert story_books.mock_correct(story_books.find_topic(WORLD, q["q"]), answer) is ok
    assert (await MockLLM().grade_answer(q["q"], q["ref"], answer, WORLD))["correct"] is ok


def test_santa_summary_has_no_unverified_facts():
    summaries = [book_catalog.find(None, SANTA)["summary"]]
    if REPO_BOOKS_CONFIG.exists():
        summaries.append(next(b for b in book_catalog.read_file(REPO_BOOKS_CONFIG) if b["title"] == SANTA)["summary"])
    for text in summaries:
        assert "4장" not in text and "그림책" not in text and "확인하지 못했다" in text


# ================================================================ Temi 화면: 읽는 중
@pytest.mark.skipif(not shutil.which("node"), reason="node 미설치")
async def test_temi_reading_stage_screen(store):
    await start_choosing(store)
    await say(store, "구름빵")
    web = Path(__file__).resolve().parents[2] / "web" / "temi"
    script = """
const assert = require('node:assert/strict');
global.window = { TemiScreens: {}, TemiUI: {esc: x => x, activeQuest: s => s.quests.find(q => q.id === s.active_quest_id),
                     face: () => '', icon: () => '', miniChip: () => '',
                     choiceButtons: s => s.dialog.choices.map(c => `<b data-cmd="${c.cmd}">${c.label}</b>`).join('')} };
require('./screens/reading_quiz.js');
const s = JSON.parse(process.argv[1]);
const out = window.TemiScreens.reading_quiz.render(s, {camSource: 'local', cover: {tries: 0, exhausted: false}});
assert.equal(out.camera, null);
assert.equal(out.coverStage, false);
assert.equal((out.html.match(/data-cmd="reading_done"/g) || []).length, 1);
assert.match(out.html, /구름빵/);
"""
    subprocess.run(["node", "-e", script, json.dumps(store.state, ensure_ascii=False)], cwd=web, check=True)
