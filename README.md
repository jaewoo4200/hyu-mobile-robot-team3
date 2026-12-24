# 하원 후 할 일 퀘스트 Temi

한양대 ERICA 「모바일로봇의 이해」 3조 프로젝트. 집에 온 아이를 Temi가 맞이하고, 할 일을 퀘스트로 함께 하고, 부모에게 알려 준다.

![전체 구성도](docs/architecture/01-overview.png)

구성도·흐름도는 `docs/architecture/`(만드는 코드 `gen_diagrams.py`), 화면 캡처는 `docs/screenshots/2026-12-19/`.

## 제출 항목

| 항목 | 위치 |
|---|---|
| 안드로이드 앱 | `android/TemiQuestShell/` (Temi에 설치하는 앱) |
| 웹 앱 | `web/temi/` Temi 화면, `web/parent/` 부모 앱, `web/sim/` 시뮬레이터 |
| 웹 서버 | `server/` (FastAPI, 자동 시험 `server/tests/`) |
| 아두이노 코드 | `firmware/` (ESP32 장난감 상자, D1 R1 문·공기 패널, Nano 33 IoT 충격 센서) |
| 라즈베리파이 | `pi/` (웹캠 전송, 가위바위보 서보 손, UPS, 자동 시작 서비스) |
| 파이어베이스 JSON 구조 | Firebase는 쓰지 않았다. 카메라 영상 실시간 전송 등을 고려해 맥북에서 로컬 서버(FastAPI)를 돌렸고, 상태는 이 서버가 가진다. 서버 상태 JSON 구조는 [docs/state-structure.md](docs/state-structure.md) |
| 기타 | 구성도 `docs/architecture/`, 도구 `tools/` |

비밀값(`.env`, 펌웨어 `config.h`)은 저장소에 넣지 않았다. `.env.example`, `config.example.h`를 복사해 채운다.

## 개인 하드웨어

맥북(서버), Arduino Nano 33 IoT(충격 센서), 공유기(고정 IP 망)

## 폴더

| 폴더 | 내용 | 언어 |
|---|---|---|
| `server/app/` | 맥북 서버. 상태·규칙·점수·AI 호출·장치 API | Python, FastAPI |
| `server/tests/` | 자동 시험 | Python, pytest |
| `web/temi/` | Temi 화면 | HTML·CSS·JavaScript (프레임워크 없음) |
| `web/parent/` | 부모 앱 (휴대폰 브라우저) | 같음 |
| `web/sim/` | 부품과 로봇 없이 시험하는 시뮬레이터 | 같음 |
| `android/TemiQuestShell/` | Temi에 설치하는 앱. 웹 화면과 로봇 기능(이동·말하기·듣기·통화)을 이어 줌 | Java, Temi SDK 0.10.80 |
| `firmware/esp32_rfid_box/` | 장난감 상자 3개의 RFID 리더 | C++(Arduino), ESP32 |
| `firmware/d1_door_env_panel/` | 현관·주방 문 센서, 미세먼지, 온습도 | C++(Arduino), ESP8266 D1 R1 |
| `firmware/nano33iot_impact/` | Temi 충격 센서 | C++(Arduino), Nano 33 IoT |
| `pi/` | 라즈베리파이: 웹캠, 가위바위보 서보 손, UPS | Python |
| `tools/` | 옛 웹뷰 검사, 화면 캡처 | Python |

최종 구성에서 쓰지 않는 코드: `firmware/esp32_door_panel`(예비), `pi/impact_sensor.py`(Nano 보드가 대신함), `server/app/firebase_sync.py`(꺼 둠).

## 기능별 코드

| 기능 | 먼저 볼 파일 |
|---|---|
| 명령이 들어와 처리되는 길 | `server/app/main.py`(`Store.dispatch`) → `server/app/state.py`(`apply`) |
| AI 부르기와 실패했을 때 | `server/app/llm.py` |
| 귀가·기분·준비물·퀘스트 | `state.py`, `wording.py` |
| 장난감 구조대 | `state.py`(`h_rfid`), `toys.py`, `firmware/esp32_rfid_box` |
| 책 표지와 퀴즈 | `vision.py`, `book_catalog.py`, `quiz_options.py`, `cover_fallback.py`, `pi/camera_push.py` |
| 안전(주방문·충격·안전 단어) | `rules.py` |
| 집에 있을 때 누가 온 경우 | `door_visitor.py` |
| 말로 시키기·대화·날씨 | `intents.py`, `weather.py` |
| 영상통화와 부모 앱 방향키 | `remote_call.py`, `drive.py`, `TemiController.java` |
| 가위바위보와 서보 손 | `game.py`, `pi/rps_hand.py`, `pi/hand_motion.py` |
| 방 공기와 공기청정기 | `room_air.py`, `plug.py`, `climate.py` |
| 충전 | `battery.py`, `charge_intents.py` |

## 켜 보기

키와 부품 없이 연습 모드로 (맥용 명령). 먼저 [uv](https://docs.astral.sh/uv/getting-started/installation/)를 설치하고(맥은 `brew install uv`), 터미널에서 이 README가 있는 폴더로 간다:

```bash
cd server
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -r requirements.txt
LLM_PROVIDER=mock PLUG_PROVIDER=mock WEATHER_PROVIDER=mock uvicorn app.main:app --port 8010
```

- Temi 화면 http://localhost:8010/temi/ · 부모 앱 http://localhost:8010/parent/ · 시뮬레이터 http://localhost:8010/sim/
- 시뮬레이터에서 현관문을 **닫았다가 열면** 귀가 맞이가 시작된다. RFID·충격·책 표지·아이 말도 시뮬레이터에서 넣는다.
- 실제로 쓰려면 `.env.example`을 `.env`로 복사해 `ANTHROPIC_API_KEY`를 넣고 `uvicorn app.main:app --host 0.0.0.0 --port 8000`으로 켠다. 이렇게 켜면 **같은 Wi-Fi에 있는 사람이 로그인 없이 화면·명령·카메라에 접근할 수 있다.** 집이나 전용 공유기 같은 믿을 수 있는 망에서만 켠다.
- 시험: `cd server && pytest -q`
- 112 신고는 실제로 하지 않는다. 안전 단어를 두 번 들으면 엄마에게 Temi 영상통화를 건다.

## 오래된 웹뷰 대비 (Temi V2 · Android 6)

- 목표 하한은 **Chrome 51**. 그보다 오래된 웹뷰(CSS 변수·ES2015 미지원)는 웹뷰 업데이트나 빌드(트랜스파일)가 필요하다.
- `web/shared/compat.js`가 flex `gap`(Chrome 84+) 미지원을 감지하면 `styles.nogap.css`(자식 margin 으로 같은 간격)를 넣고, 아이콘 옆 맨 글자를 감싸 간격을 맞춘다. 작은 JS 폴리필도 붙인다. 콘솔에서 `TemiCompat`으로 결과를 볼 수 있다.
- CSS를 고치면 대체 CSS를 다시 만들고 검사한다:

  ```bash
  python3 tools/gen_flexgap_fallback.py && python3 tools/check_webview_compat.py
  ```
- 최신 Chrome에서 옛 웹뷰 경로를 흉내 내려면 주소에 `?flexgap=off`. 화면 캡처 비교: `URL_QUERY=flexgap=off server/.venv/bin/python tools/capture_screens.py <폴더>`.

## 하드웨어를 붙일 때

- 펌웨어의 `config.h`에 Wi-Fi, 서버 URL, `X-Device-Token`(= `.env`의 `DEVICE_SHARED_TOKEN`)을 넣는다. 태그 UID는 시리얼 모니터에 찍히는 값을 `server/config/tags.json`에 맞춘다.
- Temi에는 `android/TemiQuestShell` APK를 설치하고 길게 눌러 서버 URL을 바꾼다. Temi 지도의 저장 위치 이름은 `android/TemiQuestShell/app/src/main/assets/locations.json`과 맞춘다.
- 표지 인식·원격 카메라: Temi에 단 Pi + USB 웹캠에서 `python3 pi/camera_push.py --server http://<노트북IP>:8000`을 돌리면 서버가 프레임을 받아 Temi 화면 미리보기·표지 인식·부모 앱 원격 화면에 쓴다.

세부는 각 폴더의 README 참고.

시연용 『구름빵』(백희나)·『수박 수영장』(안녕달)은 줄거리를 바탕으로 수업용으로 새로 쓴 짧은 글이며, 원작의 글과 그림은 넣지 않았다.
