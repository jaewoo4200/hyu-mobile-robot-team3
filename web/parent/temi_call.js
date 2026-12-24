/* 부모 앱 ⑩ 「Temi에게 영상통화 걸기」와 실제 통화만 하는 통화(call.by "parent"·"door_alert")의 글 (SPEC 26.2·26.3, 팀 확정 전 반영안 · 실기기 미검증).
 * - 버튼: data-act="callTemi" → app.js 가 cmd parent_call {} 를 REST 로 보낸다. Temi 가 엄마 연락처로 실제 통화를 걸어 휴대폰 temi 앱이 울린다.
 *   서버가 거절하면(긴급·이미 통화 중·실제 통화를 걸 수 없음) 까닭을 토스트로 보인다.
 * - Temi 가 "거는 중"(call.native.state dialing)이라고 알리기 전에는 걸었다고 쓰지 않는다. 안 되면 call.outcome.text 를 그대로 보인다.
 * 옛 웹뷰 규칙(부모 앱은 경고만): ?.·??·객체 spread·async 를 쓰지 않는다. */
(function (global) {
  const REAL_ONLY = ['parent', 'door_alert'];
  const HINT = '전화는 이 화면이 아니라 휴대폰 temi 앱으로 걸려 와요.';
  const OVER_TITLE = { failed: '실제 통화를 걸지 못했어요', missed: '전화를 받지 않았어요', declined: '전화를 거절했어요' };
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }
  function realOnly(c) { return !!c && REAL_ONLY.indexOf(c.by) >= 0; }
  function askBlock() {
    return `<div class="ask-call"><button type="button" class="btn primary" data-act="callTemi">Temi에게 영상통화 걸기</button><div class="hint">${HINT}</div></div>`;
  }
  /* 실제 통화를 시킨 뒤 울리는 동안. dialing: Temi 가 정말 걸고 있다고 알렸나 */
  function ringingText(dialing) {
    return dialing ? ['Temi가 전화를 걸고 있어요', '휴대폰 <b>temi 앱</b>으로 걸려 와요.<br>temi 앱에서 받아 주세요.']
      : ['Temi에게 전화를 걸어 달라고 했어요', 'Temi가 전화를 걸 수 있는지 확인하고 있어요.'];
  }
  /* 끝난 통화의 [제목, 까닭] — 실제 통화만 하는 통화가 안 됐을 때, 아니면 null.
   * native 가 없으면 Temi 가 "거는 중"을 알리기 전에 끝난 것(아이가 끊음·긴급) — 통화를 한 것처럼 "통화가 끝났어요"라고 하지 않는다 */
  function overText(c) {
    const o = realOnly(c) && c.outcome;
    if (realOnly(c) && !o && !c.native) return ['전화를 걸지 않았어요', 'Temi가 전화를 걸기 전에 취소됐어요.'];
    return o ? [OVER_TITLE[o.result] || '통화가 끝났어요', o.text || ''] : null;
  }
  /* 현관 경계 배너의 전화 한 줄 (safety.visitor.call + state.call). 없으면 '' (옛 서버) */
  function alertText(S, v) {
    const plan = v && v.call;
    const c = (S && S.call) || {};
    if (!plan) return '';
    if (plan.state === 'waiting') return '아이 곁으로 간 뒤 temi 앱으로 전화를 걸어 볼게요.';
    if (plan.state === 'practice') return `실제 전화는 걸 수 없어요 — ${plan.text || ''}`;
    if (plan.state === 'failed') return `실제 전화를 걸지 못했어요. ${plan.text || ''}`;
    if (plan.state === 'missed' || plan.state === 'declined') return plan.text || '';
    if (c.status === 'connected') return '지금 통화 중이에요. 통화로 아이를 확인해 주세요.';
    if (plan.state === 'dialing' && c.status === 'ringing') {
      return c.native && c.native.state === 'dialing' ? '휴대폰 temi 앱으로 전화가 걸려 와요. 받아 주세요.' : '전화를 걸 수 있는지 확인하고 있어요.';
    }
    return '';
  }
  global.ParentTemiCall = { realOnly, askBlock, ringingText, overText, alertText, esc };
})(window);
