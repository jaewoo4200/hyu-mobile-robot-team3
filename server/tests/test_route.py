"""SPEC 12.6 여러 곳을 순서대로 (route): 규칙 우선 해석·허용 목록 정리·도착마다 다음 곳·실패 건너뛰기·돌아오기·취소·거절."""
import pytest

from app import rules
from app.intents import parse, route_plan, rule_command, rule_route
from app.llm import MockLLM
from tests.conftest import arrive, close_kitchen, events_of, go, quest, start_book, start_toy

PATROL = "장난감 1번, 2번, 3번 순서대로 순찰 돌아줘"
LOOP_BACK = "거실 갔다가 입구 갔다가 다시 와"
BOXES = ["toy_box1", "toy_box2", "toy_box3"]


def acts(res, action=None):
    return [(r["action"], r.get("location")) for r in res.robot_actions if action is None or r["action"] == action]


def says(res):
    return [e["text"] for e in events_of(res, "say")]


def task(store):
    return store.state["robot"]["task"]


async def say(store, text, **extra):
    return await go(store, "child_say", dict({"text": text}, **extra))


async def arrived(store, loc):
    return await go(store, "robot_arrived", {"location": loc})


async def failed(store, loc, reason="timeout"):
    return await go(store, "robot_failed", {"location": loc, "reason": reason})


# ---------------------------------------------------------------- 규칙 해석 (LLM 없이)
@pytest.mark.parametrize("text, stops, back", [
    (PATROL, BOXES, False),
    ("바구니 다 돌아봐", BOXES, False),
    ("1번부터 3번까지", BOXES, False),
    (LOOP_BACK, ["living", "entrance"], True),
    ("1번부터 3번까지 돌아줘", BOXES, False),
    ("3번부터 1번까지 순찰해 줘", ["toy_box3", "toy_box2", "toy_box1"], False),
    ("1, 2, 3번 바구니 순서대로 가 줘", BOXES, False),
    ("1번이랑 3번 바구니 돌아봐", ["toy_box1", "toy_box3"], False),
    ("모든 바구니 순찰해", BOXES, False),
    ("거실이랑 입구 순서대로 가 볼래?", ["living", "entrance"], False),
    ("거실 들렀다가 입구 들렀다가 와", ["living", "entrance"], True),
    ("거실이랑 내 방 한 번씩 보고 와", ["living", "child_room"], True),
    ("거실 갔다가 입구 와", ["living", "entrance"], False),                # 마지막 곳으로 '와' = 돌아오기 아님
    ("거실 갔다가 바구니 다 돌고 와", ["living"] + BOXES, True),
    ("거실 갔다가 주방 갔다가 와", ["living", "?danger"], True),     # 위험한 곳은 실행할 때 뺀다 (route_plan)
])
def test_rule_route_reads_clear_patterns(text, stops, back):
    r = rule_route(text)
    assert r and r["intent"] == "route" and r["stops"] == stops and r["back"] is back, (text, r)
    p = parse(text)                                     # mock converse 도 같은 결과
    assert p["intent"] == "route" and p["stops"] == stops and p["back"] is back and p["move"] is True
    assert rule_command(text) is None                   # 짧은 명령 규칙과 겹치지 않는다


@pytest.mark.parametrize("text", [
    "거실로 가", "입구로 갔다가 다시 와", "어디 보니 날 봐야지 그리고 거실 갔다가 여기로 다시 와",   # 한 곳 → go / go_and_back
    "바구니 다녀와",                                                                       # 번호 없는 바구니 한 곳
    "1번 2번 3번 바구니에 다 넣었어", "장난감 다 넣었어", "곰돌이 1번 바구니에 넣었어", "공룡은 2번 바구니고 곰돌이는 1번 바구니야",
    "거실이랑 방 돌아다녔어", "나 아까 거실 갔다가 입구 갔다 왔어", "엄마가 1번 2번 바구니 가 보라고 했어",          # 지난 일·남의 말
    "거실이랑 입구 가지 마", "거실이랑 입구 가도 돼?", "거실이랑 입구 중에 어디가 좋아", "1번 바구니 말고 2번 바구니로 가",
    "거실에서 입구로 가", "바구니 다음엔 뭐야", "1번 2번 3번", "장난감 1번 2번",
    "구름빵", "하늘로 둥실 떠올랐어", "색종이랑 풀 가져가야 돼", "알림장에 1번 2번 숙제 있어",               # 퀴즈·준비물 대답
])
def test_rule_route_negatives(text):
    assert rule_route(text) is None, text
    assert parse(text)["intent"] != "route", text


def test_single_place_with_back_stays_go_and_back():
    assert parse("입구로 갔다가 다시 와")["intent"] == "go_and_back"
    assert parse("거실로 가")["intent"] == "go"


def test_route_plan_filters_collapses_and_caps():
    p = route_plan(["toy_box1", "toy_box1", "living", "kitchen_watch", "living", "거실", "toy_box_side", "here"])
    assert p["stops"] == ["toy_box1", "living"] and p["back"] is True        # 이어서 같은 곳은 하나로, 끝의 here = 돌아와
    assert [k for k, _ in p["dropped"]] == ["kitchen_watch", "toy_box_side"]
    p = route_plan(["1번", "2", "3번 바구니", "4번", "?danger"])
    assert p["stops"] == ["toy_box1", "toy_box2", "toy_box3"] and [k for k, _ in p["dropped"]] == ["?basket", "?danger"]
    p = route_plan(["living", "entrance", "child_room", "reading", "home_base", "toy_box1"])
    assert len(p["stops"]) == 5 and p["truncated"] is True
    p = route_plan(["living", "toy_box1", "living"])                       # 떨어진 같은 곳은 다시 들른다
    assert p["stops"] == ["living", "toy_box1", "living"]


# ---------------------------------------------------------------- 실행: 한 바퀴
async def test_patrol_full_cycle_rule_first(store):
    calls = store.llm.calls
    res = await say(store, PATROL)
    assert store.llm.calls == calls                                       # 규칙 우선 — LLM 호출 없음
    assert acts(res) == [("goto", "toy_box1")]
    assert says(res) == ["응! 1번, 2번, 3번 바구니 순서대로 돌게!"]
    t = task(store)
    assert t["kind"] == "route" and t["stops"] == BOXES and t["i"] == 0 and t["to"] == "toy_box1" and t["back"] is False
    assert store.state["robot"]["moving_to"] == "toy_box1"

    res = await arrived(store, "toy_box1")                                # 도착 말 + 다음 이동을 한 번에
    assert says(res) == ["1번 바구니 확인!"] and acts(res) == [("goto", "toy_box2")]
    assert task(store)["i"] == 1 and store.state["robot"]["moving_to"] == "toy_box2"
    res = await arrived(store, "toy_box2")
    assert says(res) == ["2번 바구니 확인!"] and acts(res) == [("goto", "toy_box3")]
    res = await arrived(store, "toy_box3")
    assert says(res) == ["3번 바구니 확인! 순찰 끝!"] and acts(res) == []
    assert task(store) is None and store.state["robot"]["location"] == "toy_box3" and store.state["robot"]["moving_to"] is None


async def test_route_with_back_returns_to_marked_spot(store):
    res = await say(store, LOOP_BACK)
    assert acts(res) == [("mark_here", None), ("goto", "living")]
    assert says(res) == ["응! 거실, 입구 순서대로 돌고 다시 올게!"]
    assert task(store)["origin"] == "home_base" and task(store)["back"] is True
    res = await arrived(store, "living")
    assert says(res) == ["거실 확인!"] and acts(res) == [("goto", "entrance")]
    res = await arrived(store, "entrance")
    assert says(res) == ["입구 확인! 순찰 끝! 이제 돌아갈게."] and acts(res) == [("goto_mark", "here")]
    assert task(store)["step"] == "returning" and store.state["robot"]["moving_to"] == "here"
    res = await arrived(store, "here")
    assert says(res) == ["다녀왔어!"] and task(store) is None
    assert store.state["robot"]["location"] == "home_base"               # 출발한 자리 이름으로


async def test_already_at_first_stop_announces_and_moves_on(store):
    await arrived(store, "toy_box1")
    res = await say(store, "바구니 다 돌아봐")
    assert acts(res) == [("goto", "toy_box2")]
    assert says(res) == ["응! 1번, 2번, 3번 바구니 순서대로 돌게! 1번 바구니 확인!"]
    assert task(store)["i"] == 1 and task(store)["done"] == [0]
    await arrived(store, "toy_box2")
    res = await arrived(store, "toy_box3")
    assert says(res) == ["3번 바구니 확인! 순찰 끝!"]


# ---------------------------------------------------------------- 실패
async def test_failed_middle_stop_skips_to_next(store):
    await say(store, PATROL)
    await arrived(store, "toy_box1")
    res = await failed(store, "toy_box2")
    assert says(res) == ["2번 바구니에는 못 갔어. 다음으로 갈게."] and acts(res) == [("goto", "toy_box3")]
    assert task(store)["i"] == 2 and task(store)["failed"] == [1]
    res = await arrived(store, "toy_box3")
    assert says(res) == ["3번 바구니 확인! 순찰 끝!"] and task(store) is None


async def test_all_stops_failed_stays_put(store):
    await say(store, "1번부터 3번까지 돌고 와")                          # back 이어도 한 곳도 못 갔으면 돌아오지 않는다
    assert task(store)["back"] is True
    res = await failed(store, "toy_box1")
    assert says(res) == ["1번 바구니에는 못 갔어. 다음으로 갈게."] and acts(res) == [("goto", "toy_box2")]
    await failed(store, "toy_box2")
    res = await failed(store, "toy_box3", "unknown_location")
    assert says(res) == ["길이 막혔나 봐. 여기 있을게."] and acts(res) == [] and task(store) is None
    assert store.state["robot"]["moving_to"] is None


async def test_last_stop_failed_still_returns(store):
    await say(store, LOOP_BACK)
    await arrived(store, "living")
    res = await failed(store, "entrance")
    assert says(res) == ["입구에는 못 갔어. 순찰 끝! 이제 돌아갈게."] and acts(res) == [("goto_mark", "here")]
    res = await failed(store, "here", "no_position")
    assert says(res) == ["아까 그 자리를 기억 못 했어. 여기 있을게."] and task(store) is None


async def test_stale_reports_for_passed_stop_do_not_advance(store):
    await say(store, PATROL)
    await arrived(store, "toy_box1")                                      # 이제 toy_box2 로 가는 중
    res = await arrived(store, "toy_box1")                                # 같은 곳의 늦은 도착 보고
    assert says(res) == [] and acts(res) == []
    assert task(store)["i"] == 1 and store.state["robot"]["moving_to"] == "toy_box2"
    res = await failed(store, "toy_box1")                                 # 늦은 실패 보고도
    assert says(res) == [] and acts(res) == [] and store.state["robot"]["moving_to"] == "toy_box2"
    res = await arrived(store, "toy_box2")
    assert says(res) == ["2번 바구니 확인!"] and acts(res) == [("goto", "toy_box3")]


# ---------------------------------------------------------------- 취소
async def test_stop_mid_route_clears_task(store):
    await say(store, PATROL)
    await arrived(store, "toy_box1")
    res = await say(store, "멈춰", via="stop_button")                    # Temi 화면 멈춤 버튼 (이동 중엔 듣지 않으므로)
    assert acts(res) == [("stop", None)] and says(res) == ["멈췄어."] and task(store) is None
    res = await arrived(store, "toy_box2")                                # 멈추기 전 이동의 도착 보고
    assert "2번 바구니 확인!" not in says(res) and acts(res) == []


async def test_kitchen_door_mid_route_clears_task_and_leads_back_to_origin(store):
    await arrive(store)
    await arrived(store, "living")                                        # 거실에서 출발
    await say(store, "바구니 다 돌아봐")
    await arrived(store, "toy_box1")
    assert task(store)["origin"] == "living" and store.state["robot"]["moving_to"] == "toy_box2"
    res = await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    assert task(store) is None and acts(res, "goto") == [("goto", "kitchen_watch")]
    assert store.state["safety"]["danger"]["return_to"] == "living"      # 순찰 지점(1번 바구니)이 아니라 출발한 자리
    res = await arrived(store, "toy_box2")                                # 늦은 순찰 도착 보고 — 순찰을 잇지 않는다
    assert "2번 바구니 확인!" not in says(res) and acts(res, "goto") == []
    await arrived(store, "kitchen_watch")
    res = await close_kitchen(store)
    assert acts(res, "goto") == [("goto", "living")] and store.state["robot"]["lead"]["to"] == "living"
    assert any("거실로 가자" in s for s in says(res))
    res = await arrived(store, "living")
    assert store.state["robot"]["lead"] is None and task(store) is None
    assert any("여기서 하던 거 계속하자!" in s for s in says(res))
    assert not any("확인!" in s for s in says(res))


async def test_route_ignored_during_safety_overlay(store):
    await arrive(store)
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    res = await say(store, PATROL)
    assert acts(res) == [] and says(res) == [] and task(store) is None


async def test_impact_mid_route_clears_task(store, impact_limits_1124):
    await say(store, PATROL)
    await go(store, "impact", {"g": 1.2}, role="sim")
    assert task(store) is None
    res = await arrived(store, "toy_box1")
    assert "1번 바구니 확인!" not in says(res)


async def test_remote_connect_mid_route_halts_robot(store):
    await say(store, PATROL)
    res = await go(store, "remote_connect", {"on": True}, role="parent")
    assert task(store) is None and ("stop", None) in acts(res) and store.state["robot"]["moving_to"] is None


async def test_quest_start_takes_over_route_to_same_basket(store):
    await arrive(store)
    await say(store, "바구니 다 돌아봐")                                 # toy_box1 로 가는 중
    await go(store, "choose_quest", {"quest_id": "q_toy"})
    res = await go(store, "start_quest", {"quest_id": "q_toy"})          # 곰돌이 집도 toy_box1 → 안내가 이어받음
    assert task(store) is None and acts(res, "stop") == [] and store.state["robot"]["moving_to"] == "toy_box1"
    res = await arrived(store, "toy_box1")
    assert says(res) == ["여기가 곰돌이 집이야! 곰돌이를 넣어 줘."] and acts(res) == []


async def test_look_replaces_route(store):
    await say(store, PATROL)
    res = await say(store, "날 봐")
    assert acts(res) == [("look", None)] and task(store)["kind"] == "look"


# ---------------------------------------------------------------- 거절·대답 대기
async def test_route_refused_during_quest(store):
    await start_toy(store)
    for text in (PATROL, LOOP_BACK):
        res = await say(store, text)
        assert acts(res, "goto") == [] and acts(res, "mark_here") == [] and task(store) is None
        assert says(res) == ["지금은 장난감 구조대 하는 중이라 여기 있을게. 다 하고 같이 가자!"]
    assert quest(store, "q_toy")["status"] == "active"


async def test_route_refused_during_parent_remote(store):
    await arrive(store)
    await go(store, "remote_connect", {"on": True}, role="parent")
    res = await say(store, PATROL)
    assert acts(res) == [] and says(res) == ["지금은 엄마가 나를 움직이고 있어."] and task(store) is None


async def test_quiz_answer_is_graded_not_routed(store):
    await start_book(store)
    assert store.state["quiz"]["listening"]
    res = await say(store, "바구니 다 돌아봐")
    assert acts(res, "goto") == [] and task(store) is None and store.state["quiz"]["wrong_count"][0] == 1


async def test_supplies_listening_transcribes_route_phrase(store):
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    await go(store, "supplies_choose", {"how": "voice"})
    res = await say(store, PATROL)
    assert acts(res) == [] and task(store) is None and PATROL in store.state["supplies"]["transcript"]


# ---------------------------------------------------------------- 뺄 곳·한 곳만 남음
async def test_dropped_stop_leaves_one_place_becomes_go_and_back(store):
    res = await say(store, "거실 갔다가 주방 갔다가 와")
    assert acts(res) == [("mark_here", None), ("goto", "living")]
    assert says(res) == ["거실에 갔다가 금방 올게! 주방은 위험해서 안 가."]
    assert task(store)["kind"] == "go_and_back"


async def test_all_dropped_refuses(store):
    res = await say(store, "주방이랑 욕실 가")
    assert acts(res) == [] and task(store) is None and "위험" in says(res)[0]


# ---------------------------------------------------------------- LLM converse 결과
async def test_mock_converse_returns_route():
    llm = MockLLM()
    r = await llm.converse(PATROL, {})
    assert r["intent"] == "route" and r["stops"] == BOXES and r["back"] is False and r["speech"]
    r = await llm.converse(LOOP_BACK, {})
    assert r["intent"] == "route" and r["stops"] == ["living", "entrance"] and r["back"] is True
    r = await llm.converse("오늘 그림 그렸어", {"phase": "idle"})
    assert r["intent"] == "chat" and r["stops"] is None and r["back"] is False


async def llm_route(store, result, text=""):
    return await store.dispatch("llm", "llm_converse", {"result": dict({"intent": "route", "speech": "응"}, **result),
                                                       "ctx": {"text": text}})


async def test_llm_route_validates_stops(store):
    res = await llm_route(store, {"stops": ["toy_box1", "kitchen_watch", "toy_box3"], "back": False})
    assert acts(res) == [("goto", "toy_box1")]
    assert says(res) == ["응! 1번, 3번 바구니 순서대로 돌게! 주방 앞은 위험해서 빼고 갈게."]
    assert task(store)["stops"] == ["toy_box1", "toy_box3"]


async def test_llm_route_korean_names_duplicates_and_cap(store):
    res = await llm_route(store, {"stops": ["거실", "living", "입구"], "back": True}, text="거실이랑 입구 다녀와")
    assert acts(res) == [("mark_here", None), ("goto", "living")] and task(store)["stops"] == ["living", "entrance"]
    assert says(res) == ["응! 거실, 입구 순서대로 돌고 다시 올게!"]
    res = await llm_route(store, {"stops": ["living", "entrance", "child_room", "reading", "home_base", "toy_box1"], "back": False})
    assert task(store)["stops"] == ["living", "entrance", "child_room", "reading", "home_base"]
    assert says(res)[0].endswith("다섯 곳까지만 갈게.")


async def test_llm_route_without_stops_falls_back_to_rule(store):
    res = await llm_route(store, {"stops": None, "back": False}, text="바구니 다 돌아봐")
    assert acts(res) == [("goto", "toy_box1")] and task(store)["stops"] == BOXES
    res = await llm_route(store, {"stops": [], "back": False}, text="순찰 돌아")
    assert acts(res) == [] and says(res) == ["어디 어디 갈까? 거실·입구·아이 방이랑 1번, 2번, 3번 바구니에 갈 수 있어."]


async def test_llm_route_single_stop_becomes_go(store):
    res = await llm_route(store, {"stops": ["living"], "back": False})
    assert acts(res) == [("goto", "living")] and task(store)["kind"] == "go" and says(res) == ["응, 거실로 갈게!"]


async def test_llm_route_dropped_after_safety_started(store):
    await arrive(store)
    turn = store.state["dialog"]["turn"]
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    res = await store.dispatch("llm", "llm_converse", {"result": {"intent": "route", "stops": BOXES, "back": False, "speech": "응"},
                                                       "ctx": {"turn": turn}})
    assert acts(res) == [] and task(store) is None
    assert rules.is_safety_overlay(store.state["overlay"])
