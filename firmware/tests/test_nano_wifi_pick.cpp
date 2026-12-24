// nano33iot_impact 의 순수 헤더 wifi_pick.h(두 Wi-Fi 고르기·서버 짝·SSID 출력 모양)를 노트북에서 시험한다. 실행: firmware/tests/run_tests.sh
// 보드·WiFiNINA 없이 함수만 부른다 — 실제 스캔·연결은 아니다.
#include <stdio.h>
#include <string.h>

#include "wifi_pick.h"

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

static const char ROUTER_HOST[] = "192.168.1.4";
static const char HOTSPOT_HOST[] = "172.20.10.5";
static const char CURLY_SSID[] = "Name" "\xE2\x80\x99" "s iPad";   // 아이패드 기본 이름처럼 굽은 따옴표
static const char STRAIGHT_SSID[] = "Name's iPad";
static const bool HAS_SECOND = true;
static const bool SINGLE = false;
static const int MANY_FAILURES = 300;   // uint8_t 가 넘치지 않는지 보려고 255 보다 많이

static bool sameText(const char *a, const char *b) {
  return strcmp(a, b) == 0;
}

static WifiTry failTimes(WifiTry start, int times, bool hasSecond, uint8_t switchAfter) {
  WifiTry t = start;
  for (int i = 0; i < times; i++) t = wifiAfterFailure(t, hasSecond, switchAfter);
  return t;
}

// ---- 처음 고르기 · 서버 짝 ----
static void test_picks_first_network_and_its_server_when_both_visible() {
  // Act
  const WifiTry t = wifiFirstTry(true, true, HAS_SECOND);
  // Assert
  CHECK(t.net == WIFI_NET_FIRST);
  CHECK(t.failsInRow == 0);
  CHECK(sameText(wifiServerHost(t.net, ROUTER_HOST, HOTSPOT_HOST), ROUTER_HOST));
}

static void test_picks_second_network_and_its_server_when_only_second_visible() {
  // Act
  const WifiTry t = wifiFirstTry(false, true, HAS_SECOND);
  // Assert
  CHECK(t.net == WIFI_NET_SECOND);
  CHECK(sameText(wifiServerHost(t.net, ROUTER_HOST, HOTSPOT_HOST), HOTSPOT_HOST));
}

static void test_starts_with_first_network_when_none_visible() {
  // Act
  const WifiTry t = wifiFirstTry(false, false, HAS_SECOND);
  // Assert
  CHECK(t.net == WIFI_NET_FIRST);
}

static void test_single_network_config_always_picks_first() {
  // Act: 2번 설정이 없으면 2번 이름이 보여도(빈 이름 == 숨긴 망) 1번
  const WifiTry onlySecondSeen = wifiFirstTry(false, true, SINGLE);
  const WifiTry noneSeen = wifiFirstTry(false, false, SINGLE);
  // Assert
  CHECK(onlySecondSeen.net == WIFI_NET_FIRST);
  CHECK(noneSeen.net == WIFI_NET_FIRST);
}

static void test_second_network_falls_back_to_first_server_when_second_host_empty() {
  // Act · Assert
  CHECK(sameText(wifiServerHost(WIFI_NET_SECOND, ROUTER_HOST, ""), ROUTER_HOST));
  CHECK(sameText(wifiServerHost(WIFI_NET_SECOND, ROUTER_HOST, NULL), ROUTER_HOST));
  CHECK(sameText(wifiServerHost(WIFI_NET_FIRST, ROUTER_HOST, HOTSPOT_HOST), ROUTER_HOST));
}

// ---- 실패 뒤 바꾸기 ----
static void test_switches_to_other_network_after_two_failed_attempts() {
  // Arrange
  const WifiTry onRouter = makeWifiTry(WIFI_NET_FIRST, 0);
  // Act
  const WifiTry afterOne = wifiAfterFailure(onRouter, HAS_SECOND, WIFI_SWITCH_AFTER_FAILS);
  const WifiTry afterTwo = wifiAfterFailure(afterOne, HAS_SECOND, WIFI_SWITCH_AFTER_FAILS);
  const WifiTry backAfterFour = failTimes(afterTwo, 2, HAS_SECOND, WIFI_SWITCH_AFTER_FAILS);
  // Assert
  CHECK(afterOne.net == WIFI_NET_FIRST);
  CHECK(afterOne.failsInRow == 1);
  CHECK(afterTwo.net == WIFI_NET_SECOND);
  CHECK(afterTwo.failsInRow == 0);
  CHECK(backAfterFour.net == WIFI_NET_FIRST);
  CHECK(sameText(wifiServerHost(afterTwo.net, ROUTER_HOST, HOTSPOT_HOST), HOTSPOT_HOST));
}

static void test_single_network_never_switches_and_count_does_not_overflow() {
  // Act
  const WifiTry t = failTimes(makeWifiTry(WIFI_NET_FIRST, 0), MANY_FAILURES, SINGLE, WIFI_SWITCH_AFTER_FAILS);
  // Assert
  CHECK(t.net == WIFI_NET_FIRST);
  CHECK(t.failsInRow == UINT8_MAX);
}

static void test_alternates_every_try_only_while_nothing_seen_and_never_connected() {
  // Act
  const uint8_t noneSeenNeverConnected = wifiSwitchAfter(false, false);
  const WifiTry next = wifiAfterFailure(makeWifiTry(WIFI_NET_FIRST, 0), HAS_SECOND, noneSeenNeverConnected);
  // Assert
  CHECK(noneSeenNeverConnected == WIFI_SWITCH_EVERY_TRY);
  CHECK(next.net == WIFI_NET_SECOND);
  CHECK(wifiSwitchAfter(true, false) == WIFI_SWITCH_AFTER_FAILS);
  CHECK(wifiSwitchAfter(false, true) == WIFI_SWITCH_AFTER_FAILS);
  CHECK(wifiSwitchAfter(true, true) == WIFI_SWITCH_AFTER_FAILS);
}

static void test_after_failure_returns_new_value_and_keeps_input() {
  // Arrange
  const WifiTry before = makeWifiTry(WIFI_NET_SECOND, 1);
  // Act
  const WifiTry after = wifiAfterFailure(before, HAS_SECOND, WIFI_SWITCH_AFTER_FAILS);
  // Assert
  CHECK(before.net == WIFI_NET_SECOND);
  CHECK(before.failsInRow == 1);
  CHECK(after.net == WIFI_NET_FIRST);
}

static void test_mark_seen_returns_new_value() {
  // Arrange
  const WifiSeen none = {false, false};
  // Act
  const WifiSeen second = wifiMarkSeen(none, WIFI_NET_SECOND);
  const WifiSeen both = wifiMarkSeen(second, WIFI_NET_FIRST);
  // Assert
  CHECK(!none.first && !none.second);
  CHECK(!wifiWasSeen(second, WIFI_NET_FIRST) && wifiWasSeen(second, WIFI_NET_SECOND));
  CHECK(wifiWasSeen(both, WIFI_NET_FIRST) && wifiWasSeen(both, WIFI_NET_SECOND));
}

// ---- SSID 비교 ----
static void test_utf8_ssid_is_compared_byte_exactly() {
  // Arrange
  const char sameBytes[] = {'N', 'a', 'm', 'e', '\xE2', '\x80', '\x99', 's', ' ', 'i', 'P', 'a', 'd', '\0'};
  // Act · Assert
  CHECK(wifiSsidSame(CURLY_SSID, sameBytes));
  CHECK(!wifiSsidSame(CURLY_SSID, STRAIGHT_SSID));      // ’ 와 ' 는 다른 이름
  CHECK(!wifiSsidSame(CURLY_SSID, "name\xE2\x80\x99s iPad"));   // 대소문자도 고치지 않음
  CHECK(!wifiSsidSame(CURLY_SSID, "Name\xE2\x80\x99s iPad "));  // 끝 빈칸도
  CHECK(!wifiSsidSame(CURLY_SSID, NULL));
  CHECK(!wifiSsidSame(NULL, NULL));
}

static void test_empty_or_missing_text_is_not_set() {
  // Act · Assert
  CHECK(!wifiTextSet(NULL));
  CHECK(!wifiTextSet(""));
  CHECK(wifiTextSet("a"));
}

// ---- SSID 출력 모양 ----
static void test_escape_shows_curly_apostrophe_as_hex_bytes() {
  // Arrange
  char out[SSID_ESCAPED_SIZE];
  // Act
  wifiEscapeSsid(CURLY_SSID, out, sizeof(out));
  // Assert
  CHECK(sameText(out, "Name\\xE2\\x80\\x99s iPad"));
}

static void test_escape_keeps_straight_apostrophe_and_korean_as_hex() {
  // Arrange
  char straight[SSID_ESCAPED_SIZE];
  char korean[SSID_ESCAPED_SIZE];
  // Act
  wifiEscapeSsid(STRAIGHT_SSID, straight, sizeof(straight));
  wifiEscapeSsid("\xED\x8C\x80 3", korean, sizeof(korean));   // "팀 3"
  // Assert
  CHECK(sameText(straight, "Name's iPad"));
  CHECK(sameText(korean, "\\xED\\x8C\\x80 3"));
}

static void test_escape_splits_literal_when_hex_digit_follows_escape() {
  // Arrange
  char out[SSID_ESCAPED_SIZE];
  // Act: ’ 뒤에 a(16진수 글자)
  wifiEscapeSsid("\xE2\x80\x99" "abc", out, sizeof(out));
  // Assert
  CHECK(sameText(out, "\\xE2\\x80\\x99\" \"abc"));
}

static void test_escape_quotes_backslash_and_control_bytes() {
  // Arrange
  char out[SSID_ESCAPED_SIZE];
  // Act
  wifiEscapeSsid("a\"b\\c\t", out, sizeof(out));
  // Assert
  CHECK(sameText(out, "a\\\"b\\\\c\\x09"));
}

static void test_escape_never_overflows_and_does_not_cut_an_escape_in_half() {
  // Arrange
  char out[8];
  memset(out, '#', sizeof(out));
  const size_t smallSize = 6;
  // Act
  wifiEscapeSsid(CURLY_SSID, out, smallSize);
  // Assert: "Name" 다음 \xE2 는 4글자라 6칸(끝 0 포함)에 들어가지 않으니 거기서 멈춘다
  CHECK(sameText(out, "Name"));
  CHECK(out[smallSize] == '#');
  CHECK(out[smallSize + 1] == '#');
}

static void test_escape_stops_when_next_escape_plus_end_zero_would_pass_buffer_end() {
  // Arrange: "Name"(4) + \xE2(4) = 8글자라 끝 0 까지 9칸이 필요하다 — 8칸 버퍼에는 "Name" 까지만
  char out[8];
  // Act (8칸을 넘겨 쓰면 AddressSanitizer 가 멈춘다)
  wifiEscapeSsid(CURLY_SSID, out, sizeof(out));
  // Assert
  CHECK(sameText(out, "Name"));
}

static void test_escape_fills_buffer_exactly_when_it_fits() {
  // Arrange: "Name" + \xE2 + 끝 0 = 9칸
  char out[9];
  // Act
  wifiEscapeSsid("Name" "\xE2", out, sizeof(out));
  // Assert
  CHECK(sameText(out, "Name\\xE2"));
}

static void test_escape_handles_zero_size_and_null_input() {
  // Arrange
  char out[4] = {'#', '#', '#', '#'};
  // Act
  wifiEscapeSsid(CURLY_SSID, out, 0);
  const bool untouched = out[0] == '#';
  wifiEscapeSsid(NULL, out, sizeof(out));
  // Assert
  CHECK(untouched);
  CHECK(out[0] == '\0');
}

static void test_escape_worst_case_fits_and_input_is_capped_at_32_bytes() {
  // Arrange: \xFF 와 a 를 번갈아 32바이트 (매 쌍이 \xFF + " "a = 8글자) + 넘치는 8바이트
  char ssid[SSID_MAX_BYTES + 9];
  for (size_t i = 0; i < SSID_MAX_BYTES + 8; i++) ssid[i] = (i % 2 == 0) ? '\xFF' : 'a';
  ssid[SSID_MAX_BYTES + 8] = '\0';
  char out[SSID_ESCAPED_SIZE];
  // Act
  wifiEscapeSsid(ssid, out, sizeof(out));
  // Assert
  CHECK(strlen(out) == SSID_ESCAPED_SIZE - 1);
  CHECK(strncmp(out, "\\xFF\" \"a\\xFF", 12) == 0);
}

// ---- 스캔 결과 남기기 ----
static void test_copy_ssid_keeps_utf8_bytes_and_caps_at_32_bytes() {
  // Arrange: WiFiNINA 의 이름 칸은 32바이트라 32바이트 이름 뒤에 끝 0 이 없을 수 있다 — 33바이트째부터는 다른 망 이름
  char unterminated[SSID_MAX_BYTES + 8];
  memset(unterminated, 'x', sizeof(unterminated));
  unterminated[sizeof(unterminated) - 1] = '\0';
  char saved[SSID_MAX_BYTES + 1];
  char tiny[5];
  // Act
  wifiCopySsid(unterminated, saved, sizeof(saved));
  const bool cappedAt32 = strlen(saved) == SSID_MAX_BYTES;
  wifiCopySsid(CURLY_SSID, saved, sizeof(saved));
  const bool curlyKept = wifiSsidSame(saved, CURLY_SSID);
  wifiCopySsid(CURLY_SSID, tiny, sizeof(tiny));
  // Assert
  CHECK(cappedAt32);
  CHECK(curlyKept);
  CHECK(sameText(tiny, "Name"));
  wifiCopySsid(NULL, saved, sizeof(saved));
  CHECK(saved[0] == '\0');
}

// ---- 서버에 닿는지 (두 망일 때 서버 때문에 다른 망으로 바꾸기, 2026-12-08) ----
static const unsigned long JOIN_MS = 5000;           // 망에 붙은 시각
static const unsigned long PROBE_EVERY_MS = 60000;   // PROBE_INTERVAL_MS 기본
static const unsigned long DWELL_MS = 60000;         // NET_MIN_DWELL_MS 기본
static const uint8_t FAIL_SWITCH = 3;                // SERVER_FAIL_SWITCH 기본
static const unsigned long TRY_GAP_MS = 3000;        // 시험에서 요청 사이 간격
static const unsigned long LONG_UPTIME_MS = 300000;  // 5분 붙어 있은 뒤
static const int HTTP_CONNECT_FAILED = -1;           // 스케치의 연결 못 함 (ESP HTTPC_ERROR_CONNECTION_REFUSED 도 -1)
static const int HTTP_READ_TIMEOUT = -11;            // ESP HTTPC_ERROR_READ_TIMEOUT
static const int NO_STATUS_LINE = 0;                 // 연결은 됐는데 상태 줄이 안 옴 (Nano 의 시간 초과)

// atMs 부터 TRY_GAP_MS 간격으로 times 번 못 닿음
static ServerWatch failTriesFrom(ServerWatch start, int times, unsigned long atMs) {
  ServerWatch w = start;
  for (int i = 0; i < times; i++) w = serverWatchAfterTry(w, false, atMs + (unsigned long)i * TRY_GAP_MS);
  return w;
}

static void test_http_status_counts_as_reached_but_connect_failure_and_no_answer_do_not() {
  // Act · Assert: 상태 줄을 받았으면 4xx·5xx 라도 서버는 그 망에 있다
  CHECK(serverReached(200));
  CHECK(serverReached(204));
  CHECK(serverReached(301));
  CHECK(serverReached(404));
  CHECK(serverReached(500));
  CHECK(serverReached(503));
  CHECK(serverReached(599));
  CHECK(!serverReached(HTTP_CONNECT_FAILED));
  CHECK(!serverReached(HTTP_READ_TIMEOUT));
  CHECK(!serverReached(NO_STATUS_LINE));
  CHECK(!serverReached(99));    // 상태 줄이 깨졌으면 닿았다고 보지 않는다
  CHECK(!serverReached(600));
}

static void test_fresh_watch_probes_right_away_then_waits_interval_after_each_try() {
  // Arrange: 막 붙은 망 — 그 망에서는 아직 서버에 요청한 적이 없다
  const ServerWatch joined = serverWatchFor(JOIN_MS);
  // Act
  const ServerWatch afterTry = serverWatchAfterTry(joined, true, JOIN_MS + TRY_GAP_MS);
  // Assert
  CHECK(serverProbeDue(joined, JOIN_MS, PROBE_EVERY_MS));
  CHECK(!serverProbeDue(afterTry, JOIN_MS + TRY_GAP_MS + PROBE_EVERY_MS - 1, PROBE_EVERY_MS));
  CHECK(serverProbeDue(afterTry, JOIN_MS + TRY_GAP_MS + PROBE_EVERY_MS, PROBE_EVERY_MS));
}

static void test_failures_count_in_row_and_any_reply_resets_without_changing_input() {
  // Arrange
  const ServerWatch twoFails = failTriesFrom(serverWatchFor(JOIN_MS), 2, JOIN_MS);
  // Act
  const ServerWatch answered = serverWatchAfterTry(twoFails, true, JOIN_MS + DWELL_MS);
  // Assert
  CHECK(twoFails.failsInRow == 2);
  CHECK(answered.failsInRow == 0);
  CHECK(answered.sinceMs == JOIN_MS);               // 머문 시간은 서버 답과 상관없이 붙은 때부터
  CHECK(answered.lastTryMs == JOIN_MS + DWELL_MS);
  CHECK(twoFails.lastTryMs == JOIN_MS + TRY_GAP_MS);   // 입력은 그대로
}

static void test_switch_needs_enough_failures_and_dwell_on_the_network() {
  // Arrange: 붙자마자 3번 연속 못 닿음 (못 보낸 충격을 3초마다 다시 보낼 때처럼)
  const ServerWatch threeFails = failTriesFrom(serverWatchFor(JOIN_MS), FAIL_SWITCH, JOIN_MS);
  const ServerWatch twoFails = failTriesFrom(serverWatchFor(JOIN_MS), FAIL_SWITCH - 1, JOIN_MS);
  // Act · Assert
  CHECK(!serverSwitchDue(threeFails, HAS_SECOND, JOIN_MS + DWELL_MS - 1, FAIL_SWITCH, DWELL_MS));   // 머문 시간 모자람
  CHECK(serverSwitchDue(threeFails, HAS_SECOND, JOIN_MS + DWELL_MS, FAIL_SWITCH, DWELL_MS));
  CHECK(!serverSwitchDue(twoFails, HAS_SECOND, JOIN_MS + 10 * DWELL_MS, FAIL_SWITCH, DWELL_MS));    // 실패 모자람
  CHECK(!serverSwitchDue(serverWatchFor(JOIN_MS), HAS_SECOND, JOIN_MS + 10 * DWELL_MS, FAIL_SWITCH, DWELL_MS));
}

static void test_first_fail_time_is_set_when_streak_starts_and_kept_while_failing() {
  // Arrange
  const ServerWatch joined = serverWatchFor(JOIN_MS);
  // Act
  const ServerWatch f1 = serverWatchAfterTry(joined, false, JOIN_MS + TRY_GAP_MS);
  const ServerWatch f2 = serverWatchAfterTry(f1, false, JOIN_MS + 2 * TRY_GAP_MS);
  const ServerWatch answered = serverWatchAfterTry(f2, true, JOIN_MS + 3 * TRY_GAP_MS);
  const ServerWatch again = serverWatchAfterTry(answered, false, JOIN_MS + 4 * TRY_GAP_MS);
  // Assert: 0 → 1 일 때 적고, 실패가 이어지면 그대로, 답이 오면 새 연속 실패는 그 뒤 첫 실패부터
  CHECK(f1.firstFailMs == JOIN_MS + TRY_GAP_MS);
  CHECK(f2.firstFailMs == JOIN_MS + TRY_GAP_MS && f2.failsInRow == 2);
  CHECK(again.failsInRow == 1 && again.firstFailMs == JOIN_MS + 4 * TRY_GAP_MS);
  CHECK(!serverFailingFor(answered, JOIN_MS + 100 * DWELL_MS, DWELL_MS));   // 못 닿은 것이 없으면 아무리 지나도 아니다
  CHECK(f1.failsInRow == 1 && f1.lastTryMs == JOIN_MS + TRY_GAP_MS);         // 입력은 그대로
}

static void test_short_server_restart_after_long_uptime_does_not_switch() {
  // Arrange: 5분 붙어 있던 망에서 노트북 서버를 다시 켠다 — 그사이 친 충격을 3초마다 다시 보내 6초 만에 3번 못 닿음
  const unsigned long restartAt = JOIN_MS + LONG_UPTIME_MS;
  // Act
  const ServerWatch refused = failTriesFrom(serverWatchFor(JOIN_MS), FAIL_SWITCH, restartAt);
  const unsigned long thirdFailAt = restartAt + (FAIL_SWITCH - 1) * TRY_GAP_MS;
  const ServerWatch back = serverWatchAfterTry(refused, true, thirdFailAt + TRY_GAP_MS);
  // Assert: 붙은 지 5분이 지났어도 연속 실패가 DWELL_MS 동안 이어져야 바꾼다 — 그 전에 서버가 답하면 0 으로
  CHECK(refused.failsInRow == FAIL_SWITCH && refused.firstFailMs == restartAt);
  CHECK(!serverSwitchDue(refused, HAS_SECOND, thirdFailAt, FAIL_SWITCH, DWELL_MS));
  CHECK(!serverSwitchDue(refused, HAS_SECOND, restartAt + DWELL_MS - 1, FAIL_SWITCH, DWELL_MS));
  CHECK(serverSwitchDue(refused, HAS_SECOND, restartAt + DWELL_MS, FAIL_SWITCH, DWELL_MS));   // 정말 1분 내내 못 닿으면
  CHECK(!serverSwitchDue(back, HAS_SECOND, restartAt + 10 * DWELL_MS, FAIL_SWITCH, DWELL_MS));
}

static void test_twenty_and_fifty_second_outages_do_not_switch_but_a_full_minute_does() {
  // Arrange: 오래 붙어 있던 망에서 서버가 20초 · 50초 동안 멈춘다 — 그동안 3초마다 못 닿는다
  const unsigned long outageAt = JOIN_MS + LONG_UPTIME_MS;
  const int triesIn20s = (int)(20000 / TRY_GAP_MS);
  const int triesIn50s = (int)(50000 / TRY_GAP_MS);
  const int triesIn61s = (int)(61000 / TRY_GAP_MS) + 1;
  // Act
  const ServerWatch after20 = failTriesFrom(serverWatchFor(JOIN_MS), triesIn20s, outageAt);
  const ServerWatch after50 = failTriesFrom(serverWatchFor(JOIN_MS), triesIn50s, outageAt);
  const ServerWatch after61 = failTriesFrom(serverWatchFor(JOIN_MS), triesIn61s, outageAt);
  const unsigned long last50 = outageAt + (unsigned long)(triesIn50s - 1) * TRY_GAP_MS;
  const unsigned long last61 = outageAt + (unsigned long)(triesIn61s - 1) * TRY_GAP_MS;
  // Assert: 실패가 많아도 처음 못 닿은 지 1분이 안 됐으면 안 바꾼다
  CHECK(!serverSwitchDue(after20, HAS_SECOND, outageAt + 20000, FAIL_SWITCH, DWELL_MS));
  CHECK(!serverSwitchDue(after50, HAS_SECOND, last50, FAIL_SWITCH, DWELL_MS));
  CHECK(serverSwitchDue(after61, HAS_SECOND, last61, FAIL_SWITCH, DWELL_MS));
}

static void test_failure_window_survives_millis_wrap() {
  // Arrange: 오래 붙어 있었고, 연속 실패가 millis() 가 넘치기 1초 전에 시작됐다
  const unsigned long nearWrap = (unsigned long)-1 - 1000;
  const ServerWatch threeFails = failTriesFrom(serverWatchFor(nearWrap - LONG_UPTIME_MS), FAIL_SWITCH, nearWrap);
  // Act · Assert
  CHECK(!serverSwitchDue(threeFails, HAS_SECOND, nearWrap + DWELL_MS - 1, FAIL_SWITCH, DWELL_MS));
  CHECK(serverSwitchDue(threeFails, HAS_SECOND, nearWrap + DWELL_MS, FAIL_SWITCH, DWELL_MS));
}

static void test_single_network_never_switches_for_server_and_count_does_not_overflow() {
  // Arrange
  const ServerWatch many = failTriesFrom(serverWatchFor(JOIN_MS), MANY_FAILURES, JOIN_MS);
  // Act · Assert
  CHECK(many.failsInRow == UINT8_MAX);
  CHECK(!serverSwitchDue(many, SINGLE, JOIN_MS + 100 * DWELL_MS, FAIL_SWITCH, DWELL_MS));
  CHECK(serverSwitchDue(many, HAS_SECOND, JOIN_MS + 100 * DWELL_MS, FAIL_SWITCH, DWELL_MS));
}

static void test_fail_switch_zero_turns_server_switching_off() {
  // Arrange
  const ServerWatch many = failTriesFrom(serverWatchFor(JOIN_MS), MANY_FAILURES, JOIN_MS);
  // Act · Assert: 0 이면 실패 0번이어도 바꾸는 것이 아니라 아예 안 바꾼다
  CHECK(!serverSwitchDue(many, HAS_SECOND, JOIN_MS + 100 * DWELL_MS, 0, DWELL_MS));
  CHECK(!serverSwitchDue(serverWatchFor(JOIN_MS), HAS_SECOND, JOIN_MS + 100 * DWELL_MS, 0, DWELL_MS));
}

static void test_watch_timing_survives_millis_wrap() {
  // Arrange: 붙은 직후 millis() 가 넘친다 (SAMD 는 약 49.7일마다)
  const unsigned long nearWrap = (unsigned long)-1 - 1000;
  const ServerWatch threeFails = failTriesFrom(serverWatchFor(nearWrap), FAIL_SWITCH, nearWrap);
  const ServerWatch tried = serverWatchAfterTry(serverWatchFor(nearWrap), true, nearWrap);
  // Act · Assert
  CHECK(!serverSwitchDue(threeFails, HAS_SECOND, nearWrap + DWELL_MS - 1, FAIL_SWITCH, DWELL_MS));
  CHECK(serverSwitchDue(threeFails, HAS_SECOND, nearWrap + DWELL_MS, FAIL_SWITCH, DWELL_MS));
  CHECK(!serverProbeDue(tried, nearWrap + PROBE_EVERY_MS - 1, PROBE_EVERY_MS));
  CHECK(serverProbeDue(tried, nearWrap + PROBE_EVERY_MS, PROBE_EVERY_MS));
}

static void test_other_net_flips_between_first_and_second() {
  // Act · Assert
  CHECK(wifiOtherNet(WIFI_NET_FIRST) == WIFI_NET_SECOND);
  CHECK(wifiOtherNet(WIFI_NET_SECOND) == WIFI_NET_FIRST);
}

typedef void (*TestFn)();
struct TestCase {
  const char *name;
  TestFn fn;
};
#define TEST(fn) {#fn, fn}

int main() {
  const TestCase tests[] = {
      TEST(test_picks_first_network_and_its_server_when_both_visible),
      TEST(test_picks_second_network_and_its_server_when_only_second_visible),
      TEST(test_starts_with_first_network_when_none_visible),
      TEST(test_single_network_config_always_picks_first),
      TEST(test_second_network_falls_back_to_first_server_when_second_host_empty),
      TEST(test_switches_to_other_network_after_two_failed_attempts),
      TEST(test_single_network_never_switches_and_count_does_not_overflow),
      TEST(test_alternates_every_try_only_while_nothing_seen_and_never_connected),
      TEST(test_after_failure_returns_new_value_and_keeps_input),
      TEST(test_mark_seen_returns_new_value),
      TEST(test_utf8_ssid_is_compared_byte_exactly),
      TEST(test_empty_or_missing_text_is_not_set),
      TEST(test_escape_shows_curly_apostrophe_as_hex_bytes),
      TEST(test_escape_keeps_straight_apostrophe_and_korean_as_hex),
      TEST(test_escape_splits_literal_when_hex_digit_follows_escape),
      TEST(test_escape_quotes_backslash_and_control_bytes),
      TEST(test_escape_never_overflows_and_does_not_cut_an_escape_in_half),
      TEST(test_escape_stops_when_next_escape_plus_end_zero_would_pass_buffer_end),
      TEST(test_escape_fills_buffer_exactly_when_it_fits),
      TEST(test_escape_handles_zero_size_and_null_input),
      TEST(test_escape_worst_case_fits_and_input_is_capped_at_32_bytes),
      TEST(test_copy_ssid_keeps_utf8_bytes_and_caps_at_32_bytes),
      TEST(test_http_status_counts_as_reached_but_connect_failure_and_no_answer_do_not),
      TEST(test_fresh_watch_probes_right_away_then_waits_interval_after_each_try),
      TEST(test_failures_count_in_row_and_any_reply_resets_without_changing_input),
      TEST(test_switch_needs_enough_failures_and_dwell_on_the_network),
      TEST(test_first_fail_time_is_set_when_streak_starts_and_kept_while_failing),
      TEST(test_short_server_restart_after_long_uptime_does_not_switch),
      TEST(test_twenty_and_fifty_second_outages_do_not_switch_but_a_full_minute_does),
      TEST(test_failure_window_survives_millis_wrap),
      TEST(test_single_network_never_switches_for_server_and_count_does_not_overflow),
      TEST(test_fail_switch_zero_turns_server_switching_off),
      TEST(test_watch_timing_survives_millis_wrap),
      TEST(test_other_net_flips_between_first_and_second),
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
