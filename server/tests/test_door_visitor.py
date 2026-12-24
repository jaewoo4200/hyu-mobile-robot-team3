"""현관 확인 door_visitor (2026-12-18 사용자 결정, 팀 확정 전 반영안).

아이가 집에 있는 동안(phase 가 idle·parent_home 이 아님) 현관문이 닫힘 → 열림이면:
- Temi "잠깐 누가 왔는지 보고 올게, 여기 있어!" → 현관 → "누구세요? 엄마예요?" (퀘스트는 다른 화면처럼 멈춘다, overlay door_visitor)
- 부모 앱 확인 카드(approval door_visitor [아니에요] [제가 왔어요]) + 알림
- [제가 왔어요] 또는 귀가 예정 ±20분 안의 "엄마 왔어" → 엄마 귀가(parent_home): "엄마 왔다! 다녀오셨어요!" + 오늘 한 일
- [아니에요] 또는 DOOR_VISITOR_TIMEOUT_SEC(60초) 안에 확인 없음 → 경계: 아이 곁으로, "어른이 올 때까지 나랑 같이 있자…",
  부모 위험 알림 + 자동 영상통화(112 는 모의). [제가 왔어요]·경계 풀기로 끝
- "나갈게"·"놀이터 갔다 올게"가 문 열림 앞뒤 60초 안이면 외출 알림("지우가 나갔어요")만
- 확인 중 다시 열림은 무시, 닫힘은 그대로, 주방 안전문이 먼저, 서버 재시작 직후 패널 첫 보고는 기준으로만.
"""
from datetime import timedelta

import pytest

from app import door_visitor as dv
from app import rules
from tests.conftest import arrive, go, start_book, start_toy


# ---------------------------------------------------------------- 돕는 함수
async def at_home(store, where="living"):
    """귀가 맞이 → 고르기, 귀가 맞이 이동이 끝나 Temi 는 where 에 서 있고, 귀가 맞이 뒤 60초가 지났다."""
    await arrive(store)
    await go(store, "robot_arrived", {"location": "entrance"})
    if where != "entrance":
        await go(store, "robot_arrived", {"location": where})
    store.clock.advance(seconds=dv.ARRIVAL_GRACE_SEC + 1)


async def door(store, is_open=True, **extra):
    return await go(store, "door", {"door_id": "entrance", "open": is_open, **extra}, role="sim")


async def say(store, text):
    return await go(store, "child_say", {"text": text})


async def tick(store, seconds=0):
    if seconds:
        store.clock.advance(seconds=seconds)
    return await go(store, "tick", {}, role="system")


async def answer(store, ans, role="parent"):
    return await go(store, "door_visitor", {"answer": ans}, role=role)


def visitor(store):
    return store.state["safety"]["visitor"]


def card(store):
    return next((a for a in store.state["parent"]["approvals"] if a["type"] == dv.APPROVAL_TYPE), None)


def says(res):
    return [e["text"] for e in res.events if e.get("kind") == "say"]


def gotos(res):
    return [a["location"] for a in res.robot_actions if a.get("action") == "goto"]


def notes(store, title):
    return [n for n in store.state["parent"]["notifications"] if n["title"] == title]


# ================================================================ 1) 시작
async def test_door_open_while_child_home_goes_to_entrance_and_asks_parent(store):
    # Arrange
    await at_home(store)
    # Act
    res = await door(store)
    # Assert: Temi 말·이동, 화면, 부모 카드·알림
    st = store.state
    assert says(res) == [dv.GO_LINE] and gotos(res) == ["entrance"]
    assert st["overlay"] == "door_visitor" and st["phase"] == "quest_select"
    v = visitor(store)
    assert v["step"] == "going" and v["return_to"] == "living" and v["quiet"] is False
    ap = card(store)
    assert ap["status"] == "pending" and ap["options"] == ["아니에요", "제가 왔어요"] and ap["id"] == v["approval_id"]
    assert ap["title"].startswith("현관문이 열렸어요 ") and ap["title"].endswith("지금 오셨어요?")
    n = notes(store, dv.NOTE_TITLE)
    assert len(n) == 1 and n[0]["level"] == "warning" and n[0].get("link") == "approvals"


async def test_arriving_at_entrance_asks_who_and_listens(store):
    await at_home(store)
    await door(store)
    res = await go(store, "robot_arrived", {"location": "entrance"})
    assert says(res) == [dv.ASK_LINE] and visitor(store)["step"] == "asking"
    assert store.state["dialog"]["listening"] is True


async def test_temi_already_at_entrance_asks_right_away(store):
    await at_home(store, where="entrance")
    res = await door(store)
    assert says(res) == [dv.ASK_LINE] and gotos(res) == [] and visitor(store)["step"] == "asking"


async def test_entrance_never_becomes_the_return_spot(store):
    # Temi 가 현관에 서 있었어도 경계 때 돌아갈 곳은 현관이 아니다 (주방 안전문과 같은 규칙)
    await at_home(store, where="entrance")
    await door(store)
    assert visitor(store)["return_to"] == "living"


async def test_failed_trip_to_entrance_waits_for_parent(store):
    await at_home(store)
    await door(store)
    res = await go(store, "robot_failed", {"location": "entrance", "reason": "stopped"})
    assert visitor(store)["step"] == "waiting" and says(res) == []


# ================================================================ 2) 엄마 귀가
async def test_parent_button_ends_day_with_summary(store):
    # Arrange: 장난감 구조대 하나를 끝내 둔다
    await start_toy(store)
    await go(store, "parent_override", {"quest_id": "q_toy", "status": "done"}, role="parent")
    await go(store, "robot_arrived", {"location": "living"})
    store.clock.advance(seconds=120)
    await door(store)
    await go(store, "robot_arrived", {"location": "entrance"})
    # Act: 카드 [제가 왔어요]
    res = await go(store, "approve", {"approval_id": card(store)["id"], "decision": "approved"}, role="parent")
    # Assert
    st = store.state
    assert st["phase"] == "parent_home" and st["overlay"] is None and visitor(store) is None
    line = says(res)[-1]
    assert line.startswith("엄마 왔다! 다녀오셨어요!") and "지우는 퀘스트 1개를 해서" in line and f"{st['score']['today']}점" in line
    assert card(store)["status"] == "approved" and card(store)["result"] == "parent_home"
    home = notes(store, dv.HOME_TITLE)
    assert len(home) == 1 and home[0]["level"] == "success" and "아이 말" not in home[0]["body"]
    assert any(l["kind"] == "door_visitor" and "parent_home" in l["text"] for l in st["log"])


async def test_parent_words_within_eta_window_count_as_parent_home(store):
    # Arrange: 귀가 예정 19:00, 지금 18:45
    await at_home(store)
    store.clock.set_fixed(store.clock.now().replace(hour=18, minute=45))
    await door(store)
    await go(store, "robot_arrived", {"location": "entrance"})
    # Act
    res = await say(store, "엄마 왔어")
    # Assert
    assert store.state["phase"] == "parent_home" and says(res)[-1].startswith("엄마 왔다!")
    assert "아이 말" in notes(store, dv.HOME_TITLE)[0]["body"]


async def test_dad_words_greet_dad(store):
    await at_home(store)
    store.clock.set_fixed(store.clock.now().replace(hour=19, minute=10))
    await door(store)
    res = await say(store, "아빠야")
    assert store.state["phase"] == "parent_home" and says(res)[-1].startswith("아빠 왔다! 다녀오셨어요!")


async def test_parent_words_outside_eta_window_are_not_enough(store):
    # Arrange: 16:01 — 귀가 예정 19:00 과 멀다
    await at_home(store)
    await door(store)
    await go(store, "robot_arrived", {"location": "entrance"})
    # Act
    res = await say(store, "엄마예요")
    # Assert: 기다리는 말, 확인은 계속, 들은 말은 부모 앱에 보인다
    assert says(res) == [dv.WAIT_LINE] and store.state["phase"] == "quest_select"
    assert visitor(store)["step"] == "asking" and visitor(store)["heard"] == "엄마예요"
    assert card(store)["status"] == "pending"
    assert any("말만으로는 확인하지 않아요" in l["text"] for l in store.state["log"])


async def test_delayed_eta_moves_the_voice_window(store):
    # 엄마가 30분 늦는다(19:30) — 19:40 의 "엄마 왔어"는 창 안
    await at_home(store)
    await go(store, "set_delay", {"delay_min": 30}, role="parent")
    store.clock.set_fixed(store.clock.now().replace(hour=19, minute=40))
    await door(store)
    await say(store, "엄마 왔어")
    assert store.state["phase"] == "parent_home"


async def test_parent_home_puts_unfinished_quest_on_hold_or_partial(store):
    # 진행 중 구조대: 하나 구했으면 부분 완료(점수 유지), 아니면 보류
    from tests.conftest import rfid
    await start_toy(store)
    await rfid(store, "bear")
    store.clock.advance(seconds=120)
    await door(store)
    await answer(store, "home")
    q = next(x for x in store.state["quests"] if x["id"] == "q_toy")
    assert q["status"] == "partial" and q["points_earned"] == 10 and q["partial_reason"] == dv.PARENT_HOME_REASON
    assert store.state["active_quest_id"] is None and store.state["toy_rescue"]["guide"] is None


async def test_parent_home_without_progress_holds_the_quest(store):
    await start_book(store)
    store.clock.advance(seconds=120)
    await door(store)
    res = await answer(store, "home")
    q = next(x for x in store.state["quests"] if x["id"] == "q_book")
    assert q["status"] == "hold" and store.state["active_quest_id"] is None
    assert says(res)[-1].endswith("오늘은 아직 끝낸 퀘스트가 없어요.")


async def test_door_while_parent_home_only_logs(store):
    await at_home(store)
    await door(store)
    await answer(store, "home")
    await door(store, False)
    res = await door(store)
    assert visitor(store) is None and says(res) == [] and store.state["phase"] == "parent_home"
    assert any("엄마가 집에 있어서" in l["text"] for l in store.state["log"])


# ================================================================ 3) 경계
async def test_no_confirmation_in_time_becomes_alert(store):
    # Arrange: 현관에서 묻는 중
    await at_home(store)
    await door(store)
    await go(store, "robot_arrived", {"location": "entrance"})
    # Act: 59초까지는 그대로, 60초에 경계
    r59 = await tick(store, 59)
    assert visitor(store)["step"] == "asking" and not says(r59)
    res = await tick(store, 1)
    # Assert
    st = store.state
    v = visitor(store)
    assert v["step"] == "alert" and v["alert_why"] == "timeout" and st["overlay"] == "door_visitor"
    assert gotos(res) == ["living"] and says(res) == [dv.ALERT_LINE]
    alert = notes(store, dv.ALERT_TITLE)
    assert len(alert) == 1 and alert[0]["level"] == "danger" and "확인이 없어서" in alert[0]["body"]
    assert st["call"]["status"] == "ringing" and st["call"]["auto"] is True
    assert card(store)["status"] == "pending"                   # 부모가 나중에 [제가 왔어요]를 누를 수 있다
    assert any("112 는 모의" in l["text"] for l in st["log"])


async def test_timeout_is_env_tunable(store, monkeypatch):
    monkeypatch.setenv("DOOR_VISITOR_TIMEOUT_SEC", "10")
    await at_home(store)
    await door(store)
    await tick(store, 9)
    assert visitor(store)["step"] == "going"
    await tick(store, 1)
    assert visitor(store)["step"] == "alert"


@pytest.mark.parametrize("raw", ["0", "abc", "-5", "nan"])
def test_bad_timeout_env_uses_default(monkeypatch, raw):
    monkeypatch.setenv("DOOR_VISITOR_TIMEOUT_SEC", raw)
    assert dv.timeout_sec() == dv.DEFAULT_TIMEOUT_SEC


async def test_not_parent_button_starts_alert_at_once(store):
    await at_home(store)
    await door(store)
    res = await go(store, "approve", {"approval_id": card(store)["id"], "decision": "declined"}, role="parent")
    v = visitor(store)
    assert v["step"] == "alert" and v["alert_why"] == "not_parent"
    assert card(store)["status"] == "declined" and card(store)["result"] == "not_parent"
    assert "아니라고 하셔서" in notes(store, dv.ALERT_TITLE)[0]["body"]
    assert says(res) == [dv.ALERT_LINE] and gotos(res) == ["living"]


async def test_alert_ends_when_parent_says_i_am_home(store):
    await at_home(store)
    await door(store)
    await answer(store, "not_home")
    res = await answer(store, "home")
    st = store.state
    assert st["phase"] == "parent_home" and visitor(store) is None and st["overlay"] is None
    assert st["call"]["status"] == "ended" and st["call"]["auto"] is False
    assert card(store)["status"] == "declined" and card(store)["result"] == "parent_home"
    assert says(res)[-1].startswith("엄마 왔다!")


async def test_parent_clear_ends_alert_and_resumes(store):
    await at_home(store)
    await door(store)
    await tick(store, 60)
    await go(store, "robot_arrived", {"location": "living"})
    res = await answer(store, "clear")
    st = store.state
    assert visitor(store) is None and st["overlay"] is None and st["phase"] == "quest_select"
    assert says(res)[0].startswith(dv.CLEAR_LINE)
    assert card(store)["status"] == "closed" and card(store)["result"] == "cleared"


async def test_alert_child_words_keep_child_with_temi(store):
    await at_home(store)
    await door(store)
    await tick(store, 60)
    await go(store, "robot_arrived", {"location": "living"})
    res = await say(store, "거실로 가")
    assert says(res) == [dv.ALERT_STAY_LINE] and gotos(res) == [] and visitor(store)["step"] == "alert"
    res = await say(store, "나갈게")                                  # 경계 중에는 외출로 보지 않는다
    assert visitor(store)["step"] == "alert" and notes(store, dv.OUT_TITLE) == []


async def test_clear_before_alert_leads_back_from_entrance(store):
    await at_home(store)
    await door(store)
    await go(store, "robot_arrived", {"location": "entrance"})
    res = await answer(store, "clear")
    assert gotos(res) == ["living"] and "이제 나 따라와! 거실로 가자." in says(res)[-1]


# ================================================================ 4) 아이 외출
async def test_leaving_words_before_door_open_notify_out_instead(store):
    # Arrange
    await at_home(store)
    await say(store, "놀이터 갔다 올게")
    store.clock.advance(seconds=30)
    # Act
    res = await door(store)
    # Assert: 현관 확인 없음, "지우가 나갔어요"
    assert visitor(store) is None and gotos(res) == [] and card(store) is None
    out = notes(store, dv.OUT_TITLE)
    assert len(out) == 1 and out[0]["body"].startswith("지우가 나갔어요")


async def test_leaving_words_too_long_before_do_not_count(store):
    await at_home(store)
    await say(store, "나갈게")
    store.clock.advance(seconds=dv.LEAVE_WINDOW_SEC + 1)
    await door(store)
    assert visitor(store) is not None and notes(store, dv.OUT_TITLE) == []


async def test_leaving_words_after_door_open_end_the_check(store):
    await at_home(store)
    await door(store)
    await go(store, "robot_arrived", {"location": "entrance"})
    store.clock.advance(seconds=20)
    res = await say(store, "나 놀이터 갔다 올게")
    assert visitor(store) is None and store.state["overlay"] is None
    assert says(res) == [dv.LEAVE_REPLY_LINE] and gotos(res) == []         # 바구니·문제로 돌아가지 않는다
    assert card(store)["status"] == "closed" and card(store)["result"] == "child_out"
    assert len(notes(store, dv.OUT_TITLE)) == 1


@pytest.mark.parametrize("text, expected", [
    ("나갈게", True), ("놀이터 갔다 올게", True), ("밖에 나갔다 올게", True), ("다녀올게", True), ("놀이터 갈게", True),
    ("안 나갈게", False), ("나가지 마", False), ("나갈래?", False), ("주방에서 나갈게", False), ("놀이터 갔다 왔어", False),
    ("화장실 갔다 올게", False), ("", False),
])
def test_leaving_words(text, expected):
    assert dv.leaving_words(text) is expected


@pytest.mark.parametrize("text, who", [
    ("엄마 왔어", "엄마"), ("엄마예요", "엄마"), ("아빠야", "아빠"), ("엄마가 왔어요", "엄마"), ("엄마다!", "엄마"),
    ("아버지 오셨어", "아빠"), ("엄마 다녀오셨어요", "엄마"),
    ("엄마 아니야", None), ("엄마 안 왔어", None), ("엄마야?", None), ("엄마 이야기 해 줘", None), ("엄마 언제 와", None),
    ("택배예요", None), ("응", None), ("엄마가 온다고 했어", None),
])
def test_parent_words(text, who):
    assert dv.parent_words(text) == who


@pytest.mark.parametrize("hm, inside", [("18:40", True), ("19:20", True), ("18:39", False), ("19:21", False)])
def test_eta_window(clock, hm, inside):
    h, m = (int(x) for x in hm.split(":"))
    assert dv.within_eta("19:00", clock.now().replace(hour=h, minute=m)) is inside
    assert dv.within_eta(None, clock.now()) is False and dv.within_eta("abc", clock.now()) is False


# ================================================================ 5) 끝 경우
async def test_door_open_again_during_check_is_ignored(store):
    await at_home(store)
    await door(store)
    await door(store, False)                                          # 닫혀도 확인은 이어 간다
    assert visitor(store)["step"] == "going"
    res = await door(store)
    assert says(res) == [] and gotos(res) == []
    assert len([a for a in store.state["parent"]["approvals"] if a["type"] == dv.APPROVAL_TYPE]) == 1


async def test_door_reopen_right_after_greeting_is_same_arrival(store):
    await arrive(store)
    await door(store, False)
    res = await door(store)
    assert visitor(store) is None and gotos(res) == [] and card(store) is None


async def test_server_restart_first_panel_report_is_only_a_baseline(store):
    await at_home(store)
    store.state["safety"]["door_entrance_open"] = None                # 서버가 막 켜져 문 상태를 모름
    res = await door(store, panel=True, temi_connected=True)
    assert visitor(store) is None and res.robot_actions == []


async def test_kitchen_danger_first_only_notifies_parent(store):
    await at_home(store)
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    res = await door(store)
    assert visitor(store) is None and store.state["overlay"] == "danger_door" and gotos(res) == []
    n = notes(store, dv.NOTE_TITLE)
    assert len(n) == 1 and "안전 상황" in n[0]["body"] and card(store) is None


async def test_emergency_only_logs(store):
    await at_home(store)
    await say(store, "살려주세요")
    await say(store, "살려주세요")
    assert store.state["overlay"] == "emergency"
    await door(store)
    assert visitor(store) is None and notes(store, dv.NOTE_TITLE) == []


async def test_kitchen_during_check_takes_priority_and_check_goes_parent_only(store):
    # Arrange: 현관으로 가는 중
    await at_home(store)
    await door(store)
    # Act: 주방 안전문이 열림
    res = await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    await tick(store)
    # Assert: 주방이 먼저, 돌아갈 곳은 현관이 아니다, 현관 확인은 부모 앱으로만
    st = store.state
    assert st["overlay"] == "danger_door" and gotos(res) == ["kitchen_watch"]
    assert st["safety"]["danger"]["return_to"] == "living"
    assert visitor(store)["quiet"] is True and card(store)["status"] == "pending"
    # 확인 시간이 지나면 부모 알림·자동 통화는 하지만 Temi 는 주방 안내를 이어 간다
    res = await tick(store, 60)
    assert visitor(store)["step"] == "alert" and dv.ALERT_LINE not in says(res)
    assert len(notes(store, dv.ALERT_TITLE)) == 1 and st["overlay"] == "danger_door"


async def test_progress_buttons_are_refused_during_check(store):
    await at_home(store)
    await door(store)
    with pytest.raises(ValueError, match="현관 확인 중"):
        await go(store, "choose_quest", {"quest_id": "q_toy"})


async def test_quest_is_paused_and_guide_resumes_after_clear(store):
    # Arrange: 구조대 중 바구니 앞
    await start_toy(store)
    store.clock.advance(seconds=120)
    # Act
    res = await door(store)
    assert gotos(res) == ["entrance"] and visitor(store)["return_to"] == "toy_box1"
    await go(store, "robot_arrived", {"location": "entrance"})
    res = await answer(store, "clear")
    # Assert: 바구니 안내로 돌아간다 (goto 한 번)
    assert gotos(res) == ["toy_box1"] and store.state["phase"] == "quest_running"


async def test_quiz_listening_stops_and_child_answers_are_not_graded(store):
    await start_book(store)
    store.state["quiz"]["listening"] = True
    store.clock.advance(seconds=120)
    await door(store)
    assert store.state["quiz"]["listening"] is False
    res = await say(store, "구름빵을 먹었어")
    assert res.llm_requests == [] and says(res) == [dv.WAIT_LINE]


async def test_break_waits_and_returns_to_break_screen(store):
    # Arrange: 쉬는 시간(거절 화면) 중
    await at_home(store)
    store.state["phase"] = "break"
    store.state["overlay"] = "refusal"
    store.state["refusal"].update(break_ends_at=(store.clock.now() + timedelta(seconds=30)).isoformat(), resume_phase="quest_select")
    await door(store)
    # Act: 쉬는 시간이 끝나도 확인 중에는 그대로
    await tick(store, 31)
    assert store.state["phase"] == "break" and store.state["overlay"] == "door_visitor"
    await answer(store, "clear")
    # Assert: 쉬는 시간 화면으로 돌아가고 다음 tick 에 쉬는 시간이 끝난다
    assert store.state["overlay"] == "refusal"
    await tick(store)
    assert store.state["phase"] == "quest_select"


async def test_answers_need_parent_role_and_an_open_check(store):
    await at_home(store)
    with pytest.raises(ValueError, match="확인할 현관문 열림이 없어요"):
        await answer(store, "home")
    await door(store)
    with pytest.raises(ValueError, match="parent"):
        await answer(store, "home", role="temi")
    with pytest.raises(ValueError, match="answer"):
        await go(store, "door_visitor", {"answer": "maybe"}, role="parent")
    with pytest.raises(ValueError, match="현관 확인은"):
        await go(store, "approve", {"approval_id": card(store)["id"], "decision": "later"}, role="parent")
    await answer(store, "home", role="sim")
    assert store.state["phase"] == "parent_home"


async def test_late_llm_answer_from_before_the_check_does_not_move(store):
    await at_home(store)
    r1 = await store.dispatch("temi", "child_say", {"text": "오늘 재밌는 일 있었어"}, wait_llm=False)
    turn = next(x for x in r1.llm_requests if x["fn"] == "converse")["ctx"]["turn"]
    await door(store)
    res = await store.dispatch("llm", "llm_converse", {"result": {"intent": "go", "to": "child_room", "speech": "갈게"},
                                                       "ctx": {"turn": turn, "text": "아이 방으로 가"}})
    assert gotos(res) == [] and visitor(store)["step"] == "going"


async def test_reset_drops_the_check(store):
    await at_home(store)
    await door(store)
    await store.reset("normal")
    assert visitor(store) is None and store.state["overlay"] is None


def test_rules_return_spot_skips_entrance_for_visitor_return():
    st = {"robot": {"location": "entrance", "moving_to": None, "lead": None, "task": None, "remote_connected": False}}
    assert rules._danger_return_to(st) == "living"
