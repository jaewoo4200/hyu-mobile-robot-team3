"""SPEC 23 충전하러 가기·Temi 배터리 (서버): 말 규칙(긍정·부정 — 물건 낱말·지난 일·질문·가져오기), "충전하러 가"를 charge 로 통일,
바로 출발(task go + charge)·도착 "충전 시작!"·실패, 이미 충전 중·이미 홈베이스로 가는 중·홈베이스에 있어도 다시 보내기,
바쁠 때 미룸(퀘스트·게임·귀가 맞이)과 화면이 비면 출발·30분 버림·충전 시작이면 지움, 안전 화면·통화·원격 중 거절(미루지도 않음),
부모 앱·시뮬레이터 send_to_charge(역할·400 이유), battery cmd 검증(400/ack)·상태·리셋해도 이어 감, 배터리 질문 대답(10분 넘은 값은 모름),
배터리 부족 자동 복귀(문턱 env·0 이면 끔·한 번만·재무장·바쁠 때 미룸과 경고 한 번·홈베이스면 안 함·안전·원격 중 안 함·부모 알림 한 번),
LLM converse charge intent(스키마·프롬프트·mock·서버 재확인)."""
import pytest
from fastapi.testclient import TestClient

from app import battery, intents, wording
from app.llm import AnthropicLLM, MockLLM
from app.main import Store, create_app
from app.seed import build_state
from app.state import PAST_STORY_LINE, apply
from tests.conftest import arrive, go, start_toy

PENDING_MAX_MIN = battery.PENDING_MAX_SEC // 60


@pytest.fixture(autouse=True)
def default_auto_level(monkeypatch):
    """poc/.env 에 AUTO_CHARGE_LEVEL 을 적어 두어도 이 시험은 기본 문턱(15)으로 본다 (conftest 의 다른 env 고정과 같은 까닭)."""
    monkeypatch.setenv(battery.AUTO_LEVEL_ENV, str(battery.AUTO_LEVEL_DEFAULT))


def says(res):
    return [e["text"] for e in res.events if e.get("kind") == "say"]


def gotos(res):
    return [a for a in res.robot_actions if a.get("action") == "goto"]


def rb(store):
    return store.state["robot"]


def notes(store):
    return [n for n in store.state["parent"]["notifications"] if n["title"] == battery.NOTE_TITLE]


async def say(store, text):
    return await go(store, "child_say", {"text": text})


async def level(store, value, charging=False, role="temi"):
    return await go(store, "battery", {"level": value, "charging": charging}, role=role)


async def tick(store):
    return await go(store, "tick", {}, role="system")


async def leave_home_base(store, where="living"):
    """홈베이스(시작 위치)를 떠나 다른 곳에 서 있게 한다 — 자동 복귀는 홈베이스에 있으면 하지 않는다."""
    await go(store, "robot_arrived", {"location": where})
    assert rb(store)["location"] == where


async def converse(store, text, result):
    """아이 말 → converse 요청 → LLM 결과(result)를 그대로 돌려받은 결과 (실제 LLM 대신)."""
    now = store.clock.now()
    r1 = apply(store.state, "temi", "child_say", {"text": text}, now)
    req = next(x for x in r1.llm_requests if x["fn"] == "converse")
    return apply(r1.state, "llm", req["then"], {"result": result, "ctx": req["ctx"]}, now)


# ================================================================ 1) 말 규칙 (23.2·23.4)
@pytest.mark.parametrize("text", ["충전해", "충전해 줘", "충전 좀 해", "충전하러 가", "충전하러 가자", "충전하러 가라", "배터리 충전해",
                                  "충전기로 가", "충전하고 와", "가서 충전해", "테미야 충전하러 가", "홈베이스 가서 충전해",
                                  "충전하러 갈래?", "충전해 줄래?", "이제 충전 좀 해 줘", "충전대로 가 줘"])
def test_charge_said_reads_requests_to_temi(text):
    assert intents.charge_said(text) is True
    assert intents.rule_command(text) == {"intent": "charge"}


@pytest.mark.parametrize("text", ["엄마 폰 충전해야 돼", "패드 충전해 줘", "닌텐도 충전기 어딨어", "충전기 가져와", "장난감 자동차 충전해 줘",
                                  "어제 충전했어", "충전 다 됐어?", "충전 중이야?", "충전해?", "밥 먹으러 가", "충전하지 마",
                                  "충전 안 해도 돼", "엄마가 충전하래", "나 충전해야 돼", "충전"])
def test_charge_said_ignores_objects_past_questions_and_negations(text):
    assert intents.charge_said(text) is False
    assert (intents.rule_command(text) or {}).get("intent") != "charge"


def test_charge_to_go_is_unified_to_charge_in_mock_rules():
    # Arrange·Act
    charge, plain = intents.parse("충전하러 가"), intents.parse("홈베이스로 가")
    # Assert: '충전하러 가'는 go 가 아니라 charge, 충전 말 없는 홈베이스는 지금처럼 go
    assert charge["intent"] == "charge" and charge["move"] is True
    assert plain["intent"] == "go" and plain["to"] == "home_base"


@pytest.mark.parametrize("text", ["배터리 얼마야?", "배터리 얼마나 남았어?", "충전 다 됐어?", "충전 중이야?", "배터리 몇 퍼센트야",
                                  "충전됐어", "충전하고 있어?", "너 배터리 괜찮아?"])
def test_battery_question_reads_questions_about_temi(text):
    assert intents.battery_question(text) is True


@pytest.mark.parametrize("text", ["배터리 충전해", "패드 배터리 얼마야", "충전기 어딨어", "충전하고 있어", "어제 충전 다 됐어?", "충전해",
                                  "오늘 날씨 어때?"])
def test_battery_question_ignores_commands_other_things_and_past(text):
    assert intents.battery_question(text) is False


@pytest.mark.parametrize("text, why", [("엄마 폰 충전해야 돼", "object"), ("충전기 가져와 줘", "carry"), ("충전하지 마", "negated"),
                                       ("엄마가 너 충전하래", "reported"), ("충전하면 뭐가 좋아?", "question"),
                                       ("장난감 다 치웠으니까 충전하러 가", None), ("충전하러 갈래?", None)])
def test_charge_blocked_gives_reason_for_llm_recheck(text, why):
    assert intents.charge_blocked(text) == why


# ================================================================ 2) 바로 출발·도착·실패 (23.2)
async def test_idle_charge_word_sends_temi_to_home_base(store):
    # Arrange: 대기(idle), 거실에 서 있다
    await leave_home_base(store)
    # Act
    res = await say(store, "충전해 줘")
    # Assert: 말로 시킨 이동(12.2)과 같은 길 — task go + charge
    assert gotos(res) == [{"action": "goto", "location": "home_base"}]
    assert says(res) == [battery.GO_LINE]
    t = rb(store)["task"]
    assert t["kind"] == "go" and t["to"] == "home_base" and t["charge"] is True and t["by"] == "child"
    assert rb(store)["moving_to"] == "home_base" and rb(store)["charge_pending"] is None


async def test_arrival_says_charge_start_instead_of_place_name(store):
    # Arrange
    await leave_home_base(store)
    await say(store, "충전하러 가")
    # Act
    res = await go(store, "robot_arrived", {"location": "home_base"})
    # Assert
    assert says(res) == [battery.ARRIVED_LINE] and rb(store)["task"] is None


async def test_failed_trip_says_charge_failure_line(store):
    # Arrange
    await leave_home_base(store)
    await say(store, "충전하러 가")
    # Act
    res = await go(store, "robot_failed", {"location": "home_base", "reason": "timeout"})
    # Assert
    assert says(res) == [battery.FAILED_LINE] and rb(store)["task"] is None


async def test_at_home_base_not_charging_resends_goto_to_redock(store):
    # Arrange: 시작 위치가 홈베이스, 충전 중이 아님
    await level(store, 60, charging=False)
    assert rb(store)["location"] == "home_base"
    # Act
    res = await say(store, "충전해")
    # Assert: "여기가 벌써 홈베이스야!"가 아니라 다시 보낸다(충전대에 다시 붙게)
    assert gotos(res) == [{"action": "goto", "location": "home_base"}] and says(res) == [battery.GO_LINE]


async def test_already_charging_does_not_move(store):
    # Arrange
    await level(store, 70, charging=True)
    # Act
    res = await say(store, "충전해")
    # Assert
    assert gotos(res) == [] and says(res) == [battery.ALREADY_LINE] and rb(store)["task"] is None


async def test_stale_charging_value_is_not_trusted(store):
    # Arrange: 11분 전 '충전 중' 값
    await level(store, 70, charging=True)
    store.clock.advance(minutes=11)
    # Act
    res = await say(store, "충전해")
    # Assert: 모르는 값이라 다시 보낸다
    assert gotos(res) == [{"action": "goto", "location": "home_base"}]


async def test_already_heading_home_base_is_not_sent_again(store):
    # Arrange: 아이가 "홈베이스로 가"라고 해서 가는 중 (mock converse → go)
    await leave_home_base(store)
    await say(store, "홈베이스로 가")
    assert rb(store)["moving_to"] == "home_base"
    # Act
    res = await say(store, "충전해")
    # Assert: 같은 곳 goTo 를 또 보내지 않고, 그 이동이 충전하러 가는 것이 된다
    assert gotos(res) == [] and says(res) == [battery.GOING_LINE] and rb(store)["task"]["charge"] is True


async def test_child_follow_is_replaced_by_charge_trip(store):
    # Arrange: 따라오는 중
    await say(store, "따라와")
    assert rb(store)["task"]["kind"] == "follow"
    # Act
    res = await say(store, "충전하러 가")
    # Assert: 아이의 새 명령이 이어받는다 (미루지 않음)
    assert gotos(res) and rb(store)["task"]["charge"] is True and rb(store)["charge_pending"] is None


# ================================================================ 3) 바쁠 때 미룸 (23.2)
async def test_quest_running_defers_and_goes_after_quest_ends(store):
    # Arrange
    await start_toy(store)
    # Act 1: 퀘스트 중의 충전 말
    res = await say(store, "충전해 줘")
    # Assert 1: 떠나지 않고 미룬다 — 퀘스트 화면은 그대로(말만)
    assert gotos(res) == [] and says(res) == [battery.PENDING_LINE]
    assert rb(store)["charge_pending"] == {"by": "child", "at": "2026-11-02T16:00:00+09:00"}
    assert store.state["phase"] == "quest_running"
    # Act 2: 퀘스트가 끝나 고르기 화면 → 다음 tick
    await go(store, "parent_override", {"quest_id": "q_toy", "status": "done"}, role="parent")
    res = await tick(store)
    # Assert 2: 화면이 비어서 출발 — 고르기 버튼(퀘스트 제안)은 화면에 남는다
    assert gotos(res) == [{"action": "goto", "location": "home_base"}] and says(res) == [battery.LATER_GO_LINE]
    assert rb(store)["charge_pending"] is None and rb(store)["task"]["charge"] is True
    assert any(ch.get("cmd") == "offer_answer" for ch in store.state["dialog"]["choices"])


async def test_pending_is_dropped_after_thirty_minutes(store):
    # Arrange
    await start_toy(store)
    await say(store, "충전해")
    # Act
    store.clock.advance(minutes=PENDING_MAX_MIN + 1)
    res = await tick(store)
    # Assert
    assert rb(store)["charge_pending"] is None and gotos(res) == []


async def test_pending_is_cleared_when_charging_starts(store):
    # Arrange
    await start_toy(store)
    await say(store, "충전해")
    # Act: 누가 충전대에 올려 줬다
    await level(store, 40, charging=True)
    # Assert
    assert rb(store)["charge_pending"] is None


async def test_game_defers_charge(store):
    # Arrange
    await say(store, "가위바위보 하자")
    assert store.state["game"]
    # Act
    res = await say(store, "충전해")
    # Assert: 게임은 그대로, 충전은 미룸
    assert gotos(res) == [] and rb(store)["charge_pending"]["by"] == "child" and store.state["game"]


async def test_greeting_defers_charge_without_reading_it_as_mood(store):
    # Arrange
    await go(store, "child_detected")
    assert store.state["phase"] == "greeting"
    # Act
    res = await say(store, "충전 해줘")
    # Assert: 기분 대답('해줘' = 응)으로 읽지 않는다
    assert store.state["phase"] == "greeting" and store.state["mood"] is None
    assert says(res) == [battery.PENDING_LINE] and rb(store)["charge_pending"]


# ================================================================ 4) 안 가는 때 (23.2)
async def test_remote_control_refuses_without_pending(store):
    # Arrange
    await go(store, "remote_connect", {"on": True}, role="parent")
    # Act
    res = await say(store, "충전해")
    # Assert
    assert gotos(res) == [] and says(res) == [wording.STAY_LINE] and rb(store)["charge_pending"] is None


async def test_kitchen_door_safety_screen_refuses_and_keeps_screen(store):
    # Arrange
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    before = store.state["dialog"]["temi_says"]
    # Act
    res = await say(store, "충전해")
    # Assert: 말만 하고 화면의 안전 안내는 그대로
    assert gotos(res) == [] and wording.STAY_LINE in says(res)
    assert store.state["dialog"]["temi_says"] == before and rb(store)["charge_pending"] is None


async def test_call_screen_talk_is_for_parent_not_charge(store):
    # Arrange
    await arrive(store)
    await go(store, "call_parent", {})
    assert store.state["overlay"] == "call"
    # Act
    res = await say(store, "충전해")
    # Assert
    assert gotos(res) == [] and rb(store)["charge_pending"] is None


# ================================================================ 5) 부모 앱·시뮬레이터 「충전하러 보내기」 (23.2)
async def test_parent_button_sends_temi_with_parent_by(store):
    # Arrange
    await leave_home_base(store)
    # Act
    res = await go(store, "send_to_charge", {}, role="parent")
    # Assert
    assert gotos(res) and says(res) == [battery.SENT_LINE] and rb(store)["task"]["by"] == "parent"


async def test_parent_button_during_quest_defers(store):
    # Arrange
    await start_toy(store)
    # Act
    res = await go(store, "send_to_charge", {}, role="parent")
    # Assert
    assert gotos(res) == [] and rb(store)["charge_pending"]["by"] == "parent"


@pytest.mark.parametrize("role", ["temi", "caller"])
async def test_send_to_charge_rejects_other_roles(store, role):
    with pytest.raises(ValueError):
        await go(store, "send_to_charge", {}, role=role)


async def test_parent_button_rejected_with_reason_while_remote_or_charging(clock):
    # Arrange
    store = Store(llm=MockLLM(), clock=clock, scenario="normal")
    client = TestClient(create_app(store=store, with_tick=False))
    with client:
        client.post("/api/cmd", json={"role": "temi", "name": "battery", "payload": {"level": 80, "charging": True}})
        # Act
        charging = client.post("/api/cmd", json={"role": "parent", "name": "send_to_charge", "payload": {}})
        client.post("/api/cmd", json={"role": "temi", "name": "battery", "payload": {"level": 80, "charging": False}})
        client.post("/api/cmd", json={"role": "parent", "name": "remote_connect", "payload": {"on": True}})
        remote = client.post("/api/cmd", json={"role": "parent", "name": "send_to_charge", "payload": {}})
    # Assert: 400 과 부모 앱에 보일 이유, 미루지도 않는다
    assert charging.status_code == 400 and "충전 중" in charging.json()["detail"]
    assert remote.status_code == 400 and "원격" in remote.json()["detail"]
    assert store.state["robot"]["charge_pending"] is None


# ================================================================ 6) battery cmd (23.3)
async def test_battery_cmd_updates_robot_battery(store):
    await level(store, 54, charging=True)
    assert rb(store)["battery"] == {"level": 54, "charging": True, "updated_at": "2026-11-02T16:00:00+09:00", "auto_at": None}


async def test_battery_cmd_accepts_sim_role_and_integral_float(store):
    await go(store, "battery", {"level": 54.0, "charging": False, "extra": 1}, role="sim")
    assert rb(store)["battery"]["level"] == 54 and "extra" not in rb(store)["battery"]


@pytest.mark.parametrize("payload", [{"level": 101, "charging": False}, {"level": -1, "charging": False},
                                     {"level": 54.5, "charging": False}, {"level": True, "charging": False},
                                     {"level": "54", "charging": False}, {"level": 54}, {"level": 54, "charging": "yes"},
                                     {"charging": True}, {"level": 10 ** 400, "charging": False}])
async def test_battery_cmd_rejects_bad_values(store, payload):
    with pytest.raises(ValueError):
        await go(store, "battery", payload)
    assert rb(store)["battery"] is None


@pytest.mark.parametrize("role", ["parent", "caller"])
async def test_battery_cmd_rejects_other_roles(store, role):
    with pytest.raises(ValueError):
        await go(store, "battery", {"level": 50, "charging": False}, role=role)


def test_battery_cmd_bad_value_is_http_400(clock):
    store = Store(llm=MockLLM(), clock=clock, scenario="normal")
    with TestClient(create_app(store=store, with_tick=False)) as client:
        r = client.post("/api/cmd", json={"role": "temi", "name": "battery", "payload": {"level": 150, "charging": False}})
    assert r.status_code == 400 and "0~100" in r.json()["detail"]


def test_seed_has_no_battery_and_no_pending():
    robot = build_state("normal")["robot"]
    assert robot["battery"] is None and robot["charge_pending"] is None


async def test_reset_keeps_battery_but_clears_pending_and_auto_mark(store):
    # Arrange: 자동 복귀가 미뤄진 상태
    await leave_home_base(store)
    await start_toy(store)
    await level(store, 10)
    assert rb(store)["battery"]["auto_at"] and rb(store)["charge_pending"]
    # Act
    await store.reset("normal")
    # Assert: 값은 이어 가고(실제 장치 값), 미룬 충전·자동 복귀 표시는 지운다
    assert rb(store)["battery"]["level"] == 10 and rb(store)["battery"]["auto_at"] is None
    assert rb(store)["charge_pending"] is None


async def test_reset_cmd_also_keeps_battery(store):
    await level(store, 33, charging=True)
    await go(store, "reset", {"scenario": "normal"}, role="sim")
    assert rb(store)["battery"]["level"] == 33 and rb(store)["battery"]["charging"] is True


# ================================================================ 7) 배터리 질문 (23.4)
@pytest.mark.parametrize("value, charging, line", [(54, False, "지금 배터리 54%야."), (54, True, "지금 배터리 54%야. 충전하고 있어."),
                                                   (100, True, "지금 배터리 100%야. 다 찼어!")])
async def test_battery_question_answers_level(store, value, charging, line):
    await level(store, value, charging)
    res = await say(store, "배터리 얼마야?")
    assert says(res)[0].startswith(line) and res.llm_requests == []


async def test_battery_question_without_value_or_stale_is_unknown(store):
    res = await say(store, "충전 다 됐어?")
    assert says(res) == [battery.UNKNOWN_LINE]
    await level(store, 54)
    store.clock.advance(minutes=11)
    res = await say(store, "배터리 얼마나 남았어?")
    assert says(res) == [battery.UNKNOWN_LINE]


async def test_battery_question_in_greeting_asks_mood_again(store):
    await level(store, 54)
    await go(store, "child_detected")
    res = await say(store, "배터리 얼마야?")
    assert says(res) == ["지금 배터리 54%야. 그런데 오늘 기분은 어때?"] and store.state["mood"] is None


async def test_battery_question_in_supplies_ask_is_not_taken_as_supplies(store):
    # Arrange: 귀가 뒤 "내일 가져갈 거 있어?"를 묻는 중
    await level(store, 54)
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    assert store.state["phase"] == "supplies" and store.state["supplies"]["step"] == "ask"
    # Act
    res = await say(store, "배터리 얼마야?")
    # Assert: 받아 적지 않고 규칙으로 답한 뒤 기다리던 질문을 다시
    assert says(res) == ["지금 배터리 54%야. 그리고 내일 학교에 가져갈 거 있어?"]
    assert store.state["supplies"]["step"] == "ask"


# ================================================================ 8) 배터리 부족 자동 복귀 (23.5)
async def test_low_battery_goes_charging_once_and_notifies_parent_once(store):
    # Arrange
    await leave_home_base(store)
    # Act
    first = await level(store, 15)
    second = await level(store, 14)
    # Assert
    assert gotos(first) == [{"action": "goto", "location": "home_base"}] and says(first) == [battery.AUTO_GO_LINE]
    assert rb(store)["task"]["by"] == "auto"
    assert gotos(second) == [] and says(second) == []
    assert [n["body"] for n in notes(store)] == ["Temi 배터리가 15% 남아서 충전하러 가요."]


async def test_above_threshold_does_nothing(store):
    await leave_home_base(store)
    res = await level(store, 16)
    assert gotos(res) == [] and notes(store) == []


@pytest.mark.parametrize("rearm", [{"level": 12, "charging": True}, {"level": 30, "charging": False}])
async def test_auto_rearms_after_charging_or_thirty_percent(store, rearm):
    # Arrange: 한 번 일어났고, 가던 길을 멈춰 거실에 남았다
    await leave_home_base(store)
    await level(store, 15)
    await say(store, "멈춰")
    await leave_home_base(store)
    # Act: 충전이 시작됐거나 30% 가 된 뒤 다시 모자라다
    await go(store, "battery", rearm)
    res = await level(store, 12)
    # Assert
    assert gotos(res) == [{"action": "goto", "location": "home_base"}] and len(notes(store)) == 2


async def test_auto_level_env_changes_threshold_and_zero_disables(store, monkeypatch):
    await leave_home_base(store)
    monkeypatch.setenv("AUTO_CHARGE_LEVEL", "0")
    assert gotos(await level(store, 3)) == []
    monkeypatch.setenv("AUTO_CHARGE_LEVEL", "20")
    assert gotos(await level(store, 19)) == [{"action": "goto", "location": "home_base"}]


@pytest.mark.parametrize("raw, expect", [("", 15), ("abc", 15), ("101", 15), ("-1", 15), ("0", 0), ("25", 25)])
def test_auto_level_reads_env_safely(monkeypatch, raw, expect):
    monkeypatch.setenv("AUTO_CHARGE_LEVEL", raw)
    assert battery.auto_level() == expect


async def test_auto_does_nothing_at_home_base(store):
    res = await level(store, 10)
    assert rb(store)["location"] == "home_base" and gotos(res) == [] and notes(store) == []


async def test_auto_defers_while_busy_and_warns_once(store):
    # Arrange
    await start_toy(store)
    await leave_home_base(store, "toy_box1")
    # Act
    first = await level(store, 15)
    second = await level(store, 13)
    # Assert
    assert gotos(first) == [] and says(first) == [battery.AUTO_PENDING_LINE]
    assert rb(store)["charge_pending"]["by"] == "auto" and says(second) == [] and len(notes(store)) == 1


async def test_auto_pending_leaves_when_quest_ends(store):
    # Arrange: 퀘스트 중 배터리 부족 → 미룸
    await start_toy(store)
    await leave_home_base(store, "toy_box1")
    await level(store, 14)
    # Act
    await go(store, "parent_override", {"quest_id": "q_toy", "status": "done"}, role="parent")
    res = await tick(store)
    # Assert
    assert gotos(res) == [{"action": "goto", "location": "home_base"}] and says(res) == [battery.LATER_GO_LINE]
    assert rb(store)["task"]["by"] == "auto" and rb(store)["charge_pending"] is None


async def test_auto_waits_out_remote_control_then_decides_on_next_value(store):
    # Arrange
    await leave_home_base(store)
    await go(store, "remote_connect", {"on": True}, role="parent")
    # Act 1
    held = await level(store, 12)
    # Assert 1: 원격 중에는 하지 않고, 한 번 한 것으로 치지 않는다
    assert gotos(held) == [] and rb(store)["battery"]["auto_at"] is None and notes(store) == []
    # Act 2
    await go(store, "remote_connect", {"on": False}, role="parent")
    res = await level(store, 11)
    # Assert 2
    assert gotos(res) == [{"action": "goto", "location": "home_base"}]


async def test_auto_does_nothing_in_safety_mode(store, impact_limits_1124):
    await leave_home_base(store)
    await go(store, "impact", {"g": 3.0}, role="sim")
    assert store.state["safety"]["safety_mode"]
    res = await level(store, 10)
    assert gotos(res) == [] and rb(store)["charge_pending"] is None and rb(store)["battery"]["auto_at"] is None


# ================================================================ 9) LLM converse (23.2)
async def test_llm_charge_intent_sends_temi(store):
    await leave_home_base(store)
    res = await converse(store, "배터리 별로 없으면 충전기 쪽으로 가 있어", {"intent": "charge", "speech": "응!"})
    assert gotos(res) == [{"action": "goto", "location": "home_base"}] and res.state["robot"]["task"]["charge"] is True


async def test_llm_go_home_base_with_charge_word_is_unified(store):
    await leave_home_base(store)
    res = await converse(store, "이제 다 했으니까 충전하러 홈베이스로 가 볼래", {"intent": "go", "to": "home_base", "speech": "응!"})
    assert res.state["robot"]["task"]["charge"] is True and battery.GO_LINE in says(res)


@pytest.mark.parametrize("text", ["우리 엄마 폰 오늘 밤에 꼭 충전해야 돼", "거실에 있는 충전기 좀 가져와 줄래", "지금은 충전하러 가지 마",
                                  "엄마가 아까 너 충전하라고 했대"])
async def test_llm_charge_is_rechecked_by_server_rules(store, text):
    res = await converse(store, text, {"intent": "charge", "speech": "응, 충전하러 갈게!"})
    assert gotos(res) == [] and res.state["robot"]["task"] is None and "충전하러 갈게" not in " ".join(says(res))


async def test_llm_charge_on_past_story_does_not_move(store):
    res = await converse(store, "나 어제 아빠 차에서 충전했어", {"intent": "charge", "speech": "응!"})
    assert gotos(res) == [] and says(res) == [PAST_STORY_LINE]


async def test_llm_charge_on_question_answers_battery(store):
    await level(store, 54)
    res = await converse(store, "충전하면 뭐가 좋아?", {"intent": "charge", "speech": "응!"})
    assert gotos(res) == [] and says(res) == ["지금 배터리 54%야."]


async def test_mock_converse_returns_charge_intent():
    assert (await MockLLM().converse("충전하러 가", {"history": []}))["intent"] == "charge"
    assert (await MockLLM().converse("엄마 폰 충전해야 돼", {"history": []}))["intent"] == "chat"


async def test_converse_context_has_battery_summary(store):
    await level(store, 54, charging=True)
    r1 = apply(store.state, "temi", "child_say", {"text": "오늘 재밌는 일 있었어"}, store.clock.now())
    ctx = next(x for x in r1.llm_requests if x["fn"] == "converse")["args"]["context"]
    assert ctx["battery"] == "54% · 충전 중"


async def test_anthropic_converse_schema_and_prompt_have_charge():
    seen = {}

    class Fake(AnthropicLLM):
        def __init__(self):
            pass

        async def _guarded(self, fn, run, fallback, keys):
            return await run()

        async def _emit(self, fn, system, content, schema, fast=False):
            seen.update(content=content, schema=schema)
            return {"intent": "charge", "speech": "응!"}

    await Fake().converse("충전해", {"history": [], "battery": "54%"})
    assert "charge" in seen["schema"]["properties"]["intent"]["enum"]
    assert "intent=charge" in seen["content"] and "서버가 홈베이스로 보낸다" in seen["content"]
    assert "Temi 배터리(battery): 54%" in seen["content"]
