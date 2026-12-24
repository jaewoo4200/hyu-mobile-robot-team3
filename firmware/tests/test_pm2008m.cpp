// d1_door_env_panel 의 순수 헤더(pm2008m.h·env_json.h)를 노트북에서 시험한다. 실행: firmware/tests/run_tests.sh
// 프레임 값은 Cubic PM2008M 사양서 V0.2 의 표(I2C p.20–21, UART 4.1 p.14–15)대로 만든 것이다 — 실물 센서 값은 아니다.
#include <math.h>
#include <stdio.h>
#include <string.h>

#include "env_json.h"
#include "pm2008m.h"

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

// ---- 프레임 만들기 ----
static void makeI2cFrame(uint8_t *buf, uint8_t status, uint16_t pm1, uint16_t pm25, uint16_t pm10) {
  memset(buf, 0, pm2008m::I2C_FRAME_LEN);
  buf[0] = 0x16;
  buf[1] = 0x20;
  buf[2] = status;
  buf[3] = 0x00;  // 측정 방식: 연속(3)
  buf[4] = 0x03;
  buf[5] = 0x00;  // 보정 계수 100
  buf[6] = 0x64;
  buf[7] = (uint8_t)(pm1 >> 8);
  buf[8] = (uint8_t)pm1;
  buf[9] = (uint8_t)(pm25 >> 8);
  buf[10] = (uint8_t)pm25;
  buf[11] = (uint8_t)(pm10 >> 8);
  buf[12] = (uint8_t)pm10;
  buf[13] = 0x77;  // TSI 값 등 — 해석하지 않는 자리에 아무 값
  buf[20] = 0x55;
  uint8_t x = 0;
  for (size_t i = 0; i < 31; i++) x ^= buf[i];
  buf[31] = x;
}

static void putBe32(uint8_t *p, uint32_t v) {
  p[0] = (uint8_t)(v >> 24);
  p[1] = (uint8_t)(v >> 16);
  p[2] = (uint8_t)(v >> 8);
  p[3] = (uint8_t)v;
}

static void makeUartFrame(uint8_t *buf, uint32_t pm1, uint32_t pm25, uint32_t pm10, uint8_t alarm) {
  memset(buf, 0, pm2008m::UART_FRAME_LEN);
  buf[0] = 0x16;
  buf[1] = 0x35;
  buf[2] = 0x0B;
  putBe32(buf + 3, pm1);
  putBe32(buf + 7, pm25);
  putBe32(buf + 11, pm10);
  putBe32(buf + 15, 999);  // TSI PM1.0 — 해석하지 않음
  buf[51] = alarm;
  buf[52] = 0xF0;  // 예약 바이트 — 경보로 보지 않음
  uint8_t sum = 0;
  for (size_t i = 0; i < 55; i++) sum = (uint8_t)(sum + buf[i]);
  buf[55] = (uint8_t)(0x100 - sum);
}

// ---- I2C ----
static void test_i2c_valid_frame_gives_grimm_pm_values() {
  // Arrange
  uint8_t buf[32];
  makeI2cFrame(buf, pm2008m::STATUS_MEASURING, 30, 41, 55);
  pm2008m::Values v = {0, 0, 0};
  // Act
  const pm2008m::Result r = pm2008m::parseI2c(buf, sizeof(buf), &v);
  // Assert
  CHECK(r == pm2008m::RESULT_OK);
  CHECK(v.pm1 == 30);
  CHECK(v.pm25 == 41);
  CHECK(v.pm10 == 55);
}

static void test_i2c_stable_status_0x80_is_accepted() {
  // Arrange
  uint8_t buf[32];
  makeI2cFrame(buf, pm2008m::STATUS_STABLE, 2, 3, 4);
  pm2008m::Values v = {0, 0, 0};
  // Act
  const pm2008m::Result r = pm2008m::parseI2c(buf, sizeof(buf), &v);
  // Assert
  CHECK(r == pm2008m::RESULT_OK);
  CHECK(v.pm25 == 3);
}

static void test_i2c_bad_header_is_rejected() {
  // Arrange
  uint8_t buf[32];
  makeI2cFrame(buf, pm2008m::STATUS_MEASURING, 30, 41, 55);
  buf[0] = 0x42;
  uint8_t x = 0;
  for (size_t i = 0; i < 31; i++) x ^= buf[i];
  buf[31] = x;  // 검사 값은 맞춰 두고 머리만 틀리게
  pm2008m::Values v = {7, 7, 7};
  // Act
  const pm2008m::Result r = pm2008m::parseI2c(buf, sizeof(buf), &v);
  // Assert
  CHECK(r == pm2008m::RESULT_BAD_HEADER);
  CHECK(v.pm25 == 7);  // 실패하면 out 을 건드리지 않는다
}

static void test_i2c_wrong_length_byte_is_rejected() {
  // Arrange
  uint8_t buf[32];
  makeI2cFrame(buf, pm2008m::STATUS_MEASURING, 30, 41, 55);
  buf[1] = 0x1F;
  pm2008m::Values v = {0, 0, 0};
  // Act
  const pm2008m::Result r = pm2008m::parseI2c(buf, sizeof(buf), &v);
  // Assert
  CHECK(r == pm2008m::RESULT_BAD_HEADER);
}

static void test_i2c_bad_checksum_is_rejected() {
  // Arrange
  uint8_t buf[32];
  makeI2cFrame(buf, pm2008m::STATUS_MEASURING, 30, 41, 55);
  buf[10] ^= 0x01;  // PM2.5 한 비트가 잡음으로 바뀜
  pm2008m::Values v = {0, 0, 0};
  // Act
  const pm2008m::Result r = pm2008m::parseI2c(buf, sizeof(buf), &v);
  // Assert
  CHECK(r == pm2008m::RESULT_BAD_CHECKSUM);
}

static void test_i2c_short_read_is_rejected() {
  // Arrange
  uint8_t buf[32];
  makeI2cFrame(buf, pm2008m::STATUS_MEASURING, 30, 41, 55);
  pm2008m::Values v = {0, 0, 0};
  // Act
  const pm2008m::Result r = pm2008m::parseI2c(buf, 0, &v);
  // Assert
  CHECK(r == pm2008m::RESULT_BAD_LENGTH);
}

static void test_i2c_all_zero_or_all_ff_bus_is_rejected() {
  // Arrange: 선이 빠졌을 때 흔한 모양
  uint8_t zeros[32];
  uint8_t ones[32];
  memset(zeros, 0x00, sizeof(zeros));
  memset(ones, 0xFF, sizeof(ones));
  pm2008m::Values v = {0, 0, 0};
  // Act
  const pm2008m::Result r0 = pm2008m::parseI2c(zeros, sizeof(zeros), &v);
  const pm2008m::Result r1 = pm2008m::parseI2c(ones, sizeof(ones), &v);
  // Assert
  CHECK(r0 == pm2008m::RESULT_BAD_HEADER);
  CHECK(r1 == pm2008m::RESULT_BAD_HEADER);
}

static void test_i2c_status_closed_and_alarm_are_rejected() {
  // Arrange
  uint8_t closed[32];
  uint8_t alarm[32];
  makeI2cFrame(closed, pm2008m::STATUS_CLOSED, 30, 41, 55);
  makeI2cFrame(alarm, pm2008m::STATUS_ALARM, 30, 41, 55);
  pm2008m::Values v = {0, 0, 0};
  // Act
  const pm2008m::Result rc = pm2008m::parseI2c(closed, sizeof(closed), &v);
  const pm2008m::Result ra = pm2008m::parseI2c(alarm, sizeof(alarm), &v);
  // Assert
  CHECK(rc == pm2008m::RESULT_CLOSED);
  CHECK(ra == pm2008m::RESULT_ALARM);
  CHECK(v.pm25 == 0);
}

static void test_i2c_unknown_status_is_rejected() {
  // Arrange
  uint8_t buf[32];
  makeI2cFrame(buf, 0x05, 30, 41, 55);
  pm2008m::Values v = {0, 0, 0};
  // Act
  const pm2008m::Result r = pm2008m::parseI2c(buf, sizeof(buf), &v);
  // Assert
  CHECK(r == pm2008m::RESULT_BAD_STATUS);
}

static void test_i2c_value_above_1000_is_clamped_for_server_range() {
  // Arrange
  uint8_t buf[32];
  makeI2cFrame(buf, pm2008m::STATUS_MEASURING, 999, 1500, 0xFFFF);
  pm2008m::Values v = {0, 0, 0};
  // Act
  const pm2008m::Result r = pm2008m::parseI2c(buf, sizeof(buf), &v);
  // Assert
  CHECK(r == pm2008m::RESULT_OK);
  CHECK(v.pm1 == 999);
  CHECK(v.pm25 == 1000);
  CHECK(v.pm10 == 1000);
}

// ---- UART ----
static void test_uart_read_request_checksum_makes_sum_zero() {
  // Arrange / Act
  const uint8_t sum = pm2008m::sumBytes(pm2008m::UART_READ_REQUEST, pm2008m::UART_READ_REQUEST_LEN);
  // Assert
  CHECK(pm2008m::UART_READ_REQUEST_LEN == 5);
  CHECK(sum == 0);
}

static void test_uart_valid_frame_gives_32bit_grimm_values() {
  // Arrange
  uint8_t buf[56];
  makeUartFrame(buf, 12, 300, 456, 0x00);
  pm2008m::Values v = {0, 0, 0};
  // Act
  const pm2008m::Result r = pm2008m::parseUart(buf, sizeof(buf), &v);
  // Assert
  CHECK(r == pm2008m::RESULT_OK);
  CHECK(v.pm1 == 12);
  CHECK(v.pm25 == 300);
  CHECK(v.pm10 == 456);
}

static void test_uart_bad_checksum_is_rejected() {
  // Arrange
  uint8_t buf[56];
  makeUartFrame(buf, 12, 34, 56, 0x00);
  buf[9] = (uint8_t)(buf[9] + 1);
  pm2008m::Values v = {0, 0, 0};
  // Act
  const pm2008m::Result r = pm2008m::parseUart(buf, sizeof(buf), &v);
  // Assert
  CHECK(r == pm2008m::RESULT_BAD_CHECKSUM);
}

static void test_uart_bad_command_byte_is_rejected() {
  // Arrange
  uint8_t buf[56];
  makeUartFrame(buf, 12, 34, 56, 0x00);
  buf[2] = 0x0C;
  pm2008m::Values v = {0, 0, 0};
  // Act
  const pm2008m::Result r = pm2008m::parseUart(buf, sizeof(buf), &v);
  // Assert
  CHECK(r == pm2008m::RESULT_BAD_HEADER);
}

static void test_uart_alarm_bit_is_rejected_but_reserved_bits_are_not() {
  // Arrange
  uint8_t fanSlow[56];
  uint8_t reservedOnly[56];
  makeUartFrame(fanSlow, 12, 34, 56, 0x02);
  makeUartFrame(reservedOnly, 12, 34, 56, 0xF0);
  pm2008m::Values v = {0, 0, 0};
  // Act
  const pm2008m::Result ra = pm2008m::parseUart(fanSlow, sizeof(fanSlow), &v);
  const pm2008m::Result rr = pm2008m::parseUart(reservedOnly, sizeof(reservedOnly), &v);
  // Assert
  CHECK(ra == pm2008m::RESULT_ALARM);
  CHECK(rr == pm2008m::RESULT_OK);
}

static void test_uart_assembler_finds_frame_after_garbage_and_false_start() {
  // Arrange: 잡음 몇 바이트 + 머리 0x16 하나만 온 가짜 시작 + 진짜 프레임
  uint8_t frame[56];
  makeUartFrame(frame, 5, 41, 70, 0x00);
  const uint8_t noise[] = {0x00, 0xFF, 0x16, 0x16, 0x99, 0x16};
  pm2008m::UartAssembler asm1;
  int completed = 0;
  pm2008m::Values v = {0, 0, 0};
  pm2008m::Result r = pm2008m::RESULT_BAD_LENGTH;
  // Act
  for (size_t i = 0; i < sizeof(noise); i++) completed += asm1.feed(noise[i]) ? 1 : 0;
  for (size_t i = 0; i < sizeof(frame); i++) {
    if (asm1.feed(frame[i])) {
      completed++;
      r = pm2008m::parseUart(asm1.frame(), pm2008m::UART_FRAME_LEN, &v);
    }
  }
  // Assert
  CHECK(completed == 1);
  CHECK(r == pm2008m::RESULT_OK);
  CHECK(v.pm25 == 41);
}

static void test_uart_assembler_reads_two_frames_in_a_row() {
  // Arrange
  uint8_t a[56];
  uint8_t b[56];
  makeUartFrame(a, 1, 10, 20, 0x00);
  makeUartFrame(b, 2, 11, 21, 0x00);
  pm2008m::UartAssembler asm1;
  uint16_t seen[2] = {0, 0};
  int n = 0;
  // Act
  for (int k = 0; k < 2; k++) {
    const uint8_t *f = k == 0 ? a : b;
    for (size_t i = 0; i < 56; i++) {
      if (!asm1.feed(f[i])) continue;
      pm2008m::Values v = {0, 0, 0};
      if (pm2008m::parseUart(asm1.frame(), 56, &v) == pm2008m::RESULT_OK && n < 2) seen[n++] = v.pm25;
    }
  }
  // Assert
  CHECK(n == 2);
  CHECK(seen[0] == 10);
  CHECK(seen[1] == 11);
}

// ---- 중앙값 ----
static void test_median_of_three_drops_one_spike() {
  // Arrange
  pm2008m::Window w;
  const pm2008m::Values a = {10, 40, 50};
  const pm2008m::Values spike = {10, 900, 50};
  const pm2008m::Values c = {11, 42, 52};
  w.push(a, 1000);
  w.push(spike, 4000);
  w.push(c, 7000);
  pm2008m::Values m = {0, 0, 0};
  // Act
  const bool ok = w.median(7000, 20000, &m);
  // Assert
  CHECK(ok);
  CHECK(m.pm25 == 42);
  CHECK(m.pm1 == 10);
  CHECK(m.pm10 == 50);
}

static void test_median_with_one_or_two_values() {
  // Arrange
  pm2008m::Window w;
  const pm2008m::Values a = {10, 40, 50};
  const pm2008m::Values b = {20, 45, 61};
  pm2008m::Values m1 = {0, 0, 0};
  pm2008m::Values m2 = {0, 0, 0};
  // Act
  w.push(a, 0);
  const bool ok1 = w.median(0, 20000, &m1);
  w.push(b, 3000);
  const bool ok2 = w.median(3000, 20000, &m2);
  // Assert
  CHECK(ok1 && m1.pm25 == 40);
  CHECK(ok2 && m2.pm25 == 42);  // (40+45)/2 내림
  CHECK(m2.pm10 == 55);
}

static void test_median_window_keeps_only_last_three() {
  // Arrange
  pm2008m::Window w;
  const pm2008m::Values old = {1, 900, 1};
  const pm2008m::Values n1 = {1, 10, 1};
  const pm2008m::Values n2 = {1, 12, 1};
  const pm2008m::Values n3 = {1, 11, 1};
  w.push(old, 0);
  w.push(n1, 3000);
  w.push(n2, 6000);
  w.push(n3, 9000);
  pm2008m::Values m = {0, 0, 0};
  // Act
  const bool ok = w.median(9000, 20000, &m);
  // Assert
  CHECK(ok);
  CHECK(w.size() == 3);
  CHECK(m.pm25 == 11);
}

static void test_median_is_missing_when_empty_or_stale() {
  // Arrange
  pm2008m::Window empty;
  pm2008m::Window stale;
  const pm2008m::Values a = {10, 40, 50};
  stale.push(a, 1000);
  pm2008m::Values m = {0, 0, 0};
  // Act
  const bool okEmpty = empty.median(0, 20000, &m);
  const bool okFresh = stale.median(21000, 20000, &m);
  const bool okStale = stale.median(21001, 20000, &m);
  // Assert
  CHECK(!okEmpty);
  CHECK(okFresh);
  CHECK(!okStale);
}

static void test_median_survives_millis_wraparound() {
  // Arrange: millis() 가 약 49.7일 뒤 0 으로 돌아가도 나이 계산이 맞아야 한다
  pm2008m::Window w;
  const pm2008m::Values a = {10, 40, 50};
  w.push(a, 0xFFFFF000u);
  pm2008m::Values m = {0, 0, 0};
  // Act
  const bool ok = w.median(0x00000100u, 20000, &m);
  // Assert
  CHECK(ok);
  CHECK(m.pm25 == 40);
}

// ---- /api/device/env 본문 ----
static void test_env_json_with_temp_and_humidity() {
  // Arrange
  const pm2008m::Values pm = {30, 41, 55};
  char buf[160];
  // Act
  const int n = envjson::format(buf, sizeof(buf), "panel1", pm, 23.44f, 41.0f);
  // Assert
  CHECK(n > 0);
  CHECK(strcmp(buf, "{\"device_id\":\"panel1\",\"pm25\":41,\"pm10\":55,\"pm1\":30,\"temp\":23.4,\"hum\":41.0}") == 0);
}

static void test_env_json_omits_temp_and_humidity_when_sht31_missing() {
  // Arrange
  const pm2008m::Values pm = {30, 41, 55};
  char buf[160];
  // Act
  const int n = envjson::format(buf, sizeof(buf), "panel1", pm, NAN, NAN);
  // Assert
  CHECK(n > 0);
  CHECK(strcmp(buf, "{\"device_id\":\"panel1\",\"pm25\":41,\"pm10\":55,\"pm1\":30}") == 0);
}

static void test_env_json_omits_out_of_range_values_and_formats_negative_temp() {
  // Arrange
  const pm2008m::Values pm = {0, 0, 0};
  char hot[160];
  char cold[160];
  // Act
  envjson::format(hot, sizeof(hot), "panel1", pm, 85.0f, 101.0f);
  envjson::format(cold, sizeof(cold), "panel1", pm, -0.46f, 0.0f);
  // Assert
  CHECK(strstr(hot, "temp") == NULL);
  CHECK(strstr(hot, "hum") == NULL);
  CHECK(strstr(cold, "\"temp\":-0.5") != NULL);
  CHECK(strstr(cold, "\"hum\":0.0") != NULL);
}

static void test_env_json_reports_truncation() {
  // Arrange
  const pm2008m::Values pm = {30, 41, 55};
  char small[20];
  // Act
  const int n = envjson::format(small, sizeof(small), "panel1", pm, 23.4f, 41.0f);
  // Assert
  CHECK(n == -1);
}

typedef void (*TestFn)();
struct TestCase {
  const char *name;
  TestFn fn;
};

#define TEST(fn) {#fn, fn}

int main() {
  const TestCase tests[] = {
      TEST(test_i2c_valid_frame_gives_grimm_pm_values),
      TEST(test_i2c_stable_status_0x80_is_accepted),
      TEST(test_i2c_bad_header_is_rejected),
      TEST(test_i2c_wrong_length_byte_is_rejected),
      TEST(test_i2c_bad_checksum_is_rejected),
      TEST(test_i2c_short_read_is_rejected),
      TEST(test_i2c_all_zero_or_all_ff_bus_is_rejected),
      TEST(test_i2c_status_closed_and_alarm_are_rejected),
      TEST(test_i2c_unknown_status_is_rejected),
      TEST(test_i2c_value_above_1000_is_clamped_for_server_range),
      TEST(test_uart_read_request_checksum_makes_sum_zero),
      TEST(test_uart_valid_frame_gives_32bit_grimm_values),
      TEST(test_uart_bad_checksum_is_rejected),
      TEST(test_uart_bad_command_byte_is_rejected),
      TEST(test_uart_alarm_bit_is_rejected_but_reserved_bits_are_not),
      TEST(test_uart_assembler_finds_frame_after_garbage_and_false_start),
      TEST(test_uart_assembler_reads_two_frames_in_a_row),
      TEST(test_median_of_three_drops_one_spike),
      TEST(test_median_with_one_or_two_values),
      TEST(test_median_window_keeps_only_last_three),
      TEST(test_median_is_missing_when_empty_or_stale),
      TEST(test_median_survives_millis_wraparound),
      TEST(test_env_json_with_temp_and_humidity),
      TEST(test_env_json_omits_temp_and_humidity_when_sht31_missing),
      TEST(test_env_json_omits_out_of_range_values_and_formats_negative_temp),
      TEST(test_env_json_reports_truncation),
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
