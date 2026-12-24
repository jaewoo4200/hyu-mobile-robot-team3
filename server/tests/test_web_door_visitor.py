"""화면 시험 — 현관 확인 door_visitor (2026-12-18 사용자 결정, 팀 확정 전 반영안).

test_web_charge_battery.py 와 같은 방식(그 시험의 가짜 DOM·가짜 시계·loadPure 를 그대로 빌려 씀): 화면 JS 를 node 의 vm 안에서 돌린다.
node 가 없으면 건너뛴다. 서버 쪽 흐름은 test_door_visitor.py 가 맡고, 여기서는 상태 이름(safety.visitor {step, approval_id, heard,
quiet}, approval type door_visitor, phase parent_home, cmd door_visitor {answer})만 믿는다.

- web/temi/screens/door_visitor.js: overlay door_visitor 화면(단계 제목·Temi 말·경계 문구), phase parent_home 화면. app.js 의 화면 고르기.
- web/parent/door_visitor.js: 홈·⑦ 배너([아니에요]/[제가 왔어요], 경계 중 [경계 풀기]/[제가 왔어요], 들은 말, 카메라), ⑦ 결과 글, mock 흐름.
- web/parent/app.js: 서버 모드에서 배너 버튼 → POST /api/cmd door_visitor (role parent), 카드 승인 토스트, ?mock=1&preset=door_visitor 흐름.
"""
import json
import re
import shutil
import subprocess

import pytest

from tests.test_web_charge_battery import HARNESS as CHARGE_HARNESS
from tests.test_web_charge_battery import WEB

NODE = shutil.which("node")
_MARK = "/* ---------- 상태 견본 ---------- */"

SCENARIOS = r"""
const S = {};
function visitorState(step, extra) {
  return Object.assign({ day: '2026-12-18', now: '18:42', now_iso: iso(T0), child: { name: '지우', age_band: 'lower' }, phase: 'quest_select',
    overlay: 'door_visitor', score: { today: 30, goal: 60, reward: '게임 20분' }, quests: [{ id: 'q_toy', type: 'toy_rescue', title: '장난감 구조대', status: 'done', points: 30, order: 1 }],
    toys: [], parent: { eta: '19:00', delay_min: 0, notifications: [], messages: [],
      approvals: [{ id: 'a7', type: 'door_visitor', title: '현관문이 열렸어요 18:42. 지금 오셨어요?', detail: 'd', status: 'pending', created_at: '18:42',
        options: ['아니에요', '제가 왔어요'], result: null }] },
    safety: { visitor: step ? { step: step, approval_id: 'a7', heard: null, quiet: false } : null },
    dialog: { temi_says: '누구세요? 엄마예요?' }, log: [], call: { status: 'none' }, robot: { location: 'entrance', moving_to: null } }, extra || {});
}

/* ---------- Temi 화면 ---------- */
S.temi_screens = () => {
  const ctx = loadPure(['temi/screens/common.js', 'temi/screens/door_visitor.js']);
  const T = ctx.TemiScreens;
  const going = T.door_visitor.render(visitorState('going', { dialog: { temi_says: '잠깐 누가 왔는지 보고 올게, 여기 있어!' } }));
  const asking = T.door_visitor.render(visitorState('asking'));
  const alert = T.door_visitor.render(visitorState('alert', { dialog: { temi_says: '어른이 올 때까지 <나랑> 같이 있자.' } }));
  const noVisitor = T.door_visitor.render(visitorState(null));
  const home = T.parent_home.render(visitorState(null, { phase: 'parent_home', overlay: null }));
  return { going: going.html, asking: asking.html, alert: alert.html, noVisitor: noVisitor.html, home: home.html, homeClock: home.clock };
};

/* ---------- 부모 앱 모듈 ---------- */
S.parent_module = () => {
  const D = loadPure(['parent/door_visitor.js']).ParentDoorVisitor;
  const asking = visitorState('asking');
  asking.safety.visitor.heard = '택배<예요>';
  const quiet = visitorState('going');
  quiet.safety.visitor.quiet = true;
  const labels = ['parent_home', 'not_parent', 'child_out', 'cleared', null].map((r) => D.resultLabel({ type: 'door_visitor', result: r }));
  const other = D.resultLabel({ type: 'reward', result: 'parent_home' });
  // mock: 프리셋 → 아니에요(경계) → 제가 왔어요(귀가)
  const st = visitorState(null, { overlay: null, phase: 'quest_running', parent: { approvals: [], notifications: [], messages: [] }, safety: {} });
  const presetOk = D.mockPreset(st, 'door_visitor');
  const presetOther = D.mockPreset(visitorState(null), 'temi_low');
  const afterPreset = plain(st);
  const checkNone = D.mockCheck(visitorState(null), 'door_visitor', { answer: 'home' });
  const checkLater = D.mockCheck(st, 'approve', { approval_id: 'a_door', decision: 'later' });
  D.mockCmd(st, { answer: 'not_home' });
  const afterNo = plain(st);
  D.mockCmd(st, { answer: 'home' });
  const afterHome = plain(st);
  // 카메라 자리: 높이가 정해져 있고, 사진이 없다고 알려지면 다음 그리기부터 접는다
  const box = { style: {} };
  D.cam({ parentNode: box }, false);
  const camMissing = { box: box.style.display, banner: D.banner(visitorState('asking')) };
  D.cam({ parentNode: box }, true);
  const camBack = { box: box.style.display, banner: D.banner(visitorState('asking')) };
  const quietAlert = visitorState('alert');
  quietAlert.safety.visitor.quiet = true;
  return { camMissing, camBack, quietAlert: D.banner(quietAlert), empty: D.banner(visitorState(null)), old: D.banner({ phase: 'idle' }), asking: D.banner(asking), alert: D.banner(visitorState('alert')),
    quiet: D.banner(quiet), labels, other, toast: D.toastFor('home'), presetOk, presetOther, afterPreset, checkNone, checkLater, afterNo, afterHome };
};

/* ---------- 부모 앱 app.js (서버 모드·mock 모드) ---------- */
function parentApp(fetchReply, search) {
  const dom = makeDom(), clock = makeClock();
  const fetched = [], sent = [];
  const cbs = {};
  const client = { role: 'parent', cmd(name, payload) { sent.push({ name, payload }); }, onState(h) { cbs.state = h; return client; },
    onEvent(h) { cbs.event = h; return client; }, onStatus(h) { cbs.status = h; return client; }, onRobot() { return client; },
    onClock(h) { cbs.clock = h; return client; } };
  const ctx = baseCtx(dom, clock, {
    TemiQuestClient: { connect: () => client },
    fetch: (url, opts) => { fetched.push({ url, body: opts && opts.body ? JSON.parse(opts.body) : null }); return Promise.resolve(fetchReply || { ok: true, status: 200, json: () => Promise.resolve({ ok: true }) }); },
  });
  ctx.location.search = search || '';
  ['shared/room_air.js', 'parent/room_air.js', 'shared/battery.js', 'parent/charge.js', 'parent/door_visitor.js', 'parent/app.js']
    .forEach((f) => vm.runInContext(read(f), ctx, { filename: f }));
  return {
    state: (s) => cbs.state(s), screen: () => dom.get('#screen').innerHTML, toast: () => dom.get('#toast'), fetched, sent, ctx,
    click: (act, arg) => (dom.docListeners.click || []).forEach((fn) => fn({ target: { closest: () => ({ disabled: false, dataset: { act, arg } }) } })),
  };
}
S.parent_server = async () => {
  const app = parentApp();
  app.state(visitorState('asking'));
  const home = app.screen();
  app.click('doorVisitor', 'home');
  await tick(); await tick();
  const toastHome = app.toast().innerHTML;
  app.click('approve', 'a7|declined');
  await tick();
  const toastNo = app.toast().innerHTML;
  app.click('go', 'approvals');
  const approvals = app.screen();
  const resolved = visitorState(null, { overlay: null, phase: 'parent_home' });
  resolved.parent.approvals[0].status = 'approved';
  resolved.parent.approvals[0].result = 'parent_home';
  app.state(resolved);
  const approvalsDone = app.screen();
  return { home, fetched: plain(app.fetched), sent: plain(app.sent), toastHome, toastNo, approvals, approvalsDone };
};
S.parent_rejected = async () => {
  const app = parentApp({ ok: false, status: 400, json: () => Promise.resolve({ detail: '지금 확인할 현관문 열림이 없어요' }) });
  app.state(visitorState('asking'));
  app.click('doorVisitor', 'home');
  await tick(); await tick(); await tick();
  return { toast: app.toast().innerHTML };
};
S.parent_mock = async () => {
  const app = parentApp(null, '?mock=1&preset=door_visitor');
  const before = app.screen();
  app.click('doorVisitor', 'not_home');
  await tick(); await tick();
  const alert = app.screen();
  app.click('doorVisitor', 'home');
  await tick(); await tick();
  const after = app.screen();
  app.click('go', 'approvals');
  const approvals = app.screen();
  app.click('doorVisitor', 'clear');                 // 끝난 뒤 — mock 도 서버처럼 거절 사유
  await tick(); await tick();
  return { before, alert, after, approvals, toast: app.toast().innerHTML, fetched: app.fetched.length };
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
        pytest.skip("node 가 없어 현관 확인 화면 시험을 건너뜀")
    assert _MARK in CHARGE_HARNESS                               # 빌려 쓰는 가짜 DOM·시계·loadPure 가 그대로 있는지
    d = tmp_path_factory.mktemp("door_visitor_harness")
    h = d / "harness.js"
    h.write_text(CHARGE_HARNESS.split(_MARK)[0] + SCENARIOS, encoding="utf-8")
    p = subprocess.run([NODE, str(h), str(WEB)], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def _r(results, name):
    r = results[name]
    assert not (isinstance(r, dict) and set(r) == {"error"}), f"{name}: {r['error']}"
    return r


# ---------- Temi 화면 ----------
def test_temi_visitor_screen_titles_follow_step(results):
    r = _r(results, "temi_screens")
    assert "누가 왔는지 보고 올게" in r["going"] and "잠깐 누가 왔는지 보고 올게, 여기 있어!" in r["going"]
    assert "누구세요?" in r["asking"] and "엄마 앱으로 확인하고 있어" in r["asking"]
    assert "어른이 올 때까지 같이 있자" in r["alert"] and "문 쪽으로 가지 마" in r["alert"]
    assert "&lt;나랑&gt;" in r["alert"] and "<나랑>" not in r["alert"]          # 서버 말은 이스케이프
    assert "현관문이 열렸어" in r["noVisitor"]                                   # 옛 서버(visitor 없음)도 깨지지 않는다


def test_temi_parent_home_screen(results):
    r = _r(results, "temi_screens")
    assert "다녀오셨어요!" in r["home"] and "30점" in r["home"] and "끝낸 퀘스트 1개" in r["home"] and r["homeClock"] is True


def test_temi_app_picks_visitor_screen_before_break_and_parent_home_phase():
    app = (WEB / "temi" / "app.js").read_text(encoding="utf-8")
    pick = app[app.index("function pickScreen"):app.index("function render()")]
    assert pick.index("'door_visitor'") < pick.index("'refusal'")          # 쉬는 시간 위에도 현관 확인 화면
    assert pick.index("'call'") < pick.index("'door_visitor'")
    assert "case 'parent_home': return 'parent_home';" in pick
    html = (WEB / "temi" / "index.html").read_text(encoding="utf-8")
    assert html.index('src="screens/common.js"') < html.index('src="screens/door_visitor.js"') < html.index('src="app.js"')


# ---------- 부모 앱 모듈 ----------
def test_parent_banner_only_while_checking(results):
    r = _r(results, "parent_module")
    assert r["empty"] == "" and r["old"] == ""


def test_parent_banner_buttons_heard_and_camera(results):
    r = _r(results, "parent_module")
    a = r["asking"]
    assert re.search(r'data-act="doorVisitor" data-arg="not_home">아니에요<', a)
    assert re.search(r'data-act="doorVisitor" data-arg="home">제가 왔어요<', a)
    assert "현관문이 열렸어요 18:42. 지금 오셨어요?" in a and "택배&lt;예요&gt;" in a
    assert "/api/camera/latest.jpg?t=" in a and 'data-arg="remote"' in a
    alert = r["alert"]
    assert "현관문이 열렸는데 확인이 안 돼요" in alert and 'data-arg="clear">경계 풀기<' in alert and 'data-arg="home"' in alert
    assert 'data-arg="not_home"' not in alert
    assert "부모 앱으로만" in r["quiet"]


def test_parent_camera_box_keeps_its_height(results):
    r = _r(results, "parent_module")
    # 사진을 받기 전에도 자리가 잡혀 있어 아래 답 버튼이 움직이지 않는다
    assert re.search(r'class="door-cam-box" style="display:block;height:180px', r["camBack"]["banner"]) and r["camBack"]["box"] == "block"
    assert re.search(r'class="door-cam-box" style="display:none', r["camMissing"]["banner"]) and r["camMissing"]["box"] == "none"
    assert "max-height" not in r["asking"]


def test_parent_alert_text_does_not_claim_temi_is_there_while_busy(results):
    r = _r(results, "parent_module")
    assert "아이 곁에 있어요" not in r["quietAlert"] and "다른 일을 마치면" in r["quietAlert"]


def test_parent_result_labels_and_toast(results):
    r = _r(results, "parent_module")
    assert r["labels"] == ["집에 왔어요", "아니라고 함", "아이가 나갔어요", "경계를 풀었어요", None] and r["other"] is None
    assert r["toast"][0] == "success"


def test_parent_mock_rules_follow_server(results):
    r = _r(results, "parent_module")
    assert r["presetOk"] is True and r["presetOther"] is False
    assert r["afterPreset"]["safety"]["visitor"]["step"] == "asking" and r["afterPreset"]["parent"]["approvals"][0]["type"] == "door_visitor"
    assert r["checkNone"] == "지금 확인할 현관문 열림이 없어요" and "현관 확인은" in r["checkLater"]
    assert r["afterNo"]["safety"]["visitor"]["step"] == "alert" and r["afterNo"]["parent"]["approvals"][0]["status"] == "declined"
    home = r["afterHome"]
    assert home["safety"]["visitor"] is None and home["phase"] == "parent_home" and home["parent"]["approvals"][0]["result"] == "parent_home"


# ---------- 부모 앱 app.js ----------
def test_parent_home_shows_banner_and_sends_answer_as_parent(results):
    r = _r(results, "parent_server")
    assert "door-visitor" in r["home"] and r["home"].index("door-visitor") < r["home"].index("오늘 할 일")
    assert r["fetched"] == [{"url": "/api/cmd", "body": {"role": "parent", "name": "door_visitor", "payload": {"answer": "home"}}}]
    assert "집에 오신 걸 Temi에게 알렸어요" in r["toastHome"]


def test_parent_card_answer_uses_door_words(results):
    r = _r(results, "parent_server")
    assert {"name": "approve", "payload": {"approval_id": "a7", "decision": "declined"}} in r["sent"]
    assert "아이 곁을 지키고" in r["toastNo"] and "거절했어요" not in r["toastNo"]
    assert "현관 확인" in r["approvals"] and 'data-arg="a7|declined">아니에요<' in r["approvals"]
    assert "집에 왔어요" in r["approvalsDone"] and "처리한 요청" in r["approvalsDone"]


def test_parent_rejected_answer_shows_reason(results):
    r = _r(results, "parent_rejected")
    assert "현관 확인을 보내지 못했어요" in r["toast"] and "열림이 없어요" in r["toast"]


def test_parent_mock_mode_flow(results):
    r = _r(results, "parent_mock")
    assert "door-visitor" in r["before"] and "택배예요" in r["before"]
    assert "경계 풀기" in r["alert"] and "확인이 안 돼요" in r["alert"]
    assert "door-visitor" not in r["after"]
    assert "집에 왔어요" in r["approvals"]
    assert "열림이 없어요" in r["toast"] and r["fetched"] == 0                    # mock 은 서버에 보내지 않는다


def test_parent_page_loads_module_before_app():
    html = (WEB / "parent" / "index.html").read_text(encoding="utf-8")
    assert html.index('src="charge.js"') < html.index('src="door_visitor.js"') < html.index('src="app.js"')
