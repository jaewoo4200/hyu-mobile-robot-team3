package com.temiquest.shell;

import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.ScheduledThreadPoolExecutor;
import java.util.concurrent.TimeUnit;

/**
 * 부모 방향 조작의 두 번째 안전장치 (SPEC 26.5). 첫 번째(TemiController.driveStep)는 메인 스레드에서 돈다 — SDK 호출은 답을 기다리는
 * binder 호출이라, Temi 런처가 늦게 답하면 메인 스레드가 막혀 500 ms 확인도 손을 뗐다는 driveStop 도 실행되지 못한다.
 * 이 클래스는 제 스레드에서 {@link DriveHold#expired} 만 보고 멈춤을 부른다. 안드로이드를 쓰지 않아 로봇 없이 시험한다
 * (server/tests/test_android_drive_hold.py).
 *
 * 끝내기·화면 알림(drive_state)은 하지 않는다 — 메인 스레드가 풀리면 driveStep 이 한다. 그때까지 STEP_MS 마다 다시 멈추라고 한다:
 * 막혀 있던 skidJoy 가 멈춤보다 늦게 처리될 수 있다. 멈춤을 부르는 동안 DriveHold 를 잠가 두므로, 메인 스레드가 조종을 끝내고 보낸
 * 다음 이동(goTo)을 늦은 멈춤이 끊지 않는다.
 */
final class DriveGuard {
    interface Stopper {
        void stop();
    }

    interface Clock {
        long now();
    }

    private final DriveHold hold;
    private final Clock clock;
    private final Stopper stopper;
    private final ScheduledThreadPoolExecutor exec;
    private ScheduledFuture<?> task = null;

    DriveGuard(DriveHold hold, Clock clock, Stopper stopper) {
        this.hold = hold;
        this.clock = clock;
        this.stopper = stopper;
        this.exec = new ScheduledThreadPoolExecutor(1, r -> {
            Thread t = new Thread(r, "drive-guard");
            t.setDaemon(true);
            return t;
        });
        this.exec.setRemoveOnCancelPolicy(true);
    }

    /** 조종이 시작됐다. */
    synchronized void start() {
        stop();
        if (exec.isShutdown()) return;
        task = exec.scheduleWithFixedDelay(this::check, DriveHold.STEP_MS, DriveHold.STEP_MS, TimeUnit.MILLISECONDS);
    }

    /** 조종이 끝났다. */
    synchronized void stop() {
        if (task != null) task.cancel(false);
        task = null;
    }

    /** 앱이 끝난다(onDestroy). */
    synchronized void shutdown() {
        stop();
        exec.shutdownNow();
    }

    private void check() {
        synchronized (hold) {
            if (!hold.expired(clock.now())) return;
            try {
                stopper.stop();
            } catch (RuntimeException ignored) {
                // 여기서 던지면 되풀이가 끊긴다 — 다음 번에 다시 멈추라고 한다 (기록은 stopper 가 남긴다)
            }
        }
    }
}
