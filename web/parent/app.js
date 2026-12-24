/*
 * 하원 퀘스트 Temi · 부모 앱 (시안 ①~⑭, 360×760)
 * - 서버 상태(SPEC 4절)를 /shared/ws.js 로 받아 상태 기반으로 렌더링한다. 클라이언트는 자체 상태를 만들지 않는다.
 * - 명령 이름은 SPEC 5.2절 그대로 (upsert_quest, set_reward, approve, set_delay, apply_reorder,
 *   remote_connect, remote_goto, remote_say, call_answer, send_sticker, mark_message_seen, parent_override, make_report).
 * - ?mock=1 : 서버 없이 SPEC 4절 샘플 상태를 하드코딩해 띄운다. 키 1~9,0,-,=,[,] 로 화면 ①~⑭ 전환.
 * - [SPEC 변경 요청] ⑩ 통화 끊기는 SPEC 5.2(부모 cmd)에 없어 5.1의 `end_call`(Temi cmd)을 보낸다.
 *   현재 서버(server/app/state.py apply)는 cmd별 role 검사를 하지 않아 부모가 보낸 end_call도 처리되지만,
 *   SPEC 5.2에 `end_call {}`(또는 부모용 끊기 cmd)을 추가해 명시해 주길 요청한다. 화면은 call.status가
 *   바뀔 때까지 통화 화면을 유지한다(상태 기반).
 * - SPEC 10절(2026-11-10 팀 피드백) 반영: 「내일 준비」 화면(supplies, cmd `supply_parent`), 알림 `link`로 화면 이동,
 *   설정 연령대(`set_child {age_band}`), 통화 체인(엄마 → 아빠 → 영상 메시지), 챙기기 퀘스트(type `pack`), 기분 6개.
 * - SPEC 14·15절(2026-11-11) 반영: 홈 날씨 한 줄(state.weather — status ok 일 때만, error 면 작은 안내),
 *   ⑩ 실제 영상통화(call.native dialing 이면 받기/거절 대신 "temi 앱에서 받아 주세요", connected 실제면 temi 앱 안내),
 *   ⑭ 설정 「영상통화 연결」 — 엄마(slot parent)·둘째 보호자(slot second)마다 [관리자(admin) / call.available 이름 / 연습 통화(null)]
 *   → cmd `set_call_contact {slot, contact}`. 지금 값은 call.contacts, 목록은 Temi 화면이 알린 call.available [{name, role, admin}].
 *   (SPEC 15.3: 실제 통화 중 call_answer 는 서버가 거절 — 그래서 dialing 동안은 받기/거절 버튼을 보이지 않는다.)
 * - ?mock=1&screen=<화면 키>[&id=<퀘스트 id>] : 그 화면으로 바로 시작(헤드리스 캡처용).
 *   ?preset=a,b : mock 상태 변형 — supplies_after, supplies_check, supplies_listen, supplies_empty, pack_done,
 *   call_dad, call_message, preschool, toast_supplies, call_native(실제 통화 거는 중), weather_error.
 * - SPEC 20.7·22.2(2026-12-01) 반영: 홈 「방 공기」 카드(room_air — 등급·값·갱신 시각·공기청정기 켜고 끄기 → cmd `purifier_set {on}`)와
 *   라즈베리파이 배터리 줄(pi_power). 그리는 것은 room_air.js(ParentRoomAir) — mock 프리셋 air_bad, air_stale, air_off, plug_off,
 *   plug_fail, plug_auth, plug_config, plug_idle, ups_battery, ups_low, ups_none 도 거기에 있다.
 * - SPEC 23.6(2026-12-08) 반영: 홈 기기 상태 줄 「Temi 배터리 54% · 충전 중」(robot.battery)과 「충전하러 보내기」 버튼(cmd `send_to_charge {}`,
 *   이미 충전 중이면 끔, 거절되면 사유 토스트). 그리는 것은 charge.js(ParentCharge) — mock 프리셋 temi_low, temi_charging, temi_none, temi_pending.
 * - 현관 확인(2026-12-18 사용자 결정, 팀 확정 전): 홈·⑦ 맨 위 배너(safety.visitor — [아니에요]/[제가 왔어요], 경계 중 [경계 풀기]/[제가 왔어요]
 *   → cmd `door_visitor {answer: not_home|home|clear}`, 카메라 최근 프레임)와 ⑦ 카드 type door_visitor. 그리는 것은 door_visitor.js
 *   (ParentDoorVisitor) — mock 프리셋 door_visitor, door_alert.
 * - SPEC 26(2026-12-18, 팀 확정 전) 반영: ⑨ 방향 버튼은 누르는 동안 cmd `remote_drive` 를 되풀이해 보낸다(drive.js — 누르는 동안은 서버 상태로
 *   화면을 다시 그리지 않는다), ⑩ 「Temi에게 영상통화 걸기」 → cmd `parent_call {}`(temi_call.js — 휴대폰 temi 앱이 울린다).
 *   mock 프리셋 drive_old(옛 Temi 앱), drive_none(로봇 화면 없음), call_asked, call_failed.
 */
(function () {
  'use strict';

  const MOCK = new URLSearchParams(location.search).get('mock') === '1';
  const LS_KEY = 'temiquest.parent.connected';
  const TEMI_NAME = '거실 Temi';
  const TEMI_ID = 'T-2041';
  const PAIR_CODE = '482915';
  const CAMERA_URL = '/api/camera/latest.jpg';

  /* ------------------------------------------------------------------ 유틸 */
  const $ = (sel, el) => (el || document).querySelector(sel);
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }
  const WEEK = ['일', '월', '화', '수', '목', '금', '토'];
  function fmtDay(day) {
    // "2026-11-02" → "11월 2일 일요일"
    if (!day) return '';
    const d = new Date(day + 'T00:00:00');
    if (isNaN(d)) return day;
    return `${d.getMonth() + 1}월 ${d.getDate()}일 ${WEEK[d.getDay()]}요일`;
  }
  function fmtDayShort(day) {
    if (!day) return '';
    const d = new Date(day + 'T00:00:00');
    if (isNaN(d)) return day;
    return `${d.getMonth() + 1}월 ${d.getDate()}일`;
  }
  function addMinutes(hhmm, min) {
    if (!/^\d{1,2}:\d{2}$/.test(hhmm || '')) return hhmm || '';
    const [h, m] = hhmm.split(':').map(Number);
    const t = ((h * 60 + m + (min || 0)) % (24 * 60) + 24 * 60) % (24 * 60);
    return `${String(Math.floor(t / 60)).padStart(2, '0')}:${String(t % 60).padStart(2, '0')}`;
  }
  function fmtDur(sec) {
    sec = Math.max(0, Math.round(sec || 0));
    return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')}`;
  }
  function fmtDurLong(sec) {
    sec = Math.max(0, Math.round(sec || 0));
    return `${String(Math.floor(sec / 60)).padStart(2, '0')}:${String(sec % 60).padStart(2, '0')}`;
  }
  function when(at) { return S && at && at === S.now ? '방금' : (at || ''); }
  const LOC = { home_base: '홈베이스', entrance: '현관', toy_box: '정리 구역', toy_box_side: '정리 구역 측면', toy_box1: '1번 바구니 앞', toy_box2: '2번 바구니 앞', toy_box3: '3번 바구니 앞', reading: '독서 구역', kitchen_watch: '주방 안전문 앞', living: '거실', child_room: '아이 방', test_spot: '테스트 위치', here: '아까 그 자리' };  // here: 로봇 보고 전용 (원격 이동 목록에는 없음, SPEC 12.3)
  const QSTATUS = { pending: '대기', active: '진행 중', done: '완료', partial: '부분 완료', hold: '보류', awaiting_approval: '승인 대기' };
  const TSTATUS = { waiting: ['남음', 'gray'], rescued: ['구조됨', 'success'], wrong_box: ['다른 상자', 'partial'], on_floor: ['바닥에 있음', 'partial'], missing: ['못 찾음', 'danger'] };
  const ORDINAL = n => `${n}번째`;
  const LEVEL_KO = { danger: '위험', warning: '주의', success: '완료', info: '알림' };

  /* ------------------------------------------------------------------ 아이콘 (인라인 SVG, 외부 리소스 없음) */
  const svg = (body, size) => `<svg width="${size || 22}" height="${size || 22}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
  const I = {
    home: s => svg('<path d="M3 11.5 12 4l9 7.5"/><path d="M5.5 10.5V20h13v-9.5"/><path d="M10 20v-5h4v5"/>', s),
    list: s => svg('<path d="M8 6h13M8 12h13M8 18h13"/><circle cx="4" cy="6" r="1" fill="currentColor"/><circle cx="4" cy="12" r="1" fill="currentColor"/><circle cx="4" cy="18" r="1" fill="currentColor"/>', s),
    bell: s => svg('<path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15Z"/><path d="M10 20a2 2 0 0 0 4 0"/>', s),
    chart: s => svg('<path d="M5 20V10M12 20V4M19 20v-7"/>', s),
    gear: s => svg('<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1 7 17M17 7l2.1-2.1"/>', s),
    back: s => svg('<path d="m15 5-7 7 7 7"/>', s),
    chev: s => svg('<path d="m9 5 7 7-7 7"/>', s),
    toy: s => svg('<circle cx="12" cy="13" r="6"/><circle cx="7" cy="7" r="2.5"/><circle cx="17" cy="7" r="2.5"/><circle cx="10" cy="12" r=".8" fill="currentColor"/><circle cx="14" cy="12" r=".8" fill="currentColor"/><path d="M10.5 15.5c1 .8 2 .8 3 0"/>', s),
    book: s => svg('<path d="M5 4h11a2 2 0 0 1 2 2v14H7a2 2 0 0 1-2-2Z"/><path d="M5 18a2 2 0 0 1 2-2h11"/>', s),
    gift: s => svg('<rect x="3" y="9" width="18" height="12" rx="2"/><path d="M3 13h18M12 9v12"/><path d="M12 9c-2-4-7-3-5 0M12 9c2-4 7-3 5 0"/>', s),
    clock: s => svg('<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>', s),
    video: s => svg('<rect x="3" y="7" width="13" height="10" rx="2"/><path d="m16 11 5-3v8l-5-3"/>', s),
    phone: s => svg('<path d="M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2Z"/>', s),
    mic: s => svg('<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>', s),
    chat: s => svg('<path d="M4 5h16v11H9l-5 4Z"/>', s),
    pin: s => svg('<path d="M12 21s-6-6.5-6-11a6 6 0 0 1 12 0c0 4.5-6 11-6 11Z"/><circle cx="12" cy="10" r="2"/>', s),
    check: s => svg('<path d="m5 12 4.5 4.5L19 7"/>', s),
    warn: s => svg('<path d="M12 4 2.5 20h19Z"/><path d="M12 10v4M12 17h.01"/>', s),
    hand: s => svg('<path d="M8 13V6a1.5 1.5 0 0 1 3 0v6M11 11V4.5a1.5 1.5 0 0 1 3 0V12M14 11.5V6a1.5 1.5 0 0 1 3 0v8a6 6 0 0 1-6 6h-1a6 6 0 0 1-5-3l-2.5-4a1.5 1.5 0 0 1 2.5-1.5L8 13"/>', s),
    door: s => svg('<path d="M5 21V4a1 1 0 0 1 1-1h12a1 1 0 0 1 1 1v17"/><path d="M3 21h18"/><circle cx="15" cy="12" r="1" fill="currentColor"/>', s),
    play: s => svg('<path d="M8 5v14l11-7Z" fill="currentColor"/>', s),
    star: s => svg('<path d="m12 3 2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1-4.4-4.3 6.1-.9Z" fill="currentColor" stroke="none"/>', s),
    heart: s => svg('<path d="M12 20s-7-4.5-7-10a4 4 0 0 1 7-2.5A4 4 0 0 1 19 10c0 5.5-7 10-7 10Z" fill="currentColor" stroke="none"/>', s),
    thumb: s => svg('<path d="M7 11v9H4v-9Zm3 9h7a2 2 0 0 0 2-1.6l1-6A2 2 0 0 0 18 10h-4V6a2 2 0 0 0-2-2l-2 7v9Z"/>', s),
    plus: s => svg('<path d="M12 5v14M5 12h14"/>', s),
    minus: s => svg('<path d="M5 12h14"/>', s),
    refresh: s => svg('<path d="M20 12a8 8 0 1 1-2.3-5.7"/><path d="M20 4v5h-5"/>', s),
    // 날씨 (SPEC 14.7 홈 한 줄): WMO 코드 → wxIcon
    sun: s => svg('<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4"/>', s),
    cloud: s => svg('<path d="M7 18.5h10.5a4 4 0 0 0 .4-8 5.5 5.5 0 0 0-10.6 1.4A3.3 3.3 0 0 0 7 18.5Z"/>', s),
    rain: s => svg('<path d="M7 14.5h10.5a3.5 3.5 0 0 0 .3-7 5 5 0 0 0-9.6 1.2A2.9 2.9 0 0 0 7 14.5Z"/><path d="m8.5 17.5-1 2.5M12.5 17.5l-1 2.5M16.5 17.5l-1 2.5"/>', s),
    snow: s => svg('<path d="M7 14h10.5a3.5 3.5 0 0 0 .3-7 5 5 0 0 0-9.6 1.2A2.9 2.9 0 0 0 7 14Z"/><path d="M8.5 18h.01M12.5 20h.01M16 18h.01"/>', s),
    hangup: s => svg('<path d="M4 14c4-4 12-4 16 0l-2 3-3.5-1.5v-2.5a9 9 0 0 0-5 0v2.5L6 17Z" fill="currentColor" stroke="none"/>', s),
    cam: s => svg('<path d="M4 8h3l2-3h6l2 3h3v11H4Z"/><circle cx="12" cy="13" r="3"/>', s),
    user: s => svg('<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>', s),
    bag: s => svg('<path d="M5.5 8h13l-1 12.5h-11Z"/><path d="M9 10V7a3 3 0 0 1 6 0v3"/>', s),
    cart: s => svg('<path d="M3 4h2.2l2.1 10.6a1 1 0 0 0 1 .8h8.4a1 1 0 0 0 1-.8L19.5 8H6.1"/><circle cx="9.5" cy="19" r="1.3"/><circle cx="16.5" cy="19" r="1.3"/>', s),
    speaker: s => svg('<path d="M4 10v4h3.5L12 17.5v-11L7.5 10Z"/><path d="M15.5 9.5a3.5 3.5 0 0 1 0 5M18 7.5a6.5 6.5 0 0 1 0 9"/>', s),
  };
  const QICON = t => (t === 'reading_quiz' ? I.book() : t === 'pack' ? I.bag() : I.toy());

  /* ------------------------------------------------------------------ SPEC 14 날씨 한 줄 */
  function wxIcon(code, s) {
    const c = Number(code);
    if (c === 0 || c === 1) return I.sun(s);
    if ((c >= 51 && c <= 67) || (c >= 80 && c <= 82) || (c >= 95 && c <= 99)) return I.rain(s);
    if ((c >= 71 && c <= 77) || c === 85 || c === 86) return I.snow(s);
    return I.cloud(s);
  }
  // "안산 6° 대체로 맑음 · 미세먼지 나쁨 · 내일 비 0%" (status ok 일 때만, error 면 작은 안내, 그 밖에는 없음)
  function weatherLine() {
    const w = S && S.weather;
    if (!w) return '';
    if (w.status === 'error' && !w.now) return `<div class="wx-line muted">${I.cloud(16)}<span class="ellipsis">날씨를 가져오지 못했어요</span></div>`;
    if (w.status !== 'ok' || !w.now) return '';
    const n = w.now;
    const parts = [`<b>${esc(w.place || '')} ${esc(Math.round(Number(n.temp)))}°</b> ${esc(n.text || '')}`];
    if (w.air && w.air.grade) parts.push(`미세먼지 <b class="${/나쁨/.test(w.air.grade) ? 'bad' : ''}">${esc(w.air.grade)}</b>`);
    if (w.tomorrow && w.tomorrow.pop != null) parts.push(`내일 비 <b class="${Number(w.tomorrow.pop) >= 50 ? 'blue' : ''}">${esc(w.tomorrow.pop)}%</b>`);
    return `<div class="wx-line">${wxIcon(n.code, 16)}<span class="ellipsis">${parts.join(' · ')}</span></div>`;
  }

  /* ------------------------------------------------------------------ SPEC 20.7·22.2 방 공기 카드 · 라즈베리파이 배터리 줄 (room_air.js) */
  function roomAirHome() {
    const R = window.ParentRoomAir;
    return R ? R.card(S) + R.powerLine(S) : '';
  }
  /* SPEC 23.6 Temi 배터리 줄 · 충전하러 보내기 (charge.js) */
  function chargeHome() {
    const C = window.ParentCharge;
    return C ? C.line(S) : '';
  }
  /* 현관 확인 배너 (door_visitor.js, 2026-12-18) — 확인 중일 때만 */
  function doorBanner() {
    const D = window.ParentDoorVisitor;
    return D ? D.banner(S) : '';
  }

  /* ------------------------------------------------------------------ SPEC 15 실제 영상통화 */
  // 지금 단계의 실제 통화(call.native). attempt 가 다르면 예전 통화 → null
  function nativeCall(c) {
    const n = c && c.native;
    if (!n || !n.state) return null;
    if (!n.incoming && n.attempt != null && c.attempt != null && n.attempt !== c.attempt) return null;
    return n;
  }

  /* ------------------------------------------------------------------ SPEC 10절 보조 */
  const MOOD_KO = { good: '좋아', soso: '그냥 그래', tired: '피곤해', hungry: '배고파', upset: '속상해', annoyed: '짜증나' };
  const AGE_BANDS = [['preschool', '어린이집·유치원'], ['lower', '초등 저학년'], ['upper', '초등 고학년']];
  const CHAIN_RESULT = { declined: '거절', missed: '안 받음', connected: '받음' };
  // 받침 유무로 조사 고르기: josa('지우', '이가/가') → '지우가', josa('민준', '이가/가') → '민준이가'
  function josa(word, pair) {
    const w = String(word == null ? '' : word);
    const parts = pair.split('/');
    const c = w.charCodeAt(w.length - 1);
    const batchim = c >= 0xAC00 && c <= 0xD7A3 && (c - 0xAC00) % 28 !== 0;
    return w + (batchim ? parts[0] : parts[1]);
  }
  function schoolWord() { return S && S.child && S.child.age_band === 'preschool' ? '유치원' : '학교'; }
  function fmtKoTime(hhmm) {
    // "19:26" → "저녁 7:26"
    const m = /^(\d{1,2}):(\d{2})/.exec(hhmm || '');
    if (!m) return hhmm || '';
    const h = Number(m[1]);
    const part = h < 12 ? '오전' : h < 18 ? '오후' : '저녁';
    return `${part} ${h % 12 === 0 ? 12 : h % 12}:${m[2]}`;
  }
  // 알림·메시지를 시간순(오래된 것 → 최신)으로. 서버는 최신을 앞에 넣고(insert(0)) mock은 뒤에 붙이므로 순서에 기대지 않는다.
  function chrono(list) {
    const t = x => `${x.day || (S && S.day) || ''} ${String(x.at || '').padStart(5, '0')}`;
    const n = x => { const m = /(\d+)$/.exec(String(x.id || '')); return m ? Number(m[1]) : 0; };
    return (list || []).slice().sort((a, b) => (t(a) < t(b) ? -1 : t(a) > t(b) ? 1 : n(a) - n(b)));
  }
  function supplyItems() { return (S && S.supplies && S.supplies.items) || []; }
  function packQuests() { return sortedQuests().filter(q => q.type === 'pack'); }
  function packQuestOf(item) {
    return (S.quests || []).filter(q => q.type === 'pack' && (q.id === item.quest_id || q.item_id === item.id)).pop() || null;
  }
  function supplyCounts() {
    const items = supplyItems();
    return {
      buy: items.filter(i => i.kind !== 'notice' && i.status === 'need' && !i.parent_status).length,
      notice: items.filter(i => i.kind === 'notice' && !i.acked).length,
      pack: packQuests().filter(q => q.status !== 'done').length,
    };
  }
  function reEsc(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }
  // 아이가 한 말에서 준비물·공지 이름을 <mark>로 강조. 공지는 "체육복 입고 오기" → "체육복 입고 오래"도 잡도록 어간+한글 꼬리를 허용.
  function markItems(text, items) {
    const html = esc(text);
    const srcs = [];
    items.forEach(it => {
      const name = esc(String(it.name || '').trim());
      if (name.length < 2) return;
      if (it.kind === 'notice') {
        const stem = name.replace(/기$/, '');
        srcs.push(reEsc(stem.length >= 2 ? stem : name) + '[가-힣]*');
        const first = name.split(/\s+/)[0];
        if (first !== name && first.length >= 2) srcs.push(reEsc(first));
      } else {
        srcs.push(reEsc(name));
      }
    });
    if (!srcs.length) return html;
    srcs.sort((a, b) => b.length - a.length);
    return html.replace(new RegExp(srcs.join('|'), 'g'), m => `<mark>${m}</mark>`);
  }
  // 링크 키가 실제 화면이면 그 화면으로
  function openLink(link) {
    if (!link || !VIEWS[link] || view.name === 'login') return false;
    if (TABS.some(t => t.name === link)) replace(link);
    else if (view.name !== link) go(link);
    return true;
  }

  /* ------------------------------------------------------------------ 상태 */
  let S = null;                // 서버 상태 스냅샷 (유일한 진실)
  let client = null;
  let view = { name: 'home', params: {} };
  let stack = [];
  let lastCallStatus = 'none';
  // 화면 전용 임시값(입력 중인 폼 등). 서버 상태를 대신하지 않는다.
  const ui = {
    todoTab: 'today',
    form: null, reward: null, delay: null,
    remote: { say: '', chat: false, camOk: false, camSrc: '', timer: null, requested: false, sayOpen: false },
    call: { connectedAt: null, sent: [], big: null, timer: null },
    settings: { notify_done: true, notify_danger: true, daily_report: false },
    login: { name: '' },
  };

  /* ------------------------------------------------------------------ 라우팅 */
  const TABS = [
    { name: 'home', label: '홈', icon: I.home },
    { name: 'todo', label: '할 일', icon: I.list },
    { name: 'alerts', label: '알림', icon: I.bell },
    { name: 'report', label: '리포트', icon: I.chart },
    { name: 'settings', label: '설정', icon: I.gear },
  ];
  const TAB_OF = { approvals: 'alerts', messages: 'alerts' };
  const NO_TAB = ['login', 'call', 'todo_edit', 'reward', 'todo_detail', 'delay', 'remote', 'supplies'];
  const SCREEN_KEYS = { '1': 'login', '2': 'home', '3': 'todo', '4': 'todo_edit', '5': 'reward', '6': 'todo_detail', '7': 'approvals', '8': 'delay', '9': 'remote', '0': 'call', '-': 'messages', '=': 'alerts', '[': 'report', ']': 'settings', 's': 'supplies' };

  function go(name, params) {
    onLeave(view.name);
    stack.push(view);
    if (stack.length > 20) stack.shift();
    view = { name, params: params || {} };
    onEnter(name);
    render();
  }
  function replace(name, params) {
    onLeave(view.name);
    stack = [];
    view = { name, params: params || {} };
    onEnter(name);
    render();
  }
  function back() {
    onLeave(view.name);
    view = stack.pop() || { name: 'home', params: {} };
    onEnter(view.name);
    render();
  }
  function onEnter(name) {
    if (!S) return;
    if (name === 'todo_edit') {
      const q = view.params.id ? (S.quests || []).find(x => x.id === view.params.id) : null;
      ui.form = q
        ? { id: q.id, type: q.type, title: q.title, points: q.points, deadline: q.deadline, toy_ids: (q.toy_ids || []).slice(), book_title: q.book_title || '' }
        : { id: null, type: 'toy_rescue', title: '', points: 30, deadline: '17:00', toy_ids: (S.toys || []).map(t => t.id), book_title: '' };
    }
    if (name === 'reward') {
      const sc = S.score || {};
      ui.reward = { goal: sc.goal || 60, reward: sc.reward || '', rules: Object.assign({ self_start: 5, before_deadline: 5, no_hint_correct: 3, combo: 5 }, sc.bonus_rules || {}) };
    }
    if (name === 'delay') {
      // 원래 귀가 예정 시각: 서버가 base_eta를 주면 그것, 없으면 eta에서 delay_min을 역산(재진입 시 이중 계산 방지)
      const par = S.parent || {};
      ui.delay = { baseEta: par.base_eta || addMinutes(par.eta || '19:00', -(par.delay_min || 0)) };
    }
    if (name === 'remote') {
      ui.remote.say = ''; ui.remote.chat = false; ui.remote.sayOpen = false;
      if (S.overlay === 'emergency') {
        ui.remote.requested = false;          // SPEC 4.8: 긴급 통화 중 원격 연결 차단 → cmd를 보내지 않음
      } else {
        ui.remote.requested = true;
        client.cmd('remote_connect', { on: true });
      }
      startCameraPoll();
    }
    if (name === 'call') startCallTimer();
  }
  function onLeave(name) {
    if (name === 'remote') {
      drive.release();               // 누르고 있었으면 먼저 멈춘다 (SPEC 26.1) — 원격 끄기보다 앞에
      stopCameraPoll();
      // on을 보냈거나 서버가 연결 중이면 서버 응답 여부와 무관하게 off를 보낸다(멱등). 경쟁 조건으로 배너가 남지 않게.
      if (ui.remote.requested || (S && S.robot && S.robot.remote_connected)) client.cmd('remote_connect', { on: false });
      ui.remote.requested = false;
    }
    if (name === 'call') stopCallTimer();
  }

  /* ------------------------------------------------------------------ 카메라 폴링 (⑨) */
  function startCameraPoll() {
    stopCameraPoll();
    const tick = () => {
      const img = new Image();
      const src = `${CAMERA_URL}?t=${Date.now()}`;
      img.onload = () => { ui.remote.camOk = true; ui.remote.camSrc = src; patchCamera(); };
      img.onerror = () => { ui.remote.camOk = false; patchCamera(); };
      img.src = src;
    };
    tick();
    ui.remote.timer = setInterval(tick, 3000);
  }
  function stopCameraPoll() { if (ui.remote.timer) clearInterval(ui.remote.timer); ui.remote.timer = null; ui.remote.camOk = false; }
  function patchCamera() {
    const cam = $('#cam-slot');
    if (cam) cam.innerHTML = cameraInner();
  }
  function cameraInner() {
    if (ui.remote.camOk) return `<img src="${esc(ui.remote.camSrc)}" alt="Temi 카메라">`;
    const connected = S && S.robot && S.robot.remote_connected;
    return `<div class="ph ${connected ? '' : 'gray'}">${I.cam(28)}<span>${connected ? '카메라 영상을 기다리는 중…' : '카메라 영상 없음'}</span></div>`;
  }

  /* ------------------------------------------------------------------ 통화 타이머 (⑩) */
  function startCallTimer() {
    stopCallTimer();
    ui.call.timer = setInterval(() => {
      const el = $('#call-timer');
      if (el && ui.call.connectedAt) el.textContent = fmtDurLong((Date.now() - ui.call.connectedAt) / 1000);
      const rec = $('#rec-timer');
      if (rec) rec.textContent = recTimerText();
    }, 1000);
  }
  function stopCallTimer() { if (ui.call.timer) clearInterval(ui.call.timer); ui.call.timer = null; }

  /* ------------------------------------------------------------------ 토스트 */
  let toastTimer = null;
  // link: 부모 앱 화면 키(SPEC 10.10, 예 "supplies"). 있으면 토스트를 눌러 그 화면으로 간다(실제 푸시 대신).
  function toast(level, title, body, link) {
    const el = $('#toast');
    const ok = !!(link && VIEWS[link]);
    el.className = `toast ${level || 'info'}${ok ? ' has-link' : ''}`;
    el.innerHTML = `<i class="bar"></i><div class="grow"><b>${esc(title)}</b>${body ? `<span>${esc(body)}</span>` : ''}</div>${ok ? `<em class="open">열기${I.chev(14)}</em>` : ''}`;
    if (ok) { el.setAttribute('data-act', 'toastOpen'); el.setAttribute('data-arg', link); }
    else { el.removeAttribute('data-act'); el.removeAttribute('data-arg'); }
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, ok ? 6000 : 4000);
  }
  // 결과(거절 사유)가 필요한 cmd. 공용 ws.js의 client.cmd는 서버 ack {ok, error}를 넘겨주지 않으므로
  // ws.js의 대체 경로와 같은 REST POST /api/cmd(SPEC 5절)로 보내 HTTP 400 detail을 받는다.
  // 상태 반영은 그대로 WebSocket 스냅샷으로 받는다. mock은 client.check()로 서버의 거절 규칙만 흉내 낸다.
  function cmdChecked(name, payload) {
    if (MOCK) {
      const err = client.check ? client.check(name, payload) : null;
      if (err) return Promise.reject(new Error(err));
      client.cmd(name, payload);
      return Promise.resolve();
    }
    const body = JSON.stringify({ role: client.role || 'parent', name: name, payload: payload || {} });
    return fetch('/api/cmd', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: body })
      .catch(function () { throw new Error('서버에 연결할 수 없어요'); })
      .then(function (r) {
        if (r.ok) return null;
        return r.json().catch(function () { return {}; }).then(function (j) {
          throw new Error(j && typeof j.detail === 'string' ? j.detail : `서버가 받지 않았어요 (HTTP ${r.status})`);
        });
      });
  }
  // notify 이벤트에 link가 없으면 같은 제목·본문의 알림(state)에서 찾는다
  function linkFor(title, body) {
    const n = chrono((S && S.parent && S.parent.notifications) || []).reverse().find(x => x.title === title && (!body || x.body === body) && x.link);
    return n ? n.link : null;
  }

  /* ------------------------------------------------------------------ 공통 조각 */
  function header(title, extra) {
    return `<div class="header"><button class="back" data-act="back" aria-label="뒤로">${I.back()}</button><h1>${esc(title)}</h1><span class="spacer"></span>${extra || ''}</div>`;
  }
  function sortedQuests() { return (S.quests || []).slice().sort((a, b) => (a.order || 99) - (b.order || 99)); }
  function questById(id) { return (S.quests || []).find(q => q.id === id); }
  function questSubtitle(q) {
    const parts = [];
    if (q.type === 'toy_rescue') {
      const total = (q.toy_ids || []).length || (S.toy_rescue && S.toy_rescue.total) || 3;
      if (q.status === 'pending') parts.push(`${total}마리 구조`);
      else {
        const toys = (S.toys || []).filter(t => (q.toy_ids || []).includes(t.id));
        const rescued = toys.filter(t => t.status === 'rescued').length;
        const left = toys.filter(t => t.status !== 'rescued').map(t => t.name);
        parts.push(`${rescued}/${total} 구조`);
        if (left.length && q.status !== 'done') parts.push(`${left.join('·')} 남음`);
      }
    } else if (q.type === 'reading_quiz') {
      if (q.status === 'awaiting_approval') parts.push('새 책, 승인 기다림');
      else if (q.status === 'pending') parts.push('퀴즈 3문제');
      else if (isQuizOf(q)) parts.push(`퀴즈 ${S.quiz.correct}/${(S.quiz.questions || []).length || 3} 맞힘`);
      else parts.push('퀴즈 3문제');
    } else if (q.type === 'pack') {
      // 챙기기: 검증 수단이 없어 아이 자기 보고(SPEC 10.3)
      if (q.status === 'done') parts.push('아이가 넣었다고 했어요(자기 보고)');
      else parts.push(`약 ${q.est_min || 2}분`);
    }
    if (q.status === 'hold') parts.push(q.reason_changed || '보류됨');
    return parts;
  }
  function isQuizOf(q) {
    return !!(S.quiz && q.type === 'reading_quiz' && (S.active_quest_id === q.id || (S.quiz.book_title && S.quiz.book_title === q.book_title)));
  }
  function badge(status) { return `<span class="badge ${esc(status)}">${esc(QSTATUS[status] || status)}</span>`; }

  /* ------------------------------------------------------------------ ① 로그인·Temi 연결 */
  function viewLogin() {
    const name = ui.login.name || (S && S.child && S.child.name) || '';
    return `<div class="page login has-cta">
      <div class="steps"><span class="done">1 계정</span><span class="now">2 Temi 연결</span><span>3 아이 등록</span></div>
      <h1>우리 집 Temi를<br>연결할게요</h1>
      <div class="sub">Temi 화면에 보이는 6자리 번호를 확인해 주세요</div>
      <div class="card temi-card">
        <div class="temi-face"></div>
        <div class="name">${esc(TEMI_NAME)}</div>
        <div class="id">${esc(TEMI_ID)} · 같은 Wi-Fi에서 찾았어요</div>
        <div class="code">${PAIR_CODE.split('').map(c => `<span>${c}</span>`).join('')}</div>
      </div>
      <div class="label">아이 이름</div>
      <input id="login-name" class="input" data-bind="login.name" value="${esc(name)}" placeholder="아이 이름" autocomplete="off">
      <div class="hint">이름은 Temi가 아이를 부를 때 사용해요</div>
    </div>
    <div class="cta"><button class="btn primary big" data-act="login">연결하고 시작하기</button></div>`;
  }

  /* ------------------------------------------------------------------ ② 홈 */
  function viewHome() {
    const sc = S.score || {};
    const arrival = (S.log || []).filter(l => l.kind === 'arrival').pop();
    const p = Math.max(0, Math.min(1, (sc.today || 0) / (sc.goal || 60)));
    const L = 251.33; // 반원 둘레 (r=80)
    const left = Math.max(0, (sc.goal || 60) - (sc.today || 0));
    const msg = left > 0 ? `${left}점 더 모으면 <b>${esc(sc.reward || '')}</b>` : `목표 달성! <b>${esc(sc.reward || '')}</b> 승인을 기다려요`;
    const last = chrono((S.parent && S.parent.notifications) || []).pop();
    const quests = sortedQuests();
    const par = S.parent || {};
    const sp = S.supplies || {};
    let supCard = '';
    if (sp.step === 'check' || sp.step === 'done') {
      const c = supplyCounts();
      const todo = c.buy + c.notice;
      supCard = `<button class="card sup-home" data-act="go" data-arg="supplies">
          <span class="icon-circle sm ${c.buy ? 'blue' : ''}">${c.buy ? I.cart(20) : I.bag(20)}</span>
          <span class="grow"><div class="t">내일 준비물${todo ? ` <span class="badge info">확인할 것 ${todo}</span>` : ' <span class="badge success">다 확인했어요</span>'}</div>
            <div class="s ellipsis">사 올 것 <b class="${c.buy ? 'blue' : ''}">${c.buy}</b> · 공지 <b>${c.notice}</b> · 챙길 것 <b class="orange">${c.pack}</b></div></span>
          ${I.chev(16)}
        </button>`;
    }
    return `<div class="page home has-tab">
      <div class="row between">
        <div><div class="date">${esc(fmtDay(S.day))}${S.mood ? ` · 기분 <b class="mood">${esc(MOOD_KO[S.mood] || S.mood)}</b>` : ''}</div><div class="title">${esc(S.child.name)}의 오늘</div></div>
        ${arrival ? `<span class="badge success"><i class="dot"></i>집에 도착 ${esc(arrival.at)}</span>` : `<span class="badge gray"><i class="dot"></i>아직 안 왔어요</span>`}
      </div>
      ${doorBanner()}
      <div class="eta-row">
        <span class="grow ellipsis">${I.clock(16)} 귀가 예정 <b>${esc(par.eta || '—')}</b>${par.delay_min ? ` <span class="badge partial">+${esc(par.delay_min)}분</span>` : ''}</span>
        <button class="btn sm soft" data-act="go" data-arg="delay">늦어져요</button>
      </div>
      ${weatherLine()}
      <div class="card gauge-card">
        <svg class="gauge" viewBox="0 0 200 112" aria-label="오늘 점수 ${sc.today} / ${sc.goal}">
          <path d="M20 100 A80 80 0 0 1 180 100" stroke="#E5E7EB" stroke-width="14" fill="none" stroke-linecap="round"/>
          <path d="M20 100 A80 80 0 0 1 180 100" stroke="#FF7B10" stroke-width="14" fill="none" stroke-linecap="round" stroke-dasharray="${L}" stroke-dashoffset="${(L * (1 - p)).toFixed(1)}"/>
        </svg>
        <div class="gauge-num">${esc(sc.today || 0)} <small>/ ${esc(sc.goal || 60)}점</small></div>
        <div class="gauge-msg">${msg}</div>
        <div class="gauge-actions"><button class="btn sm ghost" data-act="go" data-arg="reward">${I.gift(16)} 보상 설정</button></div>
      </div>
      ${supCard}
      ${roomAirHome()}
      ${chargeHome()}
      <div class="section"><h2>오늘 할 일</h2><button data-act="tab" data-arg="todo">전체 보기 ›</button></div>
      ${quests.length ? quests.map(q => `<button class="card quest-card" data-act="detail" data-arg="${esc(q.id)}">
          <span class="icon-circle">${QICON(q.type)}</span>
          <span class="grow"><div class="t ellipsis">${esc(q.title)}</div><div class="s ellipsis">${esc([questSubtitle(q)[0], `${q.points}점`, q.deadline ? `${q.deadline}까지` : null].filter(Boolean).join(' · '))}</div></span>
          ${badge(q.status)}
        </button>`).join('') : `<div class="empty">등록된 할 일이 없어요</div>`}
      <div class="quick">
        <button class="btn soft" data-act="go" data-arg="remote">${I.video(18)} Temi 연결</button>
        <button class="btn soft" data-act="go" data-arg="call">${I.phone(18)} 영상통화</button>
      </div>
      ${last ? `<button class="recent" data-act="${last.link && VIEWS[last.link] ? 'link' : 'tab'}" data-arg="${esc(last.link && VIEWS[last.link] ? last.link : 'alerts')}" style="width:100%;border:0;text-align:left"><i class="dot"></i><b>${esc(last.at)}</b><span class="ellipsis">${esc(last.body || last.title)}</span></button>` : ''}
    </div>`;
  }

  /* ------------------------------------------------------------------ ③ 투두 목록 */
  function viewTodo() {
    const quests = sortedQuests();
    const changed = quests.find(q => q.reason_changed && q.status !== 'hold');
    const today = ui.todoTab === 'today';
    const list = today ? quests : quests.filter(q => q.day && q.day !== S.day);
    return `<div class="page has-fab has-tab">
      ${header('오늘 할 일', `<button class="btn sm ghost" data-act="go" data-arg="reward">${I.gift(16)} 보상 설정</button>`)}
      <div class="seg"><button class="${today ? 'on' : ''}" data-act="todoTab" data-arg="today">오늘</button><button class="${!today ? 'on' : ''}" data-act="todoTab" data-arg="tomorrow">내일</button></div>
      ${today && changed ? `<div class="banner"><div class="h">${I.list(16)} 순서가 바뀌었어요</div><div class="b">“${esc(changed.reason_changed)}” — Temi${S.now ? `, ${esc(S.now)}` : ''}</div></div>` : '<div style="height:12px"></div>'}
      ${list.length ? list.map((q, i) => `<button class="card quest-card" data-act="detail" data-arg="${esc(q.id)}">
          <span class="icon-circle">${QICON(q.type)}</span>
          <span class="grow"><div class="t ellipsis">${esc(q.title)}</div><div class="s ellipsis">${esc([ORDINAL(q.order || i + 1), ...(q.status === 'pending' && q.type !== 'pack' ? [q.deadline ? `마감 ${q.deadline}` : ''] : questSubtitle(q)), q.type === 'pack' ? `+${q.points}점` : ''].filter(Boolean).join(' · '))}</div></span>
          ${badge(q.status)}
        </button>`).join('') : `<div class="empty">${today ? '오늘 할 일이 없어요' : '내일 할 일은 아직 없어요'}</div>`}
    </div>
    <button class="fab" data-act="go" data-arg="todo_edit" aria-label="할 일 추가">${I.plus(26)}</button>`;
  }

  /* ------------------------------------------------------------------ ④ 투두 등록·수정 */
  function viewTodoEdit() {
    const f = ui.form || (onEnter('todo_edit'), ui.form);
    const isToy = f.type === 'toy_rescue';
    const toys = S.toys || [];
    return `<div class="page has-cta">
      ${header(f.id ? '할 일 수정' : '할 일 추가', f.id ? `<button class="btn sm ghost" style="color:var(--danger)" data-act="formDelete">삭제</button>` : '')}
      <div class="label">할 일 이름</div>
      <input id="f-title" class="input" data-bind="form.title" value="${esc(f.title)}" placeholder="${isToy ? '장난감 구조대' : '독서 퀴즈'}">
      <div class="label">종류</div>
      ${f.id
        ? `<div class="seg ro" role="group" aria-label="종류(바꿀 수 없음)"><button class="${isToy ? 'on' : ''}" disabled>장난감 정리</button><button class="${f.type === 'reading_quiz' ? 'on' : ''}" disabled>독서</button></div>
          <div class="hint">이미 만든 할 일은 종류를 바꿀 수 없어요. 다른 종류는 새로 추가해 주세요.</div>`
        : `<div class="seg"><button class="${isToy ? 'on' : ''}" data-act="formType" data-arg="toy_rescue">장난감 정리</button><button class="${!isToy ? 'on' : ''}" data-act="formType" data-arg="reading_quiz">독서</button></div>`}
      <div class="two">
        <div><div class="label">기본 점수</div>
          <div class="stepper"><button class="minus" data-act="formPoints" data-arg="-10" aria-label="점수 줄이기">−</button><span class="val">${esc(f.points)}점</span><button class="plus" data-act="formPoints" data-arg="10" aria-label="점수 늘리기">+</button></div></div>
        <div><div class="label">마감 시각</div>
          <label class="field-time">${I.clock(18)}<input id="f-deadline" type="time" data-bind="form.deadline" value="${esc(f.deadline)}"></label></div>
      </div>
      ${isToy ? `<div class="label">구조할 장난감 (태그 붙은 장난감)</div>
        <div class="chips">${toys.map(t => `<button class="chip ${f.toy_ids.includes(t.id) ? 'on' : ''}" data-act="formToy" data-arg="${esc(t.id)}">${f.toy_ids.includes(t.id) ? I.check(14) : ''}${esc(t.name)}</button>`).join('')}
          ${['자동차', '로봇'].map(n => `<button class="chip" disabled title="태그가 없는 장난감">${n}</button>`).join('')}</div>
        ${f.id ? '' : `<div class="note" style="margin-top:14px">독서를 고르면 <b>책 제목</b> 입력칸이 나와요. Temi가 표지를 보고 책을 확인해요.</div>`}`
      : `<div class="label">책 제목</div>
        <input id="f-book" class="input plain" data-bind="form.book_title" value="${esc(f.book_title)}" placeholder="예: 구름빵">
        <div class="note" style="margin-top:14px">Temi가 아이가 보여 준 표지를 보고 이 책이 맞는지 확인한 뒤 퀴즈 3문제를 내요.</div>`}
      ${f.id ? `<button class="btn ghost big" style="color:var(--danger);margin-top:18px" data-act="formDelete">이 할 일 삭제</button>` : ''}
    </div>
    <div class="cta"><button class="btn primary big" data-act="formSave" ${f.busy ? 'disabled' : ''}>${f.busy ? '저장하는 중…' : '저장하기'}</button></div>`;
  }

  /* ------------------------------------------------------------------ ⑤ 보상 설정 */
  const RULES = [
    ['before_deadline', '마감 전 완료', '마감 시각 전에 끝내면 +5점', 5],
    ['combo', '콤보', '쉬지 않고 2개 연속 완료 +5점', 5],
    ['no_hint_correct', '힌트 없이 정답', '퀴즈를 힌트 없이 맞히면 +3점', 3],
    ['self_start', '스스로 시작', '아이가 먼저 퀘스트를 고르면 +5점', 5],
  ];
  function viewReward() {
    const r = ui.reward || (onEnter('reward'), ui.reward);
    return `<div class="page has-cta">
      ${header('보상 설정')}
      <div class="card">
        <div class="label" style="margin-top:0">목표 점수</div>
        <div class="stepper big"><button class="minus" data-act="goal" data-arg="-10" aria-label="목표 줄이기">−</button><span class="val">${esc(r.goal)}<small>점</small></span><button class="plus" data-act="goal" data-arg="10" aria-label="목표 늘리기">+</button></div>
        <div class="label">보상</div>
        <label class="input" style="display:flex;align-items:center;gap:8px;color:var(--primary)">${I.gift(18)}<input id="r-reward" data-bind="reward.reward" value="${esc(r.reward)}" style="border:0;outline:0;font:inherit;color:var(--text);width:100%;background:transparent" placeholder="예: 게임 20분"></label>
      </div>
      <div class="card">
        <div class="label" style="margin-top:0">보너스 규칙</div>
        ${RULES.map(([k, t, d]) => `<div class="list-row"><div class="grow"><div class="title">${t}</div><div class="sub">${d}</div></div><button class="toggle ${r.rules[k] > 0 ? 'on' : ''}" data-act="rule" data-arg="${k}" role="switch" aria-checked="${r.rules[k] > 0}" aria-label="${t}"></button></div>`).join('')}
      </div>
      <div class="hint" style="text-align:center">보상은 부모님이 승인해야 지급돼요. 점수가 목표에 닿으면 승인 요청이 와요.</div>
    </div>
    <div class="cta"><button class="btn primary big" data-act="rewardSave">저장하기</button></div>`;
  }

  /* ------------------------------------------------------------------ ⑥ 투두 상세 */
  // 이 퀘스트의 사유만. 서버 log 항목은 대개 quest_id가 없으므로 quest_id가 이 퀘스트와 같은 항목만 쓴다
  // (없는 항목까지 쓰면 다른 퀘스트의 사유가 보인다). 못 찾으면 null → 사유 카드를 그리지 않는다.
  function partialReason(q) {
    if (q.partial_reason) return q.partial_reason;
    const l = (S.log || []).filter(x => /partial|give_up|hold/.test(x.kind || '') && x.quest_id && x.quest_id === q.id).pop();
    return l && l.text ? l.text : null;
  }
  function viewDetail() {
    const q = questById(view.params.id) || sortedQuests()[0];
    if (!q) return `<div class="page">${header('할 일')}<div class="empty">할 일이 없어요</div></div>`;
    const meta = [ORDINAL(q.order || 1) + '로 함'];
    if (q.started_at) meta.push(`${q.started_at} ~ ${q.finished_at || '진행 중'}`); else if (q.deadline) meta.push(`마감 ${q.deadline}`);
    if (q.est_min && !q.started_at) meta.push(`약 ${q.est_min}분`);
    let body = '';
    if (q.type === 'pack') {
      const item = supplyItems().filter(i => i.id === q.item_id || i.quest_id === q.id).pop();
      const done = q.status === 'done';
      const ga = josa(S.child.name, '이가/가');
      const origin = q.added_by === 'parent'
        ? (item && item.parent_status === 'had' ? '집에 있었다고 알려 주셔서 추가했어요' : '사 왔다고 알려 주셔서 추가했어요')
        : `${ga} 집에 있다고 해서 Temi가 추가했어요`;
      body = `<div class="card">
        <div class="row between"><h2 style="margin:0">가방 챙기기</h2><span class="badge ${done ? 'success' : 'gray'}">${done ? '넣었대요' : '아직이에요'}</span></div>
        <div class="list-row"><span class="icon-circle sm">${I.bag(18)}</span><span class="grow"><div class="title">${esc(item ? item.name : q.title)}</div><div class="sub">${esc(origin)}</div></span></div>
        <div class="note">${done
          ? `아이가 넣었다고 했어요(자기 보고)${q.finished_at ? ` · ${esc(q.finished_at)}` : ''}. Temi는 가방 안을 확인하지 못해서 아이 말을 그대로 기록해요.`
          : `${esc(ga)} Temi 화면에서 [가방에 넣었어]를 누르거나 “넣었어”라고 말하면 완료돼요.`}</div>
      </div>
      <button class="btn soft" style="width:100%;margin-bottom:12px" data-act="go" data-arg="supplies">${I.bag(18)} 내일 준비물 전체 보기</button>`;
    } else if (q.type === 'toy_rescue') {
      const toys = (S.toys || []).filter(t => (q.toy_ids || []).includes(t.id));
      const rescued = toys.filter(t => t.status === 'rescued').length;
      body = `<div class="card">
        <div class="row between"><h2 style="margin:0">구조 현황</h2><b style="color:var(--primary);font-size:18px">${rescued} / ${toys.length}</b></div>
        <div class="progress"><i style="width:${toys.length ? (rescued / toys.length) * 100 : 0}%"></i></div>
        ${toys.map(t => { const [lab, cls] = TSTATUS[t.status] || [t.status, 'gray']; return `<div class="list-row"><span class="icon-circle sm gray">${I.toy(18)}</span><span class="grow title">${esc(t.name)}</span><span class="muted" style="font-size:12px">${esc(t.rescued_at || '—')}</span><span class="badge ${cls}">${lab}</span></div>`; }).join('')}
      </div>`;
    } else {
      const quiz = isQuizOf(q) ? S.quiz : null;
      const qs = quiz ? (quiz.questions || []) : [];
      body = `<div class="card">
        <div class="row between"><h2 style="margin:0">퀴즈 결과</h2><b style="color:var(--primary);font-size:18px">${quiz ? `${quiz.correct} / ${qs.length || 3}` : '—'}</b></div>
        ${quiz ? `<div class="progress"><i style="width:${qs.length ? (quiz.correct / qs.length) * 100 : 0}%"></i></div>
          <div class="row" style="gap:6px;margin-bottom:6px"><span class="badge gray">${quiz.book_title ? `책 『${esc(quiz.book_title)}』` : '책 고르는 중'}${quiz.cover_verified ? ' · 표지 확인됨' : quiz.reading_book ? ' · 읽는 중' : ''}</span><span class="badge gray">힌트 ${(quiz.hint_used || []).filter(Boolean).length}회</span></div>
          ${qs.map((x, i) => { const st = i < quiz.idx || q.status === 'done' ? ['맞힘', 'success'] : i === quiz.idx && q.status === 'active' ? ['진행 중', 'active'] : ['대기', 'gray']; return `<div class="list-row"><span class="icon-circle sm gray">${i + 1}</span><span class="grow"><div class="title" style="font-size:14px">${esc(x.q)}</div><div class="sub">${quiz.hint_used && quiz.hint_used[i] ? '힌트 사용' : '힌트 없음'}${quiz.wrong_count && quiz.wrong_count[i] ? ` · 오답 ${quiz.wrong_count[i]}회` : ''}</div></span><span class="badge ${st[1]}">${st[0]}</span></div>`; }).join('')}`
          : `<div class="muted" style="font-size:13px">${q.status === 'awaiting_approval' ? '등록되지 않은 책이라 승인을 기다리고 있어요.' : '아직 시작하지 않았어요.'}</div>`}
      </div>`;
    }
    const reason = partialReason(q);
    return `<div class="page has-cta">
      ${header(q.title, q.type === 'pack' ? '' : `<button class="btn sm ghost" data-act="edit" data-arg="${esc(q.id)}">수정</button>`)}
      <div class="row" style="margin:0 0 12px">${badge(q.status)}<span class="muted" style="font-size:12px">${esc(meta.join(' · '))}</span></div>
      ${body}
      ${(q.status === 'partial' || q.status === 'hold') && reason ? `<div class="card"><h2>${q.status === 'hold' ? '보류 사유' : '부분 완료 사유'}</h2><div class="quote">${esc(reason)}</div></div>` : ''}
      <div class="score-line"><span>받은 점수</span><span><b>${esc(q.points_earned || 0)}점</b> / ${esc(q.points)}점</span></div>
    </div>
    <div class="cta">
      <button class="btn ghost big" data-act="override" data-arg="${esc(q.id)}|hold" ${q.status === 'hold' ? 'disabled' : ''}>보류로 바꾸기</button>
      <button class="btn primary big" data-act="override" data-arg="${esc(q.id)}|done" ${q.status === 'done' ? 'disabled' : ''}>완료로 인정</button>
    </div>`;
  }

  /* ------------------------------------------------------------------ ⑦ 승인 요청 */
  const ATYPE = { reward: ['보상', I.gift], deadline_change: ['마감 변경', I.clock], new_book_quest: ['새 책 퀘스트', I.book], door_visitor: ['현관 확인', I.home] };
  function viewApprovals() {
    const all = (S.parent && S.parent.approvals) || [];
    // SPEC 4.7: later는 Temi가 대기 유지 → 부모가 나중에 다시 승인/거절할 수 있어야 하므로 pending과 함께 둔다
    const open = all.filter(a => a.status === 'pending').concat(all.filter(a => a.status === 'later'));
    const done = all.filter(a => a.status === 'approved' || a.status === 'declined' || a.status === 'closed');   // closed: 현관 확인이 다른 길로 끝남
    const card = a => {
      const [lab, ic] = ATYPE[a.type] || ['요청', I.bell];
      const opts = a.options && a.options.length === 2 ? a.options : ['나중에', '승인하기'];
      const isOpen = a.status === 'pending' || a.status === 'later';
      // 첫 버튼의 이름과 보내는 decision을 항상 맞춘다(종류와 무관):
      // - 아직 안 미룬 요청에서 이름이 '나중에'면 later(대기 유지), 그 밖의 이름(거절·그대로 두기 등)은 declined.
      // - 이미 '나중에'로 미룬 요청은 '거절'(declined)/승인 둘 중 하나로 정리한다.
      const first = a.status === 'pending' && opts[0] === '나중에' ? 'later' : 'declined';
      const firstLabel = a.status === 'later' ? '거절' : opts[0];
      return `<div class="card approval ${isOpen ? '' : 'resolved'}">
        <div class="head"><span style="color:var(--primary)">${ic(20)}</span><span class="badge primary">${lab}</span>${a.status === 'later' ? '<span class="badge gray">나중에 보기로 함</span>' : ''}<span class="when">${esc(when(a.created_at))}</span></div>
        <div class="q">${esc(a.title)}</div>
        <div class="d">${esc(a.detail || '')}</div>
        ${isOpen
          ? `<div class="btns"><button class="btn ghost" data-act="approve" data-arg="${esc(a.id)}|${first}">${esc(firstLabel)}</button><button class="btn primary" data-act="approve" data-arg="${esc(a.id)}|approved">${esc(opts[1])}</button></div>`
          : `<span class="badge ${a.status === 'approved' ? 'success' : 'gray'}">${esc((window.ParentDoorVisitor && window.ParentDoorVisitor.resultLabel(a)) || { approved: '승인함', declined: '거절함', closed: '끝남' }[a.status] || a.status)}</span>`}
      </div>`;
    };
    return `<div class="page has-tab">
      ${header('승인 요청', `<button class="btn sm ghost" data-act="go" data-arg="delay">${I.clock(16)} 늦어져요</button>`)}
      ${doorBanner()}
      ${open.length ? open.map(card).join('') : `<div class="empty">기다리는 승인 요청이 없어요</div>`}
      ${done.length ? `<div class="label">처리한 요청</div>${done.slice().reverse().map(card).join('')}` : ''}
    </div>`;
  }

  /* ------------------------------------------------------------------ ⑧ 일정 변경 */
  function viewDelay() {
    const d = ui.delay || (onEnter('delay'), ui.delay);
    const par = S.parent || {};
    const pv = par.reorder_preview;
    const child = S.child.name;
    const min = par.delay_min || 0;            // 서버 상태 그대로(로컬에서 더하지 않음)
    const newEta = par.eta || d.baseEta;       // 서버가 계산한 귀가 예정 시각
    const rowMeta = id => {
      const q = questById(id);
      if (!q) return ['추가', true];
      const note = (pv.notes || []).find(n => n.includes(q.title));
      if (note) { const m = note.match(/\d{1,2}:\d{2}\s*→\s*\d{1,2}:\d{2}/); return [m ? m[0] : '변경', true]; }
      return ['그대로', false];
    };
    const rowTitle = id => { const q = questById(id); if (q) return q.title; const m = String(id).match(/break_?(\d+)?/); return m ? `쉬는 시간${m[1] ? ` ${m[1]}분` : ''}` : id; };
    return `<div class="page has-cta">
      ${header('일정 변경')}
      <div class="label" style="font-size:15px;color:var(--text);font-weight:700">오늘 늦어지나요?</div>
      <div class="seg">${[[10, '10분'], [30, '30분'], [60, '1시간']].map(([m, l]) => `<button class="${min === m ? 'on' : ''}" data-act="delay" data-arg="${m}">${l}</button>`).join('')}</div>
      <div class="label">귀가 예정 시각${min ? ` · ${min}분 늦음` : ''}</div>
      <div class="eta"><div class="old ${min ? '' : 'same'}">${esc(d.baseEta)}</div><div class="arrow">${I.chev(18)}</div><input id="d-eta" class="input" type="time" data-change="delayEta" value="${esc(newEta)}"></div>
      <div class="card" style="margin-top:16px">
        <div class="row between"><h2 style="margin:0">Temi가 다시 짠 순서</h2><span class="badge primary">미리보기</span></div>
        ${pv && pv.order && pv.order.length
          ? pv.order.map((id, i) => { const [m, hl] = rowMeta(id); return `<div class="order-row"><span class="n">${i + 1}</span><span>${esc(rowTitle(id))}</span><span class="meta ${hl ? 'hl' : ''}">${esc(m)}</span></div>`; }).join('')
          : `<div class="muted" style="font-size:13px;margin-top:8px">${min ? 'Temi가 순서를 짜는 중이에요…' : '늦어지는 시간을 고르면 Temi가 순서를 다시 짜요.'}</div>`}
        ${pv && pv.notes && pv.notes.length ? `<div class="hint">${pv.notes.map(esc).join(' · ')}</div>` : ''}
      </div>
      <div class="hint">적용하면 Temi가 ${esc(child)}에게 바뀐 일정을 알려 줘요.</div>
    </div>
    <div class="cta"><button class="btn primary big" data-act="applyReorder" ${pv && pv.order && pv.order.length ? '' : 'disabled'}>이렇게 바꾸기</button></div>`;
  }

  /* ------------------------------------------------------------------ ⑨ Temi 원격 연결 */
  function viewRemote() {
    const r = S.robot || {};
    const blocked = S.overlay === 'emergency';
    const connected = !!r.remote_connected;
    const dlg = S.dialog || {};
    const locBtn = (id, label) => `<button class="chip ${r.location === id || r.moving_to === id ? 'on' : ''}" data-act="goto" data-arg="${id}" ${blocked ? 'disabled' : ''}>${I.pin(14)}${label}${r.moving_to === id ? ' …' : ''}</button>`;
    return `<div class="page has-cta">
      ${header('Temi 원격 연결')}
      <div class="cam"><div id="cam-slot" style="position:absolute;top:0;right:0;bottom:0;left:0">${cameraInner()}</div>
        <span class="tl badge ${connected ? 'live' : 'gray'}">${connected ? '<i class="dot"></i>LIVE' : '연결 중…'}</span>
        <span class="tr">${esc(TEMI_NAME)}${r.location ? ` · ${esc(LOC[r.location] || r.location)}` : ''}</span>
      </div>
      ${blocked ? `<div class="banner" style="background:var(--danger-light)"><div class="h" style="color:var(--danger)">${I.warn(16)} 지금은 원격 연결을 할 수 없어요</div><div class="b">긴급 통화 중에는 원격 조작이 차단돼요.</div></div>` : ''}
      <div class="locs">${locBtn('living', '거실')}${locBtn('kitchen_watch', '위험구역')}${locBtn('entrance', '현관')}${locBtn('test_spot', '테스트 위치')}</div>
      <div class="ctrl">
        ${window.ParentDrive ? window.ParentDrive.pad(S) : ''}
        <div class="btns">
          <button class="btn soft" data-act="remoteSayToggle">${I.mic(18)} 말하기</button>
          <button class="btn soft" data-act="remoteChat">${I.chat(18)} 대화 화면</button>
        </div>
      </div>
      ${window.ParentDrive ? window.ParentDrive.note(S) : ''}
      ${ui.remote.say !== null && ui.remote.sayOpen ? `<div class="say-box"><input id="r-say" class="input plain" data-bind="remote.say" data-enter="remoteSay" value="${esc(ui.remote.say)}" placeholder="Temi가 아이에게 할 말"><button class="btn primary" data-act="remoteSay" ${blocked ? 'disabled' : ''}>보내기</button></div>` : ''}
      ${ui.remote.chat ? `<div class="chat">
          ${dlg.temi_says ? `<div class="who">Temi</div><div class="msg temi">${esc(dlg.temi_says)}</div>` : ''}
          ${dlg.child_said ? `<div class="who" style="text-align:right">${esc(S.child.name)}</div><div class="msg child">${esc(dlg.child_said)}</div>` : ''}
          ${!dlg.temi_says && !dlg.child_said ? `<div class="muted" style="font-size:13px">아직 대화가 없어요</div>` : ''}
          ${dlg.listening ? `<div class="hint">${I.mic(12)} Temi가 듣는 중…</div>` : ''}
        </div>` : ''}
      <div class="hint">연결 중에는 Temi 화면에 “엄마가 연결 중” 표시가 계속 떠요.</div>
    </div>
    <div class="cta"><button class="btn danger big" data-act="remoteOff">연결 종료</button></div>`;
  }

  /* ------------------------------------------------------------------ ⑩ 영상통화 */
  // [화면 id, 글, 아이콘, 보내는 이모지]. send_sticker {sticker: 이모지, label: 글} — Temi는 이모지를 띄우고 글을 읽는다.
  const STICKERS = [['best', '최고야!', I.star, '⭐'], ['good', '잘했어', I.thumb, '👍'], ['love', '사랑해', I.heart, '🧡']];
  // SPEC 10.5: chain ["엄마","아빠"], chain_idx, chain_log [{who, result}], 마지막은 영상 메시지
  function callChainSteps(c) {
    const chain = c.chain && c.chain.length ? c.chain : null;
    if (!chain) return '';
    const log = c.chain_log || [];
    const steps = chain.map((who, i) => {
      const l = log.filter(x => x.who === who).pop();
      const now = c.status === 'ringing' && (c.with === who || (c.with == null && c.chain_idx === i));
      return { n: String(i + 1), who, label: now ? '거는 중' : l ? (CHAIN_RESULT[l.result] || l.result) : '다음', cls: now ? 'now' : l ? 'past' : '' };
    });
    const msgNow = c.status === 'message';
    steps.push({ n: '', who: '영상 메시지', label: msgNow ? '지금' : '마지막', cls: msgNow ? 'now' : '', icon: true });
    return `<div class="chain" aria-label="안 받으면 이렇게 해요">${steps.map(s => `<span class="st ${s.cls}"><i>${s.icon ? I.video(12) : s.n}</i><span><b>${esc(s.who)}</b><em>${esc(s.label)}</em></span></span>`).join('')}</div>`;
  }
  function callMissedLine(c) {
    // "엄마가 안 받았어요" — 지금 거는 사람 앞의 결과만
    return (c.chain_log || []).filter(l => l.who !== c.with && (l.result === 'declined' || l.result === 'missed'))
      .map(l => `${josa(l.who, '이/가')} ${l.result === 'declined' ? '거절했어요' : '안 받았어요'}`).join(' · ');
  }
  function recTimerText() {
    const c = (S && S.call) || {};
    const max = (c.recording && c.recording.max_sec) || 30;
    const sec = ui.call.recAt ? Math.min(max, (Date.now() - ui.call.recAt) / 1000) : 0;
    return `${fmtDur(sec)} / ${fmtDur(max)}`;
  }
  function viewCall() {
    const c = S.call || { status: 'none' };
    const name = S.child.name;
    const st = c.status;
    const callee = c.with || '엄마';
    const nat = nativeCall(c);
    const natDial = !!(nat && nat.state === 'dialing' && st === 'ringing');
    const natLive = !!(nat && nat.state === 'connected' && st === 'connected');
    const TC = window.ParentTemiCall;
    const real = !!TC && TC.realOnly(c);           // 부모가 시킨 통화·현관 경계 통화 — 실제 통화만 (SPEC 26)
    const over = real ? TC.overText(c) : null;
    let center = '';
    if (st === 'ringing' && real) {
      const t = TC.ringingText(natDial);
      center = `<div class="who">${esc(name)}</div><div class="timer">${t[0]}</div><div class="native-note">${I.phone(18)}<span>${t[1]}</span></div>`;
    } else if (st === 'ringing' && c.auto) {
      center = `<div class="who">${esc(name)}</div><div class="timer">Temi가 부모 앱으로 알리고 있어요</div>
      <div class="native-note">${I.phone(18)}<span>연습 벨이에요.<br>실제 전화는 걸리지 않았어요.</span></div>`;
    } else if (st === 'ringing') {
      const missed = callMissedLine(c);
      center = `<div class="who">${esc(name)}</div>
      <div class="timer">${missed ? `Temi가 ${esc(callee)}에게 거는 중` : `${esc(callee)}에게 영상통화를 걸었어요`}</div>
      ${missed ? `<div class="timer sub">${esc(missed)}</div>` : ''}
      <span class="badge live status-pill"><i class="dot"></i>${esc(callee)} 수신 중${natDial ? ' · temi 앱' : ''}</span>
      ${natDial ? `<div class="native-note">${I.phone(18)}<span>휴대폰 <b>temi 앱</b>으로 걸려 와요.<br>temi 앱에서 받아 주세요.</span></div>` : ''}`;
    } else if (st === 'message') {
      const rec = c.recording;
      center = `<div class="who">${esc(name)}</div>
      <div class="timer">${esc(josa(name, '이가/가'))} 영상 메시지를 남기고 있어요</div>
      <div class="rec-card">
        <div class="rec-top"><span class="badge ${rec ? 'live' : 'gray'}"><i class="dot"></i>${rec ? '녹화 중' : '녹화 고르는 중'}</span>${rec ? `<span class="rec-time" id="rec-timer">${recTimerText()}</span>` : ''}</div>
        <div class="rec-text">${rec ? (rec.text ? `“${esc(rec.text)}”` : '<span class="muted">아직 말이 없어요…</span>') : `엄마 아빠 둘 다 못 받아서 ${esc(josa(name, '이가/가'))} 메시지를 남길지 고르고 있어요.`}</div>
        <div class="hint">PoC에서는 실제 영상을 녹화하지 않아요. 아이가 한 말(글)과 길이만 메시지함에 남아요.</div>
      </div>`;
    } else if (st === 'connected') center = `<div class="who">${esc(name)}</div><div class="timer" id="call-timer">${fmtDurLong(ui.call.connectedAt ? (Date.now() - ui.call.connectedAt) / 1000 : 0)}</div>
      ${natLive ? `<div class="native-note">${I.video(18)}<span>${nat.incoming ? 'temi 앱으로 건 통화예요.' : 'temi 앱에서 통화 중이에요.'}<br>끊기도 temi 앱에서 해 주세요.</span></div>` : ''}`;
    else if (st === 'ended' && over) center = `<div class="who">${esc(name)}</div><div class="timer">${esc(over[0])}</div><div class="idle">${esc(over[1])}</div>`;
    else if (st === 'ended' || st === 'declined' || st === 'missed') center = `<div class="who">${esc(name)}</div><div class="timer">${{ ended: '통화가 끝났어요', declined: '통화를 거절했어요', missed: '받지 못한 통화예요' }[st]}</div>`;
    else center = `<div class="who">${esc(name)}</div><div class="idle">지금은 통화 중이 아니에요.<br>${esc(name)}가 Temi에서 영상통화를 걸면<br>여기서 바로 받을 수 있어요.</div>`;
    // 실제 통화가 울리는 중이면 받기/거절 대신 안내만 (SPEC 15.7 — 서버도 이때 call_answer 를 받지 않는다, 15.3)
    const askable = st !== 'ringing' && st !== 'connected' && st !== 'message';
    const actions = natDial || (real && st === 'ringing')
      ? `<button class="pill-close" data-act="back">닫기</button>`
      : st === 'ringing'
      ? `<button class="hang" data-act="callAnswer" data-arg="0" aria-label="${esc(callee)}로 거절">${I.hangup(26)}</button><button class="answer" data-act="callAnswer" data-arg="1" aria-label="${esc(callee)}로 받기">${I.phone(26)}</button>`
      : st === 'message'
        ? `<button class="pill-close" data-act="back">닫기</button>`
        : st === 'connected'
        ? `<button aria-label="마이크">${I.mic(24)}</button><button aria-label="스티커">${I.star(24)}</button><button class="hang" data-act="callEnd" aria-label="끊기">${I.hangup(26)}</button>`
        : `<button class="hang" data-act="back" aria-label="닫기">${I.hangup(26)}</button>`;
    const showChain = (st === 'ringing' && !real) || st === 'message';
    return `<div class="call ${st === 'message' ? 'msg' : ''}">
      <button class="back back-btn" data-act="back" aria-label="뒤로">${I.back()}</button>
      ${center}
      ${st === 'message' || askable ? '' : '<div class="self" aria-hidden="true"></div>'}
      ${st === 'connected' || st === 'ringing' ? `<div class="avatar" aria-hidden="true"><div class="hair"></div><div class="face"></div></div>` : ''}
      ${st === 'message' || askable ? '' : '<div class="body" aria-hidden="true"></div>'}
      ${ui.call.big ? `<div class="big-sticker">${ui.call.big}</div>` : ''}
      ${st === 'connected' ? `<div class="stickers">${STICKERS.map(([id, l, ic]) => `<button class="${ui.call.sent.includes(id) ? 'sent' : ''}" data-act="sticker" data-arg="${id}"><span style="color:var(--primary)">${ic(14)}</span>${l}</button>`).join('')}</div>` : ''}
      ${showChain ? callChainSteps(c) : ''}
      ${askable && TC ? TC.askBlock() : ''}
      <div class="actions">${actions}</div>
    </div>`;
  }

  /* ------------------------------------------------------------------ ⑪ 영상 메시지함 */
  function viewMessages() {
    const msgs = chrono((S.parent && S.parent.messages) || []).reverse();
    return `<div class="page has-tab">
      ${header('영상 메시지')}
      <div class="hint" style="margin:0 2px 12px">엄마 아빠가 못 받았을 때 ${esc(josa(S.child.name, '이가/가'))} Temi에 남긴 메시지예요</div>
      ${msgs.length ? msgs.map(m => `<button class="card msg-card" data-act="msgSeen" data-arg="${esc(m.id)}">
          <span class="thumb text-only">${I.chat(26)}<span class="dur">${fmtDur(m.duration_sec)}</span></span>
          <span class="grow"><div class="when">${m.seen ? '' : '<i class="new"></i>'}${esc(m.day && m.day !== S.day ? '어제' : '오늘')} ${esc(m.at)}</div><div class="text">“${esc(m.text)}”</div><div class="len">${I.clock(12)} 길이 ${fmtDur(m.duration_sec)} · 아이가 한 말만 저장</div></span>
        </button>`).join('') : `<div class="empty">남긴 메시지가 없어요</div>`}
      <div class="hint">PoC에서는 실제 영상을 녹화하지 않아요. 아이가 한 말(글)과 길이만 저장돼요. 카드를 누르면 읽음으로 표시돼요.</div>
    </div>`;
  }

  /* ------------------------------------------------------------------ ⑫ 알림 */
  function notiIcon(n) {
    const t = (n.title || '') + (n.body || '');
    if (n.link === 'supplies' || /준비물|필요하대요/.test(t)) return I.bag(20);
    if (/배고파|속상/.test(t)) return I.heart(20);
    if (/문/.test(t)) return I.door(20);
    if (/때림|충격/.test(t)) return I.hand(20);
    if (/거절/.test(t)) return I.warn(20);
    if (/부분/.test(t)) return I.toy(20);
    if (/도착|집에/.test(t)) return I.home(20);
    if (/완료|승인|보상/.test(t)) return I.check(20);
    return { danger: I.warn(20), warning: I.warn(20), success: I.check(20), info: I.bell(20) }[n.level] || I.bell(20);
  }
  function viewAlerts() {
    const notis = chrono((S.parent && S.parent.notifications) || []).reverse();
    const pend = ((S.parent && S.parent.approvals) || []).filter(a => a.status === 'pending').length;
    const notiRow = n => {
      const inner = `<span class="icon-circle sm ${esc(n.level || 'info')}">${notiIcon(n)}</span><span class="grow"><div class="title">${esc(n.title)}</div><div class="sub">${esc(n.body || '')}</div></span><span class="muted" style="font-size:12px;align-self:flex-start;margin-top:2px">${esc(n.at || '')}</span>`;
      return n.link && VIEWS[n.link]
        ? `<button class="list-row noti-link" data-act="link" data-arg="${esc(n.link)}">${inner}<span class="go">${I.chev(16)}</span></button>`
        : `<div class="list-row">${inner}</div>`;
    };
    const unseen = ((S.parent && S.parent.messages) || []).filter(m => !m.seen).length;
    return `<div class="page has-tab">
      ${header('알림')}
      <div class="quick-links">
        <button class="card" data-act="go" data-arg="approvals"><span class="icon-circle sm">${I.gift(18)}</span><span>승인 요청</span>${pend ? `<span class="badge danger">${pend}</span>` : ''}</button>
        <button class="card" data-act="go" data-arg="messages"><span class="icon-circle sm">${I.video(18)}</span><span>영상 메시지</span>${unseen ? `<span class="badge danger">${unseen}</span>` : ''}</button>
      </div>
      <div class="card" style="padding:4px 16px">
        ${notis.length ? notis.map(notiRow).join('') : `<div class="empty">알림이 없어요</div>`}
      </div>
    </div>`;
  }

  /* ------------------------------------------------------------------ ⑬ 하루 리포트 */
  function viewReport() {
    const sc = S.score || {};
    const rep = S.report;
    const reached = (sc.today || 0) >= (sc.goal || 60);
    const done = sortedQuests().filter(q => q.status === 'done' || q.status === 'partial');
    const bonus = sc.bonus_log || [];
    const BK = { combo: '콤보', self_start: '스스로 시작', before_deadline: '마감 전 완료', no_hint_correct: '힌트 없이 정답' };
    const completedFromReport = rep && Array.isArray(rep.completed) ? rep.completed : null;
    return `<div class="page has-tab">
      ${header('하루 리포트')}
      <div class="report-hero">
        <div class="d">${esc(fmtDayShort(S.day))} · ${S.phase === 'done' ? '최종 점수' : '지금까지 점수'}</div>
        <div class="row between"><div class="n">${esc(sc.today || 0)}<small>/ ${esc(sc.goal || 60)}점</small></div><span class="badge goal ${reached ? '' : 'miss'}">${reached ? '목표 달성' : `${(sc.goal || 60) - (sc.today || 0)}점 남음`}</span></div>
      </div>
      <div class="card">
        <h2>완료한 퀘스트</h2>
        ${completedFromReport && completedFromReport.length
          ? completedFromReport.map(c => { const pts = c && typeof c === 'object' ? (c.points_earned != null ? c.points_earned : c.points) : null; return `<div class="check-row"><span class="ck">${I.check(18)}</span><span>${esc(typeof c === 'string' ? c : (c.title || c.id))}</span>${pts != null ? `<span class="pts">${esc(pts)}</span>` : ''}</div>`; }).join('')
          : done.length ? done.map(q => { const t = q.type === 'toy_rescue' && q.status === 'partial' ? `${q.title} (${(S.toys || []).filter(x => (q.toy_ids || []).includes(x.id) && x.status === 'rescued').length}/${(q.toy_ids || []).length})` : q.title; return `<div class="check-row"><span class="ck">${I.check(18)}</span><span>${esc(t)}</span><span class="pts">${esc(q.points_earned || 0)}</span></div>`; }).join('')
          : `<div class="muted" style="font-size:13px">아직 완료한 퀘스트가 없어요</div>`}
        <div class="row between" style="border-top:1px solid var(--gray-100);padding-top:10px;margin-top:6px"><span style="font-size:14px;font-weight:600">받은 보너스</span><span class="chips">${bonus.length ? bonus.map(b => `<span class="badge primary">${esc(BK[b.kind] || b.kind)} +${esc(b.points)}</span>`).join('') : '<span class="muted" style="font-size:12px">없음</span>'}</span></div>
      </div>
      <div class="summary">
        <div class="h"><span class="face">^ ^</span>Temi의 하루 요약<span class="grow"></span>${rep ? `<button class="btn sm soft" data-act="makeReport" style="height:30px;font-size:12px">${I.refresh(14)} 다시</button>` : ''}</div>
        ${rep && rep.summary ? `<p>${esc(rep.summary)}</p>${rep.praise_request ? `<p style="margin-top:6px;color:var(--primary);font-weight:600">${esc(rep.praise_request)}</p>` : ''}`
          : `<p class="muted">${ui.reportBusy ? 'Temi가 하루를 정리하는 중이에요…' : '아직 요약을 만들지 않았어요.'}</p><button class="btn primary" style="margin-top:10px;height:42px;font-size:14px" data-act="makeReport" ${ui.reportBusy ? 'disabled' : ''}>요약 만들기</button>`}
      </div>
    </div>`;
  }

  /* ⑭ 「영상통화 연결」 (SPEC 15.2·15.7): slot 마다 관리자 / temi 연락처 이름 / 연습 통화(모의) */
  function callContactSettings() {
    const c = S.call || {};
    const cur = c.contacts || {};
    const avail = Array.isArray(c.available) ? c.available : null;
    const names = (avail || []).filter(x => x && x.name && !x.admin).map(x => x.name);
    const adminName = ((avail || []).find(x => x && x.admin) || {}).name;
    const second = (S.parent && S.parent.second_guardian) || '아빠';
    const secondShort = String(second).split(' ')[0] || '아빠';
    const opt = (slot, value, title, sub) => {
      const on = (cur[slot] == null ? null : cur[slot]) === value;
      return `<button class="list-row link-row radio-row ${on ? 'on' : ''}" data-act="callContact" data-arg="${esc(slot + '|' + (value == null ? '' : value))}" role="radio" aria-checked="${on}">
        <span class="grow"><span class="title">${esc(title)}</span>${sub ? `<span class="sub">${esc(sub)}</span>` : ''}</span><span class="radio" aria-hidden="true"></span></button>`;
    };
    const group = (slot, label) => {
      const v = cur[slot];
      const extra = v && v !== 'admin' && names.indexOf(v) < 0 && v !== adminName ? [v] : [];   // 목록에 없는 지금 값도 보이게
      return `<div class="label">${esc(label)}</div>
        <div class="card" role="radiogroup" aria-label="${esc(label)} 영상통화 연결">
          ${opt(slot, 'admin', '관리자', adminName ? `${adminName} · Temi를 등록한 사람` : 'Temi를 등록한 사람')}
          ${names.concat(extra).map(n => opt(slot, n, n, 'temi 앱 연락처')).join('')}
          ${opt(slot, null, '연습 통화(모의)', '실제로 걸지 않고 이 앱에서 받아요')}
        </div>`;
    };
    const empty = !avail || !avail.length;
    return `${group('parent', '영상통화 연결 · 엄마 (부모 앱)')}${group('second', `영상통화 연결 · ${secondShort}`)}
      <div class="hint" style="margin-top:-4px">${empty
        ? 'temi 앱에서 로봇에 가족을 초대해 주세요. (Temi 화면이 켜져 있으면 연락처를 알려 줘요)'
        : 'Temi가 휴대폰 temi 앱으로 실제 영상통화를 걸어요. 안 받으면 다음 사람 → 영상 메시지 순서는 그대로예요.'}</div>`;
  }

  /* ------------------------------------------------------------------ ⑭ 설정 */
  function viewSettings() {
    const p = S.parent || {}; const st = p.settings || {};
    const row = (t, v) => `<div class="list-row"><span class="title">${t}</span><span class="val">${esc(v || '—')}${I.chev(16)}</span></div>`;
    const tg = (k, t) => `<div class="list-row"><span class="title">${t}</span><span class="grow"></span><button class="toggle ${ui.settings[k] ? 'on' : ''}" data-act="setting" data-arg="${k}" role="switch" aria-checked="${!!ui.settings[k]}" aria-label="${t}" ${k === 'notify_danger' ? 'disabled' : ''}></button></div>`;
    const band = S.child.age_band || 'lower';
    const bandLabel = (AGE_BANDS.find(b => b[0] === band) || [])[1] || band;
    return `<div class="page settings has-tab">
      ${header('설정')}
      <div class="label">보호자</div>
      <div class="card">${row('아이', `${S.child.name} · ${S.child.age}살 · ${bandLabel}`)}${row('제2보호자', p.second_guardian)}</div>
      <div class="label">아이 연령대</div>
      <div class="card" role="radiogroup" aria-label="아이 연령대">
        ${AGE_BANDS.map(b => `<button class="list-row link-row radio-row ${band === b[0] ? 'on' : ''}" data-act="ageBand" data-arg="${b[0]}" role="radio" aria-checked="${band === b[0]}"><span class="title">${b[1]}</span><span class="radio" aria-hidden="true"></span></button>`).join('')}
      </div>
      <div class="hint" style="margin-top:-4px">Temi가 쓰는 말과 퀴즈 난이도가 바뀌어요</div>
      ${callContactSettings()}
      <div class="label">퀘스트</div>
      <div class="card">
        <button class="list-row link-row" data-act="go" data-arg="reward"><span class="title">보상 설정</span><span class="val">${esc((S.score && S.score.goal) || 60)}점 · ${esc((S.score && S.score.reward) || '')}${I.chev(16)}</span></button>
        <button class="list-row link-row" data-act="go" data-arg="delay"><span class="title">귀가 예정 · 일정 변경</span><span class="val">${esc(p.eta || '—')}${p.delay_min ? ` (+${esc(p.delay_min)}분)` : ''}${I.chev(16)}</span></button>
      </div>
      <div class="label">Temi 안전</div>
      <div class="card">${row('이동 금지 구역', st.no_go_zone)}${row('위험 구역 감지', st.danger_door)}${row('안전 단어', st.safety_word ? `“${st.safety_word}”` : '')}</div>
      <div class="label">알림</div>
      <div class="card">${tg('notify_done', '완료·도착 알림')}${tg('notify_danger', '위험 알림 (항상 켜짐)')}${tg('daily_report', '하루 리포트 (19:00)')}</div>
      <div class="hint">알림 켜기/끄기는 PoC에서 이 휴대폰에만 저장돼요. 연결: ${esc(TEMI_NAME)} · ${esc(TEMI_ID)}${S.llm ? ` · AI ${esc(S.llm.status)}` : ''}</div>
      <button class="btn ghost big" style="margin-top:14px" data-act="logout">Temi 연결 해제</button>
    </div>`;
  }

  /* ------------------------------------------------------------------ 내일 준비 (SPEC 10.3, 팀 스케치 14→15) */
  function viewSupplies() {
    const sp = S.supplies || {};
    const name = S.child.name;
    const ga = josa(name, '이가/가');
    const hante = josa(name, '이한테/한테');
    const school = schoolWord();
    const step = sp.step || null;
    const items = supplyItems();
    const cta = `<div class="cta"><button class="btn dark big" data-act="supSay">${I.chat(18)} ${esc(hante)} Temi로 한마디 하기</button></div>`;
    const dateLabel = sp.date_label || (sp.date ? fmtDay(sp.date) : '내일');
    const hero = sub => `<div class="sup-hero"><span class="face-chip" aria-hidden="true"><i></i><i></i></span><div class="grow"><div class="h">${esc(dateLabel)} 준비물</div><div class="s">${sub}</div></div></div>`;
    const sec = (title, sub) => `<div class="sup-sec"><h2>${esc(title)}</h2>${sub ? `<span>${esc(sub)}</span>` : ''}</div>`;

    if (!step || step === 'skipped') {
      return `<div class="page has-cta">${header(`내일 ${school} 준비`)}
        <div class="empty sup-empty"><span class="icon-circle">${I.bag(26)}</span>
          <b>${step === 'skipped' ? `${esc(ga)} 오늘은 준비물 이야기를 건너뛰었어요` : '아직 내일 준비물 이야기가 없어요'}</b>
          <span>${esc(ga)} 집에 오면 Temi가 “내일 ${school}에 뭐 가져가?” 하고 물어봐요.<br>알려 준 준비물과 선생님 공지가 여기에 정리돼요.</span></div>
      </div>${cta}`;
    }

    // 말하는 중(ask/listen/thinking)
    const transcript = String(sp.transcript || '').trim();
    const srcTitle = sp.source === 'photo' ? '알림장 사진에서 읽은 내용' : sp.source === 'text' ? '알림장 글' : `${ga} 한 말`;
    const srcNote = sp.source === 'photo' ? 'Temi가 알림장 사진에서 읽은 글이에요.' : sp.source === 'text' ? '알림장 글로 받은 내용이에요(사진 대신).' : 'Temi가 알아들은 말을 글로 옮겼어요. PoC에서는 목소리를 녹음하지 않아요.';
    const transcriptBlock = transcript ? `${sec(srcTitle)}<div class="card quote-card">“${markItems(transcript, items)}”<div class="hint">${esc(srcNote)}</div></div>` : '';
    if (step === 'ask' || step === 'listen' || step === 'thinking') {
      const now = { ask: `Temi가 ${hante} 내일 준비물을 물어보는 중이에요`, listen: `${ga} 지금 Temi한테 알려 주는 중이에요…`, thinking: 'Temi가 준비물을 정리하는 중이에요…' }[step];
      return `<div class="page has-cta">${header(`내일 ${school} 준비`)}
        ${hero('아직 정리 전이에요. 다 알려 주면 여기에 정리돼요.')}
        <div class="card sup-wait"><span class="dots" aria-hidden="true"><i></i><i></i><i></i></span>${esc(now)}</div>
        ${transcriptBlock}
      </div>${cta}`;
    }

    // check / done
    const c = supplyCounts();
    const needs = items.filter(i => i.kind !== 'notice' && i.status === 'need');
    const unknown = items.filter(i => i.kind !== 'notice' && (!i.status || i.status === 'unknown'));
    const notices = items.filter(i => i.kind === 'notice');
    const packs = packQuests();
    const told = sp.told_at ? `${esc(ga)} 오늘 ${esc(fmtKoTime(sp.told_at))}에 Temi한테 알려줬어요` : `${esc(ga)} Temi한테 알려 준 내용이에요`;

    const needRow = i => {
      const q = packQuestOf(i);
      const qTitle = q ? q.title : `${i.name} 가방에 넣기`;
      const did = i.parent_status === 'bought' ? '사 왔어요' : '집에 있었어요';
      return `<div class="sup-item">
        <div class="row"><span class="icon-circle blue">${I.cart(20)}</span><span class="grow"><div class="t">${esc(i.name)}</div><div class="s">${esc(i.detail || '내일 아침까지 필요해요')}</div></span></div>
        ${i.parent_status
          ? `<div class="info-box">${I.check(16)}<span>${did}. ${esc(hante)} <b>${esc(qTitle)}</b> 퀘스트를 보냈어요.</span></div>`
          : `<div class="btns"><button class="btn blue" data-act="supply" data-arg="${esc(i.id)}|bought">사 왔어요</button><button class="btn gray" data-act="supply" data-arg="${esc(i.id)}|had">집에 있었어요</button></div>`}
      </div>`;
    };
    const noticeRow = i => `<div class="sup-item row">
        <span class="icon-circle gray">${I.speaker(20)}</span>
        <span class="grow"><div class="t">${esc(i.name)}</div>${i.detail ? `<div class="s">${esc(i.detail)}</div>` : ''}</span>
        ${i.acked ? `<span class="ack-chip" role="img" aria-label="확인했어요">${I.check(16)}</span>` : `<button class="btn sm gray" data-act="supply" data-arg="${esc(i.id)}|ack">확인했어요</button>`}
      </div>`;
    const packRow = q => {
      const done = q.status === 'done';
      const when = done ? '아이가 넣었다고 했어요(자기 보고)' : q.added_by === 'parent' ? '방금 추가됐어요' : '오늘 저녁 퀘스트';
      return `<button class="sup-item pack" data-act="detail" data-arg="${esc(q.id)}">
        <span class="icon-circle">${I.bag(20)}</span>
        <span class="grow"><div class="t ellipsis">${esc(q.title)}</div><div class="s"><b class="pts">+${esc(q.points)}점</b>${esc(when)}</div></span>
        <span class="badge ${done ? 'success' : 'gray'}">${done ? '넣었대요' : '아직이에요'}</span>
      </button>`;
    };

    return `<div class="page has-cta sup">
      ${header(`내일 ${school} 준비`)}
      ${hero(told)}
      <div class="card sup-counts">
        <div><b class="blue">${c.buy}</b><span>사 올 것</span></div>
        <div><b>${c.notice}</b><span>선생님 공지</span></div>
        <div><b class="orange">${c.pack}</b><span>${esc(ga)} 챙길 것</span></div>
      </div>
      ${step === 'check' && unknown.length ? `<div class="note" style="margin-bottom:4px">Temi가 ${esc(hante)} 집에 있는지 물어보는 중이에요: <b>${esc(unknown.map(i => i.name).join(', '))}</b></div>` : ''}
      ${sec('사 와야 해요', `${ga} 집에 없다고 했어요`)}
      <div class="card sup-card">${needs.length ? needs.map(needRow).join('') : `<div class="sup-none">사 와야 할 것은 없어요</div>`}</div>
      ${sec('선생님 공지')}
      <div class="card sup-card">${notices.length ? notices.map(noticeRow).join('') : `<div class="sup-none">공지가 없어요</div>`}</div>
      ${sec(`${ga} 챙길 거예요`, 'Temi 퀘스트로 넣었어요')}
      <div class="card sup-card">${packs.length ? packs.map(packRow).join('') : `<div class="sup-none">아직 챙기기 퀘스트가 없어요</div>`}</div>
      ${transcriptBlock}
    </div>${cta}`;
  }

  /* ------------------------------------------------------------------ 렌더 */
  const VIEWS = { login: viewLogin, home: viewHome, todo: viewTodo, todo_edit: viewTodoEdit, reward: viewReward, todo_detail: viewDetail, approvals: viewApprovals, delay: viewDelay, remote: viewRemote, call: viewCall, messages: viewMessages, alerts: viewAlerts, report: viewReport, settings: viewSettings, supplies: viewSupplies };
  // 한글 IME 조합 중이거나 <input type=time>(네이티브 피커)에 포커스가 있으면 서버 스냅샷 렌더를 미룬다.
  // 사용자 조작으로 인한 render()는 그대로 실행한다.
  let composing = false, renderPending = false, pendingTimer = null;
  function flushPendingRender() {
    if (!renderPending || composing || drive.held()) return;
    renderPending = false; clearTimeout(pendingTimer); pendingTimer = null;
    setTimeout(render, 0);
  }
  function renderFromState() {
    const ae = document.activeElement;
    const inTime = !!(ae && ae.tagName === 'INPUT' && ae.type === 'time' && $('#screen').contains(ae));
    if (composing || inTime || drive.held()) {      // 누르고 있는 방향 버튼을 새로 그리면 누르기가 끊긴다 (SPEC 26.1)
      renderPending = true;
      // 안전장치: 피커가 오래 열려 있어도 화면이 무한정 오래된 상태로 남지 않게 4초 뒤에는 반영한다
      if (!pendingTimer) pendingTimer = setTimeout(() => { pendingTimer = null; if (!composing) flushPendingRender(); }, 4000);
      return;
    }
    render();
  }
  document.addEventListener('compositionstart', () => { composing = true; });
  document.addEventListener('compositionend', () => { composing = false; flushPendingRender(); });
  document.addEventListener('focusout', () => { setTimeout(flushPendingRender, 0); });
  document.addEventListener('change', e => { if (e.target && e.target.type === 'time') setTimeout(flushPendingRender, 0); });
  function render() {
    const app = $('#app'), screen = $('#screen'), tabbar = $('#tabbar');
    // 포커스·커서 보존(상태 갱신 중 입력이 끊기지 않게)
    const ae = document.activeElement;
    const focusId = ae && ae.id && screen.contains(ae) ? ae.id : null;
    const sel = focusId && typeof ae.selectionStart === 'number' ? [ae.selectionStart, ae.selectionEnd] : null;
    const scrollTop = screen.scrollTop;
    drive.release();      // 화면을 새로 그린다 → 누르고 있던 방향 버튼이 사라지므로 먼저 멈춘다 (상태로 그릴 때는 renderFromState 가 미룬다)

    if (view.name !== 'login' && !S) {
      screen.innerHTML = `<div class="page"><div class="empty">서버 상태를 기다리는 중…<br><span style="font-size:12px">서버를 켜고 /parent/ 를 다시 여세요. 서버 없이 보려면 ?mock=1</span></div></div>`;
      tabbar.hidden = true; return;
    }
    app.classList.toggle('full', view.name === 'call');
    screen.innerHTML = (VIEWS[view.name] || viewHome)();
    const showTab = !NO_TAB.includes(view.name);
    tabbar.hidden = !showTab;
    if (showTab) {
      const active = TAB_OF[view.name] || view.name;
      const pend = S ? ((S.parent && S.parent.approvals) || []).filter(a => a.status === 'pending').length + ((S.parent && S.parent.messages) || []).filter(m => !m.seen).length : 0;
      tabbar.innerHTML = TABS.map(t => `<button class="${active === t.name ? 'on' : ''}" data-act="tab" data-arg="${t.name}">${t.icon(22)}<span>${t.label}</span>${t.name === 'alerts' && pend ? `<span class="count">${pend}</span>` : ''}</button>`).join('');
    }
    if (focusId) { const el = document.getElementById(focusId); if (el) { el.focus({ preventScroll: true }); if (sel && el.setSelectionRange) try { el.setSelectionRange(sel[0], sel[1]); } catch (e) { /* type=time 등 */ } } }
    screen.scrollTop = scrollTop;
  }

  /* ------------------------------------------------------------------ 동작 */
  function setPath(path, value) { const [a, b] = path.split('.'); if (!ui[a]) ui[a] = {}; ui[a][b] = value; }
  const ACT = {
    back, tab: a => replace(a), go: a => go(a), detail: id => go('todo_detail', { id }),
    edit: id => go('todo_edit', { id }),
    todoTab: a => { ui.todoTab = a; render(); },
    login: () => {
      const name = (ui.login.name || (S && S.child.name) || '').trim();
      try { localStorage.setItem(LS_KEY, JSON.stringify({ temi: TEMI_ID, child: name, at: Date.now() })); } catch (e) { /* 저장 불가 환경 */ }
      replace('home');
      if (S) toast('success', `${TEMI_NAME}에 연결했어요`, name ? `${name}의 하루를 여기서 볼 수 있어요` : '');
    },
    logout: () => { try { localStorage.removeItem(LS_KEY); } catch (e) { /* 무시 */ } replace('login'); },
    // ④
    formType: t => { if (ui.form.id) return; /* 이미 만든 할 일은 종류를 바꿀 수 없음(서버도 거절) */ ui.form.type = t; if (!ui.form.title || ui.form.title === '장난감 구조대' || ui.form.title === '독서 퀴즈') ui.form.title = t === 'toy_rescue' ? '장난감 구조대' : '독서 퀴즈'; render(); },
    formPoints: d => { ui.form.points = Math.max(10, Math.min(100, ui.form.points + Number(d))); render(); },
    formToy: id => { const i = ui.form.toy_ids.indexOf(id); if (i >= 0) ui.form.toy_ids.splice(i, 1); else ui.form.toy_ids.push(id); render(); },
    formSave: () => {
      const f = ui.form;
      if (f.busy) return;
      if (!f.title.trim()) { toast('warning', '할 일 이름을 적어 주세요'); $('#f-title') && $('#f-title').focus(); return; }
      if (f.type === 'reading_quiz' && !f.book_title.trim()) { toast('warning', '책 제목을 적어 주세요'); return; }
      const quest = { type: f.type, title: f.title.trim(), points: f.points, deadline: f.deadline };
      if (f.id) quest.id = f.id;
      if (f.type === 'toy_rescue') quest.toy_ids = f.toy_ids.slice(); else if (f.type === 'reading_quiz') quest.book_title = f.book_title.trim();
      // 서버가 받아 준 뒤에만 "저장했어요"(거절되면 사유를 토스트로 보여 주고 화면에 남는다)
      f.busy = true; render();
      cmdChecked('upsert_quest', { quest: quest }).then(function () {
        f.busy = false;
        toast('success', '저장했어요', `${quest.title} · ${quest.points}점 · ${quest.deadline}까지`);
        if (view.name === 'todo_edit' && ui.form === f) back();
      }, function (err) {
        f.busy = false;
        toast('warning', '저장하지 못했어요', err && err.message);
        if (view.name === 'todo_edit') render();
      });
    },
    formDelete: () => {
      const f = ui.form;
      if (!f || !f.id || f.busy) return;
      if (!window.confirm(`'${f.title}'을(를) 삭제할까요? 되돌릴 수 없어요.`)) return;
      cmdChecked('delete_quest', { quest_id: f.id }).then(function () {
        toast('info', '할 일을 삭제했어요', f.title);
        if (view.name === 'todo_edit' && ui.form === f) replace('todo');   // 상세 화면은 삭제된 퀘스트를 가리키므로 목록으로 돌아간다
      }, function (err) {
        toast('warning', '삭제하지 못했어요', err && err.message);
      });
    },
    // ⑤
    goal: d => { ui.reward.goal = Math.max(10, Math.min(200, ui.reward.goal + Number(d))); render(); },
    rule: k => { const def = (RULES.find(r => r[0] === k) || [])[3] || 5; ui.reward.rules[k] = ui.reward.rules[k] > 0 ? 0 : def; render(); },
    rewardSave: () => {
      client.cmd('set_reward', { goal: ui.reward.goal, reward: ui.reward.reward.trim() || '게임 20분', bonus_rules: Object.assign({}, ui.reward.rules) });
      toast('success', '보상을 저장했어요', `${ui.reward.goal}점 → ${ui.reward.reward.trim() || '게임 20분'}`);
      back();
    },
    // ⑥
    override: a => { const [quest_id, status] = a.split('|'); client.cmd('parent_override', { quest_id, status }); toast('info', status === 'done' ? '완료로 인정했어요' : '보류로 바꿨어요'); },
    // ⑦
    approve: a => {
      const [approval_id, decision] = a.split('|');
      const ap = ((S.parent && S.parent.approvals) || []).find(x => x.id === approval_id);
      client.cmd('approve', { approval_id, decision });
      if (ap && ap.type === 'door_visitor' && window.ParentDoorVisitor) {   // 현관 확인 카드: 승인/거절 대신 그 뜻으로
        const t = window.ParentDoorVisitor.toastFor(decision === 'approved' ? 'home' : 'not_home');
        toast(t[0], t[1]);
        return;
      }
      toast(decision === 'approved' ? 'success' : 'info', { approved: '승인했어요', declined: '거절했어요', later: '나중에 다시 볼게요' }[decision]);
    },
    // 현관 확인 배너 (2026-12-18): home(제가 왔어요)·not_home(아니에요)·clear(경계 풀기) — 거절되면(확인이 이미 끝남) 사유 토스트
    doorVisitor: ans => {
      const t = window.ParentDoorVisitor ? window.ParentDoorVisitor.toastFor(ans) : ['info', '보냈어요'];
      cmdChecked('door_visitor', { answer: ans }).then(function () {
        toast(t[0], t[1]);
      }, function (err) {
        toast('warning', '현관 확인을 보내지 못했어요', err && err.message);
      });
    },
    // ⑧
    delay: m => { client.cmd('set_delay', { delay_min: Number(m) }); },   // 결과(eta·delay_min·reorder_preview)는 서버 상태로 받는다
    delayEta: v => { if (!v) return; client.cmd('set_delay', { eta: v }); },
    applyReorder: () => { client.cmd('apply_reorder', {}); toast('success', '일정을 바꿨어요', `Temi가 ${S.child.name}에게 알려 줄 거예요`); back(); },
    // ⑨
    goto: loc => { client.cmd('remote_goto', { location: loc }); toast('info', `Temi를 ${LOC[loc] || loc}(으)로 보냈어요`); },
    remoteSayToggle: () => { ui.remote.sayOpen = !ui.remote.sayOpen; render(); if (ui.remote.sayOpen) { const el = $('#r-say'); el && el.focus(); } },
    remoteChat: () => { ui.remote.chat = !ui.remote.chat; render(); },
    remoteSay: () => { const t = (ui.remote.say || '').trim(); if (!t) return; client.cmd('remote_say', { text: t }); ui.remote.say = ''; toast('info', 'Temi가 말했어요', t); render(); },
    remoteOff: () => back(),   // off cmd는 onLeave('remote')가 보낸다
    // ⑩
    // call_answer 는 지금 거는 사람(call.with)에 대한 응답(SPEC 10.5). 거절해도 화면을 닫지 않는다:
    // 체인이 남아 있으면 다음 사람(아빠)이 이 화면에서 바로 울리고, 끝나면 call.status 변화를 따라 닫힌다(onState).
    callAnswer: a => {
      const c = S.call || {};
      const who = c.with || '엄마';
      client.cmd('call_answer', { accept: a === '1' });
      if (a !== '1') {
        const chain = c.chain || [];
        const idx = chain.indexOf(who);
        const next = idx >= 0 && idx < chain.length - 1 ? chain[idx + 1] : null;
        toast('info', `${who} 전화를 거절했어요`, next ? `Temi가 ${next}에게 걸어요` : chain.length ? `${josa(S.child.name, '이가/가')} 영상 메시지를 남길 수 있어요` : '');
      }
    },
    // 실제 통화 — 거절되면(긴급·통화 중·걸 수 없음) 사유 토스트. 걸렸는지는 서버 상태(call.native)로 안다 (SPEC 26.2)
    callTemi: () => {
      cmdChecked('parent_call', {}).then(function () {
        toast('info', 'Temi에게 전화를 걸어 달라고 했어요', '걸리면 휴대폰 temi 앱이 울려요');
      }, function (err) {
        toast('warning', '전화를 걸 수 없어요', err && err.message);
      });
    },
    callEnd: () => { client.cmd('end_call', {}); toast('info', '통화를 끝낼게요'); /* 화면은 call.status 변화를 따라간다(파일 머리 주석의 SPEC 변경 요청 참고) */ },
    sticker: id => {
      const s = STICKERS.find(x => x[0] === id) || STICKERS[0];
      client.cmd('send_sticker', { sticker: s[3], label: s[1] });
      if (!ui.call.sent.includes(s[0])) ui.call.sent.push(s[0]);
      ui.call.big = s[3];
      render();
      setTimeout(() => { ui.call.big = null; if (view.name === 'call') render(); }, 1200);
    },
    // ⑪
    msgSeen: id => { const m = ((S.parent && S.parent.messages) || []).find(x => x.id === id); if (m && !m.seen) client.cmd('mark_message_seen', { message_id: id }); if (m) toast('info', `${m.at} 메시지`, m.text); },
    // ⑬
    makeReport: () => { ui.reportBusy = true; client.cmd('make_report', {}); render(); setTimeout(() => { ui.reportBusy = false; if (view.name === 'report') render(); }, 6000); },
    // ⑭
    setting: k => { if (k === 'notify_danger') return; ui.settings[k] = !ui.settings[k]; render(); },
    ageBand: k => {
      if (S.child && S.child.age_band === k) return;
      client.cmd('set_child', { age_band: k });   // 화면 반영은 서버 상태(child.age_band)로
      toast('success', '연령대를 바꿨어요', `${(AGE_BANDS.find(b => b[0] === k) || [])[1] || k} · Temi 말투가 바뀌어요`);
    },
    // ⑭ 영상통화 연결 (SPEC 15.2): "slot|contact", contact 빈 값 = 연습 통화(null)
    callContact: a => {
      const i = a.indexOf('|');
      const slot = a.slice(0, i), contact = a.slice(i + 1) || null;
      const cur = ((S.call && S.call.contacts) || {})[slot];
      if ((cur == null ? null : cur) === contact) return;
      client.cmd('set_call_contact', { slot, contact });   // 화면 반영은 서버 상태(call.contacts)로
      toast('success', '영상통화 연결을 바꿨어요', contact == null ? '연습 통화(모의)로 해요' : contact === 'admin' ? '관리자에게 temi 앱으로 걸어요' : `${contact}에게 temi 앱으로 걸어요`);
    },
    // 내일 준비 (SPEC 10.3)
    supply: a => {
      const parts = a.split('|');
      const item = supplyItems().find(i => i.id === parts[0]);
      client.cmd('supply_parent', { item_id: parts[0], action: parts[1] });
      if (!item) return;
      if (parts[1] === 'ack') toast('info', '공지를 확인했어요', item.name);
      else toast('success', parts[1] === 'bought' ? '사 왔다고 알렸어요' : '집에 있었다고 알렸어요', `${josa(S.child.name, '이한테/한테')} ‘${item.name} 가방에 넣기’ 퀘스트를 보내요`);
    },
    supSay: () => {
      const name = S.child.name;
      const t = (window.prompt(`${josa(name, '이한테/한테')} Temi가 대신 할 말을 적어 주세요`, '') || '').trim();
      if (!t) return;
      client.cmd('remote_say', { text: t });
      toast('info', 'Temi가 말했어요', t);
    },
    // 방 공기 카드 (SPEC 20.7): 켜고 끄기는 서버가 플러그에 보낸다. 화면 반영은 서버 상태(room_air.purifier)로, 거절되면 사유를 토스트로
    purifier: a => {
      const on = a === 'on';
      cmdChecked('purifier_set', { on: on }).then(function () {
        toast('info', on ? '공기청정기를 켜 달라고 했어요' : '공기청정기를 꺼 달라고 했어요');
      }, function (err) {
        toast('warning', '공기청정기를 바꾸지 못했어요', err && err.message);
      });
    },
    // Temi 충전하러 보내기 (SPEC 23.6): 하던 일이 있으면 서버가 미룬다(robot.charge_pending). 안전 화면·통화·원격 중이면 서버가 거절 → 사유 토스트
    sendCharge: () => {
      cmdChecked('send_to_charge', {}).then(function () {
        toast('info', 'Temi에게 충전하러 가라고 했어요', '하던 일이 있으면 끝난 뒤에 가요');
      }, function (err) {
        toast('warning', '충전하러 보내지 못했어요', err && err.message);
      });
    },
    // 알림 link → 화면 이동
    link: k => { openLink(k); },
    toastOpen: k => { $('#toast').hidden = true; openLink(k); },
  };
  function diffMin(a, b) {
    if (!/^\d{1,2}:\d{2}$/.test(a) || !/^\d{1,2}:\d{2}$/.test(b)) return 0;
    const [h1, m1] = a.split(':').map(Number), [h2, m2] = b.split(':').map(Number);
    return (h2 * 60 + m2) - (h1 * 60 + m1);
  }

  document.addEventListener('click', e => {
    const el = e.target.closest('[data-act]');
    if (!el || el.disabled) return;
    const fn = ACT[el.dataset.act];
    if (fn) fn(el.dataset.arg);
  });
  document.addEventListener('input', e => {
    const el = e.target.closest('[data-bind]');
    if (!el) return;
    setPath(el.dataset.bind, el.value);
  });
  document.addEventListener('change', e => {
    const el = e.target.closest('[data-change]');
    if (el && ACT[el.dataset.change]) ACT[el.dataset.change](el.value);
  });
  document.addEventListener('keydown', e => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test((e.target.tagName || '')) || e.target.isContentEditable;
    if (e.key === 'Enter' && typing) {
      const el = e.target.closest('[data-enter]');
      if (el && ACT[el.dataset.enter]) { e.preventDefault(); ACT[el.dataset.enter](); }
      return;
    }
    if (!MOCK || typing || e.metaKey || e.ctrlKey || e.altKey) return;
    const name = SCREEN_KEYS[e.key];
    if (name) { e.preventDefault(); if (TABS.some(t => t.name === name)) replace(name); else go(name, name === 'todo_detail' ? { id: 'q_toy' } : {}); return; }
    if (e.key === 'n') mock.fire('notify', { level: 'warning', title: '거절이 계속돼요', body: '독서 퀴즈를 3번 거절했어요. 쉬는 시간을 줬어요' });
    if (e.key === 'c') mock.ring();
    if (e.key === 'd') mock.preset('call_dad');
    if (e.key === 'p') mock.preset('toast_supplies');
    if (e.key === 'r') mock.reset();
  });

  /* ------------------------------------------------------------------ 휴대폰 프레임 scale-to-fit */
  function fit() {
    const mobile = window.innerWidth <= 480 || (window.innerWidth <= 820 && window.innerHeight <= 480 && false);
    document.body.classList.toggle('mobile', mobile);
    document.body.classList.toggle('desktop', !mobile);
    const phone = $('#phone');
    if (mobile) { phone.style.transform = ''; return; }
    const W = 360 + 28, H = 760 + 28;
    const s = Math.min((window.innerWidth - 24) / W, (window.innerHeight - 24) / H, 1.15);
    phone.style.transform = `scale(${s.toFixed(3)})`;
  }
  window.addEventListener('resize', fit);
  fit();

  /* ------------------------------------------------------------------ 서버 상태 수신 */
  let lastCallKey = 'none|';
  function onState(s) {
    S = s;
    drive.onState(s);      // 서버가 방향 조작을 끝냈으면(다른 이동·긴급 등) 누르기를 끝낸다
    // 아이 통화 수신 → ⑩ 자동 진입. 체인(엄마 → 아빠)으로 거는 사람이 바뀌어도 다시 띄운다(SPEC 10.5).
    const call = s.call || {};
    const cs = call.status || 'none';
    const callKey = `${cs}|${call.with || ''}`;
    // 현관 경계의 실제 통화는 temi 앱이 울린다 — 여기서 받을 것이 없으니 현관 확인 카드를 덮지 않는다 (SPEC 26.3)
    if (cs === 'ringing' && call.by !== 'door_alert' && callKey !== lastCallKey && view.name !== 'call' && view.name !== 'login') go('call');
    lastCallKey = callKey;
    if (cs === 'connected' && !ui.call.connectedAt) ui.call.connectedAt = Date.now();
    if (cs !== 'connected' && cs !== 'ringing') { ui.call.connectedAt = null; ui.call.sent = []; }
    // 영상 메시지 녹화 시간: 녹화가 (다시) 시작되면 이 휴대폰 시계로 잰다(서버 started_at 형식에 기대지 않음)
    const recKey = call.recording ? String(call.recording.started_at || 'rec') : '';
    if (recKey !== ui.call.recKey) { ui.call.recKey = recKey; ui.call.recAt = recKey ? Date.now() : null; }
    if (s.report && ui.reportBusy) ui.reportBusy = false;
    const wasActive = lastCallStatus !== 'none';
    lastCallStatus = cs;
    // 통화(또는 메시지 녹화)가 끝나 서버 상태가 none으로 돌아오면 ⑩ 화면에서 자동으로 이전 화면으로
    if (view.name === 'call' && cs === 'none' && wasActive) { back(); return; }
    renderFromState();
  }
  function onEvent(ev) {
    if (!ev) return;
    if (ev.kind === 'notify') toast(ev.level, ev.title, ev.body, ev.link || linkFor(ev.title, ev.body));
    if (ev.kind === 'call' && ev.status === 'ringing' && ev.by !== 'door_alert' && view.name !== 'call' && view.name !== 'login') go('call');
  }

  /* ------------------------------------------------------------------ 모의(mock) 클라이언트: SPEC 4절 샘플 상태 */
  function mockState() {
    const roomAir = window.ParentRoomAir ? window.ParentRoomAir.mockState() : {};   // room_air · pi_power (SPEC 20.3·22.2)
    return Object.assign(roomAir, {
      version: 1, day: '2026-11-02', now: '16:12',
      child: { name: '지우', age: 8, age_band: 'lower' },
      phase: 'quest_running', overlay: null, mood: 'tired', active_quest_id: 'q_book',
      score: { today: 40, goal: 60, reward: '게임 20분', bonus_log: [{ kind: 'combo', points: 5, at: '16:20' }], bonus_rules: { self_start: 5, before_deadline: 5, no_hint_correct: 3, combo: 5 } },
      quests: [
        { id: 'q_book', type: 'reading_quiz', title: '독서 퀴즈 『구름빵』', subtitle: '『구름빵』을 읽고 퀴즈 3문제', points: 30, est_min: 10, deadline: '18:00', order: 1, status: 'active', reason_changed: '피곤하다고 해서 독서를 먼저 했어요.', points_earned: 0, started_at: '16:06', finished_at: null, book_title: '구름빵', registered: true },
        { id: 'q_toy', type: 'toy_rescue', title: '장난감 구조대', subtitle: '친구 3마리를 상자로 구해 줘', points: 30, est_min: 5, deadline: '17:00', order: 2, status: 'partial', reason_changed: null, points_earned: 20, started_at: '16:01', finished_at: '16:05', toy_ids: ['bear', 'dino', 'rabbit'], time_limit_sec: 300, partial_reason: '“토끼 인형을 못 찾겠어.” 아이가 찾기를 멈췄고, Temi가 남은 장난감을 내일 다시 찾기로 했어요.' },
        { id: 'q_pack_s1', type: 'pack', title: '크레파스 가방에 넣기', kid_title: '크레파스 가방에 넣기', subtitle: '', points: 10, est_min: 2, order: 3, status: 'pending', reason_changed: null, points_earned: 0, started_at: null, finished_at: null, item_id: 's1', added_by: 'child' },
        { id: 'q_book2', type: 'reading_quiz', title: '독서 퀴즈 『수박 수영장』', subtitle: '새 책', points: 30, est_min: 10, deadline: '18:30', order: 4, status: 'awaiting_approval', reason_changed: null, points_earned: 0, started_at: null, finished_at: null, book_title: '수박 수영장', registered: false },
        { id: 'q_desk', type: 'toy_rescue', title: '책상 정리', subtitle: '책상 위 친구들을 상자로', points: 20, est_min: 5, deadline: '18:30', order: 5, status: 'pending', reason_changed: null, points_earned: 0, started_at: null, finished_at: null, toy_ids: ['bear'], time_limit_sec: 300 },
        { id: 'q_book3', type: 'reading_quiz', title: '독서 퀴즈 『팥죽 할멈』', subtitle: '', points: 30, est_min: 10, deadline: '19:00', order: 6, status: 'hold', reason_changed: '내일로 미룸 · 쉬는 시간 요청', points_earned: 0, started_at: null, finished_at: null, book_title: '팥죽 할멈', registered: true },
      ],
      toys: [
        { id: 'bear', name: '곰돌이', tag_uid: '04A1B2C3', home_box: 'box1', status: 'rescued', rescued_at: '16:02' },
        { id: 'dino', name: '공룡', tag_uid: '04D4E5F6', home_box: 'box2', status: 'rescued', rescued_at: '16:04' },
        { id: 'rabbit', name: '토끼', tag_uid: '04A7B8C9', home_box: 'box3', status: 'waiting', rescued_at: null },
      ],
      toy_rescue: { rescued: 2, total: 3, timer_ends_at: null, observation: { step: 'front', result: 'floor_toys', floor_toy_ids: ['rabbit'] }, wrong_box_last: null },
      quiz: { book_title: '구름빵', cover_verified: true, questions: [{ q: '구름빵을 먹은 아이들은 어떻게 됐을까?', ref: '하늘로 둥실 떠올랐다', hint: '비 오는 날 하늘을 생각해 봐' }, { q: '구름은 어디에 걸려 있었을까?', ref: '나뭇가지', hint: '나무를 떠올려 봐' }, { q: '아이들은 빵을 누구에게 가져다줬을까?', ref: '아빠', hint: '버스에 갇힌 사람' }], idx: 2, correct: 2, hint_used: [false, true, false], wrong_count: [0, 1, 0], listening: true, last_feedback: '맞았어! 나뭇가지에 걸려 있었지.', reread_requested: false },
      refusal: { count: 1, last_reason: 'tired', break_ends_at: null, pending_suggestion: null },
      robot: Object.assign({ location: 'living', moving_to: null, camera_on: false, remote_connected: false, remote_by: null,
        bridge: { version: 'temi-quest-shell/0.7 (mock)', drive: true, call: true }, drive: { on: false, why: null, at: null } },
        window.ParentCharge ? window.ParentCharge.mockRobot() : {}),   // battery · charge_pending (SPEC 23.3)
      call: { status: 'none', with: null, chain: ['엄마', '아빠'], chain_idx: 0, chain_log: [], recording: null, started_at: null, message_recorded: null, stickers: [],
        attempt: 0, native: null, contacts: { parent: 'admin', second: null }, available: [{ name: '이지우맘', role: 0, admin: true }, { name: '이지우아빠', role: 2, admin: false }] },
      weather: { status: 'ok', place: '안산', updated_at: null, now: { temp: 5.9, feels: 3.1, code: 1, text: '대체로 맑음', precip_mm: 0, wind_kmh: 10.5 },
        today: { max: 14.8, min: 5.5, pop: 0, code: 1, text: '대체로 맑음' }, tomorrow: { max: 16.0, min: 7.0, pop: 0, code: 3, text: '흐림' },
        air: { pm10: 49.8, pm25: 39.3, grade: '나쁨' }, error: null },
      supplies: {
        date: '2026-11-03', date_label: '11월 3일 화요일', step: 'done', source: 'voice', told_at: '15:46', notified: true,
        transcript: '선생님이 내일 크레파스랑 물감 가져오래. 그리고 내일은 체육복 입고 오래.',
        items: [
          { id: 's1', kind: 'supply', name: '크레파스', detail: '', status: 'have', quest_id: 'q_pack_s1', parent_status: null },
          { id: 's2', kind: 'supply', name: '물감', detail: '', status: 'need', quest_id: null, parent_status: null },
          { id: 's3', kind: 'notice', name: '체육복 입고 오기', detail: '바깥 놀이가 있어요', acked: false },
        ],
      },
      parent: {
        eta: '19:00', delay_min: 0,
        approvals: [
          { id: 'a1', type: 'reward', title: '60점을 모았어요! 게임 20분을 줄까요?', detail: '장난감 구조대 30 + 독서 퀴즈 30 · 보너스 +5', status: 'pending', created_at: '16:12', options: ['나중에', '승인하기'] },
          { id: 'a2', type: 'deadline_change', title: '독서 퀴즈 마감을 18:30으로 미룰까요?', detail: 'Temi: 피곤하다고 해서 10분 쉬었어요. 18:00 → 18:30', status: 'pending', created_at: '16:12', options: ['그대로 두기', '미루기'] },
          { id: 'a3', type: 'new_book_quest', title: '『수박 수영장』 퀴즈를 추가할까요?', detail: '등록 안 된 책이에요. Temi가 표지를 확인했어요. 30점', status: 'pending', created_at: '16:12', options: ['나중에', '추가하기'] },
        ],
        notifications: [
          { id: 'n1', level: 'info', title: '도착', body: '지우가 집에 왔어요', at: '15:42' },
          { id: 'n7', level: 'info', title: '지우가 내일 물감이 필요하대요', body: '집에 없다고 해서 부탁드려요. 체육복 입고 오기 공지도 있어요.', at: '15:47', link: 'supplies' },
          { id: 'n2', level: 'success', title: '완료', body: '독서 퀴즈 『구름빵』 · +30점', at: '15:58' },
          { id: 'n3', level: 'warning', title: '부분 완료', body: '장난감 구조대 2/3 · 토끼를 못 찾았어요', at: '16:05' },
          { id: 'n4', level: 'warning', title: '거절이 계속돼요', body: '독서 퀴즈를 3번 거절했어요. 쉬는 시간을 줬어요', at: '16:12' },
          { id: 'n5', level: 'danger', title: '때림 반복', body: '10분 안에 3번 감지됐어요. 안전 모드로 바꿨어요', at: '16:24' },
          { id: 'n6', level: 'danger', title: '위험 구역 문 열림', body: '주방 안전문이 열렸어요. Temi가 아이를 부르고 있어요', at: '16:31' },
        ],
        messages: [
          { id: 'm0', text: '퀴즈 다 맞혔어. 게임 언제 해?', at: '17:02', day: '2026-11-01', duration_sec: 18, seen: true },
          { id: 'm2', text: '집에 왔어! 오늘 구름빵 읽을 거야.', at: '15:44', duration_sec: 11, seen: false },
          { id: 'm1', text: '엄마 나 장난감 두 개 구했어! 토끼는 못 찾았어…', at: '16:20', duration_sec: 24, seen: false },
        ],
        reorder_preview: null,
        second_guardian: '아빠 010-****-2817',
        settings: { no_go_zone: '욕실', danger_door: '주방 안전문', safety_word: '살려주세요' },
      },
      safety: { door_kitchen_open: false, door_entrance_open: false, impacts: [], impact_stage: 0, safety_mode: false, safety_word_hits: [], emergency: { active: false, stage: 0, started_at: null, connected: false } },
      dialog: { temi_says: '구름은 어디에 걸려 있었을까?', child_said: '음… 나무?', listening: true, choices: [], dev_hint: null },
      llm: { provider: 'anthropic', status: 'mock', last_error: null, calls: 3 },
      log: [{ at: '15:42', kind: 'arrival', text: '지우가 집에 왔어요' }, { at: '16:05', kind: 'partial', quest_id: 'q_toy', text: '토끼 인형을 못 찾겠어' }],
      report: null,
    });
  }
  function mockClient() {
    const stateHandlers = [], eventHandlers = [];
    let st = mockState();
    const emit = () => stateHandlers.forEach(h => h(JSON.parse(JSON.stringify(st))));
    const fire = (kind, ev) => eventHandlers.forEach(h => h(Object.assign({ kind }, ev)));
    // 연락처 설정(contacts·available)은 통화가 끝나도 남는다(SPEC 15.2)
    const freshCall = () => ({ status: 'none', with: null, chain: ['엄마', '아빠'], chain_idx: 0, chain_log: [], recording: null, started_at: null, message_recorded: null, stickers: [],
      attempt: (st && st.call && st.call.attempt) || 0, native: null,
      contacts: (st && st.call && st.call.contacts) || { parent: 'admin', second: null }, available: (st && st.call && st.call.available) || [] });
    // 영상 메시지(SPEC 10.5) 흉내: 녹화 시작 → 아이 말이 이어 붙음 → 보내기 → parent.messages
    function startMessage() {
      const c = st.call;
      c.status = 'message'; c.recording = null;
      const step = (ms, fn) => setTimeout(() => { if (st.call !== c || c.status !== 'message') return; fn(); emit(); }, ms);
      step(1500, () => { c.recording = { started_at: st.now, text: '', max_sec: 30 }; });
      step(3000, () => { c.recording.text = '엄마 아빠, 나 크레파스'; });
      step(4500, () => { c.recording.text = '엄마 아빠, 나 크레파스 가방에 넣었어!'; });
      step(7500, () => {
        st.parent.messages.push({ id: 'm' + Date.now().toString(36), text: c.recording.text, at: st.now, duration_sec: 6, seen: false });
        st.call = freshCall();
        fire('notify', { level: 'info', title: '영상 메시지', body: '지우가 영상 메시지를 남겼어요' });
      });
    }
    const api = {
      role: 'parent',
      onState(h) { stateHandlers.push(h); h(JSON.parse(JSON.stringify(st))); return api; },
      onEvent(h) { eventHandlers.push(h); return api; },
      onRobot() { return api; }, onStatus(h) { h('connected'); return api; },
      get state() { return st; },
      close() { },
      // 서버 대신 최소한의 반응만 흉내 낸다(실제 규칙은 서버가 가짐)
      cmd(name, payload) {
        console.log('[mock cmd]', name, payload);
        const p = payload || {};
        switch (name) {
          case 'approve': { const a = st.parent.approvals.find(x => x.id === p.approval_id); if (a) a.status = p.decision; if (a && a.type === 'reward' && p.decision === 'approved') { fire('notify', { level: 'success', title: '보상 전달', body: 'Temi가 지우에게 게임 20분을 알려 줬어요' }); } if (a && a.type === 'new_book_quest' && p.decision === 'approved') { const q = st.quests.find(x => x.id === 'q_book2'); if (q) q.status = 'pending'; } if (window.ParentDoorVisitor) window.ParentDoorVisitor.mockApprove(st, a, p.decision); break; }
          case 'set_delay': { const base = st.parent.base_eta || st.parent.eta; st.parent.base_eta = base; st.parent.delay_min = Math.max(0, p.delay_min != null ? Number(p.delay_min) : diffMin(base, p.eta)); st.parent.eta = addMinutes(base, st.parent.delay_min); st.parent.reorder_preview = { order: ['q_book', 'break_15', 'q_toy', 'q_desk'], notes: ['쉬는 시간 15분 추가', `장난감 구조대 17:00 → ${addMinutes('17:00', Math.min(st.parent.delay_min, 60))}`] }; break; }
          case 'apply_reorder': { const pv = st.parent.reorder_preview; if (pv) { let n = 1; pv.order.forEach(id => { const q = st.quests.find(x => x.id === id); if (q) { q.order = n++; q.reason_changed = `엄마가 ${st.parent.delay_min}분 늦어서 순서를 다시 짰어요.`; } }); st.quests.filter(q => !pv.order.includes(q.id)).forEach(q => { q.order = n++; }); } st.parent.reorder_preview = null; break; }
          case 'remote_connect': if (p.on && st.overlay === 'emergency') break; st.robot.remote_connected = !!p.on; st.robot.remote_by = p.on ? '엄마' : null; st.robot.camera_on = !!p.on; break;
          case 'remote_goto': st.robot.moving_to = p.location; setTimeout(() => { st.robot.location = p.location; st.robot.moving_to = null; emit(); }, 1500); break;
          case 'drive_sync': drive.onSync({ id: p.id, t: p.t, at: p.t }); return api;      // 서버 대신 바로 답한다
          case 'remote_drive': {          // 누르기 시작·끝에만 상태가 바뀐다 (SPEC 26.1)
            const on = p.dir !== 'stop';
            if (st.robot.drive.on === on) return api;
            st.robot.drive = { on: on, why: on ? null : 'released', at: st.now };
            if (on) st.robot.moving_to = null;
            break;
          }
          case 'parent_call':
            st.call = Object.assign(freshCall(), { status: 'ringing', with: '엄마', by: 'parent', chain: ['엄마'], attempt: (st.call.attempt || 0) + 1, outcome: null });
            break;
          case 'remote_say': st.dialog.temi_says = p.text; st.dialog.child_said = null; break;
          case 'call_answer': {
            // SPEC 10.5 흉내: 엄마 거절 → 아빠 ringing → 아빠 거절 → status "message"(영상 메시지 녹화)
            const c = st.call;
            if (c.status !== 'ringing') break;
            if (c.native && c.native.state === 'dialing') { fire('notify', { level: 'warning', title: '휴대폰 temi 앱에서 받아 주세요', body: '실제 통화는 temi 앱으로 걸려 와요' }); break; }   // SPEC 15.3
            const who = c.with || '엄마';
            c.chain_log = c.chain_log || [];
            if (p.accept) { c.status = 'connected'; c.started_at = st.now; c.chain_log.push({ who, result: 'connected' }); break; }
            c.chain_log.push({ who, result: 'declined' });
            const chain = c.chain || [];
            const next = chain.indexOf(who) + 1;
            if (next > 0 && next < chain.length) { c.chain_idx = next; c.with = chain[next]; c.status = 'ringing'; }
            else if (chain.length) startMessage();
            else { c.status = 'declined'; setTimeout(() => { if (st.call === c) { st.call = freshCall(); emit(); } }, 1500); }
            break;
          }
          case 'supply_parent': {
            const it = ((st.supplies && st.supplies.items) || []).find(x => x.id === p.item_id);
            if (!it) break;
            if (p.action === 'ack') { it.acked = true; break; }
            if (it.parent_status) break;
            it.parent_status = p.action;   // bought | had → 챙기기 퀘스트(added_by parent)
            const qid = 'q_pack_' + it.id;
            if (!st.quests.find(x => x.id === qid)) {
              st.quests.push({ id: qid, type: 'pack', title: `${it.name} 가방에 넣기`, kid_title: `${it.name} 가방에 넣기`, subtitle: '', points: 10, est_min: 2, order: st.quests.length + 1, status: 'pending', reason_changed: null, points_earned: 0, started_at: null, finished_at: null, item_id: it.id, added_by: 'parent' });
            }
            it.quest_id = qid;
            st.dialog.temi_says = `엄마가 ${josa(it.name, '을/를')} 준비해 줬대! 가방에 넣어 줄래?`;
            break;
          }
          case 'set_child': if (p.age_band) st.child.age_band = p.age_band; break;
          case 'set_call_contact': if (p.slot === 'parent' || p.slot === 'second') st.call.contacts[p.slot] = p.contact == null || p.contact === '' ? null : p.contact; break;
          case 'end_call': st.call.status = 'ended'; setTimeout(() => { st.call.status = 'none'; emit(); }, 1500); break;
          case 'send_sticker': st.call.stickers.push({ sticker: p.sticker, label: p.label || '', at: st.now }); break;   // 서버와 같은 모양({sticker, at} + label)
          case 'mark_message_seen': { const m = st.parent.messages.find(x => x.id === p.message_id); if (m) m.seen = true; break; }
          case 'parent_override': { const q = st.quests.find(x => x.id === p.quest_id); if (q) { q.status = p.status; if (p.status === 'done') q.points_earned = q.points; if (p.status === 'hold') q.partial_reason = '부모가 보류로 바꿨어요'; } break; }
          case 'make_report': setTimeout(() => { st.report = { summary: '오늘 지우는 피곤해서 독서를 먼저 했어요. 토끼 인형은 못 찾았지만 끝까지 해 보려고 했어요.', praise_request: '칭찬 한마디 부탁해요!', completed: [{ id: 'q_book', title: '독서 퀴즈 『구름빵』', status: 'done', points_earned: 30, reason: null }, { id: 'q_toy', title: '장난감 구조대', status: 'partial', points_earned: 20, reason: '토끼 인형을 못 찾았어요' }], bonus: ['combo'] }; emit(); }, 900); break;
          case 'upsert_quest': { const q = p.quest || {}; if (q.id) { Object.assign(st.quests.find(x => x.id === q.id) || {}, q); } else { st.quests.push(Object.assign({ id: 'q_' + Date.now().toString(36), status: 'pending', order: st.quests.length + 1, reason_changed: null, points_earned: 0, started_at: null, finished_at: null, subtitle: '' }, q)); } break; }
          case 'delete_quest': st.quests = st.quests.filter(x => x.id !== p.quest_id); break;
          case 'set_reward': st.score.goal = p.goal; st.score.reward = p.reward; st.score.bonus_rules = p.bonus_rules; break;
          case 'purifier_set': if (window.ParentRoomAir) window.ParentRoomAir.mockCmd(st, p); break;
          case 'send_to_charge': if (window.ParentCharge) window.ParentCharge.mockCmd(st); break;
          case 'door_visitor': if (window.ParentDoorVisitor) window.ParentDoorVisitor.mockCmd(st, p); break;
          default: break;
        }
        emit();
        return api;
      },
      // 서버(state.py)가 ValueError(HTTP 400)로 거절하는 경우만 흉내 낸다 → cmdChecked가 사유를 토스트로 보여 준다
      check(name, payload) {
        const p = payload || {};
        if (name === 'upsert_quest') {
          const q = p.quest || {};
          const cur = q.id ? st.quests.find(x => x.id === q.id) : null;
          if (cur && q.type && q.type !== cur.type) return '종류는 바꿀 수 없어요';
          if (cur && cur.status === 'active') return '진행 중인 퀘스트는 수정할 수 없어요';
        }
        if (name === 'delete_quest') {
          const cur = st.quests.find(x => x.id === p.quest_id);
          if (!cur) return '없는 퀘스트';
          if (cur.status === 'active') return '진행 중인 퀘스트는 삭제할 수 없어요';
        }
        if (name === 'parent_call') {
          if (st.overlay === 'emergency') return '긴급 상황 중에는 영상통화를 걸 수 없어요';
          if (st.call.status === 'ringing' || st.call.status === 'connected') return '이미 통화 중이에요. 지금 통화가 끝난 뒤에 걸어 주세요';
          if (!st.robot.bridge) return '실제 통화를 걸 수 없어요 — 로봇 Temi 화면이 서버에 연결돼 있지 않아요';
          return null;
        }
        if (name === 'send_to_charge' && window.ParentCharge) return window.ParentCharge.mockCheck(st);
        if (window.ParentDoorVisitor) return window.ParentDoorVisitor.mockCheck(st, name, p);
        return null;
      },
      fire,
      ring() { st.call = Object.assign(freshCall(), { status: 'ringing', with: '엄마', started_at: st.now }); emit(); fire('call', { status: 'ringing' }); },
      reset() { st = mockState(); emit(); },
      // ?preset= / 키(d, p) 로 SPEC 10절 상태를 바로 만든다
      preset(name) {
        const dropPacks = () => { st.quests = st.quests.filter(q => q.type !== 'pack'); };
        switch (name) {
          case 'supplies_after':      // 스케치 15: 물감 사 왔어요 + 공지 확인
            api.cmd('supply_parent', { item_id: 's2', action: 'bought' });
            api.cmd('supply_parent', { item_id: 's3', action: 'ack' });
            return api;
          case 'pack_done':
            st.quests.filter(q => q.type === 'pack').forEach(q => { q.status = 'done'; q.points_earned = q.points; q.finished_at = q.finished_at || st.now; });
            break;
          case 'supplies_check':      // 아이가 아직 답하는 중(크레파스 unknown)
            st.supplies.step = 'check'; st.supplies.notified = false;
            st.supplies.items[0].status = 'unknown'; st.supplies.items[0].quest_id = null;
            dropPacks();
            break;
          case 'supplies_listen':
            st.supplies = Object.assign(st.supplies, { step: 'listen', told_at: null, items: [], transcript: '선생님이 내일 크레파스랑 물감 가져오래.' });
            dropPacks();
            break;
          case 'supplies_empty':
            st.supplies = { date: '2026-11-03', date_label: '11월 3일 화요일', step: null, source: null, transcript: '', told_at: null, items: [], notified: false };
            dropPacks();
            break;
          case 'call_dad':            // 엄마가 안 받아서 아빠에게 거는 중
            st.call = Object.assign(freshCall(), { status: 'ringing', with: '아빠', chain_idx: 1, chain_log: [{ who: '엄마', result: 'missed' }], started_at: st.now });
            emit(); fire('call', { status: 'ringing' });
            return api;
          case 'call_message':        // 둘 다 안 받아서 영상 메시지 녹화 중
            st.call = Object.assign(freshCall(), { status: 'message', with: '아빠', chain_idx: 1, chain_log: [{ who: '엄마', result: 'missed' }, { who: '아빠', result: 'declined' }], recording: { started_at: st.now, text: '엄마 아빠, 나 크레파스 가방에 넣었어!', max_sec: 30 } });
            break;
          case 'preschool': st.child.age_band = 'preschool'; break;
          case 'call_native':         // SPEC 15.7: Temi가 temi 앱으로 엄마에게 거는 중
            st.call = Object.assign(freshCall(), { status: 'ringing', with: '엄마', started_at: st.now, attempt: 1 });
            st.call.native = { session: 'sess-demo-1', who: '엄마', state: 'dialing', at: st.now, attempt: 1, reason: null, incoming: false };
            emit(); fire('call', { status: 'ringing' });
            return api;
          case 'drive_old': st.robot.bridge = { version: 'temi-quest-shell/0.6 sdk/0.10.80', drive: false, call: true }; break;   // 옛 Temi 앱
          case 'drive_none': st.robot.bridge = null; break;                                                                         // 로봇 화면 없음
          case 'call_asked': api.cmd('parent_call', {}); return api;
          case 'call_failed': st.call = Object.assign(freshCall(), { status: 'ended', with: '엄마', by: 'parent', chain: ['엄마'],
            outcome: { result: 'failed', reason: 'no_contact', text: 'Temi에서 엄마 연락처를 찾지 못했어요. 설정 「영상통화 연결」을 확인해 주세요.' } }); break;
          case 'weather_error': st.weather = Object.assign({}, st.weather, { status: 'error', now: null, error: 'timeout' }); break;
          case 'toast_supplies': {    // 잠금화면 푸시 대신 앱 안 토스트(link) — 누르면 「내일 준비」
            const n = st.parent.notifications.find(x => x.link === 'supplies');
            if (n) fire('notify', { level: n.level, title: n.title, body: n.body, link: n.link });
            return api;
          }
          default:                    // 방 공기·UPS 프리셋 (room_air.js) · Temi 배터리 프리셋 (charge.js)
            if (!(window.ParentRoomAir && window.ParentRoomAir.mockPreset(st, name))
              && !(window.ParentCharge && window.ParentCharge.mockPreset(st, name))
              && !(window.ParentDoorVisitor && window.ParentDoorVisitor.mockPreset(st, name))) return api;   // 현관 확인 (door_visitor.js)
        }
        emit();
        return api;
      },
    };
    return api;
  }
  let mock = null;

  /* ------------------------------------------------------------------ ⑨ 방향 조작 (drive.js, SPEC 26.1) */
  let wsConnected = false;
  const NO_DRIVE = { release: () => false, held: () => false, onState: () => {}, onSync: () => {}, online: () => {}, listen: () => {} };   // drive.js 가 없는 옛 파일 조합
  const drive = window.ParentDrive ? window.ParentDrive.create({
    send: (name, payload) => client.cmd(name, payload),
    getState: () => S,
    isConnected: () => MOCK || wsConnected,
    onEnd: flushPendingRender,
    onWait: () => toast('info', '연결을 확인하고 있어요', '잠시 뒤 다시 눌러 주세요'),
  }) : NO_DRIVE;
  drive.listen(document, window);

  /* ------------------------------------------------------------------ 시작 */
  function start() {
    let connected = false;
    try { connected = !!localStorage.getItem(LS_KEY); } catch (e) { /* 무시 */ }
    view = { name: connected ? 'home' : 'login', params: {} };
    if (MOCK) {
      const qs = new URLSearchParams(location.search);
      const screen = qs.get('screen');
      const startAt = screen && Object.prototype.hasOwnProperty.call(VIEWS, screen) ? screen : null;
      if (startAt && startAt !== 'login') view = { name: 'home', params: {} };
      mock = mockClient();
      client = mock;
      client.onState(onState).onEvent(onEvent);
      if (startAt && view.name !== startAt) {
        const params = startAt === 'todo_detail' ? { id: qs.get('id') || 'q_toy' } : qs.get('id') ? { id: qs.get('id') } : {};
        if (startAt === 'login' || TABS.some(t => t.name === startAt)) replace(startAt, params); else go(startAt, params);
      }
      // 화면을 연 다음에 상태를 바꾼다(예: call_dad 는 수신 화면 자동 진입까지 재현)
      (qs.get('preset') || '').split(',').map(x => x.trim()).filter(Boolean).forEach(name => mock.preset(name));
      console.log('[parent] mock 모드: 키 1~9,0,-,=,[,] 로 화면 ①~⑭ 전환, s=내일 준비, n=알림 토스트, p=준비물 알림(link), c=통화 수신(엄마), d=아빠에게 거는 중, r=초기화');
    } else {
      client = TemiQuestClient.connect({ role: 'parent' });
      client.onState(onState).onEvent(onEvent).onStatus(s => {
        $('#conn').hidden = s === 'connected';
        wsConnected = s === 'connected';
        drive.online(wsConnected);      // 끊김 → 누르기를 끝낸다 (로봇은 서버·앱 쪽에서도 스스로 멈춘다) · 붙음 → 서버 시계를 맞춘다 (SPEC 26.5)
      });
      client.onRobot((m) => { if (m.action === 'drive_sync') drive.onSync(m); });
      // 분마다 오는 clock 은 S.now_iso 만 바꾼다 → 방 공기 카드의 서버 시각 차이를 지금 다시 잰다 (SPEC 22.2 "UPS 정보 없음" 10분)
      if (client.onClock) client.onClock(() => { if (window.ParentRoomAir) window.ParentRoomAir.noteServerTime(S); });
    }
    render();
  }
  start();
  window.ParentApp = { get state() { return S; }, get view() { return view; }, go, back, render, client: () => client };
})();
