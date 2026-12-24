"""표지 확인 리뷰 반영 (SPEC 4.4.4 「리뷰 반영」, 2026-12-18).

말로 한 대답(책 이름 먼저·건너뛰기·아직 읽는 중) · 늦게 온 표지 결과 · 가는 동안의 프레임과 시간 · 책이 한 권인 퀴즈의 읽는 단계.
시계는 고정, LLM 은 모의 — 실제 호출·실제 사진 없음.
"""
import asyncio

import pytest

from app import book_catalog, cover_fallback as cover, door_visitor as dv
from tests.conftest import arrive, close_kitchen, go, quest, vision_on
from tests.test_book_choice import CLOUD, MELON, SANTA, WORLD, _fixed_cover, approve_first, book_approvals, say, says, start_choosing
from tests.test_cover_fallback import (ASK, AUTO, CLOUD_BUTTONS, PICK, assert_started, auto_frame, buttons, open_stage, quiz,
                                       to_buttons, to_title, wait)

PHOTO = {"image_base64": "aGVsbG8="}
DDONG = "강아지똥"
STEPS = pytest.mark.parametrize("step", [to_title, to_buttons], ids=["title", "buttons"])


def read_line(title):
    return f"『{title}』{'을' if title in (CLOUD, MELON, DDONG) else '를'} 읽자! 다 읽으면 '다 읽었어!' 하고 표지를 보여 줘."


class Gate:
    """표지 인식이 끝나지 않은 채로 잡아 둔다 — 실제 호출은 1~4초 걸린다."""

    def __init__(self, store, title, confidence=0.97):
        self.store, self.open = store, asyncio.Event()
        found = _fixed_cover(title, confidence)

        async def slow(*args, **kw):
            await self.open.wait()
            return await found(*args, **kw)
        store.llm.recognize_book_cover = slow

    async def send(self, payload):
        await self.store.dispatch("temi", "book_cover", payload, wait_llm=False)

    async def finish(self):
        self.open.set()
        while self.store._bg:
            await asyncio.gather(*list(self.store._bg))


async def start_single(store, title):
    """부모가 추가한, 고를 책이 없는 독서 퀴즈를 시작한다 (독서 구역으로 가는 중)."""
    vision_on(store)
    await arrive(store)
    await go(store, "upsert_quest", {"quest": {"type": "reading_quiz", "title": "독서", "book_title": title, "points": 30,
                                               "deadline": "18:30"}}, role="parent")
    qid = store.state["quests"][-1]["id"]
    await go(store, "choose_quest", {"quest_id": qid})
    return await go(store, "start_quest", {"quest_id": qid})


# ================================================================ 책 이름을 먼저 본다
@STEPS
@pytest.mark.parametrize("text", ["세계일주 시작해", "80일 세계일주로 그냥 시작하자", "아니 세계일주 책으로 바로 시작할래",
                                  "구름빵 말고 세계일주야", "세계일주야 구름빵 아니야", "80일 동안의 세계일주"])
async def test_named_book_wins_over_start_words(store, step, text):
    await step(store)
    await say(store, text)
    assert_started(store, WORLD, "voice")


@STEPS
@pytest.mark.parametrize("text, title", [("산타 책으로 시작해", SANTA), ("수박으로 그냥 시작하자", MELON)])
async def test_start_words_with_other_home_book_request_approval(store, step, text, title):
    await step(store)
    await say(store, text)
    assert [a["data"]["book_title"] for a in book_approvals(store)] == [title]
    assert not quiz(store)["cover_verified"] and buttons(store) == CLOUD_BUTTONS


# ================================================================ 건너뛰는 말
@STEPS
@pytest.mark.parametrize("text", ["건너뛰지 마", "건너뛰지 말자", "넘어가지 마", "안 넘어갈래", "언제 시작해?", "이거 어떻게 시작해",
                                  "그냥 해적 책이야", "시작해?", "더 읽고 시작하자", "나중에 시작하자", "시작하지 말자", "왜 시작해"])
async def test_words_that_are_not_a_skip(store, step, text):
    await step(store)
    await say(store, text)
    assert not quiz(store)["cover_verified"]


@STEPS
@pytest.mark.parametrize("text", ["아니 그냥 시작해", "그냥 해", "표지 없이 시작하자", "책이 없어 그냥 시작해", "건너뛰고 시작하자",
                                  "응 넘어가자", "시작해 줘", "그냥 시작할래요!", "그냥 시작해도 돼?"])
async def test_words_that_are_a_skip(store, step, text):
    await step(store)
    await say(store, text)
    assert_started(store, CLOUD, "skipped")


# ================================================================ 지금 책 이름이 들어 있어도 대답이 아닌 말
@STEPS
@pytest.mark.parametrize("text", ["구름빵 다 못 읽었어", "구름빵 아직 덜 읽었어", "구름빵 덜 읽었어", "구름빵 읽는 중이야", "구름빵 더 읽을래"])
async def test_still_reading_goes_back_to_the_reading_step(store, step, text):
    await step(store)
    res = await say(store, text)
    assert says(res) == [f"좋아, {read_line(CLOUD)}"]
    assert quiz(store)["reading_book"] is True and not quiz(store)["cover_verified"] and not store.cover_stage_open()
    assert says(await wait(store, 300)) == []                             # 읽는 동안은 재촉하지 않는다
    await say(store, "다 읽었어")
    assert store.cover_stage_open() and quiz(store)["cover_ask"] is None
    assert says(await wait(store, cover.WATCH_SEC)) == [ASK]


async def test_wanting_to_read_the_other_choice_switches_book(store):
    await to_title(store)
    res = await say(store, "세계일주 읽을래")
    assert says(res) == [f"좋아, {read_line(WORLD)}"] and quest(store, "q_book")["book_title"] == WORLD
    assert quiz(store)["reading_book"] is True and not quiz(store)["cover_verified"]


@STEPS
@pytest.mark.parametrize("text", ["구름빵 책 못 찾겠어", "구름빵 책이 없어", "구름빵 어디 있어", "구름빵 먹고 싶어", "구름빵 그만 읽을래"])
async def test_title_inside_other_talk_is_not_an_answer(store, step, text):
    await step(store)
    res = await say(store, text)
    assert not quiz(store)["cover_verified"] and not quiz(store)["reading_book"]
    assert says(res)[-1].endswith(PICK) and buttons(store) == CLOUD_BUTTONS


@pytest.mark.parametrize("text", ["이거 구름빵이야", "내가 읽은 책은 구름빵이야", "구름빵 다 읽었어요", "구름빵 어제 유치원에서 읽었어",
                                  "구름빵 퀴즈 하자", "구름빵인 것 같아", "아니 구름빵이라고", "구름빵이었어", "구름빵 시작!"])
async def test_natural_title_answers_still_verify(store, text):
    await to_title(store)
    await say(store, text)
    assert_started(store, CLOUD, "voice")


# ================================================================ 목록에 없는 책
@pytest.mark.parametrize("text", ["강아지똥", "강아지 똥이야", "강아지똥 읽었어"])
async def test_uncatalogued_title_is_confirmed_by_voice(store, text):
    assert book_catalog.find(store.state, DDONG) is None
    await start_single(store, DDONG)
    await go(store, "robot_arrived", {"location": "reading"})
    await go(store, "reading_done")
    assert says(await wait(store, cover.WATCH_SEC)) == [ASK]
    await say(store, text)
    assert quiz(store)["cover_how"] == "voice" and quiz(store)["book_title"] == DDONG and len(quiz(store)["questions"]) == 3


# ================================================================ 늦게 온 표지 결과
async def _door(store):
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")


async def _emergency(store):
    for _ in range(2):
        await say(store, "살려줘")


async def _visitor(store):
    store.clock.advance(seconds=dv.ARRIVAL_GRACE_SEC + 1)                 # 귀가 맞이 직후의 문 열림은 현관 확인이 아니다
    await go(store, "door", {"door_id": "entrance", "open": True}, role="sim")


async def _refuse(store):
    await say(store, "하기 싫어")


async def _call(store):
    await go(store, "call_parent")


@pytest.mark.parametrize("payload", [AUTO, PHOTO], ids=["auto", "manual"])
@pytest.mark.parametrize("title, confidence", [(CLOUD, 0.97), (SANTA, 0.97), ("", 0)], ids=["book", "santa", "blank"])
@pytest.mark.parametrize("cover_screen", [_door, _emergency, _visitor, _refuse, _call])
async def test_late_cover_result_is_silent_under_another_screen(store, payload, title, confidence, cover_screen):
    await open_stage(store)
    gate = Gate(store, title, confidence)
    await gate.send(payload)
    await cover_screen(store)
    overlay, dialog = store.state["overlay"], dict(store.state["dialog"], thinking=False)
    assert overlay
    await gate.finish()
    assert store.state["overlay"] == overlay and dict(store.state["dialog"], thinking=False) == dialog
    assert not quiz(store)["cover_verified"] and quiz(store)["questions"] == [] and book_approvals(store) == []


async def test_failed_photo_is_silent_under_the_kitchen_warning(store):
    await open_stage(store)                                               # MockLLM 결과 = 사진을 보지 못함(seen=False)
    started = asyncio.Event()
    real = store.llm.recognize_book_cover

    async def slow(*args, **kw):
        await started.wait()
        return await real(*args, **kw)
    store.llm.recognize_book_cover = slow
    await store.dispatch("temi", "book_cover", PHOTO, wait_llm=False)
    await _door(store)
    line = store.state["dialog"]["temi_says"]
    started.set()
    await asyncio.gather(*list(store._bg))
    assert store.state["dialog"]["temi_says"] == line


async def test_cover_works_again_after_the_screen_closes(store):
    await open_stage(store)
    gate = Gate(store, CLOUD)
    await gate.send(AUTO)
    await _door(store)
    await gate.finish()
    await close_kitchen(store)
    if store.state["robot"]["moving_to"]:
        await go(store, "robot_arrived", {"location": store.state["robot"]["moving_to"]})
    await auto_frame(store)
    assert_started(store, CLOUD, "camera")


async def test_auto_frame_under_refusal_does_not_call_the_llm(store):
    await open_stage(store)
    await _refuse(store)
    res = await auto_frame(store)
    assert res.llm_requests == [] and quiz(store)["auto_tries"] == 0


async def test_quiz_made_under_refusal_waits_for_the_screen(store):
    """표지는 확인했는데 문제를 만드는 사이 거절 화면이 열렸다 — 1번 문제가 이유 버튼을 덮지 않는다."""
    await to_title(store)
    ready = asyncio.Event()
    real = store.llm.generate_quiz

    async def slow(*args, **kw):
        await ready.wait()
        return await real(*args, **kw)
    store.llm.generate_quiz = slow
    await store.dispatch("temi", "child_say", {"text": "구름빵"}, wait_llm=False)
    await _refuse(store)
    choices = store.state["dialog"]["choices"]
    ready.set()
    await asyncio.gather(*list(store._bg))
    assert store.state["overlay"] == "refusal" and store.state["dialog"]["choices"] == choices
    assert len(quiz(store)["questions"]) == 3 and quiz(store)["listening"] is False


@pytest.mark.parametrize("title, confidence", [(CLOUD, 0.97), (WORLD, 0.97), (MELON, 0.97), ("", 0)])
async def test_late_photo_does_not_restart_the_quiz(store, title, confidence):
    await to_buttons(store)
    gate = Gate(store, title, confidence)
    await gate.send(PHOTO)
    await store.dispatch("temi", "child_say", {"text": "구름빵"})
    await say(store, "하늘로 떠올랐어")
    before = (quiz(store)["idx"], quiz(store)["correct"], store.state["score"]["today"], store.state["dialog"]["temi_says"],
              store.state["dialog"]["choices"], len(store.state["parent"]["notifications"]))
    assert before[:2] == (1, 1)
    await gate.finish()
    assert (quiz(store)["idx"], quiz(store)["correct"], store.state["score"]["today"], store.state["dialog"]["temi_says"],
            store.state["dialog"]["choices"], len(store.state["parent"]["notifications"])) == before
    assert quiz(store)["cover_how"] == "voice" and quiz(store)["listening"] is True


async def test_photo_and_present_book_after_verification_change_nothing(store):
    """촬영 모달이 떠 있는 사이 말로 확인했거나 sim 이 같은 책을 또 보냄 — 문제를 다시 만들지 않는다."""
    await to_buttons(store)
    await say(store, "구름빵")
    await say(store, "하늘로 떠올랐어")
    line = store.state["dialog"]["temi_says"]
    store.llm.recognize_book_cover = _fixed_cover(CLOUD, 0.97)
    assert (await go(store, "book_cover", PHOTO)).llm_requests == []
    await go(store, "present_book", {"title": CLOUD}, role="sim")
    assert quiz(store)["idx"] == 1 and quiz(store)["cover_how"] == "voice" and store.state["dialog"]["temi_says"] == line


# ================================================================ 가는 동안
async def test_frames_on_the_way_do_not_use_the_limit(store):
    vision_on(store)
    await start_choosing(store)
    await go(store, "choose_book", {"title": CLOUD})
    await go(store, "reading_done")                                       # 아직 독서 구역으로 가는 중
    store.llm.recognize_book_cover = _fixed_cover("", 0)
    for _ in range(cover.AUTO_MAX_TRIES):
        await wait(store, 2.5)
        await auto_frame(store)
    assert quiz(store)["auto_tries"] == 0 and store.cover_stage_open()
    res = await go(store, "robot_arrived", {"location": "reading"})
    assert ASK not in says(res) + says(await wait(store, 1))
    store.llm.recognize_book_cover = _fixed_cover(CLOUD, 0.97)
    await auto_frame(store)
    assert_started(store, CLOUD, "camera")


@pytest.mark.parametrize("step", [open_stage, to_title], ids=["not-asked", "title-asked"])
async def test_later_drive_is_held_from_its_own_start(store, step):
    """표지 단계가 열린 지 60초가 넘은 뒤 주방 앞에서 데리고 돌아가는 길에도 묻지 않는다."""
    await step(store)
    await _door(store)
    await wait(store, cover.MOVE_WAIT_SEC + 10)
    await close_kitchen(store)
    assert store.state["robot"]["moving_to"] == "reading"
    asked = []
    for _ in range(cover.MOVE_WAIT_SEC - 5):
        asked += says(await wait(store, 1))
    assert asked == []


# ================================================================ 책이 한 권인 퀴즈도 읽는 단계부터
async def test_single_book_quest_starts_with_reading(store):
    vision_on(store)
    await arrive(store)
    await say(store, "산타 책 읽고 싶어")
    await approve_first(store)
    res = await say(store, "응")
    assert says(res) == [f"좋아, {read_line(SANTA)}"] and quiz(store)["reading_book"] is True
    await go(store, "robot_arrived", {"location": "reading"})
    for _ in range(60):
        assert says(await wait(store, 1)) == []
    await auto_frame(store)
    assert quiz(store).get("auto_tries", 0) == 0
    await say(store, "다 읽었어")
    store.llm.recognize_book_cover = _fixed_cover("When Santa Was a Kid", 0.97)
    await auto_frame(store)
    assert quiz(store)["cover_how"] == "camera" and len(quiz(store)["questions"]) == 3


async def test_single_quest_without_a_title_keeps_the_cover_prompt(store):
    res = await start_single(store, "")
    assert says(res)[-1].startswith("책을 보여줘!") and quiz(store)["reading_book"] is False
