#!/bin/sh
# 하원 퀘스트 Temi: USB 웹캠 → 노트북 서버 (SPEC 10.7). 서버 주소는 server_url 파일(노트북 IP가 바뀌면 이 파일만 고친다).
# 부팅 자동 시작 서비스(temi-camera, SPEC 21.4)가 깔려 있으면 그 서비스를 다시 시작한다 — 두 개가 같이 뜨지 않게.
# (server_url·device_token 을 고쳤다면 먼저 sudo bash install_services.sh camera 로 temi.env 를 다시 만든다.)
cd "$(dirname "$0")"
if command -v systemctl >/dev/null 2>&1 && \
   { systemctl is-enabled --quiet temi-camera.service 2>/dev/null || systemctl is-active --quiet temi-camera.service 2>/dev/null; }; then
    if sudo systemctl restart temi-camera.service; then
        echo "temi-camera 서비스 다시 시작 (로그: journalctl -u temi-camera -f)"
        exit 0
    fi
    echo "temi-camera 다시 시작 실패 — journalctl -u temi-camera -n 30 을 보세요" >&2
    exit 1
fi
pkill -f "$(pwd)/camera_push.py" 2>/dev/null
sleep 0.5
SERVER="$(cat server_url)"
# 토큰은 env 로 넘긴다 — 명령줄은 ps·/proc/<pid>/cmdline 으로 누구나 보지만 /proc/<pid>/environ 은 주인만 본다.
DEVICE_TOKEN="$(cat device_token)" nohup venv/bin/python -u "$(pwd)/camera_push.py" --server "$SERVER" >> camera.log 2>&1 &
echo "camera_push 시작: $SERVER (pid $!)"
