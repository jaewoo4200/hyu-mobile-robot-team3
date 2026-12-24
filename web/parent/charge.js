/* 부모 앱 홈 「Temi 배터리」 기기 상태 줄과 「충전하러 보내기」 버튼 (SPEC 23.6). app.js 의 viewHome 이 line(S) 를 부른다.
 * - 글자는 /shared/battery.js(TemiBattery)가 만들고 여기서는 HTML 만 짠다. 서버 상태 robot 에 battery·charge_pending 키가 없으면(옛 서버) '' 을 돌려준다.
 * - 줄: "Temi 배터리 54% · 충전 중"(값이 없으면 "Temi 배터리 정보 없음" — 버튼은 배터리 값과 상관없이 쓸 수 있어서 줄을 남긴다),
 *   미룬 충전(charge_pending)이 있으면 둘째 줄 "부모 앱에서 보내서 하던 일 끝나면 충전하러 가요".
 * - 버튼: data-act="sendCharge" → app.js 가 send_to_charge {} 를 보낸다(role parent → by "parent"). 이미 충전 중이면(10분 안 값, TemiBattery.view canSend) 끈다.
 *   서버가 거절하면(안전 화면·통화·원격 조종 중 등) app.js 가 사유(HTTP 400 detail)를 토스트로 보여 준다.
 * - ?mock=1 상태·명령·프리셋(temi_low·temi_charging·temi_none·temi_pending)도 여기에 둔다(app.js 를 키우지 않게).
 * 옛 웹뷰 규칙(부모 앱은 경고만): ?.·??·객체 spread·async 를 쓰지 않는다. */
(function (global) {
  const KST_OFFSET_MS = 9 * 60 * 60 * 1000;
  const HOME_BASE = 'home_base';
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }
  const BOLT = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    + '<rect x="2" y="7" width="17" height="10" rx="2"/><path d="M22 10.5v3"/><path d="M11 9l-2 3h3l-2 3"/></svg>';

  /* 기기 상태 줄 + 버튼. 옛 서버(키 없음)·TemiBattery 없음이면 '' */
  function line(S) {
    const TB = global.TemiBattery;
    const v = TB ? TB.view(S) : null;
    if (!v) return '';
    const btn = `<button class="btn sm soft" data-act="sendCharge"${v.canSend ? '' : ' disabled'}>충전하러 보내기</button>`;
    const sub = v.pending ? `<span class="sub ellipsis">${esc(v.pending)}</span>` : '';
    return `<div class="dev-line temi-batt ${esc(v.tone)}">${BOLT}<span class="grow"><span class="ellipsis main">${esc(v.text)}</span>${sub}</span>${btn}</div>`;
  }

  /* ---------- ?mock=1 ---------- */
  function kstIso(agoMs) { return new Date(Date.now() + KST_OFFSET_MS - (agoMs || 0)).toISOString().replace('Z', '+09:00'); }
  /* mock 상태의 robot 에 더할 키 */
  function mockRobot() {
    return { battery: { level: 54, charging: false, updated_at: kstIso(60000) }, charge_pending: null };
  }
  /* mock 의 send_to_charge: 서버 규칙(23.2)을 흉내만 낸다 — 퀘스트 중이면 미루고, 아니면 홈베이스로 간다. 이미 충전 중이면 그대로 */
  function mockCmd(st) {
    const r = st && st.robot;
    if (!r) return;
    const b = r.battery;
    if (b && b.charging) return;
    if (st.phase === 'quest_running') { r.charge_pending = { by: 'parent', at: kstIso(0) }; return; }
    r.charge_pending = null;
    r.moving_to = HOME_BASE;
  }
  /* 서버가 거절하는 때(23.2 "안 가는 때")만 흉내 → app.js cmdChecked 가 사유를 토스트로 */
  function mockCheck(st) {
    const r = (st && st.robot) || {};
    if (st && (st.overlay === 'call' || st.overlay === 'emergency' || st.overlay === 'danger_door' || st.overlay === 'safety_hold')) return '지금은 Temi가 아이 곁에 있어야 해요';
    if (r.remote_connected) return '원격 조종 중에는 보낼 수 없어요';
    return null;
  }
  function mockPreset(st, name) {
    const r = st && st.robot;
    if (!r) return false;
    switch (name) {
      case 'temi_low': r.battery = { level: 15, charging: false, updated_at: kstIso(0) }; return true;
      case 'temi_charging': r.battery = { level: 82, charging: true, updated_at: kstIso(0) }; r.location = HOME_BASE; r.moving_to = null; r.charge_pending = null; return true;
      case 'temi_none': r.battery = null; return true;
      case 'temi_pending': r.charge_pending = { by: 'auto', at: kstIso(0) }; return true;
      default: return false;
    }
  }

  global.ParentCharge = { line, mockRobot, mockCmd, mockCheck, mockPreset };
})(window);
