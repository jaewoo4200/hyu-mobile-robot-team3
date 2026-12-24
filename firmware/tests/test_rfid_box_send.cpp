// esp32_rfid_box 스케치를 가짜 보드(tests/fake_board)에서 시험한다 — 태그 보고와 두 Wi-Fi 규칙. 실행: firmware/tests/run_tests.sh
// run_tests.sh 가 스케치를 임시 폴더에 .cpp 로 복사하고 config.example.h 를 config.h 로 둔다 — 저장소의 config.h(비밀값)는 읽지 않는다.
// 받침 위 태그는 fake::board().tagUid 로 정한다(fake_board/MFRC522.h).
// (2026-12-15) 같은 시험을 -DESP8266 으로 한 번 더 컴파일한다(실행 파일 끝 _d1) — 스케치의 ESP8266(D1 R1) 쪽 코드를 돈다.
//   그때 가짜 SPI·HTTPClient 는 ESP8266 코어처럼 핀 없는 SPI.begin() 과 begin(client, url) 만 받는다.
// ESP32 쪽은 -DARDUINO_ARCH_ESP32 로 컴파일한다 — 가짜 HTTPClient 의 연결 한도가 진짜 ESP32 처럼 setTimeout 과 따로 기본 5초가 된다.
#if !defined(ESP8266) && !defined(ARDUINO_ARCH_ESP32)
#error "ESP32 쪽 시험은 -DARDUINO_ARCH_ESP32 로 컴파일한다 (run_tests.sh 의 esp32 선택)"
#endif
#include "esp32_rfid_box.cpp"

#include "sketch_test.h"

const char RFID_PATH[] = "/api/device/rfid";
const unsigned long TAG_RUN_MS = 3000;
const uint8_t TOY_TAG_BYTES[] = {0x04, 0xAB, 0x12, 0xCD};
const char TOY_TAG_PRESENT_BODY[] = "\"reader_id\":\"" BOX_ID "\",\"tag_uid\":\"04AB12CD\",\"present\":true";
const char TOY_TAG_ABSENT_BODY[] = "\"tag_uid\":\"04AB12CD\",\"present\":false";

// 보드별 기본 RC522 핀 (config.example.h 는 핀을 바꾸지 않는다) — 스케치 머리말 · README 3.2 의 배선과 같아야 한다
#if defined(ESP8266)
const int EXPECTED_SS_PIN = 15;    // D1 R1 글자 D10
const int EXPECTED_RST_PIN = 4;    // D1 R1 글자 D4 또는 D14
const int EXPECTED_SPI_PINS[fake::SPI_PIN_COUNT] = {fake::NO_PIN, fake::NO_PIN, fake::NO_PIN, fake::NO_PIN};   // SPI.begin()
const char EXPECTED_PIN_LINE[] = "RC522 SS=GPIO15 RST=GPIO4 · SPI SCK=GPIO14 MISO=GPIO12 MOSI=GPIO13 (ESP8266)\n";
#else
const int EXPECTED_SS_PIN = 5;
const int EXPECTED_RST_PIN = 27;
const int EXPECTED_SPI_PINS[fake::SPI_PIN_COUNT] = {18, 19, 23, 5};   // VSPI SCK · MISO · MOSI · SS
const char EXPECTED_PIN_LINE[] = "RC522 SS=GPIO5 RST=GPIO27 · SPI SCK=GPIO18 MISO=GPIO19 MOSI=GPIO23 (ESP32)\n";
#endif

static bool g_tagOnBox = false;

// wifi_cases.h 가 쓰는 스케치별 손잡이: 빈 받침으로 부팅 · 태그를 올리거나 내려 곧 POST 가 나가게
static void wifiTestBoot() {
  bootSketch();
}

static void makeTraffic() {
  g_tagOnBox = !g_tagOnBox;
  fake::board().tagUid = g_tagOnBox ? std::vector<uint8_t>(TOY_TAG_BYTES, TOY_TAG_BYTES + sizeof(TOY_TAG_BYTES))
                                    : std::vector<uint8_t>();
}

// 마지막 makeTraffic 이 만든 태그 상태(올림 present:true · 내림 present:false)를 server 가 2xx 로 받은 첫 시각 (없으면 NOT_FOUND)
static long trafficAcceptedAt(const char *server, unsigned long fromMs) {
  return firstAcceptedAt(server, RFID_PATH, g_tagOnBox ? TOY_TAG_PRESENT_BODY : TOY_TAG_ABSENT_BODY, fromMs);
}

#include "wifi_cases.h"

static void test_tag_put_on_box_is_reported_present_with_box_id() {
  // Arrange
  bootSketch();
  const unsigned long putAt = fake::board().nowMs;
  // Act
  makeTraffic();
  runUntil(putAt + TAG_RUN_MS, std::vector<Step>());
  // Assert: 3번 연속 읽힌 뒤 (200ms 간격) present:true
  const long sentAt = firstSentAt(RFID_PATH, TOY_TAG_PRESENT_BODY, putAt);
  CHECK(sentAt != NOT_FOUND);
  CHECK(sentAt - (long)putAt >= (PRESENT_CONFIRM_COUNT - 1) * POLL_INTERVAL_MS);
}

static void test_tag_lifted_off_box_is_reported_absent_after_timeout() {
  // Arrange
  bootSketch();
  makeTraffic();
  runUntil(fake::board().nowMs + TAG_RUN_MS, std::vector<Step>());
  const unsigned long liftedAt = fake::board().nowMs;
  // Act
  makeTraffic();
  runUntil(liftedAt + TAG_RUN_MS, std::vector<Step>());
  // Assert
  const long sentAt = firstSentAt(RFID_PATH, TOY_TAG_ABSENT_BODY, liftedAt);
  CHECK(sentAt != NOT_FOUND);
  CHECK(sentAt - (long)liftedAt >= ABSENT_TIMEOUT_MS - POLL_INTERVAL_MS);
}

static void test_rc522_uses_board_default_pins_and_prints_them() {
  // Act
  bootSketch();
  // Assert: ESP32 는 VSPI 핀을 넘기고, ESP8266 은 핀 없이 하드웨어 SPI 를 켠다. 부팅 줄로 배선을 확인할 수 있다.
  const fake::Board &b = fake::board();
  CHECK(b.rc522SsPin == EXPECTED_SS_PIN);
  CHECK(b.rc522RstPin == EXPECTED_RST_PIN);
  CHECK(b.spiBeginCount == 1);
  for (int i = 0; i < fake::SPI_PIN_COUNT; i++) CHECK(b.spiPins[i] == EXPECTED_SPI_PINS[i]);
  CHECK(serialHas(EXPECTED_PIN_LINE));
}

static void test_tag_post_to_unreachable_server_blocks_only_http_timeout() {
  // Arrange: 붙은 망에서 서버에 연결부터 안 된다
  fake::cutServerOn(WIFI_SSID);
  bootSketch();
  // Act
  makeTraffic();
  runUntil(fake::board().nowMs + TAG_RUN_MS, std::vector<Step>());
  // Assert: 태그 보고는 연결 단계에서 HTTP_TIMEOUT_MS 만 막힌다 (코어 기본 5초가 아님).
  // ESP32 는 setConnectTimeout 을 빠뜨리면 5초, ESP8266 은 setConnectTimeout 이 없어 setTimeout 하나가 연결 한도도 정한다.
  size_t rfidAttempts = 0;
  for (const fake::CutAttempt &c : fake::espHttp().cutAttempts) {
    if (c.path != RFID_PATH) continue;
    rfidAttempts++;
    CHECK(c.blockedMs == HTTP_TIMEOUT_MS);
  }
  CHECK(rfidAttempts > 0);
}

#ifdef TWO_NETWORK_TEST
// ---- 확인 요청 · 망을 바꾼 뒤 밀린 태그 (2026-12-08, 2번 Wi-Fi 를 넣은 설정에서만) ----
// 받침의 태그가 그대로면 보낼 것이 없다 — 서버에 못 닿는 것을 확인 요청(GET /api/health)으로만 안다.
const unsigned long TAG_AT_MS = 30000;        // 붙은 뒤 이때 태그를 올린다
const unsigned long PROBE_SLACK_MS = 1000;

static void test_health_probe_runs_right_after_join_and_after_idle_interval() {
  // Arrange: 둘 다 보이고 서버에도 닿는다
  fake::showNetwork(WIFI_SSID);
  fake::showNetwork(WIFI2_SSID);
  bootSketch();
  const unsigned long joinedAt = fake::board().nowMs;
  std::vector<Step> steps;
  steps.push_back(Step{joinedAt + TAG_AT_MS, [] { makeTraffic(); }});
  // Act
  runUntil(joinedAt + TAG_AT_MS + PROBE_INTERVAL_MS + PROBE_INTERVAL_MS / 2, steps);
  // Assert: 붙은 직후 한 번, 그 뒤에는 마지막 요청(태그 보고)에서 PROBE_INTERVAL_MS 가 지나서 — 1분마다 고정이 아니다
  const std::vector<unsigned long> probes = sentTimes(HEALTH_PATH_SENT, "");
  const long tagAt = firstSentAt(RFID_PATH, TOY_TAG_PRESENT_BODY, 0);
  CHECK(probes.size() == 2);
  CHECK(tagAt != NOT_FOUND);
  if (probes.size() == 2 && tagAt != NOT_FOUND) {
    CHECK(probes[0] - joinedAt <= PROBE_SLACK_MS);
    CHECK(probes[1] >= (unsigned long)tagAt + PROBE_INTERVAL_MS);
    CHECK(probes[1] <= (unsigned long)tagAt + PROBE_INTERVAL_MS + PROBE_SLACK_MS);
  }
  CHECK(allPostsGoTo(SERVER_URL, 0));
  CHECK(serialHas("서버 확인 GET " SERVER_URL "/api/health -> 200 닿음 (Wi-Fi 1번)\n"));
  CHECK(!serialHas(UNREACHABLE_WORD));
}

static void test_failed_health_probes_count_and_switch_without_tag_traffic() {
  // Arrange: 팀 공유기에 붙었지만 서버는 핫스팟에 있고, 받침 위 태그는 그대로다
  fake::showNetwork(WIFI_SSID);
  fake::showNetwork(WIFI2_SSID);
  fake::cutServerOn(WIFI_SSID);
  bootSketch();
  const unsigned long joinedAt = fake::board().nowMs;
  // Act
  runUntil(joinedAt + 3 * PROBE_INTERVAL_MS, std::vector<Step>());
  // Assert: 확인 3번(붙은 직후 · 약 1분 · 약 2분, 각각 PROBE_TIMEOUT_MS 동안 막힘)이 못 닿아 약 2분 만에 2번으로
  const std::vector<fake::CutAttempt> &cut = fake::espHttp().cutAttempts;
  CHECK(cut.size() == SERVER_FAIL_SWITCH);
  for (size_t i = 0; i < cut.size(); i++) {
    CHECK(cut[i].path == HEALTH_PATH_SENT);
    CHECK(cut[i].blockedMs == PROBE_TIMEOUT_MS);
  }
  const long switchedAt = firstWifiCallAt("begin", WIFI2_SSID, 0);
  const unsigned long dueBy = joinedAt + 2 * PROBE_INTERVAL_MS + SERVER_FAIL_SWITCH * PROBE_TIMEOUT_MS;
  CHECK(switchedAt != NOT_FOUND);
  CHECK(switchedAt >= (long)(joinedAt + 2 * PROBE_INTERVAL_MS));
  CHECK(switchedAt <= (long)(dueBy + PROBE_SLACK_MS));
  CHECK(serialHas("서버 확인 GET " SERVER_URL "/api/health -> -1 못 닿음 (Wi-Fi 1번 · 서버 못 닿음 연속 1회)\n"));
  CHECK(serialHas("서버 확인 GET " SERVER_URL "/api/health -> -1 못 닿음 (Wi-Fi 1번 · 서버 못 닿음 연속 3회)\n"));
  // 2번에 붙은 직후 확인 요청이 핫스팟의 서버에 닿는다
  const long probe2At = firstAcceptedAt(SERVER2_URL, HEALTH_PATH_SENT, "", 0);
  CHECK(probe2At != NOT_FOUND && probe2At - switchedAt <= (long)PROBE_SLACK_MS);
  CHECK(serialHas("서버 확인 GET " SERVER2_URL "/api/health -> 200 닿음 (Wi-Fi 2번)\n"));
}

static void test_tag_queued_while_server_unreachable_reaches_hotspot_server_after_switch() {
  // Arrange: 서버에 못 닿는 팀 공유기에서 30초 뒤 태그를 올린다
  fake::showNetwork(WIFI_SSID);
  fake::showNetwork(WIFI2_SSID);
  fake::cutServerOn(WIFI_SSID);
  bootSketch();
  const unsigned long joinedAt = fake::board().nowMs;
  std::vector<Step> steps;
  steps.push_back(Step{joinedAt + TAG_AT_MS, [] { makeTraffic(); }});
  // Act
  runUntil(joinedAt + NET_MIN_DWELL_MS + HTTP_TIMEOUT_MS + 2 * RESEND_LIMIT_MS, steps);
  // Assert: 1번에서 먼저 보냈다가 못 닿았고, 큐에 남아 있다가 2번으로 바꾸자마자 핫스팟의 서버로 간다
  const long switchedAt = firstWifiCallAt("begin", WIFI2_SSID, 0);
  const long triedAt = firstSentAt(RFID_PATH, TOY_TAG_PRESENT_BODY, 0);
  const long resentAt = firstAcceptedAt(SERVER2_URL, RFID_PATH, TOY_TAG_PRESENT_BODY, 0);
  CHECK(switchedAt != NOT_FOUND);
  CHECK(triedAt != NOT_FOUND && triedAt < switchedAt);
  CHECK(resentAt != NOT_FOUND && resentAt >= switchedAt && resentAt - switchedAt <= (long)RESEND_LIMIT_MS);
  CHECK(firstAcceptedAt(SERVER_URL, RFID_PATH, "", 0) == NOT_FOUND);
}

#define RFID_SERVER_CASES                                                             \
  , TEST(test_health_probe_runs_right_after_join_and_after_idle_interval),           \
      TEST(test_failed_health_probes_count_and_switch_without_tag_traffic),          \
      TEST(test_tag_queued_while_server_unreachable_reaches_hotspot_server_after_switch)
#else
#define RFID_SERVER_CASES
#endif

#if defined(ESP8266)
// ---- D1 R1: Wi-Fi 설정을 플래시에 쓰지 않음 (2026-12-15) ----
#ifdef TWO_NETWORK_TEST
const unsigned long NET_SWITCH_RUN_MS = 120000;   // 1번이 꺼진 뒤 2번으로 begin 할 때까지 넉넉히 (wifi_cases.h 는 약 60초)
#endif

static void test_d1_never_saves_wifi_settings_to_flash() {
  // Arrange: (두 망 설정) 둘 다 보이게 부팅하고, 뒤에 1번이 꺼져 2번으로 바꾼다
#ifdef TWO_NETWORK_TEST
  fake::showNetwork(WIFI_SSID);
  fake::showNetwork(WIFI2_SSID);
#endif
  // Act
  bootSketch();
#ifdef TWO_NETWORK_TEST
  fake::hideNetwork(WIFI_SSID);
  runUntil(fake::board().nowMs + NET_SWITCH_RUN_MS, std::vector<Step>());
  CHECK(firstWifiCallAt("begin", WIFI2_SSID, 0) != NOT_FOUND);
#endif
  // Assert: 첫 begin 전에 WiFi.persistent(false) — 부팅과 망 바꾸기의 begin 이 플래시에 쓰지 않는다
  CHECK(firstWifiCallAt("begin", WIFI_SSID, 0) != NOT_FOUND);
  CHECK(!fake::board().wifiPersistent);
  CHECK(fake::board().persistentBegins == 0);
}

#define RFID_D1_CASES , TEST(test_d1_never_saves_wifi_settings_to_flash)
#else
#define RFID_D1_CASES
#endif

int main() {
  const TestCase tests[] = {
      TEST(test_tag_put_on_box_is_reported_present_with_box_id),
      TEST(test_tag_lifted_off_box_is_reported_absent_after_timeout),
      TEST(test_rc522_uses_board_default_pins_and_prints_them),
      TEST(test_tag_post_to_unreachable_server_blocks_only_http_timeout),
      WIFI_CASES RFID_SERVER_CASES RFID_D1_CASES,
  };
  return runAll(tests, sizeof(tests) / sizeof(tests[0]));
}
