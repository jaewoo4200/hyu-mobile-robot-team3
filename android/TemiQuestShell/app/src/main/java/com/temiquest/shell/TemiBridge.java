package com.temiquest.shell;

import android.webkit.JavascriptInterface;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.List;

/**
 * WebView 에 window.TemiBridge 로 노출되는 JS 브리지 (SPEC 6절 "브리지(window.TemiBridge)").
 * 모든 메서드는 WebView 의 JS 스레드에서 호출되므로, 로봇 명령은 TemiController 가 메인 스레드로 넘긴다.
 *
 * JS 쪽 사용 예:
 *   TemiBridge.speak("어서 와, 지우야!");
 *   TemiBridge.goTo("toy_box_side");           // SPEC 4.1 위치 키
 *   window.onTemiEvent = ev => { if (ev.type === 'arrived') client.cmd('robot_arrived', {location: ev.location}); };
 */
public final class TemiBridge {
    private final TemiController temi;
    private final LocationMap locations;
    private final MainActivity activity;

    public TemiBridge(MainActivity activity, TemiController temi, LocationMap locations) {
        this.activity = activity;
        this.temi = temi;
        this.locations = locations;
    }

    /** 브리지 존재 확인용. 화면 코드가 typeof TemiBridge.version === 'function' 으로 확인할 수 있다. */
    @JavascriptInterface
    public String version() {
        return "temi-quest-shell/0.7 sdk/0.10.80";
    }

    // ---------- SPEC 26.1 부모 방향 조작 (0.7) ----------

    /**
     * 부모 앱 방향 버튼을 누르는 동안 되풀이해서 부른다. dir = forward|back|left|right (속도는 앱이 느리게 묶는다).
     * 새 호출이 500 ms 없으면 화면과 상관없이 앱이 스스로 멈춘다. 시작·끝은 {type:'drive_state', on, reason} 이벤트.
     */
    @JavascriptInterface
    public void drive(String dir) {
        temi.drive(dir);
    }

    /** 방향 버튼을 뗐다 → 바로 멈춤. 조종 중이 아니면 아무것도 하지 않는다. */
    @JavascriptInterface
    public void driveStop() {
        temi.driveStop();
    }

    // ---------- SPEC 23.3 배터리 (0.6) ----------

    /**
     * 지금 Temi 배터리 JSON 문자열 {"level":0~100,"charging":bool}, 모르면(로봇 미준비·SDK 오류) "null".
     * 값이 바뀌면 {type:'battery', level, charging} 이벤트도 온다(같은 값 반복은 거름) — 화면을 다시 불러온 직후 지금 값을 읽을 때 쓴다.
     */
    @JavascriptInterface
    public String getBattery() {
        return temi.getBatteryJson();
    }

    // ---------- SPEC 15 실제 영상통화 (Temi 텔레프레즌스) ----------

    /**
     * 이 로봇에 등록된 temi 연락처 JSON 문자열 [{"name","role","admin"}] (관리자 먼저, 이름이 겹치면 하나로).
     * userId 는 넘기지 않는다. 로봇 미준비면 "[]". 화면은 이 목록을 temi cmd call_contacts 로 서버에 알린다(SPEC 15.2).
     */
    @JavascriptInterface
    public String getContacts() {
        return temi.getContactsJson();
    }

    /**
     * 영상통화 걸기. contact = "admin" | temi 연락처 이름, label = "엄마"/"아빠"(로그용).
     * 반환 JSON 문자열 {"ok", "session"?, "name"?, "reason"?} (reason: no_contact | not_ready | error | no_session).
     * no_session(0.7): SDK 가 빈 세션을 줬다 — 실제로 걸렸으면 곧 {type:'call_event', dir:'outgoing', state:'started', session} 이 온다.
     * 이후 상태는 {type:'call_state', session, state:'STARTED'|'DECLINED'|'ENDED'} 이벤트로 온다.
     */
    @JavascriptInterface
    public String startCall(String contact, String label) {
        return temi.startCall(contact, label).toString();
    }

    /** 로봇 준비 여부. 에뮬레이터·일반 태블릿에서는 항상 false. */
    @JavascriptInterface
    public boolean isReady() {
        return temi.isReady();
    }

    /** TTS. 완료되면 {type:'tts_done'} 이벤트. */
    @JavascriptInterface
    public void speak(String text) {
        temi.speak(text);
    }

    /** SPEC 위치 키로 이동. 완료 {type:'arrived',location} / 실패 {type:'failed',location,reason}. 앱이 가려진 동안은 이동하지 않고 reason 'background'. */
    @JavascriptInterface
    public void goTo(String locationKey) {
        temi.goTo(locationKey);
    }

    /** 머리 기울기(도). */
    @JavascriptInterface
    public void tiltAngle(int deg) {
        temi.tiltAngle(deg);
    }

    /** 이동 중단. */
    @JavascriptInterface
    public void stopMovement() {
        temi.stopMovement();
    }

    /** 한 걸음 물러남 (SPEC robot action "backoff", 때림 대응 1단계). */
    @JavascriptInterface
    public void backoff() {
        temi.backoff();
    }

    // ---------- SPEC 12.5 말로 시키기 ----------

    /** 지금 위치를 "아까 그 자리"로 저장. 결과 {type:'mark', ok, reason?, pending?}. */
    @JavascriptInterface
    public void markHere() {
        temi.markHere();
    }

    /** 저장 위치로 이동. 완료 {type:'arrived',location:'here'} / 실패 {type:'failed',location:'here',reason} (저장 위치 없음 reason:'no_position'). */
    @JavascriptInterface
    public void goToMark() {
        temi.goToMark();
    }

    /** 따라오기(Temi beWithMe). 멈춤은 stopMovement(). 상태 {type:'follow_state',status}. */
    @JavascriptInterface
    public void beWithMe() {
        temi.beWithMe();
    }

    /** 바라보기(constraintBeWith). 6초 뒤 스스로 멈춘다(그 사이 다른 이동 명령이 오면 그 명령을 따른다). */
    @JavascriptInterface
    public void look() {
        temi.look();
    }

    /**
     * (0.5, SPEC 16.4) 부른 쪽으로 돈 뒤 바라보기. deg = 서버 각도(+가 오른쪽, -180~180).
     * "헤이 테미" 뒤 몸이 이미 25도 넘게 돌았으면 돌지 않고, 아니면 turnBy → 회전이 끝나면(또는 4초) constraintBeWith → 6초 뒤 멈춤.
     * 진행 {type:'look_state', status:'turning'|'watching'|'skipped_turn'}. 실기기 미검증.
     */
    @JavascriptInterface
    public void lookAt(int deg) {
        temi.lookAt(deg);
    }

    /** 제자리 회전(도, -360~360). */
    @JavascriptInterface
    public void turnBy(int deg) {
        temi.turnBy(deg);
    }

    /** Temi ASR 듣기 시작. 결과 {type:'asr',text}. */
    @JavascriptInterface
    public void startListening() {
        temi.startListening();
    }

    @JavascriptInterface
    public void stopListening() {
        temi.stopListening();
    }

    /**
     * 위치 정보 JSON 문자열:
     * {"map":{"home_base":"홈베이스",...}, "saved":["홈베이스", ...]}
     * map = locations.json 매핑, saved = Temi 지도에 실제 저장된 이름(로봇 미준비면 빈 배열).
     */
    @JavascriptInterface
    public String getLocations() {
        JSONObject out = new JSONObject();
        try {
            out.put("map", locations.toJson());
            List<String> saved = temi.getSavedLocations();
            out.put("saved", new JSONArray(saved));
        } catch (Exception ignored) {
        }
        return out.toString();
    }

    /**
     * 서버 주소 저장 후 /temi/?bridge=1 로 다시 로드.
     * 현재 페이지가 서버 origin(또는 앱 내장 안내 페이지)일 때만 적용된다. 적용되면 true.
     */
    @JavascriptInterface
    public boolean setServerUrl(String url) {
        return activity.setServerUrlFromPage(url);
    }

    /** 현재 저장된 서버 주소. */
    @JavascriptInterface
    public String getServerUrl() {
        return activity.getServerUrl();
    }
}
