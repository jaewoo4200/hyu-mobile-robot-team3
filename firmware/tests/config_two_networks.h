// 시험용 2번 Wi-Fi (가짜 값 — 진짜 핫스팟 비밀번호가 아니다). run_tests.sh 가 스케치 사본의 config.h(= config.example.h) 끝에 붙인다.
// 이름에 아이패드 핫스팟처럼 굽은 따옴표 ’(UTF-8 E2 80 99)를 넣어 바이트 그대로 비교하는지 본다 (wifi_cases.h · test_nano_sketch.cpp).
// ESP 스케치 셋은 SERVER2_URL, nano33iot_impact 는 SERVER2_HOST(포트는 SERVER_PORT)를 쓴다 — 안 쓰는 쪽 줄은 무시된다.
#define WIFI2_SSID     "Name" "\xE2\x80\x99" "s iPad"
#define WIFI2_PASSWORD "test-hotspot-password"
#define SERVER2_URL    "http://172.20.10.5:8000"
#define SERVER2_HOST   "172.20.10.5"
