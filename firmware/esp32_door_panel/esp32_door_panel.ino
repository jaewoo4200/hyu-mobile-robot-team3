// 하원 후 할 일 퀘스트 Temi · 현관/주방 안전문 리드 스위치 패널 펌웨어 (+선택: ADXL345 충격 감지)
//
// 대상 보드 : ESP32 Dev Module (보드 패키지 "esp32 by Espressif Systems", 2.x/3.x/4.x)
// 라이브러리: 없음 (WiFi, HTTPClient, Wire 는 보드 패키지 내장)
// 상태     : 컴파일 확인(2026-12-01, esp32 4.0.0, 기본·USE_ADXL345, Wi-Fi 한 망 · 두 망. 2026-12-08 서버 못 닿음 망 바꾸기 뒤 다시)
//            · 가짜 보드 시험(firmware/tests) · 실물 미검증
//            (두 Wi-Fi 고르기 — 스캔 · 핫스팟 연결 · 망 바꾸기 · 서버 못 닿음으로 바꾸기 — 도 보드에서는 미검증)
//            (문 패널은 d1_door_env_panel 이 SPEC 20.10 의 기본안 — 같은 door_id 를 두 보드가 같이 보내지 않게 하나만 켠다)
//
// 배선
//   리드 스위치(현관)   한쪽 -> GPIO 32, 다른쪽 -> GND   (INPUT_PULLUP)
//   리드 스위치(주방)   한쪽 -> GPIO 33, 다른쪽 -> GND
//   열림 극성은 문마다 DOOR_*_OPEN_LEVEL (기본 HIGH = 자석 가까우면 LOW 닫힘·멀면 HIGH 열림). 5C-38 은 자석 시험으로 정한다.
//   (선택) ADXL345 I2C  VCC -> 3V3, GND -> GND, SDA -> GPIO 21, SCL -> GPIO 22, CS -> 3V3, SDO -> GND(주소 0x53)
//
// 동작
//   - 두 문을 디바운스(60ms)해서 상태가 바뀌면 POST {SERVER_URL}/api/device/door
//     body {"door_id":"entrance"|"kitchen","open":true|false}, 헤더 X-Device-Token
//     부팅 직후에도 현재 상태를 한 번 보낸다(서버가 초기 상태를 알 수 있게).
//     두 문 모두 바뀌지 않아도 DOOR_RESYNC_MS(60초)마다 지금 상태를 다시 보낸다 — 서버가 다시 켜지거나 리셋돼(/api/reset)
//     문 상태를 잊어도 1분 안에 다시 안다. 현관은 다시 보내지 않는다(서버가 같은 "열림"을 또 받으면 아이 인사를 다시 시작한다).
//   - USE_ADXL345 정의 시 |a| - 1g > IMPACT_THRESHOLD_G 이면 POST /api/device/impact {"g": 2.31}
//   - 전송 실패 처리: 문은 "문별 마지막 상태 1건"만 미전송(dirty)으로 들고 있다가 재시도한다.
//     (오래된 상태가 최신 상태 뒤에 전송되어 안전문 오버레이를 거꾸로 뒤집는 일이 없도록, 항상 현재 d.open 을 보낸다.)
//     충격은 작은 링버퍼(IMPACT_QUEUE_SIZE)에 순서대로 보관한다.
//     재시도 주기는 연속 실패 횟수에 따라 RETRY_INTERVAL_MS 부터 2배씩 늘려 RETRY_MAX_INTERVAL_MS 까지(백오프).
//   - Wi-Fi: 두 개까지(1번 WIFI_SSID+SERVER_URL, 2번 WIFI2_SSID+SERVER2_URL, 2번은 선택) — wifi_multi.h.
//     부팅 때 한 번 스캔해 보이는 망을 모두 찍고 1번이 보이면 1번·아니면 2번에 붙어, 붙은 망과 짝인 서버로 보낸다.
//     setup() 에서만 (스캔 포함) 최대 8초 블로킹 대기. loop() 에서는 끊김을 보면 WIFI_RETRY_MS 마다
//     WiFi.reconnect() 를 한 번 부르고 바로 돌아온다(문 폴링이 멈추지 않음). 코어의 자동 재접속도 켜 둔다.
//     한 망에서 연속 2번 못 붙으면 다른 망으로 begin 한다.
//     (2026-12-08, 두 망일 때만) Wi-Fi 는 붙었는데 서버에 연결부터 안 되는 요청(HTTPC_ERROR_* 음수)이 연속 SERVER_FAIL_SWITCH(3)번이고
//     처음 못 닿은 지 NET_MIN_DWELL_MS(60초)가 지나도록 한 번도 안 닿았으면(그 망에 붙은 지도 60초) 다른 망으로 바꾼다 —
//     서버를 몇 초 다시 켜는 동안의 실패로는 바꾸지 않는다. HTTP 상태(4xx·5xx 포함)를 받으면 닿은 것.
//     바꾼 뒤 밀린 문 상태·충격 큐를 새 망의 서버로 바로 보낸다. 요청이 1분 없으면 GET /api/health 로 확인(최대 1.5초 멈춤).
//   - HTTP 는 연결 타임아웃과 읽기 타임아웃을 모두 HTTP_TIMEOUT_MS 로 둔다. 그래도 서버가 응답하지 않으면
//     한 번의 전송이 최대 HTTP_TIMEOUT_MS 동안 loop 를 막으므로, 백오프로 그 횟수를 줄인다.

#include <Arduino.h>
#include <WiFi.h>
#include <HTTPClient.h>
#include "config.h"
#include "wifi_multi.h"

#ifdef USE_ADXL345
#include <Wire.h>
#endif

// config.h 에 없을 때의 기본값 (이전 config.h 와의 호환)
#ifndef RETRY_MAX_INTERVAL_MS
#define RETRY_MAX_INTERVAL_MS 30000
#endif
#ifndef IMPACT_QUEUE_SIZE
#define IMPACT_QUEUE_SIZE 4
#endif
#ifndef WIFI_BOOT_WAIT_MS
#define WIFI_BOOT_WAIT_MS 8000
#endif
#ifndef DOOR_RESYNC_MS
#define DOOR_RESYNC_MS 60000
#endif
// 예전 config.h 에는 열림 극성이 없다 — 예전 동작(열림 = HIGH)을 그대로 둔다.
#ifndef DOOR_ENTRANCE_OPEN_LEVEL
#define DOOR_ENTRANCE_OPEN_LEVEL HIGH
#endif
#ifndef DOOR_KITCHEN_OPEN_LEVEL
#define DOOR_KITCHEN_OPEN_LEVEL HIGH
#endif

// ---- 문 상태 ----
struct DoorState {
  const char *id;
  uint8_t pin;
  uint8_t openLevel;     // 문이 열렸을 때 핀 값 (HIGH/LOW)
  bool resync;           // 바뀌지 않아도 DOOR_RESYNC_MS 마다 지금 상태를 다시 보냄 (서버 재시작·리셋 뒤 복구)
  bool open;             // 디바운스가 끝난 현재 상태 (서버에 보낼 값)
  bool rawLast;          // 마지막 raw 읽기 (true=open)
  unsigned long rawChangedMs;
  bool reported;         // 부팅 후 최초 보고 여부
  bool dirty;            // 서버에 아직 못 보낸 변화가 있음 (항상 최신 open 값을 보냄)
};

// 현관은 다시 보내지 않는다: 서버(h_door)가 같은 "열림"을 또 받으면 아이 인사를 다시 시작하고 기록을 남긴다.
// 주방은 다시 보낸다: 서버(rules.kitchen_door)는 바뀔 때만 움직이므로 같은 값은 아무 일도 하지 않는다.
DoorState doors[2] = {
  { "entrance", DOOR_ENTRANCE_PIN, DOOR_ENTRANCE_OPEN_LEVEL, true,  false, false, 0, false, false },
  { "kitchen",  DOOR_KITCHEN_PIN,  DOOR_KITCHEN_OPEN_LEVEL,  true,  false, false, 0, false, false },
};
unsigned long doorResyncNextMs = 0;

// ---- 충격 이벤트 링버퍼 (순서 보존) ----
struct ImpactEvent {
  bool  valid = false;
  float g = 0.0f;
};
ImpactEvent impactQueue[IMPACT_QUEUE_SIZE];
uint8_t impactHead = 0;   // 가장 오래된 항목
uint8_t impactCount = 0;

// ---- 전송 백오프 (전역: 서버가 죽었으면 모든 전송이 같이 실패하므로 한 번만 기다린다) ----
uint8_t       failStreak = 0;       // 연속 실패 횟수
unsigned long nextTryMs = 0;        // 이 시각 전에는 전송을 시도하지 않음

#ifdef USE_ADXL345
unsigned long lastSampleMs = 0;
unsigned long lastImpactMs = 0;
bool adxlReady = false;
#endif

// ---- 프로토타입 ----
void wifiBootConnect();
void wifiTick(unsigned long now);
bool postJson(const String &path, const String &body);
bool canTryNow(unsigned long now);
void noteResult(bool ok, unsigned long now);
void flushPending(unsigned long now);
void markDoorDirty(DoorState &d);
void doorResyncTick(unsigned long now);
String doorBody(const DoorState &d);
bool readDoorOpen(const DoorState &d);
void pollDoors(unsigned long now);
void impactPush(float g);
#ifdef USE_ADXL345
bool adxlInit();
bool adxlReadG(float &ax, float &ay, float &az);
void pollImpact(unsigned long now);
#endif

void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.println();
  Serial.printf("[door_panel] 시작. 현관=GPIO%d(열림=%s) 주방=GPIO%d(열림=%s) 디바운스 %dms\n",
                DOOR_ENTRANCE_PIN, DOOR_ENTRANCE_OPEN_LEVEL == HIGH ? "HIGH" : "LOW",
                DOOR_KITCHEN_PIN, DOOR_KITCHEN_OPEN_LEVEL == HIGH ? "HIGH" : "LOW", DEBOUNCE_MS);

  for (auto &d : doors) {
    pinMode(d.pin, INPUT_PULLUP);
    d.rawLast = readDoorOpen(d);
    d.open = d.rawLast;
    d.rawChangedMs = millis();
  }
  doorResyncNextMs = millis() + DOOR_RESYNC_MS;

#ifdef USE_ADXL345
  Wire.begin(21, 22);
  adxlReady = adxlInit();
  Serial.printf("[door_panel] ADXL345 %s (임계 %.2fg, 미검증)\n",
                adxlReady ? "초기화 OK" : "응답 없음: 배선/주소 확인", IMPACT_THRESHOLD_G);
#endif

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  wifiBootConnect();
}

void loop() {
  const unsigned long now = millis();

  wifiTick(now);          // 블로킹 없음
  pollDoors(now);
  doorResyncTick(now);

#ifdef USE_ADXL345
  if (adxlReady) pollImpact(now);
#endif

  flushPending(now);      // dirty 문 / 충격 큐를 백오프 규칙에 따라 전송
  wifimulti::probeIfIdle("[door_panel] ", millis());   // 두 망일 때만: 1분 동안 요청이 없었으면 서버 확인 (문 다시 보내기가 있어 거의 안 나감)

  delay(5);
}

// ---------------------------------------------------------------------------
// 문 폴링
// ---------------------------------------------------------------------------
// 문마다 열림 극성(openLevel)이 다를 수 있다 — 5C-38 처럼 판매처 자료가 엇갈리는 스위치는 자석 시험으로 정한다.
bool readDoorOpen(const DoorState &d) {
  return digitalRead(d.pin) == d.openLevel;
}

void pollDoors(unsigned long now) {
  for (auto &d : doors) {
    const bool raw = readDoorOpen(d);
    if (raw != d.rawLast) {
      d.rawLast = raw;
      d.rawChangedMs = now;
    }
    const bool stable = (now - d.rawChangedMs >= DEBOUNCE_MS);
    if (!d.reported && stable) {
      // 부팅 후 첫 보고: 현재 안정된 상태를 그대로 보낸다.
      d.open = raw;
      d.reported = true;
      markDoorDirty(d);
    } else if (d.reported && stable && raw != d.open) {
      d.open = raw;
      markDoorDirty(d);
    }
  }
}

// 문 변화를 "미전송" 으로 표시만 한다. 실제 전송은 flushPending 이 하며 그때의 최신 d.open 을 보낸다.
// 따라서 전송 실패 중에 열림→닫힘→열림 이 일어나도 마지막 상태 1건만 나간다.
void markDoorDirty(DoorState &d) {
  Serial.printf("[door_panel] 문 %s -> %s (핀 %s)\n", d.id, d.open ? "열림" : "닫힘",
                digitalRead(d.pin) == HIGH ? "HIGH" : "LOW");
  d.dirty = true;
}

// DOOR_RESYNC_MS 마다 resync 문을 "미전송"으로 표시한다(보낼 때의 최신 d.open 을 보냄). 서버가 문 상태를 잊었어도
// 문을 여닫지 않고 다시 알게 한다. 시리얼이 넘치지 않게 markDoorDirty 는 부르지 않는다(POST 줄만 남음).
void doorResyncTick(unsigned long now) {
  if ((long)(now - doorResyncNextMs) < 0) return;   // unsigned 차이로 millis() 넘침을 견딘다
  doorResyncNextMs = now + DOOR_RESYNC_MS;
  for (auto &d : doors) {
    if (d.resync && d.reported) d.dirty = true;
  }
}

String doorBody(const DoorState &d) {
  String body = "{\"door_id\":\"";
  body += d.id;
  body += "\",\"open\":";
  body += d.open ? "true" : "false";
  body += "}";
  return body;
}

// ---------------------------------------------------------------------------
// 충격 큐
// ---------------------------------------------------------------------------
void impactPush(float g) {
  if (impactCount == IMPACT_QUEUE_SIZE) {
    // 가득 차면 가장 오래된 것을 버린다(서버는 10분 창 횟수만 보므로 오래된 1건 유실은 허용).
    Serial.printf("[door_panel] 충격 큐 가득 참, 가장 오래된 %.2fg 버림\n", impactQueue[impactHead].g);
    impactQueue[impactHead].valid = false;
    impactHead = (impactHead + 1) % IMPACT_QUEUE_SIZE;
    impactCount--;
  }
  const uint8_t tail = (impactHead + impactCount) % IMPACT_QUEUE_SIZE;
  impactQueue[tail].valid = true;
  impactQueue[tail].g = g;
  impactCount++;
}

// ---------------------------------------------------------------------------
// 전송 (백오프 포함)
// ---------------------------------------------------------------------------
bool canTryNow(unsigned long now) {
  if (WiFi.status() != WL_CONNECTED) return false;
  // unsigned 비교로 millis() 오버플로를 견딘다.
  return (long)(now - nextTryMs) >= 0;
}

void noteResult(bool ok, unsigned long now) {
  if (ok) {
    if (failStreak > 0) Serial.println("[door_panel] 전송 복구, 백오프 해제");
    failStreak = 0;
    nextTryMs = now;
    return;
  }
  if (failStreak < 16) failStreak++;
  unsigned long wait = (unsigned long)RETRY_INTERVAL_MS;
  for (uint8_t i = 1; i < failStreak && wait < (unsigned long)RETRY_MAX_INTERVAL_MS; i++) wait *= 2;
  if (wait > (unsigned long)RETRY_MAX_INTERVAL_MS) wait = RETRY_MAX_INTERVAL_MS;
  nextTryMs = now + wait;
  Serial.printf("[door_panel] 전송 실패 %d회, %lums 후 재시도\n", failStreak, wait);
}

// dirty 문을 먼저(안전 규칙이 걸린 이벤트), 그 다음 충격 큐를 순서대로 보낸다.
// 한 번의 loop 에서 실패가 나면 바로 멈추고 백오프가 끝날 때까지 기다린다.
void flushPending(unsigned long now) {
  if (!canTryNow(now)) return;

  for (auto &d : doors) {
    if (!d.dirty) continue;
    const bool wasOpen = d.open;
    const bool ok = postJson("/api/device/door", doorBody(d));
    noteResult(ok, millis());
    if (!ok) return;
    // 전송 중(블로킹 구간)에 문 상태가 바뀌지 않았을 때만 dirty 해제
    if (d.open == wasOpen) d.dirty = false;
  }

  while (impactCount > 0) {
    ImpactEvent &ev = impactQueue[impactHead];
    if (ev.valid) {
      String body = "{\"g\":";
      body += String(ev.g, 2);
      body += "}";
      const bool ok = postJson("/api/device/impact", body);
      noteResult(ok, millis());
      if (!ok) return;
      ev.valid = false;
    }
    impactHead = (impactHead + 1) % IMPACT_QUEUE_SIZE;
    impactCount--;
  }
}

bool postJson(const String &path, const String &body) {
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("[door_panel] Wi-Fi 없음, 전송 보류");
    return false;
  }
  HTTPClient http;
  http.setConnectTimeout(HTTP_TIMEOUT_MS);   // TCP 연결 타임아웃 (기본 5초 → 설정값)
  http.setTimeout(HTTP_TIMEOUT_MS);          // 응답 읽기 타임아웃
  const String url = String(wifimulti::activeServer()) + path;   // 붙은 망과 짝인 서버
  if (!http.begin(url)) {
    Serial.println("[door_panel] http.begin 실패");
    return false;
  }
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-Token", DEVICE_TOKEN);
  const int code = http.POST(body);
  const bool ok = (code >= 200 && code < 300);
  Serial.printf("[door_panel] POST %s %s -> %d %s ", url.c_str(), body.c_str(), code,
                ok ? "OK" : http.errorToString(code).c_str());
  wifimulti::finishRequestLine("[door_panel] ", code, millis());   // 줄 끝 "(Wi-Fi n번)" · 두 망이면 서버에 닿았는지 셈
  http.end();
  return ok;
}

// ---------------------------------------------------------------------------
// Wi-Fi (두 망 고르기는 wifi_multi.h)
// ---------------------------------------------------------------------------
// 부팅 시 1회만: 스캔 → 고르기 → 블로킹 대기 (스캔 포함 최대 WIFI_BOOT_WAIT_MS). 그 뒤의 재접속은 wifiTick 이 비블로킹으로 처리한다.
void wifiBootConnect() {
  wifimulti::bootConnect("[door_panel] ", WIFI_BOOT_WAIT_MS);
}

// loop 마다 호출. 끊김을 발견하면 WIFI_RETRY_MS 마다 reconnect()(또는 다른 망으로 begin)를 한 번만 부르고 즉시 돌아온다.
// (코어의 setAutoReconnect 가 먼저 복구하면 그대로 두고, 오래 못 붙을 때만 한 번씩 찔러 준다.)
void wifiTick(unsigned long now) {
  if (!wifimulti::tick("[door_panel] ", now, WIFI_RETRY_MS)) return;
  failStreak = 0;        // 네트워크가 돌아왔으니 백오프도 초기화
  nextTryMs = now;
}

#ifdef USE_ADXL345
// ADXL345 레지스터 (데이터시트 기준)
constexpr uint8_t ADXL_REG_DEVID       = 0x00;  // 응답 0xE5
constexpr uint8_t ADXL_REG_BW_RATE     = 0x2C;
constexpr uint8_t ADXL_REG_POWER_CTL   = 0x2D;
constexpr uint8_t ADXL_REG_DATA_FORMAT = 0x31;
constexpr uint8_t ADXL_REG_DATAX0      = 0x32;

static bool adxlWrite(uint8_t reg, uint8_t value) {
  Wire.beginTransmission(ADXL345_ADDR);
  Wire.write(reg);
  Wire.write(value);
  return Wire.endTransmission() == 0;
}

bool adxlInit() {
  Wire.beginTransmission(ADXL345_ADDR);
  Wire.write(ADXL_REG_DEVID);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom((uint8_t)ADXL345_ADDR, (uint8_t)1) != 1) return false;
  const uint8_t devid = Wire.read();
  if (devid != 0xE5) {
    Serial.printf("[door_panel] ADXL345 DEVID=0x%02X (기대 0xE5)\n", devid);
    return false;
  }
  bool ok = true;
  ok &= adxlWrite(ADXL_REG_BW_RATE, 0x0A);      // 100Hz
  ok &= adxlWrite(ADXL_REG_DATA_FORMAT, 0x0B);  // FULL_RES, ±16g → 4mg/LSB
  ok &= adxlWrite(ADXL_REG_POWER_CTL, 0x08);    // 측정 모드
  return ok;
}

bool adxlReadG(float &ax, float &ay, float &az) {
  Wire.beginTransmission(ADXL345_ADDR);
  Wire.write(ADXL_REG_DATAX0);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom((uint8_t)ADXL345_ADDR, (uint8_t)6) != 6) return false;
  uint8_t b[6];
  for (int i = 0; i < 6; i++) b[i] = Wire.read();
  const int16_t rx = (int16_t)((b[1] << 8) | b[0]);
  const int16_t ry = (int16_t)((b[3] << 8) | b[2]);
  const int16_t rz = (int16_t)((b[5] << 8) | b[4]);
  ax = rx * 0.004f;
  ay = ry * 0.004f;
  az = rz * 0.004f;
  return true;
}

void pollImpact(unsigned long now) {
  if (now - lastSampleMs < IMPACT_SAMPLE_MS) return;
  lastSampleMs = now;
  float ax, ay, az;
  if (!adxlReadG(ax, ay, az)) return;
  const float mag = sqrtf(ax * ax + ay * ay + az * az);
  const float excess = fabsf(mag - 1.0f);   // 중력 1g 를 뺀 충격 크기
  if (excess > IMPACT_THRESHOLD_G && now - lastImpactMs >= IMPACT_COOLDOWN_MS) {
    lastImpactMs = now;
    Serial.printf("[door_panel] 충격 감지 |a|=%.2fg (초과 %.2fg)\n", mag, excess);
    impactPush(mag);   // flushPending 이 순서대로 보낸다
  }
}
#endif
