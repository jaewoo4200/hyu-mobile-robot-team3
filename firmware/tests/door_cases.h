// 문 패널 두 스케치(d1_door_env_panel · esp32_door_panel)가 같이 지켜야 하는 문 전송 규칙 시험.
// 스케치와 sketch_test.h 뒤에 include 한다. 핀·극성·간격은 스케치의 config.h(= config.example.h 사본) 값을 쓴다.
#pragma once

#include <stdlib.h>

#include <string>
#include <vector>

#include "sketch_test.h"

const unsigned long RESYNC_SLACK_MS = 1000;   // loop 한 바퀴·다른 요청이 걸리는 시간 여유
const unsigned long SERVER_RESTART_MS = 100000;
const unsigned long SERVER_DOWN_MS = 3000;     // 서버가 다시 켜지는 동안 연결이 안 되는 시간
const unsigned long BACKOFF_RUN_MS = 100000;
const size_t BACKOFF_MAX_POSTS = 7;           // 3·6·12·24·30초 간격 → 100초에 6번 (백오프가 없으면 수천 번)

static void bootWithDoors(bool entranceOpen, bool kitchenOpen) {
  setDoor(DOOR_ENTRANCE_PIN, DOOR_ENTRANCE_OPEN_LEVEL, entranceOpen);
  setDoor(DOOR_KITCHEN_PIN, DOOR_KITCHEN_OPEN_LEVEL, kitchenOpen);
  bootSketch();
}

// wifi_cases.h 가 쓰는 스케치별 손잡이: 문 둘 다 닫힌 채 부팅 · 주방 문을 여닫아 곧 POST 가 나가게
static bool g_kitchenOpenForTraffic = false;

static void wifiTestBoot() {
  bootWithDoors(false, false);
}

static void makeTraffic() {
  g_kitchenOpenForTraffic = !g_kitchenOpenForTraffic;
  setDoor(DOOR_KITCHEN_PIN, DOOR_KITCHEN_OPEN_LEVEL, g_kitchenOpenForTraffic);
}

// 마지막 makeTraffic 이 만든 주방 문 상태를 server 가 2xx 로 받은 첫 시각 (fromMs 뒤, 없으면 NOT_FOUND)
static long trafficAcceptedAt(const char *server, unsigned long fromMs) {
  return firstAcceptedAt(server, fake::DOOR_PATH, g_kitchenOpenForTraffic ? KITCHEN_OPEN_BODY : KITCHEN_CLOSED_BODY,
                         fromMs);
}

static void test_open_kitchen_door_is_resent_every_resync_interval() {
  // Arrange
  bootWithDoors(false, true);
  // Act
  runUntil(3 * DOOR_RESYNC_MS + RESYNC_SLACK_MS, std::vector<Step>());
  // Assert: 부팅 보고 + 다시 보내기 3번, 사이가 DOOR_RESYNC_MS 를 넘지 않는다
  const std::vector<unsigned long> sent = sentTimes(fake::DOOR_PATH, KITCHEN_OPEN_BODY);
  CHECK(sent.size() == 4);
  CHECK(largestGap(sent) <= DOOR_RESYNC_MS + RESYNC_SLACK_MS);
}

static void test_closed_kitchen_door_is_resent_too() {
  // Arrange
  bootWithDoors(false, false);
  // Act
  runUntil(2 * DOOR_RESYNC_MS + RESYNC_SLACK_MS, std::vector<Step>());
  // Assert
  CHECK(sentTimes(fake::DOOR_PATH, KITCHEN_CLOSED_BODY).size() == 3);
}

static void test_open_entrance_door_is_resent_every_resync_interval() {
  // Arrange: 서버(h_door)는 2026-12-01부터 현관도 바뀔 때만 인사·기록하므로 같은 값을 다시 보내도 된다
  bootWithDoors(true, false);
  // Act
  runUntil(3 * DOOR_RESYNC_MS + RESYNC_SLACK_MS, std::vector<Step>());
  // Assert: 부팅 보고 + 다시 보내기 3번
  const std::vector<unsigned long> sent = sentTimes(fake::DOOR_PATH, ENTRANCE_BODY);
  CHECK(sent.size() == 4);
  CHECK(largestGap(sent) <= DOOR_RESYNC_MS + RESYNC_SLACK_MS);
}

static void test_restarted_server_learns_open_kitchen_door_within_resync_interval() {
  // Arrange: 주방 문이 열린 채로 서버가 다시 켜져 문 상태를 잊는다 (서버 재시작·/api/reset)
  bootWithDoors(false, true);
  std::vector<Step> steps;
  steps.push_back(Step{SERVER_RESTART_MS, [] {
                         fake::board().serverDoors.clear();
                         setReply(fake::DOOR_PATH, HTTPC_ERROR_CONNECTION_FAILED, 0);
                       }});
  steps.push_back(Step{SERVER_RESTART_MS + SERVER_DOWN_MS,
                       [] { setReply(fake::DOOR_PATH, fake::HTTP_OK_MIN, fake::DEFAULT_LATENCY_MS); }});
  // Act
  runUntil(SERVER_RESTART_MS + DOOR_RESYNC_MS + RESYNC_SLACK_MS, steps);
  // Assert
  CHECK(fake::board().serverDoors.count("kitchen") == 1);
  CHECK(fake::board().serverDoors["kitchen"]);
}

static void test_door_send_failures_still_back_off() {
  // Arrange: 서버가 문 요청을 계속 500 으로 거절
  setReply(fake::DOOR_PATH, 500, fake::DEFAULT_LATENCY_MS);
  bootWithDoors(false, true);
  // Act
  runUntil(BACKOFF_RUN_MS, std::vector<Step>());
  // Assert
  const std::vector<unsigned long> sent = sentTimes(fake::DOOR_PATH, "\"door_id\"");
  CHECK(sent.size() >= 4);
  CHECK(sent.size() <= BACKOFF_MAX_POSTS);
}

#ifdef TWO_NETWORK_TEST
// ---- 서버에 못 닿아 망을 바꾼 뒤 밀린 문 상태 (2026-12-08, 2번 Wi-Fi 를 넣은 설정에서만) ----
const unsigned long KITCHEN_OPENS_AFTER_JOIN_MS = 20000;
const unsigned long DOOR_RESEND_LIMIT_MS = 1000;

static void test_kitchen_opened_while_server_unreachable_reaches_hotspot_server_after_switch() {
  // Arrange: 팀 공유기는 보이지만 서버(노트북)는 핫스팟에 있다. 붙고 20초 뒤 주방 문이 열린다.
  fake::showNetwork(WIFI_SSID);
  fake::showNetwork(WIFI2_SSID);
  fake::cutServerOn(WIFI_SSID);
  bootWithDoors(false, false);
  const unsigned long joinedAt = fake::board().nowMs;
  std::vector<Step> steps;
  steps.push_back(Step{joinedAt + KITCHEN_OPENS_AFTER_JOIN_MS,
                       [] { setDoor(DOOR_KITCHEN_PIN, DOOR_KITCHEN_OPEN_LEVEL, true); }});
  // Act
  runUntil(joinedAt + NET_MIN_DWELL_MS + HTTP_TIMEOUT_MS + 2 * DOOR_RESEND_LIMIT_MS, steps);
  // Assert: 1번에서는 어떤 문 상태도 서버에 안 닿았고, 2번으로 바꾸자마자 열린 주방 문과 현관 상태가 핫스팟의 서버로 간다
  const long switchedAt = firstWifiCallAt("begin", WIFI2_SSID, 0);
  const long kitchenAt = firstAcceptedAt(SERVER2_URL, fake::DOOR_PATH, KITCHEN_OPEN_BODY, 0);
  const long entranceAt = firstAcceptedAt(SERVER2_URL, fake::DOOR_PATH, ENTRANCE_BODY, 0);
  CHECK(switchedAt != NOT_FOUND);
  CHECK(kitchenAt != NOT_FOUND && kitchenAt >= switchedAt && kitchenAt - switchedAt <= (long)DOOR_RESEND_LIMIT_MS);
  CHECK(entranceAt != NOT_FOUND && entranceAt - switchedAt <= (long)DOOR_RESEND_LIMIT_MS);
  CHECK(firstAcceptedAt(SERVER_URL, fake::DOOR_PATH, "\"door_id\"", 0) == NOT_FOUND);
  CHECK(fake::board().serverDoors.count("kitchen") == 1 && fake::board().serverDoors["kitchen"]);
}

// ---- 서버 때문에 바꾼 망이 늦게 붙어도 머문 시간은 붙은 때부터 (2026-12-08 검토 반영) ----
const unsigned long HOTSPOT_LATE_MS = 25000;   // 보드가 2번으로 바꾸기로 한 뒤 핫스팟이 이만큼 늦게 켜진다

// fromMs 뒤 server 로 간 첫 요청의 시작 시각 (못 닿은 것 포함). 없으면 NOT_FOUND.
static long firstRequestTo(const char *server, unsigned long fromMs) {
  for (const fake::Post &p : fake::board().posts) {
    if (p.sentMs >= fromMs && p.server == server) return (long)p.sentMs;
  }
  return NOT_FOUND;
}

// 시리얼에서 marker 바로 뒤에 찍힌 수 (처음 나온 것). 없으면 NOT_FOUND.
static long numberPrintedAfter(const std::string &marker) {
  const std::string &log = fake::board().serialLog;
  const size_t at = log.find(marker);
  if (at == std::string::npos) return NOT_FOUND;
  const char *start = log.c_str() + at + marker.size();
  char *end = NULL;
  const long n = strtol(start, &end, 10);
  return end == start ? NOT_FOUND : n;
}

static void test_network2_joined_late_is_kept_for_full_dwell_counted_from_join() {
  // Arrange: 노트북이 꺼져 어느 망에도 서버가 없고, 핫스팟은 보드가 2번으로 바꾸기로 한 뒤 25초가 지나서야 켜진다
  fake::showNetwork(WIFI_SSID);
  fake::cutServerOn(WIFI_SSID);
  fake::cutServerOn(WIFI2_SSID);
  bootWithDoors(false, false);
  const unsigned long joinedAt = fake::board().nowMs;
  runUntil(joinedAt + NET_MIN_DWELL_MS + HTTP_TIMEOUT_MS + RESYNC_SLACK_MS, std::vector<Step>());
  const long switchedAt = firstWifiCallAt("begin", WIFI2_SSID, 0);
  CHECK(switchedAt != NOT_FOUND);
  if (switchedAt == NOT_FOUND) return;
  runUntil((unsigned long)switchedAt + HOTSPOT_LATE_MS, std::vector<Step>());
  // Act
  fake::showNetwork(WIFI2_SSID);
  runUntil((unsigned long)switchedAt + HOTSPOT_LATE_MS + 2 * NET_MIN_DWELL_MS, std::vector<Step>());
  // Assert: 핫스팟에 붙은 뒤(첫 요청) 60초를 다 머물고서야 1번으로 돌아가고, 기다린다는 줄의 "붙은 지"도 붙은 때부터 잰다
  // (바꾸기로 한 때부터 재면 붙은 뒤 약 35초 만에 돌아갈 수 있고 줄에는 25초가 더해져 찍힌다)
  const long firstOnHotspot = firstRequestTo(SERVER2_URL, (unsigned long)switchedAt);
  const long switchedBackAt = firstWifiCallAt("begin", WIFI_SSID, (unsigned long)switchedAt);
  const long joinedSecondsPrinted = numberPrintedAfter("Wi-Fi 2번에 붙은 지 ");
  CHECK(firstOnHotspot != NOT_FOUND && firstOnHotspot >= switchedAt + (long)HOTSPOT_LATE_MS);
  CHECK(switchedBackAt != NOT_FOUND && switchedBackAt - firstOnHotspot >= (long)NET_MIN_DWELL_MS);
  CHECK(joinedSecondsPrinted != NOT_FOUND && joinedSecondsPrinted * (long)wifimulti::MS_PER_S < (long)HOTSPOT_LATE_MS);
}

#define DOOR_SERVER_CASES                                                                \
  , TEST(test_kitchen_opened_while_server_unreachable_reaches_hotspot_server_after_switch), \
      TEST(test_network2_joined_late_is_kept_for_full_dwell_counted_from_join)
#else
#define DOOR_SERVER_CASES
#endif

#define DOOR_CASES                                                           \
  TEST(test_open_kitchen_door_is_resent_every_resync_interval),              \
      TEST(test_closed_kitchen_door_is_resent_too),                          \
      TEST(test_open_entrance_door_is_resent_every_resync_interval),                 \
      TEST(test_restarted_server_learns_open_kitchen_door_within_resync_interval), \
      TEST(test_door_send_failures_still_back_off) DOOR_SERVER_CASES
