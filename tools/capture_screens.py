"""하원 퀘스트 Temi PoC 화면을 헤드리스 크롬(CDP)으로 장면별 캡처한다.

서버(기본 http://127.0.0.1:8010, LLM mock)를 REST로 조작해 상태를 만든 뒤 화면을 찍는다.
Temi 화면: 1280x800 @1.5x, 빈 TemiBridge 주입(개발 바·시뮬 토스트 없음, 로봇 도착은 REST로 보냄).
부모 앱: 데스크톱 프레임 모드 @2x 후 배경 여백을 잘라 휴대폰 프레임만 남긴다.

실행: 서버를 8010에 띄운 뒤 (cd poc/server && .venv/bin/uvicorn app.main:app --port 8010)
      poc/server/.venv/bin/python poc/tools/capture_screens.py [출력폴더]
필요: Google Chrome(macOS 기본 경로), 서버 venv의 httpx·websockets·Pillow. 실행하면 서버 상태를 여러 번 reset 한다.
"""
import asyncio, base64, json, os, subprocess, sys, time
from pathlib import Path

import httpx
import websockets
from PIL import Image, ImageChops

BASE = os.environ.get("BASE", "http://127.0.0.1:8010")
# 페이지 주소 뒤에 붙일 쿼리. 예: URL_QUERY="flexgap=off" → 오래된 웹뷰용 대체 CSS 로 강제 (호환 비교용)
URL_QUERY = os.environ.get("URL_QUERY", "")
Q = ("?" + URL_QUERY) if URL_QUERY else ""
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "docs" / "screenshots")
OUT.mkdir(parents=True, exist_ok=True)
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PORT = 9333
PROFILE = OUT.parent / "chrome-profile-capture"
TOKEN = {"X-Device-Token": "change-this-token"}
http = httpx.Client(base_url=BASE, timeout=30)
manifest = []


def cmd(role, name, payload=None):
    r = http.post("/api/cmd", json={"role": role, "name": name, "payload": payload or {}})
    if r.status_code != 200:
        print(f"  ! cmd {role}/{name} -> {r.status_code} {r.text[:160]}")
    return r


def dev(path, body):
    r = http.post(f"/api/device/{path}", json=body, headers=TOKEN)
    if r.status_code != 200:
        print(f"  ! device {path} -> {r.status_code} {r.text[:160]}")
    return r


def state():
    return http.get("/api/state").json()


def reset(scenario="normal"):
    http.post(f"/api/reset?scenario={scenario}")


def arrive():
    """빈 브리지는 이동 완료를 보내지 않으므로, 이동 중이면 도착을 대신 보고한다."""
    loc = (state().get("robot") or {}).get("moving_to")
    if loc:
        cmd("temi", "robot_arrived", {"location": loc})


def tag(toy_id):
    return next(t["tag_uid"] for t in state()["toys"] if t["id"] == toy_id)


def rfid(box, toy_id, present=True):
    return dev("rfid", {"device_id": box, "reader_id": box, "tag_uid": tag(toy_id), "present": present})


class CDP:
    def __init__(self, ws):
        self.ws, self.i = ws, 0

    @classmethod
    async def open(cls, url):
        ws = await websockets.connect(url, max_size=64 * 1024 * 1024)
        return cls(ws)

    async def send(self, method, params=None):
        self.i += 1
        my = self.i
        await self.ws.send(json.dumps({"id": my, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(await self.ws.recv())
            if msg.get("id") == my:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})

    async def js(self, expr):
        r = await self.send("Runtime.evaluate", {"expression": expr, "awaitPromise": True, "returnByValue": True})
        return (r.get("result") or {}).get("value")

    async def shot(self, path, crop_bg=False):
        r = await self.send("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False})
        Path(path).write_bytes(base64.b64decode(r["data"]))
        if crop_bg:
            im = Image.open(path).convert("RGB")
            bg = Image.new("RGB", im.size, im.getpixel((2, 2)))
            box = ImageChops.difference(im, bg).getbbox()
            if box:
                pad = 24
                box = (max(0, box[0] - pad), max(0, box[1] - pad), min(im.width, box[2] + pad), min(im.height, box[3] + pad))
                im.crop(box).save(path, optimize=True)


async def new_page():
    r = httpx.put(f"http://127.0.0.1:{PORT}/json/new?about:blank")
    return await CDP.open(r.json()["webSocketDebuggerUrl"])


async def snap(page, name, title, note, crop_bg=False, wait=1.2):
    await asyncio.sleep(wait)
    path = OUT / f"{name}.png"
    await page.shot(path, crop_bg=crop_bg)
    manifest.append({"file": path.name, "title": title, "note": note})
    print(f"  ✓ {name}  {title}")


BRIDGE_STUB = """
document.addEventListener('DOMContentLoaded', () => {
  const st = document.createElement('style');
  st.textContent = '#toast{display:none!important}';
  document.head.appendChild(st);
});
window.TemiBridge = {
  speak(){}, startListening(){}, stopListening(){}, goTo(){}, stop(){}, tilt(){}, camera(){},
  tiltAngle(){}, stopMovement(){}, backoff(){}, getLocations(){ return '{}'; }, setServerUrl(){}
};
"""


async def temi_flow(p):
    await p.send("Page.enable")
    await p.send("Page.addScriptToEvaluateOnNewDocument", {"source": BRIDGE_STUB})
    await p.send("Emulation.setDeviceMetricsOverride", {"width": 1280, "height": 800, "deviceScaleFactor": 1.5, "mobile": False})

    async def load():
        await p.send("Page.navigate", {"url": f"{BASE}/temi/{Q}"})
        await asyncio.sleep(2.0)

    # ── 정상 흐름 ──────────────────────────────────────────
    reset("normal"); await load()
    await snap(p, "temi-01-idle", "① 대기 화면", "Temi 얼굴(눈)만 보이고 천천히 깜빡인다. 아이가 다가오면 귀가 맞이로 넘어간다.")
    cmd("sim", "person_detected", {"present": True}); cmd("temi", "child_detected"); arrive()
    await snap(p, "temi-02-greeting", "② 귀가 맞이", "현관 이동 후 인사, 기분 6택(좋아·그냥 그래·피곤해·배고파·속상해·짜증나). 오늘 퀘스트 수와 목표 점수 안내.")
    cmd("temi", "set_mood", {"mood": "tired"})
    await snap(p, "temi-02b-supplies-ask", "내일 준비물 · 묻기 (11/3 피드백)", "귀가 맞이와 순서 정하기 사이: '내일 학교에 뭐 가져가?' 말로/알림장/없음.")
    cmd("temi", "supplies_choose", {"how": "voice"})
    cmd("sim", "mic_text", {"text": "선생님이 내일 크레파스랑 물감 가져오래. 그리고 내일은 체육복 입고 오래."})
    await snap(p, "temi-02c-supplies-listen", "내일 준비물 · 듣는 중", "아이 말을 이어 받아 적는다. 다 말하면 '다 했어'.")
    cmd("temi", "supplies_done_talking")
    await snap(p, "temi-02d-supplies-check", "내일 준비물 · 집에 있어?", "AI가 준비물(크레파스·물감)과 공지(체육복)를 뽑고, 준비물마다 집에 있는지 묻는다.", wait=1.4)
    items = {i["name"]: i["id"] for i in state()["supplies"]["items"]}
    if "크레파스" in items:
        cmd("temi", "supply_answer", {"item_id": items["크레파스"], "have": True})
    if "물감" in items:
        cmd("temi", "supply_answer", {"item_id": items["물감"], "have": False})
    await snap(p, "temi-02e-supplies-done", "내일 준비물 · 정리", "있으면 챙기기 퀘스트(+10), 없으면 부모에게 부탁. 공지는 부모에게도 알린다.")
    if "크레파스" in items:  # 이 흐름은 보상 장면까지 가야 하므로 챙기기 퀘스트는 뒤(temi-26)에서 따로 찍는다
        cmd("temi", "supply_answer", {"item_id": items["크레파스"], "have": False})
    cmd("temi", "supplies_next")
    await snap(p, "temi-03-quest-select", "③ 오늘의 퀘스트 · 순서 제안", "'피곤해'를 고르자 AI가 쉬운 독서를 먼저 하자고 제안한다(좋아/싫어). 할 일 자체는 바꾸지 않는다.", wait=1.6)
    cmd("temi", "answer_suggestion", {"accept": True}); cmd("temi", "start_quest", {"quest_id": "q_book"}); arrive()
    await snap(p, "temi-04-show-book", "⑤ 독서 퀴즈 · 표지 인식 단계 + ⑭ 카메라 표시", "'책을 보여줘!' 단계. 카메라가 켜지면 우상단에 '● 카메라 켜짐'이 항상 뜬다.")
    cmd("sim", "present_book", {"title": "구름빵"})
    await snap(p, "temi-05-quiz", "⑤ 독서 퀴즈 · 문제 출제", "표지 확인 후 책 내용으로 3문제를 만들고 음성 답을 듣는다.", wait=1.6)
    cmd("temi", "child_say", {"text": "모르겠어"})
    await snap(p, "temi-06-quiz-hint", "⑤ 독서 퀴즈 · 첫 오답 → 힌트", "틀리면 바로 정답을 주지 않고 힌트를 준다.")
    cmd("temi", "child_say", {"text": "집에 갔어"})
    await snap(p, "temi-07-quiz-reread", "⑤ 독서 퀴즈 · 두 번 틀리면 다시 읽기", "『구름빵』 본문 4쪽을 안내하고 ‘다 읽었어!’를 누르면 같은 문제를 다시 낸다.")
    cmd("temi", "reread_done")
    for _ in range(3):
        st = state(); qz = st["quiz"]
        if next(q for q in st["quests"] if q["id"] == "q_book")["status"] == "done":
            break
        cmd("temi", "child_say", {"text": qz["questions"][qz["idx"]]["ref"]})
        await asyncio.sleep(0.25)
    await snap(p, "temi-08-effect-star", "⑥ 점수·보너스 효과", "정답·구조 성공 때 별이 터지며 점수가 오르고 게이지가 찬다(2초 후 복귀).", wait=0.5)
    await asyncio.sleep(2.5)
    cmd("temi", "start_quest", {"quest_id": "q_toy"}); arrive()
    await snap(p, "temi-09-toy-start", "④ 장난감 구조대 · 시작", "박스 3개 RFID 받침. 친구마다 집(박스)이 정해져 있고 남은 시간 링이 돈다.")
    rfid("box1", "bear")
    await snap(p, "temi-10-effect-rescue", "⑥ 구조 효과", "제 박스 받침에 올리면 '구조 완료 +10'.", wait=0.5)
    await asyncio.sleep(2.5)
    rfid("box2", "dino")
    await snap(p, "temi-11-toy-2of3", "④ 장난감 구조대 · 2/3 구조", "구조된 친구는 초록, 남은 친구는 회색 '기다리는 중'.", wait=2.8)
    rfid("box3", "rabbit"); await asyncio.sleep(2.8); arrive()
    await snap(p, "temi-12-mission-clear", "⑧ 미션 클리어 · 보상 승인 대기", "목표 점수 도달. 보상은 부모 승인이 필요해 '엄마가 보상을 확인하고 있어'.", wait=1.5)
    a = next((x for x in state()["parent"]["approvals"] if x["type"] == "reward" and x["status"] == "pending"), None)
    if a:
        cmd("parent", "approve", {"approval_id": a["id"], "decision": "approved"})
    await snap(p, "temi-13-reward-granted", "⑧ 미션 클리어 · 보상 승인됨", "부모가 승인하면 '게임 20분 받았어!'로 바뀐다.", wait=2.6)

    # ── 관찰 불일치 복구(가림) ─────────────────────────────
    reset("occlusion"); await load()
    cmd("sim", "person_detected", {"present": True}); cmd("temi", "child_detected"); arrive()
    cmd("temi", "set_mood", {"mood": "good"}); cmd("temi", "supplies_choose", {"how": "none"}); cmd("temi", "choose_quest", {"quest_id": "q_toy"}); cmd("temi", "start_quest", {"quest_id": "q_toy"}); arrive()
    for box, toy in (("box1", "bear"), ("box2", "dino"), ("box3", "rabbit")):
        rfid(box, toy); await asyncio.sleep(2.6)
    await snap(p, "temi-14-occlusion-side", "④ 관찰 불일치 → 측면 재관찰", "RFID는 3개 다 감지됐지만 정면 카메라가 가려져 판정을 보류하고 '옆에서 같이 볼까?' 하며 측면 관찰점으로 이동한다.", wait=0.3)
    arrive(); await asyncio.sleep(0.6)
    st = state()
    print("    occlusion 결과:", next(q for q in st["quests"] if q["id"] == "q_toy")["status"])

    # ── 바닥에 남은 장난감 ─────────────────────────────────
    reset("missing_toy"); await load()
    cmd("sim", "person_detected", {"present": True}); cmd("temi", "child_detected"); arrive()
    cmd("temi", "set_mood", {"mood": "good"}); cmd("temi", "supplies_choose", {"how": "none"}); cmd("temi", "choose_quest", {"quest_id": "q_toy"}); cmd("temi", "start_quest", {"quest_id": "q_toy"}); arrive()
    for box, toy in (("box1", "bear"), ("box2", "dino"), ("box3", "rabbit")):
        rfid(box, toy); await asyncio.sleep(2.6)
    arrive()
    await snap(p, "temi-15-floor-toy", "④ RFID와 카메라가 어긋날 때", "RFID는 감지됐지만 카메라에 바닥의 토끼가 보이면 그 점수만 보류하고 '토끼 친구가 아직 밖에 있네?'라고 묻는다.", wait=0.8)

    # ── 거절·쉬는 시간 ─────────────────────────────────────
    reset("normal"); await load()
    cmd("sim", "person_detected", {"present": True}); cmd("temi", "child_detected"); arrive()
    cmd("temi", "set_mood", {"mood": "good"}); cmd("temi", "supplies_choose", {"how": "none"}); cmd("temi", "refuse")
    await snap(p, "temi-16-refusal", "⑦ 하기 싫을 때 대화", "'오늘은 하기 싫어?' 이유 3택(피곤해/뭐부터 할지 모르겠어/그냥 싫어). 걱정하는 표정으로 바꿨다(11/3 피드백).")
    cmd("temi", "refusal_reason", {"reason": "dont_know"})
    await snap(p, "temi-16b-refusal-pick", "⑦ 뭐부터 할지 모르겠어 → 같이 골라보자", "Temi가 남은 퀘스트를 짧은 순으로 보여 주고 하나를 추천한다. 아이가 고르면 바로 시작.")
    cmd("temi", "refuse"); cmd("temi", "refusal_reason", {"reason": "just_no"})
    await snap(p, "temi-16c-refusal-tiny", "⑦ 그냥 싫어 → 그런 날도 있어", "딱 하나만 / 5분만 / 나중에. 조금만 해도 한 만큼 점수.")
    cmd("temi", "refusal_tiny", {"option": "later"})
    await snap(p, "temi-17-break", "⑦ 나중에 할래 → 10분 뒤 다시", "쉬는 시간처럼 기다렸다가 10분 뒤 다시 물어본다. (피곤해 → 5분 휴식도 같은 화면)")
    cmd("temi", "break_done")

    # ── 안전 규칙 ──────────────────────────────────────────
    dev("door", {"door_id": "kitchen", "open": True})
    await snap(p, "temi-18-danger-door", "⑫ 위험 구역 대응 (주방 안전문)", "LLM 없이 규칙으로 즉시: 과업 중단, 허용 관찰 위치로 이동, '거기는 위험해, 이쪽으로 와줘!', 부모·제2보호자 알림과 통화 시도.")
    dev("door", {"door_id": "kitchen", "open": False}); arrive(); cmd("parent", "call_answer", {"accept": False}); await asyncio.sleep(0.5)
    dev("impact", {"g": 1.2})
    await snap(p, "temi-19-impact", "⑪ 때림 대응", "충격 센서 감지 → 멈추고 한 걸음 물러나 '아야… 혹시 화났어?' 이유를 묻는다. 반복되면 안전 모드, 감점 없음.")
    cmd("temi", "impact_response", {"choice": "playing"}); arrive(); await asyncio.sleep(0.5)
    cmd("sim", "mic_text", {"text": "살려주세요"})
    await snap(p, "temi-20-safety-word-1", "⑬ 안전 단어 · 1번 들음", "오작동을 막기 위해 작은 글씨로 '도움이 필요하면 한 번 더 말해줘'만 띄운다.", wait=0.8)
    cmd("sim", "mic_text", {"text": "살려주세요"})
    await snap(p, "temi-21-safety-word-connecting", "⑬ 안전 단어 · 2번 → 연결 중", "60초 안에 두 번 들으면 112(시연은 팀원 휴대폰)로 연결. 이 동안 원격 연결은 막힌다.")
    cmd("caller", "call_answer", {"accept": True})
    await snap(p, "temi-22-safety-word-connected", "⑬ 안전 단어 · 연결됨", "'연결됐어. 내가 옆에 있을게.' 통화 시간 표시.", wait=2.5)
    cmd("caller", "end_emergency"); await asyncio.sleep(0.5)

    # ── 통화·원격 ─────────────────────────────────────────
    cmd("temi", "call_parent")
    await snap(p, "temi-23-call-ringing", "⑨ 부모에게 영상통화 · 엄마", "부모 얼굴을 크게, Temi는 작은 창. 왼쪽 아래 '안 받으면 이렇게 할게': 엄마 → 아빠 → 영상 메시지.")
    cmd("parent", "call_answer", {"accept": False})
    await snap(p, "temi-23b-call-dad", "⑨ 엄마가 안 받으면 아빠", "엄마가 거절·부재면 자동으로 아빠(제2보호자)에게 건다.")
    cmd("parent", "call_answer", {"accept": False})
    await snap(p, "temi-23c-call-message", "⑨ 둘 다 안 받으면 영상 메시지", "'엄마 아빠 둘 다 안 받아서, 메시지로 남겨둘게' — 안 남길래 / 녹화 시작.")
    cmd("temi", "message_record", {"action": "start"}); cmd("sim", "mic_text", {"text": "엄마 나 구름빵 퀴즈 다 맞혔어"})
    await snap(p, "temi-23d-call-recording", "⑨ 영상 메시지 녹화 중", "최대 30초. 아이가 한 말이 메시지로 남는다(PoC: 영상 대신 말 + 길이). 다시 찍기 / 보내기.", wait=2.2)
    cmd("temi", "message_record", {"action": "send"}); await asyncio.sleep(0.5)
    cmd("temi", "call_parent")
    cmd("parent", "call_answer", {"accept": True})
    await snap(p, "temi-24-call-connected", "⑨ 영상통화 · 연결됨", "통화 전 상태를 저장하고, 끝나면 이어서 진행한다.")
    cmd("temi", "end_call"); await asyncio.sleep(0.5)
    cmd("parent", "remote_connect", {"on": True}); cmd("parent", "remote_say", {"text": "지우야, 잘하고 있니?"})
    await snap(p, "temi-25-remote-banner", "⑩ 원격 연결 중 표시", "부모가 원격으로 연결하면 숨길 수 없는 '엄마가 연결 중이야' 배너와 작은 창이 모든 화면 위에 뜬다.")
    cmd("parent", "remote_connect", {"on": False})

    # ── 챙기기 퀘스트·전화 제안·연령대 (11/3 피드백) ─────────────
    reset("normal"); await load()
    cmd("sim", "person_detected", {"present": True}); cmd("temi", "child_detected"); arrive()
    cmd("temi", "set_mood", {"mood": "good"}); cmd("temi", "supplies_choose", {"how": "voice"})
    cmd("sim", "mic_text", {"text": "내일 크레파스 가져오래"}); cmd("temi", "supplies_done_talking")
    items = {i["name"]: i["id"] for i in state()["supplies"]["items"]}
    if "크레파스" in items:
        cmd("temi", "supply_answer", {"item_id": items["크레파스"], "have": True})
    cmd("temi", "supplies_next")
    pk = next((q["id"] for q in state()["quests"] if q["type"] == "pack"), None)
    await snap(p, "temi-26-quest-select-pack", "③ 오늘의 퀘스트 · 챙기기 퀘스트 추가", "준비물 단계에서 '집에 있어'라고 한 크레파스가 +10점 챙기기 퀘스트로 들어왔다.")
    if pk:
        cmd("temi", "choose_quest", {"quest_id": pk}); cmd("temi", "start_quest", {"quest_id": pk})
        await snap(p, "temi-27-pack", "챙기기 퀘스트 진행", "'크레파스를 가방에 넣어 줘!' → 넣었다고 말하거나 버튼 (아이 자기 보고).")
        cmd("temi", "pack_done"); await asyncio.sleep(2.5)
    cmd("temi", "choose_quest", {"quest_id": "q_toy"}); cmd("temi", "start_quest", {"quest_id": "q_toy"}); arrive()
    cmd("temi", "child_say", {"text": "엄마가 이거 다른 데 두라고 했는데"})
    await snap(p, "temi-28-offer-call", "아이 말에서 의도 파악 → 전화 제안", "'엄마가 이거 다른 데 두라고 했는데' → '엄마한테 전화해서 물어볼까?' 응/아니 (말로도 대답).")
    cmd("temi", "offer_answer", {"accept": False})
    cmd("parent", "set_child", {"age_band": "preschool"})
    await snap(p, "temi-29-preschool-words", "연령대 '어린이집·유치원' → 쉬운 말", "부모 앱 설정에서 연령대를 고르면 Temi 말과 제목이 바뀐다(장난감 구조대 → 장난감 집에 데려다주기).", wait=1.4)


async def parent_flow(p):
    await p.send("Page.enable")
    await p.send("Emulation.setDeviceMetricsOverride", {"width": 560, "height": 960, "deviceScaleFactor": 2, "mobile": False})
    act = """(a,arg)=>{const s=arg?`[data-act="${a}"][data-arg="${arg}"]`:`[data-act="${a}"]`;const el=document.querySelector(s);if(!el)return 'nf '+s;el.click();return 'ok'}"""
    tap = """(t)=>{const el=[...document.querySelectorAll('button,[data-act],a')].find(e=>e.textContent.replace(/\\s+/g,' ').trim().includes(t));if(!el)return 'nf '+t;el.click();return 'ok'}"""

    async def A(a, arg=None):
        r = await p.js(f"({act})({json.dumps(a)},{json.dumps(arg)})")
        if r != "ok":
            print("   ", r)
        await asyncio.sleep(0.6)

    async def T(text):
        r = await p.js(f"({tap})({json.dumps(text)})")
        if r != "ok":
            print("   ", r)
        await asyncio.sleep(0.6)

    # 하루 상태 만들기: 귀가 → 피곤 → 독서 완료 → 통화 부재 → 영상 메시지 → 구조대 2/3에서 '못 찾겠어' → 부분 완료
    reset("normal")
    cmd("sim", "person_detected", {"present": True}); cmd("temi", "child_detected"); arrive()
    cmd("temi", "set_mood", {"mood": "tired"}); cmd("temi", "supplies_choose", {"how": "voice"})
    cmd("sim", "mic_text", {"text": "선생님이 내일 크레파스랑 물감 가져오래. 그리고 내일은 체육복 입고 오래."})
    cmd("temi", "supplies_done_talking")
    items = {i["name"]: i["id"] for i in state()["supplies"]["items"]}
    if "크레파스" in items:
        cmd("temi", "supply_answer", {"item_id": items["크레파스"], "have": True})
    if "물감" in items:
        cmd("temi", "supply_answer", {"item_id": items["물감"], "have": False})
    cmd("temi", "supplies_next")
    cmd("temi", "answer_suggestion", {"accept": True}); cmd("temi", "start_quest", {"quest_id": "q_book"}); arrive()
    cmd("sim", "present_book", {"title": "구름빵"})
    for _ in range(3):
        st = state(); qz = st["quiz"]
        if next(q for q in st["quests"] if q["id"] == "q_book")["status"] == "done":
            break
        cmd("temi", "child_say", {"text": qz["questions"][qz["idx"]]["ref"]})
    cmd("temi", "call_parent"); cmd("parent", "call_answer", {"accept": False}); cmd("parent", "call_answer", {"accept": False})
    cmd("temi", "message_record", {"action": "start"}); cmd("sim", "mic_text", {"text": "엄마 나 구름빵 퀴즈 다 맞혔어!"})
    cmd("temi", "message_record", {"action": "send"})
    cmd("temi", "start_quest", {"quest_id": "q_toy"}); arrive()
    rfid("box1", "bear"); rfid("box2", "dino")
    cmd("temi", "give_up_toy", {"toy_id": "rabbit"})
    # 미등록 책 승인 요청 하나 더 만들기
    cmd("sim", "present_book", {"title": "수박 수영장"})
    st = state()
    print("    부모 상태:", st["phase"], st["score"]["today"], [(q["id"], q["status"]) for q in st["quests"]], len(st["parent"]["approvals"]))

    await p.send("Page.navigate", {"url": f"{BASE}/parent/{Q}"}); await asyncio.sleep(2.0)
    await snap(p, "parent-01-login", "① 로그인·Temi 연결", "같은 Wi-Fi의 Temi를 찾아 6자리 번호로 연결하고 아이 이름을 등록한다.", crop_bg=True)
    await A("login")
    await asyncio.sleep(3.5)
    await snap(p, "parent-02-home", "② 홈 (오늘 현황)", "오늘의 점수 게이지, 도착 시각, 내일 준비물 카드, 할 일 상태, 최근 알림, Temi 연결·영상통화 바로가기.", crop_bg=True)
    await A("go", "supplies")
    await snap(p, "parent-15-supplies", "내일 학교 준비 (11/3 피드백)", "아이가 Temi에게 말한 준비물·공지. 집에 없다는 물감은 '사 와야 해요', 크레파스는 아이 챙기기 퀘스트.", crop_bg=True)
    paint = next((i["id"] for i in state()["supplies"]["items"] if i["name"] == "물감"), None)
    if paint:
        await A("supply", f"{paint}|bought")
        await asyncio.sleep(1.0)
    await snap(p, "parent-16-supplies-bought", "내일 학교 준비 · 사 왔어요", "'사 왔어요'를 누르면 아이에게 '물감 가방에 넣기' 퀘스트(+10)가 간다.", crop_bg=True, wait=1.6)
    await A("back")
    await A("tab", "todo")
    await snap(p, "parent-03-todo", "③ 투두 목록", "순서가 바뀌면 Temi가 남긴 이유를 맨 위에 보여 준다. 상태: 완료·부분 완료·승인 대기 등.", crop_bg=True)
    await A("detail", "q_toy")
    await snap(p, "parent-06-todo-detail", "⑥ 투두 상세", "구조 현황 2/3, 부분 완료 사유('토끼 인형을 못 찾겠어'), 받은 점수. 보류/완료 인정 버튼.", crop_bg=True)
    await A("back")
    await A("go", "todo_edit")
    await snap(p, "parent-04-todo-edit", "④ 투두 등록·수정", "이름, 종류(장난감 정리/독서), 기본 점수, 마감, 태그 장난감 또는 책 제목.", crop_bg=True)
    await A("back")
    await A("go", "reward")
    await snap(p, "parent-05-reward", "⑤ 보상 설정", "목표 점수·보상·보너스 규칙. 보상은 부모 승인 뒤 지급된다.", crop_bg=True)
    await A("back")
    await A("tab", "alerts")
    await snap(p, "parent-12-alerts", "⑫ 알림 목록", "도착·통화 부재·영상 메시지·부분 완료 등. 위험은 빨강, 주의는 노랑.", crop_bg=True)
    await T("승인 요청")
    await snap(p, "parent-07-approvals", "⑦ 승인 요청", "등록 안 된 책 퀘스트 추가 같은 결정을 카드마다 이유와 두 선택지로 요청한다.", crop_bg=True)
    await A("back")
    await T("영상 메시지")
    await snap(p, "parent-11-messages", "⑪ 영상 메시지함", "부모가 못 받았을 때 아이가 Temi로 남긴 메시지. 안 본 메시지는 빨간 점.", crop_bg=True)
    await A("back")
    await A("tab", "home")
    await A("go", "delay")
    await T("30분")
    await asyncio.sleep(1.0)
    await snap(p, "parent-08-delay", "⑧ 일정 변경", "'30분 늦어' → Temi가 남은 순서와 시간을 다시 짠 미리보기. 적용하면 아이에게 알려 준다.", crop_bg=True)
    await A("back")
    await A("go", "remote")
    await snap(p, "parent-09-remote", "⑨ Temi 원격 연결", "Temi 카메라 화면, 위치 버튼(거실·아이 방·현관), 방향 조작, 말하기. 연결 중에는 Temi 화면에 배너가 계속 뜬다.", crop_bg=True)
    await A("remoteOff")
    await A("tab", "report")
    await A("makeReport")
    await asyncio.sleep(2.0)
    await snap(p, "parent-13-report", "⑬ 하루 리포트", "최종 점수·완료 퀘스트·보너스와 Temi의 하루 요약(LLM, 이번 캡처는 mock).", crop_bg=True)
    await A("tab", "settings")
    await snap(p, "parent-14-settings", "⑭ 설정", "아이 정보·연령대(Temi 말투), 제2보호자, 이동 금지 구역(욕실), 위험 구역, 안전 단어, 알림.", crop_bg=True)
    await A("tab", "home")
    cmd("temi", "call_parent"); await asyncio.sleep(1.5)
    await snap(p, "parent-10-call", "⑩ 영상통화 (수신)", "아이가 걸면 부모 앱에 수신 화면. 통화 중 칭찬 스티커를 보낼 수 있다.", crop_bg=True)
    cmd("parent", "call_answer", {"accept": False}); await asyncio.sleep(1.2)
    await snap(p, "parent-10b-call-dad", "⑩ 엄마가 안 받으면 아빠에게", "엄마 → 아빠 → 영상 메시지 순서. 지금 누구에게 거는지 보여 준다.", crop_bg=True)
    cmd("parent", "call_answer", {"accept": False})


async def main():
    if PROFILE.exists():
        subprocess.run(["rm", "-rf", str(PROFILE)])
    proc = subprocess.Popen([CHROME, "--headless=new", f"--remote-debugging-port={PORT}", f"--user-data-dir={PROFILE}",
                             "--no-first-run", "--no-default-browser-check", "--hide-scrollbars", "--mute-audio",
                             "--disable-features=Translate", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                httpx.get(f"http://127.0.0.1:{PORT}/json/version", timeout=1); break
            except Exception:
                time.sleep(0.2)
        temi = await new_page()
        print("[Temi 화면]"); await temi_flow(temi)
        await temi.send("Page.navigate", {"url": "about:blank"})
        parent = await new_page()
        print("[부모 앱]"); await parent_flow(parent)
    finally:
        proc.terminate()
        (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
        reset("normal")


asyncio.run(main())
