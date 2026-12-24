#!/usr/bin/env python3
"""
하원 후 할 일 퀘스트 Temi · Raspberry Pi USB 웹캠 → 서버 POST /api/camera/frame (SPEC 10.7)

왜 필요한가:
    Temi 화면은 http://<노트북IP>:8000 에서 열리는데, 보안 컨텍스트(https/localhost)가 아니면 웹뷰의 getUserMedia(카메라)가 막힌다.
    그래서 Temi에 장착한 Pi + USB 웹캠이 프레임을 서버에 올리고, Temi 화면은 GET /api/camera/latest.jpg 로 미리보기를 띄운다.
    서버는 독서 퀴즈 표지 단계일 때만 2.5초 간격으로 그 프레임을 표지 인식(LLM 비전)에 넘긴다. 부모 앱 원격 화면도 같은 주소를 쓴다.

필요 패키지 (Pi):
    pip install opencv-python-headless      # (또는 sudo apt install python3-opencv). HTTP 는 표준 라이브러리(urllib)만 쓴다.
    opencv 가 없으면 --fswebcam 로 fswebcam 명령을 쓴다 (sudo apt install fswebcam).

사용:
    python3 camera_push.py                                    # env SERVER_URL·DEVICE_TOKEN (systemd 의 temi.env, SPEC 21.4)
    DEVICE_TOKEN="$(cat device_token)" python3 camera_push.py --server http://192.168.1.4:8000
    python3 camera_push.py --server http://192.168.0.10:8000 --fswebcam --interval 1.0
    python3 camera_push.py --server http://127.0.0.1:8010 --test-image cover.jpg   # 카메라 없이 사진 한 장을 계속 보냄

토큰은 명령줄(--token)보다 env DEVICE_TOKEN 으로 준다 — 명령줄은 ps·/proc/<pid>/cmdline·systemctl status 로 Pi 의 누구나 본다.

옵션:
    --device auto     USB 웹캠을 이름으로 찾는다(기본). 다시 꽂으면 /dev/videoN 번호가 바뀌어서(2026-11-24 현장: video0 → video1).
                      숫자를 주면 /dev/videoN 고정.
    --width 640       전송 해상도(가로). 표지 인식에는 640이면 충분하다.
    --interval 0.2    전송 간격(초). 서버는 3MB 이하 JPEG만 받는다.

지연 (2026-11-24 측정): 웹캠(V4L2)은 프레임을 4장까지 쌓아 두어, 0.5초마다 read() 하면 늘 약 2초 묵은 화면을 받았다.
그래서 별도 스레드가 쉬지 않고 grab() 해 가장 새 프레임만 들고 있고(LatestFrame), 보낼 때만 retrieve()·JPEG 로 바꾼다.
보낸 프레임을 잡은 시각은 X-Captured-At 헤더로 보낸다(서버가 지연을 잰다).

상태: 실물 미검증 (Pi·웹캠 없이 --test-image 경로와 py_compile 만 확인).
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from typing import Optional


SYSFS_V4L = "/sys/class/video4linux"
REOPEN_AFTER_MISSES = 10   # 연속으로 이만큼 프레임을 못 읽으면 웹캠을 다시 찾아 연다 (빠졌다 다시 꽂힘)
REOPEN_WAIT_SEC = 2.0
DEFAULT_SERVER = "http://127.0.0.1:8000"
DEFAULT_TOKEN = "change-this-token"   # 개발용 서버의 기본값 — 실제 토큰은 env DEVICE_TOKEN 으로만 받는다


def find_usb_camera(sysfs: str = SYSFS_V4L):
    """USB 웹캠의 영상 장치 번호 N(/dev/videoN). USB 에 붙은 장치 중 index 0(영상, 1 은 메타데이터)의 가장 작은 번호. 없으면 None."""
    if not os.path.isdir(sysfs):
        return None
    best = None
    for name in os.listdir(sysfs):
        m = re.fullmatch(r"video(\d+)", name)
        if not m:
            continue
        d = os.path.join(sysfs, name)
        try:
            dev = os.path.realpath(os.path.join(d, "device"))
            with open(os.path.join(d, "index")) as f:
                idx = f.read().strip()
        except OSError:
            continue
        if "/usb" not in dev or idx != "0":
            continue
        n = int(m.group(1))
        best = n if best is None or n < best else best
    return best


def parse_device(value: str):
    """'auto' → None(찾기), 숫자 → 그 번호."""
    v = str(value).strip().lower()
    if v == "auto":
        return None
    if not v.isdigit():
        raise argparse.ArgumentTypeError("--device 는 auto 또는 숫자")
    return int(v)


class LatestFrame:
    """웹캠에서 쉬지 않고 프레임을 꺼내(grab) 가장 새 것만 들고 있는다. read() 는 (BGR 프레임, 잡은 시각 time.time()) 또는
    (None, None)(새 프레임이 아직 없음 — 같은 프레임을 두 번 주지 않는다). cap 은 grab()·retrieve()·release() 가 있는 것."""

    def __init__(self, cap, idle_sleep: float = 0.05):
        self.cap = cap
        self.idle_sleep = idle_sleep
        self.lock = threading.Lock()
        self.fresh = False
        self.grabbed_at = None
        self.failures = 0
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._run, name="LatestFrame", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            with self.lock:
                ok = bool(self.cap.grab())
                if ok:
                    self.fresh = True
                    self.grabbed_at = time.time()
            if not ok:
                self.failures += 1
                self._stop.wait(self.idle_sleep)

    def read(self):
        with self.lock:
            if not self.fresh:
                return None, None
            ok, frame = self.cap.retrieve()
            self.fresh = False
            return (frame if ok else None), self.grabbed_at

    def close(self) -> None:
        self._stop.set()
        self.thread.join(timeout=1.0)
        self.cap.release()


def jpeg_from_frame(frame, width: int):
    import cv2  # 지연 임포트

    if frame is None:
        return None
    h, w = frame.shape[:2]
    if w > width:
        frame = cv2.resize(frame, (width, int(h * width / w)))
    ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
    return buf.tobytes() if ok else None


def jpeg_from_fswebcam(device: int, width: int):  # noqa: D103
    with tempfile.NamedTemporaryFile(suffix=".jpg") as f:
        cmd = ["fswebcam", "-q", "-d", f"/dev/video{device}", "-r", f"{width}x{int(width * 3 / 4)}", "--no-banner", "--jpeg", "80", f.name]
        if subprocess.run(cmd, capture_output=True).returncode != 0:
            return None
        return open(f.name, "rb").read()


def parse_args(argv: Optional[list] = None) -> argparse.Namespace:
    """서버 주소·토큰은 인자가 없으면 env SERVER_URL·DEVICE_TOKEN (systemd 의 temi.env, SPEC 21.4)."""
    env = os.environ
    ap = argparse.ArgumentParser(description="Pi USB 웹캠 → /api/camera/frame")
    ap.add_argument("--server", default=env.get("SERVER_URL") or DEFAULT_SERVER, help="서버 주소 (기본 env SERVER_URL)")
    ap.add_argument("--token", default=env.get("DEVICE_TOKEN") or DEFAULT_TOKEN,
                    help="서버 DEVICE_SHARED_TOKEN 과 같은 값 (기본 env DEVICE_TOKEN — 명령줄은 남이 볼 수 있어 env 를 권함)")
    ap.add_argument("--device", type=parse_device, default=None, help="auto(기본, USB 웹캠을 찾음) 또는 /dev/videoN 의 N")
    ap.add_argument("--width", type=int, default=640)
    ap.add_argument("--interval", type=float, default=0.2)
    ap.add_argument("--fswebcam", action="store_true", help="opencv 대신 fswebcam 명령 사용")
    ap.add_argument("--test-image", help="카메라 대신 이 JPEG 파일을 계속 보낸다")
    return ap.parse_args(argv)


def main(argv: Optional[list] = None) -> int:
    args = parse_args(argv)

    url = args.server.rstrip("/") + "/api/camera/frame"
    headers = {"Content-Type": "image/jpeg", "X-Device-Token": args.token}
    cam = {"latest": None, "dev": None}

    def device_now():
        return args.device if args.device is not None else find_usb_camera()

    def open_camera() -> bool:
        """웹캠을 (다시) 연다. 못 열면 False — 부른 쪽이 잠시 뒤 다시 시도한다."""
        if cam["latest"] is not None:
            cam["latest"].close()
            cam["latest"] = None
        dev = device_now()
        if dev is None:
            print("  USB 웹캠을 못 찾았어요 — 꽂혀 있는지 보세요", flush=True)
            return False
        if args.fswebcam:
            cam["dev"] = dev
            return True
        import cv2
        cap = cv2.VideoCapture(dev, cv2.CAP_V4L2)
        if not cap.isOpened():
            print(f"  /dev/video{dev} 를 열 수 없어요", flush=True)
            return False
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)                              # 쌓아 두는 프레임을 줄인다
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))     # USB 대역을 줄인다(디코딩은 보낼 때만)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, args.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(args.width * 3 / 4))
        cam["latest"], cam["dev"] = LatestFrame(cap), dev
        print(f"  웹캠 /dev/video{dev} 열림", flush=True)
        return True

    def grab_latest():
        """(JPEG, 잡은 시각) 또는 (None, None)."""
        if cam["latest"] is None:
            return None, None
        frame, at = cam["latest"].read()
        return jpeg_from_frame(frame, args.width), at

    if args.test_image:
        still = open(args.test_image, "rb").read()
        grab = lambda: (still, time.time())  # noqa: E731
    else:
        if not args.fswebcam:
            try:
                import cv2  # noqa: F401
            except ImportError:
                print("opencv 가 없어요. pip install opencv-python-headless 또는 --fswebcam 을 쓰세요.", file=sys.stderr)
                return 2
        if args.fswebcam:
            grab = lambda: (jpeg_from_fswebcam(cam["dev"], args.width) if cam["dev"] is not None else None, time.time())  # noqa: E731
        else:
            grab = grab_latest
        while not open_camera():          # 켜질 때 웹캠이 아직 없어도 기다린다 (부팅 직후·다시 꽂는 중)
            time.sleep(REOPEN_WAIT_SEC)

    print(f"→ {url} ({args.interval}s 간격). Ctrl+C 로 종료", flush=True)
    sent = fails = misses = 0
    try:
        while True:
            t0 = time.time()
            jpg, captured_at = grab()
            if not jpg and not args.test_image:
                misses += 1
                if misses >= REOPEN_AFTER_MISSES:
                    print(f"  프레임을 {misses}번 못 읽음 → 웹캠을 다시 찾아요", flush=True)
                    misses = 0
                    while not open_camera():
                        time.sleep(REOPEN_WAIT_SEC)
            if jpg:
                misses = 0
                try:
                    hdr = dict(headers, **({"X-Captured-At": f"{captured_at:.3f}"} if captured_at else {}))
                    req = urllib.request.Request(url, data=jpg, headers=hdr, method="POST")
                    with urllib.request.urlopen(req, timeout=3) as r:
                        sent += 1
                        if json.loads(r.read() or b"{}").get("auto_cover"):
                            print("  표지 인식 요청됨", flush=True)
                except urllib.error.HTTPError as e:
                    fails += 1
                    print(f"  서버 {e.code}: {e.read()[:120]!r}", flush=True)
                except (urllib.error.URLError, OSError) as e:
                    fails += 1
                    print(f"  전송 실패: {e}", flush=True)
                if sent and sent % 600 == 0:
                    print(f"  {sent}장 전송 (실패 {fails})", flush=True)
            time.sleep(max(0.0, args.interval - (time.time() - t0)))
    except KeyboardInterrupt:
        pass
    finally:
        if cam["latest"] is not None:
            cam["latest"].close()
    print(f"끝: {sent}장 전송, 실패 {fails}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
