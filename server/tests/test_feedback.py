"""SPEC 10절 (2026-11-03 팀 피드백 반영): 기분 6개, 내일 준비물, 거절 분기, 통화 순서, 제안 대기, 연령대, 표지 자동 인식."""
import base64
import io

from fastapi.testclient import TestClient
from PIL import Image

from app.main import create_app
from tests.conftest import arrive, close_kitchen, events_of, go, make_store, quest, rfid, start_book, start_toy

SAY = "선생님이 내일 크레파스랑 물감 가져오래. 그리고 내일은 체육복 입고 오래."


def _items(store):
    return {i["name"]: i for i in store.state["supplies"]["items"]}


async def _supplies_check(store):
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    assert store.state["phase"] == "supplies" and store.state["supplies"]["step"] == "ask"
    await go(store, "supplies_choose", {"how": "voice"})
    assert store.state["supplies"]["step"] == "listen" and store.state["dialog"]["listening"] is True
    await go(store, "child_say", {"text": SAY})
    assert store.state["supplies"]["transcript"] == SAY
    await go(store, "supplies_done_talking")
    assert store.state["supplies"]["step"] == "check"
    return store.state


# ---------------------------------------------------------------- 기분 6개
async def test_six_moods_and_parent_notice(store):
    await go(store, "child_detected")
    assert [c["id"] for c in store.state["dialog"]["choices"]] == ["good", "soso", "tired", "hungry", "upset", "annoyed"]
    await go(store, "set_mood", {"mood": "upset"})
    assert store.state["mood"] == "upset" and store.state["phase"] == "supplies"
    n = store.state["parent"]["notifications"][0]
    assert n["level"] == "warning" and "속상" in n["body"]


async def test_annoyed_suggests_shortest_first(store):
    await arrive(store, mood="annoyed")
    sug = store.state["refusal"]["pending_suggestion"]
    assert sug and sug["order"][0] == "q_toy"          # est_min 5 < 10


# ---------------------------------------------------------------- 내일 준비물
async def test_supplies_voice_flow_pack_quest_and_parent(store):
    await _supplies_check(store)
    items = _items(store)
    assert items["크레파스"]["kind"] == "supply" and items["물감"]["kind"] == "supply"
    assert items["체육복 입고 오기"]["kind"] == "notice"
    try:
        await go(store, "supplies_next")
        raise AssertionError("미응답 준비물이 있으면 다음으로 못 간다")
    except ValueError:
        pass
    await go(store, "supply_answer", {"item_id": items["크레파스"]["id"], "have": True})
    pack = quest(store, _items(store)["크레파스"]["quest_id"])
    assert pack["type"] == "pack" and pack["points"] == 10 and pack["added_by"] == "child" and pack["status"] == "pending"
    # 말로 대답: 남은 준비물(물감)에 "없어"
    await go(store, "child_say", {"text": "물감은 없어"})
    assert _items(store)["물감"]["status"] == "need"
    await go(store, "supplies_next")
    st = store.state
    assert st["phase"] == "quest_select" and st["supplies"]["step"] == "done"
    n = st["parent"]["notifications"][0]
    assert n.get("link") == "supplies" and "물감" in n["title"] and "체육복" in n["body"]
    # 부모: 사 왔어요 → 챙기기 퀘스트 / 공지 확인
    await go(store, "supply_parent", {"item_id": _items(store)["물감"]["id"], "action": "bought"}, role="parent")
    m = _items(store)["물감"]
    assert m["parent_status"] == "bought" and quest(store, m["quest_id"])["added_by"] == "parent"
    await go(store, "supply_parent", {"item_id": _items(store)["체육복 입고 오기"]["id"], "action": "ack"}, role="parent")
    assert _items(store)["체육복 입고 오기"]["acked"] is True
    # 챙기기 퀘스트 진행 → 자기 보고로 완료 +10
    before = store.state["score"]["today"]
    await go(store, "choose_quest", {"quest_id": pack["id"]})
    await go(store, "start_quest", {"quest_id": pack["id"]})
    assert store.state["phase"] == "quest_running"
    await go(store, "child_say", {"text": "넣었어"})
    p = quest(store, pack["id"])
    assert p["status"] == "done" and p["self_report"] is True and p["points_earned"] >= 10
    assert store.state["score"]["today"] >= before + 10


async def test_supplies_change_answer_and_skip(store):
    await _supplies_check(store)
    cid = _items(store)["크레파스"]["id"]
    await go(store, "supply_answer", {"item_id": cid, "have": True})
    qid = _items(store)["크레파스"]["quest_id"]
    await go(store, "supply_answer", {"item_id": cid, "have": None})          # 바꾸기
    assert _items(store)["크레파스"]["status"] == "unknown" and quest_or_none(store, qid) is None


async def test_supplies_skip_by_voice(clock):
    store = make_store(clock)
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    await go(store, "child_say", {"text": "내일은 없어"})
    assert store.state["phase"] == "quest_select" and store.state["supplies"]["step"] == "skipped"


async def test_supplies_text_from_sim_and_empty_extraction(store):
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    await go(store, "supplies_text", {"text": "몰라"}, role="sim")
    assert store.state["supplies"]["step"] == "ask" and not store.state["supplies"]["items"]   # 못 알아들으면 처음 화면으로
    await go(store, "supplies_text", {"text": "내일 소풍 있대. 도시락 챙겨 오래"}, role="sim")
    names = list(_items(store))
    assert "도시락" in names and "소풍 있음" in names


def quest_or_none(store, qid):
    return next((q for q in store.state["quests"] if q["id"] == qid), None)


# ---------------------------------------------------------------- 거절 분기
async def test_just_no_tiny_one_then_stop(store):
    await arrive(store)
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "just_no"})
    r = store.state["refusal"]
    assert r["mode"] == "tiny" and [o["id"] for o in r["tiny"]["options"]] == ["one", "five_min", "later"]
    assert r["tiny"]["quest_id"] == "q_toy" and r["tiny"]["options"][0]["label"] == "딱 1마리만"
    await go(store, "refusal_tiny", {"option": "one"})
    q = quest(store, "q_toy")
    assert store.state["overlay"] is None and q["status"] == "active" and q["mini"]["kind"] == "one"
    await go(store, "robot_arrived", {"location": "toy_box1"})
    await rfid(store, "bear")
    d = store.state["dialog"]
    assert "여기까지" in d["temi_says"] and [c["cmd"] for c in d["choices"]] == ["finish_partial", "continue_quest"]
    await go(store, "child_say", {"text": "여기까지"})
    q = quest(store, "q_toy")
    assert q["status"] == "partial" and q["points_earned"] == 10 and q["mini"] is None


async def test_just_no_tiny_more_clears_mini(store):
    await arrive(store)
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "just_no"})
    await go(store, "child_say", {"text": "하나만 할게"})
    await rfid(store, "bear")
    await go(store, "child_say", {"text": "더 할래"})
    assert quest(store, "q_toy")["mini"] is None and quest(store, "q_toy")["status"] == "active"


async def test_just_no_later_waits_ten_minutes(store, clock):
    await arrive(store)
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "just_no"})
    await go(store, "refusal_tiny", {"option": "later"})
    assert store.state["phase"] == "break" and store.state["refusal"]["break_kind"] == "later"
    clock.advance(seconds=9 * 60)
    await go(store, "tick", {}, role="system")
    assert store.state["phase"] == "break"
    clock.advance(seconds=61)
    await go(store, "tick", {}, role="system")
    # 고르기 화면으로 돌아오면 퀘스트를 이름으로 제안한다 — "응"이면 시작 (SPEC 16.2)
    assert store.state["phase"] == "quest_select"
    assert store.state["dialog"]["temi_says"] == "이제 다시 해 볼 시간이야! 아주 조금만 해도 괜찮아. 장난감 구조대부터 해볼까?"
    assert store.state["dialog"]["pending_offer"]["quest_id"] == "q_toy"


async def test_five_min_quiz_asks_after_timer(store, clock):
    await arrive(store)
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "just_no"})
    # 독서를 먼저 고르게 순서를 바꾼 뒤 다시 거절
    tiny_q = store.state["refusal"]["tiny"]["quest_id"]
    await go(store, "refusal_tiny", {"option": "five_min"})
    q = quest(store, tiny_q)
    assert q["mini"]["kind"] == "five_min"
    await go(store, "robot_arrived", {"location": "toy_box1"})
    clock.advance(seconds=5 * 60 + 1)
    await go(store, "tick", {}, role="system")
    assert "5분 됐어" in store.state["dialog"]["temi_says"]


# ---------------------------------------------------------------- 통화 순서·메시지 녹화
async def test_call_chain_then_recorded_message(store, clock):
    await arrive(store)
    await go(store, "call_parent")
    await go(store, "call_answer", {"accept": False}, role="parent")
    clock.advance(seconds=31)
    await go(store, "tick", {}, role="system")                 # 아빠 부재중
    cl = store.state["call"]
    assert cl["status"] == "message" and [x["result"] for x in cl["chain_log"]] == ["declined", "missed"]
    await go(store, "message_record", {"action": "start"})
    await go(store, "child_say", {"text": "엄마 나 퀴즈 다 맞혔어"})
    await go(store, "message_record", {"action": "reset"})      # 다시 찍기 → 비움
    assert store.state["call"]["recording"]["text"] == ""
    await go(store, "child_say", {"text": "아빠 빨리 와"})
    clock.advance(seconds=4)
    await go(store, "message_record", {"action": "send"})
    st = store.state
    m = st["parent"]["messages"][0]
    assert m["text"] == "아빠 빨리 와" and m["video"] is True and m["duration_sec"] == 4
    assert st["call"]["status"] == "ended" and st["overlay"] is None and st["call"]["recording"] is None


async def test_recording_auto_sends_after_30s(store, clock):
    await arrive(store)
    await go(store, "call_parent")
    await go(store, "call_answer", {"accept": False}, role="parent")
    await go(store, "call_answer", {"accept": False}, role="parent")
    await go(store, "message_record", {"action": "start"})
    clock.advance(seconds=31)
    await go(store, "tick", {}, role="system")
    assert store.state["parent"]["messages"][0]["duration_sec"] == 30


async def test_safety_word_still_works_while_recording(store):
    await arrive(store)
    await go(store, "person_detected", {"present": True}, role="sim")
    await go(store, "call_parent")
    await go(store, "call_answer", {"accept": False}, role="parent")
    await go(store, "call_answer", {"accept": False}, role="parent")
    await go(store, "message_record", {"action": "start"})
    await go(store, "child_say", {"text": "살려주세요"})
    assert store.state["safety"]["safety_word_hits"] and "살려" not in store.state["call"]["recording"]["text"]


# ---------------------------------------------------------------- 제안 대기 (전화할까?)
async def test_offer_call_from_child_speech(store):
    await start_toy(store)
    await go(store, "child_say", {"text": "엄마가 이거 다른 데 두라고 했는데"})
    off = store.state["dialog"]["pending_offer"]
    assert off and off["kind"] == "call" and "전화" in store.state["dialog"]["temi_says"]
    await go(store, "child_say", {"text": "응"})
    cl = store.state["call"]
    assert cl["status"] == "ringing" and cl["with"] == "엄마" and store.state["dialog"]["pending_offer"] is None


async def test_offer_declined(store):
    await start_toy(store)
    await go(store, "child_say", {"text": "아빠가 이거 하라고 했는데"})
    await go(store, "offer_answer", {"accept": False})
    assert store.state["call"]["status"] == "none" and store.state["dialog"]["pending_offer"] is None


# ---------------------------------------------------------------- 연령대·문구
async def test_age_band_changes_kid_wording(store):
    await go(store, "set_child", {"age_band": "preschool"}, role="parent")
    await go(store, "child_detected")
    assert quest(store, "q_toy")["kid_title"] == "장난감 집에 데려다주기"
    assert quest(store, "q_toy")["title"] == "장난감 구조대"           # 부모 앱 이름은 그대로
    await go(store, "set_mood", {"mood": "good"})
    assert "유치원" in store.state["dialog"]["temi_says"]
    await go(store, "set_child", {"age_band": "upper"}, role="parent")
    await go(store, "supplies_choose", {"how": "none"})
    assert quest(store, "q_toy")["kid_title"] == "장난감 구조대"


async def test_toy_rescue_uses_easy_words(store):
    await start_toy(store)
    res = await rfid(store, "bear")
    assert "곰돌이가 집에 왔어" in store.state["dialog"]["temi_says"]
    assert events_of(res, "effect")[0]["label"] == "곰돌이가 집에 왔어!"


async def test_quiz_praise_before_next_question(store):
    await start_book(store)
    await go(store, "child_say", {"text": "하늘로 떠올랐어"})
    says = store.state["dialog"]["temi_says"]
    assert "2번 문제" in says and not says.startswith("2번")          # 칭찬이 앞에 붙는다
    await go(store, "child_say", {"text": "몰라"})
    assert store.state["dialog"]["temi_says"].startswith(("괜찮아", "좋은 생각", "아깝다"))


# ---------------------------------------------------------------- 표지 자동 인식·카메라 프레임
async def test_auto_cover_frame_is_quiet_with_mock(store):
    await arrive(store)
    await go(store, "choose_quest", {"quest_id": "q_book"})
    await go(store, "start_quest", {"quest_id": "q_book"})
    said = store.state["dialog"]["temi_says"]
    await go(store, "book_cover", {"image_base64": "AAAA", "auto": True})
    st = store.state
    assert st["quiz"]["cover_verified"] is False and st["dialog"]["temi_says"] == said      # 자동 프레임은 조용히
    assert not st["parent"]["approvals"]
    await go(store, "present_book", {"title": "구름빵"}, role="sim")
    assert store.state["quiz"]["cover_verified"] is True


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 120, 40)).save(buf, "JPEG")
    return buf.getvalue()


def test_camera_frame_endpoints(clock):
    store = make_store(clock)
    with TestClient(create_app(store, with_tick=False)) as client:
        assert client.get("/api/camera/latest.jpg").status_code == 404
        assert client.post("/api/camera/frame", content=_jpeg(), headers={"Content-Type": "image/jpeg"}).status_code == 401
        h = {"Content-Type": "image/jpeg", "X-Device-Token": "change-this-token"}
        assert client.post("/api/camera/frame", content=b"notjpeg", headers=h).status_code == 400
        r = client.post("/api/camera/frame", content=_jpeg(), headers=h)
        assert r.status_code == 200 and r.json()["auto_cover"] is False          # 표지 단계가 아니면 인식 안 함
        img = client.get("/api/camera/latest.jpg")
        assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
        r = client.post("/api/camera/frame", json={"image_base64": base64.b64encode(_jpeg()).decode()},
                        headers={"X-Device-Token": "change-this-token"})
        assert r.status_code == 200


# ---------------------------------------------------------------- 11/10 다중 리뷰에서 확인된 문제의 회귀 테스트
async def test_offer_expires_when_another_line_replaces_it(store):
    """제안 버튼이 사라지면 제안도 끝 — 나중의 '좋아'가 전화를 걸지 않는다 (server-state-1)."""
    await start_toy(store)
    await go(store, "child_say", {"text": "엄마가 이거 다른 데 두라고 했는데"})
    assert store.state["dialog"]["pending_offer"]
    await rfid(store, "bear")                       # 다른 말이 제안을 덮음
    assert store.state["dialog"]["pending_offer"] is None
    await go(store, "child_say", {"text": "좋아"})
    assert store.state["call"]["status"] == "none"


async def test_quiz_answer_with_ne_is_graded_not_a_call(store):
    await start_book(store)
    await go(store, "child_say", {"text": "하늘로 둥실 떠올랐네"})
    assert store.state["call"]["status"] == "none" and store.state["quiz"]["correct"] == 1


async def test_parent_mentions_do_not_trigger_offer(store):
    await start_toy(store)
    for t in ("엄마가 나 잘했다고 그랬어", "엄마한테 전화하지 마", "아빠 회사 갔어", "엄마가 치킨 사 준다고 했는데"):
        await go(store, "child_say", {"text": t})
        assert store.state["dialog"]["pending_offer"] is None, t


async def test_supplies_empty_voice_goes_back_to_ask_and_can_skip(store):
    """못 알아들으면 처음 화면으로 — 듣기 화면에 갇히지 않는다 (server-state-2)."""
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    await go(store, "supplies_choose", {"how": "voice"})
    await go(store, "child_say", {"text": "음 기억 안 나"})
    await go(store, "supplies_done_talking")
    assert store.state["supplies"]["step"] == "ask" and store.state["dialog"]["listening"] is True
    await go(store, "child_say", {"text": "없어"})
    assert store.state["phase"] == "quest_select"


async def test_supplies_skip_word_in_listen(store):
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": "good"})
    await go(store, "supplies_choose", {"how": "voice"})
    await go(store, "child_say", {"text": "내일은 없어"})
    assert store.state["phase"] == "quest_select" and store.state["supplies"]["step"] == "skipped"


async def test_parent_bought_after_done_reopens_quest_select(clock):
    """다 끝난 뒤 부모가 '사 왔어요' → 챙기기 퀘스트를 고를 수 있다 (server-state-3)."""
    store = make_store(clock)
    await _supplies_check(store)
    it = _items(store)
    await go(store, "supply_answer", {"item_id": it["크레파스"]["id"], "have": False})
    await go(store, "supply_answer", {"item_id": it["물감"]["id"], "have": False})
    await go(store, "supplies_next")
    for qid in ("q_toy", "q_book"):
        await go(store, "parent_override", {"quest_id": qid, "status": "done"}, role="parent")
    a = next(x for x in store.state["parent"]["approvals"] if x["type"] == "reward")
    await go(store, "approve", {"approval_id": a["id"], "decision": "approved"}, role="parent")
    assert store.state["phase"] in ("done", "mission_clear")
    await go(store, "supply_parent", {"item_id": it["물감"]["id"], "action": "bought"}, role="parent")
    st = store.state
    pk = next(q for q in st["quests"] if q["type"] == "pack")
    assert st["phase"] == "quest_select"
    await go(store, "choose_quest", {"quest_id": pk["id"]})
    await go(store, "start_quest", {"quest_id": pk["id"]})
    await go(store, "pack_done")
    assert quest(store, pk["id"])["status"] == "done"


async def test_call_chain_stops_when_call_screen_replaced(store, clock):
    """통화 화면이 위험 화면으로 바뀌면 다음 사람에게 몰래 걸지 않고, 나중에 다시 걸 수 있다 (server-state-5)."""
    await arrive(store)
    await go(store, "call_parent")
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    assert store.state["overlay"] == "danger_door"
    clock.advance(seconds=31)
    await go(store, "tick", {}, role="system")
    assert store.state["call"]["status"] == "missed" and store.state["call"]["with"] == "엄마"
    await close_kitchen(store)
    await go(store, "call_parent")
    assert store.state["call"]["status"] == "ringing" and store.state["overlay"] == "call"


async def test_speech_during_call_is_not_quest_input(store):
    await start_toy(store)
    await go(store, "call_parent")
    await go(store, "child_say", {"text": "싫어 하기 싫어"})
    assert store.state["overlay"] == "call" and store.state["refusal"]["count"] == 0


async def test_danger_auto_call_drops_recording(store, clock):
    """녹화 중 주방문 → 자동 통화가 녹화를 덮고, 30초 뒤 자동 보내기로 통화를 끊지 않는다 (server-state-7)."""
    await arrive(store)
    await go(store, "call_parent")
    await go(store, "call_answer", {"accept": False}, role="parent")
    await go(store, "call_answer", {"accept": False}, role="parent")
    await go(store, "message_record", {"action": "start"})
    await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    cl = store.state["call"]
    assert cl["status"] == "ringing" and cl["auto"] is True and cl["recording"] is None and cl["chain_log"] == []
    clock.advance(seconds=20)
    await go(store, "tick", {}, role="system")
    assert store.state["call"]["status"] == "ringing" and not store.state["parent"]["messages"]


async def test_mini_answer_before_refusal_words(store):
    """'더 하기 싫어' = 여기까지 (거절 화면을 다시 열지 않음) (server-state-9)."""
    await arrive(store)
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "just_no"})
    await go(store, "refusal_tiny", {"option": "one"})
    await go(store, "robot_arrived", {"location": "toy_box1"})
    await rfid(store, "bear")
    await go(store, "child_say", {"text": "더 하기 싫어"})
    assert quest(store, "q_toy")["status"] == "partial" and store.state["overlay"] is None


async def test_tiny_mode_negation_is_not_a_choice(store):
    await arrive(store)
    await go(store, "refuse")
    await go(store, "refusal_reason", {"reason": "just_no"})
    await go(store, "child_say", {"text": "하나도 하기 싫어"})
    assert store.state["active_quest_id"] is None and store.state["overlay"] == "refusal"


async def test_pack_negative_self_report_and_supply_nene(store):
    await _supplies_check(store)
    await go(store, "child_say", {"text": "크레파스는 없네"})
    assert _items(store)["크레파스"]["status"] == "need"
    await go(store, "supply_answer", {"item_id": _items(store)["물감"]["id"], "have": True})
    await go(store, "supplies_next")
    pk = next(q for q in store.state["quests"] if q["type"] == "pack")
    await go(store, "choose_quest", {"quest_id": pk["id"]})
    await go(store, "start_quest", {"quest_id": pk["id"]})
    await go(store, "child_say", {"text": "아직 안 넣었어"})
    assert quest(store, pk["id"])["status"] == "active"


async def test_llm_choice_does_not_start_quest_during_danger(store):
    """LLM 후속 단계도 안전 게이트를 지난다 (server-state-12)."""
    await arrive(store)
    st = await go(store, "door", {"door_id": "kitchen", "open": True}, role="sim")
    await store.dispatch("llm", "llm_parse_choice", {"result": {"quest_id": "q_toy", "wants_refuse": False, "speech": "좋아"}, "ctx": {}})
    assert store.state["active_quest_id"] is None and store.state["overlay"] == "danger_door"


async def test_parent_answer_during_emergency_is_not_112(store):
    """부모 앱 '받기'는 112 연결이 아니다 (parent-sim-contract-1). 긴급이 시작되면 부모 통화는 끝난다."""
    await arrive(store)
    await go(store, "person_detected", {"present": True}, role="sim")
    await go(store, "call_parent")
    await go(store, "child_say", {"text": "살려주세요"})
    await go(store, "child_say", {"text": "살려주세요"})
    st = store.state
    assert st["overlay"] == "emergency" and st["call"]["status"] == "ended"
    try:
        await go(store, "call_answer", {"accept": True}, role="parent")
    except ValueError:
        pass
    assert store.state["safety"]["emergency"]["stage"] == 1
    await go(store, "call_answer", {"accept": True}, role="caller")
    assert store.state["safety"]["emergency"]["stage"] == 2
    try:
        await go(store, "remote_say", {"text": "괜찮니"}, role="parent")
        raise AssertionError("긴급 중 remote_say 는 막혀야 한다")
    except ValueError:
        pass


async def test_override_done_on_never_started_quest_gives_its_own_points(store):
    await start_book(store)
    for _ in range(3):
        qz = store.state["quiz"]
        await go(store, "child_say", {"text": qz["questions"][qz["idx"]]["ref"]})
    await go(store, "parent_override", {"quest_id": "q_toy", "status": "done"}, role="parent")
    t = quest(store, "q_toy")
    assert t["status"] == "done" and 30 <= t["points_earned"] <= 40


async def test_sticker_id_is_mapped_to_emoji(store):
    await arrive(store)
    await go(store, "call_parent")
    await go(store, "call_answer", {"accept": True}, role="parent")
    await go(store, "send_sticker", {"sticker": "love"}, role="parent")
    s = store.state["call"]["stickers"][-1]
    assert s["sticker"] == "🧡" and "사랑해" in store.state["dialog"]["temi_says"]


async def test_quest_type_change_rejected(store):
    try:
        await go(store, "upsert_quest", {"quest": {"id": "q_toy", "type": "reading_quiz", "book_title": "수박 수영장"}}, role="parent")
        raise AssertionError("종류 변경은 거부돼야 한다")
    except ValueError:
        pass
    assert quest(store, "q_toy")["type"] == "toy_rescue"
