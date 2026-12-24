// 호스트 시험용 MFRC522 — fake::board().tagUid 가 비어 있지 않으면 그 태그가 받침 위에 있다. esp32_rfid_box 가 쓰는 부분만.
// 이름·모양은 MFRC522 by GithubCommunity 1.4.x 를 따른다. 실제 SPI·안테나는 없다.
#pragma once

#include "Arduino.h"

class MFRC522 {
 public:
  enum StatusCode : byte { STATUS_OK = 0, STATUS_ERROR = 1, STATUS_COLLISION = 2, STATUS_TIMEOUT = 3 };
  enum PCD_Register : byte { VersionReg = 0x37 << 1 };
  enum PCD_RxGain : byte { RxGain_max = 0x07 << 4 };

  struct Uid {
    byte size;
    byte uidByte[10];
    byte sak;
  };

  Uid uid;

  // 받은 SS · RST 핀은 fake::board() 에 남긴다 (스케치의 보드별 기본 핀 시험)
  MFRC522(byte ssPin, byte rstPin) : uid() {
    fake::board().rc522SsPin = ssPin;
    fake::board().rc522RstPin = rstPin;
  }
  void PCD_Init() {}
  void PCD_SetAntennaGain(byte) {}
  byte PCD_ReadRegister(PCD_Register) { return CHIP_VERSION; }

  StatusCode PICC_WakeupA(byte *, byte *) {
    return fake::board().tagUid.empty() ? STATUS_TIMEOUT : STATUS_OK;
  }

  bool PICC_ReadCardSerial() {
    const std::vector<uint8_t> &tag = fake::board().tagUid;
    if (tag.empty()) return false;
    const size_t n = tag.size() < sizeof(uid.uidByte) ? tag.size() : sizeof(uid.uidByte);
    for (size_t i = 0; i < n; i++) uid.uidByte[i] = tag[i];
    uid.size = (byte)n;
    return true;
  }

  StatusCode PICC_HaltA() { return STATUS_OK; }

 private:
  static const byte CHIP_VERSION = 0x92;   // RC522 v2.0
};
