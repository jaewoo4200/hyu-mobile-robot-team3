// esp32_door_panel(문 패널 예비안) 스케치의 문 전송 규칙과 두 Wi-Fi 규칙을 가짜 보드(tests/fake_board)에서 시험한다. 실행: firmware/tests/run_tests.sh
// run_tests.sh 가 스케치를 임시 폴더에 .cpp 로 복사하고 config.example.h 를 config.h 로 둔다 — 저장소의 config.h(비밀값)는 읽지 않는다.
#include "esp32_door_panel.cpp"

#include "door_cases.h"
#include "sketch_test.h"
#include "wifi_cases.h"

int main() {
  const TestCase tests[] = {
      DOOR_CASES,
      WIFI_CASES,
  };
  return runAll(tests, sizeof(tests) / sizeof(tests[0]));
}
