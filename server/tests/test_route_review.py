"""SPEC 12.6 route 리뷰 반영 (2026-11-10).
- 'N번 바구니, M번 바구니' 나열이 번호를 잃거나 순서가 바뀌던 것 (바구니 번호는 번호 낱말 하나가 한 곳)
- '1번 2번 3번 바구니 다'가 1·2·1·2·3 다섯 곳이 되던 것
- 순찰 중 robot_failed(stopped·robot_not_ready)에 다음 곳으로 가던 것
- 퀘스트 중 순찰 말이 퀘스트 대답('다 넣었어'·'못 찾겠어')을 가로채던 것
- 지난 일 이야기를 LLM 이 route 로 읽으면 움직이던 것
- 순찰 중 주방문: origin 이 없으면 지난 순찰 지점(현관)으로 데려가던 것
- 안 하겠다는 말·가져오기·지난 일·'○○ 가기 전에'를 규칙이 순찰로 읽던 것
- LLM 이 두 곳을 go 로 돌려주면 한 곳만 가던 것
"""
import pytest

from app import state as st_mod
from app.intents import parse, past_story, rule_route
from app.llm import AnthropicLLM, MockLLM
from app.main import Store
from tests.conftest import arrive, events_of, go, start_toy

BOXES = ["toy_box1", "toy_box2", "toy_box3"]
PATROL = "장난감 1번, 2번, 3번 순서대로 순찰 돌아줘"


def acts(res, action=None):
    return [(r["action"], r.get("location")) for r in res.robot_actions if action is None or r["action"] == action]


def says(res):
    return [e["text"] for e in events_of(res, "say")]


def task(store):
    return store.state["robot"]["task"]


async def say(store, text, **extra):
    return await go(store, "child_say", dict({"text": text}, **extra))


# ---------------------------------------------------------------- 1·2) 'N번 바구니' 나열
@pytest.mark.parametrize("text, stops, back", [
    ("1번 바구니, 2번 바구니, 3번 바구니 순서대로 가", BOXES, False),
    ("1번 바구니 2번 바구니 3번 바구니 돌아줘", BOXES, False),
    ("2번 바구니 1번 바구니 순서대로 가", ["toy_box2", "toy_box1"], False),
    ("3번 바구니 2번 바구니 1번 바구니 순찰해 줘", ["toy_box3", "toy_box2", "toy_box1"], False),
    ("1번 바구니 2번 바구니 갔다가 다시 와", ["toy_box1", "toy_box2"], True),
    ("1번 상자 2번 상자 3번 상자 순서대로 돌아", BOXES, False),
    ("장난감 1번 바구니 2번 바구니 돌아줘", ["toy_box1", "toy_box2"], False),
    ("바구니 1번 바구니 2번 돌아줘", ["toy_box1", "toy_box2"], False),
    ("상자 1번 상자 2번 상자 3번 순서대로 돌아", BOXES, False),
    ("첫 번째 바구니 두 번째 바구니 순서대로 가", ["toy_box1", "toy_box2"], False),
    ("1번 바구니 그리고 2번 바구니 그리고 거실 가", ["toy_box1", "toy_box2", "living"], False),
    ("1번 바구니에서 출발해서 2번 3번 바구니 가", ["toy_box2", "toy_box3"], False),     # '○○에서'는 출발한 곳
    ("1번 바구니 4번 바구니 가", ["toy_box1", "?basket"], False),                     # 없는 번호는 실행할 때 뺀다
])
def test_basket_list_keeps_every_number_in_order(text, stops, back):
    r = rule_route(text)
    assert r and r["stops"] == stops and r["back"] is back, (text, r)
    p = parse(text)
    assert p["intent"] == "route" and p["stops"] == stops


async def test_basket_list_runs_rule_first_in_order(store):
    await arrive(store)
    calls = store.llm.calls
    res = await say(store, "1번 바구니, 2번 바구니, 3번 바구니 순서대로 가")
    assert store.llm.calls == calls                                     # 규칙 우선 — LLM 없이
    assert acts(res) == [("goto", "toy_box1")]
    assert says(res) == ["응! 1번, 2번, 3번 바구니 순서대로 돌게!"]          # '바구니는 어딘지 몰라서'가 붙지 않는다
    assert task(store)["stops"] == BOXES
    res = await say(store, "멈춰", via="stop_button")
    res = await say(store, "2번 바구니 1번 바구니 순서대로 가")
    assert acts(res) == [("goto", "toy_box2")] and task(store)["kind"] == "route" and task(store)["stops"] == ["toy_box2", "toy_box1"]


# ---------------------------------------------------------------- 3) 번호 나열 + '다/전부/모두'
@pytest.mark.parametrize("text, stops", [
    ("1번 2번 3번 바구니 다 돌아봐", BOXES),
    ("1, 2, 3번 바구니 전부 돌아", BOXES),
    ("1번 2번 3번 바구니 모두 확인해", BOXES),
    ("1번 바구니 2번 바구니 3번 바구니 다 돌아줘", BOXES),
    ("1번부터 3번까지 바구니 다 돌아봐", BOXES),
    ("1번, 2번, 3번 바구니 다 돌아줘", BOXES),
    ("1번 2번 바구니 다 돌아", ["toy_box1", "toy_box2"]),                # '다' = 말한 두 곳 모두
    ("바구니 다 돌아봐", BOXES),                                          # 번호가 없으면 그대로 세 곳
    ("바구니 3개 다 돌아봐", BOXES),
    ("거실 갔다가 바구니 다 돌고 와", ["living"] + BOXES),
    ("바구니 다 돌고 거실 가", BOXES + ["living"]),
])
def test_all_baskets_word_does_not_repeat_listed_numbers(text, stops):
    r = rule_route(text)
    assert r and r["stops"] == stops, (text, r)


async def test_listed_numbers_with_all_word_visit_each_once(store):
    await arrive(store)
    res = await say(store, "1번 2번 3번 바구니 다 돌아봐")
    assert says(res) == ["응! 1번, 2번, 3번 바구니 순서대로 돌게!"] and task(store)["stops"] == BOXES


# ---------------------------------------------------------------- 4) 순찰 중 로봇이 멈췄다는 보고
@pytest.mark.parametrize("reason, line", [
    ("stopped", "순찰을 멈췄어. 여기 있을게."),
    ("robot_not_ready", "지금은 움직일 수가 없어. 여기 있을게."),
])
async def test_route_ends_when_robot_reports_stopped(store, reason, line):
    await say(store, PATROL)
    res = await go(store, "robot_failed", {"location": "toy_box1", "reason": reason})   # 앱이 가려져(onStop) 브리지가 멈춤
    assert acts(res) == [] and says(res) == [line]
    assert task(store) is None and store.state["robot"]["moving_to"] is None
    res = await go(store, "robot_failed", {"location": "toy_box2", "reason": "timeout"})  # 그 뒤 화면의 시간 초과 등
    assert acts(res) == [] and task(store) is None


async def test_back_route_stopped_does_not_return(store):
    await say(store, "거실 갔다가 입구 갔다가 다시 와")
    await go(store, "robot_arrived", {"location": "living"})
    res = await go(store, "robot_failed", {"location": "entrance", "reason": "stopped"})
    assert acts(res) == [] and says(res) == ["순찰을 멈췄어. 여기 있을게."] and task(store) is None


async def test_route_still_skips_unreachable_stop(store):
    await say(store, PATROL)
    res = await go(store, "robot_failed", {"location": "toy_box1", "reason": "abort"})
    assert acts(res) == [("goto", "toy_box2")] and says(res) == ["1번 바구니에는 못 갔어. 다음으로 갈게."]


# ---------------------------------------------------------------- 5) 퀘스트 중: 퀘스트 대답이 먼저
@pytest.mark.parametrize("text", ["다 넣었어 바구니 다 확인해 줘", "장난감 다 넣었어 바구니 다 확인해 봐", "상자 다 넣었어 확인해 줘",
                                  "바구니 다 넣었어 확인해 줘", "다 했어 바구니 다 확인해 줘"])
async def test_done_report_in_toy_quest_is_not_a_route(store, text):
    await start_toy(store)
    res = await say(store, text)
    assert acts(res, "goto") == [] and task(store) is None
    assert says(res) == ["곰돌이·공룡·토끼 친구가 아직 상자에 없어. 찾아볼까?"], says(res)


async def test_quest_answer_wins_over_route_rule_in_quest(store):
    await start_toy(store)
    assert rule_route("못 찾겠어 바구니 다 돌아봐")["intent"] == "route"   # 규칙으로는 순찰 꼴이어도
    res = await say(store, "못 찾겠어 바구니 다 돌아봐")
    assert acts(res, "goto") == [] and task(store) is None
    assert says(res) and says(res)[0].startswith("괜찮아, 같이 찾아보자!")      # 11.5 같이 찾기
    assert store.state["toy_rescue"]["help"]


async def test_route_in_quest_still_refused_rule_first(store):
    await start_toy(store)
    calls = store.llm.calls
    res = await say(store, PATROL)
    assert store.llm.calls == calls and acts(res, "goto") == []
    assert says(res) == ["지금은 장난감 구조대 하는 중이라 여기 있을게. 다 하고 같이 가자!"]


def test_full_box_phrases_are_not_all_baskets():
    for text in ("상자 다 넣었어 확인해 줘", "바구니 다 찼어 확인해 봐", "바구니 다 정리했어 가 봐"):
        assert rule_route(text) is None, text


# ---------------------------------------------------------------- 6) 지난 일 이야기 → LLM 이 route 라고 해도 움직이지 않는다
class PastRouteLLM(MockLLM):
    """실제 모델이 돌려준 대답 그대로 (2026-11-10 claude-haiku-5-5: '거실 갔다가 입구 갔다 왔어' → route)."""

    async def converse(self, utterance, context):
        self.calls += 1
        return {"intent": "route", "to": None, "deg": None, "dir": None, "stops": ["living", "entrance"], "back": False,
                "speech": "응, 거실 갔다가 입구 갈게!", "offer": "none"}


@pytest.mark.parametrize("text", ["거실 갔다가 입구 갔다 왔어", "거실이랑 방 돌아다녔어", "나 아까 1번 2번 바구니 다녀왔어요"])
async def test_llm_route_for_past_story_does_not_move(clock, text):
    store = Store(llm=PastRouteLLM(), clock=clock, scenario="normal")
    await arrive(store)
    res = await say(store, text)
    assert store.llm.calls >= 1                                           # 규칙이 아니라 converse 까지 갔다
    assert acts(res, "goto") == [] and acts(res, "mark_here") == [] and task(store) is None
    assert says(res)[-1] == st_mod.PAST_STORY_LINE + " 장난감 구조대부터 해볼까?"   # 고르기 화면의 퀘스트 제안을 뒤에 다시 (SPEC 16.2)


async def test_llm_route_for_command_still_moves(clock):
    store = Store(llm=PastRouteLLM(), clock=clock, scenario="normal")
    await arrive(store)
    assert rule_route("거실이랑 입구 구경시켜 줘") is None                  # 규칙이 아니라 converse 로
    res = await say(store, "거실이랑 입구 구경시켜 줘")
    assert acts(res, "goto") == [("goto", "living")] and task(store)["kind"] == "route"


@pytest.mark.parametrize("text, past", [
    ("거실 갔다가 입구 갔다 왔어", True), ("거실이랑 방 돌아다녔어", True), ("다녀왔어요", True), ("엄마가 거실 가 보라고 했어", True),
    ("바구니 다 돌았다", True), ("거실 갔지?", True),
    ("거실 갔다 와", False), ("거실로 가 줄 수 있어?", False), ("거실 가 줬으면 좋겠어", False), ("1번 2번 바구니 돌아봐", False),
    ("거실에 장난감 있어", False), ("", False),
])
def test_past_story_rule(text, past):
    assert past_story(text) is past, text


async def test_converse_prompt_mentions_past_and_multi_place_route():
    llm = object.__new__(AnthropicLLM)
    MockLLM.__init__(llm)
    seen = {}

    async def emit(fn, system_extra, content, schema, fast=False):
        seen["content"] = content
        return {"intent": "chat", "to": None, "deg": None, "dir": None, "stops": None, "back": False, "speech": "응", "offer": "none"}

    llm._emit = emit
    await llm.converse("거실 갔다가 입구 갔다 왔어", {})
    assert "지난 일" in seen["content"] and "꼭 route" in seen["content"]


# ---------------------------------------------------------------- U1) 순찰 중 주방문: 지난 순찰 지점으로 데려가지 않는다
async def test_kitchen_door_mid_route_without_origin_does_not_lead_to_passed_stop(store):
    await arrive(store)                                                   # 현관 맞이 이동 중 → origin 없음
    await say(store, "입구랑 거실 순서대로 가 줘")
    assert task(store)["origin"] is None
    await go(store, "robot_arrived", {"location": "entrance"})            # location = entrance (지난 순찰 지점)
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    assert store.state["safety"]["danger"]["return_to"] == "living"


async def test_kitchen_door_after_stop_button_route_does_not_lead_to_errand(store):
    await arrive(store)
    await say(store, "거실로 가")
    await say(store, "멈춰", via="stop_button")
    await say(store, "입구 갔다가 1번 바구니 갔다가 2번 바구니 가")
    await go(store, "robot_arrived", {"location": "entrance"})
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    assert store.state["safety"]["danger"]["return_to"] == "living"


async def test_kitchen_door_go_and_back_returning_does_not_lead_to_errand(store):
    await say(store, "입구로 갔다가 다시 와")                               # home_base(충전대)에서 출발 → origin 은 쓰지 않는 자리
    await go(store, "robot_arrived", {"location": "entrance"})            # 돌아오는 중, location = 심부름 목적지
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    assert store.state["safety"]["danger"]["return_to"] == "living"


# ---------------------------------------------------------------- U2·U3) 규칙이 순찰로 읽지 않는 말 → converse
@pytest.mark.parametrize("text", [
    "거실이랑 입구 안 가", "거실이랑 입구 못 가", "1번 2번 바구니 안 가", "나 거실이랑 방 안 갈래", "1번 안 가고 2번 3번 가",
    "바구니 다 가져와", "1번 바구니랑 2번 바구니 들고 와", "거실이랑 방에 있는 장난감 갖고 와",
    "엄마 현관에 왔어 거실로 와", "내 방 가기 전에 거실 가", "숙제 다 했으니까 거실이랑 입구 가자",
])
def test_rule_route_leaves_negated_carry_and_past_to_converse(text):
    assert rule_route(text) is None, text


async def test_negated_route_does_not_move(store):
    await arrive(store)
    for text in ("거실이랑 입구 안 가", "바구니 다 가져와"):
        res = await say(store, text)
        assert acts(res, "goto") == [] and task(store) is None, text


async def test_negated_route_in_greeting_still_reads_mood(store, monkeypatch):
    await go(store, "child_detected")
    assert store.state["phase"] == "greeting"
    seen = []
    orig = store.llm.classify_mood

    async def classify_mood(*a, **k):
        seen.append(a or k)
        return await orig(*a, **k)

    monkeypatch.setattr(store.llm, "classify_mood", classify_mood)
    res = await say(store, "거실이랑 입구 안 가")
    assert acts(res, "goto") == [] and task(store) is None
    assert seen                                                           # 순찰로 건너뛰지 않고 기분 대답으로 읽는다 (2-1)


# ---------------------------------------------------------------- U4) LLM 이 두 곳을 go 로
async def test_llm_go_with_two_stops_runs_route(store):
    res = await store.dispatch("llm", "llm_converse", {"result": {"intent": "go", "to": "toy_box2", "stops": ["toy_box2", "toy_box3"],
                                                                  "back": False, "speech": "응"},
                                                       "ctx": {"text": "1번 말고 2번이랑 3번 바구니 가 봐"}})
    assert acts(res) == [("goto", "toy_box2")] and task(store)["kind"] == "route" and task(store)["stops"] == ["toy_box2", "toy_box3"]
    assert says(res) == ["응! 2번, 3번 바구니 순서대로 돌게!"]


async def test_llm_go_single_place_unchanged(store):
    res = await store.dispatch("llm", "llm_converse", {"result": {"intent": "go", "to": "living", "stops": None, "back": False,
                                                                  "speech": "응"}, "ctx": {"text": "거실로 가 봐"}})
    assert acts(res) == [("goto", "living")] and task(store)["kind"] == "go"
