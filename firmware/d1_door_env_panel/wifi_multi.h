// Wi-Fi 두 개(팀 공유기 · 아이패드 핫스팟 등) 중 보이는 쪽에 붙고, 붙은 망과 짝인 서버 주소로 보낸다 (2026-12-01).
//
// esp32_rfid_box · esp32_door_panel · d1_door_env_panel 이 **똑같은 사본**을 쓴다 — Arduino 는 스케치 폴더 밖 파일을
// include 하지 못해서다. 고치면 세 폴더 모두 같게 고친다(firmware/tests/run_tests.sh 가 세 사본이 같은지 먼저 본다).
// 스케치는 이 파일보다 먼저 Arduino.h · Wi-Fi 헤더(ESP8266WiFi.h 또는 WiFi.h) · HTTP 헤더(ESP8266HTTPClient.h 또는
// HTTPClient.h) · config.h 를 include 한다.
//
// - 1번 = WIFI_SSID + SERVER_URL, 2번 = WIFI2_SSID + SERVER2_URL. WIFI2_SSID 가 없거나 "" 이면 1번만 쓴다(예전 그대로).
//   SERVER2_URL 이 없거나 "" 이면 2번에서도 1번 서버로 보낸다(부팅 때 그렇다고 찍는다).
// - 부팅 때 한 번 WiFi.scanNetworks() 로 보이는 망을 모두 찍는다(이름 · RSSI · 채널). 이름은 config.h 에 그대로 붙여 넣을 수
//   있는 C 문자열 모양 — ASCII 밖 바이트는 \xHH 라서 곧은 ' 와 아이패드 이름의 ’(E2 80 99)가 다른 것이 보인다.
//   설정한 망이 안 보이면 2.4GHz 힌트를 찍는다. 스캔은 부팅 대기(WIFI_BOOT_WAIT_MS) 안에 들어가 setup 이 예전보다 오래 막지 않는다.
// - 고르기: 1번이 보이면 1번, 1번이 없고 2번이 보이면 2번, 둘 다 없으면 1번부터 재시도마다 번갈아(아직 한 번도 못 붙었을 때).
//   스캔이 실패하면(WIFI_SCAN_FAILED) "안 보임" 힌트 없이 1번부터, 망이 보일 때처럼 연속 2번 못 붙어야 바꾼다.
// - 끊기면 스케치의 WIFI_RETRY_MS 마다 retry(): 한 망에서 연속 2번 못 붙으면 다른 망으로 begin, 아니면 reconnect().
//   다시 스캔하지 않고 블로킹도 없다.
// - 붙으면 서버는 실제로 붙은 망(WiFi.SSID())과 짝이다 — 붙으려던 망과 다르면 붙은 쪽을 따른다(noteConnected).
// - (2026-12-08, 두 망일 때만) Wi-Fi 는 붙었는데 그 망의 서버에 못 닿는 날(팀 공유기는 보이지만 노트북은 핫스팟에 있음):
//   서버 요청이 연결 단계에서 실패하면(HTTPC_ERROR_* 음수 — 연결 실패·거절·시간 초과·끊김) 센다. HTTP 상태(2xx~5xx)를 받으면
//   서버에 닿은 것이라 0 으로 돌린다. 연속 SERVER_FAIL_SWITCH(3)번이고, 처음 못 닿은 지 NET_MIN_DWELL_MS(60초)가 지나도록
//   한 번도 닿지 않았고, 그 망에 붙은 지도 60초가 지났으면 다른 망으로 begin 한다(retry() 가 망을 바꿀 때와 같은 길).
//   "처음 못 닿은 지" 조건은 2026-12-08 검토 반영: 붙은 지 60초만 보면 오래 붙어 있던 보드가 노트북 서버 재시작(약 9초)에도
//   백오프 3·6초로 3번이 차 멀쩡한 망을 떠났다. 같은 망에 다시 붙으면 끊기기 전의 연속 실패는 지운다(서버가 그사이 돌아왔을
//   수 있다). 서버 때문에 바꾼 망의 머문 시간은 바꾸기로 한 때가 아니라 그 망에 실제로 붙은 때부터 잰다.
//   다른 망의 서버도 안 닿으면 그 망에서도 60초·3번이 차야 돌아온다(짧게 번갈아 튀지 않음).
//   보낼 것이 없어도 알 수 있게 PROBE_INTERVAL_MS(60초) 동안 서버에 요청이 없었으면
//   (그 망에 붙은 뒤 아직 한 번도 없었으면 바로) GET /api/health 를 PROBE_TIMEOUT_MS(1.5초) 한도로 보낸다 — 서버에 못 닿으면
//   그동안 loop 가 멈춘다(태그 폴링·문 읽기가 최대 1.5초 늦음, 1분에 한 번). 한 망 설정은 세지도 확인하지도 않는다(예전 그대로).
// - SSID 는 strcmp 로 바이트 그대로 비교한다(대소문자·따옴표 모양·빈칸을 고쳐 맞추지 않는다).
// - IRAM 에 올리는 코드는 없다. 로그는 Serial.printf 를 쓴다 — ESP8266 의 printf_P(PSTR) 는 RAM 을 670B 아끼지만
//   newlib 시스템 호출 조각을 IRAM 에 80B 더 올린다(2026-12-01 컴파일로 확인). D1 IRAM 이 92~95% 라 RAM 쪽을 쓴다.
#pragma once

#include <stddef.h>
#include <stdint.h>
#include <string.h>

// ---- 2번 망 기본값: 이 줄들이 없는 예전 config.h 도 그대로 컴파일된다 ----
#ifndef WIFI2_SSID
#define WIFI2_SSID ""
#endif
#ifndef WIFI2_PASSWORD
#define WIFI2_PASSWORD ""
#endif
#ifndef SERVER2_URL
#define SERVER2_URL ""
#endif

// ---- 서버에 닿는지 보고 망 바꾸기 (두 망일 때만, 2026-12-08). config.h 에 없으면 이 값 ----
#ifndef SERVER_FAIL_SWITCH
#define SERVER_FAIL_SWITCH 3        // 지금 망의 서버에 연속 이만큼 못 닿으면 (머문 시간도 차면) 다른 망으로
#endif
#ifndef NET_MIN_DWELL_MS
#define NET_MIN_DWELL_MS 60000      // 서버 때문에 바꾸려면 서버에 이만큼 계속 못 닿았고 그 망에도 이만큼 머물렀어야 한다
#endif                              // (짧은 서버 재시작에 망을 떠나지 않게 · 번갈아 튀지 않게)
#ifndef PROBE_INTERVAL_MS
#define PROBE_INTERVAL_MS 60000     // 서버에 이만큼 요청이 없었으면 GET /api/health 로 확인
#endif
#ifndef PROBE_TIMEOUT_MS
#define PROBE_TIMEOUT_MS 1500       // 확인 요청의 연결·읽기 한도 (서버에 못 닿으면 이만큼 loop 가 멈춘다)
#endif

static_assert(SERVER_FAIL_SWITCH >= 1 && SERVER_FAIL_SWITCH <= 255, "SERVER_FAIL_SWITCH 는 1~255");
static_assert(PROBE_TIMEOUT_MS >= 1 && PROBE_TIMEOUT_MS <= 65535, "PROBE_TIMEOUT_MS 는 1~65535 (HTTPClient::setTimeout 이 16비트)");

namespace wifimulti {

// ===========================================================================
// 고르는 규칙 · SSID 모양 (보드 API 를 쓰지 않는 순수 함수 — tests/test_wifi_multi.cpp)
// ===========================================================================
const uint8_t NET_FIRST = 0;                 // 1번 망
const uint8_t NET_SECOND = 1;                // 2번 망
const uint8_t NET_COUNT_MAX = 2;
const uint8_t SWITCH_AFTER_FAILS = 2;        // 한 망에서 연속 이만큼 못 붙으면 다른 망으로
const uint8_t SWITCH_EVERY_TRY = 1;          // 부팅 스캔에 둘 다 없었고 아직 못 붙었을 때: 시도마다 번갈아
const int NOT_CONFIGURED = -1;
const size_t SSID_MAX_BYTES = 32;            // 802.11 SSID 최대 길이
const size_t SSID_ESCAPED_SIZE = SSID_MAX_BYTES * 4 + 1;   // 한 바이트가 많아야 4글자(\xHH 또는 " "+글자) + 끝 0
const unsigned char PRINTABLE_FIRST = 0x20;
const unsigned char PRINTABLE_END = 0x7F;    // 이 값부터는 출력 못 하는 바이트
const uint8_t NET_NONE = NET_COUNT_MAX;      // ServerWatch.net: 아직 어느 망에도 붙지 않음
const unsigned long MS_PER_S = 1000;

struct Network {
  const char *ssid;
  const char *password;
  const char *server;
};

// 지금 붙어 있거나 붙으려는 망. 바꿀 때는 새 값을 만든다 (afterFailedAttempt · afterConnected).
struct Picker {
  uint8_t count;         // 설정한 망 수 (1 | 2)
  uint8_t active;        // NET_FIRST | NET_SECOND
  uint8_t fails;         // active 에서 연속으로 못 붙은 횟수
  uint8_t switchAfter;   // fails 가 이만큼 되면 다른 망으로
};

// 설정 문자열이 채워져 있는지 (NULL · "" 이면 아님)
inline bool textSet(const char *text) {
  return text != NULL && text[0] != '\0';
}

// 바이트 그대로 같은 SSID 인지
inline bool sameSsid(const char *a, const char *b) {
  return a != NULL && b != NULL && strcmp(a, b) == 0;
}

inline uint8_t countNetworks(const char *secondSsid) {
  return textSet(secondSsid) ? 2 : 1;
}

// ssid 가 설정한 망이면 그 번호(NET_FIRST | NET_SECOND), 아니면 NOT_CONFIGURED
inline int configuredIndex(const Network *nets, uint8_t count, const char *ssid) {
  for (uint8_t net = 0; net < count; net++) {
    if (sameSsid(nets[net].ssid, ssid)) return net;
  }
  return NOT_CONFIGURED;
}

inline Picker makePicker(uint8_t count, uint8_t active, uint8_t fails, uint8_t switchAfter) {
  Picker p;
  p.count = count;
  p.active = active;
  p.fails = fails;
  p.switchAfter = switchAfter;
  return p;
}

// 부팅 스캔 뒤 처음 붙을 망
inline Picker startPicker(uint8_t count, bool firstSeen, bool secondSeen) {
  const bool hasSecond = count > 1;
  const bool startSecond = hasSecond && !firstSeen && secondSeen;
  const bool anySeen = firstSeen || (hasSecond && secondSeen);
  return makePicker(hasSecond ? 2 : 1, startSecond ? NET_SECOND : NET_FIRST, 0,
                    anySeen ? SWITCH_AFTER_FAILS : SWITCH_EVERY_TRY);
}

inline uint8_t otherNet(uint8_t net) {
  return net == NET_FIRST ? NET_SECOND : NET_FIRST;
}

inline uint8_t plusOne(uint8_t n) {
  return n < UINT8_MAX ? (uint8_t)(n + 1) : (uint8_t)UINT8_MAX;
}

// 시도 한 번이 연결 없이 끝난 뒤 (입력은 그대로 두고 새 값을 돌려준다)
inline Picker afterFailedAttempt(const Picker &p) {
  const uint8_t fails = plusOne(p.fails);
  if (p.count < 2 || fails < p.switchAfter) return makePicker(p.count, p.active, fails, p.switchAfter);
  return makePicker(p.count, otherNet(p.active), 0, p.switchAfter);
}

// 붙은 뒤: 실제로 붙은 망(joined = configuredIndex 결과)을 지금 망으로 삼고 연속 실패를 지운다. 이제부터는 연속
// SWITCH_AFTER_FAILS 번 실패해야 바꾼다. joined 가 설정한 망이 아니면(NOT_CONFIGURED · 이름을 못 읽음) 붙으려던 망 그대로.
// 붙으려던 망과 다를 수 있다 — ESP32 는 다른 망으로 바꾸는 begin 이 거절되면 코어가 옛 망에 다시 붙는다.
inline Picker afterConnected(const Picker &p, int joined) {
  const bool known = joined >= 0 && joined < (int)p.count;
  return makePicker(p.count, known ? (uint8_t)joined : p.active, 0, SWITCH_AFTER_FAILS);
}

// 붙은 망과 짝인 서버 주소. 2번인데 SERVER2_URL 이 비어 있으면 1번 서버.
inline const char *serverFor(const Network *nets, uint8_t net) {
  if (net == NET_SECOND && textSet(nets[NET_SECOND].server)) return nets[NET_SECOND].server;
  return nets[NET_FIRST].server;
}

// ---- 서버에 닿는지 (두 망일 때만 쓴다) ----
// 붙은 망의 서버에 닿는지 지켜본 값. 망이 바뀌면 새로 시작한다(watchAfterConnected). 바꿀 때는 새 값을 만든다.
struct ServerWatch {
  uint8_t net;                  // 어느 망의 서버를 보고 있는지 (NET_FIRST | NET_SECOND | NET_NONE)
  uint8_t fails;                // 그 서버에 연속으로 못 닿은 횟수
  bool attempted;               // 그 망에 붙은 뒤 서버에 요청한 적이 있는지 (없으면 확인 요청이 바로 나간다)
  unsigned long sinceMs;        // 그 망에 실제로 붙은 시각 — 머문 시간
  unsigned long lastAttemptMs;  // 마지막으로 서버에 요청한 시각
  unsigned long firstFailMs;    // 지금 이어지는 연속 실패의 첫 실패 시각 (fails 가 0 이면 쓰지 않는다)
};

inline ServerWatch makeWatch(uint8_t net, uint8_t fails, bool attempted, unsigned long sinceMs,
                             unsigned long lastAttemptMs, unsigned long firstFailMs) {
  ServerWatch w;
  w.net = net;
  w.fails = fails;
  w.attempted = attempted;
  w.sinceMs = sinceMs;
  w.lastAttemptMs = lastAttemptMs;
  w.firstFailMs = firstFailMs;
  return w;
}

inline ServerWatch freshWatch(uint8_t net, unsigned long now) {
  return makeWatch(net, 0, false, now, now, now);
}

// HTTP 상태 줄을 받았으면(2xx·4xx·5xx 모두) 서버에 닿은 것. 음수(HTTPC_ERROR_* — 연결 실패·거절·시간 초과·끊김)는 못 닿은 것.
inline bool serverReached(int code) {
  return code > 0;
}

// 지금 망의 서버에 요청 한 번을 보낸 뒤. 연속 실패가 0 → 1 이 될 때 그 시각을 첫 실패로 적고, 실패가 이어지는 동안 그대로 둔다.
inline ServerWatch afterServerAttempt(const ServerWatch &w, int code, unsigned long now) {
  if (serverReached(code)) return makeWatch(w.net, 0, true, w.sinceMs, now, now);
  const unsigned long firstFailMs = w.fails == 0 ? now : w.firstFailMs;
  return makeWatch(w.net, plusOne(w.fails), true, w.sinceMs, now, firstFailMs);
}

// 붙은 뒤: 같은 망에 다시 붙었으면 머문 시간은 이어 가되 연속 실패는 지운다 — 끊기기 전의 실패만으로(서버가 그사이 돌아왔을 수
// 있는데) 다시 붙자마자 망을 떠나지 않게. 스케치가 밀린 것을 보내거나 확인 요청이 새로 센다. 다른 망이면 새로 시작한다
// (서버 때문에 바꾼 뒤에는 net 이 NET_NONE 이라 늘 새로 — 머문 시간이 실제로 붙은 때부터).
inline ServerWatch watchAfterConnected(const ServerWatch &w, uint8_t joined, unsigned long now) {
  if (joined != w.net) return freshWatch(joined, now);
  return makeWatch(w.net, 0, w.attempted, w.sinceMs, w.lastAttemptMs, w.firstFailMs);
}

inline bool dwellDone(const ServerWatch &w, unsigned long now, unsigned long dwellMs) {
  return now - w.sinceMs >= dwellMs;   // unsigned 차이로 millis() 넘침을 견딘다
}

// 지금 이어지는 연속 실패가 windowMs 넘게 이어졌는지 (fails 가 0 이면 false)
inline bool failingFor(const ServerWatch &w, unsigned long now, unsigned long windowMs) {
  return w.fails > 0 && now - w.firstFailMs >= windowMs;   // unsigned 차이로 millis() 넘침을 견딘다
}

// 서버 때문에 다른 망으로 바꿀 때인지: 두 망 · 연속 failSwitch 번 못 닿음 · 처음 못 닿은 지 dwellMs 넘게 한 번도 안 닿음 ·
// 그 망에 dwellMs 넘게 머묾. 연속 실패가 오래 이어져야 하므로 짧은 서버 재시작(몇 초 동안 연결 거절)으로는 바꾸지 않는다.
inline bool serverSwitchDue(const ServerWatch &w, uint8_t count, uint8_t failSwitch, unsigned long now,
                            unsigned long dwellMs) {
  return count > 1 && w.net < count && w.fails >= failSwitch && failingFor(w, now, dwellMs) &&
         dwellDone(w, now, dwellMs);
}

// 확인 요청(GET /api/health)을 보낼 때인지: 두 망 · 그 망에 붙은 뒤 아직 요청이 없었거나 intervalMs 동안 없었음
inline bool probeDue(const ServerWatch &w, uint8_t count, unsigned long now, unsigned long intervalMs) {
  if (count < 2 || w.net >= count) return false;
  return !w.attempted || now - w.lastAttemptMs >= intervalMs;
}

// 서버 때문에 바꿀 망 (한 망이면 그대로). Wi-Fi 쪽 규칙은 새 망에서 처음부터(연속 SWITCH_AFTER_FAILS 번 못 붙으면 돌아옴).
inline Picker afterServerUnreachable(const Picker &p) {
  if (p.count < 2) return p;
  return makePicker(p.count, otherNet(p.active), 0, SWITCH_AFTER_FAILS);
}

inline bool isHexDigitChar(unsigned char c) {
  return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');
}

// SSID 를 config.h 에 그대로 붙여 넣을 수 있는 C 문자열 속 모양으로 바꾼다(앞뒤 " 는 부르는 쪽이 붙인다).
// 출력 가능한 ASCII 는 그대로, 그 밖의 바이트(한글 · ’ · 제어 문자)는 \xHH, \ 와 " 는 \\ \".
// \xHH 바로 뒤에 16진수 글자가 오면 " " 로 끊는다(C 는 \x 뒤 16진수를 모두 한 글자로 읽으므로).
// 입력은 SSID_MAX_BYTES 까지만 보고, 자리가 모자라면 한 글자를 반쪽으로 자르지 않고 멈춘다. 끝은 늘 0. 쓴 길이를 돌려준다.
inline size_t escapeSsid(const char *in, char *out, size_t outSize) {
  static const char HEX_DIGITS[] = "0123456789ABCDEF";
  if (out == NULL || outSize == 0) return 0;
  out[0] = '\0';
  if (in == NULL) return 0;
  size_t len = 0;
  bool lastWasHexEscape = false;
  for (size_t i = 0; i < SSID_MAX_BYTES && in[i] != '\0'; i++) {
    const unsigned char c = (unsigned char)in[i];
    const bool printable = c >= PRINTABLE_FIRST && c < PRINTABLE_END;
    char unit[4];
    size_t n = 0;
    if (!printable) {
      unit[n++] = '\\';
      unit[n++] = 'x';
      unit[n++] = HEX_DIGITS[c >> 4];
      unit[n++] = HEX_DIGITS[c & 0x0F];
    } else {
      if (lastWasHexEscape && isHexDigitChar(c)) {
        unit[n++] = '"';
        unit[n++] = ' ';
        unit[n++] = '"';
      }
      if (c == '\\' || c == '"') unit[n++] = '\\';
      unit[n++] = (char)c;
    }
    if (len + n + 1 > outSize) break;
    memcpy(out + len, unit, n);
    len += n;
    out[len] = '\0';
    lastWasHexEscape = !printable;
  }
  return len;
}

// ===========================================================================
// 보드 쪽 (WiFi · HTTPClient · Serial · millis). 스케치는 setup 에서 bootConnect, loop 처음에 tick · 끝에 probeIfIdle,
// 보낼 때 activeServer 를 쓰고, 보낸 요청의 로그 줄을 finishRequestLine 으로 끝낸다.
// ===========================================================================
#define WIFIMULTI_LOG(fmt, ...) Serial.printf(fmt, __VA_ARGS__)

const unsigned long BOOT_POLL_MS = 250;
const char HEALTH_PATH[] = "/api/health";
const int PROBE_BEGIN_FAILED = -1;   // 확인 요청의 주소를 못 읽음 (HTTPC_ERROR_CONNECTION_FAILED 와 같은 값) — 못 닿은 것으로 센다

struct Link {
  Picker picker;
  ServerWatch watch;           // 지금 망의 서버에 닿는지 (두 망일 때만 센다)
  bool wasUp;                  // 지난 tick 에 붙어 있었는지
  unsigned long lastRetryMs;   // 끊긴 뒤 마지막으로 다시 시도한 시각
};

inline const Network *networks() {
  static const Network nets[NET_COUNT_MAX] = {
      {WIFI_SSID, WIFI_PASSWORD, SERVER_URL},
      {WIFI2_SSID, WIFI2_PASSWORD, SERVER2_URL},
  };
  return nets;
}

inline Link &linkState() {
  static Link state = {{1, NET_FIRST, 0, SWITCH_AFTER_FAILS}, {NET_NONE, 0, false, 0, 0, 0}, false, 0};
  return state;
}

inline bool twoNetworks() {
  return linkState().picker.count > 1;
}

// 지금 망(붙어 있거나 붙으려는 망)과 짝인 서버 — 모든 HTTP 요청이 쓴다
inline const char *activeServer() {
  return serverFor(networks(), linkState().picker.active);
}

// 로그용 망 번호 (1 | 2)
inline unsigned activeNumber() {
  return linkState().picker.active + 1u;
}

struct PrintedSsid {
  char text[SSID_ESCAPED_SIZE];
};

inline PrintedSsid printed(const char *ssid) {
  PrintedSsid p;
  escapeSsid(ssid, p.text, sizeof(p.text));
  return p;
}

// 스캔 결과 i 번째 한 줄 ("이름" RSSI · 채널, 설정한 망이면 ← n번). 설정한 망 번호, 아니면 NOT_CONFIGURED.
inline int reportScanned(const char *tag, uint8_t i, uint8_t count) {
  const String ssid = WiFi.SSID(i);
  const int net = configuredIndex(networks(), count, ssid.c_str());
  WIFIMULTI_LOG("%s  \"%s\" RSSI %d 채널 %d", tag, printed(ssid.c_str()).text, (int)WiFi.RSSI(i),
                (int)WiFi.channel(i));
  if (net == NOT_CONFIGURED) {
    Serial.println();
  } else {
    WIFIMULTI_LOG(" ← %d번\n", net + 1);
  }
  return net;
}

// 설정한 망과 짝인 서버를 한 줄씩 (SERVER2_URL 을 빠뜨렸는지 부팅 때 보이게)
inline void reportPlan(const char *tag, uint8_t count) {
  for (uint8_t net = 0; net < count; net++) {
    WIFIMULTI_LOG("%sWi-Fi %u번(\"%s\") → 서버 %s\n", tag, net + 1u, printed(networks()[net].ssid).text,
                  serverFor(networks(), net));
    if (net == NET_SECOND && !textSet(networks()[NET_SECOND].server)) {
      WIFIMULTI_LOG("%s  (SERVER2_URL 이 비어 있어 2번에서도 1번 서버로 보냄)\n", tag);
    }
  }
}

// 부팅 때 한 번 (setup 의 WiFi.mode(WIFI_STA) 뒤): 보이는 망을 모두 찍고 설정한 망이 보이는지 표시한 뒤 처음 붙을 망을 고른다.
inline void scanAndChoose(const char *tag) {
  const uint8_t count = countNetworks(networks()[NET_SECOND].ssid);
  WIFIMULTI_LOG("%s주변 Wi-Fi 스캔 중 (2.4GHz 만 보임) …\n", tag);
  const int found = WiFi.scanNetworks();
  if (found < 0) {
    // 스캔이 안 됐을 뿐 망이 안 보인 것이 아니다(WIFI_SCAN_FAILED): 2.4GHz 힌트를 찍지 않고,
    // 망이 보일 때처럼 1번부터 시작해 연속 SWITCH_AFTER_FAILS 번 못 붙어야 바꾼다.
    WiFi.scanDelete();
    WIFIMULTI_LOG("%sWi-Fi 스캔 실패(%d) — 1번부터 시도\n", tag, found);
    reportPlan(tag, count);
    linkState().picker = makePicker(count, NET_FIRST, 0, SWITCH_AFTER_FAILS);
    return;
  }
  bool seen[NET_COUNT_MAX] = {false, false};
  WIFIMULTI_LOG("%s보이는 Wi-Fi %d개 (이름은 바이트 그대로, ASCII 밖의 바이트는 \\xHH)\n", tag, found);
  for (int i = 0; i < found; i++) {
    const int net = reportScanned(tag, (uint8_t)i, count);
    if (net != NOT_CONFIGURED) seen[net] = true;
  }
  WiFi.scanDelete();
  for (uint8_t net = 0; net < count; net++) {
    if (seen[net]) continue;
    WIFIMULTI_LOG("%s%u번(\"%s\") 이 안 보임 — 2.4GHz 인지 확인 (아이패드 핫스팟은 「호환성 최대화」를 켜야 2.4GHz)\n",
                  tag, net + 1u, printed(networks()[net].ssid).text);
  }
  reportPlan(tag, count);
  linkState().picker = startPicker(count, seen[NET_FIRST], seen[NET_SECOND]);
}

// 지금 망으로 begin (블로킹 없음 — 결과는 WiFi.status() 로 본다)
inline void beginActive(const char *tag) {
  const Network &net = networks()[linkState().picker.active];
  WIFIMULTI_LOG("%sWi-Fi %u번(\"%s\") 접속 시도\n", tag, activeNumber(), printed(net.ssid).text);
  WiFi.begin(net.ssid, net.password);
}

// 붙었을 때 (부팅 · 다시 붙음): 실제로 붙은 망(WiFi.SSID())을 지금 망으로 삼고 "Wi-Fi n번(이름) 연결 · IP … → 서버 …" 를 찍는다.
// 서버는 붙으려던 망이 아니라 붙은 망과 짝이어야 한다 — ESP32 에서 다른 망으로 바꾸는 begin 이 거절되고(코어가 옛 망에
// 다시 붙으려는 중) 옛 망이 돌아오면, 붙으려던 2번의 서버로 계속 보내게 된다(2026-12-01 검토).
inline void noteConnected(const char *tag) {
  Link &l = linkState();
  const uint8_t intended = l.picker.active;
  l.picker = afterConnected(l.picker, configuredIndex(networks(), l.picker.count, WiFi.SSID().c_str()));
  l.watch = watchAfterConnected(l.watch, l.picker.active, millis());
  if (l.picker.active != intended) {
    WIFIMULTI_LOG("%sWi-Fi %u번으로 붙으려 했지만 %u번에 붙음 — 붙은 망의 서버로 보냄\n", tag, intended + 1u, activeNumber());
  }
  WIFIMULTI_LOG("%sWi-Fi %u번(\"%s\") 연결 · IP %s → 서버 %s\n", tag, activeNumber(),
                printed(networks()[l.picker.active].ssid).text, WiFi.localIP().toString().c_str(), activeServer());
}

// 지금 망(이미 바꾼 picker.active)으로 옮긴다: 끊고 begin (블로킹 없음)
inline void moveToActive(const char *tag) {
  WiFi.disconnect();   // ESP32 는 붙으려는 중에 설정을 바꾸면 거절하므로 먼저 멈춘다 (붙어 있지 않으면 기다리지 않음)
  beginActive(tag);
}

// 끊긴 채 재시도 간격이 지났을 때 = 지금 망 시도 한 번 실패. 바꿀 때가 아니면 reconnect(), 바꿀 때면 다른 망으로 begin.
inline void retry(const char *tag) {
  Link &l = linkState();
  const Picker before = l.picker;
  l.picker = afterFailedAttempt(before);
  if (l.picker.active == before.active) {
    WIFIMULTI_LOG("%sWi-Fi %u번 reconnect() 호출 (연속 실패 %u회)\n", tag, activeNumber(), (unsigned)l.picker.fails);
    WiFi.reconnect();
    return;
  }
  WIFIMULTI_LOG("%sWi-Fi %u번이 연속으로 안 붙어 %u번으로 바꿈\n", tag, before.active + 1u, activeNumber());
  moveToActive(tag);
}

// 지금 망의 서버에 연속 SERVER_FAIL_SWITCH 번 못 닿았고 그 실패가 NET_MIN_DWELL_MS 넘게 이어졌을 때(serverSwitchDue): 다른 망으로 begin.
// 새 망에 붙으면 tick 이 true 를 돌려 스케치가 백오프를 풀고 밀린 문 상태 · 태그 큐 · 충격을 새 망의 서버로 보낸다.
inline void switchForServer(const char *tag, unsigned long now) {
  Link &l = linkState();
  const ServerWatch before = l.watch;
  const char *const unreachable = activeServer();
  l.picker = afterServerUnreachable(l.picker);
  WIFIMULTI_LOG("%s서버(%s)에 %u번 못 닿음 → Wi-Fi %u번(\"%s\")으로 바꿈\n", tag, unreachable, (unsigned)before.fails,
                activeNumber(), printed(networks()[l.picker.active].ssid).text);
  // 아직 어느 망의 서버도 보지 않는다 — 새 망에 실제로 붙을 때 noteConnected 가 그 시각부터 새로 센다. 새 망이 늦게 보여도
  // (핫스팟을 늦게 켬) 거기서 NET_MIN_DWELL_MS 를 다 머문 뒤에야 돌아올 수 있다.
  l.watch = freshWatch(NET_NONE, now);
  l.wasUp = false;        // 새 망에 붙으면 tick 이 "방금 붙음"으로 본다
  l.lastRetryMs = now;    // 못 붙으면 WIFI_RETRY_MS 뒤부터 retry()
  moveToActive(tag);
}

// 서버에 보낸 요청 하나의 로그 줄을 끝낸다: "(Wi-Fi n번)" — 두 망이고 지금 서버에 연속으로 못 닿았으면
// "(Wi-Fi n번 · 서버 못 닿음 연속 k회)". 두 망이면 이 결과를 센다(한 망이면 줄만 끝냄 — 예전 그대로).
// 스케치가 요청을 실제로 보낸 뒤에만 부른다(Wi-Fi 가 없거나 http.begin 이 실패해 보내지 않은 것은 부르지 않는다).
inline void finishRequestLine(const char *tag, int code, unsigned long now) {
  Link &l = linkState();
  const uint8_t before = l.watch.fails;
  if (twoNetworks()) l.watch = afterServerAttempt(l.watch, code, now);
  if (l.watch.fails == 0) {
    WIFIMULTI_LOG("(Wi-Fi %u번)\n", activeNumber());
  } else {
    WIFIMULTI_LOG("(Wi-Fi %u번 · 서버 못 닿음 연속 %u회)\n", activeNumber(), (unsigned)l.watch.fails);
  }
  if (before > 0 && l.watch.fails == 0) {
    WIFIMULTI_LOG("%s서버(%s)에 다시 닿음\n", tag, activeServer());
  } else if (l.watch.fails == SERVER_FAIL_SWITCH &&
             !serverSwitchDue(l.watch, l.picker.count, SERVER_FAIL_SWITCH, now, NET_MIN_DWELL_MS)) {
    WIFIMULTI_LOG("%s서버(%s)에 %u번 못 닿음 — 처음 못 닿은 지 %lu초 · Wi-Fi %u번에 붙은 지 %lu초, 둘 다 %lu초가 차도록 "
                  "못 닿으면 다른 망으로 바꿈\n",
                  tag, activeServer(), (unsigned)l.watch.fails, (now - l.watch.firstFailMs) / MS_PER_S, activeNumber(),
                  (now - l.watch.sinceMs) / MS_PER_S, (unsigned long)NET_MIN_DWELL_MS / MS_PER_S);
  }
}

// loop 끝에서 (보낼 것을 보낸 뒤). 두 망이고 붙어 있는데 지금 망의 서버에 PROBE_INTERVAL_MS 동안 요청이 없었으면
// (그 망에 붙은 뒤 아직 없었으면 바로) GET /api/health 를 보낸다 — 토큰 없음, 연결·읽기 PROBE_TIMEOUT_MS 한도.
// 서버에 닿으면 수십 ms, 못 닿으면 최대 PROBE_TIMEOUT_MS 동안 loop 가 멈춘다. 결과는 요청과 똑같이 센다.
inline void probeIfIdle(const char *tag, unsigned long now) {
  Link &l = linkState();
  if (!probeDue(l.watch, l.picker.count, now, PROBE_INTERVAL_MS)) return;
  // tick 이 붙은 것을 본 뒤에만 (noteConnected 가 붙은 망의 서버로 watch 를 맞춘 뒤)
  if (!l.wasUp || WiFi.status() != WL_CONNECTED) return;
  WiFiClient client;
  HTTPClient http;
#ifdef ARDUINO_ARCH_ESP32
  http.setConnectTimeout(PROBE_TIMEOUT_MS);   // ESP8266 은 setTimeout 하나가 연결·읽기 둘 다
#endif
  http.setTimeout(PROBE_TIMEOUT_MS);
  const String url = String(activeServer()) + HEALTH_PATH;
  if (!http.begin(client, url)) {
    WIFIMULTI_LOG("%s서버 확인 GET %s -> 주소를 못 읽음 (SERVER_URL · SERVER2_URL 확인) ", tag, url.c_str());
    finishRequestLine(tag, PROBE_BEGIN_FAILED, millis());
    return;
  }
  const int code = http.GET();
  http.end();
  WIFIMULTI_LOG("%s서버 확인 GET %s -> %d %s ", tag, url.c_str(), code, serverReached(code) ? "닿음" : "못 닿음");
  finishRequestLine(tag, code, millis());
}

// setup 에서 한 번: 스캔 → 고르기 → begin → 붙을 때까지 기다림. 스캔 시간까지 합쳐 최대 waitMs 만 막는다.
inline bool bootConnect(const char *tag, unsigned long waitMs) {
  const unsigned long started = millis();
  scanAndChoose(tag);
  beginActive(tag);
  while (WiFi.status() != WL_CONNECTED && millis() - started < waitMs) {
    delay(BOOT_POLL_MS);
    Serial.print('.');
  }
  Serial.println();
  Link &l = linkState();
  l.lastRetryMs = millis();
  l.wasUp = WiFi.status() == WL_CONNECTED;
  if (l.wasUp) {
    noteConnected(tag);
  } else {
    WIFIMULTI_LOG("%sWi-Fi 아직 안 됨, loop 에서 비블로킹 재시도\n", tag);
  }
  return l.wasUp;
}

// loop 처음에 (블로킹 없음). 끊긴 동안 retryMs 마다 retry(). 붙어 있는데 서버에 NET_MIN_DWELL_MS 넘게 계속 못 닿았으면(두 망,
// serverSwitchDue) 다른 망으로 바꾼다. 방금 (다시) 붙었으면 true — 스케치가 전송 백오프를 풀어 밀린 것을 바로 보낸다
// (같은 망에 다시 붙었으면 끊기기 전의 연속 실패는 지웠으므로 여기서 바로 바꾸지 않는다).
inline bool tick(const char *tag, unsigned long now, unsigned long retryMs) {
  Link &l = linkState();
  if (WiFi.status() == WL_CONNECTED) {
    const bool justUp = !l.wasUp;
    l.wasUp = true;
    if (justUp) noteConnected(tag);
    // millis() 를 다시 읽는다 — noteConnected 가 방금 적은 sinceMs 가 now 보다 늦으면 unsigned 뺄셈이 넘친다
    const unsigned long checkMs = millis();
    if (serverSwitchDue(l.watch, l.picker.count, SERVER_FAIL_SWITCH, checkMs, NET_MIN_DWELL_MS)) {
      switchForServer(tag, checkMs);
    }
    return justUp;
  }
  if (l.wasUp) {
    WIFIMULTI_LOG("%sWi-Fi %u번 끊김, 자동 재접속 대기\n", tag, activeNumber());
    l.wasUp = false;
    l.lastRetryMs = now;
  }
  if (now - l.lastRetryMs < retryMs) return false;
  l.lastRetryMs = now;
  retry(tag);
  return false;
}

#undef WIFIMULTI_LOG

}  // namespace wifimulti
