"""SPEC 19 가위바위보·묵찌빠 미니 게임 (서버): 판정 표(9가지 × 2 게임), Temi 손을 아이 말보다 먼저 정하고 밖으로 내지 않기,
손 읽기(오탐 표), 묵찌빠 공격 전환·승리, 시작 규칙, 끝 말·2분 끝·퀘스트 시작/화면/리셋 때 끝, child_say 순서(18절·안전 단어·
제안 대기), converse(LLM) game intent."""
import json

import pytest

from app import game, wording
from app.llm import AnthropicLLM, MockLLM
from app.state import PRIVATE_KEY
from tests.conftest import arrive, events_of, go, start_toy


def says(res):
    return [e["text"] for e in events_of(res, "say")]


def acts(res):
    return [a["action"] for a in res.robot_actions]


async def say(store, text):
    return await go(store, "child_say", {"text": text})


def temi_plays(monkeypatch, *hands):
    """Temi 가 낼 손을 차례로 정해 둔다 (라운드가 시작될 때 하나씩 뽑는다). 다 쓰면 rock."""
    seq = list(hands)
    picked = []

    def pick():
        h = seq.pop(0) if seq else "rock"
        picked.append(h)
        return h

    monkeypatch.setattr(game, "pick_hand", pick)
    return picked


def secret(store):
    return (store.private.get("game") or {}).get("hand")


# ================================================================ 1) 판정 표 (SPEC 19.4)
RPS_TABLE = [
    ("rock", "rock", "draw"), ("rock", "scissors", "child"), ("rock", "paper", "temi"),
    ("scissors", "rock", "temi"), ("scissors", "scissors", "draw"), ("scissors", "paper", "child"),
    ("paper", "rock", "child"), ("paper", "scissors", "temi"), ("paper", "paper", "draw"),
]


@pytest.mark.parametrize("child, temi, result", RPS_TABLE)
def test_judge_table(child, temi, result):
    assert game.judge(child, temi) == result


@pytest.mark.parametrize("child, temi, result", RPS_TABLE)
def test_rps_play_scores_winner(child, temi, result):
    g = game.new_game("rps", "2026-11-02T16:00:00+09:00")
    g2, out = game.play(g, child, temi)
    assert g2["last"] == {"child": child, "temi": temi, "result": result}
    assert g2["round"] == g["round"] + 1 and g2["stage"] == "ready" and g2["attacker"] is None
    assert g2["score"] == {"child": int(result == "child"), "temi": int(result == "temi")}
    assert g["last"] is None and g["score"] == {"child": 0, "temi": 0}          # 원래 것은 그대로 (새 dict)
    assert out["point"] == (None if result == "draw" else result)


@pytest.mark.parametrize("child, temi, result", RPS_TABLE)
def test_mjb_first_throw_decides_attacker(child, temi, result):
    g = game.new_game("mjb", "2026-11-02T16:00:00+09:00")
    g2, out = game.play(g, child, temi)
    assert g2["attacker"] == (None if result == "draw" else result)            # 비기면 다시 (공격 없음)
    assert g2["score"] == {"child": 0, "temi": 0} and out["point"] is None      # 공격 정하기는 점수 없음
    assert g2["last"]["result"] == result


@pytest.mark.parametrize("attacker", ["child", "temi"])
@pytest.mark.parametrize("child, temi, result", RPS_TABLE)
def test_mjb_attack_throw(attacker, child, temi, result):
    g = dict(game.new_game("mjb", "2026-11-02T16:00:00+09:00"), attacker=attacker, round=3)
    g2, out = game.play(g, child, temi)
    if child == temi:                                     # 같은 손 → 공격한 쪽 승리, 새 판(공격 없음)
        assert out["point"] == attacker and g2["attacker"] is None
        assert g2["score"][attacker] == 1 and g2["last"]["result"] == attacker
    else:                                                 # 다른 손 → 그 판을 이긴 쪽이 공격
        assert out["point"] is None and g2["attacker"] == result
        assert g2["score"] == {"child": 0, "temi": 0} and g2["last"]["result"] == result


# ================================================================ 2) 손 읽기 (SPEC 19.4)
@pytest.mark.parametrize("text, hand", [
    ("가위", "scissors"), ("가위!", "scissors"), ("찌", "scissors"), ("가위 낼래", "scissors"), ("가위낼래", "scissors"),
    ("나는 가위", "scissors"), ("가위요", "scissors"), ("가위로 할게", "scissors"),
    ("바위", "rock"), ("바위!", "rock"), ("묵", "rock"), ("주먹", "rock"), ("나는 바위 낼 거야", "rock"), ("바위다", "rock"),
    ("보", "paper"), ("보!", "paper"), ("빠", "paper"), ("보자기", "paper"), ("보 낼게", "paper"), ("난 보", "paper"),
    ("음 나는 보 낼 거야", "paper"), ("보야", "paper"),
    ("가위 아니 바위", "rock"), ("바위 말고 보", "paper"), ("가위바위보 보!", "paper"), ("가위 바위 보 가위", "scissors"),
    ("음... 가위!", "scissors"), ("테미야 나 주먹", "rock"), ("안 내면 진 거 가위바위보 바위", "rock"),
])
def test_read_hand(text, hand):
    assert game.read_hand(text) == hand, text


@pytest.mark.parametrize("text", [
    "보자", "가방 봐", "바위에 앉았어", "이거 봐", "날 봐", "보다", "가위로 종이 잘랐어", "보내", "바위 위에 올라갔어",
    "가위바위보", "가위 바위 보", "음", "어", "", "   ", "보고 싶어", "가위 어디 있어?", "엄마가 가위 가져오래",
    "음 그럼 테미야 보",          # '보'만 있는 긴 말(공백 뺀 7자 이상)은 손을 말하는 꼴일 때만
    "그 책 보고 싶어", "묵찌빠", "빠르게 가", "찌개 먹었어", "주먹밥 먹을래",
])
def test_read_hand_ignores(text):
    assert game.read_hand(text) is None, text


# ================================================================ 3) 시작 말 (SPEC 19.3)
@pytest.mark.parametrize("text, kind", [
    ("가위바위보 하자", "rps"), ("가위바위보 할래", "rps"), ("가위바위보 해", "rps"), ("가위바위보 하고 싶어", "rps"),
    ("테미야 우리 가위바위보 하자", "rps"), ("가위 바위 보 할래?", "rps"), ("나랑 가위바위보 해 줘", "rps"),
    ("묵찌빠 하자", "mjb"), ("묵 찌 빠 할래", "mjb"), ("우리 묵찌빠 게임 하자", "mjb"), ("가위바위보!", "rps"),
])
def test_start_kind(text, kind):
    assert game.start_kind(text) == kind, text


@pytest.mark.parametrize("text", [
    "가위바위보 싫어", "가위바위보 했어", "가위바위보 하기 싫어", "엄마가 가위바위보 하재", "가위바위보 하지 마",
    "가위바위보 말고 수수께끼", "가위바위보 그만", "가위 가져와", "어제 동생이랑 가위바위보 했는데", "가위바위보 할 줄 알아?",
    "우리 가위바위보 한 판 붙자",      # 규칙이 놓친 말은 converse(LLM)가 game 으로 고른다 (19.8)
])
def test_start_kind_ignores(text):
    assert game.start_kind(text) is None, text


def test_start_kind_loose_for_mock_converse():
    assert game.start_kind("우리 가위바위보 한 판 붙자", loose=True) == "rps"
    assert game.start_kind("묵찌빠로 대결할래?", loose=True) == "mjb"
    for text in ("가위바위보 싫어", "가위바위보 했어", "엄마가 가위바위보 하재", "가위 가져와"):
        assert game.start_kind(text, loose=True) is None, text


@pytest.mark.parametrize("text", ["그만", "그만할래", "안 할래", "끝", "재미없어", "이제 그만하자", "가위바위보 그만", "안 해"])
def test_end_words(text):
    assert game.end_said(text), text


@pytest.mark.parametrize("text", ["끝말잇기 하자", "가위", "응", "한 판 더", "어디가 끝이야?"])
def test_end_words_ignore(text):
    assert not game.end_said(text), text


# ================================================================ 4) 시작과 Temi 손 (19.2·19.3)
async def test_idle_start_rps_listens_and_hides_temi_hand(store, monkeypatch):
    temi_plays(monkeypatch, "paper")
    calls = store.llm.calls
    res = await say(store, "가위바위보 하자")
    st = store.state
    g = st["game"]
    assert says(res) == [wording.game_start_line("rps")]
    assert says(res)[0] == "좋아, 가위바위보! 가위, 바위, 보 중에 하나 말해 줘. 하나, 둘, 셋!"
    assert g["kind"] == "rps" and g["stage"] == "ready" and g["round"] == 0 and g["last"] is None
    assert g["score"] == {"child": 0, "temi": 0} and g["attacker"] is None
    assert set(g) == {"kind", "stage", "round", "score", "last", "attacker", "idle_since"}      # SPEC 19.2 모양 그대로
    assert st["dialog"]["listening"] is True and store.llm.calls == calls                     # 규칙으로 바로 (LLM 없음)
    # Temi 손은 아이 말보다 먼저 정해져 서버 안에만 있다 — 상태(방송·/api/state)·로그·말에는 없다
    assert secret(store) == "paper"
    assert PRIVATE_KEY not in st
    assert "paper" not in json.dumps(st, ensure_ascii=False)
    assert all("Temi 보" not in x["text"] and "나는 보" not in x["text"] for x in st["log"])


async def test_public_state_does_not_depend_on_temi_hand(clock, monkeypatch):
    """같은 말로 시작한 두 게임의 상태는 Temi 손이 달라도 같다 (화면을 보고 이길 수 없다)."""
    from tests.conftest import make_store
    states = []
    for hand in ("rock", "paper"):
        temi_plays(monkeypatch, hand)
        s = make_store(clock)
        await say(s, "가위바위보 하자")
        states.append(json.dumps(s.state, ensure_ascii=False, sort_keys=True))
    assert states[0] == states[1]


async def test_temi_hand_chosen_before_child_speaks(store, monkeypatch):
    picked = temi_plays(monkeypatch, "rock", "scissors")
    await say(store, "가위바위보 하자")
    assert picked == ["rock"]                         # 시작할 때 1판 손을 이미 뽑았다
    res = await say(store, "보")
    g = store.state["game"]
    assert g["last"] == {"child": "paper", "temi": "rock", "result": "child"}   # 아이 말 전에 정한 손으로 판정
    assert picked == ["rock", "scissors"]             # 판정 뒤 바로 다음 판 손을 새로 뽑는다
    assert secret(store) == "scissors" and "scissors" not in json.dumps(g)
    assert says(res) == ["나는 바위! 지우는 보. 지우가 이겼다! (지우 1 : 나 0) 한 판 더?"]
    assert g["round"] == 1 and g["score"] == {"child": 1, "temi": 0} and store.state["dialog"]["listening"] is True


async def test_rps_result_lines_follow_spec(store, monkeypatch):
    temi_plays(monkeypatch, "rock", "rock", "paper")
    await say(store, "가위바위보 하자")
    r1 = await say(store, "가위")
    assert says(r1) == ["나는 바위! 지우는 가위. 내가 이겼다! (지우 0 : 나 1) 한 판 더?"]     # SPEC 19.4 예와 같은 꼴
    r2 = await say(store, "바위")
    assert says(r2) == ["나는 바위! 지우도 바위. 비겼다! (지우 0 : 나 1) 한 판 더?"]
    r3 = await say(store, "가위 낼래")
    assert says(r3) == ["나는 보! 지우는 가위. 지우가 이겼다! (지우 1 : 나 1) 한 판 더?"]
    assert store.state["game"]["round"] == 3


async def test_child_name_josa_in_lines(clock, monkeypatch):
    from tests.conftest import make_store
    temi_plays(monkeypatch, "rock")
    s = make_store(clock)
    s.state["child"]["name"] = "민준"
    await say(s, "가위바위보 하자")
    res = await say(s, "보")
    assert says(res) == ["나는 바위! 민준은 보. 민준이 이겼다! (민준 1 : 나 0) 한 판 더?"]
    res = await say(s, "그만")
    assert says(res) == ["재밌었다! 민준 1승, 나 0승."]


async def test_again_and_short_filler_reask_once(store, monkeypatch):
    temi_plays(monkeypatch, "rock", "rock")
    await say(store, "가위바위보 하자")
    await say(store, "가위")
    res = await say(store, "응")                       # "한 판 더?" → 응
    assert says(res) == ["좋아! 가위, 바위, 보!"] and store.state["game"] is not None
    res = await say(store, "음")                       # 손이 아닌 짧은 말 → 한 번 다시 묻는다
    assert says(res) == ["가위, 바위, 보 중에 하나 말해 줘!"]
    calls = store.llm.calls
    res = await say(store, "음")                       # 또 → 평소대로(대화), 게임은 그대로
    assert says(res) != ["가위, 바위, 보 중에 하나 말해 줘!"] and store.llm.calls == calls + 1
    assert store.state["game"] is not None
    res = await say(store, "바위")
    assert store.state["game"]["round"] == 2


async def test_question_during_game_goes_to_converse_and_keeps_game(store, monkeypatch):
    temi_plays(monkeypatch, "rock")
    await say(store, "가위바위보 하자")
    calls = store.llm.calls
    await say(store, "오늘 공룡 봤어")
    assert store.llm.calls == calls + 1 and store.state["game"] is not None


async def test_converse_context_has_public_game_only(store, monkeypatch):
    temi_plays(monkeypatch, "paper", "scissors")
    await say(store, "가위바위보 하자")
    await say(store, "바위")
    seen = {}
    real = store.llm.converse

    async def spy(utterance, context):
        seen["ctx"] = context
        return await real(utterance, context)

    monkeypatch.setattr(store.llm, "converse", spy)
    await say(store, "누가 이기고 있어?")
    g = seen["ctx"]["game"]
    assert g["kind"] == "rps" and g["score"] == {"child": 0, "temi": 1} and g["last"]["temi"] == "paper"
    assert "scissors" not in json.dumps(seen["ctx"], ensure_ascii=False)       # 다음 판 Temi 손은 LLM 에도 주지 않는다


# ================================================================ 5) 묵찌빠 (19.4)
async def test_mjb_attack_switch_and_win(store, monkeypatch):
    # 1판(공격 정하기): Temi 가위 vs 지우 바위 → 지우 공격 / 2판: Temi 보 vs 지우 가위 → 지우가 이겨 계속 공격
    # 3판: Temi 바위 vs 지우 가위 → Temi 공격 / 4판: Temi 묵 vs 지우 묵 → Temi 승리, 새 판 / 5판: 공격 정하기(비김)
    temi_plays(monkeypatch, "scissors", "paper", "rock", "rock", "paper")
    res = await say(store, "묵찌빠 하자")
    assert says(res) == [wording.game_start_line("mjb")] and "공격" in says(res)[0]
    assert store.state["game"]["kind"] == "mjb" and store.state["game"]["attacker"] is None
    res = await say(store, "바위")
    assert store.state["game"]["attacker"] == "child"
    assert says(res) == ["나는 가위! 지우는 바위. 지우가 이겼다! 이제 지우가 공격! 묵, 찌, 빠!"]
    res = await say(store, "찌")
    assert store.state["game"]["attacker"] == "child"
    assert says(res) == ["나는 빠! 지우는 찌. 이번에도 지우가 공격! 묵, 찌, 빠!"]
    res = await say(store, "가위")
    assert store.state["game"]["attacker"] == "temi" and says(res) == ["나는 묵! 지우는 찌. 이제 내가 공격! 묵, 찌, 빠!"]
    res = await say(store, "묵")
    g = store.state["game"]
    assert g["attacker"] is None and g["score"] == {"child": 0, "temi": 1} and g["last"]["result"] == "temi"
    assert says(res) == ["나는 묵! 지우도 묵. 묵찌빠! 내가 이겼다! (지우 0 : 나 1) 한 판 더?"]
    res = await say(store, "보")
    assert store.state["game"]["attacker"] is None and says(res) == ["나는 보! 지우도 보. 비겼다! 다시, 가위, 바위, 보!"]


async def test_mjb_child_wins_line(store, monkeypatch):
    temi_plays(monkeypatch, "scissors", "rock")
    await say(store, "묵찌빠 하자")
    await say(store, "바위")                          # 지우 공격
    res = await say(store, "묵")
    assert says(res) == ["나는 묵! 지우도 묵. 묵찌빠! 지우 승리! (지우 1 : 나 0) 한 판 더?"]
    assert store.state["game"]["score"] == {"child": 1, "temi": 0}


async def test_switch_kind_starts_new_game(store, monkeypatch):
    temi_plays(monkeypatch, "rock", "rock", "rock")
    await say(store, "가위바위보 하자")
    await say(store, "보")
    res = await say(store, "묵찌빠 하자")
    g = store.state["game"]
    assert g["kind"] == "mjb" and g["score"] == {"child": 0, "temi": 0} and g["round"] == 0
    assert says(res) == ["재밌었다! 지우 1승, 나 0승. " + wording.game_start_line("mjb")]   # 하던 게임 점수를 먼저 말한다
    res = await say(store, "묵찌빠 하자")             # 같은 게임을 또 하자 → 다시 부르기만
    assert store.state["game"]["kind"] == "mjb" and says(res) == ["좋아! 가위, 바위, 보!"]


# ================================================================ 6) 시작 규칙 (19.3)
async def test_start_in_quest_select_clears_offer_and_end_reoffers(store, monkeypatch):
    temi_plays(monkeypatch, "rock")
    await arrive(store)
    await go(store, "robot_arrived", {"location": "entrance"})
    assert store.state["dialog"]["pending_offer"]["kind"] == "quest"
    res = await say(store, "가위바위보 할래")
    st = store.state
    assert st["game"]["kind"] == "rps" and says(res) == [wording.game_start_line("rps")]
    assert st["dialog"]["pending_offer"] is None                                   # 제안은 지운다
    assert not any(ch.get("cmd") == "offer_answer" for ch in st["dialog"]["choices"])
    assert all(q["status"] == "pending" for q in st["quests"])
    await say(store, "보")
    res = await say(store, "그만할래")
    st = store.state
    assert st["game"] is None and st["overlay"] is None and st["refusal"]["count"] == 0      # 거절이 아니다
    line = says(res)[0]
    assert line.startswith("재밌었다! 지우 1승, 나 0승.")
    assert st["dialog"]["pending_offer"]["kind"] == "quest" and "해볼까?" in line                # 고르기 화면이면 다시 제안


@pytest.mark.parametrize("phase_setup", ["done", "mission_clear"])
async def test_start_after_all_done(store, monkeypatch, phase_setup):
    temi_plays(monkeypatch, "rock")
    store.state["phase"] = phase_setup
    res = await say(store, "가위바위보 하자")
    assert store.state["game"] is not None and says(res) == [wording.game_start_line("rps")]


async def test_quest_running_says_later_and_keeps_screen(store, monkeypatch):
    await start_toy(store)
    temi_says = store.state["dialog"]["temi_says"]
    res = await say(store, "가위바위보 하자")
    st = store.state
    assert says(res) == ["이거 끝나고 하자!"] and st["game"] is None
    assert st["dialog"]["temi_says"] == temi_says                     # 퀘스트 안내는 화면에 그대로


async def test_greeting_says_first_then_mood(store):
    await go(store, "child_detected")
    assert store.state["phase"] == "greeting"
    calls = store.llm.calls
    res = await say(store, "가위바위보 하자")
    assert store.state["game"] is None and store.state["phase"] == "greeting" and store.llm.calls == calls
    assert says(res)[0].startswith(wording.GAME_FIRST_LINE) and "기분" in says(res)[0]


async def test_refusal_screen_does_not_start(store):
    await arrive(store)
    await say(store, "하기 싫어")
    assert store.state["overlay"] == "refusal"
    await say(store, "가위바위보 하자")
    assert store.state["game"] is None


async def test_negative_and_past_do_not_start(store):
    for text in ("가위바위보 싫어", "가위바위보 했어"):
        await say(store, text)
        assert store.state["game"] is None, text


# ================================================================ 7) 끝 (19.5)
@pytest.mark.parametrize("text", ["그만", "그만할래", "안 할래", "끝", "재미없어"])
async def test_end_words_finish_with_score(store, monkeypatch, text):
    temi_plays(monkeypatch, "rock", "rock", "scissors", "rock")
    await say(store, "가위바위보 하자")
    await say(store, "보")          # 지우 승
    await say(store, "가위")        # Temi 승
    await say(store, "바위")        # 지우 승
    res = await say(store, text)
    assert store.state["game"] is None and says(res) == ["재밌었다! 지우 2승, 나 1승."]
    assert store.private.get("game") is None
    assert store.state["overlay"] is None and store.state["refusal"]["count"] == 0


async def test_no_after_more_question_ends(store, monkeypatch):
    temi_plays(monkeypatch, "rock")
    await say(store, "가위바위보 하자")
    await say(store, "가위")
    res = await say(store, "아니")
    assert store.state["game"] is None and says(res) == ["재밌었다! 지우 0승, 나 1승."]


async def test_end_before_any_round(store, monkeypatch):
    temi_plays(monkeypatch, "rock")
    await say(store, "가위바위보 하자")
    res = await say(store, "그만")
    assert store.state["game"] is None and says(res) == ["알겠어, 다음에 또 하자!"]


async def test_two_minutes_silence_ends_quietly(store, clock, monkeypatch):
    temi_plays(monkeypatch, "rock")
    await say(store, "가위바위보 하자")
    clock.advance(seconds=100)
    await say(store, "음")                             # 말을 하면 2분을 다시 센다
    clock.advance(seconds=100)
    await go(store, "tick", {}, role="system")
    assert store.state["game"] is not None
    clock.advance(seconds=game.IDLE_END_SEC - 100)
    res = await go(store, "tick", {}, role="system")
    assert store.state["game"] is None and says(res) == []          # 말 없이 끝
    assert store.private.get("game") is None and store.state["dialog"]["listening"] is False


async def test_quest_start_ends_game_quietly(store, monkeypatch):
    temi_plays(monkeypatch, "rock")
    await arrive(store)
    await say(store, "가위바위보 하자")
    await go(store, "choose_quest", {"quest_id": "q_toy"})
    assert store.state["game"] is not None                         # 카드를 누르기만 해서는 끝나지 않는다
    res = await go(store, "start_quest", {"quest_id": "q_toy"})
    assert store.state["game"] is None and not any("재밌었다" in x for x in says(res))


async def test_call_overlay_ends_game(store, monkeypatch):
    temi_plays(monkeypatch, "rock")
    await arrive(store)
    await say(store, "가위바위보 하자")
    await go(store, "call_parent", {})
    assert store.state["overlay"] == "call" and store.state["game"] is None


async def test_safety_overlay_ends_game(store, monkeypatch):
    temi_plays(monkeypatch, "rock")
    await say(store, "가위바위보 하자")
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    assert store.state["overlay"] is not None and store.state["game"] is None


async def test_reset_clears_game_and_secret(store, monkeypatch):
    temi_plays(monkeypatch, "rock")
    await say(store, "가위바위보 하자")
    await go(store, "reset", {"scenario": "normal"}, role="sim")
    assert store.state["game"] is None and store.private.get("game") is None
    temi_plays(monkeypatch, "rock")
    await say(store, "가위바위보 하자")
    await store.reset("normal")
    assert store.state["game"] is None and store.private == {}


# ================================================================ 8) child_say 순서 (19.5·19.6)
async def test_push_away_before_game_and_game_kept(store, monkeypatch):
    temi_plays(monkeypatch, "rock")
    await say(store, "가위바위보 하자")
    res = await say(store, "저리 가")
    assert acts(res) == ["backoff"] and says(res) == [wording.AWAY_LINE] and store.state["game"] is not None
    res = await say(store, "너 싫어")
    assert says(res) == [wording.DISLIKE_LINES[0]] and store.state["game"] is not None
    res = await say(store, "보")
    assert store.state["game"]["round"] == 1


async def test_safety_word_before_game(store, monkeypatch):
    temi_plays(monkeypatch, "rock")
    await say(store, "가위바위보 하자")
    res = await say(store, "살려주세요")
    assert store.state["safety"]["word_prompt_until"] and store.state["game"]["round"] == 0
    assert not any(x.startswith("나는") for x in says(res))
    await say(store, "살려주세요")
    assert store.state["safety"]["emergency"]["active"] and store.state["game"] is None


async def test_hand_before_call_offer_answer(store, monkeypatch):
    """게임 중의 손 말은 다른 대답 대기(전화 제안)보다 먼저 본다 (19.6)."""
    temi_plays(monkeypatch, "rock")
    await arrive(store)
    await say(store, "가위바위보 하자")
    await say(store, "엄마가 이거 다른 데 두라고 했는데")
    offer = store.state["dialog"]["pending_offer"]
    assert offer and offer["kind"] == "call"
    res = await say(store, "보")
    assert store.state["game"]["last"]["child"] == "paper" and store.state["call"]["status"] == "none"
    assert says(res)[0].startswith("나는 바위!")


async def test_game_start_word_is_not_offer_yes(store, monkeypatch):
    """"가위바위보 할래"의 '할래'를 전화 제안·퀘스트 제안의 '응'으로 읽지 않는다."""
    temi_plays(monkeypatch, "rock")
    await arrive(store)
    await say(store, "엄마가 이거 다른 데 두라고 했는데")
    assert store.state["dialog"]["pending_offer"]["kind"] == "call"
    await say(store, "가위바위보 할래")
    assert store.state["call"]["status"] == "none" and store.state["game"]["kind"] == "rps"


async def test_stop_while_moving_before_game_end(store, monkeypatch):
    temi_plays(monkeypatch, "rock")
    await say(store, "가위바위보 하자")
    await say(store, "거실로 가")
    assert store.state["robot"]["moving_to"] == "living" and store.state["game"] is not None
    res = await say(store, "그만")                     # 움직이는 중의 '그만'은 멈춤 (12.5) — 게임보다 먼저
    assert "stop" in acts(res) and store.state["game"] is not None


async def test_hand_words_outside_game_are_normal(store):
    calls = store.llm.calls
    await say(store, "가위")
    assert store.state["game"] is None and store.llm.calls == calls + 1          # 게임이 없으면 평소대로 (대화)


# ================================================================ 9) LLM (19.8)
async def test_mock_converse_picks_game_for_missed_phrase(store, monkeypatch):
    temi_plays(monkeypatch, "rock")
    calls = store.llm.calls
    res = await say(store, "우리 가위바위보 한 판 붙자")
    assert store.llm.calls == calls + 1                                     # 규칙이 놓친 말 → converse
    assert store.state["game"]["kind"] == "rps" and says(res) == [wording.game_start_line("rps")]


async def test_mock_converse_returns_game_intent():
    out = await MockLLM().converse("묵찌빠로 대결할래?", {"history": []})
    assert out["intent"] == "game" and out["game_kind"] == "mjb"
    out = await MockLLM().converse("오늘 공룡 봤어", {"history": []})
    assert out["intent"] == "chat" and out["game_kind"] is None


async def _converse_result(store, text, result):
    from app.state import apply
    now = store.clock.now()
    r1 = apply(store.state, "temi", "child_say", {"text": text}, now)
    req = next(x for x in r1.llm_requests if x["fn"] == "converse")
    return apply(r1.state, "llm", req["then"], {"result": result, "ctx": req["ctx"]}, now)


async def test_llm_game_intent_starts_kind(store, monkeypatch):
    temi_plays(monkeypatch, "rock")
    r = await _converse_result(store, "나랑 손으로 하는 그 게임 하자", {"intent": "game", "game_kind": "mjb", "speech": "좋아!"})
    assert r.state["game"]["kind"] == "mjb"
    assert [e["text"] for e in r.events if e.get("kind") == "say"] == [wording.game_start_line("mjb")]
    r = await _converse_result(store, "손 게임 하자", {"intent": "game", "game_kind": "chess", "speech": "좋아!"})
    assert r.state["game"]["kind"] == "rps"                                 # 모르는 종류는 가위바위보


@pytest.mark.parametrize("text", ["어제 가위바위보 했어", "엄마가 가위바위보 하재", "가위바위보 싫어"])
async def test_llm_game_intent_guarded(store, text):
    r = await _converse_result(store, text, {"intent": "game", "game_kind": "rps", "speech": "좋아, 하자!"})
    assert r.state["game"] is None
    assert [e["text"] for e in r.events if e.get("kind") == "say"] != ["좋아, 하자!"]


async def test_anthropic_converse_schema_and_prompt_have_game():
    seen = {}

    class Fake(AnthropicLLM):
        def __init__(self):
            pass

        async def _guarded(self, fn, run, fallback, keys):
            return await run()

        async def _emit(self, fn, system, content, schema, fast=False):
            seen.update(content=content, schema=schema)
            return {"intent": "game", "game_kind": "rps", "speech": "좋아"}

    ctx = {"history": [], "game": {"kind": "rps", "round": 1, "score": {"child": 1, "temi": 0}, "last": None, "attacker": None}}
    await Fake().converse("우리 가위바위보 한 판 붙자", ctx)
    props = seen["schema"]["properties"]
    assert "game" in props["intent"]["enum"] and "game_kind" in props
    assert "intent=game" in seen["content"] and "판정하지 않는다" in seen["content"]
    assert "rps" in seen["content"] and "mjb" in seen["content"]
    assert "'kind': 'rps'" in seen["content"] or '"kind": "rps"' in seen["content"]      # 진행 중인 게임을 맥락으로


# ================================================================ 10) 리뷰 뒤 보강 (결함 회귀 테스트)
# rules-2: "한 판 더?" 뒤의 여러 가지 그만하자는 말 — 퀘스트 거절 화면이 아니라 게임 끝
STOP_PHRASES = [
    "더 안 할래", "한 판 더 안 해", "더 하기 싫어", "너무 싫어", "이제 싫어", "싫다", "아니 그만할래", "응 이제 그만할래",
    "게임 싫어", "싫어 그만", "그만 싫어", "졌어 안 해", "재미없어 안 해", "그만할래 재미없어",
    "안 놀래", "그만 놀래", "아니 이제 그만", "너무 재미없어", "재미없어 그만", "다른 거 하자", "가위바위보 싫어",
]


@pytest.mark.parametrize("text", STOP_PHRASES)
def test_stop_said(text):
    assert game.stop_said(text), text


@pytest.mark.parametrize("text", [
    "가위", "보", "응", "한 판 더", "오늘 공룡 봤어", "누가 이기고 있어?", "끝말잇기 하자", "보 안 낼래",
    "동생이 하기 싫대", "어제 그거 싫었어", "숙제 안 했어", "",
    "이제 가위바위보는 정말로 하기 싫어 다른 놀이 하고 싶어",     # 긴 말은 stop_said 가 아니다 (child_say 4)에서 게임 끝으로)
])
def test_stop_said_ignores(text):
    assert not game.stop_said(text), text


@pytest.mark.parametrize("text", STOP_PHRASES)
async def test_stop_phrases_end_game_in_quest_select(store, monkeypatch, text):
    temi_plays(monkeypatch, "rock", "rock")
    await arrive(store)
    await say(store, "가위바위보 하자")
    await say(store, "보")                                   # 지우 승 → "… 한 판 더?"
    res = await say(store, text)
    st = store.state
    assert st["game"] is None and st["overlay"] is None and st["refusal"]["count"] == 0, text
    assert says(res)[0].startswith("재밌었다! 지우 1승, 나 0승."), says(res)
    assert st["dialog"]["pending_offer"]["kind"] == "quest"                    # 고르기 화면이면 퀘스트를 다시 제안


@pytest.mark.parametrize("text", ["더 안 할래", "한 판 더 안 해", "더 하기 싫어", "아니 그만할래", "안 놀래"])
async def test_stop_phrases_end_game_in_idle(store, monkeypatch, text):
    temi_plays(monkeypatch, "rock", "rock")
    await say(store, "가위바위보 하자")
    await say(store, "보")
    res = await say(store, text)
    st = store.state
    assert st["game"] is None and says(res) == ["재밌었다! 지우 1승, 나 0승."], text
    assert st["dialog"]["listening"] is False


async def test_long_refusal_during_game_ends_game_not_quest_refusal(store, monkeypatch):
    temi_plays(monkeypatch, "rock", "rock")
    await arrive(store)
    await say(store, "가위바위보 하자")
    await say(store, "보")
    res = await say(store, "이제 가위바위보는 정말로 하기 싫어 다른 놀이 하고 싶어")
    st = store.state
    assert st["game"] is None and st["overlay"] is None and st["refusal"]["count"] == 0
    assert says(res)[0].startswith("재밌었다!")


async def test_bare_no_after_chat_during_game_is_not_refusal(store, monkeypatch):
    """제안을 모두 거절한 뒤 시작한 게임 중, 잡담 대답 뒤의 '아니'는 퀘스트 거절이 아니다 (2-0c)."""
    temi_plays(monkeypatch, "rock", "rock")
    await arrive(store)
    store.state["dialog"]["offer_exhausted"] = True
    await say(store, "가위바위보 하자")
    await say(store, "보")
    await say(store, "오늘 공룡 봤어")                       # 잡담 → Temi 의 마지막 말은 게임 말이 아니다
    await say(store, "아니")
    st = store.state
    assert st["overlay"] is None and st["refusal"]["count"] == 0 and st["game"] is not None


async def test_stop_with_quest_name_goes_to_quest_choice(store, monkeypatch):
    """"그만하고 책 할래" — 게임을 끝내고 그 퀘스트를 고른다 (첫 퀘스트를 다시 제안하지 않는다)."""
    temi_plays(monkeypatch, "rock", "rock")
    await arrive(store)
    await say(store, "가위바위보 하자")
    await say(store, "보")
    await say(store, "그만하고 책 할래")
    st = store.state
    assert st["game"] is None and st["overlay"] is None and st["refusal"]["count"] == 0
    book = next(q for q in st["quests"] if q["type"] == "reading_quiz")
    assert book["status"] == "active" and st["phase"] == "quest_running"


# rules-1: 묵찌빠 중의 "가위바위보" 외침·하자는 말이 게임을 말없이 가위바위보로 바꾸지 않는다
@pytest.mark.parametrize("chant", ["가위바위보", "가위 바위 보!", "가위바위보!", "하나 둘 셋"])
async def test_chant_during_mjb_keeps_game(store, monkeypatch, chant):
    temi_plays(monkeypatch, "scissors", "rock")
    await say(store, "묵찌빠 하자")
    res = await say(store, chant)                            # 공격 정하기 판
    g = store.state["game"]
    assert g["kind"] == "mjb" and g["round"] == 0 and says(res)
    assert not any(x.startswith("좋아, 가위바위보!") for x in says(res))
    await say(store, "바위")                                 # 지우 공격
    res = await say(store, chant)                            # 공격 판
    g = store.state["game"]
    assert g["kind"] == "mjb" and g["attacker"] == "child" and g["round"] == 1
    assert says(res) and not any(x.startswith("좋아, 가위바위보!") for x in says(res))
    assert store.llm.calls == 0


async def test_rps_start_word_in_mjb_decision_round_plays_along(store, monkeypatch):
    temi_plays(monkeypatch, "scissors")
    await say(store, "묵찌빠 하자")
    res = await say(store, "가위바위보 하자")                 # Temi 가 "먼저 가위바위보로 공격을 정하자"라고 한 뒤
    g = store.state["game"]
    assert g["kind"] == "mjb" and says(res) == ["좋아! 가위, 바위, 보!"]


async def test_rps_start_in_mjb_attack_round_switches_with_end_line(store, monkeypatch):
    temi_plays(monkeypatch, "scissors", "rock", "rock")
    await say(store, "묵찌빠 하자")
    await say(store, "바위")                                 # 지우 공격
    await say(store, "묵")                                   # 같은 손 → 지우 승리 (1 : 0)
    res = await say(store, "가위바위보 할래")
    g = store.state["game"]
    assert g["kind"] == "rps" and g["score"] == {"child": 0, "temi": 0}
    assert says(res) == ["재밌었다! 지우 1승, 나 0승. " + wording.game_start_line("rps")]


async def test_llm_game_without_kind_keeps_current_game(store, monkeypatch):
    temi_plays(monkeypatch, "scissors", "rock")
    await say(store, "묵찌빠 하자")
    await say(store, "바위")
    r = await _converse_result(store, "그 게임 계속 하자", {"intent": "game", "game_kind": None, "speech": "좋아!"})
    g = r.state["game"]
    assert g["kind"] == "mjb" and g["attacker"] == "child" and g["round"] == 1


async def test_mock_converse_does_not_start_on_dont_know():
    out = await MockLLM().converse("가위바위보 몰라", {"history": []})
    assert out["intent"] == "chat"
    assert game.start_blocked("가위바위보 몰라")


# rules-3: 손 읽기 오탐 — 아니라는 말·Temi 손 맞히기·잘린 외침
@pytest.mark.parametrize("text", [
    "가위 아니야", "보 아니야", "가위아니야", "바위 아냐", "가위 아니고", "보 말고",
    "너는 가위", "넌 바위", "네가 가위", "너 보",
    "가위 바위", "음 가위 바위",
])
def test_read_hand_ignores_negated_or_guess(text):
    assert game.read_hand(text) is None, text


@pytest.mark.parametrize("text, hand", [
    ("아니 보", "paper"), ("가위 말고 보", "paper"), ("가위 아니 바위", "rock"), ("너는 가위 나는 바위", "rock"),
    ("테미 가위 내", "scissors"), ("테미야 보", "paper"), ("가위 바위 보 가위", "scissors"),
])
def test_read_hand_still_reads(text, hand):
    assert game.read_hand(text) == hand, text


async def test_negated_hand_does_not_play_round(store, monkeypatch):
    temi_plays(monkeypatch, "rock", "rock")
    await say(store, "가위바위보 하자")
    await say(store, "가위")
    await say(store, "가위 아니야")
    assert store.state["game"]["round"] == 1


# rules-4·screen_ux-3: 2분 끝 뒤에 "… 한 판 더?"가 화면에 남지 않는다
async def test_silence_end_in_quest_select_restores_offer_quietly(store, clock, monkeypatch):
    temi_plays(monkeypatch, "rock", "rock")
    await arrive(store)
    await say(store, "가위바위보 하자")
    await say(store, "보")
    clock.advance(seconds=game.IDLE_END_SEC + 1)
    res = await go(store, "tick", {}, role="system")
    st = store.state
    d = st["dialog"]
    assert says(res) == [] and st["game"] is None
    assert d["pending_offer"] and d["pending_offer"]["kind"] == "quest"
    assert any(ch.get("cmd") == "offer_answer" for ch in d["choices"])
    assert not wording.is_game_line(d["temi_says"]) and d["temi_says"].endswith("해볼까?")
    await say(store, "응")                                   # 되살린 제안의 '응' → 그 퀘스트 시작
    assert store.state["phase"] == "quest_running"


async def test_silence_end_in_idle_clears_game_line(store, clock, monkeypatch):
    temi_plays(monkeypatch, "rock", "rock")
    await say(store, "가위바위보 하자")
    await say(store, "보")
    clock.advance(seconds=game.IDLE_END_SEC + 1)
    res = await go(store, "tick", {}, role="system")
    d = store.state["dialog"]
    assert says(res) == [] and store.state["game"] is None
    assert not wording.is_game_line(d["temi_says"]) and d["listening"] is False


# screen_ux-4: 같은 말을 되풀이하지 않는다
async def test_again_twice_does_not_repeat_same_line(store, monkeypatch):
    temi_plays(monkeypatch, "rock")
    await say(store, "가위바위보 하자")
    await say(store, "가위")
    r1 = await say(store, "응")
    r2 = await say(store, "응")
    r3 = await say(store, "응")
    assert says(r1) == ["좋아! 가위, 바위, 보!"]
    assert says(r2) == ["가위, 바위, 보 중에 하나 말해 줘!"]
    assert says(r3) != says(r2) and store.state["game"] is not None


async def test_start_and_chant_twice_do_not_repeat_same_line(store, monkeypatch):
    temi_plays(monkeypatch, "rock")
    await say(store, "가위바위보 하자")
    r1 = await say(store, "가위바위보 하자")
    r2 = await say(store, "가위바위보!")
    r3 = await say(store, "가위바위보 하자")
    assert says(r1) == ["좋아! 가위, 바위, 보!"]
    assert says(r2) != says(r1) and says(r3) != says(r2)
    assert store.state["game"]["round"] == 0
