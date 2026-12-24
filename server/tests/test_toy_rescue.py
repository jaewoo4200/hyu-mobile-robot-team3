"""장난감 구조대: 정상 / 잘못된 박스 / 다시 꺼냄 / 가림→측면→완료 / 바닥 장난감→부분완료."""
from tests.conftest import events_of, go, make_store, quest, rfid, start_toy, toy


async def test_normal_rescue_to_done(store):
    await start_toy(store)
    st = store.state
    assert st["phase"] == "quest_running" and st["active_quest_id"] == "q_toy"
    assert st["toy_rescue"]["timer_ends_at"] is not None

    res = await rfid(store, "bear")
    assert toy(store, "bear")["status"] == "rescued"
    assert events_of(res, "effect")[0]["name"] == "rescue"
    assert store.state["score"]["today"] == 10  # 잠정 점수
    assert store.state["score"]["confirmed"] == 0

    await rfid(store, "dino")
    res = await rfid(store, "rabbit")
    # 3마리 → 관찰(정면) ok → done
    q = quest(store, "q_toy")
    assert q["status"] == "done"
    assert store.state["toy_rescue"]["observation"]["result"] == "ok"
    # 30 + 스스로 시작 5 + 마감 전(16:00 < 17:00) 5
    assert q["points_earned"] == 40
    assert store.state["score"]["confirmed"] == 40
    assert store.state["phase"] == "quest_select"  # 남은 퀘스트가 있음
    assert store.state["robot"]["camera_on"] is False


async def test_wrong_box_gives_no_points(store):
    await start_toy(store)
    res = await rfid(store, "bear", reader="box2")
    assert toy(store, "bear")["status"] == "wrong_box"
    assert store.state["score"]["today"] == 0
    assert "1번 상자" in store.state["dialog"]["temi_says"]
    assert store.state["toy_rescue"]["wrong_box_last"]["toy_id"] == "bear"
    # 꺼내서 제 집에 넣으면 구조
    await rfid(store, "bear", present=False, reader="box2")
    assert toy(store, "bear")["status"] == "waiting"
    await rfid(store, "bear")
    assert toy(store, "bear")["status"] == "rescued"
    assert store.state["score"]["today"] == 10


async def test_remove_toy_reverts_provisional_points_without_penalty(store):
    await start_toy(store)
    await rfid(store, "bear")
    await rfid(store, "dino")
    assert store.state["score"]["today"] == 20
    res = await rfid(store, "dino", present=False)
    assert toy(store, "dino")["status"] == "waiting"
    assert store.state["score"]["today"] == 10  # 감점이 아니라 미확정으로 복귀
    assert "다시 나왔네" in store.state["dialog"]["temi_says"]
    assert store.state["score"]["confirmed"] == 0


async def test_unknown_tag_is_logged_and_ignored(store):
    await start_toy(store)
    await go(store, "rfid", {"reader_id": "box1", "tag_uid": "DEADBEEF", "present": True}, role="sim")
    assert all(t["status"] == "waiting" for t in store.state["toys"])
    assert any(l["kind"] == "rfid_unknown" for l in store.state["log"])


async def test_occlusion_front_then_side_ok(clock):
    store = make_store(clock, "occlusion")
    await start_toy(store)
    await rfid(store, "bear")
    await rfid(store, "dino")
    res = await rfid(store, "rabbit")
    st = store.state
    # 정면 가림 → 측면 관찰점으로 이동 요청, 아직 done 아님
    assert quest(store, "q_toy")["status"] == "active"
    assert any(r["action"] == "goto" and r["location"] == "toy_box_side" for r in res.robot_actions)
    assert st["robot"]["moving_to"] == "toy_box_side"
    assert st["toy_rescue"]["observation"] == {"step": "side", "result": None, "floor_toy_ids": []}
    # 도착 → 측면 관찰 ok → done
    await go(store, "robot_arrived", {"location": "toy_box_side"})
    assert quest(store, "q_toy")["status"] == "done"
    assert store.state["toy_rescue"]["observation"]["result"] == "ok"
    assert store.state["robot"]["location"] == "toy_box_side"


async def test_occlusion_both_sides_partial_with_parent_notice(clock):
    store = make_store(clock, "occlusion")
    await start_toy(store)
    await go(store, "camera_flags", {"occluded_side": True}, role="sim")
    for t in ("bear", "dino", "rabbit"):
        await rfid(store, t)
    await go(store, "robot_arrived", {"location": "toy_box_side"})
    q = quest(store, "q_toy")
    assert q["status"] == "partial"
    assert q["partial_reason"] == "측면에서도 확인하지 못함"
    assert q["points_earned"] == 30  # 부분 완료는 확인된 만큼만, 보너스 없음
    assert store.state["parent"]["notifications"][0]["level"] == "warning"


async def test_floor_toy_then_give_up_partial(clock):
    store = make_store(clock, "missing_toy")
    await start_toy(store)
    await rfid(store, "bear")
    await rfid(store, "dino")
    # 토끼 태그는 올라왔지만 관찰 결과 바닥에 있음(시나리오 플래그)
    await go(store, "camera_flags", {"floor_toy_ids": ["rabbit"]}, role="sim")
    res = await rfid(store, "rabbit")
    assert quest(store, "q_toy")["status"] == "active"
    assert toy(store, "rabbit")["status"] == "on_floor"
    assert store.state["toy_rescue"]["observation"]["result"] == "floor_toys"
    assert store.state["score"]["today"] == 20  # 토끼 점수 보류
    assert "토끼" in store.state["dialog"]["temi_says"]
    # "못 찾겠어" 1번째 → 같이 찾기 안내 (SPEC 11.5), 아직 진행 중
    res = await go(store, "child_say", {"text": "토끼 못 찾겠어"})
    assert quest(store, "q_toy")["status"] == "active"
    assert store.state["toy_rescue"]["help"]["toy_id"] == "rabbit"
    assert "같이 찾아보자" in store.state["dialog"]["temi_says"]
    # 2번째 → 남은 장난감이 없으니 부분 완료 + 부모 알림(warning)
    res = await go(store, "child_say", {"text": "그래도 못 찾겠어"})
    q = quest(store, "q_toy")
    assert q["status"] == "partial"
    assert "토끼" in q["partial_reason"]
    assert q["points_earned"] == 20
    assert toy(store, "rabbit")["status"] == "missing"
    assert events_of(res, "notify")[0]["level"] == "warning"


async def test_floor_toy_then_put_back_completes(clock):
    store = make_store(clock, "missing_toy")
    await start_toy(store)
    await rfid(store, "bear")
    await rfid(store, "dino")
    await rfid(store, "rabbit")  # 관찰: 바닥 → on_floor (floor 플래그는 구조 시 제거되므로 다시 올리면 ok)
    assert toy(store, "rabbit")["status"] == "on_floor"
    await rfid(store, "rabbit", present=False)
    await rfid(store, "rabbit")
    assert quest(store, "q_toy")["status"] == "done"


async def test_timer_expiry_asks_and_partial(store, clock):
    await start_toy(store)
    await rfid(store, "bear")
    clock.advance(minutes=6)
    await go(store, "tick", {}, role="system")
    assert store.state["toy_rescue"]["timeout_asked"] is True
    assert "시간이 다 됐어" in store.state["dialog"]["temi_says"]
    await go(store, "finish_partial")
    assert quest(store, "q_toy")["status"] == "partial"
    assert quest(store, "q_toy")["points_earned"] == 10
