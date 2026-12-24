package com.temiquest.shell;

/**
 * 부모 앱 방향 버튼을 누르고 있는 동안의 조종 상태 (SPEC 26.1, 브리지 0.7). 안드로이드·SDK 를 쓰지 않는 순수 계산이라
 * 로봇 없이 시험한다(server/tests/test_android_drive_hold.py 가 컴파일해서 돌린다).
 *
 * 자바 쪽 안전장치: 새 방향 명령이 {@link #WATCHDOG_MS} 안에 오지 않으면 {@link #expired} 가 참이 된다 —
 * 화면 JS 가 멈추거나 서버·Wi-Fi 가 끊겨도 TemiController 가 이것만 보고 스스로 멈춘다.
 * 속도는 여기서만 정한다. 화면은 방향 이름만 넘기므로 더 빠르게 만들 수 없다.
 * 시각은 모두 SystemClock.uptimeMillis() (ms). 메인 스레드가 바꾸고 DriveGuard 의 스레드가 expired 를 본다 → 상태를 만지는 메서드는 synchronized.
 */
final class DriveHold {
    /** 새 명령이 이만큼 없으면 멈춘다. 부모 앱은 약 200 ms 마다 보낸다. */
    static final long WATCHDOG_MS = 500;
    /** skidJoy 를 이 간격으로 되풀이한다 (조이스틱 명령이라 한 번으로는 이어지지 않는다). */
    static final long STEP_MS = 100;
    /** 느린 속도로 묶는다. SDK 범위는 -1~1. 실제 m/s 와 이 값에서 움직이는지는 실기기 미검증. */
    static final float MAX_SPEED = 0.4f;
    /** skidJoy 둘째 값(회전)의 부호: 왼쪽이 + 라고 보고 쓴다 — SDK 문서에 방향이 없다. 실기기에서 반대로 돌면 이 값만 -1 로. */
    static final int LEFT_SIGN = 1;

    /** refresh 결과 */
    enum Result { START, GO, STALE, BAD }

    private boolean on = false;
    private long lastAt = 0;
    private long startedAt = 0;
    private float x = 0f;
    private float y = 0f;

    /** 방향 이름 → {앞뒤, 회전}. 모르는 방향이면 null. */
    static float[] velocity(String dir) {
        if ("forward".equals(dir)) return new float[]{MAX_SPEED, 0f};
        if ("back".equals(dir)) return new float[]{-MAX_SPEED, 0f};
        if ("left".equals(dir)) return new float[]{0f, LEFT_SIGN * MAX_SPEED};
        if ("right".equals(dir)) return new float[]{0f, -LEFT_SIGN * MAX_SPEED};
        return null;
    }

    /** 방향 명령이 왔다. calledAt = 화면이 부른 시각, now = 실행하는 시각 (메인 스레드가 밀렸으면 벌어진다 → 묵은 명령은 버린다). */
    synchronized Result refresh(String dir, long calledAt, long now) {
        float[] v = velocity(dir);
        if (v == null) return Result.BAD;
        if (now - calledAt > WATCHDOG_MS) return Result.STALE;
        boolean started = !on;
        if (started) startedAt = now;
        on = true;
        lastAt = calledAt;
        x = v[0];
        y = v[1];
        return started ? Result.START : Result.GO;
    }

    /** 새 명령이 너무 오래 없었나 — 참이면 멈춰야 한다. */
    synchronized boolean expired(long now) {
        return on && now - lastAt > WATCHDOG_MS;
    }

    /** 끝. 누르고 있던 시간(ms)을 돌려준다. 이미 끝났으면 -1. */
    synchronized long end(long now) {
        if (!on) return -1;
        on = false;
        x = 0f;
        y = 0f;
        return now - startedAt;
    }

    synchronized boolean isOn() {
        return on;
    }

    synchronized float x() {
        return x;
    }

    synchronized float y() {
        return y;
    }
}
