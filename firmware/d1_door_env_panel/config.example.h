// d1_door_env_panel 설정 예시.
// 이 파일을 같은 폴더에 config.h 로 복사한 뒤 값을 채운다. config.h 는 Wi-Fi 비밀번호가 들어가므로 git 에 올리지 않는다.
#pragma once

// ---- Wi-Fi (ESP8266 은 2.4GHz 만) ----
#define WIFI_SSID      "your-ssid"
#define WIFI_PASSWORD  "your-password"

// ---- 서버 (poc/server). 팀 공유기 안 노트북 주소(2026-11-24 고정 할당 192.168.1.4), 끝에 슬래시 없이 ----
#define SERVER_URL     "http://192.168.1.4:8000"
// poc/.env 의 DEVICE_SHARED_TOKEN 과 같은 값을 적는다
#define DEVICE_TOKEN   "your-device-token"

// ---- 두 번째 Wi-Fi (선택, 2026-12-01) — 팀 공유기와 아이패드 핫스팟을 번갈아 쓸 때 ----
// 부팅 때 주변 Wi-Fi 를 한 번 훑어 1번(위 WIFI_SSID)이 보이면 1번, 1번이 없고 2번이 보이면 2번에 붙고,
// 붙은 망과 짝인 서버(1번 SERVER_URL · 2번 SERVER2_URL)로 보낸다. 한 망에서 연속 2번 못 붙으면 다른 망으로 바꾼다.
// 안 쓰면 아래 줄을 주석인 채로 둔다(예전처럼 1번만).
// - 이름은 바이트 그대로 비교한다. 아이패드 이름 「○○’s iPad」의 ’ 는 곧은 ' 가 아니라 굽은 따옴표(UTF-8 E2 80 99)다.
//   부팅 때 시리얼 모니터에 찍히는 "보이는 Wi-Fi" 목록의 "..." 를 따옴표째 그대로 복사해 넣으면 된다.
//   \xHH 바로 뒤에 0-9·a-f·A-F 글자가 오면 C 가 한 글자로 읽으므로 그 자리에서 " " 로 끊는다(목록도 그렇게 찍힌다).
// - 아이패드 핫스팟은 설정 → 개인용 핫스팟 → 「호환성 최대화」를 켜야 2.4GHz 로 보인다(ESP8266 은 2.4GHz 만).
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

// 방 공기 값을 보낼 때의 이름 (SPEC 20.2)
#define DEVICE_ID      "panel1"

// ---- 문 리드 스위치 (한쪽 GPIO, 다른쪽 GND · INPUT_PULLUP). 코드에는 GPIO 번호 — 보드 글자는 README ----
#define DOOR_ENTRANCE_PIN 14   // 현관 (D1 R1 글자 D5/D13)
#define DOOR_KITCHEN_PIN  12   // 주방 안전문 (D1 R1 글자 D6/D12)

// 문이 "열렸을 때" 핀이 읽히는 값. LOW = 자석이 멀어지면 접점이 붙는 스위치, HIGH = 자석이 가까울 때 접점이 붙는 스위치.
// 구매한 5C-38(NC)은 판매처 자료가 서로 달라 우선 LOW 로 둔다 — **문마다 자석 시험으로 확인할 것** (README "문 극성 자석 시험").
#define DOOR_ENTRANCE_OPEN_LEVEL LOW
#define DOOR_KITCHEN_OPEN_LEVEL  LOW

// ---- I2C (PM2008M + SHT31 이 같은 선을 쓴다) ----
#define I2C_SDA_PIN       4    // D1 R1 글자 D4/D14
#define I2C_SCL_PIN       5    // D1 R1 글자 D3/D15
#define I2C_CLOCK_HZ      100000   // PM2008M 사양: 100kHz 이하

// ---- PM2008M 미세먼지 ----
// CTL(2번 핀)을 GND 에 붙이면 I2C(주소 0x28). 연결 케이블에 CTL 선이 없어 I2C 로 못 쓰면 아래 주석을 풀어 UART 로.
// #define PM_USE_UART
#define PM_UART_RX_PIN    13   // 센서 TXD(4번 핀) → 이 핀 (D1 R1 글자 D7/D11)
#define PM_UART_TX_PIN    16   // 이 핀 → 센서 RXD(5번 핀) (D1 R1 글자 D2)
#define PM_UART_BAUD      9600
#define PM_WARMUP_MS      10000   // 켜고 이 시간 뒤부터 읽는다 (팬·레이저 안정)
#define PM_READ_INTERVAL_MS 3000  // 읽기 간격 (사양: 1초보다 길게)
#define PM_STALE_MS       20000   // 마지막 정상 값이 이보다 오래되면 값이 없다고 보고 보내지 않는다

// ---- SHT31 온습도 (DFRobot SEN0331, VCC 는 3V3) — 없으면 아래 줄을 지운다(온습도 없이 보냄) ----
#define USE_SHT31
#define SHT31_ADDR        0x45    // SEN0331 기본 주소

// ---- 동작 파라미터 ----
#define ENV_SEND_INTERVAL_MS  30000  // 방 공기 값을 보내는 간격 (SPEC 20.2: 30초마다)
#define DEBOUNCE_MS           60     // 같은 값이 이 시간 유지돼야 문 변화로 인정
#define DOOR_RESYNC_MS        60000  // 두 문 모두 바뀌지 않아도 이 간격마다 지금 상태를 다시 보낸다 (서버 재시작·리셋 뒤 복구)
#define HTTP_TIMEOUT_MS       3000   // HTTP 연결·읽기 타임아웃 (서버 미응답 시 한 번의 전송이 loop 를 막는 최대 시간)
#define RETRY_INTERVAL_MS     3000   // 전송 실패 첫 재시도 간격 (연속 실패마다 2배)
#define RETRY_MAX_INTERVAL_MS 30000  // 백오프 상한
#define WIFI_BOOT_WAIT_MS     8000   // 부팅 때 Wi-Fi 블로킹 대기 (setup 에서만)
#define WIFI_RETRY_MS         30000  // 끊김이 계속될 때 WiFi.reconnect() 를 다시 부르는 간격 (비블로킹)
