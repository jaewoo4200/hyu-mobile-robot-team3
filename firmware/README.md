# 펌웨어 (Arduino)

센서 보드가 Wi-Fi 로 서버(`server/`)의 `POST /api/device/*` 에 바로 보낸다. 서버와 보드는 같은 Wi-Fi 에 있어야 한다. 모든 요청에 헤더 `X-Device-Token`(= 서버 `.env` 의 `DEVICE_SHARED_TOKEN`)을 붙인다. 시뮬레이터(`/sim/`)도 같은 API 를 쓰므로 보드 없이도 서버를 시험할 수 있다.

| 스케치 | 보드 | 하는 일 | 보내는 API |
|---|---|---|---|
| `esp32_rfid_box/` | ESP32 DevKitC (상자마다 1개, 3개) | 장난감 상자 받침의 RC522 로 태그 감지 | `POST /api/device/rfid` `{device_id, reader_id, tag_uid, present}` |
| `d1_door_env_panel/` | LOLIN(WeMos) D1 R1 (ESP8266) | 현관·주방 문 리드 스위치 + PM2008M 미세먼지 + SHT31 온습도 | `POST /api/device/door` `{door_id, open}` · `POST /api/device/env` `{device_id, pm25, pm10, pm1, temp?, hum?}` |
| `nano33iot_impact/` | Arduino Nano 33 IoT | 보드 안 가속도계로 Temi 충격 감지 | `POST /api/device/impact` `{g}` |
| `esp32_door_panel/` | ESP32 | 문만 하는 예비 스케치. 최종 구성에서는 쓰지 않는다 | — |
| `tests/` | 노트북 | 보드 없이 스케치 로직 시험 (`sh firmware/tests/run_tests.sh`, clang++ 만 필요) | — |

## 1. 준비 (Arduino IDE 2.x)

보드 패키지 (File → Preferences → Additional boards manager URLs 에 추가):

| 보드 | 패키지 (사용한 버전) | 보드 이름 · FQBN |
|---|---|---|
| ESP32 | `https://espressif.github.io/arduino-esp32/package_esp32_index.json` → esp32 by Espressif Systems (4.0.0) | ESP32 Dev Module · `esp32:esp32:esp32` |
| D1 R1 | `https://arduino.esp8266.com/stable/package_esp8266com_index.json` → esp8266 by ESP8266 Community (3.1.2) | LOLIN(WeMos) D1 R1 · `esp8266:esp8266:d1` ("D1 R2 & mini" 아님) |
| Nano 33 IoT | Arduino SAMD Boards (1.8.14) | Arduino NANO 33 IoT · `arduino:samd:nano_33_iot` |

라이브러리 (Library Manager): `MFRC522` by GithubCommunity 1.4.12 (`esp32_rfid_box`), `Adafruit SHT31 Library` 2.2.2 + `Adafruit BusIO` 1.17.4 (`d1_door_env_panel`), `WiFiNINA` 2.1.1 (`nano33iot_impact`). Wi-Fi·HTTP·SPI·Wire 는 보드 패키지에 들어 있다.

## 2. 설정 (`config.h`)

각 스케치 폴더의 `config.example.h` 를 **같은 폴더에 `config.h` 로 복사**해 채운다. `config.h` 에는 Wi-Fi 비밀번호와 토큰이 들어가므로 저장소에 올리지 않는다(`.gitignore`). `config.h` 가 없으면 컴파일되지 않는다.

```c
#define WIFI_SSID     "your-ssid"              // 2.4GHz 만
#define WIFI_PASSWORD "your-password"
#define SERVER_URL    "http://<서버IP>:8000"   // 끝 슬래시 없음. Nano 는 SERVER_HOST "<서버IP>" + SERVER_PORT 8000
#define DEVICE_TOKEN  "change-this-token"      // 서버 DEVICE_SHARED_TOKEN 과 같은 값
#define BOX_ID        "box1"                   // esp32_rfid_box 만: box1 | box2 | box3
```

| 스케치 | 더 볼 키 (기본값) |
|---|---|
| `d1_door_env_panel` | `DEVICE_ID`("panel1") · `DOOR_ENTRANCE_OPEN_LEVEL`·`DOOR_KITCHEN_OPEN_LEVEL`(LOW, 5절 자석 시험으로 정함) · `PM_USE_UART`(꺼짐, 켜면 PM2008M 을 UART 로) · `USE_SHT31`·`SHT31_ADDR`(켜짐·0x45, SHT31 이 없으면 `USE_SHT31` 줄을 지움) · `ENV_SEND_INTERVAL_MS`(30초) |
| `esp32_rfid_box` | `RC522_SS_PIN`·`RC522_RST_PIN` 등 핀 바꾸기(주석) · `POLL_INTERVAL_MS`(200) · `PRESENT_CONFIRM_COUNT`(3) · `ABSENT_TIMEOUT_MS`(1500) |
| `nano33iot_impact` | `IMPACT_THRESHOLD_G`(1.2) · `DEBUG_PEAKS`(1이면 1초마다 최대 흔들림을 시리얼에 찍음) |

**Wi-Fi 두 개 (선택)**: `config.example.h` 의 "두 번째 Wi-Fi" 주석(`WIFI2_SSID`·`WIFI2_PASSWORD`·`SERVER2_URL`, Nano 는 `SERVER2_HOST`)을 풀면 공유기와 휴대폰 핫스팟을 번갈아 쓸 수 있다. 부팅 때 주변 Wi-Fi 를 훑어 시리얼에 모두 찍고, 보이는 쪽(둘 다면 1번)에 붙어 **그 망과 짝인 서버 주소**로 보낸다. 한 망에서 연속 2번 못 붙거나, 서버에 연속 3번 못 닿은 채 60초가 지나면 다른 망으로 옮기고 밀린 이벤트를 새 서버로 보낸다. 한 망만 적으면 이 동작은 없다.

- 이름은 바이트 그대로 비교한다. iPad 기본 이름(「○○’s iPad」)의 `’` 는 굽은 따옴표라 `'` 로 적으면 안 붙는다. 시리얼 목록의 `"..."` 를 따옴표째 복사해 넣는다.
- ESP32·ESP8266·Nano 33 IoT 는 2.4GHz 만 본다. iPad 개인용 핫스팟은 설정에서 「호환성 최대화」를 켜야 2.4GHz 로 나온다.
- 서버에 닿는지 보려고 60초 동안 요청이 없으면 `GET /api/health` 를 보낸다. 그래서 공유기는 보이는데 서버가 핫스팟에 있는 날에는 켜고 1~2분 뒤에 옮겨 간다(공유기를 끄면 부팅 때 바로 2번을 고른다). 기준은 `SERVER_FAIL_SWITCH`·`NET_MIN_DWELL_MS`·`PROBE_INTERVAL_MS`·`PROBE_TIMEOUT_MS`(`config.example.h` 주석)로 바꾼다.

## 3. 업로드

Arduino IDE 에서 보드·포트를 고르고 업로드한다. 시리얼 모니터는 모두 115200 baud. 터미널에서는 IDE 에 든 `arduino-cli` 를 쓸 수 있다:

```sh
CLI="/Applications/Arduino IDE.app/Contents/Resources/app/lib/backend/resources/arduino-cli"
"$CLI" compile --fqbn esp32:esp32:esp32 firmware/esp32_rfid_box
"$CLI" compile --fqbn esp8266:esp8266:d1 firmware/d1_door_env_panel          # UART 모드: --build-property "compiler.cpp.extra_flags=-DPM_USE_UART"
ls /dev/cu.*                                                                 # 보드를 꽂기 전·후로 비교해 새 포트를 찾는다
"$CLI" upload -p /dev/cu.usbserial-XXXX --fqbn esp8266:esp8266:d1 firmware/d1_door_env_panel
```

- 포트가 안 생기면 케이블부터 바꾼다(충전 전용 케이블은 데이터선이 없다).
- 포트는 보이는데 업로드가 실패하면(`Failed to connect`·시간 초과): "Connecting…" 이 뜰 때 보드의 **BOOT 버튼을 누르고 있기**, Tools → Upload Speed 를 115200 으로 낮추기. 그래도 안 되면 WCH 공식 CH9102/CH34x macOS 드라이버를 설치한다(포트 이름이 `/dev/cu.wchusbserial*` 로 바뀔 수 있다).
- Nano 33 IoT 가 Wi-Fi 에 안 붙으면 NINA 모듈 펌웨어를 올린다(Tools → WiFi101/WiFiNINA Firmware Updater).

## 4. 배선

### d1_door_env_panel (D1 R1)

코드는 GPIO 번호를 쓴다. D1 R1 은 보드 글자가 GPIO 번호와 다르고 같은 GPIO 가 두 자리에 나와 있다(둘 중 아무 자리나). GPIO0·2·15(부팅 핀)·1·3(USB 시리얼)은 쓰지 않는다.

| 부품 · 핀 | GPIO | D1 R1 글자 |
|---|---|---|
| 현관 리드 스위치 (다른 쪽은 GND) | GPIO14 | D5 / D13 |
| 주방 안전문 리드 스위치 (다른 쪽은 GND) | GPIO12 | D6 / D12 |
| I2C SDA (PM2008M 5번 · SHT31 SDA) | GPIO4 | D4 / D14 |
| I2C SCL (PM2008M 4번 · SHT31 SCL) | GPIO5 | D3 / D15 |
| PM2008M 전원 | 5V · GND | 5V · GND |
| SHT31 (DFRobot SEN0331) 전원 | **3V3** · GND | 3.3V · GND |
| (UART 모드만) PM2008M 4번 TXD → | GPIO13 | D7 / D11 |
| (UART 모드만) PM2008M 5번 RXD ← | GPIO16 | D2 |

PM2008M 8핀 커넥터: 1 NC · 2 CTL(I2C 모드는 **GND**, UART 모드는 띄움) · 3 RESET(연결 안 함) · 4 TXD/SCL · 5 RXD/SDA · 6 SET(연결 안 함) · 7 GND · 8 VCC **5V**(±0.1V). I2C 주소 0x28, 100kHz 이하. UART 는 9600 8N1.

- **SHT31 은 3V3 에** 꽂는다. 5V 에 꽂으면 보드의 풀업이 ESP8266 핀에 5V 를 건다. 주소 0x45. SHT31 없이 PM2008M 만 쓰면 SDA·SCL 에서 3V3 로 4.7k~10kΩ 풀업을 하나씩 단다.
- PM2008M 을 처음 이을 때: 케이블에 CTL(2번) 선이 있는지 도통으로 보고(없으면 `PM_USE_UART`), 팬이 도는 동안 8–7번 전압이 4.9V 이상인지, D1 에 잇기 전 SDA·SCL 쉬는 전압이 3.6V 이하인지 잰다(5V 가까우면 레벨 변환기).
- PM2008M 은 바닥에서 20cm 넘게, 공기 구멍을 막지 않고, 공기청정기 바람이 바로 닿지 않는 곳에 둔다(청정기 바람을 재면 방 공기를 깨끗하다고 잘못 본다).
- 시리얼에 `길이 모자람`(I2C 응답 없음: 선·CTL·풀업·전원) · `머리 다름`(다른 모드로 답함) · `검사 값 틀림`(잡음) 이 찍히면 그 값은 버린다.

### esp32_rfid_box (RC522)

| RC522 | ESP32 | (같은 스케치를 D1 R1 에 올릴 때) |
|---|---|---|
| SDA (SS) | GPIO5 | GPIO15 (D10) |
| SCK | GPIO18 | GPIO14 (D5 / D13) |
| MOSI | GPIO23 | GPIO13 (D7 / D11) |
| MISO | GPIO19 | GPIO12 (D6 / D12) |
| RST | GPIO27 | GPIO4 (D4 / D14) |
| 3.3V · GND | 3V3 (**5V 금지**) · GND | 3.3V · GND |

- 보드만 LOLIN(WeMos) D1 R1 로 고르면 같은 스케치가 ESP8266 용으로 컴파일된다. D1 R1 핀이 문 패널과 겹치므로 문 패널과 다른 보드를 쓴다.
- 부팅하면 `RC522 VersionReg=0x..` 가 찍힌다. 0x00·0xFF 면 칩이 답하지 않는 것이니 배선을 본다.
- RC522 안테나 면을 상자 바닥 바로 아래에 두고, 태그가 안테나에서 1~3cm 안에 오게 한다. 바닥이 두껍거나 금속이면 안 읽힌다.

### nano33iot_impact

배선 없음. 보드 안 가속도계(I2C 0x6A, LSM6DS3·LSM6DS3TR-C·LSM6DSOX)를 ±16g·416Hz 로 직접 설정한다. `|a| − 1g` 가 `IMPACT_THRESHOLD_G` 를 넘으면 40ms 동안의 최댓값을 `g` 로 보내고 1.5초 쉰다. 보내지 못하면 최근 1건을 3초마다 다시 보낸다. LED: Wi-Fi 연결 시 켜짐 · 충격을 보낼 때 한 번 깜빡 · 가속도계를 못 찾으면 3번 깜빡임 반복. 보드를 Temi 몸에 붙인 채 `DEBUG_PEAKS` 로 주행·회전 때 값과 손으로 칠 때 값을 보고 `IMPACT_THRESHOLD_G` 와 서버 `.env` 의 충격 기준(`IMPACT_*_G`)을 맞춘다.

## 5. 문 극성 자석 시험 (문마다)

리드 스위치(5C-38)는 자석이 가까울 때 접점이 붙는지 떨어지는지 제품마다 달라서 문마다 `DOOR_*_OPEN_LEVEL` 로 정한다.

1. 멀티미터 도통 모드로 ① 자석을 붙였을 때(문 닫힘) ② 5cm 넘게 뗐을 때(문 열림) 소리가 나는지 본다. 또는 스케치를 올리고 시리얼에서 `문 entrance -> 열림 (핀 LOW)` 처럼 찍히는 핀 값을 본다.
2. 정한다: 문 열림에 접점이 붙음(핀 LOW) → `LOW`, 문 열림에 접점이 떨어짐(핀 HIGH) → `HIGH`.
3. 다시 올린 뒤 문을 여닫아 시리얼·시뮬레이터·부모 앱의 문 상태가 실제와 같은지 본다. 자석은 문짝, 스위치는 문틀에 붙인다.

설치한 뒤 현관이 거꾸로 보고되면 서버 `.env` 의 `DOOR_ENTRANCE_INVERT=1` 로도 뒤집을 수 있다.

## 6. 태그 UID 를 서버와 맞추기

1. `esp32_rfid_box` 를 올리고 시리얼 모니터를 연다. 태그를 받침에 올리면 `[rfid_box] UID 읽힘: 04AB12CD` 처럼 찍힌다.
2. 그 값을 `server/config/tags.json` 에 적는다: `{"bear": "...", "dino": "...", "rabbit": "..."}`. 또는 `.env` 의 `TAG_BEAR`·`TAG_DINO`·`TAG_RABBIT`(이쪽이 우선).
3. 받침의 `BOX_ID` 와 장난감의 집 바구니가 맞아야 정리 완료로 본다: `bear`=box1 · `dino`=box2 · `rabbit`=box3.

## 7. 동작 요약

- rfid: 200ms 마다 읽고, 같은 UID 3회 연속이면 `present:true`, 그 태그가 1.5초 안 보이면 `present:false`.
- 문: 60ms 디바운스. 부팅 때 한 번, 그 뒤 바뀔 때와 60초마다 지금 상태를 보낸다(서버를 다시 켜도 1분 안에 문 상태가 맞춰진다).
- 방 공기: 켜고 10초 뒤부터 3초마다 읽어 최근 3개의 중앙값을 30초마다 보낸다. 정상 값이 20초보다 오래되면 보내지 않는다.
- 전송 실패: 문은 마지막 상태만, 태그는 4칸 큐로 보관하고 3초에서 30초까지 늘어나는 간격으로 다시 보낸다. 방 공기는 실패하면 그 값만 버린다.
- HTTP 요청은 loop 안에서 동기로 나가므로 서버가 답하지 않으면 한 번에 최대 3초(`HTTP_TIMEOUT_MS`) 센서 읽기가 멈춘다. HTTPS 가 아니므로 같은 LAN 안에서만 쓴다.
- D1 R1 은 `PM_USE_UART` 에서 IRAM 이 거의 차 있다. 라이브러리를 더 넣다가 링크가 실패하면 I2C 모드로 쓴다.

`USE_FIREBASE`(Firebase 미러)는 선택 기능이며 최종 구성에서는 쓰지 않는다.
