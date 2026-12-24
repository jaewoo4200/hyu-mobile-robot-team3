# TemiQuestShell · Temi 앱

Temi(V2)에 설치하는 Android 앱. 서버의 Temi 화면(`http://<서버IP>:8000/temi/?bridge=1`)을 전체 화면 WebView 로 띄우고, 화면(JavaScript)과 로봇(Temi SDK) 사이를 `window.TemiBridge`(화면 → 로봇)와 `window.onTemiEvent(ev)`(로봇 → 화면)로 잇는다.

Java · minSdk 23 · target/compileSdk 33 · `com.robotemi:sdk:0.10.80` · Gradle 9.6.0 · AGP 9.4.1

## 파일

| 파일 | 하는 일 |
|---|---|
| `app/src/main/java/com/temiquest/shell/MainActivity.java` | 전체 화면 WebView, 권한 요청, 길게 누르면 서버 주소 입력, 로봇 이벤트를 JS 로 전달 |
| `TemiBridge.java` | `@JavascriptInterface` 메서드 (아래 표) |
| `TemiController.java` | Temi SDK 호출과 리스너(이동·위치·따라가기·TTS·음성 인식·사람 감지·깨움 낱말·회전·배터리·통화) → JSON 이벤트 |
| `DriveHold.java` · `DriveGuard.java` | 부모 앱 방향 조작: 느린 속도·500 ms 안전장치 계산, 따로 도는 감시 스레드 |
| `LocationMap.java` | `assets/locations.json` 로더 (위치 키 ↔ Temi 위치 이름) |
| `app/src/main/assets/locations.json` | 위치 키 → Temi 지도에 저장한 위치 이름 |
| `app/src/main/AndroidManifest.xml` | 권한(인터넷·마이크·카메라), Temi 런처 메타데이터(SKILL·KIOSK·OPEN_WITHOUT_INTERNET·UI_MODE) |

## 빌드·설치

```bash
cd android/TemiQuestShell
# AGP 9 는 JDK 17 이상이 필요하다. 시스템 java 가 낮으면 Android Studio 에 든 JDK 를 쓴다
export JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"
./gradlew assembleDebug
# → app/build/outputs/apk/debug/app-debug.apk

# Temi 설정 > 개발자 옵션에서 ADB 를 켜고, 노트북과 같은 Wi-Fi 에서
adb connect <TemiIP>:5555
adb install -r -t app/build/outputs/apk/debug/app-debug.apk
adb shell am start -n com.temiquest.shell/.MainActivity
```

- Android Studio 에서는 이 폴더(`TemiQuestShell`)를 프로젝트 루트로 연다. `local.properties` 의 `sdk.dir` 은 PC 마다 다르다(저장소에 없음).
- 첫 실행 때 마이크·카메라 권한을 허용한다.

## 서버 주소

- 기본값은 `http://192.168.0.10:8000`. 앱이 뜬 뒤 **화면을 길게 누르면** 주소 입력 창이 열린다. 서버 루트만 적는다(`/temi/` 까지 적어도 잘라서 저장한다).
- 서버는 `uvicorn app.main:app --host 0.0.0.0 --port 8000` 으로 켜고, Temi 와 서버가 같은 Wi-Fi 에 있어야 한다. 평문 HTTP 라 매니페스트에 `usesCleartextTraffic=true` 를 켜 두었다.
- WebView 는 저장된 서버 origin(scheme·host·port)과 `about:blank` 로만 이동한다. 다른 origin 페이지가 `window.TemiBridge` 로 로봇을 움직이거나 서버 주소를 바꾸지 못하게 하려는 것이다. `TemiBridge.setServerUrl()` 도 서버 origin 페이지에서만 먹는다.
- 서버에 못 붙으면 앱 안내 페이지와 "다시 불러오기" 버튼이 뜬다.

## Temi 위치 이름

`assets/locations.json` 의 값이 Temi 에 저장된 위치 이름과 **글자 그대로** 같아야 한다(대소문자는 무시). 목록에 없는 이름이면 이동하지 않고 `{type:'failed', reason:'unknown_location:<이름>'}` 을 돌려준다.

| 위치 키 | Temi 위치 이름 | | 위치 키 | Temi 위치 이름 |
|---|---|---|---|---|
| `home_base` | home base | | `toy_box1` · `toy_box` | 장난감1 |
| `entrance` | 입구 | | `toy_box2` · `toy_box_side` | 장난감2 |
| `living` · `reading` | 거실 | | `toy_box3` | 장난감3 |
| `kitchen_watch` | 위험구역 | | `test_spot` | 테스트 위치 |
| `child_room` | 아이 방 | | | |

Temi 화면 설정 > 지도에서 위 이름으로 위치를 저장하거나, 저장한 이름에 맞춰 json 을 고친 뒤 다시 빌드한다. 다시 빌드하지 않으려면 앱 저장소에 덮어쓴다(앱을 다시 시작해야 반영):
`adb shell "run-as com.temiquest.shell sh -c 'cat > files/locations.json'" < locations.json`.
JS 에서는 `JSON.parse(TemiBridge.getLocations())` 로 `{map, saved}`(실제 저장 목록)를 볼 수 있다.

## 브리지: 화면 → 로봇 (`window.TemiBridge`, 모두 바로 반환)

| 메서드 | 설명 |
|---|---|
| `speak(text)` | TTS. 끝나면 `tts_done` |
| `goTo(locationKey)` | 위치 키로 이동 → `arrived` / `failed` |
| `stopMovement()` | 이동·따라가기·바라보기 멈춤 |
| `tiltAngle(deg)` · `turnBy(deg)` · `backoff()` | 머리 기울기(-25~55) · 제자리 회전(-360~360) · 약 0.7초 후진 |
| `markHere()` · `goToMark()` | 지금 위치를 "아까 그 자리"로 저장(`mark`) · 그 자리로 이동(`arrived`/`failed`, location `here`) |
| `beWithMe()` · `look()` · `lookAt(deg)` | 따라오기(`follow_state`) · 6초 바라보기 · 부른 쪽으로 돈 뒤 바라보기(`look_state`) |
| `startListening()` · `stopListening()` | Temi 음성 인식 시작·중지 → `asr`, `listen_state` |
| `getLocations()` · `setServerUrl(url)` · `getServerUrl()` | 위치 목록 JSON · 서버 주소 저장 후 다시 불러오기 · 조회 |
| `isReady()` · `version()` | 로봇 준비 여부 · 브리지 버전 문자열 |
| `getContacts()` | temi 연락처 `[{"name","role","admin"}]` JSON 문자열(관리자 먼저) |
| `startCall(contact, label)` | `contact` = `"admin"` 또는 연락처 이름으로 영상통화. 반환 `{"ok","session"?,"name"?,"reason"?}`(reason `no_contact`·`not_ready`·`error`·`no_session`). 끊는 API 는 SDK 에 없다 |
| `getBattery()` | `{"level":0~100,"charging":bool}` JSON 문자열, 모르면 `"null"` |
| `drive(dir)` · `driveStop()` | `forward`·`back`·`left`·`right`. 누르는 동안 되풀이해 부르고, 500 ms 동안 새 호출이 없으면 앱이 스스로 멈춘다. 속도는 0.4 로 묶음 → `drive_state` |

## 브리지: 로봇 → 화면 (`window.onTemiEvent(ev)`)

함수가 아직 없으면 `window.__temiEventQueue` 배열에 쌓아 둔다.

| `ev.type` | 필드 · 뜻 |
|---|---|
| `arrived` · `failed` | `location`, `reason`(실패) — 이동 완료·실패. 저장 위치(`here`)는 0.30 m 안에 1.5초 머물면 도착(`by:'position'`) |
| `goto_status` | `location`, `status` — start·calculating·going·reposing (참고용) |
| `tts_done` | `status`, `reason`? |
| `asr` · `listen_state` | `text` · `on`, `reason`?(이동 중이면 `moving`) |
| `person` | `present`, `detection`, `reason`? — 사람 감지. 감지 모드를 켜지 못하면 `detection:false` |
| `wake` · `look_state` | "헤이 테미" 방향 `direction`·`yaw` · `lookAt` 진행(`turning`·`watching`·`skipped_turn`) |
| `follow_state` · `mark` | 따라오기 상태 · `markHere` 결과 |
| `call_state` · `call_event` | 건 통화의 상태(`STARTED`·`DECLINED`·`ENDED`) · 들어오고 나가는 통화 이벤트 |
| `drive_state` | `on`, `reason`?, `status`?(`obstacle`) — 방향 조작 시작·끝 |
| `battery` | `level`, `charging` — 값이 바뀔 때만 |
| `app_state` · `ready` | 앱이 보임·가려짐(`visible`·`hidden`) · 로봇 준비 |

```js
window.onTemiEvent = (ev) => {
  if (ev.type === 'arrived') client.cmd('robot_arrived', { location: ev.location });
  if (ev.type === 'failed')  client.cmd('robot_failed',  { location: ev.location, reason: ev.reason });
  if (ev.type === 'asr')     client.cmd('child_say',     { text: ev.text });
};
(window.__temiEventQueue || []).forEach(window.onTemiEvent);
```

## 동작 메모

- 앱이 가려지면(Temi 통화 화면·시스템 창·홈 버튼) 리스너를 떼고 멈춘다. 그 순간 진행 중이던 이동·듣기·TTS 는 `reason:'stopped'` 로 끝을 알린다. 가려진 동안의 이동·말하기·듣기 명령은 실행하지 않고 `reason:'background'` 로 돌려준다. 통화가 끝나고 2.5초 뒤에도 앱이 가려져 있으면 앱을 앞으로 가져온다.
- `startListening()` 은 Temi `wakeup()` 을 부르는데, 이것이 진행 중인 이동을 취소하므로 이동 중에는 듣기를 거절한다.
- Temi 자체 사람 감지는 Temi 설정 「사용자 추적하기」를 켜야 동작한다.
- 에뮬레이터·일반 태블릿에서는 로봇 준비가 오지 않으므로 로봇 기능은 모두 `failed`/`skipped` 로 돌아오고 WebView 만 동작한다.
- 방향이 반대일 때: 방향 조작 좌우는 `DriveHold.LEFT_SIGN`, 회전은 `TemiController.SDK_TURN_SIGN` 을 `-1` 로 바꾼다("날 봐" 방향은 서버 `.env` 의 `LOOK_DIR_SIGN`).
- 디버깅: 노트북 Chrome `chrome://inspect` 로 WebView 를 본다. 로봇 쪽 로그는 `adb logcat -s TemiController`.
