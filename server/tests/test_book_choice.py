"""독서 퀴즈 책 고르기·아이가 원하는 책 (SPEC 4.4.2, 2026-12-18 사용자 결정).

- 기본 고르기: 『80일 세계일주』·『구름빵』 — 시작하면 Temi 가 묻고 말·버튼·표지로 고른다.
- 원하면 승인: 『산타가 어렸을 때』·『수박 수영장』 — 말이나 표지로 원하면 부모 승인 요청, 승인되면 그 책 퀴즈 퀘스트(30점).
- 퀴즈는 한국어로만. 영어책은 우리가 쓴 한국어 문항, 쪽수 없음.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import book_catalog, quiz_options, story_books
from app.llm import AnthropicLLM, MockLLM
from app.vision import match_registered
from tests.conftest import arrive, events_of, go, quest, vision_on

WORLD, CLOUD, SANTA, MELON = "80일 세계일주", "구름빵", "산타가 어렸을 때", "수박 수영장"
CHOOSE_LINE = "『80일 세계일주』랑 『구름빵』 중에 뭐 읽을래?"
ENGLISH_SENTENCE = re.compile(r"[A-Za-z]{2,}")


def says(res):
    return [e["text"] for e in events_of(res, "say")]


async def say(store, text):
    return await go(store, "child_say", {"text": text})


async def start_choosing(store):
    """귀가 → 독서 퀴즈 카드 → 시작: 고를 책을 묻는 데까지."""
    await arrive(store)
    if store.state["refusal"]["pending_suggestion"]:
        await go(store, "answer_suggestion", {"accept": True})
    await go(store, "choose_quest", {"quest_id": "q_book"})
    return await go(store, "start_quest", {"quest_id": "q_book"})


async def approve_first(store, decision="approved"):
    ap = store.state["parent"]["approvals"][0]
    return await go(store, "approve", {"approval_id": ap["id"], "decision": decision}, role="parent")


def book_approvals(store):
    return [a for a in store.state["parent"]["approvals"] if a["type"] == "new_book_quest"]


# ================================================================ 카탈로그
def test_default_catalog_and_seed_quest(store):
    titles = {b["title"]: b for b in book_catalog.defaults()}
    assert list(titles) == [WORLD, CLOUD, SANTA, MELON]
    assert [t for t, b in titles.items() if b["default_choice"]] == [WORLD, CLOUD]
    assert [t for t, b in titles.items() if b["requestable"]] == [SANTA, MELON]
    assert {b["kind"] for t, b in titles.items() if t in (CLOUD, MELON)} == {"printed"}
    q = quest(store, "q_book")
    assert q["book_choices"] == [WORLD, CLOUD] and q["book_title"] == CLOUD
    assert WORLD in q["subtitle"] and CLOUD in q["subtitle"]
    assert [b["title"] for b in store.state["books"]] == [WORLD, CLOUD, SANTA, MELON]


@pytest.mark.parametrize("raw, title", [
    ("Around the World in Eighty Days", WORLD), ("AROUND THE WORLD IN 80 DAYS", WORLD),
    ("Usborne Young Reading: Around the World in Eighty Days", WORLD), ("『80일 세계 일주』", WORLD), ("세계일주", WORLD),
    ("When Santa Was a Kid", SANTA), ("when santa was a kid!", SANTA), ("산타가 어렸을 때", SANTA),
    ("수박수영장", MELON), ("『구름 빵』", CLOUD),
    ("세계", None), ("구름빵 2", None), ("Santa", None), ("산타", None), ("", None),
])
def test_resolve_cover_titles(raw, title):
    assert book_catalog.resolve(None, raw) == title


async def test_registered_choices_match_exactly(store):
    assert match_registered("Around the World in Eighty Days", store.state) == WORLD
    assert match_registered("세계", store.state) is None          # 잘린 글자로 합치지 않는다
    assert match_registered("구름빵 2", store.state) is None


def test_config_file_replaces_defaults_and_bad_file_falls_back(tmp_path, caplog):
    good = tmp_path / "books.json"
    good.write_text('{"books": [{"id": "a", "title": "구름빵", "covers": ["구름빵"], "kind": "printed", "default_choice": true},'
                    ' {"id": "b", "title": "강아지똥", "covers": ["강아지똥"], "kind": "english", "requestable": true}]}',
                    encoding="utf-8")
    books = book_catalog.load_books(good)
    assert [b["title"] for b in books] == ["구름빵", "강아지똥"] and books[1]["requestable"] and not books[1]["default_choice"]
    for bad in ('{"books": []}', '[{"id": "Bad Id", "title": "x", "covers": ["x"], "kind": "english"}]',
                '[{"id": "x", "title": "새 책", "covers": ["새 책"], "kind": "printed", "default_choice": true}]',
                '[{"id": "x", "title": "새 책", "covers": ["새 책"], "kind": "english"}]', "{not json"):
        good.write_text(bad, encoding="utf-8")
        assert book_catalog.load_books(good) == book_catalog.defaults()
    assert "기본 책 목록" in caplog.text


def test_repo_books_json_is_valid():
    from tests.conftest import REPO_BOOKS_CONFIG
    if REPO_BOOKS_CONFIG.exists():
        books = book_catalog.read_file(REPO_BOOKS_CONFIG)
        assert any(b["default_choice"] for b in books)


# ================================================================ 시작하면 고를 책을 묻는다
async def test_start_asks_default_choice(store):
    res = await start_choosing(store)
    st = store.state
    assert says(res) == [CHOOSE_LINE]
    assert st["quiz"]["choosing"] == [WORLD, CLOUD] and st["quiz"]["book_title"] is None
    buttons = [(c["cmd"], c["payload"]) for c in st["dialog"]["choices"]]
    assert buttons == [("choose_book", {"title": WORLD}), ("choose_book", {"title": CLOUD})]
    assert st["dialog"]["listening"] is True
    assert st["robot"]["camera_on"] and any(a["action"] == "goto" and a["location"] == "reading" for a in res.robot_actions)
    await go(store, "robot_arrived", {"location": "reading"})
    assert store.state["dialog"]["temi_says"] == CHOOSE_LINE    # 도착해도 질문은 그대로


@pytest.mark.parametrize("text, picked", [
    ("세계일주", WORLD), ("80일", WORLD), ("팔십일", WORLD), ("80일 세계일주 읽을래", WORLD), ("세계 일주 할래", WORLD),
    ("Around the world", WORLD), ("영어책", WORLD), ("첫 번째", WORLD), ("첫번째 거", WORLD), ("구름빵 말고 세계일주", WORLD),
    ("구름빵", CLOUD), ("구름빵 읽을래", CLOUD), ("두 번째", CLOUD), ("두번째꺼", CLOUD), ("세계일주 싫어 구름빵 할래", CLOUD),
    ("아무거나", WORLD),
])
async def test_voice_choice_variants(store, text, picked):
    await start_choosing(store)
    calls = store.llm.calls
    res = await say(store, text)
    st = store.state
    assert st["quiz"]["choosing"] is None and st["quiz"]["book_title"] == picked and quest(store, "q_book")["book_title"] == picked
    assert len(says(res)) == 1 and f"『{picked}』" in says(res)[0] and "표지를 보여 줘" in says(res)[0]
    assert store.llm.calls == calls and st["overlay"] is None and not st["parent"]["approvals"]


async def test_button_choice(store):
    await start_choosing(store)
    await go(store, "choose_book", {"title": WORLD})
    assert store.state["quiz"]["book_title"] == WORLD and store.state["quiz"]["choosing"] is None
    with pytest.raises(ValueError):
        await go(store, "choose_book", {"title": CLOUD})       # 이미 골랐다 — 표지로는 바꿀 수 있다


async def test_choose_book_rejects_unknown_title(store):
    await start_choosing(store)
    with pytest.raises(ValueError):
        await go(store, "choose_book", {"title": SANTA})


@pytest.mark.parametrize("text, lead", [("구름빵이랑 세계일주", "한 권만 골라 줘!"), ("몰라", "천천히 골라도 돼."),
                                        ("응", "천천히 골라도 돼."), ("뭐 읽을지 모르겠어", "천천히 골라도 돼.")])
async def test_unclear_reply_asks_again(store, text, lead):
    await start_choosing(store)
    res = await say(store, text)
    assert says(res) == [f"{lead} {CHOOSE_LINE}"]
    assert store.state["quiz"]["choosing"] == [WORLD, CLOUD]
    assert [c["cmd"] for c in store.state["dialog"]["choices"]] == ["choose_book", "choose_book"]


@pytest.mark.parametrize("text", ["영어 잘 못 읽어", "첫 번째 말고"])
async def test_not_a_pick_while_choosing(store, text):
    await start_choosing(store)
    await say(store, text)
    assert store.state["quiz"]["choosing"] == [WORLD, CLOUD]


async def test_refusal_while_choosing_opens_refusal(store):
    await start_choosing(store)
    await say(store, "싫어")
    assert store.state["overlay"] == "refusal"


async def test_chat_while_choosing_keeps_question(store):
    await start_choosing(store)
    res = await say(store, "오늘 날씨 어때?")
    assert says(res)[-1].endswith(CHOOSE_LINE)
    assert [c["cmd"] for c in store.state["dialog"]["choices"]] == ["choose_book", "choose_book"]


async def test_named_at_quest_select_skips_question(store):
    await arrive(store)
    res = await say(store, "세계일주 읽을래")
    st = store.state
    assert st["active_quest_id"] == "q_book" and st["quiz"]["book_title"] == WORLD and st["quiz"]["choosing"] is None
    assert len(says(res)) == 1 and "『80일 세계일주』를 읽자" in says(res)[0]


@pytest.mark.parametrize("text, picked", [("구름빵 읽을래", CLOUD), ("싫어 세계일주 읽을래", WORLD), ("80일 할래", WORLD)])
async def test_named_while_other_offer_alive(store, text, picked):
    await arrive(store)
    assert store.state["dialog"]["pending_offer"]["quest_id"] == "q_toy"
    await say(store, text)
    assert store.state["active_quest_id"] == "q_book" and store.state["quiz"]["book_title"] == picked


async def test_offer_yes_then_choice(store):
    await arrive(store)
    await say(store, "아니")                         # 장난감 구조대 말고 → 독서 퀴즈 제안
    res = await say(store, "응")
    assert says(res) == [CHOOSE_LINE] and store.state["quiz"]["choosing"] == [WORLD, CLOUD]


# ================================================================ 표지로 고르기
@pytest.mark.parametrize("cover, picked", [("Around the World in Eighty Days", WORLD), ("구름빵", CLOUD)])
async def test_cover_selects_and_verifies(store, cover, picked):
    await start_choosing(store)
    res = await go(store, "present_book", {"title": cover}, role="sim")
    quiz = store.state["quiz"]
    assert quiz["book_title"] == picked and quiz["cover_verified"] and quiz["choosing"] is None
    assert quiz["listening"] and len(quiz["questions"]) == 3
    assert says(res)[0].startswith(f"『{picked}』 맞네!")
    if picked == WORLD:
        assert quiz["questions"] == quiz_options.attach(WORLD, story_books.questions_for(WORLD))
        assert all("page" not in row for row in quiz["questions"])


async def test_cover_after_voice_choice_switches_book(store):
    await start_choosing(store)
    await say(store, "구름빵")
    await go(store, "present_book", {"title": "AROUND THE WORLD IN 80 DAYS"}, role="sim")
    assert store.state["quiz"]["book_title"] == WORLD and store.state["quiz"]["cover_verified"]


async def test_auto_frame_known_cover_uses_registered_threshold(store):
    await start_choosing(store)
    store.llm.recognize_book_cover = _fixed_cover("When Santa Was a Kid", 0.7)
    await go(store, "book_cover", {"image_base64": "aGVsbG8=", "auto": True})
    assert [a["data"]["book_title"] for a in book_approvals(store)] == [SANTA]   # 집에 있는 책은 0.6 기준


def _fixed_cover(title, conf):
    async def fake(image_base64, registered_titles, auto=False, covers=None):
        assert covers and SANTA in covers and "When Santa Was a Kid" in covers[SANTA]
        return {"title": title, "confidence": conf, "matches_registered": False}
    return fake


# ================================================================ 아이가 원하는 책 → 부모 승인
@pytest.mark.parametrize("text, title", [
    ("산타 책 읽고 싶어", SANTA), ("When Santa Was a Kid", SANTA), ("산타가 어렸을 때 읽을래", SANTA),
    ("수박 수영장 읽을래", MELON), ("수박 책 볼래", MELON),
])
async def test_requested_book_at_select_creates_approval(store, text, title):
    await arrive(store)
    n = len(store.state["quests"])
    res = await say(store, text)
    aps = book_approvals(store)
    assert [a["title"] for a in aps] == [f"『{title}』 퀴즈를 추가할까요?"] and aps[0]["status"] == "pending"
    assert "엄마한테 물어볼게" in says(res)[0] and "30점" in aps[0]["detail"]
    assert len(store.state["quests"]) == n and store.state["phase"] == "quest_select"   # 승인 전에는 추가하지 않는다


@pytest.mark.parametrize("text", ["산타 할아버지 언제 와", "수박 먹고 싶어", "수박 수영장 재밌었어", "산타"])
async def test_not_a_book_request_at_select(store, text):
    await arrive(store)
    await say(store, text)
    assert not book_approvals(store)


async def test_request_is_not_duplicated(store):
    await arrive(store)
    await say(store, "산타 책 읽고 싶어")
    res = await say(store, "산타 책 읽고 싶어")
    assert len(book_approvals(store)) == 1 and "벌써 물어봤어" in says(res)[0]


@pytest.mark.parametrize("text, title", [("산타!", SANTA), ("수박 수영장 읽을래", MELON), ("When Santa Was a Kid", SANTA)])
async def test_requested_book_while_choosing(store, text, title):
    await start_choosing(store)
    res = await say(store, text)
    assert [a["data"]["book_title"] for a in book_approvals(store)] == [title]
    assert "엄마한테 물어볼게" in says(res)[0] and says(res)[0].endswith(CHOOSE_LINE)
    assert store.state["quiz"]["choosing"] == [WORLD, CLOUD]


async def test_requested_cover_while_choosing(store):
    await start_choosing(store)
    await go(store, "present_book", {"title": "When Santa Was a Kid"}, role="sim")
    ap = book_approvals(store)[0]
    assert ap["data"]["book_title"] == SANTA and "표지" in ap["detail"]
    assert store.state["dialog"]["temi_says"] == f"이 책은 엄마한테 물어볼게. {CHOOSE_LINE}"
    assert not store.state["quiz"]["cover_verified"]


async def test_approval_while_choosing_keeps_question(store):
    await start_choosing(store)
    await say(store, "산타!")
    res = await approve_first(store)
    assert says(res) == [f"엄마가 허락했어! 『{SANTA}』 퀴즈가 추가됐어. 그 책은 이거 하고 나서 하자. {CHOOSE_LINE}"]
    assert [c["cmd"] for c in store.state["dialog"]["choices"]] == ["choose_book", "choose_book"]
    new = store.state["quests"][-1]
    assert (new["book_title"], new["points"], new["status"], new["title"]) == (SANTA, 30, "pending", f"『{SANTA}』 퀴즈")


async def test_declined_request_adds_nothing(store):
    await arrive(store)
    await say(store, "수박 수영장 읽을래")
    n = len(store.state["quests"])
    res = await approve_first(store, "declined")
    assert says(res) == ["그 책은 다음에 하자!"] and len(store.state["quests"]) == n


async def test_approved_santa_runs_korean_quiz(store):
    vision_on(store)
    await arrive(store)
    spoken = []
    for res in [await say(store, "산타 책 읽고 싶어"), await approve_first(store)]:
        spoken += says(res)
    assert spoken[-1].endswith(f"『{SANTA}』 퀴즈부터 해볼까?")
    res = await say(store, "응")
    q = quest(store, store.state["active_quest_id"])
    assert q["book_title"] == SANTA and store.state["quiz"]["choosing"] is None
    assert says(res) == [f"좋아, 『{SANTA}』를 읽자! 다 읽으면 '다 읽었어!' 하고 표지를 보여 줘."]      # 읽는 단계부터 (SPEC 4.4.4)
    spoken += says(res)
    res = await go(store, "present_book", {"title": "When Santa Was a Kid"}, role="sim")
    spoken += says(res)
    assert store.state["quiz"]["questions"] == story_books.questions_for(SANTA)
    for text in ("몰라", "어린 산타는 장난꾸러기였어", "썰매 타는 장면이 재밌었어", "선물을 나눠 주고 끝났어"):
        spoken += says(await say(store, text))
    assert q["id"] and quest(store, q["id"])["status"] == "done" and store.state["quiz"]["correct"] == 3
    assert not [line for line in spoken if ENGLISH_SENTENCE.search(line)], spoken    # 한국어로만 (SPEC 4.4.2)


async def test_approved_melon_quest_starts_by_name(store):
    await arrive(store)
    await say(store, "수박 수영장 읽을래")
    await approve_first(store)
    await say(store, "수박 수영장 할래")
    q = quest(store, store.state["active_quest_id"])
    assert q["book_title"] == MELON and q["id"] != "q_book"


async def test_world_quiz_is_korean_and_server_owned(store):
    await start_choosing(store)
    spoken = says(await say(store, "세계일주"))
    spoken += says(await go(store, "present_book", {"title": "Around the World in Eighty Days"}, role="sim"))
    answers = ["몰라", "친구들이랑 내기를 했어", "코끼리", "졌어", "몰라", "다 읽었어", "동쪽으로 가서 하루를 벌어서 이겼어"]
    for text in answers:
        spoken += says(await say(store, text))
    assert quest(store, "q_book")["status"] == "done" and store.state["quiz"]["correct"] == 3
    assert any("그 부분만 다시 읽어볼까?" in line for line in spoken)
    assert not [line for line in spoken if ENGLISH_SENTENCE.search(line)], spoken
    assert not [line for line in spoken if "쪽을" in line], spoken                          # 쪽수 없음 — "그 부분만"


# ================================================================ 모의 채점
@pytest.mark.parametrize("idx, answer, ok", [
    (0, "친구들이랑 내기해서", True), (0, "놀러 가고 싶어서", False), (1, "코끼리", True), (1, "말", False),
    (2, "이겼어", True), (2, "졌어", False), (2, "동쪽으로 돌아서 하루를 벌었어", True),
])
async def test_mock_grades_world(idx, answer, ok):
    q = story_books.questions_for(WORLD)[idx]
    assert (await MockLLM().grade_answer(q["q"], q["ref"], answer, WORLD))["correct"] is ok


@pytest.mark.parametrize("answer, ok", [("산타는 장난꾸러기였어", True), ("착했어", True), ("몰라", False), ("응", False),
                                        ("기억 안 나", False), ("그냥", False), ("재미있는 게 없어", True)])
def test_open_question_effort(answer, ok):
    assert story_books.effort_answer(answer) is ok


# ================================================================ Anthropic 어댑터: 표현만 고르고, 실패하면 정해 둔 문항
@pytest.fixture
def adapter():
    llm = AnthropicLLM("test", "test-model", "test-fast")
    llm._client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock()))
    return llm


def reply(data):
    return SimpleNamespace(content=[SimpleNamespace(type="tool_use", name="emit", input=data)])


@pytest.mark.parametrize("title", [WORLD, SANTA])
async def test_adapter_story_quiz_uses_fixed_korean_forms(adapter, title):
    send = adapter._client.messages.create
    topics = story_books.TOPICS[title]
    picked = {f"q{i}": t.questions[2] for i, t in enumerate(topics, 1)}
    send.return_value = reply(picked)
    summary = book_catalog.find(None, title)["summary"]
    result = await adapter.generate_quiz(f"『{title}』", summary)
    assert result["questions"] == story_books.questions_for(title, list(picked.values())) and adapter.status == "ok"
    request = send.call_args.kwargs
    schema = request["tools"][0]["input_schema"]
    assert [schema["properties"][k]["enum"] for k in picked] == [list(t.questions) for t in topics]
    text = request["messages"][0]["content"]
    assert summary in text and "영어 문장을 쓰지 마" in text
    send.return_value = reply({"correct": True, "feedback": "Great job!", "hint": "Look again"})
    grade = await adapter.grade_answer(picked["q1"], "아무 참조", "대답", title)
    assert grade == {"correct": True, "feedback": "", "hint": topics[0].hint}     # 말은 서버가 — 영어 feedback 을 쓰지 않는다
    grading = send.call_args.kwargs["messages"][0]["content"]
    assert ("열린 질문" in grading) is topics[0].open


@pytest.mark.parametrize("title", [WORLD, SANTA])
@pytest.mark.parametrize("bad", ["timeout", "outside"])
async def test_adapter_story_failure_uses_fixed_questions(adapter, title, bad):
    send = adapter._client.messages.create
    if bad == "timeout":
        send.side_effect = TimeoutError()
    else:
        send.return_value = reply({"q1": "What did Fogg do?", "q2": "x", "q3": "y"})
    result = await adapter.generate_quiz(title, None)
    assert result["questions"] == story_books.questions_for(title) and adapter.status == "error"
    q = story_books.questions_for(title)[1]
    send.side_effect = TimeoutError()
    good = "코끼리" if title == WORLD else "썰매 타는 장면"
    assert (await adapter.grade_answer(q["q"], q["ref"], good, title))["correct"] is True
    assert (await adapter.grade_answer(q["q"], q["ref"], "몰라", title))["correct"] is False


async def test_state_rebuilds_story_questions_from_untrusted_llm(store):
    rows = story_books.questions_for(WORLD)
    rows[0] = dict(rows[0], ref="엉뚱한 답", hint="엉뚱한 힌트", page=3)
    store.llm.generate_quiz = AsyncMock(return_value={"questions": rows})
    await start_choosing(store)
    await go(store, "present_book", {"title": "Around the World in Eighty Days"}, role="sim")
    assert store.state["quiz"]["questions"] == quiz_options.attach(WORLD, story_books.questions_for(WORLD))


async def test_mock_recognize_accepts_covers_and_signature_matches():
    res = await MockLLM().recognize_book_cover("aGVsbG8=", [CLOUD], covers={WORLD: ["Around the World in Eighty Days"]})
    assert res["title"] == CLOUD


async def test_question_comes_back_after_safety_hold(store):
    await start_choosing(store)
    await go(store, "robot_arrived", {"location": "reading"})
    store.clock.advance(seconds=10)
    await go(store, "impact", {"g": 4.0}, role="sim")   # 서 있을 때 1단계 (최소 3.5g · 큰 충격 6.0g, SPEC 4.8)
    assert store.state["overlay"] == "safety_hold"
    res = await go(store, "impact_response", {"choice": "playing"})
    assert store.state["overlay"] is None and says(res)[-1].endswith(CHOOSE_LINE)
    assert [c["cmd"] for c in store.state["dialog"]["choices"]] == ["choose_book", "choose_book"]
    assert store.state["quiz"]["choosing"] == [WORLD, CLOUD]


async def test_parent_book_change_drops_choices(store):
    await go(store, "upsert_quest", {"quest": {"id": "q_book", "book_title": "강아지똥"}}, role="parent")
    q = quest(store, "q_book")
    assert "book_choices" not in q and q["subtitle"] == "『강아지똥』을 읽고 퀴즈 3문제"
    await start_choosing(store)
    assert store.state["quiz"]["choosing"] is None and store.state["quiz"]["book_title"] == "강아지똥"


@pytest.mark.skipif(not shutil.which("node"), reason="node 미설치")
async def test_temi_cover_stage_shows_choices(store):
    await start_choosing(store)
    web = Path(__file__).resolve().parents[2] / "web" / "temi"
    script = """
const assert = require('node:assert/strict');
global.window = { TemiScreens: {}, TemiUI: {esc: x => x, activeQuest: s => s.quests.find(q => q.id === s.active_quest_id),
                     face: () => '', icon: () => '', miniChip: () => '',
                     choiceButtons: s => s.dialog.choices.map(c => `<b data-cmd="${c.cmd}">${c.label}</b>`).join('')} };
require('./screens/reading_quiz.js');
const s = JSON.parse(process.argv[1]);
const html = window.TemiScreens.reading_quiz.render(s, {camSource: 'none'}).html;
assert.match(html, /80일 세계일주 · 구름빵/);
assert.equal((html.match(/data-cmd="choose_book"/g) || []).length, 2);
assert.match(html, /중에 뭐 읽을래/);
"""
    subprocess.run(["node", "-e", script, json.dumps(store.state, ensure_ascii=False)], cwd=web, check=True)
