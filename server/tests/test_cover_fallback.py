"""표지를 카메라로 확인하지 못할 때 (SPEC 4.4.4, 2026-12-18).

프레임 없음·낮은 신뢰도·인식 실패·12장 한도·다른 책 → 제목 묻기 → 책 버튼 → 그냥 시작. 어느 갈래든 표지 단계에 갇히지 않는다.
시계는 고정(clock.advance), LLM 은 모의 — 실제 호출·실제 사진 없음.
"""
import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import book_catalog, cover_fallback as cover
from app.llm import AnthropicLLM, MockLLM
from app.vision import recognize
from tests.conftest import arrive, close_kitchen, events_of, go, quest, vision_on
from tests.test_book_choice import CLOUD, MELON, SANTA, WORLD, _fixed_cover, approve_first, book_approvals, say, says, start_choosing

JPEG = b"\xff\xd8\xff\xe0fake-jpeg"
AUTO = {"image_base64": "aGVsbG8=", "auto": True}
ASK = "무슨 책이야? 제목을 말해 줘."
PICK = "책 버튼을 눌러 줘. 그냥 시작해도 돼!"


async def open_stage(store, book=CLOUD, vision=True):
    """책을 골라 다 읽고 표지 단계까지. 독서 구역에는 도착해 있다."""
    if vision:
        vision_on(store)
    await start_choosing(store)
    await go(store, "robot_arrived", {"location": "reading"})
    await go(store, "choose_book", {"title": book})
    return await go(store, "reading_done")


async def wait(store, seconds):
    store.clock.advance(seconds=seconds)
    return await go(store, "tick", {}, role="system")


async def auto_frame(store):
    return await go(store, "book_cover", AUTO)


async def to_title(store, **kw):
    await open_stage(store, **kw)
    return await wait(store, cover.WATCH_SEC)


async def to_buttons(store, **kw):
    await to_title(store, **kw)
    return await wait(store, cover.TITLE_WAIT_SEC)


def quiz(store):
    return store.state["quiz"]


def buttons(store):
    return [(b["cmd"], (b.get("payload") or {}).get("title")) for b in store.state["dialog"]["choices"]]


def cover_notices(store):
    return [n["body"] for n in store.state["parent"]["notifications"] if n["title"] == "독서 퀴즈"]


def assert_started(store, title, how):
    qz = quiz(store)
    assert (qz["cover_verified"], qz["cover_how"], qz["cover_ask"]) == (True, how, None)
    assert qz["book_title"] == title and quest(store, "q_book")["book_title"] == title
    assert len(qz["questions"]) == 3 and qz["listening"] is True
    assert any(x["text"].endswith(f"cover_verified={how}") for x in store.state["log"])
    assert cover_notices(store) == [cover.notice(how, f"『{title}』")]


CLOUD_BUTTONS = [("cover_book", CLOUD), ("cover_book", WORLD), ("cover_skip", None)]


# ================================================================ (a) 시간·프레임 한도 → 제목 묻기
async def test_no_frames_asks_title_after_watch_time(store):
    res = await open_stage(store)
    assert says(res) == ["다 읽었구나! 이제 표지를 보여 줘. 화면 네모 안에 표지가 보이게 들어 줘."]
    assert says(await wait(store, cover.WATCH_SEC - 1)) == [] and quiz(store)["cover_ask"] is None
    res = await wait(store, 1)
    assert says(res) == [ASK] and store.state["dialog"]["listening"] is True and buttons(store) == []


async def test_low_confidence_frames_ask_at_frame_limit(store):
    await open_stage(store)
    store.llm.recognize_book_cover = _fixed_cover(CLOUD, 0.5)
    spoken = [says(await auto_frame(store)) for _ in range(cover.AUTO_MAX_TRIES)]
    assert spoken[:-1] == [[]] * (cover.AUTO_MAX_TRIES - 1) and spoken[-1] == [ASK]
    assert not quiz(store)["cover_verified"]


async def test_frame_limit_stops_calling_the_llm(store):
    """12장 뒤에는 Pi 프레임이 계속 와도 LLM 을 부르지 않는다."""
    await open_stage(store)
    calls = []

    async def blurry(image_base64, registered_titles, auto=False, covers=None):
        calls.append(auto)
        return {"title": "", "confidence": 0, "matches_registered": False}
    store.llm.recognize_book_cover = blurry
    sent = []
    for _ in range(cover.AUTO_MAX_TRIES + 3):
        store._last_auto_cover = 0.0
        sent.append(await store.put_camera_frame(JPEG))
        while store._bg:
            await asyncio.gather(*list(store._bg))
    assert sent == [True] * cover.AUTO_MAX_TRIES + [False] * 3 and len(calls) == cover.AUTO_MAX_TRIES
    await auto_frame(store)                                               # Temi 화면이 직접 보내도
    assert len(calls) == cover.AUTO_MAX_TRIES and quiz(store)["cover_ask"] == cover.ASK_TITLE


async def test_retry_counts_again(store):
    await open_stage(store)
    store.llm.recognize_book_cover = _fixed_cover("", 0)
    for _ in range(cover.AUTO_MAX_TRIES):
        await auto_frame(store)
    res = await go(store, "cover_retry")
    assert says(res) == ["책을 보여줘! 화면 네모 안에 표지가 보이게 들어 줘."]
    assert store.cover_stage_open() and quiz(store)["auto_tries"] == 0 and quiz(store)["cover_ask"] is None
    store.llm.recognize_book_cover = _fixed_cover(CLOUD, 0.97)
    await auto_frame(store)
    assert_started(store, CLOUD, "camera")


async def test_frames_while_choosing_do_not_use_the_limit(store):
    vision_on(store)
    await start_choosing(store)
    store.llm.recognize_book_cover = _fixed_cover("", 0)
    for _ in range(cover.AUTO_MAX_TRIES + 2):
        assert says(await auto_frame(store)) == []
    assert says(await wait(store, 60)) == [] and store.cover_stage_open()     # 고르는 중에는 책 버튼이 이미 있다
    store.llm.recognize_book_cover = _fixed_cover(CLOUD, 0.9)
    await auto_frame(store)
    assert quiz(store)["reading_book"] is True


async def test_confident_frame_verifies_as_camera(store):
    await open_stage(store)
    store.llm.recognize_book_cover = _fixed_cover(CLOUD, 0.97)
    res = await auto_frame(store)
    assert says(res)[0] == f"『{CLOUD}』 맞네! 끝까지 읽었구나, 멋져. 퀴즈를 만들고 있어."
    assert_started(store, CLOUD, "camera")
    assert says(await wait(store, 120)) == []


async def test_camera_still_works_while_asking(store):
    await to_title(store)
    store.llm.recognize_book_cover = _fixed_cover("Around the World in Eighty Days", 0.97)
    await auto_frame(store)
    assert_started(store, WORLD, "camera")                                # 고를 수 있던 다른 책의 표지는 예전처럼 그 책으로


# ================================================================ 말로 제목 → voice
@pytest.mark.parametrize("text, title", [
    ("구름빵", CLOUD), ("구름빵이야!", CLOUD), ("구름 빵 읽었어", CLOUD),
    ("세계일주", WORLD), ("80일", WORLD), ("팔십일 세계일주요", WORLD), ("80일 세계일주 책이야", WORLD),
])
async def test_spoken_title_verifies(store, text, title):
    await to_title(store)
    res = await say(store, text)
    assert says(res)[0] == f"『{title}』{'을' if title == CLOUD else '를'} 읽었구나, 멋져! 퀴즈를 만들고 있어."
    assert_started(store, title, "voice")


async def test_spoken_title_also_works_with_buttons_up(store):
    await to_buttons(store)
    await say(store, "첫 번째")
    assert_started(store, CLOUD, "voice")


@pytest.mark.parametrize("text, title", [("산타", SANTA), ("산타야", SANTA), ("수박 수영장이야", MELON), ("수박이에요", MELON)])
async def test_spoken_other_home_book_requests_approval_and_keeps_asking(store, text, title):
    await to_title(store)
    res = await say(store, text)
    assert [a["data"]["book_title"] for a in book_approvals(store)] == [title]
    assert len(says(res)) == 1 and says(res)[0].endswith(f"이 책은 엄마한테 물어볼게. {PICK}")
    assert buttons(store) == CLOUD_BUTTONS and not quiz(store)["cover_verified"]


@pytest.mark.parametrize("text", ["수박 먹고 싶어", "구름방", "몰라", "구름빵 아니야", "구름빵이랑 세계일주"])
async def test_unresolved_speech_shows_buttons(store, text):
    await to_title(store)
    res = await say(store, text)
    assert says(res) == [f"잘 못 들었어. {PICK}"] and buttons(store) == CLOUD_BUTTONS
    assert book_approvals(store) == [] and not quiz(store)["cover_verified"]


# ================================================================ (b) 버튼 → manual
async def test_silence_shows_buttons(store):
    await to_title(store)
    assert says(await wait(store, cover.TITLE_WAIT_SEC - 1)) == []
    assert says(await wait(store, 1)) == [PICK] and buttons(store) == CLOUD_BUTTONS
    assert says(await wait(store, 300)) == []                             # 버튼이 떠 있으면 되풀이해 재촉하지 않는다


@pytest.mark.parametrize("title", [CLOUD, WORLD])
async def test_book_button_verifies_as_manual(store, title):
    await to_buttons(store)
    await go(store, "cover_book", {"title": title})
    assert_started(store, title, "manual")


async def test_cover_commands_are_rejected_outside_the_stage(store):
    vision_on(store)
    await start_choosing(store)
    for name, payload in (("cover_book", {"title": CLOUD}), ("cover_skip", {}), ("cover_retry", {})):
        with pytest.raises(ValueError):
            await go(store, name, payload)
    await go(store, "choose_book", {"title": CLOUD})
    with pytest.raises(ValueError):
        await go(store, "cover_skip")                                     # 읽는 중
    await go(store, "reading_done")
    with pytest.raises(ValueError):
        await go(store, "cover_book", {"title": SANTA})                   # 이 퀴즈의 책이 아니다


async def test_approved_single_book_quest_offers_only_that_book(store):
    vision_on(store)
    await arrive(store)
    await say(store, "산타 책 읽고 싶어")
    await approve_first(store)
    await say(store, "응")
    await go(store, "robot_arrived", {"location": "reading"})
    await go(store, "reading_done")
    await wait(store, cover.WATCH_SEC)
    await say(store, "음 그게")
    assert buttons(store) == [("cover_book", SANTA), ("cover_skip", None)]
    await go(store, "cover_book", {"title": SANTA})
    assert quiz(store)["cover_how"] == "manual" and len(quiz(store)["questions"]) == 3


# ================================================================ (c) 표지 인식을 쓸 수 없음 → 기다리지 않는다
async def test_mock_llm_asks_at_once(store):
    res = await open_stage(store, vision=False)
    assert says(res) == [f"다 읽었구나! {ASK}"] and quiz(store)["cover_ask"] == cover.ASK_TITLE


async def test_last_llm_error_asks_at_once_but_camera_can_recover(store):
    vision_on(store)
    await start_choosing(store)
    await go(store, "choose_book", {"title": CLOUD})
    store.state["llm"]["status"] = "error"
    res = await go(store, "reading_done")
    assert says(res) == [f"다 읽었구나! {ASK}"] and store.cover_stage_open()
    store.llm.recognize_book_cover = _fixed_cover(CLOUD, 0.97)
    await auto_frame(store)
    assert_started(store, CLOUD, "camera")


async def test_failed_auto_frame_asks_at_once(store):
    await open_stage(store)                                               # MockLLM 의 표지 결과 = 호출 실패를 대신한 결과(seen=False)
    assert says(await auto_frame(store)) == [ASK]


async def test_raising_adapter_asks_at_once(store):
    await open_stage(store)

    async def boom(image_base64, registered_titles, auto=False, covers=None):
        raise TimeoutError("timeout")
    store.llm.recognize_book_cover = boom
    assert says(await auto_frame(store)) == [ASK]


async def test_failed_manual_photo_does_not_verify_the_first_book(store):
    """모의 응답은 등록된 첫 책 제목을 돌려주지만 사진을 본 게 아니다 — 카메라로 확인한 것으로 적지 않는다."""
    await open_stage(store)
    res = await go(store, "book_cover", {"image_base64": "aGVsbG8="})
    assert says(res)[-1] == f"표지가 잘 안 보여. {ASK}" and not quiz(store)["cover_verified"]
    res = await go(store, "book_cover", {"image_base64": "aGVsbG8="})
    assert says(res)[-1] == f"표지가 잘 안 보여. {PICK}" and buttons(store) == CLOUD_BUTTONS


async def test_anthropic_timeout_marks_result_unseen(store):
    llm = AnthropicLLM(api_key="test", model="m", fast_model="m")
    llm._client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(side_effect=TimeoutError("slow"))),
                                  beta=SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(side_effect=TimeoutError("slow")))))
    res = await llm.recognize_book_cover("aGVsbG8=", [CLOUD], covers=book_catalog.cover_hints(None))
    assert cover.unseen(res) and llm.status == "error"


async def test_vision_endpoint_helper_does_not_guess(store):
    import base64
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (8, 8)).save(buf, "JPEG")
    res = await recognize(MockLLM(), base64.b64encode(buf.getvalue()).decode(), store.state)
    assert res["title"] == "" and res["registered"] is False


# ================================================================ (d) 그냥 시작 → skipped
async def test_skip_button_starts_quiz_with_chosen_book(store):
    await to_buttons(store, book=WORLD)
    res = await go(store, "cover_skip")
    assert says(res)[0] == f"좋아, 『{WORLD}』 퀴즈를 바로 시작하자! 퀴즈를 만들고 있어."
    assert_started(store, WORLD, "skipped")


@pytest.mark.parametrize("text", ["그냥 시작해", "건너뛰자", "건너뛸래", "넘어가자", "바로 시작할래"])
async def test_skip_by_voice(store, text):
    await to_title(store)
    await say(store, text)
    assert_started(store, CLOUD, "skipped")


async def test_skip_words_with_refusal_do_not_skip(store):
    await to_title(store)
    await say(store, "시작하기 싫어")
    assert not quiz(store)["cover_verified"] and store.state["overlay"] == "refusal"


async def test_nothing_works_still_reaches_skip(store):
    """카메라도 말도 없을 때: 25초 + 15초 뒤 「그냥 시작」이 화면에 있다."""
    await open_stage(store)
    for _ in range(cover.WATCH_SEC + cover.TITLE_WAIT_SEC):
        await wait(store, 1)
    assert ("cover_skip", None) in buttons(store)
    await go(store, "cover_skip")
    assert_started(store, CLOUD, "skipped")


# ================================================================ (e) 다른 책
async def test_wrong_registered_book_keeps_line_and_restarts_timer(store):
    vision_on(store)
    await go(store, "upsert_quest", {"quest": {"type": "reading_quiz", "title": "수박 퀴즈", "book_title": MELON, "points": 30,
                                               "deadline": "18:30"}}, role="parent")
    await open_stage(store)
    store.llm.recognize_book_cover = _fixed_cover(MELON, 0.97)
    await wait(store, cover.WATCH_SEC - 1)
    line = f"그 책은 『{MELON}』이야. 지금은 『{CLOUD}』 퀴즈 중이야."
    assert says(await auto_frame(store)) == [line]
    assert says(await wait(store, 1)) == []                               # 방금 말했으니 바로 되묻지 않는다
    assert says(await wait(store, cover.WATCH_SEC)) == [ASK]
    await say(store, "음 그게")
    res = await go(store, "present_book", {"title": MELON}, role="sim")
    assert says(res) == [f"{line} {PICK}"] and buttons(store) == CLOUD_BUTTONS   # 버튼이 지워지지 않는다


async def test_present_book_is_marked_sim(store):
    await to_buttons(store)
    await go(store, "present_book", {"title": CLOUD}, role="sim")
    assert_started(store, CLOUD, "sim")


# ================================================================ 다른 화면·이동·대화 사이에 있어도 질문을 잃지 않는다
async def test_safety_overlay_blocks_and_question_comes_back(store):
    await to_buttons(store)
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    for name, payload in (("cover_book", {"title": CLOUD}), ("cover_skip", {}), ("cover_retry", {})):
        with pytest.raises(ValueError):
            await go(store, name, payload)
    await wait(store, 60)
    assert not quiz(store)["cover_verified"]
    await close_kitchen(store)
    if store.state["robot"]["moving_to"]:
        await go(store, "robot_arrived", {"location": store.state["robot"]["moving_to"]})
    assert store.state["dialog"]["temi_says"].endswith(PICK) and buttons(store) == CLOUD_BUTTONS


async def test_time_under_overlay_does_not_count(store):
    await open_stage(store)
    await wait(store, 20)
    await go(store, "call_parent")
    await wait(store, 10)
    assert quiz(store)["cover_ask"] is None
    await go(store, "end_call")
    await wait(store, 1)
    assert says(await wait(store, cover.WATCH_SEC - 1)) == []
    assert says(await wait(store, 1)) == [ASK]


async def test_waits_for_arrival_but_not_forever(store):
    """독서 구역으로 가는 길에 벌써 다 읽었다고 했다 — 가는 동안은 세지 않되, 도착 보고가 빠져도 갇히지 않는다."""
    vision_on(store)
    await arrive(store)
    await say(store, "산타 책 읽고 싶어")
    await approve_first(store)
    await say(store, "응")
    await say(store, "다 읽었어")
    assert store.state["robot"]["moving_to"] == "reading"
    assert says(await wait(store, cover.WATCH_SEC + 5)) == []
    asked = []
    for _ in range(cover.MOVE_WAIT_SEC + cover.WATCH_SEC):
        asked += says(await wait(store, 1))
    assert asked[0] == ASK


async def test_chat_answer_keeps_question_and_buttons(store):
    await to_title(store)
    res = await say(store, "지금 몇 시야?")
    assert says(res)[0].endswith(ASK) and quiz(store)["cover_ask"] == cover.ASK_TITLE
    await wait(store, cover.TITLE_WAIT_SEC)
    res = await say(store, "오늘 유치원에서 그림 그렸어")
    assert says(res)[-1].endswith(PICK) and buttons(store) == CLOUD_BUTTONS


async def test_declined_call_offer_returns_to_question(store):
    await to_buttons(store)
    await say(store, "엄마한테 물어볼래")
    assert store.state["dialog"]["pending_offer"]["kind"] == "call"
    assert says(await wait(store, 60)) == []                              # 전화 제안의 대답을 기다린다
    res = await go(store, "offer_answer", {"accept": False})
    assert says(res) == [f"알겠어! 그럼 계속하자. {PICK}"] and buttons(store) == CLOUD_BUTTONS


async def test_parent_decision_keeps_buttons(store):
    await to_title(store)
    await say(store, "산타")
    res = await approve_first(store)
    assert says(res)[-1].endswith(PICK) and buttons(store) == CLOUD_BUTTONS


async def test_wiped_buttons_come_back(store):
    await to_buttons(store)
    await go(store, "remote_say", {"text": "엄마 곧 가!"}, role="parent")
    assert buttons(store) == []
    await wait(store, 1)
    assert says(await wait(store, cover.TITLE_WAIT_SEC)) == [PICK] and buttons(store) == CLOUD_BUTTONS


# ================================================================ Temi 화면
@pytest.mark.skipif(not shutil.which("node"), reason="node 미설치")
async def test_temi_screen_shows_retry_and_fallback_buttons(store):
    await open_stage(store)
    store.llm.recognize_book_cover = _fixed_cover("", 0)
    for _ in range(cover.AUTO_MAX_TRIES):
        await auto_frame(store)
    await wait(store, cover.TITLE_WAIT_SEC)
    web = Path(__file__).resolve().parents[2] / "web" / "temi"
    script = """
const assert = require('node:assert/strict');
global.window = { TemiScreens: {}, TemiUI: {esc: x => x, activeQuest: s => s.quests.find(q => q.id === s.active_quest_id),
                     face: () => '', icon: () => '', miniChip: () => '',
                     choiceButtons: s => s.dialog.choices.map(c => `<b data-cmd="${c.cmd}">${c.label}</b>`).join('')} };
require('./screens/reading_quiz.js');
const s = JSON.parse(process.argv[1]);
const out = window.TemiScreens.reading_quiz.render(s, {camSource: 'server', cover: {tries: 0, exhausted: false}});
assert.equal(out.camera, null);                       // 서버가 멈췄으니 '보고 있어'라고 하지 않는다
assert.match(out.html, /data-action="cover-retry"/);
assert.equal((out.html.match(/data-cmd="cover_book"/g) || []).length, 2);
assert.equal((out.html.match(/data-cmd="cover_skip"/g) || []).length, 1);
"""
    subprocess.run(["node", "-e", script, json.dumps(store.state, ensure_ascii=False)], cwd=web, check=True)
    assert events_of(await go(store, "cover_skip"), "say")
