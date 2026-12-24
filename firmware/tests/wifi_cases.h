// 두 Wi-Fi 규칙(스케치 폴더의 wifi_multi.h)을 스케치마다 시험한다 — 1번만 설정한 경우와 2번까지 설정한 경우 (firmware/README 2.1).
// 시험 .cpp 는 스케치 · sketch_test.h 를 include 하고 wifiTestBoot()(시험 첫 부팅) · makeTraffic()(곧 POST 가 나가게) ·
// trafficAcceptedAt(server, fromMs)(마지막 makeTraffic 이 만든 상태를 server 가 2xx 로 받은 첫 시각, 없으면 NOT_FOUND)를
// 정의한 뒤 이 파일을 include 한다. run_tests.sh 가 같은 .cpp 를 두 번 컴파일한다:
//   config.example.h 그대로(1번만)  /  tests/config_two_networks.h 를 config.h 끝에 붙이고 -DTWO_NETWORK_TEST (실행 파일 끝 _two).
// Wi-Fi 는 가짜다(fake_board/ESP8266WiFi.h): 보이는 망을 시험이 정하고, 스캔은 2초 걸리고, 붙기는 바로 된다.
// 찾아보기(postsBetween · wifiCallCount · scanLine …)는 Nano 스케치 시험과 같이 쓰므로 sketch_test.h 에 있다.
#pragma once

#include <string>
#include <vector>

#include "sketch_test.h"

const unsigned long TRAFFIC_MS = 3000;       // makeTraffic 뒤 POST 가 나갈 때까지 (문 디바운스 60ms · 태그 확인 0.6초 · 이탈 1.5초)
const unsigned long DROP_AT_MS = 20000;      // 붙어 있던 망이 꺼지는 시각
const unsigned long RETRY_SLACK_MS = 1000;   // loop 한 바퀴 · 요청이 걸리는 시간 여유
const unsigned long BOOT_SLACK_MS = 500;     // setup 의 다른 delay(200 · 50ms) 여유
const size_t OUTAGE_RETRIES = 5;
const int FIRST_RSSI = -48;
const int FIRST_CHANNEL = 1;

// ---- 서버에 못 닿을 때 (2026-12-08). 서버가 닿는지는 fake::cutServerOn(망 이름) — fake_board/ESP8266HTTPClient.h ----
const char HEALTH_PATH_SENT[] = "/api/health";      // 확인 요청 (wifi_multi.h HEALTH_PATH)
const unsigned long SERVER_RUN_MS = 240000;         // 서버 못 닿음 시험을 돌리는 시간 (4분)
const unsigned long DWELL_MARGIN_MS = 5000;         // 머문 시간이 차기 이만큼 전
const unsigned long RECOVER_AT_MS = 20000;          // 붙은 뒤 이때 서버가 돌아온다
const unsigned long RESEND_LIMIT_MS = 1000;         // 망을 바꾼 뒤 밀린 것이 새 서버로 나갈 때까지
const char UNREACHABLE_WORD[] = "못 닿음";
const int REPLY_NOT_FOUND = 404;
const int REPLY_UNAVAILABLE = 503;

// [fromMs, toMs) 에 HTTP 상태를 받은 요청 수 (연결 단계 실패는 뺀다)
inline size_t reachedBetween(unsigned long fromMs, unsigned long toMs) {
  size_t n = 0;
  for (const fake::Post &p : fake::board().posts) {
    if (p.sentMs >= fromMs && p.sentMs < toMs && p.code > 0) n++;
  }
  return n;
}

// begin 한 시각들 (차례대로, 부팅 begin 포함)
inline std::vector<unsigned long> beginTimes() {
  std::vector<unsigned long> out;
  for (const fake::WifiCall &c : fake::board().wifiCalls) {
    if (c.what == "begin") out.push_back(c.atMs);
  }
  return out;
}

inline std::string failCountNote(unsigned net, unsigned fails) {
  return "(Wi-Fi " + std::to_string(net) + "번 · 서버 못 닿음 연속 " + std::to_string(fails) + "회)";
}

// 1번 서버(SERVER_URL)에 SERVER_FAIL_SWITCH 번 못 닿아 기다린다는 줄의 앞부분
inline std::string waitingForDwellLine() {
  return std::string("서버(") + SERVER_URL + ")에 " + std::to_string(SERVER_FAIL_SWITCH) + "번 못 닿음 — 처음 못 닿은 지 ";
}

// ---- 오래 붙어 있던 중 서버가 잠깐 멈출 때 (2026-12-08 검토 반영: 짧은 재시작에 멀쩡한 망을 떠나지 않는다) ----
const unsigned long LONG_UPTIME_MS = 300000;          // 1번 망에 5분 붙어 있은 뒤
const unsigned long TRAFFIC_INTO_OUTAGE_MS = 1000;    // 서버가 멈추고 1초 뒤 보낼 것이 생긴다 (주방 문 열림 · 태그 올림)
const unsigned long AFTER_OUTAGE_RUN_MS = 90000;      // 서버가 돌아온 뒤 지켜보는 시간 (예전 코드는 이 안에 1분 넘게 헤맸다)
const unsigned long RESTART_REFUSED_MS = 12000;       // 노트북 서버 재시작: 12초 동안 연결 거절
const unsigned long LONGER_REFUSED_MS = 20000;        // 20초 동안 연결 거절
const unsigned long HANG_TIMEOUT_MS = 50000;          // 50초 동안 연결 시간 초과 (노트북 잠자기 · 노트북 Wi-Fi 흔들림)
// 서버가 돌아온 뒤 밀린 것이 닿기까지 = 그때 걸려 있는 백오프 간격(3 · 6 · 12 · 24초) 안. 거절 12 · 20초는 실패 3번(약 1 · 4 · 10초)
// 뒤 12초 간격, 시간 초과 50초는 실패 4번(약 4 · 10 · 19 · 34초) 뒤 24초 간격이 걸려 있다. 한 망 설정과 같은 값이다.
const unsigned long REFUSED_DELIVERY_LIMIT_MS = 4 * RETRY_INTERVAL_MS + RETRY_SLACK_MS;
const unsigned long TIMEOUT_DELIVERY_LIMIT_MS = 8 * RETRY_INTERVAL_MS + RETRY_SLACK_MS;

enum OutageKind { OUTAGE_REFUSED, OUTAGE_TIMEOUT };

// 서버가 멈춘다: 거절이면 모든 요청이 바로 연결 실패, 시간 초과면 1번 망에서 연결 한도(HTTP_TIMEOUT_MS)만큼 막힌 뒤 실패
inline void stopServer(OutageKind kind) {
  if (kind == OUTAGE_REFUSED) {
    fake::board().defaultReply = fake::Reply{HTTPC_ERROR_CONNECTION_FAILED, 0};
  } else {
    fake::cutServerOn(WIFI_SSID);
  }
}

inline void startServer(OutageKind kind) {
  if (kind == OUTAGE_REFUSED) {
    fake::board().defaultReply = fake::Reply{fake::HTTP_OK_MIN, fake::DEFAULT_LATENCY_MS};
  } else {
    fake::restoreServerOn(WIFI_SSID);
  }
}

// 1번 망(서버 있음)에 LONG_UPTIME_MS 붙어 있다가 서버가 outageMs 동안 멈추고, 멈춘 지 1초 뒤 보낼 것이 생긴다.
// 2번은 시험이 미리 정한 대로(안 보이면 꺼진 핫스팟). 서버가 돌아온 시각을 돌려준다.
static unsigned long runServerOutageAfterLongUptime(OutageKind kind, unsigned long outageMs) {
  fake::showNetwork(WIFI_SSID);
  wifiTestBoot();
  const unsigned long outageAt = fake::board().nowMs + LONG_UPTIME_MS;
  const unsigned long backAt = outageAt + outageMs;
  std::vector<Step> steps;
  steps.push_back(Step{outageAt, [kind] { stopServer(kind); }});
  steps.push_back(Step{outageAt + TRAFFIC_INTO_OUTAGE_MS, [] { makeTraffic(); }});
  steps.push_back(Step{backAt, [kind] { startServer(kind); }});
  runUntil(backAt + AFTER_OUTAGE_RUN_MS, steps);
  return backAt;
}

// 서버가 멈춘 동안 생긴 것이 1번 서버(SERVER_URL)에 돌아온 뒤 limitMs 안에 닿았고, 보드는 1번 망을 떠나지 않았는지
// (부팅 begin 1번뿐 · 스스로 끊거나 reconnect 하지 않음 · 모든 요청이 SERVER_URL)
static void checkRodeOutOnNetwork1(unsigned long backAt, unsigned long outageMs, unsigned long limitMs) {
  const long deliveredAt = trafficAcceptedAt(SERVER_URL, backAt - outageMs);
  CHECK(deliveredAt != NOT_FOUND);
  CHECK(deliveredAt >= (long)backAt && deliveredAt - (long)backAt <= (long)limitMs);
  CHECK(begunSsids() == std::vector<std::string>(1, WIFI_SSID));
  CHECK(wifiCallCount("disconnect", NULL, 0, FOREVER) == 0);
  CHECK(wifiCallCount("reconnect", NULL, 0, FOREVER) == 0);
  CHECK(allPostsGoTo(SERVER_URL, 0));
}

// ---------------------------------------------------------------------------
// 1번만 설정했든 2번까지 설정했든 같아야 하는 것
// ---------------------------------------------------------------------------
static void test_boot_scan_fits_in_boot_wait_when_no_network_joins() {
  // Arrange: 보이는 망 없음 → 부팅 대기를 끝까지 쓴다
  fake::showNoNetworks();
  // Act
  wifiTestBoot();
  // Assert: 스캔(가짜 2초)이 부팅 대기 안에 들어가 setup 이 예전(최대 WIFI_BOOT_WAIT_MS)보다 오래 막지 않는다
  CHECK(fake::board().nowMs <= WIFI_BOOT_WAIT_MS + BOOT_SLACK_MS);
  CHECK(wifiCallCount("scan", NULL, 0, FOREVER) == 1);
}

static void test_boot_scan_lists_every_visible_ssid_with_rssi_and_channel() {
  // Arrange
  fake::showNetwork(OTHER_SSID, OTHER_RSSI, OTHER_CHANNEL);
  fake::showNetwork(WIFI_SSID, FIRST_RSSI, FIRST_CHANNEL);
  // Act
  wifiTestBoot();
  // Assert: 설정한 망에는 ← 1번 표시
  CHECK(serialHas("보이는 Wi-Fi 2개"));
  CHECK(serialHas(scanLine(OTHER_SSID, OTHER_RSSI, OTHER_CHANNEL) + "\n"));
  CHECK(serialHas(scanLine(WIFI_SSID, FIRST_RSSI, FIRST_CHANNEL) + " ← 1번\n"));
}

static void test_scan_failure_prints_no_not_visible_hint_and_joins_network1() {
  // Arrange: 1번은 켜져 있는데 스캔만 실패한다 (WIFI_SCAN_FAILED)
  fake::showNetwork(WIFI_SSID);
  fake::board().scanFails = true;
  // Act
  wifiTestBoot();
  makeTraffic();
  runUntil(fake::board().nowMs + TRAFFIC_MS, std::vector<Step>());
  // Assert: 스캔 실패를 "안 보임"으로 보지 않는다 — 2.4GHz·「호환성 최대화」 힌트 없이 1번부터
  CHECK(serialHas("Wi-Fi 스캔 실패(-2) — 1번부터 시도\n"));
  CHECK(!serialHas(NOT_SEEN_HINT));
  CHECK(begunSsids() == std::vector<std::string>(1, WIFI_SSID));
  CHECK(allPostsGoTo(SERVER_URL, 0));
}

// 아래 셋은 한 망 설정에서도 돌아 "두 망 설정도 한 망과 같은 때 닿는다"를 같은 기준으로 본다. 두 망 설정에서 2번(핫스팟)은
// 설정만 있고 꺼져 있다 — 예전 코드는 여기서 2번으로 바꿔 안 보이는 핫스팟을 약 1분 찾다가 돌아와 문 상태가 약 1분 늦었다.
static void test_twelve_second_refused_restart_after_long_uptime_keeps_network1() {
  // Arrange · Act: 5분 붙어 있던 중 노트북 서버를 다시 켠다 (12초 동안 연결 거절, 그사이 주방 문이 열리거나 태그를 올림)
  const unsigned long backAt = runServerOutageAfterLongUptime(OUTAGE_REFUSED, RESTART_REFUSED_MS);
  // Assert: 백오프 3 · 6초로 9초 만에 3번 못 닿지만 실패가 1분 이어지지 않았으므로 1번에 머물고, 한 망처럼 바로 닿는다
  checkRodeOutOnNetwork1(backAt, RESTART_REFUSED_MS, REFUSED_DELIVERY_LIMIT_MS);
}

static void test_twenty_second_refused_outage_after_long_uptime_keeps_network1() {
  // Arrange · Act
  const unsigned long backAt = runServerOutageAfterLongUptime(OUTAGE_REFUSED, LONGER_REFUSED_MS);
  // Assert
  checkRodeOutOnNetwork1(backAt, LONGER_REFUSED_MS, REFUSED_DELIVERY_LIMIT_MS);
}

static void test_fifty_second_timeout_outage_after_long_uptime_keeps_network1() {
  // Arrange · Act: 50초 동안 연결 시간 초과 (요청마다 HTTP_TIMEOUT_MS 막힘)
  const unsigned long backAt = runServerOutageAfterLongUptime(OUTAGE_TIMEOUT, HANG_TIMEOUT_MS);
  // Assert
  checkRodeOutOnNetwork1(backAt, HANG_TIMEOUT_MS, TIMEOUT_DELIVERY_LIMIT_MS);
}

#define WIFI_COMMON_CASES                                             \
  TEST(test_boot_scan_fits_in_boot_wait_when_no_network_joins),    \
      TEST(test_boot_scan_lists_every_visible_ssid_with_rssi_and_channel), \
      TEST(test_scan_failure_prints_no_not_visible_hint_and_joins_network1), \
      TEST(test_twelve_second_refused_restart_after_long_uptime_keeps_network1), \
      TEST(test_twenty_second_refused_outage_after_long_uptime_keeps_network1), \
      TEST(test_fifty_second_timeout_outage_after_long_uptime_keeps_network1)

#ifndef TWO_NETWORK_TEST
// ---------------------------------------------------------------------------
// 1번만 설정 (config.example.h 그대로 = 2번 줄이 없는 예전 config.h): 예전과 같이 동작
// ---------------------------------------------------------------------------
static void test_single_network_only_reconnects_network1_and_uses_server_url() {
  // Arrange: 1번에 붙어 있다가 공유기가 꺼진다
  fake::showNetwork(WIFI_SSID);
  wifiTestBoot();
  makeTraffic();
  runUntil(DROP_AT_MS, std::vector<Step>());
  fake::hideNetwork(WIFI_SSID);
  const unsigned long outageEnd = DROP_AT_MS + OUTAGE_RETRIES * WIFI_RETRY_MS + RETRY_SLACK_MS;
  runUntil(outageEnd, std::vector<Step>());
  // Act: 공유기가 돌아오면 코어가 다시 붙는다
  fake::showNetwork(WIFI_SSID);
  makeTraffic();
  runUntil(outageEnd + TRAFFIC_MS, std::vector<Step>());
  // Assert: 예전처럼 WIFI_RETRY_MS 마다 reconnect() 만 — 다른 이름으로 begin 하거나 스스로 끊지 않는다
  CHECK(wifiCallCount("reconnect", WIFI_SSID, DROP_AT_MS, outageEnd) == OUTAGE_RETRIES);
  CHECK(wifiCallCount("begin", NULL, 0, FOREVER) == 1);
  CHECK(wifiCallCount("disconnect", NULL, 0, FOREVER) == 0);
  CHECK(postsBetween(outageEnd, FOREVER) > 0);
  CHECK(allPostsGoTo(SERVER_URL, 0));
}

static void test_single_network_not_visible_prints_hint_and_still_tries_network1() {
  // Arrange
  fake::showNoNetworks();
  // Act
  wifiTestBoot();
  runUntil(fake::board().nowMs + 2 * WIFI_RETRY_MS + RETRY_SLACK_MS, std::vector<Step>());
  // Assert
  CHECK(serialHas(notSeenLine(1, WIFI_SSID)));
  CHECK(!serialHas("2번(\""));
  CHECK(begunSsids() == std::vector<std::string>(1, WIFI_SSID));
  CHECK(wifiCallCount("reconnect", WIFI_SSID, 0, FOREVER) == 2);
}

static void test_single_network_never_switches_or_probes_when_server_is_unreachable() {
  // Arrange: 1번에 붙었는데 서버(노트북)는 다른 망에 있어 못 닿는다
  fake::showNetwork(WIFI_SSID);
  fake::cutServerOn(WIFI_SSID);
  wifiTestBoot();
  const unsigned long joinedAt = fake::board().nowMs;
  // Act
  makeTraffic();
  runUntil(joinedAt + SERVER_RUN_MS, std::vector<Step>());
  // Assert: 예전처럼 1번에 머물며 백오프로 다시 보낼 뿐 — 끊거나 다시 begin 하지 않고, 확인 요청도 없고, 로그 줄도 예전 모양
  CHECK(postsBetween(0, FOREVER) > SERVER_FAIL_SWITCH);
  CHECK(reachedBetween(0, FOREVER) == 0);
  CHECK(allPostsGoTo(SERVER_URL, 0));
  CHECK(wifiCallCount("begin", NULL, 0, FOREVER) == 1);
  CHECK(wifiCallCount("disconnect", NULL, 0, FOREVER) == 0);
  CHECK(wifiCallCount("reconnect", NULL, 0, FOREVER) == 0);
  CHECK(sentTimes(HEALTH_PATH_SENT, "").empty());
  CHECK(!serialHas(UNREACHABLE_WORD));
  CHECK(serialHas(" -> -1 가짜 연결 오류 (Wi-Fi 1번)\n"));
}

#define WIFI_CASES                                                               \
  WIFI_COMMON_CASES, TEST(test_single_network_only_reconnects_network1_and_uses_server_url), \
      TEST(test_single_network_not_visible_prints_hint_and_still_tries_network1),         \
      TEST(test_single_network_never_switches_or_probes_when_server_is_unreachable)

#else
// ---------------------------------------------------------------------------
// 2번까지 설정 (tests/config_two_networks.h: 아이패드 핫스팟처럼 이름에 굽은 ’)
// ---------------------------------------------------------------------------
const char CURLY_APOSTROPHE[] = "\xE2\x80\x99";
const char STRAIGHT_APOSTROPHE[] = "'";

inline std::string replaceAll(std::string text, const std::string &from, const std::string &to) {
  for (size_t at = text.find(from); at != std::string::npos; at = text.find(from, at + to.size())) {
    text.replace(at, from.size(), to);
  }
  return text;
}

static void test_picks_network1_when_both_are_visible_and_uses_server_url() {
  // Arrange: 스캔 목록에 2번이 먼저 나와도
  fake::showNetwork(WIFI2_SSID);
  fake::showNetwork(WIFI_SSID);
  // Act
  wifiTestBoot();
  makeTraffic();
  runUntil(fake::board().nowMs + TRAFFIC_MS, std::vector<Step>());
  // Assert
  CHECK(begunSsids() == std::vector<std::string>(1, WIFI_SSID));
  CHECK(allPostsGoTo(SERVER_URL, 0));
  CHECK(serialHas(scanLine(WIFI2_SSID_PRINTED, fake::DEFAULT_RSSI, fake::DEFAULT_CHANNEL) + " ← 2번\n"));
  CHECK(serialHas(connectedLine(1, WIFI_SSID, SERVER_URL)));
}

static void test_picks_network2_when_only_it_is_visible_and_uses_server2_url() {
  // Arrange: 팀 공유기는 없고 핫스팟만
  CHECK(std::string(WIFI2_SSID) == WIFI2_SSID_EXPECTED);
  fake::showNetwork(OTHER_SSID, OTHER_RSSI, OTHER_CHANNEL);
  fake::showNetwork(WIFI2_SSID);
  // Act
  wifiTestBoot();
  makeTraffic();
  runUntil(fake::board().nowMs + TRAFFIC_MS, std::vector<Step>());
  // Assert
  CHECK(begunSsids() == std::vector<std::string>(1, WIFI2_SSID));
  CHECK(allPostsGoTo(SERVER2_URL, 0));
  CHECK(serialHas(notSeenLine(1, WIFI_SSID)));
  CHECK(serialHas(connectedLine(2, WIFI2_SSID_PRINTED, SERVER2_URL)));
}

static void test_switches_to_network2_after_two_failed_attempts_on_network1() {
  // Arrange: 둘 다 보여 1번에 붙은 뒤 팀 공유기가 꺼진다
  fake::showNetwork(WIFI_SSID);
  fake::showNetwork(WIFI2_SSID);
  wifiTestBoot();
  makeTraffic();
  runUntil(DROP_AT_MS, std::vector<Step>());
  fake::hideNetwork(WIFI_SSID);
  // Act
  const unsigned long switchDue = DROP_AT_MS + wifimulti::SWITCH_AFTER_FAILS * WIFI_RETRY_MS;
  runUntil(switchDue + RETRY_SLACK_MS, std::vector<Step>());
  const unsigned long afterSwitch = fake::board().nowMs;
  makeTraffic();
  runUntil(afterSwitch + TRAFFIC_MS, std::vector<Step>());
  // Assert: 끊기고 WIFI_RETRY_MS 뒤 1번에 reconnect(연속 실패 1회), 또 WIFI_RETRY_MS 뒤(연속 2회) 2번으로 begin
  const long switchedAt = firstWifiCallAt("begin", WIFI2_SSID, DROP_AT_MS);
  CHECK(switchedAt != NOT_FOUND);
  CHECK(switchedAt >= (long)switchDue);
  CHECK(switchedAt <= (long)(switchDue + RETRY_SLACK_MS));
  CHECK(wifiCallCount("reconnect", WIFI_SSID, DROP_AT_MS, FOREVER) == 1);
  CHECK(postsBetween(0, DROP_AT_MS) > 0);
  CHECK(postsToBetween(SERVER_URL, 0, DROP_AT_MS) == postsBetween(0, DROP_AT_MS));
  CHECK(postsBetween(afterSwitch, FOREVER) > 0);
  CHECK(allPostsGoTo(SERVER2_URL, (unsigned long)switchedAt));
  CHECK(wifiCallCount("scan", NULL, 0, FOREVER) == 1);   // 다시 스캔하지 않는다 (loop 를 막지 않게)
}

static void test_alternates_networks_while_neither_was_visible_at_boot() {
  // Arrange: 부팅 때 둘 다 안 보임 (핫스팟을 아직 안 켬)
  fake::showNoNetworks();
  wifiTestBoot();
  const unsigned long bootEnd = fake::board().nowMs;
  runUntil(bootEnd + 2 * WIFI_RETRY_MS + RETRY_SLACK_MS, std::vector<Step>());
  // Act: 핫스팟을 켠다 — 지금은 1번 차례라 다음 재시도(2번 차례)에 붙는다
  fake::showNetwork(WIFI2_SSID);
  runUntil(bootEnd + 3 * WIFI_RETRY_MS + RETRY_SLACK_MS, std::vector<Step>());
  const unsigned long joinedBy = fake::board().nowMs;
  makeTraffic();
  runUntil(joinedBy + TRAFFIC_MS, std::vector<Step>());
  // Assert: 1번(부팅) → 2번 → 1번 → 2번, 재시도마다 번갈아 begin (reconnect 없음)
  std::vector<std::string> expected;
  expected.push_back(WIFI_SSID);
  expected.push_back(WIFI2_SSID);
  expected.push_back(WIFI_SSID);
  expected.push_back(WIFI2_SSID);
  CHECK(begunSsids() == expected);
  CHECK(wifiCallCount("reconnect", NULL, 0, FOREVER) == 0);
  CHECK(postsBetween(joinedBy, FOREVER) > 0);
  CHECK(allPostsGoTo(SERVER2_URL, 0));
}

static void test_straight_apostrophe_ssid_is_not_taken_for_curly_network2() {
  // Arrange: 곧은 ' 의 "Name's iPad" 만 보인다 (2번 설정은 굽은 ’)
  const std::string straight = replaceAll(WIFI2_SSID, CURLY_APOSTROPHE, STRAIGHT_APOSTROPHE);
  CHECK(straight != WIFI2_SSID);
  fake::showNetwork(straight);
  // Act
  wifiTestBoot();
  runUntil(fake::board().nowMs + 2 * WIFI_RETRY_MS + RETRY_SLACK_MS, std::vector<Step>());
  // Assert: 2번이 안 보인 것으로 보고 1번부터 시도하고, 곧은 ' 이름에는 붙지 않는다. 목록에서 둘이 다른 것이 보인다.
  const std::vector<std::string> begun = begunSsids();
  CHECK(!begun.empty() && begun.front() == WIFI_SSID);
  CHECK(wifiCallCount("begin", straight.c_str(), 0, FOREVER) == 0);
  CHECK(serialHas(scanLine(straight, fake::DEFAULT_RSSI, fake::DEFAULT_CHANNEL) + "\n"));
  CHECK(serialHas(notSeenLine(2, WIFI2_SSID_PRINTED)));
  CHECK(postsBetween(0, FOREVER) == 0);
}

static void test_scan_failure_still_gives_network1_two_attempts_before_switching() {
  // Arrange: 1번은 보이지만 못 붙고(비밀번호 틀림 등) 2번은 붙는다. 부팅 스캔은 실패한다.
  fake::showNetwork(WIFI_SSID, fake::DEFAULT_RSSI, fake::DEFAULT_CHANNEL, false);
  fake::showNetwork(WIFI2_SSID);
  fake::board().scanFails = true;
  // Act
  wifiTestBoot();
  const unsigned long bootEnd = fake::board().nowMs;
  const unsigned long switchDue = bootEnd + wifimulti::SWITCH_AFTER_FAILS * WIFI_RETRY_MS;
  runUntil(switchDue + RETRY_SLACK_MS, std::vector<Step>());
  // Assert: 30초 뒤 1번 reconnect, 60초 뒤 2번 begin — 스캔 실패를 "둘 다 안 보임"으로 보면 30초 만에 바꾼다
  const long switchedAt = firstWifiCallAt("begin", WIFI2_SSID, 0);
  CHECK(switchedAt != NOT_FOUND);
  CHECK(switchedAt >= (long)(switchDue - BOOT_SLACK_MS));
  CHECK(wifiCallCount("reconnect", WIFI_SSID, 0, FOREVER) == 1);
  CHECK(!serialHas(NOT_SEEN_HINT));
  CHECK(fake::board().joinedSsid == WIFI2_SSID);
}

static void test_server_follows_joined_network_when_switch_begin_is_rejected() {
  // Arrange: 둘 다 보여 1번에 붙은 뒤 팀 공유기가 꺼진다. 2번으로 바꾸는 begin 은 거절된다 — ESP32 에서 코어가 1번에
  // 다시 붙으려는 중에 설정을 바꾸면 그렇다. 드라이버에는 1번 설정이 남아 자동 재접속이 1번에 붙어 본다.
  fake::showNetwork(WIFI_SSID);
  fake::showNetwork(WIFI2_SSID);
  fake::board().rejectBeginFor = WIFI2_SSID;
  wifiTestBoot();
  makeTraffic();
  runUntil(DROP_AT_MS, std::vector<Step>());
  fake::hideNetwork(WIFI_SSID);
  const unsigned long switchDue = DROP_AT_MS + wifimulti::SWITCH_AFTER_FAILS * WIFI_RETRY_MS;
  runUntil(switchDue + RETRY_SLACK_MS, std::vector<Step>());
  // Act: 공유기가 돌아오면 코어가 1번에 다시 붙는다
  fake::showNetwork(WIFI_SSID);
  const unsigned long routerBackAt = fake::board().nowMs;
  runUntil(routerBackAt + RETRY_SLACK_MS, std::vector<Step>());
  makeTraffic();
  runUntil(routerBackAt + TRAFFIC_MS, std::vector<Step>());
  // Assert: 붙은 망(1번)과 짝인 SERVER_URL 로 보낸다 — 붙으려던 2번의 SERVER2_URL(공유기 안에서는 닿지 않음)이 아니다
  CHECK(wifiCallCount("begin-rejected", WIFI2_SSID, DROP_AT_MS, FOREVER) == 1);
  CHECK(fake::board().joinedSsid == WIFI_SSID);
  CHECK(postsBetween(routerBackAt, FOREVER) > 0);
  CHECK(allPostsGoTo(SERVER_URL, 0));
  CHECK(serialHas("Wi-Fi 2번으로 붙으려 했지만 1번에 붙음"));
  CHECK(!serialHas(connectedLine(2, WIFI2_SSID_PRINTED, SERVER2_URL)));
}

// ---- 서버에 못 닿을 때 (2026-12-08): 팀 공유기는 보이는데 노트북(서버)은 핫스팟에 있는 날 ----
// 둘 다 보이고 1번(팀 공유기)에서는 서버에 못 닿게 해 두고 부팅한다. 1번에 붙은 시각을 돌려준다(bootConnect 가 setup 끝).
static unsigned long bootOnRouterWithServerOnHotspot() {
  fake::showNetwork(WIFI_SSID);
  fake::showNetwork(WIFI2_SSID);
  fake::cutServerOn(WIFI_SSID);
  wifiTestBoot();
  return fake::board().nowMs;
}

// 시리얼에 "서버(fromServer)에 N번 못 닿음 → Wi-Fi toNet번("…")으로 바꿈" 이 있는지 (N 은 SERVER_FAIL_SWITCH 이상 —
// 문 패널은 머문 시간을 기다리는 동안에도 계속 보내 실패가 더 쌓인다)
inline bool serialHasSwitchLine(const char *fromServer, unsigned toNet, const std::string &toPrintedSsid) {
  const std::string head = std::string("서버(") + fromServer + ")에 ";
  const std::string tail = "번 못 닿음 → Wi-Fi " + std::to_string(toNet) + "번(\"" + toPrintedSsid + "\")으로 바꿈\n";
  const std::string &log = fake::board().serialLog;
  for (size_t at = log.find(head); at != std::string::npos; at = log.find(head, at + 1)) {
    size_t end = at + head.size();
    while (end < log.size() && isdigit((unsigned char)log[end])) end++;
    if (end == at + head.size() || log.compare(end, tail.size(), tail) != 0) continue;
    if (strtoul(log.c_str() + at + head.size(), NULL, 10) >= SERVER_FAIL_SWITCH) return true;
  }
  return false;
}

static void test_switches_to_network2_when_router_server_is_unreachable() {
  // Arrange
  const unsigned long joinedAt = bootOnRouterWithServerOnHotspot();
  makeTraffic();
  // Act: 머문 시간(60초)이 차고 한 번 막힐 만큼(HTTP_TIMEOUT_MS) 더, 그 뒤 새 망에서 한 번 더 보낼 것을 만든다
  runUntil(joinedAt + NET_MIN_DWELL_MS + HTTP_TIMEOUT_MS + RETRY_SLACK_MS, std::vector<Step>());
  const unsigned long afterSwitch = fake::board().nowMs;
  makeTraffic();
  runUntil(afterSwitch + TRAFFIC_MS, std::vector<Step>());
  // Assert
  const long switchedAt = firstWifiCallAt("begin", WIFI2_SSID, 0);
  CHECK(switchedAt != NOT_FOUND);
  CHECK(switchedAt >= (long)(joinedAt + NET_MIN_DWELL_MS));
  CHECK(switchedAt <= (long)(joinedAt + NET_MIN_DWELL_MS + HTTP_TIMEOUT_MS + RETRY_SLACK_MS));
  CHECK(serialHas(failCountNote(1, SERVER_FAIL_SWITCH)));
  CHECK(serialHasSwitchLine(SERVER_URL, 2, WIFI2_SSID_PRINTED));
  CHECK(serialHas(connectedLine(2, WIFI2_SSID_PRINTED, SERVER2_URL)));
  CHECK(postsBetween(0, (unsigned long)switchedAt) >= SERVER_FAIL_SWITCH);
  CHECK(postsToBetween(SERVER_URL, 0, (unsigned long)switchedAt) == postsBetween(0, (unsigned long)switchedAt));
  CHECK(reachedBetween(0, (unsigned long)switchedAt) == 0);
  CHECK(allPostsGoTo(SERVER2_URL, (unsigned long)switchedAt));
  CHECK(reachedBetween((unsigned long)switchedAt, FOREVER) > 0);
  CHECK(postsBetween(afterSwitch, FOREVER) > 0);
  CHECK(wifiCallCount("begin", WIFI2_SSID, 0, FOREVER) == 1);   // 2번의 서버에는 닿으므로 돌아가지 않는다
  CHECK(wifiCallCount("scan", NULL, 0, FOREVER) == 1);
}

static void test_http_error_status_does_not_count_as_unreachable() {
  // Arrange: 서버가 답은 하지만 거절(404)하거나 바쁘다(503) — 망 문제가 아니다
  fake::showNetwork(WIFI_SSID);
  fake::showNetwork(WIFI2_SSID);
  fake::board().defaultReply = fake::Reply{REPLY_NOT_FOUND, fake::DEFAULT_LATENCY_MS};
  wifiTestBoot();
  const unsigned long joinedAt = fake::board().nowMs;
  // Act
  makeTraffic();
  runUntil(joinedAt + SERVER_RUN_MS / 2, std::vector<Step>());
  fake::board().defaultReply = fake::Reply{REPLY_UNAVAILABLE, fake::DEFAULT_LATENCY_MS};
  makeTraffic();
  runUntil(joinedAt + SERVER_RUN_MS, std::vector<Step>());
  // Assert: 실패한 요청은 많지만 모두 HTTP 상태를 받았으니 세지 않는다
  CHECK(postsBetween(0, FOREVER) > SERVER_FAIL_SWITCH);
  CHECK(reachedBetween(0, FOREVER) == postsBetween(0, FOREVER));
  CHECK(allPostsGoTo(SERVER_URL, 0));
  CHECK(wifiCallCount("begin", WIFI2_SSID, 0, FOREVER) == 0);
  CHECK(wifiCallCount("disconnect", NULL, 0, FOREVER) == 0);
  CHECK(!serialHas(UNREACHABLE_WORD));
}

static void test_no_server_switch_before_dwell_even_after_enough_failures() {
  // Arrange
  const unsigned long joinedAt = bootOnRouterWithServerOnHotspot();
  makeTraffic();
  // Act: 머문 시간이 차기 조금 전까지
  runUntil(joinedAt + NET_MIN_DWELL_MS - DWELL_MARGIN_MS, std::vector<Step>());
  // Assert: 3번 넘게 못 닿았지만 아직 1번에 머문다 (기다린다는 줄은 한 번만)
  CHECK(serialHas(failCountNote(1, SERVER_FAIL_SWITCH)));
  CHECK(serialCount(waitingForDwellLine()) == 1);
  CHECK(wifiCallCount("begin", WIFI2_SSID, 0, FOREVER) == 0);
  CHECK(wifiCallCount("disconnect", NULL, 0, FOREVER) == 0);
  CHECK(!serialHasSwitchLine(SERVER_URL, 2, WIFI2_SSID_PRINTED));
}

static void test_server_back_before_dwell_clears_count_and_stays_on_network1() {
  // Arrange: 노트북이 늦게 팀 공유기에 붙는다
  const unsigned long joinedAt = bootOnRouterWithServerOnHotspot();
  makeTraffic();
  std::vector<Step> steps;
  steps.push_back(Step{joinedAt + RECOVER_AT_MS, [] { fake::restoreServerOn(WIFI_SSID); }});
  // Act
  runUntil(joinedAt + SERVER_RUN_MS, steps);
  // Assert: 다시 닿으면 0 으로 돌아가 머문 시간이 차도 바꾸지 않는다
  CHECK(serialHas(std::string("서버(") + SERVER_URL + ")에 다시 닿음"));
  CHECK(reachedBetween(joinedAt + RECOVER_AT_MS, FOREVER) > 0);
  CHECK(wifiCallCount("begin", WIFI2_SSID, 0, FOREVER) == 0);
  CHECK(wifiCallCount("disconnect", NULL, 0, FOREVER) == 0);
  CHECK(allPostsGoTo(SERVER_URL, 0));
}

static void test_both_servers_unreachable_switches_back_only_after_each_dwell() {
  // Arrange: 노트북이 꺼져 어느 망에서도 서버에 못 닿는다
  fake::showNetwork(WIFI_SSID);
  fake::showNetwork(WIFI2_SSID);
  fake::cutServerOn(WIFI_SSID);
  fake::cutServerOn(WIFI2_SSID);
  wifiTestBoot();
  const unsigned long joinedAt = fake::board().nowMs;
  makeTraffic();
  // Act
  runUntil(joinedAt + SERVER_RUN_MS, std::vector<Step>());
  // Assert: 1 → 2 → 1 … 로 바꾸되, 바꿀 때마다 새 망에서 NET_MIN_DWELL_MS 넘게 머문 뒤 (짧게 번갈아 튀지 않음)
  const std::vector<unsigned long> begins = beginTimes();
  CHECK(begins.size() >= 3);
  CHECK(begins.size() <= 1 + SERVER_RUN_MS / NET_MIN_DWELL_MS);
  CHECK(begins.size() < 2 || begins[1] >= joinedAt + NET_MIN_DWELL_MS);
  for (size_t i = 2; i < begins.size(); i++) CHECK(begins[i] - begins[i - 1] >= NET_MIN_DWELL_MS);
  CHECK(serialHasSwitchLine(SERVER2_URL, 1, WIFI_SSID));
}

static void test_short_restart_keeps_network1_even_when_serverless_network2_is_visible() {
  // Arrange: 핫스팟도 켜져 있지만 거기에는 서버가 없다 (예전 코드는 핫스팟으로 갔다가 1분 뒤 돌아왔다)
  fake::showNetwork(WIFI2_SSID);
  fake::cutServerOn(WIFI2_SSID);
  // Act
  const unsigned long backAt = runServerOutageAfterLongUptime(OUTAGE_REFUSED, RESTART_REFUSED_MS);
  // Assert
  checkRodeOutOnNetwork1(backAt, RESTART_REFUSED_MS, REFUSED_DELIVERY_LIMIT_MS);
  CHECK(wifiCallCount("begin", WIFI2_SSID, 0, FOREVER) == 0);
  CHECK(!serialHasSwitchLine(SERVER_URL, 2, WIFI2_SSID_PRINTED));
}

// ---- 끊기기 전 연속 실패는 같은 망에 다시 붙으면 지운다 (2026-12-08 검토 반영) ----
const unsigned long SERVER_UP_AT_MS = 30000;     // 붙은 뒤 이때 노트북 서버가 켜진다 (보드를 먼저 켠 날)
const unsigned long ROUTER_OFF_AT_MS = 35000;    // 공유기가 잠깐 꺼진다 (머문 시간이 차기 전)
const unsigned long ROUTER_BACK_AT_MS = 70000;   // 머문 시간(60초)이 지난 뒤 공유기가 돌아온다

static void test_failures_before_wifi_drop_do_not_switch_after_rejoining_same_network() {
  // Arrange: 2번 핫스팟은 꺼져 있다. 노트북 서버보다 보드를 먼저 켜서 붙자마자 보낸 것이 거절돼 연속 실패가 3번 넘게 쌓인다.
  fake::showNetwork(WIFI_SSID);
  fake::board().defaultReply = fake::Reply{HTTPC_ERROR_CONNECTION_FAILED, 0};
  wifiTestBoot();
  makeTraffic();
  const unsigned long joinedAt = fake::board().nowMs;
  std::vector<Step> steps;
  steps.push_back(Step{joinedAt + SERVER_UP_AT_MS,
                       [] { fake::board().defaultReply = fake::Reply{fake::HTTP_OK_MIN, fake::DEFAULT_LATENCY_MS}; }});
  steps.push_back(Step{joinedAt + ROUTER_OFF_AT_MS, [] { fake::hideNetwork(WIFI_SSID); }});
  steps.push_back(Step{joinedAt + ROUTER_OFF_AT_MS + TRAFFIC_MS, [] { makeTraffic(); }});   // 끊긴 동안 보낼 것이 생긴다
  steps.push_back(Step{joinedAt + ROUTER_BACK_AT_MS, [] { fake::showNetwork(WIFI_SSID); }});
  // Act
  runUntil(joinedAt + ROUTER_BACK_AT_MS + NET_MIN_DWELL_MS, steps);
  // Assert: 다시 붙자마자 옛 실패로 망을 바꾸지 않고, 끊긴 동안 생긴 것을 1번 서버에 바로 보낸다
  const long rejoinedAt = (long)(joinedAt + ROUTER_BACK_AT_MS);
  const long deliveredAt = trafficAcceptedAt(SERVER_URL, (unsigned long)rejoinedAt);
  CHECK(serialHas(failCountNote(1, SERVER_FAIL_SWITCH)));   // 끊기기 전에 3번 넘게 못 닿았다
  CHECK(wifiCallCount("begin", WIFI2_SSID, 0, FOREVER) == 0);
  CHECK(wifiCallCount("disconnect", NULL, 0, FOREVER) == 0);
  CHECK(deliveredAt != NOT_FOUND && deliveredAt - rejoinedAt <= (long)RESEND_LIMIT_MS);
  CHECK(allPostsGoTo(SERVER_URL, 0));
}

#define WIFI_SERVER_CASES                                                        \
  TEST(test_short_restart_keeps_network1_even_when_serverless_network2_is_visible), \
      TEST(test_failures_before_wifi_drop_do_not_switch_after_rejoining_same_network), \
      TEST(test_switches_to_network2_when_router_server_is_unreachable),        \
      TEST(test_http_error_status_does_not_count_as_unreachable),               \
      TEST(test_no_server_switch_before_dwell_even_after_enough_failures),      \
      TEST(test_server_back_before_dwell_clears_count_and_stays_on_network1),   \
      TEST(test_both_servers_unreachable_switches_back_only_after_each_dwell)

#define WIFI_CASES                                                                    \
  WIFI_COMMON_CASES, WIFI_SERVER_CASES,                                               \
      TEST(test_picks_network1_when_both_are_visible_and_uses_server_url),            \
      TEST(test_picks_network2_when_only_it_is_visible_and_uses_server2_url),           \
      TEST(test_switches_to_network2_after_two_failed_attempts_on_network1),            \
      TEST(test_alternates_networks_while_neither_was_visible_at_boot),                 \
      TEST(test_straight_apostrophe_ssid_is_not_taken_for_curly_network2),              \
      TEST(test_scan_failure_still_gives_network1_two_attempts_before_switching),       \
      TEST(test_server_follows_joined_network_when_switch_begin_is_rejected)
#endif
