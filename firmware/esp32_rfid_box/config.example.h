// esp32_rfid_box 설정 예시.
// 이 파일을 같은 폴더에 config.h 로 복사한 뒤 값을 채운다. config.h 는 git에 올리지 않는다.
// (2026-12-15) 같은 스케치를 ESP32(FQBN esp32:esp32:esp32)와, ESP32 가 오기 전 임시로 D1 R1(ESP8266, FQBN esp8266:esp8266:d1)에
// 올릴 수 있다. 보드는 Arduino IDE 의 보드 선택(FQBN)으로 정해지므로 이 파일에 보드를 적을 것은 없다. 아래 값은 두 보드가 같다.
// D1 R1 배선은 firmware/README.md 3.2 — 받침용 D1 은 문 패널(d1_door_env_panel)과 같은 핀을 쓰므로 다른 보드여야 한다.
#pragma once

// ---- Wi-Fi (2.4GHz만 지원) ----
#define WIFI_SSID      "your-ssid"
#define WIFI_PASSWORD  "your-password"

// ---- 서버 (poc/server). 팀 공유기 안 노트북 주소(2026-11-24 고정 할당 192.168.1.4), 끝에 슬래시 없이 ----
#define SERVER_URL     "http://192.168.1.4:8000"
// poc/.env 의 DEVICE_SHARED_TOKEN 과 같은 값
#define DEVICE_TOKEN   "change-this-token"

// ---- 두 번째 Wi-Fi (선택, 2026-12-01) — 팀 공유기와 아이패드 핫스팟을 번갈아 쓸 때 ----
// 부팅 때 주변 Wi-Fi 를 한 번 훑어 1번(위 WIFI_SSID)이 보이면 1번, 1번이 없고 2번이 보이면 2번에 붙고,
// 붙은 망과 짝인 서버(1번 SERVER_URL · 2번 SERVER2_URL)로 보낸다. 한 망에서 연속 2번 못 붙으면 다른 망으로 바꾼다.
// 안 쓰면 아래 줄을 주석인 채로 둔다(예전처럼 1번만).
// - 이름은 바이트 그대로 비교한다. 아이패드 이름 「○○’s iPad」의 ’ 는 곧은 ' 가 아니라 굽은 따옴표(UTF-8 E2 80 99)다.
//   부팅 때 시리얼 모니터에 찍히는 "보이는 Wi-Fi" 목록의 "..." 를 따옴표째 그대로 복사해 넣으면 된다.
//   \xHH 바로 뒤에 0-9·a-f·A-F 글자가 오면 C 가 한 글자로 읽으므로 그 자리에서 " " 로 끊는다(목록도 그렇게 찍힌다).
// - 아이패드 핫스팟은 설정 → 개인용 핫스팟 → 「호환성 최대화」를 켜야 2.4GHz 로 보인다(ESP32 · ESP8266 모두 2.4GHz 만).
// - SERVER2_URL: 노트북을 핫스팟에 붙이고 `ipconfig getifaddr en0` 로 확인한 주소(예: 172.20.10.5), 끝에 슬래시 없이.
//   비우면 2번에서도 SERVER_URL 로 보낸다.
// #define WIFI2_SSID      "Name" "\xE2\x80\x99" "s iPad"
// #define WIFI2_PASSWORD  "hotspot-password"
// #define SERVER2_URL     "http://172.20.10.5:8000"

// ---- 서버에 못 닿으면 다른 망으로 (선택, 2026-12-08) — 두 번째 Wi-Fi 를 적었을 때만 쓴다. 안 적으면 아래 기본값 ----
// Wi-Fi 는 붙었는데 그 망에서 서버(노트북)에 연결부터 안 되면(인터넷 없는 팀 공유기에 붙었는데 노트북은 핫스팟에 있는 날)
// 연속 SERVER_FAIL_SWITCH 번이고, 처음 못 닿은 지 NET_MIN_DWELL_MS 가 지나도록 한 번도 안 닿았고, 그 망에 붙은 지도
// NET_MIN_DWELL_MS 가 지났을 때 다른 망으로 바꾼다 — 노트북 서버를 몇 초 다시 켜는 동안의 실패로는 바꾸지 않는다. 서버가 4xx·5xx 로라도
// 답하면 닿은 것이라 세지 않는다. 보낼 것이 PROBE_INTERVAL_MS 동안 없으면(붙은 직후에는 바로) GET /api/health 로 확인한다 —
// 서버에 못 닿으면 그때 PROBE_TIMEOUT_MS 까지 loop 가 멈춘다. 한 망만 적었으면 세지도 확인하지도 않는다(예전 그대로).
// #define SERVER_FAIL_SWITCH  3       // 연속 이만큼 서버에 못 닿으면 바꾼다 (1~255)
// #define NET_MIN_DWELL_MS    60000   // 서버에 이만큼 계속 못 닿고 그 망에도 이만큼 머물러야 바꾼다 (재시작에 안 튀게 · 번갈아 튀지 않게)
// #define PROBE_INTERVAL_MS   60000   // 서버에 이만큼 요청이 없으면 확인 요청
// #define PROBE_TIMEOUT_MS    1500    // 확인 요청의 연결·읽기 한도 (1~65535)

// ---- 이 받침이 어느 박스인지: "box1" | "box2" | "box3" (SPEC 4.3 reader_id) ----
#define BOX_ID         "box1"

// ---- 동작 파라미터 ----
#define POLL_INTERVAL_MS      200    // 태그 폴링 주기
#define PRESENT_CONFIRM_COUNT 3      // 같은 UID가 연속 몇 번 읽히면 present=true
#define ABSENT_TIMEOUT_MS     1500   // 이 시간 동안 미검출이면 present=false
#define HTTP_TIMEOUT_MS       3000   // HTTP 연결·읽기 타임아웃 (서버 미응답 시 한 번의 전송이 loop 를 막는 최대 시간)
#define RETRY_INTERVAL_MS     3000   // 전송 실패 첫 재시도 주기 (연속 실패마다 2배로 늘어남)
#define RETRY_MAX_INTERVAL_MS 30000  // 백오프 상한
#define EVENT_QUEUE_SIZE      4      // 전송 실패 이벤트 링버퍼 크기 (태그 교체 시 "T1 false, T2 true" 쌍을 보존)
#define WIFI_BOOT_WAIT_MS     8000   // 부팅 시 Wi-Fi 블로킹 대기 (setup 에서만)
#define WIFI_RETRY_MS         30000  // loop 에서 끊김이 계속될 때 WiFi.reconnect() 를 다시 부르는 간격 (비블로킹)

// ---- RC522 핀 바꾸기 (선택, 2026-12-15) — 적지 않으면 보드별 기본 배선. 코드에는 GPIO 번호 (D1 R1 보드 글자가 아니다) ----
// 부팅 때 시리얼에 "RC522 SS=GPIO.. RST=GPIO.. · SPI SCK=.. MISO=.. MOSI=.. (보드)" 로 지금 쓰는 핀이 찍힌다.
// #define RC522_SS_PIN   5      // ESP32 기본 5 · D1 R1 기본 15 (글자 D10)
// #define RC522_RST_PIN  27     // ESP32 기본 27 · D1 R1 기본 4 (글자 D4 또는 D14)
// #define RC522_SCK_PIN  18     // ESP32 만. D1 R1 은 GPIO14 고정 — 적으면 컴파일 오류로 알려 준다
// #define RC522_MISO_PIN 19     // ESP32 만. D1 R1 은 GPIO12 고정
// #define RC522_MOSI_PIN 23     // ESP32 만. D1 R1 은 GPIO13 고정

// ---- 선택: Firebase RTDB 에도 같은 값을 쓴다 (ESP32 만, 미검증). 쓰려면 주석을 풀고 값 채우기. D1 R1 에서 켜면 컴파일 오류 ----
// #define USE_FIREBASE
// #define FIREBASE_API_KEY       "..."
// #define FIREBASE_DATABASE_URL  "https://<내-프로젝트>.firebaseio.com"
// #define FIREBASE_USER_EMAIL    "device@example.com"
// #define FIREBASE_USER_PASSWORD "..."
// #define FIREBASE_ROOT_PATH     "temiQuest/devices"
