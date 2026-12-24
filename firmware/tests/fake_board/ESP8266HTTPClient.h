// 호스트 시험용 HTTPClient — POST 는 fake::serve 가 기록하고 시험이 정한 코드를 돌려준다. 실제로 보내지 않는다.
// ESP8266(begin(client, url))·ESP32(begin(url)·setConnectTimeout) 둘 다의 부분집합.
// (2026-12-15) -DESP8266 으로 컴파일하면 ESP32 만의 begin(url)·setConnectTimeout 이 없다 (esp32_rfid_box 의 D1 쪽 시험).
// - (2026-12-08) 망마다 서버가 닿는지: fake::cutServerOn(ssid) 로 정한 망에 붙어 있으면 요청(POST · GET)이 연결 단계에서
//   실패한다(인터넷 없는 팀 공유기에 붙었는데 노트북은 핫스팟에 있는 날). 진짜처럼 연결 한도(ESP32 setConnectTimeout,
//   ESP8266 은 setTimeout 하나가 연결도)만큼 시계를 돌리고 HTTPC_ERROR_CONNECTION_FAILED 를 돌려준다. 실패한 요청도
//   fake::board().posts 에 남는다(code 음수). 막힌 시간은 fake::espHttp().cutAttempts 에. ESP 스케치 시험만 쓴다
//   (Nano 의 WiFiNINA.h 는 따로 fake::serverDownOn 을 쓴다).
// - (2026-12-15) 연결 한도는 보드마다 다르다. -DARDUINO_ARCH_ESP32 (run_tests.sh 의 esp32) 면 진짜 ESP32 코어 4.0.0 처럼
//   setConnectTimeout 으로만 바뀌고 기본 5초다(setTimeout 은 읽기 한도만). 그 밖(ESP8266 · d1_door_env_panel 시험)은
//   setTimeout 하나가 연결 한도도 정한다. 그래서 ESP32 스케치가 setConnectTimeout 을 빠뜨리면 시험에서 5초로 막힌다.
#pragma once

#include <string>
#include <vector>

#include "ESP8266WiFi.h"

#define HTTPC_ERROR_CONNECTION_FAILED (-1)
#define HTTPC_ERROR_NOT_CONNECTED (-4)
#define HTTPC_ERROR_READ_TIMEOUT (-11)

namespace fake {

const unsigned long ESP_HTTP_DEFAULT_TIMEOUT_MS = 5000;   // ESP8266 HTTPCLIENT_DEFAULT_TCP_TIMEOUT · ESP32 기본 연결 한도

// 서버에 못 닿아 연결 단계에서 실패한 요청 하나
struct CutAttempt {
  unsigned long sentMs;
  std::string path;
  unsigned long blockedMs;   // 연결을 기다리느라 loop 가 멈춘 시간
};

struct EspHttp {
  std::vector<std::string> cutOn;          // 이 이름의 망에 붙어 있으면 서버에 연결하지 못한다
  std::vector<CutAttempt> cutAttempts;     // 차례대로
};

inline EspHttp &espHttp() {
  static EspHttp h;
  return h;
}

// 이 망에 붙으면 서버에 못 닿는다
inline void cutServerOn(const std::string &ssid) {
  espHttp().cutOn.push_back(ssid);
}

// 이 망에서 다시 서버에 닿는다 (노트북을 그 망에 다시 붙임)
inline void restoreServerOn(const std::string &ssid) {
  std::vector<std::string> left;
  for (const std::string &s : espHttp().cutOn) {
    if (s != ssid) left.push_back(s);
  }
  espHttp().cutOn = left;
}

inline bool serverCutHere() {
  for (const std::string &ssid : espHttp().cutOn) {
    if (!board().joinedSsid.empty() && ssid == board().joinedSsid) return true;
  }
  return false;
}

// 요청 하나: 지금 망에서 서버에 못 닿으면 연결 한도만큼 막고 연결 실패, 아니면 fake::serve
inline int espRequest(const std::string &url, const std::string &body, unsigned long connectWaitMs) {
  if (!serverCutHere()) return serve(url, body);
  Board &b = board();
  b.posts.push_back(Post{b.nowMs, serverOf(url), pathOf(url), body, HTTPC_ERROR_CONNECTION_FAILED});
  espHttp().cutAttempts.push_back(CutAttempt{b.nowMs, pathOf(url), connectWaitMs});
  b.nowMs += connectWaitMs;
  return HTTPC_ERROR_CONNECTION_FAILED;
}

}  // namespace fake

class HTTPClient {
 public:
  void setTimeout(uint16_t ms) { timeoutMs_ = ms; }
  bool begin(WiFiClient &, const String &url) {
    url_ = url.str();
    return true;
  }
#if defined(ESP8266)
  // ESP8266 코어 3.x: begin(url) 은 컴파일 오류(obsolete API)이고 setConnectTimeout 은 없다 — 스케치가 부르면 여기서 걸린다
  bool begin(const String &url) = delete;
#else
  void setConnectTimeout(int32_t ms) { connectTimeoutMs_ = ms > 0 ? (unsigned long)ms : 0; }
  bool begin(const String &url) {
    url_ = url.str();
    return true;
  }
#endif
  void addHeader(const String &, const String &) {}
  int POST(const String &body) { return fake::espRequest(url_, body.str(), connectWaitMs()); }
  int GET() { return fake::espRequest(url_, std::string(), connectWaitMs()); }
  void end() {}
  static String errorToString(int) { return String("가짜 연결 오류"); }

 private:
  std::string url_;
  unsigned long timeoutMs_ = fake::ESP_HTTP_DEFAULT_TIMEOUT_MS;
#if defined(ARDUINO_ARCH_ESP32)
  unsigned long connectTimeoutMs_ = fake::ESP_HTTP_DEFAULT_TIMEOUT_MS;   // ESP32: setTimeout 과 따로, 기본 5초
#else
  unsigned long connectTimeoutMs_ = 0;   // 0 이면 setTimeout 값 (ESP8266 처럼)
#endif

  unsigned long connectWaitMs() const { return connectTimeoutMs_ > 0 ? connectTimeoutMs_ : timeoutMs_; }
};
