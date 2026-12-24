/* 방 공기·공기청정기·라즈베리파이 UPS 표시 글자 (SPEC 20.3·20.7·22.2). 부모 앱 「방 공기」 카드·기기 상태 줄(parent/room_air.js),
 * 시뮬레이터 14·15번 패널(sim/room_air.js), Temi 화면 작은 「🌀 공기청정기」 표시(temi/app.js)가 같이 쓴다.
 * 판단(등급·켜고 끄기·배터리 낮음 알림)은 서버 몫이다 — 여기서는 서버 상태 room_air·pi_power 를 글자로만 바꾼다.
 * 키가 없거나(옛 서버) 값이 이상하면 그 값이 없는 것처럼 다룬다(예외를 내지 않는다).
 *   room_air = {status: off|ok|stale, pm25, pm10, temp, hum, grade, updated_at, purifier: {provider, state, by, since, pending, error,
 *              error_kind?: config|auth|session|unreachable|other, power_w?, warning?, mock?}, …}
 *   pi_power = {status?: off|ok|stale, battery_mv, input_mv, current_ma, charging, low, fail, percent, on_battery, updated_at}
 * 문자열·객체만 만든다(DOM 없음). 옛 웹뷰(Chrome 51) 규칙: ?.·??·객체 spread·async 를 쓰지 않는다. */
(function (global) {
  const GRADE_KEYS = { '좋음': 'good', '보통': 'normal', '나쁨': 'bad', '매우 나쁨': 'verybad' };
  const STATE_TEXT = { on: '켜짐', off: '꺼짐', unknown: '모름' };
  const PROVIDER_TEXT = { tapo: 'Tapo 플러그', mock: '가짜 플러그(시험)', off: '플러그 없음' };
  const BY_TEXT = { auto: '자동으로', parent: '부모 앱에서', child: '아이가 말로', sim: '시뮬레이터에서' };
  /* SPEC 20.4·20.6 부모 앱 문구 */
  const AIR_NOTES = { off: '아직 공기 센서 값이 없어요', stale: '공기 센서 연결 안 됨' };
  const PLUG_OFF_TEXT = '공기청정기 플러그가 연결돼 있지 않아요';
  const PLUG_FAIL_TEXT = '공기청정기 플러그 응답 없음';
  const AUTH_TEXT = 'Tapo 계정 확인 필요 — Tapo 앱 「나 → 서드파티 서비스 → 서드파티 호환성」을 확인하고 서버를 다시 켜 주세요';
  /* server/app/plug.py CONFIG_ERROR 와 같은 글 (서버가 error 를 안 줬을 때만 쓴다) */
  const CONFIG_TEXT = '설정 안 됨: PLUG_PURIFIER_IP·TAPO_USERNAME·TAPO_PASSWORD 를 .env 에 채우고 서버를 다시 켜 주세요';
  /* 서버 room_air.NOT_READY_KINDS 와 같다: 설정 안 됨·계정 오류면 서버가 플러그에 보내지 않는다(서버를 다시 켜야 함, 20.6) */
  const NOT_READY_KINDS = ['config', 'auth'];
  const NO_POWER_TEXT = '플러그는 켰는데 공기청정기가 전기를 거의 안 써요. 공기청정기 전원 버튼을 한 번 눌러 두면 다음부터 플러그로 켜져요.';
  const ERROR_MAX_CHARS = 120;
  /* SPEC 22.2: 7400 mV → 0 %, 8400 mV → 100 % 직선(대략값), 입력 < 4500 mV 면 배터리로 동작, 10분 넘게 값이 없으면 "UPS 정보 없음".
   * 10분 판단은 서버 pi_power.status(ok 가 아니면 정보 없음)를 먼저 따르고, ok 이거나 status 가 없으면(옛 서버) 시각으로도 잰다. */
  const PCT_EMPTY_MV = 7400, PCT_FULL_MV = 8400, ON_BATTERY_INPUT_MV = 4500, LOW_PCT = 15;
  const UPS_STALE_MS = 10 * 60 * 1000;
  const MINUTE_MS = 60 * 1000, HOUR_MS = 60 * MINUTE_MS;

  const isObj = (v) => !!v && typeof v === 'object';
  const own = (o, k) => typeof k === 'string' && Object.prototype.hasOwnProperty.call(o, k);
  /* 숫자면 그 값, 아니면 null (문자열 "41" 도 받는다. null·빈 값·NaN 은 null) */
  function num(v) {
    if (v === null || v === undefined || v === '' || typeof v === 'boolean') return null;
    const n = Number(v);
    return isFinite(n) ? n : null;
  }
  /* 화면 글자: 소수 digits 자리, 값이 없으면 '—' */
  function fmt(v, digits) {
    const n = num(v);
    if (n === null) return '—';
    const d = digits || 0;
    const p = Math.pow(10, d);
    return String(Math.round(n * p) / p);
  }
  function msOf(iso) { return typeof iso === 'string' ? Date.parse(iso) : NaN; }
  /* "방금" / "n분 전" / "n시간 전" (시각을 모르면 '') */
  function agoText(iso, nowMs) {
    const t = msOf(iso);
    if (isNaN(t)) return '';
    const diff = (num(nowMs) === null ? Date.now() : nowMs) - t;
    if (diff < MINUTE_MS) return '방금';
    if (diff < HOUR_MS) return `${Math.floor(diff / MINUTE_MS)}분 전`;
    return `${Math.floor(diff / HOUR_MS)}시간 전`;
  }
  /* ISO 의 서버 시각 "HH:MM" (기기 시간대와 상관없이 서버가 적은 그대로) */
  function clockOf(iso) {
    const m = typeof iso === 'string' ? /T(\d{2}):(\d{2})/.exec(iso) : null;
    return m ? `${m[1]}:${m[2]}` : '';
  }
  function gradeKey(grade) { return own(GRADE_KEYS, grade) ? GRADE_KEYS[grade] : null; }

  /* ---------- 방 공기 ---------- */
  function airView(ra, nowMs) {
    if (!isObj(ra)) return null;
    const status = ra.status === 'ok' || ra.status === 'stale' ? ra.status : 'off';
    const grade = gradeKey(ra.grade) ? ra.grade : null;
    return {
      status: status, grade: grade, gradeKey: gradeKey(grade),
      pm25: num(ra.pm25), pm10: num(ra.pm10), temp: num(ra.temp), hum: num(ra.hum),
      ago: agoText(ra.updated_at, nowMs),
      note: own(AIR_NOTES, status) ? AIR_NOTES[status] : '',
    };
  }

  /* ---------- 공기청정기 ---------- */
  function clip(text) {
    const s = String(text);
    return s.length > ERROR_MAX_CHARS ? `${s.slice(0, ERROR_MAX_CHARS)}…` : s;
  }
  function purifierNotes(p, provider) {
    if (provider === 'off') return [{ level: 'gray', text: PLUG_OFF_TEXT }];
    const out = [];
    if (p.error_kind === 'auth') out.push({ level: 'danger', text: AUTH_TEXT });
    else if (p.error_kind === 'config') out.push({ level: 'warning', text: clip(p.error || CONFIG_TEXT) });   // "설정 안 됨: …" (20.6) — 보낸 것이 없으니 '응답 없음'이 아니다
    else if (p.error_kind) out.push({ level: 'warning', text: PLUG_FAIL_TEXT });
    else if (p.error) out.push({ level: 'warning', text: clip(p.error) });   // error_kind 가 없는 옛 서버
    if (p.warning === 'no_power') out.push({ level: 'warning', text: NO_POWER_TEXT });
    return out;
  }
  function byText(by, st) {
    if (!own(BY_TEXT, by) || (st !== 'on' && st !== 'off')) return '';
    return `${BY_TEXT[by]} ${st === 'on' ? '켰어요' : '껐어요'}`;
  }
  /* 서버가 플러그에 보낼 수 있는 상태인가 (서버 room_air.ready 와 같은 규칙: provider tapo·mock 이고 설정 안 됨·계정 오류가 아님) */
  function plugReady(p) {
    return isObj(p) && (p.provider === 'tapo' || p.provider === 'mock') && NOT_READY_KINDS.indexOf(p.error_kind) < 0;
  }
  function purifierView(p) {
    if (!isObj(p)) return null;
    const provider = p.provider === 'tapo' || p.provider === 'mock' ? p.provider : 'off';
    const st = p.state === 'on' || p.state === 'off' ? p.state : 'unknown';
    const pending = p.pending === 'on' || p.pending === 'off' ? p.pending : null;
    const since = clockOf(p.since);
    return {
      provider: provider, providerText: PROVIDER_TEXT[provider],
      state: st, on: st === 'on', pending: pending,
      label: pending ? (pending === 'on' ? '켜는 중…' : '끄는 중…') : STATE_TEXT[st],
      by: byText(p.by, st), since: since ? `${since}부터` : '',
      powerW: num(p.power_w),
      canToggle: plugReady(p) && !pending,   // 설정 안 됨·계정 오류는 서버를 다시 켜야 다시 시도한다 (20.6) — 눌러도 400
      wantOn: st !== 'on',
      notes: purifierNotes(p, provider),
    };
  }
  function purifierOn(s) {
    const ra = s && s.room_air;
    return !!(isObj(ra) && isObj(ra.purifier) && ra.purifier.state === 'on');
  }

  /* ---------- 라즈베리파이 UPS ---------- */
  function percentOf(pp) {
    const given = num(pp.percent);
    const mv = num(pp.battery_mv);
    const raw = given !== null ? given : mv !== null ? ((mv - PCT_EMPTY_MV) / (PCT_FULL_MV - PCT_EMPTY_MV)) * 100 : null;
    return raw === null ? null : Math.max(0, Math.min(100, Math.round(raw)));
  }
  function onBattery(pp) {
    if (typeof pp.on_battery === 'boolean') return pp.on_battery;
    const input = num(pp.input_mv);
    return input !== null && input < ON_BATTERY_INPUT_MV;
  }
  function upsUnknown(pp, nowMs) {
    if (typeof pp.status === 'string' && pp.status !== 'ok') return true;   // 서버가 stale·off 로 정함 (초 단위로 잘린 시각끼리 빼면 딱 10분이라 화면 쪽 잣대로는 못 잡는다)
    const at = msOf(pp.updated_at);
    const now = num(nowMs) === null ? Date.now() : nowMs;
    return isNaN(at) || now - at > UPS_STALE_MS;
  }
  function powerView(pp, nowMs) {
    if (!isObj(pp)) return null;
    if (upsUnknown(pp, nowMs)) return { known: false, percent: null, level: 'gray', text: 'UPS 정보 없음' };
    const pct = percentOf(pp);
    const low = pp.low === true || (pct !== null && pct <= LOW_PCT);
    const parts = [pct === null ? '라즈베리파이 배터리' : `라즈베리파이 배터리 약 ${pct}%`];
    parts.push(pp.charging === true ? '충전 중' : onBattery(pp) ? '배터리로 동작' : '전원 연결됨');
    if (pp.fail === true) parts.push('배터리 이상');
    else if (low) parts.push('배터리 낮음');
    return { known: true, percent: pct, level: pp.fail === true ? 'danger' : low ? 'warning' : 'ok', text: parts.join(' · ') };
  }

  global.TemiRoomAir = { GRADE_KEYS, num, fmt, agoText, clockOf, gradeKey, airView, plugReady, purifierView, purifierOn, powerView, percentOf };
})(window);
