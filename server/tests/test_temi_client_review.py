"""Temi 화면(web/temi/app.js) 회귀 시험 — 앱이 가려졌다 돌아올 때(실제 영상통화 화면이 덮음, SPEC 15.6).

app.js 를 node 의 vm 안에서 그대로 돌린다: 가짜 DOM·가짜 TemiBridge·가짜 서버 클라이언트·가짜 시계(setTimeout/Date.now).
네트워크·브라우저 없이 돈다. node 가 없으면 건너뛴다.

다루는 결함
- contract-1: 가려진 동안 받은 이동(goto)을 바로 브리지에 보내면 Android 가 도착 소식을 놓쳐 듣기가 막힌다
  → 웹이 보관했다가 복귀하면 보낸다. Android 가 background 로 돌려준 이동도 서버에 실패로 보내지 않고 다시 보관한다.
  → 이동 시간 초과(60초) 뒤에 bridgeMoving 이 남아 웹 스스로 듣기를 막지 않는다.
- contract-4: app_state visible 과 visibilitychange 가 연달아 오면 두 번째 호출이 '가려졌었음'을 덮어써
  복귀 정리(말하는 중 표시 지우기)를 건너뛰었다 → 듣기가 speakGuard(최대 25초)까지 막혔다.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

APP_JS = Path(os.environ.get("TEMI_APP_JS") or Path(__file__).resolve().parents[2] / "web" / "temi" / "app.js")
NODE = shutil.which("node")

HARNESS = r"""
'use strict';
const vm = require('vm');
const fs = require('fs');
const code = fs.readFileSync(process.argv[2], 'utf8');

function makeEnv() {
  let now = 1000000;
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
    const e = {
      hidden: false, textContent: '', innerHTML: '', title: '', value: '', className: '', disabled: false,
      style: {}, dataset: {},
      classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
      querySelector() { return el(); }, querySelectorAll() { return []; },
      addEventListener() {}, removeEventListener() {}, getBoundingClientRect() { return { width: 1280, height: 800 }; },
      focus() {}, setAttribute() {}, getAttribute() { return null; }, appendChild() {}, closest() { return null; },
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
  const calls = [];
  const bridge = { isReady: () => true, getContacts: () => '[]', version: () => '0.4',
    startCall: () => JSON.stringify({ ok: false, reason: 'no_contact' }) };
  ['speak', 'goTo', 'tiltAngle', 'stopMovement', 'backoff', 'markHere', 'goToMark', 'beWithMe', 'look', 'turnBy',
    'startListening', 'stopListening'].forEach((n) => { bridge[n] = (...a) => { calls.push([n].concat(a)); }; });
  const sent = [];
  const cbs = {};
  const client = {
    cmd(n, p) { sent.push([n, p]); },
    onStatus(f) { cbs.status = f; }, onClock(f) { cbs.clock = f; }, onEvent(f) { cbs.event = f; },
    onRobot(f) { cbs.robot = f; }, onState(f) { cbs.state = f; },
  };
  const UI = { locLabel: (l) => String(l), icon: () => '', esc: (s) => String(s), activeQuest: () => null, fmtClock: () => '',
    choiceButtons: () => '', weatherChip: () => '', mmss: () => '', mmss2: () => '' };
  const ctx = {
    console: { log() {}, warn() {}, error() {}, info() {} },
    document, location: { search: '' }, navigator: {}, URLSearchParams, JSON, Math, Array, Object, String, Number, Boolean,
    Date: FakeDate, setTimeout: setT, clearTimeout: clearT, setInterval: setI, clearInterval: clearT,
    requestAnimationFrame: (f) => setT(f, 16),
    addEventListener() {},
    TemiUI: UI, TemiScreens: { idle: { render: () => ({ html: '' }) } },
    TemiQuestClient: { connect: () => client },
    TemiBridge: bridge,
  };
  ctx.window = ctx;
  vm.createContext(ctx);
  vm.runInContext(code, ctx, { filename: 'app.js' });
  return {
    advance, calls, sent,
    count: (n) => calls.filter((c) => c[0] === n).length,
    gotos: () => calls.filter((c) => c[0] === 'goTo').map((c) => c[1]),
    sentOf: (n) => sent.filter((s) => s[0] === n).map((s) => s[1]),
    state: (s) => cbs.state(s),
    event: (e) => cbs.event(e),
    robot: (m) => cbs.robot(Object.assign({ type: 'robot' }, m)),
    temi: (e) => ctx.window.onTemiEvent(e),
    visibility: () => { document.hidden = false; (docListeners.visibilitychange || []).forEach((f) => f()); },
  };
}

function st(robot, listening) {
  return { phase: 'idle', overlay: null, score: {}, safety: {}, call: {},
    robot: Object.assign({ location: 'toy_box1', moving_to: null }, robot || {}),
    dialog: { listening: !!listening } };
}

const S = {};

/* contract-4: 말하는 중에 가려졌다가 app_state visible → visibilitychange(또는 반대 순서)로 돌아오면 바로 다시 듣는다 */
function ttsResume(order) {
  const env = makeEnv();
  env.state(st({}, true));
  const before = env.count('startListening');
  env.event({ kind: 'say', text: '오늘 기분은 어때?' });      // bridge.speak → 말하는 중(tts_done 이 아직 안 옴)
  env.temi({ type: 'app_state', state: 'hidden' });        // 가려지며 Android 가 TTS 를 취소(완료 소식이 안 올 수 있음)
  if (order === 'app_first') { env.temi({ type: 'app_state', state: 'visible' }); env.advance(30); env.visibility(); }
  else { env.visibility(); env.advance(30); env.temi({ type: 'app_state', state: 'visible' }); }
  env.advance(400);
  return { before, after: env.count('startListening'), speaks: env.count('speak') };
}
S.tts_resume_app_first = () => ttsResume('app_first');
S.tts_resume_visibility_first = () => ttsResume('visibility_first');
/* 복귀 정리 전에 다시 가려졌다가 돌아와도 정리가 사라지지 않는다 */
S.tts_resume_rehidden = () => {
  const env = makeEnv();
  env.state(st({}, true));
  const before = env.count('startListening');
  env.event({ kind: 'say', text: '오늘 기분은 어때?' });
  env.temi({ type: 'app_state', state: 'hidden' });
  env.temi({ type: 'app_state', state: 'visible' });
  env.advance(100);
  env.temi({ type: 'app_state', state: 'hidden' });
  env.advance(400);
  const whileHidden = env.count('startListening');
  env.temi({ type: 'app_state', state: 'visible' });
  env.visibility();
  env.advance(400);
  return { before, whileHidden, after: env.count('startListening') };
};

/* contract-1: 통화가 끝난(ENDED) 응답의 goto 가 앱이 가려진 동안 오면 보관했다가 복귀하면 보낸다 */
S.defer_goto_while_hidden = () => {
  const env = makeEnv();
  env.state(st({}, false));
  env.temi({ type: 'app_state', state: 'hidden' });
  env.state(st({ moving_to: 'toy_box2' }, false));
  env.robot({ action: 'goto', location: 'toy_box2' });
  const whileHidden = env.gotos().slice();
  env.temi({ type: 'app_state', state: 'visible' });
  env.visibility();
  env.advance(400);
  const afterVisible = env.gotos().slice();
  env.temi({ type: 'arrived', location: 'toy_box2' });
  const arrived = env.sentOf('robot_arrived');
  env.state(st({ location: 'toy_box2' }, true));
  return { whileHidden, afterVisible, arrived, failed: env.sentOf('robot_failed'), listens: env.count('startListening') };
};
/* Android 가 가려진 뒤에 실행된 goTo 를 failed {reason:'background'} 로 돌려주면 서버에 보내지 않고 복귀 뒤 다시 보낸다 */
function bgReject(visibleFirst) {
  const env = makeEnv();
  env.state(st({ moving_to: 'toy_box2' }, false));
  env.robot({ action: 'goto', location: 'toy_box2' });
  env.temi({ type: 'app_state', state: 'hidden' });
  if (visibleFirst) env.temi({ type: 'app_state', state: 'visible' });
  env.temi({ type: 'failed', location: 'toy_box2', reason: 'background' });
  const afterReject = env.gotos().length;
  if (!visibleFirst) { env.temi({ type: 'app_state', state: 'visible' }); env.visibility(); }
  env.advance(700);
  return { afterReject, gotos: env.gotos(), failed: env.sentOf('robot_failed') };
}
S.background_reject_then_visible = () => bgReject(false);
S.background_reject_after_visible = () => bgReject(true);
/* 계속 background 로 돌려줘도(있을 수 없는 상태) 빨리 다시 보내기는 한 번뿐이고, 60초 뒤엔 시간 초과로 끝난다 */
S.background_reject_bounded = () => {
  const env = makeEnv();
  env.state(st({ moving_to: 'toy_box2' }, false));
  env.robot({ action: 'goto', location: 'toy_box2' });
  let seen = 0;
  for (let i = 0; i < 5; i++) {   // goTo 를 받을 때마다 한 번씩 돌려준다 (Android 와 같게)
    if (env.gotos().length > seen) { seen = env.gotos().length; env.temi({ type: 'failed', location: 'toy_box2', reason: 'background' }); }
    env.advance(700);
  }
  const gotos = env.gotos().length;
  env.advance(61000);
  return { gotos, failed: env.sentOf('robot_failed') };
};
/* 보관 중에 멈춤이 오면 버린다 (멈춤은 그대로 브리지에) */
S.stop_drops_deferred = () => {
  const env = makeEnv();
  env.state(st({}, false));
  env.temi({ type: 'app_state', state: 'hidden' });
  env.state(st({ moving_to: 'toy_box2' }, false));
  env.robot({ action: 'goto', location: 'toy_box2' });
  env.robot({ action: 'stop' });
  env.state(st({}, false));
  env.temi({ type: 'app_state', state: 'visible' });
  env.advance(400);
  return { gotos: env.gotos(), stops: env.count('stopMovement') };
};
/* 가려진 채 60초가 지나면 timeout 으로 보고하고, 돌아와도 다시 보내지 않는다 */
S.deferred_times_out = () => {
  const env = makeEnv();
  env.state(st({}, false));
  env.temi({ type: 'app_state', state: 'hidden' });
  env.state(st({ moving_to: 'toy_box2' }, false));
  env.robot({ action: 'goto', location: 'toy_box2' });
  env.advance(61000);
  const failed = env.sentOf('robot_failed');
  env.state(st({}, false));
  env.temi({ type: 'app_state', state: 'visible' });
  env.advance(400);
  return { failed, gotos: env.gotos() };
};
/* 서버가 그 사이 다른 곳으로 가는 중이면 보관한 이동을 버린다 (실패 보고도 하지 않는다) */
S.deferred_superseded_by_server = () => {
  const env = makeEnv();
  env.state(st({}, false));
  env.temi({ type: 'app_state', state: 'hidden' });
  env.state(st({ moving_to: 'toy_box2' }, false));
  env.robot({ action: 'goto', location: 'toy_box2' });
  env.state(st({ moving_to: 'entrance' }, false));
  env.temi({ type: 'app_state', state: 'visible' });
  env.advance(400);
  return { gotos: env.gotos(), failed: env.sentOf('robot_failed') };
};
/* 쳐다보기·돌기는 잠깐 사이(8초)에 돌아왔을 때만 다시 한다 */
S.deferred_look = () => {
  const quick = makeEnv();
  quick.state(st({}, false));
  quick.temi({ type: 'app_state', state: 'hidden' });
  quick.robot({ action: 'look' });
  const quickHidden = quick.count('look');
  quick.advance(2000);
  quick.temi({ type: 'app_state', state: 'visible' });
  quick.advance(400);
  const late = makeEnv();
  late.state(st({}, false));
  late.temi({ type: 'app_state', state: 'hidden' });
  late.robot({ action: 'turn', deg: 90 });
  late.advance(20000);
  late.temi({ type: 'app_state', state: 'visible' });
  late.advance(400);
  return { quickHidden, quick: quick.count('look'), late: late.count('turnBy') };
};
/* 시간 초과(60초) 뒤에는 웹이 '이동 중'으로 남지 않는다 → 서버가 이동을 지우고 듣기를 원하면 바로 듣는다 */
S.timeout_clears_bridge_moving = () => {
  const env = makeEnv();
  env.state(st({ moving_to: 'toy_box2' }, false));
  env.robot({ action: 'goto', location: 'toy_box2' });
  env.advance(61000);
  const failed = env.sentOf('robot_failed');
  const before = env.count('startListening');
  env.state(st({}, true));
  return { failed, before, after: env.count('startListening') };
};
/* 보이는 동안의 이동은 예전처럼 바로 브리지에 (도착하면 robot_arrived) */
S.visible_goto_unchanged = () => {
  const env = makeEnv();
  env.state(st({ moving_to: 'toy_box2' }, false));
  env.robot({ action: 'goto', location: 'toy_box2' });
  const gotos = env.gotos().slice();
  env.temi({ type: 'failed', location: 'toy_box2', reason: 'abort' });
  return { gotos, failed: env.sentOf('robot_failed') };
};

const out = {};
for (const name of Object.keys(S)) {
  try { out[name] = S[name](); } catch (e) { out[name] = { error: String(e && e.stack || e) }; }
}
process.stdout.write(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    if not NODE:
        pytest.skip("node 가 없어 Temi 화면 시험을 건너뜀")
    h = tmp_path_factory.mktemp("temi_harness") / "harness.js"
    h.write_text(HARNESS, encoding="utf-8")
    p = subprocess.run([NODE, str(h), str(APP_JS)], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    out = json.loads(p.stdout)
    for name, r in out.items():
        assert "error" not in r, f"{name}: {r['error']}"
    return out


# ---------- contract-4: 복귀 정리를 두 번째 복귀 알림이 덮어쓰지 않는다 ----------

@pytest.mark.parametrize("name", ["tts_resume_app_first", "tts_resume_visibility_first"])
def test_resume_clears_speaking_even_when_two_visible_events(results, name):
    r = results[name]
    assert r["speaks"] == 1
    assert r["after"] == r["before"] + 1   # 말하는 중 표시가 지워져 복귀 직후 다시 듣는다 (예전: speakGuard 까지 막힘)


def test_resume_cleanup_survives_rehide_before_debounce(results):
    r = results["tts_resume_rehidden"]
    assert r["whileHidden"] == r["before"]      # 다시 가려진 동안은 듣지 않는다
    assert r["after"] == r["before"] + 1        # 다음 복귀 때 정리하고 듣는다


# ---------- contract-1: 가려진 동안의 이동 ----------

def test_goto_while_hidden_is_deferred_until_visible(results):
    r = results["defer_goto_while_hidden"]
    assert r["whileHidden"] == []               # 가려진 동안은 브리지에 보내지 않는다 (예전: 바로 goTo → 도착 소식 놓침)
    assert r["afterVisible"] == ["toy_box2"]    # 복귀하면 한 번 보낸다
    assert r["arrived"] == [{"location": "toy_box2"}]
    assert r["failed"] == []
    assert r["listens"] >= 1                    # 도착 뒤 서버가 듣기를 원하면 듣는다


@pytest.mark.parametrize("name", ["background_reject_then_visible", "background_reject_after_visible"])
def test_android_background_reject_is_redeferred_not_reported(results, name):
    r = results[name]
    assert r["afterReject"] == 1
    assert r["gotos"] == ["toy_box2", "toy_box2"]   # 복귀 뒤 다시 보낸다
    assert r["failed"] == []                        # 서버에 실패로 알리지 않는다 (서버는 계속 '가는 중')


def test_background_reject_retry_is_bounded(results):
    r = results["background_reject_bounded"]
    assert r["gotos"] == 2                      # 빨리 다시 보내기는 한 번뿐
    assert r["failed"] == [{"location": "toy_box2", "reason": "timeout"}]


def test_stop_drops_deferred_move(results):
    r = results["stop_drops_deferred"]
    assert r["gotos"] == []
    assert r["stops"] == 1


def test_deferred_move_times_out_and_is_not_replayed(results):
    r = results["deferred_times_out"]
    assert r["failed"] == [{"location": "toy_box2", "reason": "timeout"}]
    assert r["gotos"] == []


def test_deferred_move_dropped_when_server_moved_on(results):
    r = results["deferred_superseded_by_server"]
    assert r["gotos"] == []
    assert r["failed"] == []


def test_deferred_look_and_turn_replay_only_when_fresh(results):
    r = results["deferred_look"]
    assert r["quickHidden"] == 0
    assert r["quick"] == 1
    assert r["late"] == 0


def test_timeout_does_not_leave_bridge_moving(results):
    r = results["timeout_clears_bridge_moving"]
    assert r["failed"] == [{"location": "toy_box2", "reason": "timeout"}]
    assert r["after"] == r["before"] + 1        # 예전: bridgeMoving 이 남아 듣기를 켜지 않았다


def test_visible_goto_still_goes_straight_to_bridge(results):
    r = results["visible_goto_unchanged"]
    assert r["gotos"] == ["toy_box2"]
    assert r["failed"] == [{"location": "toy_box2", "reason": "abort"}]
