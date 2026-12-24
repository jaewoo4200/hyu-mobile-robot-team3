// POST /api/device/env 본문 만들기 (SPEC 20.2) — 순수 코드라 노트북에서 시험한다(firmware/tests).
// {"device_id":"panel1","pm25":41,"pm10":55,"pm1":30,"temp":23.4,"hum":41.0}
// 온습도는 값이 있고 서버가 받는 범위(temp −20~60, hum 0~100) 안일 때만 넣는다 — 없거나 NaN·범위 밖이면 뺀다.
#pragma once

#include <math.h>
#include <stddef.h>
#include <stdio.h>

#include "pm2008m.h"

namespace envjson {

const float TEMP_MIN_C = -20.0f;
const float TEMP_MAX_C = 60.0f;
const float HUM_MIN_PCT = 0.0f;
const float HUM_MAX_PCT = 100.0f;
const size_t FIELD_BUF_LEN = 24;

inline bool tempValid(float t) {
  return !isnan(t) && t >= TEMP_MIN_C && t <= TEMP_MAX_C;
}

inline bool humValid(float h) {
  return !isnan(h) && h >= HUM_MIN_PCT && h <= HUM_MAX_PCT;
}

// ,"key":23.4 꼴. 소수 첫째 자리까지 정수로 만든다(printf 의 %f 지원이 보드마다 달라서 쓰지 않는다).
inline void formatTenthsField(char *buf, size_t cap, const char *key, float v) {
  long tenths = lroundf(v * 10.0f);
  const char *sign = tenths < 0 ? "-" : "";
  if (tenths < 0) tenths = -tenths;
  snprintf(buf, cap, ",\"%s\":%s%ld.%ld", key, sign, tenths / 10, tenths % 10);
}

// 본문을 buf 에 쓰고 길이를 돌려준다. 자리가 모자라면 -1.
inline int format(char *buf, size_t cap, const char *deviceId, const pm2008m::Values &pm, float temp, float hum) {
  char tempField[FIELD_BUF_LEN] = "";
  char humField[FIELD_BUF_LEN] = "";
  if (tempValid(temp)) formatTenthsField(tempField, sizeof(tempField), "temp", temp);
  if (humValid(hum)) formatTenthsField(humField, sizeof(humField), "hum", hum);
  const int n = snprintf(buf, cap, "{\"device_id\":\"%s\",\"pm25\":%u,\"pm10\":%u,\"pm1\":%u%s%s}",
                         deviceId, (unsigned)pm.pm25, (unsigned)pm.pm10, (unsigned)pm.pm1, tempField, humField);
  if (n < 0 || (size_t)n >= cap) return -1;
  return n;
}

}  // namespace envjson
