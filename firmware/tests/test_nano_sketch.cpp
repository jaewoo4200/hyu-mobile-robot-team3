// nano33iot_impact 스케치 전체를 가짜 보드(tests/fake_board — WiFiNINA.h · 가속도계 Wire)에서 시험한다. 실행: firmware/tests/run_tests.sh
// run_tests.sh 가 스케치를 임시 폴더에 .cpp 로 복사하고 config.example.h 를 config.h 로 둔다 — 저장소의 config.h(비밀값)는 읽지 않는다.
// 같은 .cpp 를 1번만 설정한 사본과 2번까지 설정한 사본(tests/config_two_networks.h, -DTWO_NETWORK_TEST, 끝 _two)으로 두 번 돌린다.
// - 시리얼 모니터: fake::board().hostSerialOpen 이 false 면 찍은 글은 버려진다(Nano 33 IoT 의 USB CDC 처럼, 모니터를 열어도 리셋 없음).
// - 충격: fake::board().accelZ 를 잠깐 3g 로 올린다. 서버는 "http://<SERVER_HOST|SERVER2_HOST>:<SERVER_PORT>".
// - (2026-12-08) 서버에 못 닿는 망: fake::serverDownOn(ssid) — 그 망에 붙어 있으면 서버 TCP 연결이 실패한다(fake_board/WiFiNINA.h).
//   HTTP 4xx·5xx·답 없음은 setReply 로 정한다. 서버 재시작처럼 바로 거절하는 것은 fake::serverRefusesOn(ssid).
// 고르는 규칙 자체(wifi_pick.h)는 test_nano_wifi_pick.cpp 가 함수로 본다. 실제 보드·스캔·연결이 아니다.
#include "nano33iot_impact.cpp"

#include <string>
#include <vector>

#include "sketch_test.h"

const unsigned long SETTLE_MS = 20000;              // 부팅 뒤 모니터 없이 돌리는 시간
const unsigned long STATUS_SLACK_MS = 1000;         // 상태 줄 간격 + loop · 요청 여유
const unsigned long HIT_LENGTH_MS = 100;            // 충격(3g)이 이어지는 시간 (IMPACT_PEAK_MS 40ms 보다 길게)
const unsigned long HIT_SETTLE_MS = 2000;           // 충격 뒤 POST 가 나갈 때까지
const unsigned long SWITCH_RUN_MS = 150000;         // 2번 연속 실패 뒤 바꾸기까지 넉넉히 (시도 하나가 최대 10초 + 15초 간격)
const float HIT_G = 3.0f;
const char IMPACT_PATH[] = "/api/device/impact";
const char HEALTH_PATH[] = "/api/health";
const char HIT_BODY[] = "{\"g\":3.00}";
const char STATUS_PREFIX[] = "[상태] ";
const char REPRINT_NOTE[] = "(시리얼 모니터가 열려 부팅 때의 Wi-Fi 스캔 결과를 다시 찍음)";
const char SCAN_FAILED_LINE[] = "Wi-Fi 스캔 실패 — 1번부터 시도\n";
const char NOT_REACHED_WORD[] = "못 닿음";
const char PENDING_NOTE[] = "못 보낸 1건 있음";

#ifndef TWO_NETWORK_TEST
const unsigned long LONG_RUN_MS = 600000;           // 오래 돌려도 안 바뀌는지 볼 때 (10분)
const unsigned long QUIET_RUN_MS = 300000;          // 한 망 설정이 가만히 있을 때 요청을 안 보내는지 (5분)
#else
const unsigned long SWITCH_SLACK_MS = 5000;         // 바꿀 때가 된 뒤 실제로 바꾸기까지 (요청 하나가 막는 시간 + loop)
const unsigned long PROBE_SLACK_MS = 1000;          // 확인 요청이 PROBE_INTERVAL_MS 뒤 나가기까지 (앞 요청 시간 + loop)
const int HTTP_NO_ANSWER = -11;                     // 가짜 서버: 연결은 되는데 상태 줄을 보내지 않는다 (시간 초과)
const char PROBE_REQUEST_LINE[] = "GET /api/health HTTP/1.1\r\n";
// 붙자마자 한 번 + PROBE_INTERVAL_MS 마다 확인해서 SERVER_FAIL_SWITCH 번째 확인이 끝날 때 (가만히 있는 보드가 바꿀 때) + 여유
const unsigned long IDLE_SWITCH_BY_MS =
    (SERVER_FAIL_SWITCH - 1) * (PROBE_INTERVAL_MS + PROBE_TIMEOUT_MS) + PROBE_TIMEOUT_MS + SWITCH_SLACK_MS;
#endif

static std::string nanoServer(const char *host) {
  return std::string("http://") + host + ":" + std::to_string(SERVER_PORT);
}

static std::string listHeader(size_t count) {
  return "보이는 Wi-Fi " + std::to_string(count) + "개";
}

// at 부터 HIT_LENGTH_MS 동안 보드를 3g 로 흔든다
static std::vector<Step> hitAt(unsigned long at) {
  std::vector<Step> steps;
  steps.push_back(Step{at, [] { fake::board().accelZ = HIT_G; }});
  steps.push_back(Step{at + HIT_LENGTH_MS, [] { fake::board().accelZ = 1.0f; }});
  return steps;
}

// 지금 충격을 한 번 주고 POST 가 나갈 때까지 돌린다. 충격을 준 시각을 돌려준다.
static unsigned long hitNow() {
  const unsigned long at = fake::board().nowMs;
  runUntil(at + HIT_LENGTH_MS + HIT_SETTLE_MS, hitAt(at));
  // 서버에 못 닿는 POST 가 시간 끝을 넘겨 막으면 runUntil 이 "흔들림 끝" 걸음을 하지 못하고 나온다 — 그래도 한 번만 친 것으로
  fake::board().accelZ = 1.0f;
  return at;
}

static bool impactSentTo(const char *host, unsigned long fromMs) {
  for (const fake::Post &p : fake::board().posts) {
    if (p.sentMs >= fromMs && p.path == IMPACT_PATH && p.body == HIT_BODY) return p.server == nanoServer(host);
  }
  return false;
}

// 서버 연결이 있었고 모두 이 연결 시간 제한(setConnectionTimeout, 안 줬으면 0)으로 했는지
static bool connectTimeoutsAll(unsigned long ms) {
  if (fake::nina().connects.empty()) return false;
  for (const fake::NinaConnect &c : fake::nina().connects) {
    if (c.connTimeoutMs != ms) return false;
  }
  return true;
}

// 마지막 상태 줄 (5초마다 찍는 `[상태] …`)
static std::string lastStatusLine() {
  const std::string &log = fake::board().serialLog;
  const size_t at = log.rfind(STATUS_PREFIX);
  if (at == std::string::npos) return std::string();
  const size_t end = log.find('\n', at);
  return log.substr(at, end == std::string::npos ? std::string::npos : end - at);
}

#ifndef TWO_NETWORK_TEST
static bool anyProbeSent() {
  for (const std::string &head : fake::nina().requestHeads) {
    if (head.find(HEALTH_PATH) != std::string::npos) return true;
  }
  return false;
}
#else
// 그 망에 처음 begin 한 시각 (가짜 보드는 begin 하면 바로 붙는다)
static unsigned long joinedAt(const char *ssid) {
  const long at = firstWifiCallAt("begin", ssid, 0);
  CHECK(at != NOT_FOUND);
  return at == NOT_FOUND ? 0 : (unsigned long)at;
}

// `서버(192.168.1.4:8000)에 3번 못 닿음 → Wi-Fi 2번("…")으로 바꿈`
static std::string switchLine(const char *fromHost, int fails, int toNet, const std::string &printedSsid) {
  return "서버(" + std::string(fromHost) + ":" + std::to_string(SERVER_PORT) + ")에 " + std::to_string(fails) +
         "번 " + NOT_REACHED_WORD + " → Wi-Fi " + std::to_string(toNet) + "번(\"" + printedSsid + "\")으로 바꿈";
}

// 상태 줄의 서버와 못 닿은 횟수: `→ 서버 192.168.1.4:8000 · 서버에 연속 2번 못 닿음`
static std::string statusFailText(const char *host, int fails) {
  return "→ 서버 " + std::string(host) + ":" + std::to_string(SERVER_PORT) + " · 서버에 연속 " + std::to_string(fails) +
         "번 " + NOT_REACHED_WORD;
}

// 확인 요청(GET /api/health)이 있었고 모두 토큰 없이 갔는지
static bool probesSentWithoutToken() {
  size_t probes = 0;
  for (const std::string &head : fake::nina().requestHeads) {
    if (head.compare(0, strlen(PROBE_REQUEST_LINE), PROBE_REQUEST_LINE) != 0) continue;
    probes++;
    if (head.find("X-Device-Token") != std::string::npos) return false;
  }
  return probes > 0;
}

static std::vector<fake::WifiCall> beginCalls() {
  std::vector<fake::WifiCall> out;
  for (const fake::WifiCall &c : fake::board().wifiCalls) {
    if (c.what == "begin") out.push_back(c);
  }
  return out;
}

// 둘 다 보이지만 팀 공유기(1번)에는 서버가 없다. 1번에 붙자마자 쳐서, 못 보낸 충격을 다시 보내는 동안 계속 못 닿게 한다.
// 1번에 붙은 시각을 돌려준다.
static unsigned long joinRouterWithoutServerAndHit() {
  fake::showNetwork(WIFI_SSID);
  fake::showNetwork(WIFI2_SSID);
  fake::serverDownOn(WIFI_SSID);
  bootSketch();
  hitNow();
  return joinedAt(WIFI_SSID);
}
#endif

// ---------------------------------------------------------------------------
// 1번만 설정했든 2번까지 설정했든 같아야 하는 것
// ---------------------------------------------------------------------------
static void test_boot_wifi_list_is_reprinted_when_monitor_opens_after_boot() {
  // Arrange: 보드가 이미 켜져 있고 모니터는 아직 안 열었다. 1번(팀 공유기)은 안 보인다.
  fake::board().hostSerialOpen = false;
  fake::showNetwork(OTHER_SSID, OTHER_RSSI, OTHER_CHANNEL);
#ifdef TWO_NETWORK_TEST
  fake::showNetwork(WIFI2_SSID);
#endif
  bootSketch();
  runUntil(SETTLE_MS, std::vector<Step>());
  const bool nothingSeenYet = fake::board().serialLog.empty();
  // Act: 부팅하고 한참 뒤에 모니터를 연다 (보드는 리셋되지 않는다)
  fake::board().hostSerialOpen = true;
  runUntil(fake::board().nowMs + STATUS_EVERY_MS + STATUS_SLACK_MS, std::vector<Step>());
  // Assert: 다시 스캔하지 않고 부팅 때의 목록 · 2.4GHz 힌트 · 망과 서버 짝을 다시 찍는다
  CHECK(nothingSeenYet);
  CHECK(serialHas(REPRINT_NOTE));
  CHECK(serialHas(scanLine(OTHER_SSID, OTHER_RSSI, OTHER_CHANNEL) + "\n"));
  CHECK(serialHas(notSeenLine(1, WIFI_SSID)));
  CHECK(serialHas("Wi-Fi 1번(\"" + std::string(WIFI_SSID) + "\") → 서버 " + SERVER_HOST));
  CHECK(wifiCallCount("scan", NULL, 0, FOREVER) == 1);
#ifdef TWO_NETWORK_TEST
  CHECK(serialHas(listHeader(2)));
  CHECK(serialHas(scanLine(WIFI2_SSID_PRINTED, fake::DEFAULT_RSSI, fake::DEFAULT_CHANNEL) + " ← 2번\n"));
#else
  CHECK(serialHas(listHeader(1)));
#endif
}

static void test_boot_wifi_list_is_printed_once_when_monitor_is_open_from_boot() {
  // Arrange
  fake::showNetwork(WIFI_SSID);
  // Act
  bootSketch();
  runUntil(fake::board().nowMs + 6 * STATUS_EVERY_MS, std::vector<Step>());
  // Assert: 부팅 때 본 목록을 상태 줄마다 되풀이하지 않는다
  CHECK(serialCount(listHeader(1)) == 1);
  CHECK(!serialHas(REPRINT_NOTE));
}

static void test_reopened_monitor_gets_the_boot_wifi_list_again() {
  // Arrange: 모니터를 연 채 부팅하고, 닫았다가
  fake::showNetwork(WIFI_SSID);
  bootSketch();
  runUntil(fake::board().nowMs + 2 * STATUS_EVERY_MS, std::vector<Step>());
  fake::board().hostSerialOpen = false;
  runUntil(fake::board().nowMs + 2 * STATUS_EVERY_MS, std::vector<Step>());
  // Act: 다시 연다
  fake::board().hostSerialOpen = true;
  runUntil(fake::board().nowMs + STATUS_EVERY_MS + STATUS_SLACK_MS, std::vector<Step>());
  // Assert
  CHECK(serialCount(listHeader(1)) == 2);
  CHECK(serialCount(REPRINT_NOTE) == 1);
}

// ---- 오래 붙어 있던 중 서버가 잠깐 멈출 때 (2026-12-08 검토 반영: 짧은 재시작에 멀쩡한 망을 떠나지 않는다) ----
// 한 망 설정에서도 같은 시험을 돌려 두 망 설정이 한 망과 같은 때 충격을 보내는지 같은 기준으로 본다. 두 망 설정의 2번(핫스팟)은
// 설정만 있고 꺼져 있다 — 예전 코드는 여기서 2번으로 바꿔 안 보이는 핫스팟에 10초씩 막히는 begin 을 두 번 하느라 가속도계를
// 약 20초 읽지 못했고 충격도 약 30초 늦었다.
const unsigned long LONG_UPTIME_MS = 300000;        // 1번 망에 5분 붙어 있은 뒤
// 서버가 멈추고 5초 뒤 친다 — 두 망 설정은 멈춘 때쯤 확인 요청(1분마다)이 나가 최대 PROBE_TIMEOUT_MS 동안 가속도계를 못 읽으므로
// (README 의 「멈추는 시간」) 그 뒤에 친다. 3초마다 다시 보내므로 12초 재시작 안에도 3번 넘게 못 닿는다.
const unsigned long HIT_INTO_OUTAGE_MS = 5000;
const unsigned long RESTART_REFUSED_MS = 12000;     // 노트북 서버 재시작: 12초 동안 연결 거절
const unsigned long HANG_TIMEOUT_MS = 50000;        // 50초 동안 연결 시간 초과 (노트북 잠자기 등)
const unsigned long AFTER_OUTAGE_RUN_MS = 60000;    // 서버가 돌아온 뒤 지켜보는 시간
// 서버가 돌아온 뒤 못 보낸 충격이 닿기까지: 다시 보내기 간격 + 막 시작한 연결 하나가 막히는 시간(한 망은 NINA 기본) + 여유
const unsigned long OUTAGE_DELIVERY_LIMIT_MS = RETRY_INTERVAL_MS + fake::NINA_CONNECT_FAIL_DEFAULT_MS + STATUS_SLACK_MS;

enum OutageKind { OUTAGE_REFUSED, OUTAGE_TIMEOUT };

// 1번 망(서버 있음)에 LONG_UPTIME_MS 붙어 있다가 서버가 outageMs 동안 멈추고, 멈춘 지 5초 뒤 친다. 서버가 돌아온 시각을 돌려준다.
static unsigned long runServerOutageAfterLongUptime(OutageKind kind, unsigned long outageMs) {
  fake::showNetwork(WIFI_SSID);
  bootSketch();
  const unsigned long outageAt = fake::board().nowMs + LONG_UPTIME_MS;
  const unsigned long backAt = outageAt + outageMs;
  std::vector<Step> steps = hitAt(outageAt + HIT_INTO_OUTAGE_MS);
  steps.push_back(Step{outageAt, [kind] {
                         if (kind == OUTAGE_REFUSED) {
                           fake::serverRefusesOn(WIFI_SSID);
                         } else {
                           fake::serverDownOn(WIFI_SSID);
                         }
                       }});
  steps.push_back(Step{backAt, [] { fake::serverBackOn(WIFI_SSID); }});
  runUntil(backAt + AFTER_OUTAGE_RUN_MS, steps);
  return backAt;
}

// 멈춘 동안 친 충격이 서버가 돌아온 뒤 곧 SERVER_HOST 에 닿았고, 보드는 1번 망을 떠나지 않았는지
static void checkRodeOutOnNetwork1(unsigned long backAt, unsigned long outageMs) {
  const unsigned long outageAt = backAt - outageMs;
  const long deliveredAt = firstAcceptedAt(nanoServer(SERVER_HOST).c_str(), IMPACT_PATH, HIT_BODY, outageAt);
  CHECK(fake::ninaConnectFailsBetween(outageAt, backAt) >= (size_t)SERVER_FAIL_SWITCH);   // 3번 넘게 못 닿았는데도
  CHECK(deliveredAt != NOT_FOUND);
  CHECK(deliveredAt >= (long)backAt && deliveredAt - (long)backAt <= (long)OUTAGE_DELIVERY_LIMIT_MS);
  CHECK(sentTimes(IMPACT_PATH, HIT_BODY).size() == 1);
  CHECK(begunSsids() == std::vector<std::string>(1, WIFI_SSID));
  CHECK(wifiCallCount("disconnect", NULL, 0, FOREVER) == 0);
  CHECK(allPostsGoTo(nanoServer(SERVER_HOST).c_str(), 0));
}

static void test_twelve_second_refused_restart_after_long_uptime_keeps_network1() {
  // Arrange · Act: 5분 붙어 있던 중 노트북 서버를 다시 켠다 (12초 동안 연결 거절, 그사이 한 번 친다)
  const unsigned long backAt = runServerOutageAfterLongUptime(OUTAGE_REFUSED, RESTART_REFUSED_MS);
  // Assert: 3초마다 다시 보내 6초 만에 3번 못 닿지만 실패가 1분 이어지지 않았으므로 1번에 머물고, 한 망처럼 바로 닿는다
  checkRodeOutOnNetwork1(backAt, RESTART_REFUSED_MS);
}

static void test_fifty_second_timeout_outage_after_long_uptime_keeps_network1() {
  // Arrange · Act: 50초 동안 연결 시간 초과 (연결마다 HTTP_TIMEOUT_MS · NINA 기본만큼 막힘)
  const unsigned long backAt = runServerOutageAfterLongUptime(OUTAGE_TIMEOUT, HANG_TIMEOUT_MS);
  // Assert
  checkRodeOutOnNetwork1(backAt, HANG_TIMEOUT_MS);
}

static void test_scan_failure_prints_no_not_visible_hint_and_joins_network1() {
  // Arrange: 1번은 켜져 있는데 스캔만 실패한다 (WL_FAILURE)
  fake::showNetwork(WIFI_SSID);
  fake::board().scanFails = true;
  // Act
  bootSketch();
  const unsigned long hitAtMs = hitNow();
  // Assert: 스캔 실패를 "안 보임"으로 보지 않는다
  CHECK(serialHas(SCAN_FAILED_LINE));
  CHECK(!serialHas(NOT_SEEN_HINT));
  CHECK(begunSsids() == std::vector<std::string>(1, WIFI_SSID));
  CHECK(impactSentTo(SERVER_HOST, hitAtMs));
}

#ifndef TWO_NETWORK_TEST
// ---------------------------------------------------------------------------
// 1번만 설정 (config.example.h 그대로 = 2번 줄이 없는 예전 config.h)
// ---------------------------------------------------------------------------
static void test_single_network_impact_goes_to_server_host() {
  // Arrange
  fake::showNetwork(WIFI_SSID);
  bootSketch();
  // Act
  const unsigned long hitAtMs = hitNow();
  // Assert
  CHECK(impactSentTo(SERVER_HOST, hitAtMs));
  CHECK(serialHas(connectedLine(1, WIFI_SSID, (std::string(SERVER_HOST) + ":8000").c_str())));
}

static void test_single_network_keeps_retrying_network1_only() {
  // Arrange: 1번이 안 보인다 (begin 하나가 라이브러리 기본 50초를 다 기다린다 — 한 망이면 예전 그대로)
  fake::showNoNetworks();
  // Act
  bootSketch();
  runUntil(SWITCH_RUN_MS, std::vector<Step>());
  // Assert
  const std::vector<std::string> begun = begunSsids();
  CHECK(begun.size() >= 2);
  CHECK(begun == std::vector<std::string>(begun.size(), WIFI_SSID));
}

static void test_single_network_sends_nothing_while_idle() {
  // Arrange: 서버가 있는 1번
  fake::showNetwork(WIFI_SSID);
  bootSketch();
  // Act: 충격 없이 5분
  runUntil(QUIET_RUN_MS, std::vector<Step>());
  // Assert: 확인 요청(GET /api/health)은 두 망일 때만 — 예전처럼 아무 요청도 없다
  CHECK(fake::board().posts.empty());
  CHECK(fake::nina().connects.empty());
}

static void test_single_network_never_switches_when_server_unreachable() {
  // Arrange: 1번에 붙지만 서버(노트북)가 그 망에 없다
  fake::showNetwork(WIFI_SSID);
  fake::serverDownOn(WIFI_SSID);
  bootSketch();
  // Act: 한 번 쳐서 못 보낸 충격을 10분 동안 다시 보내게 한다
  hitNow();
  runUntil(LONG_RUN_MS, std::vector<Step>());
  // Assert: 예전처럼 다시 보내기만 하고 망은 그대로, 확인 요청·못 닿은 횟수 표시 없음
  CHECK(begunSsids() == std::vector<std::string>(1, WIFI_SSID));
  CHECK(wifiCallCount("disconnect", NULL, 0, FOREVER) == 0);
  CHECK(fake::ninaConnectFailsBetween(0, FOREVER) >= 20);
  CHECK(connectTimeoutsAll(0));   // 연결 시간 제한도 예전처럼 주지 않는다 (NINA 기본)
  CHECK(!anyProbeSent());
  CHECK(!serialHas(NOT_REACHED_WORD));
  CHECK(lastStatusLine().find(PENDING_NOTE) != std::string::npos);
}

#define NANO_CASES                                                     \
  TEST(test_single_network_impact_goes_to_server_host),                \
      TEST(test_single_network_keeps_retrying_network1_only),          \
      TEST(test_single_network_sends_nothing_while_idle),              \
      TEST(test_single_network_never_switches_when_server_unreachable)
#else
// ---------------------------------------------------------------------------
// 2번까지 설정 (tests/config_two_networks.h: 아이패드 핫스팟처럼 이름에 굽은 ’, SERVER2_HOST)
// ---------------------------------------------------------------------------
static void test_picks_network1_when_both_are_visible_and_impact_goes_to_server_host() {
  // Arrange: 스캔 목록에 2번이 먼저 나와도
  CHECK(std::string(WIFI2_SSID) == WIFI2_SSID_EXPECTED);
  fake::showNetwork(WIFI2_SSID);
  fake::showNetwork(WIFI_SSID);
  bootSketch();
  // Act
  const unsigned long hitAtMs = hitNow();
  // Assert
  CHECK(begunSsids() == std::vector<std::string>(1, WIFI_SSID));
  CHECK(impactSentTo(SERVER_HOST, hitAtMs));
}

static void test_picks_network2_when_only_it_is_visible_and_impact_goes_to_server2_host() {
  // Arrange: 팀 공유기는 없고 핫스팟만
  fake::showNetwork(WIFI2_SSID);
  bootSketch();
  // Act
  const unsigned long hitAtMs = hitNow();
  // Assert
  CHECK(begunSsids() == std::vector<std::string>(1, WIFI2_SSID));
  CHECK(impactSentTo(SERVER2_HOST, hitAtMs));
  CHECK(serialHas(connectedLine(2, WIFI2_SSID_PRINTED, (std::string(SERVER2_HOST) + ":8000").c_str())));
}

static void test_switches_to_network2_after_two_failed_attempts_and_impact_goes_to_server2_host() {
  // Arrange: 둘 다 보여 1번에 붙은 뒤 팀 공유기가 꺼진다
  fake::showNetwork(WIFI_SSID);
  fake::showNetwork(WIFI2_SSID);
  bootSketch();
  runUntil(SETTLE_MS, std::vector<Step>());
  fake::hideNetwork(WIFI_SSID);
  // Act
  runUntil(SETTLE_MS + SWITCH_RUN_MS, std::vector<Step>());
  const unsigned long hitAtMs = hitNow();
  // Assert: 1번 begin 2번 더 실패한 뒤 2번 — 그 뒤 충격은 SERVER2_HOST 로
  std::vector<std::string> expected(3, WIFI_SSID);
  expected.push_back(WIFI2_SSID);
  CHECK(begunSsids() == expected);
  CHECK(fake::board().joinedSsid == WIFI2_SSID);
  CHECK(impactSentTo(SERVER2_HOST, hitAtMs));
}

static void test_scan_failure_still_gives_network1_two_attempts_before_switching() {
  // Arrange: 1번은 보이지만 못 붙고(비밀번호 틀림 등) 2번은 붙는다. 부팅 스캔은 실패한다.
  fake::showNetwork(WIFI_SSID, fake::DEFAULT_RSSI, fake::DEFAULT_CHANNEL, false);
  fake::showNetwork(WIFI2_SSID);
  fake::board().scanFails = true;
  // Act
  bootSketch();
  runUntil(SWITCH_RUN_MS, std::vector<Step>());
  // Assert: 1번 → 1번 → 2번 (스캔 실패를 "둘 다 안 보임"으로 보면 1번 → 2번으로 한 번 만에 바꾼다)
  std::vector<std::string> expected(2, WIFI_SSID);
  expected.push_back(WIFI2_SSID);
  CHECK(begunSsids() == expected);
  CHECK(!serialHas(NOT_SEEN_HINT));
}

// ---- 서버에 못 닿으면 다른 망으로 (2026-12-08) ----
static void test_router_visible_but_its_server_unreachable_switches_to_network2() {
  // Arrange: 팀 공유기도 핫스팟도 보이지만 노트북은 핫스팟에만 있다 (인터넷 없는 공유기 날)
  fake::showNetwork(WIFI_SSID);
  fake::showNetwork(WIFI2_SSID);
  fake::serverDownOn(WIFI_SSID);
  bootSketch();
  const unsigned long joined = joinedAt(WIFI_SSID);
  // Act: 충격 없이 둔다 — 붙자마자 한 번, 그 뒤 PROBE_INTERVAL_MS 마다 확인 요청
  runUntil(joined + IDLE_SWITCH_BY_MS, std::vector<Step>());
  const unsigned long switched = joinedAt(WIFI2_SSID);
  const unsigned long hitAtMs = hitNow();
  // Assert: 3번 못 닿고 1분 넘게 머문 뒤 2번으로, 그 뒤 요청(확인·충격)은 모두 SERVER2_HOST 로
  CHECK(switched >= joined + NET_MIN_DWELL_MS);
  CHECK(fake::ninaConnectFailsBetween(0, switched) == (size_t)SERVER_FAIL_SWITCH);
  CHECK(serialHas(switchLine(SERVER_HOST, SERVER_FAIL_SWITCH, 2, WIFI2_SSID_PRINTED)));
  CHECK(fake::board().joinedSsid == WIFI2_SSID);
  CHECK(impactSentTo(SERVER2_HOST, hitAtMs));
  CHECK(allPostsGoTo(nanoServer(SERVER2_HOST).c_str(), switched));
  CHECK(lastStatusLine().find(NOT_REACHED_WORD) == std::string::npos);   // 새 망에서 처음부터 센다
}

static void test_http_error_replies_mean_server_is_reached_and_never_switch() {
  // Arrange: 서버는 팀 공유기 망에 있지만 확인에 503, 충격에 500 으로 답한다
  fake::showNetwork(WIFI_SSID);
  fake::showNetwork(WIFI2_SSID);
  setReply(HEALTH_PATH, 503, fake::DEFAULT_LATENCY_MS);
  setReply(IMPACT_PATH, 500, fake::DEFAULT_LATENCY_MS);
  bootSketch();
  // Act: 3분은 가만히(확인만), 그 뒤 한 번 쳐서 못 보낸 충격을 3분 동안 다시 보내게 한다
  runUntil(3 * PROBE_INTERVAL_MS + SWITCH_SLACK_MS, std::vector<Step>());
  hitNow();
  runUntil(fake::board().nowMs + 3 * PROBE_INTERVAL_MS, std::vector<Step>());
  // Assert
  CHECK(begunSsids() == std::vector<std::string>(1, WIFI_SSID));
  CHECK(sentTimes(HEALTH_PATH, "").size() >= (size_t)SERVER_FAIL_SWITCH);
  CHECK(sentTimes(IMPACT_PATH, HIT_BODY).size() >= (size_t)(10 * SERVER_FAIL_SWITCH));
  CHECK(!serialHas(NOT_REACHED_WORD));
}

static void test_idle_board_probes_health_after_interval_without_token() {
  // Arrange: 서버가 있는 팀 공유기. 붙고 잠시 뒤 충격을 한 번 보낸다 (그것도 서버 요청이다)
  fake::showNetwork(WIFI_SSID);
  fake::showNetwork(WIFI2_SSID);
  bootSketch();
  runUntil(fake::board().nowMs + STATUS_EVERY_MS, std::vector<Step>());
  hitNow();
  const long impactAt = firstSentAt(IMPACT_PATH, HIT_BODY, 0);
  const size_t probesAtJoin = sentTimes(HEALTH_PATH, "").size();
  // Act
  runUntil((unsigned long)impactAt + PROBE_INTERVAL_MS - PROBE_SLACK_MS, std::vector<Step>());
  const size_t probesJustBefore = sentTimes(HEALTH_PATH, "").size();
  runUntil((unsigned long)impactAt + PROBE_INTERVAL_MS + PROBE_SLACK_MS, std::vector<Step>());
  const long probeAt = firstSentAt(HEALTH_PATH, "", (unsigned long)impactAt);
  // Assert: 붙자마자 한 번, 그 뒤에는 마지막 요청(충격)에서 PROBE_INTERVAL_MS 가 지나야 — 토큰 없이 GET
  CHECK(impactAt != NOT_FOUND);
  CHECK(probesAtJoin == 1);
  CHECK(probesJustBefore == 1);
  CHECK(probeAt >= impactAt + (long)PROBE_INTERVAL_MS);
  CHECK(probeAt <= impactAt + (long)(PROBE_INTERVAL_MS + PROBE_SLACK_MS));
  CHECK(probesSentWithoutToken());
}

static void test_failed_probe_counts_and_status_line_shows_the_counter() {
  // Arrange: 팀 공유기에 서버가 없다
  fake::showNetwork(WIFI_SSID);
  fake::showNetwork(WIFI2_SSID);
  fake::serverDownOn(WIFI_SSID);
  bootSketch();
  const unsigned long joined = joinedAt(WIFI_SSID);
  // Act: 붙자마자 확인 1번, PROBE_INTERVAL_MS 가만히 둔 뒤 1번 — 상태 줄이 한 번 더 찍힐 때까지
  runUntil(joined + PROBE_INTERVAL_MS + 2 * PROBE_TIMEOUT_MS + STATUS_EVERY_MS + STATUS_SLACK_MS, std::vector<Step>());
  // Assert
  CHECK(fake::ninaConnectFailsBetween(0, FOREVER) == 2);
  CHECK(connectTimeoutsAll(PROBE_TIMEOUT_MS));   // 서버가 없는 망에서 확인 한 번이 막는 시간 = PROBE_TIMEOUT_MS
  CHECK(serialHas(statusFailText(SERVER_HOST, 1)));
  CHECK(serialHas(statusFailText(SERVER_HOST, 2)));
  CHECK(wifiCallCount("begin", WIFI2_SSID, 0, FOREVER) == 0);
}

static void test_no_server_switch_before_dwell_even_after_many_failures() {
  // Arrange: 못 보낸 충격을 다시 보내느라 1분 안에 여러 번 못 닿는다
  const unsigned long joined = joinRouterWithoutServerAndHit();
  // Act
  runUntil(joined + NET_MIN_DWELL_MS + SWITCH_SLACK_MS, std::vector<Step>());
  const size_t failsBeforeDwell = fake::ninaConnectFailsBetween(0, joined + NET_MIN_DWELL_MS);
  const size_t switchesBeforeDwell = wifiCallCount("begin", WIFI2_SSID, 0, joined + NET_MIN_DWELL_MS);
  const unsigned long switched = joinedAt(WIFI2_SSID);
  // Assert
  CHECK(failsBeforeDwell >= (size_t)(2 * SERVER_FAIL_SWITCH));
  CHECK(switchesBeforeDwell == 0);
  CHECK(switched >= joined + NET_MIN_DWELL_MS);
  CHECK(switched <= joined + NET_MIN_DWELL_MS + SWITCH_SLACK_MS);
}

static void test_pending_impact_is_resent_to_new_server_after_switch() {
  // Arrange
  const unsigned long joined = joinRouterWithoutServerAndHit();
  // Act: 바꾸고 나서 다시 보내기 한 번 + 상태 줄 한 번 더
  runUntil(joined + NET_MIN_DWELL_MS + SWITCH_SLACK_MS + RETRY_INTERVAL_MS + STATUS_EVERY_MS, std::vector<Step>());
  const unsigned long switched = joinedAt(WIFI2_SSID);
  const long resentAt = firstSentAt(IMPACT_PATH, HIT_BODY, 0);
  // Assert: 팀 공유기에서 못 보낸 충격 1건이 핫스팟 서버로 한 번 간다. 다시 보내기가 확인을 겸하므로 확인 요청은 따로 없다.
  CHECK(resentAt >= (long)switched);
  CHECK(resentAt <= (long)(switched + RETRY_INTERVAL_MS + PROBE_SLACK_MS));
  CHECK(impactSentTo(SERVER2_HOST, 0));
  CHECK(sentTimes(IMPACT_PATH, HIT_BODY).size() == 1);
  CHECK(firstSentAt(HEALTH_PATH, "", 0) == NOT_FOUND);
  CHECK(lastStatusLine().find(PENDING_NOTE) == std::string::npos);
}

static void test_switches_back_only_after_dwell_when_both_servers_unreachable() {
  // Arrange: 노트북이 꺼져 어느 망에도 서버가 없다
  fake::showNetwork(WIFI_SSID);
  fake::showNetwork(WIFI2_SSID);
  fake::serverDownOn(WIFI_SSID);
  fake::serverDownOn(WIFI2_SSID);
  bootSketch();
  // Act
  runUntil(4 * IDLE_SWITCH_BY_MS, std::vector<Step>());
  const std::vector<fake::WifiCall> begins = beginCalls();
  // Assert: 1 → 2 → 1 … 로 번갈되, 한 망에 NET_MIN_DWELL_MS 넘게 머문 뒤에만
  CHECK(begins.size() >= 3);
  for (size_t i = 0; i < begins.size(); i++) {
    CHECK(begins[i].ssid == (i % 2 == 0 ? std::string(WIFI_SSID) : std::string(WIFI2_SSID)));
    if (i > 0) CHECK(begins[i].atMs - begins[i - 1].atMs >= NET_MIN_DWELL_MS);
  }
}

static void test_server_that_never_answers_counts_as_unreachable() {
  // Arrange: 연결은 되는데 상태 줄이 오지 않는다 (서버가 멈춤 — 시간 초과)
  fake::showNetwork(WIFI_SSID);
  fake::showNetwork(WIFI2_SSID);
  setReply(HEALTH_PATH, HTTP_NO_ANSWER, 0);
  bootSketch();
  const unsigned long joined = joinedAt(WIFI_SSID);
  // Act
  runUntil(joined + IDLE_SWITCH_BY_MS, std::vector<Step>());
  // Assert
  CHECK(fake::ninaConnectFailsBetween(0, FOREVER) == 0);   // TCP 연결은 됐다
  CHECK(joinedAt(WIFI2_SSID) >= joined + NET_MIN_DWELL_MS);
  CHECK(serialHas(switchLine(SERVER_HOST, SERVER_FAIL_SWITCH, 2, WIFI2_SSID_PRINTED)));
}

#define NANO_CASES                                                                          \
  TEST(test_picks_network1_when_both_are_visible_and_impact_goes_to_server_host),           \
      TEST(test_picks_network2_when_only_it_is_visible_and_impact_goes_to_server2_host),    \
      TEST(test_switches_to_network2_after_two_failed_attempts_and_impact_goes_to_server2_host), \
      TEST(test_scan_failure_still_gives_network1_two_attempts_before_switching),           \
      TEST(test_router_visible_but_its_server_unreachable_switches_to_network2),            \
      TEST(test_http_error_replies_mean_server_is_reached_and_never_switch),                \
      TEST(test_idle_board_probes_health_after_interval_without_token),                     \
      TEST(test_failed_probe_counts_and_status_line_shows_the_counter),                     \
      TEST(test_no_server_switch_before_dwell_even_after_many_failures),                    \
      TEST(test_pending_impact_is_resent_to_new_server_after_switch),                       \
      TEST(test_switches_back_only_after_dwell_when_both_servers_unreachable),              \
      TEST(test_server_that_never_answers_counts_as_unreachable)
#endif

int main() {
  const TestCase tests[] = {
      TEST(test_boot_wifi_list_is_reprinted_when_monitor_opens_after_boot),
      TEST(test_boot_wifi_list_is_printed_once_when_monitor_is_open_from_boot),
      TEST(test_reopened_monitor_gets_the_boot_wifi_list_again),
      TEST(test_scan_failure_prints_no_not_visible_hint_and_joins_network1),
      TEST(test_twelve_second_refused_restart_after_long_uptime_keeps_network1),
      TEST(test_fifty_second_timeout_outage_after_long_uptime_keeps_network1),
      NANO_CASES,
  };
  return runAll(tests, sizeof(tests) / sizeof(tests[0]));
}
