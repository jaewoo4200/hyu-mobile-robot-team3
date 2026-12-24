// 스케치 호스트 시험 공용: 검사 매크로·시간 흐르게 하기·보낸 요청과 Wi-Fi 호출·시리얼 찾기·시험마다 새 프로세스로 돌리기.
// 스케치(.cpp 로 복사한 .ino)를 include 한 뒤에 include 한다 — setup()·loop() 를 부른다.
#pragma once

#include <stdio.h>
#include <sys/wait.h>
#include <unistd.h>

#include <functional>
#include <string>
#include <vector>

#include "fake_board.h"

static int g_failures = 0;

#define CHECK(cond)                                                    \
  do {                                                                 \
    if (!(cond)) {                                                     \
      g_failures++;                                                    \
      fprintf(stderr, "  실패 %s:%d: %s\n", __FILE__, __LINE__, #cond); \
    }                                                                  \
  } while (0)

const long NOT_FOUND = -1;
const unsigned long IDLE_LOOP_MS = 1;   // delay 없는 loop(esp32_rfid_box)도 가짜 시계가 가게
const char KITCHEN_OPEN_BODY[] = "\"door_id\":\"kitchen\",\"open\":true";
const char KITCHEN_CLOSED_BODY[] = "\"door_id\":\"kitchen\",\"open\":false";
const char ENTRANCE_BODY[] = "\"door_id\":\"entrance\"";
const char ENV_PATH[] = "/api/device/env";

// 그 시각이 되면 한 번 하는 일 (자석을 붙이거나 떼기, 서버 재시작 등)
struct Step {
  unsigned long atMs;
  std::function<void()> act;
};

inline int doorLevel(int openLevel, bool open) {
  if (open) return openLevel;
  return openLevel == HIGH ? LOW : HIGH;
}

inline void setDoor(uint8_t pin, int openLevel, bool open) {
  fake::board().pins[pin] = doorLevel(openLevel, open);
}

inline void setReply(const char *path, int code, unsigned long latencyMs) {
  fake::board().replies[path] = fake::Reply{code, latencyMs};
}

// 시험이 Wi-Fi 를 정하지 않았으면 config.h 의 1번 망 하나가 보이고 붙는다 (예전 가짜 보드와 같다). 그 뒤 setup().
inline void bootSketch() {
  if (!fake::board().apsSet) fake::showNetwork(WIFI_SSID);
  setup();
}

// steps 를 시각에 맞춰 하면서 endMs 까지 loop() 를 돈다.
inline void runUntil(unsigned long endMs, const std::vector<Step> &steps) {
  std::vector<bool> done(steps.size(), false);
  while (fake::board().nowMs < endMs) {
    for (size_t i = 0; i < steps.size(); i++) {
      if (done[i] || fake::board().nowMs < steps[i].atMs) continue;
      done[i] = true;
      steps[i].act();
    }
    const unsigned long before = fake::board().nowMs;
    loop();
    if (fake::board().nowMs == before) fake::board().nowMs += IDLE_LOOP_MS;
  }
}

inline bool postMatches(const fake::Post &p, const char *path, const char *bodyPart) {
  return p.path == path && p.body.find(bodyPart) != std::string::npos;
}

// fromMs 이후 처음 보낸 (path, bodyPart) 요청의 시작 시각. 없으면 NOT_FOUND.
inline long firstSentAt(const char *path, const char *bodyPart, unsigned long fromMs) {
  for (const fake::Post &p : fake::board().posts) {
    if (p.sentMs >= fromMs && postMatches(p, path, bodyPart)) return (long)p.sentMs;
  }
  return NOT_FOUND;
}

inline std::vector<unsigned long> sentTimes(const char *path, const char *bodyPart) {
  std::vector<unsigned long> out;
  for (const fake::Post &p : fake::board().posts) {
    if (postMatches(p, path, bodyPart)) out.push_back(p.sentMs);
  }
  return out;
}

inline unsigned long largestGap(const std::vector<unsigned long> &times) {
  unsigned long gap = 0;
  for (size_t i = 1; i < times.size(); i++) {
    if (times[i] - times[i - 1] > gap) gap = times[i] - times[i - 1];
  }
  return gap;
}

// ---------------------------------------------------------------------------
// Wi-Fi 시험 공용 (ESP 스케치 셋의 wifi_cases.h · Nano 의 test_nano_sketch.cpp)
// ---------------------------------------------------------------------------
const unsigned long FOREVER = ~0UL;
const char WIFI2_SSID_EXPECTED[] = "Name\xE2\x80\x99s iPad";     // config_two_networks.h 와 같아야 한다
const char WIFI2_SSID_PRINTED[] = "Name\\xE2\\x80\\x99s iPad";   // 시리얼에 찍히는 모양 (config.h 에 붙여 넣을 수 있음)
const int OTHER_RSSI = -71;
const int OTHER_CHANNEL = 11;
const char OTHER_SSID[] = "neighbor-wifi";
const char NOT_SEEN_HINT[] = " 이 안 보임 — 2.4GHz 인지 확인 (아이패드 핫스팟은 「호환성 최대화」를 켜야 2.4GHz)";

inline size_t postsBetween(unsigned long fromMs, unsigned long toMs) {
  size_t n = 0;
  for (const fake::Post &p : fake::board().posts) {
    if (p.sentMs >= fromMs && p.sentMs < toMs) n++;
  }
  return n;
}

inline size_t postsToBetween(const char *server, unsigned long fromMs, unsigned long toMs) {
  size_t n = 0;
  for (const fake::Post &p : fake::board().posts) {
    if (p.sentMs >= fromMs && p.sentMs < toMs && p.server == server) n++;
  }
  return n;
}

// fromMs 뒤 server 가 2xx 로 받은 (path, bodyPart) 첫 요청의 시작 시각. 없으면 NOT_FOUND. (2026-12-08, 망을 바꾼 뒤 다시 보내기 시험)
inline long firstAcceptedAt(const char *server, const char *path, const char *bodyPart, unsigned long fromMs) {
  for (const fake::Post &p : fake::board().posts) {
    if (p.sentMs >= fromMs && p.server == server && fake::httpOk(p.code) && postMatches(p, path, bodyPart)) {
      return (long)p.sentMs;
    }
  }
  return NOT_FOUND;
}

// fromMs 뒤에 POST 가 있었고 모두 server 로 갔는지
inline bool allPostsGoTo(const char *server, unsigned long fromMs) {
  const size_t n = postsBetween(fromMs, FOREVER);
  return n > 0 && postsToBetween(server, fromMs, FOREVER) == n;
}

// what("scan" | "begin" | "begin-rejected" | "reconnect" | "disconnect") 이 [fromMs, toMs) 에 몇 번. ssid 가 NULL 이면 이름은 보지 않는다.
inline size_t wifiCallCount(const char *what, const char *ssid, unsigned long fromMs, unsigned long toMs) {
  size_t n = 0;
  for (const fake::WifiCall &c : fake::board().wifiCalls) {
    if (c.what != what || c.atMs < fromMs || c.atMs >= toMs) continue;
    if (ssid != NULL && c.ssid != ssid) continue;
    n++;
  }
  return n;
}

inline long firstWifiCallAt(const char *what, const char *ssid, unsigned long fromMs) {
  for (const fake::WifiCall &c : fake::board().wifiCalls) {
    if (c.what == what && c.ssid == ssid && c.atMs >= fromMs) return (long)c.atMs;
  }
  return NOT_FOUND;
}

// begin 한 이름들 (차례대로)
inline std::vector<std::string> begunSsids() {
  std::vector<std::string> out;
  for (const fake::WifiCall &c : fake::board().wifiCalls) {
    if (c.what == "begin") out.push_back(c.ssid);
  }
  return out;
}

inline bool serialHas(const std::string &text) {
  return fake::board().serialLog.find(text) != std::string::npos;
}

// 스캔 목록 한 줄: `  "이름" RSSI -48 채널 1` (+ ` ← n번`)
inline std::string scanLine(const std::string &printedSsid, int rssi, int channel) {
  return "  \"" + printedSsid + "\" RSSI " + std::to_string(rssi) + " 채널 " + std::to_string(channel);
}

// 붙었을 때 찍는 줄 (가짜 보드의 IP 는 늘 0.0.0.0)
inline std::string connectedLine(int net, const std::string &printedSsid, const char *server) {
  return "Wi-Fi " + std::to_string(net) + "번(\"" + printedSsid + "\") 연결 · IP 0.0.0.0 → 서버 " + server;
}

inline std::string notSeenLine(int net, const std::string &printedSsid) {
  return std::to_string(net) + "번(\"" + printedSsid + "\")" + NOT_SEEN_HINT;
}


// text 가 시리얼에 몇 번 찍혔는지
inline size_t serialCount(const std::string &text) {
  size_t n = 0;
  const std::string &log = fake::board().serialLog;
  for (size_t at = log.find(text); at != std::string::npos; at = log.find(text, at + text.size())) n++;
  return n;
}

typedef void (*TestFn)();
struct TestCase {
  const char *name;
  TestFn fn;
};

#define TEST(fn) {#fn, fn}

// 스케치 전역 상태(문·백오프·타이머)가 시험마다 처음부터 시작하도록 시험 하나를 자식 프로세스에서 돌린다.
inline bool runInChild(const TestCase &t) {
  fflush(stdout);
  fflush(stderr);
  const pid_t pid = fork();
  if (pid < 0) {
    perror("fork");
    return false;
  }
  if (pid == 0) {
    t.fn();
    fflush(stdout);
    fflush(stderr);
    _exit(g_failures == 0 ? 0 : 1);
  }
  int status = 0;
  if (waitpid(pid, &status, 0) != pid) return false;
  return WIFEXITED(status) && WEXITSTATUS(status) == 0;
}

inline int runAll(const TestCase *tests, size_t count) {
  int failedTests = 0;
  for (size_t i = 0; i < count; i++) {
    const bool passed = runInChild(tests[i]);
    if (!passed) failedTests++;
    printf("%s %s\n", passed ? "통과" : "실패", tests[i].name);
  }
  printf("\n%zu개 중 %zu개 통과, %d개 실패\n", count, count - (size_t)failedTests, failedTests);
  return failedTests == 0 ? 0 : 1;
}
