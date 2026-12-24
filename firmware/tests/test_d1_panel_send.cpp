// d1_door_env_panel 스케치의 전송 규칙을 가짜 보드(tests/fake_board)에서 시험한다. 실행: firmware/tests/run_tests.sh
// run_tests.sh 가 스케치를 임시 폴더에 .cpp 로 복사하고 config.example.h 를 config.h 로 둔다 — 저장소의 config.h(비밀값)는 읽지 않는다.
// 시간은 가짜 시계라 130초짜리 상황도 바로 끝난다. 서버 응답은 시험이 정한다(실제 네트워크 없음).
#include "d1_door_env_panel.cpp"

#include "door_cases.h"
#include "sketch_test.h"
#include "wifi_cases.h"

const unsigned long KITCHEN_OPENS_AT_MS = 76000;   // 옛 코드에서는 공기 실패 백오프가 30초까지 커진 뒤
const long DOOR_LAG_LIMIT_MS = DEBOUNCE_MS + 100;
const unsigned long ENV_RUN_END_MS = 130000;
const int HTTP_SERVER_ERROR = 500;
const int HTTP_NOT_FOUND = 404;

// 방 공기 요청이 (envCode, envLatencyMs) 로 실패하는 동안 주방 문이 열리면, 보드가 몇 ms 뒤에 문을 보내는지.
static long kitchenLagWhileEnvFails(int envCode, unsigned long envLatencyMs) {
  setReply(ENV_PATH, envCode, envLatencyMs);
  bootWithDoors(false, false);
  std::vector<Step> steps;
  steps.push_back(Step{KITCHEN_OPENS_AT_MS, [] { setDoor(DOOR_KITCHEN_PIN, DOOR_KITCHEN_OPEN_LEVEL, true); }});
  runUntil(ENV_RUN_END_MS, steps);
  const long sentAt = firstSentAt(fake::DOOR_PATH, KITCHEN_OPEN_BODY, KITCHEN_OPENS_AT_MS);
  return sentAt == NOT_FOUND ? NOT_FOUND : sentAt - (long)KITCHEN_OPENS_AT_MS;
}

static void test_env_server_error_does_not_delay_kitchen_door() {
  // Act
  const long lag = kitchenLagWhileEnvFails(HTTP_SERVER_ERROR, fake::DEFAULT_LATENCY_MS);
  // Assert
  CHECK(lag != NOT_FOUND);
  CHECK(lag <= DOOR_LAG_LIMIT_MS);
}

static void test_env_timeout_does_not_delay_kitchen_door() {
  // Act: 공기 요청이 HTTP_TIMEOUT_MS 동안 답이 없다가 시간 초과
  const long lag = kitchenLagWhileEnvFails(HTTPC_ERROR_READ_TIMEOUT, HTTP_TIMEOUT_MS);
  // Assert
  CHECK(lag != NOT_FOUND);
  CHECK(lag <= DOOR_LAG_LIMIT_MS);
}

static void test_env_connection_refused_does_not_delay_kitchen_door() {
  // Act
  const long lag = kitchenLagWhileEnvFails(HTTPC_ERROR_CONNECTION_FAILED, 0);
  // Assert
  CHECK(lag != NOT_FOUND);
  CHECK(lag <= DOOR_LAG_LIMIT_MS);
}

static void test_env_rejected_by_old_server_does_not_delay_kitchen_door() {
  // Act: /api/device/env 가 없는 옛 서버
  const long lag = kitchenLagWhileEnvFails(HTTP_NOT_FOUND, fake::DEFAULT_LATENCY_MS);
  // Assert
  CHECK(lag != NOT_FOUND);
  CHECK(lag <= DOOR_LAG_LIMIT_MS);
}

static void test_failed_env_reading_waits_for_next_interval_instead_of_fast_retry() {
  // Arrange
  setReply(ENV_PATH, HTTP_SERVER_ERROR, fake::DEFAULT_LATENCY_MS);
  bootWithDoors(false, false);
  // Act
  runUntil(ENV_RUN_END_MS, std::vector<Step>());
  // Assert: 30·60·90·120초에 한 번씩 (빠른 재시도면 30·33·39·51·75·105초)
  const std::vector<unsigned long> sent = sentTimes(ENV_PATH, "\"pm25\"");
  CHECK(sent.size() == ENV_RUN_END_MS / ENV_SEND_INTERVAL_MS);
}

static void test_env_reading_is_sent_every_interval_when_server_accepts() {
  // Arrange
  bootWithDoors(false, false);
  // Act
  runUntil(ENV_RUN_END_MS, std::vector<Step>());
  // Assert: 가짜 PM2008M 값(PM2.5 41)이 30초마다 나간다
  const std::vector<unsigned long> sent = sentTimes(ENV_PATH, "\"pm25\":41");
  CHECK(sent.size() == ENV_RUN_END_MS / ENV_SEND_INTERVAL_MS);
}

int main() {
  const TestCase tests[] = {
      TEST(test_env_server_error_does_not_delay_kitchen_door),
      TEST(test_env_timeout_does_not_delay_kitchen_door),
      TEST(test_env_connection_refused_does_not_delay_kitchen_door),
      TEST(test_env_rejected_by_old_server_does_not_delay_kitchen_door),
      TEST(test_failed_env_reading_waits_for_next_interval_instead_of_fast_retry),
      TEST(test_env_reading_is_sent_every_interval_when_server_accepts),
      DOOR_CASES,
      WIFI_CASES,
  };
  return runAll(tests, sizeof(tests) / sizeof(tests[0]));
}
