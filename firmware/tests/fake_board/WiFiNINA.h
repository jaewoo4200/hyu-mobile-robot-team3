// 호스트 시험용 WiFiNINA (Nano 33 IoT) — 보이는 망·붙은 망은 fake_board.h 의 것을 같이 쓴다. 실제로 접속하지 않는다.
// - begin 은 진짜처럼 막는다: 붙을 수 있으면 바로 붙고, 못 붙으면 WiFi.setTimeout 값(기본 50초)만큼 시계가 간다.
// - scanNetworks 는 SCAN_MS 동안 막고 많아야 WL_NETWORKS_LIST_MAXNUM 개를 돌려준다(scanFails 면 WL_FAILURE).
//   SSID(i) 는 진짜처럼 const char* 다.
// - WiFiClient 는 HTTP 요청 글을 모았다가 응답을 읽을 때 fake::serve 로 넘긴다 (서버 = "http://<host>:<port>").
// - (2026-12-08) 망마다 서버가 닿는지: fake::serverDownOn(ssid) 로 정한 망에 붙어 있으면 WiFiClient::connect 가 실패한다
//   (인터넷 없는 팀 공유기에 붙었는데 노트북은 핫스팟에 있는 날). 실패한 연결은 setConnectionTimeout 값(안 줬으면
//   NINA_CONNECT_FAIL_DEFAULT_MS)만큼 시계를 돌린다. 연결·요청 머리는 fake::nina() 에 남는다. Nano 시험만 쓴다.
//   fake::serverRefusesOn(ssid) 는 서버를 다시 켜는 동안처럼 연결을 바로 거절한다(시계가 가지 않음).
//   fake::serverBackOn(ssid) 는 둘 다 푼다.
#pragma once

#include <string.h>

#include <string>
#include <vector>

#include "Arduino.h"

namespace fake {

// setConnectionTimeout 을 안 불렀을 때 실패한 연결이 막는 시간 — 실물 값은 재 보지 않았다(시험용 값)
const unsigned long NINA_CONNECT_FAIL_DEFAULT_MS = 3000;

// 서버 TCP 연결 한 번
struct NinaConnect {
  unsigned long atMs;
  std::string server;            // "http://<host>:<port>"
  bool ok;                       // false = 서버에 못 닿음 (그 망에 서버가 없음)
  unsigned long connTimeoutMs;   // 스케치가 setConnectionTimeout 으로 준 값 (안 줬으면 0)
};

struct Nina {
  std::vector<std::string> serverDownOn;   // 이 이름의 망에 붙어 있으면 서버에 연결하지 못한다 (연결 한도만큼 막힘)
  std::vector<std::string> refusedOn;      // 이 이름의 망에 붙어 있으면 서버가 연결을 바로 거절한다 (막히지 않음)
  std::vector<NinaConnect> connects;        // 차례대로
  std::vector<std::string> requestHeads;    // 연결된 요청의 머리(요청 줄 + 헤더) 차례대로
};

inline Nina &nina() {
  static Nina n;
  return n;
}

// 이 망에 붙으면 서버에 못 닿는다
inline void serverDownOn(const std::string &ssid) {
  nina().serverDownOn.push_back(ssid);
}

// 이 망에 붙으면 서버가 연결을 바로 거절한다 (노트북 서버를 다시 켜는 중)
inline void serverRefusesOn(const std::string &ssid) {
  nina().refusedOn.push_back(ssid);
}

inline std::vector<std::string> without(const std::vector<std::string> &names, const std::string &ssid) {
  std::vector<std::string> left;
  for (const std::string &s : names) {
    if (s != ssid) left.push_back(s);
  }
  return left;
}

// 이 망에서 다시 서버에 닿는다 (serverDownOn · serverRefusesOn 을 모두 푼다)
inline void serverBackOn(const std::string &ssid) {
  nina().serverDownOn = without(nina().serverDownOn, ssid);
  nina().refusedOn = without(nina().refusedOn, ssid);
}

inline bool joinedOneOf(const std::vector<std::string> &names) {
  for (const std::string &ssid : names) {
    if (ssid == board().joinedSsid) return true;
  }
  return false;
}

inline bool serverDownHere() {
  return joinedOneOf(nina().serverDownOn);
}

inline bool serverRefusedHere() {
  return joinedOneOf(nina().refusedOn);
}

// [fromMs, toMs) 에 서버 연결을 못 한 횟수
inline size_t ninaConnectFailsBetween(unsigned long fromMs, unsigned long toMs) {
  size_t n = 0;
  for (const NinaConnect &c : nina().connects) {
    if (!c.ok && c.atMs >= fromMs && c.atMs < toMs) n++;
  }
  return n;
}

}  // namespace fake

// wl_definitions.h 의 값
#define WL_NO_MODULE 255
#define WL_IDLE_STATUS 0
#define WL_NO_SSID_AVAIL 1
#define WL_CONNECTED 3
#define WL_CONNECT_FAILED 4
#define WL_CONNECTION_LOST 5
#define WL_DISCONNECTED 6
#define WL_FAILURE (-1)
#define WL_NETWORKS_LIST_MAXNUM 10
#define WIFI_FIRMWARE_LATEST_VERSION "3.0.1"

class IPAddress : public FakePrintable {
 public:
  std::string printed() const override { return "0.0.0.0"; }
};

class FakeNinaWiFi {
 public:
  uint8_t status() {
    if (fake::wifiLinkUp()) return WL_CONNECTED;
    const fake::Board &b = fake::board();
    if (b.targetSsid.empty()) return WL_IDLE_STATUS;
    return fake::findAp(b.targetSsid) == nullptr ? WL_NO_SSID_AVAIL : WL_CONNECT_FAILED;
  }
  int begin(const char *ssid, const char *) {
    fake::wifiBegin(ssid);
    if (!fake::wifiLinkUp()) fake::board().nowMs += fake::board().ninaBeginTimeoutMs;
    return status();
  }
  void setTimeout(unsigned long ms) { fake::board().ninaBeginTimeoutMs = ms; }
  int disconnect() {
    fake::wifiDisconnect();
    return WL_DISCONNECTED;
  }
  int8_t scanNetworks() { return (int8_t)fake::wifiScan(WL_FAILURE, WL_NETWORKS_LIST_MAXNUM); }
  const char *SSID(uint8_t i) { return fake::board().scanned.at(i).ssid.c_str(); }
  int32_t RSSI(uint8_t i) { return fake::board().scanned.at(i).rssi; }
  int32_t RSSI() { return fake::joinedRssi(); }
  uint8_t channel(uint8_t i) { return (uint8_t)fake::board().scanned.at(i).channel; }
  IPAddress localIP() { return IPAddress(); }
  const char *firmwareVersion() { return WIFI_FIRMWARE_LATEST_VERSION; }
};

static FakeNinaWiFi WiFi;

class WiFiClient {
 public:
  void setTimeout(unsigned long) {}
  void setConnectionTimeout(uint16_t ms) { connTimeoutMs_ = ms; }
  int connect(const char *host, uint16_t port) {
    if (!fake::wifiLinkUp()) return 0;
    server_ = std::string("http://") + host + ":" + std::to_string(port);
    const bool down = fake::serverDownHere();
    const bool refused = !down && fake::serverRefusedHere();
    fake::nina().connects.push_back(fake::NinaConnect{fake::board().nowMs, server_, !down && !refused, connTimeoutMs_});
    if (down) {
      fake::board().nowMs += connTimeoutMs_ > 0 ? connTimeoutMs_ : fake::NINA_CONNECT_FAIL_DEFAULT_MS;
      return 0;
    }
    if (refused) return 0;
    request_.clear();
    response_.clear();
    pos_ = 0;
    answered_ = false;
    return 1;
  }
  void print(const char *s) { request_ += s; }
  void print(const String &s) { request_ += s.str(); }
  void print(int v) { request_ += std::to_string(v); }
  void print(unsigned int v) { request_ += std::to_string(v); }
  int available() {
    answer();
    return (int)(response_.size() - pos_);
  }
  bool connected() { return true; }
  String readStringUntil(char end) {
    answer();
    const size_t at = response_.find(end, pos_);
    const size_t stop = at == std::string::npos ? response_.size() : at;
    const String line(response_.substr(pos_, stop - pos_).c_str());
    pos_ = at == std::string::npos ? response_.size() : at + 1;
    return line;
  }
  void stop() {}

 private:
  std::string server_;
  std::string request_;
  std::string response_;
  size_t pos_ = 0;
  bool answered_ = false;
  unsigned long connTimeoutMs_ = 0;

  // "<POST|GET> <path> HTTP/1.1\r\n…\r\n\r\n<body>" 를 가짜 서버에 넘기고 상태 줄을 만든다 (음수 코드면 답 없음 = 시간 초과)
  void answer() {
    if (answered_) return;
    answered_ = true;
    const size_t pathAt = request_.find(' ');
    const size_t pathEnd = pathAt == std::string::npos ? std::string::npos : request_.find(' ', pathAt + 1);
    const size_t bodyAt = request_.find("\r\n\r\n");
    if (pathEnd == std::string::npos || bodyAt == std::string::npos) return;
    fake::nina().requestHeads.push_back(request_.substr(0, bodyAt));
    const std::string path = request_.substr(pathAt + 1, pathEnd - pathAt - 1);
    const int code = fake::serve(server_ + path, request_.substr(bodyAt + 4));
    if (code > 0) response_ = "HTTP/1.1 " + std::to_string(code) + " X\r\n\r\n";
  }
};
