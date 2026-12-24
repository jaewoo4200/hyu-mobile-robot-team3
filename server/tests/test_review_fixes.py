"""리뷰 findings 회귀 테스트: 안전 overlay 우선순위·유지, 내부 cmd 차단, 재확정 점수, mission_clear 뒤 남은 퀘스트, tick 방송 억제."""
import json

import pytest
from fastapi.testclient import TestClient

from app.llm import MockLLM
from app.main import Store, create_app
from tests.conftest import arrive, close_kitchen, events_of, go, make_store, quest, rfid, start_toy

PROGRESS = [
    ("choose_quest", {"quest_id": "q_book"}), ("start_quest", {"quest_id": "q_book"}), ("refuse", {}),
    ("refusal_reason", {"reason": "just_no"}), ("break_done", {}), ("continue_quest", {}), ("finish_partial", {}),
    ("give_up_toy", {"toy_id": "rabbit"}), ("request_hint", {}), ("present_book", {"title": "구름빵"}),
]


# ---------------- finding 1: 안전 overlay가 일반 cmd로 해제되지 않는다 ----------------
async def test_danger_door_blocks_progress_cmds_and_keeps_overlay(store):
    await start_toy(store)
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    assert store.state["overlay"] == "danger_door"
    for name, payload in PROGRESS:
        with pytest.raises(ValueError):
            await go(store, name, payload)
        assert store.state["overlay"] == "danger_door", name
    assert store.state["phase"] == "quest_running" and store.state["call"]["status"] == "ringing"
    # 문이 닫히면 복귀 + 자동 통화 종료
    await close_kitchen(store)
    assert store.state["overlay"] is None and store.state["call"]["status"] == "ended"


async def test_rfid_during_danger_door_does_not_finish_quest(store):
    await start_toy(store)
    await rfid(store, "bear")
    await rfid(store, "dino")
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    await rfid(store, "rabbit")  # 물리적 사실은 기록되지만 관찰(퀘스트 진행)은 멈춰 있다
    assert store.state["toy_rescue"]["rescued"] == 3
    assert quest(store, "q_toy")["status"] == "active" and store.state["overlay"] == "danger_door"
    await close_kitchen(store)
    assert quest(store, "q_toy")["status"] == "done"  # 해제되면 멈췄던 관찰이 이어져 완료


async def test_emergency_survives_refusal_and_impact_response(store, impact_limits_1124):
    await arrive(store)
    await go(store, "child_say", {"text": "살려주세요"})
    await go(store, "child_say", {"text": "살려주세요"})
    assert store.state["overlay"] == "emergency"
    with pytest.raises(ValueError):
        await go(store, "refusal_reason", {"reason": "just_no"})
    with pytest.raises(ValueError):
        await go(store, "start_quest", {"quest_id": "q_toy"})
    await go(store, "impact", {"g": 1.2}, role="sim")  # 낮은 우선순위 → emergency 유지
    assert store.state["overlay"] == "emergency"
    await go(store, "impact_response", {"choice": "no"})
    assert store.state["overlay"] == "emergency" and store.state["safety"]["emergency"]["active"]
    await go(store, "end_emergency", role="caller")
    assert store.state["overlay"] is None


async def test_break_timeout_does_not_clear_danger_door(store, clock):
    await arrive(store)
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "tired"})
    assert store.state["phase"] == "break" and store.state["overlay"] == "refusal"
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    assert store.state["overlay"] == "danger_door"
    clock.advance(minutes=5, seconds=1)
    await go(store, "tick", {}, role="system")
    assert store.state["overlay"] == "danger_door" and store.state["phase"] == "quest_select"
    await close_kitchen(store)
    assert store.state["overlay"] is None


async def test_overlay_priority_door_then_emergency_then_door_close(store):
    await start_toy(store)
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    await go(store, "child_say", {"text": "살려주세요"})
    await go(store, "child_say", {"text": "살려주세요"})
    assert store.state["overlay"] == "emergency"
    await close_kitchen(store)
    assert store.state["overlay"] == "emergency"  # 더 높은 우선순위 유지
    await go(store, "end_emergency", role="caller")
    assert store.state["overlay"] is None
    # 반대 순서: 긴급 중 문 열림 → 긴급 종료 뒤 danger_door 복원
    await go(store, "child_say", {"text": "살려주세요"})
    await go(store, "child_say", {"text": "살려주세요"})
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    assert store.state["overlay"] == "emergency"
    await go(store, "end_emergency", role="caller")
    assert store.state["overlay"] == "danger_door"
    await close_kitchen(store)
    assert store.state["overlay"] is None


async def test_safety_mode_restored_after_door_closes(store, impact_limits_1124):
    await start_toy(store)
    await go(store, "impact", {"g": 3.0}, role="sim")
    assert store.state["overlay"] == "safety_hold" and store.state["safety"]["safety_mode"]
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    assert store.state["overlay"] == "danger_door"
    await close_kitchen(store)
    assert store.state["overlay"] == "safety_hold"  # 안전 모드가 남아 있으면 복원


# ---------------- finding 2: 내부 cmd(llm_*/tick)·내부 role 외부 노출 차단 ----------------
async def test_llm_cmds_rejected_for_external_roles(store):
    await arrive(store)
    for role in ("temi", "parent", "sim", "caller"):
        with pytest.raises(ValueError):
            await go(store, "llm_grade_answer", {"result": {"correct": True}, "ctx": {"idx": 0}}, role=role)
        with pytest.raises(ValueError):
            await go(store, "tick", {}, role=role)
    with pytest.raises(ValueError):
        await go(store, "reset", {"scenario": "normal"}, role="temi")
    assert store.state["llm"]["provider"] != "hacked"


def test_rest_and_ws_reject_internal_cmds_and_roles(clock):
    store = Store(llm=MockLLM(), clock=clock, scenario="normal")
    client = TestClient(create_app(store=store, with_tick=False))
    with client:
        bad = [
            {"role": "temi", "name": "llm_grade_answer", "payload": {"result": {"correct": True}, "ctx": {"idx": 0}, "meta": {"provider": "hacked"}}},
            {"role": "llm", "name": "llm_generate_quiz", "payload": {"result": {"questions": []}}},
            {"role": "system", "name": "tick", "payload": {}},
            {"role": "temi", "name": "tick", "payload": {}},
            {"role": "temi", "name": "reset", "payload": {"scenario": "normal"}},
        ]
        for b in bad:
            assert client.post("/api/cmd", json=b).status_code == 400, b
        assert client.get("/api/state").json()["llm"]["provider"] == "mock"
        assert client.post("/api/cmd", json={"role": "sim", "name": "reset", "payload": {"scenario": "occlusion"}}).status_code == 200
        with client.websocket_connect("/ws?role=temi") as ws:
            json.loads(ws.receive_text())
            ws.send_text(json.dumps({"type": "cmd", "role": "llm", "name": "llm_plan_order", "payload": {"result": {}}}))
            m = json.loads(ws.receive_text())
            assert m["type"] == "ack" and m["ok"] is False
            ws.send_text(json.dumps({"type": "cmd", "name": "llm_plan_order", "payload": {"result": {}}}))
            m = json.loads(ws.receive_text())
            assert m["type"] == "ack" and m["ok"] is False


# ---------------- finding 3: partial → parent_override done 시 점수가 두 번 더해지지 않는다 ----------------
async def test_override_done_after_partial_does_not_double_count(clock):
    store = make_store(clock, "missing_toy")
    await start_toy(store)
    for t in ("bear", "dino"):
        await rfid(store, t)
    await go(store, "give_up_toy", {"toy_id": "rabbit"})                    # 1단계: 같이 찾기
    await go(store, "give_up_toy", {"toy_id": "rabbit", "confirm": True})   # 2단계: 남은 게 없으니 부분 완료
    q = quest(store, "q_toy")
    assert q["status"] == "partial" and q["points_earned"] == 20 and store.state["score"]["confirmed"] == 20
    await go(store, "parent_override", {"quest_id": "q_toy", "status": "done"}, role="parent")
    q = quest(store, "q_toy")
    assert q["status"] == "done"
    assert store.state["score"]["confirmed"] == q["points_earned"] == 30  # 20 + self_start 5 + before_deadline 5
    assert sum(b["points"] for b in store.state["score"]["bonus_log"]) == 10
    # 다시 done을 보내도 변화 없음
    await go(store, "parent_override", {"quest_id": "q_toy", "status": "done"}, role="parent")
    assert store.state["score"]["confirmed"] == 30


async def test_override_hold_after_done_withdraws_points_then_done_again(store):
    await start_toy(store)
    for t in ("bear", "dino", "rabbit"):
        await rfid(store, t)
    assert quest(store, "q_toy")["status"] == "done" and store.state["score"]["confirmed"] == 40
    await go(store, "parent_override", {"quest_id": "q_toy", "status": "hold"}, role="parent")
    assert quest(store, "q_toy")["status"] == "hold" and store.state["score"]["confirmed"] == 0
    assert not store.state["score"]["bonus_log"]
    await go(store, "parent_override", {"quest_id": "q_toy", "status": "done"}, role="parent")
    assert store.state["score"]["confirmed"] == quest(store, "q_toy")["points_earned"]


# ---------------- finding 4: mission_clear 뒤 남은 퀘스트 진행, 승인 중복 처리 거부 ----------------
async def test_mission_clear_with_pending_quest_can_continue(store):
    await go(store, "set_reward", {"goal": 40}, role="parent")
    await start_toy(store)
    for t in ("bear", "dino", "rabbit"):
        await rfid(store, t)
    st = store.state
    assert st["phase"] == "mission_clear" and quest(store, "q_book")["status"] == "pending"
    ap = st["parent"]["approvals"][0]
    assert ap["type"] == "reward"
    res = await go(store, "approve", {"approval_id": ap["id"], "decision": "approved"}, role="parent")
    assert events_of(res, "reward_granted")
    assert store.state["phase"] == "quest_select"  # 남은 퀘스트가 있으면 계속
    with pytest.raises(ValueError):  # 같은 승인에 다시 approved → 거부(중복 reward_granted 방지)
        await go(store, "approve", {"approval_id": ap["id"], "decision": "approved"}, role="parent")
    await go(store, "choose_quest", {"quest_id": "q_book"})
    await go(store, "start_quest", {"quest_id": "q_book"})
    assert store.state["phase"] == "quest_running" and store.state["active_quest_id"] == "q_book"
    await go(store, "present_book", {"title": "구름빵"}, role="sim")
    for ans in ("하늘로 둥실", "구름", "아빠"):
        await go(store, "child_say", {"text": ans})
    assert quest(store, "q_book")["status"] == "done"
    assert store.state["phase"] == "done"
    assert sum(1 for a in store.state["parent"]["approvals"] if a["type"] == "reward") == 1  # 보상 요청은 한 번만


async def test_mission_clear_allows_start_without_approval(store):
    await go(store, "set_reward", {"goal": 40}, role="parent")
    await start_toy(store)
    for t in ("bear", "dino", "rabbit"):
        await rfid(store, t)
    assert store.state["phase"] == "mission_clear"
    await go(store, "choose_quest", {"quest_id": "q_book"})
    await go(store, "start_quest", {"quest_id": "q_book"})
    assert store.state["phase"] == "quest_running"


# ---------------- finding 5: 아무 일 없는 tick은 state를 방송하지 않는다 ----------------
def test_tick_without_change_does_not_broadcast(clock):
    store = Store(llm=MockLLM(), clock=clock, scenario="normal")
    client = TestClient(create_app(store=store, with_tick=False))
    with client:
        with client.websocket_connect("/ws?role=parent") as ws:
            json.loads(ws.receive_text())
            async def ticks(n):
                for _ in range(n):
                    clock.advance(seconds=1)
                    await store.dispatch("system", "tick", {}, wait_llm=False)

            client.portal.call(ticks, 5)  # TestClient의 이벤트 루프에서 실행
            # 5초 지나도 분(16:00)은 그대로 → 아무 메시지도 없어야 한다
            ws.send_text(json.dumps({"type": "ping"}))
            m = json.loads(ws.receive_text())
            assert m["type"] == "pong"
            # 분이 바뀌면 가벼운 clock 메시지 1건
            client.portal.call(ticks, 60)
            m = json.loads(ws.receive_text())
            assert m["type"] == "clock" and m["now"] == "16:01"
            ws.send_text(json.dumps({"type": "ping"}))
            assert json.loads(ws.receive_text())["type"] == "pong"
