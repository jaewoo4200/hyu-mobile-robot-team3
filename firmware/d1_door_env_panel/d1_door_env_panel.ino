// 하원 후 할 일 퀘스트 Temi · 문 2개 + 방 공기(PM2008M 미세먼지 · SHT31 온습도) 패널 펌웨어 (SPEC 20.2 · 20.10)
//
// 대상 보드 : LOLIN(WeMos) D1 R1 (ESP8266) — 보드 패키지 "esp8266 by ESP8266 Community" 3.1.x, FQBN esp8266:esp8266:d1
// 라이브러리: Adafruit SHT31 Library (+ Adafruit BusIO) — USE_SHT31 일 때만.
//             ESP8266WiFi · ESP8266HTTPClient · Wire · SoftwareSerial 은 보드 패키지에 들어 있다.
// 상태     : 컴파일 확인(2026-12-01, esp8266 3.1.2, I2C · PM_USE_UART 둘 다, Wi-Fi 한 망 · 두 망. 2026-12-08 서버 못 닿음 망 바꾸기 뒤 다시)
//            · 가짜 보드 시험(firmware/tests) · 실물 미검증(부품 미도착). 두 Wi-Fi 고르기(스캔 · 핫스팟 연결 · 망 바꾸기 ·
//            서버 못 닿음으로 바꾸기)도 보드에서는 미검증.
//
// 배선 (코드에는 GPIO 번호. 보드 글자·PM2008M 핀 번호는 README) — GPIO0·2·15(부팅 핀)·1·3(USB 시리얼)은 쓰지 않는다
//   리드 스위치(현관)  한쪽 -> GPIO14, 다른쪽 -> GND   (INPUT_PULLUP)
//   리드 스위치(주방)  한쪽 -> GPIO12, 다른쪽 -> GND
//   I2C               SDA -> GPIO4, SCL -> GPIO5 (100kHz) — PM2008M(0x28)과 SHT31(0x45)이 같이 쓴다
//   PM2008M           8번 5V, 7번 GND, 2번 CTL -> GND(I2C), 4번 SCL, 5번 SDA
//                     (PM_USE_UART: CTL 은 띄움, 4번 TXD -> GPIO13, 5번 RXD <- GPIO16, 9600 8N1)
//   SHT31(SEN0331)    VCC -> 3V3 (5V 금지: 풀업이 ESP8266 핀에 5V 를 건다), GND, SDA, SCL
//
// 동작
//   - 문: 60ms 디바운스, 바뀌면 POST {SERVER_URL}/api/device/door {"door_id":"entrance"|"kitchen","open":bool}.
//     부팅 직후 현재 상태를 한 번 보낸다. 문마다 DOOR_*_OPEN_LEVEL 로 열림 극성을 정한다(자석 시험으로 확인).
//     두 문 모두 바뀌지 않아도 DOOR_RESYNC_MS(60초)마다 지금 상태를 다시 보낸다 — 서버가 다시 켜지거나 리셋돼(/api/reset)
//     문 상태를 잊어도 문을 여닫지 않고 1분 안에 다시 안다. 현관은 다시 보내지 않는다(서버가 같은 "열림"을 또 받으면 아이 인사를 다시 시작한다).
//   - 방 공기: 켜고 10초 뒤부터 3초마다 PM2008M 을 읽어 검사를 통과한 값만 최근 3개 중앙값에 넣는다.
//     30초마다 정상 PM 값이 있을 때만 POST /api/device/env {"device_id","pm25","pm10","pm1","temp"?,"hum"?}.
//     온습도는 SHT31 이 없거나 값이 이상하면 뺀다. 데워지는 중·센서 이상이면 아무것도 보내지 않는다(서버가 stale 로 본다).
//   - 전송 실패: 문은 esp32_door_panel 과 같다. "문별 마지막 상태 1건"만 미전송(dirty)으로 들고 있다가 보낼 때의 최신 값을 보낸다.
//     재시도 간격 3초부터 2배씩 30초까지(백오프).
//     방 공기는 "보낼 것 있음" 표시만 두고 보낼 때의 최신 중앙값을 보낸다. 실패하면(4xx·5xx·연결 실패·시간 초과 모두) 그 값만 버리고
//     30초 뒤 새 값을 보낸다 — 문 백오프에 넣지 않으므로 공기만 실패하는 동안에도 문 전송이 늦어지지 않는다.
//     문이 백오프 중(서버가 죽었을 때)이면 공기도 그동안 보내지 않는다.
//   - Wi-Fi: 두 개까지(1번 WIFI_SSID+SERVER_URL, 2번 WIFI2_SSID+SERVER2_URL, 2번은 선택) — wifi_multi.h.
//     부팅 때 한 번 스캔해 보이는 망을 모두 찍고 1번이 보이면 1번·아니면 2번에 붙어, 붙은 망과 짝인 서버로 보낸다.
//     setup() 에서만 (스캔 포함) 최대 8초 기다리고, 그 뒤 끊기면 WIFI_RETRY_MS 마다 reconnect() 만 부르고 바로 돌아온다.
//     한 망에서 연속 2번 못 붙으면 다른 망으로 begin 한다.
//     (2026-12-08, 두 망일 때만) Wi-Fi 는 붙었는데 서버에 연결부터 안 되는 요청(HTTPC_ERROR_* 음수)이 연속 SERVER_FAIL_SWITCH(3)번이고
//     처음 못 닿은 지 NET_MIN_DWELL_MS(60초)가 지나도록 한 번도 안 닿았으면(그 망에 붙은 지도 60초) 다른 망으로 바꾼다 —
//     서버를 몇 초 다시 켜는 동안의 실패로는 바꾸지 않는다. HTTP 상태(4xx·5xx 포함)를 받으면 닿은 것.
//     바꾼 뒤 밀린 문 상태를 새 망의 서버로 바로 보낸다. 요청이 1분 없으면 GET /api/health 로 확인(최대 1.5초 멈춤).
//   - 모든 요청에 X-Device-Token 헤더. 토큰 값은 시리얼에 찍지 않는다.

#include <Arduino.h>
#include <ESP8266WiFi.h>
#include <ESP8266HTTPClient.h>
#include <Wire.h>
#include "config.h"
#include "wifi_multi.h"
#include "pm2008m.h"
#include "env_json.h"

#ifdef PM_USE_UART
#include <SoftwareSerial.h>
#endif
#ifdef USE_SHT31
#include <Adafruit_SHT31.h>
#endif

#define LOG_TAG "[d1_panel] "

const int PM_UART_RX_BUF = 128;    // 답 한 프레임(56바이트)이 넉넉히 들어가게
const size_t ENV_BODY_LEN = 160;
const uint8_t MAX_FAIL_STREAK = 16;

// 예전 config.h 에는 문 다시 보내기 간격이 없다
#ifndef DOOR_RESYNC_MS
#define DOOR_RESYNC_MS 60000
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
  bool reported;         // 부팅 후 첫 보고 여부
  bool dirty;            // 서버에 아직 못 보낸 변화가 있음 (항상 최신 open 값을 보냄)
};

// 이 보드가 맡는 문·센서 (2026-12-15: 현관 보드와 주방·공기 보드를 따로 쓸 때). 기본은 모두 켬(한 보드에 다).
// 맡지 않는 문은 보고하지 않는다 — 빈 핀은 늘 "닫힘"으로 읽혀, 다른 보드가 보낸 주방 "열림"을 60초 다시 보내기로 덮어쓰게 된다.
#ifndef USE_DOOR_ENTRANCE
#define USE_DOOR_ENTRANCE 1
#endif
#ifndef USE_DOOR_KITCHEN
#define USE_DOOR_KITCHEN 1
#endif
#ifndef USE_PM2008M
#define USE_PM2008M 1        // 0 이면 미세먼지를 읽지 않고 방 공기(env)도 보내지 않는다 (서버는 pm 값이 있어야 받는다)
#endif
#if !USE_DOOR_ENTRANCE && !USE_DOOR_KITCHEN
#error "문을 하나도 맡지 않는 보드는 이 스케치로 만들지 않는다 (USE_DOOR_ENTRANCE · USE_DOOR_KITCHEN 중 하나는 1)"
#endif

// 두 문 모두 바뀌지 않아도 DOOR_RESYNC_MS 마다 다시 보낸다 — 서버(h_door·rules.kitchen_door)는 바뀔 때만 움직인다.
DoorState doors[] = {
#if USE_DOOR_ENTRANCE
  { "entrance", DOOR_ENTRANCE_PIN, DOOR_ENTRANCE_OPEN_LEVEL, true,  false, false, 0, false, false },
#endif
#if USE_DOOR_KITCHEN
  { "kitchen",  DOOR_KITCHEN_PIN,  DOOR_KITCHEN_OPEN_LEVEL,  true,  false, false, 0, false, false },
#endif
};
unsigned long doorResyncNextMs = 0;

// ---- 방 공기 ----
pm2008m::Window pmWindow;
unsigned long pmNextReadMs = 0;
pm2008m::Result pmLastResult = pm2008m::RESULT_OK;
bool pmEverRead = false;
unsigned long envNextMs = 0;
bool envDue = false;       // 보낼 방 공기 값이 있음 (보낼 때의 최신 중앙값을 보냄)

#ifdef PM_USE_UART
SoftwareSerial pmSerial;
pm2008m::UartAssembler pmAssembler;
#endif
#ifdef USE_SHT31
Adafruit_SHT31 sht;
bool shtReady = false;
#endif

// ---- 문 전송 백오프 (서버가 죽었으면 공기도 같이 기다린다. 공기 실패는 여기에 넣지 않는다 — flushEnv) ----
uint8_t failStreak = 0;
unsigned long nextTryMs = 0;

// ---- 프로토타입 ----
bool readDoorOpen(const DoorState &d);
void pollDoors(unsigned long now);
void markDoorDirty(DoorState &d);
void doorResyncTick(unsigned long now);
String doorBody(const DoorState &d);
void pmBegin();
void pmPoll(unsigned long now);
void pmAccept(pm2008m::Result r, const pm2008m::Values &v, unsigned long now);
bool pmDue(unsigned long now);
void shtBegin();
void readTempHum(float &temp, float &hum);
void envTick(unsigned long now);
bool buildEnvBody(char *buf, size_t cap, unsigned long now);
bool canTryNow(unsigned long now);
void noteResult(bool ok, unsigned long now);
bool flushDoors();
void flushEnv();
void flushPending(unsigned long now);
int postJson(const char *path, const String &body);
bool httpOk(int code);
bool httpRejected(int code);
void wifiBootConnect();
void wifiTick(unsigned long now);

void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.println();
  Serial.printf(LOG_TAG "시작 (%s). 디바운스 %dms · 미세먼지 %s\n", DEVICE_ID, DEBOUNCE_MS, USE_PM2008M ? "켬" : "끔");
  for (auto &d : doors) {
    Serial.printf(LOG_TAG "  문 %s = GPIO%d (열림=%s)\n", d.id, d.pin, d.openLevel == HIGH ? "HIGH" : "LOW");
  }

  for (auto &d : doors) {
    pinMode(d.pin, INPUT_PULLUP);
    d.rawLast = readDoorOpen(d);
    d.open = d.rawLast;
    d.rawChangedMs = millis();
  }
  doorResyncNextMs = millis() + DOOR_RESYNC_MS;

  Wire.begin(I2C_SDA_PIN, I2C_SCL_PIN);
  shtBegin();                      // Adafruit 라이브러리가 Wire.begin() 을 다시 부르므로 클럭은 그 뒤에 맞춘다
  Wire.setClock(I2C_CLOCK_HZ);
#if USE_PM2008M
  pmBegin();
#endif
  envNextMs = millis() + ENV_SEND_INTERVAL_MS;

  WiFi.persistent(false);          // 부팅마다 플래시에 Wi-Fi 설정을 다시 쓰지 않게
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  wifiBootConnect();
}

void loop() {
  const unsigned long now = millis();

  wifiTick(now);          // 블로킹 없음
  pollDoors(now);
  doorResyncTick(now);
#if USE_PM2008M
  pmPoll(now);
  envTick(now);           // 미세먼지를 맡지 않는 보드는 방 공기를 보내지 않는다 (envDue 가 늘 false)
#endif
  flushPending(now);      // dirty 문 → 방 공기 순서로 백오프 규칙에 따라 전송
  wifimulti::probeIfIdle(LOG_TAG, millis());   // 두 망일 때만: 1분 동안 요청이 없었으면 서버 확인 (문 다시 보내기가 있어 거의 안 나감)

  delay(5);
}

// ---------------------------------------------------------------------------
// 문
// ---------------------------------------------------------------------------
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
      d.open = raw;           // 부팅 후 첫 보고: 지금 안정된 상태를 그대로 보낸다
      d.reported = true;
      markDoorDirty(d);
    } else if (d.reported && stable && raw != d.open) {
      d.open = raw;
      markDoorDirty(d);
    }
  }
}

// 변화를 "미전송"으로 표시만 한다. 실제 전송은 flushDoors 가 하며 그때의 최신 d.open 을 보낸다.
// 핀 값도 찍어 두어 자석 시험(README)에 쓴다.
void markDoorDirty(DoorState &d) {
  Serial.printf(LOG_TAG "문 %s -> %s (핀 %s)\n", d.id, d.open ? "열림" : "닫힘",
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
// PM2008M
// ---------------------------------------------------------------------------
void pmBegin() {
  pmNextReadMs = millis() + PM_WARMUP_MS;
#ifdef PM_USE_UART
  pmSerial.begin(PM_UART_BAUD, SWSERIAL_8N1, PM_UART_RX_PIN, PM_UART_TX_PIN, false, PM_UART_RX_BUF);
  Serial.printf(LOG_TAG "PM2008M UART 모드 RX=GPIO%d TX=GPIO%d %d baud, %lums 뒤부터 읽음\n",
                PM_UART_RX_PIN, PM_UART_TX_PIN, PM_UART_BAUD, (unsigned long)PM_WARMUP_MS);
#else
  Serial.printf(LOG_TAG "PM2008M I2C 모드 주소 0x%02X, %lums 뒤부터 읽음\n",
                pm2008m::I2C_ADDR, (unsigned long)PM_WARMUP_MS);
#endif
}

bool pmDue(unsigned long now) {
  if ((long)(now - pmNextReadMs) < 0) return false;   // unsigned 차이로 millis() 넘침을 견딘다
  pmNextReadMs = now + PM_READ_INTERVAL_MS;
  return true;
}

#ifdef PM_USE_UART
// 들어온 바이트를 모아 프레임이 되면 해석하고, 읽을 때가 되면 읽기 요청(11 02 0B 07 DB)을 보낸다.
void pmPoll(unsigned long now) {
  while (pmSerial.available() > 0) {
    if (!pmAssembler.feed((uint8_t)pmSerial.read())) continue;
    pm2008m::Values v = {0, 0, 0};
    const pm2008m::Result r = pm2008m::parseUart(pmAssembler.frame(), pm2008m::UART_FRAME_LEN, &v);
    pmAccept(r, v, now);
  }
  if (!pmDue(now)) return;
  pmSerial.write(pm2008m::UART_READ_REQUEST, pm2008m::UART_READ_REQUEST_LEN);
}
#else
// 32바이트를 한 번에 읽는다 (100kHz 에서 약 3ms).
void pmPoll(unsigned long now) {
  if (!pmDue(now)) return;
  uint8_t buf[pm2008m::I2C_FRAME_LEN];
  const size_t got = Wire.requestFrom((uint8_t)pm2008m::I2C_ADDR, (uint8_t)pm2008m::I2C_FRAME_LEN);
  size_t n = 0;
  while (Wire.available() > 0 && n < sizeof(buf)) buf[n++] = (uint8_t)Wire.read();
  pm2008m::Values v = {0, 0, 0};
  const pm2008m::Result r = pm2008m::parseI2c(buf, got == sizeof(buf) ? n : 0, &v);
  pmAccept(r, v, now);
}
#endif

// 정상 값만 중앙값 창에 넣는다. 정상 값은 매번, 오류는 종류가 바뀔 때만 찍는다(시리얼이 넘치지 않게).
void pmAccept(pm2008m::Result r, const pm2008m::Values &v, unsigned long now) {
  if (r == pm2008m::RESULT_OK) {
    pmWindow.push(v, now);
    Serial.printf(LOG_TAG "PM1.0=%u PM2.5=%u PM10=%u ug/m3\n", (unsigned)v.pm1, (unsigned)v.pm25, (unsigned)v.pm10);
  } else if (!pmEverRead || r != pmLastResult) {
    Serial.printf(LOG_TAG "PM2008M 값 버림: %s (README 'PM2008M 처음 켤 때' 확인)\n", pm2008m::resultName(r));
  }
  pmEverRead = true;
  pmLastResult = r;
}

// ---------------------------------------------------------------------------
// SHT31 (선택)
// ---------------------------------------------------------------------------
void shtBegin() {
#ifdef USE_SHT31
  shtReady = sht.begin(SHT31_ADDR);
  Serial.printf(LOG_TAG "SHT31 0x%02X %s\n", SHT31_ADDR, shtReady ? "OK" : "응답 없음: 온습도 없이 보냄(배선·주소·3V3 확인)");
#endif
}

// 값이 없으면 NaN — env_json 이 본문에서 뺀다.
void readTempHum(float &temp, float &hum) {
  temp = NAN;
  hum = NAN;
#ifdef USE_SHT31
  if (!shtReady) return;
  if (!sht.readBoth(&temp, &hum)) {
    temp = NAN;
    hum = NAN;
  }
#endif
}

// ---------------------------------------------------------------------------
// 방 공기 보내기
// ---------------------------------------------------------------------------
// ENV_SEND_INTERVAL_MS 마다 "보낼 것 있음"만 표시한다. 정상 PM 값이 없으면 표시하지 않는다.
void envTick(unsigned long now) {
  if ((long)(now - envNextMs) < 0) return;
  envNextMs = now + ENV_SEND_INTERVAL_MS;
  pm2008m::Values m;
  if (!pmWindow.median(now, PM_STALE_MS, &m)) {
    Serial.println(LOG_TAG "정상 PM 값이 없어 방 공기를 보내지 않음 (데워지는 중이거나 센서 이상)");
    return;
  }
  envDue = true;
}

// 보낼 때의 최신 중앙값으로 본문을 만든다. 그사이 PM 값이 없어졌으면 false.
bool buildEnvBody(char *buf, size_t cap, unsigned long now) {
  pm2008m::Values m;
  if (!pmWindow.median(now, PM_STALE_MS, &m)) return false;
  float temp, hum;
  readTempHum(temp, hum);
  return envjson::format(buf, cap, DEVICE_ID, m, temp, hum) > 0;
}

// ---------------------------------------------------------------------------
// 전송 (백오프 포함)
// ---------------------------------------------------------------------------
bool canTryNow(unsigned long now) {
  if (WiFi.status() != WL_CONNECTED) return false;
  return (long)(now - nextTryMs) >= 0;
}

void noteResult(bool ok, unsigned long now) {
  if (ok) {
    if (failStreak > 0) Serial.println(LOG_TAG "전송 복구, 백오프 해제");
    failStreak = 0;
    nextTryMs = now;
    return;
  }
  if (failStreak < MAX_FAIL_STREAK) failStreak++;
  unsigned long wait = (unsigned long)RETRY_INTERVAL_MS;
  for (uint8_t i = 1; i < failStreak && wait < (unsigned long)RETRY_MAX_INTERVAL_MS; i++) wait *= 2;
  if (wait > (unsigned long)RETRY_MAX_INTERVAL_MS) wait = RETRY_MAX_INTERVAL_MS;
  nextTryMs = now + wait;
  Serial.printf(LOG_TAG "전송 실패 %d회, %lums 후 재시도\n", failStreak, wait);
}

// dirty 문을 보낸다. 실패하면 false (백오프가 끝날 때까지 멈춤).
bool flushDoors() {
  for (auto &d : doors) {
    if (!d.dirty) continue;
    const bool wasOpen = d.open;
    const bool ok = httpOk(postJson("/api/device/door", doorBody(d)));
    noteResult(ok, millis());
    if (!ok) return false;
    if (d.open == wasOpen) d.dirty = false;   // 보내는 동안 문이 바뀌지 않았을 때만 해제
  }
  return true;
}

// 방 공기를 한 번 보낸다. 실패하면(4xx·5xx·연결 실패·시간 초과 모두) 이 값은 버리고 다음 값(ENV_SEND_INTERVAL_MS 뒤)을 기다린다.
// 문 백오프(noteResult)에 넣지 않는다 — /api/device/env 만 실패하는 동안 주방 문 전송이 늦어지지 않게.
void flushEnv() {
  if (!envDue) return;
  envDue = false;
  char body[ENV_BODY_LEN];
  if (!buildEnvBody(body, sizeof(body), millis())) return;   // 그사이 PM 값이 묵음 — 보낼 것 없음
  const int code = postJson("/api/device/env", String(body));
  if (httpOk(code)) return;
  if (httpRejected(code)) {
    Serial.printf(LOG_TAG "서버가 방 공기 값을 거절(%d) — 서버 버전·토큰 확인, 다음 값까지 기다림\n", code);
    return;
  }
  Serial.printf(LOG_TAG "방 공기 전송 실패(%d) — 이 값은 버리고 다음 값까지 기다림 (문 전송은 따로)\n", code);
}

// 문(안전 규칙이 걸린 이벤트)을 먼저, 그 다음 방 공기. 문이 백오프 중이면 둘 다 기다린다.
void flushPending(unsigned long now) {
  if (!canTryNow(now)) return;
  if (!flushDoors()) return;
  flushEnv();
}

bool httpOk(int code) {
  return code >= 200 && code < 300;
}

bool httpRejected(int code) {
  return code >= 400 && code < 500;
}

// HTTP 상태 코드를 돌려준다. 연결 실패 등은 음수(HTTPC_ERROR_*).
int postJson(const char *path, const String &body) {
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println(LOG_TAG "Wi-Fi 없음, 전송 보류");
    return HTTPC_ERROR_NOT_CONNECTED;
  }
  WiFiClient client;
  HTTPClient http;
  http.setTimeout(HTTP_TIMEOUT_MS);          // 연결·읽기 타임아웃 (ESP8266 은 하나로 둘 다)
  const String url = String(wifimulti::activeServer()) + path;   // 붙은 망과 짝인 서버
  if (!http.begin(client, url)) {
    Serial.println(LOG_TAG "http.begin 실패 (SERVER_URL · SERVER2_URL 확인)");
    return HTTPC_ERROR_CONNECTION_FAILED;
  }
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-Token", DEVICE_TOKEN);
  const int code = http.POST(body);
  Serial.printf(LOG_TAG "POST %s %s -> %d %s ", url.c_str(), body.c_str(), code,
                httpOk(code) ? "OK" : (code < 0 ? HTTPClient::errorToString(code).c_str() : "서버 오류"));
  wifimulti::finishRequestLine(LOG_TAG, code, millis());   // 줄 끝 "(Wi-Fi n번)" · 두 망이면 서버에 닿았는지 셈
  http.end();
  return code;
}

// ---------------------------------------------------------------------------
// Wi-Fi (두 망 고르기는 wifi_multi.h)
// ---------------------------------------------------------------------------
// 부팅 때 1번만: 스캔 → 고르기 → 블로킹 대기 (스캔 포함 최대 WIFI_BOOT_WAIT_MS). 그 뒤 재접속은 wifiTick 이 비블로킹으로.
void wifiBootConnect() {
  wifimulti::bootConnect(LOG_TAG, WIFI_BOOT_WAIT_MS);
}

// 끊긴 동안 WIFI_RETRY_MS 마다 reconnect()(또는 다른 망으로 begin)를 한 번만 부르고 바로 돌아온다 (문·PM 읽기가 멈추지 않음).
void wifiTick(unsigned long now) {
  if (!wifimulti::tick(LOG_TAG, now, WIFI_RETRY_MS)) return;
  failStreak = 0;        // 네트워크가 돌아왔으니 백오프도 초기화
  nextTryMs = now;
}
