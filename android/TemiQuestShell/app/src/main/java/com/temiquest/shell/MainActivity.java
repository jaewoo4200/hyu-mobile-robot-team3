package com.temiquest.shell;

import android.Manifest;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.util.Log;
import android.view.View;
import android.view.WindowManager;
import android.webkit.ConsoleMessage;
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.Toast;

import androidx.annotation.NonNull;
import androidx.appcompat.app.AlertDialog;
import androidx.appcompat.app.AppCompatActivity;
import androidx.core.app.ActivityCompat;
import androidx.core.content.ContextCompat;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;

/**
 * 하원 퀘스트 Temi · WebView 래퍼.
 * 서버의 /temi/?bridge=1 페이지를 전체 화면으로 띄우고, window.TemiBridge 로 로봇 명령을,
 * window.onTemiEvent(json) 으로 로봇 콜백을 주고받는다.
 */
public class MainActivity extends AppCompatActivity implements TemiController.EventSink {
    private static final String TAG = "TemiQuestShell";
    private static final String PREFS = "temi_quest_shell";
    private static final String KEY_SERVER_URL = "server_url";
    public static final String DEFAULT_SERVER_URL = "http://192.168.0.10:8000";
    private static final String TEMI_PATH = "/temi/?bridge=1";
    private static final int REQ_PERMISSIONS = 1001;

    private WebView webView;
    private TemiController temi;
    private LocationMap locations;
    private SharedPreferences prefs;
    /** 메인 프레임에 마지막으로 실린 URL. JS 스레드(브리지)에서 origin 검사를 하려고 따로 보관한다. */
    private volatile String currentPageUrl = "";
    /** onDestroy 뒤 늦게 오는 이벤트(통화 등)를 버리려고. */
    private volatile boolean destroyed = false;
    /** onStart~onStop 사이(화면에 보임). 통화 뒤 앱을 앞으로 가져올지 판단한다. */
    private volatile boolean started = false;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        hideSystemUi();

        prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        locations = new LocationMap(this);
        temi = new TemiController(this, locations, this);
        // SPEC 15.6: 걸려 오는 통화 이벤트는 앱이 살아 있는 동안(onCreate~onDestroy) 받는다 — onStop(통화 화면이 덮음)에서 떼지 않음
        temi.attachCallListeners();

        webView = findViewById(R.id.webView);
        setupWebView();
        requestMediaPermissions();

        // 길게 누르면 서버 주소 변경 다이얼로그
        webView.setOnLongClickListener(v -> {
            showServerUrlDialog();
            return true;
        });
        webView.setLongClickable(true);

        loadTemiPage();
        Toast.makeText(this, R.string.toast_long_press, Toast.LENGTH_SHORT).show();
    }

    @Override
    protected void onStart() {
        super.onStart();
        started = true;
        temi.start();
        emitAppState("visible");
    }

    @Override
    protected void onStop() {
        // 웹이 먼저 알도록(듣기·말하기 보류) 가려짐을 바로 보낸 뒤 리스너를 뗀다. 통화 화면(Temi 런처)이 덮을 때도 여기로 온다.
        started = false;
        emitAppState("hidden");
        temi.stop();
        super.onStop();
    }

    /**
     * 화면에 앱이 보이는지/가려졌는지 웹에 알린다 {type:'app_state', state:'visible'|'hidden'}.
     * onResume/onPause 대신 onStart/onStop 을 쓴다: Temi 대화 화면 같은 덮개가 onPause 만 일으켜도 듣기를 막지 않게(실기기 미검증).
     * 웹은 visible 에서 듣기 상태를 다시 맞춘다(SPEC 15.6 → 10.9 syncListening).
     */
    private void emitAppState(String state) {
        if (destroyed || webView == null) return;
        try {
            JSONObject ev = new JSONObject();
            ev.put("type", "app_state");
            ev.put("state", state);
            onTemiEvent(ev);
        } catch (Exception e) {
            Log.w(TAG, "app_state 실패: " + e);
        }
    }

    /**
     * 통화가 끝났는데 앱이 가려진 채면 다시 앞으로 (TemiController 가 통화 끝 2.5초 뒤, 다음 통화가 없을 때만 부른다).
     * launchMode singleTask 라 새로 만들지 않고 이 Activity 를 앞으로 가져온다. Android 6(Temi V2)은 백그라운드 시작 제한이 없다.
     */
    public void bringBackAfterCall() {
        runOnUiThread(() -> {
            if (destroyed || isStartedNow()) return;
            try {
                Intent i = new Intent(this, MainActivity.class);
                i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_REORDER_TO_FRONT);
                startActivity(i);
                Log.i(TAG, "통화 뒤 앱을 앞으로 가져옴");
            } catch (Exception e) {
                Log.w(TAG, "앱을 앞으로 가져오지 못함: " + e);
            }
        });
    }

    private boolean isStartedNow() {
        return started;
    }

    @Override
    protected void onResume() {
        super.onResume();
        hideSystemUi();
        temi.setResumed(true);
        webView.onResume();
    }

    @Override
    protected void onPause() {
        temi.setResumed(false);   // 부모 방향 조작 중이면 바로 멈춘다 (SPEC 26.1)
        webView.onPause();
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        destroyed = true;
        temi.haltDrive("page");
        temi.releaseDrive();
        temi.detachCallListeners();
        webView.destroy();
        super.onDestroy();
    }

    // ---------- WebView ----------

    @SuppressWarnings("SetJavaScriptEnabled")
    private void setupWebView() {
        WebSettings s = webView.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false); // TTS 대체(Web Speech) 와 효과음 자동 재생
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        s.setUseWideViewPort(true);
        s.setLoadWithOverviewMode(true);
        s.setBuiltInZoomControls(false);
        s.setDisplayZoomControls(false);
        s.setAllowFileAccess(false);
        s.setCacheMode(WebSettings.LOAD_DEFAULT);
        WebView.setWebContentsDebuggingEnabled(true); // chrome://inspect 로 디버깅

        webView.addJavascriptInterface(new TemiBridge(this, temi, locations), "TemiBridge");

        webView.setWebViewClient(new WebViewClient() {
            // 내비게이션 제한: 서버 origin(scheme+host+port 정확 비교)과 about:blank 만 허용.
            // 그 외(외부 링크, 서버가 내보낸 리다이렉트 등)는 막아서 다른 페이지가 window.TemiBridge 를 쓰지 못하게 한다.
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) { // API 24+
                return !isNavigationAllowed(request.getUrl(), request.isForMainFrame());
            }

            @SuppressWarnings("deprecation")
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, String url) { // API 23 (minSdk)
                return !isNavigationAllowed(Uri.parse(url), true);
            }

            @Override
            public void onPageStarted(WebView view, String url, android.graphics.Bitmap favicon) {
                super.onPageStarted(view, url, favicon);
                currentPageUrl = url == null ? "" : url;
                temi.haltDrive("page");   // 조종하던 화면(JS)이 사라진다 → 멈춤 (SPEC 26.1)
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                super.onReceivedError(view, request, error);
                if (request.isForMainFrame()) {
                    Log.w(TAG, "페이지 로드 실패: " + request.getUrl() + " " + error.getDescription());
                    showOfflinePage(request.getUrl().toString(), String.valueOf(error.getDescription()));
                }
            }
        });

        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onPermissionRequest(final PermissionRequest request) {
                // getUserMedia(마이크·카메라) 요청은 서버 페이지에서만 허용
                runOnUiThread(() -> {
                    if (isServerOrigin(request.getOrigin())) {
                        request.grant(request.getResources());
                    } else {
                        Log.w(TAG, "getUserMedia 거부(서버 origin 아님): " + request.getOrigin());
                        request.deny();
                    }
                });
            }

            @Override
            public boolean onConsoleMessage(ConsoleMessage m) {
                Log.d(TAG, "[web] " + m.message() + " (" + m.sourceId() + ":" + m.lineNumber() + ")");
                return true;
            }
        });
    }

    private void loadTemiPage() {
        String url = getServerUrl() + TEMI_PATH;
        Log.i(TAG, "load " + url);
        webView.loadUrl(url);
    }

    /** 서버에 못 붙었을 때 보여 주는 간단한 안내 페이지 (오프라인 Temi 에서도 뜨도록 인라인 HTML). */
    private void showOfflinePage(String url, String reason) {
        String html = "<!doctype html><html lang=\"ko\"><head><meta charset=\"utf-8\">"
                + "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
                + "<style>body{margin:0;font-family:sans-serif;background:#FFF7F0;color:#222;display:flex;"
                + "align-items:center;justify-content:center;height:100vh;text-align:center}"
                + ".card{background:#fff;border-radius:20px;padding:40px 48px;box-shadow:0 8px 30px rgba(0,0,0,.08);max-width:720px}"
                + "h1{color:#FF7B10;font-size:36px;margin:0 0 16px}p{font-size:22px;margin:8px 0}"
                + "code{background:#F3F3F3;padding:4px 10px;border-radius:8px;font-size:20px}"
                + "button{margin-top:24px;font-size:22px;padding:14px 36px;border:0;border-radius:999px;background:#FF7B10;color:#fff}</style>"
                + "</head><body><div class=\"card\"><h1>서버에 연결할 수 없어요</h1>"
                + "<p><code>" + escape(url) + "</code></p><p style=\"color:#777\">" + escape(reason) + "</p>"
                + "<p>노트북에서 <code>uvicorn app.main:app --host 0.0.0.0 --port 8000</code> 이 켜져 있고<br>"
                + "Temi 와 같은 Wi‑Fi 인지 확인한 뒤, 화면을 길게 눌러 서버 주소를 바꿔 주세요.</p>"
                + "<button onclick=\"TemiBridge.setServerUrl(TemiBridge.getServerUrl())\">다시 불러오기</button>"
                + "</div></body></html>";
        // baseURL = 서버 주소 → 이 안내 페이지도 서버 origin 으로 취급되어 "다시 불러오기"(setServerUrl)가 허용된다
        currentPageUrl = getServerUrl();
        webView.loadDataWithBaseURL(getServerUrl(), html, "text/html", "utf-8", null);
    }

    // ---------- origin 검사 ----------

    /** 메인/서브 프레임 이동 허용 여부: 서버 origin 또는 about:blank 만. 차단 시 로그와 토스트. */
    private boolean isNavigationAllowed(Uri target, boolean mainFrame) {
        if (target == null) return false;
        if ("about".equalsIgnoreCase(target.getScheme()) && "blank".equals(target.getSchemeSpecificPart())) return true;
        if (isServerOrigin(target)) return true;
        Log.w(TAG, "내비게이션 차단(" + (mainFrame ? "main" : "sub") + "): " + target);
        if (mainFrame) Toast.makeText(this, getString(R.string.toast_nav_blocked, target.toString()), Toast.LENGTH_SHORT).show();
        return false;
    }

    /** scheme·host·port 가 저장된 서버 주소와 정확히 같은지 (기본 포트 80/443 보정). */
    private boolean isServerOrigin(Uri u) {
        return sameOrigin(u, Uri.parse(getServerUrl()));
    }

    static boolean sameOrigin(Uri a, Uri b) {
        if (a == null || b == null) return false;
        String sa = a.getScheme(), sb = b.getScheme();
        String ha = a.getHost(), hb = b.getHost();
        if (sa == null || sb == null || ha == null || hb == null) return false;
        return sa.equalsIgnoreCase(sb) && ha.equalsIgnoreCase(hb) && effectivePort(a) == effectivePort(b);
    }

    private static int effectivePort(Uri u) {
        int p = u.getPort();
        if (p > 0) return p;
        return "https".equalsIgnoreCase(u.getScheme()) ? 443 : 80;
    }

    private static String escape(String s) {
        if (s == null) return "";
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\"", "&quot;");
    }

    // ---------- 서버 주소 ----------

    public String getServerUrl() {
        String u = prefs.getString(KEY_SERVER_URL, DEFAULT_SERVER_URL);
        return normalizeUrl(u);
    }

    private static String normalizeUrl(String u) {
        if (u == null) u = "";
        u = u.trim();
        if (u.isEmpty()) return DEFAULT_SERVER_URL;
        if (!u.startsWith("http://") && !u.startsWith("https://")) u = "http://" + u;
        while (u.endsWith("/")) u = u.substring(0, u.length() - 1);
        // 사용자가 /temi/ 까지 적어도 서버 루트만 남긴다
        int i = u.indexOf("/temi");
        if (i > "http://".length()) u = u.substring(0, i);
        return u;
    }

    /** 길게 누르기 다이얼로그에서 호출. 저장 후 즉시 다시 로드. */
    public void setServerUrlAndReload(String url) {
        String n = normalizeUrl(url);
        prefs.edit().putString(KEY_SERVER_URL, n).apply();
        runOnUiThread(this::loadTemiPage);
    }

    /**
     * 브리지(JS)에서 호출. 현재 메인 프레임이 서버 origin(인라인 안내 페이지 포함)일 때만 허용한다.
     * 다른 origin 의 페이지가 SharedPreferences 의 서버 주소를 영구 변경해 앱을 임의 서버로 고정시키는 것을 막는다.
     * @return 적용됐으면 true
     */
    public boolean setServerUrlFromPage(String url) {
        Uri page = Uri.parse(currentPageUrl);
        if (!isServerOrigin(page)) {
            Log.w(TAG, "setServerUrl 거부(페이지 origin 불일치): page=" + currentPageUrl + " requested=" + url);
            runOnUiThread(() -> Toast.makeText(this, R.string.toast_set_url_denied, Toast.LENGTH_SHORT).show());
            return false;
        }
        setServerUrlAndReload(url);
        return true;
    }

    private void showServerUrlDialog() {
        View v = getLayoutInflater().inflate(R.layout.dialog_server_url, null);
        EditText edit = v.findViewById(R.id.editServerUrl);
        edit.setText(getServerUrl());
        new AlertDialog.Builder(this)
                .setTitle(R.string.dialog_server_title)
                .setView(v)
                .setPositiveButton(R.string.dialog_ok, (d, w) -> setServerUrlAndReload(edit.getText().toString()))
                .setNeutralButton(R.string.dialog_reload, (d, w) -> loadTemiPage())
                .setNegativeButton(R.string.dialog_cancel, null)
                .show();
    }

    // ---------- 권한 ----------

    private void requestMediaPermissions() {
        List<String> need = new ArrayList<>();
        for (String p : new String[]{Manifest.permission.RECORD_AUDIO, Manifest.permission.CAMERA}) {
            if (ContextCompat.checkSelfPermission(this, p) != PackageManager.PERMISSION_GRANTED) need.add(p);
        }
        if (!need.isEmpty()) {
            ActivityCompat.requestPermissions(this, need.toArray(new String[0]), REQ_PERMISSIONS);
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, @NonNull String[] permissions, @NonNull int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode != REQ_PERMISSIONS) return;
        for (int r : grantResults) {
            if (r != PackageManager.PERMISSION_GRANTED) {
                Toast.makeText(this, R.string.toast_permission_denied, Toast.LENGTH_LONG).show();
                return;
            }
        }
    }

    // ---------- Temi 콜백 → JS ----------

    /** TemiController 가 메인 스레드에서 호출. window.onTemiEvent 가 없으면 조용히 무시한다. */
    @Override
    public void onTemiEvent(JSONObject event) {
        if (destroyed || webView == null) return;
        String json = event.toString();
        Log.d(TAG, "→ onTemiEvent " + json);
        String js = "(function(){try{if(typeof window.onTemiEvent==='function'){window.onTemiEvent(" + json + ");}"
                + "else{(window.__temiEventQueue=window.__temiEventQueue||[]).push(" + json + ");}}catch(e){console.error('onTemiEvent',e);}})();";
        webView.evaluateJavascript(js, null);
    }

    // ---------- 전체 화면 ----------

    private void hideSystemUi() {
        View decor = getWindow().getDecorView();
        decor.setSystemUiVisibility(View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_FULLSCREEN
                | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
    }

    @Override
    public void onBackPressed() {
        // 뒤로가기로 앱이 닫히지 않게: 페이지 히스토리만 되돌린다
        if (webView.canGoBack()) webView.goBack();
    }

    @SuppressWarnings("unused")
    private static boolean isAtLeast(int api) {
        return Build.VERSION.SDK_INT >= api;
    }
}
