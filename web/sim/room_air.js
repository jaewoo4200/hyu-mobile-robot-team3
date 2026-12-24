/* 시뮬레이터 14·15번 패널: 방 공기·공기청정기 (SPEC 20.7) · 라즈베리파이 UPS (SPEC 22.2).
 * app.js 가 SimRoomAir.bind({cmd, cmdChecked, log}) 로 버튼을 붙이고, 상태를 받을 때(와 분마다 clock 때)마다 SimRoomAir.render(state) 를 부른다.
 * 보내는 cmd 는 모두 role sim (서버가 by "sim" 으로 적는다):
 *   env_reading {device_id, pm25, pm10, temp?, hum?} — "보내기"(입력값)·"나쁨 2번 보내기"(연속 2번이면 자동으로 켠다, 20.4)·"좋음 보내기"
 *   purifier_set {on} · set_plug_mock {fail: none|unreachable|auth} · set_plug_mock {power_w} (대기 0 W 토글, mock 플러그 전용)
 *   ups_reading {battery_mv, input_mv, current_ma, charging, low, fail} — "가짜 값 보내기"
 * 범위(20.2·22.2)는 서버가 다시 본다(400). 여기서는 잘못 적은 값·빈 칸을 보내기 전에 로그로 알려 준다
 * (type=number 칸은 숫자가 아닌 글을 적으면 value 가 '' 가 된다 → validity.badInput 으로 가려낸다).
 * purifier_set·set_plug_mock 은 서버가 거절할 수 있어서(플러그 없음·설정 안 됨·mock 아님) REST(cmdChecked)로 보내 거절 사유를 로그에 남긴다
 * — WebSocket ack 는 공용 ws.js 가 넘겨주지 않는다. 거절되면 mock 칸은 서버 값(room_air.purifier.mock)으로 되돌린다.
 * mock 칸(#sel-plug-fail·#tg-plug-idle)은 서버 purifier.mock {fail, power_w} 에 맞추고, mock 플러그가 아니면 잠근다.
 * 신호 플러그 모드(SPEC 20.13)면 공기청정기 줄에 mode·running·confirm·meter_error·1번 다시 켠 시각·mock 루틴을 덧붙인다
 * (루틴 고장은 REST set_plug_mock {routine: "broken"|"ok"} 으로, 패널 칸은 없음 — 「대기(0 W)」 토글로도 '전기를 안 씀'을 만들 수 있다).
 * 상태에 room_air·pi_power 가 없으면(옛 서버) "(서버 미반영)"으로 둔다. 노트북 전용 화면이라 옛 웹뷰 규칙은 적용하지 않는다. */
(function (global) {
  'use strict';

  const $ = (sel) => document.querySelector(sel);
  const DEVICE_ID = 'sim';
  const BAD_SAMPLE = { pm25: 60, pm10: 90 };      // 14.2 구간: 둘 다 '나쁨'
  const GOOD_SAMPLE = { pm25: 8, pm10: 20 };      // 둘 다 '좋음'
  const BAD_REPEAT = 2;                           // 20.4: 나쁨 이상이 연속 2번이면 켠다
  // 방 온습도 행동 (SPEC 20.15): 시뮬레이터 값은 60초 대신 연속 2번 — 미세먼지는 '좋음'으로 두어 공기청정기 판단과 섞지 않는다
  const CLIMATE_SAMPLES = { dry: { temp: 23, hum: 25 }, humid: { temp: 24, hum: 75 }, hot: { temp: 29, hum: 45 }, cold: { temp: 17, hum: 45 } };
  const MOCK_RUN_W = 30;                          // 대기 토글을 끌 때 mock 플러그 소비 전력 (PURIFIER_MIN_W=3 보다 크게)
  const UPS_MV_MAX = 20000, UPS_INPUT_MV = 5100, UPS_CHARGE_MA = 600, UPS_DRAIN_MA = -900;
  const LIMITS = { pm25: [0, 1000], pm10: [0, 1000], temp: [-20, 60], hum: [0, 100], battery_mv: [0, UPS_MV_MAX] };
  const FAILS = ['none', 'unreachable', 'auth'];
  const MOCK_DEFAULT = { fail: 'none', idle: false };   // 서버 값을 아직 모를 때 mock 칸 (index.html 기본값)
  let api = null;
  let mockSeen = MOCK_DEFAULT;                         // 마지막으로 서버 상태에서 읽은 mock 설정 {fail, idle}

  function send(name, payload) { if (api) api.cmd(name, payload); }
  function warn(text) { if (api) api.log('err', text); }
  /* 거절될 수 있는 cmd: true(받음)/false(거절, 사유는 app.js 가 로그에 남김)로 풀리는 Promise */
  function sendChecked(name, payload) {
    if (api && api.cmdChecked) return Promise.resolve(api.cmdChecked(name, payload));
    send(name, payload);
    return Promise.resolve(true);
  }

  /* 입력 칸의 숫자. 빈 칸은 null(선택 값), 숫자가 아니거나(브라우저가 badInput 으로 알림) 범위 밖이면 undefined */
  function readValue(id, key) {
    const el = $(id) || {};
    if (el.validity && el.validity.badInput) return undefined;
    const raw = String(el.value || '').trim();
    if (!raw) return null;
    const n = Number(raw);
    const lim = LIMITS[key];
    return isFinite(n) && n >= lim[0] && n <= lim[1] ? n : undefined;
  }
  function readEnv() {
    const out = { device_id: DEVICE_ID };
    const fields = [['#in-pm25', 'pm25', true], ['#in-pm10', 'pm10', true], ['#in-temp', 'temp', false], ['#in-hum', 'hum', false]];
    for (let i = 0; i < fields.length; i++) {
      const [id, key, required] = fields[i];
      const v = readValue(id, key);
      if (v === undefined || (required && v === null)) {
        warn(`env_reading: ${key} 는 ${LIMITS[key][0]}~${LIMITS[key][1]} 숫자로 적어 주세요${required ? ' (필수)' : ''}`);
        return null;
      }
      if (v !== null) out[key] = v;
    }
    return out;
  }
  function sendSample(sample, times) {
    for (let i = 0; i < times; i++) send('env_reading', Object.assign({ device_id: DEVICE_ID }, sample));
  }
  function readUps() {
    const mv = readValue('#in-ups-mv', 'battery_mv');   // 빈 칸도 거절 — Number('') 은 0 이라 "약 0%" 배터리 낮음 알림이 갈 수 있다
    if (mv === null || mv === undefined) { warn(`ups_reading: 배터리 mV 는 0~${UPS_MV_MAX} 숫자로 적어 주세요 (필수)`); return null; }
    const charging = !!($('#tg-ups-charging') || {}).checked;
    return {
      battery_mv: Math.round(mv), input_mv: charging ? UPS_INPUT_MV : 0, current_ma: charging ? UPS_CHARGE_MA : UPS_DRAIN_MA,
      charging: charging, low: !!($('#tg-ups-low') || {}).checked, fail: false,
    };
  }

  /* ---------- mock 플러그 칸 ↔ 서버 room_air.purifier.mock {fail, power_w} ---------- */
  /* force 가 아니면 목록에 초점이 있는 동안(고르는 중) 고른 값을 덮지 않는다. 거절 뒤 되돌리기는 force */
  function showMock(m, force) {
    const sel = $('#sel-plug-fail'), idle = $('#tg-plug-idle');
    if (sel && (force || document.activeElement !== sel)) sel.value = m.fail;
    if (idle) idle.checked = m.idle;
  }
  function mockOf(raw) {
    const m = raw && raw.provider === 'mock' && raw.mock && typeof raw.mock === 'object' ? raw.mock : null;
    if (!m) return null;
    return { fail: FAILS.indexOf(m.fail) >= 0 ? m.fail : MOCK_DEFAULT.fail, idle: m.power_w === 0 };   // 토글이 보내는 값: 대기 0, 아니면 MOCK_RUN_W
  }
  /* 서버 값에 맞추고, mock 플러그가 아니면 잠근다(서버가 "mock 플러그가 아니에요"로 거절한다) */
  function syncMock(raw) {
    const m = mockOf(raw);
    const sel = $('#sel-plug-fail'), idle = $('#tg-plug-idle');
    if (sel) sel.disabled = !m;
    if (idle) idle.disabled = !m;
    mockSeen = m || MOCK_DEFAULT;
    if (m) showMock(m);
  }
  function sendMock(payload) {
    return sendChecked('set_plug_mock', payload).then((ok) => { if (!ok) showMock(mockSeen, true); return ok; });
  }

  function on(sel, ev, fn) { const el = $(sel); if (el) el.addEventListener(ev, fn); }
  function bind(deps) {
    api = deps;
    on('#form-air', 'submit', (e) => { e.preventDefault(); const p = readEnv(); if (p) send('env_reading', p); });
    on('#btn-air-bad2', 'click', () => sendSample(BAD_SAMPLE, BAD_REPEAT));
    on('#btn-air-good', 'click', () => sendSample(GOOD_SAMPLE, 1));
    document.querySelectorAll('[data-climate]').forEach((btn) => {
      const sample = CLIMATE_SAMPLES[btn.dataset.climate];
      if (sample) btn.addEventListener('click', () => sendSample(Object.assign({}, GOOD_SAMPLE, sample), BAD_REPEAT));
    });
    on('#btn-pur-on', 'click', () => sendChecked('purifier_set', { on: true }));
    on('#btn-pur-off', 'click', () => sendChecked('purifier_set', { on: false }));
    on('#sel-plug-fail', 'change', (e) => { const v = e.target.value; if (FAILS.indexOf(v) >= 0) sendMock({ fail: v }); });
    on('#tg-plug-idle', 'change', (e) => sendMock({ power_w: e.target.checked ? 0 : MOCK_RUN_W }));
    on('#btn-ups-send', 'click', () => { const p = readUps(); if (p) send('ups_reading', p); });
  }

  /* ---------- 그리기 ---------- */
  function setChip(sel, text, cls) { const el = $(sel); if (!el) return; el.textContent = text; el.className = 'chip' + (cls ? ' ' + cls : ''); }
  function setText(sel, text) { const el = $(sel); if (el) el.textContent = text; }
  function nowOf(s) { const t = s && typeof s.now_iso === 'string' ? Date.parse(s.now_iso) : NaN; return isNaN(t) ? Date.now() : t; }
  const AIR_CLS = { ok: 'primary', stale: 'warn', off: '' };

  function airLine(ra, a) {
    const RA = global.TemiRoomAir;
    const parts = [`등급 ${a.grade || '-'}`, `PM2.5 ${RA.fmt(a.pm25)}`, `PM10 ${RA.fmt(a.pm10)}`, `${RA.fmt(a.temp, 1)}°`, `습도 ${RA.fmt(a.hum)}%`];
    if (a.ago) parts.push(`갱신 ${a.ago}`);
    if (ra.bad_count != null) parts.push(`bad_count ${ra.bad_count}`);
    if (ra.window_asked_at) parts.push(`창문 질문 ${RA.clockOf(ra.window_asked_at)}`);
    if (ra.announce_at) parts.push(`말한 때 ${RA.clockOf(ra.announce_at)}`);
    if (ra.pending_line && ra.pending_line.text) parts.push(`미룬 말 "${ra.pending_line.text}"`);
    if (a.note) parts.push(a.note);
    return parts.join(' · ');
  }
  /* 신호 플러그 모드 (SPEC 20.13, purifier.mode 'signal'): 1번 전력으로 본 running·confirm, 1번을 다시 켠 시각, mock 루틴 */
  function signalParts(raw) {
    if (raw.mode !== 'signal') return [];
    const parts = ['mode signal', `running ${raw.running === true ? 'true' : raw.running === false ? 'false' : '-'}`, `confirm ${raw.confirm || '-'}`];
    if (raw.meter_error) parts.push(`meter_error ${raw.meter_error}`);
    if (raw.meter_off_fixed_at) parts.push(`1번 다시 켬 ${global.TemiRoomAir ? global.TemiRoomAir.clockOf(raw.meter_off_fixed_at) : raw.meter_off_fixed_at}`);
    if (raw.mock && raw.mock.routine) parts.push(`mock 루틴 ${raw.mock.routine}`);
    return parts;
  }
  function purifierLine(raw, p) {
    const parts = [`provider ${raw.provider || '-'}`, `by ${raw.by || '-'}`];
    if (p.since) parts.push(p.since);
    if (raw.pending) parts.push(`pending ${raw.pending}`);
    if (p.powerW !== null) parts.push(`${p.powerW} W`);
    if (raw.warning) parts.push(`warning ${raw.warning}`);
    if (raw.error_kind) parts.push(`error_kind ${raw.error_kind}`);
    if (raw.error) parts.push(`error ${raw.error}`);
    return parts.concat(signalParts(raw)).join(' · ');
  }
  function renderAir(s, RA) {
    const ra = s.room_air;
    const a = RA && ra ? RA.airView(ra, nowOf(s)) : null;
    if (!a) { setChip('#air-status', 'room_air: (서버 미반영)', ''); setText('#air-line', '-'); }
    else { setChip('#air-status', `room_air: ${a.status}`, AIR_CLS[a.status]); setText('#air-line', airLine(ra, a)); }
    const raw = ra && ra.purifier;
    syncMock(raw);
    const p = RA && raw ? RA.purifierView(raw) : null;
    if (!p) { setChip('#pur-status', '(서버 미반영)', ''); setText('#pur-line', '-'); return; }
    const cls = p.notes.some((n) => n.level === 'danger') ? 'danger' : p.pending || p.notes.length ? 'warn' : p.on ? 'primary' : '';
    setChip('#pur-status', `${p.label} · ${p.providerText}`, cls);
    setText('#pur-line', purifierLine(raw, p) + (p.notes.length ? ` · ${p.notes.map((n) => n.text).join(' / ')}` : ''));
  }
  function upsLine(pp) {
    const keys = ['battery_mv', 'input_mv', 'current_ma', 'charging', 'low', 'fail', 'percent', 'on_battery'];
    return keys.map((k) => `${k} ${pp[k] === undefined ? '-' : pp[k]}`).join(' · ') + ` · 갱신 ${pp.updated_at || '-'}`;
  }
  function renderUps(s, RA) {
    const pp = s.pi_power;
    const v = RA && pp ? RA.powerView(pp, nowOf(s)) : null;
    if (!v) { setChip('#ups-status', '(서버 미반영)', ''); setText('#ups-line', '-'); return; }
    setChip('#ups-status', v.text, v.level === 'danger' ? 'danger' : v.level === 'warning' ? 'warn' : v.level === 'ok' ? 'primary' : '');
    setText('#ups-line', upsLine(pp));
  }
  /* 온습도 행동 상태 (SPEC 20.15): 이어지는 조건·미룬 말·말한 시각 */
  function renderClimate(s) {
    const cl = s.room_air && s.room_air.climate;
    if (!cl) { setText('#climate-line', '(서버 미반영)'); return; }
    const kinds = ['hot', 'cold', 'dry', 'humid'];
    const on = kinds.filter((k) => cl.streak && cl.streak[k] > 0).map((k) => `${k} ${cl.streak[k]}번`);
    const said = kinds.filter((k) => cl.said_at && cl.said_at[k]).map((k) => `${k} ${String(cl.said_at[k]).slice(11, 19)}`);
    const pend = cl.pending ? `미룸 ${cl.pending.kinds.join('·')}` : '';
    setText('#climate-line', [on.length ? `이어짐 ${on.join(', ')}` : '조건 없음', pend, said.length ? `말함 ${said.join(', ')}` : ''].filter(Boolean).join(' · '));
  }
  function render(s) {
    if (!s) return;
    const RA = global.TemiRoomAir || null;
    renderAir(s, RA);
    renderUps(s, RA);
    renderClimate(s);
  }

  global.SimRoomAir = { bind, render, BAD_SAMPLE, GOOD_SAMPLE, MOCK_RUN_W };
})(window);
