"""화면 회귀 시험 — 방 공기·공기청정기·라즈베리파이 UPS·손 장치 (SPEC 20.7·21.3·22.2, 화면 쪽).

test_temi_game_card.py 와 같은 방식: 화면 JS 를 node 의 vm 안에서 그대로 돌린다(가짜 DOM·가짜 서버 클라이언트·가짜 fetch).
네트워크·브라우저 없이 돈다. node 가 없으면 건너뛴다. 서버 쪽(room_air 판단·플러그)은 다른 시험이 맡는다 — 여기서는 SPEC 의
상태 이름(room_air·pi_power·/api/health.hand_connected)과 cmd 이름(env_reading·purifier_set·set_plug_mock·ups_reading)만 믿는다.

다루는 것
- web/shared/room_air.js (TemiRoomAir): 등급·값·"n분 전", 공기청정기 글자·안내(플러그 없음·응답 없음·계정 확인·설정 안 됨·대기 0 W),
  UPS "라즈베리파이 배터리 약 70% · 충전 중"·"UPS 정보 없음"(10분). 키가 없거나 값이 이상해도 예외 없음.
- web/parent/room_air.js + app.js: 홈 「방 공기」 카드·배터리 줄, 버튼 → POST /api/cmd purifier_set {on} (role parent), 거절 토스트,
  옛 서버(키 없음)에서도 홈이 그려짐, mock 프리셋.
- web/sim/room_air.js + app.js: 14·15번 패널 cmd(나쁨 2번·좋음·입력값·범위 밖 거절·켜기/끄기·mock 실패·대기 0 W·UPS 가짜 값),
  상태 표시, show_hand 로그 글자("손: 바위", "손: 모두 내림(흔들기)"), 손 장치 칩(/api/health.hand_connected).
- web/temi/app.js: 공기청정기가 켜져 있을 때만 #air-tag, 통화·안전 화면·안전 단어 띠에서는 숨김, 게임 카드와 같이 떠도 됨, mock 프리셋 air.
- 파일 글자: 스크립트 순서, Temi CSS 자리(시계·카메라 창·게임 카드와 겹치지 않음), 옛 웹뷰 검사기 통과.
- 진짜 서버 모양: 견본 일부(설정 안 됨 플러그, 딱 10분 경계의 UPS stale)는 Store 로 만들어 node 에 넘긴다 — 손으로 쓴 견본이
  서버와 달라(error_kind 빠짐·status 없음) 화면 결함을 놓친 일이 있었다(2026-12-01 검토).
"""
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

from app import plug
from app import room_air as air
from app.clock import KST, Clock
from app.llm import MockLLM
from app.main import Store
from app.plug import PlugService

POC = Path(__file__).resolve().parents[2]
WEB = Path(os.environ.get("TEMI_WEB_ROOT") or POC / "web")
NODE = shutil.which("node")

HARNESS = r"""
'use strict';
const vm = require('vm');
const fs = require('fs');
const path = require('path');
const web = process.argv[2];
const SERVER = process.argv[3] ? JSON.parse(fs.readFileSync(process.argv[3], 'utf8')) : {};   // 진짜 서버가 만든 견본
const read = (rel) => fs.readFileSync(path.join(web, rel), 'utf8');
const NOW = Date.parse('2026-12-01T16:20:00+09:00');
const iso = (agoMs) => new Date(NOW - (agoMs || 0) + 9 * 3600 * 1000).toISOString().replace('Z', '+09:00');
const MIN = 60 * 1000;
const tick = () => new Promise((r) => setImmediate(r));

/* ---------- 가짜 DOM: 선택자마다 하나의 요소 ---------- */
function makeEl() {
  const e = {
    hidden: false, textContent: '', innerHTML: '', className: '', value: '', checked: false, disabled: false, title: '',
    style: {}, dataset: {}, children: [], listeners: {}, scrollTop: 0, scrollHeight: 0,
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    addEventListener(ev, fn) { (e.listeners[ev] = e.listeners[ev] || []).push(fn); }, removeEventListener() {},
    appendChild(c) { e.children.push(c); return c; }, removeChild(c) { e.children.splice(e.children.indexOf(c), 1); },
    get firstChild() { return e.children[0]; }, lastChild: { textContent: '' },
    querySelector() { return makeEl(); }, querySelectorAll() { return []; }, contains() { return false; },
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
function makeTimers() {
  const list = [];
  return {
    list,
    setTimeout(fn, ms) { list.push({ fn, ms, every: false }); return list.length; },
    setInterval(fn, ms) { list.push({ fn, ms, every: true }); return list.length; },
    clear() {},
  };
}
function baseCtx(dom, timers, extra) {
  const ctx = Object.assign({
    console: { log() {}, warn() {}, error() {}, info() {} }, document: dom.document, location: { search: '', protocol: 'http:', host: 'x' },
    navigator: {}, URLSearchParams, JSON, Math, Array, Object, String, Number, Boolean, Date, Promise, RegExp, isNaN, isFinite, parseInt, parseFloat,
    setTimeout: timers.setTimeout, clearTimeout: timers.clear, setInterval: timers.setInterval, clearInterval: timers.clear,
    addEventListener() {}, innerWidth: 1280, innerHeight: 800,
    localStorage: { getItem() { return '1'; }, setItem() {}, removeItem() {} },
  }, extra || {});
  ctx.window = ctx;
  vm.createContext(ctx);
  return ctx;
}
function loadPure(files, extra) {
  const ctx = Object.assign({ console: { log() {}, warn() {}, error() {} }, JSON, Math, Date, String, Number, Array, Object, isNaN, isFinite,
    setTimeout() { return 0; }, clearTimeout() {} }, extra || {});
  ctx.window = ctx;
  vm.createContext(ctx);
  files.forEach((f) => vm.runInContext(read(f), ctx, { filename: f }));
  return ctx;
}
const plain = (x) => JSON.parse(JSON.stringify(x));

/* ---------- 상태 견본 ---------- */
function purifier(extra) {
  return Object.assign({ provider: 'tapo', state: 'on', by: 'auto', since: iso(4 * MIN), pending: null, error: null, last_try_at: null }, extra || {});
}
function roomAir(extra, pur) {
  return Object.assign({ status: 'ok', pm25: 41, pm10: 55, temp: 23.4, hum: 41, grade: '나쁨', updated_at: iso(3 * MIN), bad_count: 2, good_since: null,
    purifier: purifier(pur), window_asked_at: null, announce_at: null, pending_line: null }, extra || {});
}
function piPower(extra) {
  return Object.assign({ battery_mv: 8100, input_mv: 5100, current_ma: 600, charging: true, low: false, fail: false, percent: 70, on_battery: false,
    updated_at: iso(MIN) }, extra || {});
}

const S = {};

/* ---------- shared/room_air.js ---------- */
function RA() { return loadPure(['shared/room_air.js']).TemiRoomAir; }
S.air_view = () => {
  const R = RA();
  return {
    ok: plain(R.airView(roomAir(), NOW)),
    stale: plain(R.airView(roomAir({ status: 'stale', updated_at: iso(7 * MIN) }), NOW)),
    off: plain(R.airView(roomAir({ status: 'off', pm25: null, pm10: null, temp: null, hum: null, grade: null, updated_at: null }), NOW)),
    weird: plain(R.airView({ status: 'boom', pm25: 'x', pm10: '55', grade: '아주 나쁨', updated_at: 'yesterday' }, NOW)),
    missing: R.airView(undefined, NOW), nullish: R.airView(null, NOW),
    hours: R.agoText(iso(125 * MIN), NOW), justNow: R.agoText(iso(10 * 1000), NOW), future: R.agoText(iso(-MIN), NOW),
  };
};
S.purifier_view = () => {
  const R = RA();
  const v = (pur) => plain(R.purifierView(purifier(pur)));
  return {
    onAuto: v(), offParent: v({ state: 'off', by: 'parent' }), unknown: v({ state: 'unknown', by: null, since: null }),
    pendingOn: v({ state: 'off', pending: 'on' }), childOn: v({ by: 'child' }), simOff: v({ state: 'off', by: 'sim' }),
    providerOff: v({ provider: 'off', state: 'unknown', by: null }),
    unreachable: v({ error: 'timeout', error_kind: 'unreachable' }),
    auth: v({ error: 'HASH_MISMATCH', error_kind: 'auth' }),
    setup: v({ state: 'unknown', by: null, since: null, error: '설정 안 됨: PLUG_PURIFIER_IP·TAPO_USERNAME·TAPO_PASSWORD 를 .env 에 채우고 서버를 다시 켜 주세요', error_kind: 'config' }),
    setupNoText: v({ state: 'unknown', error: null, error_kind: 'config' }),
    oldSetup: v({ error: '설정 안 됨: (error_kind 없는 옛 서버)' }),
    session: v({ error: 'SESSION_TIMEOUT', error_kind: 'session' }),
    serverConfig: SERVER.config_purifier ? plain(R.purifierView(SERVER.config_purifier)) : null,
    longError: v({ error: 'x'.repeat(300) }),
    noPower: v({ power_w: 0.4, warning: 'no_power' }),
    mock: v({ provider: 'mock', by: null, since: null }),
    missing: R.purifierView(undefined),
    ready: [R.plugReady(purifier()), R.plugReady(purifier({ provider: 'mock' })), R.plugReady(purifier({ error_kind: 'unreachable' })),
      R.plugReady(purifier({ error_kind: 'session' })), R.plugReady(purifier({ error_kind: 'config' })), R.plugReady(purifier({ error_kind: 'auth' })),
      R.plugReady(purifier({ provider: 'off' })), R.plugReady(purifier({ provider: 'kasa' })), R.plugReady(null), R.plugReady(undefined)],
    on: [R.purifierOn({ room_air: roomAir() }), R.purifierOn({ room_air: roomAir({}, { state: 'off' }) }), R.purifierOn({}), R.purifierOn(null),
      R.purifierOn({ room_air: { purifier: null } }), R.purifierOn({ room_air: roomAir({}, { state: 'ON' }) })],
  };
};
S.power_view = () => {
  const R = RA();
  const v = (extra) => plain(R.powerView(piPower(extra), NOW));
  return {
    charging: v(), battery: v({ charging: false, on_battery: true, input_mv: 0, percent: 40 }),
    full: v({ charging: false, on_battery: false, percent: 100 }),
    lowFlag: v({ charging: false, on_battery: true, low: true, percent: 30 }), lowPct: v({ charging: false, on_battery: true, percent: 12 }),
    fail: v({ fail: true }), stale: v({ updated_at: iso(11 * MIN) }), never: v({ updated_at: null }),
    fromMv: v({ percent: undefined, battery_mv: 7900 }), overFull: v({ percent: undefined, battery_mv: 8600 }),
    underEmpty: v({ percent: undefined, battery_mv: 7000 }), noBatteryKey: v({ percent: undefined, on_battery: undefined, battery_mv: undefined, input_mv: 3000, charging: false }),
    missing: R.powerView(undefined, NOW),
    statusStaleAtTen: v({ status: 'stale', updated_at: iso(10 * MIN) }), statusStaleFresh: v({ status: 'stale' }),
    statusOff: v({ status: 'off' }), statusOk: v({ status: 'ok' }), statusOkOld: v({ status: 'ok', updated_at: iso(11 * MIN) }),
    serverStale: SERVER.stale_power ? plain(R.powerView(SERVER.stale_power, Date.parse(SERVER.stale_now_iso))) : null,
  };
};

/* ---------- parent/room_air.js (HTML) ---------- */
function PR() { return loadPure(['shared/room_air.js', 'parent/room_air.js']).ParentRoomAir; }
S.parent_card = () => {
  const P = PR();
  const st = (ra, pp) => ({ now_iso: iso(0), room_air: ra, pi_power: pp });
  return {
    ok: P.card(st(roomAir())), off: P.card(st(roomAir({}, { state: 'off', by: 'parent' }))),
    sensorOff: P.card(st(roomAir({ status: 'off', pm25: null, pm10: null, temp: null, hum: null, grade: null, updated_at: null }))),
    stale: P.card(st(roomAir({ status: 'stale', updated_at: iso(7 * MIN) }))),
    good: P.card(st(roomAir({ grade: '좋음', pm25: 8, pm10: 20 }))), veryBad: P.card(st(roomAir({ grade: '매우 나쁨' }))),
    auth: P.card(st(roomAir({}, { error: 'TPAP_AUTH_ATTEMPTS_LIMIT', error_kind: 'auth' }))),
    unreachable: P.card(st(roomAir({}, { error_kind: 'unreachable', error: 'timeout' }))),
    plugOff: P.card(st(roomAir({}, { provider: 'off', state: 'unknown', by: null, since: null }))),
    pending: P.card(st(roomAir({}, { state: 'off', pending: 'on' }))),
    noPower: P.card(st(roomAir({}, { warning: 'no_power', power_w: 0 }))),
    evil: P.card(st(roomAir({ grade: '<b>나쁨</b>' }, { error: '<img src=x onerror=alert(1)>' }))),
    noPurifier: P.card(st(roomAir({ purifier: undefined }))),
    oldServer: P.card({ now_iso: iso(0) }), noState: P.card(null),
    power: P.powerLine(st(roomAir(), piPower())), powerLow: P.powerLine(st(roomAir(), piPower({ charging: false, on_battery: true, percent: 12, low: true }))),
    powerStale: P.powerLine(st(roomAir(), piPower({ updated_at: iso(15 * MIN) }))), powerOld: P.powerLine({ now_iso: iso(0) }),
    serverConfig: SERVER.config_purifier ? P.card(st(roomAir({}, SERVER.config_purifier))) : null,
    serverStale: SERVER.stale_power ? P.powerLine({ now_iso: SERVER.stale_now_iso, pi_power: SERVER.stale_power }) : null,
  };
};
/* clock 메시지 뒤 늦게 그려도 서버 시각 차이를 clock 받은 때로 잰다 (noteServerTime). 기기 시각은 가짜(fake.ms) */
S.parent_clock = () => {
  const run = (useHook) => {
    const fake = { ms: 5e12 };
    const P = loadPure(['shared/room_air.js', 'parent/room_air.js'], { Date: { now: () => fake.ms, parse: Date.parse } }).ParentRoomAir;
    const st = { now_iso: iso(0), pi_power: piPower({ status: 'ok', updated_at: iso(8.5 * MIN) }) };
    const before = P.powerLine(st);
    fake.ms += MIN; st.now_iso = iso(-MIN);          // ws.js 가 clock 으로 now_iso 를 그 자리에서 바꾼다 (서버 16:21)
    if (useHook) P.noteServerTime(st);
    fake.ms += 50 * 1000;                            // 50초 뒤에야 다른 일로 다시 그림 (서버 16:21:50 → 값은 10분 20초 전)
    return { before, after: P.powerLine(st) };
  };
  return { hook: run(true), noHook: run(false) };
};
S.parent_mock = () => {
  const P = PR();
  const st = Object.assign({ now_iso: undefined }, P.mockState());
  const first = P.card(st);
  P.mockCmd(st, { on: false });
  const afterOff = plain(st.room_air.purifier);
  const presets = {};
  ['plug_auth', 'air_stale', 'ups_low'].forEach((n) => { presets[n] = P.mockPreset(st, n); });
  const authCard = P.card(st);
  P.mockCmd(st, { on: true });   // 계정 오류면 바꾸지 않는다
  const cfg = P.mockState();
  const cfgPreset = P.mockPreset(cfg, 'plug_config');
  const cfgCard = P.card(Object.assign({ now_iso: undefined }, cfg));
  P.mockCmd(cfg, { on: true });                     // 설정 안 됨이면 바꾸지 않는다 (서버 room_air.ready 와 같게)
  return { first, afterOff, presets, unknownPreset: P.mockPreset(st, 'nope'), authCard, stateAfterAuth: st.room_air.purifier.state,
    power: P.powerLine(st), keys: Object.keys(P.mockState()), cfgPreset, cfgCard, cfgState: cfg.room_air.purifier.state };
};

/* ---------- parent/app.js 홈 (가짜 DOM, 서버 모드) ---------- */
function parentApp(fetchReply) {
  const dom = makeDom(), timers = makeTimers();
  const fetched = [];
  const cbs = {};
  const client = { role: 'parent', cmd() {}, onState(h) { cbs.state = h; return client; }, onEvent(h) { cbs.event = h; return client; },
    onStatus(h) { cbs.status = h; return client; }, onRobot() { return client; }, onClock(h) { cbs.clock = h; return client; } };
  const ctx = baseCtx(dom, timers, {
    TemiQuestClient: { connect: () => client },
    fetch: (url, opts) => { fetched.push({ url, body: opts && opts.body ? JSON.parse(opts.body) : null }); return Promise.resolve(fetchReply || { ok: true, status: 200, json: () => Promise.resolve({ ok: true }) }); },
  });
  ['shared/room_air.js', 'parent/room_air.js', 'parent/app.js'].forEach((f) => vm.runInContext(read(f), ctx, { filename: f }));
  return {
    state: (s) => cbs.state(s), clock: (m) => cbs.clock && cbs.clock(m), screen: () => dom.get('#screen').innerHTML, toast: () => dom.get('#toast'), fetched, ctx,
    click: (act, arg) => (dom.docListeners.click || []).forEach((fn) => fn({ target: { closest: () => ({ disabled: false, dataset: { act, arg } }) } })),
  };
}
function parentState(extra) {
  return Object.assign({ day: '2026-12-01', now: '16:20', now_iso: iso(0), child: { name: '지우', age_band: 'lower' }, phase: 'idle', overlay: null,
    score: { today: 10, goal: 60, reward: '게임 20분' }, quests: [], toys: [], parent: { eta: '19:00', delay_min: 0, notifications: [], approvals: [], messages: [] },
    log: [], call: { status: 'none' }, robot: {} }, extra || {});
}
S.parent_home = async () => {
  const app = parentApp();
  app.state(parentState({ room_air: roomAir(), pi_power: piPower() }));
  const home = app.screen();
  app.click('purifier', 'off');
  await tick(); await tick();
  const sent = plain(app.fetched);
  const toast = app.toast().innerHTML;
  app.state(parentState());   // 옛 서버: room_air·pi_power 없음
  const old = app.screen();
  return { home, sent, toast, old };
};
S.parent_clock_hook = () => {
  const app = parentApp();
  const st = parentState({ room_air: roomAir(), pi_power: piPower() });
  app.state(st);
  const seen = [];
  app.ctx.ParentRoomAir.noteServerTime = (s) => { seen.push(s === st); };
  st.now_iso = iso(-MIN);
  app.clock({ type: 'clock', now: '16:21', now_iso: st.now_iso });
  return { seen };
};
S.parent_rejected = async () => {
  const app = parentApp({ ok: false, status: 400, json: () => Promise.resolve({ detail: '공기청정기 플러그가 연결돼 있지 않아요' }) });
  app.state(parentState({ room_air: roomAir() }));
  app.click('purifier', 'on');
  await tick(); await tick(); await tick();
  return { sent: plain(app.fetched), toast: app.toast().innerHTML, cls: app.toast().className };
};

/* ---------- sim/room_air.js (14·15번 패널) ---------- */
function simPanel(opts) {
  const dom = makeDom(), timers = makeTimers();
  const ctx = baseCtx(dom, timers);
  ['shared/room_air.js', 'sim/room_air.js'].forEach((f) => vm.runInContext(read(f), ctx, { filename: f }));
  const sent = [], logs = [];
  const accept = !(opts && opts.reject);
  /* cmdChecked: 거절될 수 있는 cmd (app.js 는 REST 로 보내고 받았는지 true/false). 보낸 것은 sent 에 함께 적는다 */
  ctx.SimRoomAir.bind({ cmd: (n, p) => sent.push([n, plain(p)]), cmdChecked: (n, p) => { sent.push([n, plain(p)]); return Promise.resolve(accept); },
    log: (k, t) => logs.push([k, t]) });
  const val = (sel, v) => { dom.get(sel).value = v; };
  ['#in-pm25', '#in-pm10', '#in-temp', '#in-hum'].forEach((s, i) => val(s, ['41', '55', '23.4', '41'][i]));
  val('#in-ups-mv', '8100'); dom.get('#tg-ups-charging').checked = true;
  return { dom, ctx, sent, logs, val };
}
S.sim_panel_cmds = () => {
  const p = simPanel();
  const take = () => p.sent.splice(0);
  p.dom.get('#btn-air-bad2').fire('click'); const bad = take();
  p.dom.get('#btn-air-good').fire('click'); const good = take();
  p.dom.get('#form-air').fire('submit'); const form = take();
  p.val('#in-temp', ''); p.val('#in-hum', ''); p.dom.get('#form-air').fire('submit'); const formNoOptional = take();
  p.val('#in-pm25', '1001'); p.dom.get('#form-air').fire('submit'); const tooBig = take();
  p.val('#in-pm25', ''); p.dom.get('#form-air').fire('submit'); const missing = take();
  p.val('#in-pm25', '41'); p.val('#in-hum', '120'); p.dom.get('#form-air').fire('submit'); const badHum = take();
  p.dom.get('#btn-pur-on').fire('click'); p.dom.get('#btn-pur-off').fire('click'); const pur = take();
  const sel = p.dom.get('#sel-plug-fail');
  ['unreachable', 'auth', 'none', 'boom'].forEach((v) => { sel.value = v; sel.fire('change', { target: sel }); }); const fails = take();
  const idle = p.dom.get('#tg-plug-idle');
  idle.checked = true; idle.fire('change', { target: idle }); idle.checked = false; idle.fire('change', { target: idle }); const idles = take();
  p.dom.get('#btn-ups-send').fire('click');
  p.dom.get('#tg-ups-charging').checked = false; p.dom.get('#tg-ups-low').checked = true; p.val('#in-ups-mv', '7520');
  p.dom.get('#btn-ups-send').fire('click');
  p.val('#in-ups-mv', 'abc'); p.dom.get('#btn-ups-send').fire('click');
  const ups = take();
  const errCount = () => p.logs.filter((l) => l[0] === 'err').length;
  const errs = errCount();
  /* 빈 칸·공백·type=number 의 badInput(브라우저는 숫자 아닌 글을 value '' 로 준다) → 보내지 않는다 (Number('') 은 0) */
  const mv = p.dom.get('#in-ups-mv');
  ['', '   '].forEach((v) => { p.val('#in-ups-mv', v); p.dom.get('#btn-ups-send').fire('click'); });
  mv.value = ''; mv.validity = { badInput: true }; p.dom.get('#btn-ups-send').fire('click');
  const upsBlank = take(), upsBlankErrs = errCount() - errs;
  mv.validity = { badInput: false }; p.val('#in-ups-mv', '0'); p.dom.get('#btn-ups-send').fire('click');
  const upsZero = take();
  const temp = p.dom.get('#in-temp');
  p.val('#in-temp', ''); temp.validity = { badInput: true }; p.dom.get('#form-air').fire('submit');
  const envBadInput = take();
  return { bad, good, form, formNoOptional, tooBig, missing, badHum, pur, fails, idles, ups, errs, upsBlank, upsBlankErrs, upsZero, envBadInput };
};
S.sim_panel_render = () => {
  const p = simPanel();
  const look = (s) => {
    p.ctx.SimRoomAir.render(s);
    const g = (sel) => ({ text: p.dom.get(sel).textContent, cls: p.dom.get(sel).className });
    return { air: g('#air-status'), airLine: g('#air-line').text, pur: g('#pur-status'), purLine: g('#pur-line').text, ups: g('#ups-status'), upsLine: g('#ups-line').text };
  };
  return {
    full: look({ now_iso: iso(0), room_air: roomAir({ window_asked_at: iso(2 * MIN), pending_line: { text: '방 공기가 조금 답답해.', at: iso(MIN) } }, { pending: 'off', power_w: 31.5 }), pi_power: piPower() }),
    auth: look({ now_iso: iso(0), room_air: roomAir({ status: 'stale' }, { error_kind: 'auth', error: 'HASH_MISMATCH' }), pi_power: piPower({ updated_at: iso(20 * MIN) }) }),
    old: look({ now_iso: iso(0) }), nothing: look(null) || look({}),
    serverStale: SERVER.stale_power ? look({ now_iso: SERVER.stale_now_iso, pi_power: SERVER.stale_power, room_air: roomAir({}, SERVER.config_purifier) }) : null,
  };
};
/* mock 칸(#sel-plug-fail·#tg-plug-idle)을 서버 room_air.purifier.mock 에 맞춘다 (새로 고침·다른 탭 뒤에도) */
S.sim_mock_sync = () => {
  const p = simPanel();
  const sel = p.dom.get('#sel-plug-fail'), idle = p.dom.get('#tg-plug-idle');
  sel.value = 'none'; idle.checked = false;                                       // index.html 기본값
  const ctl = () => ({ sel: sel.value, idle: idle.checked, selDisabled: sel.disabled, idleDisabled: idle.disabled });
  const mockAir = (mock, extra) => ({ now_iso: iso(0), room_air: roomAir({}, Object.assign({ provider: 'mock', mock: mock }, extra || {})) });
  p.ctx.SimRoomAir.render(mockAir({ fail: 'auth', power_w: 0 }, { error_kind: 'auth', error: 'HASH_MISMATCH' }));
  const authIdle = ctl();
  const renderSent = p.sent.splice(0);
  sel.value = 'none'; sel.fire('change', { target: sel });
  const pickNone = p.sent.splice(0);
  p.ctx.document.activeElement = sel; sel.value = 'unreachable';                  // 목록을 고르는 중
  p.ctx.SimRoomAir.render(mockAir({ fail: 'none', power_w: 30 }));
  const whileFocused = ctl();
  p.ctx.document.activeElement = null;
  p.ctx.SimRoomAir.render(mockAir({ fail: 'none', power_w: 30 }));
  const normal = ctl();
  p.ctx.SimRoomAir.render(mockAir({ fail: 'boom', power_w: 'x' }));
  const odd = ctl();
  p.ctx.SimRoomAir.render({ now_iso: iso(0), room_air: roomAir({}, { provider: 'tapo', mock: null }) });
  const tapo = ctl();
  p.ctx.SimRoomAir.render({ now_iso: iso(0) });
  const old = ctl();
  return { authIdle, renderSent, pickNone, whileFocused, normal, odd, tapo, old };
};
/* 서버가 set_plug_mock 을 거절하면 mock 칸을 마지막 서버 값으로 되돌린다 (고른 값이 남아 있으면 안 됨) */
S.sim_mock_rejected = async () => {
  const p = simPanel({ reject: true });
  const sel = p.dom.get('#sel-plug-fail'), idle = p.dom.get('#tg-plug-idle');
  p.ctx.SimRoomAir.render({ now_iso: iso(0), room_air: roomAir({}, { provider: 'mock', mock: { fail: 'unreachable', power_w: 0 } }) });
  p.ctx.document.activeElement = sel;                                             // 고른 뒤에도 목록에 초점이 남는다
  sel.value = 'auth'; sel.fire('change', { target: sel });
  idle.checked = false; idle.fire('change', { target: idle });
  p.dom.get('#btn-pur-on').fire('click');
  await tick(); await tick();
  return { sent: p.sent.splice(0), sel: sel.value, idle: idle.checked };
};

/* ---------- sim/app.js (show_hand 로그 · 손 장치 칩) ---------- */
S.sim_app = async () => {
  const dom = makeDom(), timers = makeTimers();
  const cbs = {};
  let health = { ok: true, lan: null, hand_connected: true };
  const client = { role: 'sim', cmd() {}, onState(h) { cbs.state = h; return client; }, onEvent(h) { cbs.event = h; return client; },
    onStatus(h) { cbs.status = h; return client; }, onRobot(h) { cbs.robot = h; return client; }, onClock(h) { cbs.clock = h; return client; } };
  const reply = (body) => Promise.resolve({ ok: body !== null, status: body === null ? 500 : 200, json: () => Promise.resolve(body) });
  const ctx = baseCtx(dom, timers, {
    TemiQuestClient: { connect: () => client },
    fetch: (url) => (String(url).indexOf('/api/health') === 0 ? reply(health) : reply(null)),
  });
  ['shared/game.js', 'shared/room_air.js', 'sim/room_air.js', 'sim/app.js'].forEach((f) => vm.runInContext(read(f), ctx, { filename: f }));
  await tick(); await tick();
  const chipFirst = dom.get('#chip-hand').textContent;
  const lastLog = () => { const c = dom.get('#log').children; return c.length ? c[c.length - 1].innerHTML : ''; };
  dom.get('#robot-last').textContent = 'goto entrance';
  cbs.robot({ type: 'robot', action: 'show_hand', hand: 'rock', shake: false }); const rock = lastLog();
  cbs.robot({ type: 'robot', action: 'show_hand', hand: null, shake: true }); const shake = lastLog();
  cbs.robot({ type: 'robot', action: 'show_hand', hand: 'scissors' }); const scissors = lastLog();
  cbs.robot({ type: 'robot', action: 'show_hand', hand: 'stone' }); const bad = lastLog();
  const robotLast = dom.get('#robot-last').textContent;
  const poll = timers.list.find((t) => t.every && t.ms === 5000);
  health = { ok: true, hand_connected: false }; poll.fn(); await tick(); await tick(); const chipOff = dom.get('#chip-hand');
  const off = { text: chipOff.textContent, cls: chipOff.className };
  health = { ok: true }; poll.fn(); await tick(); await tick(); const old = dom.get('#chip-hand').textContent;
  health = null; poll.fn(); await tick(); await tick(); const down = dom.get('#chip-hand').textContent;
  let renderErr = null;
  try {
    cbs.state({ phase: 'idle', overlay: null, now_iso: iso(0), room_air: roomAir(), pi_power: piPower() });
    cbs.state({ phase: 'idle', overlay: null });
  } catch (e) { renderErr = String(e && e.stack || e); }
  return { chipFirst, rock, shake, scissors, bad, robotLast, off, old, down, renderErr, airChip: dom.get('#air-status').textContent,
    hasPoll: !!poll };
};

/* sim/app.js: 방 공기 패널의 purifier_set·set_plug_mock 은 REST 로 보내 거절 사유(detail)를 로그에 남긴다 · clock 때 패널 다시 그리기 */
S.sim_app_checked = async () => {
  const dom = makeDom(), timers = makeTimers();
  const cbs = {}, posted = [];
  const client = { role: 'sim', cmd(n, p) { posted.push(['ws', n, p]); return client; }, onState(h) { cbs.state = h; return client; },
    onEvent() { return client; }, onStatus() { return client; }, onRobot() { return client; }, onClock(h) { cbs.clock = h; return client; } };
  const json = (status, body) => Promise.resolve({ ok: status === 200, status, json: () => Promise.resolve(body) });
  const ctx = baseCtx(dom, timers, {
    TemiQuestClient: { connect: () => client },
    fetch: (url, opts) => {
      const u = String(url);
      if (u.indexOf('/api/health') === 0) return json(200, { ok: true, hand_connected: false });
      if (u === '/api/cmd') {
        const b = JSON.parse(opts.body);
        posted.push(['rest', b.role, b.name, b.payload]);
        return b.name === 'purifier_set' ? json(400, { detail: '공기청정기 플러그가 연결돼 있지 않아요 (PLUG_PROVIDER=off)' })
          : b.name === 'child_detected' ? json(400, [{ msg: 'not a string detail' }]) : json(200, { ok: true });
      }
      return json(500, null);
    },
  });
  ['shared/game.js', 'shared/room_air.js', 'sim/room_air.js', 'sim/app.js'].forEach((f) => vm.runInContext(read(f), ctx, { filename: f }));
  await tick(); await tick();
  const logs = () => dom.get('#log').children.map((c) => c.innerHTML);
  const mark = logs().length;
  dom.get('#btn-pur-on').fire('click');
  await tick(); await tick(); await tick();
  const purLogs = logs().slice(mark);
  const mark2 = logs().length;
  dom.get('#btn-child-detected').fire('click');
  await tick(); await tick(); await tick();
  const asLogs = logs().slice(mark2);
  const st = { phase: 'idle', overlay: null, now_iso: iso(0), pi_power: piPower({ status: 'ok', updated_at: iso(9.5 * MIN) }) };
  cbs.state(st);
  const upsBefore = dom.get('#ups-status').textContent;
  st.now_iso = iso(-MIN);                                                          // ws.js 가 clock 으로 바꾼 자리
  if (cbs.clock) cbs.clock({ type: 'clock', now: '16:21', now_iso: st.now_iso });
  const upsAfterClock = dom.get('#ups-status').textContent;
  return { posted: plain(posted), purLogs, asLogs, upsBefore, upsAfterClock };
};

/* ---------- temi/app.js (가짜 DOM, test_temi_game_card.py 의 makeEnv 를 줄인 것) ---------- */
function temiEnv(opts) {
  opts = opts || {};
  const dom = makeDom(), timers = makeTimers();
  ['listen-note', 'word-band', 'safety-hint', 'game-card', 'air-tag'].forEach((id) => { dom.get('#' + id).hidden = true; });
  const cbs = {};
  const client = { cmd() {}, onStatus(f) { cbs.status = f; }, onClock(f) { cbs.clock = f; }, onEvent(f) { cbs.event = f; },
    onRobot(f) { cbs.robot = f; }, onState(f) { cbs.state = f; } };
  const ctx = baseCtx(dom, timers, { TemiScreens: {}, TemiQuestClient: { connect: () => client }, requestAnimationFrame() { return 0; } });
  const files = ['temi/screens/common.js', 'shared/game.js', 'temi/game_card.js'].concat(opts.noRoomAir ? [] : ['shared/room_air.js']);
  files.forEach((f) => vm.runInContext(read(f), ctx, { filename: f }));
  const scr = (theme, extra) => ({ render: () => Object.assign({ html: '<div></div>', theme }, extra || {}) });
  ctx.TemiScreens.idle = scr('dark', { clock: true, weather: true });
  ctx.TemiScreens.quest_select = scr('warm', { clock: true, weather: true });
  ctx.TemiScreens.call = scr('call', { clock: false, noChrome: true });
  ctx.TemiScreens.danger_door = scr('danger', { clock: false, noChrome: true });
  ctx.TemiScreens.emergency = scr('danger', { clock: false, noChrome: true });
  ctx.TemiScreens.remote = scr('warm', { clock: false, noChrome: true });
  ctx.TemiScreens.refusal = scr('warm', { clock: true });
  vm.runInContext(read('temi/app.js'), ctx, { filename: 'app.js' });
  cbs.status('connected');
  return { state: (s) => cbs.state(s), tag: () => !dom.get('#air-tag').hidden, card: () => !dom.get('#game-card').hidden, stage: () => dom.get('#stage').className };
}
function temiState(extra) {
  return Object.assign({ phase: 'idle', overlay: null, score: {}, call: {}, child: { name: '지우' }, now_iso: new Date().toISOString(),
    safety: { safety_word_hits: [], emergency: { active: false }, word_prompt_until: null, person_sensor: 'unknown' },
    parent: { settings: { safety_word: '살려주세요' } }, robot: { location: 'living', moving_to: null }, dialog: { listening: false } }, extra || {});
}
S.temi_tag = () => {
  const env = temiEnv();
  const out = {};
  const look = (k, s) => { env.state(s); out[k] = { tag: env.tag(), card: env.card(), stage: env.stage() }; };
  look('on', temiState({ room_air: roomAir() }));
  look('off', temiState({ room_air: roomAir({}, { state: 'off' }) }));
  look('unknown', temiState({ room_air: roomAir({}, { state: 'unknown' }) }));
  look('pending', temiState({ room_air: roomAir({}, { state: 'off', pending: 'on' }) }));
  look('missing', temiState());
  look('noPurifier', temiState({ room_air: { status: 'off' } }));
  look('qsel', temiState({ phase: 'quest_select', room_air: roomAir() }));
  look('call', temiState({ phase: 'quest_select', overlay: 'call', room_air: roomAir() }));
  look('danger', temiState({ overlay: 'danger_door', room_air: roomAir() }));
  look('emergencyFlag', temiState({ phase: 'quest_select', room_air: roomAir(), safety: { safety_word_hits: [], emergency: { active: true }, word_prompt_until: null } }));
  look('remote', temiState({ overlay: 'remote', room_air: roomAir() }));
  look('refusal', temiState({ phase: 'quest_select', overlay: 'refusal', room_air: roomAir() }));
  const w = temiState({ phase: 'quest_select', room_air: roomAir() });
  w.safety.word_prompt_until = new Date(Date.now() + 15000).toISOString(); w.safety.safety_word_hits = ['16:20:01'];
  look('word', w);
  look('game', temiState({ phase: 'quest_select', room_air: roomAir(),
    game: { kind: 'rps', stage: 'ready', round: 1, score: { child: 0, temi: 0 }, last: null, attacker: null, idle_since: iso(0) } }));
  look('banner', temiState({ room_air: roomAir(), robot: { location: 'living', moving_to: null, remote_connected: true } }));
  look('backOff', temiState({ room_air: roomAir({}, { state: 'off' }) }));
  return out;
};
S.temi_without_module = () => {
  const env = temiEnv({ noRoomAir: true });
  env.state(temiState({ room_air: roomAir() }));
  return { tag: env.tag() };
};
S.temi_mock_air = () => {
  const ctx = loadPure(['temi/mock.js']);
  const c = ctx.TemiMock.create();
  c.loadPreset('air');
  const s = c.state;
  return { keys: ctx.TemiMock.presetKeys, phase: s.phase, game: !!s.game, purifier: s.room_air && s.room_air.purifier.state,
    baseHasAir: Object.prototype.hasOwnProperty.call(ctx.TemiMock.BASE, 'room_air') };
};

(async () => {
  const out = {};
  for (const name of Object.keys(S)) {
    try { out[name] = await S[name](); } catch (e) { out[name] = { error: String(e && e.stack || e) }; }
  }
  process.stdout.write(JSON.stringify(out));
})();
"""


UPS_CHARGING = {"battery_mv": 8100, "input_mv": 5100, "current_ma": 600, "charging": True, "low": False, "fail": False}


def server_shapes() -> dict:
    """진짜 서버(Store)가 만든 견본: 설정 안 된 tapo 플러그(SPEC 20.6)와 딱 10분 경계에서 stale 이 된 pi_power(SPEC 22.2).
    서버 시각은 초 단위로 잘리므로(clock.iso) 10:00:00.5 에 읽고 10:10:00.1 에 tick 하면 now_iso − updated_at 이 정확히 600초다."""
    clock = Clock()
    clock.set_fixed(datetime(2026, 12, 1, 10, 0, 0, 500000, tzinfo=KST))
    store = Store(llm=MockLLM(), clock=clock, scenario="normal", plug=PlugService(provider="tapo", ip="", username="", password=""))

    async def run() -> None:
        await store.dispatch("sim", "ups_reading", dict(UPS_CHARGING))
        clock.set_fixed(datetime(2026, 12, 1, 10, 10, 0, 100000, tzinfo=KST))
        await store.dispatch("system", "tick", {})

    asyncio.run(run())
    st = store.state
    return {"config_purifier": st["room_air"]["purifier"], "stale_power": st["pi_power"], "stale_now_iso": st["now_iso"]}


@pytest.fixture(scope="module")
def shapes() -> dict:
    return server_shapes()


@pytest.fixture(scope="module")
def results(tmp_path_factory, shapes):
    if not NODE:
        pytest.skip("node 가 없어 방 공기 화면 시험을 건너뜀")
    d = tmp_path_factory.mktemp("room_air_harness")
    h = d / "harness.js"
    h.write_text(HARNESS, encoding="utf-8")
    sv = d / "server_shapes.json"
    sv.write_text(json.dumps(shapes, ensure_ascii=False), encoding="utf-8")
    p = subprocess.run([NODE, str(h), str(WEB), str(sv)], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def _r(results, name):
    r = results[name]
    assert not (isinstance(r, dict) and set(r) == {"error"}), f"{name}: {r['error']}"
    return r


# ---------- shared/room_air.js ----------

def test_air_view_reads_values_grade_and_age(results):
    r = _r(results, "air_view")
    ok = r["ok"]
    assert ok["status"] == "ok" and ok["grade"] == "나쁨" and ok["gradeKey"] == "bad"
    assert (ok["pm25"], ok["pm10"], ok["temp"], ok["hum"]) == (41, 55, 23.4, 41)
    assert ok["ago"] == "3분 전" and ok["note"] == ""
    assert (r["hours"], r["justNow"], r["future"]) == ("2시간 전", "방금", "방금")


def test_air_view_uses_spec_wording_for_stale_and_no_value(results):
    r = _r(results, "air_view")
    assert r["stale"]["status"] == "stale" and r["stale"]["note"] == "공기 센서 연결 안 됨"     # SPEC 20.3
    assert r["off"]["status"] == "off" and r["off"]["note"] == "아직 공기 센서 값이 없어요"
    assert r["off"]["grade"] is None and r["off"]["pm25"] is None and r["off"]["ago"] == ""


def test_air_view_tolerates_missing_or_odd_values(results):
    r = _r(results, "air_view")
    assert r["missing"] is None and r["nullish"] is None                                       # 옛 서버
    w = r["weird"]
    assert w["status"] == "off" and w["grade"] is None and w["gradeKey"] is None
    assert w["pm25"] is None and w["pm10"] == 55 and w["ago"] == ""


def test_purifier_view_labels_state_who_and_since(results):
    r = _r(results, "purifier_view")
    assert r["onAuto"]["label"] == "켜짐" and r["onAuto"]["on"] is True
    assert r["onAuto"]["by"] == "자동으로 켰어요" and r["onAuto"]["since"] == "16:16부터"
    assert r["onAuto"]["wantOn"] is False and r["onAuto"]["canToggle"] is True and r["onAuto"]["notes"] == []
    assert r["offParent"]["label"] == "꺼짐" and r["offParent"]["by"] == "부모 앱에서 껐어요" and r["offParent"]["wantOn"] is True
    assert r["childOn"]["by"] == "아이가 말로 켰어요" and r["simOff"]["by"] == "시뮬레이터에서 껐어요"
    assert r["unknown"]["label"] == "모름" and r["unknown"]["by"] == "" and r["unknown"]["since"] == ""
    assert r["mock"]["providerText"] == "가짜 플러그(시험)"
    assert r["missing"] is None


def test_purifier_view_pending_shows_progress_and_blocks_toggle(results):
    r = _r(results, "purifier_view")
    assert r["pendingOn"]["label"] == "켜는 중…" and r["pendingOn"]["canToggle"] is False


def test_purifier_notes_follow_spec_wording(results):
    r = _r(results, "purifier_view")
    assert r["providerOff"]["notes"] == [{"level": "gray", "text": "공기청정기 플러그가 연결돼 있지 않아요"}]
    assert r["providerOff"]["canToggle"] is False
    assert r["unreachable"]["notes"] == [{"level": "warning", "text": "공기청정기 플러그 응답 없음"}]
    assert r["unreachable"]["canToggle"] is True                                               # 2분 뒤 재시도는 서버가 정한다
    auth = r["auth"]
    assert auth["canToggle"] is False and auth["notes"][0]["level"] == "danger"
    assert auth["notes"][0]["text"].startswith("Tapo 계정 확인 필요") and "서드파티 호환성" in auth["notes"][0]["text"]
    assert r["setup"]["notes"] == [{"level": "warning", "text": plug.CONFIG_ERROR}]
    assert r["setup"]["canToggle"] is False                                                    # 서버가 400 으로 거절한다 (20.6)
    assert len(r["longError"]["notes"][0]["text"]) == 121 and r["longError"]["notes"][0]["text"].endswith("…")
    assert r["noPower"]["powerW"] == 0.4 and "전원 버튼" in r["noPower"]["notes"][0]["text"]


def test_purifier_config_error_without_text_uses_server_wording(results):
    r = _r(results, "purifier_view")
    assert r["setupNoText"]["notes"] == [{"level": "warning", "text": plug.CONFIG_ERROR}] and r["setupNoText"]["canToggle"] is False
    assert r["oldSetup"]["notes"][0]["text"].startswith("설정 안 됨:") and r["oldSetup"]["canToggle"] is True   # error_kind 없는 옛 서버


def test_purifier_session_error_says_no_response_but_allows_retry(results):
    r = _r(results, "purifier_view")
    assert r["session"]["notes"] == [{"level": "warning", "text": "공기청정기 플러그 응답 없음"}] and r["session"]["canToggle"] is True


def test_plug_ready_matches_server_rule(results):
    r = _r(results, "purifier_view")
    # tapo·mock·unreachable·session → 보냄 / config·auth·off·모르는 provider·없음 → 안 보냄 (server room_air.ready)
    assert r["ready"] == [True, True, True, True, False, False, False, False, False, False]


def test_purifier_view_of_real_unconfigured_tapo_shows_setup_and_blocks_toggle(results, shapes):
    # Arrange: 진짜 서버가 PLUG_PROVIDER=tapo, 값 없음으로 만든 상태
    assert shapes["config_purifier"]["error_kind"] == "config" and air.ready(shapes["config_purifier"]) is False
    # Act
    v = _r(results, "purifier_view")["serverConfig"]
    # Assert
    assert v["canToggle"] is False
    assert v["notes"] == [{"level": "warning", "text": plug.CONFIG_ERROR}]
    assert all("응답 없음" not in n["text"] for n in v["notes"])


def test_js_constants_mirror_server_plug_rules():
    js = (WEB / "shared" / "room_air.js").read_text(encoding="utf-8")
    config_text = re.search(r"const CONFIG_TEXT = '([^']*)';", js).group(1)
    kinds = re.findall(r"'(\w+)'", re.search(r"const NOT_READY_KINDS = \[([^\]]*)\];", js).group(1))
    assert config_text == plug.CONFIG_ERROR
    assert set(kinds) == set(air.NOT_READY_KINDS)


def test_purifier_on_only_for_state_on(results):
    r = _r(results, "purifier_view")
    assert r["on"] == [True, False, False, False, False, False]


def test_power_view_formats_battery_line(results):
    r = _r(results, "power_view")
    assert r["charging"] == {"known": True, "percent": 70, "level": "ok", "text": "라즈베리파이 배터리 약 70% · 충전 중"}
    assert r["battery"]["text"] == "라즈베리파이 배터리 약 40% · 배터리로 동작"
    assert r["full"]["text"] == "라즈베리파이 배터리 약 100% · 전원 연결됨"
    assert r["lowFlag"]["level"] == "warning" and r["lowFlag"]["text"].endswith("배터리 낮음")
    assert r["lowPct"]["level"] == "warning" and "약 12%" in r["lowPct"]["text"]
    assert r["fail"]["level"] == "danger" and r["fail"]["text"].endswith("배터리 이상")


def test_power_view_says_no_ups_info_after_ten_minutes_or_without_time(results):
    r = _r(results, "power_view")
    for k in ("stale", "never"):
        assert r[k] == {"known": False, "percent": None, "level": "gray", "text": "UPS 정보 없음"}, k
    assert r["missing"] is None                                                                # 옛 서버


def test_power_view_follows_server_status_before_time(results):
    r = _r(results, "power_view")
    unknown = {"known": False, "percent": None, "level": "gray", "text": "UPS 정보 없음"}
    assert r["statusStaleAtTen"] == unknown                                                    # 딱 600초 — 시각만 보면 놓친다
    assert r["statusStaleFresh"] == unknown and r["statusOff"] == unknown
    assert r["statusOk"]["known"] is True and r["statusOk"]["text"] == "라즈베리파이 배터리 약 70% · 충전 중"
    assert r["statusOkOld"] == unknown                                                         # ok 여도 10분 넘으면 (시각 대비책)


def test_real_server_stale_at_exact_ten_minutes_shows_no_ups_info_everywhere(results, shapes):
    # Arrange: 서버가 stale 로 바꾼 바로 그 상태 (now_iso − updated_at = 정확히 600초)
    pp = shapes["stale_power"]
    gap = datetime.fromisoformat(shapes["stale_now_iso"]) - datetime.fromisoformat(pp["updated_at"])
    assert pp["status"] == "stale" and gap.total_seconds() == 600
    # Act
    view = _r(results, "power_view")["serverStale"]
    line = _r(results, "parent_card")["serverStale"]
    chip = _r(results, "sim_panel_render")["serverStale"]["ups"]
    # Assert
    assert view == {"known": False, "percent": None, "level": "gray", "text": "UPS 정보 없음"}
    assert 'class="dev-line gray"' in line and "UPS 정보 없음" in line and "70%" not in line
    assert chip == {"text": "UPS 정보 없음", "cls": "chip"}


def test_power_view_estimates_percent_from_voltage_when_missing(results):
    r = _r(results, "power_view")
    assert r["fromMv"]["percent"] == 50                                                        # 7400→0, 8400→100 직선 (22.2)
    assert r["overFull"]["percent"] == 100 and r["underEmpty"]["percent"] == 0
    assert r["noBatteryKey"]["text"] == "라즈베리파이 배터리 · 배터리로 동작"                  # 입력 < 4500 mV


# ---------- parent/room_air.js ----------

def test_parent_card_shows_grade_values_time_and_toggle(results):
    html = _r(results, "parent_card")["ok"]
    assert 'class="card air-card"' in html and "방 공기" in html
    assert 'class="air-grade g-bad">나쁨<' in html and "3분 전" in html
    for v in ("<b>41</b><span>초미세먼지</span>", "<b>55</b><span>미세먼지</span>", "<b>23.4°</b><span>온도</span>", "<b>41%</b><span>습도</span>"):
        assert v in html, v
    assert "켜짐" in html and "자동으로 켰어요 · 16:16부터" in html
    assert 'data-act="purifier" data-arg="off"' in html and ">끄기<" in html and " disabled" not in html


def test_parent_card_grade_colors_and_off_button(results):
    r = _r(results, "parent_card")
    assert "g-good" in r["good"] and "g-verybad" in r["veryBad"]
    assert 'data-arg="on"' in r["off"] and ">켜기<" in r["off"] and "부모 앱에서 껐어요" in r["off"]


def test_parent_card_sensor_off_and_stale(results):
    r = _r(results, "parent_card")
    assert "air-vals" not in r["sensorOff"] and "아직 공기 센서 값이 없어요" in r["sensorOff"]
    assert 'class="air-vals stale"' in r["stale"] and 'class="air-note warning">공기 센서 연결 안 됨<' in r["stale"]


def test_parent_card_plug_problems_and_disabled_button(results):
    r = _r(results, "parent_card")
    assert "Tapo 계정 확인 필요" in r["auth"] and 'class="air-note danger"' in r["auth"] and " disabled" in r["auth"]
    assert "공기청정기 플러그 응답 없음" in r["unreachable"] and " disabled" not in r["unreachable"]
    assert "공기청정기 플러그가 연결돼 있지 않아요" in r["plugOff"] and " disabled" in r["plugOff"]
    assert "켜는 중…" in r["pending"] and " disabled" in r["pending"]
    assert "전원 버튼" in r["noPower"]


def test_parent_card_unconfigured_tapo_disables_button_and_shows_setup(results):
    html = _r(results, "parent_card")["serverConfig"]
    assert 'data-act="purifier" data-arg="on"' in html and " disabled" in html
    assert f'class="air-note warning">{plug.CONFIG_ERROR}<' in html
    assert "응답 없음" not in html


def test_parent_note_server_time_measures_skew_when_clock_arrives(results):
    r = _r(results, "parent_clock")
    assert "약 70%" in r["hook"]["before"] and "약 70%" in r["noHook"]["before"]
    assert "UPS 정보 없음" in r["hook"]["after"]                                               # clock 받은 때로 잼 → 10분 20초
    assert "약 70%" in r["noHook"]["after"]                                                    # (이전 동작) 50초 늦은 차이 → 9분 30초


def test_parent_app_resyncs_server_time_on_clock_message(results):
    assert _r(results, "parent_clock_hook")["seen"] == [True]


def test_parent_card_escapes_server_text(results):
    html = _r(results, "parent_card")["evil"]
    assert "<img" not in html and "&lt;img" in html
    assert "<b>나쁨</b>" not in html                                                           # 모르는 등급은 그리지 않는다


def test_parent_card_and_power_line_are_empty_for_old_server(results):
    r = _r(results, "parent_card")
    assert r["oldServer"] == "" and r["noState"] == "" and r["powerOld"] == ""
    assert "air-pur" not in r["noPurifier"] and "방 공기" in r["noPurifier"]


def test_parent_power_line_texts(results):
    r = _r(results, "parent_card")
    assert 'class="dev-line ok"' in r["power"] and "라즈베리파이 배터리 약 70% · 충전 중" in r["power"]
    assert 'class="dev-line warning"' in r["powerLow"] and "배터리로 동작 · 배터리 낮음" in r["powerLow"]
    assert "UPS 정보 없음" in r["powerStale"] and 'class="dev-line gray"' in r["powerStale"]


def test_parent_mock_state_presets_and_cmd(results):
    r = _r(results, "parent_mock")
    assert set(r["keys"]) == {"room_air", "pi_power"}
    assert "방 공기" in r["first"] and "가짜 플러그(시험)" not in r["first"]                    # by·since 가 있으면 그것을 보인다
    assert r["afterOff"]["state"] == "off" and r["afterOff"]["by"] == "parent"
    assert r["presets"] == {"plug_auth": True, "air_stale": True, "ups_low": True} and r["unknownPreset"] is False
    assert "Tapo 계정 확인 필요" in r["authCard"] and "공기 센서 연결 안 됨" in r["authCard"]
    assert r["stateAfterAuth"] == "off"                                                       # 계정 오류면 mock 도 바꾸지 않는다
    assert "배터리 낮음" in r["power"]


def test_parent_mock_config_preset_blocks_toggle(results):
    r = _r(results, "parent_mock")
    assert r["cfgPreset"] is True
    assert plug.CONFIG_ERROR in r["cfgCard"] and " disabled" in r["cfgCard"]
    assert r["cfgState"] == "unknown"                                                         # 설정 안 됨이면 mock 도 바꾸지 않는다


# ---------- parent/app.js 홈 ----------

def test_parent_home_shows_card_and_sends_purifier_set_as_parent(results):
    r = _r(results, "parent_home")
    assert "air-card" in r["home"] and "dev-line" in r["home"] and "라즈베리파이 배터리 약 70%" in r["home"]
    assert r["home"].index("air-card") < r["home"].index("오늘 할 일")
    assert r["sent"] == [{"url": "/api/cmd", "body": {"role": "parent", "name": "purifier_set", "payload": {"on": False}}}]
    assert "공기청정기를 꺼 달라고 했어요" in r["toast"]


def test_parent_home_without_new_keys_still_renders(results):
    r = _r(results, "parent_home")
    assert "지우의 오늘" in r["old"] and "air-card" not in r["old"] and "dev-line" not in r["old"]


def test_parent_rejected_purifier_set_shows_reason(results):
    r = _r(results, "parent_rejected")
    assert r["sent"][0]["body"]["payload"] == {"on": True}
    assert "공기청정기를 바꾸지 못했어요" in r["toast"] and "연결돼 있지 않아요" in r["toast"] and "warning" in r["cls"]


# ---------- sim/room_air.js ----------

def test_sim_bad_twice_sends_two_bad_readings(results):
    r = _r(results, "sim_panel_cmds")
    assert r["bad"] == [["env_reading", {"device_id": "sim", "pm25": 60, "pm10": 90}]] * 2


def test_sim_good_and_form_send_env_reading(results):
    r = _r(results, "sim_panel_cmds")
    assert r["good"] == [["env_reading", {"device_id": "sim", "pm25": 8, "pm10": 20}]]
    assert r["form"] == [["env_reading", {"device_id": "sim", "pm25": 41, "pm10": 55, "temp": 23.4, "hum": 41}]]
    assert r["formNoOptional"] == [["env_reading", {"device_id": "sim", "pm25": 41, "pm10": 55}]]   # 온습도는 있으면 (20.2)


def test_sim_form_does_not_send_out_of_range_or_missing_values(results):
    r = _r(results, "sim_panel_cmds")
    assert r["tooBig"] == [] and r["missing"] == [] and r["badHum"] == []
    assert r["errs"] == 4                                                                      # 위 셋 + UPS 'abc'


def test_sim_ups_blank_or_non_numeric_mv_is_not_sent(results):
    r = _r(results, "sim_panel_cmds")
    assert r["upsBlank"] == [] and r["upsBlankErrs"] == 3                                     # '', 공백, badInput — 0 mV 로 보내지 않는다
    assert r["upsZero"] == [["ups_reading", {"battery_mv": 0, "input_mv": 0, "current_ma": -900, "charging": False, "low": True, "fail": False}]]


def test_sim_env_bad_input_in_optional_field_is_not_sent(results):
    assert _r(results, "sim_panel_cmds")["envBadInput"] == []                                 # 비워 둔 것과 잘못 적은 것을 가른다


def test_sim_purifier_and_plug_mock_controls(results):
    r = _r(results, "sim_panel_cmds")
    assert r["pur"] == [["purifier_set", {"on": True}], ["purifier_set", {"on": False}]]
    assert r["fails"] == [["set_plug_mock", {"fail": "unreachable"}], ["set_plug_mock", {"fail": "auth"}], ["set_plug_mock", {"fail": "none"}]]
    assert r["idles"] == [["set_plug_mock", {"power_w": 0}], ["set_plug_mock", {"power_w": 30}]]


def test_sim_ups_fake_values(results):
    r = _r(results, "sim_panel_cmds")
    assert r["ups"] == [
        ["ups_reading", {"battery_mv": 8100, "input_mv": 5100, "current_ma": 600, "charging": True, "low": False, "fail": False}],
        ["ups_reading", {"battery_mv": 7520, "input_mv": 0, "current_ma": -900, "charging": False, "low": True, "fail": False}],
    ]


def test_sim_panel_shows_server_state(results):
    r = _r(results, "sim_panel_render")
    f = r["full"]
    assert f["air"] == {"text": "room_air: ok", "cls": "chip primary"}
    for part in ("등급 나쁨", "PM2.5 41", "PM10 55", "23.4°", "습도 41%", "갱신 3분 전", "bad_count 2", "창문 질문 16:18", '미룬 말 "방 공기가 조금 답답해."'):
        assert part in f["airLine"], part
    assert f["pur"]["text"] == "끄는 중… · Tapo 플러그" and f["pur"]["cls"] == "chip warn"
    assert "provider tapo" in f["purLine"] and "by auto" in f["purLine"] and "31.5 W" in f["purLine"] and "pending off" in f["purLine"]
    assert f["ups"] == {"text": "라즈베리파이 배터리 약 70% · 충전 중", "cls": "chip primary"}
    assert "battery_mv 8100" in f["upsLine"] and "on_battery false" in f["upsLine"]


def test_sim_panel_shows_auth_stale_and_old_server(results):
    r = _r(results, "sim_panel_render")
    assert r["auth"]["air"]["cls"] == "chip warn" and "공기 센서 연결 안 됨" in r["auth"]["airLine"]
    assert r["auth"]["pur"]["cls"] == "chip danger" and "Tapo 계정 확인 필요" in r["auth"]["purLine"]
    assert r["auth"]["ups"]["text"] == "UPS 정보 없음"
    old = r["old"]
    assert old["air"]["text"] == "room_air: (서버 미반영)" and old["pur"]["text"] == "(서버 미반영)" and old["ups"]["text"] == "(서버 미반영)"


def test_sim_mock_controls_follow_server_mock(results):
    r = _r(results, "sim_mock_sync")
    assert r["authIdle"] == {"sel": "auth", "idle": True, "selDisabled": False, "idleDisabled": False}
    assert r["renderSent"] == []                                                              # 맞추기만 하고 보내지 않는다
    assert r["pickNone"] == [["set_plug_mock", {"fail": "none"}]]                              # 이제 '정상' 고르면 change 가 난다
    assert r["whileFocused"]["sel"] == "unreachable" and r["whileFocused"]["idle"] is False    # 고르는 중엔 목록을 덮지 않음
    assert r["normal"]["sel"] == "none" and r["normal"]["idle"] is False
    assert r["odd"]["sel"] == "none" and r["odd"]["idle"] is False


def test_sim_mock_controls_locked_unless_mock_provider(results):
    r = _r(results, "sim_mock_sync")
    for k in ("tapo", "old"):
        assert r[k]["selDisabled"] is True and r[k]["idleDisabled"] is True, k


def test_sim_mock_controls_revert_when_server_rejects(results):
    r = _r(results, "sim_mock_rejected")
    assert r["sent"] == [["set_plug_mock", {"fail": "auth"}], ["set_plug_mock", {"power_w": 30}], ["purifier_set", {"on": True}]]
    assert r["sel"] == "unreachable" and r["idle"] is True                                    # 마지막 서버 값으로 (초점이 있어도)


# ---------- sim/app.js ----------

def test_sim_logs_show_hand_readably(results):
    r = _r(results, "sim_app")
    assert "손: 바위" in r["rock"] and "&quot;action&quot;:&quot;show_hand&quot;" in r["rock"]      # 원래 메시지도 (이스케이프되어) 함께
    assert "손: 모두 내림(흔들기)" in r["shake"]
    assert "손: 가위" in r["scissors"] and "흔들기" not in r["scissors"]
    assert "손: 모르는 손(stone)" in r["bad"]
    assert r["robotLast"] == "goto entrance"                                                   # 이동 보고 칸은 그대로


def test_sim_hand_chip_follows_health(results):
    r = _r(results, "sim_app")
    assert r["hasPoll"] is True
    assert r["chipFirst"] == "손 장치 연결됨"
    assert r["off"] == {"text": "손 장치 안 됨", "cls": "chip warn"}
    assert r["old"] == "손 장치: (서버 미반영)" and r["down"] == "손 장치: 확인 못 함"


def test_sim_checked_cmds_go_over_rest_and_log_server_reason(results):
    r = _r(results, "sim_app_checked")
    assert ["rest", "sim", "purifier_set", {"on": True}] in r["posted"]
    assert not any(x[0] == "ws" and x[1] == "purifier_set" for x in r["posted"])
    assert any("purifier_set" in ln and "k-cmd" in ln for ln in r["purLogs"])
    assert any("k-err" in ln and "HTTP 400: 공기청정기 플러그가 연결돼 있지 않아요" in ln for ln in r["purLogs"])
    assert any("k-err" in ln and "child_detected → HTTP 400" in ln and "not a string" not in ln for ln in r["asLogs"])


def test_sim_redraws_room_air_panel_on_clock(results):
    r = _r(results, "sim_app_checked")
    assert r["upsBefore"] == "라즈베리파이 배터리 약 70% · 충전 중"
    assert r["upsAfterClock"] == "UPS 정보 없음"                                               # 상태 메시지 없이 분만 바뀌어도


def test_sim_app_renders_with_and_without_new_keys(results):
    r = _r(results, "sim_app")
    assert r["renderErr"] is None
    assert r["airChip"] == "room_air: (서버 미반영)"                                           # 마지막 상태(옛 서버)


# ---------- temi/app.js ----------

def test_temi_air_tag_only_when_purifier_on(results):
    r = _r(results, "temi_tag")
    assert r["on"]["tag"] is True and r["qsel"]["tag"] is True and r["refusal"]["tag"] is True
    for k in ("off", "unknown", "pending", "missing", "noPurifier", "backOff"):
        assert r[k]["tag"] is False, k


def test_temi_air_tag_hidden_on_call_safety_remote_and_word_band(results):
    r = _r(results, "temi_tag")
    for k in ("call", "danger", "emergencyFlag", "remote", "word"):
        assert r[k]["tag"] is False, k


def test_temi_air_tag_shows_with_game_card_and_banner(results):
    r = _r(results, "temi_tag")
    assert r["game"]["tag"] is True and r["game"]["card"] is True and "game-on" in r["game"]["stage"]
    assert r["banner"]["tag"] is True and "banner-on" in r["banner"]["stage"]


def test_temi_without_room_air_module_does_not_break(results):
    assert _r(results, "temi_without_module") == {"tag": False}


def test_temi_mock_preset_air(results):
    r = _r(results, "temi_mock_air")
    assert "air" in r["keys"] and r["baseHasAir"] is False                                     # 기본 상태에는 없음
    assert r["phase"] == "quest_select" and r["game"] is True and r["purifier"] == "on"


# ---------- 파일 글자 ----------

def _order(html: str, *srcs: str) -> list:
    return [html.index(f'src="{s}"') for s in srcs]


def test_pages_load_room_air_scripts_before_app():
    temi = (WEB / "temi" / "index.html").read_text(encoding="utf-8")
    parent = (WEB / "parent" / "index.html").read_text(encoding="utf-8")
    sim = (WEB / "sim" / "index.html").read_text(encoding="utf-8")
    assert re.search(r'<div id="air-tag" class="air-tag"[^>]*hidden', temi) and "🌀" in temi
    a, b = _order(temi, "../shared/room_air.js", "app.js")
    assert a < b
    assert _order(parent, "/shared/room_air.js", "room_air.js", "app.js") == sorted(_order(parent, "/shared/room_air.js", "room_air.js", "app.js"))
    assert _order(sim, "/shared/game.js", "/shared/room_air.js", "room_air.js", "app.js") == sorted(_order(sim, "/shared/game.js", "/shared/room_air.js", "room_air.js", "app.js"))
    for el in ('id="chip-hand"', 'id="form-air"', 'id="btn-air-bad2"', 'id="btn-air-good"', 'id="sel-plug-fail"', 'id="tg-plug-idle"',
               'id="btn-pur-on"', 'id="btn-pur-off"', 'id="btn-ups-send"', 'value="unreachable"', 'value="auth"'):
        assert el in sim, el


def _px(css: str, sel: str, prop: str) -> int:
    m = re.search(r"(?:^|\n)" + re.escape(sel) + r"\s*\{[^}]*?(?<![-\w])" + re.escape(prop) + r":\s*(-?\d+)px", css)
    assert m, (sel, prop)
    return int(m.group(1))


def test_temi_css_keeps_air_tag_clear_of_clock_pip_game_card():
    css = (WEB / "temi" / "styles.css").read_text(encoding="utf-8")
    left, top, width, height = (_px(css, ".air-tag", p) for p in ("left", "top", "max-width", "height"))
    clock_top = _px(css, ".clock", "top")
    assert top >= clock_top + 38                                       # 시계 줄(글자 26px + 날씨 칩 35px) 아래
    assert top + height <= 110                                         # 화면 내용(.screen padding-top 110) 위
    game_left = 1280 // 2 - _px(css, ".game-card", "width") // 2
    assert left + width < game_left                                    # 게임 카드(가운데)와 가로로 떨어짐
    pip_left = 1280 - _px(css, ".cam-pip", "right") - _px(css, ".cam-pip", "width")
    assert left + width < pip_left                                     # 카메라 창(오른쪽 위)
    banner_top = _px(css, ".banner-on .air-tag", "top")
    assert banner_top >= _px(css, ".banner-on .clock", "top") + 36 and banner_top + height <= 160
    block = re.search(r"(?:^|\n)\.air-tag\s*\{([^}]*)\}", css).group(1)
    assert "inset" not in block and "grid" not in block and "gap" not in block


def test_webview_compat_checker_passes():
    p = subprocess.run([sys.executable, str(POC / "tools" / "check_webview_compat.py")], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stdout + p.stderr
