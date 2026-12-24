"""Temi 화면·시뮬레이터 회귀 시험 — 가위바위보·묵찌빠 게임 카드 (SPEC 19.7, 화면 쪽).

test_temi_client_feedback.py 와 같은 방식: 화면 JS 를 node 의 vm 안에서 그대로 돌린다(가짜 DOM·가짜 서버 클라이언트).
네트워크·브라우저 없이 돈다. node 가 없으면 건너뛴다.

다루는 것
- web/shared/game.js (TemiGame): 손 값 → 그림문자·글자, 결과 글자(가위바위보·묵찌빠 공격 전환·승리), 시뮬레이터 한 줄 요약.
- web/temi/game_card.js (TemiGameCard): state.game 이 있으면 카드 HTML — 왼쪽 아이 손, 오른쪽 Temi 손(공개 전엔 "?"),
  점수·결과, 묵찌빠 공격 표시. 서버가 잘못 실어 보낸 다음 판 Temi 손 같은 다른 값은 그리지 않는다. 이름은 이스케이프.
- web/temi/app.js: 게임 카드는 대기·퀘스트 고르기·끝 화면에서만 #game-card 에 넣고 #stage 에 game-on 을 붙인다.
  통화·안전·거절 화면, 퀘스트 진행 중, game 이 null 이면 숨긴다. TemiGameCard 가 없는 옛 화면 파일 조합에서도 깨지지 않는다.
- mock.js 프리셋 game(키 ;), index.html 의 요소·스크립트 순서, 시뮬레이터 상태 줄 요소, CSS 겹침 방지 규칙(글자 확인).
- 다음 판을 부른 뒤(아이가 다시 말함 = dialog.turn 이 오름, 묵찌빠 비김·공격 전환 말)에는 두 손을 "?"로 되돌리고 지난 판은 작은 줄로.
  서버(Store)를 그대로 돌린 상태들을 차례로 넣어 서버와 이어서도 맞는지 본다.
- 묵찌빠 제목에는 판 수를 쓰지 않는다(공격 정하기·비김까지 세서 아이에게 헷갈린다). 원격 배너·안전 단어 띠·게임 카드가 같이 떠도
  퀘스트 고르기 카드가 듣기 안내·아래 줄과 겹치지 않는다(CSS 글자 확인).
"""
import asyncio
import json
import os
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from app import game as server_game
from app.clock import KST, Clock
from app.llm import MockLLM
from app.main import Store
from tests.conftest import arrive

POC = Path(__file__).resolve().parents[2]
WEB = Path(os.environ.get("TEMI_WEB_ROOT") or POC / "web")
NODE = shutil.which("node")

HARNESS = r"""
'use strict';
const vm = require('vm');
const fs = require('fs');
const path = require('path');
const web = process.argv[2];
const read = (rel) => fs.readFileSync(path.join(web, rel), 'utf8');

/* 화면 모듈만 (DOM 없이) */
function loadPure(files) {
  const ctx = { console: { log() {}, warn() {}, error() {} }, JSON, Math, Date, String, Number, Array, Object, isNaN, isFinite,
    setTimeout() { return 0; }, clearTimeout() {} };
  ctx.window = ctx;
  vm.createContext(ctx);
  files.forEach((f) => vm.runInContext(read(f), ctx, { filename: f }));
  return ctx;
}

/* app.js 를 가짜 DOM 위에서 (test_temi_client_feedback.py 의 makeEnv 를 줄인 것) */
function makeEnv(opts) {
  opts = opts || {};
  let now = Date.parse('2026-11-24T07:00:00Z');
  const timers = new Map();
  let nextId = 1;
  const setT = (fn, ms) => { const id = nextId++; timers.set(id, { at: now + Math.max(0, Number(ms) || 0), fn, every: 0 }); return id; };
  const setI = (fn, ms) => { const id = nextId++; timers.set(id, { at: now + ms, fn, every: ms }); return id; };
  const clearT = (id) => { timers.delete(id); };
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
      addEventListener() {}, removeEventListener() {},
      getBoundingClientRect() { return { width: 1280, height: 800 }; },
      focus() {}, setAttribute() {}, getAttribute() { return null; }, appendChild() {}, closest() { return null; },
    };
    e.lastChild = { textContent: '' };
    return e;
  }
  const elements = {};
  const document = {
    hidden: false, body: el(),
    getElementById(id) { return elements[id] || (elements[id] = el()); },
    addEventListener() {}, querySelector() { return el(); }, querySelectorAll() { return []; }, createElement() { return el(); },
  };
  ['listen-note', 'word-band', 'safety-hint', 'game-card'].forEach((id) => { document.getElementById(id).hidden = true; });   // index.html 의 hidden 속성
  const sent = [];
  const cbs = {};
  const client = {
    cmd(n, p) { sent.push([n, JSON.parse(JSON.stringify(p || {}))]); },
    onStatus(f) { cbs.status = f; }, onClock(f) { cbs.clock = f; }, onEvent(f) { cbs.event = f; },
    onRobot(f) { cbs.robot = f; }, onState(f) { cbs.state = f; },
  };
  const ctx = {
    console: { log() {}, warn() {}, error() {}, info() {} },
    document, location: { search: '' }, navigator: {}, URLSearchParams, JSON, Math, Array, Object, String, Number, Boolean,
    Date: FakeDate, setTimeout: setT, clearTimeout: clearT, setInterval: setI, clearInterval: clearT,
    requestAnimationFrame: (f) => setT(f, 16), isNaN, isFinite, parseInt, parseFloat,
    addEventListener() {},
    TemiScreens: {}, TemiQuestClient: { connect: () => client },
  };
  ctx.window = ctx;
  vm.createContext(ctx);
  const files = ['temi/screens/common.js'].concat(opts.noCard ? [] : ['shared/game.js', 'temi/game_card.js']);
  files.forEach((f) => vm.runInContext(read(f), ctx, { filename: f }));
  ctx.TemiScreens.idle = { render: () => ({ html: '<div class="idle"></div>', theme: 'dark' }) };
  vm.runInContext(read('temi/app.js'), ctx, { filename: 'app.js' });
  cbs.status('connected');
  return {
    state: (s) => cbs.state(s),
    card: () => { const c = elements['game-card']; return c.hidden ? null : c.innerHTML; },
    stageClass: () => elements.stage.className,
    sent,
  };
}

const RPS_LAST = { child: 'scissors', temi: 'rock', result: 'temi' };
function game(extra) {
  return Object.assign({ kind: 'rps', stage: 'ready', round: 3, score: { child: 1, temi: 2 }, last: RPS_LAST, attacker: null,
    idle_since: '2026-11-24T16:00:00+09:00' }, extra || {});
}
function st(extra) {
  return Object.assign({ phase: 'idle', overlay: null, score: {}, call: {}, child: { name: '지우' },
    safety: { safety_word_hits: [], emergency: { active: false }, word_prompt_until: null, person_sensor: 'unknown' },
    parent: { settings: { safety_word: '살려주세요' } },
    robot: { location: 'living', moving_to: null }, dialog: { listening: false } }, extra || {});
}
/* 카드의 아이 쪽·Temi 쪽 조각 */
function sideOf(html, who) {
  const i = html.indexOf('<div class="gc-side ' + who);
  if (i < 0) return '';
  const rest = html.slice(i + 1);
  const j = rest.search(/<div class="gc-(side|mid)/);
  return j < 0 ? rest : rest.slice(0, j);
}

const S = {};

/* ---------- TemiGame (shared/game.js) ---------- */
S.hands = () => {
  const G = loadPure(['shared/game.js']).TemiGame;
  return { rock: G.hand('rock'), scissors: G.hand('scissors'), paper: G.hand('paper'), bad: G.hand('stone'), none: G.hand(null),
    proto: G.hand('toString') };
};
S.result_texts = () => {
  const G = loadPure(['shared/game.js']).TemiGame;
  const r = (g) => G.resultText(g, '지우');
  const rps = (c, t, res) => r(game({ last: { child: c, temi: t, result: res } }));
  const mjb = (c, t, res, attacker) => r(game({ kind: 'mjb', last: { child: c, temi: t, result: res }, attacker: attacker || null }));
  return {
    rpsStart: r(game({ last: null, round: 1, score: { child: 0, temi: 0 } })),
    rpsTemi: rps('scissors', 'rock', 'temi'), rpsChild: rps('paper', 'rock', 'child'), rpsDraw: rps('paper', 'paper', 'draw'),
    mjbStart: r(game({ kind: 'mjb', last: null, attacker: null })),
    mjbStartAttacker: r(game({ kind: 'mjb', last: null, attacker: 'child' })),
    mjbToTemi: mjb('scissors', 'rock', 'temi', 'temi'), mjbToChild: mjb('rock', 'scissors', 'child', 'child'),
    mjbWinChild: mjb('rock', 'rock', 'child', null), mjbWinTemi: mjb('paper', 'paper', 'temi', null),
    mjbDraw: mjb('paper', 'paper', 'draw', null),
    over: r(game({ stage: 'over' })),
    badLast: r(game({ last: { child: 'stone', temi: 'rock', result: 'temi' } })),
    badResult: r(game({ last: { child: 'rock', temi: 'rock', result: 'nobody' } })),
  };
};
S.summary = () => {
  const G = loadPure(['shared/game.js']).TemiGame;
  return {
    none: G.summary(null, '지우'), bad: G.summary({ kind: 'chess' }, '지우'),
    rps: G.summary(game(), '지우'),
    start: G.summary(game({ last: null, round: 0, score: { child: 0, temi: 0 } }), '지우'),
    mjb: G.summary(game({ kind: 'mjb', attacker: 'temi', last: { child: 'scissors', temi: 'rock', result: 'temi' } }), '지우'),
    mjbDeciding: G.summary(game({ kind: 'mjb', attacker: null, last: null }), '지우'),
    draw: G.summary(game({ last: { child: 'paper', temi: 'paper', result: 'draw' } }), '지우'),
    over: G.summary(game({ stage: 'over' }), '지우'),
  };
};

/* ---------- TemiGameCard (temi/game_card.js) ---------- */
function cardCtx() { return loadPure(['temi/screens/common.js', 'shared/game.js', 'temi/game_card.js']); }
S.card_basic = () => {
  const C = cardCtx().TemiGameCard;
  const html = C.render(st({ game: game() }));
  return { html, child: sideOf(html, 'child'), temi: sideOf(html, 'temi'), none: C.render(st({ game: null })), missing: C.render(st()),
    badKind: C.render(st({ game: game({ kind: 'chess' }) })), noState: C.render(null) };
};
S.card_hidden_before_reveal = () => {
  const C = cardCtx().TemiGameCard;
  /* 첫 판 전(last null): 두 손 모두 "?". 서버가 실수로 다음 판 Temi 손을 실어 보내도 그리지 않는다 */
  const html = C.render(st({ game: game({ last: null, round: 1, score: { child: 0, temi: 0 }, temi: 'paper', temi_hand: 'paper', next: { temi: 'paper' } }) }));
  return { html, child: sideOf(html, 'child'), temi: sideOf(html, 'temi') };
};
S.card_mjb = () => {
  const C = cardCtx().TemiGameCard;
  const attack = C.render(st({ game: game({ kind: 'mjb', attacker: 'temi', score: { child: 0, temi: 0 } }) }));
  const childAttack = C.render(st({ game: game({ kind: 'mjb', attacker: 'child', last: { child: 'rock', temi: 'scissors', result: 'child' } }) }));
  const win = C.render(st({ game: game({ kind: 'mjb', attacker: null, last: { child: 'rock', temi: 'rock', result: 'child' }, score: { child: 1, temi: 0 } }) }));
  const rpsAttacker = C.render(st({ game: game({ kind: 'rps', attacker: 'temi' }) }));
  return {
    attack, attackTemi: sideOf(attack, 'temi'), attackChild: sideOf(attack, 'child'),
    childAttackChild: sideOf(childAttack, 'child'), childAttackTemi: sideOf(childAttack, 'temi'), childAttack,
    win, rpsAttacker,
  };
};
S.card_escape_and_fallback_name = () => {
  const C = cardCtx().TemiGameCard;
  return { esc: C.render(st({ child: { name: '<b>지우</b>' }, game: game({ last: { child: 'paper', temi: 'rock', result: 'child' } }) })),
    noName: C.render(st({ child: {}, game: game() })) };
};

/* ---------- app.js: 어느 화면에서 보이나 ---------- */
S.app_shows_card = () => {
  const env = makeEnv();
  const out = {};
  const look = (key, s) => { env.state(s); out[key] = { card: env.card(), cls: env.stageClass() }; };
  look('idle', st({ game: game() }));
  look('qsel', st({ phase: 'quest_select', game: game() }));
  look('done', st({ phase: 'done', game: game() }));
  look('clear', st({ phase: 'mission_clear', game: game() }));
  look('home', st({ phase: 'parent_home', game: game() }));
  look('none', st({ phase: 'quest_select', game: null }));
  look('call', st({ phase: 'quest_select', overlay: 'call', game: game() }));
  look('refusal', st({ phase: 'quest_select', overlay: 'refusal', game: game() }));
  look('danger', st({ overlay: 'danger_door', game: game() }));
  look('emergency', st({ overlay: 'emergency', game: game() }));
  look('running', st({ phase: 'quest_running', active_quest_id: 'q1', quests: [{ id: 'q1', type: 'toy_rescue', status: 'active' }], game: game() }));
  look('greeting', st({ phase: 'greeting', game: game() }));
  look('back', st({ game: game({ score: { child: 2, temi: 2 } }) }));
  const until = new Date(Date.now() + 15000).toISOString();
  const w = st({ phase: 'quest_select', game: game(), now_iso: new Date(Date.now()).toISOString() });
  w.safety.word_prompt_until = until; w.safety.safety_word_hits = ['16:00:01'];
  look('word', w);
  look('banner', st({ phase: 'quest_select', game: game(), robot: { location: 'living', moving_to: null, remote_connected: true } }));
  return out;
};
S.app_without_card_module = () => {
  const env = makeEnv({ noCard: true });
  env.state(st({ game: game() }));
  return { card: env.card(), cls: env.stageClass() };
};

/* ---------- 다음 판을 부른 뒤: 두 손 "?" + 지난 판 작은 줄 ---------- */
function at(g, turn) { return st({ game: g, dialog: { listening: true, turn: turn } }); }
const R1 = game({ round: 1, score: { child: 0, temi: 1 } });                                      // 가위 vs 바위, Temi 승
const R2 = game({ round: 2, score: { child: 0, temi: 2 }, last: { child: 'rock', temi: 'paper', result: 'temi' } });
S.card_called = () => {
  const C = cardCtx().TemiGameCard;
  let seen = C.seen(null, at(R1, 2));
  const shown = C.render(at(R1, 2), seen);                     // 결과를 말한 때: 두 손 공개
  seen = C.seen(seen, at(R1, 3));                              // 아이 "응" → Temi "좋아! 가위, 바위, 보!"
  const called = C.render(at(R1, 3), seen);
  const calledAgain = C.render(at(R1, 3), C.seen(seen, at(R1, 3)));
  seen = C.seen(seen, at(R2, 4));                              // 다음 판 결과
  const next = C.render(at(R2, 4), seen);
  /* 게임이 끝나고 새 게임: 지난 게임과 판 번호·손이 같아도 새 결과는 바로 보인다 */
  seen = C.seen(seen, at(null, 5));
  const cleared = seen;
  seen = C.seen(seen, at(game({ round: 0, last: null, score: { child: 0, temi: 0 } }), 6));
  seen = C.seen(seen, at(R1, 7));
  const fresh = C.render(at(R1, 7), seen);
  /* 서버가 다시 켜져 turn 이 작아짐 → 처음 본 결과로 */
  const restart = C.render(at(R1, 1), C.seen(seen, at(R1, 1)));
  /* seen 없이(처음 받은 상태): 결과를 보인다 */
  const noSeen = C.render(at(R1, 9));
  return { shown, called, calledAgain, next, cleared, fresh, restart, noSeen,
    calledChild: sideOf(called, 'child'), calledTemi: sideOf(called, 'temi'), shownTemi: sideOf(shown, 'temi'), nextTemi: sideOf(next, 'temi') };
};
S.card_called_mjb = () => {
  const C = cardCtx().TemiGameCard;
  const mjb = (extra) => game(Object.assign({ kind: 'mjb', round: 3, score: { child: 0, temi: 0 } }, extra));
  /* 결과 말이 곧바로 다음 판을 부른다: "… 이제 내가 공격! 묵, 찌, 빠!" / "… 비겼다! 다시, 가위, 바위, 보!" */
  const toTemi = mjb({ attacker: 'temi', last: { child: 'paper', temi: 'scissors', result: 'temi' } });
  const attack = C.render(at(toTemi, 4), C.seen(null, at(toTemi, 4)));
  const draw = mjb({ attacker: null, last: { child: 'scissors', temi: 'scissors', result: 'draw' } });
  const drawn = C.render(at(draw, 4), C.seen(null, at(draw, 4)));
  /* 승리는 "한 판 더?" — 아이가 대답하기 전까지 두 손을 보이고, "응" 뒤에는 공격 정하기 */
  const won = mjb({ round: 4, attacker: null, score: { child: 0, temi: 1 }, last: { child: 'rock', temi: 'rock', result: 'temi' } });
  let seen = C.seen(null, at(won, 5));
  const win = C.render(at(won, 5), seen);
  seen = C.seen(seen, at(won, 6));
  const winCalled = C.render(at(won, 6), seen);
  return { attack, attackChild: sideOf(attack, 'child'), attackTemi: sideOf(attack, 'temi'), drawn, drawnTemi: sideOf(drawn, 'temi'),
    win, winTemi: sideOf(win, 'temi'), winCalled, winCalledTemi: sideOf(winCalled, 'temi') };
};
S.app_called = () => {
  const env = makeEnv();
  env.state(at(R1, 2)); const shown = env.card();
  env.state(at(R1, 3)); const called = env.card();
  env.state(at(R2, 4)); const next = env.card();
  return { shown, called, next };
};

/* ---------- 서버(Store)가 만든 상태를 차례로 넣기 (process.argv[3]) ---------- */
function realSequence(file) {
  const steps = JSON.parse(fs.readFileSync(file, 'utf8'));
  const envs = {};
  return steps.map((step) => {
    const env = envs[step.group] || (envs[step.group] = makeEnv());
    env.state(step.state);
    const html = env.card();
    return { label: step.label, says: step.says, card: html,
      child: html ? sideOf(html, 'child') : '', temi: html ? sideOf(html, 'temi') : '' };
  });
}

/* ---------- mock 프리셋 ---------- */
S.mock_preset = () => {
  const ctx = loadPure(['temi/mock.js']);
  const c = ctx.TemiMock.create();
  c.loadPreset('game');
  const s = c.state;
  return { keys: ctx.TemiMock.presetKeys, phase: s.phase, overlay: s.overlay, game: s.game, base: ctx.TemiMock.BASE.game,
    says: s.dialog.temi_says, listening: s.dialog.listening };
};

const out = {};
if (process.argv[3]) {
  try { out.real = realSequence(process.argv[3]); } catch (e) { out.real = { error: String(e && e.stack || e) }; }
} else {
  for (const name of Object.keys(S)) {
    try { out[name] = S[name](); } catch (e) { out[name] = { error: String(e && e.stack || e) }; }
  }
}
process.stdout.write(JSON.stringify(out));
"""

SPEC_GAME_KEYS = {"kind", "stage", "round", "score", "last", "attacker", "idle_since"}


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    if not NODE:
        pytest.skip("node 가 없어 Temi 게임 카드 시험을 건너뜀")
    return _run_harness(tmp_path_factory)


def _run_harness(tmp_path_factory, *args):
    h = tmp_path_factory.mktemp("temi_game_harness") / "harness.js"
    h.write_text(HARNESS, encoding="utf-8")
    p = subprocess.run([NODE, str(h), str(WEB), *args], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


# 서버를 그대로 돌릴 말과 Temi 손(라운드가 시작될 때 하나씩 뽑힌다)
REAL_GAMES = [
    ("rps", ["가위바위보 하자", "가위", "응", "바위"], ["rock", "paper", "scissors"]),
    ("mjb", ["묵찌빠 하자", "보", "묵", "응"], ["scissors", "rock", "scissors", "rock"]),
]


async def _play_real(group: str, lines: list, hands: list) -> list:
    clock = Clock()
    clock.set_fixed(datetime(2026, 11, 2, 16, 0, 0, tzinfo=KST))
    store = Store(llm=MockLLM(), clock=clock, scenario="normal")
    await arrive(store)
    await store.dispatch("temi", "robot_arrived", {"location": "entrance"})
    steps = []
    with pytest.MonkeyPatch.context() as mp:
        seq = list(hands)
        mp.setattr(server_game, "pick_hand", lambda: seq.pop(0) if seq else "rock")
        for text in lines:
            await store.dispatch("temi", "child_say", {"text": text})
            steps.append({"group": group, "label": text, "says": store.state["dialog"].get("temi_says"),
                          "state": json.loads(json.dumps(store.state, ensure_ascii=False))})
    return steps


async def _real_steps() -> list:
    steps = []
    for group, lines, hands in REAL_GAMES:
        steps.extend(await _play_real(group, lines, hands))
    return steps


@pytest.fixture(scope="module")
def real_cards(tmp_path_factory):
    """서버(Store)가 만든 상태를 화면(app.js)에 차례로 넣은 뒤의 카드 — 이름(turn·round·last)이 서버와 맞는지."""
    if not NODE:
        pytest.skip("node 가 없어 Temi 게임 카드 시험을 건너뜀")
    steps = asyncio.run(_real_steps())
    f = tmp_path_factory.mktemp("temi_game_states") / "states.json"
    f.write_text(json.dumps(steps, ensure_ascii=False), encoding="utf-8")
    out = _run_harness(tmp_path_factory, str(f))["real"]
    assert isinstance(out, list), out
    return {(src["group"], step["label"]): step for src, step in zip(steps, out)}


def _r(results, name):
    r = results[name]
    assert "error" not in r, f"{name}: {r.get('error')}"
    return r


# ---------- TemiGame: 손·결과 글자 ----------

def test_hand_values_map_to_emoji_and_word(results):
    r = _r(results, "hands")
    assert r["rock"] == {"emoji": "✊", "word": "바위"}
    assert r["scissors"] == {"emoji": "✌️", "word": "가위"}     # U+FE0F 로 그림문자 모양을 고정
    assert r["paper"] == {"emoji": "✋", "word": "보"}
    assert r["bad"] is None and r["none"] is None and r["proto"] is None


def test_result_texts_follow_spec_examples(results):
    r = _r(results, "result_texts")
    assert r["rpsStart"] == "하나, 둘, 셋!"
    assert r["rpsTemi"] == "내가 이겼다!"                       # SPEC 19.7 예
    assert r["rpsChild"] == "지우 승리!"
    assert r["rpsDraw"] == "비겼다!"
    assert r["mjbStart"] == "공격 정하기!"                      # 묵찌빠는 먼저 가위바위보로 공격을 정한다 (19.4)
    assert r["mjbStartAttacker"] == "이제 지우 공격!"
    assert r["mjbToTemi"] == "이제 내가 공격!"                  # 19.4 예
    assert r["mjbToChild"] == "이제 지우 공격!"
    assert r["mjbWinChild"] == "묵찌빠! 지우 승리!"             # 19.4 예: 공격 라운드에서 같은 손
    assert r["mjbWinTemi"] == "묵찌빠! 내가 이겼다!"
    assert r["mjbDraw"] == "비겼다! 다시!"
    assert r["over"] == "게임 끝!"
    # 잘못된 손·결과 값은 판이 없는 것처럼
    assert r["badLast"] == "하나, 둘, 셋!"
    assert r["badResult"] == "하나, 둘, 셋!"


def test_sim_summary_line(results):
    r = _r(results, "summary")
    assert r["none"] == "-" and r["bad"] == "-"
    assert r["rps"] == "가위바위보 3판 · 지우 1 : 2 Temi · 마지막 지우 가위 / Temi 바위 → Temi 승"
    assert r["start"] == "가위바위보 · 지우 0 : 0 Temi · 마지막 없음"
    # 묵찌빠는 판 수를 쓰지 않는다: round 는 공격 정하기·비김까지 센 수라 "4판 0 : 1"처럼 헷갈린다 (점수가 이긴 판 수)
    assert r["mjb"] == "묵찌빠 · 지우 1 : 2 Temi · 공격 Temi · 마지막 지우 가위 / Temi 바위 → Temi 승"
    assert r["mjbDeciding"] == "묵찌빠 · 지우 1 : 2 Temi · 공격 정하는 중 · 마지막 없음"
    assert r["draw"].endswith("→ 비김")
    assert r["over"].endswith(" · 끝")


# ---------- TemiGameCard: 카드 HTML ----------

def test_card_shows_both_hands_score_and_result(results):
    r = _r(results, "card_basic")
    html = r["html"]
    assert "가위바위보" in html and "3판" in html
    assert "지우" in r["child"] and "✌️" in r["child"] and "가위" in r["child"]
    assert "Temi" in r["temi"] and "✊" in r["temi"] and "바위" in r["temi"]
    assert re.search(r"<b>1</b>\s*<i>:</i>\s*<b>2</b>", html)       # 왼쪽 아이 점수 : 오른쪽 Temi 점수
    assert "내가 이겼다!" in html
    assert " win" in r["temi"].split(">")[0] and " win" not in r["child"].split(">")[0]   # 이긴 쪽 강조
    assert "공격" not in html                                        # 가위바위보에는 공격 표시 없음
    assert r["none"] == "" and r["missing"] == "" and r["badKind"] == "" and r["noState"] == ""


def test_card_hides_temi_hand_before_reveal(results):
    r = _r(results, "card_hidden_before_reveal")
    html = r["html"]
    assert ">?<" in r["temi"] and ">?<" in r["child"]
    for e in ("✊", "✌", "✋"):
        assert e not in html, e                                      # 서버가 실어 보낸 다음 판 손(paper)을 그리지 않는다
    for side in (r["temi"], r["child"]):
        assert "gc-word\"></span>" in side and "unknown" in side     # 손 글자(바위·가위·보) 자리는 비어 있다
    assert "하나, 둘, 셋!" in html and "<b>0</b>" in html


def test_card_marks_mjb_attacker(results):
    r = _r(results, "card_mjb")
    assert "묵찌빠" in r["attack"]
    assert "공격" in r["attackTemi"] and "공격" not in r["attackChild"]
    assert " attack" in r["attackTemi"].split(">")[0]
    assert "이제 내가 공격!" in r["attack"]
    assert "공격" in r["childAttackChild"] and "공격" not in r["childAttackTemi"]
    assert "이제 지우 공격!" in r["childAttack"]
    assert "묵찌빠! 지우 승리!" in r["win"] and "gc-tag" not in r["win"]   # 이긴 뒤 새 판: 공격 표시 없음
    assert "gc-tag" not in r["rpsAttacker"]                           # 가위바위보는 attacker 가 와도 표시 안 함


def test_card_escapes_name_and_falls_back(results):
    r = _r(results, "card_escape_and_fallback_name")
    assert "<b>지우</b>" not in r["esc"] and "&lt;b&gt;지우&lt;/b&gt;" in r["esc"]
    assert "친구" in r["noName"]


HAND_EMOJI = ("✊", "✌", "✋")


def _hidden(side: str) -> bool:
    """그 쪽 손이 "?" 이고 그림문자·손 글자가 없다."""
    return ">?<" in side and "unknown" in side and not any(e in side for e in HAND_EMOJI) and "gc-word\"></span>" in side


def _prev(html: str) -> str:
    m = re.search(r'<div class="gc-prev">([^<]*)</div>', html)
    return m.group(1) if m else ""


def _result(html: str) -> str:
    m = re.search(r'<div class="gc-result">([^<]*)</div>', html)
    return m.group(1) if m else ""


def _title(html: str) -> str:
    m = re.search(r'<div class="gc-title">([^<]*)</div>', html)
    return m.group(1) if m else ""


def _side_of(html: str, who: str) -> str:
    """카드의 아이 쪽·Temi 쪽 조각 (하네스의 sideOf 와 같음)."""
    i = html.find('<div class="gc-side ' + who)
    if i < 0:
        return ""
    rest = html[i + 1:]
    m = re.search(r'<div class="gc-(side|mid)', rest)
    return rest if not m else rest[:m.start()]


def test_card_hides_hands_once_next_round_is_called(results):
    """한 판 결과 뒤 아이가 다시 말하면("응" → "좋아! 가위, 바위, 보!") 다음 판이다 — 지난 판 손을 크게 두면
    아이가 Temi 의 지금 손으로 읽는다 (SPEC 19.7 "공개 전엔 ?")."""
    r = _r(results, "card_called")
    assert "✊" in r["shownTemi"] and _result(r["shown"]) == "내가 이겼다!" and not _prev(r["shown"])
    assert _hidden(r["calledChild"]) and _hidden(r["calledTemi"])
    assert " win" not in r["calledTemi"].split(">")[0]
    assert _result(r["called"]) == "하나, 둘, 셋!"
    assert _prev(r["called"]) == "지난 판: 가위 vs 바위"                # 왼쪽 아이 : 오른쪽 Temi 순서
    assert re.search(r"<b>0</b>\s*<i>:</i>\s*<b>1</b>", r["called"])     # 점수는 그대로
    assert r["calledAgain"] == r["called"]                              # 같은 상태를 또 받아도 그대로
    assert "✋" in r["nextTemi"] and _result(r["next"]) == "내가 이겼다!" and not _prev(r["next"])
    assert r["cleared"] is None                                         # 게임이 없으면 기억도 지운다
    assert "✊" in r["fresh"] and not _prev(r["fresh"])                  # 새 게임의 첫 결과는 바로 보인다
    assert "✊" in r["restart"] and not _prev(r["restart"])
    assert "✊" in r["noSeen"] and not _prev(r["noSeen"])


def test_card_mjb_call_lines_hide_hands_at_once(results):
    """묵찌빠 비김·공격 전환은 결과 말이 곧바로 다음 판을 부른다("… 이제 내가 공격! 묵, 찌, 빠!"). 승리는 "한 판 더?"."""
    r = _r(results, "card_called_mjb")
    assert _hidden(r["attackChild"]) and _hidden(r["attackTemi"])
    assert _result(r["attack"]) == "이제 내가 공격!" and "gc-tag" in r["attackTemi"]
    assert _prev(r["attack"]) == "지난 판: 보 vs 가위"
    assert _hidden(r["drawnTemi"]) and _result(r["drawn"]) == "비겼다! 다시!" and _prev(r["drawn"]) == "지난 판: 가위 vs 가위"
    assert "✊" in r["winTemi"] and " win" in r["winTemi"].split(">")[0] and _result(r["win"]) == "묵찌빠! 내가 이겼다!"
    assert not _prev(r["win"])
    assert _hidden(r["winCalledTemi"]) and _result(r["winCalled"]) == "공격 정하기!"
    assert _prev(r["winCalled"]) == "지난 판: 바위 vs 바위"


def test_card_title_has_no_round_count_for_mjb(results):
    """묵찌빠 round 는 공격 정하기·비김 판까지 세므로 제목에 쓰지 않는다. 가위바위보는 "N판"."""
    assert _title(_r(results, "card_called_mjb")["attack"]) == "묵찌빠"
    assert _title(_r(results, "card_basic")["html"]) == "가위바위보 3판"


def test_app_hides_last_throw_after_child_answers(results):
    r = _r(results, "app_called")
    assert "✊" in _side_of(r["shown"], "temi")
    assert _hidden(_side_of(r["called"], "temi")) and _prev(r["called"]) == "지난 판: 가위 vs 바위"
    assert "✋" in _side_of(r["next"], "temi") and not _prev(r["next"])


def test_real_server_states_rps(real_cards):
    """서버를 그대로 돌린 상태: 결과 → "응"(다음 판 부름) → 다음 결과."""
    start = real_cards[("rps", "가위바위보 하자")]
    assert _hidden(start["child"]) and _hidden(start["temi"]) and _result(start["card"]) == "하나, 둘, 셋!"
    res = real_cards[("rps", "가위")]
    assert "✌" in res["child"] and "✊" in res["temi"] and _result(res["card"]) == "내가 이겼다!", res
    again = real_cards[("rps", "응")]
    assert again["says"] == "좋아! 가위, 바위, 보!"
    assert _hidden(again["child"]) and _hidden(again["temi"]), again
    assert _result(again["card"]) == "하나, 둘, 셋!" and _prev(again["card"]) == "지난 판: 가위 vs 바위"
    nxt = real_cards[("rps", "바위")]
    assert "✊" in nxt["child"] and "✋" in nxt["temi"] and not _prev(nxt["card"])
    assert _title(nxt["card"]) == "가위바위보 2판"


def test_real_server_states_mjb(real_cards):
    """묵찌빠: 공격 전환(곧바로 다음 판) → 같은 손 승리(두 손 공개) → "응"(공격 정하기). 제목에 판 수 없음."""
    to_temi = real_cards[("mjb", "보")]
    assert to_temi["says"].endswith("묵, 찌, 빠!")
    assert _hidden(to_temi["child"]) and _hidden(to_temi["temi"]), to_temi
    assert _result(to_temi["card"]) == "이제 내가 공격!" and _prev(to_temi["card"]) == "지난 판: 보 vs 가위"
    win = real_cards[("mjb", "묵")]
    assert "✊" in win["child"] and "✊" in win["temi"] and _result(win["card"]) == "묵찌빠! 내가 이겼다!", win
    again = real_cards[("mjb", "응")]
    assert _hidden(again["temi"]) and _result(again["card"]) == "공격 정하기!"
    for key in (("mjb", "보"), ("mjb", "묵"), ("mjb", "응")):
        assert _title(real_cards[key]["card"]) == "묵찌빠", key


# ---------- app.js ----------

def test_app_shows_card_only_on_game_screens(results):
    r = _r(results, "app_shows_card")
    for key in ("idle", "qsel", "done", "clear", "home", "back", "word", "banner"):
        assert r[key]["card"] and "gc-side" in r[key]["card"], key
        assert " game-on" in r[key]["cls"], key
    for key in ("none", "call", "refusal", "danger", "emergency", "running", "greeting"):
        assert r[key]["card"] is None, key
        assert "game-on" not in r[key]["cls"], key
    assert "<b>2</b><i>:</i><b>2</b>" in r["back"]["card"].replace(" ", "")   # 점수가 바뀌면 카드도 바뀐다
    assert " word-on" in r["word"]["cls"]                                    # 안전 단어 띠와 같이 (CSS 가 카드를 띠 아래로)
    assert " banner-on" in r["banner"]["cls"]


def test_app_without_card_module_does_not_break(results):
    r = _r(results, "app_without_card_module")
    assert r["card"] is None and "game-on" not in r["cls"]


# ---------- mock 프리셋 ----------

def test_mock_preset_game(results):
    r = _r(results, "mock_preset")
    assert "game" in r["keys"]
    assert r["base"] is None                                         # 기본 상태에는 게임 없음
    g = r["game"]
    assert set(g) <= SPEC_GAME_KEYS                                  # Temi 의 다음 손 같은 숨은 값이 없다 (19.2)
    assert g["kind"] == "rps" and g["stage"] == "ready" and g["last"]["result"] in ("child", "temi", "draw")
    assert r["phase"] == "quest_select" and r["overlay"] is None and r["listening"] is True
    assert r["says"]


# ---------- 파일 글자 확인 ----------

def test_index_has_card_element_and_script_order():
    html = (WEB / "temi" / "index.html").read_text(encoding="utf-8")
    assert re.search(r'<div id="game-card" class="game-card"[^>]*hidden', html)
    i_common = html.index('src="screens/common.js"')
    i_game = html.index('src="../shared/game.js"')
    i_card = html.index('src="game_card.js"')
    i_app = html.index('src="app.js"')
    assert i_common < i_card and i_game < i_card < i_app


def test_mock_key_and_hint():
    app = (WEB / "temi" / "app.js").read_text(encoding="utf-8")
    assert "';': 'game'" in app
    assert "; 게임" in app                                            # dev 바 안내에 키 설명


def test_sim_has_game_line():
    html = (WEB / "sim" / "index.html").read_text(encoding="utf-8")
    js = (WEB / "sim" / "app.js").read_text(encoding="utf-8")
    assert 'id="chip-game"' in html and '/shared/game.js' in html
    assert html.index('/shared/game.js') < html.index('src="app.js"')
    assert "TemiGame" in js and "chip-game" in js


def test_css_keeps_card_clear_of_bands():
    css = (WEB / "temi" / "styles.css").read_text(encoding="utf-8")
    for sel in (".game-card", ".game-on .listen-note", ".word-on .game-card", ".banner-on .game-card",
                ".word-on.game-on .listen-note", ".banner-on.game-on .listen-note", ".game-on .qsel .cards", ".game-on .clear"):
        assert re.search(r"(^|\n|,\s*)" + re.escape(sel) + r"\s*[{,]", css), sel

    def top(sel):
        m = re.search(r"(?:^|\n)" + re.escape(sel) + r"\s*\{[^}]*?(?<![-\w])top:\s*(\d+)px", css)
        assert m, sel
        return int(m.group(1))

    def height(sel):
        m = re.search(r"(?:^|\n)" + re.escape(sel) + r"\s*\{[^}]*?(?<![-\w])height:\s*(\d+)px", css)
        assert m, sel
        return int(m.group(1))

    card_h = height(".game-card")
    band_h = 64                                                       # .word-band: 26px×1.3 + 위아래 12px + 테두리 3px×2
    assert top(".game-card") >= top(".listen-note")                  # 시계·점수 줄 아래
    assert top(".game-on .listen-note") >= top(".game-card") + card_h
    assert top(".word-on .game-card") >= top(".word-band") + band_h
    assert top(".word-on.game-on .listen-note") >= top(".word-on .game-card") + card_h
    assert top(".banner-on .game-card") >= top(".banner-on .listen-note")
    assert top(".banner-on.game-on .listen-note") >= top(".banner-on .game-card") + card_h
    assert top(".banner-on.word-on .game-card") >= top(".banner-on .word-band") + band_h
    # 카메라 창(오른쪽 위 176px)과 가로로 겹치지 않는다: 가운데 카드 폭의 반 + 카메라 창 폭 + 오른쪽 여백 ≤ 화면 폭의 반
    m = re.search(r"(?:^|\n)\.game-card\s*\{[^}]*?(?<![-\w])width:\s*(\d+)px", css)
    assert m and int(m.group(1)) // 2 + 176 + 40 <= 640


def _css_px(css: str, sel: str, prop: str) -> int:
    m = re.search(r"(?:^|\n|,\s*)" + re.escape(sel) + r"\s*(?:,[^{]*)?\{[^}]*?(?<![-\w])" + re.escape(prop) + r":\s*(\d+)px", css)
    assert m, (sel, prop)
    return int(m.group(1))


def test_css_three_bands_keep_quest_cards_clear():
    """원격 배너 + 안전 단어 띠 + 게임 카드가 같이 뜰 때(20초): 퀘스트 카드는 듣기 안내 아래에서 시작하고
    아래 줄(.qsel .bottom: 800-46-98 = 656) 위에서 끝난다. 끝 화면 문구도 듣기 안내 아래."""
    css = (WEB / "temi" / "styles.css").read_text(encoding="utf-8")
    combo = ".banner-on.word-on.game-on"
    screen_top = _css_px(css, ".banner-on .screen", "padding-top")                       # 160
    note_bottom = _css_px(css, combo + " .listen-note", "top") + 34                      # 듣기 안내 높이 34 (실측)
    cards_top = screen_top + _css_px(css, combo + " .qsel .cards", "margin-top")
    assert cards_top >= note_bottom
    assert re.search(re.escape(combo + " .qsel .cards .qcard") + r"\s*\{[^}]*min-height:\s*0", css)
    for part in (".sub", ".badges"):
        assert re.search(re.escape(combo + " .qsel .qcard " + part) + r"\s*[,{][^}]*display:\s*none", css), part
    assert screen_top + _css_px(css, combo + " .clear", "padding-top") >= note_bottom


def test_css_compact_quest_cards_fit_with_bands():
    """퀘스트 4개 이상(작은 카드 두 줄) + 게임 카드 + 원격 배너나 안전 단어 띠: 배지를 숨겨 아래 줄 위에서 끝난다
    (실측: 숨기기 전 336~694/710 이 아래 줄 656 과 겹침). 셋이 한꺼번이면 아이콘도 숨기고 제목을 번호 동그라미와 겹치지 않게."""
    css = (WEB / "temi" / "styles.css").read_text(encoding="utf-8")
    for combo in (".banner-on.game-on", ".word-on.game-on"):
        sel = combo + " .qsel .cards.compact .qcard .badges"
        assert re.search(re.escape(sel) + r"\s*[,{][^}]*display:\s*none", css), sel
    triple = ".banner-on.word-on.game-on .qsel .cards.compact .qcard"
    assert re.search(re.escape(triple + " .icon") + r"\s*\{[^}]*display:\s*none", css)
    assert re.search(re.escape(triple + " .title") + r"\s*\{[^}]*margin-top:\s*0", css)
    assert re.search(re.escape(triple + " .title") + r"\s*\{[^}]*padding-right:\s*(\d+)px", css)


def test_css_big_quest_cards_fit_with_one_band():
    """퀘스트 2~3개(큰 카드) + 게임 카드 + 원격 배너나 안전 단어 띠 하나: 카드가 336 에서 시작해 높이 322(실측)로
    아래 줄(656)을 2px 덮었다 → 위아래 안쪽 여백을 줄여 아래 줄 위에서 끝나게 (작은 카드 compact 는 따로)."""
    css = (WEB / "temi" / "styles.css").read_text(encoding="utf-8")
    for combo in (".banner-on.game-on", ".word-on.game-on"):
        sel = combo + " .qsel .cards:not(.compact) .qcard"
        m = re.search(r"(?:^|\n|,\s*)" + re.escape(sel) + r"\s*[,{][^}]*?padding-top:\s*(\d+)px[^}]*padding-bottom:\s*(\d+)px", css)
        assert m, sel
        assert 322 - (30 - int(m.group(1))) - (30 - int(m.group(2))) + 336 <= 650     # .qcard 기본 위아래 30px
