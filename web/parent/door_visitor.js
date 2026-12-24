/* 부모 앱 현관 확인 (2026-12-18 사용자 결정, 팀 확정 전 반영안). app.js 가 홈·⑦ 승인 요청 화면 맨 위에 banner(S) 를 그린다.
 * - 서버 safety.visitor {step: going|asking|waiting|alert, approval_id, heard, quiet, alert_why} | null — 없으면(옛 서버·확인 없음) ''.
 * - 버튼: data-act="doorVisitor" data-arg="home|not_home|clear" → app.js 가 cmd door_visitor {answer} 를 보낸다(role parent).
 *   확인 중: [아니에요] [제가 왔어요] · 경계 중: [경계 풀기] [제가 왔어요]. 같은 확인 카드(approval type door_visitor)는 ⑦ 목록에도 있다
 *   (첫 버튼 "아니에요" → declined, 둘째 "제가 왔어요" → approved — 기존 승인 카드 그대로).
 * - 카메라: 라즈베리파이 웹캠 최근 프레임(/api/camera/latest.jpg, ⑨ 원격 화면과 같은 주소)을 그릴 때마다 새로 받아 보인다. 없으면 숨긴다.
 *   app.js 는 상태가 올 때마다(3초마다) 화면을 통째로 다시 그린다 → 사진 자리를 180px 로 잡아 두고 마지막 결과(camOk)를 기억해,
 *   새 사진을 받는 동안 아래 답 버튼이 위아래로 움직이지 않게 한다.
 *   [Temi 연결해서 보기] → ⑨ 원격 화면(원격 연결을 켜면 Temi 는 현관 확인을 부모 앱에 맡긴다).
 * - ⑦ 카드의 결과 글(resultLabel)·토스트 글(toastFor)·?mock=1 상태·명령·프리셋(door_visitor, door_alert)도 여기에 둔다(app.js 를 키우지 않게).
 * 옛 웹뷰 규칙(부모 앱은 경고만): ?.·??·객체 spread·async 를 쓰지 않는다. */
(function (global) {
  const TYPE = 'door_visitor';
  const CAMERA_URL = '/api/camera/latest.jpg';
  const STEP_TEXT = {
    going: 'Temi가 현관으로 가고 있어요',
    asking: 'Temi가 현관에서 "누구세요?" 하고 묻는 중이에요',
    waiting: 'Temi가 확인을 기다리고 있어요',
    alert: '확인이 안 돼서 Temi가 아이 곁을 지켜요.',      // 전화를 걸었는지는 temi_call.js alertText 가 따로 (SPEC 26.3)
  };
  const QUIET_TEXT = 'Temi는 지금 안전 상황을 보고 있어서 부모 앱으로만 확인해요';
  const QUIET_ALERT_TEXT = '확인이 안 됐어요. Temi는 다른 일을 마치면 아이 곁으로 가요.';
  const CAM_HEIGHT = 180;
  let camOk = null;        // 마지막 카메라 사진: null 아직 모름 · true 받음 · false 없음
  const RESULT_LABEL = { parent_home: '집에 왔어요', not_parent: '아니라고 함', child_out: '아이가 나갔어요', cleared: '경계를 풀었어요' };
  const TOAST = {
    home: ['success', '집에 오신 걸 Temi에게 알렸어요'],
    not_home: ['warning', 'Temi가 아이 곁을 지키고 있을게요'],
    clear: ['info', '현관 확인을 풀었어요'],
  };
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }
  /* 사진 onload·onerror — 자리를 보이거나 접는다. 접은 동안에도 사진은 계속 받아 보고, 받으면 다시 편다. */
  function cam(img, ok) {
    camOk = ok;
    if (img && img.parentNode) img.parentNode.style.display = ok ? 'block' : 'none';
  }
  function visitorOf(S) { return (S && S.safety && S.safety.visitor) || null; }
  function cardOf(S, v) {
    return ((S && S.parent && S.parent.approvals) || []).filter((a) => a.id === (v && v.approval_id))[0] || null;
  }

  /* 홈·⑦ 맨 위 배너 (확인 중일 때만) */
  function banner(S) {
    const v = visitorOf(S);
    if (!v) return '';
    const alert = v.step === 'alert';
    const ap = cardOf(S, v);
    const title = alert ? '현관문이 열렸는데 확인이 안 돼요' : (ap ? ap.title : '현관문이 열렸어요. 지금 오셨어요?');
    const step = v.quiet ? (alert ? QUIET_ALERT_TEXT : QUIET_TEXT) : (STEP_TEXT[v.step] || '');
    const callLine = alert && global.ParentTemiCall ? global.ParentTemiCall.alertText(S, v) : '';
    const call = callLine ? `<div class="d door-call">${esc(callLine)}</div>` : '';
    const heard = v.heard ? `<div class="d">Temi가 들은 말: “${esc(v.heard)}”</div>` : '';
    const camBox = `<div class="door-cam-box" style="display:${camOk === false ? 'none' : 'block'};height:${CAM_HEIGHT}px;margin-top:8px;border-radius:12px;overflow:hidden;background:#111">`
      + `<img class="door-cam" src="${CAMERA_URL}?t=${Date.now()}" alt="Temi 카메라" style="display:block;width:100%;height:100%;object-fit:cover" `
      + 'onload="ParentDoorVisitor.cam(this,true)" onerror="ParentDoorVisitor.cam(this,false)"></div>';
    const btns = (alert ? [['clear', '경계 풀기', 'ghost'], ['home', '제가 왔어요', 'primary']]
      : [['not_home', '아니에요', 'ghost'], ['home', '제가 왔어요', 'primary']])
      .map((b) => `<button class="btn ${b[2]}" data-act="doorVisitor" data-arg="${b[0]}">${esc(b[1])}</button>`).join('');
    return `<div class="card approval door-visitor" style="border:2px solid ${alert ? 'var(--danger)' : 'var(--primary)'}">
      <div class="head"><span class="badge ${alert ? 'danger' : 'primary'}">현관 확인</span><span class="when">${esc(ap ? ap.created_at : '')}</span></div>
      <div class="q">${esc(title)}</div>
      <div class="d">${esc(step)}</div>
      ${call}
      ${heard}
      ${camBox}
      <div class="btns">${btns}</div>
      <button class="btn sm soft" data-act="go" data-arg="remote" style="margin-top:8px">Temi 연결해서 보기</button>
    </div>`;
  }

  /* ⑦ 처리한 카드의 배지 글 — 현관 확인 카드가 아니거나 결과가 없으면 null(기존 글을 쓴다) */
  function resultLabel(a) {
    return a && a.type === TYPE && a.result ? (RESULT_LABEL[a.result] || null) : null;
  }
  function toastFor(answer) { return TOAST[answer] || ['info', '보냈어요']; }

  /* ---------- ?mock=1 — 서버 규칙(state.py door_visitor)을 흉내만 낸다 ---------- */
  function close(st, v, status, result) {
    const a = cardOf(st, v);
    if (!a) return;
    if (a.status === 'pending' || a.status === 'later') a.status = status;
    a.result = result;
  }
  function mockCmd(st, p) {
    const v = visitorOf(st);
    if (!v) return;
    const ans = p && p.answer;
    if (ans === 'home') {
      close(st, v, 'approved', 'parent_home');
      st.safety.visitor = null; st.overlay = null; st.phase = 'parent_home';
    } else if (ans === 'clear') {
      close(st, v, 'closed', 'cleared');
      st.safety.visitor = null; st.overlay = null;
    } else if (ans === 'not_home') {
      close(st, v, 'declined', 'not_parent');
      v.step = 'alert'; v.alert_why = v.alert_why || 'not_parent';
    }
  }
  /* app.js 의 mock approve 가 카드 상태를 바꾼 뒤 부른다 */
  function mockApprove(st, a, decision) {
    if (a && a.type === TYPE) mockCmd(st, { answer: decision === 'approved' ? 'home' : 'not_home' });
  }
  function mockCheck(st, name, p) {
    if (name === 'door_visitor' && !visitorOf(st)) return '지금 확인할 현관문 열림이 없어요';
    if (name === 'approve') {
      const a = ((st.parent && st.parent.approvals) || []).filter((x) => x.id === (p && p.approval_id))[0];
      if (a && a.type === TYPE && p.decision === 'later') return "현관 확인은 '제가 왔어요' 또는 '아니에요'로 답해 주세요";
    }
    return null;
  }
  function mockPreset(st, name) {
    if (name !== 'door_visitor' && name !== 'door_alert') return false;
    const at = st.now || '18:42';
    const id = 'a_door';
    st.parent.approvals = [{ id: id, type: TYPE, title: `현관문이 열렸어요 ${at}. 지금 오셨어요?`,
      detail: 'Temi가 현관에 가서 확인하고 있어요. 1분 안에 확인이 안 되면 아이 곁을 지키고 전화를 걸어요.',
      status: 'pending', created_at: at, options: ['아니에요', '제가 왔어요'], result: null }]
      .concat((st.parent.approvals || []).filter((a) => a.id !== id));
    st.safety = Object.assign({}, st.safety, { visitor: { step: name === 'door_alert' ? 'alert' : 'asking', approval_id: id, quiet: false,
      heard: name === 'door_alert' ? null : '택배예요', alert_why: name === 'door_alert' ? 'timeout' : null } });
    st.overlay = 'door_visitor';
    return true;
  }

  global.ParentDoorVisitor = { banner, cam, resultLabel, toastFor, mockCmd, mockApprove, mockCheck, mockPreset, TYPE };
})(window);
