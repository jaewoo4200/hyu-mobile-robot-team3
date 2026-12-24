"""Android 앱의 방향 조작 안전장치 (SPEC 26.1, 브리지 0.7) — 로봇·에뮬레이터 없이.

- DriveHold.java(순수 계산)를 JDK 로 컴파일해 실제로 돌린다: 500 ms 안전장치, 묵은 명령 버림, 느린 속도 한도, 모르는 방향.
  JDK(Android Studio 번들)가 없으면 건너뛴다.
- DriveGuard.java(메인 스레드와 따로 도는 안전장치, SPEC 26.5)도 실제 스레드로 돌린다: 메인 스레드가 막혀 있어도 멈춤을 부르는지.
- TemiController·MainActivity·TemiBridge 는 글자로 확인한다: 안전장치가 JS 와 상관없이 도는 자리, 화면이 가려지거나 페이지가 바뀔 때 멈춤,
  다른 이동이 이어받음. 실제 로봇이 멈추는지는 실기기 미검증.
"""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "android" / "TemiQuestShell" / "app" / "src" / "main" / "java" / "com" / "temiquest" / "shell"
JBR = Path("/Applications/Android Studio.app/Contents/jbr/Contents/Home/bin")

MAIN = """
package com.temiquest.shell;
public final class DriveHoldMain {
    static void check(boolean ok, String what) { if (!ok) throw new AssertionError(what); }
    public static void main(String[] a) throws Exception {
        DriveHold d = new DriveHold();
        check(!d.isOn() && !d.expired(99999) && d.end(5) == -1, "idle");
        check(d.refresh("forward", 1000, 1000) == DriveHold.Result.START, "start");
        check(d.x() > 0 && d.y() == 0, "forward velocity");
        check(d.refresh("left", 1200, 1210) == DriveHold.Result.GO && d.x() == 0 && d.y() != 0, "go left");
        check(!d.expired(1200 + DriveHold.WATCHDOG_MS), "still fresh at the limit");
        check(d.expired(1201 + DriveHold.WATCHDOG_MS), "watchdog");
        check(d.end(1800) == 800 && !d.isOn() && d.x() == 0 && d.y() == 0, "end returns held time");
        check(!d.expired(999999), "nothing to expire after end");
        check(d.refresh("forward", 2000, 2001 + DriveHold.WATCHDOG_MS) == DriveHold.Result.STALE && !d.isOn(), "stale command never starts");
        check(d.refresh("up", 3000, 3000) == DriveHold.Result.BAD && !d.isOn(), "bad direction");
        d.refresh("back", 4000, 4000);
        check(d.refresh("forward", 4000, 4001 + DriveHold.WATCHDOG_MS) == DriveHold.Result.STALE && d.x() < 0
              && d.expired(4001 + DriveHold.WATCHDOG_MS), "stale command does not refresh the watchdog");
        for (String dir : new String[]{"forward", "back", "left", "right"}) {
            float[] v = DriveHold.velocity(dir);
            check(Math.abs(v[0]) <= 0.4f && Math.abs(v[1]) <= 0.4f && (v[0] == 0f) != (v[1] == 0f), "speed cap " + dir);
        }
        check(DriveHold.velocity("left")[1] == -DriveHold.velocity("right")[1], "left/right opposite");
        check(DriveHold.WATCHDOG_MS == 500 && DriveHold.velocity(null) == null, "constants");
        guard();
        System.out.println("OK");
    }
    static long now() { return System.nanoTime() / 1000000; }
    static void until(java.util.concurrent.atomic.AtomicInteger n, int want, String what) throws InterruptedException {
        long end = now() + 5000;
        while (n.get() < want) { check(now() < end, what); Thread.sleep(5); }
    }
    static void guard() throws InterruptedException {
        final DriveHold d = new DriveHold();
        final java.util.concurrent.atomic.AtomicInteger stops = new java.util.concurrent.atomic.AtomicInteger();
        final long[] firstAt = {0};
        DriveGuard g = new DriveGuard(d, DriveHoldMain::now, () -> {
            check(Thread.holdsLock(d), "the hold is locked while stopping, so end() and the next goTo wait for it");
            if (stops.incrementAndGet() == 1) { firstAt[0] = now(); throw new IllegalStateException("a failing stop must not end the guard"); }
        });
        long t0 = now();
        d.refresh("forward", t0, t0);
        g.start();
        until(stops, 2, "stops by itself, and again, while this (main) thread does nothing");
        check(firstAt[0] - t0 > DriveHold.WATCHDOG_MS, "not before the watchdog time");
        check(d.isOn(), "ending the hold is left to the main thread");
        d.end(now());
        g.stop();
        int n = stops.get();
        long t1 = now();
        d.refresh("left", t1, t1);          // 다음 누르기: 새 명령이 오는 동안은 멈추지 않는다
        g.start();
        for (int i = 0; i < 8; i++) { Thread.sleep(100); d.refresh("left", now(), now()); }
        check(stops.get() == n, "quiet while commands are fresh");
        until(stops, n + 1, "guards the second press too");
        d.end(now());
        g.shutdown();
        g.start();                          // 앱이 끝난 뒤에는 아무 일도 하지 않는다 (예외도 없다)
    }
}
"""


def _tool(name):
    bundled = JBR / name
    return str(bundled) if bundled.exists() else shutil.which(name)


def test_drive_hold_watchdog_runs(tmp_path):
    javac, java = _tool("javac"), _tool("java")
    if not javac or not java:
        pytest.skip("JDK 가 없어 건너뜀")
    main = tmp_path / "DriveHoldMain.java"
    main.write_text(MAIN, encoding="utf-8")
    built = subprocess.run([javac, "-encoding", "UTF-8", "-d", str(tmp_path), str(SRC / "DriveHold.java"), str(SRC / "DriveGuard.java"), str(main)], capture_output=True, text=True, timeout=120)
    if built.returncode and "Unable to locate a Java Runtime" in built.stderr:
        pytest.skip("JDK 가 없어 건너뜀")
    assert built.returncode == 0, built.stderr
    ran = subprocess.run([java, "-cp", str(tmp_path), "com.temiquest.shell.DriveHoldMain"], capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0 and ran.stdout.strip() == "OK", ran.stderr


def _method(src: str, signature: str) -> str:
    start = src.index(signature)
    depth, i = 0, src.index("{", start)
    for j in range(i, len(src)):
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if depth == 0:
            return src[i:j + 1]
    raise AssertionError(signature)


@pytest.fixture(scope="module")
def controller():
    return (SRC / "TemiController.java").read_text(encoding="utf-8")


def test_watchdog_is_checked_before_every_skidjoy(controller):
    step = _method(controller, "private final Runnable driveStep")
    assert step.index("drive.expired(") < step.index("robot.skidJoy(drive.x(), drive.y(), DRIVE_SMART)") < step.index("main.postDelayed(this, DriveHold.STEP_MS)")
    assert 'finishDrive("watchdog", true)' in step and 'finishDrive("error", true)' in step


def test_every_other_move_and_leaving_the_app_ends_the_drive(controller):
    assert 'finishDrive("move", false)' in _method(controller, "private int beginMovement()")
    for name in ("goTo(final String", "stopMovement()", "backoff()", "goToMark()", "beWithMe()", "look()", "lookAt(final int", "turnBy(final int"):
        assert "beginMovement()" in _method(controller, f"public void {name}"), name
    assert _method(controller, "public void stop()").index('finishDrive("stopped", true)') < _method(controller, "public void stop()").index("removeCallbacksAndMessages(null)")
    assert 'finishDrive("paused", true)' in _method(controller, "public void setResumed(boolean on)")
    finish = _method(controller, "private boolean finishDrive(")
    assert "main.removeCallbacks(driveStep)" in finish and "robot.stopMovement()" in finish


def test_activity_stops_the_drive_on_pause_page_change_and_destroy():
    act = (SRC / "MainActivity.java").read_text(encoding="utf-8")
    assert "temi.setResumed(false)" in _method(act, "protected void onPause()") and "temi.setResumed(true)" in _method(act, "protected void onResume()")
    assert 'temi.haltDrive("page")' in _method(act, "public void onPageStarted(") and 'temi.haltDrive("page")' in _method(act, "protected void onDestroy()")


def test_bridge_exposes_drive_without_a_speed():
    bridge = (SRC / "TemiBridge.java").read_text(encoding="utf-8")
    assert re.search(r"@JavascriptInterface\s+public void drive\(String dir\)", bridge)
    assert re.search(r"@JavascriptInterface\s+public void driveStop\(\)", bridge)


def test_listening_is_held_back_while_driving(controller):
    listen = _method(controller, "public void startListening()")
    assert listen.index("drive.isOn()") < listen.index("robot.wakeup()")


def test_second_watchdog_runs_off_the_main_thread_for_every_drive(controller):
    drive_cmd, finish = _method(controller, "public void drive(final String dir)"), _method(controller, "private boolean finishDrive(")
    assert drive_cmd.index("driveGuard.start()") < drive_cmd.index("driveStep.run()")          # 첫 skidJoy 가 막혀도 이미 켜져 있다
    assert finish.index("drive.end(") < finish.index("driveGuard.stop()") < finish.index("robot.stopMovement()")
    stop = _method(controller, "private void guardStop()")
    assert "robot.stopMovement()" in stop and "post(" not in stop                               # 메인 스레드로 넘기면 같이 막힌다
    act = (SRC / "MainActivity.java").read_text(encoding="utf-8")
    assert "temi.releaseDrive()" in _method(act, "protected void onDestroy()")


def test_outgoing_event_during_the_blocking_call_is_adopted(controller):
    """startTelepresence 가 막혀 있는 동안 온 OUTGOING 이벤트도 받는다 — 그 뒤 빈 세션으로 돌아와도 상태 리스너가 붙어 있다 (SPEC 26.5)."""
    call = _method(controller, "public JSONObject startCall(")
    assert call.index("sessionLateUntil = DIALING") < call.index("robot.startTelepresence(")
    assert "if (sessionLateUntil == DIALING) sessionLateUntil = SystemClock.uptimeMillis() + SESSION_LATE_MS" in call      # 이미 이어받았으면 다시 열지 않는다
    assert re.search(r"catch \(Exception e\) \{\s+sessionLateUntil = 0;", call) and "if (!watched) watchSession(session);" in call
    adopt = _method(controller, "private void adoptLateSession(")
    assert adopt.index("synchronized (callListeners)") < adopt.index("sessionLateUntil = 0") < adopt.index("watchSession(session)")


def test_empty_session_is_not_reported_as_a_placed_call(controller):
    call = _method(controller, "public JSONObject startCall(")
    assert 'callResult(false, null, name, "no_session")' in call and "sessionLateUntil" in call
    adopt = _method(controller, "private void adoptLateSession(")
    assert "SystemClock.uptimeMillis() > sessionLateUntil" in adopt and "watchSession(session)" in adopt
