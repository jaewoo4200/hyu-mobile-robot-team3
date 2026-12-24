package com.temiquest.shell;

import android.content.Context;
import android.util.Log;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * SPEC 4.1 위치 키(home_base, entrance, ...) → Temi 지도에 저장된 실제 위치 이름 매핑.
 * 1) assets/locations.json 을 읽고, 2) 앱 내부 저장소의 files/locations.json 이 있으면 그 값으로 덮어쓴다.
 * 2)는 다시 빌드하지 않고 현장에서 이름을 맞추기 위한 것이다(디버그 빌드라 adb run-as 로 쓸 수 있다):
 *   adb shell "run-as com.temiquest.shell sh -c 'cat > files/locations.json'" < locations.json
 * 키가 없으면 키 자체를 위치 이름으로 쓴다. 앱을 다시 시작해야 반영된다.
 */
public final class LocationMap {
    private static final String TAG = "LocationMap";
    private static final String ASSET = "locations.json";
    private static final String OVERRIDE = "locations.json";

    private final Map<String, String> map = new LinkedHashMap<>();

    public LocationMap(Context context) {
        // 기본값: assets 를 못 읽어도 최소한 키 그대로 동작하도록
        String[] keys = {"home_base", "entrance", "toy_box", "toy_box_side", "reading", "kitchen_watch", "living", "child_room"};
        for (String k : keys) map.put(k, k);
        try (InputStream in = context.getAssets().open(ASSET)) {
            merge(in);
        } catch (Exception e) {
            Log.w(TAG, "assets/locations.json 읽기 실패, 키를 그대로 사용: " + e);
        }
        File f = new File(context.getFilesDir(), OVERRIDE);
        if (f.isFile()) {
            try (InputStream in = new FileInputStream(f)) {
                merge(in);
                Log.i(TAG, "files/locations.json 덮어쓰기 적용");
            } catch (Exception e) {
                Log.w(TAG, "files/locations.json 읽기 실패, 무시: " + e);
            }
        }
        Log.i(TAG, "위치 매핑 " + map);
    }

    private void merge(InputStream in) throws Exception {
        BufferedReader r = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8));
        StringBuilder sb = new StringBuilder();
        String line;
        while ((line = r.readLine()) != null) sb.append(line).append('\n');
        JSONObject obj = new JSONObject(sb.toString());
        Iterator<String> it = obj.keys();
        while (it.hasNext()) {
            String k = it.next();
            if (k.startsWith("_")) continue; // _comment 등 무시
            String v = obj.optString(k, "").trim();
            if (!v.isEmpty()) map.put(k, v);
        }
    }

    /** 위치 키 → Temi 위치 이름. 모르는 키는 그대로 돌려준다. */
    public String resolve(String key) {
        if (key == null) return "";
        String v = map.get(key.trim());
        return v != null ? v : key.trim();
    }

    /** Temi 위치 이름 → 위치 키(역방향). 없으면 이름 그대로. */
    public String keyOf(String temiName) {
        if (temiName == null) return "";
        for (Map.Entry<String, String> e : map.entrySet()) {
            if (e.getValue().equalsIgnoreCase(temiName.trim())) return e.getKey();
        }
        return temiName;
    }

    public JSONObject toJson() {
        return new JSONObject(map);
    }
}
