"""SPEC 11 바구니 안내 이동: 장난감 구조대에서 지금 넣을 장난감의 바구니 앞(toy_box1|2|3)으로 Temi가 직접 간다."""
from tests.conftest import arrive, close_kitchen, events_of, go, make_store, quest, rfid, start_toy, toy


def gotos(res):
    return [r["location"] for r in res.robot_actions if r["action"] == "goto"]


def says(res):
    return [e["text"] for e in events_of(res, "say")]


def guide(store):
    return store.state["toy_rescue"]["guide"]


async def _start(store):
    """start_toy 와 같지만 도착 보고 전에 멈춘다 (시작 응답을 돌려줌)."""
    await arrive(store)
    await go(store, "choose_quest", {"quest_id": "q_toy"})
    return await go(store, "start_quest", {"quest_id": "q_toy"})


async def test_seed_has_basket_locations_and_null_guide(store):
    from app.seed import LOCATIONS
    labels = {l["id"]: l["label"] for l in LOCATIONS}
    assert labels["toy_box1"] == "1번 바구니 앞" and labels["toy_box3"] == "3번 바구니 앞"
    assert "toy_box" in labels and "toy_box_side" in labels   # 정면·측면 관찰점은 그대로
    assert store.state["toy_rescue"]["guide"] is None


async def test_start_goes_to_first_toy_basket(store):
    res = await _start(store)
    assert gotos(res) == ["toy_box1"]                         # 정리 구역 정면(toy_box)이 아니라 곰돌이 집 앞
    assert guide(store) == {"toy_id": "bear", "box": "box1"}
    assert store.state["robot"]["moving_to"] == "toy_box1"
    text = store.state["dialog"]["temi_says"]
    assert "토끼 집은 3번 상자야." in text and "상자이야" not in text
    assert text.endswith("먼저 곰돌이 집으로 갈게!")
    assert len(says(res)) == 1


async def test_arrival_at_guide_basket_says_this_is_home(store):
    await _start(store)
    res = await go(store, "robot_arrived", {"location": "toy_box1"})
    assert store.state["robot"]["location"] == "toy_box1" and store.state["robot"]["moving_to"] is None
    assert says(res) == ["여기가 곰돌이 집이야! 곰돌이를 넣어 줘."]
    assert store.state["dialog"]["listening"] is True
    # 안내 바구니가 아닌 곳에 도착하면 말하지 않는다
    res = await go(store, "robot_arrived", {"location": "toy_box2"})
    assert says(res) == []


async def test_rescue_moves_to_next_basket_with_one_combined_speech(store):
    await start_toy(store)                                    # 곰돌이 집(toy_box1) 앞에 도착한 상태
    res = await rfid(store, "bear")
    assert gotos(res) == ["toy_box2"]
    assert guide(store) == {"toy_id": "dino", "box": "box2"}
    assert store.state["robot"]["moving_to"] == "toy_box2"
    s = says(res)
    assert len(s) == 1                                        # 칭찬 + 다음 안내를 한 번에 (TTS 끊김 방지)
    assert "곰돌이가 집에 왔어! +10점." in s[0] and s[0].endswith("다음은 공룡! 2번 상자로 갈게.")
    assert events_of(res, "effect")[0]["name"] == "rescue" and store.state["score"]["today"] == 10

    res = await go(store, "robot_arrived", {"location": "toy_box2"})
    assert says(res) == ["여기가 공룡 집이야! 공룡을 넣어 줘."]   # 받침 있는 이름: 공룡을
    res = await rfid(store, "dino")
    assert gotos(res) == ["toy_box3"] and says(res)[0].endswith("다음은 토끼! 3번 상자로 갈게.")


async def test_rescue_while_already_at_next_basket_says_without_moving(store):
    await start_toy(store)
    await go(store, "robot_arrived", {"location": "toy_box2"})  # 어떤 이유로 이미 공룡 집 앞
    res = await rfid(store, "bear")
    assert gotos(res) == []
    assert says(res)[0].endswith("다음은 공룡이야!")


async def test_wrong_box_goes_to_home_basket(store):
    await start_toy(store)                                    # 곰돌이 안내 중 (toy_box1 앞)
    res = await rfid(store, "dino", reader="box1")            # 공룡을 1번 상자에
    assert toy(store, "dino")["status"] == "wrong_box" and store.state["score"]["today"] == 0
    assert gotos(res) == ["toy_box2"]
    assert guide(store) == {"toy_id": "dino", "box": "box2"}
    assert says(res) == ["공룡 집은 2번 상자야. 내가 거기 가 있을게, 옮겨 줄래?"]
    # 잘못 넣은 상자에서 꺼냄 → 집으로 옮기는 중이니 안내 대상 유지, 이동 없음
    res = await rfid(store, "dino", present=False, reader="box1")
    assert gotos(res) == [] and guide(store)["toy_id"] == "dino"
    # 제 집에 넣으면 구조 → 남은 첫 장난감(곰돌이) 집으로
    res = await rfid(store, "dino")
    assert toy(store, "dino")["status"] == "rescued"
    assert gotos(res) == ["toy_box1"] and says(res)[0].endswith("다음은 곰돌이! 1번 상자로 갈게.")


async def test_wrong_box_while_robot_already_at_home_basket(store):
    await start_toy(store)                                    # toy_box1 앞
    res = await rfid(store, "bear", reader="box2")
    assert gotos(res) == []
    assert says(res) == ["곰돌이 집은 1번 상자야. 여기로 옮겨 줄래?"]


async def test_take_out_recomputes_guide_without_moving(store):
    await start_toy(store)
    await rfid(store, "bear")                                 # → toy_box2 로 감
    await go(store, "robot_arrived", {"location": "toy_box2"})
    res = await rfid(store, "bear", present=False)
    assert gotos(res) == [] and res.robot_actions == []       # 흔들림 방지: 이동 안 함
    assert guide(store) == {"toy_id": "dino", "box": "box2"}   # 지금 안내 중인(로봇이 서 있는) 공룡 유지 (SPEC 11.2)
    assert says(res) == ["곰돌이가 다시 나왔네?"]
    await rfid(store, "dino")
    res = await rfid(store, "dino", present=False)
    assert says(res) == ["공룡이 다시 나왔네?"]                # 받침 있는 이름: 공룡이 (예전 '공룡가')


async def test_kitchen_door_blocks_basket_moves_then_resumes(store):
    await start_toy(store)
    res = await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    assert gotos(res) == ["kitchen_watch"] and store.state["overlay"] == "danger_door"
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    # 안전 화면 중 구조 → 칭찬만, 바구니 이동 없음
    res = await rfid(store, "bear")
    assert toy(store, "bear")["status"] == "rescued"
    assert gotos(res) == [] and not any(l.startswith("toy_box") for l in gotos(res))
    assert guide(store)["toy_id"] == "dino"
    assert "다음은" not in store.state["dialog"]["temi_says"]
    # 문이 닫히면 남은 장난감 바구니로 다시, 안전 해제 말과 한 문장으로
    res = await close_kitchen(store)
    assert store.state["overlay"] is None and store.state["phase"] == "quest_running"
    assert gotos(res) == ["toy_box2"] and store.state["robot"]["moving_to"] == "toy_box2"
    s = says(res)
    assert len(s) == 1 and s[0].startswith("잘했어! 나와 줘서 고마워.") and s[0].endswith("다시 공룡 집으로 갈게.")   # SPEC 13.3


async def test_kitchen_door_without_rescue_returns_to_same_basket(store):
    await start_toy(store)
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    await go(store, "robot_arrived", {"location": "kitchen_watch"})
    res = await close_kitchen(store)
    assert gotos(res) == ["toy_box1"] and "다시 곰돌이 집으로 갈게." in store.state["dialog"]["temi_says"]


async def test_impact_resume_does_not_resend_when_already_there(store, impact_limits_1124):
    await start_toy(store)                                    # toy_box1 앞
    res = await go(store, "impact", {"g": 1.2}, role="sim")
    assert [r["action"] for r in res.robot_actions] == ["stop", "backoff"]
    res = await go(store, "impact_response", {"choice": "no"})
    assert store.state["overlay"] is None and gotos(res) == []


async def test_mini_one_question_first_then_continue_moves(store):
    await arrive(store)
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "just_no"})
    res = await go(store, "refusal_tiny", {"option": "one"})
    assert quest(store, "q_toy")["mini"]["kind"] == "one" and gotos(res) == ["toy_box1"]
    await go(store, "robot_arrived", {"location": "toy_box1"})
    res = await rfid(store, "bear")
    assert gotos(res) == []                                   # '딱 하나만' 질문이 먼저: 다음 바구니로 가지 않는다
    d = store.state["dialog"]
    assert "여기까지 할까, 더 할까?" in d["temi_says"] and "다음은" not in d["temi_says"]
    assert [c["cmd"] for c in d["choices"]] == ["finish_partial", "continue_quest"]
    assert store.state["robot"]["moving_to"] is None
    res = await go(store, "continue_quest")
    assert quest(store, "q_toy")["mini"] is None
    assert gotos(res) == ["toy_box2"] and guide(store)["toy_id"] == "dino"
    assert says(res) == ["좋아! 다음은 공룡이야. 2번 상자로 갈게."]


async def test_arrival_does_not_cover_pending_mini_question(store, clock):
    await arrive(store)
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "just_no"})
    await go(store, "refusal_tiny", {"option": "five_min"})  # → toy_box1 로 가는 중
    clock.advance(seconds=5 * 60 + 1)
    await go(store, "tick", {}, role="system")
    assert "5분 됐어" in store.state["dialog"]["temi_says"]
    res = await go(store, "robot_arrived", {"location": "toy_box1"})
    assert says(res) == [] and "5분 됐어" in store.state["dialog"]["temi_says"]
    assert [c["cmd"] for c in store.state["dialog"]["choices"]] == ["finish_partial", "continue_quest"]


async def test_all_rescued_observes_in_place_and_clears_guide(store):
    await start_toy(store)
    await rfid(store, "bear")
    await go(store, "robot_arrived", {"location": "toy_box2"})
    await rfid(store, "dino")
    await go(store, "robot_arrived", {"location": "toy_box3"})
    res = await rfid(store, "rabbit")
    assert gotos(res) == []                                   # 정면 관찰은 그 자리에서 바로
    assert store.state["toy_rescue"]["observation"] == {"step": "front", "result": "ok", "floor_toy_ids": []}
    assert quest(store, "q_toy")["status"] == "done" and guide(store) is None


async def test_occlusion_still_goes_to_side_point(clock):
    store = make_store(clock, "occlusion")
    await start_toy(store)
    await rfid(store, "bear")
    await rfid(store, "dino")
    res = await rfid(store, "rabbit")
    assert gotos(res) == ["toy_box_side"] and guide(store) is None
    await go(store, "robot_arrived", {"location": "toy_box_side"})
    assert quest(store, "q_toy")["status"] == "done"


async def test_floor_toy_after_side_view_guides_to_its_basket(clock):
    store = make_store(clock, "occlusion")
    await start_toy(store)
    await go(store, "camera_flags", {"floor_toy_ids": ["rabbit"]}, role="sim")
    for t in ("bear", "dino", "rabbit"):
        await rfid(store, t)
    res = await go(store, "robot_arrived", {"location": "toy_box_side"})   # 측면에서 보니 토끼가 바닥에
    assert toy(store, "rabbit")["status"] == "on_floor"
    assert gotos(res) == ["toy_box3"] and guide(store) == {"toy_id": "rabbit", "box": "box3"}
    res = await go(store, "robot_arrived", {"location": "toy_box3"})
    assert says(res) == ["여기가 토끼 집이야! 토끼를 넣어 줘."]
    assert [c["cmd"] for c in store.state["dialog"]["choices"]] == ["give_up_toy"]   # '못 찾겠어' 유지


async def test_robot_failed_basket_quest_continues(store):
    await start_toy(store)
    await rfid(store, "bear")                                 # → toy_box2
    res = await go(store, "robot_failed", {"location": "toy_box2", "reason": "abort"})
    st = store.state
    assert st["robot"]["moving_to"] is None and st["robot"]["location"] == "toy_box1"
    assert quest(store, "q_toy")["status"] == "active" and st["phase"] == "quest_running"
    assert res.robot_actions == [] and says(res) == []
    assert any(l["kind"] == "robot" and "toy_box2" in l["text"] for l in st["log"])
    # RFID로 계속 진행된다
    res = await rfid(store, "dino")
    assert toy(store, "dino")["status"] == "rescued" and gotos(res) == ["toy_box3"]


async def test_dont_know_guides_to_basket_when_not_there(store):
    await start_toy(store)
    await rfid(store, "bear")
    await go(store, "robot_failed", {"location": "toy_box2", "reason": "abort"})   # 아직 toy_box1 앞
    await go(store, "refuse")
    res = await go(store, "refusal_reason", {"reason": "dont_know"})
    assert gotos(res) == ["toy_box2"]                          # toy_box 대신 안내 바구니
    assert "공룡부터" in store.state["dialog"]["temi_says"]


async def test_guide_cleared_when_quest_ends_or_held(store, clock):
    await start_toy(store)
    await rfid(store, "bear")
    await go(store, "finish_partial")
    assert quest(store, "q_toy")["status"] == "partial" and guide(store) is None
    # 부모가 진행 중 퀘스트를 보류 → 안내 대상 없음
    store2 = make_store(clock)
    await start_toy(store2)
    await go(store2, "parent_override", {"quest_id": "q_toy", "status": "hold"}, role="parent")
    assert store2.state["active_quest_id"] is None and store2.state["toy_rescue"]["guide"] is None


async def test_kitchen_door_closed_before_robot_reached_watch_point(store):
    """주방문 관찰 위치에 도착하기 전에 문이 닫혀도 로봇은 이미 바구니 앞을 떠났다 → 다시 보낸다."""
    await start_toy(store)                                    # toy_box1 앞 (location=toy_box1)
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    res = await close_kitchen(store)
    assert gotos(res) == ["toy_box1"] and store.state["robot"]["moving_to"] == "toy_box1"
