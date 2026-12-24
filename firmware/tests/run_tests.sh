#!/bin/sh
# 펌웨어를 노트북에서 시험한다. 보드·arduino-cli 없이 C++ 컴파일러(macOS 는 clang++)만 있으면 된다. 실행: sh poc/firmware/tests/run_tests.sh
#   1) test_pm2008m            : d1_door_env_panel 의 순수 헤더(pm2008m.h·env_json.h)
#   2) test_d1_panel_send      : d1_door_env_panel 스케치 전체를 가짜 보드(fake_board/)에서 — 문 우선·공기 실패·문 다시 보내기
#   3) test_esp32_door_panel_send : esp32_door_panel 스케치의 문 전송 규칙
#   4) test_nano_wifi_pick     : nano33iot_impact 의 순수 헤더(wifi_pick.h) — 두 Wi-Fi 고르기·서버 짝·SSID 출력 모양
#   5) test_wifi_multi         : ESP 스케치 셋이 같이 쓰는 wifi_multi.h 의 순수 규칙 (세 사본이 같은지 먼저 본다)
#   6) test_rfid_box_send      : esp32_rfid_box 스케치 전체를 가짜 보드에서 — 태그 보고 · 보드별 RC522 핀.
#                                (2026-12-15) -DESP8266 으로 한 번 더(이름 끝 _d1) — 같은 스케치의 D1 R1(ESP8266) 쪽 코드
#   7) test_nano_sketch        : nano33iot_impact 스케치 전체를 가짜 보드(WiFiNINA·가속도계)에서 — 두 Wi-Fi·충격 서버·늦게 연 모니터
#   2·3·6 은 두 Wi-Fi 규칙(wifi_cases.h)도 시험하고, 2·3·6·7 은 2번 Wi-Fi 를 넣은 설정(config_two_networks.h)으로 한 번 더 돈다(이름 끝 _two).
# 스케치는 임시 폴더에 복사하고 config.example.h 를 config.h 로 둔다 — 저장소의 config.h(Wi-Fi 비밀번호·토큰)는 읽지 않는다.
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
FW="$HERE/.."
CXX="${CXX:-clang++}"
OUT="$(mktemp -d "${TMPDIR:-/tmp}/firmware-tests.XXXXXX")"
trap 'rm -rf "$OUT"' EXIT

CXXFLAGS="-std=c++11 -Wall -Wextra -Werror -pedantic -g -fsanitize=address,undefined -fno-sanitize-recover=all"

# 스케치 폴더의 헤더와 .ino 를 $OUT/[<변형>/]<이름>/ 에 복사한다 (.ino → .cpp, config.example.h → config.h).
#   copy_sketch <이름> [<변형> <config.h 끝에 붙일 파일>]   예: copy_sketch esp32_rfid_box two "$HERE/config_two_networks.h"
copy_sketch() {
  name="$1"
  variant="${2:-}"
  extra="${3:-}"
  dst="$OUT/${variant:+$variant/}$name"
  mkdir -p "$dst"
  for f in "$FW/$name"/*.h; do
    [ "$(basename "$f")" = "config.h" ] && continue
    cp "$f" "$dst/"
  done
  cp "$FW/$name/config.example.h" "$dst/config.h"
  if [ -n "$extra" ]; then
    cat "$extra" >> "$dst/config.h"
  fi
  cp "$FW/$name/$name.ino" "$dst/$name.cpp"
}

# 스케치 시험 하나를 컴파일한다: build_sketch_test <시험 이름> <스케치> [d1 | esp32] [two]
#   d1  이면 -DESP8266 을 주어 스케치의 ESP8266 쪽 코드(#if defined(ESP8266))로 컴파일하고, 실행 파일 이름 끝에 _d1 을 붙인다.
#   esp32 면 -DARDUINO_ARCH_ESP32 (진짜 esp32 코어도 정의한다) — wifi_multi.h 의 ESP32 쪽 코드를 돌고, 가짜 HTTPClient 의
#        연결 한도가 진짜 ESP32 처럼 setConnectTimeout 으로만 바뀐다(기본 5초). 실행 파일 이름은 그대로.
#   two 면 2번 Wi-Fi 를 넣은 사본($OUT/two/)으로 -DTWO_NETWORK_TEST 를 주고, 실행 파일 이름 끝에 _two 를 붙인다.
build_sketch_test() {
  test_name="$1"
  sketch="$2"
  shift 2
  src="$OUT/$sketch"
  exe="$OUT/$test_name"
  flags=""
  for opt in "$@"; do
    case "$opt" in
      d1) flags="$flags -DESP8266"; exe="${exe}_d1" ;;
      esp32) flags="$flags -DARDUINO_ARCH_ESP32" ;;
      two) flags="$flags -DTWO_NETWORK_TEST"; src="$OUT/two/$sketch"; exe="${exe}_two" ;;
      *) echo "build_sketch_test: 모르는 선택 $opt" >&2; exit 1 ;;
    esac
  done
  # shellcheck disable=SC2086
  "$CXX" $CXXFLAGS $flags -I"$HERE" -I"$HERE/fake_board" -I"$src" "$HERE/$test_name.cpp" -o "$exe"
}

# ESP 스케치 셋의 wifi_multi.h 는 같은 파일이어야 한다 (Arduino 는 스케치 폴더 밖 파일을 include 하지 못해 폴더마다 사본을 둔다)
for s in esp32_door_panel esp32_rfid_box; do
  if ! cmp -s "$FW/d1_door_env_panel/wifi_multi.h" "$FW/$s/wifi_multi.h"; then
    echo "wifi_multi.h 사본이 다르다: d1_door_env_panel 과 $s — 세 폴더를 같게 맞춘다" >&2
    exit 1
  fi
done

# shellcheck disable=SC2086
"$CXX" $CXXFLAGS -I"$FW/d1_door_env_panel" "$HERE/test_pm2008m.cpp" -o "$OUT/test_pm2008m"
# shellcheck disable=SC2086
"$CXX" $CXXFLAGS -I"$FW/nano33iot_impact" "$HERE/test_nano_wifi_pick.cpp" -o "$OUT/test_nano_wifi_pick"

for s in d1_door_env_panel esp32_door_panel esp32_rfid_box nano33iot_impact; do
  copy_sketch "$s"
  copy_sketch "$s" two "$HERE/config_two_networks.h"
done
# shellcheck disable=SC2086
"$CXX" $CXXFLAGS -I"$HERE/fake_board" -I"$OUT/d1_door_env_panel" "$HERE/test_wifi_multi.cpp" -o "$OUT/test_wifi_multi"
build_sketch_test test_d1_panel_send d1_door_env_panel
build_sketch_test test_d1_panel_send d1_door_env_panel two
build_sketch_test test_esp32_door_panel_send esp32_door_panel esp32
build_sketch_test test_esp32_door_panel_send esp32_door_panel esp32 two
build_sketch_test test_rfid_box_send esp32_rfid_box esp32
build_sketch_test test_rfid_box_send esp32_rfid_box esp32 two
build_sketch_test test_rfid_box_send esp32_rfid_box d1
build_sketch_test test_rfid_box_send esp32_rfid_box d1 two
build_sketch_test test_nano_sketch nano33iot_impact
build_sketch_test test_nano_sketch nano33iot_impact two

status=0
for t in test_pm2008m test_wifi_multi test_d1_panel_send test_d1_panel_send_two \
  test_esp32_door_panel_send test_esp32_door_panel_send_two test_rfid_box_send test_rfid_box_send_two \
  test_rfid_box_send_d1 test_rfid_box_send_d1_two \
  test_nano_wifi_pick test_nano_sketch test_nano_sketch_two; do
  echo "== $t"
  "$OUT/$t" || status=1
  echo
done
exit "$status"
