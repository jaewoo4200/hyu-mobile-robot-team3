// 호스트 시험용 SHT31 — 응답 없는 센서(온습도 없이 보내는 경로)를 흉내 낸다.
#pragma once

#include "Arduino.h"

class Adafruit_SHT31 {
 public:
  bool begin(uint8_t) { return false; }
  bool readBoth(float *, float *) { return false; }
};
