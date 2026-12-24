package com.temiquest.shell;

import android.content.pm.ActivityInfo;
import android.content.pm.PackageManager;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;

import androidx.appcompat.app.AppCompatActivity;

import com.robotemi.sdk.BatteryData;
import com.robotemi.sdk.Robot;
import com.robotemi.sdk.TtsRequest;
import com.robotemi.sdk.UserInfo;
import com.robotemi.sdk.listeners.OnBatteryStatusChangedListener;
import com.robotemi.sdk.listeners.OnBeWithMeStatusChangedListener;
import com.robotemi.sdk.listeners.OnConstraintBeWithStatusChangedListener;
import com.robotemi.sdk.listeners.OnConversationStatusChangedListener;
import com.robotemi.sdk.listeners.OnDetectionDataChangedListener;
import com.robotemi.sdk.listeners.OnDetectionStateChangedListener;
import com.robotemi.sdk.listeners.OnGoToLocationStatusChangedListener;
import com.robotemi.sdk.listeners.OnMovementStatusChangedListener;
import com.robotemi.sdk.listeners.OnRobotReadyListener;
import com.robotemi.sdk.listeners.OnTelepresenceEventChangedListener;
import com.robotemi.sdk.listeners.OnTelepresenceStatusChangedListener;
import com.robotemi.sdk.model.CallEventModel;
import com.robotemi.sdk.navigation.listener.OnCurrentPositionChangedListener;
import com.robotemi.sdk.navigation.model.Position;
import com.robotemi.sdk.permission.OnRequestPermissionResultListener;
import com.robotemi.sdk.permission.Permission;
import com.robotemi.sdk.telepresence.CallState;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Collections;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CopyOnWriteArraySet;

/**
 * Temi SDK 0.10.80 래퍼. 로봇 명령 실행 + 콜백을 JSON 이벤트로 바꿔 {@link EventSink}에 넘긴다.
 *
 * 수업 프로젝트 5th_week 의 RoboTemi.java / RoboTemiListeners.java 에서 실제로 쓰인 메서드·리스너만 사용했고,
 * AAR(classes.jar) 시그니처로 존재를 확인했다. 실기기(Temi V2)에서의 동작은 미검증이다.
 *
 * 이벤트 형식(SPEC 6절 브리지 → 화면):
 *   {type:'arrived', location}            이동 완료 (location = SPEC 위치 키)
 *   {type:'failed',  location, reason}    이동 중단
 *   {type:'tts_done'}                     발화 완료
 *   {type:'asr', text}                    음성 인식 결과
 *   {type:'person', present}              사람 감지 변화
 *   {type:'person', present:false, reason:'no_permission'|'detection_off', detection:false}
 *                                         사람 감지를 켜지 못함 → 화면은 sim person_detected / 현관문 센서로 대체
 *   {type:'ready', ready}                 로봇 준비 상태
 *   {type:'mark', ok, reason?, pending?, late?}  markHere 결과 (SPEC 12.3 "아까 그 자리")
 *   {type:'follow_state', status, reason?}  beWithMe 상태 (SPEC 12.5, 로그용)
 *   {type:'call_state', session, state}   우리가 건 영상통화 상태 STARTED(상대가 받음)|DECLINED|ENDED (SPEC 15.6)
 *   {type:'call_event', session, dir, state}  텔레프레즌스 이벤트 dir incoming|outgoing, state started|ended (SPEC 15.4·15.6)
 *   {type:'wake', direction, yaw}         "헤이 테미"가 들린 방향(도)과 그때 몸 방향 (SPEC 16.4, 우리가 wakeup() 한 직후 1.5초는 버림)
 *   {type:'look_state', status, deg?, turned?, early_abort?}
 *                                         lookAt 진행: turning → watching | skipped_turn (SPEC 16.4, 화면이 회전 중 듣기를 미루는 데 쓴다).
 *                                         watching 에는 진단 값이 붙는다: turned(회전을 시작한 뒤 실제로 돈 각도, 위치를 알 때만)·
 *                                         early_abort(앞선 회전이 없는데 turnBy 직후에 abort 가 왔다 — 이 회전이 끊겼을 수 있다)
 *   {type:'arrived', location:'here', by:'position'}  저장 위치 0.30 m 안에 1.5초 머묾 — 상태 콜백 없이 위치로 본 도착 (SPEC 16.5)
 *   {type:'drive_state', on, reason?, ms?, status?}  부모 방향 조작 (SPEC 26.1, 0.7): 시작 on:true · 끝 on:false
 *                                         reason released|watchdog|move|paused|page|stopped|background|not_ready|error · status 'obstacle' 는 SDK 가 장애물을 알림
 *   {type:'battery', level, charging}    Temi 배터리 % (0~100)·충전 중 (SPEC 23.3, 0.6). 리스너를 붙일 때(start)·로봇 준비 때 한 번 +
 *                                         OnBatteryStatusChangedListener 마다. 직전에 보낸 값과 같으면 보내지 않는다. getBatteryData 가 null·예외면 로그만
 *
 * SPEC 15 실제 영상통화: getContactsJson()·startCall(contact,label) + 텔레프레즌스 리스너.
 * 통화 화면(Temi 런처)이 앱을 덮으면 Activity 가 onStop → {@link #stop()} 이 다른 리스너를 떼므로, 텔레프레즌스 리스너는
 * stop() 과 따로 둔다: OnTelepresenceStatusChangedListener(sessionId) 는 걸 때마다 붙이고 DECLINED/ENDED 뒤 떼며,
 * OnTelepresenceEventChangedListener 는 {@link #attachCallListeners()}(onCreate)~{@link #detachCallListeners()}(onDestroy) 동안 유지한다.
 * 통화 이벤트는 stop() 의 removeCallbacksAndMessages 에 지워지지 않게 별도 Handler({@link #callMain})로 보낸다.
 *
 * 앱이 가려진 동안(onStop~onStart, 통화 화면이 덮음): 위치·TTS·ASR 리스너가 떼어져 있어 결과를 받을 수 없다.
 *  - 이동 명령은 실행하지 않고 바로 돌려준다: goTo·goToMark → {type:'failed', location, reason:'background'},
 *    beWithMe → {type:'follow_state', status:'failed', reason:'background'}, backoff·look·turnBy·tiltAngle → 로그만.
 *    웹은 이 'background' 실패를 서버에 보내지 않고 보관했다가 앱이 다시 보이면 다시 보낸다(app.js deferMove).
 *  - speak → tts_done {skipped, reason:'background'}, startListening → listen_state off {reason:'background'}.
 *  - 브리지 명령은 {@link #cmd}, 화면 이벤트는 {@link #events} Handler 로 올린다: stop() 의 main.removeCallbacksAndMessages(null)
 *    (backoff 반복·look 정지·듣기 시간 초과 같은 지연 작업 취소)가 아직 실행 전인 명령과 아직 전달 전인 이벤트(tts_done·arrived 등)까지
 *    지워 화면이 결과를 영영 못 받는 일이 없게 한다. 같은 메인 Looper 라 순서는 그대로다.
 *
 * SPEC 12.3/12.5 말로 시키기: markHere/goToMark(위치 키 'here')·beWithMe·look·turnBy.
 * goToPosition 은 0.10.80 에서 ISdkService.goToPosition 만 부르고 상태 콜백은 런처가 보낸다 — 이동 상태가
 * OnGoToLocationStatusChangedListener 로 오는지, 그때 location 글자가 무엇인지는 실기기 미검증이다.
 * 그래서 here 이동은 movingToName 을 비워(null) 두어 stale 판정에 걸리지 않게 하고, 목적지를 바꾸거나 멈춘 직후
 * 예전 이동의 늦은 complete/abort 는 {@link #isAbandonedEcho} 로 거른다.
 *
 * SPEC 16.4 날 봐(실험, 실기기 미검증): Robot.WakeupWordListener 로 "헤이 테미"가 들린 방향을 받아 화면에 넘기고,
 * lookAt(deg) 는 그쪽으로 turnBy 한 뒤(OnMovementStatusChangedListener 의 turnBy complete/abort 또는 4초) constraintBeWith 로 바라본다.
 * SPEC 16.5 갔다가 다시 와: here 이동은 완료 콜백이 오지 않을 수 있어 위치(저장 위치 0.30 m 안에 1.5초)로도 도착을 판정한다.
 */
public final class TemiController implements
        OnRobotReadyListener,
        OnGoToLocationStatusChangedListener,
        Robot.TtsListener,
        Robot.AsrListener,
        OnDetectionStateChangedListener,
        OnDetectionDataChangedListener,
        OnConversationStatusChangedListener,
        OnRequestPermissionResultListener,
        OnCurrentPositionChangedListener,
        OnBeWithMeStatusChangedListener,
        OnConstraintBeWithStatusChangedListener,
        Robot.WakeupWordListener,
        OnMovementStatusChangedListener,
        OnBatteryStatusChangedListener {

    private static final String TAG = "TemiController";
    /** Temi 런처 권한 요청 코드 (Settings 권한 → 사람 감지 모드). */
    private static final int REQ_DETECTION_PERMISSION = 2001;
    /** setDetectionModeOn(true) 뒤 isDetectionModeOn() 으로 실제 적용 여부를 확인할 때까지의 지연. */
    private static final long DETECTION_CHECK_DELAY_MS = 800;
    /** 감지 모드가 안 켜졌을 때 다시 요청하는 시각(ms, 첫 요청 뒤). 런처가 늦게 적용하는지 보려고 (2026-11-17 진단). */
    private static final long[] DETECTION_RETRY_MS = {3000, 10000};
    /** 감지 거리(m). SDK 기본 0.8 m 는 걸어 들어오는 아이에게 너무 가깝다. */
    private static final float DETECTION_DISTANCE_M = 2.0f;

    /** JSON 이벤트를 받는 쪽(WebView). */
    public interface EventSink {
        void onTemiEvent(JSONObject event);
    }

    private final AppCompatActivity activity;
    private final LocationMap locations;
    private final EventSink sink;
    /** 지연 작업용(backoff 반복·look 정지·듣기 시간 초과·감지 확인). stop() 이 통째로 지운다. */
    private final Handler main = new Handler(Looper.getMainLooper());
    /** 브리지 명령 실행용. stop() 이 지우지 않는다 — 가려진 뒤 실행되면 각 명령이 visible 을 보고 결과(background)를 돌려준다. */
    private final Handler cmd = new Handler(Looper.getMainLooper());
    /** 화면 이벤트 전달용(emit). stop() 이 지우지 않는다 — 이미 올린 tts_done·arrived 등이 사라지지 않게. */
    private final Handler events = new Handler(Looper.getMainLooper());
    private final Robot robot;

    /** 우리가 보낸 TTS 요청 id. 다른 앱의 TTS 완료와 구분하려고 추적한다. */
    private final Set<UUID> pendingTts = new CopyOnWriteArraySet<>();
    private volatile boolean ready = false;
    private volatile boolean listening = false;
    /** 마지막으로 화면에 보낸 배터리 값 (SPEC 23.3 — 같은 값 반복은 거른다). 아직 안 보냈으면 batteryLevelSent = -1. batteryLock 으로 묶는다. */
    private final Object batteryLock = new Object();
    private int batteryLevelSent = -1;
    private boolean batteryChargingSent = false;
    private volatile String movingToKey = null;
    /** 지금 goTo 로 보낸 Temi 위치 이름(저장 목록의 실제 글자). 예전 이동 소식을 가려낼 때 쓴다. */
    private volatile String movingToName = null;
    /** 이번 듣기(wakeup)에서 Temi 대화 상태가 LISTENING/THINKING 을 한 번이라도 거쳤는지. IDLE 로 돌아오면 듣기가 끝난 것. */
    private volatile boolean convActive = false;
    /** 마지막으로 화면에 asr 를 보낸 시각(ms). 대화 상태의 THINKING 글자로 대신 보낼 때 중복을 막는다. */
    private volatile long lastAsrAt = 0;
    /** startListening 마다 늘어난다. 시간 초과 판정이 예전 듣기에 걸리지 않게 한다. */
    private volatile int listenToken = 0;
    /** wakeup() 뒤 이만큼 지나도 인식 결과가 없으면 듣기가 끝난 것으로 본다 (실기기: 약 5초 듣고 끝남). */
    private static final long LISTEN_TIMEOUT_MS = 7000;

    // ---------- SPEC 12.3/12.5 말로 시키기 ----------
    /** "아까 그 자리"로 돌아가는 이동의 위치 키(SPEC 12.3). */
    static final String HERE = "here";
    /** look(): constraintBeWith 뒤 이만큼 지나면 스스로 멈춘다 (SPEC 12.2). */
    private static final long LOOK_MS = 6000;
    /** 목적지를 바꾸거나 멈춘 뒤 예전 이동의 늦은 complete/abort 를 거르는 시간. */
    private static final long ABANDON_WINDOW_MS = 5000;
    /** OnCurrentPositionChangedListener 로 받은 마지막 위치(복사본). 앱이 가려진 동안은 추적하지 못하므로 stop() 에서 비운다. */
    private volatile Position lastPosition = null;
    /** markHere() 로 저장한 위치. */
    private volatile Position mark = null;
    /** markHere() 때 위치를 아직 못 받았으면 true → 다음 위치 콜백(움직이기 시작한 직후)을 저장 위치로 쓴다. */
    private volatile boolean markPending = false;
    /** markPending 을 켠 시각(uptime ms). 늦은 위치 콜백은 MARK_LATE_MS 안에 온 것만 출발점으로 쓴다. */
    private volatile long markPendingAt = 0;
    /**
     * 늦은 위치를 "아까 그 자리"로 받아 주는 시간. 이보다 늦게 온 위치는 이미 멀리 간 뒤일 수 있다
     * (그걸 저장하면 돌아오지 않고 "다녀왔어!"가 된다) → 버리고 goToMark 가 no_position 으로 실패하게 둔다. 값은 실기기 미검증.
     */
    private static final long MARK_LATE_MS = 2000;
    /**
     * SPEC 의 회전 각도(오른쪽 +, 왼쪽 −)를 SDK turnBy 각도로 바꾸는 부호. 0.10.80 바이트코드로는 SDK 의 방향을 확인할 수 없다
     * (ISdkService 로 넘기기만 함). 실기기에서 "오른쪽으로 돌아"가 왼쪽으로 돌면 이 값만 -1 로 바꾼다(서버·SPEC 은 그대로).
     */
    private static final int SDK_TURN_SIGN = 1;
    /** 이동 명령(goTo·goToMark·beWithMe·look·turnBy·backoff·stop)마다 늘어난다. look 의 6초 뒤 정지가 그 사이 새 명령을 끊지 않게 한다. */
    private volatile int moveToken = 0;
    /** look() 의 6초 뒤 정지 작업. stopMovement·다른 이동 명령이 지운다. */
    private Runnable lookStop = null;
    /** beWithMe 중인지 (stopMovement 때 follow_state stopped 를 알리려고). */
    private volatile boolean following = false;
    /** 버려진 예전 이동: 이름으로 간 이동이면 그 이름, here 이동이면 abandonedHere=true. */
    private volatile String abandonedName = null;
    private volatile boolean abandonedHere = false;
    private volatile long abandonedAt = 0;
    /** 버려진 이동의 늦은 소식을 거르는 시간(ms). 보통 ABANDON_WINDOW_MS, 위치로 도착을 판정한 here 이동은 POSITION_ECHO_WINDOW_MS. */
    private volatile long abandonedWindowMs = ABANDON_WINDOW_MS;

    // ---------- SPEC 16.4 날 봐: 부른 쪽으로 돌기 (실험, 실기기 미검증) ----------
    /** 우리가 wakeup() 을 부른 뒤 이만큼 안에 온 onWakeupWord 는 버린다 (우리 듣기 시작이 깨움으로 잡히는 경우). */
    private static final long OWN_WAKEUP_IGNORE_MS = 1500;
    /** lookAt: 깨움 뒤 몸이 이만큼(도) 넘게 이미 돌았으면(런처가 스스로 부른 쪽으로 돈 경우) 또 돌지 않는다. */
    private static final double LOOK_SELF_TURN_DEG = 25.0;
    /** lookAt: turnBy 의 완료/중단 소식이 이만큼 안에 없으면 다 돈 것으로 보고 바라보기로 넘어간다. */
    private static final long LOOK_TURN_TIMEOUT_MS = 4000;
    /** lookAt: 이보다 오래된 깨움 기록은 '이미 돌았는지' 판정에 쓰지 않는다 (서버는 12초 안의 깨움에만 turn 을 붙인다). */
    private static final long LOOK_WAKE_FRESH_MS = 20000;
    /** turnBy 를 부른 직후 이만큼 안에 오는 abort 는 그 전에 하던 회전의 것일 수 있어 무시한다. */
    private static final long LOOK_TURN_ABORT_GRACE_MS = 300;
    /** 마지막으로 우리가 robot.wakeup() 을 부른 시각(uptime ms, 0 = 없음). */
    private volatile long ownWakeupAt = 0;
    /** 마지막 "헤이 테미": 들린 방향(SDK 값 그대로), 그때 몸 방향(Position.yaw, 위치를 모르면 null), 시각(uptime ms). */
    private static final class Wake {
        final int direction;
        final Float yaw;
        final long at;
        Wake(int direction, Float yaw, long at) {
            this.direction = direction;
            this.yaw = yaw;
            this.at = at;
        }
    }
    private volatile Wake lastWake = null;
    /**
     * Position.yaw 의 단위. 0.10.80 바이트코드로는 알 수 없다(값을 그대로 넘김) — 라디안(-π~π)으로 알려져 있지만 실기기 미검증.
     * 2π 보다 큰 값을 한 번이라도 보면 도(degree)로 본다. 판정에 쓴 값은 모두 Log.i 로 남긴다.
     */
    private volatile boolean yawLooksLikeDegrees = false;
    /** lookAt 의 회전(turnBy)이 끝나기를 기다리는 중이면 그 이동 토큰, 아니면 0. 메인 스레드에서만. */
    private int lookTurnToken = 0;
    private long lookTurnStartedAt = 0;
    private Runnable lookTurnTimeout = null;
    /** lookAt 을 시작할 때 이 시간 안에 우리가 부른 다른 회전(turnBy)이 있었으면, 직후의 abort 는 그 회전의 것일 수 있다. */
    private static final long LOOK_EARLIER_TURN_MS = 5000;
    /** 우리가 마지막으로 robot.turnBy 를 부른 시각(uptime ms, 0 = 없음). 메인 스레드에서만. */
    private long lastTurnByAt = 0;
    /**
     * lookAt 진단(실기기 확인용, 동작은 바꾸지 않는다). 메인 스레드에서만.
     * lookTurnHadEarlier: 이 회전을 시작할 때 앞선 회전이 있었는지. lookTurnEarlyAbort: 앞선 회전이 없는데 직후에 abort 가 왔는지
     * (듣기 wakeup 등이 방금 시작한 회전을 끊었을 수 있다). lookTurnStartYaw: 회전을 시작할 때의 몸 방향(위치를 모르면 null).
     */
    private boolean lookTurnHadEarlier = false;
    private boolean lookTurnEarlyAbort = false;
    private Float lookTurnStartYaw = null;

    // ---------- SPEC 16.5 갔다가 다시 와: 돌아온 것을 위치로 확인 ----------
    /** 저장 위치에서 이 거리(m) 안에 HERE_DWELL_MS 동안 머물면 도착으로 본다. 값은 실기기 미검증. */
    private static final double HERE_ARRIVE_RADIUS_M = 0.30;
    private static final long HERE_DWELL_MS = 1500;
    /** 위치 콜백이 서 있는 동안에는 오지 않을 수 있어 이 간격으로도 확인한다. */
    private static final long HERE_CHECK_MS = 500;
    /** 위치로 도착을 판정한 뒤 늦게 오는 그 이동의 complete/abort 를 거르는 시간. */
    private static final long POSITION_ECHO_WINDOW_MS = 15000;
    /** 지금 here 이동의 목적지(저장 위치 복사본)와, 그 0.30 m 안에 들어온 시각(uptime ms, 0 = 밖). 메인 스레드에서만. */
    private Position hereTarget = null;
    private long hereInsideSince = 0;
    private Runnable hereCheck = null;

    // ---------- SPEC 26.1 부모 방향 조작: 누르는 동안 움직이기 (브리지 0.7, 실기기 미검증) ----------
    /**
     * skidJoy 의 셋째 값 smart. SDK 0.10.80 의 skidJoy(x, y) 는 smart=false 로 부르는 것과 같다(바이트코드 확인).
     * AAR 에는 설명이 없고, 제조사 위키(Movement)에 "Bypass obstacles while moving" 한 줄뿐이다 — 얼마나 피하는지·이 런처에서
     * 되는지는 적혀 있지 않고 실기기 미검증이다. 장애물을 피한다고 믿고 쓰지 않는다(느린 속도 + 누르는 동안만).
     */
    private static final boolean DRIVE_SMART = true;
    private final DriveHold drive = new DriveHold();
    /** 메인 스레드가 SDK 호출에 막혀 있어도 멈추는 안전장치 (SPEC 26.5). stopMovement 는 서비스로 넘기기만 해서 아무 스레드에서나 부를 수 있다. */
    private final DriveGuard driveGuard = new DriveGuard(drive, SystemClock::uptimeMillis, this::guardStop);
    /** 이번 조종에서 장애물 소식을 화면에 이미 알렸는지 (한 번만 알린다). */
    private boolean driveObstacleSent = false;
    /** Activity 가 앞에 있는 동안(onResume~onPause)만 조종한다. */
    private volatile boolean resumed = false;
    /** DriveGuard 의 스레드에서 부른다: 새 명령이 끊겼는데 메인 스레드가 아직 멈추지 못했다. */
    private void guardStop() {
        try {
            robot.stopMovement();
            Log.w(TAG, "drive: 메인 스레드보다 먼저 안전장치 스레드가 멈춤");
        } catch (Exception e) {
            Log.w(TAG, "drive: 안전장치 스레드의 stopMovement 실패: " + e);
        }
    }

    /** skidJoy 되풀이이자 안전장치: 새 명령이 DriveHold.WATCHDOG_MS 안에 없으면 화면(JS)과 상관없이 멈춘다. 메인 스레드에서만. */
    private final Runnable driveStep = new Runnable() {
        @Override public void run() {
            if (!drive.isOn()) return;
            if (!ready) { finishDrive("not_ready", true); return; }
            if (drive.expired(SystemClock.uptimeMillis())) { finishDrive("watchdog", true); return; }
            try {
                robot.skidJoy(drive.x(), drive.y(), DRIVE_SMART);
            } catch (Exception e) {
                Log.w(TAG, "skidJoy 실패: " + e);
                finishDrive("error", true);
                return;
            }
            main.postDelayed(this, DriveHold.STEP_MS);
        }
    };

    // ---------- SPEC 15 실제 영상통화 (텔레프레즌스) ----------
    /** 통화 이벤트 전용 Handler. stop() 의 main.removeCallbacksAndMessages(null) 이 통화 화면이 뜨는 순간의 이벤트를 지우지 않게 따로 둔다. */
    private final Handler callMain = new Handler(Looper.getMainLooper());
    /** 우리가 건 통화마다 붙인 상태 리스너 (sessionId → 리스너). DECLINED/ENDED 뒤 뗀다. 끝 소식이 안 와도 쌓이지 않게 최대 개수를 둔다. */
    private final Map<String, OnTelepresenceStatusChangedListener> callListeners = new LinkedHashMap<>();
    private static final int MAX_CALL_LISTENERS = 4;
    private final OnTelepresenceEventChangedListener callEventListener = this::onCallEvent;
    private boolean callEventsAttached = false;
    /** Activity 가 화면에 보이는 동안(onStart~onStop) true. 가려진 동안은 듣기·말하기를 시작하지 않는다(통화 화면 위로 Temi 가 끼어들지 않게). */
    private volatile boolean visible = false;
    /** 마지막으로 startCall 이 성공한 시각(uptime ms)과, 걸려 온 통화가 이어지는 중인지. 통화 뒤 앱을 다시 앞으로 가져올지 판단한다. */
    private volatile long lastCallStartAt = 0;
    private volatile boolean incomingActive = false;
    /**
     * startTelepresence 가 빈 세션을 돌려줬지만 실제로 걸렸을 수 있는 시간(uptime ms, 0 = 없음).
     * 2026-11-17·11-24 실기기: 빈 세션("error")이 온 뒤 2~3.5초에 앱이 가려지고 약 55초 뒤 돌아왔다 — 통화 화면이 떴던 것으로 보인다.
     * 이 안에 OUTGOING 시작 이벤트가 오면 그 세션을 우리 통화로 본다 (SPEC 26.2).
     * startTelepresence 는 20초쯤 막힐 수 있고(2026-11-17) 그 사이 이벤트가 메인 스레드로 먼저 올 수 있어, 부르는 동안은 DIALING 이다 (SPEC 26.5).
     */
    private volatile long sessionLateUntil = 0;
    private static final long SESSION_LATE_MS = 10000;
    private static final long DIALING = Long.MAX_VALUE;
    /** 통화가 끝난 뒤 이만큼 기다려도 다음 통화(아빠에게 걸기 등)가 없고 앱이 가려져 있으면 앱을 다시 앞으로 가져온다. 값은 실기기 미검증. */
    private static final long BRING_BACK_DELAY_MS = 2500;

    public TemiController(AppCompatActivity activity, LocationMap locations, EventSink sink) {
        this.activity = activity;
        this.locations = locations;
        this.sink = sink;
        this.robot = Robot.getInstance();
    }

    // ---------- 생명주기 ----------

    /** Activity.onStart 에서 호출. 5th_week RoboTemiListeners.init() 과 같은 방식으로 리스너 등록. */
    public void start() {
        visible = true;
        // 가려진 동안 시작된 이동이 남아 있으면(리스너가 없어 도착·실패를 못 받았다) 멈추고 실패로 보고한다.
        // 그대로 두면 movingToKey 가 영영 null 이 되지 않아 startListening 이 계속 'moving' 으로 거절된다.
        // (이동 명령은 가려진 동안 실행하지 않으므로 보통은 없다 — 이중 안전장치)
        String leftover = movingToKey;
        if (leftover != null) {
            Log.w(TAG, "start: 가려진 동안의 이동(" + leftover + ") 결과를 받지 못함 → 멈추고 failed(stopped)");
            noteAbandoned();
            movingToKey = null;
            movingToName = null;
            try {
                if (ready) robot.stopMovement();
            } catch (Exception e) {
                Log.w(TAG, "stopMovement 실패: " + e);
            }
            emit(obj("failed").put("location", leftover).put("reason", "stopped"));
        }
        robot.addOnRobotReadyListener(this);
        robot.addOnGoToLocationStatusChangedListener(this);
        robot.addTtsListener(this);
        robot.addAsrListener(this);
        robot.addOnDetectionStateChangedListener(this);
        robot.addOnDetectionDataChangedListener(this);
        robot.addOnConversationStatusChangedListener(this);
        robot.addOnRequestPermissionResultListener(this);
        robot.addOnCurrentPositionChangedListener(this);
        robot.addOnBeWithMeStatusChangedListener(this);
        robot.addOnConstraintBeWithStatusChangedListener(this);
        robot.addWakeupWordListener(this);
        robot.addOnMovementStatusChangedListener(this);
        robot.addOnBatteryStatusChangedListener(this);
        // 가려진 동안 바뀐 배터리 값을 알린다(같으면 거름). 로봇이 아직 준비 전이면 getBatteryData 가 null → onRobotReady 에서 다시
        cmd.post(() -> emitBattery(readBatteryData("start"), "start"));
    }

    /**
     * Activity.onStop 에서 호출. 리스너를 떼고 이동을 멈춘 뒤, 진행 중이던 요청은 화면에 종료 이벤트를 돌려준다.
     * (리스너가 빠진 뒤에는 arrived/failed/tts_done 이 영원히 오지 않아 서버 robot.moving_to 가 걸린 채 남기 때문.)
     * 텔레프레즌스 리스너는 여기서 떼지 않는다 — 통화 화면이 앱을 덮을 때가 바로 onStop 이므로 (SPEC 15.6).
     */
    public void stop() {
        visible = false;
        finishDrive("stopped", true);   // 부모 방향 조작 중이었으면 먼저 멈춘다 (아래에서 지연 작업이 모두 지워지므로)
        robot.removeOnRobotReadyListener(this);
        robot.removeOnGoToLocationStatusChangedListener(this);
        robot.removeTtsListener(this);
        robot.removeAsrListener(this);
        robot.removeOnDetectionStateChangedListener(this);
        robot.removeOnDetectionDataChangedListener(this);
        robot.removeOnConversationStatusChangedListener(this);
        robot.removeOnRequestPermissionResultListener(this);
        robot.removeOnCurrentPositionChangedListener(this);
        robot.removeOnBeWithMeStatusChangedListener(this);
        robot.removeOnConstraintBeWithStatusChangedListener(this);
        robot.removeWakeupWordListener(this);
        robot.removeOnMovementStatusChangedListener(this);
        robot.removeOnBatteryStatusChangedListener(this);
        main.removeCallbacksAndMessages(null); // backoff 반복·감지 확인·look 6초 정지·듣기 시간 초과·lookAt 회전 대기·here 위치 확인 같은 지연 작업 취소 (cmd·events 는 그대로)
        lookStop = null;
        lookTurnToken = 0;
        lookTurnTimeout = null;
        hereCheck = null;
        hereTarget = null;
        hereInsideSince = 0;
        lastWake = null; // 가려진 동안 몸 방향을 추적하지 못한다
        moveToken++;
        // 가려진 동안(통화 UI 등) 로봇이 움직여도 위치를 받지 못한다 → 마지막 위치는 버리고, 저장 위치(mark)는 지도 좌표라 그대로 둔다
        lastPosition = null;
        markPending = false;
        try {
            if (ready) robot.stopMovement();
        } catch (Exception e) {
            Log.w(TAG, "stopMovement 실패: " + e);
        }
        // 이동 중이었으면 실패로 보고 (SPEC 5.1 robot_failed)
        String key = movingToKey;
        noteAbandoned();
        movingToKey = null;
        movingToName = null;
        if (key != null) emit(obj("failed").put("location", key).put("reason", "stopped"));
        if (following) {
            following = false;
            emit(obj("follow_state").put("status", "stopped").put("reason", "stopped"));
        }
        // 듣는 중이었으면 꺼진 것으로 보고 — AsrListener 가 빠지면 다음 발화는 Temi 자체 NLU 로 넘어간다
        if (listening) {
            listening = false;
            try {
                robot.finishConversation();
            } catch (Exception e) {
                Log.w(TAG, "finishConversation 실패: " + e);
            }
            emit(obj("listen_state").put("on", false).put("reason", "stopped"));
        }
        // 완료 콜백을 더 받지 못하는 TTS 요청은 취소된 것으로 보고
        if (!pendingTts.isEmpty()) {
            pendingTts.clear();
            emit(obj("tts_done").put("status", "canceled").put("reason", "stopped"));
        }
    }

    public boolean isReady() {
        return ready;
    }

    @Override
    public void onRobotReady(boolean isReady) {
        ready = isReady;
        Log.i(TAG, "onRobotReady=" + isReady);
        if (isReady) {
            try {
                // 스킬 메타데이터를 Temi 런처에 등록 (공식 샘플과 같은 절차)
                ActivityInfo info = activity.getPackageManager()
                        .getActivityInfo(activity.getComponentName(), PackageManager.GET_META_DATA);
                robot.onStart(info);
            } catch (PackageManager.NameNotFoundException e) {
                Log.w(TAG, "ActivityInfo 조회 실패: " + e);
            }
            try {
                robot.hideTopBar(); // 전체 화면 (미검증: 기기 설정에 따라 무시될 수 있음)
            } catch (Exception e) {
                Log.w(TAG, "hideTopBar 실패: " + e);
            }
            ensureDetectionMode();
        }
        emit(obj("ready").put("ready", isReady));
        if (isReady) emitBattery(readBatteryData("ready"), "ready");
    }

    // ---------- SPEC 23.3 배터리 (브리지 0.6) ----------

    @Override
    public void onBatteryStatusChanged(BatteryData data) {
        emitBattery(data, "changed");
    }

    /** robot.getBatteryData(). SDK 서비스가 아직 없으면 null(SDK 가 RemoteException 을 잡고 null). 예외도 null 로 보고 로그만 남긴다. */
    private BatteryData readBatteryData(String why) {
        try {
            BatteryData d = robot.getBatteryData();
            if (d == null) Log.i(TAG, "battery(" + why + "): getBatteryData = null → 보내지 않음");
            return d;
        } catch (Exception e) {
            Log.w(TAG, "battery(" + why + "): getBatteryData 실패 → 보내지 않음: " + e);
            return null;
        }
    }

    /** 배터리 값을 화면에 {type:'battery', level, charging} 으로 보낸다. null 이거나 직전에 보낸 값과 같으면 보내지 않는다. */
    private void emitBattery(BatteryData data, String why) {
        if (data == null) return;
        int level = Math.max(0, Math.min(100, data.getBatteryPercentage()));
        boolean charging = data.isCharging();
        synchronized (batteryLock) {   // 비교·기록·보내기를 한 번에 — 다른 스레드의 값과 순서가 뒤바뀌지 않게 (emit 은 Handler 에 올리기만 한다)
            if (level == batteryLevelSent && charging == batteryChargingSent) return;
            batteryLevelSent = level;
            batteryChargingSent = charging;
            Log.i(TAG, "battery(" + why + "): " + level + "% charging=" + charging);
            emit(obj("battery").put("level", level).put("charging", charging));
        }
    }

    /**
     * 지금 배터리 JSON 문자열 {"level","charging"} (SPEC 23.3, 0.6). 모르면 "null".
     * 화면을 다시 불러온 뒤(서버 주소 변경·새로 고침)에는 같은 값이라 이벤트가 다시 오지 않으므로, 화면이 시작할 때 이것으로 읽는다.
     * JS 브리지 스레드에서 바로 부른다(AIDL 호출).
     */
    public String getBatteryJson() {
        BatteryData d = readBatteryData("get");
        if (d == null) return "null";
        JSONObject o = new JSONObject();
        try {
            o.put("level", Math.max(0, Math.min(100, d.getBatteryPercentage())));
            o.put("charging", d.isCharging());
        } catch (JSONException e) {
            return "null";
        }
        return o.toString();
    }

    // ---------- 사람 감지 모드 (Settings 권한) ----------

    /**
     * 사람 감지(OnDetectionStateChangedListener)를 받으려면 감지 모드가 켜져 있어야 한다.
     * 0.10.80 의 setDetectionModeOn 은 예외를 던지지 않고 실패 시 Log.e 만 남기므로, 먼저 Settings 권한을 확인하고
     * 없으면 런처에 요청한 뒤(OnRequestPermissionResultListener) 결과에 따라 켠다.
     * 실기기에서 실제로 어떤 권한이 요구되는지는 미검증(README 6절).
     */
    private void ensureDetectionMode() {
        int status;
        try {
            status = robot.checkSelfPermission(Permission.SETTINGS);
        } catch (Exception e) {
            Log.w(TAG, "checkSelfPermission 실패: " + e);
            status = Permission.DENIED;
        }
        if (status == Permission.GRANTED) {
            enableDetection();
            return;
        }
        Log.i(TAG, "Settings 권한 없음 → 런처에 요청");
        try {
            // 매니페스트 meta-data com.robotemi.sdk.metadata.PERMISSIONS 에 적힌 권한만 요청된다(AAR 확인)
            robot.requestPermissions(Collections.singletonList(Permission.SETTINGS), REQ_DETECTION_PERMISSION);
        } catch (Exception e) {
            Log.w(TAG, "requestPermissions 실패: " + e);
            emitDetectionUnavailable("no_permission");
        }
    }

    @Override
    public void onRequestPermissionResult(Permission permission, int grantResult, int requestCode) {
        Log.i(TAG, "permission result " + permission + " grant=" + grantResult + " req=" + requestCode);
        if (requestCode != REQ_DETECTION_PERMISSION || permission != Permission.SETTINGS) return;
        if (grantResult == Permission.GRANTED) {
            enableDetection();
        } else {
            emitDetectionUnavailable("no_permission");
        }
    }

    /**
     * 감지 모드를 켜고, 잠시 뒤 isDetectionModeOn() 으로 실제 적용됐는지 확인해 안 켜졌으면 화면에 알린다.
     * 2026-11-17 진단: 권한이 있어도 이 로봇은 false 로 답하고 런처는 아무 기록도 남기지 않는다 → 거리 2 m 로 요청하고,
     * 안 켜졌으면 3초·10초 뒤 다시 요청하며, 그때마다 개인정보 보호 모드·키오스크·사용자 추적 상태를 함께 기록한다.
     */
    private void enableDetection() {
        main.post(() -> {
            if (!ready) return;
            requestDetection("first");
            main.postDelayed(() -> checkDetection("first", true), DETECTION_CHECK_DELAY_MS);
            for (final long at : DETECTION_RETRY_MS) {
                main.postDelayed(() -> {
                    if (!ready || isDetectionOn()) return;
                    requestDetection("retry@" + at);
                    main.postDelayed(() -> checkDetection("retry@" + at, false), DETECTION_CHECK_DELAY_MS);
                }, at);
            }
        });
    }

    private void requestDetection(String why) {
        try {
            robot.setDetectionModeOn(true, DETECTION_DISTANCE_M);
            Log.i(TAG, "setDetectionModeOn(true, " + DETECTION_DISTANCE_M + ") 요청 (" + why + ")");
        } catch (Exception e) {
            Log.w(TAG, "setDetectionModeOn 실패: " + e);
        }
    }

    private boolean isDetectionOn() {
        try {
            return robot.isDetectionModeOn();
        } catch (Exception e) {
            Log.w(TAG, "isDetectionModeOn 실패: " + e);
            return false;
        }
    }

    /** 감지 모드 확인 + 진단 기록. first 면 안 켜졌을 때 화면에 한 번 알린다(재시도에서 켜지면 detection:true 로 다시 알린다). */
    private void checkDetection(String why, boolean first) {
        boolean on = isDetectionOn();
        Log.i(TAG, "detection mode on=" + on + " (" + why + ") " + detectionDiag());
        if (on) emit(obj("person").put("present", false).put("detection", true).put("reason", "detection_on"));
        else if (first) emitDetectionUnavailable("detection_off");
    }

    /** 감지가 안 켜지는 이유를 찾기 위한 상태 (각 호출이 실패해도 계속). */
    private String detectionDiag() {
        StringBuilder b = new StringBuilder("diag:");
        try { b.append(" privacy=").append(robot.getPrivacyMode()); } catch (Exception e) { b.append(" privacy=?"); }
        try { b.append(" kioskSelected=").append(robot.isSelectedKioskApp()); } catch (Exception e) { b.append(" kioskSelected=?"); }
        try { b.append(" kioskOn=").append(robot.isKioskModeOn()); } catch (Exception e) { b.append(" kioskOn=?"); }
        try { b.append(" trackUser=").append(robot.isTrackUserOn()); } catch (Exception e) { b.append(" trackUser=?"); }
        try { b.append(" wakeupDisabled=").append(robot.isWakeupDisabled()); } catch (Exception e) { b.append(" wakeupDisabled=?"); }
        try { b.append(" settingsPerm=").append(robot.checkSelfPermission(Permission.SETTINGS)); } catch (Exception e) { b.append(" settingsPerm=?"); }
        return b.toString();
    }

    /** 사람 감지를 쓸 수 없음 → 화면이 sim person_detected / 현관문 센서로 대체하도록 알린다. */
    private void emitDetectionUnavailable(String reason) {
        emit(obj("person").put("present", false).put("detection", false).put("reason", reason));
    }

    // ---------- 명령 (브리지에서 호출, 어느 스레드에서든 호출 가능) ----------

    /** TTS. 화면(대화 레이어)에는 표시하지 않는다 — 우리 WebView 가 대사를 보여 주므로. */
    public void speak(final String text) {
        if (text == null || text.trim().isEmpty()) return;
        cmd.post(() -> {
            if (!ready) {
                Log.w(TAG, "speak: 로봇 미준비 → 즉시 tts_done");
                emit(obj("tts_done").put("skipped", true));
                return;
            }
            if (!visible) {
                // 앱이 가려짐(통화 화면 등, SPEC 15): 통화 중에 Temi 가 끼어들어 말하지 않게. TtsListener 도 떼어져 있어 완료 소식이 안 온다.
                Log.i(TAG, "speak: 앱이 가려져 있어 말하지 않음 → tts_done skipped");
                emit(obj("tts_done").put("skipped", true).put("reason", "background"));
                return;
            }
            TtsRequest req = TtsRequest.create(text.trim(), false);
            pendingTts.add(req.getId());
            robot.speak(req);
        });
    }

    /** SPEC 위치 키로 이동. locations.json 으로 실제 이름을 찾아 goTo. */
    public void goTo(final String locationKey) {
        cmd.post(() -> {
            if (hiddenSkip("goTo " + locationKey)) {
                emit(obj("failed").put("location", locationKey).put("reason", "background"));
                return;
            }
            String name = locations.resolve(locationKey);
            if (!ready) {
                emit(obj("failed").put("location", locationKey).put("reason", "robot_not_ready"));
                return;
            }
            // 5th_week RoboTemi.goTo 와 같이 저장된 위치 목록에 있을 때만 이동
            List<String> saved = robot.getLocations();
            boolean found = false;
            for (String s : saved) {
                if (s.equalsIgnoreCase(name) || s.equalsIgnoreCase(name.toLowerCase())) {
                    found = true;
                    name = s;
                    break;
                }
            }
            if (!found) {
                Log.w(TAG, "goTo: 저장된 위치 없음 key=" + locationKey + " name=" + name + " saved=" + saved);
                emit(obj("failed").put("location", locationKey).put("reason", "unknown_location:" + name));
                return;
            }
            beginMovement();
            noteAbandoned();
            movingToKey = locationKey;
            movingToName = name;
            robot.goTo(name);
        });
    }

    /** 머리(화면) 기울기. 0.10.80: tiltAngle(int degree, float speed) — 5th_week 와 동일. */
    public void tiltAngle(final int deg) {
        cmd.post(() -> {
            if (!ready || hiddenSkip("tiltAngle")) return;
            int clamped = Math.max(-25, Math.min(55, deg)); // Temi 머리 가동 범위(대략 -25~55도)
            robot.tiltAngle(clamped, 1.0f);
        });
    }

    /** 이동·따라가기·바라보기 모두 멈춤. look 의 6초 뒤 정지 예약과 markHere 의 위치 대기도 지운다. */
    public void stopMovement() {
        cmd.post(() -> {
            boolean wasFollowing = following;
            beginMovement(); // look 정지 예약 취소 + following=false
            markPending = false;
            if (!ready) return;
            robot.stopMovement();
            String key = movingToKey;
            noteAbandoned();
            movingToKey = null;
            movingToName = null;
            if (key != null) emit(obj("failed").put("location", key).put("reason", "stopped"));
            if (wasFollowing) emit(obj("follow_state").put("status", "stopped"));
        });
    }

    /** 한 걸음 물러나기(SPEC robot action backoff). skidJoy 는 5th_week 에서 사용. 거리는 대략값(미검증). */
    public void backoff() {
        cmd.post(() -> {
            if (!ready || hiddenSkip("backoff")) return;
            final int token = beginMovement();
            final long end = System.currentTimeMillis() + 700;
            Runnable step = new Runnable() {
                @Override public void run() {
                    if (token != moveToken) return; // 그 사이 멈춤·다른 이동 명령 → 후진 반복 중단
                    if (System.currentTimeMillis() >= end) { robot.stopMovement(); return; }
                    robot.skidJoy(-0.4f, 0f);
                    main.postDelayed(this, 100);
                }
            };
            main.post(step);
        });
    }

    // ---------- SPEC 26.1 부모 방향 조작 (브리지 0.7) ----------

    /**
     * 방향 명령 하나 (forward|back|left|right). 부모가 누르고 있는 동안 약 200 ms 마다 온다 — 첫 명령에 움직이기 시작하고,
     * {@link #driveStop()} 이 오거나 새 명령이 500 ms 없으면 멈춘다. 속도는 DriveHold 가 묶어 둔다.
     * 가던 goTo·따라가기·바라보기는 이 조종이 이어받는다(멈추고 failed stopped 로 알림). 조종 중 다른 이동·멈춤 명령이 오면 조종이 끝난다.
     * 앱이 가려졌거나 로봇 준비 전이면 움직이지 않고 drive_state {on:false, reason} 로 알린다.
     */
    public void drive(final String dir) {
        final long calledAt = SystemClock.uptimeMillis();
        cmd.post(() -> {
            String no = !ready ? "not_ready" : (!visible || !resumed) ? "background" : null;
            if (no != null) {
                Log.i(TAG, "drive(" + dir + "): " + no + " → 움직이지 않음");
                if (!finishDrive(no, true)) emit(obj("drive_state").put("on", false).put("reason", no));
                return;
            }
            if (!drive.isOn() && DriveHold.velocity(dir) != null && SystemClock.uptimeMillis() - calledAt <= DriveHold.WATCHDOG_MS) {
                takeOverForDrive();
            }
            DriveHold.Result r = drive.refresh(dir, calledAt, SystemClock.uptimeMillis());
            if (r == DriveHold.Result.STALE || r == DriveHold.Result.BAD) {
                Log.w(TAG, "drive(" + dir + "): " + r + " → 버림");
                return;   // 움직이던 중이면 안전장치(driveStep)가 시간으로 멈춘다
            }
            if (r == DriveHold.Result.START) {
                driveObstacleSent = false;
                Log.i(TAG, "drive 시작: " + dir + " x=" + drive.x() + " y=" + drive.y() + " smart=" + DRIVE_SMART);
                emit(obj("drive_state").put("on", true));
                driveGuard.start();   // 첫 skidJoy 부터 막힐 수 있으니 먼저 켠다
                driveStep.run();
            }
        });
    }

    /** 버튼을 뗐다 → 바로 멈춘다. 조종 중이 아니면 아무것도 하지 않는다(뒤이어 시작된 goTo 를 끊지 않게). */
    public void driveStop() {
        cmd.post(() -> finishDrive("released", true));
    }

    /** Activity.onResume/onPause. 가려지기 시작하면(onPause) 곧바로 멈춘다. 메인 스레드. */
    public void setResumed(boolean on) {
        resumed = on;
        if (!on) finishDrive("paused", true);
    }

    /** 화면 페이지가 바뀌거나 없어진다(브리지가 사라짐) → 조종을 멈춘다. 메인 스레드. */
    public void haltDrive(String why) {
        finishDrive(why, true);
    }

    /** Activity.onDestroy. 안전장치 스레드를 끝낸다 (haltDrive 뒤에). */
    public void releaseDrive() {
        driveGuard.shutdown();
    }

    /** 조종이 시작되기 직전: 하던 이동·따라가기·바라보기를 끊고 결과를 알린다 (stopMovement() 와 같은 소식). 메인 스레드에서만. */
    private void takeOverForDrive() {
        String key = movingToKey;
        boolean wasFollowing = following;
        boolean wasLooking = lookStop != null || lookTurnToken != 0;
        beginMovement();
        markPending = false;
        if (key == null && !wasFollowing && !wasLooking) return;
        noteAbandoned();
        movingToKey = null;
        movingToName = null;
        robot.stopMovement();
        if (key != null) emit(obj("failed").put("location", key).put("reason", "stopped"));
        if (wasFollowing) emit(obj("follow_state").put("status", "stopped"));
    }

    /** 조종을 끝낸다. 조종 중이 아니었으면 아무것도 하지 않고 false. stopRobot=false 는 다른 이동 명령이 이어받을 때. 메인 스레드에서만. */
    private boolean finishDrive(String reason, boolean stopRobot) {
        long ms = drive.end(SystemClock.uptimeMillis());
        if (ms < 0) return false;
        driveGuard.stop();
        main.removeCallbacks(driveStep);
        if (stopRobot) {
            try {
                robot.stopMovement();
            } catch (Exception e) {
                Log.w(TAG, "stopMovement 실패: " + e);
            }
        }
        Log.i(TAG, "drive 끝: " + reason + " " + ms + "ms");
        emit(obj("drive_state").put("on", false).put("reason", reason).put("ms", ms));
        return true;
    }

    // ---------- SPEC 12.3/12.5 말로 시키기 ----------

    /**
     * 지금 위치를 "아까 그 자리"로 저장 (서버 robot action mark_here).
     * 위치 콜백을 아직 못 받았으면(앱 시작·화면 복귀 뒤 로봇이 안 움직임) 다음 위치 콜백을 저장한다 — go_and_back 은
     * mark_here 바로 뒤 goto 로 움직이기 시작하므로 그 첫 위치가 출발점에 가깝다(위치 콜백 주기는 실기기 미검증).
     */
    public void markHere() {
        cmd.post(() -> {
            Position p = lastPosition;
            if (p != null) {
                mark = copyOf(p);
                markPending = false;
                emit(markEvent(true, mark));
                return;
            }
            mark = null;
            markPending = ready;
            markPendingAt = SystemClock.uptimeMillis();
            Log.w(TAG, "markHere: 위치 없음 ready=" + ready + " → " + (ready ? "다음 위치 콜백을 기다림" : "실패"));
            emit(obj("mark").put("ok", false).put("pending", ready)
                    .put("reason", ready ? "no_position" : "robot_not_ready"));
        });
    }

    /** 저장 위치로 이동 (서버 robot action goto_mark). 결과는 arrived/failed {location:'here'}. */
    public void goToMark() {
        cmd.post(() -> {
            if (hiddenSkip("goToMark")) {
                emit(obj("failed").put("location", HERE).put("reason", "background"));
                return;
            }
            if (!ready) {
                emit(obj("failed").put("location", HERE).put("reason", "robot_not_ready"));
                return;
            }
            Position target = mark;
            if (target == null) {
                markPending = false;
                Log.w(TAG, "goToMark: 저장 위치 없음");
                emit(obj("failed").put("location", HERE).put("reason", "no_position"));
                return;
            }
            if (HERE.equals(movingToKey)) {
                // 같은 곳으로 다시 보내면 예전 이동의 abort 를 새 이동과 구분할 수 없다 → 진행 중인 이동을 그대로 둔다
                Log.i(TAG, "goToMark: 이미 저장 위치로 가는 중");
                return;
            }
            final int token = beginMovement();
            noteAbandoned();
            movingToKey = HERE;
            movingToName = null; // goToPosition 은 위치 이름이 없다 → stale 판정(이름 비교)을 하지 않는다
            Log.i(TAG, "goToMark: goToPosition " + describe(target) + " 지금 " + describe(lastPosition));
            robot.goToPosition(copyOf(target));
            startHereWatch(token, target);
        });
    }

    // ---------- SPEC 16.5 here 이동: 위치로 도착 확인 ----------

    /**
     * here 로 가는 동안 지금 위치가 저장 위치 0.30 m 안에 1.5초 머물면 도착으로 보고한다(위치 콜백 + 0.5초마다 확인).
     * goToPosition 의 완료 콜백이 오지 않아(실기기 11/10: "다녀왔어"를 말하지 않음) 도착을 모르는 경우를 막는다.
     * 새 이동·멈춤(beginMovement)·stop() 이 예약을 지운다. 메인 스레드에서만.
     */
    private void startHereWatch(final int token, Position target) {
        cancelHereWatch();
        hereTarget = copyOf(target);
        hereInsideSince = 0;
        hereCheck = new Runnable() {
            @Override public void run() {
                if (hereCheck != this) return;
                if (token != moveToken || !HERE.equals(movingToKey)) {
                    hereCheck = null;
                    return;
                }
                if (checkHereArrival("timer")) return;
                main.postDelayed(this, HERE_CHECK_MS);
            }
        };
        main.postDelayed(hereCheck, HERE_CHECK_MS);
    }

    private void cancelHereWatch() {
        if (hereCheck != null) {
            main.removeCallbacks(hereCheck);
            hereCheck = null;
        }
        hereTarget = null;
        hereInsideSince = 0;
    }

    /** 지금 위치에서 here 목적지까지의 거리(m). 위치나 목적지를 모르면 -1. */
    private double distanceToHere() {
        Position p = lastPosition;
        Position t = hereTarget;
        if (p == null || t == null) return -1;
        return Math.hypot(p.getX() - t.getX(), p.getY() - t.getY());
    }

    /** here 이동 중 위치를 본다. 0.30 m 안에 1.5초 머물렀으면 도착을 보고하고 true. */
    private boolean checkHereArrival(String from) {
        if (!HERE.equals(movingToKey) || hereTarget == null) return false;
        double d = distanceToHere();
        long now = SystemClock.uptimeMillis();
        if (d < 0 || d > HERE_ARRIVE_RADIUS_M) {
            if (hereInsideSince != 0) Log.i(TAG, "here: 저장 위치에서 다시 벗어남 d=" + fmt(d) + "m (" + from + ")");
            hereInsideSince = 0;
            return false;
        }
        if (hereInsideSince == 0) {
            hereInsideSince = now;
            Log.i(TAG, "here: 저장 위치 " + HERE_ARRIVE_RADIUS_M + "m 안에 들어옴 d=" + fmt(d) + "m (" + from + ")");
            return false;
        }
        if (now - hereInsideSince < HERE_DWELL_MS) return false;
        Log.i(TAG, "here: 위치로 도착 판정 d=" + fmt(d) + "m, " + (now - hereInsideSince) + "ms 머묾 (" + from + ")");
        arriveHereByPosition(d);
        return true;
    }

    /** here 이동을 위치로 끝낸다(한 이동에 한 번). 뒤늦게 오는 그 이동의 complete/abort 는 버려진 이동의 소식으로 거른다. */
    private void arriveHereByPosition(double d) {
        cancelHereWatch();
        noteAbandoned();
        abandonedWindowMs = POSITION_ECHO_WINDOW_MS;
        movingToKey = null;
        movingToName = null;
        emit(obj("arrived").put("location", HERE).put("by", "position").put("dist", Math.round(d * 100) / 100.0));
    }

    private static String fmt(double v) {
        return String.format(Locale.US, "%.2f", v);
    }

    private static String describe(Position p) {
        return p == null ? "(위치 모름)" : "(" + fmt(p.getX()) + ", " + fmt(p.getY()) + ", yaw " + fmt(p.getYaw()) + ")";
    }

    /** 따라오기 (서버 robot action follow). 멈춰(stopMovement) 할 때까지. 상태는 follow_state. */
    public void beWithMe() {
        cmd.post(() -> {
            if (hiddenSkip("beWithMe")) {
                emit(obj("follow_state").put("status", "failed").put("reason", "background"));
                return;
            }
            if (!ready) {
                emit(obj("follow_state").put("status", "failed").put("reason", "robot_not_ready"));
                return;
            }
            beginMovement();
            following = true;
            robot.beWithMe();
            emit(obj("follow_state").put("status", "requested"));
        });
    }

    /** 아이 쪽 바라보기 (서버 robot action look). constraintBeWith 뒤 6초가 지나면 그 사이 다른 이동 명령이 없을 때만 멈춘다. */
    public void look() {
        cmd.post(() -> {
            if (!ready || hiddenSkip("look")) return;
            final int token = beginMovement();
            startWatching(token);
        });
    }

    /** constraintBeWith 를 켜고 LOOK_MS 뒤 그 사이 다른 이동 명령이 없을 때만 멈춘다. look·lookAt 이 같이 쓴다. 메인 스레드에서만. */
    private void startWatching(final int token) {
        robot.constraintBeWith();
        lookStop = new Runnable() {
            @Override public void run() {
                if (lookStop != this) return;
                lookStop = null;
                if (token != moveToken || !ready) return;
                Log.i(TAG, "look: " + LOOK_MS + "ms 지남 → stopMovement");
                robot.stopMovement();
            }
        };
        main.postDelayed(lookStop, LOOK_MS);
    }

    /**
     * 부른 쪽으로 돈 뒤 바라보기 (서버 robot action look {turn}, SPEC 16.4 — 실험, 실기기 미검증).
     * deg 는 서버 각도(+가 오른쪽, -180~180). "헤이 테미" 뒤 몸이 이미 25도 넘게 돌았으면(런처가 스스로 부른 쪽으로 돈 경우) 돌지 않고 바로 바라본다.
     * 아니면 turnBy → 회전이 끝나면(OnMovementStatusChangedListener turnBy complete/abort, 또는 4초) constraintBeWith → 6초 뒤 멈춤.
     * 진행은 {type:'look_state', status: turning|watching|skipped_turn} 으로 화면에 알린다(화면은 회전이 끝날 때까지 듣기를 미룬다).
     */
    public void lookAt(final int deg) {
        cmd.post(() -> {
            if (!ready || hiddenSkip("lookAt")) return;
            final int token = beginMovement();
            int turn = Math.max(-180, Math.min(180, deg));
            Wake w = lastWake;
            Position p = lastPosition;
            long now = SystemClock.uptimeMillis();
            boolean turnedAlready = false;
            if (w != null && w.yaw != null && p != null && now - w.at <= LOOK_WAKE_FRESH_MS) {
                double moved = yawDeltaDeg(w.yaw, p.getYaw());
                turnedAlready = Math.abs(moved) > LOOK_SELF_TURN_DEG;
                Log.i(TAG, "lookAt(" + deg + "): 깨움 뒤 몸 방향 " + w.yaw + " → " + p.getYaw() + " (" + fmt(moved) + "도, "
                        + (yawLooksLikeDegrees ? "도 단위로 봄" : "라디안으로 봄") + ") 이미 돎=" + turnedAlready);
            } else {
                Log.i(TAG, "lookAt(" + deg + "): 깨움 기록·위치 없음(wake=" + (w != null) + ", pos=" + (p != null) + ") → 그대로 돈다");
            }
            if (turn == 0 || turnedAlready) {
                Log.i(TAG, "lookAt: 돌지 않고 바로 constraintBeWith");
                emit(obj("look_state").put("status", "skipped_turn"));
                startWatching(token);
                return;
            }
            Log.i(TAG, "lookAt: turnBy(" + (SDK_TURN_SIGN * turn) + ") 부호 " + SDK_TURN_SIGN + " (깨움 방향 " + (w == null ? "?" : String.valueOf(w.direction)) + ")");
            lookTurnToken = token;
            lookTurnStartedAt = now;
            lookTurnHadEarlier = lastTurnByAt != 0 && now - lastTurnByAt < LOOK_EARLIER_TURN_MS;
            lookTurnEarlyAbort = false;
            lookTurnStartYaw = p == null ? null : Float.valueOf(p.getYaw());
            lastTurnByAt = now;
            robot.turnBy(SDK_TURN_SIGN * turn, 1.0f);
            emit(obj("look_state").put("status", "turning").put("deg", turn));
            lookTurnTimeout = new Runnable() {
                @Override public void run() {
                    if (lookTurnTimeout != this) return;
                    lookTurnTimeout = null;
                    finishLookTurn(token, LOOK_TURN_TIMEOUT_MS + "ms 지남");
                }
            };
            main.postDelayed(lookTurnTimeout, LOOK_TURN_TIMEOUT_MS);
        });
    }

    /** lookAt 의 회전이 끝났다(완료·중단·시간 초과) → 그 사이 다른 이동 명령이 없었으면 바라보기로 넘어간다. 메인 스레드에서만. */
    private void finishLookTurn(int token, String why) {
        if (lookTurnToken == 0 || lookTurnToken != token) return;
        cancelLookTurn();
        if (token != moveToken || !ready || !visible) {
            Log.i(TAG, "lookAt: 회전 끝(" + why + ") — 그 사이 다른 명령·가려짐이라 바라보기는 하지 않음");
            return;
        }
        Position p = lastPosition;
        Double turned = lookTurnStartYaw == null || p == null ? null : Double.valueOf(yawDeltaDeg(lookTurnStartYaw, p.getYaw()));
        Log.i(TAG, "lookAt: 회전 끝(" + why + ") 실제로 돈 각도=" + (turned == null ? "모름" : fmt(turned) + "도")
                + " 직후 abort=" + lookTurnEarlyAbort + " → constraintBeWith");
        Ev ev = obj("look_state").put("status", "watching");
        if (turned != null) ev.put("turned", Math.round(turned * 10) / 10.0);
        if (lookTurnEarlyAbort) ev.put("early_abort", true);
        emit(ev);
        startWatching(token);
    }

    private void cancelLookTurn() {
        lookTurnToken = 0;
        if (lookTurnTimeout != null) {
            main.removeCallbacks(lookTurnTimeout);
            lookTurnTimeout = null;
        }
    }

    /** 몸 방향이 from 에서 to 로 얼마나 돌았는지(도, -180~180). Position.yaw 단위는 {@link #yawLooksLikeDegrees} 로 추정한다. */
    private double yawDeltaDeg(float from, float to) {
        double d = (double) to - (double) from;
        if (!yawLooksLikeDegrees) d = Math.toDegrees(d);
        d = ((d + 180.0) % 360.0 + 360.0) % 360.0 - 180.0;
        return d;
    }

    /** 제자리 회전 (서버 robot action turn). 0.10.80: turnBy(int degrees, float speed). SDK 의 양수 방향은 실기기 미검증 → SDK_TURN_SIGN. */
    public void turnBy(final int deg) {
        cmd.post(() -> {
            if (!ready || hiddenSkip("turnBy")) return;
            int clamped = Math.max(-360, Math.min(360, deg));
            if (clamped == 0) return;
            beginMovement();
            lastTurnByAt = SystemClock.uptimeMillis();
            robot.turnBy(SDK_TURN_SIGN * clamped, 1.0f);
        });
    }

    /**
     * 앱이 가려진 동안(통화 화면 등, SPEC 15.6)에는 몸을 움직이는 명령을 실행하지 않는다 → true.
     * 위치 리스너가 떼어져 있어 도착·실패를 못 받으면 movingToKey 가 남아 복귀 뒤 듣기가 계속 막히기 때문이다.
     * 웹은 가려진 동안의 이동 명령을 보관했다가 복귀하면 다시 보낸다. 메인 스레드에서만(stop() 과 같은 스레드라 visible 이 일관된다).
     */
    private boolean hiddenSkip(String what) {
        if (visible) return false;
        Log.i(TAG, what + ": 앱이 가려져 있어 실행하지 않음 (background)");
        return true;
    }

    /** 새 이동 명령 시작: look 정지 예약·lookAt 회전 대기·here 위치 확인을 지우고 따라가기 표시를 끈 뒤 새 토큰을 돌려준다. 메인 스레드에서만. */
    private int beginMovement() {
        finishDrive("move", false);   // 부모 방향 조작 중이었으면 새 명령이 이어받는다 (SPEC 26.1)
        if (lookStop != null) {
            main.removeCallbacks(lookStop);
            lookStop = null;
        }
        cancelLookTurn();
        cancelHereWatch();
        following = false;
        return ++moveToken;
    }

    /** 지금 이동(movingToKey)을 버려진 이동으로 기억한다. movingToKey 를 바꾸기 직전에 부른다. */
    private void noteAbandoned() {
        if (movingToKey == null) return;
        abandonedHere = HERE.equals(movingToKey);
        abandonedName = abandonedHere ? null : movingToName;
        abandonedAt = SystemClock.uptimeMillis();
        abandonedWindowMs = ABANDON_WINDOW_MS;
    }

    /**
     * 버려진 예전 이동의 늦은 complete/abort 인지.
     *  - 지금 here 로 가는 중인데 예전 이름 이동의 소식(위치 이름이 같음) → 무시 (here 는 이름 비교를 안 하므로 여기서 거른다).
     *  - 예전 here 이동이 버려졌는데, 지금 이름으로 가는 중이고 위치 이름이 비었거나 다르면, 또는 멈춰서 지금 이동이 없으면 → 무시.
     * 이름 이동끼리는 기존 stale 판정이 처리하므로 여기서 건드리지 않는다. 한 번 거르면 기억을 지운다.
     */
    private boolean isAbandonedEcho(String location, String status) {
        if (!OnGoToLocationStatusChangedListener.COMPLETE.equals(status)
                && !OnGoToLocationStatusChangedListener.ABORT.equals(status)) return false;
        if (abandonedAt == 0 || SystemClock.uptimeMillis() - abandonedAt > abandonedWindowMs) return false;
        String loc = location == null ? "" : location.trim();
        boolean echo = false;
        if (HERE.equals(movingToKey) && abandonedName != null && abandonedName.equalsIgnoreCase(loc)) {
            echo = true;
        } else if (abandonedHere && !HERE.equals(movingToKey)) {
            String cur = movingToName;
            echo = cur == null ? movingToKey == null : (loc.isEmpty() || !cur.equalsIgnoreCase(loc));
        }
        if (echo) clearAbandoned();
        return echo;
    }

    /** 버려진 예전 이동 기억을 지운다 (한 번 걸렀거나, 지금 이동의 complete/abort 를 받았을 때). */
    private void clearAbandoned() {
        abandonedAt = 0;
        abandonedName = null;
        abandonedHere = false;
        abandonedWindowMs = ABANDON_WINDOW_MS;
    }

    private static Position copyOf(Position p) {
        return new Position(p.getX(), p.getY(), p.getYaw(), p.getTiltAngle());
    }

    private static Ev markEvent(boolean ok, Position p) {
        Ev ev = obj("mark").put("ok", ok);
        if (p != null) ev.put("x", (double) p.getX()).put("y", (double) p.getY()).put("yaw", (double) p.getYaw());
        return ev;
    }

    /**
     * 음성 인식 시작. 결과는 Robot.AsrListener.onAsrResult 로 온다 (5th_week RoboTemiListeners 에서 사용 확인).
     * 0.10.80 에서 듣기를 시작시키는 공개 메서드는 wakeup() 과 askQuestion(String) 이다.
     *  - wakeup(): 웨이크워드를 부른 것과 같은 상태로 바로 듣기 시작 (여기서 사용).
     *  - askQuestion(text): text 를 말한 뒤 듣기 시작 (speak 와 분리하려고 쓰지 않음).
     * (미검증) 실기기에서 wakeup() 뒤 onAsrResult 가 우리 앱으로 오는지, 그리고 Temi 자체 NLP 가
     * 먼저 가로채지 않는지는 확인하지 못했다. 가로채면 askQuestion("") 또는 Web Speech API 로 대체한다.
     */
    public void startListening() {
        cmd.post(() -> {
            if (!ready) {
                emit(obj("listen_state").put("on", false).put("reason", "robot_not_ready"));
                return;
            }
            // 2026-11-10 실기기: wakeup() 은 진행 중인 goTo 를 약 0.15초 뒤 abort 시킨다 → 이동 중이면 듣지 않는다.
            // (화면도 이동 중엔 듣기를 요청하지 않지만 이중 안전장치. 도착·실패 뒤 화면이 다시 요청한다.)
            if (movingToKey != null) {
                Log.i(TAG, "이동 중(" + movingToKey + ")이라 듣기 보류");
                emit(obj("listen_state").put("on", false).put("reason", "moving").put("moving", String.valueOf(movingToKey)));
                return;
            }
            if (drive.isOn()) {   // 부모가 조종하는 중 — wakeup 이 움직임을 끊을 수 있다 (SPEC 26.1)
                Log.i(TAG, "부모 조종 중이라 듣기 보류");
                emit(obj("listen_state").put("on", false).put("reason", "moving").put("moving", "drive"));
                return;
            }
            // 앱이 가려진 동안(통화 화면 등, SPEC 15)은 wakeup 하지 않는다: AsrListener 가 떼어져 있고 통화 화면 위에 Temi 듣기가 뜬다
            if (!visible) {
                Log.i(TAG, "앱이 가려져 있어 듣기 보류");
                emit(obj("listen_state").put("on", false).put("reason", "background"));
                return;
            }
            listening = true;
            convActive = false;
            final int token = ++listenToken;
            ownWakeupAt = SystemClock.uptimeMillis(); // 이 직후의 onWakeupWord 는 우리 듣기 시작일 수 있다 → 버린다 (SPEC 16.4)
            robot.wakeup();
            emit(obj("listen_state").put("on", true));
            // 실기기에서 대화 상태 콜백(IDLE)이 오지 않았다 → Temi 가 몇 초 듣고 말없이 끝나는 경우를 시간으로 판단한다
            main.postDelayed(() -> {
                if (!listening || token != listenToken) return;
                listening = false;
                Log.i(TAG, "듣기 시간 초과 → ended");
                emit(obj("listen_state").put("on", false).put("reason", "ended"));
            }, LISTEN_TIMEOUT_MS);
        });
    }

    /** 듣기 중지. finishConversation() 은 0.10.80 Robot 에 존재(미검증: 대화 레이어 닫힘 여부). */
    public void stopListening() {
        cmd.post(() -> {
            listening = false;
            listenToken++;
            if (!ready) return;
            if (!visible) {
                // 가려진 뒤 실행됨: stop() 이 듣던 대화를 이미 닫았다 → 통화 화면 위에서 finishConversation 을 부르지 않는다
                emit(obj("listen_state").put("on", false).put("reason", "background"));
                return;
            }
            try {
                robot.finishConversation();
            } catch (Exception e) {
                Log.w(TAG, "finishConversation 실패: " + e);
            }
            emit(obj("listen_state").put("on", false));
        });
    }

    /** Temi 에 저장된 위치 목록(실제 이름). 로봇 미준비면 빈 목록. */
    public List<String> getSavedLocations() {
        if (!ready) return java.util.Collections.emptyList();
        try {
            return robot.getLocations();
        } catch (Exception e) {
            Log.w(TAG, "getLocations 실패: " + e);
            return java.util.Collections.emptyList();
        }
    }

    // ---------- SPEC 15 실제 영상통화 (텔레프레즌스) ----------

    /**
     * Activity.onCreate 에서 한 번. 걸려 오는 통화 이벤트(OnTelepresenceEventChangedListener)는 앱이 살아 있는 동안 받는다 —
     * 통화 화면이 앱을 덮어 onStop 이 되어도 떼지 않는다(SPEC 15.6).
     */
    public void attachCallListeners() {
        if (callEventsAttached) return;
        callEventsAttached = true;
        robot.addOnTelepresenceEventChangedListener(callEventListener);
        Log.i(TAG, "telepresence: 이벤트 리스너 붙임");
    }

    /** Activity.onDestroy 에서. 이벤트 리스너와 아직 남은 통화별 상태 리스너를 모두 뗀다. */
    public void detachCallListeners() {
        if (callEventsAttached) {
            robot.removeOnTelepresenceEventChangedListener(callEventListener);
            callEventsAttached = false;
        }
        synchronized (callListeners) {
            for (OnTelepresenceStatusChangedListener l : callListeners.values()) robot.removeOnTelepresenceStatusChangedListener(l);
            callListeners.clear();
        }
        callMain.removeCallbacksAndMessages(null);
        Log.i(TAG, "telepresence: 리스너 모두 뗌");
    }

    /**
     * 이 로봇에 등록된 temi 연락처 JSON 문자열 [{name, role, admin}] (SPEC 15.2·15.6).
     * 관리자(getAdminInfo) 먼저, 그다음 getAllContact. 이름이 겹치면 하나로(관리자 쪽을 남김). userId 는 앱 밖으로 내보내지 않는다.
     * 로봇 미준비면 "[]". JS 브리지 스레드에서 바로 부른다(AIDL 호출, SDK 가 RemoteException 을 잡고 빈 값/ null 을 돌려줌).
     */
    public String getContactsJson() {
        JSONArray out = new JSONArray();
        if (!ready) {
            Log.i(TAG, "getContacts: 로봇 미준비 → []");
            return out.toString();
        }
        UserInfo admin = safeAdmin();
        List<UserInfo> all = allContacts(admin);
        List<String> seen = new ArrayList<>();
        for (UserInfo u : all) {
            String name = nameOf(u);
            String key = name.toLowerCase(Locale.ROOT);
            if (name.isEmpty() || seen.contains(key)) continue;
            seen.add(key);
            boolean isAdmin = isSameUser(u, admin) || (admin == null && u.getRole() == 0);
            try {
                JSONObject o = new JSONObject();
                o.put("name", name);
                o.put("role", u.getRole());
                o.put("admin", isAdmin);
                out.put(o);
            } catch (JSONException ignored) {
            }
        }
        Log.i(TAG, "getContacts: " + out.length() + "명 (관리자 " + (admin != null ? "있음" : "없음") + ")");
        return out.toString();
    }

    /**
     * 영상통화 걸기 (SPEC 15.3·15.6). contact: "admin"(로봇 관리자) | temi 연락처 이름(같은 이름 → 포함하는 이름 → userId 같음 순).
     * label 은 로그용("엄마"/"아빠"). 결과 {ok, session, name, reason}: reason no_contact(못 찾음·userId 없음) / not_ready / error(예외) /
     * no_session(0.7: SDK 가 빈 세션을 줌 — 걸렸을 수도 있어 10초 동안 OUTGOING 이벤트를 기다린다, {@link #sessionLateUntil}).
     * 성공하면 그 세션의 상태 리스너를 붙인다. JS 브리지 스레드에서 동기로 부른다(결과를 바로 돌려줘야 하므로).
     */
    public JSONObject startCall(String contact, String label) {
        String q = contact == null ? "" : contact.trim();
        Log.i(TAG, "startCall: contact=" + q + " label=" + label + " ready=" + ready);
        if (q.isEmpty()) return callResult(false, null, null, "no_contact");
        if (!ready) return callResult(false, null, null, "not_ready");
        UserInfo target;
        try {
            target = findContact(q);
        } catch (Exception e) {
            Log.w(TAG, "startCall: 연락처 조회 실패 " + e);
            return callResult(false, null, null, "error");
        }
        String userId = target == null ? null : target.getUserId();
        if (target == null || userId == null || userId.trim().isEmpty()) {
            Log.w(TAG, "startCall: 연락처 없음 contact=" + q);
            return callResult(false, null, null, "no_contact");
        }
        String name = nameOf(target);
        String display = !name.isEmpty() ? name : (label != null && !label.trim().isEmpty() ? label.trim() : "temi");
        String session;
        sessionLateUntil = DIALING;
        try {
            session = robot.startTelepresence(display, userId);   // Platform.MOBILE 기본 (SDK 0.10.80)
        } catch (Exception e) {
            sessionLateUntil = 0;
            Log.w(TAG, "startTelepresence 예외: " + e);
            return callResult(false, null, name, "error");
        }
        Log.i(TAG, "startTelepresence(" + display + ", " + mask(userId) + ") → session=" + session);
        if (session == null || session.trim().isEmpty()) {
            // SDK 는 서비스가 없거나 RemoteException 이면 "" 를 돌려준다. 하지만 걸렸는데 세션만 안 온 경우가 있었다 → 이벤트를 잠깐 기다린다
            synchronized (callListeners) {      // 부르는 동안 adoptLateSession 이 이미 이어받았으면(0) 다시 기다리지 않는다
                if (sessionLateUntil == DIALING) sessionLateUntil = SystemClock.uptimeMillis() + SESSION_LATE_MS;
            }
            return callResult(false, null, name, "no_session");
        }
        sessionLateUntil = 0;
        lastCallStartAt = SystemClock.uptimeMillis();
        boolean watched;
        synchronized (callListeners) {
            watched = callListeners.containsKey(session);     // 부르는 동안 온 이벤트로 이미 붙였다 — 떼고 다시 붙이는 사이의 소식을 놓치지 않게 둔다
        }
        if (!watched) watchSession(session);
        return callResult(true, session, name, null);
    }

    /** 이 세션의 상태 리스너를 붙인다. SDK 는 세션 id 가 같은 리스너에만 콜백을 준다(바이트코드 확인). */
    private void watchSession(final String session) {
        OnTelepresenceStatusChangedListener l = new OnTelepresenceStatusChangedListener(session) {
            @Override
            public void onTelepresenceStatusChanged(CallState callState) {
                onCallStatus(this, callState);
            }
        };
        synchronized (callListeners) {
            OnTelepresenceStatusChangedListener old = callListeners.remove(session);
            if (old != null) robot.removeOnTelepresenceStatusChangedListener(old);
            // 끝 소식이 오지 않은 예전 세션이 쌓이지 않게 오래된 것부터 뗀다
            Iterator<Map.Entry<String, OnTelepresenceStatusChangedListener>> it = callListeners.entrySet().iterator();
            while (callListeners.size() >= MAX_CALL_LISTENERS && it.hasNext()) {
                Map.Entry<String, OnTelepresenceStatusChangedListener> e = it.next();
                Log.i(TAG, "telepresence: 오래된 세션 리스너 뗌 " + e.getKey());
                robot.removeOnTelepresenceStatusChangedListener(e.getValue());
                it.remove();
            }
            callListeners.put(session, l);
        }
        robot.addOnTelepresenceStatusChangedListener(l);
        Log.i(TAG, "telepresence: 상태 리스너 붙임 session=" + session);
    }

    /** 우리가 건 통화의 상태 (SDK 메인 Looper). STARTED=상대가 받음, DECLINED=거절, ENDED=끝(받기 전이면 부재). */
    private void onCallStatus(OnTelepresenceStatusChangedListener l, CallState cs) {
        String session = cs == null ? null : cs.getSessionId();
        CallState.State st = cs == null ? null : cs.getState();
        if (session == null || session.isEmpty()) session = l.getSessionId();
        Log.i(TAG, "telepresence status: session=" + session + " state=" + st + " (" + cs + ")");
        if (st == null) return;
        emitCall(obj("call_state").put("session", session).put("state", st.name()));
        if (st == CallState.State.DECLINED || st == CallState.State.ENDED) {
            synchronized (callListeners) {
                callListeners.remove(l.getSessionId());
            }
            robot.removeOnTelepresenceStatusChangedListener(l);
            Log.i(TAG, "telepresence: 상태 리스너 뗌 session=" + session);
            scheduleBringBack();
        }
    }

    /** 텔레프레즌스 이벤트 (걸려 오는 통화 포함). 앱이 가려져 있어도 받는다. */
    private void onCallEvent(CallEventModel ev) {
        if (ev == null) return;
        String dir = ev.getType() == CallEventModel.TYPE_INCOMING ? "incoming" : ev.getType() == CallEventModel.TYPE_OUTGOING ? "outgoing" : ("type" + ev.getType());
        String st = ev.getState() == CallEventModel.STATE_STARTED ? "started" : ev.getState() == CallEventModel.STATE_ENDED ? "ended" : ("state" + ev.getState());
        Log.i(TAG, "telepresence event: session=" + ev.getSessionId() + " dir=" + dir + " state=" + st + " (" + ev + ")");
        if ("incoming".equals(dir)) {
            if ("started".equals(st)) incomingActive = true;
            else if ("ended".equals(st)) incomingActive = false;
        } else if ("outgoing".equals(dir) && "started".equals(st)) {
            adoptLateSession(ev.getSessionId());
        }
        emitCall(obj("call_event").put("session", ev.getSessionId() == null ? "" : ev.getSessionId()).put("dir", dir).put("state", st));
        if ("incoming".equals(dir) && "ended".equals(st)) scheduleBringBack();
    }

    /** 세션 없이 돌아온 startCall 의 통화가 실제로 걸렸다(OUTGOING 시작 이벤트) → 그 세션의 상태를 듣는다. 화면에는 call_event 로 알린다. */
    private void adoptLateSession(String session) {
        if (session == null || session.trim().isEmpty() || SystemClock.uptimeMillis() > sessionLateUntil) return;
        synchronized (callListeners) {
            sessionLateUntil = 0;
            if (callListeners.containsKey(session)) return;
        }
        Log.i(TAG, "telepresence: 늦게 온 세션을 우리 통화로 봄 " + session);
        lastCallStartAt = SystemClock.uptimeMillis();
        watchSession(session);
    }

    /**
     * 통화가 끝난 뒤 잠시 기다려도 다음 통화가 시작되지 않았고(아빠에게 걸기 등) 앱이 아직 가려져 있으면 앱을 다시 앞으로 가져온다.
     * Temi 런처가 통화 뒤 우리 앱으로 돌아오는지 홈으로 가는지 실기기 미검증이라 넣은 안전장치(돌아오면 아무것도 안 함).
     */
    private void scheduleBringBack() {
        final long endedAt = SystemClock.uptimeMillis();
        callMain.postDelayed(() -> {
            if (visible || incomingActive || lastCallStartAt > endedAt) return;
            if (activity instanceof MainActivity) {
                Log.i(TAG, "통화가 끝났는데 앱이 가려져 있음 → 앱을 앞으로");
                ((MainActivity) activity).bringBackAfterCall();
            }
        }, BRING_BACK_DELAY_MS);
    }

    private UserInfo safeAdmin() {
        try {
            return robot.getAdminInfo();
        } catch (Exception e) {
            Log.w(TAG, "getAdminInfo 실패: " + e);
            return null;
        }
    }

    /** 관리자 + 연락처 목록(관리자 먼저). */
    private List<UserInfo> allContacts(UserInfo admin) {
        List<UserInfo> all = new ArrayList<>();
        if (admin != null) all.add(admin);
        try {
            List<UserInfo> list = robot.getAllContact();
            if (list != null) for (UserInfo u : list) if (u != null) all.add(u);
        } catch (Exception e) {
            Log.w(TAG, "getAllContact 실패: " + e);
        }
        return all;
    }

    /** SPEC 15.6: admin → 관리자, 아니면 이름 같음 → 이름 포함 → userId 같음 순. */
    private UserInfo findContact(String q) {
        UserInfo admin = safeAdmin();
        if ("admin".equalsIgnoreCase(q)) return admin;
        List<UserInfo> all = allContacts(admin);
        for (UserInfo u : all) if (nameOf(u).equalsIgnoreCase(q)) return u;
        String ql = q.toLowerCase(Locale.ROOT);
        for (UserInfo u : all) {
            String n = nameOf(u).toLowerCase(Locale.ROOT);
            if (!n.isEmpty() && n.contains(ql)) return u;
        }
        for (UserInfo u : all) if (q.equals(u.getUserId())) return u;
        return null;
    }

    private static String nameOf(UserInfo u) {
        String n = u == null ? null : u.getName();
        return n == null ? "" : n.trim();
    }

    private static boolean isSameUser(UserInfo a, UserInfo b) {
        return a != null && b != null && a.getUserId() != null && a.getUserId().equals(b.getUserId());
    }

    /** 로그에 userId 전체를 남기지 않는다. */
    private static String mask(String id) {
        if (id == null) return "null";
        return id.length() <= 4 ? "****" : id.substring(0, 4) + "…(" + id.length() + ")";
    }

    private static JSONObject callResult(boolean ok, String session, String name, String reason) {
        Ev r = new Ev().put("ok", ok);
        if (session != null) r.put("session", session);
        if (name != null) r.put("name", name);
        if (reason != null) r.put("reason", reason);
        Log.i(TAG, "startCall 결과 " + r.o);
        return r.o;
    }

    // ---------- Temi 콜백 → JSON 이벤트 ----------

    @Override
    public void onGoToLocationStatusChanged(String location, String status, int descriptionId, String description) {
        Log.i(TAG, "goTo status=" + status + " location=" + location + " desc=" + description + " moving=" + movingToKey);
        if (isAbandonedEcho(location, status)) {
            Log.i(TAG, "버려진 예전 이동(" + location + ") " + status + " 무시 — 지금 " + movingToKey);
            return;
        }
        String key = movingToKey != null ? movingToKey : locations.keyOf(location);
        // 이동 중에 목적지를 바꾸면(바구니 안내 SPEC 11) 예전 이동의 ABORT/COMPLETE 가 새 목적지 키로 잘못 보고될 수 있다
        // → Temi 가 알려 준 위치 이름이 지금 가는 곳과 다르면 예전 이동의 소식으로 보고 무시한다.
        String expect = movingToName;
        boolean stale = expect != null && location != null && !location.trim().isEmpty()
                && !expect.equalsIgnoreCase(location.trim());
        if (stale && (OnGoToLocationStatusChangedListener.COMPLETE.equals(status)
                || OnGoToLocationStatusChangedListener.ABORT.equals(status))) {
            Log.i(TAG, "예전 이동(" + location + ") " + status + " 무시 — 지금 목적지 " + expect);
            return;
        }
        switch (status) {
            case OnGoToLocationStatusChangedListener.COMPLETE:
                cancelHereWatch(); // 상태 콜백이 먼저 왔다 → 위치로는 다시 보고하지 않는다 (한 이동에 도착 한 번)
                movingToKey = null;
                movingToName = null;
                clearAbandoned(); // 지금 이동의 결과를 받았다 → 버려진 이동 기억이 이 뒤의 진짜 도착을 거르지 않게
                emit(obj("arrived").put("location", key));
                break;
            case OnGoToLocationStatusChangedListener.ABORT: {
                // here 로 가던 중의 abort 가 저장 위치 0.30 m 안에서 오면 도착으로 본다 (SPEC 16.5: 다 와서 멈춘 것)
                double d = HERE.equals(movingToKey) ? distanceToHere() : -1;
                boolean nearHere = d >= 0 && d <= HERE_ARRIVE_RADIUS_M;
                cancelHereWatch();
                movingToKey = null;
                movingToName = null;
                clearAbandoned();
                if (nearHere) {
                    Log.i(TAG, "here: abort 가 저장 위치 " + fmt(d) + "m 안에서 옴 → 도착으로 봄");
                    emit(obj("arrived").put("location", HERE).put("by", "position").put("dist", Math.round(d * 100) / 100.0));
                } else {
                    emit(obj("failed").put("location", key).put("reason", description != null ? description : "abort"));
                }
                break;
            }
            default:
                // start / calculating / going / reposing → 진행 상태만 알림
                emit(obj("goto_status").put("location", key).put("status", status));
        }
    }

    /** 위치 콜백(메인 스레드). 마지막 위치를 기억하고, markHere 가 기다리던 중이면 이 위치를 저장한다. */
    @Override
    public void onCurrentPositionChanged(Position position) {
        if (position == null) return;
        Position p = copyOf(position);
        lastPosition = p;
        if (!yawLooksLikeDegrees && Math.abs(p.getYaw()) > 2 * Math.PI + 0.3) {
            yawLooksLikeDegrees = true;
            Log.i(TAG, "Position.yaw=" + p.getYaw() + " → 2π 보다 크다: 도(degree) 단위로 본다");
        }
        if (HERE.equals(movingToKey)) checkHereArrival("position");
        if (markPending && SystemClock.uptimeMillis() - markPendingAt > MARK_LATE_MS) {
            markPending = false;
            Log.w(TAG, "markHere: 위치가 " + MARK_LATE_MS + "ms 넘게 늦게 옴 → 저장 안 함 (돌아오기는 no_position 실패)");
            emit(obj("mark").put("ok", false).put("reason", "late_position"));
        } else if (markPending) {
            markPending = false;
            mark = p;
            Log.i(TAG, "markHere(늦게): " + p);
            emit(markEvent(true, p).put("late", true));
        }
    }

    /** beWithMe 상태 (start/calculating/search/track/obstacle detected/abort). 로그용으로 화면에 넘긴다. */
    @Override
    public void onBeWithMeStatusChanged(String status) {
        Log.i(TAG, "beWithMe status=" + status);
        if (OnBeWithMeStatusChangedListener.ABORT.equals(status)) following = false;
        emit(obj("follow_state").put("status", status == null ? "" : status));
    }

    /** constraintBeWith(look) 켜짐/꺼짐. 로그만 남긴다. */
    @Override
    public void onConstraintBeWithStatusChanged(boolean isConstraint) {
        Log.i(TAG, "constraintBeWith=" + isConstraint);
    }

    /**
     * "헤이 테미"가 들림 (SPEC 16.4). direction 은 SDK 가 주는 방향(도) 그대로 — 기준(정면이 0 인지)·부호는 실기기 미확인이라 서버가 해석한다(env LOOK_DIR_SIGN).
     * 우리가 wakeup() 을 부른 직후 1.5초 안의 콜백은 우리 듣기 시작일 수 있어 버린다. 그 밖엔 방향과 그때 몸 방향을 기억하고 화면에 넘긴다.
     */
    @Override
    public void onWakeupWord(String wakeupWord, int direction) {
        long now = SystemClock.uptimeMillis();
        long sinceOwn = ownWakeupAt == 0 ? -1 : now - ownWakeupAt;
        if (sinceOwn >= 0 && sinceOwn < OWN_WAKEUP_IGNORE_MS) {
            Log.i(TAG, "wakeup word=" + wakeupWord + " direction=" + direction + " — 우리 wakeup() " + sinceOwn + "ms 뒤라 버림");
            return;
        }
        Position p = lastPosition;
        Float yaw = p == null ? null : Float.valueOf(p.getYaw());
        lastWake = new Wake(direction, yaw, now);
        Log.i(TAG, "wakeup word=" + wakeupWord + " direction=" + direction + " yaw=" + yaw + " (우리 wakeup 뒤 " + sinceOwn + "ms)");
        emit(obj("wake").put("direction", direction).put("yaw", yaw == null ? JSONObject.NULL : (Object) Double.valueOf(yaw)));
    }

    /** skidJoy·turnBy 진행 상태. lookAt 이 회전(turnBy)의 complete/abort 를 기다리는 중이면 바라보기로 넘어간다. 그 밖엔 로그만. */
    @Override
    public void onMovementStatusChanged(String type, String status) {
        if (OnMovementStatusChangedListener.TYPE_SKID_JOY.equals(type) && drive.isOn()) {
            // 조종 중에는 100 ms 마다 되풀이되므로 장애물 소식만 한 번 알린다
            if (OnMovementStatusChangedListener.STATUS_OBSTACLE_DETECTED.equals(status) && !driveObstacleSent) {
                driveObstacleSent = true;
                Log.i(TAG, "drive: 장애물 감지됨 (SDK 상태)");
                emit(obj("drive_state").put("on", true).put("status", "obstacle"));
            }
            return;
        }
        Log.i(TAG, "movement type=" + type + " status=" + status + " lookTurn=" + lookTurnToken);
        if (lookTurnToken == 0 || !OnMovementStatusChangedListener.TYPE_TURN_BY.equals(type)) return;
        boolean complete = OnMovementStatusChangedListener.STATUS_COMPLETE.equals(status);
        boolean abort = OnMovementStatusChangedListener.STATUS_ABORT.equals(status);
        if (!complete && !abort) return;
        long sinceTurn = SystemClock.uptimeMillis() - lookTurnStartedAt;
        if (abort && sinceTurn < LOOK_TURN_ABORT_GRACE_MS) {
            if (lookTurnHadEarlier) {
                Log.i(TAG, "lookAt: turnBy 직후(" + sinceTurn + "ms)의 abort 는 앞 회전의 것일 수 있어 무시");
            } else {
                // 앞선 회전이 없었다 → 방금 시작한 이 회전이 끊겼을 수 있다(듣기 wakeup·대화 종료 등). 다시 돌면 지나치게 돌 수 있어
                // (런처가 스스로 돌던 중이었을 수도 있다 — 실기기 미확인) 지금처럼 기다리고, watching 에 early_abort 로 알려 다음 시험에서 확인한다.
                lookTurnEarlyAbort = true;
                Log.w(TAG, "lookAt: 앞선 회전이 없는데 turnBy " + sinceTurn + "ms 뒤 abort — 이 회전이 끊겼을 수 있다 (기다림, look_state early_abort 로 알림)");
            }
            return;
        }
        finishLookTurn(lookTurnToken, "turnBy " + status);
    }

    @Override
    public void onTtsStatusChanged(TtsRequest ttsRequest) {
        TtsRequest.Status st = ttsRequest.getStatus();
        if (!pendingTts.contains(ttsRequest.getId())) return; // 우리 요청이 아니면 무시
        if (st == TtsRequest.Status.COMPLETED || st == TtsRequest.Status.ERROR
                || st == TtsRequest.Status.CANCELED || st == TtsRequest.Status.NOT_ALLOWED) {
            pendingTts.remove(ttsRequest.getId());
            emit(obj("tts_done").put("status", st.name().toLowerCase()));
        }
    }

    @Override
    public void onAsrResult(String text) {
        Log.i(TAG, "ASR: " + text);
        lastAsrAt = System.currentTimeMillis();
        emit(obj("asr").put("text", text == null ? "" : text));
        // 2026-11-10 실기기: "Hey temi" 로 시작한 말(우리가 wakeup 하지 않은 경우)도 onAsrResult 로 오지만,
        // 대화를 닫지 않으면 약 4초 뒤 Temi 자체 비서가 이어서 대답했다 → 듣기 상태와 상관없이 항상 바로 닫는다.
        listening = false;
        listenToken++;
        try {
            robot.finishConversation();
        } catch (Exception e) {
            Log.w(TAG, "finishConversation 실패: " + e);
        }
    }

    /**
     * Temi 대화 상태(IDLE 0, LISTENING 1, THINKING 2, SPEAKING 3). 2026-11-10 실기기: wakeup() 뒤 약 5초 듣고 IDLE 로 돌아오는데
     * 화면은 이를 몰라 계속 "듣는 중"으로 남았다 → 듣기 중 IDLE 이 오면 listen_state off(reason ended)를 보내 화면이 다시 듣게 한다.
     * THINKING 의 text 는 Temi 가 알아들은 말일 수 있다 → onAsrResult 가 0.5초 안에 안 오면 그 글자를 asr 로 대신 보낸다(미검증).
     */
    @Override
    public void onConversationStatusChanged(int status, String text) {
        Log.i(TAG, "conversation status=" + status + " text=" + text + " listening=" + listening);
        if (status == OnConversationStatusChangedListener.LISTENING || status == OnConversationStatusChangedListener.THINKING) {
            convActive = true;
        }
        if (status == OnConversationStatusChangedListener.THINKING && listening && text != null && !text.trim().isEmpty()) {
            final String heard = text.trim();
            final long askedAt = System.currentTimeMillis();
            main.postDelayed(() -> {
                if (lastAsrAt >= askedAt) return; // onAsrResult 가 이미 보냄
                Log.i(TAG, "ASR(대화 상태로 대체): " + heard);
                lastAsrAt = System.currentTimeMillis();
                emit(obj("asr").put("text", heard).put("source", "conversation"));
                if (listening) {
                    listening = false;
                    try {
                        robot.finishConversation();
                    } catch (Exception e) {
                        Log.w(TAG, "finishConversation 실패: " + e);
                    }
                }
            }, 500);
            return;
        }
        if (status == OnConversationStatusChangedListener.IDLE && listening && convActive) {
            listening = false;
            convActive = false;
            emit(obj("listen_state").put("on", false).put("reason", "ended"));
        }
    }

    @Override
    public void onDetectionStateChanged(int state) {
        // DETECTED=2, LOST=1, IDLE=0 (AAR 상수 확인)
        boolean present = state == OnDetectionStateChangedListener.DETECTED;
        Log.i(TAG, "detection state=" + state);
        emit(obj("person").put("present", present).put("state", state).put("detection", true));
    }

    /** 감지된 사람의 각도·거리 (감지 모드가 켜졌을 때). 지금은 기록만 — "날 봐" 방향에 쓸 수 있는지 보려고. */
    @Override
    public void onDetectionDataChanged(com.robotemi.sdk.model.DetectionData data) {
        if (data == null) return;
        Log.i(TAG, "detection data detected=" + data.isDetected() + " angle=" + data.getAngle() + " distance=" + data.getDistance());
    }

    // ---------- 유틸 ----------

    /** JSONObject.put 의 checked 예외 없이 체이닝하려고 쓰는 작은 빌더. */
    static final class Ev {
        final JSONObject o = new JSONObject();
        Ev() { }
        Ev(String type) { put("type", type); }
        Ev put(String k, Object v) {
            try { o.put(k, v); } catch (JSONException ignored) { }
            return this;
        }
    }

    private static Ev obj(String type) {
        return new Ev(type);
    }

    private void emit(Ev ev) {
        events.post(() -> sink.onTemiEvent(ev.o));
    }

    /** 통화 이벤트는 stop() 이 지우지 않는 별도 Handler 로 보낸다 (통화 화면이 뜨며 onStop 이 되는 순간에도 웹에 닿게). */
    private void emitCall(Ev ev) {
        callMain.post(() -> sink.onTemiEvent(ev.o));
    }
}
