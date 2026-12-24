"""Temi 화면(web/temi) 회귀 시험 — 팀원 실기기 체크리스트 피드백 반영 (SPEC 16, 화면 쪽).

test_temi_client_review.py 와 같은 방식: app.js 를 node 의 vm 안에서 그대로 돌린다
(가짜 DOM·가짜 TemiBridge·가짜 서버 클라이언트·가짜 시계). 네트워크·브라우저 없이 돈다. node 가 없으면 건너뛴다.

다루는 것
- 16.6 다시 듣기(C2): Android 가 듣기를 거절해도(moving·robot_not_ready) 안내 문구가 뜬다. moving 거절은 2초 뒤 한 번만 다시 시도.
  자동 다시 듣기(3번) 중·말하는 중·이동 중·앱이 가려진 동안에는 안내가 뜨지 않는다.
  두 번 moving 으로 거절된 뒤 안내를 누르면 멈춤으로 Android 의 남은 이동 중 표시를 지우고 듣는다(따라가기 중 제외).
  이동 시간 초과(60초) 때 bridge.stopMovement() 를 부르고, 그 결과로 오는 failed stopped 는 서버에 다시 보내지 않는다.
  물러나기(backoff)는 결과 이벤트가 없으므로 60초 동안 '이동 중'으로 남아 듣기를 막지 않는다.
- 16.3 안전 단어(I4): safety.word_prompt_until 이 지금보다 뒤면 듣기를 원하는 것으로 치고 위쪽 띠를 보인다(TTS 없음), 지나면 지운다.
  브리지 person 이벤트의 detection 값 → temi cmd person_sensor {available} (값이 바뀔 때·재연결 때만).
- 16.4 날 봐(K2): 브리지 wake 이벤트 → wake_heard {direction}, 로봇 동작 look 의 turn → bridge.lookAt(turn).
- 16.8 진단 기록: client_log {kind, data} — 초당 5개까지, 브리지가 없는 화면은 보내지 않는다, 아이 말은 싣지 않는다.
- 16.2 퀘스트 제안(K8): ③ 화면 카드의 "추천" 표시와 offer_answer 버튼(제안 중에는 「시작」을 같이 띄우지 않음), mock 프리셋.
- 브리지 계약: TemiBridge.lookAt(int)·버전 0.5·wake/arrived by position 이벤트가 Android 소스에 있는지(글자 확인).
- 리뷰 뒤 보강 (서버 방송 순서 state → say → robot):
  아이 말(asr)을 보낸 뒤 대답이 올 때까지(1.5초까지) 듣기를 새로 켜지 않는다 — 대답·회전(lookAt) 직전에 wakeup 이 나가지 않게.
  안전 단어 1회째(TTS 대답 없음)는 기다리지 않는다. 안내 문구는 Temi 가 말을 시작하면 바로 내린다.
  이동 시간 초과 뒤 다음 goto 보다 늦게 온 앞 위치의 멈춤 메아리는 삼키고, 지금 기다리는 이동과 다른 위치의 소식은
  지금 이동의 '이동 중'·시간 초과를 지우지 않는다. look_state 의 진단 값(turned·early_abort)도 기록에 남긴다.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

POC = Path(__file__).resolve().parents[2]
TEMI_DIR = Path(os.environ.get("TEMI_WEB_DIR") or POC / "web" / "temi")
ANDROID_SRC = POC / "android" / "TemiQuestShell" / "app" / "src" / "main" / "java" / "com" / "temiquest" / "shell"
NODE = shutil.which("node")

HARNESS = r"""
'use strict';
const vm = require('vm');
const fs = require('fs');
const path = require('path');
const dir = process.argv[2];
const code = fs.readFileSync(path.join(dir, 'app.js'), 'utf8');

const T0 = Date.parse('2026-11-16T07:00:00Z');   // 가짜 시계의 시작 시각 (기기 시계)
const isoAt = (ms) => new Date(ms).toISOString();

function makeEnv(opts) {
  opts = opts || {};
  let now = T0;
  const timers = new Map();
  let nextId = 1;
  const setT = (fn, ms) => { const id = nextId++; timers.set(id, { at: now + Math.max(0, Number(ms) || 0), fn, every: 0 }); return id; };
  const setI = (fn, ms) => { const id = nextId++; timers.set(id, { at: now + ms, fn, every: ms }); return id; };
  const clearT = (id) => { timers.delete(id); };
  function advance(ms) {
    const end = now + ms;
    for (;;) {
      let best = null;
      for (const [id, t] of timers) if (t.at <= end && (!best || t.at < best.t.at || (t.at === best.t.at && id < best.id))) best = { id, t };
      if (!best) break;
      now = best.t.at;
      if (best.t.every) best.t.at += best.t.every; else timers.delete(best.id);
      best.t.fn();
    }
    now = end;
  }
  const RealDate = Date;
  class FakeDate extends RealDate {
    constructor(...a) { if (a.length) super(...a); else super(now); }
    static now() { return now; }
  }
  function el() {
    const listeners = {};
    const e = {
      hidden: false, textContent: '', innerHTML: '', title: '', value: '', className: '', disabled: false,
      style: {}, dataset: {},
      classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
      querySelector() { return el(); }, querySelectorAll() { return []; },
      addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); }, removeEventListener() {},
      getBoundingClientRect() { return { width: 1280, height: 800 }; },
      focus() {}, setAttribute() {}, getAttribute() { return null; }, appendChild() {}, closest() { return null; },
      fire(type) { (listeners[type] || []).forEach((f) => f({ target: e })); },
    };
    e.lastChild = { textContent: '' };
    return e;
  }
  const elements = {};
  const docListeners = {};
  const document = {
    hidden: false, body: el(),
    getElementById(id) { return elements[id] || (elements[id] = el()); },
    addEventListener(type, fn) { (docListeners[type] = docListeners[type] || []).push(fn); },
    querySelector() { return el(); }, querySelectorAll() { return []; }, createElement() { return el(); },
  };
  ['listen-note', 'word-band', 'safety-hint'].forEach((id) => { document.getElementById(id).hidden = true; });   // index.html 의 hidden 속성
  const calls = [];
  let bridge = null;
  if (opts.bridge !== false) {
    bridge = { isReady: () => true, getContacts: () => '[]', version: () => '0.5',
      startCall: () => JSON.stringify({ ok: false, reason: 'no_contact' }) };
    ['speak', 'goTo', 'tiltAngle', 'stopMovement', 'backoff', 'markHere', 'goToMark', 'beWithMe', 'look', 'lookAt', 'turnBy',
      'startListening', 'stopListening'].forEach((n) => { bridge[n] = (...a) => { calls.push([n].concat(a)); }; });
    (opts.without || []).forEach((n) => { delete bridge[n]; });
  }
  const sent = [];
  const cbs = {};
  const client = {
    cmd(n, p) { sent.push([n, JSON.parse(JSON.stringify(p || {}))]); },
    onStatus(f) { cbs.status = f; }, onClock(f) { cbs.clock = f; }, onEvent(f) { cbs.event = f; },
    onRobot(f) { cbs.robot = f; }, onState(f) { cbs.state = f; },
  };
  const josa = (w, a, b) => { const c = String(w).charCodeAt(String(w).length - 1); return w + (c >= 0xAC00 && c <= 0xD7A3 && (c - 0xAC00) % 28 ? a : b); };
  const UI = { locLabel: (l) => String(l), icon: () => '', esc: (s) => String(s), activeQuest: () => null, fmtClock: () => '',
    choiceButtons: () => '', weatherChip: () => '', mmss: () => '', mmss2: () => '', josa,
    parseTime: (v) => { const t = Date.parse(v); return isNaN(t) ? null : t; } };
  const ctx = {
    console: { log() {}, warn() {}, error() {}, info() {} },
    document, location: { search: opts.search || '' }, navigator: {}, URLSearchParams, JSON, Math, Array, Object, String, Number, Boolean,
    Date: FakeDate, setTimeout: setT, clearTimeout: clearT, setInterval: setI, clearInterval: clearT,
    requestAnimationFrame: (f) => setT(f, 16), isNaN, parseInt, parseFloat,
    addEventListener() {},
    TemiUI: UI, TemiScreens: { idle: { render: () => ({ html: '' }) } },
    TemiQuestClient: { connect: () => client },
  };
  if (bridge) ctx.TemiBridge = bridge;
  if (opts.queue) ctx.__temiEventQueue = opts.queue.slice();   // 화면이 뜨기 전에 Android 가 쌓아 둔 이벤트
  ctx.window = ctx;
  vm.createContext(ctx);
  vm.runInContext(code, ctx, { filename: 'app.js' });
  const env = {
    advance, calls, sent, elements,
    now: () => now,
    count: (n) => calls.filter((c) => c[0] === n).length,
    argsOf: (n) => calls.filter((c) => c[0] === n).map((c) => c.slice(1)),
    sentOf: (n) => sent.filter((s) => s[0] === n).map((s) => s[1]),
    state: (s) => cbs.state(s),
    event: (e) => cbs.event(e),
    robot: (m) => cbs.robot(Object.assign({ type: 'robot' }, m)),
    status: (s) => cbs.status(s),
    temi: (e) => ctx.window.onTemiEvent(e),
    note: () => { const n = elements['listen-note']; return n.hidden ? null : n.textContent; },
    tapNote: () => elements['listen-note'].fire('click'),
    band: () => { const b = elements['word-band']; return b.hidden ? null : b.textContent; },
    stageClass: () => elements.stage.className,
    queueLength: () => (ctx.__temiEventQueue || []).length,
  };
  if (opts.connected !== false) env.status('connected');
  return env;
}

function st(robot, listening, extra) {
  const s = { phase: 'idle', overlay: null, score: {}, call: {},
    safety: { safety_word_hits: [], emergency: { active: false }, word_prompt_until: null, person_sensor: 'unknown' },
    parent: { settings: { safety_word: '살려주세요' } },
    robot: Object.assign({ location: 'toy_box1', moving_to: null }, robot || {}),
    dialog: { listening: !!listening } };
  return Object.assign(s, extra || {});
}

const S = {};

/* ---------- 16.6 다시 듣기 ---------- */
/* Android 가 moving 으로 거절했는데 화면은 이동 중이 아님 → 2초 뒤 한 번만 다시 시도, 또 거절되면 안내 문구 → 누르면 다시 듣는다 */
S.note_after_moving_reject = () => {
  const env = makeEnv();
  env.state(st({}, true));
  const first = env.count('startListening');
  env.temi({ type: 'listen_state', on: false, reason: 'moving' });
  env.advance(1900);
  const beforeRetry = env.count('startListening');
  const noteWhileWaiting = env.note();
  env.advance(200);
  const afterRetry = env.count('startListening');
  env.temi({ type: 'listen_state', on: false, reason: 'moving' });
  env.advance(5000);
  const afterSecondReject = env.count('startListening');
  const note = env.note();
  env.state(st({}, true));                       // 같은 상태가 또 와도 스스로 다시 켜지 않는다 (안내를 눌러야)
  env.advance(1000);
  const afterSameState = env.count('startListening');
  const stopsBeforeTap = env.count('stopMovement');
  env.tapNote();
  const order = env.calls.slice(-2).map((c) => c[0]);
  env.temi({ type: 'failed', location: 'here', reason: 'stopped' });   // Android stopMovement 가 남아 있던 이동을 지우며 보내는 소식
  return { first, beforeRetry, noteWhileWaiting, afterRetry, afterSecondReject, note, afterSameState, afterTap: env.count('startListening'), noteAfterTap: env.note(),
    stopsBeforeTap, stopsAfterTap: env.count('stopMovement'), order, failed: env.sentOf('robot_failed') };
};
/* 따라가는 중(task follow)에 안내를 눌러도 멈춤을 보내지 않는다 (따라가기를 끊지 않게). 거절이 moving 이 아니었으면 멈춤 없이 다시 듣기만 */
S.note_tap_keeps_follow = () => {
  const env = makeEnv();
  env.state(st({ task: { kind: 'follow' } }, true));
  env.temi({ type: 'listen_state', on: false, reason: 'moving' });
  env.advance(2100);
  env.temi({ type: 'listen_state', on: false, reason: 'moving' });
  env.advance(1500);
  env.tapNote();
  const plain = makeEnv();
  plain.state(st({}, true));
  for (let i = 0; i < 4; i++) { plain.temi({ type: 'listen_state', on: false, reason: 'ended' }); plain.advance(1500); }
  const before = plain.count('startListening');
  plain.tapNote();
  return { followStops: env.count('stopMovement'), followListens: env.count('startListening'),
    plainStops: plain.count('stopMovement'), plainListens: plain.count('startListening') - before };
};
/* 다시 시도가 받아들여지면(listen_state on) 안내는 뜨지 않는다 */
S.moving_reject_retry_accepted = () => {
  const env = makeEnv();
  env.state(st({}, true));
  env.temi({ type: 'listen_state', on: false, reason: 'moving' });
  env.advance(2100);
  env.temi({ type: 'listen_state', on: true });
  env.advance(3000);
  return { listens: env.count('startListening'), note: env.note() };
};
/* 로봇 미준비로 거절(robot_not_ready)해도 안내가 뜬다 */
S.note_after_not_ready_reject = () => {
  const env = makeEnv();
  env.state(st({}, true));
  env.temi({ type: 'listen_state', on: false, reason: 'robot_not_ready' });
  const right = env.note();
  env.advance(1500);
  return { right, note: env.note() };
};
/* 자동 다시 듣기 대기 중에는 안내가 없고, 3번을 다 쓰면 뜬다 (지금처럼) */
S.note_after_auto_relisten = () => {
  const env = makeEnv();
  env.state(st({}, true));
  const notes = [];
  for (let i = 0; i < 3; i++) {
    env.temi({ type: 'listen_state', on: false, reason: 'ended' });
    env.advance(300);
    notes.push(env.note());
    env.advance(1500);
  }
  const listens = env.count('startListening');
  env.temi({ type: 'listen_state', on: false, reason: 'ended' });
  env.advance(1500);
  return { notes, listens, after: env.count('startListening'), note: env.note() };
};
/* 아이 말을 보낸 직후(서버 대답 전)의 짧은 틈에는 안내가 깜빡이지 않는다 */
S.note_no_flash_after_asr = () => {
  const env = makeEnv();
  env.state(st({}, true));
  env.temi({ type: 'asr', text: '독서부터 할래' });
  env.advance(200);
  const soon = env.note();
  env.event({ kind: 'say', text: '좋아, 독서 퀴즈부터 하자!' });
  env.advance(1500);
  return { soon, whileSpeaking: env.note(), said: env.sentOf('child_say') };
};
/* 말하는 중·이동 중·앱이 가려진 동안에는 안내가 없다 */
S.note_hidden_cases = () => {
  const speaking = makeEnv();
  speaking.state(st({}, true));
  speaking.event({ kind: 'say', text: '오늘 기분은 어때?' });
  speaking.advance(1500);
  const moving = makeEnv();
  moving.state(st({ moving_to: 'toy_box2' }, true));
  moving.robot({ action: 'goto', location: 'toy_box2' });
  moving.advance(1500);
  const hidden = makeEnv();
  hidden.state(st({}, true));
  hidden.temi({ type: 'app_state', state: 'hidden' });
  hidden.temi({ type: 'listen_state', on: false, reason: 'stopped' });
  hidden.advance(1500);
  const idle = makeEnv();
  idle.state(st({}, false));
  idle.advance(1500);
  return { speaking: speaking.note(), moving: moving.note(), movingListens: moving.count('startListening'), hidden: hidden.note(), notWanted: idle.note() };
};
/* 이동 시간 초과(60초): bridge.stopMovement() 를 부르고, 그 결과로 오는 failed stopped 는 서버에 또 보내지 않는다 */
S.timeout_stops_bridge = () => {
  const env = makeEnv();
  env.state(st({ moving_to: 'here' }, false));
  env.robot({ action: 'goto_mark' });
  env.advance(59000);
  const stopsBefore = env.count('stopMovement');
  env.advance(2000);
  const stops = env.count('stopMovement');
  env.temi({ type: 'failed', location: 'here', reason: 'stopped' });     // Android stopMovement 의 결과
  const failed = env.sentOf('robot_failed');
  env.state(st({}, true));
  const listens = env.count('startListening');
  /* 한참 뒤의 다른 failed stopped 는 그대로 보낸다 */
  env.advance(10000);
  env.temi({ type: 'failed', location: 'toy_box2', reason: 'stopped' });
  return { stopsBefore, stops, failed, listens, later: env.sentOf('robot_failed') };
};
/* 가려진 채(브리지에 보내지 않은 이동) 시간이 다 되면 stopMovement 는 부르지 않는다 */
S.timeout_deferred_does_not_stop = () => {
  const env = makeEnv();
  env.state(st({}, false));
  env.temi({ type: 'app_state', state: 'hidden' });
  env.state(st({ moving_to: 'toy_box2' }, false));
  env.robot({ action: 'goto', location: 'toy_box2' });
  env.advance(61000);
  return { stops: env.count('stopMovement'), failed: env.sentOf('robot_failed') };
};
/* 물러나기(backoff)는 Android 가 결과를 알리지 않는다 → 잠깐 뒤 스스로 '이동 중'을 지우고 듣는다 (서버에 실패로 알리지 않는다) */
S.backoff_does_not_block_listening = () => {
  const env = makeEnv();
  env.state(st({}, true));
  env.temi({ type: 'listen_state', on: false });
  const before = env.count('startListening');
  env.robot({ action: 'stop' });
  env.robot({ action: 'backoff' });
  env.state(st({}, true));
  const during = env.count('startListening');
  env.advance(3000);
  const after = env.count('startListening');
  env.advance(60000);
  return { backoffs: env.count('backoff'), before, during, after, failed: env.sentOf('robot_failed'), arrived: env.sentOf('robot_arrived') };
};

/* ---------- 16.3 안전 단어 ---------- */
function wordState(env, leftSec, extra, skewMs) {
  const serverNow = env.now() + (skewMs || 0);
  const s = st((extra && extra.robot) || {}, false, { now_iso: isoAt(serverNow) });
  s.safety.safety_word_hits = ['16:00:01'];
  s.safety.word_prompt_until = leftSec == null ? null : isoAt(serverNow + leftSec * 1000);
  return s;
}
S.word_prompt_listens_and_band = () => {
  const env = makeEnv();
  env.state(st({}, false));
  const before = env.count('startListening');
  env.state(wordState(env, 20));
  const listens = env.count('startListening');
  const band = env.band();
  const cls = env.stageClass();
  const hint = env.elements['safety-hint'].hidden;
  env.temi({ type: 'listen_state', on: true });
  env.advance(21000);                            // 서버 상태가 안 와도 20초가 지나면 스스로 내린다 (1초 tick)
  return { before, listens, band, cls, hint, speaks: env.count('speak'), bandAfter: env.band(), clsAfter: env.stageClass(),
    stopsListening: env.count('stopListening'), hintAfter: env.elements['safety-hint'].hidden };
};
/* 기기 시계가 서버와 5분 어긋나도 서버 시각(now_iso) 기준으로 남은 시간을 센다 */
S.word_prompt_clock_skew = () => {
  const ahead = makeEnv();
  ahead.state(wordState(ahead, 20, null, -300000));    // 기기가 5분 빠름
  const behind = makeEnv();
  behind.state(wordState(behind, 20, null, 300000));   // 기기가 5분 느림
  const r = { ahead: ahead.band() != null, aheadListens: ahead.count('startListening'), behind: behind.band() != null };
  behind.advance(21000);
  r.behindAfter = behind.band();
  return r;
};
/* 서버가 지우면(2회째·20초) 바로 내린다. 이동 중이면 띠는 보이되 듣기는 시작하지 않는다 */
S.word_prompt_cleared_and_moving = () => {
  const env = makeEnv();
  env.state(wordState(env, 20));
  env.temi({ type: 'listen_state', on: true });
  env.state(wordState(env, null));
  const cleared = { band: env.band(), stops: env.count('stopListening') };
  const mv = makeEnv();
  mv.state(wordState(mv, 20, { robot: { moving_to: 'toy_box2' } }));
  return { cleared, movingBand: mv.band() != null, movingListens: mv.count('startListening'), movingStops: mv.count('stopMovement') };
};
/* 안내(다시 듣기 3번을 다 씀)가 떠 있던 중에 안전 단어 1회째가 오면 다시 듣는다 */
S.word_prompt_resets_hold = () => {
  const env = makeEnv();
  env.state(st({}, true));
  for (let i = 0; i < 4; i++) { env.temi({ type: 'listen_state', on: false, reason: 'ended' }); env.advance(1500); }
  const before = env.count('startListening');
  const s = wordState(env, 20); s.dialog.listening = true;
  env.state(s);
  return { before, after: env.count('startListening') };
};
/* 서버 상태의 person_sensor 가 이 기기가 알린 값과 다르면 다시 알린다 (10초에 한 번까지). 모르면(null) 보내지 않는다 */
S.person_sensor_resync = () => {
  const env = makeEnv();
  env.temi({ type: 'person', present: false, detection: false, reason: 'detection_off' });
  const first = env.sentOf('person_sensor').length;
  const withSensor = (v) => { const x = st({}, false); x.safety.person_sensor = v; return x; };
  env.state(withSensor('off'));                                  // 같은 값 → 다시 보내지 않는다
  const same = env.sentOf('person_sensor').length;
  env.state(withSensor('on'));                                   // 다른 값(예: 시뮬레이터 토글) → 다시 알린다
  const mismatch = env.sentOf('person_sensor');
  env.state(withSensor('on')); env.advance(3000); env.state(withSensor('unknown'));
  const throttled = env.sentOf('person_sensor').length;          // 10초 안에는 한 번만
  env.advance(10000); env.state(withSensor('unknown'));
  const later = env.sentOf('person_sensor').length;
  const fresh = makeEnv();
  fresh.state(withSensor('on'));                                 // 이 기기가 값을 모르면 보내지 않는다
  return { first, same, mismatch, throttled, later, unknown: fresh.sentOf('person_sensor') };
};
/* 화면이 뜨기 전에 Android 가 window.__temiEventQueue 에 쌓아 둔 이벤트 중 기기 사실(ready·person)만 시작할 때 처리하고 큐를 비운다.
 * 도착·깨움·듣기 같은 지난 순간의 소식은 다시 틀지 않는다(서버가 지금 일로 받아들이면 안 된다) */
S.event_queue_drained = () => {
  const env = makeEnv({ queue: [{ type: 'person', present: false, detection: false, reason: 'detection_off' }, { type: 'wake', direction: 90, yaw: null },
    { type: 'arrived', location: 'entrance' }] });
  const none = makeEnv();
  return { sensor: env.sentOf('person_sensor'), wake: env.sentOf('wake_heard'), arrived: env.sentOf('robot_arrived'), left: env.queueLength(),
    plain: none.sentOf('person_sensor') };
};
/* 사람 감지기 상태: 값이 바뀔 때·재연결 때만 */
S.person_sensor_cmd = () => {
  const env = makeEnv();
  env.temi({ type: 'person', present: false, detection: false, reason: 'detection_off' });
  env.temi({ type: 'person', present: false, detection: false, reason: 'detection_off' });
  const off = env.sentOf('person_sensor');
  env.temi({ type: 'person', present: true, state: 2, detection: true });
  env.temi({ type: 'person', present: false, state: 1, detection: true });
  const on = env.sentOf('person_sensor');
  const detected = env.sentOf('child_detected').length;
  env.status('disconnected');
  env.status('connected');
  const again = env.sentOf('person_sensor');
  const fresh = makeEnv();
  fresh.status('disconnected'); fresh.status('connected');      // 값을 모르면 재연결해도 보내지 않는다
  fresh.temi({ type: 'person', present: true });                 // detection 값이 없는 옛 브리지
  return { off, on, detected, again, unknown: fresh.sentOf('person_sensor') };
};

/* ---------- 16.4 날 봐 ---------- */
S.wake_to_wake_heard = () => {
  const env = makeEnv();
  env.temi({ type: 'wake', direction: 135, yaw: 1.25 });
  env.temi({ type: 'wake', direction: '90', yaw: null });
  env.temi({ type: 'wake', yaw: 0.1 });                          // 방향 없음 → 보내지 않는다
  env.temi({ type: 'wake', direction: 'abc' });
  return { sent: env.sentOf('wake_heard') };
};
S.look_turn_uses_lookAt = () => {
  const env = makeEnv();
  env.state(st({}, false));
  env.robot({ action: 'look', turn: -120 });
  const a = { lookAt: env.argsOf('lookAt'), look: env.count('look') };
  env.robot({ action: 'look', turn: null });
  env.robot({ action: 'look' });
  const b = { lookAt: env.argsOf('lookAt').length, look: env.count('look') };
  const old = makeEnv({ without: ['lookAt'] });                  // 브리지 0.4: lookAt 없음 → look
  old.state(st({}, false));
  old.robot({ action: 'look', turn: 90 });
  const nobridge = makeEnv({ bridge: false });
  nobridge.state(st({}, false));
  nobridge.robot({ action: 'look', turn: 90 });                  // 노트북: 오류 없이 표시만
  return { a, b, old: { look: old.count('look') }, nobridge: nobridge.sentOf('robot_failed') };
};
/* 몸을 돌리는 동안에는 듣기(wakeup)를 켜지 않는다 — Temi 는 듣기를 켜면 하던 움직임을 멈춘다. 다 돌았다는 소식이나 4.5초 뒤에 듣는다 */
S.look_turn_holds_listening = () => {
  const env = makeEnv();
  env.state(st({}, true));
  env.temi({ type: 'listen_state', on: false });
  env.robot({ action: 'look', turn: 120 });
  const base = env.count('startListening');
  env.state(st({}, true));
  env.advance(1000);
  const during = env.count('startListening') - base;
  const noteDuring = env.note();
  env.temi({ type: 'look_state', status: 'watching' });
  const afterEvent = env.count('startListening') - base;
  const noEvent = makeEnv();
  noEvent.state(st({}, true));
  noEvent.temi({ type: 'listen_state', on: false });
  noEvent.robot({ action: 'look', turn: 120 });
  const base2 = noEvent.count('startListening');
  noEvent.state(st({}, true));
  noEvent.advance(4000);
  const before = noEvent.count('startListening') - base2;
  noEvent.advance(1000);
  return { during, noteDuring, afterEvent, before, afterTimeout: noEvent.count('startListening') - base2 };
};

/* ---------- 16.8 진단 기록 ---------- */
S.client_log_events = () => {
  const env = makeEnv();
  env.state(st({}, true));                                       // startListening → listen_start
  env.advance(1100);
  env.temi({ type: 'listen_state', on: false, reason: 'moving', moving: 'here' });
  env.advance(1100);
  env.temi({ type: 'wake', direction: 30, yaw: 0.5 });
  env.temi({ type: 'app_state', state: 'visible' });
  env.advance(1100);
  env.temi({ type: 'tts_done', status: 'completed' });
  env.temi({ type: 'asr', text: '비밀 이야기야' });
  env.advance(1100);
  env.robot({ action: 'goto', location: 'toy_box2' });
  env.temi({ type: 'arrived', location: 'toy_box2' });
  env.advance(1100);
  env.temi({ type: 'failed', location: 'here', reason: 'abort' });
  const logs = env.sentOf('client_log');
  return { kinds: logs.map((l) => l.kind), logs, text: JSON.stringify(logs) };
};
S.client_log_rate_limit = () => {
  const env = makeEnv();
  for (let i = 0; i < 20; i++) env.temi({ type: 'wake', direction: i });
  const burst = env.sentOf('client_log').length;
  const heard = env.sentOf('wake_heard').length;                 // 기록만 버린다 — 명령은 그대로
  env.advance(1100);
  env.temi({ type: 'app_state', state: 'visible' });
  const logs = env.sentOf('client_log');
  return { burst, heard, after: logs.length, last: logs[logs.length - 1] };
};
S.client_log_needs_bridge = () => {
  const laptop = makeEnv({ bridge: false });
  laptop.state(st({ moving_to: 'toy_box2' }, true));
  laptop.robot({ action: 'goto', location: 'toy_box2' });
  laptop.advance(2000);
  const offline = makeEnv({ connected: false });                 // 서버와 끊긴 동안에는 기록을 보내지 않는다 (REST 로 쏟아내지 않게)
  offline.temi({ type: 'wake', direction: 10 });
  return { laptop: laptop.sentOf('client_log').length, offline: offline.sentOf('client_log').length, offlineWake: offline.sentOf('wake_heard').length };
};

/* lookAt 진단: Android 가 알려 주는 실제로 돈 각도(turned)·직후 abort 여부(early_abort)도 기록에 남긴다 */
S.client_log_look_state = () => {
  const env = makeEnv();
  env.temi({ type: 'look_state', status: 'watching', deg: 120, turned: 4.5, early_abort: true });
  return { logs: env.sentOf('client_log') };
};

/* ---------- 리뷰 뒤 보강: 서버 방송 순서(state → say → robot)와 듣기 ---------- */
function seq(env, from) { return env.calls.slice(from).map((c) => c[0]); }
/* 듣는 중에 들은 "날 봐": 같은 대답의 state 가 say·robot 보다 먼저 온다 → 대답·회전 앞에 듣기(wakeup)를 새로 켜지 않는다.
 * (Temi 는 듣기를 켜면 약 0.15초 뒤 하던 움직임을 멈춘다 — 방금 시작한 회전이 끊길 수 있다) */
S.reply_does_not_wake_before_look = () => {
  const env = makeEnv();
  env.state(st({}, true));
  env.temi({ type: 'listen_state', on: true });
  const from = env.calls.length;
  env.temi({ type: 'wake', direction: 240, yaw: 0 });
  env.state(st({ wake: { direction: 240, at: isoAt(env.now()) } }, true));
  env.advance(2500);
  env.temi({ type: 'asr', text: '날 봐' });
  env.state(st({ task: { kind: 'look', turn: -120 } }, true));
  env.event({ kind: 'say', text: '응, 보고 있어!' });
  env.robot({ action: 'look', turn: -120 });
  const order = seq(env, from);
  env.temi({ type: 'look_state', status: 'turning', deg: -120 });
  env.advance(1200);
  env.temi({ type: 'tts_done' });
  const afterTts = env.count('startListening') - 1;        // 말은 끝났지만 아직 도는 중 → 듣지 않는다
  env.advance(800);
  env.temi({ type: 'look_state', status: 'watching' });
  return { order, afterTts, afterWatching: env.count('startListening') - 1 };
};
/* turn 없는 look·보통 대답도 같다: 대답 앞에 startListening → stopListening 이 한 번씩 나가지 않는다. 말이 끝나면 다시 듣는다 */
S.reply_does_not_wake_before_speaking = () => {
  const look = makeEnv();
  look.state(st({}, true));
  look.temi({ type: 'listen_state', on: true });
  const lf = look.calls.length;
  look.temi({ type: 'asr', text: '날 봐' });
  look.state(st({ task: { kind: 'look' } }, true));
  look.event({ kind: 'say', text: '응! 내 앞에 있으면 보고 있을게.' });
  look.robot({ action: 'look', turn: null });
  const plain = makeEnv();
  plain.state(st({}, true));
  plain.temi({ type: 'listen_state', on: true });
  const pf = plain.calls.length;
  plain.temi({ type: 'asr', text: '오늘 날씨 어때' });
  plain.state(st({}, true, { dialog: { listening: true, temi_says: '맑아!' } }));
  plain.event({ kind: 'say', text: '맑아!' });
  const plainOrder = seq(plain, pf);
  plain.advance(1200);
  plain.temi({ type: 'tts_done' });
  plain.advance(3000);                                     // 대답을 기다리던 타이머가 뒤늦게 듣기를 한 번 더 켜지 않는다
  return { lookOrder: seq(look, lf), plainOrder, plainAfterTts: seq(plain, pf).slice(plainOrder.length) };
};
/* 대답이 늦으면(LLM 생각 중) 1.5초 뒤 다시 듣는다 — 그 사이 안내 문구는 깜빡이지 않는다. 빈 인식 결과는 기다리지 않는다 */
S.reply_wait_times_out = () => {
  const env = makeEnv();
  env.state(st({}, true));
  env.temi({ type: 'listen_state', on: true });
  const base = env.count('startListening');
  env.temi({ type: 'asr', text: '공룡은 왜 없어졌어' });
  env.state(st({}, true, { dialog: { listening: true, thinking: true } }));
  env.advance(1400);
  const early = env.count('startListening') - base;
  const noteEarly = env.note();
  env.advance(200);
  const late = env.count('startListening') - base;
  const empty = makeEnv();
  empty.state(st({}, true));
  empty.temi({ type: 'listen_state', on: true });
  const eb = empty.count('startListening');
  empty.temi({ type: 'asr', text: '   ' });
  empty.state(st({}, true));
  return { early, noteEarly, late, noteLate: env.note(), emptyRestart: empty.count('startListening') - eb, emptySaid: empty.sentOf('child_say').length };
};
/* 안전 단어 1회째는 TTS 대답이 없다 → 대답을 기다리지 않고 바로 두 번째 말을 듣는다 (SPEC 16.3) */
S.reply_wait_skipped_for_word_prompt = () => {
  const env = makeEnv();
  env.state(st({}, true));
  env.temi({ type: 'listen_state', on: true });
  const base = env.count('startListening');
  env.temi({ type: 'asr', text: '살려주세요' });
  const s = wordState(env, 20); s.dialog.listening = true;
  env.state(s);
  return { restarted: env.count('startListening') - base, band: env.band() != null, speaks: env.count('speak') };
};
/* 안내 문구가 떠 있을 때 Temi 가 말을 시작하면 바로 내린다 (SPEC 16.6 '말하는 중 제외'). 말이 끝나면 다시 듣는다 */
S.note_hides_when_temi_starts_speaking = () => {
  const env = makeEnv();
  env.state(st({}, true));
  for (let i = 0; i < 4; i++) { env.temi({ type: 'listen_state', on: false, reason: 'ended' }); env.advance(1500); }
  const before = env.note();
  env.state(st({}, true, { dialog: { listening: true, temi_says: '장난감 구조대부터 해볼까?' } }));   // 서버 방송: state 가 먼저
  env.event({ kind: 'say', text: '장난감 구조대부터 해볼까?' });
  const rightAfterSay = env.note();
  env.advance(1500);
  const whileSpeaking = env.note();
  const l0 = env.count('startListening');
  env.temi({ type: 'tts_done' });
  return { before, rightAfterSay, whileSpeaking, afterTts: env.count('startListening') - l0, noteAfterTts: env.note() };
};
/* 이동 시간 초과 → 서버가 곧바로 다음 goto → 앞 위치의 멈춤 메아리(failed stopped)가 그 뒤에 늦게 옴:
 * 메아리는 서버에 또 보내지 않고, 새 이동의 '이동 중' 표시와 60초 시간 초과는 그대로 남는다 */
S.timeout_next_goto_then_late_echo = () => {
  const env = makeEnv();
  env.state(st({ moving_to: 'toy_box1' }, false));
  env.robot({ action: 'goto', location: 'toy_box1' });
  env.advance(60500);
  env.state(st({ moving_to: 'toy_box2' }, false));
  env.robot({ action: 'goto', location: 'toy_box2' });
  env.temi({ type: 'failed', location: 'toy_box1', reason: 'stopped' });   // 늦게 온 메아리
  const rightAfter = env.sentOf('robot_failed');
  env.state(st({}, true));                       // 서버 상태가 잠깐 '이동 중 아님 + 듣기'여도 화면은 새 이동이 끝나지 않은 줄 안다
  const listensWhileMoving = env.count('startListening');
  env.advance(61000);
  /* 대조: 메아리가 먼저 오는 보통 순서 */
  const first = makeEnv();
  first.state(st({ moving_to: 'toy_box1' }, false));
  first.robot({ action: 'goto', location: 'toy_box1' });
  first.advance(60500);
  first.temi({ type: 'failed', location: 'toy_box1', reason: 'stopped' });
  first.state(st({ moving_to: 'toy_box2' }, false));
  first.robot({ action: 'goto', location: 'toy_box2' });
  first.advance(61000);
  return { rightAfter, listensWhileMoving, after61: env.sentOf('robot_failed'), stops: env.count('stopMovement'), echoFirst: first.sentOf('robot_failed') };
};
/* 시간 초과 뒤 같은 위치로 다시 가는 새 이동의 failed stopped 는 메아리가 아니다 → 그대로 서버에 보낸다 */
S.timeout_same_goto_reports_stop = () => {
  const env = makeEnv();
  env.state(st({ moving_to: 'toy_box1' }, false));
  env.robot({ action: 'goto', location: 'toy_box1' });
  env.advance(60500);
  env.state(st({ moving_to: 'toy_box1' }, false));
  env.robot({ action: 'goto', location: 'toy_box1' });                     // 메아리를 기다리던 중에 같은 위치로 새 이동
  env.temi({ type: 'failed', location: 'toy_box1', reason: 'stopped' });
  return { failed: env.sentOf('robot_failed') };
};
/* 지금 기다리는 이동과 다른 위치의 늦은 소식(예전 이동의 abort)은 서버에는 알리되 지금 이동의 '이동 중'·시간 초과를 지우지 않는다.
 * 지금 이동의 도착·위치 없는 소식은 지금처럼 지운다 */
S.stale_location_event_keeps_pending = () => {
  const env = makeEnv();
  env.state(st({ moving_to: 'toy_box1' }, false));
  env.robot({ action: 'goto', location: 'toy_box1' });
  env.advance(1000);
  env.state(st({ moving_to: 'toy_box2' }, false));
  env.robot({ action: 'goto', location: 'toy_box2' });
  env.temi({ type: 'failed', location: 'toy_box1', reason: 'abort' });
  const forwarded = env.sentOf('robot_failed');
  env.state(st({}, true));
  const listensWhileMoving = env.count('startListening');
  env.advance(60000);
  const failed = env.sentOf('robot_failed');
  const same = makeEnv();
  same.state(st({ moving_to: 'toy_box2' }, false));
  same.robot({ action: 'goto', location: 'toy_box2' });
  same.temi({ type: 'arrived', location: 'toy_box2' });
  same.state(st({ location: 'toy_box2' }, true));
  const sameListens = same.count('startListening');
  same.advance(61000);
  const noloc = makeEnv();
  noloc.state(st({ moving_to: 'toy_box2' }, false));
  noloc.robot({ action: 'goto', location: 'toy_box2' });
  noloc.temi({ type: 'failed', reason: 'abort' });
  noloc.advance(61000);
  return { forwarded, listensWhileMoving, failed, sameListens, sameArrived: same.sentOf('robot_arrived'), sameFailed: same.sentOf('robot_failed'),
    nolocFailed: noloc.sentOf('robot_failed') };
};
/* ---------- 16.2 퀘스트 제안: ③ 화면 모듈·mock 프리셋 (app.js 없이 화면 모듈만) ---------- */
function loadScreens(files) {
  const ctx = { console: { log() {}, error() {} }, JSON, Math, Date, String, Number, Array, Object, isNaN, setTimeout() { return 0; }, clearTimeout() {} };
  ctx.window = ctx;
  vm.createContext(ctx);
  files.forEach((f) => vm.runInContext(fs.readFileSync(path.join(dir, f), 'utf8'), ctx, { filename: f }));
  return ctx;
}
function questState(offer, choices, selected) {
  return { phase: 'quest_select', refusal: {}, score: {},
    quests: [
      { id: 'q_toy', type: 'toy_rescue', title: '장난감 구조대', kid_title: '장난감 구조대', points: 30, status: 'pending', order: selected ? 1 : null },
      { id: 'q_book', type: 'reading_quiz', title: '독서 퀴즈', kid_title: '독서 퀴즈', points: 30, status: 'pending', order: null, book_title: '구름빵' }],
    dialog: { temi_says: offer ? offer.text : null, listening: true, pending_offer: offer, choices: choices || [] } };
}
const OFFER_CHOICES = [
  { id: 'yes', label: '응, 그거 할래', cmd: 'offer_answer', payload: { accept: true } },
  { id: 'no', label: '다른 거 할래', cmd: 'offer_answer', payload: { accept: false } }];
function cardOf(html, id) {
  const parts = html.split('<button class="qcard');
  return parts.find((p) => p.indexOf('quest_id&quot;:&quot;' + id + '&quot;') >= 0) || '';
}
S.quest_offer_badge = () => {
  const ctx = loadScreens(['screens/common.js', 'screens/quest_select.js']);
  const render = (s) => ctx.TemiScreens.quest_select.render(s, { listening: false });
  const text = '오늘은 장난감 구조대랑 독서 퀴즈가 있어. 장난감 구조대부터 해볼까?';
  const out = render(questState({ kind: 'quest', quest_id: 'q_toy', text, declined: [] }, OFFER_CHOICES));
  const next = render(questState({ kind: 'quest', quest_id: 'q_book', text: '그럼 독서 퀴즈부터 해볼까?', declined: ['q_toy'] }, OFFER_CHOICES));
  const call = render(questState({ kind: 'call', who: '엄마', text: '엄마한테 전화해서 물어볼까?' }, []));
  const none = render(questState(null, []));
  const sel = render(questState({ kind: 'quest', quest_id: 'q_toy', text, declined: [] }, OFFER_CHOICES, true));
  const btn = (html, accept) => html.indexOf('data-cmd="offer_answer" data-payload="{&quot;accept&quot;:' + accept + '}"') >= 0;
  /* 서버 시드처럼 순서가 이미 다 정해져 있을 때(「시작」 버튼 조건): 제안이 떠 있는 동안은 「시작」을 같이 띄우지 않는다 */
  const ordered = (offer, choices) => { const q = questState(offer, choices); q.quests[0].order = 1; q.quests[1].order = 2; return render(q).html; };
  const hasStart = (html) => html.indexOf('data-cmd="start_quest"') >= 0;
  return {
    startWithOffer: hasStart(ordered({ kind: 'quest', quest_id: 'q_book', text: '그럼 독서 퀴즈부터 해볼까?', declined: ['q_toy'] }, OFFER_CHOICES)),
    startWithoutOffer: hasStart(ordered(null, [])),
    startWithCallOffer: hasStart(ordered({ kind: 'call', who: '엄마', text: '엄마한테 전화해서 물어볼까?' }, [])),
    toy: cardOf(out.html, 'q_toy').indexOf('추천') >= 0, book: cardOf(out.html, 'q_book').indexOf('추천') >= 0,
    count: out.html.split('추천').length - 1,
    yes: btn(out.html, 'true'), no: btn(out.html, 'false'), labels: ['응, 그거 할래', '다른 거 할래'].every((l) => out.html.indexOf(l) >= 0),
    saysOffer: out.html.indexOf(text) >= 0, choicesOff: out.choices === false,
    nextBook: cardOf(next.html, 'q_book').indexOf('추천') >= 0, nextToy: cardOf(next.html, 'q_toy').indexOf('추천') >= 0,
    call: call.html.indexOf('추천') >= 0, none: none.html.indexOf('추천') >= 0,
    selectedKeepsOrder: /class="order">1</.test(cardOf(sel.html, 'q_toy')) && cardOf(sel.html, 'q_toy').indexOf('추천') >= 0,
  };
};
S.mock_presets = () => {
  const ctx = loadScreens(['mock.js']);
  const c = ctx.TemiMock.create();
  const keys = ctx.TemiMock.presetKeys;
  c.loadPreset('y');
  const y = c.state;
  c.cmd('offer_answer', { accept: false });
  const declined = c.state;
  c.cmd('offer_answer', { accept: true });
  const started = c.state;
  c.loadPreset('m');
  const m = c.state;
  return {
    hasY: keys.indexOf('y') >= 0, hasM: keys.indexOf('m') >= 0,
    y: { phase: y.phase, offer: y.dialog.pending_offer, cmds: (y.dialog.choices || []).map((x) => [x.cmd, x.payload.accept, x.label]) },
    declined: declined.dialog.pending_offer,
    started: { phase: started.phase, active: started.active_quest_id, offer: started.dialog.pending_offer },
    m: { until: m.safety.word_prompt_until, hits: m.safety.safety_word_hits.length, overlay: m.overlay, sensor: m.safety.person_sensor },
  };
};

const out = {};
for (const name of Object.keys(S)) {
  try { out[name] = S[name](); } catch (e) { out[name] = { error: String(e && e.stack || e) }; }
}
process.stdout.write(JSON.stringify(out));
"""

NOTE_TEXT = "다시 말하려면 여기를 눌러 줘"


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    if not NODE:
        pytest.skip("node 가 없어 Temi 화면 시험을 건너뜀")
    h = tmp_path_factory.mktemp("temi_feedback_harness") / "harness.js"
    h.write_text(HARNESS, encoding="utf-8")
    p = subprocess.run([NODE, str(h), str(TEMI_DIR)], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def _r(results, name):
    r = results[name]
    assert "error" not in r, f"{name}: {r.get('error')}"
    return r


# ---------- 16.6 다시 듣기 (C2) ----------

def test_moving_reject_retries_once_then_shows_note(results):
    r = _r(results, "note_after_moving_reject")
    assert r["first"] == 1
    assert r["beforeRetry"] == 1                 # 2초 전에는 다시 시도하지 않는다
    assert r["noteWhileWaiting"] is None         # 곧 다시 들을 예정이면 안내 없음
    assert r["afterRetry"] == 2                  # 2초 뒤 한 번
    assert r["afterSecondReject"] == 2           # 또 거절되면 더 시도하지 않는다
    assert r["note"] == NOTE_TEXT                # 예전: 아무 안내 없이 멈춰 있었다
    assert r["afterSameState"] == 2
    assert r["afterTap"] == 3                    # 안내를 누르면 다시 듣는다
    assert r["noteAfterTap"] is None
    # 두 번 moving 으로 거절됐는데 화면은 이동 중이 아님 → 누를 때 멈춤으로 Android 의 이동 중 표시를 지우고 듣는다
    assert r["stopsBeforeTap"] == 0 and r["stopsAfterTap"] == 1
    assert r["order"] == ["stopMovement", "startListening"]
    assert r["failed"] == []                     # 그 멈춤의 failed stopped 는 서버에 보내지 않는다


def test_note_tap_does_not_stop_follow_or_plain_relisten(results):
    r = _r(results, "note_tap_keeps_follow")
    assert r["followStops"] == 0 and r["followListens"] == 3
    assert r["plainStops"] == 0 and r["plainListens"] == 1


def test_moving_reject_retry_accepted_shows_no_note(results):
    r = _r(results, "moving_reject_retry_accepted")
    assert r["listens"] == 2
    assert r["note"] is None


def test_not_ready_reject_shows_note(results):
    r = _r(results, "note_after_not_ready_reject")
    assert r["right"] is None                    # 잠깐의 틈에는 깜빡이지 않는다
    assert r["note"] == NOTE_TEXT


def test_auto_relisten_three_times_then_note(results):
    r = _r(results, "note_after_auto_relisten")
    assert r["notes"] == [None, None, None]      # 자동 다시 듣기 대기 중에는 안내 없음
    assert r["listens"] == 4                     # 처음 1 + 다시 듣기 3
    assert r["after"] == 4
    assert r["note"] == NOTE_TEXT


def test_note_does_not_flash_between_asr_and_reply(results):
    r = _r(results, "note_no_flash_after_asr")
    assert r["said"] == [{"text": "독서부터 할래"}]
    assert r["soon"] is None
    assert r["whileSpeaking"] is None


def test_note_hidden_while_speaking_moving_hidden_or_not_wanted(results):
    r = _r(results, "note_hidden_cases")
    assert r["speaking"] is None
    assert r["moving"] is None
    assert r["movingListens"] == 0               # 이동 중에는 듣기를 켜지 않는다 (wakeup 이 goTo 를 취소)
    assert r["hidden"] is None
    assert r["notWanted"] is None


def test_move_timeout_stops_bridge_and_reports_once(results):
    r = _r(results, "timeout_stops_bridge")
    assert r["stopsBefore"] == 0
    assert r["stops"] == 1                       # Android 의 이동 중 표시(movingToKey)가 남지 않게
    assert r["failed"] == [{"location": "here", "reason": "timeout"}]   # failed stopped 를 또 보내지 않는다
    assert r["listens"] == 1
    assert r["later"][-1] == {"location": "toy_box2", "reason": "stopped"}
    assert len(r["later"]) == 2


def test_deferred_move_timeout_does_not_stop_bridge(results):
    r = _r(results, "timeout_deferred_does_not_stop")
    assert r["stops"] == 0
    assert r["failed"] == [{"location": "toy_box2", "reason": "timeout"}]


def test_backoff_does_not_block_listening_for_a_minute(results):
    r = _r(results, "backoff_does_not_block_listening")
    assert r["backoffs"] == 1
    assert r["during"] == r["before"]            # 물러나는 동안은 듣지 않는다
    assert r["after"] == r["before"] + 1         # 예전: 60초 동안 '이동 중'으로 남아 듣지 않았다
    assert r["failed"] == []                     # 예전: 60초 뒤 robot_failed timeout
    assert r["arrived"] == []


# ---------- 16.3 안전 단어 (I4) ----------

def test_word_prompt_shows_band_and_listens_without_tts(results):
    r = _r(results, "word_prompt_listens_and_band")
    assert r["listens"] == r["before"] + 1       # 서버 dialog.listening 이 꺼져 있어도 두 번째 말을 듣는다
    assert r["band"] and "살려주세요" in r["band"] and "한 번 더" in r["band"]
    assert "word-on" in r["cls"]
    assert r["hint"] is True                     # 띠가 떠 있는 동안 작은 확인 문구는 겹쳐 보이지 않는다
    assert r["speaks"] == 0                      # 크게 말하지 않는다 (4.8)
    assert r["bandAfter"] is None                # 20초 뒤 스스로 내린다
    assert "word-on" not in r["clsAfter"]
    assert r["stopsListening"] >= 1
    assert r["hintAfter"] is False               # 60초 안에는 작은 확인 문구가 남는다 (2회째가 아직 유효)


def test_word_prompt_uses_server_clock(results):
    r = _r(results, "word_prompt_clock_skew")
    assert r["ahead"] is True and r["aheadListens"] == 1
    assert r["behind"] is True
    assert r["behindAfter"] is None


def test_word_prompt_cleared_by_server_and_no_listen_while_moving(results):
    r = _r(results, "word_prompt_cleared_and_moving")
    assert r["cleared"]["band"] is None
    assert r["cleared"]["stops"] >= 1
    assert r["movingBand"] is True
    assert r["movingListens"] == 0               # 이동은 멈추지 않고, 이동 중에는 듣지 않는다
    assert r["movingStops"] == 0


def test_word_prompt_restarts_listening_after_relisten_gave_up(results):
    r = _r(results, "word_prompt_resets_hold")
    assert r["after"] == r["before"] + 1


def test_person_sensor_sent_on_change_and_reconnect(results):
    r = _r(results, "person_sensor_cmd")
    assert r["off"] == [{"available": False}]
    assert r["on"] == [{"available": False}, {"available": True}]
    assert r["detected"] == 1                    # 사람이 보일 때만 귀가 맞이 (지금처럼)
    assert r["again"] == [{"available": False}, {"available": True}, {"available": True}]
    assert r["unknown"] == []


def test_person_sensor_resent_when_server_value_differs(results):
    r = _r(results, "person_sensor_resync")
    assert r["first"] == 1 and r["same"] == 1
    assert r["mismatch"] == [{"available": False}, {"available": False}]
    assert r["throttled"] == 2                   # 10초 안에는 한 번만 다시 보낸다
    assert r["later"] == 3
    assert r["unknown"] == []


def test_queued_bridge_events_are_processed_at_start(results):
    r = _r(results, "event_queue_drained")
    assert r["sensor"] == [{"available": False}]
    assert r["wake"] == []                       # 지난 순간의 소식은 다시 틀지 않는다
    assert r["arrived"] == []
    assert r["left"] == 0
    assert r["plain"] == []


# ---------- 16.4 날 봐 (K2) ----------

def test_wake_event_sends_wake_heard(results):
    r = _r(results, "wake_to_wake_heard")
    assert r["sent"] == [{"direction": 135}, {"direction": 90}]


def test_look_turn_calls_lookAt_and_falls_back_to_look(results):
    r = _r(results, "look_turn_uses_lookAt")
    assert r["a"] == {"lookAt": [[-120]], "look": 0}
    assert r["b"] == {"lookAt": 1, "look": 2}
    assert r["old"] == {"look": 1}
    assert r["nobridge"] == []


def test_look_turn_holds_listening_until_turned(results):
    r = _r(results, "look_turn_holds_listening")
    assert r["during"] == 0
    assert r["noteDuring"] is None
    assert r["afterEvent"] == 1
    assert r["before"] == 0
    assert r["afterTimeout"] == 1


# ---------- 리뷰 뒤 보강: 서버 방송 순서(state → say → robot)와 듣기 ----------

def test_look_reply_does_not_start_listening_before_turning(results):
    r = _r(results, "reply_does_not_wake_before_look")
    # 예전: startListening → stopListening → speak → lookAt (듣기를 켜면 Temi 가 방금 시작한 회전을 멈출 수 있다)
    assert r["order"] == ["speak", "lookAt"]
    assert r["afterTts"] == 0                    # 말이 끝나도 도는 중에는 듣지 않는다
    assert r["afterWatching"] == 1               # 다 돌면 다시 듣는다


def test_reply_does_not_start_listening_before_speaking(results):
    r = _r(results, "reply_does_not_wake_before_speaking")
    assert r["lookOrder"] == ["speak", "look"]
    assert r["plainOrder"] == ["speak"]          # 예전: 대답마다 startListening → stopListening 이 먼저 나갔다
    assert r["plainAfterTts"] == ["startListening"]   # 말이 끝나면 한 번만 다시 듣는다


def test_reply_wait_ends_after_a_moment_without_note_flash(results):
    r = _r(results, "reply_wait_times_out")
    assert r["early"] == 0                       # 대답을 기다리는 1.5초 동안은 듣기를 새로 켜지 않는다
    assert r["noteEarly"] is None                # 그 사이 안내 문구가 깜빡이지 않는다
    assert r["late"] == 1                        # 대답이 늦으면(LLM 생각 중) 다시 듣는다
    assert r["noteLate"] is None
    assert r["emptyRestart"] == 1 and r["emptySaid"] == 0   # 빈 인식 결과는 보낸 말이 없으니 기다리지 않는다


def test_word_prompt_listens_right_after_first_safety_word(results):
    r = _r(results, "reply_wait_skipped_for_word_prompt")
    assert r["restarted"] == 1                   # 1회째에는 TTS 대답이 없다 → 바로 두 번째 말을 듣는다
    assert r["band"] is True and r["speaks"] == 0


def test_note_hides_as_soon_as_temi_speaks(results):
    r = _r(results, "note_hides_when_temi_starts_speaking")
    assert r["before"] == NOTE_TEXT
    assert r["rightAfterSay"] is None            # 예전: 말이 끝날 때(tts_done)까지 안내가 그대로 떠 있었다
    assert r["whileSpeaking"] is None
    assert r["afterTts"] == 1 and r["noteAfterTts"] is None


def test_late_stop_echo_after_next_goto_is_swallowed_and_keeps_timeout(results):
    r = _r(results, "timeout_next_goto_then_late_echo")
    assert r["rightAfter"] == [{"location": "toy_box1", "reason": "timeout"}]   # 늦은 메아리를 서버에 또 보내지 않는다
    assert r["listensWhileMoving"] == 0          # 새 이동의 '이동 중' 표시가 지워지지 않는다
    assert r["after61"] == [{"location": "toy_box1", "reason": "timeout"}, {"location": "toy_box2", "reason": "timeout"}]
    assert r["stops"] == 2
    assert r["echoFirst"] == r["after61"]        # 메아리가 먼저 오는 보통 순서도 같다


def test_stop_of_new_move_to_same_place_is_reported(results):
    r = _r(results, "timeout_same_goto_reports_stop")
    assert r["failed"] == [{"location": "toy_box1", "reason": "timeout"}, {"location": "toy_box1", "reason": "stopped"}]


def test_event_for_other_location_does_not_clear_current_move(results):
    r = _r(results, "stale_location_event_keeps_pending")
    assert r["forwarded"] == [{"location": "toy_box1", "reason": "abort"}]      # 서버에는 그대로 알린다 (서버가 지난 곳으로 거른다)
    assert r["listensWhileMoving"] == 0
    assert r["failed"][-1] == {"location": "toy_box2", "reason": "timeout"}     # 예전: 시간 초과 타이머가 사라져 보고가 없었다
    assert len(r["failed"]) == 2
    assert r["sameListens"] == 1 and r["sameArrived"] == [{"location": "toy_box2"}] and r["sameFailed"] == []
    assert r["nolocFailed"] == [{"location": "toy_box2", "reason": "abort"}]    # 위치 없는 소식은 지금 이동의 것으로 본다


# ---------- 16.8 진단 기록 ----------

def test_client_log_covers_bridge_events_without_child_words(results):
    r = _r(results, "client_log_events")
    kinds = r["kinds"]
    for k in ("listen_start", "listen_state", "wake", "app_state", "tts_done", "robot", "arrived", "failed"):
        assert k in kinds, (k, kinds)
    by_kind = {l["kind"]: l["data"] for l in r["logs"]}
    assert by_kind["listen_state"]["on"] is False and by_kind["listen_state"]["reason"] == "moving"
    assert by_kind["wake"]["direction"] == 30
    assert by_kind["tts_done"]["status"] == "completed"
    assert by_kind["robot"]["action"] == "goto" and by_kind["robot"]["location"] == "toy_box2"
    assert by_kind["failed"] == {"location": "here", "reason": "abort"}
    assert "비밀" not in r["text"]                # 아이가 한 말은 기록에 싣지 않는다 (child_say 는 서버가 따로 남긴다)
    for l in r["logs"]:
        assert isinstance(l["kind"], str) and isinstance(l["data"], dict)
        assert len(json.dumps(l["data"], ensure_ascii=False)) <= 500


def test_client_log_is_rate_limited(results):
    r = _r(results, "client_log_rate_limit")
    assert r["burst"] == 5                       # 초당 5개까지, 넘으면 버린다
    assert r["heard"] == 20
    assert r["after"] == 6
    assert r["last"]["data"].get("dropped") == 15


def test_client_log_only_from_robot_and_when_connected(results):
    r = _r(results, "client_log_needs_bridge")
    assert r["laptop"] == 0
    assert r["offline"] == 0
    assert r["offlineWake"] == 1


def test_client_log_keeps_look_turn_diagnostics(results):
    r = _r(results, "client_log_look_state")
    assert r["logs"] == [{"kind": "look_state", "data": {"status": "watching", "deg": 120, "turned": 4.5, "early_abort": True}}]


# ---------- 16.2 퀘스트 제안 (K8) ----------

def test_quest_offer_marks_card_and_shows_answer_buttons(results):
    r = _r(results, "quest_offer_badge")
    assert r["toy"] is True and r["book"] is False and r["count"] == 1
    assert r["yes"] is True and r["no"] is True and r["labels"] is True
    assert r["saysOffer"] is True and r["choicesOff"] is True
    assert r["nextBook"] is True and r["nextToy"] is False
    assert r["call"] is False and r["none"] is False
    assert r["selectedKeepsOrder"] is True       # 고른 순서 표시와 함께 보인다
    # 제안이 떠 있으면 「시작」(순서 1번을 시작)을 같이 띄우지 않는다 — 제안한 퀘스트와 다른 것이 시작될 수 있다
    assert r["startWithOffer"] is False
    assert r["startWithoutOffer"] is True and r["startWithCallOffer"] is True


def test_mock_presets_for_quest_offer_and_word_band(results):
    r = _r(results, "mock_presets")
    assert r["hasY"] and r["hasM"]
    assert r["y"]["phase"] == "quest_select"
    assert r["y"]["offer"]["kind"] == "quest" and r["y"]["offer"]["quest_id"] == "q_toy"
    assert r["y"]["cmds"] == [["offer_answer", True, "응, 그거 할래"], ["offer_answer", False, "다른 거 할래"]]
    assert r["declined"]["quest_id"] == "q_book" and r["declined"]["declined"] == ["q_toy"]
    assert r["started"] == {"phase": "quest_running", "active": "q_book", "offer": None}
    assert r["m"]["until"] and r["m"]["hits"] == 1 and r["m"]["overlay"] is None


# ---------- 브리지 계약 (Android 소스 글자 확인 — 실기기·빌드 없이) ----------

def test_android_bridge_exposes_lookAt_and_new_events():
    bridge = (ANDROID_SRC / "TemiBridge.java").read_text(encoding="utf-8")
    ctrl = (ANDROID_SRC / "TemiController.java").read_text(encoding="utf-8")
    assert "public void lookAt(int deg)" in bridge
    # 0.5 에서 lookAt·wake 가 들어왔다. 0.6(배터리, SPEC 23.3) 이후 판도 같은 계약을 지킨다
    assert any(f"temi-quest-shell/0.{minor}" in bridge for minor in range(5, 10))
    assert "Robot.WakeupWordListener" in ctrl and "OnMovementStatusChangedListener" in ctrl
    assert 'obj("wake")' in ctrl and '"direction"' in ctrl and '"yaw"' in ctrl
    assert '.put("by", "position")' in ctrl


def test_android_lookat_logs_early_abort_and_turned_angle():
    """lookAt 의 회전이 직후에 끊겼는지(앞선 회전이 없었는데 온 abort)·실제로 몇 도 돌았는지를 look_state 로 알린다 (다음 실기기 시험에서 확인)."""
    ctrl = (ANDROID_SRC / "TemiController.java").read_text(encoding="utf-8")
    assert "lastTurnByAt" in ctrl                # 앞선 회전이 있었는지
    assert '.put("early_abort", true)' in ctrl
    assert '.put("turned",' in ctrl
