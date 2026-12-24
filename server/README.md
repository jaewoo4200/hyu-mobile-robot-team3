# 서버 (FastAPI)

Temi 화면·부모 앱·시뮬레이터·센서 보드·라즈베리파이가 모두 붙는 로컬 서버. 상태를 하나만 가지고, 들어온 명령을 처리한 뒤 바뀐 상태를 WebSocket으로 나눠 준다. Python 3.12 · FastAPI.

## 설치·실행

```bash
cd server
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -r requirements.txt

# 키·부품 없이 연습 (이 컴퓨터에서만 열림)
LLM_PROVIDER=mock PLUG_PROVIDER=mock WEATHER_PROVIDER=mock uvicorn app.main:app --port 8010
# Temi·휴대폰·센서 보드가 붙을 때 (같은 망에 열림)
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

- 화면: `http://<서버IP>:8000/temi/` (Temi) · `/parent/` (부모 앱) · `/sim/` (시뮬레이터). 저장소의 `web/` 폴더를 그대로 서빙한다.
- `--host` 없이 켜면 127.0.0.1 에만 열려 Temi·휴대폰에서 열리지 않는다. 이때 `/api/health` 의 `lan.note` 가 `"loopback_only"` 다.
- `--host 0.0.0.0` 으로 켜면 같은 Wi-Fi 의 누구나 로그인 없이 화면·명령·카메라에 접근할 수 있다. 믿을 수 있는 망에서만 켠다.
- `/api/health` 의 `lan` 이 휴대폰·Temi 가 열 주소다(`PUBLIC_BASE_URL` 로 바꿀 수 있다).

## 설정

저장소 루트의 `.env.example` 을 `.env` 로 복사해 채운다(서버가 시작할 때 읽는다. 없으면 기본값). 자주 바꾸는 키:

| 키 | 뜻 |
|---|---|
| `LLM_PROVIDER` · `ANTHROPIC_API_KEY` · `ANTHROPIC_MODEL` · `ANTHROPIC_FAST_MODEL` | `anthropic` 또는 `mock`. 키가 없거나 호출이 실패·시간 초과면 mock 응답으로 대신한다(`state.llm.status` = `ok`·`mock`·`error`) |
| `DEVICE_SHARED_TOKEN` | `/api/device/*`·`/api/camera/frame` 의 `X-Device-Token` 헤더 값. 펌웨어 `config.h` 의 `DEVICE_TOKEN`, Pi 의 `device_token` 과 같아야 한다 |
| `PUBLIC_BASE_URL` | 휴대폰·Temi 가 열 주소. 비우면 이 컴퓨터의 같은 망 주소를 찾는다 |
| `WEATHER_PROVIDER` · `WEATHER_LAT` · `WEATHER_LON` | `open-meteo` · `mock` · `off`. 도시 단위 좌표만 쓴다 |
| `CALL_CONTACT_PARENT` · `CALL_CONTACT_SECOND` | Temi 영상통화 상대: `admin`(로봇 관리자) 또는 temi 연락처 이름. 비우면 연습 통화 |
| `PLUG_PROVIDER` · `PLUG_PURIFIER_IP` · `PLUG_SIGNAL_IP` · `TAPO_USERNAME` · `TAPO_PASSWORD` | 공기청정기 스마트 플러그 Tapo P110M. `off`(기본) · `mock` · `tapo` |
| `IMPACT_MIN_G` · `IMPACT_BIG_G` · `IMPACT_MOVING_MIN_G` · `IMPACT_MOVING_BIG_G` | 충격 기준(g). 서 있을 때와 움직일 때를 나눈다 |
| `DOOR_ENTRANCE_INVERT` | 현관 센서가 열림·닫힘을 거꾸로 보고하면 `1` |
| `LOOK_DIR_SIGN` | "날 봐" 회전이 반대로 돌면 `-1` |
| `TAG_BEAR` · `TAG_DINO` · `TAG_RABBIT` | 장난감 태그 UID (`config/tags.json` 보다 우선) |
| `EVENT_LOG` | `off` 면 진단 기록을 끈다 |

전체 키와 설명은 `.env.example` 에 있다. `FIREBASE_DATABASE_URL` 은 선택이며 최종 구성에서는 비워 둔다(채우면 `firebase-admin` 으로 상태를 미러링).

`config/` 폴더:

- `tags.json` — 장난감 id → 태그 UID. 예 `{"bear": "04AB12CD", "dino": "...", "rabbit": "..."}`. 장난감 id 와 집 바구니는 `bear`=box1 · `dino`=box2 · `rabbit`=box3 로 고정. JSON 이 틀리면 오류 없이 기본값을 쓰므로, 고친 뒤 `GET /api/state` 의 `toys[].tag_uid` 를 확인한다. 리셋하면 다시 읽는다.
- `toys.json` — 장난감 이름·생김새. `books.json` — 집에 있는 책 목록.

## API

| 메서드·경로 | 본문 · 설명 |
|---|---|
| `GET /api/health` | 서버·LLM·날씨·플러그 상태, 손 장치 연결 `hand_connected`, 같은 망 주소 `lan` |
| `GET /api/state` | 전체 상태 JSON |
| `GET /api/locations` | 위치 키 목록 |
| `POST /api/cmd` | `{"role": "temi"\|"parent"\|"sim"\|"caller", "name": "<명령>", "payload": {}}` |
| `POST /api/reset?scenario=normal\|occlusion\|missing_toy` | 상태 초기화 |
| `POST /api/vision/book-cover` | `{"image_base64": "..."}` → `{title, confidence, registered}` |
| `POST /api/camera/frame` | 토큰 필요. JPEG 본문 또는 `{"image_base64"}`, 3MB 이하. 헤더 `X-Captured-At`(선택) |
| `GET /api/camera/latest.jpg` · `/api/camera/stream.mjpg` | 최근 프레임 · MJPEG 스트림 |
| `GET /api/camera/person` · `/api/camera/person.jpg` | 카메라 사람 인식 결과 · 검출 상자를 그린 프레임 |

센서 장치는 `POST /api/device/{kind}` 로 보낸다. 헤더 `X-Device-Token` 이 맞지 않으면 401.

| kind | 본문 | 보내는 쪽 |
|---|---|---|
| `rfid` | `{"device_id": "box1", "reader_id": "box1", "tag_uid": "04AB12CD", "present": true}` | `firmware/esp32_rfid_box` |
| `door` | `{"door_id": "entrance"\|"kitchen", "open": true}` | `firmware/d1_door_env_panel` |
| `env` | `{"device_id": "panel1", "pm25": 12, "pm10": 20, "pm1": 8, "temp": 22.5, "hum": 40}` (`temp`·`hum` 은 없을 수 있음) | `firmware/d1_door_env_panel` |
| `impact` | `{"g": 3.2}` | `firmware/nano33iot_impact` |
| `ups` | `{"battery_mv", "input_mv", "current_ma", "charging", "low", "fail"}` | `pi/ups_status.py` |
| `person` | `{"present": true}` | 사람 감지 보고 |

WebSocket `ws://<서버IP>:8000/ws?role=temi|parent|sim|caller|hand`:

- 서버 → 클라이언트: `{"type": "state", "state": {...}}`(접속 때 한 번, 바뀔 때마다) · `{"type": "event", "event": {...}}` · `{"type": "robot", "action": "...", ...}`(로봇 동작) · `{"type": "clock", "now", "now_iso", "day"}`(분마다) · `{"type": "ack", "name", "ok", "error"?}`
- 클라이언트 → 서버: `{"type": "cmd", "name": "<명령>", "payload": {}}` · `{"type": "ping"}`
- `role=hand`(Pi 서보 손)는 듣기 전용이라 명령을 보내면 거절한다. 서버 내부 명령(`llm_*`, `tick`)은 REST·WebSocket 어느 쪽으로도 받지 않는다.

빠른 확인:

```bash
curl -s localhost:8000/api/health
curl -s -X POST 'localhost:8000/api/reset?scenario=normal' | head -c 200
curl -s -X POST localhost:8000/api/device/rfid -H 'X-Device-Token: <토큰>' -H 'Content-Type: application/json' \
     -d '{"reader_id":"box1","tag_uid":"04A1B2C3","present":true}'
```

## 시험

```bash
pytest -q                                                   # LLM 은 항상 mock
python tests/smoke_scenario.py --base http://127.0.0.1:8010  # 켜져 있는 서버에 붙는 통합 시험
```

## 진단 기록

서버가 처리한 명령을 `server/logs/events-YYYYMMDD.jsonl` 에 한 줄씩 남긴다(`{ts, role, cmd, payload, says, robot, phase, overlay, listening, error?}`). Temi 화면이 보내는 브리지 이벤트(`client_log`)도 여기에 남는다.

```bash
tail -f logs/events-$(date +%Y%m%d).jsonl
grep '"cmd": "child_say"' logs/events-*.jsonl | tail   # 아이 말(음성 인식 결과)만
```

- 아이 이름과 아이가 한 말이 들어 있으므로 이 컴퓨터에만 둔다(`.gitignore` 에 있음). 사진·base64 는 빼고, 긴 글은 200자까지, temi 연락처 이름은 가린다.
- 끄기 `EVENT_LOG=off`. 파일 하나가 20 MB 를 넘으면 그날은 더 쓰지 않는다.

## 구조 (`app/`)

| 파일 | 역할 |
|---|---|
| `main.py` | FastAPI 앱, 정적 파일, REST·WebSocket, `Store`(상태 하나·방송·LLM 후속 처리·1초 tick) |
| `state.py` | 순수 reducer `apply(state, role, name, payload, now)` → 새 상태·이벤트·로봇 동작·LLM 요청 |
| `rules.py` | 안전 규칙(주방 문·충격·안전 단어), LLM 을 쓰지 않는다 |
| `scoring.py` | 점수·보너스, 잠정과 확정을 나눈다. 감점 없음 |
| `llm.py` | Anthropic 어댑터(구조화 JSON, 시간 제한) + `MockLLM` |
| `vision.py` · `book_catalog.py` · `quiz_options.py` · `cover_fallback.py` · `story_books.py` · `picture_books.py` | 책 표지 인식·책 목록·독서 퀴즈 |
| `intents.py` · `push_intents.py` · `air_intents.py` · `charge_intents.py` | 아이 말을 규칙으로 읽어 명령으로 바꾼다 |
| `game.py` | 가위바위보·묵찌빠 규칙 게임(판정에 LLM 을 쓰지 않음) |
| `toys.py` · `seed.py` | 장난감 이름, 시작 상태·시나리오·위치 목록 |
| `room_air.py` · `climate.py` · `plug.py` | 방 공기·온습도 판단, 공기청정기 플러그 |
| `battery.py` · `pi_power.py` | Temi 배터리·충전하러 가기, Pi UPS 배터리 표시 |
| `remote_call.py` · `drive.py` · `door_visitor.py` | 영상통화, 부모 앱 방향 조작, 아이가 집에 있을 때 현관이 열린 경우 |
| `person_cam.py` | Pi 웹캠 프레임에서 사람 찾기(OpenCV 4.x, 없으면 이 기능만 꺼짐) |
| `weather.py` · `clock.py` · `lan.py` · `eventlog.py` · `wording.py` | 날씨, KST 시계, 같은 망 주소, 진단 기록, 아이에게 하는 말 |
| `firebase_sync.py` | Firebase 미러(선택, 최종 구성에서는 쓰지 않음) |
