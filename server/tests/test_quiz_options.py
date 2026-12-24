"""독서 퀴즈 4지선다·O/X (2026-12-18 사용자 요청): 화면의 보기를 누르거나 읽어서 답한다."""
import json
import shutil
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app import picture_books, quiz_options, story_books
from tests.conftest import events_of, go
from tests.test_book_choice import CLOUD, SANTA, WORLD, says, say, start_choosing

WEB = Path(__file__).resolve().parents[2] / "web" / "temi"


async def start_quiz(store, book=WORLD):
    await start_choosing(store)
    return await go(store, "present_book", {"title": book}, role="sim")


def quiz_of(store):
    return store.state["quiz"]


# ================================================================ 보기 표
def test_specs_match_the_books_question_for_question():
    for title, specs in quiz_options.SPECS.items():
        topics = picture_books.TOPICS.get(title) or story_books.TOPICS[title]
        assert len(specs) == len(topics) == 3
        for spec in specs:
            assert len(spec.options) == (2 if spec.kind == "ox" else 4) == len(set(spec.options))
            assert 0 <= spec.answer < len(spec.options)
            assert spec.kind == "choice" or spec.ask
    assert {s.kind for specs in quiz_options.SPECS.values() for s in specs} == {"choice", "ox"}
    assert SANTA not in quiz_options.SPECS      # 줄거리를 확인하지 못한 책에는 보기를 지어내지 않는다


@pytest.mark.parametrize("said, picked", [
    ("내기", 1), ("내기요!", 1), ("정답은 내기야", 1), ("2번", 1), ("이번", 1), ("두 번째", 1), ("숨바꼭질이요", 0), ("숨박꼭질", 0),
    ("4번이요", 3), ("낚시 말고", None), ("몰라", None), ("내기 낚시", None), ("친구들이랑 여행 갔어", None), ("", None),
])
def test_pick_choice(said, picked):
    q = quiz_options.attach(WORLD, story_books.questions_for(WORLD))[0]
    assert quiz_options.pick(q, said) == picked


@pytest.mark.parametrize("said, picked", [
    ("오", 0), ("O", 0), ("5", 0), ("동그라미", 0), ("맞아요", 0), ("엑스", 1), ("엑스요", 1), ("X", 1), ("틀렸어", 1), ("아니야", 1),
    ("글쎄", None), ("구름이야", None),
])
def test_pick_ox(said, picked):
    q = quiz_options.attach(CLOUD, picture_books.questions_for(CLOUD))[1]
    assert quiz_options.pick(q, said) == picked


# ================================================================ 흐름
async def test_asks_with_options_and_tells_how_to_answer(store):
    res = await start_quiz(store)
    q = quiz_of(store)["questions"][0]
    assert q["kind"] == "choice" and q["options"][q["answer"]] == "내기"
    assert says(res)[-1].endswith(f"{q['q']} 보기에서 골라서 읽어 줘!")


async def test_reading_or_tapping_the_right_option_scores_without_llm(store):
    await start_quiz(store)
    store.llm.grade_answer = AsyncMock(side_effect=AssertionError("보기는 LLM 없이 채점한다"))
    await say(store, "내기")
    assert quiz_of(store)["idx"] == 1 and quiz_of(store)["correct"] == 1
    await go(store, "quiz_answer", {"option": 2})
    assert quiz_of(store)["idx"] == 2
    res = await say(store, "오")
    assert quiz_of(store)["correct"] == 3 and events_of(res, "say")


async def test_wrong_option_gives_hint_and_is_marked(store):
    await start_quiz(store)
    res = await go(store, "quiz_answer", {"option": 3})
    quiz = quiz_of(store)
    assert quiz["idx"] == 0 and quiz["wrong_count"][0] == 1 and quiz["questions"][0]["tried"] == [3]
    assert "힌트" in says(res)[-1] and quiz["listening"]
    await go(store, "quiz_answer", {"option": 3})                    # 이미 고른 오답은 다시 세지 않는다
    assert quiz_of(store)["wrong_count"][0] == 1
    await say(store, "4번")
    assert quiz_of(store)["wrong_count"][0] == 1 and quiz_of(store)["listening"]
    await say(store, "내기")
    assert quiz_of(store)["idx"] == 1


async def test_free_answer_still_goes_to_llm(store):
    await start_quiz(store, CLOUD)
    await say(store, "하늘로 날아갔어요")
    assert quiz_of(store)["idx"] == 1


@pytest.mark.parametrize("option", [-1, 4, "1", None, True])
async def test_bad_option_is_rejected(store, option):
    await start_quiz(store)
    with pytest.raises(ValueError):
        await go(store, "quiz_answer", {"option": option})
    assert quiz_of(store)["wrong_count"][0] == 0


async def test_no_answer_while_rereading_or_for_open_books(store):
    await start_quiz(store)
    await go(store, "reread_request", {})
    with pytest.raises(ValueError):
        await go(store, "quiz_answer", {"option": 1})
    rows = story_books.questions_for(SANTA)
    assert quiz_options.attach(SANTA, rows) == rows and quiz_options.pick(rows[0], "1번") is None


# ================================================================ Temi 화면
@pytest.mark.skipif(shutil.which("node") is None, reason="node 없음")
def test_screen_shows_options_as_buttons():
    rows = quiz_options.attach(WORLD, story_books.questions_for(WORLD))
    rows = quiz_options.mark_tried(rows, 0, 3)
    src = """
const fs=require('fs'),vm=require('vm'); const window={TemiScreens:{},TemiUI:null};
const ctx=vm.createContext({window,console,setTimeout,document:{createElement:()=>({})},Math,Date,JSON,Number});
['screens/common.js','screens/reading_quiz.js'].forEach(f=>vm.runInContext(fs.readFileSync(process.argv[2]+'/'+f,'utf8'),ctx));
const rows=JSON.parse(process.argv[3]); const out=[];
[0,2].forEach(i=>out.push(window.TemiScreens.reading_quiz.render({phase:'quest_running',score:{},robot:{},
  quests:[{id:'q_book',type:'reading_quiz',status:'active',order:1}],active_quest_id:'q_book',dialog:{temi_says:'',choices:[]},
  quiz:{cover_verified:true,questions:rows,idx:i,correct:i,listening:true,hint_used:[false,false,false]}},{cover:{}}).html));
console.log(JSON.stringify(out));"""
    r = subprocess.run(["node", "-e", src, "x", str(WEB), json.dumps(rows, ensure_ascii=False)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    choice, ox = json.loads(r.stdout)
    assert choice.count('data-cmd="quiz_answer"') == 4 and "숨바꼭질" in choice and choice.count(" tried") == 1
    assert ox.count('data-cmd="quiz_answer"') == 2 and "포그 아저씨는 마지막에 내기에서 이겼다." in ox
