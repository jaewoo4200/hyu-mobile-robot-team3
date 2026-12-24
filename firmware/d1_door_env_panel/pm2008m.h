// PM2008M(Cubic) 미세먼지 센서 프레임 해석 — 아두이노 헤더 없이 쓰는 순수 코드라 노트북에서 시험한다(firmware/tests).
//
// 근거: Cubic PM2008M 사양서 V0.2(2019-02-27, 판매처 제공 PDF)
//   - I2C 읽기 프레임 32바이트(p.20–21): P1=0x16, P2=길이 0x20, P3=상태(1 꺼짐·2 측정 중·7 경보·0x80 안정, "그 밖은 무효"),
//     P8–P9 PM1.0 · P10–P11 PM2.5 · P12–P13 PM10 (GRIMM 기준, µg/m³, 큰 바이트 먼저), P32 = P1^P2^…^P31.
//     주소 바이트가 쓰기 0x50·읽기 0x51 이므로 7비트 주소는 0x28.
//   - UART 4.1(p.14–15): 보냄 11 02 0B 07 DB (DB 는 검사합 = 256 − (11+02+0B+07)),
//     답 16 35 0B DF1~DF52 CS = 56바이트, 모든 바이트의 합 % 256 == 0.
//     PM1.0/2.5/10(GRIMM) = DF1–4 / DF5–8 / DF9–12 (32비트, 큰 바이트 먼저) → 프레임 3–6 / 7–10 / 11–14번째 바이트.
//     DF49(프레임 51번째) 아래 4비트가 경보(bit0 팬 빠름·bit1 팬 느림·bit2 고온·bit3 저온).
//   실물로는 아직 확인하지 않았다(부품 미도착) — UART 쪽은 사양서 예제 코드와 표를 맞춰 본 것뿐이다.
// SPEC 20.10.
#pragma once

#include <stddef.h>
#include <stdint.h>

namespace pm2008m {

// ---- I2C (CTL 2번 핀을 GND 에) ----
const uint8_t I2C_ADDR = 0x28;
const size_t I2C_FRAME_LEN = 32;
const uint8_t I2C_HEADER = 0x16;
const uint8_t I2C_LEN_BYTE = 0x20;
const size_t I2C_STATUS_INDEX = 2;
const size_t I2C_PM1_INDEX = 7;
const size_t I2C_PM25_INDEX = 9;
const size_t I2C_PM10_INDEX = 11;
const size_t I2C_CHECK_INDEX = 31;

const uint8_t STATUS_CLOSED = 1;
const uint8_t STATUS_MEASURING = 2;
const uint8_t STATUS_ALARM = 7;
const uint8_t STATUS_STABLE = 0x80;

// ---- UART (CTL 을 띄우거나 3.3V, 9600 8N1) ----
const uint8_t UART_READ_REQUEST[] = {0x11, 0x02, 0x0B, 0x07, 0xDB};
const size_t UART_READ_REQUEST_LEN = sizeof(UART_READ_REQUEST);
const size_t UART_FRAME_LEN = 56;
const uint8_t UART_PREFIX[] = {0x16, 0x35, 0x0B};   // 머리·길이(0x35=53)·명령
const size_t UART_PREFIX_LEN = sizeof(UART_PREFIX);
const size_t UART_PM1_INDEX = 3;
const size_t UART_PM25_INDEX = 7;
const size_t UART_PM10_INDEX = 11;
const size_t UART_ALARM_INDEX = 51;
const uint8_t UART_ALARM_MASK = 0x0F;

// 사양 측정 범위의 위 끝. 서버도 pm 0~1000 만 받으므로(SPEC 20.2) 넘는 값은 1000 으로 자른다.
const uint16_t PM_MAX_UGM3 = 1000;

struct Values {
  uint16_t pm1;
  uint16_t pm25;
  uint16_t pm10;
};

enum Result {
  RESULT_OK = 0,
  RESULT_BAD_LENGTH,     // 받은 바이트 수가 모자람 (I2C NACK·선 빠짐)
  RESULT_BAD_HEADER,     // 머리 바이트가 다름
  RESULT_BAD_CHECKSUM,   // 검사 값이 맞지 않음 (잡음·배선)
  RESULT_CLOSED,         // 상태 1: 측정 꺼짐
  RESULT_ALARM,          // 상태 7 또는 UART 경보 비트: 온도·팬 이상
  RESULT_BAD_STATUS      // 사양서에 없는 상태 값 ("그 밖은 무효")
};

inline const char *resultName(Result r) {
  switch (r) {
    case RESULT_OK: return "ok";
    case RESULT_BAD_LENGTH: return "길이 모자람";
    case RESULT_BAD_HEADER: return "머리 다름";
    case RESULT_BAD_CHECKSUM: return "검사 값 틀림";
    case RESULT_CLOSED: return "측정 꺼짐(상태 1)";
    case RESULT_ALARM: return "경보(온도·팬)";
    case RESULT_BAD_STATUS: return "모르는 상태";
  }
  return "?";
}

inline uint16_t clampPm(uint32_t v) {
  return v > PM_MAX_UGM3 ? PM_MAX_UGM3 : (uint16_t)v;
}

inline uint32_t readBe16(const uint8_t *p) {
  return ((uint32_t)p[0] << 8) | p[1];
}

inline uint32_t readBe32(const uint8_t *p) {
  return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3];
}

inline uint8_t xorBytes(const uint8_t *buf, size_t len) {
  uint8_t x = 0;
  for (size_t i = 0; i < len; i++) x ^= buf[i];
  return x;
}

inline uint8_t sumBytes(const uint8_t *buf, size_t len) {
  uint8_t s = 0;
  for (size_t i = 0; i < len; i++) s = (uint8_t)(s + buf[i]);
  return s;
}

inline Result checkI2cStatus(uint8_t status) {
  if (status == STATUS_CLOSED) return RESULT_CLOSED;
  if (status == STATUS_ALARM) return RESULT_ALARM;
  if (status == STATUS_MEASURING || status == STATUS_STABLE) return RESULT_OK;
  return RESULT_BAD_STATUS;
}

// I2C 로 읽은 32바이트를 해석한다. RESULT_OK 일 때만 out 을 채운다.
inline Result parseI2c(const uint8_t *buf, size_t len, Values *out) {
  if (len != I2C_FRAME_LEN) return RESULT_BAD_LENGTH;
  if (buf[0] != I2C_HEADER || buf[1] != I2C_LEN_BYTE) return RESULT_BAD_HEADER;
  if (xorBytes(buf, I2C_CHECK_INDEX) != buf[I2C_CHECK_INDEX]) return RESULT_BAD_CHECKSUM;
  const Result status = checkI2cStatus(buf[I2C_STATUS_INDEX]);
  if (status != RESULT_OK) return status;
  out->pm1 = clampPm(readBe16(buf + I2C_PM1_INDEX));
  out->pm25 = clampPm(readBe16(buf + I2C_PM25_INDEX));
  out->pm10 = clampPm(readBe16(buf + I2C_PM10_INDEX));
  return RESULT_OK;
}

// UART 답 56바이트를 해석한다. RESULT_OK 일 때만 out 을 채운다.
inline Result parseUart(const uint8_t *buf, size_t len, Values *out) {
  if (len != UART_FRAME_LEN) return RESULT_BAD_LENGTH;
  for (size_t i = 0; i < UART_PREFIX_LEN; i++) {
    if (buf[i] != UART_PREFIX[i]) return RESULT_BAD_HEADER;
  }
  if (sumBytes(buf, UART_FRAME_LEN) != 0) return RESULT_BAD_CHECKSUM;
  if (buf[UART_ALARM_INDEX] & UART_ALARM_MASK) return RESULT_ALARM;
  out->pm1 = clampPm(readBe32(buf + UART_PM1_INDEX));
  out->pm25 = clampPm(readBe32(buf + UART_PM25_INDEX));
  out->pm10 = clampPm(readBe32(buf + UART_PM10_INDEX));
  return RESULT_OK;
}

// UART 로 1바이트씩 들어오는 답을 56바이트 프레임으로 모은다. 머리(16 35 0B)가 어긋나면 버리고 다시 맞춘다.
// feed() 가 true 를 돌려준 바로 그때 frame() 을 해석해야 한다(다음 feed 가 덮어쓴다).
class UartAssembler {
 public:
  bool feed(uint8_t b) {
    if (count_ < UART_PREFIX_LEN && b != UART_PREFIX[count_]) {
      count_ = 0;
      if (b != UART_PREFIX[0]) return false;
    }
    buf_[count_++] = b;
    if (count_ < UART_FRAME_LEN) return false;
    count_ = 0;
    return true;
  }
  const uint8_t *frame() const { return buf_; }

 private:
  uint8_t buf_[UART_FRAME_LEN];
  size_t count_ = 0;
};

inline uint16_t medianOf(const uint16_t *v, size_t n) {
  if (n == 1) return v[0];
  if (n == 2) return (uint16_t)(((uint32_t)v[0] + v[1]) / 2);
  const uint16_t a = v[0], b = v[1], c = v[2];
  if ((a <= b && b <= c) || (c <= b && b <= a)) return b;
  if ((b <= a && a <= c) || (c <= a && a <= b)) return a;
  return c;
}

// 최근 3개 값의 중앙값 (튀는 값 하나를 버린다). 값이 1~2개뿐이면 그것으로(2개면 평균).
// 마지막 값이 maxAgeMs 보다 오래되면(센서가 멈추거나 선이 빠짐) 값이 없다고 본다 — 묵은 값을 보내지 않게.
const size_t WINDOW_SIZE = 3;

class Window {
 public:
  void push(const Values &v, uint32_t nowMs) {
    items_[next_] = v;
    next_ = (next_ + 1) % WINDOW_SIZE;
    if (count_ < WINDOW_SIZE) count_++;
    lastMs_ = nowMs;
  }

  bool median(uint32_t nowMs, uint32_t maxAgeMs, Values *out) const {
    if (count_ == 0) return false;
    if ((uint32_t)(nowMs - lastMs_) > maxAgeMs) return false;
    uint16_t pm1[WINDOW_SIZE], pm25[WINDOW_SIZE], pm10[WINDOW_SIZE];
    for (size_t i = 0; i < count_; i++) {
      pm1[i] = items_[i].pm1;
      pm25[i] = items_[i].pm25;
      pm10[i] = items_[i].pm10;
    }
    out->pm1 = medianOf(pm1, count_);
    out->pm25 = medianOf(pm25, count_);
    out->pm10 = medianOf(pm10, count_);
    return true;
  }

  size_t size() const { return count_; }

 private:
  Values items_[WINDOW_SIZE];
  size_t next_ = 0;
  size_t count_ = 0;
  uint32_t lastMs_ = 0;
};

}  // namespace pm2008m
