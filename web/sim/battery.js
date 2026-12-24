/* 시뮬레이터 16번 패널: Temi 배터리 · 충전하러 보내기 (SPEC 23.3·23.6).
 * app.js 가 SimBattery.bind({cmd, cmdChecked, log}) 로 버튼을 붙이고, 상태를 받을 때(와 분마다 clock 때)마다 SimBattery.render(state) 를 부른다.
 * 보내는 cmd (role sim):
 *   battery {level: 0~100 정수, charging} — "가짜 값 보내기"(입력값)·"15% 보내기"(자동 복귀 문턱 시험, 23.5)·"충전대에 붙음"(지금 칸 값 + charging true)
 *   send_to_charge {} — "충전하러 보내기"(부모 앱 버튼과 같은 규칙, by "sim"). 서버가 거절할 수 있어서 REST(cmdChecked)로 보내 사유를 로그에 남긴다.
 *   부모 앱과 달리 충전 중에도 끄지 않는다(서버의 "이미 충전 중" 거절도 시험할 수 있게).
 * 실제 Temi 화면(브리지 0.6)이 붙어 있으면 그 기기가 서버 값이 5분 넘게 묵었을 때 진짜 값을 다시 보낸다 — 가짜 값은 그때까지만 남는다.
 * 상태에 robot.battery·charge_pending 키가 없으면(옛 서버) "(서버 미반영)"으로 둔다. 노트북 전용 화면이라 옛 웹뷰 규칙은 적용하지 않는다. */
(function (global) {
  'use strict';

  const $ = (sel) => document.querySelector(sel);
  const LOW_SAMPLE = 15;            // SPEC 23.5 AUTO_CHARGE_LEVEL 기본값
  let api = null;

  function warn(text) { if (api) api.log('err', text); }
  function send(name, payload) { if (api) api.cmd(name, payload); }
  function sendChecked(name, payload) {
    if (api && api.cmdChecked) return Promise.resolve(api.cmdChecked(name, payload));
    send(name, payload);
    return Promise.resolve(true);
  }

  /* 칸의 배터리 % — 0~100 정수만. 빈 칸·숫자 아님(브라우저 badInput)·범위 밖·소수는 null */
  function readLevel() {
    const el = $('#in-batt-level') || {};
    if (el.validity && el.validity.badInput) return null;
    const raw = String(el.value || '').trim();
    if (!raw) return null;
    const n = Number(raw);
    return isFinite(n) && Math.floor(n) === n && n >= 0 && n <= 100 ? n : null;
  }
  function sendBattery(level, charging) {
    if (level === null) { warn('battery: level 은 0~100 정수로 적어 주세요'); return; }
    send('battery', { level: level, charging: charging });
  }

  function on(sel, ev, fn) { const el = $(sel); if (el) el.addEventListener(ev, fn); }
  function bind(deps) {
    api = deps;
    on('#btn-batt-send', 'click', () => sendBattery(readLevel(), !!($('#tg-batt-charging') || {}).checked));
    on('#btn-batt-low', 'click', () => sendBattery(LOW_SAMPLE, false));
    on('#btn-batt-dock', 'click', () => sendBattery(readLevel(), true));
    on('#btn-send-charge', 'click', () => sendChecked('send_to_charge', {}));
  }

  /* ---------- 그리기 ---------- */
  function setChip(sel, text, cls) { const el = $(sel); if (!el) return; el.textContent = text; el.className = 'chip' + (cls ? ' ' + cls : ''); }
  function setText(sel, text) { const el = $(sel); if (el) el.textContent = text; }
  const TONE_CLS = { ok: 'primary', warning: 'warn', gray: '' };

  function rawLine(r) {
    const b = r.battery;
    const parts = [b && typeof b === 'object'
      ? `level ${b.level === undefined ? '-' : b.level} · charging ${b.charging === undefined ? '-' : b.charging} · 갱신 ${b.updated_at || '-'}`
      : 'battery null'];
    const cp = r.charge_pending;
    parts.push(cp && typeof cp === 'object' ? `charge_pending ${cp.by || '-'} ${cp.at || '-'}` : 'charge_pending -');
    if (r.moving_to) parts.push(`moving_to ${r.moving_to}`);
    if (r.location) parts.push(`location ${r.location}`);
    return parts.join(' · ');
  }
  function render(s) {
    if (!s) return;
    const TB = global.TemiBattery;
    const v = TB ? TB.view(s) : null;
    if (!v) { setChip('#batt-status', 'battery: (서버 미반영)', ''); setText('#batt-line', '-'); return; }
    setChip('#batt-status', v.text, TONE_CLS[v.tone]);
    setText('#batt-line', rawLine(s.robot) + (v.pending ? ` · ${v.pending}` : ''));
  }

  global.SimBattery = { bind, render, LOW_SAMPLE };
})(window);
