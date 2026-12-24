# 라즈베리파이 (Temi 위) — 웹캠 · 가위바위보 서보 손 · UPS

Temi 에 단 Raspberry Pi 4 에서 도는 프로그램. 웹캠 프레임을 서버로 올리고, 서버의 가위바위보 손 동작을 서보로 보여 주고, UPS 배터리 값을 보고한다.

## 파일

| 파일 | 하는 일 |
|---|---|
| `camera_push.py` | USB 웹캠 → `POST /api/camera/frame` (JPEG, 헤더 `X-Device-Token`·`X-Captured-At`) |
| `rps_hand.py` | `ws://<서버>/ws?role=hand` 를 듣고 `show_hand` 메시지대로 지시봉 서보를 움직인다 |
| `hand_motion.py` | 지시봉 자세 규칙. `rps_hand.py` 가 불러 쓰므로 **같은 폴더에 함께 복사**한다 |
| `ups_status.py` | UPS(52Pi EP-0245)를 60초마다 읽어 `POST /api/device/ups` |
| `systemd/temi-camera.service` · `temi-hand.service` · `temi-ups.service` | 부팅 때 자동 시작 (`Restart=always`) |
| `install_services.sh` | 위 서비스 설치·다시 설치·지우기 (Pi 에서 `sudo`) |
| `start_camera.sh` | 서비스가 깔려 있으면 `temi-camera` 를 다시 시작, 아니면 nohup 으로 카메라를 켠다 |
| `impact_sensor.py` | ADXL345 충격 센서(선택). 최종 구성에서는 `firmware/nano33iot_impact` 가 대신한다 |

## 준비

- 서비스 파일과 설치 스크립트는 사용자 `team3`, 폴더 `/home/team3/temi-quest` 를 쓴다. 다르면 `systemd/*.service` 와 `install_services.sh` 의 `PI_USER` 를 고친다.
- 그 폴더에 두 파일을 만든다: `server_url`(예 `http://<서버IP>:8000`), `device_token`(서버 `DEVICE_SHARED_TOKEN` 과 같은 값).
- 카메라는 OpenCV 가 필요하다: `sudo apt install python3-opencv` 또는 venv 에 `pip install opencv-python-headless`. 없으면 `--fswebcam`(fswebcam 명령)으로도 된다.

노트북에서 복사:

```sh
cd pi
scp camera_push.py rps_hand.py hand_motion.py ups_status.py start_camera.sh install_services.sh <Pi 계정>@<Pi 주소>:~/temi-quest/
scp -r systemd <Pi 계정>@<Pi 주소>:~/temi-quest/
```

## 서비스 설치 (Pi 에서)

```sh
cd ~/temi-quest
sudo bash install_services.sh               # 카메라·손·UPS 모두
sudo bash install_services.sh camera        # 고른 것만 (camera | hand | ups)
sudo bash install_services.sh --uninstall   # 멈추고 유닛을 지운다 (temi.env·venv·그룹은 남김)
```

설치 스크립트는 여러 번 다시 돌려도 된다. 하는 일:

1. Pi·sudo·사용자·필요한 파일을 먼저 확인하고, 하나라도 없으면 아무것도 바꾸지 않고 멈춘다.
2. 손: `apt install python3-lgpio`, venv 가 시스템 패키지를 같이 보게 하고 `websocket-client` 설치. UPS: `smbus2` 설치, I2C 가 꺼져 있으면 `raspi-config nonint do_i2c 0` 으로 켠다. venv(`~/temi-quest/venv`)가 없으면 만든다.
3. 사용자를 video·gpio·i2c 그룹에 넣는다.
4. `server_url`·`device_token` 으로 `temi.env`(`SERVER_URL`, `DEVICE_TOKEN`, 권한 600)를 만든다. 토큰은 화면에 찍지 않는다.
5. 유닛을 `/etc/systemd/system` 에 복사하고 `enable`·`restart` 한 뒤 상태와 마지막 로그를 보여 준다.

코드를 고치면 다시 복사하고 스크립트를 다시 돌린다(손 코드만이면 `sudo systemctl restart temi-hand` 로 충분). `server_url`·`device_token` 을 바꿨을 때도 다시 돌려야 `temi.env` 가 바뀐다. 토큰은 명령줄이 아니라 환경 변수로만 넘긴다(`ps`·`systemctl status` 에 보이지 않게).

```sh
journalctl -u temi-hand -f                  # 손: "손: 모두 세움 (시작)", "손: 모두 뒤로(준비)", "손: 바위 세움" …
journalctl -u temi-ups -n 20
journalctl -u temi-camera -f
systemctl is-active temi-camera temi-hand temi-ups
```

- 서비스가 5초마다 계속 다시 켜지면 `journalctl -u <서비스> -n 50` 에서 첫 오류를 본다. 손은 `hand_motion.py` 를 함께 복사하지 않았을 때 이렇게 된다(설치 전에 `ls rps_hand.py hand_motion.py` 로 확인).
- 서버 쪽에서는 `/api/health` 의 `hand_connected` 로 손이 붙었는지 본다.

## 서보 손

| 지시봉 | GPIO (BCM) | 헤더 핀 |
|---|---|---|
| 바위 rock | GPIO12 | 32 |
| 가위 scissors | GPIO13 | 33 |
| 보 paper | GPIO5 | 29 |
| 예비 spare | GPIO6 | 31 (게임에는 안 씀) |

SG-90 선: 주황(신호) → 위 GPIO, 빨강(+5V) → **따로 둔 5V 전원**, 갈색(GND) → 그 전원의 GND.

- 서보 +5V 를 Pi 의 5V 핀에서 따지 않는다. 서보가 움직일 때 전류가 튀어 Pi 가 재부팅되거나 SD 카드가 상할 수 있다. **따로 5V 3A 이상** 전원을 쓴다.
- 서보 전원 GND 와 Pi GND(헤더 30 또는 34)를 **반드시 묶는다**. 안 묶으면 서보가 제멋대로 돈다.
- 서보 가까이 +5V–GND 사이에 470~1000 µF 전해 콘덴서를 단다(긴 다리 +, 띠 쪽 −. 거꾸로 달면 터진다).
- 선을 꽂고 뺄 때는 Pi 와 서보 전원을 모두 끈다. Pi 신호는 3.3V 라 일부 복제 서보는 레벨 변환기가 필요할 수 있다.

서버는 `{"type": "robot", "action": "show_hand", "hand": "rock"|"scissors"|"paper"|null, "shake": bool}` 를 보낸다. 판정은 서버가 하고 손은 받은 대로만 움직인다.

| 때 | 서버 메시지 | 지시봉 |
|---|---|---|
| 켜질 때·대기 | — | 셋 다 세움 |
| 게임 시작·다음 판 | `hand=null, shake=true` | 셋 다 뒤로 눕힘(준비) |
| 판정 공개 | `hand=rock\|scissors\|paper` | 그 손만 세움 (앞 판 손이 서 있으면 모두 눕히고 0.3초 뒤) |
| 게임 끝 | `hand=null, shake=false` | 셋 다 세움 |
| 게임 중 Temi 가 이동 | 상태 `robot.moving_to` 또는 `robot.task.kind` = follow·go·go_and_back·route | 셋 다 세운 채 둔다 |
| 다시 연결·메시지를 놓침 | 상태 `game` | `null` 이면 세움, 게임 중이면 준비 |

서보는 한 번에 하나씩, 펄스를 0.6초 내고 끊는다(떨림 없음).

### 펄스 맞추기

1500 µs = 똑바로 세움으로 지시봉을 끼우고, "뒤로 눕힘" 값은 서보마다 찾는다(혼 방향에 따라 1500 보다 작을 수도 클 수도 있다). 허용 500~2500 µs. **`hand.env` 를 적기 전에 서비스를 켜면 기본 600 µs 로 눕는데, 그 서보에서는 앞으로 넘어가는 방향일 수 있다.**

1. `sudo systemctl stop temi-hand` (서비스가 핀을 잡고 있으면 `--move` 가 "GPIO busy"), `cd ~/temi-quest`.
2. `venv/bin/python rps_hand.py --move rock=1500` 으로 세우고 혼을 끼운다. 기울면 20~50 µs 씩 바꿔 본다.
3. 100~200 µs 씩 한쪽으로 가 보며(`--move rock=1300` …, 앞으로 가면 `1700` … 쪽) 뒤로 충분히 눕는 값을 찾는다. 서보가 "지잉" 소리를 내면 너무 간 것이다.
4. 찾은 값을 `~/temi-quest/hand.env` 에 적는다(주석은 따로 된 줄에만, 값 뒤에 `#` 를 붙이면 설정 오류):

   ```sh
   HAND_UP_US=rock=1500,scissors=1500,paper=1500
   HAND_DOWN_US=rock=<값>,scissors=<값>,paper=<값>
   # 핀을 바꿨으면 HAND_PINS=rock=12,scissors=13,paper=5,spare=6 · gpiochip 이 0 이 아니면 HAND_GPIOCHIP
   ```
5. 확인: `set -a; . ./hand.env; set +a; venv/bin/python rps_hand.py --selftest` (모두 세움 → 모두 뒤로 → 바위 → 가위 → 보 → 모두 세움). `--dry-run` 을 붙이면 펄스 값만 출력한다.
6. `sudo systemctl restart temi-hand`.

### 보조배터리 깨우기 (선택)

서보 5V 를 보조배터리로 줄 때, 부하가 작으면 출력이 꺼지는 보조배터리를 깨우려고 몇 초마다 더미 부하(약 200 mA)를 잠깐 켠다.

```
서보 +5V ─ 100 Ω × 4 병렬(약 25 Ω) ─ 2N2222A 컬렉터 C
헤더 핀 37 (GPIO26) ─ 400 Ω ─ 베이스 B,  베이스 B ─ 100 kΩ ─ 이미터 E,  이미터 E ─ GND (Pi GND 와 묶음)
```

- 2N2222A 다리 순서(E·B·C 또는 C·B·E)는 부품 데이터시트로 확인한다. 켜진 동안 저항 묶음 양 끝이 4.5V 쯤이면 맞다.
- 1/4 W 저항이 한도 그대로라 잠깐씩만 켠다. 켜는 시간 0.1~3초, 간격은 그 4배 이상·60초 이하만 받는다.
- `hand.env` 에 `HAND_KEEPALIVE_GPIO=26` · `HAND_KEEPALIVE_EVERY_SEC=10` · `HAND_KEEPALIVE_ON_SEC=1` 을 적고 서비스를 다시 켠다. 비우면 끔(기본). 서보 핀, GPIO0·1·2·3 은 받지 않는다.
- 저항이 뜨거우면 서보 전원을 빼고 `sudo systemctl restart temi-hand`(시작할 때 핀을 LOW 로 잡는다).

## UPS (52Pi EP-0245)

- **18650 두 개를 직렬로**(2S, 완충 8.4V) 넣어야 켜진다. 보호·자동 켜짐 기준이 7400 mV 라 한 개로는 안 켜진다.
- I2C 버스 1, 주소 0x17 (`i2cdetect -y 1` 에 `17`). 레지스터는 **읽기만** 한다: 0x10 입력 전압, 0x12 배터리 전압, 0x1A 배터리 전류(양수 = 충전), 0x1F 상태. 0x29 는 펌웨어 업데이트 모드로 바뀌므로 `i2cset` 으로도 건드리지 않는다. 레지스터 표: 52Pi 위키 https://wiki-md.52pi.com/docs/EP-0245
- 처음 꽂으면 `venv/bin/python ups_status.py --once --no-post` 로 배터리 전압이 7000~8500 근처인지 본다. 터무니없으면(예 16415) `--swap-bytes` 로 다시 보고, 맞으면 `systemd/temi-ups.service` 의 `ExecStart` 끝에도 붙인다.
- 서버로 `{"battery_mv", "input_mv", "current_ma", "charging", "low", "fail"}` 를 60초마다 보낸다. UPS 가 없거나 I2C 오류면 5분에 한 번만 기록한다. 부모 앱·시뮬레이터에 대략 퍼센트(7400 mV = 0 %, 8400 mV = 100 %)가 뜬다.

## 노트북에서 시험

켜 둔 서버와 다른 포트로 시험 서버를 띄우고 붙인다.

```sh
python3 rps_hand.py --dry-run --selftest                          # 서버 없이 할 일만 출력
python3 rps_hand.py --dry-run --server http://127.0.0.1:8011      # pip install websocket-client 필요
python3 ups_status.py --dry-run --once --no-post                  # 가짜 값
python3 camera_push.py --server http://127.0.0.1:8011 --test-image cover.jpg   # 카메라 없이 사진 한 장을 계속 보냄
cd ../server && .venv/bin/python -m pytest -q tests/test_pi_rps_hand.py tests/test_pi_ups_status.py tests/test_pi_camera_push.py
```
