// nano33iot_impact 설정 예시.
// 이 파일을 같은 폴더에 config.h 로 복사한 뒤 값을 채운다. config.h 는 Wi-Fi 비밀번호가 들어가므로 git 에 올리지 않는다.
#pragma once

// ---- Wi-Fi (Nano 33 IoT 는 2.4GHz 만) ----
#define WIFI_SSID      "your-ssid"
#define WIFI_PASSWORD  "your-password"

// ---- 서버 (poc/server). 팀 공유기 안 노트북 주소 (2026-11-24 고정 할당 192.168.1.4) ----
#define SERVER_HOST    "192.168.1.4"
#define SERVER_PORT    8000

// ---- 두 번째 Wi-Fi (선택, 2026-12-01) — 팀 공유기와 아이패드 핫스팟을 번갈아 쓸 때 ----
// 부팅 때 주변 Wi-Fi 를 한 번 훑어 1번(위 WIFI_SSID)이 보이면 1번, 1번이 없고 2번이 보이면 2번에 붙고,
// 붙은 망과 짝인 서버(1번 SERVER_HOST · 2번 SERVER2_HOST, 포트는 둘 다 SERVER_PORT)로 보낸다.
// 한 망에서 연결이 2번 연속 실패하면 다른 망으로 바꾼다. 안 쓰면 아래 줄을 주석인 채로 둔다(예전처럼 1번만).
// - 이름은 바이트 그대로 비교한다. 아이패드 이름 「○○’s iPad」의 ’ 는 곧은 ' 가 아니라 굽은 따옴표(UTF-8 E2 80 99)다.
//   부팅 때 시리얼 모니터에 찍히는 "보이는 Wi-Fi" 목록의 "..." 를 따옴표째 그대로 복사해 넣으면 된다.
//   \xHH 바로 뒤에 0-9·a-f·A-F 글자가 오면 C 가 한 글자로 읽으므로 그 자리에서 " " 로 끊는다(목록도 그렇게 찍힌다).
// - 아이패드 핫스팟은 설정 → 개인용 핫스팟 → 「호환성 최대화」를 켜야 2.4GHz 로 보인다(Nano 33 IoT 는 2.4GHz 만).
// - SERVER2_HOST: 노트북을 핫스팟에 붙이고 `ipconfig getifaddr en0` 로 확인한 주소(예: 172.20.10.5). 비우면 SERVER_HOST 를 쓴다.
// #define WIFI2_SSID      "Name" "\xE2\x80\x99" "s iPad"
// #define WIFI2_PASSWORD  "hotspot-password"
// #define SERVER2_HOST    "172.20.10.5"
// #define WIFI_CONNECT_TIMEOUT_MS 10000   // 두 망일 때 WiFi.begin 한 번을 기다리는 최대 시간 (기본 10초. 안 보이는 망은 라이브러리 기본 50초를 다 기다리므로)
// ---- 서버에 못 닿으면 다른 망으로 (두 망일 때만, 2026-12-08) — 보통은 아래 기본값 그대로 두면 된다 ----
// Wi-Fi 는 붙었는데 그 망에 서버(노트북)가 없는 날(인터넷 없는 팀 공유기가 보여 1번에 붙었는데 노트북은 핫스팟에 있음):
// 서버 요청이 연결 단계에서 실패(TCP 연결 못 함·답 없이 시간 초과)한 횟수를 센다. HTTP 4xx·5xx 처럼 답이 오면 서버가 있는 것이라 세지 않는다.
// 충격이 없어도 알아채도록 망에 붙은 직후와, 서버 요청이 PROBE_INTERVAL_MS 동안 없을 때 GET /api/health 로 확인한다(토큰 없음).
// 1번이 팀 공유기인 핫스팟 날이면 가만히 있는 보드는 약 2분, 못 보낸 충격이 있으면 약 1분 뒤 2번으로 옮겨 간다.
// 바꾸려면 연속 실패가 처음 못 닿은 때부터 NET_MIN_DWELL_MS 넘게 이어져야 하므로, 서버를 잠깐 다시 켜는 동안 친 충격으로는 안 바꾼다.
// #define SERVER_FAIL_SWITCH 3        // 지금 망의 서버에 연속 이만큼 못 닿으면 다른 망으로 (1~255, 벗어나면 컴파일 오류)
// #define NET_MIN_DWELL_MS   60000    // 서버에 이만큼(ms) 계속 못 닿았고 한 망에도 이만큼 있은 뒤에만 바꾼다
//                                     (노트북 서버를 몇 초 다시 켤 때 망을 떠나지 않게 · 두 망 모두 서버가 없을 때 왔다 갔다 막기)
// #define PROBE_INTERVAL_MS  60000    // 서버에 이만큼(ms) 아무 요청도 안 했으면 확인 요청 (망에 붙은 직후에도 한 번)
// #define PROBE_TIMEOUT_MS   1500     // 확인 한 번의 연결·답을 기다리는 시간(ms) — 서버가 없으면 그동안 충격을 못 잰다 (1~65535)
// poc/.env 의 DEVICE_SHARED_TOKEN 과 같은 값
#define DEVICE_TOKEN   "change-this-token"

// ---- 충격 판정 (pi/impact_sensor.py 와 같은 뜻) ----
// |a| - 1g 가 이 값을 넘으면 충격. 서버는 보낸 g(|a| 최댓값)로 큰 충격(2.5g 이상)·10분 횟수를 판정한다.
#define IMPACT_THRESHOLD_G   1.2f
#define IMPACT_PEAK_MS       40      // 넘은 뒤 이 시간 동안의 최댓값을 보낸다 (충격 한 번의 꼭대기)
#define IMPACT_COOLDOWN_MS   1500    // 한 번 보낸 뒤 이 시간은 무시 (한 번 친 것이 여러 번으로 세지지 않게)

// ---- 통신 ----
#define HTTP_TIMEOUT_MS      2000    // 답을 기다리는 시간 (두 망일 때는 TCP 연결 시간 제한으로도 쓴다 — 65535 를 넘으면 거기서 자름)
#define RETRY_INTERVAL_MS    3000    // 보내지 못한 충격(최근 1건)을 다시 보내는 간격
#define WIFI_RETRY_MS        15000   // 끊겼을 때 다시 붙는 간격

// ---- 시리얼 모니터 (115200) 에 1초마다 최대 흔들림을 찍는다. 임계값을 맞출 때 1, 평소 0 ----
#define DEBUG_PEAKS          1
