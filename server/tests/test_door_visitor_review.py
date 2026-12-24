"""현관 확인 door_visitor 검토에서 확인된 결함 (SPEC 25.1, 2026-12-18 — 팀 확정 전 반영안).

- 경계는 부모 앱의 [제가 왔어요]·경계 풀기로만 끝난다(말로는 안 풀림). 바람·짐작·물음은 "왔다"·"나간다"가 아니다.
- 경계 중 주방·원격·충격·긴급이 끝나면 Temi 가 다시 아이 곁을 지킨다. 현관으로 가다 실패해도 돌아온다. 듣기가 꺼진 채 남지 않는다.
- 부모와 통화 중에는 Temi 가 말·이동을 하지 않고, 통화가 끝나도 퀘스트를 권하지 않는다.
- 나간 아이가 다시 문을 열거나 돌아오면 낯선 방문이 아니다. 늦게 온 LLM 결과·RFID 관찰은 확인이 끝난 뒤에.
"""
import pytest

from app import battery, rules
from app import door_visitor as dv
from tests.conftest import arrive, close_kitchen, go, quest, rfid, start_book, start_toy
from tests.test_door_visitor import answer, at_home, card, door, gotos, notes, says, say, tick, visitor


async def at_entrance(store):
    await at_home(store)
    await door(store)
    await go(store, "robot_arrived", {"location": "entrance"})


async def alert_at_home(store):
    """경계 중이고 Temi 는 아이 곁(거실)에 돌아와 있다. 자동 통화가 울리는 중."""
    await at_entrance(store)
    await answer(store, "not_home")
    await go(store, "robot_arrived", {"location": "living"})
    assert visitor(store)["step"] == "alert" and store.state["call"]["status"] == "ringing"


async def kitchen(store, is_open):
    return await go(store, "door", {"door_id": "kitchen", "open": is_open}, role="sim")


async def parent_picks_up(store):
    return await go(store, "call_answer", {"accept": True}, role="parent")


# ================================================================ 1) 경계는 말로 풀리지 않는다
@pytest.mark.parametrize("why", ["not_parent", "timeout"])
@pytest.mark.parametrize("words", ["엄마예요", "엄마 왔어", "아빠야"])
async def test_parent_words_never_end_the_alert_even_inside_eta_window(store, why, words):
    # Arrange: 귀가 예정 19:00, 지금 18:50
    await at_home(store)
    store.clock.set_fixed(store.clock.now().replace(hour=18, minute=50))
    await door(store)
    await go(store, "robot_arrived", {"location": "entrance"})
    await (answer(store, "not_home") if why == "not_parent" else tick(store, 60))
    # Act
    res = await say(store, words)
    # Assert: 경계·자동 통화 그대로, 들은 말은 부모 앱에 보인다
    v = visitor(store)
    assert v["step"] == "alert" and v["alert_why"] == why and v["heard"] == words
    assert store.state["phase"] == "quest_select" and store.state["call"]["status"] == "ringing"
    assert says(res) == [dv.ALERT_STAY_LINE] and notes(store, dv.HOME_TITLE) == []


# ================================================================ 2) 낱말 규칙
@pytest.mark.parametrize("text", [
    "엄마 왔으면 좋겠어", "엄마 왔나 봐", "엄마 왔을까", "엄마 오셨니", "엄마 왔냐", "엄마 왔는지 몰라", "엄마 다 했어", "엄마가 다 먹었어",
    "엄마 왔다 갔어", "엄마 왔다가 갔어", "엄마가요 이거 먹으래요", "친구 엄마 왔어", "엄마야 어디 있어", "어제 엄마 왔어",
])
def test_not_parent_arrival(text):
    assert dv.parent_words(text) is None


@pytest.mark.parametrize("text", ["엄마 왔어", "엄마 왔다", "엄마 왔네", "엄마 오셨어요", "엄마 다녀왔어", "우와 엄마다", "엄마 왔어 문 열어", "엄마요"])
def test_plain_parent_arrival_still_counts(text):
    assert dv.parent_words(text) == "엄마"


@pytest.mark.parametrize("text", [
    "나가서 놀고 싶어", "놀이터 가서 놀고 싶어", "나가서 놀면 안 돼", "나가서 놀아도 돼", "내일 나가서 놀 거야", "친구들은 나가서 놀아",
    "나갈래", "게임에서 나갈래", "게임에서 나갈게", "택배 아저씨 나간다", "엄마 나간다", "내일 놀이터 갈게", "숙제 다 하면 나갈게",
])
def test_not_leaving(text):
    assert dv.leaving_words(text) is False


@pytest.mark.parametrize("text", ["나갈게요", "나 이제 나간다", "나갔다 올게", "나가서 놀다 올게", "놀이터 가서 놀고 올게", "밖에 놀러 갔다 올게"])
def test_plain_leaving_still_counts(text):
    assert dv.leaving_words(text) is True


async def test_wish_at_the_door_does_not_confirm_the_parent(store):
    await at_home(store)
    store.clock.set_fixed(store.clock.now().replace(hour=18, minute=50))
    await door(store)
    await go(store, "robot_arrived", {"location": "entrance"})
    res = await say(store, "엄마 왔으면 좋겠어")
    assert says(res) == [dv.WAIT_LINE] and visitor(store)["step"] == "asking"


# ================================================================ 3) 경계 중 끼어든 안전 상황·원격이 끝난 뒤
async def test_kitchen_during_alert_gives_the_child_back_to_temi(store):
    # Arrange
    await start_toy(store)
    store.clock.advance(seconds=120)
    await door(store)
    await answer(store, "not_home")
    await go(store, "robot_arrived", {"location": "toy_box1"})
    await kitchen(store, True)
    await tick(store)
    assert visitor(store)["quiet"] is True
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    # Act
    res = await close_kitchen(store)
    # Assert: 퀘스트를 이어 가지 않고 "나랑 같이 있자", 자동 통화도 끊기지 않는다
    st = store.state
    assert st["overlay"] == "door_visitor" and visitor(store)["quiet"] is False and visitor(store)["step"] == "alert"
    assert says(res)[-1].endswith(dv.ALERT_LINE) and "집으로 갈게" not in says(res)[-1] and gotos(res) == ["toy_box1"]
    assert st["call"]["status"] == "ringing" and st["robot"]["lead"] is None
    res = await go(store, "robot_arrived", {"location": "toy_box1"})
    assert says(res) == [] and st is not store.state and store.state["dialog"]["listening"] is True


async def test_kitchen_closing_without_alert_still_ends_its_call(store):
    await at_home(store)
    await kitchen(store, True)
    await close_kitchen(store)
    assert store.state["call"]["status"] == "ended"


async def test_remote_disconnect_during_alert_returns_to_the_child(store):
    await alert_at_home(store)
    await go(store, "remote_connect", {"on": True}, role="parent")
    await tick(store, 1)
    assert store.state["overlay"] is None and visitor(store)["quiet"] is True
    res = await go(store, "remote_connect", {"on": False}, role="parent")
    assert store.state["overlay"] == "door_visitor" and says(res) == [dv.ALERT_LINE]


async def test_timeout_during_safety_mode_hands_over_when_it_ends(store):
    # Arrange: 현관에서 묻는 중 큰 충격 → 안전 모드 동안 확인 시간이 지난다
    await at_entrance(store)
    await go(store, "impact", {"g": 9.5}, role="sim")
    assert store.state["overlay"] == "safety_hold"
    res = await tick(store, 60)
    assert visitor(store)["step"] == "alert" and dv.ALERT_LINE not in " ".join(says(res))
    # Act: 안전 모드가 풀린다
    res = await tick(store, rules.SAFETY_MODE_COOLDOWN_SEC)
    # Assert
    assert store.state["overlay"] == "door_visitor" and gotos(res) == ["living"]
    assert says(res)[-1] == f"이제 괜찮아. {dv.ALERT_LINE}"


# ================================================================ 4) 현관으로 가다 실패
@pytest.mark.parametrize("ending", ["timeout", "not_home", "clear"])
async def test_failed_trip_still_brings_temi_back(store, ending):
    # Arrange: 바구니 앞에서 현관으로 가다 복도에서 막혔다 — location 은 옛 자리(toy_box1)
    await start_toy(store)
    store.clock.advance(seconds=120)
    await door(store)
    store.clock.advance(seconds=8)
    res = await go(store, "robot_failed", {"location": "entrance", "reason": "obstacle"})
    assert visitor(store)["step"] == "waiting" and store.state["robot"]["location"] == "toy_box1"
    assert says(res) == [] and store.state["dialog"]["listening"] is True      # "나갈게"를 들을 수 있다
    # Act
    res = await (tick(store, 60) if ending == "timeout" else answer(store, ending))
    # Assert
    assert gotos(res) == ["toy_box1"]


async def test_failed_return_trip_in_alert_listens(store):
    await at_entrance(store)
    await answer(store, "not_home")
    assert store.state["dialog"]["listening"] is False          # 돌아가는 중에는 듣지 않는다
    await go(store, "robot_failed", {"location": "living", "reason": "timeout"})
    assert store.state["robot"]["moving_to"] is None and store.state["dialog"]["listening"] is True
    assert visitor(store)["step"] == "alert"


# ================================================================ 5) 외출·돌아옴
async def test_leaving_right_after_arrival_is_reported(store):
    # Arrange: 귀가 20초 뒤 나간다는 말, 30초에 문 열림 — 귀가 맞이 60초 안이지만 외출이다
    await arrive(store)
    await door(store, False)
    store.clock.advance(seconds=20)
    await say(store, "놀이터 갔다 올게")
    store.clock.advance(seconds=10)
    await door(store)
    assert visitor(store) is None and len(notes(store, dv.OUT_TITLE)) == 1


async def test_leaving_words_after_reopening_within_arrival_grace(store):
    await arrive(store)
    await door(store, False)
    store.clock.advance(seconds=10)
    await door(store)
    assert notes(store, dv.OUT_TITLE) == []
    store.clock.advance(seconds=3)
    await say(store, "나갈게")
    assert len(notes(store, dv.OUT_TITLE)) == 1


async def test_reopening_right_after_going_out_is_the_same_outing(store):
    await at_home(store)
    await say(store, "놀이터 갔다 올게")
    await door(store)
    await door(store, False)
    store.clock.advance(seconds=2)
    res = await door(store)                       # 놓고 간 것이 있어 다시 열림
    assert visitor(store) is None and gotos(res) == [] and len(notes(store, dv.OUT_TITLE)) == 1
    await tick(store, 61)
    assert notes(store, dv.ALERT_TITLE) == [] and store.state["call"]["status"] == "none"


async def test_child_coming_back_is_not_a_visitor(store):
    # Arrange
    await at_home(store)
    await say(store, "나갈게")
    await door(store)
    await door(store, False)
    store.clock.advance(seconds=30 * 60)
    # Act
    res = await door(store)
    # Assert
    assert says(res) == [dv.BACK_LINE] and visitor(store) is None and card(store) is None
    back = notes(store, dv.BACK_TITLE)
    assert len(back) == 1 and "지우가 돌아온 것 같아요" in back[0]["body"]
    # 한 번 돌아온 뒤의 열림은 평소대로 확인한다
    await door(store, False)
    store.clock.advance(seconds=dv.ARRIVAL_GRACE_SEC + 1)
    await door(store)
    assert visitor(store) is not None


async def test_child_heard_at_home_clears_the_outing(store):
    """나갔다고 봤는데 아이 말이 들리면 집에 있는 것 — 다음 열림은 낯선 방문일 수 있으니 확인한다."""
    await at_home(store)
    await say(store, "나갈게")
    await door(store)
    await door(store, False)
    store.clock.advance(seconds=5 * 60)
    await say(store, "심심해")
    await door(store)
    assert visitor(store) is not None


# ================================================================ 6) 늦게 온 LLM 결과·RFID
async def test_late_grade_waits_until_the_check_ends(store):
    # Arrange: 답을 채점하는 사이 문이 열렸다
    await start_book(store)
    store.clock.advance(seconds=120)
    quiz = store.state["quiz"]
    assert quiz["questions"] and quiz["listening"]
    r = await store.dispatch("temi", "child_say", {"text": "정답"}, wait_llm=False)
    ctx = next(x for x in r.llm_requests if x["fn"] == "grade_answer")["ctx"]
    await door(store)
    # Act
    res = await store.dispatch("llm", "llm_grade_answer", {"result": {"correct": True, "feedback": "맞아!"}, "ctx": ctx})
    # Assert: 말하지도 듣지도 않는다, 끝나면 같은 문제를 다시 묻는다
    assert says(res) == [] and store.state["quiz"]["idx"] == 0 and store.state["dialog"]["listening"] is False
    await go(store, "robot_arrived", {"location": "entrance"})
    await answer(store, "clear")
    res = await go(store, "robot_arrived", {"location": store.state["robot"]["moving_to"]})
    assert "1번 문제!" in says(res)[-1]


async def test_late_quiz_is_stored_and_asked_after_the_check(store):
    await start_book(store)
    qs = store.state["quiz"]["questions"]
    store.state["quiz"].update(questions=[], listening=False)
    store.clock.advance(seconds=120)
    await go(store, "robot_arrived", {"location": "living"})
    await door(store)
    res = await store.dispatch("llm", "llm_generate_quiz", {"result": {"questions": qs}, "ctx": {"quest_id": "q_book"}})
    assert says(res) == [] and store.state["quiz"]["questions"] and store.state["quiz"]["listening"] is False


async def test_late_order_suggestion_is_asked_after_the_check(store):
    # Arrange: 피곤해 → 순서 제안을 만드는 사이 문이 열렸다
    await at_home(store)
    store.state["dialog"]["pending_offer"] = None
    await door(store)
    res = await store.dispatch("llm", "llm_plan_order", {"result": {"order": ["q_book", "q_toy"], "speech": "독서 퀴즈부터 하면 어때?"}})
    assert says(res) == [] and store.state["dialog"]["temi_says"] == dv.GO_LINE
    # Act: 경계까지 갔다가 아이 곁에서 풀림
    await answer(store, "not_home")
    await go(store, "robot_arrived", {"location": "living"})
    res = await answer(store, "clear")
    # Assert
    assert says(res)[-1] == f"{dv.CLEAR_LINE} 독서 퀴즈부터 하면 어때?"
    assert [x["cmd"] for x in store.state["dialog"]["choices"]] == ["answer_suggestion"] * 2
    await go(store, "answer_suggestion", {"accept": True})
    assert store.state["refusal"]["pending_suggestion"] is None


async def test_last_toy_during_check_defers_the_floor_observation(store):
    # Arrange: 마지막 하나만 남은 구조대
    await start_toy(store)
    await rfid(store, "bear")
    await rfid(store, "dino")
    store.clock.advance(seconds=120)
    await door(store)
    # Act
    res = await rfid(store, "rabbit")
    # Assert: 칭찬만 — 관찰·완료는 확인이 끝난 뒤
    assert len(says(res)) == 1 and not any(a["action"] == "camera" for a in res.robot_actions)
    assert store.state["toy_rescue"]["observation"] is None and quest(store, "q_toy")["status"] == "active"
    await answer(store, "clear")
    assert quest(store, "q_toy")["status"] == "done"


# ================================================================ 7) 통화 중·통화 끝
async def test_temi_stays_quiet_while_parent_and_child_talk(store):
    await alert_at_home(store)
    await parent_picks_up(store)
    for text in ("엄마 문 앞에 누가 있어", "무서워", "엄마야"):
        assert says(await say(store, text)) == []
    assert visitor(store)["step"] == "alert" and store.state["call"]["status"] == "connected"
    await say(store, "끊어")
    assert store.state["call"]["status"] == "ended" and visitor(store)["step"] == "alert"


async def test_hanging_up_during_alert_does_not_offer_quests(store):
    await alert_at_home(store)
    await parent_picks_up(store)
    res = await go(store, "end_call", {}, role="parent")
    assert says(res) == [dv.ALERT_LINE] and store.state["overlay"] == "door_visitor" and store.state["dialog"]["pending_offer"] is None


async def test_hanging_up_during_kitchen_danger_does_not_offer_quests(store):
    await at_home(store)
    await kitchen(store, True)
    await parent_picks_up(store)
    res = await go(store, "end_call", {}, role="parent")
    assert says(res) == [] and store.state["overlay"] == "danger_door"


async def test_incoming_native_call_silences_the_timeout_alert(store):
    # Arrange: 부모가 카드를 보고 temi 앱으로 로봇에 걸었다
    await at_entrance(store)
    await go(store, "call_native", {"state": "incoming", "session": "s1"})
    assert store.state["call"]["status"] == "connected"
    # Act: 확인 시간이 지난다
    res = await tick(store, 60)
    # Assert: 부모 알림은 가지만 Temi 는 말·이동을 하지 않는다
    assert visitor(store)["step"] == "alert" and says(res) == [] and gotos(res) == []
    body = notes(store, dv.ALERT_TITLE)[0]["body"]
    assert "영상통화를 걸어요" not in body and "지금 통화로" in body
    # 통화가 끝나면 그때 돌아가며 말한다
    res = await go(store, "call_native", {"state": "ENDED", "session": "s1"})
    assert says(res) == [dv.ALERT_LINE] and gotos(res) == ["living"] and store.state["dialog"]["listening"] is False


async def test_parent_home_during_a_call_greets_after_it_ends(store):
    await alert_at_home(store)
    await parent_picks_up(store)
    res = await answer(store, "home")
    assert says(res) == [] and store.state["phase"] == "parent_home" and store.state["overlay"] == "call"
    res = await go(store, "end_call", {}, role="parent")
    assert says(res)[-1].startswith("엄마 왔다! 다녀오셨어요!") and store.state["safety"]["home_greeting"] is None


# ================================================================ 8) 112 긴급 중
async def emergency(store):
    await say(store, "살려주세요")
    await say(store, "살려주세요")
    assert store.state["overlay"] == "emergency"


async def test_timeout_in_emergency_waits_until_it_ends(store):
    await at_entrance(store)
    await emergency(store)
    await tick(store, 61)
    assert notes(store, dv.ALERT_TITLE) == [] and store.state["call"]["status"] == "none" and visitor(store)["step"] == "asking"
    # 긴급이 끝나면 그때 경계
    await go(store, "end_emergency", {}, role="sim")
    assert visitor(store)["step"] == "alert" and len(notes(store, dv.ALERT_TITLE)) == 1
    assert store.state["call"]["status"] == "ringing" and store.state["overlay"] == "door_visitor"


async def test_not_parent_in_emergency_is_kept_for_later(store):
    await at_entrance(store)
    await emergency(store)
    await answer(store, "not_home")
    assert notes(store, dv.ALERT_TITLE) == [] and card(store)["status"] == "declined"
    await go(store, "end_emergency", {}, role="sim")
    assert visitor(store)["step"] == "alert" and visitor(store)["alert_why"] == "not_parent"


async def test_outing_in_emergency_only_logs(store):
    await at_home(store)
    await say(store, "나갈게")
    await emergency(store)
    await door(store)
    assert notes(store, dv.OUT_TITLE) == []


# ================================================================ 9) 엄마 귀가 마무리
async def test_home_confirmed_during_kitchen_danger_greets_after_and_does_not_lead_back(store):
    # Arrange: 바구니 앞 → 현관으로 가던 중 주방 안전문
    await start_toy(store)
    store.clock.advance(seconds=120)
    await door(store)
    await kitchen(store, True)
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    res = await answer(store, "home")
    assert says(res) == [] and store.state["phase"] == "parent_home"
    # Act
    res = await close_kitchen(store)
    # Assert: 인사는 하고, 하던 바구니로 앞장서지 않는다(거실로만)
    assert "엄마 왔다! 다녀오셨어요!" in says(res)[-1] and "따라와" not in says(res)[-1] and gotos(res) == ["living"]
    res = await go(store, "robot_arrived", {"location": "living"})
    assert says(res) == []


async def test_partial_points_reaching_goal_still_request_the_reward(store):
    # Arrange: 목표 20, 장난감 둘(잠정 20점)
    await start_toy(store)
    store.state["score"]["goal"] = 20
    await rfid(store, "bear")
    await rfid(store, "dino")
    store.clock.advance(seconds=120)
    await door(store)
    # Act
    res = await answer(store, "home")
    # Assert: 단계는 귀가 그대로, 보상 카드가 생긴다
    rewards = [a for a in store.state["parent"]["approvals"] if a["type"] == "reward"]
    assert store.state["phase"] == "parent_home" and [a["status"] for a in rewards] == ["pending"]
    assert says(res)[-1].startswith("엄마 왔다!") and len(notes(store, "목표 달성")) == 1
    await go(store, "approve", {"approval_id": rewards[0]["id"], "decision": "approved"}, role="parent")
    assert store.state["score"]["reward_granted"] is True and store.state["phase"] == "parent_home"


# ================================================================ 10) 충전·연결 끊김
async def test_charge_trip_is_resumed_after_the_check(store, monkeypatch):
    monkeypatch.setenv(battery.AUTO_LEVEL_ENV, str(battery.AUTO_LEVEL_DEFAULT))
    await at_home(store)
    store.state["dialog"].update(pending_offer=None, choices=[])
    await go(store, "battery", {"level": 14, "charging": False})
    assert store.state["robot"]["moving_to"] == battery.HOME_BASE
    await door(store)
    assert store.state["robot"]["charge_pending"]["by"] == "auto"
    await go(store, "robot_arrived", {"location": "entrance"})
    await answer(store, "home")
    res = await tick(store, 1)
    assert gotos(res) == [battery.HOME_BASE]


async def test_disconnected_temi_is_not_sent_to_the_door(store):
    # Arrange·Act: 문 패널은 되는데 Temi 화면이 서버에 붙어 있지 않다
    await at_home(store)
    await door(store, False, panel=True)                # 문 패널의 첫 보고(닫힘) = 기준
    res = await door(store, panel=True, temi_connected=False)
    assert gotos(res) == [] and store.state["robot"]["moving_to"] is None and visitor(store)["step"] == "waiting"
    assert "연결이 끊겨서" in card(store)["detail"] and len(notes(store, dv.NOTE_TITLE)) == 1
    store.clock.advance(seconds=60)
    res = await go(store, "tick", {"temi_connected": False}, role="system")
    assert visitor(store)["step"] == "alert" and gotos(res) == [] and store.state["robot"]["moving_to"] is None
    assert store.state["call"]["status"] == "ringing"
    # 다시 붙으면 아이 곁 말을 한다
    res = await go(store, "tick", {"temi_connected": True}, role="system")
    assert says(res) == [dv.ALERT_LINE]
    res = await go(store, "tick", {"temi_connected": True}, role="system")
    assert says(res) == []


async def test_temi_dropping_mid_trip_goes_back_when_it_reconnects(store):
    await at_home(store)
    await door(store, False, panel=True)                # 문 패널의 첫 보고(닫힘) = 기준
    await door(store, panel=True, temi_connected=True)
    assert store.state["robot"]["moving_to"] == "entrance"
    store.clock.advance(seconds=60)
    res = await go(store, "tick", {"temi_connected": False}, role="system")
    assert gotos(res) == [] and store.state["robot"]["moving_to"] is None
    res = await go(store, "tick", {"temi_connected": True}, role="system")
    assert gotos(res) == ["living"]
