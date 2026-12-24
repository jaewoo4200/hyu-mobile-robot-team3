"""SPEC 21 가위바위보 서보 손 (서버): show_hand 로봇 동작 — 시작·다음 판(흔들기), 판정(공개 손), 끝(모두 내림, 끝마다 한 번),
판정 전에는 Temi 손이 나가지 않음, 묵찌빠 손 이름, WebSocket 듣기 전용 역할 hand(cmd 거절·temi 연결로 안 셈)·/api/health."""
import json

import pytest
from fastapi.testclient import TestClient

from app import game
from app.llm import MockLLM
from app.main import HAND_CMD_ERROR, ROLES, Store, create_app
from tests.conftest import arrive, go


def temi_plays(monkeypatch, *hands):
    """Temi 가 낼 손을 차례로 정해 둔다 (라운드가 시작될 때 하나씩 뽑는다). 다 쓰면 rock."""
    seq = list(hands)

    def pick():
        return seq.pop(0) if seq else "rock"

    monkeypatch.setattr(game, "pick_hand", pick)


def hands(res):
    return [a for a in res.robot_actions if a.get("action") == "show_hand"]


def says(res):
    return [e["text"] for e in res.events if e.get("kind") == "say"]


async def say(store, text):
    return await go(store, "child_say", {"text": text})


DOWN = {"action": "show_hand", "hand": None, "shake": False}
SHAKE = {"action": "show_hand", "hand": None, "shake": True}


# ================================================================ 1) 동작 모양 (21.2)
@pytest.mark.parametrize("hand", ["rock", "scissors", "paper", None])
def test_hand_action_shape(hand):
    assert game.hand_action(hand) == {"action": "show_hand", "hand": hand, "shake": False}


@pytest.mark.parametrize("hand", ["muk", "묵", "", "lizard"])
def test_hand_action_rejects_unknown_hand(hand):
    with pytest.raises(ValueError):
        game.hand_action(hand)


# ================================================================ 2) 시작·다음 판·판정
async def test_game_start_shakes_with_no_hand(store, monkeypatch):
    # Arrange
    temi_plays(monkeypatch, "paper")
    # Act
    res = await say(store, "가위바위보 하자")
    # Assert
    assert hands(res) == [SHAKE] and store.state["game"] is not None


async def test_judging_reveals_temi_hand_with_result_line(store, monkeypatch):
    temi_plays(monkeypatch, "paper")
    await say(store, "가위바위보 하자")
    res = await say(store, "바위")
    assert hands(res) == [{"action": "show_hand", "hand": "paper", "shake": False}]
    assert store.state["game"]["last"]["temi"] == "paper"
    assert says(res) and says(res)[0].startswith("나는 보!")          # 결과 말과 같은 응답


async def test_next_round_call_shakes_again(store, monkeypatch):
    temi_plays(monkeypatch, "rock", "scissors")
    await say(store, "가위바위보 하자")
    await say(store, "가위")                           # "… 한 판 더?"
    res = await say(store, "응")
    assert hands(res) == [SHAKE] and store.state["game"] is not None


async def test_chant_during_game_shakes(store, monkeypatch):
    temi_plays(monkeypatch, "rock")
    await say(store, "가위바위보 하자")
    res = await say(store, "가위바위보!")
    assert hands(res) == [SHAKE]


async def test_same_game_start_again_is_one_shake(store, monkeypatch):
    temi_plays(monkeypatch, "rock", "rock")
    await say(store, "가위바위보 하자")
    await say(store, "보")
    res = await say(store, "가위바위보 하자")         # 같은 게임을 또 하자 → 다음 판 부르기
    assert hands(res) == [SHAKE]


async def test_temi_hand_never_sent_before_child_hand(store, monkeypatch):
    """19.2·21.1: 공개 전에는 손 장치에도 Temi 손을 보내지 않는다 — 아이 손을 듣기 전 모든 응답의 show_hand 는 hand None."""
    # Arrange
    temi_plays(monkeypatch, "scissors", "paper")
    before = []
    # Act: 시작·머뭇거림·외침·질문·같은 게임 또 하자 — 아이 손은 아직 없다
    for text in ("가위바위보 하자", "음", "가위바위보!", "잠깐만", "가위바위보 하자", "하나 둘 셋"):
        before.append(await say(store, text))
    unjudged = store.state["game"]["last"]
    judged = await say(store, "주먹")
    # Assert
    sent = [a for r in before for a in hands(r)]
    assert unjudged is None and sent and all(a["hand"] is None for a in sent)
    assert hands(judged) == [{"action": "show_hand", "hand": "scissors", "shake": False}]
    assert store.state["game"]["last"] == {"child": "rock", "temi": "scissors", "result": "child"}


async def test_temi_hand_not_sent_before_child_hand_in_next_round(store, monkeypatch):
    temi_plays(monkeypatch, "rock", "paper")
    await say(store, "가위바위보 하자")
    await say(store, "보")                             # 1판: Temi 바위 공개
    res = [await say(store, t) for t in ("한 판 더", "음")]
    assert all(a["hand"] is None for r in res for a in hands(r))       # 2판 Temi 손(보)은 아직 안 나감
    judged = await say(store, "가위")
    assert hands(judged) == [{"action": "show_hand", "hand": "paper", "shake": False}]


@pytest.mark.parametrize("child_word, child_hand", [("묵", "rock"), ("찌", "scissors"), ("빠", "paper")])
async def test_mjb_hands_use_rock_scissors_paper_names(store, monkeypatch, child_word, child_hand):
    # Arrange: 공격 정하기(Temi 가위 vs 지우 바위 → 지우 공격) 뒤 공격 판 (Temi 손은 묵찌빠에서도 rock|scissors|paper)
    temi_plays(monkeypatch, "scissors", "rock")
    await say(store, "묵찌빠 하자")
    await say(store, "바위")
    # Act
    res = await say(store, child_word)
    # Assert
    assert hands(res) == [{"action": "show_hand", "hand": "rock", "shake": False}]
    assert store.state["game"]["last"]["child"] == child_hand


# ================================================================ 3) 끝 — 어떻게 끝나든 한 번 (21.2)
async def test_end_word_lowers_hand_once(store, monkeypatch):
    temi_plays(monkeypatch, "rock")
    await say(store, "가위바위보 하자")
    await say(store, "보")
    res = await say(store, "그만")
    assert store.state["game"] is None and hands(res) == [DOWN]
    after = await go(store, "tick", {}, role="system")
    assert hands(after) == []                          # 이미 끝난 게임은 다시 내리지 않는다


async def test_no_to_one_more_lowers_hand(store, monkeypatch):
    temi_plays(monkeypatch, "rock")
    await say(store, "가위바위보 하자")
    await say(store, "가위")
    res = await say(store, "아니")
    assert store.state["game"] is None and hands(res) == [DOWN]


async def test_two_minutes_silence_lowers_hand(store, clock, monkeypatch):
    temi_plays(monkeypatch, "rock")
    await say(store, "가위바위보 하자")
    await say(store, "보")
    clock.advance(seconds=game.IDLE_END_SEC + 1)
    res = await go(store, "tick", {}, role="system")
    assert store.state["game"] is None and hands(res) == [DOWN]


async def test_quest_start_lowers_hand(store, monkeypatch):
    temi_plays(monkeypatch, "rock")
    await arrive(store)
    await say(store, "가위바위보 하자")
    await go(store, "choose_quest", {"quest_id": "q_toy"})
    res = await go(store, "start_quest", {"quest_id": "q_toy"})
    assert store.state["game"] is None and hands(res) == [DOWN]


async def test_call_overlay_lowers_hand(store, monkeypatch):
    temi_plays(monkeypatch, "rock")
    await arrive(store)
    await say(store, "가위바위보 하자")
    res = await go(store, "call_parent", {})
    assert store.state["overlay"] == "call" and hands(res) == [DOWN]


async def test_safety_overlay_lowers_hand(store, monkeypatch):
    temi_plays(monkeypatch, "rock")
    await say(store, "가위바위보 하자")
    res = await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    assert store.state["game"] is None and hands(res) == [DOWN]


async def test_switching_game_kind_is_one_shake_action(store, monkeypatch):
    """다른 게임으로 바꾸면 하던 게임은 끝나고 새 게임이 시작된다 — 동작은 hand None(+흔들기) 하나가 내리기까지 맡는다."""
    temi_plays(monkeypatch, "rock", "rock")
    await say(store, "가위바위보 하자")
    await say(store, "보")
    res = await say(store, "묵찌빠 하자")
    assert store.state["game"]["kind"] == "mjb" and hands(res) == [SHAKE]


async def test_reset_cmd_lowers_hand(store, monkeypatch):
    temi_plays(monkeypatch, "rock")
    await say(store, "가위바위보 하자")
    res = await go(store, "reset", {"scenario": "normal"}, role="sim")
    assert store.state["game"] is None and hands(res) == [DOWN]
    again = await go(store, "reset", {"scenario": "normal"}, role="sim")
    assert hands(again) == []                          # 게임이 없으면 보내지 않는다


async def test_llm_converse_game_intent_shakes(store, monkeypatch):
    from app.state import apply
    temi_plays(monkeypatch, "rock")
    now = store.clock.now()
    r1 = apply(store.state, "temi", "child_say", {"text": "나랑 손으로 하는 그 게임 하자"}, now)
    req = next(x for x in r1.llm_requests if x["fn"] == "converse")
    r2 = apply(r1.state, "llm", req["then"], {"result": {"intent": "game", "game_kind": "rps", "speech": "좋아!"}, "ctx": req["ctx"]}, now)
    assert hands(r2) == [SHAKE]


# ================================================================ 4) WebSocket 듣기 전용 역할 hand (21.3)
def make_client(clock):
    store = Store(llm=MockLLM(), clock=clock, scenario="normal")
    return TestClient(create_app(store=store, with_tick=False)), store


def receive_until(ws, kind):
    while True:
        m = json.loads(ws.receive_text())
        if m["type"] == kind:
            return m


def test_hand_is_not_an_external_cmd_role():
    assert "hand" not in ROLES


def test_rest_cmd_rejects_hand_role(clock):
    client, store = make_client(clock)
    with client:
        r = client.post("/api/cmd", json={"role": "hand", "name": "child_detected", "payload": {}})
        assert r.status_code == 400 and store.state["phase"] == "idle"


def test_hand_ws_gets_snapshot_and_robot_but_cmds_are_refused(clock, monkeypatch):
    temi_plays(monkeypatch, "paper")
    client, store = make_client(clock)
    with client:
        with client.websocket_connect("/ws?role=hand") as hand, client.websocket_connect("/ws?role=temi") as temi:
            assert json.loads(hand.receive_text())["type"] == "state"
            json.loads(temi.receive_text())
            assert store.hand_connected() is True and store.temi_connected() is True
            # 손 장치가 보낸 cmd 는 처리하지 않는다 — 메시지에 role 을 적어도
            for msg in ({"type": "cmd", "name": "child_detected", "payload": {}},
                        {"type": "cmd", "role": "sim", "name": "reset", "payload": {"scenario": "normal"}}):
                hand.send_text(json.dumps(msg))
                ack = receive_until(hand, "ack")
                assert ack == {"type": "ack", "name": msg["name"], "ok": False, "error": HAND_CMD_ERROR}
            assert store.state["phase"] == "idle"
            hand.send_text(json.dumps({"type": "ping"}))
            assert receive_until(hand, "pong") == {"type": "pong"}
            # Temi 화면이 게임을 시작하면 손 장치도 show_hand 를 받는다
            temi.send_text(json.dumps({"type": "cmd", "name": "child_say", "payload": {"text": "가위바위보 하자"}}))
            assert receive_until(temi, "ack")["ok"] is True
            m = receive_until(hand, "robot")
            assert m == {"type": "robot", **SHAKE}


def test_hand_connection_does_not_count_as_temi(clock):
    client, store = make_client(clock)
    with client:
        with client.websocket_connect("/ws?role=hand") as hand:
            json.loads(hand.receive_text())
            assert store.hand_connected() is True and store.temi_connected() is False
            assert client.get("/api/health").json()["hand_connected"] is True
        assert client.get("/api/health").json()["hand_connected"] is False


def test_unknown_ws_role_still_becomes_temi(clock):
    client, store = make_client(clock)
    with client:
        with client.websocket_connect("/ws?role=robot-arm") as ws:
            json.loads(ws.receive_text())
            assert store.temi_connected() is True and store.hand_connected() is False
            ws.send_text(json.dumps({"type": "cmd", "name": "child_detected", "payload": {}}))
            assert receive_until(ws, "ack")["ok"] is True


def test_store_reset_sends_hand_down_to_hand_device(clock, monkeypatch):
    temi_plays(monkeypatch, "rock")
    client, store = make_client(clock)
    with client:
        with client.websocket_connect("/ws?role=hand") as hand:
            json.loads(hand.receive_text())
            r = client.post("/api/cmd", json={"role": "temi", "name": "child_say", "payload": {"text": "가위바위보 하자"}})
            assert r.status_code == 200 and store.state["game"] is not None
            assert receive_until(hand, "robot") == {"type": "robot", **SHAKE}
            client.post("/api/reset?scenario=normal")
            state = receive_until(hand, "state")
            assert state["state"]["game"] is None
            assert receive_until(hand, "robot") == {"type": "robot", **DOWN}
