"""통합 스모크 시나리오 (SPEC 9절 2번) — 실행 중인 서버에 REST(httpx) + WebSocket(websockets)으로 붙어
sim·temi·parent·caller 역할의 명령만으로 데모 흐름을 끝까지 돌리고 각 단계의 상태를 assert 한다.

pytest 가 수집하지 않는 독립 스크립트다 (파일명이 test_* 가 아님). LLM 은 키가 없으면 mock 으로 돈다.

실행:
  cd poc/server && source .venv/bin/activate
  uvicorn app.main:app --port 8010 &            # 다른 터미널이나 백그라운드
  python tests/smoke_scenario.py --base http://127.0.0.1:8010

검증 흐름:
  A. normal   : reset → child_detected(WS) → set_mood tired → 내일 준비물(말로: 크레파스 있음·물감 없음·체육복 공지)
                → 순서 제안 수락 → 독서 퀴즈(구름빵, 3문제 정답) → 장난감 구조대(RFID 3개) → 관찰 ok → 미션 클리어
                → 부모 승인 → reward_granted 이벤트 → 부모 '물감 사 왔어요' → 챙기기 퀘스트 완료
  B. occlusion: 정면 가림 → robot goto toy_box_side 메시지 수신 → robot_arrived → 측면 관찰 ok → done
  (A·D 에 SPEC 11 바구니 안내 이동: 시작 → toy_box1, 구조 → toy_box2, 주방문 닫힘 → 안내 바구니로 다시)
  C. missing_toy: 3번 상자 장난감(rabbit) 바닥 → give_up_toy(같이 찾기) → 다시(confirm) → partial + 부모 알림(warning)
  D. 안전 규칙 : 주방문 열림/닫힘, 충격 ×3 → 안전 모드, 안전 단어 ×2 → emergency(stage 1→2) → end_emergency
  E. 피드백(SPEC 10): 그냥 싫어 → 딱 1마리만 → 여기까지 / 뭐부터 할지 모르겠어 → 같이 골라보자
                → 엄마 거절·아빠 거절 → 영상 메시지 녹화·보내기 / "엄마가 …라고 했는데" → 전화 제안 / 카메라 프레임
  F. 말로 시키기(SPEC 12): 거실로 가 → 도착 / 입구 갔다가 다시 와 → goto_mark → here 도착 / 순찰(1·2·3번, 2번 실패 건너뛰기, 12.6)
              / 멈춰 / 남은 거 / 퀘스트 중 이동 거절
  G. 일상 대화·실제 통화(SPEC 14·15): 날씨 새로 고침 → "오늘 날씨 어때?" 규칙 대답 / "지금 몇 시야?" / svc_ cmd 차단
              / "엄마한테 전화해 줘" → robot call(admin) → call_native dialing→STARTED(부모 웹앱 받기 거부)→ENDED
              / 거절(DECLINED) → 아빠 단계 robot call. 날씨는 서버를 WEATHER_PROVIDER=mock 으로 띄우면 네트워크 없이 돈다.
  H. 체크리스트 피드백(SPEC 16): 고르기 진입 → 퀘스트를 이름으로 제안 / "하기 싫어" → 이유만 묻고 화면이 안 넘어감 → refusal_reason
              / "남은 거 뭐 있어?" → 제안 → "다른 거" → 다음 후보 → "응"으로 시작 / 안전 단어 1회 → word_prompt_until → 2회 긴급
              / wake_heard → look turn / client_log(상태 불변·parent 400) / health.lan
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from typing import Any, Callable, Optional

import httpx
import websockets

PASSED: list[str] = []
FAILED: list[str] = []


class SmokeError(AssertionError):
    pass


def check(cond: bool, msg: str, extra: Any = None) -> None:
    """단계별 assert. 실패하면 즉시 멈춘다 (뒤 단계는 앞 단계 상태에 의존)."""
    if cond:
        PASSED.append(msg)
        print(f"  ok   {msg}")
        return
    FAILED.append(msg)
    print(f"  FAIL {msg}" + (f"\n       {json.dumps(extra, ensure_ascii=False)[:600]}" if extra is not None else ""))
    raise SmokeError(msg)


def quest(st: dict, qid: str) -> dict:
    return next(q for q in st["quests"] if q["id"] == qid)


def toy(st: dict, tid: str) -> dict:
    return next(t for t in st["toys"] if t["id"] == tid)


TAGS = {"bear": ("box1", "04A1B2C3"), "dino": ("box2", "04D4E5F6"), "rabbit": ("box3", "04A7B8C9")}


class Smoke:
    """REST 로 명령을 보내고(서버가 LLM 후속 단계까지 기다려 준다), temi 역할 WebSocket 으로 이벤트·robot 메시지를 모은다."""

    def __init__(self, base: str):
        self.base = base.rstrip("/")
        ws_base = "ws" + self.base[len("http"):]
        self.ws_url = f"{ws_base}/ws?role=temi"
        self.http: Optional[httpx.AsyncClient] = None
        self.ws = None
        self.msgs: list[dict] = []          # WS 로 받은 모든 메시지 (state/event/robot/ack)
        self._listener: Optional[asyncio.Task] = None

    async def __aenter__(self) -> "Smoke":
        self.http = httpx.AsyncClient(base_url=self.base, timeout=20.0)
        self.ws = await websockets.connect(self.ws_url, open_timeout=10)
        self._listener = asyncio.create_task(self._listen())
        # 첫 스냅샷
        await self.wait_ws(lambda m: m["type"] == "state", "첫 상태 스냅샷")
        return self

    async def __aexit__(self, *exc) -> None:
        if self._listener:
            self._listener.cancel()
        if self.ws:
            await self.ws.close()
        if self.http:
            await self.http.aclose()

    async def _listen(self) -> None:
        try:
            async for raw in self.ws:
                try:
                    self.msgs.append(json.loads(raw))
                except json.JSONDecodeError:
                    pass
        except Exception:
            pass

    # ---- 전송 ----
    async def cmd(self, role: str, name: str, payload: Optional[dict] = None) -> dict:
        r = await self.http.post("/api/cmd", json={"role": role, "name": name, "payload": payload or {}})
        if r.status_code != 200:
            raise SmokeError(f"POST /api/cmd {role}/{name} → HTTP {r.status_code}: {r.text[:300]}")
        return r.json()

    async def ws_cmd(self, name: str, payload: Optional[dict] = None) -> dict:
        """ws.js 와 같은 형식으로 temi 소켓에 cmd 를 보내고 ack 를 기다린다."""
        mark = len(self.msgs)
        await self.ws.send(json.dumps({"type": "cmd", "name": name, "payload": payload or {}, "role": "temi"}))
        ack = await self.wait_ws(lambda m: m["type"] == "ack" and m.get("name") == name, f"ack {name}", start=mark)
        return ack

    async def reset(self, scenario: str) -> dict:
        r = await self.http.post("/api/reset", params={"scenario": scenario})
        if r.status_code != 200:
            raise SmokeError(f"reset {scenario} → HTTP {r.status_code}")
        self.msgs.clear()
        return r.json()["state"]

    async def state(self) -> dict:
        r = await self.http.get("/api/state")
        r.raise_for_status()
        return r.json()

    async def rfid(self, tid: str, present: bool = True, reader: Optional[str] = None) -> dict:
        box, uid = TAGS[tid]
        return await self.cmd("sim", "rfid", {"reader_id": reader or box, "tag_uid": uid, "present": present})

    # ---- 수신 대기 ----
    async def wait_ws(self, pred: Callable[[dict], bool], what: str, timeout: float = 5.0, start: int = 0) -> dict:
        deadline = time.monotonic() + timeout
        i = start
        while time.monotonic() < deadline:
            while i < len(self.msgs):
                m = self.msgs[i]
                i += 1
                if pred(m):
                    return m
            await asyncio.sleep(0.05)
        raise SmokeError(f"WS 대기 시간 초과: {what}")

    def events(self, kind: str, start: int = 0) -> list[dict]:
        return [m["event"] for m in self.msgs[start:] if m["type"] == "event" and m["event"].get("kind") == kind]

    def robots(self, action: str, location: Optional[str] = None, start: int = 0) -> list[dict]:
        return [m for m in self.msgs[start:] if m["type"] == "robot" and m.get("action") == action
                and (location is None or m.get("location") == location)]


# ============================================================ A. normal
async def flow_normal(s: Smoke) -> None:
    print("\n[A] normal: 귀가 → 피곤 → 독서 먼저 → 퀴즈 3정답 → 구조대 3마리 → 관찰 ok → 미션 클리어 → 승인 → 보상")
    st = await s.reset("normal")
    check(st["phase"] == "idle" and st["scenario"] == "normal", "reset normal → phase idle")

    # child_detected 는 WS 경로(ws.js 와 동일)로 보내 ack 와 브로드캐스트를 확인한다
    ack = await s.ws_cmd("child_detected")
    check(ack.get("ok") is True, "WS cmd child_detected → ack ok", ack)
    snap = await s.wait_ws(lambda m: m["type"] == "state" and m["state"]["phase"] == "greeting", "greeting 스냅샷")
    st = snap["state"]
    check(st["safety"]["person_present"] is True, "child_detected → person_present")
    check(any(n["title"] == "도착" for n in st["parent"]["notifications"]), "부모 알림 '도착'")
    check(bool(s.robots("goto", "entrance")), "robot goto entrance 메시지 수신")
    check(bool(s.events("say")), "say 이벤트 수신")

    res = await s.cmd("temi", "set_mood", {"mood": "tired"})
    st = res["state"]
    check(st["phase"] == "supplies" and st["mood"] == "tired", "set_mood tired → 내일 준비물(supplies)")
    await s.cmd("temi", "supplies_choose", {"how": "voice"})
    res = await s.cmd("sim", "mic_text", {"text": "선생님이 내일 크레파스랑 물감 가져오래. 그리고 내일은 체육복 입고 오래."})
    check(res["state"]["supplies"]["step"] == "listen" and "크레파스" in res["state"]["supplies"]["transcript"], "듣는 동안 말이 이어 붙음")
    res = await s.cmd("temi", "supplies_done_talking")
    st = res["state"]
    items = {i["name"]: i for i in st["supplies"]["items"]}
    check(st["supplies"]["step"] == "check" and {"크레파스", "물감", "체육복 입고 오기"} <= set(items), "준비물·공지 추출 (LLM mock)", list(items))
    await s.cmd("temi", "supply_answer", {"item_id": items["크레파스"]["id"], "have": True})
    res = await s.cmd("temi", "supply_answer", {"item_id": items["물감"]["id"], "have": False})
    st = res["state"]
    packs = [q for q in st["quests"] if q["type"] == "pack"]
    check(len(packs) == 1 and packs[0]["title"] == "크레파스 가방에 넣기", "집에 있음 → 챙기기 퀘스트 +10", packs)
    res = await s.cmd("temi", "supplies_next")
    st = res["state"]
    n = st["parent"]["notifications"][0]
    check(n.get("link") == "supplies" and "물감" in n["title"], "부모 알림(내일 준비물, link=supplies)", n)
    check(st["phase"] == "quest_select" and st["mood"] == "tired", "준비물 끝 → quest_select")
    sug = st["refusal"]["pending_suggestion"]
    check(bool(sug) and sug["order"][0] == "q_book", "순서 제안(독서 먼저) 생성 (LLM mock)", sug)
    check(st["llm"]["status"] in ("mock", "ok"), f"llm.status={st['llm']['status']}")

    res = await s.cmd("temi", "answer_suggestion", {"accept": True})
    st = res["state"]
    check(st["refusal"]["pending_suggestion"] is None, "answer_suggestion accept → 제안 소거")
    check(quest(st, "q_book")["order"] == 1 and quest(st, "q_book")["reason_changed"], "q_book order=1 + reason_changed")

    res = await s.cmd("temi", "start_quest", {"quest_id": "q_book"})
    st = res["state"]
    check(st["phase"] == "quest_running" and st["active_quest_id"] == "q_book", "start_quest q_book → quest_running")
    check(st["robot"]["camera_on"] is True, "독서 시작 → camera_on")
    check(any(r["action"] == "goto" and r["location"] == "reading" for r in res["robot"]), "robot goto reading")
    await s.cmd("temi", "robot_arrived", {"location": "reading"})

    res = await s.cmd("sim", "present_book", {"title": "구름빵"})
    st = res["state"]
    qz = st["quiz"]
    check(qz["cover_verified"] is True, "present_book 구름빵 → cover_verified")
    check(len(qz["questions"]) == 3 and qz["idx"] == 0, "퀴즈 3문제 생성 (LLM mock)", qz["questions"])
    check(qz["listening"] is True, "1번 문제 듣는 중")
    check(st["robot"]["camera_on"] is False, "퀴즈 시작 후 camera_on 해제")

    for i in range(3):
        st = await s.state()
        cur = st["quiz"]["questions"][i]
        mark = len(s.msgs)
        res = await s.cmd("temi", "child_say", {"text": cur["ref"]})
        st = res["state"]
        check(st["quiz"]["correct"] == i + 1, f"{i + 1}번 정답 채점 (mock)", st["quiz"]["last_feedback"])
        check(bool(s.events("effect", mark)) or any(e["kind"] == "effect" for e in res["events"]), f"{i + 1}번 effect star 이벤트")
    qb = quest(st, "q_book")
    check(qb["status"] == "done" and qb["points_earned"] >= 30, f"q_book done, points_earned={qb['points_earned']}")
    check(st["score"]["today"] >= 30 and st["score"]["confirmed"] >= 30, f"score.today={st['score']['today']}")
    check(st["phase"] == "quest_select", "남은 퀘스트 → quest_select")

    res = await s.cmd("temi", "start_quest", {"quest_id": "q_toy"})
    st = res["state"]
    check(st["phase"] == "quest_running" and st["active_quest_id"] == "q_toy", "start_quest q_toy → quest_running")
    check(st["toy_rescue"]["timer_ends_at"] is not None, "제한 시간 링 timer_ends_at")
    # SPEC 11: 정리 구역 정면이 아니라 첫 장난감(곰돌이)의 바구니 앞으로
    check(any(r["action"] == "goto" and r["location"] == "toy_box1" for r in res["robot"]), "robot goto toy_box1 (곰돌이 집)")
    check(st["toy_rescue"]["guide"] == {"toy_id": "bear", "box": "box1"}, "toy_rescue.guide = bear/box1", st["toy_rescue"])
    res = await s.cmd("temi", "robot_arrived", {"location": "toy_box1"})
    # 장난감 이름은 서버 설정(config/toys.json·TOY_NAME_*, SPEC 24)을 따른다 — 상태의 이름으로 본다
    bear_name = toy(res["state"], "bear")["name"]
    check(res["state"]["dialog"]["temi_says"].startswith(f"여기가 {bear_name} 집이야!")
          and res["state"]["dialog"]["temi_says"].endswith("넣어 줘."), f"도착 → '여기가 {bear_name} 집이야!'",
          res["state"]["dialog"]["temi_says"])

    mark = len(s.msgs)
    res = await s.rfid("bear")
    st = res["state"]
    check(toy(st, "bear")["status"] == "rescued", "rfid bear@box1 → rescued")
    check(any(e["kind"] == "effect" and e["name"] == "rescue" for e in res["events"]), "effect rescue 이벤트")
    await s.wait_ws(lambda m: m["type"] == "event" and m["event"].get("kind") == "effect", "WS effect rescue", start=mark)
    check([r["location"] for r in res["robot"] if r["action"] == "goto"] == ["toy_box2"], "구조 → 다음 바구니 goto toy_box2", res["robot"])
    await s.wait_ws(lambda m: m["type"] == "robot" and m.get("action") == "goto" and m.get("location") == "toy_box2",
                    "WS robot goto toy_box2", start=mark)
    said = [e["text"] for e in res["events"] if e["kind"] == "say"]
    check(len(said) == 1 and said[0].endswith(f"다음은 {toy(st, 'dino')['name']}! 2번 상자로 갈게."), "칭찬 + 다음 안내를 한 번에 말함", said)
    await s.cmd("temi", "robot_arrived", {"location": "toy_box2"})
    before = st["score"]["today"]
    res = await s.rfid("dino")
    st = res["state"]
    check(toy(st, "dino")["status"] == "rescued" and st["score"]["today"] == before + 10, "rfid dino@box2 → +10 잠정")
    res = await s.rfid("rabbit")
    st = res["state"]
    obs = st["toy_rescue"]["observation"]
    check(obs and obs["step"] == "front" and obs["result"] == "ok", "3마리 → 관찰(정면) ok", obs)
    qt = quest(st, "q_toy")
    check(qt["status"] == "done" and qt["points_earned"] >= 30, f"q_toy done, points_earned={qt['points_earned']}")
    check(st["score"]["today"] >= st["score"]["goal"], f"score.today={st['score']['today']} ≥ goal={st['score']['goal']}")
    check(st["phase"] == "mission_clear", "phase mission_clear")
    ap = next((a for a in st["parent"]["approvals"] if a["type"] == "reward"), None)
    check(ap is not None and ap["status"] == "pending", "보상 승인 요청 pending", ap)
    check("보상을 확인하고 있어" in st["dialog"]["temi_says"], "Temi '보상을 확인하고 있어'")
    check(any(e["kind"] == "effect" and e["name"] == "clear" for e in res["events"]), "effect clear 이벤트")

    mark = len(s.msgs)
    res = await s.cmd("parent", "approve", {"approval_id": ap["id"], "decision": "approved"})
    st = res["state"]
    check(st["score"]["reward_granted"] is True, "approve → reward_granted=true")
    check(any(e["kind"] == "reward_granted" for e in res["events"]), "reward_granted 이벤트(REST 응답)")
    await s.wait_ws(lambda m: m["type"] == "event" and m["event"].get("kind") == "reward_granted", "WS reward_granted", start=mark)
    check(True, "WS reward_granted 이벤트 수신")
    check(any(n["level"] == "success" for n in st["parent"]["notifications"]), "부모 알림 success")
    check("게임 20분" in st["dialog"]["temi_says"], "Temi '게임 20분 받았어!'")

    # 부모가 물감을 사 옴 → 챙기기 퀘스트, 아이가 하나 끝냄
    items = {i["name"]: i for i in st["supplies"]["items"]}
    res = await s.cmd("parent", "supply_parent", {"item_id": items["물감"]["id"], "action": "bought"})
    st = res["state"]
    packs = [q for q in st["quests"] if q["type"] == "pack"]
    check(len(packs) == 2 and any(q["added_by"] == "parent" for q in packs), "부모 '사 왔어요' → 물감 챙기기 퀘스트", packs)
    check(st["phase"] == "quest_select", f"보상 뒤 남은 챙기기 퀘스트 → quest_select (phase={st['phase']})")
    pk = packs[0]["id"]
    await s.cmd("temi", "choose_quest", {"quest_id": pk})
    await s.cmd("temi", "start_quest", {"quest_id": pk})
    res = await s.cmd("temi", "pack_done")
    check(quest(res["state"], pk)["status"] == "done" and quest(res["state"], pk)["points_earned"] >= 10, "챙기기 퀘스트 완료 +10")


# ============================================================ B. occlusion
async def flow_occlusion(s: Smoke) -> None:
    print("\n[B] occlusion: 정면 가림 → 측면 관찰점 이동 → robot_arrived → done")
    st = await s.reset("occlusion")
    check(st["camera"]["occluded_front"] is True, "reset occlusion → camera.occluded_front")
    await s.cmd("temi", "child_detected")
    await s.cmd("temi", "set_mood", {"mood": "good"})
    await s.cmd("temi", "supplies_choose", {"how": "none"})
    res = await s.cmd("temi", "choose_quest", {"quest_id": "q_toy"})
    check(quest(res["state"], "q_toy")["self_started"] is True, "choose_quest → 스스로 시작 후보")
    await s.cmd("temi", "start_quest", {"quest_id": "q_toy"})
    await s.cmd("temi", "robot_arrived", {"location": "toy_box1"})
    await s.rfid("bear")
    await s.rfid("dino")
    mark = len(s.msgs)
    res = await s.rfid("rabbit")
    st = res["state"]
    check(quest(st, "q_toy")["status"] == "active", "정면 가림 → 아직 active")
    check(st["toy_rescue"]["observation"] == {"step": "side", "result": None, "floor_toy_ids": []}, "관찰 side 대기", st["toy_rescue"])
    check(st["robot"]["moving_to"] == "toy_box_side", "robot.moving_to=toy_box_side")
    check("옆에서" in st["dialog"]["temi_says"], "Temi '옆에서 같이 볼까?'")
    await s.wait_ws(lambda m: m["type"] == "robot" and m.get("action") == "goto" and m.get("location") == "toy_box_side",
                    "WS robot goto toy_box_side", start=mark)
    check(True, "WS robot goto toy_box_side 메시지 수신")
    # Temi 화면(브리지 없음)이 1.5초 뒤 보내는 것과 같은 보고
    res = await s.cmd("temi", "robot_arrived", {"location": "toy_box_side"})
    st = res["state"]
    check(st["robot"]["location"] == "toy_box_side" and st["robot"]["moving_to"] is None, "robot_arrived toy_box_side")
    obs = st["toy_rescue"]["observation"]
    check(obs["step"] == "side" and obs["result"] == "ok", "측면 관찰 ok", obs)
    qt = quest(st, "q_toy")
    check(qt["status"] == "done" and qt["points_earned"] >= 30, f"q_toy done (points_earned={qt['points_earned']})")
    check(st["robot"]["camera_on"] is False, "관찰 끝 → camera_on 해제")


# ============================================================ C. missing_toy
async def flow_missing_toy(s: Smoke) -> None:
    print("\n[C] missing_toy: 3번 상자 장난감(rabbit) 바닥 → give_up_toy → partial + 부모 알림")
    st = await s.reset("missing_toy")
    check(st["camera"]["floor_toy_ids"] == ["rabbit"], "reset missing_toy → floor_toy_ids=[rabbit]")
    await s.cmd("temi", "child_detected")
    await s.cmd("temi", "set_mood", {"mood": "good"})
    await s.cmd("temi", "supplies_choose", {"how": "none"})
    await s.cmd("temi", "choose_quest", {"quest_id": "q_toy"})
    await s.cmd("temi", "start_quest", {"quest_id": "q_toy"})
    await s.cmd("temi", "robot_arrived", {"location": "toy_box1"})
    await s.rfid("bear")
    await s.rfid("dino")
    res = await s.rfid("rabbit")
    st = res["state"]
    check(quest(st, "q_toy")["status"] == "active", "관찰 floor_toys → 아직 active")
    check(toy(st, "rabbit")["status"] == "on_floor", "rabbit on_floor")
    check(st["toy_rescue"]["observation"]["result"] == "floor_toys", "observation.result=floor_toys")
    rabbit_name = toy(st, "rabbit")["name"]
    check(st["score"]["today"] == 20, f"{rabbit_name} 점수 보류 → score.today={st['score']['today']}")
    check(rabbit_name in st["dialog"]["temi_says"], f"Temi '{rabbit_name} 친구가 아직 밖에 있네?'")
    check(any(c.get("cmd") == "give_up_toy" for c in st["dialog"]["choices"]), "선택지 '못 찾겠어'(give_up_toy)", st["dialog"]["choices"])

    res = await s.cmd("temi", "give_up_toy", {"toy_id": "rabbit"})   # 1단계: 같이 찾기 (SPEC 11.5)
    st = res["state"]
    check(quest(st, "q_toy")["status"] == "active" and (st["toy_rescue"].get("help") or {}).get("toy_id") == "rabbit",
          "못 찾겠어 1번째 → 같이 찾기 안내, 퀘스트 계속")
    check(any(c.get("cmd") == "keep_looking" for c in st["dialog"]["choices"]), "선택지 '찾아볼게'(keep_looking)", st["dialog"]["choices"])
    res = await s.cmd("temi", "give_up_toy", {"toy_id": "rabbit", "confirm": True})   # 2단계
    st = res["state"]
    qt = quest(st, "q_toy")
    check(qt["status"] == "partial" and rabbit_name in (qt["partial_reason"] or ""), f"q_toy partial ({qt['partial_reason']})")
    check(qt["points_earned"] == 20, f"부분 완료 점수 {qt['points_earned']} (확인된 만큼만)")
    check(toy(st, "rabbit")["status"] == "missing", "rabbit missing")
    warn = [n for n in st["parent"]["notifications"] if n["level"] == "warning" and "부분 완료" in n["title"]]
    check(bool(warn), "부모 알림 warning '부분 완료'", st["parent"]["notifications"])
    check(any(e["kind"] == "notify" and e["level"] == "warning" for e in res["events"]), "notify warning 이벤트")
    check(st["phase"] == "quest_select", "남은 퀘스트(q_book) → quest_select")


# ============================================================ D. 안전 규칙
async def flow_safety(s: Smoke) -> None:
    print("\n[D] 안전 규칙: 주방문 / 충격 ×3 / 안전 단어 ×2")
    await s.reset("normal")
    await s.cmd("temi", "child_detected")
    await s.cmd("temi", "set_mood", {"mood": "good"})
    await s.cmd("temi", "supplies_choose", {"how": "none"})
    await s.cmd("temi", "choose_quest", {"quest_id": "q_toy"})
    await s.cmd("temi", "start_quest", {"quest_id": "q_toy"})
    await s.cmd("temi", "robot_arrived", {"location": "toy_box1"})

    # --- 주방 안전문 ---
    mark = len(s.msgs)
    res = await s.cmd("sim", "door", {"door_id": "kitchen", "open": True})
    st = res["state"]
    check(st["overlay"] == "danger_door" and st["safety"]["door_kitchen_open"] is True, "door kitchen open → overlay danger_door")
    check(any(r["action"] == "goto" and r["location"] == "kitchen_watch" for r in res["robot"]), "robot goto kitchen_watch")
    await s.wait_ws(lambda m: m["type"] == "robot" and m.get("location") == "kitchen_watch", "WS robot goto kitchen_watch", start=mark)
    check(any(e["kind"] == "notify" and e["level"] == "danger" for e in res["events"]), "부모 알림 danger")
    check(st["call"]["status"] == "ringing", "부모 자동 통화 시도 ringing")
    check("위험해" in st["dialog"]["temi_says"], "Temi '거기는 위험해'")
    check(st["safety"].get("danger") and st["safety"]["danger"]["return_to"] == "toy_box1", "safety.danger 생성 (SPEC 13.1)",
          st["safety"].get("danger"))
    res = await s.cmd("temi", "robot_arrived", {"location": "kitchen_watch"})
    check("나왔어" in res["state"]["dialog"]["temi_says"] and res["state"]["safety"]["danger"]["arrived_at"],
          "kitchen_watch 도착 → '나오면 나왔어라고 말해 줘' (SPEC 13.2)")
    res = await s.cmd("temi", "danger_out", {})
    check(res["state"]["safety"]["danger"]["out_at"] and "문도 꼭 닫아" in res["state"]["dialog"]["temi_says"],
          "danger_out(안전 overlay 중) → out_at + '문도 꼭 닫아 줄래?' (SPEC 13.2)")
    # 안전 overlay 중 진행 cmd 는 400
    r = await s.http.post("/api/cmd", json={"role": "temi", "name": "give_up_toy", "payload": {"toy_id": "bear"}})
    check(r.status_code == 400, "안전 상황 중 진행 cmd 는 HTTP 400")
    mark = len(s.msgs)
    res = await s.cmd("sim", "door", {"door_id": "kitchen", "open": False})
    st = res["state"]
    check(st["overlay"] == "danger_door" and (st["safety"].get("danger") or {}).get("closed_at"),
          "door close → 닫힌 채 2초 확인 중 (overlay 유지, SPEC 13.3)", st["safety"].get("danger"))
    check(not any(r["action"] == "goto" for r in res["robot"]) and not any(e["kind"] == "say" for e in res["events"]),
          "닫힘 확인 중에는 이동·말 없음 (문 튕김 대비)")
    await s.wait_ws(lambda m: m["type"] == "robot" and m.get("action") == "goto" and m.get("location") == "toy_box1",
                    "WS 닫힘 확인 뒤 goto toy_box1", start=mark)
    st = await s.state()
    robots = [m for m in s.msgs[mark:] if m["type"] == "robot"]
    notified = s.events("notify", start=mark)
    check(st["overlay"] is None and st["phase"] == "quest_running", "2초 뒤 tick → overlay 해제, quest_running 복귀")
    check(st["call"]["status"] == "ended", "자동 통화 종료")
    check(st["active_quest_id"] == "q_toy" and quest(st, "q_toy")["status"] == "active", "q_toy 계속 active")
    check(f"다시 {toy(st, 'bear')['name']} 집으로 갈게" in st["dialog"]["temi_says"], "Temi '다시 (1번 장난감) 집으로 갈게'")
    check(st["dialog"]["temi_says"].startswith("잘했어! 나와 줘서 고마워."), "문 닫힘 칭찬과 바구니 복귀를 한 문장으로 (SPEC 13.3)")
    check([m["location"] for m in robots if m.get("action") == "goto"] == ["toy_box1"], "구조대 중에는 goto 한 번만 (return_to 이동 없음)",
          robots)
    check(any(e["level"] == "success" and "닫혔어요" in e["body"] for e in notified), "부모 알림 success '주방 안전문이 닫혔어요 (N초)'")
    check(st["safety"]["danger"] is None, "문 닫힘 → safety.danger 지움")

    # --- 때림 ×3 (10분 창) ---
    # 첫 충격은 toy_box1 로 가는 중(도착 보고 전)에 보낸다 — 서버 벽시계와 상관없이 움직일 때 기준(기본 6g 이상 세고 9g 이상 큰 충격)
    # 으로 본다 (SPEC 4.8). 도착 뒤에 보내면 직후 여유(기본 6초)가 지났는지에 따라 7.0g 가 1단계도 큰 충격도 된다.
    # 서버 .env 에 IMPACT_* 를 바꿨으면 아래 g 도 그 기준에 맞춘다.
    check(st["robot"]["moving_to"] == "toy_box1", "충격 전: toy_box1 로 가는 중 (움직일 때 기준)", st["robot"])
    res = await s.cmd("sim", "impact", {"g": 7.0})
    st = res["state"]
    check(st["overlay"] == "safety_hold" and st["safety"]["impact_stage"] == 1, "impact 1회 → safety_hold 1단계")
    check([r["action"] for r in res["robot"]] == ["stop", "backoff"], "robot stop + backoff", res["robot"])
    check("화났어" in st["dialog"]["temi_says"], "Temi '아야… 혹시 화났어?'")
    res = await s.cmd("temi", "impact_response", {"choice": "playing"})
    check(res["state"]["overlay"] is None, "impact_response → overlay 해제")
    await s.cmd("sim", "impact", {"g": 7.1})
    res = await s.cmd("sim", "impact", {"g": 7.2})
    st = res["state"]
    check(st["safety"]["safety_mode"] is True and st["overlay"] == "safety_hold", "impact 3회 → safety_mode")
    check(any(e["kind"] == "notify" and e["level"] == "danger" for e in res["events"]), "부모 알림 danger(안전 모드)")
    check("멈출게" in st["dialog"]["temi_says"], "Temi '잠깐 멈출게'")
    check(st["score"]["today"] == 0, "감점 없음")
    res = await s.cmd("temi", "impact_response", {"choice": "no"})
    check(res["state"]["safety"]["safety_mode"] is True, "안전 모드 중 응답해도 유지(2분 쿨다운)")

    # --- 안전 단어 ×2 (새 리셋: 사람 감지 필요) ---
    await s.reset("normal")
    await s.cmd("temi", "child_detected")
    mark = len(s.msgs)
    res = await s.cmd("sim", "mic_text", {"text": "살려주세요"})
    st = res["state"]
    check(len(st["safety"]["safety_word_hits"]) == 1 and st["overlay"] is None, "안전 단어 1회 → 기록만, overlay 없음")
    check(any(e["kind"] == "safety_word_hint" for e in res["events"]), "safety_word_hint 이벤트(작은 글씨)")
    check(not any(e["kind"] == "say" for e in res["events"]), "1회는 크게 말하지 않음")
    res = await s.cmd("sim", "mic_text", {"text": "살려주세요"})
    st = res["state"]
    check(st["overlay"] == "emergency", "안전 단어 2회 → overlay emergency")
    em = st["safety"]["emergency"]
    check(em["active"] is True and em["stage"] == 1, "emergency stage 1 (연결 중)")
    await s.wait_ws(lambda m: m["type"] == "event" and m["event"].get("kind") == "emergency" and m["event"].get("stage") == 1,
                    "WS emergency stage 1", start=mark)
    check(st["robot"]["remote_connected"] is False, "원격 연결 차단")
    check(not any("112" in n["body"] or "안전 단어" in n["title"] for n in st["parent"]["notifications"]), "부모 앱에 신고 알림 없음")
    r = await s.http.post("/api/cmd", json={"role": "parent", "name": "remote_connect", "payload": {"on": True}})
    check(r.status_code == 400, "긴급 중 remote_connect 는 HTTP 400")
    res = await s.cmd("caller", "call_answer", {"accept": True})
    st = res["state"]
    check(st["safety"]["emergency"]["stage"] == 2 and st["safety"]["emergency"]["connected"] is True, "112 역할 받음 → stage 2")
    check("연결됐어" in st["dialog"]["temi_says"], "Temi '연결됐어'")
    res = await s.cmd("caller", "end_emergency")
    st = res["state"]
    check(st["overlay"] is None and st["safety"]["emergency"]["active"] is False, "end_emergency → overlay 해제")
    check(st["phase"] in ("greeting", "quest_select", "idle"), f"통화 종료 뒤 phase={st['phase']}")


# ============================================================ E. 팀 피드백 (SPEC 10)
async def flow_feedback(s: Smoke) -> None:
    print("\n[E] 피드백: 아주 조금만 / 같이 골라보자 / 엄마→아빠→영상 메시지 / 전화 제안 / 카메라 프레임")
    await s.reset("normal")
    await s.cmd("temi", "child_detected")
    await s.cmd("temi", "set_mood", {"mood": "good"})
    await s.cmd("temi", "supplies_choose", {"how": "none"})
    # 그냥 싫어 → 딱 1마리만 → 여기까지
    await s.cmd("temi", "refuse")
    res = await s.cmd("temi", "refusal_reason", {"reason": "just_no"})
    st = res["state"]
    check(st["refusal"]["mode"] == "tiny" and len(st["refusal"]["tiny"]["options"]) == 3, "그냥 싫어 → '그런 날도 있어' 3택")
    res = await s.cmd("temi", "refusal_tiny", {"option": "one"})
    qid = res["state"]["active_quest_id"]
    check(res["state"]["overlay"] is None and quest(res["state"], qid)["mini"]["kind"] == "one", f"딱 하나만 → {qid} 시작")
    await s.cmd("temi", "robot_arrived", {"location": "toy_box1"})
    res = await s.rfid("bear")
    check(any(c.get("cmd") == "finish_partial" for c in res["state"]["dialog"]["choices"]), "하나 끝 → '여기까지 할까?' 선택지")
    res = await s.cmd("temi", "finish_partial", {"reason": "하기 싫다고 해서 조금만 했어요"})
    check(quest(res["state"], "q_toy")["status"] == "partial" and quest(res["state"], "q_toy")["points_earned"] == 10, "여기까지 → 부분 완료 10점")
    # 뭐부터 할지 모르겠어 → 같이 골라보자
    await s.cmd("temi", "refuse")
    res = await s.cmd("temi", "refusal_reason", {"reason": "dont_know"})
    st = res["state"]
    check(st["refusal"]["mode"] == "pick" and st["refusal"]["pick"]["recommended"] == "q_book", "뭐부터 → 같이 골라보자(남은 것 추천)")
    res = await s.cmd("temi", "refusal_pick", {"quest_id": "q_book"})
    check(res["state"]["active_quest_id"] == "q_book" and res["state"]["overlay"] is None, "골라서 바로 시작")
    # 전화 제안 → 엄마 거절 → 아빠 거절 → 영상 메시지
    res = await s.cmd("temi", "child_say", {"text": "엄마가 이 책 다른 데 두라고 했는데"})
    check(bool(res["state"]["dialog"]["pending_offer"]), "엄마 얘기 → '전화해서 물어볼까?' 제안")
    res = await s.cmd("temi", "child_say", {"text": "응"})
    check(res["state"]["call"]["status"] == "ringing" and res["state"]["call"]["with"] == "엄마", "응 → 엄마에게 발신")
    res = await s.cmd("parent", "call_answer", {"accept": False})
    check(res["state"]["call"]["with"] == "아빠" and res["state"]["call"]["status"] == "ringing", "엄마 거절 → 아빠에게")
    res = await s.cmd("parent", "call_answer", {"accept": False})
    check(res["state"]["call"]["status"] == "message", "아빠 거절 → 영상 메시지 단계")
    await s.cmd("temi", "message_record", {"action": "start"})
    await s.cmd("sim", "mic_text", {"text": "엄마 아빠 나 책 읽었어"})
    res = await s.cmd("temi", "message_record", {"action": "send"})
    m = res["state"]["parent"]["messages"][0]
    check(m["text"] == "엄마 아빠 나 책 읽었어" and m["video"] is True, "녹화 중 말 → 메시지로 저장", m)
    # 카메라 프레임 (Pi 웹캠 경로)
    jpeg = bytes.fromhex("ffd8ffe000104a46494600010100000100010000ffd9")
    r = await s.http.post("/api/camera/frame", content=jpeg, headers={"Content-Type": "image/jpeg", "X-Device-Token": "change-this-token"})
    check(r.status_code == 200, "POST /api/camera/frame → 200", r.text)
    r = await s.http.get("/api/camera/latest.jpg")
    check(r.status_code == 200 and r.headers.get("content-type") == "image/jpeg", "GET /api/camera/latest.jpg → 200")


# ============================================================ F. 말로 시키기 (SPEC 12)
async def flow_voice(s: Smoke) -> None:
    print("\n[F] 말로 시키기(SPEC 12): 거실로 가 → 도착 / 입구 갔다가 다시 와 → here 도착 / 순찰 1·2·3번 / 멈춰 / 퀘스트 중 이동 거절 / 남은 거")
    await s.reset("normal")
    mark = len(s.msgs)
    res = await s.cmd("sim", "mic_text", {"text": "거실로 가"})
    st = res["state"]
    check(st["robot"]["task"]["kind"] == "go" and st["robot"]["moving_to"] == "living", "거실로 가 → task go · moving_to living", st["robot"])
    await s.wait_ws(lambda m: m["type"] == "robot" and m.get("action") == "goto" and m.get("location") == "living", "WS robot goto living", start=mark)
    res = await s.cmd("temi", "robot_arrived", {"location": "living"})
    check(res["state"]["dialog"]["temi_says"] == "거실이야!" and res["state"]["robot"]["task"] is None, "도착 → '거실이야!'")
    mark = len(s.msgs)
    res = await s.cmd("sim", "mic_text", {"text": "입구로 갔다가 다시 와"})
    check(res["state"]["robot"]["task"]["kind"] == "go_and_back", "갔다가 다시 와 → task go_and_back")
    await s.wait_ws(lambda m: m["type"] == "robot" and m.get("action") == "mark_here", "WS robot mark_here", start=mark)
    mark = len(s.msgs)
    res = await s.cmd("temi", "robot_arrived", {"location": "entrance"})
    check(res["state"]["robot"]["moving_to"] == "here", "입구 도착 → 아까 그 자리로 (moving_to here)")
    await s.wait_ws(lambda m: m["type"] == "robot" and m.get("action") == "goto_mark", "WS robot goto_mark", start=mark)
    res = await s.cmd("temi", "robot_arrived", {"location": "here"})
    st = res["state"]
    check(st["dialog"]["temi_says"] == "다녀왔어!" and st["robot"]["task"] is None and st["robot"]["location"] == "living",
          "here 도착 → '다녀왔어!' · 위치는 출발한 거실", st["robot"])
    # SPEC 12.6 여러 곳을 순서대로 (route): 규칙으로 바로 → 도착마다 다음 곳 · 실패한 곳은 건너뛰기 · 순찰 끝
    mark = len(s.msgs)
    res = await s.cmd("sim", "mic_text", {"text": "장난감 1번, 2번, 3번 순서대로 순찰 돌아줘"})
    t = res["state"]["robot"]["task"] or {}
    check(t.get("kind") == "route" and t.get("stops") == ["toy_box1", "toy_box2", "toy_box3"]
          and res["state"]["dialog"]["temi_says"] == "응! 1번, 2번, 3번 바구니 순서대로 돌게!", "순찰 돌아줘 → task route 1·2·3번", t)
    await s.wait_ws(lambda m: m["type"] == "robot" and m.get("action") == "goto" and m.get("location") == "toy_box1", "WS robot goto toy_box1", start=mark)
    mark = len(s.msgs)
    res = await s.cmd("temi", "robot_arrived", {"location": "toy_box1"})
    check(res["state"]["dialog"]["temi_says"] == "1번 바구니 확인!" and res["state"]["robot"]["moving_to"] == "toy_box2",
          "1번 도착 → '1번 바구니 확인!' + 2번으로", res["state"]["robot"])
    await s.wait_ws(lambda m: m["type"] == "robot" and m.get("action") == "goto" and m.get("location") == "toy_box2", "WS robot goto toy_box2", start=mark)
    res = await s.cmd("temi", "robot_failed", {"location": "toy_box2", "reason": "timeout"})
    check(res["state"]["dialog"]["temi_says"] == "2번 바구니에는 못 갔어. 다음으로 갈게." and res["state"]["robot"]["moving_to"] == "toy_box3",
          "2번 실패 → 건너뛰고 3번으로", res["state"]["dialog"]["temi_says"])
    res = await s.cmd("temi", "robot_arrived", {"location": "toy_box3"})
    check(res["state"]["dialog"]["temi_says"] == "3번 바구니 확인! 순찰 끝!" and res["state"]["robot"]["task"] is None, "3번 도착 → 순찰 끝")
    r = await s.http.post("/api/cmd", json={"role": "parent", "name": "remote_goto", "payload": {"location": "here"}})
    check(r.status_code == 400 and "모르는 위치" in r.text, "부모 원격 이동에 here 는 없다 → 400 모르는 위치", r.text[:200])
    await s.cmd("sim", "mic_text", {"text": "이리 와"})
    mark = len(s.msgs)
    res = await s.cmd("sim", "mic_text", {"text": "멈춰"})
    check(res["state"]["robot"]["task"] is None, "멈춰 → task 지움")
    await s.wait_ws(lambda m: m["type"] == "robot" and m.get("action") == "stop", "WS robot stop", start=mark)
    await s.cmd("temi", "child_detected")
    await s.cmd("temi", "set_mood", {"mood": "good"})
    await s.cmd("temi", "supplies_choose", {"how": "none"})
    res = await s.cmd("sim", "mic_text", {"text": "남은 거 뭐 있어"})
    check("남았어" in res["state"]["dialog"]["temi_says"], "남은 거 뭐 있어 → 남은 퀘스트 답", res["state"]["dialog"]["temi_says"])
    await s.cmd("temi", "choose_quest", {"quest_id": "q_toy"})
    await s.cmd("temi", "start_quest", {"quest_id": "q_toy"})
    await s.cmd("temi", "robot_arrived", {"location": "toy_box1"})
    res = await s.cmd("sim", "mic_text", {"text": "거실로 가"})
    said = " ".join(e.get("text", "") for e in res.get("events", []) if e.get("kind") == "say")
    # 거절 말은 말로만 하고 화면의 퀘스트 안내(temi_says)는 그대로 둔다 ('다시 말해 줘'가 안내를 다시 말하게)
    check(res["state"]["robot"]["task"] is None and "하는 중이라 여기 있을게" in said
          and toy(res["state"], "bear")["name"] in res["state"]["dialog"]["temi_says"], "퀘스트 중 이동 → 거절 (안내는 화면에 남음)", said)
    h = res["state"]["dialog"]["history"]
    check(len(h) <= 8 and h[-1]["who"] == "temi", "dialog.history 최근 8개 이하", len(h))
    res = await s.cmd("sim", "mic_text", {"text": "다시 말해 줘"})
    said = " ".join(e.get("text", "") for e in res.get("events", []) if e.get("kind") == "say")
    check(toy(res["state"], "bear")["name"] in said, "다시 말해 줘 → 퀘스트 안내를 다시", said)


# ============================================================ G. 일상 대화·실제 통화 (SPEC 14·15)
async def flow_chat_call(s: Smoke) -> None:
    print("\n[G] 일상 대화·실제 통화(SPEC 14·15): 날씨 / 시각 / 말로 전화 / call_native")
    await s.reset("normal")
    res = await s.cmd("sim", "weather_refresh")
    w = res["state"]["weather"]
    check(w["status"] == "ok" and w["now"] and w["updated_at"], "weather_refresh → weather.status ok", w)
    res = await s.cmd("sim", "mic_text", {"text": "오늘 날씨 어때?"})
    said = res["state"]["dialog"]["temi_says"]
    check(said.startswith("오늘은 ") and "도" in said, "오늘 날씨 어때? → 규칙 날씨 대답", said)
    res = await s.cmd("sim", "mic_text", {"text": "지금 몇 시야?"})
    check(res["state"]["dialog"]["temi_says"].startswith("지금은 "), "지금 몇 시야? → 시각 대답", res["state"]["dialog"]["temi_says"])
    r = await s.http.post("/api/cmd", json={"role": "sim", "name": "svc_weather_update", "payload": {"error": "x"}})
    check(r.status_code == 400, "svc_weather_update 는 외부에서 못 보냄 → 400", r.text[:200])
    # 말로 전화 걸기 → 실제 통화 상태
    await s.cmd("temi", "child_detected")
    await s.cmd("temi", "set_mood", {"mood": "good"})
    await s.cmd("temi", "supplies_choose", {"how": "none"})
    mark = len(s.msgs)
    res = await s.cmd("sim", "mic_text", {"text": "엄마한테 전화해 줘"})
    c = res["state"]["call"]
    check(c["status"] == "ringing" and c["with"] == "엄마" and res["state"]["dialog"]["pending_offer"] is None,
          "엄마한테 전화해 줘 → 제안 없이 바로 엄마에게", c)
    ra = await s.wait_ws(lambda m: m["type"] == "robot" and m.get("action") == "call", "WS robot call", start=mark)
    check(ra.get("who") == "엄마" and ra.get("slot") == "parent" and ra.get("attempt") == c["attempt"] and "contact" in ra,
          "robot call {who, slot, contact, attempt}", ra)
    res = await s.cmd("temi", "call_native", {"state": "dialing", "session": "smoke-1", "attempt": c["attempt"]})
    check(res["state"]["call"]["native"]["state"] == "dialing", "call_native dialing → native.dialing")
    r = await s.http.post("/api/cmd", json={"role": "parent", "name": "call_answer", "payload": {"accept": True}})
    check(r.status_code == 400 and "temi 앱" in r.text, "실제 통화 중 부모 웹앱 받기 → 400", r.text[:200])
    res = await s.cmd("temi", "call_native", {"state": "STARTED", "session": "smoke-1"})
    check(res["state"]["call"]["status"] == "connected" and res["state"]["call"]["native"]["state"] == "connected",
          "STARTED → connected (실제 통화)")
    res = await s.cmd("temi", "call_native", {"state": "ENDED", "session": "smoke-1"})
    check(res["state"]["call"]["status"] == "ended" and res["state"]["overlay"] is None, "ENDED → 통화 끝")
    # 거절 → 다음 사람
    res = await s.cmd("temi", "call_parent")
    att = res["state"]["call"]["attempt"]
    await s.cmd("temi", "call_native", {"state": "dialing", "session": "smoke-2", "attempt": att})
    mark = len(s.msgs)
    res = await s.cmd("temi", "call_native", {"state": "DECLINED", "session": "smoke-2"})
    check(res["state"]["call"]["with"] == "아빠" and res["state"]["call"]["status"] == "ringing", "DECLINED → 아빠에게")
    ra = await s.wait_ws(lambda m: m["type"] == "robot" and m.get("action") == "call", "WS robot call (아빠)", start=mark)
    check(ra.get("who") == "아빠" and ra.get("slot") == "second" and ra.get("attempt") == att + 1, "아빠 단계 robot call", ra)
    await s.cmd("parent", "end_call")


# ============================================================ H. 팀원 체크리스트 피드백 (SPEC 16)
def _says(res: dict) -> list[str]:
    return [e.get("text", "") for e in res.get("events", []) if e.get("kind") == "say"]


def _offer_payloads(st: dict) -> list[dict]:
    return [c.get("payload") for c in st["dialog"]["choices"] if c.get("cmd") == "offer_answer"]


async def flow_feedback_1116(s: Smoke) -> None:
    print("\n[H] 체크리스트 피드백(SPEC 16): 이유 없는 거절 / 퀘스트 제안 '응' / 안전 단어 띠 / wake_heard → look turn / client_log / health.lan")
    # --- 16.8 client_log: 상태를 바꾸지 않고 방송도 하지 않는다 (리셋 직후 — tick 이 상태를 바꿀 일이 없을 때)
    await s.reset("normal")
    before = {k: v for k, v in (await s.state()).items() if k not in ("now", "now_iso", "day")}
    mark = len(s.msgs)
    res = await s.cmd("temi", "client_log", {"kind": "listen_state", "data": {"on": False, "reason": "moving"}})
    check(res.get("ok") is True and res.get("events") == [] and res.get("robot") == [], "client_log → ok · 이벤트·로봇 동작 없음")
    after = {k: v for k, v in (await s.state()).items() if k not in ("now", "now_iso", "day")}
    check(before == after, "client_log 는 상태를 바꾸지 않음")
    await asyncio.sleep(0.2)
    check(not any(m["type"] in ("state", "event", "robot") for m in s.msgs[mark:]), "client_log 는 방송하지 않음", s.msgs[mark:][:2])
    r = await s.http.post("/api/cmd", json={"role": "parent", "name": "client_log", "payload": {"kind": "x", "data": {}}})
    check(r.status_code == 400, "parent 의 client_log → 400", r.text[:200])
    r = await s.http.post("/api/cmd", json={"role": "temi", "name": "client_log", "payload": {"kind": "x", "data": "글자"}})
    check(r.status_code == 400, "data 가 객체가 아닌 client_log → 400", r.text[:200])

    # --- 16.2 고르기 진입 → 퀘스트를 이름으로 제안
    await s.cmd("temi", "child_detected")
    await s.cmd("temi", "robot_arrived", {"location": "entrance"})
    await s.cmd("temi", "set_mood", {"mood": "good"})
    res = await s.cmd("temi", "supplies_choose", {"how": "none"})
    st = res["state"]
    o = st["dialog"]["pending_offer"] or {}
    check(o.get("kind") == "quest" and o.get("quest_id") == "q_toy" and o.get("declined") == []
          and st["dialog"]["temi_says"].endswith("장난감 구조대부터 해볼까?"), "고르기 진입 → 이름으로 제안(pending_offer kind quest)", st["dialog"])
    check(_offer_payloads(st) == [{"accept": True}, {"accept": False}], "제안 버튼 offer_answer 응/다른 거", st["dialog"]["choices"])

    # --- 16.1 이유 없는 "하기 싫어": 이유만 묻고(말 한 번, LLM 없음) 화면이 넘어가지 않는다
    calls = st["llm"]["calls"]
    res = await s.cmd("sim", "mic_text", {"text": "하기 싫어"})
    st = res["state"]
    check(_says(res) == ["오늘은 하기 싫어? 괜찮아, 이유를 알려 줄래?"], "하기 싫어 → 말은 이유 질문 한 번", _says(res))
    check(st["overlay"] == "refusal" and st["refusal"]["mode"] is None and st["llm"]["calls"] == calls,
          "거절 화면에서 기다림(mode null) · LLM 호출 없음", {"mode": st["refusal"]["mode"], "calls": st["llm"]["calls"]})
    check(st["dialog"]["pending_offer"] is None and not _offer_payloads(st), "거절 화면이 열리면 퀘스트 제안은 지움")
    # 리뷰 뒤 보강: 이유도 거절도 아닌 말("음")은 화면을 넘기지 않는다 (LLM 없음, 버튼 그대로)
    res = await s.cmd("sim", "mic_text", {"text": "음"})
    st = res["state"]
    check(st["overlay"] == "refusal" and st["refusal"]["mode"] is None and st["llm"]["calls"] == calls
          and _says(res) == ["응, 천천히 말해 줘. 버튼을 눌러도 돼."]
          and [c["payload"].get("reason") for c in st["dialog"]["choices"]] == ["tired", "dont_know", "just_no"],
          "이유 화면의 군말('음') → 화면 그대로 · LLM 호출 없음", {"mode": st["refusal"]["mode"], "says": _says(res)})
    res = await s.cmd("temi", "refusal_reason", {"reason": "just_no"})
    check(res["state"]["refusal"]["mode"] == "tiny" and len(_says(res)) == 1, "이유 버튼(그냥 싫어) → 아주 조금만 화면")
    await s.cmd("temi", "refusal_tiny", {"option": "later"})
    res = await s.cmd("temi", "break_done")
    st = res["state"]
    check(st["phase"] == "quest_select" and (st["dialog"]["pending_offer"] or {}).get("quest_id") == "q_toy"
          and len(_says(res)) == 1, "쉬는 시간 끝 → 다시 이름으로 제안", st["dialog"]["temi_says"])
    res = await s.cmd("sim", "mic_text", {"text": "피곤해서 하기 싫어"})
    check(res["state"]["phase"] == "break" and len(_says(res)) == 1, "이유 있는 거절(피곤) → 말 한 번에 쉬는 시간", _says(res))
    await s.cmd("temi", "break_done")

    # --- 16.2 "남은 거 뭐 있어?" → 제안 → "다른 거" → 다음 후보 → "응"으로 시작 (팀원 메모 K8)
    res = await s.cmd("sim", "mic_text", {"text": "남은 거 뭐 있어?"})
    st = res["state"]
    first = (st["dialog"]["pending_offer"] or {}).get("quest_id")
    check("남았어" in st["dialog"]["temi_says"] and st["dialog"]["temi_says"].endswith("해볼까?") and first,
          "남은 거 뭐 있어? → 이름·점수 + 제안", st["dialog"]["temi_says"])
    res = await s.cmd("sim", "mic_text", {"text": "다른 거"})
    o = res["state"]["dialog"]["pending_offer"] or {}
    check(o.get("quest_id") not in (None, first) and o.get("declined") == [first] and _says(res)[0].startswith("그럼 "),
          "다른 거 → 다음 후보 제안", o)
    second = o.get("quest_id")
    calls = res["state"]["llm"]["calls"]
    res = await s.cmd("sim", "mic_text", {"text": "응"})
    st = res["state"]
    check(st["phase"] == "quest_running" and st["active_quest_id"] == second and quest(st, second)["self_started"] is True
          and st["dialog"]["pending_offer"] is None and st["llm"]["calls"] == calls, "응 → 제안한 퀘스트 시작(LLM 없음)", st["active_quest_id"])

    # --- 16.3 안전 단어: 감지기가 꺼져 있으면(실기기) 귀가 맞이 전에도 센다 · 1회 → word_prompt_until · 2회 → 긴급
    await s.reset("normal")
    res = await s.cmd("temi", "person_sensor", {"available": False})
    check(res["state"]["safety"]["person_sensor"] == "off", "person_sensor {available:false} → off")
    # 리뷰 뒤 보강: 시뮬레이터 「사람 감지」가 기기가 알린 off 를 덮지 않는다 → 리셋 뒤(귀가 맞이 전)에도 안전 단어를 센다
    await s.cmd("sim", "person_detected", {"present": True})
    st = await s.reset("normal")
    check(st["safety"]["person_sensor"] == "off" and st["safety"]["person_present"] is False,
          "off → sim 사람 감지 → 리셋: person_sensor 는 off 그대로", st["safety"])
    res = await s.cmd("sim", "mic_text", {"text": "살려주세요"})
    sf = res["state"]["safety"]
    check(len(sf["safety_word_hits"]) == 1 and sf["word_prompt_until"] and res["state"]["overlay"] is None and not _says(res),
          "안전 단어 1회 → word_prompt_until(20초) · 말 없음", sf)
    check(any(e["kind"] == "safety_word_hint" for e in res["events"]), "safety_word_hint 이벤트 그대로")
    res = await s.cmd("sim", "mic_text", {"text": "살려줘요"})
    sf = res["state"]["safety"]
    check(res["state"]["overlay"] == "emergency" and sf["emergency"]["active"] and sf["word_prompt_until"] is None,
          "안전 단어 2회 → 긴급 · word_prompt_until 지움", sf)
    await s.cmd("caller", "end_emergency")
    r = await s.http.post("/api/cmd", json={"role": "parent", "name": "person_sensor", "payload": {"available": True}})
    check(r.status_code == 400, "parent 의 person_sensor → 400", r.text[:200])

    # --- 16.4 wake_heard → look turn (실험)
    st = await s.reset("normal")
    check(st["safety"]["person_sensor"] == "off" and st["robot"]["wake"] is None, "리셋: person_sensor 는 이어 가고 robot.wake 는 지움")
    res = await s.cmd("temi", "wake_heard", {"direction": 630})
    check(res["state"]["robot"]["wake"]["direction"] == 270, "wake_heard 630 → 270도로 정규화", res["state"]["robot"]["wake"])
    mark = len(s.msgs)
    res = await s.cmd("sim", "mic_text", {"text": "날 봐"})
    ra = await s.wait_ws(lambda m: m["type"] == "robot" and m.get("action") == "look", "WS robot look", start=mark)
    check(ra.get("turn") in (-90, 90) and _says(res) == ["응, 보고 있어!"], "날 봐 → look turn ±90(LOOK_DIR_SIGN) · '응, 보고 있어!'", ra)
    check((res["state"]["robot"]["task"] or {}).get("turn") == ra.get("turn"), "robot.task look 에 turn")
    await s.cmd("sim", "mic_text", {"text": "멈춰"})
    mark = len(s.msgs)
    res = await s.cmd("sim", "mic_text", {"text": "날 봐"})
    ra = await s.wait_ws(lambda m: m["type"] == "robot" and m.get("action") == "look", "WS robot look (방향 모름)", start=mark)
    check("turn" in ra and ra["turn"] is None, "한 번 쓴 방향으로 또 돌지 않음 → turn null", ra)
    r = await s.http.post("/api/cmd", json={"role": "temi", "name": "wake_heard", "payload": {"direction": "abc"}})
    check(r.status_code == 400, "wake_heard 숫자가 아니면 400", r.text[:200])

    # --- 16.7 /api/health.lan
    r = await s.http.get("/api/health")
    lan = r.json().get("lan") or {}
    keys = {"ip", "parent_url", "temi_url", "sim_url"}
    check(set(lan) - {"note"} == keys, "health.lan = {ip, parent_url, temi_url, sim_url} (+ note)", lan)
    if lan.get("ip"):
        check(lan["ip"] in lan["parent_url"] and lan["parent_url"].endswith("/parent/") and lan["temi_url"].endswith("/temi/")
              and lan["sim_url"].endswith("/sim/") and "note" not in lan, f"health.lan 주소: {lan['parent_url']}", lan)
    else:
        # 서버가 127.0.0.1 에만 묶여 있으면(--host 없이 띄움) 열리지 않는 주소를 주지 않고 note 로 알린다 (SPEC 16 리뷰 뒤 보강)
        check(all(lan.get(k) is None for k in keys) and lan.get("note") in (None, "loopback_only"),
              f"health.lan: 주소를 모르거나 이 컴퓨터에서만 열려 있으면 모두 null (note={lan.get('note')})", lan)


async def flow_push_away(s: Smoke) -> None:
    """SPEC 18 "뒤로 가"·"저리 가"·"너 싫어": 물러나기(backoff)·공감 말·10분 안 3번이면 부모 알림."""
    await s.reset("normal")
    mark = len(s.msgs)
    res = await s.cmd("sim", "mic_text", {"text": "저리 가"})
    await s.wait_ws(lambda m: m["type"] == "robot" and m.get("action") == "backoff", "WS robot backoff", start=mark)
    check(_says(res) == ["알겠어, 조금 떨어져 있을게. 필요하면 불러 줘."] and res["state"]["dialog"]["listening"] is True,
          "저리 가 → backoff · 떨어져 있을게 · 듣기 켬", _says(res))
    res = await s.cmd("sim", "mic_text", {"text": "뒤로 가"})
    check([r["action"] for r in res["robot"]] == ["backoff"] and _says(res) == ["응, 뒤로 갈게!"], "뒤로 가 → backoff", res["robot"])
    calls = res["state"]["llm"]["calls"]
    res = await s.cmd("sim", "mic_text", {"text": "너 싫어"})
    st = res["state"]
    check(res["robot"] == [] and _says(res)[0].startswith("그랬구나") and st["overlay"] is None and st["llm"]["calls"] == calls,
          "너 싫어 → 움직이지 않고 공감(거절 화면·LLM 없음)", _says(res))
    res = await s.cmd("sim", "mic_text", {"text": "저리 가 너 싫어"})
    st = res["state"]
    check(any(n["title"] == "기분 확인" for n in st["parent"]["notifications"]) and len(st["dialog"]["push_away"]) == 3,
          "저리 가·싫어 3번 → 부모 알림 '기분 확인'", st["dialog"]["push_away"])
    res = await s.cmd("sim", "mic_text", {"text": "뒤로 돌아"})
    check(any(r["action"] == "turn" and r.get("deg") == 180 for r in res["robot"]), "뒤로 돌아 → 그대로 turn 180", res["robot"])
    res = await s.cmd("sim", "mic_text", {"text": "저리 가라고 했잖아"})
    check("backoff" in [r["action"] for r in res["robot"]], "되풀이하는 '저리 가라고 했잖아' → backoff (지난 일로 보지 않음)", res["robot"])


GAME_HANDS = ("rock", "scissors", "paper")
GAME_KEYS = {"kind", "stage", "round", "score", "last", "attacker", "idle_since"}
GAME_BEATS = {"rock": "scissors", "scissors": "paper", "paper": "rock"}


async def flow_game(s: Smoke) -> None:
    """SPEC 19 가위바위보: 규칙으로 시작(LLM 없음) · Temi 손은 판정 전엔 상태·방송에 없다 · 판정이 맞다 · 그만 → 끝."""
    print("\n[J] 가위바위보 미니 게임(SPEC 19): 시작 / 숨은 Temi 손 / 판정 / 끝")
    await s.reset("normal")
    mark = len(s.msgs)
    res = await s.cmd("sim", "mic_text", {"text": "가위바위보 하자"})
    st = res["state"]
    g = st["game"] or {}
    check(set(g) == GAME_KEYS and g.get("kind") == "rps" and g.get("round") == 0 and g.get("last") is None,
          "가위바위보 하자 → game(SPEC 19.2 모양, 0판)", g)
    check(st["dialog"]["listening"] is True and _says(res) and _says(res)[0].startswith("좋아, 가위바위보!"), "시작 말 · 듣기 켬", _says(res))
    snap = await s.state()
    check("_private" not in snap and not any(h in json.dumps(snap["game"]) for h in GAME_HANDS),
          "/api/state 에 Temi 손 없음 (판정 전)", snap["game"])
    res = await s.cmd("sim", "mic_text", {"text": "가위"})
    g = res["state"]["game"] or {}
    last = g.get("last") or {}
    temi = last.get("temi")
    want = "draw" if temi == "scissors" else "child" if GAME_BEATS["scissors"] == temi else "temi"
    check(last.get("child") == "scissors" and temi in GAME_HANDS and last.get("result") == want and g.get("round") == 1,
          "가위 → 판정 (Temi 손은 last.temi 로만 공개)", last)
    check(g.get("score") == {"child": int(want == "child"), "temi": int(want == "temi")}, "점수", g.get("score"))
    check(bool(_says(res)) and _says(res)[0].startswith("나는 ") and _says(res)[0].endswith("한 판 더?"), "결과 말", _says(res))
    await asyncio.sleep(0.2)
    states = [m["state"] for m in s.msgs[mark:] if m["type"] == "state"]
    check(bool(states) and not any("_private" in x for x in states), "WS 방송 상태에 숨은 값 없음")
    res = await s.cmd("sim", "mic_text", {"text": "그만"})
    check(res["state"]["game"] is None and bool(_says(res)) and _says(res)[0].startswith("재밌었다!"), "그만 → 게임 끝 · 점수 말", _says(res))
    # 리뷰 뒤 보강: 묵찌빠 중의 "가위바위보" 외침은 게임을 바꾸지 않는다 · "더 안 할래"는 퀘스트 거절이 아니라 게임 끝
    res = await s.cmd("sim", "mic_text", {"text": "묵찌빠 하자"})
    check((res["state"]["game"] or {}).get("kind") == "mjb", "묵찌빠 하자 → 묵찌빠", res["state"]["game"])
    res = await s.cmd("sim", "mic_text", {"text": "가위바위보!"})
    g = res["state"]["game"] or {}
    check(g.get("kind") == "mjb" and g.get("round") == 0 and not any(x.startswith("좋아, 가위바위보!") for x in _says(res)),
          "묵찌빠 중 '가위바위보!' → 묵찌빠 그대로 (다음 판 부르기)", (g, _says(res)))
    res = await s.cmd("sim", "mic_text", {"text": "더 안 할래"})
    st = res["state"]
    check(st["game"] is None and st["overlay"] is None and st["refusal"]["count"] == 0, "더 안 할래 → 게임 끝 (거절 화면 아님)",
          (st["overlay"], _says(res)))


async def main() -> int:
    ap = argparse.ArgumentParser(description="하원 퀘스트 Temi · 통합 스모크")
    ap.add_argument("--base", default="http://127.0.0.1:8010", help="서버 주소 (기본 http://127.0.0.1:8010)")
    args = ap.parse_args()

    try:
        async with Smoke(args.base) as s:
            r = await s.http.get("/api/health")
            h = r.json()
            print(f"서버 {args.base} · llm={h['llm']['provider']}/{h['llm']['status']} · clients={h['clients']}")
            for p in ("/temi/", "/parent/", "/sim/", "/shared/ws.js", "/shared/tokens.css"):
                rr = await s.http.get(p)
                check(rr.status_code == 200, f"GET {p} → 200")
            for p in ("/temi/app.js", "/parent/app.js", "/sim/app.js"):
                rr = await s.http.get(p)
                check("TemiQuestClient.connect" in rr.text, f"{p} 가 TemiQuestClient.connect 사용")
            await flow_normal(s)
            await flow_occlusion(s)
            await flow_missing_toy(s)
            await flow_safety(s)
            await flow_feedback(s)
            await flow_voice(s)
            await flow_chat_call(s)
            await flow_feedback_1116(s)
            await flow_push_away(s)
            await flow_game(s)
            await s.reset("normal")
    except SmokeError as e:
        print(f"\n중단: {e}")
    except Exception as e:  # 연결 실패 등
        print(f"\n오류: {type(e).__name__}: {e}")
        FAILED.append(f"{type(e).__name__}: {e}")

    print(f"\n통과 {len(PASSED)} · 실패 {len(FAILED)}")
    for f in FAILED:
        print(f"  - {f}")
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
