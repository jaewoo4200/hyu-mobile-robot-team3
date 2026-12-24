"""두 시연판의 본문 출제와 인쇄 진행표 기준 힌트·재독 회귀 시험."""
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import picture_books as books
from app import quiz_options
from app.llm import AnthropicLLM, MockLLM
from app.vision import match_registered
from tests.conftest import arrive, events_of, go, quest, start_book


GUIDE = {
    "구름빵": [(4, "하늘로 둥실 떠올랐어요."), (2, "구름을 가져왔어요."), (6, "버스에 갇힌 아빠한테요.")],
    "수박 수영장": [(3, "수박 속에서 수영했어요."), (5, "수박 씨앗을 탔어요."), (1, "여름이에요.")],
}


async def test_all_six_reread_and_retry(store):
    await arrive(store)
    for title, answers in GUIDE.items():
        qid = next(q["id"] for q in store.state["quests"] if q.get("book_title") == title)
        await go(store, "choose_quest", {"quest_id": qid})
        await go(store, "start_quest", {"quest_id": qid})
        await go(store, "robot_arrived", {"location": "reading"})
        if title == "구름빵":
            await go(store, "present_book", {"title": "수박 수영장"}, role="sim")
            ap = store.state["parent"]["approvals"][0]
            await go(store, "approve", {"approval_id": ap["id"], "decision": "approved"}, role="parent")
        await go(store, "present_book", {"title": title.replace(" ", "")}, role="sim")
        assert store.state["quiz"]["book_title"] == title
        for i, (page, answer) in enumerate(answers):
            row = store.state["quiz"]["questions"][i]
            assert row["page"] == page
            await go(store, "child_say", {"text": "몰라"})
            assert row["hint"] in store.state["dialog"]["temi_says"]
            assert not store.state["quiz"]["reread_requested"]
            res = await go(store, "child_say", {"text": "잘 모르겠어"})
            assert f"책 {page}쪽을 다시 읽어볼까?" in events_of(res, "say")[-1]["text"]
            assert store.state["quiz"]["reread_requested"]
            assert not store.state["quiz"]["listening"] and not store.state["dialog"]["listening"]
            assert store.state["dialog"]["choices"][0]["cmd"] == "reread_done"
            # 본문을 소리 내어 읽는 중에는 채점하지 않는다.
            await go(store, "child_say", {"text": answer})
            assert store.state["quiz"]["idx"] == i and store.state["quiz"]["correct"] == i
            if i == 1:
                await go(store, "child_say", {"text": "다 읽었어"})
            else:
                await go(store, "reread_done")
            assert store.state["quiz"]["listening"] and not store.state["quiz"]["reread_requested"]
            assert quiz_options.ask_text(row) in store.state["dialog"]["temi_says"]
            res = await go(store, "child_say", {"text": answer})
            assert events_of(res, "effect")[0]["points"] == 10
        assert quest(store, qid)["status"] == "done"


async def test_manual_reread_and_cover_match(store):
    await start_book(store)
    assert match_registered("『구름 빵』", store.state) == "구름빵"
    assert match_registered("구름빵 2", store.state) is None
    assert match_registered("구름", store.state) is None
    await go(store, "reread_request")
    assert "4쪽" in store.state["dialog"]["temi_says"]
    assert store.state["quiz"]["wrong_count"] == [0, 0, 0]
    await go(store, "reread_done")
    assert store.state["quiz"]["idx"] == 0


async def test_two_new_attempts_after_rereading(store):
    await start_book(store)
    for cycle in (1, 2):
        await go(store, "child_say", {"text": "모르겠어"})
        assert "힌트" in store.state["dialog"]["temi_says"]
        await go(store, "child_say", {"text": "몰라"})
        assert "4쪽" in store.state["dialog"]["temi_says"]
        await go(store, "child_say", {"text": "아직 다 안 읽었어"})
        assert store.state["quiz"]["reread_requested"]
        assert store.state["quiz"]["wrong_count"][0] == 2 * cycle
        await go(store, "reread_done")
    res = await go(store, "child_say", {"text": "하늘로 떠올랐어"})
    assert events_of(res, "effect")[0]["points"] == 10


async def test_other_books_have_no_invented_page(store):
    await arrive(store)
    await go(store, "upsert_quest", {"quest": {"type": "reading_quiz", "title": "독서",
             "book_title": "새 그림책", "points": 30, "deadline": "18:30"}}, role="parent")
    qid = next(q["id"] for q in store.state["quests"] if q.get("book_title") == "새 그림책")
    await go(store, "choose_quest", {"quest_id": qid})
    await go(store, "start_quest", {"quest_id": qid})
    await go(store, "present_book", {"title": "새 그림책"}, role="sim")
    await go(store, "reread_request")
    assert "그 부분만 다시" in store.state["dialog"]["temi_says"]
    assert "쪽" not in store.state["dialog"]["temi_says"]


@pytest.fixture
def adapter():
    # _emit 도구 스키마까지 실행하고 외부 요청만 모의 응답으로 대체한다.
    llm = AnthropicLLM("test", "test-model", "test-fast")
    llm._client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock()))
    return llm


def reply(data):
    return SimpleNamespace(content=[SimpleNamespace(type="tool_use", name="emit", input=data)])


@pytest.mark.parametrize("title", GUIDE)
@pytest.mark.parametrize("form", [0, 1, 2])
async def test_printed_adapter_uses_only_printed_pages(adapter, title, form):
    send = adapter._client.messages.create
    choices = {f"q{i}": t.questions[form] for i, t in enumerate(books.TOPICS[title], 1)}
    send.return_value = reply(choices)
    result = await adapter.generate_quiz("『" + title.replace(" ", "") + "』", "잘못된 줄거리")
    assert result["questions"] == books.questions_for(title, list(choices.values()))
    assert adapter.status == "ok"
    request = send.call_args.kwargs
    text = request["messages"][0]["content"]
    assert books.numbered_text(title) in text and "잘못된 줄거리" not in text
    schema = request["tools"][0]["input_schema"]
    assert not schema["additionalProperties"] and schema["required"] == list(choices)
    for i, topic in enumerate(books.TOPICS[title], 1):
        assert schema["properties"][f"q{i}"]["enum"] == list(topic.questions)
        send.return_value = reply({"correct": True, "feedback": "다른 문제", "hint": "가짜 힌트"})
        grade = await adapter.grade_answer(choices[f"q{i}"], "잘못된 답", GUIDE[title][i - 1][1], title)
        assert grade == {"correct": True, "feedback": "", "hint": topic.hint}
        grading = send.call_args.kwargs["messages"][0]["content"]
        assert books.PAGES[title][topic.page - 1] in grading and "잘못된 답" not in grading
        assert all(line not in grading for j, line in enumerate(books.PAGES[title], 1) if j != topic.page)


@pytest.mark.parametrize("bad", ["outside", "missing", "timeout"])
async def test_adapter_invalid_or_timeout_uses_guide(adapter, bad):
    send = adapter._client.messages.create
    if bad == "timeout":
        send.side_effect = TimeoutError()
    else:
        data = {f"q{i}": t.questions[1] for i, t in enumerate(books.TOPICS["구름빵"], 1)}
        if bad == "outside":
            data["q2"] = "아빠 회사의 이름은?"
        else:
            del data["q2"]
        send.return_value = reply(data)
    result = await adapter.generate_quiz("구름빵", None)
    assert result["questions"] == books.questions_for("구름빵")
    assert adapter.status == "error"


@pytest.mark.parametrize("bad_question", [False, True])
async def test_state_rebuilds_untrusted_fields(store, bad_question):
    rows = books.questions_for("구름빵")
    rows[0].update(page=999, ref="달", hint="엉뚱한 단서")
    if bad_question:
        rows[1]["q"] = books.TOPICS["수박 수영장"][1].questions[0]
    store.llm.generate_quiz = AsyncMock(return_value={"questions": rows})
    await start_book(store)
    assert store.state["quiz"]["questions"] == quiz_options.attach("구름빵", books.questions_for("구름빵"))


async def test_mock_does_not_accept_location_instead_of_person_or_seed():
    for title, index, wrong in [("구름빵", 2, "버스"), ("수박 수영장", 1, "수박")]:
        q = books.questions_for(title)[index]
        assert not (await MockLLM().grade_answer(q["q"], q["ref"], wrong, title))["correct"]


@pytest.mark.skipif(not shutil.which("node"), reason="node 미설치")
def test_temi_mock_pages_and_reread_button():
    web = Path(__file__).resolve().parents[2] / "web" / "temi"
    script = """
const assert = require('node:assert/strict');
global.window = { TemiScreens: {}, TemiUI: {esc: x => x, activeQuest: s => s.quests[1],
                     face: () => '', icon: () => '', miniChip: () => '', choiceButtons: () => ''} };
require('./mock.js');
require('./screens/reading_quiz.js');
const client = window.TemiMock.create();
const render = () => window.TemiScreens.reading_quiz.render(client.state, {listening:true}).html;
const books = JSON.parse(process.argv[1]);
for (const preset of ['a', '14']) {
  client.loadPreset(preset);
  const quiz = client.state.quiz;
  assert.deepEqual(quiz.questions, books[quiz.book_title]);
}
client.loadPreset('d');
assert.match(render(), /class="reread-page">4쪽/);
assert.doesNotMatch(render(), /듣고 있어요/);
client.cmd('reread_done');
assert.doesNotMatch(render(), /reread-page/);
client.cmd('child_say', {text:'하늘로 떠올랐어요'});
client.cmd('child_say', {text:'몰라'}).cmd('child_say', {text:'몰라'});
assert.match(render(), /class="reread-page">2쪽/);
assert.match(render(), /data-cmd="reread_done"/);
assert.match(client.state.dialog.temi_says, /책 2쪽/);
client.cmd('reread_done');
assert.equal(client.state.quiz.idx, 1);
assert.equal(client.state.quiz.listening, true);
"""
    expected = {title: [dict(t.render(t.questions[0]), keywords=t.keywords) for t in topics]
                for title, topics in books.TOPICS.items()}
    subprocess.run(["node", "-e", script, json.dumps(expected)], cwd=web, check=True)
