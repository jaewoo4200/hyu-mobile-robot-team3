// 하원 후 할 일 퀘스트 Temi · 장난감 상자 받침 RFID 펌웨어 (박스 1개 = 받침 1개 = 보드 1개)
//
// 대상 보드 (한 스케치로 둘 다. 보드마다 다른 곳은 #if defined(ESP8266) 로 나눈다 — 폴더 이름은 esp32_ 그대로)
//   ESP32       : ESP32 Dev Module (보드 패키지 "esp32 by Espressif Systems", 2.x/3.x/4.x), FQBN esp32:esp32:esp32
//                 구매품 ESP32 DevKitC WROOM-32D V4(USB 칩 CH9102X)도 같은 보드 설정 — 연결은 firmware/README.md
//   ESP8266     : (2026-12-15, ESP32 가 오기 전 임시) LOLIN(WeMos) D1 R1 — 보드 패키지 "esp8266 by ESP8266 Community" 3.1.x,
//                 FQBN esp8266:esp8266:d1. 서버로 보내는 것·태그 판정·Wi-Fi 규칙은 ESP32 와 같다.
// 라이브러리: MFRC522 by GithubCommunity (1.4.x)
//             (선택, ESP32 만) Firebase_ESP_Client by Mobizt — USE_FIREBASE 정의 시에만 사용
// 상태     : ESP32 컴파일 확인(2026-12-01, esp32 4.0.0 + MFRC522 1.4.12, USE_FIREBASE 없이, Wi-Fi 한 망 · 두 망.
//            2026-12-08 서버 못 닿음 망 바꾸기 뒤 다시) · 가짜 보드 시험(firmware/tests)
//            · ESP8266 컴파일 확인 2026-12-15, 실물 미검증 (esp8266 3.1.2 · D1 R1. 가짜 보드 시험도 ESP8266 쪽 코드로 한 번 더)
//            · 두 보드 모두 실물 미검증 (두 Wi-Fi 고르기 — 스캔 · 핫스팟 연결 · 망 바꾸기 · 서버 못 닿음으로 바꾸기 — 도 보드에서는 미검증)
//            태그: 구매한 FIT0313(NFC Classic 스티커, 13.56MHz)은 RC522 안테나에서 1~3cm 안쪽에 둔다.
//
// 배선 1 (RC522 ↔ ESP32 DevKit, VSPI) — 코드에는 GPIO 번호
//   RC522 SDA(SS) -> GPIO 5
//   RC522 SCK     -> GPIO 18
//   RC522 MOSI    -> GPIO 23
//   RC522 MISO    -> GPIO 19
//   RC522 RST     -> GPIO 27
//   RC522 IRQ     -> (연결 안 함)
//   RC522 3.3V    -> 3V3   (5V 금지)
//   RC522 GND     -> GND
//
// 배선 2 (RC522 ↔ D1 R1, ESP8266 하드웨어 SPI) — 괄호 안은 D1 R1 보드 글자(같은 GPIO 가 두 자리에 있다)
//   RC522 SDA(SS) -> GPIO15 (D10)       부팅 핀이라 보드가 LOW 로 당겨 둔다 — RC522 SDA 는 입력이라 괜찮다
//   RC522 SCK     -> GPIO14 (D13 또는 D5)
//   RC522 MOSI    -> GPIO13 (D11 또는 D7)
//   RC522 MISO    -> GPIO12 (D12 또는 D6)
//   RC522 RST     -> GPIO4  (D4 또는 D14)
//   RC522 IRQ     -> (연결 안 함)
//   RC522 3.3V    -> 3V3   (5V 금지)
//   RC522 GND     -> GND
//   ESP8266 의 SCK·MISO·MOSI 는 바꿀 수 없다. 이 GPIO 들은 d1_door_env_panel 의 현관 문(GPIO14)·주방 문(GPIO12)·
//   I2C(GPIO4·5)와 겹치므로 받침용 D1 은 문 패널과 다른 보드여야 한다(문 패널 보드를 잠깐 다시 올려 써도 된다).
//   문 패널 보드를 빌려 쓸 때는 RC522 를 꽂기 전에 리드 스위치 두 개와 PM2008M · SHT31 선을 먼저 모두 뺀다.
//   같은 GPIO 의 다른 글자 자리에 꽂아도 이어져 있어서, 붙은 리드 스위치가 SCK·MISO 를 GND 에 붙이면
//   RC522 가 답을 못 한다(VersionReg=0x00). 자세한 것은 firmware/README.md 3.2절.
// 핀 바꾸기: config.h 에 RC522_SS_PIN · RC522_RST_PIN 을 적으면 그 값을 쓴다(두 보드 모두). ESP32 는 RC522_SCK_PIN ·
//   RC522_MISO_PIN · RC522_MOSI_PIN 도 바꿀 수 있다. 적지 않으면 위 배선 그대로. 부팅 때 쓰는 핀을 시리얼에 찍는다.
//
// 동작
//   - 200ms 마다 받침 위 태그를 폴링한다. 같은 UID가 3회 연속 읽히면 present=true,
//     "현재 태그"가 1.5초 동안 안 읽히면 present=false (다른 태그가 읽혀도 현재 태그의 이탈 판정은 미루지 않는다).
//     변화가 있을 때만 서버에 보낸다. 태그가 바뀌면 이전 태그 false → 새 태그 true 순서로 보낸다.
//   - POST {SERVER_URL}/api/device/rfid
//     body   {"device_id":"box1","reader_id":"box1","tag_uid":"04A1B2C3","present":true}
//     header X-Device-Token: {DEVICE_TOKEN}
//   - 전송 큐: EVENT_QUEUE_SIZE(기본 4)칸에 순서대로 보관하고 머리부터 재시도한다(가득 차면 가장 오래된 것부터 버림).
//     같은 tag_uid 의 새 이벤트가 들어오면 큐에 남은 그 태그의 옛 이벤트는 무효화한다(최신 상태가 항상 우선).
//     재시도 주기는 연속 실패 횟수에 따라 RETRY_INTERVAL_MS 부터 2배씩 늘려 RETRY_MAX_INTERVAL_MS 까지(백오프).
//   - Wi-Fi: 두 개까지(1번 WIFI_SSID+SERVER_URL, 2번 WIFI2_SSID+SERVER2_URL, 2번은 선택) — wifi_multi.h.
//     부팅 때 한 번 스캔해 보이는 망을 모두 찍고 1번이 보이면 1번·아니면 2번에 붙어, 붙은 망과 짝인 서버로 보낸다.
//     setup() 에서만 (스캔 포함) 최대 8초 블로킹 대기. loop() 에서는 끊김을 보면 WIFI_RETRY_MS 마다
//     WiFi.reconnect() 를 한 번 부르고 바로 돌아온다(태그 폴링이 멈추지 않음). 코어의 자동 재접속도 켜 둔다.
//     한 망에서 연속 2번 못 붙으면 다른 망으로 begin 한다.
//     (2026-12-08, 두 망일 때만) Wi-Fi 는 붙었는데 서버에 연결부터 안 되는 요청(HTTPC_ERROR_* 음수)이 연속 SERVER_FAIL_SWITCH(3)번이고
//     처음 못 닿은 지 NET_MIN_DWELL_MS(60초)가 지나도록 한 번도 안 닿았으면(그 망에 붙은 지도 60초) 다른 망으로 바꾼다 —
//     서버를 몇 초 다시 켜는 동안의 실패로는 바꾸지 않는다. HTTP 상태(4xx·5xx 포함)를 받으면 닿은 것.
//     태그가 안 바뀌면 보낼 것이 없으므로 붙은 직후와 그 뒤 요청 없는 1분마다 GET /api/health 로 확인한다 —
//     팀 공유기에 붙었는데 서버가 핫스팟에 있는 날이면 확인 3번(붙은 뒤 약 2분) 만에 2번 망으로 바꾸고 큐의 태그 이벤트를 새 서버로 보낸다.
//   - HTTP 는 연결·읽기 타임아웃을 모두 HTTP_TIMEOUT_MS 로 둔다. 서버가 응답하지 않으면 한 번의 전송이
//     최대 HTTP_TIMEOUT_MS 동안 loop 를 막으므로, 백오프로 그 횟수를 줄인다.
//   - 시리얼(115200)에 읽힌 UID를 출력하므로, 서버 seed(tag_uid)와 맞출 때 이 값을 쓴다.

#include <Arduino.h>
#if defined(ESP8266)
#include <ESP8266WiFi.h>
#include <ESP8266HTTPClient.h>
#else
#include <WiFi.h>
#include <HTTPClient.h>
#endif
#include <SPI.h>
#include <MFRC522.h>
#include "config.h"
#include "wifi_multi.h"

#if defined(ESP8266) && defined(USE_FIREBASE)
#error "D1 R1(ESP8266) 임시 받침은 Firebase 미러를 쓰지 않는다 — config.h 의 USE_FIREBASE 를 주석으로 둔다 (ESP32 만, 미검증)"
#endif
#ifdef USE_FIREBASE
#include <Firebase_ESP_Client.h>
#include <addons/TokenHelper.h>
#endif

// config.h 에 없을 때의 기본값 (이전 config.h 와의 호환)
#ifndef RETRY_MAX_INTERVAL_MS
#define RETRY_MAX_INTERVAL_MS 30000
#endif
#ifndef EVENT_QUEUE_SIZE
#define EVENT_QUEUE_SIZE 4
#endif
#ifndef WIFI_BOOT_WAIT_MS
#define WIFI_BOOT_WAIT_MS 8000
#endif

// ---- 핀 (GPIO 번호. config.h 에 적으면 그 값 — 머리말 「핀 바꾸기」) ----
#if defined(ESP8266)
// 하드웨어 SPI 핀은 고정이다 — SPI.begin() 이 핀을 받지 않는다. 아래 셋은 부팅 줄에 찍는 용도다.
#if defined(RC522_SCK_PIN) || defined(RC522_MISO_PIN) || defined(RC522_MOSI_PIN)
#error "ESP8266 은 SPI 핀(SCK GPIO14 · MISO GPIO12 · MOSI GPIO13)을 바꿀 수 없다 — config.h 의 RC522_SCK/MISO/MOSI_PIN 줄을 지운다"
#endif
#define RC522_SCK_PIN  14
#define RC522_MISO_PIN 12
#define RC522_MOSI_PIN 13
#ifndef RC522_SS_PIN
#define RC522_SS_PIN   15   // D1 R1 글자 D10
#endif
#ifndef RC522_RST_PIN
#define RC522_RST_PIN  4    // D1 R1 글자 D4 또는 D14
#endif
#define RFID_BOARD_NAME "ESP8266"
#else
// ESP32 VSPI
#ifndef RC522_SCK_PIN
#define RC522_SCK_PIN  18
#endif
#ifndef RC522_MISO_PIN
#define RC522_MISO_PIN 19
#endif
#ifndef RC522_MOSI_PIN
#define RC522_MOSI_PIN 23
#endif
#ifndef RC522_SS_PIN
#define RC522_SS_PIN   5
#endif
#ifndef RC522_RST_PIN
#define RC522_RST_PIN  27
#endif
#define RFID_BOARD_NAME "ESP32"
#endif

MFRC522 rfid(RC522_SS_PIN, RC522_RST_PIN);

// ---- 태그 존재 판정 상태 ----
String  currentUid;            // present=true 로 보고한 UID ("" 이면 없음)
bool    tagPresent = false;
String  candidateUid;          // 연속 읽기 중인 UID
uint8_t candidateCount = 0;
unsigned long lastSeenMs = 0;  // "현재 태그(currentUid)" 를 마지막으로 읽은 시각
unsigned long lastPollMs = 0;

// ---- 전송 큐 (순서 보존, 빈 칸 없이 앞으로 당기는 배열) ----
struct RfidEvent {
  String tagUid;
  bool   present = false;
};
RfidEvent eventQueue[EVENT_QUEUE_SIZE];   // [0] 이 가장 오래된 항목
uint8_t queueCount = 0;

// ---- 전송 백오프 ----
uint8_t       failStreak = 0;
unsigned long nextTryMs = 0;

#ifdef USE_FIREBASE
FirebaseData   fbdo;
FirebaseAuth   fbAuth;
FirebaseConfig fbConfig;
#endif

// ---- 프로토타입 ----
void   rc522Begin();
void   wifiBootConnect();
void   wifiTick(unsigned long now);
bool   readTagUid(String &uidOut);
String uidToHex(const MFRC522::Uid &uid);
bool   postRfid(const String &tagUid, bool present);
void   reportChange(const String &tagUid, bool present);
void   queuePush(const String &tagUid, bool present);
void   queueRemoveAt(uint8_t idx);
void   queueInvalidateTag(const String &tagUid);
void   flushQueue(unsigned long now);
bool   canTryNow(unsigned long now);
void   noteResult(bool ok, unsigned long now);
void   mirrorToFirebase(const String &tagUid, bool present);

void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.println();
  Serial.printf("[rfid_box] %s 시작. 받침 폴링 %dms, 확인 %d회, 이탈 %dms\n",
                BOX_ID, POLL_INTERVAL_MS, PRESENT_CONFIRM_COUNT, ABSENT_TIMEOUT_MS);

  rc522Begin();

#if defined(ESP8266)
  WiFi.persistent(false);   // 부팅·망 바꾸기마다 플래시에 Wi-Fi 설정을 다시 쓰지 않게 (d1_door_env_panel 과 같다)
#endif
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  wifiBootConnect();

#ifdef USE_FIREBASE
  fbConfig.api_key = FIREBASE_API_KEY;
  fbConfig.database_url = FIREBASE_DATABASE_URL;
  fbAuth.user.email = FIREBASE_USER_EMAIL;
  fbAuth.user.password = FIREBASE_USER_PASSWORD;
  fbConfig.token_status_callback = tokenStatusCallback;
  Firebase.reconnectNetwork(true);
  Firebase.begin(&fbConfig, &fbAuth);
  Serial.println("[rfid_box] Firebase 미러 켜짐 (미검증)");
#endif
}

void loop() {
  const unsigned long now = millis();

  wifiTick(now);   // 블로킹 없음

  // 태그 폴링
  if (now - lastPollMs >= POLL_INTERVAL_MS) {
    lastPollMs = now;
    String uid;
    if (readTagUid(uid)) {
      if (uid == candidateUid) {
        if (candidateCount < 255) candidateCount++;
      } else {
        candidateUid = uid;
        candidateCount = 1;
        Serial.printf("[rfid_box] UID 읽힘: %s\n", uid.c_str());
      }
      // 현재 태그가 읽힌 경우에만 이탈 타이머를 되돌린다.
      // 다른 태그가 가장자리에서 간헐적으로 읽혀도 현재 태그의 present=false 판정을 막지 않는다.
      if (tagPresent && uid == currentUid) lastSeenMs = now;

      if (candidateCount >= PRESENT_CONFIRM_COUNT && !(tagPresent && currentUid == uid)) {
        // 다른 태그로 바뀐 경우 먼저 이전 태그 이탈을 보고한다.
        if (tagPresent && currentUid != uid) reportChange(currentUid, false);
        currentUid = uid;
        tagPresent = true;
        lastSeenMs = now;
        reportChange(currentUid, true);
      }
    } else {
      candidateUid = "";
      candidateCount = 0;
    }

    // 현재 태그가 ABSENT_TIMEOUT_MS 동안 안 읽혔으면 다른 태그의 읽힘과 무관하게 이탈 보고
    if (tagPresent && now - lastSeenMs >= ABSENT_TIMEOUT_MS) {
      tagPresent = false;
      reportChange(currentUid, false);
      currentUid = "";
    }
  }

  // 큐 전송 (백오프 규칙에 따라)
  flushQueue(now);

  // 두 망일 때만: 붙은 뒤 바로 한 번, 그 뒤 1분 동안 요청이 없으면 서버 확인 — 태그가 안 바뀌어도 서버에 못 닿는 것을 안다.
  // 서버에 못 닿으면 최대 PROBE_TIMEOUT_MS(1.5초) 폴링이 멈춘다(태그 판정은 그 뒤 이어서).
  wifimulti::probeIfIdle("[rfid_box] ", millis());
}

// ---------------------------------------------------------------------------
// Wi-Fi (두 망 고르기는 wifi_multi.h)
// ---------------------------------------------------------------------------
// 부팅 시 1회만: 스캔 → 고르기 → 블로킹 대기 (스캔 포함 최대 WIFI_BOOT_WAIT_MS). 그 뒤의 재접속은 wifiTick 이 비블로킹으로 처리한다.
void wifiBootConnect() {
  wifimulti::bootConnect("[rfid_box] ", WIFI_BOOT_WAIT_MS);
}

// loop 마다 호출. 끊김을 발견하면 WIFI_RETRY_MS 마다 reconnect()(또는 다른 망으로 begin)를 한 번만 부르고 즉시 돌아온다.
void wifiTick(unsigned long now) {
  if (!wifimulti::tick("[rfid_box] ", now, WIFI_RETRY_MS)) return;
  failStreak = 0;        // 네트워크가 돌아왔으니 백오프도 초기화
  nextTryMs = now;
}

// ---------------------------------------------------------------------------
// RC522
// ---------------------------------------------------------------------------
// SPI 를 켜고 RC522 를 깨운다. 쓰는 핀과 칩 버전을 찍는다 (0x00·0xFF 면 배선부터 본다).
void rc522Begin() {
  Serial.printf("[rfid_box] RC522 SS=GPIO%d RST=GPIO%d · SPI SCK=GPIO%d MISO=GPIO%d MOSI=GPIO%d (%s)\n",
                RC522_SS_PIN, RC522_RST_PIN, RC522_SCK_PIN, RC522_MISO_PIN, RC522_MOSI_PIN, RFID_BOARD_NAME);
#if defined(ESP8266)
  SPI.begin();   // 하드웨어 SPI: SCK GPIO14 · MISO GPIO12 · MOSI GPIO13 고정. SS 는 MFRC522 라이브러리가 직접 올리고 내린다.
#else
  SPI.begin(RC522_SCK_PIN, RC522_MISO_PIN, RC522_MOSI_PIN, RC522_SS_PIN);
#endif
  rfid.PCD_Init();
  delay(50);
  // 안테나 게인을 최대로 올려 받침 두께를 어느 정도 허용한다.
  rfid.PCD_SetAntennaGain(MFRC522::RxGain_max);
  const byte version = rfid.PCD_ReadRegister(MFRC522::VersionReg);
  Serial.printf("[rfid_box] RC522 VersionReg=0x%02X %s\n", version,
                (version == 0x00 || version == 0xFF) ? "(응답 없음: 배선 확인)" : "");
}

// 받침 위 태그를 한 번 읽는다. 태그가 HALT 상태여도 깨우기 위해 WUPA 를 쓴다.
// (PICC_IsNewCardPresent 는 같은 카드가 계속 놓여 있으면 false 를 돌려주므로 사용하지 않음)
bool readTagUid(String &uidOut) {
  byte atqa[2];
  byte atqaSize = sizeof(atqa);
  MFRC522::StatusCode status = rfid.PICC_WakeupA(atqa, &atqaSize);
  if (status != MFRC522::STATUS_OK && status != MFRC522::STATUS_COLLISION) {
    return false;
  }
  if (!rfid.PICC_ReadCardSerial()) {
    return false;
  }
  uidOut = uidToHex(rfid.uid);
  rfid.PICC_HaltA();
  return true;
}

String uidToHex(const MFRC522::Uid &uid) {
  String out;
  for (byte i = 0; i < uid.size; i++) {
    if (uid.uidByte[i] < 0x10) out += '0';
    out += String(uid.uidByte[i], HEX);
  }
  out.toUpperCase();
  return out;  // 예: "04A1B2C3"
}

// ---------------------------------------------------------------------------
// 이벤트 큐
// ---------------------------------------------------------------------------
// 변화 1건을 큐에 넣고 바로 전송을 시도한다. 큐가 비어 있고 백오프 중이 아니면 즉시 나간다.
// 큐에 앞선 항목이 있으면 순서를 지키기 위해 뒤에 붙는다(T1 false → T2 true 보존).
void reportChange(const String &tagUid, bool present) {
  Serial.printf("[rfid_box] 변화: tag=%s present=%s\n", tagUid.c_str(), present ? "true" : "false");
  queueInvalidateTag(tagUid);     // 같은 태그의 옛 이벤트는 버린다 (최신 상태 우선)
  queuePush(tagUid, present);
  flushQueue(millis());
#ifdef USE_FIREBASE
  mirrorToFirebase(tagUid, present);
#endif
}

// idx 번째 항목을 지우고 뒤를 앞으로 당긴다 (큐에 빈 칸이 생겨 용량을 잡아먹지 않게).
void queueRemoveAt(uint8_t idx) {
  for (uint8_t i = idx; i + 1 < queueCount; i++) eventQueue[i] = eventQueue[i + 1];
  if (queueCount > 0) queueCount--;
}

void queueInvalidateTag(const String &tagUid) {
  for (uint8_t i = 0; i < queueCount;) {
    if (eventQueue[i].tagUid == tagUid) {
      Serial.printf("[rfid_box] 큐의 옛 이벤트 무효화: tag=%s present=%s\n",
                    eventQueue[i].tagUid.c_str(), eventQueue[i].present ? "true" : "false");
      queueRemoveAt(i);
    } else {
      i++;
    }
  }
}

void queuePush(const String &tagUid, bool present) {
  if (queueCount == EVENT_QUEUE_SIZE) {
    Serial.printf("[rfid_box] 큐 가득 참, 가장 오래된 이벤트 버림: tag=%s present=%s\n",
                  eventQueue[0].tagUid.c_str(), eventQueue[0].present ? "true" : "false");
    queueRemoveAt(0);
  }
  eventQueue[queueCount].tagUid = tagUid;
  eventQueue[queueCount].present = present;
  queueCount++;
}

bool canTryNow(unsigned long now) {
  if (WiFi.status() != WL_CONNECTED) return false;
  return (long)(now - nextTryMs) >= 0;   // millis() 오버플로를 견디는 비교
}

void noteResult(bool ok, unsigned long now) {
  if (ok) {
    if (failStreak > 0) Serial.println("[rfid_box] 전송 복구, 백오프 해제");
    failStreak = 0;
    nextTryMs = now;
    return;
  }
  if (failStreak < 16) failStreak++;
  unsigned long wait = (unsigned long)RETRY_INTERVAL_MS;
  for (uint8_t i = 1; i < failStreak && wait < (unsigned long)RETRY_MAX_INTERVAL_MS; i++) wait *= 2;
  if (wait > (unsigned long)RETRY_MAX_INTERVAL_MS) wait = RETRY_MAX_INTERVAL_MS;
  nextTryMs = now + wait;
  Serial.printf("[rfid_box] 전송 실패 %d회, %lums 후 재시도 (큐 %d건)\n", failStreak, wait, queueCount);
}

// 큐 머리부터 순서대로 보낸다. 실패하면 멈추고 백오프가 끝날 때까지 기다린다.
void flushQueue(unsigned long now) {
  if (!canTryNow(now)) return;
  while (queueCount > 0) {
    const bool ok = postRfid(eventQueue[0].tagUid, eventQueue[0].present);
    noteResult(ok, millis());
    if (!ok) return;
    queueRemoveAt(0);
    yield();   // 여러 건을 잇달아 보낼 때 ESP8266 와치독에 틈을 준다 (ESP32 도 해가 없다)
  }
}

bool postRfid(const String &tagUid, bool present) {
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("[rfid_box] Wi-Fi 없음, 전송 보류");
    return false;
  }
  WiFiClient client;   // begin(client, url) 은 두 보드 모두 받는다 (ESP8266 코어 3.x 는 begin(url) 을 막았다)
  HTTPClient http;
#if !defined(ESP8266)
  http.setConnectTimeout(HTTP_TIMEOUT_MS);   // TCP 연결 타임아웃 (기본 5초 → 설정값)
#endif
  http.setTimeout(HTTP_TIMEOUT_MS);          // 응답 읽기 타임아웃 (ESP8266 은 이 하나가 연결 타임아웃도 정한다)
  const String url = String(wifimulti::activeServer()) + "/api/device/rfid";   // 붙은 망과 짝인 서버
  if (!http.begin(client, url)) {
    Serial.println("[rfid_box] http.begin 실패");
    return false;
  }
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-Token", DEVICE_TOKEN);

  String body = "{\"device_id\":\"";
  body += BOX_ID;
  body += "\",\"reader_id\":\"";
  body += BOX_ID;
  body += "\",\"tag_uid\":\"";
  body += tagUid;
  body += "\",\"present\":";
  body += present ? "true" : "false";
  body += "}";

  const int code = http.POST(body);
  const bool ok = (code >= 200 && code < 300);
  Serial.printf("[rfid_box] POST %s %s -> %d %s ", url.c_str(), body.c_str(), code,
                ok ? "OK" : http.errorToString(code).c_str());
  wifimulti::finishRequestLine("[rfid_box] ", code, millis());   // 줄 끝 "(Wi-Fi n번)" · 두 망이면 서버에 닿았는지 셈
  http.end();
  return ok;
}

#ifdef USE_FIREBASE
// 선택: RTDB {FIREBASE_ROOT_PATH}/{BOX_ID} 에 {tag_uid, present, updatedAt} 을 쓴다. 미검증.
void mirrorToFirebase(const String &tagUid, bool present) {
  if (!Firebase.ready()) return;
  FirebaseJson json;
  json.set("reader_id", BOX_ID);
  json.set("tag_uid", tagUid);
  json.set("present", present);
  json.set("updatedAt/.sv", "timestamp");
  const String path = String(FIREBASE_ROOT_PATH) + "/rfid/" + BOX_ID;
  if (!Firebase.RTDB.updateNode(&fbdo, path.c_str(), &json)) {
    Serial.printf("[rfid_box] Firebase 쓰기 실패: %s\n", fbdo.errorReason().c_str());
  }
}
#else
void mirrorToFirebase(const String &, bool) {}
#endif
