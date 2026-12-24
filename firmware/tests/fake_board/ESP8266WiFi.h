// 호스트 시험용 Wi-Fi — 보이는 망(fake::board().aps)·붙은 망을 흉내 낸다. 실제로 접속하지 않는다 (fake_board.h).
// begin·reconnect 는 그 이름이 바이트 그대로 보이고 joinable 이면 바로 붙는다. 끊긴 동안 status() 는 코어의 자동 재접속처럼
// 마지막 begin 의 망에 다시 붙어 본다. scanNetworks 는 SCAN_MS 동안 막고 지금 보이는 망을 돌려준다(scanFails 면 -2).
#pragma once

#include "Arduino.h"

#define WL_CONNECTED 3
#define WL_CONNECT_FAILED 4
#define WL_DISCONNECTED 6
#define WIFI_STA 1
#define WIFI_SCAN_FAILED (-2)

class IPAddress {
 public:
  String toString() const { return String("0.0.0.0"); }
};

class FakeWiFi {
 public:
  int status() { return fake::wifiLinkUp() ? WL_CONNECTED : WL_DISCONNECTED; }
  void persistent(bool on) { fake::board().wifiPersistent = on; }
  void mode(int) {}
  void setAutoReconnect(bool on) { fake::board().autoReconnect = on; }
  int begin(const char *ssid, const char *) {
    if (!fake::wifiBegin(ssid)) return WL_CONNECT_FAILED;
    return status();
  }
  bool reconnect() {
    fake::wifiReconnect();
    return true;
  }
  bool disconnect() {
    fake::wifiDisconnect();
    return true;
  }
  int scanNetworks() { return fake::wifiScan(WIFI_SCAN_FAILED, SIZE_MAX); }
  void scanDelete() { fake::board().scanned.clear(); }
  String SSID(uint8_t i) { return String(fake::board().scanned.at(i).ssid.c_str()); }
  // 지금 붙은 망의 이름 (진짜 코어는 드라이버 설정의 SSID — 붙어 있을 때는 붙은 망과 같다)
  String SSID() { return String(fake::board().joinedSsid.c_str()); }
  int32_t RSSI(uint8_t i) { return fake::board().scanned.at(i).rssi; }
  int32_t channel(uint8_t i) { return fake::board().scanned.at(i).channel; }
  IPAddress localIP() { return IPAddress(); }
};

static FakeWiFi WiFi;

class WiFiClient {};
