// 스케치(.ino)를 노트북에서 돌리는 가짜 보드: 시계·핀·Wi-Fi·서버 응답·RFID 태그·가속도·시리얼 모니터를 시험이 정한다.
// 실제 네트워크·장치에는 닿지 않는다 — HTTP 요청은 기록만 하고 시험이 정해 둔 코드를 돌려준다.
// 이 폴더의 Arduino.h·ESP8266WiFi.h·ESP8266HTTPClient.h·WiFi.h·HTTPClient.h·WiFiNINA.h·Wire.h·Adafruit_SHT31.h·SPI.h·MFRC522.h
// 가 이것을 쓴다 (ESP 스케치 셋은 ESP8266WiFi.h/WiFi.h, nano33iot_impact 는 WiFiNINA.h).
#pragma once

#include <stdint.h>

#include <map>
#include <string>
#include <vector>

namespace fake {

const int PIN_COUNT = 64;
const int PIN_IDLE_LEVEL = 1;              // INPUT_PULLUP 이라 아무것도 안 붙으면 HIGH
const int NO_PIN = -1;
const int SPI_PIN_COUNT = 4;               // SPI.begin 의 SCK · MISO · MOSI · SS
const int HTTP_OK_MIN = 200;
const int HTTP_OK_END = 300;
const unsigned long DEFAULT_LATENCY_MS = 20;
const unsigned long SCAN_MS = 2000;        // 진짜 보드의 블로킹 스캔도 2초쯤 걸린다 (ESP32 는 3~4초까지)
const unsigned long NINA_BEGIN_TIMEOUT_MS = 50000;   // WiFiNINA WiFi.begin 기본 대기 (WiFiClass::_timeout)
const int DEFAULT_RSSI = -55;
const int DEFAULT_CHANNEL = 6;
const char DOOR_PATH[] = "/api/device/door";
const char API_PREFIX[] = "/api/";

// 경로 하나의 서버 응답: HTTP 코드(음수면 연결 실패·시간 초과 같은 HTTPC_ERROR_*)와 걸리는 시간
struct Reply {
  int code;
  unsigned long latencyMs;
};

struct Post {
  unsigned long sentMs;   // 보드가 요청을 시작한 시각
  std::string server;     // URL 에서 /api/ 앞 (예: http://192.168.1.4:8000)
  std::string path;
  std::string body;
  int code;
};

// 보이는 Wi-Fi 하나. ssid 는 바이트 그대로 — ’(E2 80 99)와 '(27)는 다른 망이다.
struct AccessPoint {
  std::string ssid;
  int rssi;
  int channel;
  bool joinable;   // false 면 보이지만 붙지 못한다 (비밀번호 틀림 등)
};

// 스케치가 Wi-Fi 에 한 일: what 은 "scan" | "begin" | "begin-rejected" | "reconnect" | "disconnect"
struct WifiCall {
  unsigned long atMs;
  std::string what;
  std::string ssid;   // begin 은 준 이름, reconnect 는 붙으려는 망, 나머지는 ""
};

struct Board {
  unsigned long nowMs;
  int pins[PIN_COUNT];
  bool quiet;                                // true 면 시리얼 출력을 버린다 (FAKE_BOARD_VERBOSE=1 로 켬)
  std::string serialLog;                     // 시리얼에 찍은 것 (시험이 찾아본다)
  Reply defaultReply;
  std::map<std::string, Reply> replies;      // 경로별 응답 (없으면 defaultReply)
  std::vector<Post> posts;
  std::map<std::string, bool> serverDoors;   // 서버가 2xx 로 받은 문별 마지막 상태 (서버 재시작은 clear)

  // ---- Wi-Fi ----
  std::vector<AccessPoint> aps;              // 지금 보이는 망
  bool apsSet;                               // 시험이 망을 정했는지 (안 정하면 sketch_test.h 가 config.h 의 1번 망 하나를 둔다)
  std::vector<AccessPoint> scanned;          // 마지막 scanNetworks 결과
  std::string targetSsid;                    // 코어가 붙으려는 망 (마지막 begin, disconnect 뒤 "")
  std::string joinedSsid;                    // 지금 붙은 망 ("" = 끊김)
  bool autoReconnect;                        // setAutoReconnect(true) 면 끊긴 동안 targetSsid 에 다시 붙어 본다
  unsigned long scanMs;
  bool scanFails;                            // true 면 스캔이 실패를 돌려준다 (ESP WIFI_SCAN_FAILED -2 · NINA WL_FAILURE -1)
  // 이 이름으로 begin 하면 거절된다: ESP32 에서 코어가 옛 망에 다시 붙으려는 중에 설정을 바꾸면 esp_wifi_set_config 가
  // 실패하는 경우를 흉내 낸다 — 드라이버에는 옛 설정(keptConfigSsid)이 남고 자동 재접속이 그 망에 다시 붙어 본다.
  std::string rejectBeginFor;
  std::string keptConfigSsid;                // 마지막 disconnect 전에 붙으려던 망 (ESP32 disconnect 기본 eraseap=false)
  unsigned long ninaBeginTimeoutMs;          // WiFiNINA: 못 붙는 begin 이 막는 시간 (WiFi.setTimeout)
  std::vector<WifiCall> wifiCalls;
  // (2026-12-15) WiFi.persistent: true 면 코어가 begin 마다 Wi-Fi 설정을 플래시에 쓴다. 기본 true 는 ESP32 · ESP8266 코어 2.x 와
  // 같다(ESP8266 3.x 는 enableWiFiAtBootTime() 을 부를 때만 true). 그 상태로 받아들인 begin 을 persistentBegins 로 센다.
  bool wifiPersistent;
  int persistentBegins;

  // ---- RFID (MFRC522) ----
  std::vector<uint8_t> tagUid;               // 받침 위 태그 UID (비면 태그 없음)
  int rc522SsPin;                            // 스케치가 MFRC522 에 준 SS · RST 핀 (-1 = 아직 안 만듦)
  int rc522RstPin;
  int spiBeginCount;                         // SPI.begin 을 부른 횟수
  int spiPins[SPI_PIN_COUNT];                // 마지막 SPI.begin 의 SCK·MISO·MOSI·SS (ESP8266 처럼 핀 없이 부르면 모두 -1)

  // ---- 가속도계 (Nano 33 IoT LSM6DS 계열, I2C 0x6A) ----
  float accelZ;                              // z 축 가속도(g). 가만히 있으면 1

  // ---- USB 시리얼 모니터 ----
  // false 면 노트북에서 포트를 연 프로그램이 없다: 찍은 글은 버려진다(Nano 33 IoT 의 USB CDC 처럼). ESP 보드는 포트를 열면
  // 리셋되므로 늘 true 로 둔다.
  bool hostSerialOpen;

  Board()
      : nowMs(0),
        quiet(true),
        defaultReply{HTTP_OK_MIN, DEFAULT_LATENCY_MS},
        apsSet(false),
        autoReconnect(false),
        scanMs(SCAN_MS),
        scanFails(false),
        ninaBeginTimeoutMs(NINA_BEGIN_TIMEOUT_MS),
        wifiPersistent(true),
        persistentBegins(0),
        rc522SsPin(NO_PIN),
        rc522RstPin(NO_PIN),
        spiBeginCount(0),
        accelZ(1.0f),
        hostSerialOpen(true) {
    for (int i = 0; i < PIN_COUNT; i++) pins[i] = PIN_IDLE_LEVEL;
    for (int i = 0; i < SPI_PIN_COUNT; i++) spiPins[i] = NO_PIN;
  }
};

inline Board &board() {
  static Board b;
  return b;
}

inline bool httpOk(int code) {
  return code >= HTTP_OK_MIN && code < HTTP_OK_END;
}

inline std::string pathOf(const std::string &url) {
  const size_t at = url.find(API_PREFIX);
  return at == std::string::npos ? url : url.substr(at);
}

inline std::string serverOf(const std::string &url) {
  const size_t at = url.find(API_PREFIX);
  return at == std::string::npos ? std::string() : url.substr(0, at);
}

// {"door_id":"kitchen","open":true} 를 서버가 받은 것으로 적어 둔다.
inline void rememberDoor(const std::string &body) {
  const std::string key = "\"door_id\":\"";
  const size_t idAt = body.find(key);
  if (idAt == std::string::npos) return;
  const size_t start = idAt + key.size();
  const size_t end = body.find('"', start);
  if (end == std::string::npos) return;
  board().serverDoors[body.substr(start, end - start)] = body.find("\"open\":true") != std::string::npos;
}

// HTTP POST 한 번: 정해 둔 시간만큼 시계를 돌리고 정해 둔 코드를 돌려준다.
inline int serve(const std::string &url, const std::string &body) {
  Board &b = board();
  const std::string path = pathOf(url);
  const std::map<std::string, Reply>::const_iterator it = b.replies.find(path);
  const Reply r = it == b.replies.end() ? b.defaultReply : it->second;
  b.posts.push_back(Post{b.nowMs, serverOf(url), path, body, r.code});
  b.nowMs += r.latencyMs;
  if (httpOk(r.code) && path == DOOR_PATH) rememberDoor(body);
  return r.code;
}

// ---- Wi-Fi 흉내 ----
inline const AccessPoint *findAp(const std::string &ssid) {
  for (const AccessPoint &ap : board().aps) {
    if (ap.ssid == ssid) return &ap;   // 바이트 그대로 비교
  }
  return nullptr;
}

inline void tryJoinTarget() {
  Board &b = board();
  const AccessPoint *ap = b.targetSsid.empty() ? nullptr : findAp(b.targetSsid);
  b.joinedSsid = (ap != nullptr && ap->joinable) ? b.targetSsid : std::string();
}

inline void recordWifi(const char *what, const std::string &ssid) {
  board().wifiCalls.push_back(WifiCall{board().nowMs, what, ssid});
}

// WiFi.status(): 끊긴 동안은 코어의 자동 재접속처럼 붙으려는 망에 다시 붙어 본다.
inline bool wifiLinkUp() {
  Board &b = board();
  if (b.joinedSsid.empty() && b.autoReconnect) tryJoinTarget();
  return !b.joinedSsid.empty();
}

// begin: 받아들였으면 true. rejectBeginFor 이름이면 거절 — 드라이버는 옛 설정으로 계속 붙어 본다(false).
inline bool wifiBegin(const char *ssid) {
  Board &b = board();
  if (!b.rejectBeginFor.empty() && b.rejectBeginFor == ssid) {
    recordWifi("begin-rejected", ssid);
    b.targetSsid = b.keptConfigSsid;
    return false;
  }
  recordWifi("begin", ssid);
  if (b.wifiPersistent) b.persistentBegins++;
  b.targetSsid = ssid;
  b.joinedSsid.clear();
  tryJoinTarget();
  return true;
}

inline void wifiReconnect() {
  Board &b = board();
  recordWifi("reconnect", b.targetSsid);
  b.joinedSsid.clear();
  tryJoinTarget();
}

// 스스로 끊으면 코어가 자동 재접속하지 않는다 (ESP32 ASSOC_LEAVE · ESP8266 은 설정을 지움)
inline void wifiDisconnect() {
  Board &b = board();
  recordWifi("disconnect", "");
  b.keptConfigSsid = b.targetSsid;
  b.joinedSsid.clear();
  b.targetSsid.clear();
}

// 스캔: scanMs 동안 막고 지금 보이는 망(많아야 maxCount 개)을 돌려준다. scanFails 면 failedCode.
inline int wifiScan(int failedCode, size_t maxCount) {
  Board &b = board();
  recordWifi("scan", "");
  b.nowMs += b.scanMs;
  b.scanned.clear();
  if (b.scanFails) return failedCode;
  for (size_t i = 0; i < b.aps.size() && i < maxCount; i++) b.scanned.push_back(b.aps[i]);
  return (int)b.scanned.size();
}

// 지금 붙은 망의 RSSI (안 붙었으면 0)
inline int joinedRssi() {
  const AccessPoint *ap = board().joinedSsid.empty() ? nullptr : findAp(board().joinedSsid);
  return ap == nullptr ? 0 : ap->rssi;
}

// ---- 시험이 Wi-Fi 를 정하는 손잡이 ----
inline void showNetwork(const std::string &ssid, int rssi = DEFAULT_RSSI, int channel = DEFAULT_CHANNEL,
                        bool joinable = true) {
  Board &b = board();
  b.apsSet = true;
  b.aps.push_back(AccessPoint{ssid, rssi, channel, joinable});
}

inline void showNoNetworks() {
  Board &b = board();
  b.apsSet = true;
  b.aps.clear();
}

// 망이 꺼진다 (공유기 전원·핫스팟 끔). 거기 붙어 있었으면 끊긴다.
inline void hideNetwork(const std::string &ssid) {
  Board &b = board();
  std::vector<AccessPoint> left;
  for (const AccessPoint &ap : b.aps) {
    if (ap.ssid != ssid) left.push_back(ap);
  }
  b.aps = left;
  if (b.joinedSsid == ssid) b.joinedSsid.clear();
}

}  // namespace fake
