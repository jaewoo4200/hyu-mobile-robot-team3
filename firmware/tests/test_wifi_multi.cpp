// wifi_multi.h 의 순수 규칙(처음 고르기 · 바꾸기 · 서버 짝 · SSID 출력 모양 · 서버에 못 닿을 때 바꾸기 · 확인 요청 때)을
// 노트북에서 시험한다. 실행: firmware/tests/run_tests.sh
// 세 ESP 스케치(d1_door_env_panel · esp32_door_panel · esp32_rfid_box)가 같은 사본을 쓴다 — run_tests.sh 가 같은지 먼저 본다.
// 보드 쪽(스캔 · begin · reconnect · 서버 주소)은 스케치 시험(wifi_cases.h)이 가짜 보드로 본다.
#include "Arduino.h"
#include "ESP8266WiFi.h"
#include "ESP8266HTTPClient.h"

// 헤더가 기대는 1번 망 설정 (시험용 가짜 값)
#define WIFI_SSID "router"
#define WIFI_PASSWORD "router-password"
#define SERVER_URL "http://192.168.1.4:8000"
#include "wifi_multi.h"

#include <limits.h>
#include <stdio.h>
#include <string.h>

#include <string>

static int g_failures = 0;
static int g_checks = 0;

#define CHECK(cond)                                                    \
  do {                                                                 \
    g_checks++;                                                        \
    if (!(cond)) {                                                     \
      g_failures++;                                                    \
      fprintf(stderr, "  실패 %s:%d: %s\n", __FILE__, __LINE__, #cond); \
    }                                                                  \
  } while (0)

using wifimulti::NET_FIRST;
using wifimulti::NET_SECOND;
using wifimulti::Picker;

const char ROUTER[] = "router";
const char HOTSPOT_CURLY[] = "Name\xE2\x80\x99s iPad";
const char HOTSPOT_STRAIGHT[] = "Name's iPad";
const char SERVER1[] = "http://192.168.1.4:8000";
const char SERVER2[] = "http://172.20.10.5:8000";
const int MANY_FAILURES = 300;
const size_t SMALL_OUT = 6;

static std::string escaped(const char *in) {
  char out[wifimulti::SSID_ESCAPED_SIZE];
  wifimulti::escapeSsid(in, out, sizeof(out));
  return out;
}

// ---- SSID 출력 모양 ----
static void test_escape_keeps_printable_ascii_including_straight_apostrophe() {
  CHECK(escaped(ROUTER) == ROUTER);
  CHECK(escaped(HOTSPOT_STRAIGHT) == HOTSPOT_STRAIGHT);
}

static void test_escape_shows_curly_apostrophe_as_hex_bytes() {
  // Act
  const std::string out = escaped(HOTSPOT_CURLY);
  // Assert: ’ 와 ' 가 다르게 보이고, 그대로 C 문자열에 붙여 넣으면 같은 바이트가 된다
  CHECK(out == "Name\\xE2\\x80\\x99s iPad");
  CHECK(out != escaped(HOTSPOT_STRAIGHT));
}

static void test_escape_splits_literal_when_hex_digit_follows_an_escape() {
  // "\xE2\x80\x99" "abc" 를 "\xE2\x80\x99abc" 로 적으면 C 는 \x99abc 를 한 글자로 읽는다
  CHECK(escaped("\xE2\x80\x99" "abc") == "\\xE2\\x80\\x99\" \"abc");
  CHECK(escaped("\xEC\xB9\xB4\xED\x8E\x98" "2") == "\\xEC\\xB9\\xB4\\xED\\x8E\\x98\" \"2");
  CHECK(escaped("\xE2\x80\x99" "s") == "\\xE2\\x80\\x99s");   // s 는 16진수가 아니다
}

static void test_escape_quotes_backslash_double_quote_and_control_bytes() {
  CHECK(escaped("a\"b\\c\x01") == "a\\\"b\\\\c\\x01");
  CHECK(escaped("tab\there") == "tab\\x09here");
}

static void test_escape_worst_case_32_byte_ssid_fits_buffer() {
  // Arrange: 32바이트 모두 출력 못 하는 바이트
  char in[wifimulti::SSID_MAX_BYTES + 1];
  memset(in, 0xFF, wifimulti::SSID_MAX_BYTES);
  in[wifimulti::SSID_MAX_BYTES] = '\0';
  char out[wifimulti::SSID_ESCAPED_SIZE];
  // Act
  const size_t n = wifimulti::escapeSsid(in, out, sizeof(out));
  // Assert
  CHECK(n == wifimulti::SSID_MAX_BYTES * 4);
  CHECK(strlen(out) == n);
}

static void test_escape_reads_at_most_32_bytes() {
  const std::string longName(40, 'a');
  CHECK(escaped(longName.c_str()) == std::string(wifimulti::SSID_MAX_BYTES, 'a'));
}

static void test_escape_stops_before_splitting_an_escape_and_handles_empty_buffers() {
  // Arrange
  char out[SMALL_OUT];
  // Act
  const size_t n = wifimulti::escapeSsid("\xE2\x80", out, sizeof(out));
  // Assert: \xE2 (4글자) 뒤 \x80 은 들어가지 않으므로 거기서 멈춘다
  CHECK(n == 4);
  CHECK(strcmp(out, "\\xE2") == 0);
  CHECK(wifimulti::escapeSsid("abc", out, 0) == 0);
  CHECK(wifimulti::escapeSsid("abc", NULL, sizeof(out)) == 0);
  CHECK(wifimulti::escapeSsid(NULL, out, sizeof(out)) == 0 && out[0] == '\0');
}

// ---- 이름 비교 · 설정 ----
static void test_same_ssid_is_byte_exact() {
  CHECK(wifimulti::sameSsid(HOTSPOT_CURLY, "Name" "\xE2\x80\x99" "s iPad"));
  CHECK(!wifimulti::sameSsid(HOTSPOT_CURLY, HOTSPOT_STRAIGHT));
  CHECK(!wifimulti::sameSsid("iPad", "ipad"));
  CHECK(!wifimulti::sameSsid("router", "router "));
  CHECK(!wifimulti::sameSsid(NULL, ROUTER));
}

static void test_count_networks_needs_a_second_ssid() {
  CHECK(wifimulti::countNetworks("") == 1);
  CHECK(wifimulti::countNetworks(NULL) == 1);
  CHECK(wifimulti::countNetworks(HOTSPOT_CURLY) == 2);
}

static void test_configured_index_ignores_second_network_when_only_one_is_set() {
  const wifimulti::Network nets[2] = {{ROUTER, "", SERVER1}, {HOTSPOT_CURLY, "", SERVER2}};
  CHECK(wifimulti::configuredIndex(nets, 2, ROUTER) == NET_FIRST);
  CHECK(wifimulti::configuredIndex(nets, 2, HOTSPOT_CURLY) == NET_SECOND);
  CHECK(wifimulti::configuredIndex(nets, 2, HOTSPOT_STRAIGHT) == wifimulti::NOT_CONFIGURED);
  CHECK(wifimulti::configuredIndex(nets, 1, HOTSPOT_CURLY) == wifimulti::NOT_CONFIGURED);
}

static void test_server_for_pairs_each_network_with_its_server() {
  const wifimulti::Network both[2] = {{ROUTER, "", SERVER1}, {HOTSPOT_CURLY, "", SERVER2}};
  const wifimulti::Network emptySecond[2] = {{ROUTER, "", SERVER1}, {HOTSPOT_CURLY, "", ""}};
  CHECK(strcmp(wifimulti::serverFor(both, NET_FIRST), SERVER1) == 0);
  CHECK(strcmp(wifimulti::serverFor(both, NET_SECOND), SERVER2) == 0);
  CHECK(strcmp(wifimulti::serverFor(emptySecond, NET_SECOND), SERVER1) == 0);   // SERVER2_URL 을 비우면 1번 서버
}

// ---- 처음 고르기 ----
static void test_start_prefers_network1_when_both_are_seen() {
  const Picker p = wifimulti::startPicker(2, true, true);
  CHECK(p.active == NET_FIRST);
  CHECK(p.switchAfter == wifimulti::SWITCH_AFTER_FAILS);
}

static void test_start_uses_network2_when_only_it_is_seen() {
  const Picker p = wifimulti::startPicker(2, false, true);
  CHECK(p.active == NET_SECOND);
  CHECK(p.switchAfter == wifimulti::SWITCH_AFTER_FAILS);
}

static void test_start_from_network1_and_alternate_every_try_when_none_is_seen() {
  const Picker p = wifimulti::startPicker(2, false, false);
  CHECK(p.active == NET_FIRST);
  CHECK(p.switchAfter == wifimulti::SWITCH_EVERY_TRY);
}

static void test_start_single_network_ignores_second_seen_flag() {
  const Picker p = wifimulti::startPicker(1, false, true);
  CHECK(p.count == 1);
  CHECK(p.active == NET_FIRST);
}

// ---- 실패 뒤 바꾸기 ----
static void test_switches_after_two_failures_and_back_again() {
  // Arrange
  const Picker start = wifimulti::startPicker(2, true, true);
  // Act
  const Picker f1 = wifimulti::afterFailedAttempt(start);
  const Picker f2 = wifimulti::afterFailedAttempt(f1);
  const Picker f3 = wifimulti::afterFailedAttempt(f2);
  const Picker f4 = wifimulti::afterFailedAttempt(f3);
  // Assert
  CHECK(f1.active == NET_FIRST && f1.fails == 1);
  CHECK(f2.active == NET_SECOND && f2.fails == 0);
  CHECK(f3.active == NET_SECOND && f3.fails == 1);
  CHECK(f4.active == NET_FIRST && f4.fails == 0);
  CHECK(start.active == NET_FIRST && start.fails == 0);   // 입력은 그대로
}

static void test_alternates_every_try_until_first_connection() {
  // Arrange: 부팅 때 둘 다 안 보였다
  const Picker start = wifimulti::startPicker(2, false, false);
  // Act
  const Picker f1 = wifimulti::afterFailedAttempt(start);
  const Picker f2 = wifimulti::afterFailedAttempt(f1);
  const Picker up = wifimulti::afterConnected(wifimulti::afterFailedAttempt(f2), NET_SECOND);
  const Picker lost1 = wifimulti::afterFailedAttempt(up);
  const Picker lost2 = wifimulti::afterFailedAttempt(lost1);
  // Assert: 붙기 전에는 시도마다, 한 번 붙은 뒤에는 연속 2번 실패해야 바꾼다
  CHECK(f1.active == NET_SECOND);
  CHECK(f2.active == NET_FIRST);
  CHECK(up.active == NET_SECOND && up.fails == 0 && up.switchAfter == wifimulti::SWITCH_AFTER_FAILS);
  CHECK(lost1.active == NET_SECOND && lost1.fails == 1);
  CHECK(lost2.active == NET_FIRST);
}

static void test_connected_picker_follows_the_network_actually_joined() {
  // Arrange: 2번으로 바꾸려 했는데(ESP32 에서 begin 이 거절되어) 1번에 다시 붙었다
  const Picker wantedSecond = wifimulti::makePicker(2, NET_SECOND, 1, wifimulti::SWITCH_EVERY_TRY);
  // Act
  const Picker joinedFirst = wifimulti::afterConnected(wantedSecond, NET_FIRST);
  const Picker unknown = wifimulti::afterConnected(wantedSecond, wifimulti::NOT_CONFIGURED);
  const Picker single = wifimulti::afterConnected(wifimulti::startPicker(1, true, false), NET_SECOND);
  // Assert: 붙은 망이 지금 망(서버 짝). 이름이 설정한 망이 아니면 붙으려던 망 그대로. 연속 실패는 지우고 2번 규칙으로
  CHECK(joinedFirst.active == NET_FIRST && joinedFirst.fails == 0);
  CHECK(joinedFirst.switchAfter == wifimulti::SWITCH_AFTER_FAILS);
  CHECK(unknown.active == NET_SECOND && unknown.fails == 0);
  CHECK(single.active == NET_FIRST);   // 한 망 설정에는 2번이 없다
  CHECK(wantedSecond.active == NET_SECOND && wantedSecond.fails == 1);   // 입력은 그대로
}

static void test_single_network_never_switches_and_failure_count_saturates() {
  // Arrange
  Picker p = wifimulti::startPicker(1, false, false);
  // Act
  for (int i = 0; i < MANY_FAILURES; i++) p = wifimulti::afterFailedAttempt(p);
  // Assert
  CHECK(p.active == NET_FIRST);
  CHECK(p.fails == UINT8_MAX);
}

// ---- 서버에 닿는지 (2026-12-08, 두 망일 때만) ----
using wifimulti::ServerWatch;

const int HTTP_OK = 200;
const int HTTP_NOT_FOUND = 404;
const int HTTP_UNAVAILABLE = 503;
const int ERR_CONNECTION_FAILED = -1;   // HTTPC_ERROR_CONNECTION_FAILED / CONNECTION_REFUSED
const int ERR_CONNECTION_LOST = -5;     // HTTPC_ERROR_CONNECTION_LOST
const int ERR_READ_TIMEOUT = -11;       // HTTPC_ERROR_READ_TIMEOUT
const unsigned long JOINED_MS = 5000;
const unsigned long DWELL_MS = 60000;
const unsigned long INTERVAL_MS = 60000;
const uint8_t FAIL_SWITCH = 3;
const uint8_t TWO = 2;

const unsigned long LONG_UPTIME_MS = 300000;   // 5분 붙어 있은 뒤
const unsigned long RESTART_GAP_MS = 3000;     // 서버 재시작 동안 스케치가 다시 보내는 간격 (백오프 3초 · 6초)
const unsigned long LATE_JOIN_MS = 25000;      // 서버 때문에 바꾸기로 한 뒤 새 망에 실제로 붙기까지

// 붙은 때(sinceMs)부터 연속 fails 번 못 닿은 watch — 첫 실패도 붙은 때
static ServerWatch watchWithFails(uint8_t fails, unsigned long sinceMs) {
  return wifimulti::makeWatch(NET_FIRST, fails, true, sinceMs, sinceMs, sinceMs);
}

// fromMs 부터 RESTART_GAP_MS 간격으로 times 번 연결 거절
static ServerWatch refusedFrom(const ServerWatch &start, int times, unsigned long fromMs) {
  ServerWatch w = start;
  for (int i = 0; i < times; i++) {
    w = wifimulti::afterServerAttempt(w, ERR_CONNECTION_FAILED, fromMs + (unsigned long)i * RESTART_GAP_MS);
  }
  return w;
}

static void test_any_http_status_means_server_was_reached() {
  CHECK(wifimulti::serverReached(HTTP_OK));
  CHECK(wifimulti::serverReached(HTTP_NOT_FOUND));
  CHECK(wifimulti::serverReached(HTTP_UNAVAILABLE));
  CHECK(!wifimulti::serverReached(ERR_CONNECTION_FAILED));
  CHECK(!wifimulti::serverReached(ERR_CONNECTION_LOST));
  CHECK(!wifimulti::serverReached(ERR_READ_TIMEOUT));
}

static void test_connection_failures_count_and_any_status_resets() {
  // Arrange
  const ServerWatch start = wifimulti::freshWatch(NET_FIRST, JOINED_MS);
  // Act
  const ServerWatch f1 = wifimulti::afterServerAttempt(start, ERR_CONNECTION_FAILED, JOINED_MS + 1000);
  const ServerWatch f2 = wifimulti::afterServerAttempt(f1, ERR_READ_TIMEOUT, JOINED_MS + 2000);
  const ServerWatch rejected = wifimulti::afterServerAttempt(f2, HTTP_NOT_FOUND, JOINED_MS + 3000);
  const ServerWatch f1again = wifimulti::afterServerAttempt(rejected, ERR_CONNECTION_LOST, JOINED_MS + 4000);
  const ServerWatch busy = wifimulti::afterServerAttempt(f1again, HTTP_UNAVAILABLE, JOINED_MS + 5000);
  // Assert: 머문 시간(sinceMs)은 이어 가고 마지막 요청 시각만 바뀐다
  CHECK(!start.attempted && start.fails == 0);
  CHECK(f1.fails == 1 && f1.attempted && f1.lastAttemptMs == JOINED_MS + 1000 && f1.sinceMs == JOINED_MS);
  CHECK(f2.fails == 2);
  CHECK(rejected.fails == 0);
  CHECK(f1again.fails == 1);
  CHECK(busy.fails == 0 && busy.lastAttemptMs == JOINED_MS + 5000);
  CHECK(start.fails == 0 && !start.attempted);   // 입력은 그대로
}

static void test_server_fail_count_saturates() {
  ServerWatch w = wifimulti::freshWatch(NET_SECOND, 0);
  for (int i = 0; i < MANY_FAILURES; i++) w = wifimulti::afterServerAttempt(w, ERR_CONNECTION_FAILED, (unsigned long)i);
  CHECK(w.fails == UINT8_MAX);
  CHECK(w.net == NET_SECOND);
}

static void test_server_switch_needs_two_networks_enough_failures_and_dwell() {
  const ServerWatch three = watchWithFails(FAIL_SWITCH, JOINED_MS);
  const ServerWatch two = watchWithFails(FAIL_SWITCH - 1, JOINED_MS);
  CHECK(!wifimulti::serverSwitchDue(three, TWO, FAIL_SWITCH, JOINED_MS + DWELL_MS - 1, DWELL_MS));   // 머문 시간 모자람
  CHECK(wifimulti::serverSwitchDue(three, TWO, FAIL_SWITCH, JOINED_MS + DWELL_MS, DWELL_MS));
  CHECK(!wifimulti::serverSwitchDue(two, TWO, FAIL_SWITCH, JOINED_MS + 10 * DWELL_MS, DWELL_MS));   // 실패 모자람
  CHECK(!wifimulti::serverSwitchDue(three, 1, FAIL_SWITCH, JOINED_MS + 10 * DWELL_MS, DWELL_MS));   // 한 망
  const ServerWatch none = wifimulti::makeWatch(wifimulti::NET_NONE, FAIL_SWITCH, true, 0, 0, 0);
  CHECK(!wifimulti::serverSwitchDue(none, TWO, FAIL_SWITCH, 10 * DWELL_MS, DWELL_MS));   // 아직 안 붙음
}

static void test_dwell_survives_millis_wraparound() {
  // Arrange: millis() 가 넘치기 1초 전에 붙었다
  const unsigned long joined = ULONG_MAX - 999UL;
  const ServerWatch w = watchWithFails(FAIL_SWITCH, joined);
  // Act / Assert: 넘친 뒤에도 머문 시간을 바로 잰다 (넘친 뒤 59초 = 60초 머묾)
  CHECK(!wifimulti::serverSwitchDue(w, TWO, FAIL_SWITCH, DWELL_MS - 1001UL, DWELL_MS));
  CHECK(wifimulti::serverSwitchDue(w, TWO, FAIL_SWITCH, DWELL_MS - 1000UL, DWELL_MS));
}

static void test_probe_due_right_after_join_and_after_idle_interval() {
  // Arrange
  const ServerWatch joined = wifimulti::freshWatch(NET_FIRST, JOINED_MS);
  const ServerWatch sent = wifimulti::afterServerAttempt(joined, HTTP_OK, JOINED_MS + 1000);
  const ServerWatch none = wifimulti::makeWatch(wifimulti::NET_NONE, 0, false, 0, 0, 0);
  // Assert: 붙은 뒤 아직 요청이 없으면 바로, 요청 뒤에는 INTERVAL_MS 가 지나야
  CHECK(wifimulti::probeDue(joined, TWO, JOINED_MS, INTERVAL_MS));
  CHECK(!wifimulti::probeDue(sent, TWO, JOINED_MS + 1000 + INTERVAL_MS - 1, INTERVAL_MS));
  CHECK(wifimulti::probeDue(sent, TWO, JOINED_MS + 1000 + INTERVAL_MS, INTERVAL_MS));
  CHECK(!wifimulti::probeDue(joined, 1, JOINED_MS + 10 * INTERVAL_MS, INTERVAL_MS));   // 한 망은 확인하지 않는다
  CHECK(!wifimulti::probeDue(none, TWO, 10 * INTERVAL_MS, INTERVAL_MS));               // 아직 안 붙음
}

static void test_watch_keeps_dwell_but_drops_fails_on_same_network_and_restarts_on_other() {
  // Arrange: 1번에서 3번 못 닿은 채 Wi-Fi 가 잠깐 끊겼다 (그사이 서버가 돌아왔을 수 있다)
  const ServerWatch onFirst = wifimulti::makeWatch(NET_FIRST, FAIL_SWITCH, true, JOINED_MS, JOINED_MS + 1000, JOINED_MS);
  // Act
  const ServerWatch sameAgain = wifimulti::watchAfterConnected(onFirst, NET_FIRST, JOINED_MS + DWELL_MS);
  const ServerWatch other = wifimulti::watchAfterConnected(onFirst, NET_SECOND, JOINED_MS + DWELL_MS);
  const ServerWatch firstJoin = wifimulti::watchAfterConnected(
      wifimulti::makeWatch(wifimulti::NET_NONE, 0, false, 0, 0, 0), NET_FIRST, JOINED_MS);
  // Assert: 같은 망이면 머문 시간 · 요청 기록은 이어 가고 연속 실패만 지운다 — 다시 붙자마자 옛 실패로 바꾸지 않는다
  CHECK(sameAgain.net == NET_FIRST && sameAgain.fails == 0);
  CHECK(sameAgain.sinceMs == JOINED_MS && sameAgain.attempted && sameAgain.lastAttemptMs == JOINED_MS + 1000);
  CHECK(!wifimulti::serverSwitchDue(sameAgain, TWO, FAIL_SWITCH, JOINED_MS + DWELL_MS, DWELL_MS));
  CHECK(wifimulti::serverSwitchDue(onFirst, TWO, FAIL_SWITCH, JOINED_MS + DWELL_MS, DWELL_MS));   // 지우지 않았으면 바꿀 때
  CHECK(other.net == NET_SECOND && other.fails == 0 && !other.attempted && other.sinceMs == JOINED_MS + DWELL_MS);
  CHECK(firstJoin.net == NET_FIRST && firstJoin.sinceMs == JOINED_MS && !firstJoin.attempted);
  CHECK(onFirst.fails == FAIL_SWITCH);   // 입력은 그대로
}

static void test_first_fail_time_is_set_when_streak_starts_and_kept_while_failing() {
  // Arrange
  const ServerWatch start = wifimulti::freshWatch(NET_FIRST, JOINED_MS);
  // Act
  const ServerWatch f1 = wifimulti::afterServerAttempt(start, ERR_CONNECTION_FAILED, JOINED_MS + 1000);
  const ServerWatch f2 = wifimulti::afterServerAttempt(f1, ERR_READ_TIMEOUT, JOINED_MS + 4000);
  const ServerWatch ok = wifimulti::afterServerAttempt(f2, HTTP_UNAVAILABLE, JOINED_MS + 5000);
  const ServerWatch again = wifimulti::afterServerAttempt(ok, ERR_CONNECTION_LOST, JOINED_MS + 9000);
  // Assert: 0 → 1 일 때 적고, 실패가 이어지면 그대로, 답(503 이라도)이 오면 새 연속 실패는 그 뒤 첫 실패부터
  CHECK(f1.firstFailMs == JOINED_MS + 1000);
  CHECK(f2.firstFailMs == JOINED_MS + 1000 && f2.fails == 2);
  CHECK(ok.fails == 0);
  CHECK(again.fails == 1 && again.firstFailMs == JOINED_MS + 9000);
  CHECK(f1.fails == 1 && f1.lastAttemptMs == JOINED_MS + 1000);   // 입력은 그대로
}

static void test_short_server_restart_after_long_uptime_does_not_switch() {
  // Arrange: 5분 붙어 있던 망에서 노트북 서버를 다시 켠다 — 백오프 3 · 6초로 9초 만에 3번 거절
  const unsigned long restartAt = JOINED_MS + LONG_UPTIME_MS;
  const ServerWatch longJoined = wifimulti::afterServerAttempt(wifimulti::freshWatch(NET_FIRST, JOINED_MS), HTTP_OK,
                                                               restartAt - DWELL_MS / 2);
  // Act
  const ServerWatch refused = refusedFrom(longJoined, FAIL_SWITCH, restartAt);
  const unsigned long thirdFailAt = restartAt + (FAIL_SWITCH - 1) * RESTART_GAP_MS;
  const ServerWatch back = wifimulti::afterServerAttempt(refused, HTTP_OK, thirdFailAt + 4 * RESTART_GAP_MS);
  // Assert: 붙은 지 5분이 지났어도 연속 실패가 DWELL_MS 동안 이어져야 바꾼다 — 그 전에 서버가 답하면 0 으로
  CHECK(refused.fails == FAIL_SWITCH && refused.firstFailMs == restartAt);
  CHECK(!wifimulti::serverSwitchDue(refused, TWO, FAIL_SWITCH, thirdFailAt, DWELL_MS));
  CHECK(!wifimulti::serverSwitchDue(refused, TWO, FAIL_SWITCH, restartAt + DWELL_MS - 1, DWELL_MS));
  CHECK(wifimulti::serverSwitchDue(refused, TWO, FAIL_SWITCH, restartAt + DWELL_MS, DWELL_MS));   // 정말 1분 내내 못 닿으면
  CHECK(!wifimulti::serverSwitchDue(back, TWO, FAIL_SWITCH, restartAt + 10 * DWELL_MS, DWELL_MS));
}

static void test_failure_streak_window_survives_millis_wraparound() {
  // Arrange: 연속 실패가 millis() 가 넘치기 1초 전에 시작됐다 (붙은 것은 그보다 한참 전)
  const unsigned long firstFail = ULONG_MAX - 999UL;
  const ServerWatch w = wifimulti::makeWatch(NET_FIRST, FAIL_SWITCH, true, firstFail - DWELL_MS, firstFail, firstFail);
  // Act / Assert: 넘친 뒤 59초 = 실패가 60초 이어짐
  CHECK(!wifimulti::serverSwitchDue(w, TWO, FAIL_SWITCH, DWELL_MS - 1001UL, DWELL_MS));
  CHECK(wifimulti::serverSwitchDue(w, TWO, FAIL_SWITCH, DWELL_MS - 1000UL, DWELL_MS));
}

static void test_dwell_after_server_switch_counts_from_actual_join() {
  // Arrange: 서버 때문에 바꾸기로 한 뒤(switchForServer 는 watch 를 NET_NONE 으로 둔다) 새 망이 25초 늦게 붙는다
  const unsigned long switchAt = JOINED_MS + DWELL_MS;
  const ServerWatch switching = wifimulti::freshWatch(wifimulti::NET_NONE, switchAt);
  // Act
  const ServerWatch joinedLate = wifimulti::watchAfterConnected(switching, NET_SECOND, switchAt + LATE_JOIN_MS);
  const ServerWatch refused = refusedFrom(joinedLate, FAIL_SWITCH, switchAt + LATE_JOIN_MS);
  // Assert: 머문 시간은 붙은 때부터 — 바꾸기로 한 때부터 재면 붙은 뒤 35초 만에 돌아갈 수 있다
  CHECK(joinedLate.net == NET_SECOND && joinedLate.sinceMs == switchAt + LATE_JOIN_MS && !joinedLate.attempted);
  CHECK(!wifimulti::probeDue(switching, TWO, switchAt + 10 * INTERVAL_MS, INTERVAL_MS));   // 붙기 전에는 확인하지 않는다
  CHECK(!wifimulti::serverSwitchDue(refused, TWO, FAIL_SWITCH, switchAt + LATE_JOIN_MS + DWELL_MS - 1, DWELL_MS));
  CHECK(wifimulti::serverSwitchDue(refused, TWO, FAIL_SWITCH, switchAt + LATE_JOIN_MS + DWELL_MS, DWELL_MS));
}

static void test_server_unreachable_moves_to_other_network_with_fresh_wifi_rule() {
  // Arrange
  const Picker onFirst = wifimulti::makePicker(TWO, NET_FIRST, 1, wifimulti::SWITCH_EVERY_TRY);
  const Picker single = wifimulti::startPicker(1, true, false);
  // Act
  const Picker toSecond = wifimulti::afterServerUnreachable(onFirst);
  const Picker back = wifimulti::afterServerUnreachable(toSecond);
  const Picker stays = wifimulti::afterServerUnreachable(single);
  // Assert: 새 망에서 Wi-Fi 쪽은 처음부터(연속 SWITCH_AFTER_FAILS 번 못 붙으면 돌아옴)
  CHECK(toSecond.active == NET_SECOND && toSecond.fails == 0);
  CHECK(toSecond.switchAfter == wifimulti::SWITCH_AFTER_FAILS);
  CHECK(back.active == NET_FIRST);
  CHECK(stays.active == NET_FIRST && stays.count == 1);
  CHECK(onFirst.active == NET_FIRST && onFirst.fails == 1);   // 입력은 그대로
}

typedef void (*TestFn)();
struct TestCase {
  const char *name;
  TestFn fn;
};

#define TEST(fn) {#fn, fn}

int main() {
  const TestCase tests[] = {
      TEST(test_escape_keeps_printable_ascii_including_straight_apostrophe),
      TEST(test_escape_shows_curly_apostrophe_as_hex_bytes),
      TEST(test_escape_splits_literal_when_hex_digit_follows_an_escape),
      TEST(test_escape_quotes_backslash_double_quote_and_control_bytes),
      TEST(test_escape_worst_case_32_byte_ssid_fits_buffer),
      TEST(test_escape_reads_at_most_32_bytes),
      TEST(test_escape_stops_before_splitting_an_escape_and_handles_empty_buffers),
      TEST(test_same_ssid_is_byte_exact),
      TEST(test_count_networks_needs_a_second_ssid),
      TEST(test_configured_index_ignores_second_network_when_only_one_is_set),
      TEST(test_server_for_pairs_each_network_with_its_server),
      TEST(test_start_prefers_network1_when_both_are_seen),
      TEST(test_start_uses_network2_when_only_it_is_seen),
      TEST(test_start_from_network1_and_alternate_every_try_when_none_is_seen),
      TEST(test_start_single_network_ignores_second_seen_flag),
      TEST(test_switches_after_two_failures_and_back_again),
      TEST(test_alternates_every_try_until_first_connection),
      TEST(test_connected_picker_follows_the_network_actually_joined),
      TEST(test_single_network_never_switches_and_failure_count_saturates),
      TEST(test_any_http_status_means_server_was_reached),
      TEST(test_connection_failures_count_and_any_status_resets),
      TEST(test_server_fail_count_saturates),
      TEST(test_server_switch_needs_two_networks_enough_failures_and_dwell),
      TEST(test_dwell_survives_millis_wraparound),
      TEST(test_probe_due_right_after_join_and_after_idle_interval),
      TEST(test_watch_keeps_dwell_but_drops_fails_on_same_network_and_restarts_on_other),
      TEST(test_first_fail_time_is_set_when_streak_starts_and_kept_while_failing),
      TEST(test_short_server_restart_after_long_uptime_does_not_switch),
      TEST(test_failure_streak_window_survives_millis_wraparound),
      TEST(test_dwell_after_server_switch_counts_from_actual_join),
      TEST(test_server_unreachable_moves_to_other_network_with_fresh_wifi_rule),
  };
  const size_t count = sizeof(tests) / sizeof(tests[0]);
  int failedTests = 0;
  for (size_t i = 0; i < count; i++) {
    const int before = g_failures;
    tests[i].fn();
    const bool passed = g_failures == before;
    if (!passed) failedTests++;
    printf("%s %s\n", passed ? "통과" : "실패", tests[i].name);
  }
  printf("\n%zu개 중 %zu개 통과, %d개 실패 (검사 %d개)\n", count, count - (size_t)failedTests, failedTests, g_checks);
  return failedTests == 0 ? 0 : 1;
}
