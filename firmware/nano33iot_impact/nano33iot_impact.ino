// 하원 후 할 일 퀘스트 Temi · Arduino Nano 33 IoT 충격 감지 → 서버 POST /api/device/impact {g}
//
// Temi 몸에 붙여 아이가 Temi 를 때리는 것을 잡는다 (SPEC 4.6 때림 대응). pi/impact_sensor.py(ADXL345)와 같은 일을
// 보드 안의 가속도계(LSM6DS3, I2C 0x6A)로 하고, Wi-Fi(WiFiNINA)로 노트북 서버에 바로 보낸다 — 라즈베리파이와 선을 잇지 않는다.
//
// - 가속도계: 보드 판에 따라 LSM6DS3(WHO_AM_I 0x69)·LSM6DS3TR-C(0x6A)·LSM6DSOX(0x6C — 2026-11-24 팀 보드) — 쓰는 레지스터는 같다.
//   ±16g, 416Hz 로 직접 설정한다(Arduino_LSM6DS3 라이브러리는 ±4g·104Hz 고정이라 짧고 센 충격을 놓친다).
// - |a| - 1g 가 IMPACT_THRESHOLD_G 를 넘으면 IMPACT_PEAK_MS 동안의 |a| 최댓값을 g 로 보낸다. 큰 충격(2.5g)·10분 횟수 판정은 서버 몫.
// - 보내지 못한 충격은 최근 1건만 들고 있다가 RETRY_INTERVAL_MS 마다 다시 보낸다.
// - DEBUG_PEAKS 1 이면 시리얼 모니터(115200)에 1초마다 최대 흔들림을 찍는다 — 임계값을 현장에서 맞출 때.
// - Wi-Fi 두 개(선택, 2026-12-01): 1번 WIFI_SSID+SERVER_HOST, 2번 WIFI2_SSID+SERVER2_HOST(같은 SERVER_PORT). 부팅 때 한 번 스캔해
//   보이는 Wi-Fi 를 모두 찍고, 1번이 보이면 1번·아니면 2번에 붙어 그 망과 짝인 서버로 보낸다. 한 망에서 2번 연속 실패하면
//   다른 망으로 바꾼다. 고르는 규칙은 wifi_pick.h(노트북 시험 tests/test_nano_wifi_pick.cpp). WIFI2_SSID 가 없거나 "" 면 예전처럼 1번만.
//   부팅 스캔 결과는 남겨 두었다가 시리얼 모니터가 나중에 열리면 다시 찍는다 — 이 보드는 모니터를 열어도 리셋되지 않고,
//   아무도 포트를 열지 않았을 때 찍은 글은 버려지기 때문이다(스케치 시험 tests/test_nano_sketch.cpp).
// - 서버에 못 닿으면 다른 망으로 (두 망일 때만, 2026-12-08): Wi-Fi 는 붙었는데 그 망에 서버가 없는 날(인터넷 없는 팀 공유기는
//   보이는데 노트북은 핫스팟에 있음)을 위해, 서버 요청이 연결 단계에서 실패(TCP 연결 못 함·상태 줄 없이 시간 초과)한 것을 센다.
//   HTTP 상태 줄(4xx·5xx 포함)을 받으면 서버가 그 망에 있는 것이라 0 으로 돌린다. 한 망에서 연속 SERVER_FAIL_SWITCH 번 못 닿았고
//   처음 못 닿은 지 NET_MIN_DWELL_MS 가 지나도록 한 번도 안 닿았으면(그 망에도 그만큼 있었으면) 다른 망으로 바꾼다(연결 실패 때와
//   같은 길) — 노트북 서버를 몇 초 다시 켜는 동안 친 충격으로는 바꾸지 않는다. 충격이 드물어도 알아채도록, 붙은 직후와
//   서버 요청이 PROBE_INTERVAL_MS 동안 없을 때 GET /api/health 를 보낸다(토큰 없음, PROBE_TIMEOUT_MS). 못 보낸 충격은 그대로 두었다가
//   새 서버로 보낸다. 한 망 설정은 확인도 바꾸기도 하지 않는다(예전 그대로).
// 설정은 config.h (config.example.h 를 복사해서 채움, git 에 올리지 않음). 보드: Arduino SAMD Boards → Arduino NANO 33 IoT.

#include <Wire.h>
#include <WiFiNINA.h>
#include "config.h"
#include "wifi_pick.h"

// ---- 두 번째 Wi-Fi (선택). 예전 config.h 에 없으면 1번만 쓴다 ----
#ifndef WIFI2_SSID
#define WIFI2_SSID ""
#endif
#ifndef WIFI2_PASSWORD
#define WIFI2_PASSWORD ""
#endif
#ifndef SERVER2_HOST
#define SERVER2_HOST ""   // 비어 있으면 2번에 붙어도 SERVER_HOST 로 보낸다
#endif
#ifndef WIFI_CONNECT_TIMEOUT_MS
#define WIFI_CONNECT_TIMEOUT_MS 10000   // 두 망일 때만: WiFi.begin 한 번을 기다리는 최대 시간
#endif
#ifndef WL_NETWORKS_LIST_MAXNUM
#define WL_NETWORKS_LIST_MAXNUM 10      // WiFiNINA 가 스캔 한 번에 주는 최대 망 수 (utility/wl_definitions.h)
#endif
// ---- 서버에 못 닿으면 다른 망으로 (두 망일 때만, 2026-12-08). 예전 config.h 에 없으면 아래 값 ----
#ifndef SERVER_FAIL_SWITCH
#define SERVER_FAIL_SWITCH 3            // 지금 망의 서버에 연속 이만큼 못 닿으면 다른 망으로 (1~255)
#endif
#ifndef NET_MIN_DWELL_MS
#define NET_MIN_DWELL_MS 60000          // 서버에 이만큼 계속 못 닿았고 한 망에도 이만큼 있은 뒤에만 서버 때문에 바꾼다 (재시작·왔다 갔다 막기)
#endif
#ifndef PROBE_INTERVAL_MS
#define PROBE_INTERVAL_MS 60000         // 서버에 이만큼 아무 요청도 안 했으면 GET /api/health 로 확인 (망에 붙은 직후에도 한 번)
#endif
#ifndef PROBE_TIMEOUT_MS
#define PROBE_TIMEOUT_MS 1500           // 확인 한 번의 연결·답을 기다리는 시간 (그동안 충격을 못 잰다)
#endif
// ESP 스케치 셋(wifi_multi.h)과 같은 범위. 벗어나면 컴파일 때 멈춘다.
static_assert(SERVER_FAIL_SWITCH >= 1 && SERVER_FAIL_SWITCH <= 255, "SERVER_FAIL_SWITCH 는 1~255");
static_assert(PROBE_TIMEOUT_MS >= 1 && PROBE_TIMEOUT_MS <= 65535,
              "PROBE_TIMEOUT_MS 는 1~65535 (WiFiClient::setConnectionTimeout 이 16비트)");
static const unsigned long CONNECT_TIMEOUT_MAX_MS = 65535;   // setConnectionTimeout 이 받는 최대 (HTTP_TIMEOUT_MS 가 더 크면 자른다)

static const char *const NET_SSID[] = {WIFI_SSID, WIFI2_SSID};
static const char *const NET_PASSWORD[] = {WIFI_PASSWORD, WIFI2_PASSWORD};
static const bool HAS_SECOND_NET = WIFI2_SSID[0] != '\0';
static const uint8_t NET_COUNT = HAS_SECOND_NET ? 2 : 1;

// ---- LSM6DS3 / LSM6DS3TR-C / LSM6DSOX 레지스터 (아래 주소·값은 셋이 같다) ----
static const uint8_t IMU_ADDR = 0x6A;
static const uint8_t REG_WHO_AM_I = 0x0F;
static const uint8_t REG_CTRL1_XL = 0x10;
static const uint8_t REG_CTRL3_C = 0x12;
static const uint8_t REG_STATUS = 0x1E;
static const uint8_t REG_OUTX_L_XL = 0x28;
static const uint8_t CTRL1_XL_416HZ_16G = 0x64;   // ODR_XL=0110(416Hz), FS_XL=01(±16g)
static const uint8_t CTRL3_C_BDU_IFINC = 0x44;    // BDU(읽는 중 값이 바뀌지 않게) + 주소 자동 증가
static const float G_PER_LSB_16G = 0.000488f;     // ±16g 에서 0.488 mg/LSB

static unsigned long peakStartMs = 0, lastSentMs = 0, lastRetryMs = 0, lastWifiTryMs = 0, lastDebugMs = 0;
static bool peakActive = false;
static float peakG = 0.0f, pendingG = 0.0f, debugMaxExcess = 0.0f;
static bool hasPending = false;
static bool imuOk = false;
static uint8_t imuWho = 0;
static unsigned long lastStatusMs = 0, impactsSent = 0;
static const unsigned long STATUS_EVERY_MS = 5000;   // 시리얼에 상태를 이 간격으로 (모니터를 늦게 열어도 보이게)

// ---- Wi-Fi 고르기 상태 ----
static WifiTry wifiNext = {WIFI_NET_FIRST, 0};        // 다음에 begin 할 망과 그 망의 연속 실패 횟수
static uint8_t wifiBegunNet = WIFI_NET_FIRST;         // 마지막으로 begin 한 망 — NINA 는 이 망에만 붙을 수 있다
static uint8_t wifiActiveNet = WIFI_NET_FIRST;        // 붙은(끊겼으면 마지막으로 붙었던) 망 — 서버 주소를 이것으로 고른다
// 부팅 때 1번·2번이 보였을 수 있는지 — 스캔이 실패했으면 모르는 것이라 true (그러면 시도마다 번갈지 않고 연속 2번 실패해야 바꾼다)
static bool wifiWasConnected = false, wifiEverConnected = false, wifiMaybeVisibleAtBoot = false;
// 지금 망에서 서버에 닿는지 (두 망일 때만 쓴다). 망에 붙을 때마다 새로 시작한다.
static ServerWatch serverWatch = serverWatchFor(0);
static const int HTTP_NO_CONNECT = -1;   // 서버에 TCP 연결을 못 함 (그 망에 서버가 없음·꺼짐)

// ---- 부팅 스캔 결과: 시리얼 모니터를 늦게 열어도 다시 찍으려고 남겨 둔다 (망 10개 × 40B = 약 400B) ----
struct SavedNetwork {
  int32_t rssi;
  uint8_t channel;
  char ssid[SSID_MAX_BYTES + 1];
};
struct BootScan {
  bool ran;        // 스캔을 했는지 (Wi-Fi 모듈이 없으면 안 함)
  bool failed;     // scanNetworks 가 실패를 돌려줬는지
  uint8_t count;   // 남긴 망 수 (많아야 WL_NETWORKS_LIST_MAXNUM)
  WifiSeen seen;   // 설정한 1번·2번이 보였는지
  SavedNetwork nets[WL_NETWORKS_LIST_MAXNUM];
};
static BootScan bootScan = {};
static bool hostWasOpen = false;   // 지난번에 볼 때 노트북에서 시리얼 포트를 열어 두었는지

static const char *wifiStatusName(int st) {
  switch (st) {
    case WL_CONNECTED: return "연결됨";
    case WL_NO_SSID_AVAIL: return "그 이름의 Wi-Fi 가 안 보임(2.4GHz 인지 확인)";
    case WL_CONNECT_FAILED: return "연결 실패(비밀번호 확인)";
    case WL_CONNECTION_LOST: return "연결 끊김";
    case WL_DISCONNECTED: return "끊김";
    case WL_IDLE_STATUS: return "대기";
    case WL_NO_MODULE: return "Wi-Fi 모듈 없음";
    default: return "기타";
  }
}

// SSID 를 "..." 로 찍는다. 한글·’ 같은 바이트는 \xHH 라서 ' 와 ’ 가 다른 것이 눈에 보이고, config.h 에 그대로 붙여 넣을 수 있다.
static void printSsid(const char *ssid) {
  char escaped[SSID_ESCAPED_SIZE];
  wifiEscapeSsid(ssid, escaped, sizeof(escaped));
  Serial.print('"');
  Serial.print(escaped);
  Serial.print('"');
}

// 1번("팀 공유기 이름") 모양
static void printNet(uint8_t net) {
  Serial.print(net + 1);
  Serial.print("번(");
  printSsid(NET_SSID[net]);
  Serial.print(")");
}

static const char *serverHostFor(uint8_t net) {
  return wifiServerHost(net, SERVER_HOST, SERVER2_HOST);
}

static void printServer(uint8_t net) {
  Serial.print(serverHostFor(net));
  Serial.print(":");
  Serial.print(SERVER_PORT);
}

static void printStatus() {
  Serial.print("[상태] 가속도계 ");
  Serial.print(imuOk ? "OK" : "못 찾음");
  Serial.print(" (0x");
  Serial.print(imuWho, HEX);
  Serial.print(")");
  Serial.print(" · Wi-Fi ");
  const int st = WiFi.status();
  if (st == WL_CONNECTED) {
    printNet(wifiActiveNet);
    Serial.print(" 연결됨 IP ");
    Serial.print(WiFi.localIP());
    Serial.print(" RSSI ");
    Serial.print(WiFi.RSSI());
    Serial.print(" → 서버 ");
    printServer(wifiActiveNet);
    if (HAS_SECOND_NET && serverWatch.failsInRow > 0) {
      Serial.print(" · 서버에 연속 ");
      Serial.print(serverWatch.failsInRow);
      Serial.print("번 못 닿음");
    }
  } else {
    Serial.print(wifiStatusName(st));
    Serial.print(" · 다음 시도 ");
    printNet(wifiNext.net);
    if (wifiNext.failsInRow > 0) {
      Serial.print(" (연속 실패 ");
      Serial.print(wifiNext.failsInRow);
      Serial.print(")");
    }
  }
  Serial.print(" · NINA ");
  Serial.print(WiFi.firmwareVersion());
  Serial.print(" (라이브러리 권장 ");
  Serial.print(WIFI_FIRMWARE_LATEST_VERSION);
  Serial.print(") · 보낸 충격 ");
  Serial.print(impactsSent);
  Serial.print(hasPending ? " · 못 보낸 1건 있음" : "");
  Serial.println();
}

static bool imuWrite(uint8_t reg, uint8_t val) {
  Wire.beginTransmission(IMU_ADDR);
  Wire.write(reg);
  Wire.write(val);
  return Wire.endTransmission() == 0;
}

static bool imuRead(uint8_t reg, uint8_t *buf, uint8_t n) {
  Wire.beginTransmission(IMU_ADDR);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom(IMU_ADDR, n) != n) return false;
  for (uint8_t i = 0; i < n; i++) buf[i] = Wire.read();
  return true;
}

static bool imuBegin() {
  uint8_t who = 0;
  if (!imuRead(REG_WHO_AM_I, &who, 1)) return false;
  imuWho = who;
  if (who != 0x69 && who != 0x6A && who != 0x6C) {   // 0x69 LSM6DS3, 0x6A LSM6DS3TR-C, 0x6C LSM6DSOX (보드 판에 따라 다름)
    Serial.print("IMU WHO_AM_I 가 다름: 0x");
    Serial.println(who, HEX);
    return false;
  }
  return imuWrite(REG_CTRL3_C, CTRL3_C_BDU_IFINC) && imuWrite(REG_CTRL1_XL, CTRL1_XL_416HZ_16G);
}

// 새 가속도 값이 있으면 |a|(g) 를 돌려주고, 없으면 -1
static float imuReadMagnitude() {
  uint8_t st = 0;
  if (!imuRead(REG_STATUS, &st, 1) || !(st & 0x01)) return -1.0f;
  uint8_t b[6];
  if (!imuRead(REG_OUTX_L_XL, b, 6)) return -1.0f;
  float ax = (int16_t)(b[1] << 8 | b[0]) * G_PER_LSB_16G;
  float ay = (int16_t)(b[3] << 8 | b[2]) * G_PER_LSB_16G;
  float az = (int16_t)(b[5] << 8 | b[4]) * G_PER_LSB_16G;
  return sqrtf(ax * ax + ay * ay + az * az);
}

// 부팅 때 한 번: 주변 Wi-Fi 를 훑어 bootScan 에 남기고 설정한 망이 보이는지 본다. 2초 넘게 걸린다(하나도 없으면 최대 20초).
// Nano 33 IoT 는 2.4GHz 만 보인다. 이름은 WiFiNINA 가 다음 스캔 때 덮어쓰고 RSSI·채널은 물을 때마다 NINA 에 묻기 때문에 복사해 둔다.
static void scanWifi() {
  Serial.println("주변 Wi-Fi 스캔 중 (2.4GHz 만 보임) …");
  const int8_t found = WiFi.scanNetworks();
  bootScan.ran = true;
  bootScan.failed = found < 0;
  for (int8_t i = 0; i < found && bootScan.count < WL_NETWORKS_LIST_MAXNUM; i++) {
    SavedNetwork &saved = bootScan.nets[bootScan.count++];
    wifiCopySsid(WiFi.SSID((uint8_t)i), saved.ssid, sizeof(saved.ssid));
    saved.rssi = WiFi.RSSI((uint8_t)i);
    saved.channel = WiFi.channel((uint8_t)i);
    for (uint8_t net = 0; net < NET_COUNT; net++) {
      if (wifiSsidSame(saved.ssid, NET_SSID[net])) bootScan.seen = wifiMarkSeen(bootScan.seen, net);
    }
  }
}

// 남긴 망 한 줄: `  "이름" RSSI -48 채널 6 ← 2번`
static void printSavedNetwork(const SavedNetwork &saved) {
  Serial.print("  ");
  printSsid(saved.ssid);
  if (!wifiTextSet(saved.ssid)) Serial.print("(숨긴 이름)");
  Serial.print(" RSSI ");
  Serial.print(saved.rssi);
  Serial.print(" 채널 ");
  Serial.print(saved.channel);
  for (uint8_t net = 0; net < NET_COUNT; net++) {
    if (!wifiSsidSame(saved.ssid, NET_SSID[net])) continue;
    Serial.print(" ← ");
    Serial.print(net + 1);
    Serial.print("번");
  }
  Serial.println();
}

// 남겨 둔 스캔 결과: 보이는 망을 모두 찍고, 설정했는데 안 보인 망에는 2.4GHz 힌트. 스캔이 실패했으면 힌트를 찍지 않는다
// (안 보인 것이 아니라 모르는 것).
static void printBootScan() {
  if (bootScan.failed) {
    Serial.println("Wi-Fi 스캔 실패 — 1번부터 시도");
    return;
  }
  Serial.print("보이는 Wi-Fi ");
  Serial.print(bootScan.count);
  Serial.println("개 (이름은 바이트 그대로, ASCII 밖의 바이트는 \\xHH)");
  for (uint8_t i = 0; i < bootScan.count; i++) printSavedNetwork(bootScan.nets[i]);
  for (uint8_t net = 0; net < NET_COUNT; net++) {
    if (wifiWasSeen(bootScan.seen, net)) continue;
    printNet(net);
    Serial.println(" 이 안 보임 — 2.4GHz 인지 확인 (아이패드 핫스팟은 「호환성 최대화」를 켜야 2.4GHz)");
  }
}

// 설정한 망과 짝인 서버를 한 줄씩 (SERVER2_HOST 를 빠뜨렸는지 부팅 때 보이게)
static void printNetPlan() {
  for (uint8_t net = 0; net < NET_COUNT; net++) {
    Serial.print("Wi-Fi ");
    printNet(net);
    Serial.print(" → 서버 ");
    printServer(net);
    if (net == WIFI_NET_SECOND && !wifiTextSet(SERVER2_HOST)) Serial.print(" (SERVER2_HOST 가 비어 있어 1번 서버로 보냄)");
    Serial.println();
  }
}

// USB 시리얼 모니터가 열려 있는지. Serial 의 bool 검사와 같은 조건(DTR 또는 RTS)이지만 부를 때마다 10ms 쉬지 않는다.
static bool hostSerialOpen() {
  return Serial.dtr() || Serial.rts();
}

// 부팅 Wi-Fi 정보(스캔 결과 · 망과 서버 짝). setup 에서 한 번, 그 뒤 모니터가 (다시) 열리면 한 번 더.
static void printBootWifiInfo() {
  hostWasOpen = hostSerialOpen();
  if (bootScan.ran) printBootScan();
  printNetPlan();
}

// 상태 줄을 찍을 때마다: 그 사이 모니터가 열렸으면 부팅 Wi-Fi 정보를 다시 찍는다. Nano 33 IoT 는 USB 가 칩 안에 있어 모니터를
// 열어도 리셋되지 않고, 아무도 포트를 열지 않았을 때 찍은 글은 버려진다 — 늦게 연 모니터에도 ’ 와 ' 차이·2.4GHz 힌트가 보이게.
// 다시 스캔하지 않으므로 충격 읽기가 멈추지 않는다.
static void reprintBootWifiInfoIfHostOpened() {
  const bool open = hostSerialOpen();
  if (open && !hostWasOpen) {
    Serial.println("(시리얼 모니터가 열려 부팅 때의 Wi-Fi 스캔 결과를 다시 찍음)");
    printBootWifiInfo();
  }
  hostWasOpen = open;
}

static void onWifiConnected() {
  wifiActiveNet = wifiBegunNet;
  wifiNext = makeWifiTry(wifiBegunNet, 0);
  serverWatch = serverWatchFor(millis());   // 이 망에서 처음부터 센다 (바로 확인 요청)
  wifiWasConnected = true;
  wifiEverConnected = true;
  digitalWrite(LED_BUILTIN, HIGH);
  Serial.print("Wi-Fi ");
  printNet(wifiActiveNet);
  Serial.print(" 연결 · IP ");
  Serial.print(WiFi.localIP());
  Serial.print(" → 서버 ");
  printServer(wifiActiveNet);
  Serial.println();
}

static void connectWifi() {
  lastWifiTryMs = millis();
  wifiBegunNet = wifiNext.net;
  Serial.print("Wi-Fi 연결 시도: ");
  printNet(wifiBegunNet);
  Serial.println();
  WiFi.begin(NET_SSID[wifiBegunNet], NET_PASSWORD[wifiBegunNet]);   // 수 초 걸릴 수 있다 (그동안 충격은 못 잰다)
  const int st = WiFi.status();
  if (st == WL_CONNECTED) {
    onWifiConnected();
    return;
  }
  digitalWrite(LED_BUILTIN, LOW);
  wifiNext = wifiAfterFailure(wifiNext, HAS_SECOND_NET, wifiSwitchAfter(wifiMaybeVisibleAtBoot, wifiEverConnected));
  Serial.print("연결 실패(");
  Serial.print(wifiStatusName(st));
  Serial.print(") — 잠시 뒤 ");
  printNet(wifiNext.net);
  Serial.println(wifiNext.net == wifiBegunNet ? " 다시 시도" : " 로 바꿔 시도");
}

// loop 마다: 늦게 붙은 연결·끊김을 알아채고, 끊겨 있으면 WIFI_RETRY_MS 마다 다시 붙는다.
static void wifiTick(unsigned long now) {
  if (WiFi.status() == WL_CONNECTED) {
    if (!wifiWasConnected) onWifiConnected();   // begin 이 실패로 돌아온 뒤에 붙은 경우
    return;
  }
  if (wifiWasConnected) {
    wifiWasConnected = false;
    digitalWrite(LED_BUILTIN, LOW);
    Serial.print("Wi-Fi ");
    printNet(wifiActiveNet);
    Serial.println(" 끊김");
  }
  if (now - lastWifiTryMs >= WIFI_RETRY_MS) connectWifi();
}

// 지금 망의 서버에 요청 한 번 보내고 상태 줄의 코드(200 등)를 돌려준다. 연결을 못 하면 HTTP_NO_CONNECT, 답이 없으면 0.
// request 는 "POST /api/device/impact" 처럼 메서드와 경로. body 가 있으면 JSON 본문 + X-Device-Token 을 붙이고,
// NULL 이면 본문·토큰 없이 보낸다(확인 요청 GET /api/health 는 토큰이 필요 없다).
static int serverRequest(const char *request, const String *body, unsigned long timeoutMs) {
  const char *host = serverHostFor(wifiActiveNet);
  WiFiClient client;
  client.setTimeout(timeoutMs);
  // 두 망일 때만 TCP 연결도 timeoutMs 안에 끝내게 한다(그 망에 서버가 없을 때 오래 막지 않게). 한 망이면 예전 그대로.
  if (HAS_SECOND_NET) {
    client.setConnectionTimeout((uint16_t)(timeoutMs < CONNECT_TIMEOUT_MAX_MS ? timeoutMs : CONNECT_TIMEOUT_MAX_MS));
  }
  if (!client.connect(host, SERVER_PORT)) {
    Serial.print("서버 ");
    printServer(wifiActiveNet);
    Serial.println(" 에 연결 못 함");
    return HTTP_NO_CONNECT;
  }
  client.print(request);
  client.print(" HTTP/1.1\r\nHost: ");
  client.print(host);
  client.print(":");
  client.print(SERVER_PORT);
  if (body != NULL) {
    client.print("\r\nContent-Type: application/json\r\nX-Device-Token: ");
    client.print(DEVICE_TOKEN);
    client.print("\r\nContent-Length: ");
    client.print(body->length());
  }
  client.print("\r\nConnection: close\r\n\r\n");
  if (body != NULL) client.print(*body);
  const unsigned long t0 = millis();
  while (!client.available() && client.connected() && millis() - t0 < timeoutMs) delay(5);
  const String status = client.readStringUntil('\n');   // "HTTP/1.1 200 OK"
  client.stop();
  return status.length() >= 12 ? (int)status.substring(9, 12).toInt() : 0;
}

// 두 망일 때만: 서버 요청 한 번의 결과를 센다. HTTP 상태 줄을 받았으면(4xx·5xx 라도) 서버가 이 망에 있는 것이다.
static void noteServerTry(int code) {
  if (!HAS_SECOND_NET) return;
  const unsigned long now = millis();
  serverWatch = serverWatchAfterTry(serverWatch, serverReached(code), now);
  if (serverWatch.failsInRow == 0) return;
  Serial.print("서버에 연속 ");
  Serial.print(serverWatch.failsInRow);
  Serial.print("번 못 닿음 (처음 못 닿은 지 ");
  Serial.print((now - serverWatch.firstFailMs) / 1000);
  Serial.print("초 — 연속 ");
  Serial.print(SERVER_FAIL_SWITCH);
  Serial.print("번 이상이고 ");
  Serial.print(NET_MIN_DWELL_MS / 1000);
  Serial.println("초 넘게 계속 못 닿으면 다른 망으로)");
}

static bool postImpact(float g) {
  if (WiFi.status() != WL_CONNECTED) return false;
  const String body = String("{\"g\":") + String(g, 2) + "}";
  const int code = serverRequest("POST /api/device/impact", &body, HTTP_TIMEOUT_MS);
  if (code != HTTP_NO_CONNECT) {
    Serial.print("충격 ");
    Serial.print(g, 2);
    Serial.print("g 보냄 → HTTP ");
    Serial.println(code);
  }
  noteServerTry(code);
  const bool ok = code >= 200 && code < 300;
  if (ok) impactsSent++;
  return ok;
}

// 두 망일 때만: 서버에 PROBE_INTERVAL_MS 동안 아무 요청도 안 했으면(이 망에 붙은 직후 포함) GET /api/health 로 닿는지 본다.
// 충격 꼭대기를 재는 중이거나 못 보낸 충격이 있으면(다시 보내기가 확인을 겸한다) 보내지 않는다.
// 확인하는 동안 loop 가 멈춰 충격을 못 잰다: 서버가 있으면 수십 ms, 없으면 연결 시간 제한 PROBE_TIMEOUT_MS 쯤.
static void probeServerIfIdle(unsigned long now) {
  if (!HAS_SECOND_NET || !wifiWasConnected || peakActive || hasPending) return;
  if (!serverProbeDue(serverWatch, now, PROBE_INTERVAL_MS)) return;
  const int code = serverRequest("GET /api/health", NULL, PROBE_TIMEOUT_MS);
  if (code != HTTP_NO_CONNECT) {
    Serial.print("서버 확인 ");
    printServer(wifiActiveNet);
    Serial.print(" → HTTP ");
    Serial.println(code);
  }
  noteServerTry(code);
}

// 두 망일 때만: 지금 망의 서버에 연속 SERVER_FAIL_SWITCH 번 못 닿았고 처음 못 닿은 지(그리고 이 망에 붙은 지) NET_MIN_DWELL_MS 가
// 지났으면 다른 망으로 바꾼다(serverSwitchDue). 짧은 서버 재시작은 그 안에 다시 닿아 횟수가 0 이 된다.
// 바꾸는 길은 연결이 2번 실패했을 때와 같다(connectWifi) — 새 망에 못 붙으면 그 규칙대로 돌아온다.
// 못 보낸 충격은 그대로 두었다가 새 망의 서버로 다시 보낸다.
static void switchWifiIfServerUnreachable(unsigned long now) {
  if (!wifiWasConnected || peakActive) return;
  if (!serverSwitchDue(serverWatch, HAS_SECOND_NET, now, SERVER_FAIL_SWITCH, NET_MIN_DWELL_MS)) return;
  const uint8_t to = wifiOtherNet(wifiActiveNet);
  Serial.print("서버(");
  printServer(wifiActiveNet);
  Serial.print(")에 ");
  Serial.print(serverWatch.failsInRow);
  Serial.print("번 못 닿음 → Wi-Fi ");
  printNet(to);
  Serial.println("으로 바꿈");
  wifiNext = makeWifiTry(to, 0);
  wifiWasConnected = false;   // 바꾸는 것이라 "끊김" 줄은 찍지 않는다
  WiFi.disconnect();
  connectWifi();
}

static void blink(int times) {
  for (int i = 0; i < times; i++) {
    digitalWrite(LED_BUILTIN, LOW);
    delay(60);
    digitalWrite(LED_BUILTIN, HIGH);
    delay(60);
  }
}

void setup() {
  Serial.begin(115200);
  unsigned long t0 = millis();
  while (!Serial && millis() - t0 < 4000) {}     // USB 에 시리얼 모니터가 없어도 4초 뒤 그냥 시작
  pinMode(LED_BUILTIN, OUTPUT);
  Wire.begin();
  Wire.setClock(400000);
  imuOk = imuBegin();
  if (!imuOk) {
    while (true) {                                // 고장 표시: 3번 깜빡임 반복 + 5초마다 알림
      Serial.println("가속도계를 못 찾았어요 — 보드가 Nano 33 IoT 인지 보세요");
      for (int i = 0; i < 5; i++) { blink(3); delay(600); }
    }
  }
  Serial.println("가속도계 준비됨 (±16g, 416Hz)");
  if (WiFi.status() == WL_NO_MODULE) {
    Serial.println("Wi-Fi 모듈이 없어요");
  } else {
    scanWifi();
    wifiMaybeVisibleAtBoot = bootScan.failed || bootScan.seen.first || bootScan.seen.second;
    wifiNext = wifiFirstTry(bootScan.seen.first, bootScan.seen.second, HAS_SECOND_NET);
  }
  // 두 망일 때만: 안 보이는 망에 begin 하면 라이브러리 기본(50초)을 다 기다리므로 줄인다. 한 망이면 예전 그대로.
  if (HAS_SECOND_NET) WiFi.setTimeout(WIFI_CONNECT_TIMEOUT_MS);
  printBootWifiInfo();
  connectWifi();
}

void loop() {
  unsigned long now = millis();
  if (now - lastStatusMs >= STATUS_EVERY_MS) {
    lastStatusMs = now;
    reprintBootWifiInfoIfHostOpened();
    printStatus();
  }
  wifiTick(now);

  float mag = imuReadMagnitude();
  if (mag >= 0.0f) {
    float excess = mag - 1.0f;
    if (excess > debugMaxExcess) debugMaxExcess = excess;
    if (peakActive) {
      if (mag > peakG) peakG = mag;
      if (now - peakStartMs >= IMPACT_PEAK_MS) {      // 충격 한 번의 꼭대기를 보낸다
        peakActive = false;
        lastSentMs = now;
        blink(1);
        if (!postImpact(peakG)) {
          pendingG = peakG;
          hasPending = true;
          lastRetryMs = now;
        }
      }
    } else if (excess > IMPACT_THRESHOLD_G && now - lastSentMs >= IMPACT_COOLDOWN_MS) {
      peakActive = true;
      peakStartMs = now;
      peakG = mag;
    }
  }

  if (hasPending && !peakActive && now - lastRetryMs >= RETRY_INTERVAL_MS) {
    lastRetryMs = now;
    if (postImpact(pendingG)) hasPending = false;
  }

  // 두 망일 때만. 위에서 요청·연결로 시간이 갔을 수 있어 millis() 를 새로 읽는다.
  probeServerIfIdle(millis());
  switchWifiIfServerUnreachable(millis());

#if DEBUG_PEAKS
  if (now - lastDebugMs >= 1000) {
    lastDebugMs = now;
    Serial.print("최근 1초 최대 흔들림 |a|-1g = ");
    Serial.print(debugMaxExcess, 2);
    Serial.println("g");
    debugMaxExcess = 0.0f;
  }
#endif
}
