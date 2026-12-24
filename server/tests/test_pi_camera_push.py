"""Pi 웹캠 전송 스크립트(poc/pi/camera_push.py)의 웹캠 찾기 (2026-11-24 현장: 웹캠을 다시 꽂자 /dev/video0 → video1 로 바뀌어 전송이 멈췄다).

가짜 /sys/class/video4linux 를 만들어 USB 웹캠의 영상 장치(index 0)만 고르는지 본다.
토큰은 명령줄이 아니라 환경 변수(temi.env 의 DEVICE_TOKEN)로 받는지도 본다 — 명령줄은 ps·/proc·systemctl status 로 누구나 본다(SPEC 21.4).
"""
import argparse
import importlib.util
import shutil
import subprocess
import time
from pathlib import Path

import pytest

PI_DIR = Path(__file__).resolve().parents[2] / "pi"
SCRIPT = PI_DIR / "camera_push.py"
START_SCRIPT = PI_DIR / "start_camera.sh"
UNIT_DIR = PI_DIR / "systemd"
FAKE_TOKEN = "fake-token-for-test"


@pytest.fixture(scope="module")
def cp():
    spec = importlib.util.spec_from_file_location("camera_push", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def make_node(sysfs: Path, devices: Path, n: int, bus_path: str, index: int) -> None:
    target = devices / bus_path
    target.mkdir(parents=True, exist_ok=True)
    node = sysfs / f"video{n}"
    node.mkdir(parents=True)
    (node / "device").symlink_to(target)
    (node / "index").write_text(f"{index}\n")


def test_finds_usb_capture_node_after_replug(cp, tmp_path):
    sysfs, devices = tmp_path / "v4l", tmp_path / "devices"
    for n in (10, 11, 12, 13, 14):                                  # Pi 내장 코덱·ISP (USB 아님)
        make_node(sysfs, devices, n, f"platform/soc/bcm2835-{n}", 0)
    make_node(sysfs, devices, 2, "platform/scb/pcie/usb1/1-1/1-1.2/1-1.2:1.0", 1)   # 메타데이터 노드
    make_node(sysfs, devices, 1, "platform/scb/pcie/usb1/1-1/1-1.2/1-1.2:1.0", 0)   # 영상 노드
    assert cp.find_usb_camera(str(sysfs)) == 1


def test_no_usb_camera_returns_none(cp, tmp_path):
    sysfs, devices = tmp_path / "v4l", tmp_path / "devices"
    make_node(sysfs, devices, 10, "platform/soc/bcm2835-codec", 0)
    assert cp.find_usb_camera(str(sysfs)) is None
    assert cp.find_usb_camera(str(tmp_path / "missing")) is None


def test_picks_lowest_of_two_usb_cameras(cp, tmp_path):
    sysfs, devices = tmp_path / "v4l", tmp_path / "devices"
    make_node(sysfs, devices, 4, "usb1/1-1/1-1.3/1-1.3:1.0", 0)
    make_node(sysfs, devices, 0, "usb1/1-1/1-1.2/1-1.2:1.0", 0)
    assert cp.find_usb_camera(str(sysfs)) == 0


def test_parse_device(cp):
    assert cp.parse_device("auto") is None and cp.parse_device("AUTO") is None
    assert cp.parse_device("3") == 3
    with pytest.raises(argparse.ArgumentTypeError):
        cp.parse_device("video0")


class FakeCap:
    """grab() 을 부를 때마다 프레임 번호가 오르는 가짜 웹캠."""

    def __init__(self, fail=False):
        import threading
        self.n = 0
        self.fail = fail
        self.released = False
        self.lock = threading.Lock()

    def grab(self):
        import time
        time.sleep(0.002)
        if self.fail:
            return False
        with self.lock:
            self.n += 1
        return True

    def retrieve(self):
        with self.lock:
            return True, self.n

    def release(self):
        self.released = True


def test_latest_frame_gives_newest_frame_once(cp):
    import time
    cap = FakeCap()
    lf = cp.LatestFrame(cap)
    try:
        time.sleep(0.05)
        frame1, at1 = lf.read()
        assert frame1 is not None and frame1 > 1 and at1 is not None       # 쌓인 옛 프레임이 아니라 가장 새 것
        time.sleep(0.03)
        frame2, _ = lf.read()
        assert frame2 > frame1
    finally:
        lf.close()
    assert cap.released is True and not lf.thread.is_alive()
    lf.fresh = True                                                         # 스레드가 멈춘 뒤: 새로 잡은 게 한 번 있으면 한 번만 준다
    assert lf.read()[0] is not None
    assert lf.read() == (None, None)


def test_latest_frame_counts_failures_without_spinning(cp):
    import time
    cap = FakeCap(fail=True)
    lf = cp.LatestFrame(cap, idle_sleep=0.01)
    try:
        time.sleep(0.06)
        assert lf.read() == (None, None)
        assert 1 <= lf.failures <= 20
    finally:
        lf.close()


# ---- 서버 주소·토큰: 명령줄 대신 환경 변수 (SPEC 21.4) ----

def test_server_and_token_come_from_env_when_not_given(cp, monkeypatch):
    # Arrange
    monkeypatch.setenv("SERVER_URL", "http://10.0.0.9:8000")
    monkeypatch.setenv("DEVICE_TOKEN", FAKE_TOKEN)

    # Act
    args = cp.parse_args([])

    # Assert
    assert args.server == "http://10.0.0.9:8000"
    assert args.token == FAKE_TOKEN


def test_command_line_server_and_token_win_over_env(cp, monkeypatch):
    # Arrange
    monkeypatch.setenv("SERVER_URL", "http://10.0.0.9:8000")
    monkeypatch.setenv("DEVICE_TOKEN", FAKE_TOKEN)

    # Act
    args = cp.parse_args(["--server", "http://127.0.0.1:8011", "--token", "other"])

    # Assert
    assert args.server == "http://127.0.0.1:8011"
    assert args.token == "other"


@pytest.mark.parametrize("value", [None, ""])
def test_missing_or_empty_env_falls_back_to_local_dev_server_and_token(cp, monkeypatch, value):
    # Arrange
    for name in ("SERVER_URL", "DEVICE_TOKEN"):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)

    # Act
    args = cp.parse_args([])

    # Assert
    assert args.server == "http://127.0.0.1:8000"
    assert args.token == "change-this-token"


def exec_start_line(unit_text: str) -> str:
    lines = [line for line in unit_text.splitlines() if line.startswith("ExecStart=")]
    assert len(lines) == 1
    return lines[0]


@pytest.mark.parametrize("unit", ["temi-camera.service", "temi-hand.service", "temi-ups.service"])
def test_units_read_token_from_env_file_never_from_command_line(unit):
    # Arrange
    text = (UNIT_DIR / unit).read_text()

    # Act
    exec_start = exec_start_line(text)

    # Assert
    assert "--token" not in exec_start and "DEVICE_TOKEN" not in exec_start
    assert "EnvironmentFile=/home/team3/temi-quest/temi.env" in text.splitlines()


def write_executable(path: Path, body: str) -> None:
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


def wait_for_file(path: Path, timeout: float = 5.0) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if path.exists() and path.read_text().endswith("END\n"):
            return path.read_text()
        time.sleep(0.05)
    raise AssertionError(f"{path.name} 가 {timeout}초 안에 안 생김")


@pytest.mark.skipif(shutil.which("nohup") is None, reason="nohup 없음")
def test_start_camera_without_service_passes_token_through_env_not_argv(tmp_path):
    # Arrange: 서비스가 없는 Pi 흉내 — systemctl·pkill 은 가짜, venv/bin/python 은 받은 인자와 env 를 적는 가짜
    shutil.copy(START_SCRIPT, tmp_path / "start_camera.sh")
    (tmp_path / "server_url").write_text("http://127.0.0.1:8011\n")
    (tmp_path / "device_token").write_text(FAKE_TOKEN + "\n")
    bin_dir, venv_bin = tmp_path / "bin", tmp_path / "venv" / "bin"
    bin_dir.mkdir()
    venv_bin.mkdir(parents=True)
    write_executable(bin_dir / "systemctl", "exit 1\n")
    write_executable(bin_dir / "pkill", "exit 1\n")
    write_executable(venv_bin / "python",
                     'out="$(pwd)/seen.txt"\n'
                     'for a in "$@"; do printf "ARG %s\\n" "$a" >> "$out"; done\n'
                     'printf "ENV %s\\nEND\\n" "$DEVICE_TOKEN" >> "$out"\n')
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path)}

    # Act
    done = subprocess.run(["/bin/sh", str(tmp_path / "start_camera.sh")], env=env, capture_output=True, text=True, timeout=10)
    seen = wait_for_file(tmp_path / "seen.txt")

    # Assert
    assert done.returncode == 0, done.stderr
    assert f"ENV {FAKE_TOKEN}" in seen
    args = [line[4:] for line in seen.splitlines() if line.startswith("ARG ")]
    assert FAKE_TOKEN not in args and "--token" not in args
    assert args[-2:] == ["--server", "http://127.0.0.1:8011"]
    assert FAKE_TOKEN not in done.stdout + done.stderr
