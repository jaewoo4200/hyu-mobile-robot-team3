/* 부모 앱 홈 「방 공기」 카드와 라즈베리파이 배터리 줄 (SPEC 20.7·22.2). app.js 의 viewHome 이 card(S)·powerLine(S) 을 부른다.
 * - 글자는 /shared/room_air.js(TemiRoomAir)가 만들고 여기서는 HTML 만 짠다. 서버 상태에 room_air·pi_power 가 없으면(옛 서버) '' 을 돌려준다.
 * - 카드: 등급(색)·초미세먼지·미세먼지·온도·습도·갱신 시각("n분 전"), 공기청정기 켜짐/꺼짐과 버튼
 *   (data-act="purifier" data-arg="on|off" → app.js 가 purifier_set {on} 을 보낸다, role parent → by "parent"),
 *   센서 stale·플러그 응답 없음·계정 확인 필요·플러그 없음·대기(0 W) 안내.
 *   신호 플러그 모드(SPEC 20.13, purifier.mode 'signal')면 1번 전력으로 본 실제 동작("돌아가는 중 · 23 W" / "켜라고 했는데 전기를 안 써요")도.
 * - "n분 전"·"UPS 정보 없음(10분)"은 서버 시각 기준: 상태의 now_iso 를 처음 본 때의 기기 시각과의 차이를 더해 잰다.
 *   ws.js 의 clock 메시지는 상태의 now_iso 를 그 자리에서 바꾸므로, app.js 가 clock 을 받을 때 noteServerTime(S) 로 바로 다시 잰다
 *   (안 그러면 다음 그리기 때 최대 1분 늦은 차이를 잰다).
 * - ?mock=1 상태·프리셋(air_bad·air_stale·air_off·plug_off·plug_fail·plug_auth·plug_config·plug_idle·plug_signal_ok·plug_signal_no_power·
 *   ups_battery·ups_low·ups_none)도 여기에 둔다(app.js 를 키우지 않게).
 * 옛 웹뷰 규칙(부모 앱은 경고만): ?.·??·객체 spread·async 를 쓰지 않는다. */
(function (global) {
  const RA = global.TemiRoomAir;
  const KST_OFFSET_MS = 9 * 60 * 60 * 1000;
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }
  const svg = (body, size) => `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
  const FAN = (s) => svg('<circle cx="12" cy="12" r="1.6"/><path d="M12 10.4C11 6 13 3.5 15.5 4.3c2.2.7 1.6 4-3.5 6.1M13.6 12c4.4-1 6.9 1 6.1 3.5-.7 2.2-4 1.6-6.1-3.5M12 13.6c1 4.4-1 6.9-3.5 6.1-2.2-.7-1.6-4 3.5-6.1M10.4 12C6 13 3.5 11 4.3 8.5c.7-2.2 4-1.6 6.1 3.5"/>', s);
  const BATTERY = (s) => svg('<rect x="3" y="7" width="16" height="10" rx="2"/><path d="M21 10.5v3"/><path d="M6 10v4M9 10v4"/>', s);

  /* 서버 시각 추정: now_iso 를 처음 본 순간의 차이를 기억한다 (Temi 화면 serverSkewMs 와 같은 방식) */
  let seenIso = null, skewMs = 0;
  function serverNowMs(S) {
    const iso = S && S.now_iso;
    if (iso !== seenIso) {
      seenIso = iso;
      const t = typeof iso === 'string' ? Date.parse(iso) : NaN;
      skewMs = isNaN(t) ? 0 : t - Date.now();
    }
    return Date.now() + skewMs;
  }

  function valCell(value, label) { return `<div><b>${esc(value)}</b><span>${esc(label)}</span></div>`; }
  function values(a) {
    const deg = a.temp === null ? '—' : `${RA.fmt(a.temp, 1)}°`;
    const pct = a.hum === null ? '—' : `${RA.fmt(a.hum)}%`;
    return `<div class="air-vals${a.status === 'stale' ? ' stale' : ''}">${valCell(RA.fmt(a.pm25), '초미세먼지')}${valCell(RA.fmt(a.pm10), '미세먼지')}${valCell(deg, '온도')}${valCell(pct, '습도')}</div>`;
  }
  function note(level, text) { return `<div class="air-note ${esc(level)}">${esc(text)}</div>`; }
  /* 신호 플러그 모드 (SPEC 20.13, 서버 purifier.mode 'signal' 일 때만): 2번을 켜고 끈 뒤 1번 전력으로 본 실제 동작.
   * {sub: 줄 아래 글, note: {level, text}|null} 또는 null(보통 모드·아직 모름) */
  const SIGNAL_TEXT = {
    waitOn: '켜졌는지 확인하는 중…', waitOff: '꺼졌는지 확인하는 중…', running: '돌아가는 중',
    noPower: '켜라고 했는데 전기를 안 써요 — 스마트싱스 루틴을 확인해 주세요', stillOn: '끄라고 했는데 아직 전기를 써요 — 스마트싱스 루틴을 확인해 주세요',
    meterFail: '전력 확인 플러그(1번) 응답 없음 — 정말 도는지 몰라요', meterFixed: '전원 플러그(1번)가 꺼져 있어서 다시 켰어요',
  };
  function signalView(raw) {
    if (!raw || raw.mode !== 'signal') return null;
    const w = RA.num(raw.power_w);
    const watt = w === null ? '' : ` · ${RA.fmt(w, 1)} W`;
    const fixed = RA.clockOf(raw.meter_off_fixed_at);
    const fixedNote = fixed ? { level: 'gray', text: `${fixed} ${SIGNAL_TEXT.meterFixed}` } : null;
    if (raw.confirm === 'waiting') return { sub: raw.state === 'off' ? SIGNAL_TEXT.waitOff : SIGNAL_TEXT.waitOn, note: fixedNote };
    if (raw.meter_error || raw.confirm === 'error') return { sub: '', note: { level: 'warning', text: SIGNAL_TEXT.meterFail } };
    if (raw.running === true) {
      return { sub: SIGNAL_TEXT.running + watt, note: raw.state === 'off' && raw.confirm === 'still_on' ? { level: 'warning', text: SIGNAL_TEXT.stillOn } : fixedNote };
    }
    if (raw.running === false && raw.state === 'on') return { sub: '', note: { level: 'warning', text: SIGNAL_TEXT.noPower + watt } };
    return fixedNote ? { sub: '', note: fixedNote } : null;
  }
  function purifierRow(p, sig) {
    if (!p) return '';
    const base = [p.by, p.since].filter(Boolean).join(' · ') || (p.provider === 'mock' ? p.providerText : '');
    const sub = [sig && sig.sub, base].filter(Boolean).join(' · ');
    const sigNote = sig && sig.note ? note(sig.note.level, sig.note.text) : '';
    const btn = `<button class="btn sm ${p.wantOn ? 'soft' : 'ghost'}" data-act="purifier" data-arg="${p.wantOn ? 'on' : 'off'}"${p.canToggle ? '' : ' disabled'}>${p.wantOn ? '켜기' : '끄기'}</button>`;
    return `<div class="air-pur">
        <span class="icon-circle sm ${p.on ? 'blue' : 'gray'}">${FAN(20)}</span>
        <span class="grow"><div class="t">공기청정기 <b class="${p.on ? 'on' : ''}">${esc(p.label)}</b></div>${sub ? `<div class="s ellipsis">${esc(sub)}</div>` : ''}</span>
        ${btn}
      </div>${p.notes.map((n) => note(n.level, n.text)).join('')}${sigNote}`;
  }
  /* 홈 「방 공기」 카드. room_air 가 없으면 '' */
  function card(S) {
    const ra = S && S.room_air;
    const a = RA ? RA.airView(ra, serverNowMs(S)) : null;
    if (!a) return '';
    const grade = a.grade ? `<span class="air-grade g-${esc(a.gradeKey)}">${esc(a.grade)}</span>` : '';
    const head = `<div class="air-head"><span class="air-title">방 공기</span>${grade}<span class="grow"></span>${a.ago ? `<span class="air-ago">${esc(a.ago)}</span>` : ''}</div>`;
    const body = a.status === 'off' ? '' : values(a);
    return `<div class="card air-card">${head}${body}${a.note ? note(a.status === 'stale' ? 'warning' : 'gray', a.note) : ''}${purifierRow(RA.purifierView(ra.purifier), signalView(ra.purifier))}</div>`;
  }
  /* 기기 상태 줄 "라즈베리파이 배터리 약 70% · 충전 중". pi_power 가 없으면 '' */
  function powerLine(S) {
    const v = RA && S ? RA.powerView(S.pi_power, serverNowMs(S)) : null;
    if (!v) return '';
    return `<div class="dev-line ${esc(v.level)}">${BATTERY(16)}<span class="ellipsis">${esc(v.text)}</span></div>`;
  }

  /* ---------- ?mock=1 ---------- */
  function kstIso(agoMs) { return new Date(Date.now() + KST_OFFSET_MS - (agoMs || 0)).toISOString().replace('Z', '+09:00'); }
  function mockState() {
    return {
      room_air: { status: 'ok', pm25: 41, pm10: 55, temp: 23.4, hum: 41, grade: '나쁨', updated_at: kstIso(60000), bad_count: 2, good_since: null,
        purifier: { provider: 'mock', state: 'on', by: 'auto', since: kstIso(4 * 60000), pending: null, error: null, last_try_at: kstIso(4 * 60000), power_w: 28 },
        window_asked_at: kstIso(4 * 60000), announce_at: kstIso(4 * 60000), pending_line: null },
      pi_power: { battery_mv: 8100, input_mv: 5100, current_ma: 600, charging: true, low: false, fail: false, percent: 70, on_battery: false, updated_at: kstIso(30000) },
    };
  }
  /* mock 의 purifier_set: 바로 켜고 끈다(실제 플러그 응답·자동 판단은 서버 몫). 서버처럼 플러그 없음·설정 안 됨·계정 오류면 그대로 둔다 */
  function mockCmd(st, p) {
    const pur = st.room_air && st.room_air.purifier;
    if (!RA.plugReady(pur)) return;
    pur.state = p && p.on ? 'on' : 'off'; pur.by = 'parent'; pur.since = kstIso(0); pur.pending = null;
  }
  const PURIFIER_PRESETS = {
    plug_off: { provider: 'off', state: 'unknown', by: null, since: null, power_w: null },
    plug_fail: { error: 'timeout', error_kind: 'unreachable' },
    plug_auth: { error: 'TPAP_CREDENTIALS', error_kind: 'auth' },
    plug_config: { state: 'unknown', by: null, since: null, power_w: null, error: null, error_kind: 'config' },   // .env 비어 있음 (20.6, 글은 TemiRoomAir 기본값)
    plug_idle: { power_w: 0, warning: 'no_power' },
    /* 신호 플러그 모드 (SPEC 20.13): 루틴이 돌아 23 W / 루틴이 안 돌아 0 W */
    plug_signal_ok: { mode: 'signal', state: 'on', power_w: 23, running: true, confirm: 'ok', meter_error: null, meter_off_fixed_at: null },
    plug_signal_no_power: { mode: 'signal', state: 'on', power_w: 0, running: false, confirm: 'no_power', meter_error: null, meter_off_fixed_at: null },
  };
  function mockPreset(st, name) {
    const ra = st.room_air, pp = st.pi_power;
    if (!ra || !pp) return false;
    if (Object.prototype.hasOwnProperty.call(PURIFIER_PRESETS, name)) { Object.assign(ra.purifier, PURIFIER_PRESETS[name]); return true; }
    switch (name) {
      case 'air_bad': Object.assign(ra, { pm25: 80, pm10: 160, grade: '매우 나쁨', updated_at: kstIso(0) }); return true;
      case 'air_stale': Object.assign(ra, { status: 'stale', updated_at: kstIso(7 * 60000) }); return true;
      case 'air_off': Object.assign(ra, { status: 'off', pm25: null, pm10: null, temp: null, hum: null, grade: null, updated_at: null }); return true;
      case 'ups_battery': Object.assign(pp, { battery_mv: 7800, input_mv: 0, current_ma: -900, charging: false, percent: 40, on_battery: true }); return true;
      case 'ups_low': Object.assign(pp, { battery_mv: 7520, input_mv: 0, current_ma: -900, charging: false, low: true, percent: 12, on_battery: true }); return true;
      case 'ups_none': pp.updated_at = kstIso(11 * 60000); return true;
      default: return false;
    }
  }

  global.ParentRoomAir = { card, powerLine, noteServerTime: serverNowMs, mockState, mockCmd, mockPreset };
})(window);
