// 호스트 시험용 Wire — 두 장치만 흉내 낸다.
// - PM2008M(I2C 0x28) 32바이트 읽기: 늘 상태 0x80(안정)·PM1.0/2.5/10 = 20/41/55 µg/m3 인 정상 프레임 (사양서 I2C 표 p.20–21 의 모양).
// - Nano 33 IoT 가속도계(LSM6DSOX, 0x6A): WHO_AM_I 0x6C, 늘 새 값 있음, x·y 0 · z 는 fake::board().accelZ(g) (±16g 0.488 mg/LSB).
// 그 밖의 주소는 PM2008M 처럼 답한다 (예전 가짜와 같다).
#pragma once

#include "Arduino.h"

class FakeWire {
 public:
  void begin(int, int) {}
  void begin() {}
  void setClock(uint32_t) {}
  void beginTransmission(uint8_t) { wroteReg_ = false; }
  size_t write(uint8_t value) {
    if (!wroteReg_) reg_ = value;   // 첫 바이트는 레지스터 주소, 그 뒤는 쓰는 값(무시)
    wroteReg_ = true;
    return 1;
  }
  uint8_t endTransmission(bool = true) { return 0; }
  uint8_t requestFrom(uint8_t addr, uint8_t n) {
    if (addr == IMU_ADDR) {
      fillImu();
    } else {
      fillPmFrame();
    }
    pos_ = 0;
    len_ = n < FRAME_LEN ? n : (uint8_t)FRAME_LEN;
    return len_;
  }
  int available() { return len_ - pos_; }
  int read() { return pos_ < len_ ? frame_[pos_++] : -1; }

 private:
  enum { FRAME_LEN = 32, STATUS_STABLE = 0x80 };
  static const uint8_t IMU_ADDR = 0x6A;
  static const uint8_t IMU_WHO_AM_I = 0x0F;
  static const uint8_t IMU_WHO_LSM6DSOX = 0x6C;
  static const uint8_t IMU_STATUS = 0x1E;
  static const uint8_t IMU_STATUS_NEW_ACCEL = 0x01;
  static const uint8_t IMU_OUTX_L = 0x28;
  uint8_t frame_[FRAME_LEN];
  uint8_t pos_ = 0;
  uint8_t len_ = 0;
  uint8_t reg_ = 0;
  bool wroteReg_ = false;

  void putBe16(uint8_t at, uint16_t v) {
    frame_[at] = (uint8_t)(v >> 8);
    frame_[at + 1] = (uint8_t)v;
  }

  // reg_ 부터 차례로 (주소 자동 증가)
  void fillImu() {
    const float G_PER_LSB_16G = 0.000488f;
    const int16_t z = (int16_t)lroundf(fake::board().accelZ / G_PER_LSB_16G);
    for (uint8_t i = 0; i < FRAME_LEN; i++) {
      const uint8_t reg = (uint8_t)(reg_ + i);
      uint8_t v = 0;
      if (reg == IMU_WHO_AM_I) v = IMU_WHO_LSM6DSOX;
      if (reg == IMU_STATUS) v = IMU_STATUS_NEW_ACCEL;
      if (reg == IMU_OUTX_L + 4) v = (uint8_t)((uint16_t)z & 0xFF);
      if (reg == IMU_OUTX_L + 5) v = (uint8_t)((uint16_t)z >> 8);
      frame_[i] = v;
    }
  }

  void fillPmFrame() {
    for (uint8_t i = 0; i < FRAME_LEN; i++) frame_[i] = 0;
    frame_[0] = 0x16;   // 머리
    frame_[1] = 0x20;   // 길이
    frame_[2] = STATUS_STABLE;
    putBe16(7, 20);     // PM1.0
    putBe16(9, 41);     // PM2.5
    putBe16(11, 55);    // PM10
    uint8_t x = 0;
    for (uint8_t i = 0; i < FRAME_LEN - 1; i++) x ^= frame_[i];
    frame_[FRAME_LEN - 1] = x;
  }
};

static FakeWire Wire;
