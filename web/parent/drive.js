/* 부모 앱 ⑨ 방향 조작 — 버튼을 누르고 있는 동안만 Temi 가 천천히 움직인다 (SPEC 26.1, 팀 확정 전 반영안 · 실기기 미검증).
 * - 누르면 바로, 그 뒤 200 ms 마다 cmd remote_drive {client, hold, seq, dir} 를 보내고, 끝나면 dir "stop" 을 한 번 보낸다.
 *   client: 화면을 열 때마다 새로 정하는 글자 · hold: 누를 때마다 +1 · seq: 보낼 때마다 +1 (서버가 늦게 온 명령을 버리는 데 쓴다).
 *   방향 명령에는 보낸 시각 at(서버 시계 ms)을 싣는다 — 서버가 0.5초 넘게 묵은 명령을 버린다(Wi-Fi 가 막혔다 풀릴 때 밀린 명령, SPEC 26.5).
 *   서버 시계는 drive_sync {id, t} 를 보내고 돌아온 {t, at} 으로 맞춘다(붙을 때·누를 때·누르는 동안 1초마다).
 * - 멈추는 때: 손을 뗌(pointerup) · 마우스 왼쪽 버튼만 뗌(pointermove 의 buttons) · pointercancel · 포인터 잡기를 잃음 · 창이 초점을 잃음 · 화면이 가려짐 · 페이지를 떠남 · ⑨ 화면을 떠남·연결 종료(app.js) ·
 *   서버와 끊김 · 서버가 누르기를 끝냄(다른 이동·긴급·Temi 쪽 문제 → robot.drive.why). 끝난 누르기는 손을 떼고 다시 눌러야 한다.
 * - 누르는 동안 app.js 는 서버 상태로 화면을 다시 그리지 않는다(누르고 있는 버튼이 사라지면 안 된다) → 끝나면 onEnd 로 밀린 그리기를 한다.
 * - 쓸 수 없을 때(긴급·연결 전·로봇 화면 없음·옛 Temi 앱·통화 중)는 버튼을 끄고 까닭을 보인다 — 되는 척하지 않는다. 서버도 같은 까닭으로 거절한다(drive.block_reason).
 * 옛 웹뷰 규칙(부모 앱은 경고만): ?.·??·객체 spread·async 를 쓰지 않는다. */
(function (global) {
  const CMD = 'remote_drive';
  const SYNC_CMD = 'drive_sync';
  const SEND_MS = 200;
  const SYNC_EVERY_MS = 1000;
  const SYNC_GOOD_MS = 300;       // 왕복이 이보다 짧으면 새 값으로 바꾼다. 길면(연결이 막힘) 더 나은 값이 없을 때만 쓴다
  let mine = null;                // 이 화면의 client — 서버 상태 robot.drive.client 와 견준다
  /* [서버 방향, 버튼 이름(화면 읽기), 자리 class] — 왼쪽·오른쪽은 제자리에서 돈다 */
  const DIRS = [['forward', '앞으로 가기', 'u'], ['left', '왼쪽으로 돌기', 'l'], ['right', '오른쪽으로 돌기', 'r'], ['back', '뒤로 가기', 'd']];
  const GUIDE = '누르는 동안만 천천히 움직여요. 카메라를 보면서 눌러 주세요.';
  const ENDED = {
    move: '다른 이동이 시작돼서 멈췄어요. 다시 누르면 움직여요.',
    temi: 'Temi가 지금은 움직일 수 없대요. 잠시 뒤 다시 눌러 주세요.',
    lost: '연결이 끊겨서 멈췄어요. 다시 눌러 주세요.',
    timeout: '연결이 느려서 멈췄어요. 다시 눌러 주세요.',
  };
  const STOP_WHY = ['move', 'temi', 'blocked', 'lost'];      // 서버가 이 까닭으로 끝냈으면 누르기도 끝낸다

  /* 지금 방향 조작을 쓸 수 없는 까닭, 쓸 수 있으면 '' */
  function blockText(S) {
    const r = (S && S.robot) || {};
    const e = S && S.safety && S.safety.emergency;
    if ((S && S.overlay === 'emergency') || (e && e.active)) return '긴급 통화 중에는 방향 조작을 쓸 수 없어요.';
    if (!r.remote_connected) return '원격 연결이 되면 방향 조작을 쓸 수 있어요.';
    if (!r.bridge) return '로봇 Temi 화면이 서버에 연결돼 있지 않아서 움직일 수 없어요.';
    if (r.bridge.drive !== true) return `Temi 앱을 업데이트해야 방향 조작을 쓸 수 있어요. (지금 ${versionText(r.bridge.version)})`;
    if (S.overlay === 'danger_door' || S.overlay === 'safety_hold' || (S.safety && S.safety.safety_mode)) return 'Temi가 안전 안내를 하는 중이라 지금은 조종할 수 없어요.';
    const d = r.drive || {};
    if (d.on && d.client && d.client !== mine) return '다른 휴대폰에서 조종하고 있어요. 그쪽이 손을 떼면 쓸 수 있어요.';
    const n = S.call && S.call.native;
    if (n && (n.state === 'dialing' || n.state === 'connected')) return '영상통화 중에는 temi 앱에서 조종해 주세요.';
    return '';
  }
  function versionText(v) { const m = /(\d+\.\d+)/.exec(String(v || '')); return m ? `${m[1]} 버전` : '옛 버전'; }
  function noteText(S) {
    const d = (S && S.robot && S.robot.drive) || {};
    return blockText(S) || (!d.on && ENDED[d.why]) || GUIDE;
  }
  function esc(s) { return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }

  function pad(S) {
    const off = blockText(S) ? ' disabled' : '';
    return `<div class="dpad" role="group" aria-label="방향 조작 — 누르는 동안 움직여요">${DIRS.map((d) =>
      `<button type="button" class="${d[2]}" data-drive="${d[0]}" aria-label="${d[1]}"${off}><i></i></button>`).join('')}</div>`;
  }
  function note(S) { return `<div class="hint drive-note" role="status">${esc(noteText(S))}</div>`; }

  /* opts: send(name, payload) · getState() · isConnected() · onEnd() · onWait()(시계를 아직 못 맞춰 움직이지 않음) */
  function create(opts) {
    const client = `p${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
    mine = client;
    let hold = 0, seq = 0;
    let clock = null, syncAt = 0;      // { rtt, off } 서버 시계 = Date.now() + off
    let cur = null;          // { dir, pointer(포인터 id | 'key'), el, timer, seenOn }

    function send(dir) {
      seq += 1;
      const p = { client: client, hold: hold, seq: seq, dir: dir };
      if (dir !== 'stop') p.at = Math.round(Date.now() + clock.off);
      opts.send(CMD, p);
    }
    function sync() { syncAt = Date.now(); opts.send(SYNC_CMD, { id: client, t: syncAt }); }
    function onSync(m) {
      const rtt = Date.now() - Number(m.t);
      if (m.id !== client || !(rtt >= 0)) return;
      if (!clock || rtt <= SYNC_GOOD_MS || rtt <= clock.rtt) clock = { rtt: rtt, off: Number(m.at) - Number(m.t) - rtt / 2 };
    }
    /* 서버와 붙음·끊김 (app.js). 서버가 다시 켜지면 시계가 처음부터라 새로 맞춘다 */
    function online(on) {
      if (!on) { release(); clock = null; return; }
      clock = null; sync();
    }
    function usable() { return opts.isConnected() && !blockText(opts.getState()); }
    function press(dir, el, pointer) {
      if (cur || !usable()) return false;
      if (!clock || Date.now() - syncAt >= SYNC_EVERY_MS) sync();
      if (!clock) { if (opts.onWait) opts.onWait(); return false; }
      hold += 1;
      cur = { dir: dir, pointer: pointer, el: el, seenOn: false, timer: setInterval(tick, SEND_MS) };
      if (el && el.classList) el.classList.add('on');
      send(dir);
      return true;
    }
    function tick() {
      if (!cur) return;
      if (!usable()) { release(); return; }
      if (Date.now() - syncAt >= SYNC_EVERY_MS) sync();
      send(cur.dir);
    }
    function release() {
      if (!cur) return false;
      const c = cur;
      cur = null;
      clearInterval(c.timer);
      if (c.el && c.el.classList) c.el.classList.remove('on');
      send('stop');
      if (opts.onEnd) opts.onEnd();
      return true;
    }
    /* 서버 상태가 왔다: 쓸 수 없게 됐거나 서버가 이 누르기를 끝냈으면 멈춘다 */
    function onState(S) {
      if (!cur) return;
      const d = (S && S.robot && S.robot.drive) || {};
      if (d.on) cur.seenOn = true;
      else if (cur.seenOn && STOP_WHY.indexOf(d.why) >= 0) { release(); return; }
      if (blockText(S)) release();
    }

    function buttonOf(e) { const t = e.target; return t && t.closest ? t.closest('[data-drive]') : null; }
    function listen(doc, win) {
      doc.addEventListener('pointerdown', (e) => {
        const el = buttonOf(e);
        if (!el || el.disabled || (e.button != null && e.button > 0)) return;
        e.preventDefault();
        if (!press(el.getAttribute('data-drive'), el, e.pointerId)) return;
        try { el.setPointerCapture(e.pointerId); } catch (err) { /* 잡기를 못 해도 아래 document 의 pointerup 이 받는다 */ }
      });
      ['pointerup', 'pointercancel', 'lostpointercapture'].forEach((type) => {
        doc.addEventListener(type, (e) => { if (cur && cur.pointer === e.pointerId) release(); }, true);
      });
      /* 마우스: 다른 버튼도 누르고 있으면 왼쪽 버튼을 떼도 pointerup 이 오지 않고 buttons 만 바뀐 pointermove 가 온다 */
      doc.addEventListener('pointermove', (e) => {
        if (cur && cur.pointer === e.pointerId && typeof e.buttons === 'number' && (e.buttons & 1) === 0) release();
      }, true);
      /* 길게 누르면 뜨는 메뉴·글자 고르기가 누르기를 끊지 않게 */
      doc.addEventListener('contextmenu', (e) => { if (buttonOf(e)) e.preventDefault(); });
      /* 키보드: 스페이스·엔터를 누르고 있는 동안 */
      doc.addEventListener('keydown', (e) => {
        const el = e.key === ' ' || e.key === 'Enter' ? buttonOf(e) : null;
        if (!el || el.disabled) return;
        e.preventDefault();
        if (!e.repeat) press(el.getAttribute('data-drive'), el, 'key');
      });
      doc.addEventListener('keyup', (e) => { if (cur && cur.pointer === 'key' && (e.key === ' ' || e.key === 'Enter')) release(); });
      doc.addEventListener('focusout', () => { if (cur && cur.pointer === 'key') release(); });
      doc.addEventListener('visibilitychange', () => { if (doc.hidden) release(); });
      win.addEventListener('blur', release);
      win.addEventListener('pagehide', release);
    }
    return { press, release, onState, onSync, online, listen, held: () => !!cur };
  }

  global.ParentDrive = { create, pad, note, blockText, noteText, CMD, SYNC_CMD, SEND_MS };
})(window);
