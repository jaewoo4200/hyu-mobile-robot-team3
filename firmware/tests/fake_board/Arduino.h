// 호스트 시험용 Arduino.h — 스케치가 쓰는 것만 흉내 낸다. 진짜 보드 코어가 아니다 (fake_board.h).
#pragma once

#include <ctype.h>
#include <math.h>
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#include <string>

#include "fake_board.h"

#define HIGH 0x1
#define LOW 0x0
#define OUTPUT 0x01
#define INPUT_PULLUP 0x02
#define HEX 16
#define DEC 10
#define LED_BUILTIN 13

typedef uint8_t byte;

inline unsigned long millis() { return fake::board().nowMs; }
inline void delay(unsigned long ms) { fake::board().nowMs += ms; }
inline void yield() {}   // ESP8266 와치독에 숨 돌릴 틈을 주는 자리 (가짜 보드는 할 일 없음)
inline int digitalRead(uint8_t pin) { return fake::board().pins[pin]; }
inline void digitalWrite(uint8_t pin, int level) { fake::board().pins[pin] = level; }
inline void pinMode(uint8_t, uint8_t) {}

class String {
 public:
  String() {}
  String(const char *s) : s_(s ? s : "") {}
  String(float v, unsigned int decimals) {
    char buf[32];
    snprintf(buf, sizeof(buf), "%.*f", (int)decimals, (double)v);
    s_ = buf;
  }
  // 진짜 String 처럼 16진수는 소문자로 (스케치가 toUpperCase 한다)
  explicit String(unsigned char v, unsigned char base) {
    char buf[8];
    snprintf(buf, sizeof(buf), base == HEX ? "%x" : "%u", (unsigned)v);
    s_ = buf;
  }
  String &operator+=(const char *s) {
    s_ += s;
    return *this;
  }
  String &operator+=(const String &o) {
    s_ += o.s_;
    return *this;
  }
  String &operator+=(char c) {
    s_ += c;
    return *this;
  }
  String operator+(const char *s) const { return String((s_ + s).c_str()); }
  String operator+(const String &o) const { return String((s_ + o.s_).c_str()); }
  bool operator==(const String &o) const { return s_ == o.s_; }
  bool operator!=(const String &o) const { return s_ != o.s_; }
  void toUpperCase() {
    for (size_t i = 0; i < s_.size(); i++) s_[i] = (char)toupper((unsigned char)s_[i]);
  }
  unsigned int length() const { return (unsigned int)s_.size(); }
  String substring(unsigned int from, unsigned int to) const {
    if (from >= s_.size() || to <= from) return String();
    return String(s_.substr(from, to - from).c_str());
  }
  long toInt() const { return strtol(s_.c_str(), NULL, 10); }
  const char *c_str() const { return s_.c_str(); }
  const std::string &str() const { return s_; }

 private:
  std::string s_;
};

// Serial.print(IPAddress) 처럼 스스로 찍는 값 (진짜 코어의 Printable)
class FakePrintable {
 public:
  virtual ~FakePrintable() {}
  virtual std::string printed() const = 0;
};

// 시리얼 출력은 fake::board().serialLog 에 모은다(시험이 찾아봄). FAKE_BOARD_VERBOSE=1 이면 [시각] 을 붙여 stdout 에도 찍는다.
// fake::board().hostSerialOpen 이 false 면(노트북에서 포트를 연 프로그램이 없음) 찍은 글은 버려진다 — Nano 33 IoT 의 USB CDC 처럼.
class FakeSerial {
 public:
  void begin(unsigned long) { fake::board().quiet = getenv("FAKE_BOARD_VERBOSE") == NULL; }
  // 진짜 SAMD 코어: 부팅 0.5초 안에는 false, 부를 때마다 10ms 쉰다, 포트의 DTR·RTS 중 하나가 켜져 있으면 true
  explicit operator bool() {
    delay(SAMD_BOOL_DELAY_MS);
    return millis() >= SAMD_BOOL_MIN_UPTIME_MS && fake::board().hostSerialOpen;
  }
  bool dtr() { return fake::board().hostSerialOpen; }
  bool rts() { return fake::board().hostSerialOpen; }

  void print(char c) { write(std::string(1, c)); }
  void print(const char *s) { write(s); }
  void print(int v, int base = DEC) { printNumber(base == HEX ? "%X" : "%d", v); }
  void print(unsigned int v, int base = DEC) { printNumber(base == HEX ? "%X" : "%u", v); }
  void print(long v, int base = DEC) { printNumber(base == HEX ? "%lX" : "%ld", v); }
  void print(unsigned long v, int base = DEC) { printNumber(base == HEX ? "%lX" : "%lu", v); }
  void print(double v, int digits = 2) {
    char buf[NUMBER_MAX_CHARS];
    snprintf(buf, sizeof(buf), "%.*f", digits, v);
    write(buf);
  }
  void print(const FakePrintable &p) { write(p.printed()); }
  void println() { print('\n'); }
  void println(const char *s) {
    print(s);
    println();
  }
  void println(int v, int base = DEC) {
    print(v, base);
    println();
  }
  void println(unsigned long v, int base = DEC) {
    print(v, base);
    println();
  }
  void printf(const char *fmt, ...) __attribute__((format(printf, 2, 3))) {
    char buf[LINE_MAX_CHARS];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    write(buf);
  }

 private:
  enum { LINE_MAX_CHARS = 1024, NUMBER_MAX_CHARS = 32 };
  static const unsigned long SAMD_BOOL_DELAY_MS = 10;
  static const unsigned long SAMD_BOOL_MIN_UPTIME_MS = 500;
  bool atLineStart_ = true;

  template <typename T>
  void printNumber(const char *fmt, T v) {
    char buf[NUMBER_MAX_CHARS];
    snprintf(buf, sizeof(buf), fmt, v);
    write(buf);
  }

  void write(const std::string &text) {
    fake::Board &b = fake::board();
    if (!b.hostSerialOpen) return;
    b.serialLog += text;
    if (b.quiet) return;
    for (size_t i = 0; i < text.size(); i++) {
      if (atLineStart_) ::printf("[%7lu] ", b.nowMs);
      putchar(text[i]);
      atLineStart_ = text[i] == '\n';
    }
  }
};

static FakeSerial Serial;
