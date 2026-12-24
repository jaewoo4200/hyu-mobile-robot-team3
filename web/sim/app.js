/*
 * 하원 퀘스트 Temi · 운영자 시뮬레이터
 * - 서버 상태(/ws role=sim)를 받아 패널을 그리고, 버튼·토글·드래그로 장치 명령(SPEC 5.3)을 보낸다.
 * - 시뮬레이터 자체 상태는 "어느 박스에 어느 칩이 올라가 있나"뿐이며, 그 외는 서버 스냅샷을 그대로 표시한다.
 * - 부모 역할 명령(call_answer)과 112 역할 명령(call_answer {accept:true}, end_emergency)은 REST POST /api/cmd 로 role 을 바꿔 보낸다.
 * - SPEC 15(2026-11-11): 9번 패널에 call.native·call.attempt·call.contacts·call.available 표시, 연락처 고르기(set_call_contact, role=sim),
 *   dev 버튼으로 Temi 대신 call_native(dialing/STARTED/DECLINED/ENDED/failed/incoming, role=temi)를 보낸다.
 * - SPEC 14: 13번 패널에 날씨 한 줄 + [날씨 새로 고침](weather_refresh).
 * - SPEC 16(2026-11-16): 위쪽에 부모 앱(휴대폰) 주소(/api/health 의 lan.parent_url, 누르면 복사), 2번 패널에 safety.person_sensor·
 *   word_prompt_until·robot.wake 표시와 dev 버튼(person_sensor on/off, wake_heard {direction} — role=temi).
 * - SPEC 20·21·22(2026-12-01): 14번 방 공기·공기청정기, 15번 라즈베리파이 UPS 패널(room_air.js 의 SimRoomAir), 위쪽 「손 장치」 칩
 *   (/api/health 의 hand_connected 를 5초마다), 로봇 동작 show_hand 를 로그에 "손: 바위" / "손: 모두 내림(흔들기)"로.
 * - SPEC 23(2026-12-08): 16번 Temi 배터리 패널(battery.js 의 SimBattery) — 가짜 battery {level, charging}·send_to_charge·charge_pending 표시.
 */
(function () {
  'use strict';

  const $ = (sel) => document.querySelector(sel);
  const READERS = ['box1', 'box2', 'box3'];
  // here = 아까 그 자리 (goto_mark 결과 보고용, SPEC 12.3)
  const LOCATIONS = ['home_base', 'entrance', 'toy_box', 'toy_box_side', 'toy_box1', 'toy_box2', 'toy_box3', 'reading', 'kitchen_watch', 'living', 'child_room', 'test_spot', 'here'];
  // SPEC 10.2 기분 6개 · 4절 phase(+ supplies 10.3)
  const MOOD_KO = { good: '좋아', soso: '그냥 그래', tired: '피곤해', hungry: '배고파', upset: '속상해', annoyed: '짜증나' };
  const PHASE_KO = { idle: '대기', greeting: '귀가 맞이', supplies: '내일 준비물', quest_select: '퀘스트 고르기', quest_running: '퀘스트 중', break: '쉬는 시간', mission_clear: '미션 클리어', done: '끝' };
  const CHAIN_RESULT = { declined: '거절', missed: '부재', connected: '받음' };
  const SUPPLY_STATUS = { unknown: '아직 모름', have: '집에 있어 → 챙기기 퀘스트', need: '없어 → 부모 부탁' };
  const PARENT_STATUS = { bought: '부모: 사 왔어요', had: '부모: 집에 있었어요' };

  let state = null;
  // 시뮬레이터 로컬: 칩 위치 { toy_id: 'pool' | 'box1' | 'box2' | 'box3' }
  const chipPos = {};
  let lastRobotMsg = null;
  let lastPhaseKey = null;

  // ---------- 로그 ----------
  function nowStr() {
    const d = new Date();
    return [d.getHours(), d.getMinutes(), d.getSeconds()].map((n) => String(n).padStart(2, '0')).join(':');
  }
  function log(kind, text) {
    const el = $('#log');
    const ln = document.createElement('div');
    ln.className = 'ln';
    const cls = { event: 'k-event', robot: 'k-robot', cmd: 'k-cmd', state: 'k-state', err: 'k-err' }[kind] || 'k-cmd';
    ln.innerHTML = `<span class="t">${nowStr()}</span> <span class="${cls}">[${kind}]</span> ${escapeHtml(text)}`;
    el.appendChild(ln);
    while (el.children.length > 400) el.removeChild(el.firstChild);
    el.scrollTop = el.scrollHeight;
  }
  function escapeHtml(s) {
    return String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  }

  // ---------- 연결 ----------
  const client = TemiQuestClient.connect({ role: 'sim' });
  client.onStatus((s) => {
    const chip = $('#chip-conn');
    chip.textContent = s === 'connected' ? '서버 연결됨' : '연결 끊김 (재시도 중)';
    chip.className = 'chip chip-conn ' + (s === 'connected' ? 'ok' : 'bad');
    log(s === 'connected' ? 'state' : 'err', 'WebSocket ' + s);
    if (s === 'connected') loadLan();   // 서버가 다시 켜지면 주소가 바뀌었을 수 있다 (SPEC 16.7)
  });
  client.onState((st) => { state = st; render(); });
  // 분마다 오는 clock 은 state.now_iso 만 바꾼다(ws.js) → 시각으로 재는 글자(방 공기 "n분 전"·UPS 10분)만 다시 그린다
  if (client.onClock) client.onClock(() => {
    if (state && window.SimRoomAir) window.SimRoomAir.render(state);
    if (state && window.SimBattery) window.SimBattery.render(state);   // 배터리 값 "n분 전"(10분)
  });
  client.onEvent((ev) => {
    const { kind, ...rest } = ev || {};
    log('event', `${kind} ${JSON.stringify(rest)}`);
  });
  client.onRobot((msg) => {
    // 서보 손(SPEC 21.2)은 이동 보고(10번 패널)와 상관없다 → 로그에만 읽기 쉬운 글자로
    if (msg && msg.action === 'show_hand') { log('robot', `${handActionText(msg)} ${JSON.stringify(msg)}`); return; }
    lastRobotMsg = msg;
    log('robot', JSON.stringify(msg));
    $('#robot-last').textContent = JSON.stringify(msg);
    if (msg.location && LOCATIONS.includes(msg.location)) $('#sel-location').value = msg.location;
  });
  /* 손 장치 동작 (SPEC 21.2) show_hand {hand: rock|scissors|paper|null, shake} → "손: 바위" / "손: 모두 내림(흔들기)" */
  function handActionText(msg) {
    const info = msg.hand != null && window.TemiGame ? window.TemiGame.hand(msg.hand) : null;
    const what = msg.hand == null ? '모두 내림' : info ? info.word : `모르는 손(${msg.hand})`;
    return `손: ${what}${msg.shake ? '(흔들기)' : ''}`;
  }

  // sim 역할 명령
  function cmd(name, payload) {
    log('cmd', `${name} ${JSON.stringify(payload || {})}`);
    client.cmd(name, payload || {});
  }
  // 다른 역할(parent/caller/temi)로 보내야 하는 명령은 REST 로 보낸다 (SPEC 5절: POST /api/cmd {role,name,payload})
  async function cmdAs(role, name, payload) {
    log('cmd', `(${role}) ${name} ${JSON.stringify(payload || {})}`);
    return postCmd(role, name, payload);
  }
  // sim 역할이지만 거절 사유를 봐야 하는 명령 (방 공기 패널의 purifier_set·set_plug_mock, SPEC 20.7).
  // WebSocket 으로 보내면 서버의 ack {ok:false, error} 를 공용 ws.js 가 버려서 거절돼도 로그에 [cmd] 줄만 남는다.
  async function cmdChecked(name, payload) {
    log('cmd', `${name} ${JSON.stringify(payload || {})}`);
    return postCmd('sim', name, payload);
  }
  // POST /api/cmd → 받았으면 true. 거절(HTTP 400 등)이면 서버가 준 사유(detail)를 로그에 남기고 false
  async function postCmd(role, name, payload) {
    try {
      const r = await fetch('/api/cmd', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ role, name, payload: payload || {} }),
      });
      if (r.ok) return true;
      const detail = await r.json().then((j) => (j && typeof j.detail === 'string' ? j.detail : ''), () => '');
      log('err', `POST /api/cmd ${name} → HTTP ${r.status}${detail ? `: ${detail}` : ''}`);
      return false;
    } catch (e) {
      log('err', `POST /api/cmd ${name} 실패: ${e.message}`);
      return false;
    }
  }

  // ---------- (1) 리셋 ----------
  // 점수·퀘스트는 두고 지금 걸린 것만 푼다 (sim_clear_safety · sim_clear_all, 2026-12-22)
  document.querySelectorAll('[data-clear]').forEach((b) => {
    b.addEventListener('click', async () => {
      const ok = await cmdChecked(b.dataset.clear, {});
      $('#reset-result').textContent = `${nowStr()} ${b.textContent.trim()} → ${ok ? '했어요' : '실패 (아래 로그)'}`;
    });
  });
  document.querySelectorAll('[data-reset]').forEach((b) => {
    b.addEventListener('click', async () => {
      const sc = b.dataset.reset;
      log('cmd', `POST /api/reset?scenario=${sc}`);
      try {
        const r = await fetch(`/api/reset?scenario=${encodeURIComponent(sc)}`, { method: 'POST' });
        $('#reset-result').textContent = `${nowStr()} reset ${sc} → HTTP ${r.status}`;
        if (!r.ok) log('err', `reset HTTP ${r.status}`);
      } catch (e) {
        $('#reset-result').textContent = `reset 실패: ${e.message}`;
        log('err', `reset 실패: ${e.message}`);
      }
      // 시뮬레이터 로컬 입력도 초기화 (카메라 플래그는 서버 스냅샷 state.camera 로 동기화되므로 여기서 건드리지 않는다)
      Object.keys(chipPos).forEach((k) => { chipPos[k] = 'pool'; });
      ['#tg-person', '#tg-door-entrance', '#tg-door-kitchen'].forEach((s) => { $(s).checked = false; });
      renderRfid();
      renderFloorToys();
    });
  });

  // ---------- (2) 사람 감지 · 문 ----------
  $('#tg-person').addEventListener('change', (e) => cmd('person_detected', { present: e.target.checked }));
  // SPEC 17 카메라 사람 인식 설정 (리셋해도 서버가 기억)
  $('#tg-cp-preview').addEventListener('change', (e) => cmd('set_camera_person', { preview: e.target.checked }));
  $('#tg-door-entrance').addEventListener('change', (e) => cmd('door', { door_id: 'entrance', open: e.target.checked }));
  $('#tg-door-kitchen').addEventListener('change', (e) => cmd('door', { door_id: 'kitchen', open: e.target.checked }));
  // 손으로 시작하는 귀가 맞이는 role sim — role temi 의 child_detected 는 Temi 감지기가 켜져 있으면 사람 감지로만 본다 (2026-12-18)
  $('#btn-child-detected').addEventListener('click', () => cmdAs('sim', 'child_detected', {}));
  // 현관 확인 door_visitor (2026-12-18): 부모 앱 대신 답하기 — 확인 중이 아니면 서버가 거절(로그에 사유)
  document.querySelectorAll('[data-dv-answer]').forEach((b) => {
    b.addEventListener('click', () => cmdChecked('door_visitor', { answer: b.dataset.dvAnswer }));
  });
  // SPEC 16.3 사람 감지기 상태 · 16.4 "헤이 테미" 방향 — Temi 화면이 브리지 이벤트로 보내는 것을 대신 보낸다 (role=temi)
  document.querySelectorAll('[data-person-sensor]').forEach((b) => {
    b.addEventListener('click', () => cmdAs('temi', 'person_sensor', { available: b.dataset.personSensor === 'on' }));
  });
  $('#btn-wake-heard').addEventListener('click', () => {
    const dir = Number($('#in-wake-dir').value);
    if (!Number.isFinite(dir)) { log('err', 'wake_heard: 방향(도)을 숫자로 적어 주세요'); return; }
    cmdAs('temi', 'wake_heard', { direction: Math.round(dir) });
  });

  // ---------- 손 장치 연결 (SPEC 21.3): /api/health 의 hand_connected ----------
  const HEALTH_POLL_MS = 5000;
  function renderHand(h) {
    const el = $('#chip-hand');
    const v = h ? h.hand_connected : undefined;
    el.textContent = !h ? '손 장치: 확인 못 함' : typeof v !== 'boolean' ? '손 장치: (서버 미반영)' : v ? '손 장치 연결됨' : '손 장치 안 됨';
    el.className = 'chip' + (v === true ? ' primary' : v === false ? ' warn' : '');
  }
  function pollHealth() {
    fetch('/api/health').then((r) => (r.ok ? r.json() : null)).then(renderHand, () => renderHand(null));
  }

  // ---------- 부모 앱(휴대폰) 주소 (SPEC 16.7) ----------
  async function loadLan() {
    const box = $('#lan-parent');
    try {
      const r = await fetch('/api/health');
      const h = r.ok ? await r.json() : null;
      renderHand(h);
      const lan = h && h.lan ? h.lan : null;
      const url = lan && typeof lan.parent_url === 'string' ? lan.parent_url : '';
      // 서버가 이 컴퓨터에서만 열려 있으면(127.0.0.1) 주소 대신 이유를 보여 준다 — 상자가 그냥 사라지면 왜 없는지 알 수 없다
      const loopbackOnly = !url && !!lan && lan.note === 'loopback_only';
      box.hidden = !url && !loopbackOnly;
      if (url) { $('#lan-parent-url').textContent = url; $('#lan-parent-note').textContent = '눌러서 복사'; box.dataset.url = url; }
      else if (loopbackOnly) {
        $('#lan-parent-url').textContent = '휴대폰에서는 열 수 없어요';
        $('#lan-parent-note').textContent = '서버를 --host 0.0.0.0 으로 켜면 주소가 나와요';
        delete box.dataset.url;
      }
    } catch (e) { box.hidden = true; renderHand(null); log('err', `GET /api/health 실패: ${e.message}`); }
  }
  // 복사: 보안 컨텍스트(localhost)면 clipboard API, 아니면 임시 입력창 + execCommand. 둘 다 안 되면 글자를 직접 고를 수 있다(user-select: all)
  async function copyText(text) {
    try { if (navigator.clipboard && navigator.clipboard.writeText) { await navigator.clipboard.writeText(text); return true; } } catch (e) { /* 아래 대체 방법 */ }
    try {
      const ta = document.createElement('textarea');
      ta.value = text; ta.setAttribute('readonly', ''); ta.style.position = 'fixed'; ta.style.opacity = '0';
      document.body.appendChild(ta); ta.select();
      const ok = document.execCommand('copy');
      document.body.removeChild(ta);
      return ok;
    } catch (e) { return false; }
  }
  $('#lan-parent').addEventListener('click', async () => {
    const url = $('#lan-parent').dataset.url;
    if (!url) return;
    const ok = await copyText(url);
    $('#lan-parent-note').textContent = ok ? '복사했어요' : '복사 실패 — 주소를 직접 골라 복사해 주세요';
    $('#lan-parent').classList.toggle('copied', ok);
    log(ok ? 'state' : 'err', `부모 앱 주소 ${ok ? '복사됨' : '복사 실패'}: ${url}`);
    setTimeout(() => { $('#lan-parent-note').textContent = '눌러서 복사'; $('#lan-parent').classList.remove('copied'); }, 2500);
  });

  // ---------- (3) RFID ----------
  function toys() { return (state && state.toys) || []; }
  function toyById(id) { return toys().find((t) => t.id === id); }

  function moveChip(toyId, to) {
    const toy = toyById(toyId);
    if (!toy) return;
    const from = chipPos[toyId] || 'pool';
    if (from === to) return;
    // 이전 받침에서 내림 → present=false, 새 받침에 올림 → present=true
    if (READERS.includes(from)) cmd('rfid', { reader_id: from, tag_uid: toy.tag_uid, present: false });
    if (READERS.includes(to)) cmd('rfid', { reader_id: to, tag_uid: toy.tag_uid, present: true });
    chipPos[toyId] = to;
    renderRfid();
  }

  function makeChip(toy) {
    const el = document.createElement('div');
    el.className = 'chip-toy ' + (toy.status || '');
    el.draggable = true;
    el.dataset.toy = toy.id;
    el.title = `집: ${toy.home_box} · 상태: ${toy.status}`;
    el.innerHTML = `${escapeHtml(toy.name)} <span class="uid">${escapeHtml(toy.tag_uid)}</span>`;
    el.addEventListener('dragstart', (e) => { e.dataTransfer.setData('text/plain', toy.id); e.dataTransfer.effectAllowed = 'move'; });
    return el;
  }

  function setupDropzone(zone, reader) {
    zone.addEventListener('dragover', (e) => { e.preventDefault(); zone.classList.add('over'); });
    zone.addEventListener('dragleave', () => zone.classList.remove('over'));
    zone.addEventListener('drop', (e) => {
      e.preventDefault(); zone.classList.remove('over');
      const toyId = e.dataTransfer.getData('text/plain');
      if (toyId) moveChip(toyId, reader);
    });
  }

  function buildBoxes() {
    const wrap = $('#boxes');
    wrap.innerHTML = '';
    READERS.forEach((reader, i) => {
      const z = document.createElement('div');
      z.className = 'dropzone';
      z.dataset.reader = reader;
      z.innerHTML = `<div class="dz-title">${i + 1}번 상자 <code>${reader}</code></div><div class="dz-sub" id="dz-sub-${reader}"></div><div class="chips" id="chips-${reader}"></div>`;
      const sel = document.createElement('select');
      sel.className = 'box-sel';
      sel.id = `sel-${reader}`;
      sel.addEventListener('change', () => {
        const toyId = sel.value;
        // 현재 이 박스에 있는 칩은 내리고(셀렉트에서 다른 값 선택 시), 선택한 칩은 올린다
        Object.keys(chipPos).forEach((id) => { if (chipPos[id] === reader && id !== toyId) moveChip(id, 'pool'); });
        if (toyId) moveChip(toyId, reader);
      });
      z.appendChild(sel);
      setupDropzone(z, reader);
      wrap.appendChild(z);
    });
    setupDropzone($('#toy-pool'), 'pool');
  }

  function renderRfid() {
    const list = toys();
    list.forEach((t) => { if (!(t.id in chipPos)) chipPos[t.id] = 'pool'; });
    const pool = $('#pool-chips');
    pool.innerHTML = '';
    READERS.forEach((r) => { $(`#chips-${r}`).innerHTML = ''; });
    list.forEach((t) => {
      const pos = chipPos[t.id];
      const target = READERS.includes(pos) ? $(`#chips-${pos}`) : pool;
      target.appendChild(makeChip(t));
    });
    READERS.forEach((r) => {
      const sel = $(`#sel-${r}`);
      const cur = list.find((t) => chipPos[t.id] === r);
      sel.innerHTML = '<option value="">(비어 있음)</option>' + list.map((t) => `<option value="${t.id}">${escapeHtml(t.name)} 올리기</option>`).join('');
      sel.value = cur ? cur.id : '';
      const home = list.filter((t) => t.home_box === r).map((t) => t.name).join(', ');
      $(`#dz-sub-${r}`).textContent = home ? `집: ${home}` : '';
    });
  }

  // ---------- (4) 충격 ----------
  document.querySelectorAll('[data-impact]').forEach((b) => {
    b.addEventListener('click', () => cmd('impact', { g: parseFloat(b.dataset.impact) }));
  });

  // ---------- (5) 카메라 플래그 ----------
  function floorToyIds() {
    return Array.from(document.querySelectorAll('#cf-floor input:checked')).map((i) => i.value);
  }
  function sendCameraFlags() {
    cmd('camera_flags', {
      occluded_front: $('#cf-front').checked,
      occluded_side: $('#cf-side').checked,
      floor_toy_ids: floorToyIds(),
    });
  }
  function maybeAutoSend() { if ($('#cf-auto').checked) sendCameraFlags(); }
  $('#cf-front').addEventListener('change', maybeAutoSend);
  $('#cf-side').addEventListener('change', maybeAutoSend);
  $('#btn-camera-send').addEventListener('click', sendCameraFlags);
  // 서버가 아는 카메라 플래그 (SPEC 4.3 camera.{occluded_front, occluded_side, floor_toy_ids}); 없으면 null
  function serverCamera() {
    const cam = state && state.camera;
    return cam && typeof cam === 'object' ? cam : null;
  }
  function renderFloorToys() {
    const wrap = $('#cf-floor');
    const cam = serverCamera();
    // 서버 스냅샷의 floor_toy_ids 를 우선하고, 서버 값이 없을 때만 로컬 체크 상태를 유지한다
    const checked = new Set(cam && Array.isArray(cam.floor_toy_ids) ? cam.floor_toy_ids : floorToyIds());
    wrap.innerHTML = '';
    toys().forEach((t) => {
      const lab = document.createElement('label');
      lab.className = 'toggle';
      lab.innerHTML = `<input type="checkbox" value="${t.id}"${checked.has(t.id) ? ' checked' : ''}> ${escapeHtml(t.name)}`;
      lab.querySelector('input').addEventListener('change', maybeAutoSend);
      wrap.appendChild(lab);
    });
  }

  // ---------- (6) 책 제시 ----------
  $('#btn-present-book').addEventListener('click', () => cmd('present_book', { title: $('#sel-book').value }));
  $('#btn-cover-skip').addEventListener('click', () => cmd('cover_skip', {}));   // 표지 확인 없이 시작 (SPEC 4.4.4)

  // ---------- (7) 아이 음성 ----------
  $('#form-mic').addEventListener('submit', (e) => {
    e.preventDefault();
    const text = $('#in-mic').value.trim();
    if (!text) return;
    cmd('mic_text', { text });
    $('#in-mic').value = '';
  });
  $('#mic-quick').addEventListener('click', (e) => {
    const b = e.target.closest('[data-mic]');
    if (b) cmd('mic_text', { text: b.dataset.mic });
  });
  $('#mic-commands').addEventListener('click', (e) => {   // SPEC 12 명령 예시
    const b = e.target.closest('[data-mic]');
    if (b) cmd('mic_text', { text: b.dataset.mic });
  });
  $('#quiz-answers').addEventListener('click', (e) => {
    const b = e.target.closest('[data-mic]');
    if (b) cmd('mic_text', { text: b.dataset.mic });
  });

  // ---------- (11) 내일 준비물 ----------
  $('#sup-mic').addEventListener('click', (e) => {
    const b = e.target.closest('[data-mic]');
    if (b) cmd('mic_text', { text: b.dataset.mic });
  });
  $('#btn-sup-text').addEventListener('click', () => {
    const text = $('#in-sup-text').value.trim();
    if (!text) return;
    cmd('supplies_text', { text });   // SPEC 10.10: sim/temi 가 보낼 수 있음(알림장 사진 대신)
  });

  // ---------- (12) 카메라 프레임 ----------
  let camRepeatTimer = null;
  $('#cam-file').addEventListener('change', () => {
    const f = $('#cam-file').files[0];
    $('#btn-cam-send').disabled = !f;
    if (f && f.type !== 'image/jpeg') $('#cam-result').textContent = `주의: ${f.type || '알 수 없는 형식'} — 서버는 JPEG 를 기대한다(그대로 image/jpeg 로 보냄)`;
    else if (f) $('#cam-result').textContent = `${f.name} · ${(f.size / 1024).toFixed(1)} KB 선택됨`;
  });
  async function sendFrame(quiet) {
    const f = $('#cam-file').files[0];
    if (!f) return;
    if (!quiet) log('cmd', `POST /api/camera/frame (${f.name}, ${f.size} B)`);
    try {
      const r = await fetch('/api/camera/frame', {
        method: 'POST',
        headers: { 'Content-Type': 'image/jpeg', 'X-Device-Token': $('#cam-token').value.trim() || 'change-this-token' },
        body: f,
      });
      const text = (await r.text()).replace(/\s+/g, ' ').trim().slice(0, 200);
      $('#cam-result').textContent = `${nowStr()} POST /api/camera/frame → HTTP ${r.status} ${text}`;
      if (!r.ok) log('err', `camera/frame HTTP ${r.status} ${text}`);
    } catch (e) {
      $('#cam-result').textContent = `전송 실패: ${e.message}`;
      log('err', `camera/frame 실패: ${e.message}`);
    }
    refreshLatest();
  }
  function refreshLatest() {
    const img = $('#cam-latest');
    const probe = new Image();
    const src = `/api/camera/latest.jpg?t=${Date.now()}`;
    probe.onload = () => { img.src = src; img.hidden = false; $('#cam-latest-info').textContent = `latest.jpg ${probe.naturalWidth}×${probe.naturalHeight} · ${nowStr()}`; };
    probe.onerror = () => { img.hidden = true; $('#cam-latest-info').textContent = `latest.jpg 없음(404 또는 3초 지남) · ${nowStr()}`; };
    probe.src = src;
  }
  $('#btn-cam-send').addEventListener('click', () => sendFrame(false));
  $('#cam-repeat').addEventListener('change', (e) => {
    clearInterval(camRepeatTimer); camRepeatTimer = null;
    if (e.target.checked) { sendFrame(false); camRepeatTimer = setInterval(() => sendFrame(true), 1000); log('state', '카메라 프레임 1초 반복 전송 시작'); }
    else log('state', '카메라 프레임 반복 전송 끔');
  });

  // ---------- (8) 112 역할 휴대폰 ----------
  $('#btn-em-end').addEventListener('click', () => cmdAs('caller', 'end_emergency', {}));
  // 서버는 stage 1 → 2 로 스스로 넘어가지 않는다(30초 안에 안 받으면 stage 3 "연결 실패"). 112가 받는 것은 role=caller 의 call_answer.
  $('#btn-em-accept').addEventListener('click', () => cmdAs('caller', 'call_answer', { accept: true }));

  // ---------- (9) 부모 통화 응답 ----------
  $('#btn-call-accept').addEventListener('click', () => cmdAs('parent', 'call_answer', { accept: true }));
  $('#btn-call-decline').addEventListener('click', () => cmdAs('parent', 'call_answer', { accept: false }));
  $('#btn-call-end').addEventListener('click', () => cmdAs('temi', 'end_call', {}));

  // ---------- (9) 부모가 시킨 통화·로봇 화면 흉내 (SPEC 26) — 방향 버튼 누르기는 부모 앱 ⑨ 에서 해 본다 ----------
  document.querySelectorAll('[data-bridge]').forEach((b) => b.addEventListener('click', () => {
    const v = b.dataset.bridge;
    cmdAs('temi', 'bridge_info', { version: `temi-quest-shell/${v} (sim)`, drive: v !== '0.6', call: true });
  }));
  $('#btn-parent-call').addEventListener('click', () => cmdAs('parent', 'parent_call', {}));

  // ---------- (9) 실제 영상통화 dev (SPEC 15) ----------
  let simSession = null;
  document.querySelectorAll('[data-native]').forEach((b) => {
    b.addEventListener('click', () => {
      const call = (state && state.call) || {};
      const nat = call.native || {};
      const attempt = call.attempt != null ? call.attempt : null;
      const st = b.dataset.native;
      if (st === 'dialing') {
        simSession = `sim-${attempt != null ? attempt : 0}-${Math.random().toString(36).slice(2, 8)}`;
        cmdAs('temi', 'call_native', { state: 'dialing', session: simSession, attempt });
      } else if (st === 'failed') {
        cmdAs('temi', 'call_native', { state: 'failed', reason: 'no_contact', attempt });
      } else if (st === 'incoming') {
        simSession = `sim-in-${Math.random().toString(36).slice(2, 8)}`;
        cmdAs('temi', 'call_native', { state: 'incoming', session: simSession });
      } else {
        const session = nat.session || simSession || '';
        // 걸려 온 통화의 끝은 attempt 없이 (SPEC 15.4)
        cmdAs('temi', 'call_native', nat.incoming ? { state: st, session } : { state: st, session, attempt });
      }
    });
  });
  function contactOptions(cur) {
    const av = Array.isArray(state && state.call && state.call.available) ? state.call.available : [];
    const opts = [['admin', '관리자 (admin)']].concat(av.filter((x) => x && x.name).map((x) => [x.name, `${x.name}${x.admin ? ' (관리자)' : ''}`]));
    if (cur && !opts.some((o) => o[0] === cur)) opts.push([cur, `${cur} (목록에 없음)`]);
    opts.push(['', '연습 통화 (null · 모의)']);
    return opts.map(([v, l]) => `<option value="${escapeHtml(v)}"${(cur || '') === v ? ' selected' : ''}>${escapeHtml(l)}</option>`).join('');
  }
  ['parent', 'second'].forEach((slot) => {
    $(`#sel-contact-${slot}`).addEventListener('change', (e) => cmd('set_call_contact', { slot, contact: e.target.value || null }));
  });

  // ---------- (13) 날씨 (SPEC 14) ----------
  $('#btn-wx-refresh').addEventListener('click', () => cmd('weather_refresh', {}));
  function weatherText(w) {
    if (!w) return '(state.weather 없음 — 서버 미반영)';
    const parts = [];
    if (w.now) parts.push(`${w.place || ''} 지금 ${w.now.text || ''} ${w.now.temp}°(체감 ${w.now.feels}°)`);
    if (w.today) parts.push(`오늘 ${w.today.min}~${w.today.max}° 강수 ${w.today.pop}%`);
    if (w.tomorrow) parts.push(`내일 ${w.tomorrow.text || ''} ${w.tomorrow.min}~${w.tomorrow.max}° 강수 ${w.tomorrow.pop}%`);
    parts.push(w.air ? `미세먼지 ${w.air.grade} (PM10 ${w.air.pm10} · PM2.5 ${w.air.pm25})` : '미세먼지 -');
    if (w.updated_at) parts.push(`갱신 ${w.updated_at}`);
    if (w.error) parts.push(`오류 ${w.error}`);
    return parts.join(' · ');
  }

  // ---------- (10) 로봇 이동 보고 ----------
  $('#sel-location').innerHTML = LOCATIONS.map((l) => `<option value="${l}">${l}</option>`).join('');
  $('#btn-arrived').addEventListener('click', () => cmdAs('temi', 'robot_arrived', { location: $('#sel-location').value }));
  $('#btn-failed').addEventListener('click', () => cmdAs('temi', 'robot_failed', { location: $('#sel-location').value, reason: 'sim' }));

  // ---------- 상태 뷰어 ----------
  $('#btn-log-clear').addEventListener('click', (e) => { e.preventDefault(); $('#log').innerHTML = ''; });
  $('#btn-state-refresh').addEventListener('click', async () => {
    try {
      const r = await fetch('/api/state');
      if (!r.ok) { log('err', `GET /api/state HTTP ${r.status}`); return; }
      state = await r.json();
      log('state', 'GET /api/state 수신');
      render();
    } catch (e) { log('err', `GET /api/state 실패: ${e.message}`); }
  });
  $('#btn-state-copy').addEventListener('click', () => {
    if (!state) return;
    navigator.clipboard && navigator.clipboard.writeText(JSON.stringify(state, null, 2)).then(() => log('state', '상태 JSON 복사됨')).catch(() => {});
  });

  // ---------- 렌더 ----------
  function render() {
    if (!state) return;
    const s = state;
    // 상단 칩
    const supStep = s.supplies && s.supplies.step;
    $('#chip-phase').textContent = `phase: ${s.phase}${PHASE_KO[s.phase] ? ` (${PHASE_KO[s.phase]}${s.phase === 'supplies' && supStep ? ' · ' + supStep : ''})` : ''}`;
    $('#chip-overlay').textContent = `overlay: ${s.overlay || '-'}`;
    $('#chip-overlay').className = 'chip' + (s.overlay ? ' danger' : '');
    const rb = s.robot || {};
    const tk = rb.task ? ` · 명령 ${rb.task.kind}${rb.task.to ? ' ' + rb.task.to : ''}${rb.task.kind === 'route' && rb.task.stops ? ` (${(rb.task.i || 0) + 1}/${rb.task.stops.length})` : ''}${rb.task.step === 'returning' ? ' (돌아오는 중)' : ''}` : '';
    $('#chip-robot').textContent = `robot: ${rb.location || '-'}${rb.moving_to ? ' → ' + rb.moving_to : ''}${rb.camera_on ? ' · 카메라' : ''}${rb.remote_connected ? ' · 원격' : ''}${tk}`;
    const llm = s.llm || {};
    $('#chip-llm').textContent = `llm: ${llm.provider || '-'} / ${llm.status || '-'} (${llm.calls || 0})`;
    $('#chip-llm').className = 'chip' + (llm.status === 'error' ? ' danger' : llm.status === 'mock' ? ' warn' : '');
    renderGame(s);

    const key = `${s.phase}|${s.overlay}|${s.active_quest_id}`;
    if (key !== lastPhaseKey) { log('state', `phase=${s.phase} overlay=${s.overlay} active=${s.active_quest_id}`); lastPhaseKey = key; }

    // 서버가 아는 센서 값과 토글을 맞춘다 (리셋 등으로 서버가 바뀌었을 때)
    const sf = s.safety || {};
    if (typeof sf.door_kitchen_open === 'boolean') $('#tg-door-kitchen').checked = sf.door_kitchen_open;
    if (typeof sf.door_entrance_open === 'boolean') $('#tg-door-entrance').checked = sf.door_entrance_open;
    const dv = sf.visitor;   // 현관 확인 (2026-12-18)
    $('#dv-status').textContent = dv ? `${dv.step}${dv.quiet ? ' · 부모 앱으로만' : ''}${dv.heard ? ' · 들은 말 ' + dv.heard : ''}` : (s.phase === 'parent_home' ? '엄마 귀가 (parent_home)' : '없음');
    $('#dv-status').className = 'chip' + (dv && dv.step === 'alert' ? ' danger' : dv ? ' warn' : '');
    $('#impact-info').textContent = `impacts(10분): ${(sf.impacts || []).length}회 · stage ${sf.impact_stage || 0} · safety_mode ${sf.safety_mode ? 'ON' : 'off'}`;
    renderSafetyDev(s, sf);
    renderCameraPerson(s);

    // RFID·바닥 장난감
    renderRfid();
    if ($('#cf-floor').children.length !== toys().length) renderFloorToys();

    // 카메라 플래그도 서버 값과 맞춘다 (시나리오 리셋 occlusion/missing_toy 가 세팅한 값이 화면에 보여야 함).
    // 프로그램적 .checked 변경은 change 이벤트를 내지 않으므로 자동 전송 echo 루프가 생기지 않는다.
    const cam = serverCamera();
    if (cam) {
      $('#cf-front').checked = !!cam.occluded_front;
      $('#cf-side').checked = !!cam.occluded_side;
      if (Array.isArray(cam.floor_toy_ids)) {
        const onFloor = new Set(cam.floor_toy_ids);
        document.querySelectorAll('#cf-floor input').forEach((i) => { i.checked = onFloor.has(i.value); });
      }
    }

    // 퀴즈 정답 예시
    const qz = s.quiz || {};
    const qa = $('#quiz-answers');
    const activeQ = (s.quests || []).find((q) => q.id === s.active_quest_id);
    if (activeQ && activeQ.type === 'reading_quiz' && Array.isArray(qz.questions) && qz.questions.length) {
      const i = qz.idx || 0;
      const q = qz.questions[i];
      qa.innerHTML = q
        ? `<span class="hint">Q${i + 1}. ${escapeHtml(q.q)}${Number.isInteger(q.page) ? ' (본문 ' + q.page + '쪽)' : ''}</span> <button class="btn btn-sm" data-mic="${escapeHtml(q.ref)}">정답: ${escapeHtml(q.ref)}</button> <button class="btn btn-sm" data-mic="몰라">오답: 몰라</button>${qz.listening ? ' <span class="chip primary">듣는 중</span>' : ''}`
        : '<span class="hint">문제 없음</span>';
    } else {
      qa.innerHTML = '<span class="hint">퀴즈 진행 중일 때 표시</span>';
    }

    // 112 휴대폰
    const em = sf.emergency || {};
    const phone = $('.phone');
    const stageText = { 0: '대기', 1: '수신 중… (stage 1 연결 중)', 2: '통화 연결됨 (stage 2)', 3: '통화 종료/실패 (stage 3)' };
    $('#em-stage').textContent = em.active ? `112 · ${stageText[em.stage] || 'stage ' + em.stage}` : '대기 (emergency.active=false)';
    $('#em-detail').textContent = em.active
      ? `started_at: ${em.started_at || '-'} · connected: ${em.connected}\n안전 단어 감지: ${(sf.safety_word_hits || []).join(', ') || '-'}\noverlay=${s.overlay}`
      : `안전 단어 감지 기록: ${(sf.safety_word_hits || []).join(', ') || '없음'}`;
    phone.className = 'phone' + (em.active ? (em.connected || em.stage >= 2 ? ' connected' : ' ringing') : '');
    // 서버는 stage 1(연결 중)과 3(30초 지남)에서 받기를 허용한다 (state.py h_call_answer)
    $('#btn-em-accept').disabled = !(em.active && (em.stage === 1 || em.stage === 3));
    $('#btn-em-end').disabled = !em.active;

    // 부모 통화
    const call = s.call || {};
    const cs = $('#call-status');
    cs.textContent = `${call.status || 'none'}${call.with ? ' · ' + call.with : ''}`;
    cs.className = 'chip' + (call.status === 'ringing' || call.status === 'message' ? ' warn' : call.status === 'connected' ? ' primary' : '');
    const ringing = call.status === 'ringing';
    $('#btn-call-accept').disabled = !ringing;
    $('#btn-call-decline').disabled = !ringing;
    $('#btn-call-accept').textContent = ringing && call.with ? `받기 (${call.with})` : '받기';
    $('#btn-call-decline').textContent = ringing && call.with ? `거절 (${call.with})` : '거절';
    $('#btn-call-end').disabled = !(ringing || call.status === 'connected');
    renderCallChain(call);
    renderNative(s, call);

    // 날씨 (SPEC 14)
    const w = s.weather || null;
    $('#wx-status').textContent = w ? `weather: ${w.status || '-'}` : 'weather: -';
    $('#wx-status').className = 'chip' + (w && w.status === 'ok' ? ' primary' : w && w.status === 'error' ? ' danger' : w && w.status === 'loading' ? ' warn' : '');
    $('#wx-line').textContent = weatherText(w);

    // 방 공기·공기청정기·UPS (SPEC 20·22, room_air.js)
    if (window.SimRoomAir) window.SimRoomAir.render(s);
    // Temi 배터리·충전 (SPEC 23, battery.js)
    if (window.SimBattery) window.SimBattery.render(s);

    renderSupplies(s);

    // JSON·요약
    $('#state-json').textContent = JSON.stringify(s, null, 2);
    renderSummary(s);
  }

  // SPEC 16.3 safety.person_sensor("unknown"|"on"|"off")·word_prompt_until(iso|null) · 16.4 robot.wake {direction, at}
  function secsBetween(fromIso, toIso) {
    const a = Date.parse(fromIso), b = Date.parse(toIso);
    return Number.isNaN(a) || Number.isNaN(b) ? null : Math.round((b - a) / 1000);
  }
  /* 가위바위보·묵찌빠 한 줄 (SPEC 19.7): 종류·판·점수·(묵찌빠 공격)·마지막 판. Temi 의 다음 손은 서버가 내보내지 않는다 */
  function renderGame(s) {
    const el = $('#chip-game');
    const G = window.TemiGame;
    if (s.game === undefined || !G) { el.textContent = 'game: (서버 미반영)'; el.className = 'chip'; return; }
    const name = (s.child && s.child.name) || '아이';
    el.textContent = `game: ${G.summary(s.game, name)}`;
    el.className = 'chip' + (G.isGame(s.game) ? ' primary' : '');
  }

  function renderCameraPerson(s) {
    const cp = s.camera_person || null;
    const el = $('#cp-present');
    if (!cp) { el.textContent = '(서버 미반영)'; el.className = 'chip'; return; }
    el.textContent = cp.present ? `사람 보임 · 얼굴 ${cp.faces || 0} · 몸 ${cp.bodies || 0}` : '안 보임';
    el.className = 'chip' + (cp.present ? ' primary' : '');
    if (document.activeElement !== $('#tg-cp-preview')) $('#tg-cp-preview').checked = cp.preview !== false;
  }
  function renderSafetyDev(s, sf) {
    const ps = sf.person_sensor;
    const psEl = $('#sf-person-sensor');
    psEl.textContent = ps == null ? '(서버 미반영)' : String(ps);
    psEl.className = 'chip' + (ps === 'on' ? ' primary' : ps === 'off' ? ' warn' : '');
    const pp = $('#sf-person-present');
    pp.textContent = typeof sf.person_present === 'boolean' ? String(sf.person_present) : '-';
    pp.className = 'chip' + (sf.person_present ? ' primary' : '');
    const until = sf.word_prompt_until || null;
    const left = until && s.now_iso ? secsBetween(s.now_iso, until) : null;
    const wp = $('#sf-word-prompt');
    wp.textContent = until ? `${until}${left != null ? ` (상태를 받을 때 ${left}초 남음)` : ''}` : (sf.word_prompt_until === undefined ? '(서버 미반영)' : 'null');
    wp.className = 'chip' + (until ? ' warn' : '');
    const wk = (s.robot || {}).wake || null;
    const ago = wk && wk.at && s.now_iso ? secsBetween(wk.at, s.now_iso) : null;
    const wkEl = $('#rb-wake');
    wkEl.textContent = wk ? `direction ${wk.direction}°${ago != null ? ` · ${ago}초 전` : ''}` : 'null';
    wkEl.className = 'chip' + (wk ? ' primary' : '');
  }

  // SPEC 10.5: chain ["엄마","아빠"], chain_idx, chain_log [{who, result}], status "message", recording
  function renderCallChain(call) {
    const chain = Array.isArray(call.chain) ? call.chain : [];
    const clog = Array.isArray(call.chain_log) ? call.chain_log : [];
    const ringing = call.status === 'ringing';
    $('#call-with').textContent = ringing ? `${call.with || '?'}에게 거는 중` : call.status === 'message' ? '영상 메시지' : (call.with || '-');
    $('#call-with').className = 'chip' + (ringing || call.status === 'message' ? ' warn' : '');
    if (!chain.length) {
      $('#call-chain').innerHTML = '<span class="hint">chain 없음 (자동 통화 등 · 또는 서버 미반영)</span>';
    } else {
      const steps = chain.map((who, i) => {
        const l = clog.filter((x) => x.who === who).pop();
        const now = ringing && (call.with === who || (call.with == null && call.chain_idx === i));
        return `<span class="chip${now ? ' warn' : l ? '' : ' dim'}">${i + 1}. ${escapeHtml(who)} · ${now ? '거는 중' : l ? escapeHtml(CHAIN_RESULT[l.result] || l.result) : '대기'}</span>`;
      });
      steps.push(`<span class="chip${call.status === 'message' ? ' warn' : ' dim'}">영상 메시지${call.status === 'message' ? ' · 지금' : ''}</span>`);
      $('#call-chain').innerHTML = steps.join(' → ') + (call.chain_idx != null ? ` <span class="hint">chain_idx=${call.chain_idx}</span>` : '');
    }
    const rec = call.recording;
    $('#call-rec').textContent = call.status === 'message'
      ? (rec ? `녹화 중 (최대 ${rec.max_sec || 30}초, started_at ${rec.started_at || '-'}) · 아이 말: "${rec.text || ''}" — Temi 화면에서 보내기/다시 찍기` : '엄마 아빠 둘 다 안 받음 → 아이가 [● 녹화 시작] / [안 남길래] 고르는 중')
      : '';
  }

  // SPEC 15: call.native {session, who, state, reason, attempt, incoming} · contacts {parent, second} · available [{name, role, admin}]
  function renderNative(s, call) {
    const rb = s.robot || {}, dr = rb.drive || {};
    $('#bridge-info').textContent = rb.bridge ? `bridge: ${rb.bridge.version || '?'} · drive ${rb.bridge.drive ? 'O' : 'X'} · call ${rb.bridge.call ? 'O' : 'X'}` : 'bridge: 없음(로봇 화면 안 붙음)';
    $('#drive-info').textContent = `drive: ${dr.on ? '누르는 중' : `멈춤${dr.why ? ' (' + dr.why + ')' : ''}`}${call.by ? ` · call.by ${call.by}` : ''}${call.outcome ? ` · ${call.outcome.result}` : ''}`;
    const n = call.native;
    const el = $('#call-native');
    el.textContent = n ? `${n.state || '-'}${n.who ? ' · ' + n.who : ''}${n.incoming ? ' · 걸려 옴' : ''}${n.session ? ' · ' + n.session : ''}${n.attempt != null ? ' · attempt ' + n.attempt : ''}${n.reason ? ' · ' + n.reason : ''}` : 'null (모의 통화)';
    el.className = 'chip' + (n && n.state === 'dialing' ? ' warn' : n && n.state === 'connected' ? ' primary' : n && n.state === 'failed' ? ' danger' : '');
    $('#call-attempt').textContent = call.attempt != null ? String(call.attempt) : '-';
    const cts = call.contacts || {};
    const second = (s.parent && s.parent.second_guardian) || '아빠';
    $('#lbl-contact-second').textContent = String(second).split(' ')[0];
    ['parent', 'second'].forEach((slot) => {
      const sel = $(`#sel-contact-${slot}`);
      if (document.activeElement === sel) return;   // 고르는 중에는 다시 그리지 않는다
      const html = contactOptions(cts[slot] == null ? '' : cts[slot]);
      if (sel.dataset.html !== html) { sel.innerHTML = html; sel.dataset.html = html; }
    });
    const av = call.available;
    $('#call-available').textContent = Array.isArray(av)
      ? (av.length ? `available: ${av.map((x) => `${x.name}${x.admin ? '(관리자)' : ''}`).join(', ')}` : 'available: [] — temi 앱에서 로봇에 가족을 초대해 주세요')
      : 'available: - (Temi 화면이 call_contacts 를 아직 안 보냄)';
    const live = n && (n.state === 'dialing' || n.state === 'connected');
    document.querySelectorAll('[data-native]').forEach((b) => {
      const k = b.dataset.native;
      b.disabled = k === 'dialing' || k === 'failed' ? call.status !== 'ringing' : k === 'incoming' ? false : !live;
    });
  }

  function renderSupplies(s) {
    const sp = s.supplies || null;
    $('#sup-step').textContent = sp ? (sp.step || 'null') : '(state.supplies 없음)';
    $('#sup-step').className = 'chip' + (sp && sp.step === 'listen' ? ' primary' : sp && sp.step === 'check' ? ' warn' : '');
    $('#sup-source').textContent = (sp && sp.source) || '-';
    $('#sup-told').textContent = (sp && sp.told_at) || '-';
    const items = (sp && Array.isArray(sp.items)) ? sp.items : [];
    const quests = s.quests || [];
    $('#sup-items').innerHTML = items.length ? `<table class="sup-table"><thead><tr><th>id</th><th>종류</th><th>이름</th><th>상태</th><th>퀘스트</th></tr></thead><tbody>${items.map((it) => {
      const q = quests.find((x) => x.id === it.quest_id || (x.type === 'pack' && x.item_id === it.id));
      const st = it.kind === 'notice'
        ? `공지 · ${it.acked ? '부모 확인함' : '부모 미확인'}`
        : `${escapeHtml(it.status || '-')} (${escapeHtml(SUPPLY_STATUS[it.status] || '-')})${it.parent_status ? ' · ' + escapeHtml(PARENT_STATUS[it.parent_status] || it.parent_status) : ''}`;
      return `<tr><td><code>${escapeHtml(it.id)}</code></td><td>${it.kind === 'notice' ? '공지' : '준비물'}</td><td><b>${escapeHtml(it.name)}</b>${it.detail ? ` <span class="hint">${escapeHtml(it.detail)}</span>` : ''}</td><td>${st}</td><td>${q ? `<code>${escapeHtml(q.id)}</code> ${escapeHtml(q.status)}` : '-'}</td></tr>`;
    }).join('')}</tbody></table>` : '<span class="hint">준비물 없음</span>';
    $('#sup-transcript').textContent = sp && sp.transcript ? `transcript: "${sp.transcript}"${sp.notified ? ' · 부모 알림 보냄' : ''}` : '';
  }

  function renderSummary(s) {
    const sc = s.score || {};
    const d = s.dialog || {};
    const lines = [];
    const ch = s.child || {};
    lines.push(`<b>${escapeHtml(ch.name || '')}</b>${ch.age_band ? ` (${escapeHtml(ch.age_band)})` : ''} · ${s.day || ''} ${s.now || ''} · 기분 ${s.mood ? `${escapeHtml(MOOD_KO[s.mood] || s.mood)} <code>${escapeHtml(s.mood)}</code>` : '-'}`);
    lines.push(`점수 <b>${sc.today ?? 0}</b> / ${sc.goal ?? '-'} · 보상 ${escapeHtml(sc.reward || '-')}`);
    lines.push(`Temi: "${escapeHtml(d.temi_says || '')}"${d.listening ? ' <span class="chip primary">듣는 중</span>' : ''}`);
    if (s.weather && s.weather.status === 'ok' && s.weather.now) lines.push(`날씨 ${escapeHtml(s.weather.place || '')} ${escapeHtml(s.weather.now.temp)}° ${escapeHtml(s.weather.now.text || '')}${s.weather.air ? ' · 미세먼지 ' + escapeHtml(s.weather.air.grade) : ''}`);
    if (d.child_said) lines.push(`아이: "${escapeHtml(d.child_said)}"`);
    if (d.choices && d.choices.length) lines.push(`선택지: ${d.choices.map((c) => escapeHtml(c.label)).join(' / ')}`);
    const rf = s.refusal || {};
    if (rf.count || rf.mode) lines.push(`거절 ${rf.count || 0}회 · ${escapeHtml(rf.last_reason || '')}${rf.mode ? ` · mode ${escapeHtml(rf.mode)}` : ''}${rf.pending_suggestion ? ' · 제안: ' + escapeHtml(rf.pending_suggestion.text) : ''}`);
    if (d.pending_offer) lines.push(`제안 대기: ${escapeHtml(d.pending_offer.kind || '')} "${escapeHtml(d.pending_offer.text || '')}"`);
    const sp = s.supplies;
    if (sp && sp.step) {
      const its = sp.items || [];
      lines.push(`내일 준비물 <code>${escapeHtml(sp.step)}</code> · 준비물 ${its.filter((i) => i.kind !== 'notice').length} · 공지 ${its.filter((i) => i.kind === 'notice').length} · need ${its.filter((i) => i.status === 'need' && !i.parent_status).length}`);
    }
    (s.quests || []).forEach((q) => {
      lines.push(`<div class="q"><span>${q.order ?? '-'}. ${q.type === 'pack' ? '[챙기기] ' : ''}${escapeHtml(q.title)} <code>${q.status}</code></span><span>${q.points_earned ?? 0}/${q.points}점 · ${q.deadline || (q.est_min ? `약 ${q.est_min}분` : '-')}</span></div>`);
    });
    const tr = s.toy_rescue || {};
    lines.push(`구조 ${tr.rescued ?? 0}/${tr.total ?? 3} · 관찰 ${tr.observation ? escapeHtml(JSON.stringify(tr.observation)) : '-'}`);
    const p = s.parent || {};
    const pend = (p.approvals || []).filter((a) => a.status === 'pending');
    if (pend.length) lines.push(`부모 승인 대기: ${pend.map((a) => escapeHtml(a.title)).join(' / ')}`);
    // 서버는 최신 알림을 앞에 넣는다(insert(0)) — 순서에 기대지 않고 시각·id 로 정렬해 최근 3개
    const seq = (n) => Number((String(n.id || '').match(/(\d+)$/) || [0, 0])[1]);
    const nt = (p.notifications || []).slice().sort((a, b) => String(a.at || '').padStart(5, '0').localeCompare(String(b.at || '').padStart(5, '0')) || seq(a) - seq(b)).slice(-3);
    if (nt.length) lines.push(`최근 알림: ${nt.map((n) => `[${n.level}] ${escapeHtml(n.title)}`).join(' / ')}`);
    $('#summary').innerHTML = lines.join('<br>');
  }

  // ---------- 초기화 ----------
  buildBoxes();
  renderFloorToys();
  if (window.SimRoomAir) window.SimRoomAir.bind({ cmd, cmdChecked, log });
  if (window.SimBattery) window.SimBattery.bind({ cmd, cmdChecked, log });
  loadLan();
  setInterval(pollHealth, HEALTH_POLL_MS);
  // WS 가 늦게 붙어도 초기 토이 목록을 그리기 위해 REST 로 한 번 받는다
  fetch('/api/state').then((r) => (r.ok ? r.json() : null)).then((st) => { if (st && !state) { state = st; render(); } }).catch(() => {});
})();
