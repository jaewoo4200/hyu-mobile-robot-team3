# 서버 상태 JSON 구조 (Firebase JSON 대신)

## Firebase를 쓰지 않은 이유

우리 조는 Firebase 대신 맥북에서 로컬 서버(FastAPI)를 돌렸다. Temi에 단 라즈베리파이 웹캠 영상을 실시간으로 Temi 화면·부모 앱에 보내야 했고, 장난감 상자·문 센서·충격 센서·Temi가 모두 같은 공유기 안에 있어서 서버 한 곳에서 바로 주고받는 쪽이 빨랐다. 상태의 원본은 이 서버의 메모리에 있는 JSON 하나다.

`server/app/firebase_sync.py`는 이 상태를 Firebase Realtime Database `/temiQuest`에 그대로 복사하는 선택 기능이다. `.env`의 `FIREBASE_DATABASE_URL`이 비어 있으면 꺼지며, 시연에서는 꺼 두었다. 켜면 아래 JSON이 그대로 올라간다.

## 데이터가 오가는 길

| 보내는 쪽 | 주소 | 내용 |
|---|---|---|
| 장난감 상자 ESP32 | `POST /api/device/rfid` | `{"device_id":"box1","reader_id":"box1","tag_uid":"04A1B2C3","present":true}` |
| 문·공기 패널 D1 R1 | `POST /api/device/door` | `{"door_id":"entrance","open":true}` (`entrance` 현관, `kitchen` 주방) |
| 문·공기 패널 D1 R1 | `POST /api/device/env` | `{"device_id":"...","pm25":12,"pm10":20,"pm1":8,"temp":22.5,"hum":40}` |
| 충격 센서 Nano 33 IoT | `POST /api/device/impact` | `{"g":3.1}` |
| 라즈베리파이 | `POST /api/device/ups`, `POST /api/camera/frame` | UPS 배터리 값, 웹캠 JPEG |
| Temi 화면·부모 앱·시뮬레이터 | `POST /api/cmd` 또는 WebSocket `/ws` | `{"role":"temi","name":"child_say","payload":{"text":"..."}}` |

- 장치 요청에는 `X-Device-Token` 헤더가 붙는다(값은 `.env`의 `DEVICE_SHARED_TOKEN`).
- 서버는 명령을 `server/app/state.py`의 `apply()`로 처리해 새 상태를 만든다. 그 상태를 WebSocket으로 모든 화면에 보낸다.
- WebSocket으로 서버가 보내는 메시지는 네 가지다. `{"type":"state","state":{...}}`(상태 전체), `{"type":"robot",...}`(Temi가 할 동작: 이동·말하기·통화 등), `{"type":"event","event":{...}}`, `{"type":"clock",...}`.
- 지금 상태는 `GET /api/state`로 언제든 볼 수 있다.

## 최상위 키

처음 켰을 때(`seed.build_state("normal")`) 약 11KB다.

| 키 | 내용 |
|---|---|
| `version`, `seq`, `scenario`, `day`, `now`, `now_iso` | 상태 번호, 시나리오 이름, 서버 시각 |
| `child` | 아이 이름·나이·연령대(`age_band`) |
| `phase` | 지금 단계 (`idle` 대기 → 귀가 맞이 → 기분 → 준비물 `supplies` → 퀘스트 고르기 → 퀘스트 → 보고) |
| `overlay` | 화면을 덮는 안전 상황 (`emergency` > `danger_door` > `safety_hold`) |
| `mood` | 아이가 고른 기분 (6개 중 하나) |
| `active_quest_id`, `quests[]` | 오늘 퀘스트 목록과 진행 중인 퀘스트 |
| `score` | 오늘 점수, 부모 확인 점수, 목표, 보상, 보너스 |
| `toys[]`, `toy_rescue` | 장난감별 RFID 태그·제자리 상자, 장난감 구조대 진행 |
| `books[]`, `quiz` | 등록한 책, 독서 퀴즈 문제·정답 수·힌트 |
| `refusal` | "하기 싫어" 대응 (휴식, 같이 고르기, 아주 조금만) |
| `supplies` | 내일 준비물 |
| `robot` | Temi 위치·이동 목적지·배터리·원격 조작·앱 브리지 정보 |
| `call` | 영상통화 상태, 엄마 → 아빠 → 영상 메시지 순서, 연락처 |
| `parent` | 부모 도착 예정 시각, 승인 요청, 알림, 메시지, 설정(위험구역·안전 단어) |
| `safety` | 문 열림, 사람 감지, 충격 기록, 안전 단어, 긴급 상황(`emergency`), 방문자 |
| `camera_person`, `camera` | 웹캠 사람 인식 결과, 카메라 가림 |
| `game` | 가위바위보·묵찌빠 진행 (게임 중이 아니면 `null`) |
| `weather` | 날씨·미세먼지 (Open-Meteo) |
| `pi_power` | 라즈베리파이 UPS 배터리 |
| `room_air` | 방 공기(미세먼지·온습도), 공기청정기 플러그 |
| `dialog` | Temi가 하는 말, 아이가 한 말, 듣는 중, 선택지, 대화 맥락 |
| `llm` | AI 공급자·상태·호출 수 |
| `log[]`, `report` | 오늘 기록, 부모에게 보낼 보고 |

## 예 (처음 상태에서 일부)

```json
{
  "phase": "idle",
  "overlay": null,
  "child": {"name": "지우", "age": 8, "age_band": "lower"},
  "score": {"today": 0, "confirmed": 0, "goal": 60, "reward": "게임 20분", "reward_granted": false},
  "quests": [
    {"id": "q_toy", "type": "toy_rescue", "title": "장난감 구조대", "points": 30,
     "status": "pending", "toy_ids": ["bear", "dino", "rabbit"], "time_limit_sec": 300},
    {"id": "q_book", "type": "reading_quiz", "title": "독서 퀴즈", "points": 30, "status": "pending"}
  ],
  "toys": [
    {"id": "bear", "name": "벨리곰", "tag_uid": "4D00CE34", "home_box": "box1", "status": "waiting"}
  ],
  "robot": {"location": "home_base", "moving_to": null, "remote_connected": false, "battery": null},
  "safety": {
    "door_kitchen_open": false, "door_entrance_open": null, "impacts": [], "impact_stage": 0,
    "emergency": {"active": false, "stage": 0, "started_at": null, "connected": false}
  },
  "parent": {"settings": {"no_go_zone": "욕실", "danger_door": "주방 안전문", "safety_word": "살려주세요"}}
}
```

명령을 처리하는 코드는 `server/app/state.py`(`apply`), 처음 상태를 만드는 코드는 `server/app/seed.py`(`build_state`)다.
