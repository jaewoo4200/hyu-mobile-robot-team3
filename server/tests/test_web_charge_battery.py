"""화면 회귀 시험 — Temi 배터리·충전하러 보내기 (SPEC 23.3·23.6, 화면·Android 브리지 쪽).

test_web_room_air_screens.py 와 같은 방식: 화면 JS 를 node 의 vm 안에서 그대로 돌린다(가짜 DOM·가짜 서버 클라이언트·가짜 fetch·가짜 시계·
가짜 TemiBridge). 네트워크·브라우저 없이 돈다. node 가 없으면 건너뛴다. 서버 쪽(charge intent·pending·자동 복귀)은 다른 시험이 맡는다 —
여기서는 SPEC 의 이름(robot.battery {level, charging, updated_at} | null · robot.charge_pending {by, at} | null ·
cmd battery {level, charging} · send_to_charge {})만 믿는다.

다루는 것
- web/shared/battery.js (TemiBattery): 서버에 보낼 값 고르기(payload), 부모·시뮬레이터 줄 글자(view), Temi 시계 옆 "🔋 15%"(tagText).
  키가 없거나(옛 서버) 값이 이상해도 예외 없음.
- web/temi/app.js: 브리지 battery 이벤트 → temi cmd battery(바뀔 때만), 시작할 때 bridge.getBattery()(0.6), 쌓인 이벤트 처리,
  다시 붙을 때·서버가 값을 잃었을 때·5분 넘게 묵었을 때 다시 알리기(1분에 한 번까지, 옛 서버에는 안 함), 앱이 가려진 동안은 다시 알리지 않고
  돌아오면 지금 값 읽기·묵은 값 한 번 다시, 배터리 부족 표시와 숨기는 때, mock 프리셋.
- web/parent/charge.js + app.js: 홈 기기 상태 줄 "Temi 배터리 54% · 충전 중", 「충전하러 보내기」 → POST /api/cmd send_to_charge (role parent),
  충전 중이면 버튼 끔, 거절 사유 토스트, 미룬 충전 둘째 줄, 옛 서버, mock 흐름.
- web/sim/battery.js + app.js: 16번 패널 cmd(가짜 값·15%·충전대·잘못된 값 거절·send_to_charge REST) 와 표시.
- 파일 글자: 스크립트 순서, Temi CSS 자리(옛 웹뷰 규칙), Android 브리지 0.6(getBattery·리스너 붙이고 떼기·같은 값 거름).
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

POC = Path(__file__).resolve().parents[2]
WEB = Path(os.environ.get("TEMI_WEB_ROOT") or POC / "web")
ANDROID_SRC = POC / "android" / "TemiQuestShell" / "app" / "src" / "main" / "java" / "com" / "temiquest" / "shell"
NODE = shutil.which("node")

HARNESS = r"""
'use strict';
const vm = require('vm');
const fs = require('fs');
const path = require('path');
const web = process.argv[2];
const read = (rel) => fs.readFileSync(path.join(web, rel), 'utf8');
const T0 = Date.parse('2026-12-08T07:20:00Z');                 // 16:20 KST
const MIN = 60 * 1000;
const iso = (ms) => new Date(ms).toISOString().replace('Z', '+00:00');
const tick = () => new Promise((r) => setImmediate(r));
const plain = (x) => JSON.parse(JSON.stringify(x));

/* ---------- 가짜 DOM: id·선택자마다 하나의 요소, 요소 안 querySelector 도 선택자마다 같은 요소 ---------- */
function makeEl() {
  const kids = {};
  const e = {
    hidden: false, textContent: '', innerHTML: '', className: '', value: '', checked: false, disabled: false, title: '',
    style: {}, dataset: {}, children: [], listeners: {}, scrollTop: 0, scrollHeight: 0,
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    addEventListener(ev, fn) { (e.listeners[ev] = e.listeners[ev] || []).push(fn); }, removeEventListener() {},
    appendChild(c) { e.children.push(c); return c; }, removeChild(c) { e.children.splice(e.children.indexOf(c), 1); },
    get firstChild() { return e.children[0]; }, lastChild: { textContent: '' },
    querySelector(sel) { return kids[sel] || (kids[sel] = makeEl()); }, querySelectorAll() { return []; }, contains() { return false; },
    focus() {}, select() {}, setAttribute() {}, removeAttribute() {}, getAttribute() { return null; }, closest() { return null; },
    getBoundingClientRect() { return { width: 1280, height: 800 }; },
    fire(ev, extra) { (e.listeners[ev] || []).forEach((fn) => fn(Object.assign({ target: e, preventDefault() {} }, extra || {}))); },
  };
  return e;
}
function makeDom() {
  const els = {};
  const get = (sel) => els[sel] || (els[sel] = makeEl());
  const docListeners = {};
  const document = {
    body: makeEl(), activeElement: null, hidden: false,
    querySelector: get, getElementById: (id) => get('#' + id), querySelectorAll() { return []; },
    createElement() { return makeEl(); }, execCommand() { return false; },
    addEventListener(ev, fn) { (docListeners[ev] = docListeners[ev] || []).push(fn); },
  };
  return { document, els, get, docListeners };
}
/* 가짜 시계: setTimeout/setInterval 과 Date.now 를 advance(ms) 로 함께 움직인다 */
function makeClock() {
  let now = T0;
  const timers = new Map();
  let nextId = 1;
  const RealDate = Date;
  class FakeDate extends RealDate {
    constructor(...a) { if (a.length) super(...a); else super(now); }
    static now() { return now; }
  }
  return {
    Date: FakeDate,
    now: () => now,
    setTimeout(fn, ms) { const id = nextId++; timers.set(id, { at: now + Math.max(0, Number(ms) || 0), fn, every: 0 }); return id; },
    setInterval(fn, ms) { const id = nextId++; timers.set(id, { at: now + ms, fn, every: ms }); return id; },
    clear(id) { timers.delete(id); },
    advance(ms) {
      const end = now + ms;
      for (;;) {
        let best = null;
        for (const [id, t] of timers) if (t.at <= end && (!best || t.at < best.t.at)) best = { id, t };
        if (!best) break;
        now = best.t.at;
        if (best.t.every) best.t.at += best.t.every; else timers.delete(best.id);
        try { best.t.fn(); } catch (err) { /* 화면 타이머 예외는 시험 대상이 아님 */ }
      }
      now = end;
    },
  };
}
function baseCtx(dom, clock, extra) {
  const ctx = Object.assign({
    console: { log() {}, warn() {}, error() {}, info() {} }, document: dom.document, location: { search: '', protocol: 'http:', host: 'x' },
    navigator: {}, URLSearchParams, JSON, Math, Array, Object, String, Number, Boolean, Date: clock.Date, Promise, RegExp, isNaN, isFinite, parseInt, parseFloat,
    setTimeout: clock.setTimeout, clearTimeout: clock.clear, setInterval: clock.setInterval, clearInterval: clock.clear,
    addEventListener() {}, innerWidth: 1280, innerHeight: 800, requestAnimationFrame() { return 0; },
    localStorage: { getItem() { return '1'; }, setItem() {}, removeItem() {} },
  }, extra || {});
  ctx.window = ctx;
  vm.createContext(ctx);
  return ctx;
}
function loadPure(files) {
  const ctx = { console: { log() {}, warn() {}, error() {} }, JSON, Math, Date, String, Number, Array, Object, isNaN, isFinite,
    setTimeout() { return 0; }, clearTimeout() {} };
  ctx.window = ctx;
  vm.createContext(ctx);
  files.forEach((f) => vm.runInContext(read(f), ctx, { filename: f }));
  return ctx;
}

/* ---------- 상태 견본 ---------- */
function robot(extra) { return Object.assign({ location: 'living', moving_to: null, battery: null, charge_pending: null }, extra || {}); }
function batt(level, charging, agoMs) { return { level: level, charging: charging, updated_at: iso(T0 - (agoMs || 0)) }; }
function st(r, extra) { return Object.assign({ now_iso: iso(T0), robot: r }, extra || {}); }

const S = {};

/* ---------- shared/battery.js ---------- */
function TB() { return loadPure(['shared/battery.js']).TemiBattery; }
S.payload = () => {
  const B = TB();
  const p = (l, c) => B.payload(l, c);
  return {
    ok: [p(54, true), p(0, false), p(100, true), p('54', false), p(49.6, false)],
    bad: [p(-1, true), p(101, false), p('abc', true), p(null, true), p(undefined, true), p('', true), p(true, true), p(54, 'yes'), p(54), p(NaN, true), p(Infinity, false)],
  };
};
S.view = () => {
  const B = TB();
  const v = (r, extra, nowMs) => plain(B.view(st(r, extra), nowMs));
  return {
    charging: v(robot({ battery: batt(54, true) })),
    full: v(robot({ battery: batt(100, true) })),
    discharging: v(robot({ battery: batt(54, false) })),
    low: v(robot({ battery: batt(15, false) })),
    lowCharging: v(robot({ battery: batt(15, true) })),
    going: v(robot({ battery: batt(15, false), moving_to: 'home_base' })),
    pendingAuto: v(robot({ battery: batt(15, false), charge_pending: { by: 'auto', at: iso(T0) } })),
    pendingParent: v(robot({ battery: batt(54, false), charge_pending: { by: 'parent', at: iso(T0) } })),
    pendingOdd: v(robot({ battery: batt(54, false), charge_pending: { by: 'robot', at: iso(T0) } })),
    unknown: v(robot()),
    unknownPending: v(robot({ charge_pending: { by: 'child', at: iso(T0) } })),
    stale: v(robot({ battery: batt(54, false, 12 * MIN) })),
    staleHours: v(robot({ battery: batt(80, true, 125 * MIN) })),
    tenMinutes: v(robot({ battery: batt(54, false, 10 * MIN) })),
    chargingTenMinutes: v(robot({ battery: batt(80, true, 10 * MIN) })),
    chargingElevenMinutes: v(robot({ battery: batt(80, true, 11 * MIN) })),
    chargingNoTime: v(robot({ battery: { level: 80, charging: true } })),
    noTime: v(robot({ battery: { level: 54, charging: false } })),
    weird: v(robot({ battery: { level: 'abc', charging: 'yes', updated_at: 'x' } })),
    stringLevel: v(robot({ battery: batt('33', false) })),
    nowFromArg: v(robot({ battery: batt(54, false) }), { now_iso: undefined }, T0 + 11 * MIN),
    oldServer: B.view(st({ location: 'living', moving_to: null })),
    noRobot: B.view({ now_iso: iso(T0) }), nothing: B.view(null), undef: B.view(undefined),
  };
};
S.tag = () => {
  const B = TB();
  const t = (r) => B.tagText(st(r));
  return {
    low: t(robot({ battery: batt(15, false) })), edge: t(robot({ battery: batt(20, false) })), above: t(robot({ battery: batt(21, false) })),
    zero: t(robot({ battery: batt(0, false) })), charging: t(robot({ battery: batt(15, true) })), unknown: t(robot()),
    oldServer: t({ location: 'living' }), nothing: B.tagText(null), weird: t(robot({ battery: { level: 'x', charging: false } })),
  };
};

/* ---------- temi/app.js (가짜 DOM·가짜 시계·가짜 TemiBridge) ---------- */
function temiEnv(opts) {
  opts = opts || {};
  const dom = makeDom(), clock = makeClock();
  ['listen-note', 'word-band', 'safety-hint', 'game-card', 'air-tag'].forEach((id) => { dom.get('#' + id).hidden = true; });
  const battSlot = dom.get('#clock').querySelector('.batt');
  battSlot.hidden = true;                                        // index.html 의 hidden
  if (opts.noBattSlot) {                                         // 웹뷰가 옛 index.html 을 들고 있음
    const c = dom.get('#clock'), q = c.querySelector;
    c.querySelector = (sel) => (sel === '.batt' ? null : q(sel));
  }
  const cbs = {}, sent = [];
  const client = { cmd(n, p) { sent.push([n, plain(p || {})]); }, onStatus(f) { cbs.status = f; }, onClock(f) { cbs.clock = f; },
    onEvent(f) { cbs.event = f; }, onRobot(f) { cbs.robot = f; }, onState(f) { cbs.state = f; } };
  let bridge = null;
  if (opts.bridge !== false) {
    bridge = { isReady: () => true, getContacts: () => '[]', version: () => 'temi-quest-shell/0.6 sdk/0.10.80',
      startCall: () => JSON.stringify({ ok: false, reason: 'no_contact' }) };
    ['speak', 'goTo', 'tiltAngle', 'stopMovement', 'backoff', 'markHere', 'goToMark', 'beWithMe', 'look', 'lookAt', 'turnBy',
      'startListening', 'stopListening'].forEach((n) => { bridge[n] = () => {}; });
    if (opts.getBattery) bridge.getBattery = opts.getBattery;
  }
  const extra = { TemiScreens: {}, TemiQuestClient: { connect: () => client } };
  if (bridge) extra.TemiBridge = bridge;
  if (opts.queue) extra.__temiEventQueue = opts.queue.slice();
  const ctx = baseCtx(dom, clock, extra);
  const files = ['temi/screens/common.js', 'shared/game.js', 'temi/game_card.js', 'shared/room_air.js'].concat(opts.noBatteryJs ? [] : ['shared/battery.js']);
  files.forEach((f) => vm.runInContext(read(f), ctx, { filename: f }));
  const scr = (theme, more) => ({ render: () => Object.assign({ html: '<div></div>', theme }, more || {}) });
  ctx.TemiScreens.idle = scr('dark', { clock: true, weather: true });
  ctx.TemiScreens.quest_select = scr('warm', { clock: true, weather: true });
  ctx.TemiScreens.call = scr('call', { clock: false, noChrome: true });
  ctx.TemiScreens.danger_door = scr('danger', { clock: false, noChrome: true });
  ctx.TemiScreens.emergency = scr('danger', { clock: false, noChrome: true });
  ctx.TemiScreens.remote = scr('warm', { clock: false, noChrome: true });
  ctx.TemiScreens.refusal = scr('warm', { clock: true });
  vm.runInContext(read('temi/app.js'), ctx, { filename: 'app.js' });
  if (opts.connected !== false) cbs.status('connected');
  return {
    clock, sent, ctx, cbs,
    battSent: () => sent.filter((x) => x[0] === 'battery').map((x) => x[1]),
    temi: (e) => ctx.onTemiEvent(e),
    state: (s) => cbs.state(s),
    status: (s) => cbs.status(s),
    tag: () => (battSlot.hidden || dom.get('#clock').hidden ? null : battSlot.textContent),
    air: () => !dom.get('#air-tag').hidden,
  };
}
function temiState(r, extra) {
  return Object.assign({ phase: 'idle', overlay: null, score: {}, call: {}, child: { name: '지우' }, now_iso: iso(T0),
    safety: { safety_word_hits: [], emergency: { active: false }, word_prompt_until: null, person_sensor: 'unknown' },
    parent: { settings: { safety_word: '살려주세요' } }, robot: r, dialog: { listening: false } }, extra || {});
}
S.temi_forward = () => {
  const env = temiEnv();                                         // 0.5 브리지(getBattery 없음)
  const atStart = env.battSent();
  env.temi({ type: 'battery', level: 54, charging: false });
  env.temi({ type: 'battery', level: 54, charging: false });     // 같은 값 반복
  env.temi({ type: 'battery', level: 54, charging: true });
  ['abc', 101, -3, null].forEach((l) => env.temi({ type: 'battery', level: l, charging: true }));
  env.temi({ type: 'battery', level: 50 });                      // charging 없음
  env.temi({ type: 'battery', level: 49.6, charging: true });
  return { atStart, sent: env.battSent() };
};
S.temi_start_reads_bridge = () => {
  const run = (getBattery, more) => temiEnv(Object.assign({ getBattery }, more || {})).battSent();
  const env = temiEnv({ getBattery: () => '{"level":40,"charging":true}' });
  const first = env.battSent();
  env.temi({ type: 'battery', level: 40, charging: true });      // Android 가 start() 에서 같은 값을 또 보냄
  return {
    first, afterSame: env.battSent(),
    nullText: run(() => 'null'), empty: run(() => ''), throws: run(() => { throw new Error('boom'); }), badJson: run(() => '{level'),
    outOfRange: run(() => '{"level":140,"charging":false}'),
    beforeConnect: run(() => '{"level":12,"charging":false}', { connected: false }),
    noBridge: temiEnv({ bridge: false }).battSent(),
  };
};
S.temi_queue = () => {
  const env = temiEnv({ queue: [{ type: 'battery', level: 30, charging: false }, { type: 'arrived', location: 'living' },
    { type: 'battery', level: 31, charging: true }] });
  return { battery: env.battSent(), arrived: env.sent.filter((x) => x[0] === 'robot_arrived').length };
};
S.temi_resend = () => {
  const env = temiEnv();
  const count = () => env.battSent().length;
  const out = {};
  env.state(temiState({ location: 'living', moving_to: null }));                  // 아직 이 기기가 값을 모름
  out.noValue = count();
  env.temi({ type: 'battery', level: 54, charging: false });
  out.first = count();
  env.clock.advance(2 * MIN);
  env.state(temiState({ location: 'living', moving_to: null }));                  // 옛 서버: robot 에 battery 키 없음
  out.oldServer = count();
  env.state(temiState(robot()));                                                   // 서버가 다시 켜져 값을 잃음
  out.lost = count();
  env.state(temiState(robot()));                                                   // 1분 안에는 또 보내지 않는다
  out.lostAgain = count();
  env.clock.advance(61 * 1000);
  env.state(temiState(robot({ battery: batt(54, false) })));                      // 서버에 새 값
  out.fresh = count();
  env.state(temiState(robot({ battery: batt(54, false, 4 * MIN) })));
  out.fourMin = count();
  env.state(temiState(robot({ battery: batt(54, false, 6 * MIN) })));             // 5분 넘게 묵음 → 다시
  out.sixMin = count();
  /* 분마다 오는 clock: ws.js 가 상태의 now_iso 를 바꾼 뒤 onClock 을 부른다 */
  env.clock.advance(61 * 1000);
  const s = temiState(robot({ battery: batt(54, false, 3 * MIN) }));
  env.state(s);
  out.beforeClock = count();
  s.now_iso = iso(T0 + 3 * MIN);
  env.cbs.clock({ type: 'clock', now: '16:23', now_iso: s.now_iso });
  out.afterClock = count();
  env.clock.advance(61 * 1000);
  env.status('disconnected');
  env.status('connected');                                                         // 다시 붙음
  out.reconnect = count();
  out.lastPayload = env.battSent().slice(-1)[0];
  return out;
};
/* 앱이 가려짐 (Android app_state hidden — onStop 에서 배터리 리스너를 뗀다). 가려진 동안 분마다 clock·상태·재연결이 와도
 * 마지막 값을 다시 알리지 않고, 돌아오면(app_state visible → 300ms 뒤 정리) 지금 값을 읽거나 묵은 값을 한 번 다시 알린다 */
function hiddenEnv(getBattery) {
  const env = temiEnv(getBattery ? { getBattery } : {});
  const s = temiState(robot({ battery: batt(80, true) }));      // 서버 값: T0 에 받은 80% 충전 중
  env.state(s);
  const minutes = (from, to) => {
    for (let m = from; m <= to; m++) {
      env.clock.advance(T0 + m * MIN - env.clock.now());
      s.now_iso = iso(T0 + m * MIN);                             // ws.js 가 상태의 now_iso 를 바꾼 뒤 onClock 을 부른다
      env.cbs.clock({ type: 'clock', now: '16:20', now_iso: s.now_iso });
    }
  };
  return {
    env, s, minutes,
    count: () => env.battSent().length,
    last: () => env.battSent().slice(-1)[0],
    hide: () => env.temi({ type: 'app_state', state: 'hidden' }),
    show: () => { env.temi({ type: 'app_state', state: 'visible' }); env.clock.advance(400); },
  };
}
S.temi_hidden = () => {
  const out = {};
  /* 오래 가려짐 (0.5 브리지, getBattery 없음) */
  const a = hiddenEnv(null);
  a.env.temi({ type: 'battery', level: 80, charging: true });
  out.longStart = a.count();
  a.hide();
  a.minutes(1, 30);
  out.longClock = a.count();
  a.env.state(a.s);                                              // 30분 묵은 서버 값이 상태로 와도
  out.longState = a.count();
  a.env.status('disconnected');
  a.env.status('connected');                                     // 가려진 동안 다시 붙어도
  out.longReconnect = a.count();
  a.show();
  out.longVisible = a.count();
  out.longVisiblePayload = a.last();
  /* 가려진 동안 값이 바뀜 (0.6 브리지 getBattery) → 돌아오면 지금 값 */
  let now = '{"level":80,"charging":true}';
  const b = hiddenEnv(() => now);
  out.changedStart = b.count();
  b.hide();
  b.minutes(1, 30);
  out.changedHidden = b.count();
  now = '{"level":76,"charging":false}';                         // 충전대에서 떨어졌다
  b.show();
  out.changedVisible = b.count();
  out.changedPayload = b.last();
  /* 가려진 동안 값이 그대로 (getBattery 가 같은 값) → 묵은 서버 값이라 한 번 다시 */
  const c = hiddenEnv(() => '{"level":80,"charging":true}');
  c.hide();
  c.minutes(1, 30);
  c.show();
  out.sameVisible = c.count();
  out.samePayload = c.last();
  /* 잠깐 가려짐 (2분, 서버 값이 아직 새것) → 돌아와도 바로는 안 보내고, 5분째 clock 에 평소처럼 다시 알린다 */
  const d = hiddenEnv(null);
  d.env.temi({ type: 'battery', level: 80, charging: true });
  d.hide();
  d.minutes(1, 2);
  d.show();
  out.briefVisible = d.count();
  d.minutes(3, 4);
  out.briefFourMin = d.count();
  d.minutes(5, 5);
  out.briefFiveMin = d.count();
  return out;
};
S.temi_tag = () => {
  const env = temiEnv();
  const out = {};
  const look = (k, s) => { env.state(s); out[k] = { tag: env.tag(), air: env.air() }; };
  const low = () => robot({ battery: batt(15, false) });
  const purOn = { status: 'ok', purifier: { provider: 'mock', state: 'on' } };
  look('low', temiState(low()));
  look('edge', temiState(robot({ battery: batt(20, false) })));
  look('above', temiState(robot({ battery: batt(21, false) })));
  look('charging', temiState(robot({ battery: batt(15, true) })));
  look('unknown', temiState(robot()));
  look('oldServer', temiState({ location: 'living', moving_to: null }));
  look('qsel', temiState(low(), { phase: 'quest_select' }));
  look('refusal', temiState(low(), { phase: 'quest_select', overlay: 'refusal' }));
  look('call', temiState(low(), { phase: 'quest_select', overlay: 'call' }));
  look('danger', temiState(low(), { overlay: 'danger_door' }));
  look('emergency', temiState(low(), { overlay: 'emergency' }));
  look('emergencyFlag', temiState(low(), { phase: 'quest_select', safety: { safety_word_hits: [], emergency: { active: true }, word_prompt_until: null } }));
  look('remote', temiState(low(), { overlay: 'remote' }));
  const w = temiState(low(), { phase: 'quest_select' });
  w.safety.word_prompt_until = iso(T0 + 15000); w.safety.safety_word_hits = ['16:20:01'];
  look('word', w);
  look('withAir', temiState(low(), { room_air: purOn }));
  look('back', temiState(robot({ battery: batt(12, false) })));
  return out;
};
S.temi_old_files = () => {
  const noJs = temiEnv({ noBatteryJs: true });
  noJs.temi({ type: 'battery', level: 15, charging: false });   // payload 를 못 고르면 보내지 않는다
  noJs.state(temiState(robot({ battery: batt(15, false) })));
  let err = null;
  const noSlot = temiEnv({ noBattSlot: true });
  try { noSlot.state(temiState(robot({ battery: batt(15, false) }))); } catch (e) { err = String(e && e.stack || e); }
  return { noJsTag: noJs.tag(), noJsSent: noJs.battSent(), noSlotErr: err };
};
S.temi_mock_batt = () => {
  const ctx = loadPure(['temi/mock.js', 'shared/battery.js']);
  const c = ctx.TemiMock.create();
  c.loadPreset('batt');
  const s = c.state;
  return { has: ctx.TemiMock.presetKeys.indexOf('batt') >= 0, phase: s.phase, game: s.game, battery: plain(s.robot.battery),
    purifier: s.room_air && s.room_air.purifier.state, tag: ctx.TemiBattery.tagText(s),
    baseHasBattery: Object.prototype.hasOwnProperty.call(ctx.TemiMock.BASE.robot, 'battery') };
};

/* ---------- parent/charge.js ---------- */
function PC() { return loadPure(['shared/battery.js', 'parent/charge.js']).ParentCharge; }
S.parent_line = () => {
  const P = PC();
  const l = (r) => P.line(st(r));
  return {
    charging: l(robot({ battery: batt(54, true) })),
    discharging: l(robot({ battery: batt(54, false) })),
    low: l(robot({ battery: batt(15, false) })),
    unknown: l(robot()),
    pending: l(robot({ battery: batt(54, false), charge_pending: { by: 'parent', at: iso(T0) } })),
    stale: l(robot({ battery: batt(54, false, 30 * MIN) })),
    staleCharging: l(robot({ battery: batt(80, true, 30 * MIN) })),
    evil: l(robot({ battery: batt(54, false), charge_pending: { by: '<img src=x onerror=alert(1)>', at: iso(T0) } })),
    oldServer: l({ location: 'living' }), noState: P.line(null),
  };
};
S.parent_mock_rules = () => {
  const P = PC();
  const mk = (phase, r, overlay) => ({ phase: phase, overlay: overlay || null, robot: Object.assign({ location: 'living', moving_to: null }, P.mockRobot(), r || {}) });
  const running = mk('quest_running'); P.mockCmd(running);
  const idle = mk('idle'); P.mockCmd(idle);
  const charging = mk('idle', { battery: { level: 80, charging: true } }); P.mockCmd(charging);
  const presets = {};
  const ps = mk('idle');
  ['temi_low', 'temi_charging', 'temi_none', 'temi_pending', 'nope'].forEach((n) => { presets[n] = { ok: P.mockPreset(ps, n), robot: plain(ps.robot) }; });
  return {
    base: plain(P.mockRobot()),
    running: plain(running.robot), idle: plain(idle.robot), charging: plain(charging.robot),
    checks: [P.mockCheck(mk('idle', {}, 'call')), P.mockCheck(mk('idle', {}, 'emergency')), P.mockCheck(mk('idle', { remote_connected: true })),
      P.mockCheck(mk('quest_running'))],
    presets,
  };
};

/* ---------- parent/app.js 홈 (가짜 DOM, 서버 모드·mock 모드) ---------- */
function parentApp(fetchReply, search) {
  const dom = makeDom(), clock = makeClock();
  const fetched = [];
  const cbs = {};
  const client = { role: 'parent', cmd() {}, onState(h) { cbs.state = h; return client; }, onEvent(h) { cbs.event = h; return client; },
    onStatus(h) { cbs.status = h; return client; }, onRobot() { return client; }, onClock(h) { cbs.clock = h; return client; } };
  const ctx = baseCtx(dom, clock, {
    TemiQuestClient: { connect: () => client },
    fetch: (url, opts) => { fetched.push({ url, body: opts && opts.body ? JSON.parse(opts.body) : null }); return Promise.resolve(fetchReply || { ok: true, status: 200, json: () => Promise.resolve({ ok: true }) }); },
  });
  ctx.location.search = search || '';
  ['shared/room_air.js', 'parent/room_air.js', 'shared/battery.js', 'parent/charge.js', 'parent/app.js'].forEach((f) => vm.runInContext(read(f), ctx, { filename: f }));
  return {
    state: (s) => cbs.state(s), screen: () => dom.get('#screen').innerHTML, toast: () => dom.get('#toast'), fetched, ctx,
    click: (act, arg) => (dom.docListeners.click || []).forEach((fn) => fn({ target: { closest: () => ({ disabled: false, dataset: { act, arg } }) } })),
  };
}
function parentState(r, extra) {
  return Object.assign({ day: '2026-12-08', now: '16:20', now_iso: iso(T0), child: { name: '지우', age_band: 'lower' }, phase: 'idle', overlay: null,
    score: { today: 10, goal: 60, reward: '게임 20분' }, quests: [], toys: [], parent: { eta: '19:00', delay_min: 0, notifications: [], approvals: [], messages: [] },
    log: [], call: { status: 'none' }, robot: r }, extra || {});
}
S.parent_home = async () => {
  const app = parentApp();
  app.state(parentState(robot({ battery: batt(54, false) }), { room_air: { status: 'off', purifier: { provider: 'off', state: 'unknown' } } }));
  const home = app.screen();
  app.click('sendCharge');
  await tick(); await tick();
  const sent = plain(app.fetched);
  const toast = app.toast().innerHTML;
  app.state(parentState({ location: 'living', moving_to: null }));   // 옛 서버: battery·charge_pending 키 없음
  const old = app.screen();
  app.state(parentState(robot({ battery: batt(82, true) })));
  const charging = app.screen();
  return { home, sent, toast, old, charging };
};
S.parent_rejected = async () => {
  const app = parentApp({ ok: false, status: 400, json: () => Promise.resolve({ detail: '지금은 통화 중이라 보낼 수 없어요' }) });
  app.state(parentState(robot({ battery: batt(54, false) })));
  app.click('sendCharge');
  await tick(); await tick(); await tick();
  return { sent: plain(app.fetched), toast: app.toast().innerHTML, cls: app.toast().className };
};
S.parent_mock_flow = async () => {
  const app = parentApp(null, '?mock=1');
  const before = app.screen();
  app.click('sendCharge');                                       // mock 상태는 quest_running → 미룸
  await tick(); await tick();
  const after = app.screen();
  return { before, after, fetched: app.fetched.length, toast: app.toast().innerHTML };
};

/* ---------- sim/battery.js (16번 패널) ---------- */
function simPanel(opts) {
  const dom = makeDom(), clock = makeClock();
  const ctx = baseCtx(dom, clock);
  ['shared/battery.js', 'sim/battery.js'].forEach((f) => vm.runInContext(read(f), ctx, { filename: f }));
  const sent = [], logs = [];
  const accept = !(opts && opts.reject);
  ctx.SimBattery.bind({ cmd: (n, p) => sent.push(['ws', n, plain(p)]), cmdChecked: (n, p) => { sent.push(['rest', n, plain(p)]); return Promise.resolve(accept); },
    log: (k, t) => logs.push([k, t]) });
  dom.get('#in-batt-level').value = '54';
  return { dom, ctx, sent, logs };
}
S.sim_panel_cmds = () => {
  const p = simPanel();
  const take = () => p.sent.splice(0);
  const lv = p.dom.get('#in-batt-level'), chg = p.dom.get('#tg-batt-charging');
  p.dom.get('#btn-batt-send').fire('click'); const plainSend = take();
  chg.checked = true; p.dom.get('#btn-batt-send').fire('click'); const chargingSend = take();
  p.dom.get('#btn-batt-low').fire('click'); const low = take();
  chg.checked = false; p.dom.get('#btn-batt-dock').fire('click'); const dock = take();
  const errs0 = p.logs.length;
  ['abc', '101', '-1', '5.5', '', '  '].forEach((v) => { lv.value = v; p.dom.get('#btn-batt-send').fire('click'); });
  lv.value = ''; lv.validity = { badInput: true }; p.dom.get('#btn-batt-send').fire('click');
  const bad = take(), badErrs = p.logs.length - errs0;
  lv.validity = { badInput: false }; lv.value = '0'; p.dom.get('#btn-batt-send').fire('click'); const zero = take();
  p.dom.get('#btn-send-charge').fire('click'); const charge = take();
  return { plainSend, chargingSend, low, dock, bad, badErrs, zero, charge };
};
S.sim_panel_render = () => {
  const p = simPanel();
  const look = (s) => {
    p.ctx.SimBattery.render(s);
    return { chip: p.dom.get('#batt-status').textContent, cls: p.dom.get('#batt-status').className, line: p.dom.get('#batt-line').textContent,
      btnDisabled: p.dom.get('#btn-send-charge').disabled };
  };
  return {
    charging: look(st(robot({ battery: batt(54, true), location: 'home_base' }))),
    low: look(st(robot({ battery: batt(15, false), charge_pending: { by: 'auto', at: iso(T0) } }))),
    going: look(st(robot({ battery: batt(15, false), moving_to: 'home_base' }))),
    unknown: look(st(robot())),
    old: look(st({ location: 'living' })), nothing: look(null) || look({}),
  };
};
/* sim/app.js 전체: 스크립트가 같이 떠도 그리기 예외 없음, 충전하러 보내기는 REST(role sim)로 보내 거절 사유를 로그에 남긴다 */
S.sim_app = async () => {
  const dom = makeDom(), clock = makeClock();
  const cbs = {}, posted = [];
  const client = { role: 'sim', cmd(n, p) { posted.push(['ws', n, p]); return client; }, onState(h) { cbs.state = h; return client; },
    onEvent() { return client; }, onStatus() { return client; }, onRobot() { return client; }, onClock(h) { cbs.clock = h; return client; } };
  const json = (status, body) => Promise.resolve({ ok: status === 200, status, json: () => Promise.resolve(body) });
  const ctx = baseCtx(dom, clock, {
    TemiQuestClient: { connect: () => client },
    fetch: (url, opts) => {
      const u = String(url);
      if (u.indexOf('/api/health') === 0) return json(200, { ok: true, hand_connected: false });
      if (u === '/api/cmd') {
        const b = JSON.parse(opts.body);
        posted.push(['rest', b.role, b.name, b.payload]);
        return b.name === 'send_to_charge' ? json(400, { detail: '안전 화면이 떠 있어서 지금은 보낼 수 없어요' }) : json(200, { ok: true });
      }
      return json(500, null);
    },
  });
  ['shared/game.js', 'shared/room_air.js', 'sim/room_air.js', 'shared/battery.js', 'sim/battery.js', 'sim/app.js'].forEach((f) => vm.runInContext(read(f), ctx, { filename: f }));
  await tick(); await tick();
  let renderErr = null;
  try {
    cbs.state({ phase: 'idle', overlay: null, now_iso: iso(T0), robot: robot({ battery: batt(15, false), charge_pending: { by: 'auto', at: iso(T0) } }) });
  } catch (e) { renderErr = String(e && e.stack || e); }
  const chip = dom.get('#batt-status').textContent;
  dom.get('#in-batt-level').value = '54';                        // index.html 기본값
  const logs = () => dom.get('#log').children.map((c) => c.innerHTML);
  const mark = logs().length;
  dom.get('#btn-send-charge').fire('click');
  await tick(); await tick(); await tick();
  dom.get('#btn-batt-send').fire('click');
  let oldErr = null;
  try { cbs.state({ phase: 'idle', overlay: null, now_iso: iso(T0), robot: { location: 'living' } }); } catch (e) { oldErr = String(e && e.stack || e); }
  return { renderErr, oldErr, chip, oldChip: dom.get('#batt-status').textContent, posted: plain(posted), newLogs: logs().slice(mark) };
};

(async () => {
  const out = {};
  for (const name of Object.keys(S)) {
    try { out[name] = await S[name](); } catch (e) { out[name] = { error: String(e && e.stack || e) }; }
  }
  process.stdout.write(JSON.stringify(out));
})();
"""


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    if not NODE:
        pytest.skip("node 가 없어 배터리 화면 시험을 건너뜀")
    d = tmp_path_factory.mktemp("charge_battery_harness")
    h = d / "harness.js"
    h.write_text(HARNESS, encoding="utf-8")
    p = subprocess.run([NODE, str(h), str(WEB)], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def _r(results, name):
    r = results[name]
    assert not (isinstance(r, dict) and set(r) == {"error"}), f"{name}: {r['error']}"
    return r


# ---------- shared/battery.js ----------

def test_payload_accepts_integer_percent_and_bool_charging(results):
    r = _r(results, "payload")
    assert r["ok"] == [
        {"level": 54, "charging": True}, {"level": 0, "charging": False}, {"level": 100, "charging": True},
        {"level": 54, "charging": False}, {"level": 50, "charging": False},                     # 숫자 문자열·소수는 반올림
    ]


def test_payload_rejects_out_of_range_or_wrong_types(results):
    assert _r(results, "payload")["bad"] == [None] * 11                                         # 서버도 400 으로 거절한다 (23.3)


def test_view_formats_spec_line(results):
    r = _r(results, "view")
    assert r["charging"]["text"] == "Temi 배터리 54% · 충전 중"                                 # SPEC 23.6 글자 그대로
    assert r["charging"]["tone"] == "ok" and r["charging"]["canSend"] is False                   # 이미 충전 중이면 버튼을 끈다
    assert r["full"]["text"] == "Temi 배터리 100% · 다 찼어요"
    assert r["discharging"]["text"] == "Temi 배터리 54%" and r["discharging"]["canSend"] is True
    assert r["stringLevel"]["level"] == 33


def test_view_marks_low_battery_when_not_charging(results):
    r = _r(results, "view")
    assert r["low"]["text"] == "Temi 배터리 15% · 얼마 안 남았어요" and r["low"]["tone"] == "warning" and r["low"]["low"] is True
    assert r["lowCharging"]["low"] is False and r["lowCharging"]["tone"] == "ok"
    assert r["going"]["text"] == "Temi 배터리 15% · 충전하러 가는 중"                            # moving_to home_base


def test_view_shows_pending_charge_separately(results):
    r = _r(results, "view")
    assert r["pendingAuto"]["pending"] == "배터리가 얼마 안 남아서 하던 일 끝나면 충전하러 가요"
    assert r["pendingAuto"]["text"] == "Temi 배터리 15% · 얼마 안 남았어요"                       # 줄 글자에는 넣지 않는다
    assert r["pendingParent"]["pending"] == "부모 앱에서 보내서 하던 일 끝나면 충전하러 가요"
    assert r["pendingOdd"]["pending"] == "하던 일 끝나면 충전하러 가요"                           # 모르는 by 는 이유 없이


def test_view_without_value_keeps_line_and_button(results):
    r = _r(results, "view")
    assert r["unknown"] == {"known": False, "level": None, "charging": False, "low": False, "stale": False, "tone": "gray",
                            "text": "Temi 배터리 정보 없음", "pending": "", "canSend": True}
    assert r["unknownPending"]["pending"].startswith("아이가 말해서")
    assert r["weird"]["known"] is False                                                         # 이상한 값은 없는 것처럼


def test_view_enables_send_button_when_charging_value_is_stale(results):
    # 서버 battery.charging_now 는 10분 안 값만 믿는다 → 10분 넘은 "충전 중"이면 send_to_charge 를 받아 주므로 버튼도 켠다
    r = _r(results, "view")
    assert r["staleHours"]["canSend"] is True and r["staleHours"]["stale"] is True
    assert r["chargingElevenMinutes"]["canSend"] is True
    assert r["chargingNoTime"]["canSend"] is True                                               # 언제 값인지 모르면 서버도 "모름"


def test_view_keeps_send_button_off_for_fresh_charging_value(results):
    r = _r(results, "view")
    assert r["charging"]["canSend"] is False
    assert r["chargingTenMinutes"]["canSend"] is False                                          # 딱 10분은 서버도 아직 새 값 (age <= 600)


def test_view_marks_values_older_than_ten_minutes(results):
    r = _r(results, "view")
    assert r["stale"]["text"] == "Temi 배터리 54% · 12분 전" and r["stale"]["tone"] == "gray" and r["stale"]["stale"] is True
    assert r["staleHours"]["text"] == "Temi 배터리 80% · 충전 중 · 2시간 전"
    assert r["tenMinutes"]["stale"] is False                                                    # 딱 10분은 아직 (23.4 "10분 넘은 값")
    assert r["noTime"]["text"].endswith("언제 값인지 몰라요")
    assert r["nowFromArg"]["text"] == "Temi 배터리 54% · 11분 전"                                # now_iso 가 없으면 넘긴 시각


def test_view_is_null_for_old_server_or_missing_state(results):
    r = _r(results, "view")
    assert r["oldServer"] is None and r["noRobot"] is None and r["nothing"] is None and r["undef"] is None


def test_tag_text_only_at_or_below_twenty_and_not_charging(results):
    r = _r(results, "tag")
    assert (r["low"], r["edge"], r["zero"]) == ("🔋 15%", "🔋 20%", "🔋 0%")                       # SPEC 23.6
    assert r["above"] == "" and r["charging"] == "" and r["unknown"] == "" and r["oldServer"] == ""
    assert r["nothing"] == "" and r["weird"] == ""


def test_js_tag_threshold_matches_spec():
    js = (WEB / "shared" / "battery.js").read_text(encoding="utf-8")
    assert re.search(r"const TAG_LEVEL = 20;", js)
    assert re.search(r"const STALE_MS = 10 \* 60 \* 1000;", js)


# ---------- temi/app.js ----------

def test_temi_forwards_bridge_battery_only_when_value_changes(results):
    r = _r(results, "temi_forward")
    assert r["atStart"] == []                                                                   # 0.5 브리지(getBattery 없음)
    assert r["sent"] == [{"level": 54, "charging": False}, {"level": 54, "charging": True}, {"level": 50, "charging": True}]


def test_temi_reads_bridge_battery_at_start(results):
    r = _r(results, "temi_start_reads_bridge")
    assert r["first"] == [{"level": 40, "charging": True}]
    assert r["afterSame"] == [{"level": 40, "charging": True}]                                  # 같은 값 이벤트는 거른다
    assert r["beforeConnect"] == [{"level": 12, "charging": False}]                              # 연결 전이면 ws.js 가 REST 로 보낸다


def test_temi_ignores_unknown_or_broken_bridge_battery(results):
    r = _r(results, "temi_start_reads_bridge")
    for k in ("nullText", "empty", "throws", "badJson", "outOfRange", "noBridge"):
        assert r[k] == [], k


def test_temi_processes_queued_battery_events_but_not_past_moves(results):
    r = _r(results, "temi_queue")
    assert r["battery"] == [{"level": 30, "charging": False}, {"level": 31, "charging": True}]
    assert r["arrived"] == 0


def test_temi_resends_when_server_lost_value_but_not_to_old_server(results):
    r = _r(results, "temi_resend")
    assert r["noValue"] == 0 and r["first"] == 1
    assert r["oldServer"] == 1                                                                  # robot 에 battery 키가 없으면 다시 안 보냄
    assert r["lost"] == 2                                                                       # robot.battery null (서버 재시작)
    assert r["lostAgain"] == 2                                                                  # 1분에 한 번까지


def test_temi_refreshes_value_older_than_five_minutes(results):
    r = _r(results, "temi_resend")
    assert r["fresh"] == 2 and r["fourMin"] == 2
    assert r["sixMin"] == 3                                                                     # 10분 "모름"(23.4)에 걸리기 전에


def test_temi_resends_on_reconnect(results):
    r = _r(results, "temi_resend")
    assert r["reconnect"] == r["afterClock"] + 1
    assert r["lastPayload"] == {"level": 54, "charging": False}


def test_temi_clock_tick_refreshes_value_that_became_stale(results):
    r = _r(results, "temi_resend")
    # 상태를 받을 때는 3분 묵음 → 그대로. 분마다 오는 clock 으로 서버 시각이 3분 지나 6분 묵음 → 다시 알린다 (직전 재전송에서 1분 넘게 지남)
    assert r["beforeClock"] == 3 and r["afterClock"] == 4


def test_temi_does_not_resend_frozen_value_while_app_hidden(results):
    # 가려진 동안 Android 는 배터리 리스너를 뗀다 → 30분 동안 clock·상태·재연결이 와도 마지막 값을 새 값처럼 보내지 않는다
    r = _r(results, "temi_hidden")
    assert r["longStart"] == 1
    assert r["longClock"] == 1 and r["longState"] == 1 and r["longReconnect"] == 1
    assert r["changedHidden"] == r["changedStart"] == 1


def test_temi_resends_stale_value_once_when_app_returns(results):
    r = _r(results, "temi_hidden")
    assert r["longVisible"] == 2 and r["longVisiblePayload"] == {"level": 80, "charging": True}   # getBattery 없음 → 마지막 값
    assert r["sameVisible"] == 2 and r["samePayload"] == {"level": 80, "charging": True}          # 같은 값이어도 서버 값이 묵었으니 한 번


def test_temi_reads_current_battery_when_app_returns(results):
    r = _r(results, "temi_hidden")
    assert r["changedVisible"] == 2 and r["changedPayload"] == {"level": 76, "charging": False}  # 가려진 동안 바뀐 값 (bridge.getBattery)


def test_temi_brief_hide_keeps_normal_five_minute_refresh(results):
    r = _r(results, "temi_hidden")
    assert r["briefVisible"] == 1 and r["briefFourMin"] == 1                                    # 서버 값이 아직 5분 안 → 바로 안 보냄
    assert r["briefFiveMin"] == 2                                                               # 돌아온 뒤에는 평소처럼 5분째 다시


def test_temi_tag_shows_low_battery_near_clock(results):
    r = _r(results, "temi_tag")
    assert r["low"]["tag"] == "🔋 15%" and r["edge"]["tag"] == "🔋 20%" and r["qsel"]["tag"] == "🔋 15%"
    assert r["refusal"]["tag"] == "🔋 15%"
    assert r["above"]["tag"] is None and r["charging"]["tag"] is None
    assert r["unknown"]["tag"] is None and r["oldServer"]["tag"] is None
    assert r["back"]["tag"] == "🔋 12%"                                                         # 숨겼다가 다시 그림


def test_temi_tag_hidden_on_call_safety_remote_and_word_band(results):
    r = _r(results, "temi_tag")
    for k in ("call", "danger", "emergency", "emergencyFlag", "remote", "word"):
        assert r[k]["tag"] is None, k


def test_temi_tag_and_air_tag_show_together(results):
    r = _r(results, "temi_tag")
    assert r["withAir"] == {"tag": "🔋 15%", "air": True}


def test_temi_without_battery_module_or_slot_does_not_break(results):
    r = _r(results, "temi_old_files")
    assert r["noJsTag"] is None and r["noJsSent"] == [] and r["noSlotErr"] is None


def test_temi_mock_preset_batt(results):
    r = _r(results, "temi_mock_batt")
    assert r["has"] is True and r["phase"] == "idle" and r["game"] is None
    assert r["battery"]["level"] == 15 and r["battery"]["charging"] is False and r["tag"] == "🔋 15%"
    assert r["purifier"] == "on" and r["baseHasBattery"] is False                               # 기본 상태에는 없음


# ---------- parent/charge.js ----------

def test_parent_line_shows_battery_and_disables_button_while_charging(results):
    r = _r(results, "parent_line")
    html = r["charging"]
    assert 'class="dev-line temi-batt ok"' in html and "Temi 배터리 54% · 충전 중" in html
    assert re.search(r'data-act="sendCharge" disabled>충전하러 보내기<', html)
    assert re.search(r'data-act="sendCharge">충전하러 보내기<', r["discharging"])                 # 충전 중이 아니면 켬


def test_parent_line_low_unknown_stale_and_pending(results):
    r = _r(results, "parent_line")
    assert 'class="dev-line temi-batt warning"' in r["low"] and "얼마 안 남았어요" in r["low"]
    assert 'class="dev-line temi-batt gray"' in r["unknown"] and "Temi 배터리 정보 없음" in r["unknown"]
    assert re.search(r'data-act="sendCharge">충전하러 보내기<', r["unknown"])                      # 값이 없어도 보낼 수 있다
    assert '<span class="sub ellipsis">부모 앱에서 보내서 하던 일 끝나면 충전하러 가요</span>' in r["pending"]
    assert "sub ellipsis" not in r["discharging"]
    assert "30분 전" in r["stale"] and "gray" in r["stale"]
    assert "충전 중 · 30분 전" in r["staleCharging"]
    assert re.search(r'data-act="sendCharge">충전하러 보내기<', r["staleCharging"])               # 오래된 "충전 중"은 서버도 모름 → 켬


def test_parent_line_escapes_and_is_empty_for_old_server(results):
    r = _r(results, "parent_line")
    assert "<img" not in r["evil"]
    assert r["oldServer"] == "" and r["noState"] == ""


def test_parent_mock_rules_follow_spec(results):
    r = _r(results, "parent_mock_rules")
    assert r["base"]["battery"]["level"] == 54 and r["base"]["charge_pending"] is None
    assert r["running"]["charge_pending"]["by"] == "parent" and r["running"]["moving_to"] is None   # 퀘스트 중 → 미룸 (23.2)
    assert r["idle"]["moving_to"] == "home_base" and r["idle"]["charge_pending"] is None
    assert r["charging"]["moving_to"] is None and r["charging"]["charge_pending"] is None
    assert r["checks"][0] and r["checks"][1] and r["checks"][2] and r["checks"][3] is None
    p = r["presets"]
    assert p["temi_low"]["ok"] and p["temi_low"]["robot"]["battery"]["level"] == 15
    assert p["temi_charging"]["robot"]["battery"]["charging"] is True
    assert p["temi_none"]["robot"]["battery"] is None
    assert p["temi_pending"]["robot"]["charge_pending"]["by"] == "auto"
    assert p["nope"]["ok"] is False


# ---------- parent/app.js 홈 ----------

def test_parent_home_shows_line_and_sends_send_to_charge_as_parent(results):
    r = _r(results, "parent_home")
    assert "temi-batt" in r["home"] and "Temi 배터리 54%" in r["home"]
    assert r["home"].index("temi-batt") < r["home"].index("오늘 할 일")
    assert r["sent"] == [{"url": "/api/cmd", "body": {"role": "parent", "name": "send_to_charge", "payload": {}}}]
    assert "충전하러 가라고 했어요" in r["toast"]


def test_parent_home_without_new_keys_still_renders(results):
    r = _r(results, "parent_home")
    assert "지우의 오늘" in r["old"] and "temi-batt" not in r["old"]


def test_parent_home_disables_button_when_charging(results):
    html = _r(results, "parent_home")["charging"]
    assert "Temi 배터리 82% · 충전 중" in html and re.search(r'data-act="sendCharge" disabled', html)


def test_parent_rejected_send_to_charge_shows_reason(results):
    r = _r(results, "parent_rejected")
    assert r["sent"][0]["body"]["name"] == "send_to_charge"
    assert "충전하러 보내지 못했어요" in r["toast"] and "통화 중이라" in r["toast"] and "warning" in r["cls"]


def test_parent_mock_mode_defers_charge_during_quest(results):
    r = _r(results, "parent_mock_flow")
    assert "Temi 배터리 54%" in r["before"] and "끝나면 충전하러 가요" not in r["before"]
    assert "부모 앱에서 보내서 하던 일 끝나면 충전하러 가요" in r["after"]
    assert r["fetched"] == 0                                                                    # mock 은 서버에 보내지 않는다


# ---------- sim/battery.js ----------

def test_sim_sends_fake_battery_values(results):
    r = _r(results, "sim_panel_cmds")
    assert r["plainSend"] == [["ws", "battery", {"level": 54, "charging": False}]]
    assert r["chargingSend"] == [["ws", "battery", {"level": 54, "charging": True}]]
    assert r["low"] == [["ws", "battery", {"level": 15, "charging": False}]]                     # AUTO_CHARGE_LEVEL 기본값 (23.5)
    assert r["dock"] == [["ws", "battery", {"level": 54, "charging": True}]]
    assert r["zero"] == [["ws", "battery", {"level": 0, "charging": False}]]


def test_sim_does_not_send_invalid_level(results):
    r = _r(results, "sim_panel_cmds")
    assert r["bad"] == [] and r["badErrs"] == 7                                                  # 'abc'·101·-1·5.5·''·공백·badInput


def test_sim_send_to_charge_goes_through_checked_rest(results):
    assert _r(results, "sim_panel_cmds")["charge"] == [["rest", "send_to_charge", {}]]


def test_sim_panel_shows_server_state(results):
    r = _r(results, "sim_panel_render")
    assert r["charging"]["chip"] == "Temi 배터리 54% · 충전 중" and r["charging"]["cls"] == "chip primary"
    assert "location home_base" in r["charging"]["line"] and "charge_pending -" in r["charging"]["line"]
    assert r["charging"]["btnDisabled"] is False                                                # 시뮬레이터는 충전 중에도 보낼 수 있다
    assert r["low"]["cls"] == "chip warn" and "charge_pending auto" in r["low"]["line"] and "배터리가 얼마 안 남아서" in r["low"]["line"]
    assert r["going"]["chip"] == "Temi 배터리 15% · 충전하러 가는 중" and "moving_to home_base" in r["going"]["line"]
    assert r["unknown"]["chip"] == "Temi 배터리 정보 없음" and "battery null" in r["unknown"]["line"]
    assert r["old"]["chip"] == "battery: (서버 미반영)"


def test_sim_app_renders_and_logs_rejection_reason(results):
    r = _r(results, "sim_app")
    assert r["renderErr"] is None and r["oldErr"] is None
    assert r["chip"] == "Temi 배터리 15% · 얼마 안 남았어요" and r["oldChip"] == "battery: (서버 미반영)"
    assert ["rest", "sim", "send_to_charge", {}] in r["posted"]
    assert ["ws", "battery", {"level": 54, "charging": False}] in r["posted"]
    assert any("send_to_charge" in l and "HTTP 400" in l and "안전 화면이 떠 있어서" in l for l in r["newLogs"])


# ---------- 파일 글자 ----------

def _order(html: str, *srcs: str) -> list:
    return [html.index(f'src="{s}"') for s in srcs]


def test_pages_load_battery_scripts_before_app():
    temi = (WEB / "temi" / "index.html").read_text(encoding="utf-8")
    parent = (WEB / "parent" / "index.html").read_text(encoding="utf-8")
    sim = (WEB / "sim" / "index.html").read_text(encoding="utf-8")
    assert _order(temi, "../shared/battery.js", "app.js") == sorted(_order(temi, "../shared/battery.js", "app.js"))
    assert _order(parent, "/shared/battery.js", "charge.js", "app.js") == sorted(_order(parent, "/shared/battery.js", "charge.js", "app.js"))
    assert _order(sim, "/shared/battery.js", "battery.js", "app.js") == sorted(_order(sim, "/shared/battery.js", "battery.js", "app.js"))
    for el in ('id="batt-status"', 'id="batt-line"', 'id="in-batt-level"', 'id="tg-batt-charging"', 'id="btn-batt-send"',
               'id="btn-batt-low"', 'id="btn-batt-dock"', 'id="btn-send-charge"'):
        assert el in sim, el


def test_temi_clock_has_hidden_battery_slot_before_weather():
    temi = (WEB / "temi" / "index.html").read_text(encoding="utf-8")
    clock = re.search(r'<div id="clock" class="clock">(.*?)</div>', temi).group(1)
    assert '<span class="batt" hidden></span>' in clock
    assert clock.index('class="time"') < clock.index('class="batt"') < clock.index('class="wx"')


def test_temi_css_battery_tag_follows_old_webview_rules():
    css = (WEB / "temi" / "styles.css").read_text(encoding="utf-8")
    blocks = re.findall(r"(?:^|\n)([^{}\n]*\.batt[^{}\n]*)\{([^}]*)\}", css)
    assert blocks, "Temi CSS 에 .batt 규칙이 없음"
    for sel, body in blocks:
        assert "inset" not in body and "grid" not in body and not re.search(r"(?<![-\w])gap\s*:", body), sel
        assert not re.search(r"#[0-9a-fA-F]{8}\b|#[0-9a-fA-F]{4}\b", body), sel                 # 8·4자리 hex (Chrome 62)


def test_android_bridge_version_and_get_battery():
    bridge = (ANDROID_SRC / "TemiBridge.java").read_text(encoding="utf-8")
    assert '"temi-quest-shell/0.7 sdk/0.10.80"' in bridge      # 0.7: 방향 조작 drive/driveStop (SPEC 26.1)
    assert re.search(r"@JavascriptInterface\s+public String getBattery\(\)\s*\{\s*return temi\.getBatteryJson\(\);", bridge)


def _method(src: str, signature: str) -> str:
    start = src.index(signature)
    depth, i = 0, src.index("{", start)
    for j in range(i, len(src)):
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if depth == 0:
            return src[i:j + 1]
    raise AssertionError(signature)


def test_android_controller_registers_and_removes_battery_listener_with_others():
    ctrl = (ANDROID_SRC / "TemiController.java").read_text(encoding="utf-8")
    assert "import com.robotemi.sdk.listeners.OnBatteryStatusChangedListener;" in ctrl
    assert re.search(r"OnMovementStatusChangedListener,\s*OnBatteryStatusChangedListener \{", ctrl)
    start, stop = _method(ctrl, "public void start()"), _method(ctrl, "public void stop()")
    assert "robot.addOnBatteryStatusChangedListener(this);" in start and 'emitBattery(readBatteryData("start"), "start")' in start
    assert "robot.removeOnBatteryStatusChangedListener(this);" in stop
    ready = _method(ctrl, "public void onRobotReady(boolean isReady)")
    assert 'if (isReady) emitBattery(readBatteryData("ready"), "ready");' in ready


def test_android_controller_emits_battery_event_and_dedupes():
    ctrl = (ANDROID_SRC / "TemiController.java").read_text(encoding="utf-8")
    emit = _method(ctrl, "private void emitBattery(BatteryData data, String why)")
    assert "if (data == null) return;" in emit                                                  # null 이면 보내지 않음 (로그는 readBatteryData)
    assert "level == batteryLevelSent && charging == batteryChargingSent) return;" in emit
    assert 'emit(obj("battery").put("level", level).put("charging", charging));' in emit
    assert "getBatteryPercentage()" in emit and "isCharging()" in emit
    read_ = _method(ctrl, "private BatteryData readBatteryData(String why)")
    assert "robot.getBatteryData()" in read_ and "catch (Exception e)" in read_
    assert "public void onBatteryStatusChanged(BatteryData data)" in ctrl
