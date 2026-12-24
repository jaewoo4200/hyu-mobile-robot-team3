/* Temi 배터리·충전하러 가기 표시 글자 (SPEC 23.3·23.6). 부모 앱 기기 상태 줄(parent/charge.js), 시뮬레이터 16번 패널(sim/battery.js),
 * Temi 화면 시계 옆 「🔋 15%」(temi/app.js)와 Temi 화면이 서버에 보내는 값 고르기(payload)가 같이 쓴다.
 * 판단(충전하러 보낼지·미룰지·자동 복귀)은 서버 몫이다 — 여기서는 서버 상태를 글자로만 바꾼다.
 *   robot.battery = {level: 0~100 정수, charging: bool, updated_at} | null
 *   robot.charge_pending = {by: "child"|"parent"|"auto"|"sim", at} | null
 * 키가 없거나(옛 서버) 값이 이상하면 그 값이 없는 것처럼 다룬다(예외를 내지 않는다).
 * 문자열·객체만 만든다(DOM 없음). 옛 웹뷰(Chrome 51) 규칙: ?.·??·객체 spread·async 를 쓰지 않는다. */
(function (global) {
  const TAG_LEVEL = 20;                       // SPEC 23.6: Temi 화면은 20% 이하이고 충전 중이 아닐 때만 시계 옆에 띄운다
  const LOW_LEVEL = 20;                       // 부모 앱·시뮬레이터 줄을 주황으로 (같은 문턱)
  const STALE_MS = 10 * 60 * 1000;            // SPEC 23.4: 10분 넘은 값은 "지금은 잘 모름" — 화면은 값과 함께 "n분 전"
  const MINUTE_MS = 60 * 1000, HOUR_MS = 60 * MINUTE_MS;
  const HOME_BASE = 'home_base';
  const PENDING_BY = { child: '아이가 말해서', parent: '부모 앱에서 보내서', auto: '배터리가 얼마 안 남아서', sim: '시뮬레이터에서 보내서' };

  const isObj = (v) => !!v && typeof v === 'object';
  const own = (o, k) => isObj(o) && typeof k === 'string' && Object.prototype.hasOwnProperty.call(o, k);
  function robotOf(s) { return isObj(s) && isObj(s.robot) ? s.robot : null; }

  /* 서버에 보낼 값 {level, charging} — level 은 0~100 정수(숫자 문자열 "54" 도 받는다, 소수는 반올림), charging 은 bool. 아니면 null */
  function payload(level, charging) {
    if (level === null || level === undefined || level === '' || typeof level === 'boolean' || typeof charging !== 'boolean') return null;
    const n = Number(level);
    if (!isFinite(n) || n < 0 || n > 100) return null;
    return { level: Math.round(n), charging: charging };
  }
  /* 서버 상태의 robot.battery → {level, charging, updatedMs} | null */
  function batteryOf(s) {
    const r = robotOf(s);
    const b = r && isObj(r.battery) ? r.battery : null;
    if (!b) return null;
    const p = payload(b.level, b.charging === true);
    if (!p) return null;
    const t = typeof b.updated_at === 'string' ? Date.parse(b.updated_at) : NaN;
    return { level: p.level, charging: p.charging, updatedMs: isNaN(t) ? null : t };
  }
  /* 이 서버가 SPEC 23 을 아는가 (robot 에 battery·charge_pending 키가 있음). 옛 서버면 부모 앱·시뮬레이터가 줄을 그리지 않는다 */
  function supported(s) {
    const r = robotOf(s);
    return !!r && (own(r, 'battery') || own(r, 'charge_pending'));
  }
  function nowOf(s, nowMs) {
    if (typeof nowMs === 'number' && isFinite(nowMs)) return nowMs;
    const t = isObj(s) && typeof s.now_iso === 'string' ? Date.parse(s.now_iso) : NaN;
    return isNaN(t) ? Date.now() : t;
  }
  function agoText(ms) {
    if (ms < HOUR_MS) return `${Math.max(1, Math.floor(ms / MINUTE_MS))}분 전`;
    return `${Math.floor(ms / HOUR_MS)}시간 전`;
  }
  /* charge_pending → "하던 일 끝나면 충전하러 가요" (by 를 알면 앞에 이유) | '' */
  function pendingText(s) {
    const r = robotOf(s);
    const cp = r && isObj(r.charge_pending) ? r.charge_pending : null;
    if (!cp) return '';
    return `${own(PENDING_BY, cp.by) ? PENDING_BY[cp.by] + ' ' : ''}하던 일 끝나면 충전하러 가요`;
  }
  function goingHome(s) {
    const r = robotOf(s);
    return !!r && r.moving_to === HOME_BASE;
  }

  /* 부모 앱·시뮬레이터 줄. 옛 서버(키 없음)면 null.
   * {known, level, charging, low, stale, tone: ok|warning|gray, text, pending, canSend}
   * text = "Temi 배터리 54% · 충전 중" (미룬 충전은 넣지 않는다), pending = 미룬 충전 글자 | '',
   * canSend: 10분 안 값이 충전 중일 때만 false (23.6). 서버 battery.charging_now 와 같은 기준 — 10분 넘은 값은 "모름"(23.4)이라
   * 서버가 send_to_charge 를 받아 주므로 버튼도 켠다 (줄에는 "· n분 전"이 붙어 오래된 값인 줄 안다) */
  function view(s, nowMs) {
    if (!supported(s)) return null;
    const b = batteryOf(s);
    const pending = pendingText(s);
    if (!b) {
      const parts = ['Temi 배터리 정보 없음'];
      if (goingHome(s)) parts.push('충전하러 가는 중');
      return { known: false, level: null, charging: false, low: false, stale: false, tone: 'gray', text: parts.join(' · '), pending: pending, canSend: true };
    }
    const age = b.updatedMs === null ? null : nowOf(s, nowMs) - b.updatedMs;
    const stale = age === null || age > STALE_MS;
    const low = !b.charging && b.level <= LOW_LEVEL;
    const parts = [`Temi 배터리 ${b.level}%`];
    if (b.charging) parts.push(b.level >= 100 ? '다 찼어요' : '충전 중');
    else if (goingHome(s)) parts.push('충전하러 가는 중');
    else if (low) parts.push('얼마 안 남았어요');
    if (stale) parts.push(age === null ? '언제 값인지 몰라요' : agoText(age));
    return {
      known: true, level: b.level, charging: b.charging, low: low, stale: stale,
      tone: stale ? 'gray' : low ? 'warning' : 'ok', text: parts.join(' · '), pending: pending, canSend: !(b.charging && !stale),
    };
  }
  /* Temi 화면 시계 옆 "🔋 15%" (20% 이하·충전 중 아님일 때만, 아니면 '') */
  function tagText(s) {
    const b = batteryOf(s);
    return b && !b.charging && b.level <= TAG_LEVEL ? `🔋 ${b.level}%` : '';
  }

  global.TemiBattery = { TAG_LEVEL, LOW_LEVEL, STALE_MS, payload, batteryOf, supported, pendingText, view, tagText };
})(window);
