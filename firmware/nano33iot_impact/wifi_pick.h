// nano33iot_impact · Wi-Fi 두 개 중 어느 것에 붙을지 고르는 규칙과 SSID 출력 모양.
// 보드 API 를 쓰지 않는 순수 함수만 둔다 — tests/test_nano_wifi_pick.cpp 가 노트북에서 시험한다.
//
// - 1번 = WIFI_SSID (+ SERVER_HOST), 2번 = WIFI2_SSID (+ SERVER2_HOST). 2번 이름이 비어 있으면 1번만 쓴다(예전 그대로).
// - 처음: 부팅 스캔에서 1번이 보이면 1번, 1번이 없고 2번이 보이면 2번, 둘 다 안 보이면(또는 스캔 실패) 1번부터.
// - 실패: 한 망에서 연속 WIFI_SWITCH_AFTER_FAILS 번 실패하면 다른 망으로 바꾼다. 부팅 때 둘 다 안 보였고
//   아직 한 번도 못 붙었으면 1번 → 2번 → 1번 … 처럼 시도마다 번갈아 본다.
// - SSID 는 바이트 그대로 비교한다(strcmp). 아이패드 이름의 ’(E2 80 99)와 곧은 ' 는 다른 이름이다 — 고쳐 맞추지 않는다.
// - 서버에 못 닿을 때(2026-12-08, 두 망일 때만): Wi-Fi 는 붙었는데 그 망에 서버(노트북)가 없으면(인터넷 없는 팀 공유기에 붙고
//   노트북은 핫스팟에 있는 날) 서버 요청이 연결 단계에서 실패한다. 한 망에서 연속 failSwitch 번 못 닿았고, 처음 못 닿은 지
//   minDwellMs 가 지나도록 한 번도 닿지 않았고, 그 망에도 minDwellMs 넘게 머물렀으면 다른 망으로 바꾼다. HTTP 상태 줄(4xx·5xx
//   포함)을 받았으면 서버는 그 망에 있는 것이라 세지 않는다. "처음 못 닿은 지" 조건은 2026-12-08 검토 반영 — 붙은 지만 보면 오래
//   붙어 있던 보드가 노트북 서버 재시작(몇 초)에도 3초마다 다시 보내는 충격으로 3번이 차 멀쩡한 망을 떠났다.
//   서버에 오래 요청하지 않았으면(붙은 직후 포함) 확인 요청을 보낼 때인지도 여기서 정한다.
#pragma once

#include <stddef.h>
#include <stdint.h>
#include <string.h>

const uint8_t WIFI_NET_FIRST = 0;             // 1번 망
const uint8_t WIFI_NET_SECOND = 1;            // 2번 망
const uint8_t WIFI_SWITCH_AFTER_FAILS = 2;    // 한 망에서 이만큼 연속 실패하면 다른 망으로
const uint8_t WIFI_SWITCH_EVERY_TRY = 1;      // 부팅 때 둘 다 안 보였고 아직 못 붙었을 때
const size_t SSID_MAX_BYTES = 32;             // 802.11 SSID 최대 길이
const size_t SSID_ESCAPED_SIZE = SSID_MAX_BYTES * 4 + 1;   // 한 바이트가 많아야 4글자(\xHH 또는 " "+글자) + 끝 0
const int HTTP_STATUS_MIN = 100;              // HTTP 상태 코드 범위 100~599
const int HTTP_STATUS_END = 600;

// 다음(또는 지금) 시도할 망과 그 망에서 연속으로 실패한 횟수
struct WifiTry {
  uint8_t net;
  uint8_t failsInRow;
};

inline WifiTry makeWifiTry(uint8_t net, uint8_t failsInRow) {
  WifiTry t;
  t.net = net;
  t.failsInRow = failsInRow;
  return t;
}

// 부팅 스캔에서 1번·2번이 보였는지
struct WifiSeen {
  bool first;
  bool second;
};

inline WifiSeen wifiMarkSeen(WifiSeen seen, uint8_t net) {
  WifiSeen out = seen;
  if (net == WIFI_NET_FIRST) out.first = true;
  if (net == WIFI_NET_SECOND) out.second = true;
  return out;
}

inline bool wifiWasSeen(WifiSeen seen, uint8_t net) {
  return net == WIFI_NET_FIRST ? seen.first : seen.second;
}

// 설정 문자열이 채워져 있는지 (NULL·"" 이면 아님)
inline bool wifiTextSet(const char *text) {
  return text != NULL && text[0] != '\0';
}

// 바이트 그대로 같은 SSID 인지. 대소문자·따옴표 모양·앞뒤 빈칸을 고쳐 맞추지 않는다.
inline bool wifiSsidSame(const char *a, const char *b) {
  return a != NULL && b != NULL && strcmp(a, b) == 0;
}

// 부팅 스캔 뒤 처음 시도할 망
inline WifiTry wifiFirstTry(bool firstVisible, bool secondVisible, bool hasSecond) {
  if (hasSecond && !firstVisible && secondVisible) return makeWifiTry(WIFI_NET_SECOND, 0);
  return makeWifiTry(WIFI_NET_FIRST, 0);
}

// 몇 번 연속 실패하면 다른 망으로 바꿀지. anyVisibleAtBoot 는 스캔이 실패했을 때도 true 로 준다(안 보인 것이 아니라 모르는 것).
inline uint8_t wifiSwitchAfter(bool anyVisibleAtBoot, bool everConnected) {
  if (!anyVisibleAtBoot && !everConnected) return WIFI_SWITCH_EVERY_TRY;
  return WIFI_SWITCH_AFTER_FAILS;
}

// 1번 ↔ 2번
inline uint8_t wifiOtherNet(uint8_t net) {
  return net == WIFI_NET_FIRST ? WIFI_NET_SECOND : WIFI_NET_FIRST;
}

// 하나 더한 횟수 (UINT8_MAX 에서 멈춘다)
inline uint8_t countOneMore(uint8_t count) {
  return count < UINT8_MAX ? (uint8_t)(count + 1) : UINT8_MAX;
}

// 연결 시도가 한 번 실패한 뒤 다음에 시도할 망 (입력은 바꾸지 않고 새 값을 돌려준다)
inline WifiTry wifiAfterFailure(WifiTry current, bool hasSecond, uint8_t switchAfter) {
  const uint8_t fails = countOneMore(current.failsInRow);
  if (!hasSecond || fails < switchAfter) return makeWifiTry(current.net, fails);
  return makeWifiTry(wifiOtherNet(current.net), 0);
}

// ---- 서버에 닿는지 (두 망일 때만 쓴다) ----

// 서버 요청 한 번의 결과 코드로 서버가 이 망에 있는지: HTTP 상태 줄을 받았으면(100~599, 4xx·5xx 포함) 닿은 것.
// 연결 실패(음수)·상태 줄 없음(0, 시간 초과)·깨진 상태 줄은 못 닿은 것.
inline bool serverReached(int httpCode) {
  return httpCode >= HTTP_STATUS_MIN && httpCode < HTTP_STATUS_END;
}

// 지금 망에서 서버에 닿는지 지켜본 것. 망에 붙을 때마다 serverWatchFor 로 새로 시작한다.
struct ServerWatch {
  uint8_t failsInRow;          // 서버에 연속으로 못 닿은 횟수 (닿으면 0)
  bool tried;                  // 이 망에서 서버에 요청한 적이 있는지 (없으면 확인을 바로 보낸다)
  unsigned long sinceMs;       // 이 망에 붙은 시각 (머문 시간)
  unsigned long lastTryMs;     // 마지막으로 서버에 요청한 시각
  unsigned long firstFailMs;   // 지금 이어지는 연속 실패의 첫 실패 시각 (failsInRow 가 0 이면 쓰지 않는다)
};

// 망에 막 붙었을 때
inline ServerWatch serverWatchFor(unsigned long joinedMs) {
  ServerWatch w;
  w.failsInRow = 0;
  w.tried = false;
  w.sinceMs = joinedMs;
  w.lastTryMs = joinedMs;
  w.firstFailMs = joinedMs;
  return w;
}

// 서버 요청 한 번 뒤 (입력은 바꾸지 않고 새 값을 돌려준다). 연속 실패가 0 → 1 이 될 때 그 시각을 첫 실패로 적고,
// 실패가 이어지는 동안 그대로 둔다.
inline ServerWatch serverWatchAfterTry(ServerWatch w, bool reached, unsigned long nowMs) {
  ServerWatch out = w;
  out.failsInRow = reached ? 0 : countOneMore(w.failsInRow);
  out.tried = true;
  out.lastTryMs = nowMs;
  if (reached || w.failsInRow == 0) out.firstFailMs = nowMs;
  return out;
}

// 지금 이어지는 연속 실패가 windowMs 넘게 이어졌는지 (못 닿은 적이 없으면 false). millis() 가 넘쳐도 맞다.
inline bool serverFailingFor(ServerWatch w, unsigned long nowMs, unsigned long windowMs) {
  return w.failsInRow > 0 && nowMs - w.firstFailMs >= windowMs;
}

// 확인 요청을 보낼 때인지: 이 망에서 아직 요청한 적이 없거나, 마지막 요청 뒤 intervalMs 가 지났으면. millis() 가 넘쳐도 맞다.
inline bool serverProbeDue(ServerWatch w, unsigned long nowMs, unsigned long intervalMs) {
  return !w.tried || nowMs - w.lastTryMs >= intervalMs;
}

// 서버 때문에 다른 망으로 바꿀 때인지: 두 망이고, 연속 failSwitch 번 못 닿았고, 처음 못 닿은 지 minDwellMs 넘게 한 번도 안
// 닿았고, 이 망에 minDwellMs 넘게 머물렀으면. 연속 실패가 오래 이어져야 하므로 짧은 서버 재시작으로는 바꾸지 않는다.
// failSwitch 가 0 이면 서버 때문에는 바꾸지 않는다.
inline bool serverSwitchDue(ServerWatch w, bool hasSecond, unsigned long nowMs, uint8_t failSwitch, unsigned long minDwellMs) {
  if (!hasSecond || failSwitch == 0 || w.failsInRow < failSwitch) return false;
  return serverFailingFor(w, nowMs, minDwellMs) && nowMs - w.sinceMs >= minDwellMs;
}

// 붙은 망과 짝인 서버 주소. 2번인데 SERVER2_HOST 가 비어 있으면 1번 서버를 쓴다.
inline const char *wifiServerHost(uint8_t net, const char *firstHost, const char *secondHost) {
  if (net == WIFI_NET_SECOND && wifiTextSet(secondHost)) return secondHost;
  return firstHost;
}

// 스캔 결과의 SSID 를 남겨 둘 칸에 복사한다: 많아야 SSID_MAX_BYTES 바이트, 끝은 늘 0 (WiFiNINA 의 이름 칸은 32바이트라
// 32바이트 이름에는 끝 0 이 없을 수 있다). out 은 outSize 칸. in 이 NULL 이면 빈 이름.
inline void wifiCopySsid(const char *in, char *out, size_t outSize) {
  if (out == NULL || outSize == 0) return;
  size_t n = 0;
  while (in != NULL && n < SSID_MAX_BYTES && n + 1 < outSize && in[n] != '\0') {
    out[n] = in[n];
    n++;
  }
  out[n] = '\0';
}

inline bool isHexDigitChar(unsigned char c) {
  return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');
}

// SSID 를 config.h 에 그대로 붙여 넣을 수 있는 C 문자열 속 모양으로 바꾼다(앞뒤 " 는 부르는 쪽이 붙인다).
// 출력 가능한 ASCII 는 그대로, 그 밖의 바이트(한글·’·제어 문자)는 \xHH, \ 와 " 는 \\ \".
// \xHH 바로 뒤에 16진수 글자가 오면 " " 로 끊는다(C 는 \x 뒤 16진수를 모두 한 글자로 읽으므로).
// 입력은 SSID_MAX_BYTES 까지만 보고, 출력이 모자라면 escape 를 반쪽으로 자르지 않고 멈춘다. 끝은 늘 0.
inline void wifiEscapeSsid(const char *in, char *out, size_t outSize) {
  static const char HEX_DIGITS[] = "0123456789ABCDEF";
  if (out == NULL || outSize == 0) return;
  out[0] = '\0';
  if (in == NULL) return;
  size_t len = 0;
  bool lastWasHexEscape = false;
  for (size_t i = 0; i < SSID_MAX_BYTES && in[i] != '\0'; i++) {
    const unsigned char c = (unsigned char)in[i];
    char unit[5];
    size_t n = 0;
    const bool printable = c >= 0x20 && c < 0x7F;
    if (!printable) {
      unit[n++] = '\\';
      unit[n++] = 'x';
      unit[n++] = HEX_DIGITS[c >> 4];
      unit[n++] = HEX_DIGITS[c & 0x0F];
    } else {
      if (lastWasHexEscape && isHexDigitChar(c)) {
        unit[n++] = '"';
        unit[n++] = ' ';
        unit[n++] = '"';
      }
      if (c == '\\' || c == '"') unit[n++] = '\\';
      unit[n++] = (char)c;
    }
    if (len + n + 1 > outSize) break;
    memcpy(out + len, unit, n);
    len += n;
    out[len] = '\0';
    lastWasHexEscape = !printable;
  }
}
