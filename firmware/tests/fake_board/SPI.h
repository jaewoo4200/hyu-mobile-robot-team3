// 호스트 시험용 SPI — esp32_rfid_box 가 부르는 begin 만. 실제 버스는 없다 (태그는 MFRC522.h 가 흉내 낸다).
// 준 핀은 fake::board().spiPins 에 남긴다. (2026-12-15) -DESP8266 이면 ESP8266 코어처럼 핀을 받지 않는 begin() 만 있다 —
// 스케치가 ESP8266 쪽에서 ESP32 꼴(begin(sck, miso, mosi, ss))을 부르면 노트북 컴파일에서 바로 걸린다.
#pragma once

#include "Arduino.h"

class FakeSPI {
 public:
#if defined(ESP8266)
  // ESP8266: 하드웨어 SPI 핀이 고정이라 핀을 받지 않는다 (SCK GPIO14 · MISO GPIO12 · MOSI GPIO13)
  void begin() { record(fake::NO_PIN, fake::NO_PIN, fake::NO_PIN, fake::NO_PIN); }
#else
  // ESP32: 핀을 주지 않으면 -1 (코어의 기본 VSPI 핀)
  void begin(int8_t sck = -1, int8_t miso = -1, int8_t mosi = -1, int8_t ss = -1) { record(sck, miso, mosi, ss); }
#endif

 private:
  static void record(int sck, int miso, int mosi, int ss) {
    fake::Board &b = fake::board();
    const int pins[fake::SPI_PIN_COUNT] = {sck, miso, mosi, ss};
    for (int i = 0; i < fake::SPI_PIN_COUNT; i++) b.spiPins[i] = pins[i];
    b.spiBeginCount++;
  }
};

static FakeSPI SPI;
