"""화면 시험 — 부모 방향 조작·Temi에게 전화 걸기·현관 경계 전화 (SPEC 26, 팀 확정 전 반영안 · 실기기 미검증).

test_web_charge_battery.py 의 가짜 DOM·가짜 시계를 빌려 화면 JS 를 node 의 vm 안에서 돌린다. node 가 없으면 건너뛴다.
- web/parent/drive.js + app.js: 누르는 동안 200 ms 마다 보내고 모든 길(손 뗌·취소·잡기 잃음·초점 잃음·가려짐·화면 떠남·연결 종료·끊김·서버가 끝냄)에서
  멈춤을 보낸다, 누르는 동안 상태로 다시 그리지 않는다, 옛 앱·로봇 없음이면 버튼을 끄고 까닭을 보인다.
- web/parent/temi_call.js + app.js: 버튼이 나오는 때, 거절 까닭, 걸리기 전에는 걸었다고 하지 않음, 현관 경계 전화가 카드를 덮지 않음.
- web/temi/app.js: 번호·멈춤·끊김·goto 와 겹침·가려짐·옛 브리지, 말이 끝난 뒤 걸기, 세션 없이 돌아온 통화.
"""
import json
import re
import shutil
import subprocess

import pytest

from tests.test_temi_client_feedback import HARNESS as TEMI_HARNESS
from tests.test_temi_client_feedback import TEMI_DIR
from tests.test_web_charge_battery import HARNESS as CHARGE_HARNESS
from tests.test_web_charge_battery import WEB

NODE = shutil.which("node")
_MARK = "/* ---------- 상태 견본 ---------- */"

PARENT = r"""
const S = {};
const BRIDGE = { version: 'temi-quest-shell/0.7 sdk/0.10.80', drive: true, call: true };
function state(extra, robot) {
  return Object.assign({ day: '2026-12-18', now: '18:42', now_iso: iso(T0), child: { name: '지우', age_band: 'lower' }, phase: 'quest_select', overlay: null,
    score: { today: 30, goal: 60, reward: '게임 20분' }, quests: [], toys: [], parent: { eta: '19:00', delay_min: 0, notifications: [], messages: [], approvals: [] },
    safety: { visitor: null, emergency: { active: false } }, dialog: { temi_says: '안녕' }, log: [], call: { status: 'none' },
    robot: Object.assign({ location: 'living', moving_to: null, remote_connected: true, bridge: BRIDGE, drive: { on: false, why: null } }, robot || {}) }, extra || {});
}
function app(opts) {
  opts = opts || {};
  let env = { noSync: !!opts.noSync };
  const dom = makeDom(), clock = makeClock();
  const fetched = [], sent = [], cbs = {}, win = {};
  const OFF = opts.off == null ? 777000 : opts.off;        // 서버 시계 - 휴대폰 시계
  const client = { role: 'parent', cmd(name, payload) {
      sent.push([name, plain(payload || {})]);
      if (name === 'drive_sync' && !env.noSync && cbs.robot) cbs.robot({ type: 'robot', action: 'drive_sync', id: payload.id, t: payload.t, at: payload.t + OFF });
    }, onState(h) { cbs.state = h; return client; },
    onEvent(h) { cbs.event = h; return client; }, onStatus(h) { cbs.status = h; return client; }, onRobot(h) { cbs.robot = h; return client; }, onClock() { return client; } };
  const ctx = baseCtx(dom, clock, { TemiQuestClient: { connect: () => client }, Image: function () {},
    addEventListener(t, f) { (win[t] = win[t] || []).push(f); },
    fetch: (url, o) => { fetched.push(JSON.parse(o.body)); return Promise.resolve(opts.reply || { ok: true, status: 200, json: () => Promise.resolve({ ok: true }) }); } });
  ctx.location.search = opts.search || '';
  ['shared/room_air.js', 'parent/room_air.js', 'shared/battery.js', 'parent/charge.js', 'parent/door_visitor.js', 'parent/drive.js', 'parent/temi_call.js', 'parent/app.js']
    .forEach((f) => vm.runInContext(read(f), ctx, { filename: f }));
  const captured = [];
  const btn = (dir, more) => Object.assign({ disabled: false, getAttribute: () => dir, classList: { add() {}, remove() {} }, setPointerCapture(id) { captured.push(id); } }, more || {});
  const fire = (type, ev) => (dom.docListeners[type] || []).forEach((f) => f(Object.assign({ target: { closest: () => null }, preventDefault() { ev.prevented = true; } }, ev)));
  const on = (b) => ({ closest: (sel) => (sel === '[data-drive]' ? b : null) });
  env = { noSync: !!opts.noSync, robot: (m) => cbs.robot(m), clock, sent, fetched, captured, ctx, dom, btn, fire, on,
    state: (s) => cbs.state(s), status: (s) => cbs.status(s), event: (e) => cbs.event(e), win: (t) => (win[t] || []).forEach((f) => f({})),
    screen: () => dom.get('#screen').innerHTML, toast: () => dom.get('#toast').innerHTML,
    click: (act, arg) => fire('click', { target: { closest: () => ({ disabled: false, dataset: { act, arg } }) } }),
    drives: () => sent.filter((x) => x[0] === 'remote_drive').map((x) => x[1]),
    down: (dir, id) => { const e = { target: on(btn(dir)), pointerId: id || 1, button: 0 }; fire('pointerdown', e); return e; } };
  if (opts.search == null) { cbs.status('connected'); env.state(state()); env.click('go', 'remote'); sent.length = 0; }
  return env;
}
const dirs = (e) => e.drives().map((d) => d.dir);

S.hold = () => {
  const e = app();
  const ev = e.down('forward', 7);
  e.clock.advance(650);
  const during = plain(e.drives());
  e.fire('pointerup', { pointerId: 99 });                 // 다른 손가락
  e.clock.advance(200);
  const other = dirs(e).length;
  e.fire('pointerup', { pointerId: 7 });
  const after = plain(e.drives());
  e.clock.advance(1000);
  return { during, other, after, quiet: dirs(e).length, captured: e.captured, prevented: !!ev.prevented };
};
S.second_press_new_hold = () => {
  const e = app();
  e.down('left', 1); e.fire('pointerup', { pointerId: 1 });
  e.down('back', 2); e.fire('pointerup', { pointerId: 2 });
  return plain(e.drives());
};
/* 멈추는 길마다: 누르고 → 그 일 → 마지막이 stop 이고 더 보내지 않는다 */
S.every_stop = () => {
  const ways = {
    pointercancel: (e) => e.fire('pointercancel', { pointerId: 1 }),
    lostpointercapture: (e) => e.fire('lostpointercapture', { pointerId: 1 }),
    blur: (e) => e.win('blur'),
    pagehide: (e) => e.win('pagehide'),
    hidden: (e) => { e.dom.document.hidden = true; e.fire('visibilitychange', {}); },
    leave_screen: (e) => e.click('back'),
    remote_off: (e) => e.click('remoteOff'),
    disconnect: (e) => e.status('disconnected'),
    emergency: (e) => e.state(state({ overlay: 'emergency' })),
    remote_dropped: (e) => e.state(state(null, { remote_connected: false })),
    old_bridge: (e) => e.state(state(null, { bridge: { version: '0.6', drive: false } })),
    other_screen: (e) => e.state(state({ call: { status: 'ringing', with: '엄마' } })),
    redraw: (e) => e.click('remoteChat'),
    server_move: (e) => { e.state(state(null, { drive: { on: true } })); e.state(state(null, { drive: { on: false, why: 'move' } })); },
    server_temi: (e) => { e.state(state(null, { drive: { on: true } })); e.state(state(null, { drive: { on: false, why: 'temi' } })); },
  };
  const out = {};
  Object.keys(ways).forEach((k) => {
    const e = app();
    e.down('forward', 1); e.clock.advance(250);
    ways[k](e);
    const d = dirs(e), n = d.length;
    e.clock.advance(1000);
    const names = e.sent.map((x) => x[0]);
    out[k] = { last: d[n - 1], stops: d.filter((x) => x === 'stop').length, more: dirs(e).length - n,
      offAfterStop: names.indexOf('remote_connect') < 0 || names.lastIndexOf('remote_drive') < names.indexOf('remote_connect') };
  });
  return out;
};
S.server_hiccup_keeps_holding = () => {
  const e = app();
  e.down('forward', 1);
  e.state(state(null, { drive: { on: true } }));
  e.state(state(null, { drive: { on: false, why: 'timeout' } }));
  e.clock.advance(400);
  return dirs(e);
};
S.no_redraw_while_held = () => {
  const e = app();
  const before = e.screen();
  e.down('forward', 1);
  e.state(state({ dialog: { temi_says: 'x' } }, { location: 'entrance', drive: { on: true } }));
  e.clock.advance(5000);
  const during = e.screen() === before;
  e.fire('pointerup', { pointerId: 1 });
  e.clock.advance(10);
  return { during, after: e.screen() !== before && e.screen().indexOf('현관') >= 0 };
};
S.pad_states = () => {
  const P = loadPure(['parent/drive.js']).ParentDrive;
  const all = { ok: state(), old: state(null, { bridge: { version: 'temi-quest-shell/0.6 sdk/0.10.80', drive: false } }), none: state(null, { bridge: null }),
    off: state(null, { remote_connected: false }), emergency: state({ overlay: 'emergency' }), call: state({ call: { native: { state: 'connected' } } }),
    oldServer: { robot: { remote_connected: true } }, moved: state(null, { drive: { on: false, why: 'move' } }) };
  const out = {};
  Object.keys(all).forEach((k) => { out[k] = { pad: P.pad(all[k]), note: P.noteText(all[k]) }; });
  return out;
};
S.blocked_press_sends_nothing = () => {
  const e = app();
  e.state(state(null, { bridge: { version: '0.6', drive: false } }));
  e.down('forward', 1);
  e.clock.advance(500);
  const old = dirs(e).length;
  e.state(state()); e.status('disconnected');
  e.down('forward', 2);
  return { old, offline: dirs(e).length, right: (() => { const x = app(); x.fire('pointerdown', { target: x.on(x.btn('forward')), pointerId: 1, button: 2 }); return dirs(x).length; })() };
};
/* 리뷰 반영 (SPEC 26.5) */
S.server_time = () => {
  const e = app();
  e.down('forward', 1); e.clock.advance(1000); e.fire('pointerup', { pointerId: 1 });
  const ds = e.drives();
  return { lag: ds.filter((d) => d.dir !== 'stop').map((d, i) => d.at - 777000 - T0 - i * 200), stopHasAt: 'at' in ds[ds.length - 1],
    syncs: e.sent.filter((x) => x[0] === 'drive_sync').length };
};
S.sync_choice = () => {
  const e = app({ noSync: true });
  e.down('forward', 1);
  const before = dirs(e).length, toast = e.toast();
  const reply = (over) => { const q = e.sent.filter((x) => x[0] === 'drive_sync').pop()[1]; e.robot(Object.assign({ type: 'robot', action: 'drive_sync', id: q.id, t: q.t, at: q.t + 5000 }, over || {})); };
  reply({ id: 'someone-else' });
  e.down('forward', 2);
  const stranger = dirs(e).length;
  e.clock.advance(2000); reply({ at: T0 + 2000 + 5000 });      // 왕복 2초짜리 답(오차가 크다)이라도 없는 것보다 낫다
  const at = () => { e.down('forward', 3); e.fire('pointerup', { pointerId: 3 }); const d = e.drives().filter((x) => x.dir !== 'stop').pop(); return d.at - e.clock.now(); };
  const slow = at();
  e.clock.advance(50); reply({ t: e.clock.now() - 50, at: e.clock.now() - 25 + 5000 });
  const good = at();
  e.clock.advance(3000); reply({ t: e.clock.now() - 3000, at: e.clock.now() + 5000 });      // 막혔다 풀린 늦은 답이 좋은 값을 덮지 않는다
  return { before, toast, stranger, slow, good, kept: at() };
};
S.left_button_released_while_right_is_down = () => {
  const e = app();
  e.down('forward', 1);
  e.fire('pointermove', { pointerId: 1, buttons: 3 });          // 오른쪽 버튼도 누름
  e.fire('pointermove', { pointerId: 9, buttons: 0 });          // 다른 포인터
  e.clock.advance(250);
  const held = dirs(e);
  e.fire('pointermove', { pointerId: 1, buttons: 2 });          // 왼쪽만 뗌 — pointerup 은 오지 않는다
  e.clock.advance(1000);
  return { held, after: dirs(e) };
};
S.other_phone = () => {
  const e = app();
  const busy = state(null, { drive: { on: true, why: null, client: 'other-phone' } });
  e.down('left', 1);
  e.state(busy);
  const pressed = dirs(e);
  e.clock.advance(1000);
  const screen = e.screen();
  e.down('left', 2);
  const own = app();
  own.down('left', 1);
  own.state(state(null, { drive: { on: true, why: null, client: own.drives()[0].client } }));
  own.clock.advance(250);
  return { pressed, screen, again: dirs(e).length, own: dirs(own) };
};
S.safety_pad = () => {
  const P = loadPure(['parent/drive.js']).ParentDrive;
  return [state({ overlay: 'danger_door' }), state({ overlay: 'safety_hold' }), state({ safety: { safety_mode: true } })].map((s) => [P.noteText(s), P.pad(s)]);
};
S.cancelled_call = () => {
  const T = loadPure(['parent/temi_call.js']).ParentTemiCall;
  const e = app();
  e.state(state({ call: { status: 'ended', by: 'parent', outcome: null, native: null } })); e.click('go', 'call');
  return { screen: e.screen(), finished: T.overText({ status: 'ended', by: 'parent', native: { state: 'ended' } }), child: T.overText({ status: 'ended', by: 'child' }) };
};
S.keyboard = () => {
  const e = app();
  const t = e.on(e.btn('right'));
  e.fire('keydown', { key: ' ', target: t }); e.fire('keydown', { key: ' ', repeat: true, target: t });
  e.clock.advance(250);
  e.fire('keyup', { key: ' ', target: t });
  const menu = { target: t }; e.fire('contextmenu', menu);
  return { dirs: dirs(e), holds: e.drives().map((d) => d.hold), menu: !!menu.prevented };
};

/* ---------- 통화 ---------- */
S.call_views = () => {
  const e = app();
  const show = (call) => { e.state(state({ call })); e.click('go', 'call'); return e.screen(); };
  return { idle: show({ status: 'none' }), ended: show({ status: 'ended' }),
    asked: show({ status: 'ringing', with: '엄마', by: 'parent', chain: ['엄마'], attempt: 1 }),
    dialing: show({ status: 'ringing', with: '엄마', by: 'parent', chain: ['엄마'], attempt: 1, native: { state: 'dialing', attempt: 1 } }),
    connected: show({ status: 'connected', with: '엄마', by: 'parent', attempt: 1, native: { state: 'connected', attempt: 1 } }),
    failed: show({ status: 'ended', by: 'parent', outcome: { result: 'failed', text: '연락처 <없음>' } }),
    child: show({ status: 'ringing', with: '엄마', by: 'child', chain: ['엄마', '아빠'] }), auto: show({ status: 'ringing', with: '엄마', auto: true, by: 'auto', chain: ['엄마'] }) };
};
S.call_button = async () => {
  const ok = app();
  ok.click('callTemi'); await tick(); await tick(); await tick();
  const no = app({ reply: { ok: false, status: 400, json: () => Promise.resolve({ detail: '실제 통화를 걸 수 없어요 — 로봇 Temi 화면이 서버에 연결돼 있지 않아요' }) } });
  no.click('callTemi'); await tick(); await tick(); await tick(); await tick();
  return { fetched: ok.fetched, okToast: ok.toast(), noToast: no.toast() };
};
S.door_call_keeps_card = () => {
  const v = (call) => ({ step: 'alert', approval_id: 'a', call });
  const e = app();
  e.click('back');
  const call = { status: 'ringing', with: '엄마', by: 'door_alert', chain: ['엄마'], attempt: 1 };
  e.state(state({ call, safety: { visitor: v({ state: 'dialing' }) } }));
  e.event({ kind: 'call', status: 'ringing', by: 'door_alert' });
  const home = e.screen();
  const T = loadPure(['parent/temi_call.js']).ParentTemiCall;
  const line = (plan, c) => T.alertText({ call: c || {} }, v(plan));
  return { home, lines: { waiting: line({ state: 'waiting' }), asked: line({ state: 'dialing' }, call), ringing: line({ state: 'dialing' }, Object.assign({}, call, { native: { state: 'dialing' } })),
    connected: line({ state: 'dialing' }, { status: 'connected' }), failed: line({ state: 'failed', text: 'T' }), missed: line({ state: 'missed', text: 'M' }),
    practice: line({ state: 'practice', text: 'W' }), old: T.alertText({}, { step: 'alert' }) } };
};
S.mock = async () => {
  const e = app({ search: '?mock=1&screen=remote' });
  const ready = e.screen();
  e.down('forward', 1);
  const on = e.ctx.ParentApp.state.robot.drive.on;
  e.fire('pointerup', { pointerId: 1 });
  const off = e.ctx.ParentApp.state.robot.drive.on;
  const old = app({ search: '?mock=1&screen=remote&preset=drive_old' }).screen();
  const asked = app({ search: '?mock=1&screen=call&preset=call_asked' }).screen();
  const failed = app({ search: '?mock=1&screen=call&preset=call_failed' }).screen();
  return { ready, on, off, old, asked, failed };
};
S.call_screen_temi = () => {
  const T = loadPure(['temi/screens/common.js', 'temi/screens/call.js']).TemiScreens;
  const r = (call) => T.call.render(state({ call }), { ringKey: '' }).html;
  return { asked: r({ status: 'ringing', by: 'parent', with: '엄마', attempt: 1 }), dialing: r({ status: 'ringing', by: 'door_alert', with: '엄마', attempt: 1, native: { state: 'dialing', attempt: 1 } }),
    child: r({ status: 'ringing', by: 'child', with: '엄마', chain: ['엄마', '아빠'] }) };
};
(async () => {
  const out = {};
  for (const k of Object.keys(S)) { try { out[k] = await S[k](); } catch (err) { out[k] = { error: String(err && err.stack || err) }; } }
  process.stdout.write(JSON.stringify(out));
})();
"""

TEMI = r"""
const D = {};
function drv(opts) {
  opts = opts || {};
  const env = makeEnv(Object.assign({ connected: false }, opts));
  return env;
}
/* HARNESS 의 가짜 브리지에는 drive 가 없다 → 만들 때 넣는다 (version 도 0.7) */
const _makeEnv = makeEnv;
makeEnv = function (opts) {
  opts = opts || {};
  const env = _makeEnv(Object.assign({}, opts, { connected: false }));
  if (env.bridge && !opts.oldBridge) {
    env.bridge.drive = (d) => { env.calls.push(['drive', d]); };
    env.bridge.driveStop = () => { env.calls.push(['driveStop']); };
    env.bridge.version = () => 'temi-quest-shell/0.7 sdk/0.10.80';
  }
  if (env.bridge && opts.startCall) env.bridge.startCall = (c, w) => { env.calls.push(['startCall', c, w]); return JSON.stringify(opts.startCall); };
  env.answerSync = (over) => env.sentOf('drive_sync').slice(-1).forEach((q) => env.robot(Object.assign({ action: 'drive_sync', id: q.id, t: q.t, at: env.now() + OFF }, over || {})));
  const status = env.status;
  env.status = (s) => { status(s); if (s === 'connected' && !opts.noSync) env.answerSync(); };
  if (opts.connected !== false) env.status('connected');
  return env;
};
const OFF = 4321000;              // 서버 시계 - 로봇 시계
const moves = (env) => env.calls.filter((c) => ['drive', 'driveStop', 'goTo', 'stopMovement'].indexOf(c[0]) >= 0).map((c) => c.join(':'));
const drive = (env, seq, dir, age) => env.robot({ action: 'drive', seq, dir: dir || 'forward', at: env.now() + OFF - (age || 0) });

D.basic = () => {
  const env = makeEnv();
  env.state(st({}, false));
  drive(env, 1); drive(env, 2, 'left'); env.robot({ action: 'drive_stop', seq: 3 });
  drive(env, 2); drive(env, 3);                                   // 멈춤 뒤에 늦게 온 것
  const late = moves(env);
  drive(env, 4);
  return { late, again: moves(env).slice(-1), logs: env.sentOf('client_log').filter((l) => l.kind === 'robot').length };
};
D.stop_first = () => { const env = makeEnv(); env.robot({ action: 'drive_stop', seq: 5 }); drive(env, 4); return moves(env); };
D.disconnect = () => {
  const env = makeEnv();
  drive(env, 8);
  env.status('disconnected');
  const stopped = moves(env);
  env.status('connected');
  drive(env, 1);                                                  // 서버가 다시 켜져 번호가 1부터
  return { stopped, after: moves(env).slice(-1) };
};
D.goto_then_drive = () => {
  const env = makeEnv();
  env.robot({ action: 'goto', location: 'living' });
  drive(env, 1);
  env.temi({ type: 'failed', location: 'living', reason: 'stopped' });   // 앱이 앞 이동을 멈추며 보냄
  env.advance(70000);                                                   // 앞 이동의 시간 초과도 없다
  return { moves: moves(env).slice(0, 2), failed: env.sentOf('robot_failed') };
};
D.drive_then_goto = () => {
  const env = makeEnv();
  env.state(st({}, true));
  drive(env, 1);
  env.robot({ action: 'drive_stop', seq: 2 });
  const before = env.count('startListening');
  env.state(st({ moving_to: 'living' }, true));
  env.robot({ action: 'goto', location: 'living' });
  env.temi({ type: 'drive_state', on: false, reason: 'move' });
  env.advance(1000);
  return { moves: moves(env), listensAround: env.count('startListening') - before, reports: env.sentOf('drive_report') };
};
D.no_listening_while_driving = () => {
  const env = makeEnv();
  env.state(st({}, true));
  const before = env.count('startListening');
  drive(env, 1);
  const stopped = env.count('stopListening');
  for (let i = 2; i < 12; i++) { env.advance(200); env.state(st({}, true)); drive(env, i); }
  const during = env.count('startListening');
  env.robot({ action: 'drive_stop', seq: 20 });
  env.advance(1000);
  return { before, stopped, during, after: env.count('startListening') };
};
D.silence = () => { const env = makeEnv(); drive(env, 1); env.advance(2000); return moves(env); };
D.old_bridge = () => {
  const env = makeEnv({ oldBridge: true });
  drive(env, 1); drive(env, 2);
  return { info: env.sentOf('bridge_info'), reports: env.sentOf('drive_report'), moves: moves(env) };
};
D.info = () => ({ robot: makeEnv().sentOf('bridge_info'), laptop: makeEnv({ bridge: false }).sentOf('bridge_info') });
D.hidden = () => {
  const env = makeEnv();
  drive(env, 1);
  env.temi({ type: 'app_state', state: 'hidden' });
  env.temi({ type: 'drive_state', on: false, reason: 'stopped' });
  drive(env, 2); drive(env, 3);
  return { moves: moves(env).filter((m) => m !== 'driveStop'), reports: env.sentOf('drive_report') };
};
D.native_reasons = () => ['released', 'move', 'watchdog', 'paused', 'not_ready', 'error'].map((reason) => {
  const env = makeEnv(); drive(env, 1); env.temi({ type: 'drive_state', on: false, reason });
  return [reason, env.sentOf('drive_report').map((r) => r.reason)];
});
D.laptop = () => { const env = makeEnv({ bridge: false }); drive(env, 1); env.robot({ action: 'drive_stop', seq: 2 }); return env.sentOf('drive_report'); };

/* 리뷰 반영 (SPEC 26.5): 로봇 Wi-Fi 가 8초 막혔다 풀려 밀린 명령이 멈춤보다 먼저 온다 */
D.stall_then_release = () => {
  const env = makeEnv();
  drive(env, 1); env.advance(200); drive(env, 2);
  env.advance(8000);
  const before = moves(env);
  for (let i = 0; i < 37; i++) drive(env, 3 + i, 'forward', 8000 - i * 200);
  env.robot({ action: 'drive_stop', seq: 40 });
  return { before, replayed: moves(env).slice(before.length).filter((m) => m !== 'driveStop'), reports: env.sentOf('drive_report') };
};
D.steady_delay = () => {
  const env = makeEnv();
  for (let i = 1; i <= 10; i++) { env.advance(200); drive(env, i, 'forward', 1200); }
  return { moves: moves(env).filter((m) => m !== 'driveStop'), reports: env.sentOf('drive_report') };
};
D.short_delay_is_fine = () => { const env = makeEnv(); drive(env, 1, 'left', 450); return moves(env); };
D.no_clock_no_motion = () => {
  const env = makeEnv({ noSync: true });
  drive(env, 1);
  const before = moves(env);
  env.answerSync({ id: 'other' }); drive(env, 2);
  const stranger = moves(env);
  env.answerSync(); drive(env, 3);
  env.robot({ action: 'drive', seq: 4, dir: 'left' });             // 보낸 시각이 없다
  return { before, stranger, after: moves(env) };
};
D.sync_again_while_driving = () => { const env = makeEnv(); for (let i = 1; i <= 11; i++) { drive(env, i); env.advance(200); } return env.sentOf('drive_sync').length; };

/* ---------- 통화 ---------- */
const CALL = { action: 'call', who: '엄마', slot: 'parent', contact: 'admin', attempt: 3, by: 'parent', say_first: true };
const ringing = (attempt, status) => st({}, false, { call: { status: status || 'ringing', attempt: attempt || 3, by: 'parent' } });
const OKCALL = { ok: true, session: 's9', name: 'x' };
D.call_after_speech = () => {
  const env = makeEnv({ startCall: OKCALL });
  env.state(ringing()); env.event({ kind: 'say', text: '엄마가 전화하고 싶대. 전화 걸게!' }); env.robot(CALL);
  const early = env.count('startCall');
  env.temi({ type: 'tts_done' });
  return { early, after: env.count('startCall'), native: env.sentOf('call_native') };
};
D.call_wait_is_bounded = () => {
  const env = makeEnv({ startCall: OKCALL });
  env.state(ringing()); env.event({ kind: 'say', text: '엄마가 전화하고 싶대. 전화 걸게!' }); env.robot(CALL);
  env.advance(6100);
  const n = env.count('startCall');
  env.temi({ type: 'tts_done' });
  return { n, again: env.count('startCall') };
};
D.call_cancelled_before_dialing = () => {
  const run = (after) => { const env = makeEnv({ startCall: OKCALL }); env.state(ringing()); env.event({ kind: 'say', text: 'x' }); env.robot(CALL); after(env); env.temi({ type: 'tts_done' }); env.advance(7000); return env.count('startCall'); };
  return [run((e) => e.state(ringing(3, 'ended'))), run((e) => e.state(ringing(4))), run((e) => e.status('disconnected'))];
};
D.call_not_placed_over_a_safety_screen = () => ['danger_door', 'safety_hold', 'mode'].map((what) => {
  const env = makeEnv({ startCall: OKCALL });
  env.state(ringing()); env.event({ kind: 'say', text: '엄마가 전화하고 싶대. 전화 걸게!' }); env.robot(CALL);
  const s = ringing();
  if (what === 'mode') s.safety.safety_mode = true; else s.overlay = what;
  env.state(s);
  env.temi({ type: 'tts_done' }); env.advance(7000);
  return { calls: env.count('startCall'), sent: env.sentOf('call_native') };
});
D.late_session_of_the_previous_call = () => {
  let reply = { ok: false, reason: 'no_session' };
  const env = makeEnv({ startCall: OKCALL });
  env.bridge.startCall = () => JSON.stringify(reply);
  env.state(ringing(3)); env.robot(CALL);
  env.advance(2000); env.state(ringing(3, 'ended'));
  reply = { ok: true, session: 'real4' };
  env.state(ringing(4)); env.robot(Object.assign({}, CALL, { attempt: 4 }));
  env.temi({ type: 'call_event', dir: 'outgoing', state: 'started', session: 'real4' });
  env.temi({ type: 'call_state', session: 'real4', state: 'STARTED' });
  env.advance(9000);
  return env.sentOf('call_native');
};
D.call_silent = () => { const env = makeEnv({ startCall: OKCALL }); env.state(ringing()); env.robot(CALL); return env.count('startCall'); };
D.late_session = () => {
  const run = (f) => { const env = makeEnv({ startCall: { ok: false, reason: 'no_session' } }); env.state(ringing()); env.robot(CALL); const right = env.sentOf('call_native').length; f(env); env.advance(9000); return { right, sent: env.sentOf('call_native') }; };
  return {
    none: run(() => {}),
    hidden: run((e) => { e.advance(3000); e.temi({ type: 'app_state', state: 'hidden' }); }),
    event: run((e) => { e.advance(2000); e.temi({ type: 'call_event', dir: 'outgoing', state: 'started', session: 'late1' }); e.temi({ type: 'call_state', session: 'late1', state: 'ENDED' }); }),
  };
};
D.call_failed = () => { const env = makeEnv({ startCall: { ok: false, reason: 'no_contact' } }); env.state(ringing()); env.robot(CALL); return env.sentOf('call_native'); };
D.laptop_call = () => { const env = makeEnv({ bridge: false }); env.robot(CALL); return env.sentOf('call_native'); };

const out = {};
Object.keys(D).forEach((k) => { try { out[k] = D[k](); } catch (err) { out[k] = { error: String(err && err.stack || err) }; } });
process.stdout.write(JSON.stringify(out));
"""


def _run(tmp, name, code, arg):
    if not NODE:
        pytest.skip("node 가 없어 화면 시험을 건너뜀")
    h = tmp / name
    h.write_text(code, encoding="utf-8")
    p = subprocess.run([NODE, str(h), str(arg)], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    out = json.loads(p.stdout)
    bad = {k: v["error"] for k, v in out.items() if isinstance(v, dict) and set(v) == {"error"}}
    assert not bad, "\n".join(f"{k}: {v}" for k, v in bad.items())
    return out


@pytest.fixture(scope="module")
def parent(tmp_path_factory):
    return _run(tmp_path_factory.mktemp("drive_parent"), "h.js", CHARGE_HARNESS.split(_MARK)[0] + PARENT, WEB)


@pytest.fixture(scope="module")
def temi(tmp_path_factory):
    head = TEMI_HARNESS.split("const S = {};")[0]
    assert "const env = {\n    advance, calls," in head
    head = head.replace("const env = {\n    advance, calls,", "const env = {\n    bridge, advance, calls,")      # 가짜 브리지에 메서드를 더하려고
    return _run(tmp_path_factory.mktemp("drive_temi"), "h.js", head + TEMI, TEMI_DIR)


# ================================================================ 부모 앱: 누르기
def test_holding_sends_every_200ms_and_release_sends_one_stop(parent):
    r = parent["hold"]
    assert [d["dir"] for d in r["during"]] == ["forward"] * 4                       # 바로 1번 + 650 ms 동안 3번
    assert [d["seq"] for d in r["after"]] == list(range(1, len(r["after"]) + 1)) and {d["hold"] for d in r["after"]} == {1}
    assert r["other"] == 5 and r["after"][-1]["dir"] == "stop" and r["quiet"] == len(r["after"])
    assert r["captured"] == [7] and r["prevented"] is True


def test_each_press_is_a_new_hold_with_growing_sequence(parent):
    r = parent["second_press_new_hold"]
    assert [(d["dir"], d["hold"], d["seq"]) for d in r] == [("left", 1, 1), ("stop", 1, 2), ("back", 2, 3), ("stop", 2, 4)]
    assert len({d["client"] for d in r}) == 1


def test_every_way_out_sends_stop_and_nothing_after(parent):
    for way, r in parent["every_stop"].items():
        assert r == {"last": "stop", "stops": 1, "more": 0, "offAfterStop": True}, way


def test_short_network_gap_keeps_the_hold(parent):
    assert parent["server_hiccup_keeps_holding"] == ["forward"] * 3


def test_screen_is_not_redrawn_while_holding(parent):
    assert parent["no_redraw_while_held"] == {"during": True, "after": True}


def test_pad_is_real_buttons_and_says_why_it_is_off(parent):
    r = parent["pad_states"]
    assert re.findall(r'data-drive="(\w+)" aria-label="([^"]+)"', r["ok"]["pad"]) == [
        ("forward", "앞으로 가기"), ("left", "왼쪽으로 돌기"), ("right", "오른쪽으로 돌기"), ("back", "뒤로 가기")]
    assert r["ok"]["pad"].count("<button") == 4 and "disabled" not in r["ok"]["pad"] and "누르는 동안만" in r["ok"]["note"]
    assert "업데이트해야" in r["old"]["note"] and "0.6" in r["old"]["note"]
    assert "연결돼 있지 않아서" in r["none"]["note"] and "연결돼 있지 않아서" in r["oldServer"]["note"]
    assert "긴급" in r["emergency"]["note"] and "원격 연결" in r["off"]["note"] and "temi 앱" in r["call"]["note"]
    for k in ("old", "none", "off", "emergency", "call", "oldServer"):
        assert r[k]["pad"].count(" disabled>") == 4, k
    assert "다른 이동" in r["moved"]["note"] and "disabled" not in r["moved"]["pad"]


def test_blocked_or_offline_press_sends_nothing(parent):
    assert parent["blocked_press_sends_nothing"] == {"old": 0, "offline": 0, "right": 0}


def test_commands_carry_the_time_in_server_clock(parent):
    r = parent["server_time"]
    assert r["lag"] == [0] * 6 and r["stopHasAt"] is False
    assert r["syncs"] >= 1                                            # 누르는 동안에도 1초마다 다시 맞춘다


def test_clock_sync_ignores_strangers_and_prefers_short_round_trips(parent):
    r = parent["sync_choice"]
    assert r["before"] == 0 and r["stranger"] == 0 and "연결을 확인하고" in r["toast"]      # 시계를 못 맞췄으면 움직이지 않고 까닭을 보인다
    assert r["slow"] == 6000 and r["good"] == 5000 and r["kept"] == 5000


def test_releasing_only_the_left_mouse_button_stops(parent):
    r = parent["left_button_released_while_right_is_down"]
    assert r["held"] == ["forward", "forward"] and r["after"] == ["forward", "forward", "stop"]


def test_second_phone_is_told_and_its_press_ends(parent):
    r = parent["other_phone"]
    assert r["pressed"] == ["left", "stop"] and r["again"] == 2
    assert "다른 휴대폰에서 조종하고 있어요" in r["screen"] and r["screen"].count(" disabled><i></i></button>") == 4
    assert r["own"] == ["left", "left"]                               # 내가 조종하는 상태는 나를 막지 않는다


def test_pad_is_off_during_safety_guidance(parent):
    for note, pad in parent["safety_pad"]:
        assert "안전 안내" in note and pad.count(" disabled>") == 4


def test_call_cancelled_before_dialing_is_not_shown_as_a_finished_call(parent):
    r = parent["cancelled_call"]
    assert "전화를 걸지 않았어요" in r["screen"] and "통화가 끝났어요" not in r["screen"]
    assert r["finished"] is None and r["child"] is None


def test_keyboard_hold(parent):
    r = parent["keyboard"]
    assert r["dirs"] == ["right", "right", "stop"] and set(r["holds"]) == {1} and r["menu"] is True


def test_css_stops_scrolling_while_holding():
    css = (WEB / "parent" / "styles.css").read_text(encoding="utf-8")
    assert re.search(r"\.dpad \{[^}]*touch-action: none", css) and re.search(r"\.dpad button \{[^}]*touch-action: none", css)


# ================================================================ 부모 앱: 전화
def test_ask_button_only_when_no_call(parent):
    v = parent["call_views"]
    for k in ("idle", "ended", "failed"):
        assert "Temi에게 영상통화 걸기" in v[k] and "휴대폰 temi 앱으로 걸려 와요" in v[k], k
    for k in ("asked", "dialing", "connected", "child", "auto"):
        assert "Temi에게 영상통화 걸기" not in v[k], k


def test_never_claims_a_call_before_temi_reports_it(parent):
    v = parent["call_views"]
    assert "걸려 와요" not in v["asked"] and "걸고 있어요" not in v["asked"] and "달라고 했어요" in v["asked"]
    assert "걸려 와요" in v["dialing"] and "영상 메시지" not in v["dialing"] and "callAnswer" not in v["asked"] + v["dialing"]
    assert "실제 통화를 걸지 못했어요" in v["failed"] and "연락처 &lt;없음&gt;" in v["failed"]
    assert "실제 전화는 걸리지 않았어요" in v["auto"] and "callAnswer" in v["auto"] and "영상통화를 걸었어요" in v["child"]


def test_call_button_result_toasts(parent):
    r = parent["call_button"]
    assert r["fetched"] == [{"role": "parent", "name": "parent_call", "payload": {}}] and "달라고 했어요" in r["okToast"]
    assert "전화를 걸 수 없어요" in r["noToast"] and "연결돼 있지 않아요" in r["noToast"]


def test_door_alert_call_keeps_the_confirm_card_and_tells_the_truth(parent):
    r = parent["door_call_keeps_card"]
    assert "제가 왔어요" in r["home"] and "확인하고 있어요" in r["home"]
    t = r["lines"]
    assert "걸어 볼게요" in t["waiting"] and "확인하고 있어요" in t["asked"] and "걸려 와요" in t["ringing"] and "통화 중" in t["connected"]
    assert "걸지 못했어요" in t["failed"] and t["missed"] == "M" and "걸 수 없어요" in t["practice"] and t["old"] == ""


def test_mock_mode(parent):
    r = parent["mock"]
    assert r["on"] is True and r["off"] is False and 'data-drive="forward"' in r["ready"]
    assert "업데이트해야" in r["old"] and "달라고 했어요" in r["asked"] and "걸지 못했어요" in r["failed"]


def test_temi_call_screen_for_real_only_calls(parent):
    r = parent["call_screen_temi"]
    assert "전화를 걸어 볼게" in r["asked"] and "안 받으면" not in r["asked"] and "안 받으면" not in r["dialing"]
    assert "temi 앱으로 거는 중" in r["dialing"] and "안 받으면 이렇게 할게" in r["child"]


# ================================================================ Temi 화면: 방향 조작
def test_temi_drops_late_commands_after_stop_and_logs_none_of_them(temi):
    r = temi["basic"]
    assert r["late"] == ["drive:forward", "drive:left", "driveStop"] and r["again"] == ["drive:forward"] and r["logs"] == 0
    assert temi["stop_first"] == ["driveStop"]


def test_temi_stops_when_its_socket_closes_and_accepts_a_restarted_server(temi):
    assert temi["disconnect"]["stopped"][:1] == ["drive:forward"] and temi["disconnect"]["stopped"][-1] == "driveStop"
    assert temi["disconnect"]["after"] == ["drive:forward"]


def test_temi_drive_takes_over_goto_without_reporting_failure(temi):
    assert temi["goto_then_drive"]["moves"] == ["goTo:living", "drive:forward"] and temi["goto_then_drive"]["failed"] == []


def test_temi_goto_after_drive_is_not_stopped_or_interrupted_by_listening(temi):
    r = temi["drive_then_goto"]
    assert r["moves"] == ["drive:forward", "driveStop", "goTo:living"] and r["listensAround"] == 0 and r["reports"] == []


def test_temi_does_not_listen_while_driving(temi):
    r = temi["no_listening_while_driving"]
    assert r["stopped"] == 1 and r["during"] == r["before"] and r["after"] == r["during"] + 1


def test_temi_stops_by_itself_when_commands_stop(temi):
    assert temi["silence"] == ["drive:forward", "driveStop"]


def test_temi_never_replays_commands_held_up_by_the_network(temi):
    r = temi["stall_then_release"]
    assert r["before"] == ["drive:forward", "drive:forward", "driveStop"] and r["replayed"] == []
    assert [x["reason"] for x in r["reports"]] == ["late"]


def test_temi_does_not_drive_on_a_steadily_slow_link(temi):
    assert temi["steady_delay"]["moves"] == [] and [x["reason"] for x in temi["steady_delay"]["reports"]] == ["late"]
    assert temi["short_delay_is_fine"] == ["drive:left"]


def test_temi_needs_the_server_clock_before_it_moves(temi):
    r = temi["no_clock_no_motion"]
    assert r["before"] == [] and r["stranger"] == [] and r["after"] == ["drive:forward"]
    assert temi["sync_again_while_driving"] == 3                      # 붙을 때 + 조종 중 1초마다


def test_temi_reports_what_the_app_can_do(temi):
    assert temi["info"] == {"robot": [{"version": "temi-quest-shell/0.7 sdk/0.10.80", "drive": True, "call": True}], "laptop": []}
    old = temi["old_bridge"]
    assert old["info"][0]["drive"] is False and [x["reason"] for x in old["reports"]] == ["unsupported"] and old["moves"] == []


def test_temi_reports_problems_but_not_normal_ends(temi):
    assert temi["hidden"]["moves"] == ["drive:forward"] and [x["reason"] for x in temi["hidden"]["reports"]] == ["stopped"]
    assert temi["native_reasons"] == [["released", []], ["move", []], ["watchdog", []], ["paused", ["paused"]], ["not_ready", ["not_ready"]], ["error", ["error"]]]
    assert temi["laptop"] == []


# ================================================================ Temi 화면: 전화
def test_temi_dials_after_it_finishes_speaking(temi):
    r = temi["call_after_speech"]
    assert r["early"] == 0 and r["after"] == 1 and r["native"] == [{"state": "dialing", "session": "s9", "attempt": 3}]
    assert temi["call_wait_is_bounded"] == {"n": 1, "again": 1} and temi["call_silent"] == 1


def test_temi_does_not_dial_a_call_that_already_ended(temi):
    assert temi["call_cancelled_before_dialing"] == [0, 0, 0]


def test_temi_does_not_cover_a_safety_screen_with_the_call(temi):
    for r in temi["call_not_placed_over_a_safety_screen"]:
        assert r == {"calls": 0, "sent": [{"state": "failed", "reason": "safety", "attempt": 3}]}


def test_new_call_is_not_reported_under_the_previous_attempt(temi):
    assert temi["late_session_of_the_previous_call"] == [{"state": "dialing", "session": "real4", "attempt": 4}, {"state": "STARTED", "session": "real4", "attempt": 4}]


def test_temi_waits_for_a_late_session_before_saying_it_failed(temi):
    r = temi["late_session"]
    assert r["none"] == {"right": 0, "sent": [{"state": "failed", "reason": "no_session", "attempt": 3}]}
    assert r["hidden"]["sent"] == [{"state": "failed", "reason": "unconfirmed", "attempt": 3}]
    assert r["event"]["sent"] == [{"state": "dialing", "session": "late1", "attempt": 3}, {"state": "ENDED", "session": "late1", "attempt": 3}]


def test_temi_reports_other_failures_at_once_and_laptop_stays_out(temi):
    assert temi["call_failed"] == [{"state": "failed", "reason": "no_contact", "attempt": 3}] and temi["laptop_call"] == []
