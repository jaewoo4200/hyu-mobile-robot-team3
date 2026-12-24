/* 하원 퀘스트 Temi · Temi 화면 앱
 * - TemiQuestClient.connect({role:'temi'}) 로 상태를 받아 SPEC 4.9 표대로 화면을 고른다 (클라이언트는 상태를 만들지 않는다).
 * - ?mock=1 : 서버 없이 mock.js 의 상태 샘플로 본다 (키 1~9,0,-,= → ①~⑫, [ ] → ⑬ ⑭, 영문 키 → 2026-11-10 추가 화면. 목록은 mock.js 머리말).
 *   ?preset=<키> : mock 시작 때 그 프리셋을 연다 (헤드리스 캡처용).
 * - ?dev=1  : 브리지가 있어도 dev 바를 보인다.   ?mute=1 : 효과음 끔(sfx.js).
 * - 실시간 카메라(SPEC 10.7): 화면 모듈이 render 결과에 camera:'cover'|'message' 를 넣으면 camera.js 세션을 열어 [data-live-cam] 에 붙이고,
 *   화면을 떠나면 트랙·타이머를 정리한다. 표지 단계는 2.5초마다 프레임 1장을 book_cover {auto:true} 로 보낸다(dialog.thinking 중 건너뜀, 최대 12회).
 * - 공통 선택지(SPEC 10.9): 화면 모듈이 dialog.choices 를 직접 그리면 choices:false 를 돌려준다. 그렇지 않은 화면은 #choice-bar 에 띄운다.
 * - window.TemiBridge 가 있으면 speak/startListening/goTo 를 쓰고, 결과는 window.onTemiEvent({type:'arrived'|'failed'|'asr'|'person'}) 로 받는다.
 *   goto/backoff 뒤 60초 안에 arrived/failed 가 없으면 robot_failed(timeout) 으로 보고한다.
 * - 말로 시키기(SPEC 12.5): mark_here → bridge.markHere, goto_mark → bridge.goToMark(결과는 location 'here'), follow → beWithMe,
 *   look → look, turn → turnBy(deg). 메서드가 없는 옛 브리지는 typeof 로 걸러 알리기만 한다(goto_mark 는 실패 보고).
 *   이동·따라가기 중에는 #stop-btn(멈춤 버튼)을 띄운다: 누르면 child_say '멈춰'(via stop_button) — 이동 중엔 듣기를 켜지 않기 때문.
 * - 날씨 칩(SPEC 14.7): 화면 모듈이 weather:true 를 돌려주면(idle·greeting·quest_select) 시계 옆에 아이콘 + 기온(weather.status ok 일 때만).
 * - 실제 영상통화(SPEC 15): 로봇 동작 call {who, slot, contact, attempt} → contact 가 있고 bridge.startCall 이 있으면 걸고
 *   결과를 temi cmd call_native {state:'dialing'|'failed', session, attempt, reason} 로 알린다. 브리지가 없거나 contact 가 null 이면 아무것도 안 함(모의 흐름).
 *   브리지 이벤트 call_state {session, state:STARTED|DECLINED|ENDED} → call_native {state, session, attempt(그 세션을 건 attempt)},
 *   call_event incoming started/ended → call_native incoming / ENDED (attempt 없음, SPEC 15.4). outgoing 이벤트는 로그만.
 *   시작할 때·로봇 준비·앱 복귀·재연결 때 bridge.getContacts() 를 temi cmd call_contacts {contacts:[{name, role, admin}]} 로 알린다.
 * - 앱 가려짐(SPEC 15.6): 브리지 app_state hidden(통화 화면이 덮음) 동안은 듣기·말하기를 시작하지 않고, visible(또는 visibilitychange)에서
 *   듣기 상태를 다시 맞춘다. 가려진 동안 못 한 마지막 말은 8초 안에 돌아오면 다시 말한다.
 *   가려진 동안 받은 이동 명령(goto·backoff·goto_mark·follow·look·turn)은 브리지에 보내지 않고 마지막 하나만 보관했다가 복귀하면 보낸다
 *   (Android 가 가려진 동안 위치 리스너를 떼어 도착 소식을 놓치면 듣기가 막히므로). Android 가 background 로 돌려준 이동도 같이 보관한다.
 * - 실기기 체크리스트 피드백 (SPEC 16):
 *   16.6 다시 듣기: 「다시 말하려면 여기를 눌러 줘」(#listen-note)는 서버가 듣기를 원하는데 듣고 있지 않고 곧 다시 들을 예정도 없으면 언제나 뜬다
 *        (말하는 중·이동 중·앱이 가려진 동안·자동 다시 듣기 대기 중 제외, 잠깐의 틈에 깜빡이지 않게 0.8초 뒤). Android 가 moving 으로 거절했는데
 *        화면은 이동 중이 아니면 2초 뒤 한 번 다시 시도한다. 이동 시간 초과(60초) 때는 bridge.stopMovement() 도 부른다(그 failed stopped 는 서버에 또 보내지 않는다).
 *        아이 말(asr)을 서버에 보낸 뒤에는 대답이 올 때까지(1.5초까지) 듣기를 새로 켜지 않는다 — 서버 방송은 state → say → robot 순서라,
 *        state 만 보고 듣기(wakeup)를 켜면 곧바로 오는 대답·회전(look) 직전에 wakeup 이 나가 Temi 가 그 움직임을 멈출 수 있다.
 *   16.3 안전 단어: safety.word_prompt_until 이 지나기 전까지 위쪽 띠(#word-band)를 보이고 서버가 듣기를 원하는 것으로 친다(TTS 없음, 이동은 멈추지 않음).
 *        브리지 person 이벤트의 detection 값 → temi cmd person_sensor {available} (값이 바뀔 때·재연결 때만).
 *   16.4 날 봐: 브리지 wake {direction, yaw} → temi cmd wake_heard {direction}. 로봇 동작 look 에 turn 이 있고 bridge.lookAt 이 있으면 lookAt(turn).
 *   16.8 진단 기록: 브리지 이벤트·듣기 시작·로봇 명령을 temi cmd client_log {kind, data} 로 남긴다(초당 5개까지, 브리지가 있고 서버에 붙어 있을 때만, 아이 말은 싣지 않음).
 * - 가위바위보·묵찌빠(SPEC 19.7): state.game 이 있고 대기·퀘스트 고르기·끝 화면이면 위쪽 가운데 #game-card(game_card.js)를 띄우고 #stage 에 game-on.
 * - 공기청정기(SPEC 20.7): room_air.purifier.state 가 on 이면 왼쪽 위 시계 아래 #air-tag "🌀 공기청정기"(통화·안전 화면에서는 숨김).
 * - Temi 배터리(SPEC 23.3·23.6): 브리지 battery {level, charging} → temi cmd battery {level, charging}(값이 바뀔 때, 다시 붙을 때,
 *   서버 값이 없거나 5분 넘게 묵었을 때 — 앱이 가려진 동안은 빼고, 돌아오면 다시 읽는다). 시작할 때 bridge.getBattery()(0.6)로 지금 값을 읽는다. robot.battery 가 20% 이하이고
 *   충전 중이 아니면 시계 옆 .batt "🔋 15%"(공기청정기 표시와 같은 때 숨김).
 * - 부모 방향 조작(SPEC 26.1, 브리지 0.7): 로봇 동작 drive {dir, seq} → bridge.drive(dir), drive_stop {seq} → bridge.driveStop(). 번호가 받은 것보다
 *   작거나 같은 drive 는 버린다(멈춤 뒤에 늦게 온 명령). 서버가 보낸 지 0.5초 넘은 것(at)도 버린다(Wi-Fi 가 막혔다 풀림, SPEC 26.5). 서버와 끊기면 바로 driveStop. 앱 쪽은 새 명령이 500 ms 없으면 화면과 상관없이 멈춘다.
 *   붙을 때마다 temi cmd bridge_info {version, drive, call} 로 앱이 할 수 있는 일을 알린다 — 브리지가 없는 노트북 화면은 보내지 않는다.
 * - 부모가 시킨 통화·현관 경계 통화(SPEC 26.2·26.3): 로봇 동작 call 에 say_first 가 있으면 Temi 말이 끝난 뒤(최대 6초) 건다. 앱이 세션을 못 받았으면(no_session)
 *   8초 동안 call_event outgoing 을 기다렸다가 결과를 알린다 — 걸렸는지 모르면서 걸었다고 하지 않는다. */
(function () {
  const UI = window.TemiUI, S = window.TemiScreens;
  const W = 1280, H = 800;
  const qs = new URLSearchParams(location.search);
  const MOCK = qs.get('mock') === '1';
  const DEV = qs.get('dev') === '1';
  const bridge = window.TemiBridge || null;

  const $ = (id) => document.getElementById(id);
  const stage = $('stage'), screenEl = $('screen'), clockEl = $('clock'), scoreEl = $('score-pill'), camEl = $('camera-badge');
  const bannerEl = $('remote-banner'), remoteWin = $('remote-window'), remoteSay = $('remote-say'), hintEl = $('safety-hint');
  const effectEl = $('effect'), toastEl = $('toast'), connEl = $('conn'), devbar = $('devbar'), camModal = $('camera-modal');
  const noteEl = $('listen-note'), choiceBar = $('choice-bar'), stopBtn = $('stop-btn'), bandEl = $('word-band');
  const gameEl = $('game-card'), airEl = $('air-tag');

  /* ---------- 캔버스 scale-to-fit ---------- */
  function fit() {
    const vp = $('viewport').getBoundingClientRect();
    const s = Math.min(vp.width / W, vp.height / H);
    stage.style.transform = `scale(${s})`;
    stage.style.left = `${Math.max(0, (vp.width - W * s) / 2)}px`;
    stage.style.top = `${Math.max(0, (vp.height - H * s) / 2)}px`;
  }
  window.addEventListener('resize', fit);

  /* ---------- 클라이언트 ---------- */
  const client = MOCK ? window.TemiMock.create() : window.TemiQuestClient.connect({ role: 'temi' });
  const ctx = {                       // 화면 모듈에 넘기는 로컬 표시 상태 (서버 상태가 아님)
    cmd: (n, p) => client.cmd(n, p),
    timers: [],                       // 현재 화면이 만든 타이머 (화면 전환 시 정리)
    listening: false,                 // 로컬 음성 인식 동작 중
    rewardGranted: false,             // 서버 score.reward_granted (상태마다 다시 계산, reward_granted 이벤트는 즉시 반영용)
    leaveMessageOpen: false,          // ⑨ 메시지 입력창 열림 (체인을 모르는 서버용 dev 대체 경로)
    cameraAvailable: !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia),
    camSource: null,                  // 실시간 카메라 출처: null | pending | local | server | none
    cover: { tries: 0, exhausted: false },   // 표지 자동 전송 횟수·포기 여부
    ringKey: '', ringSince: 0,        // ⑨ "거는 중 N초" 기준 시각
    mock: MOCK,
  };
  let state = null, lastKey = '', lastScreen = '', breakDoneSentFor = null, lastChoiceBar = '', lastWx = '', lastGameCard = '', gameSeen = null;
  const wxEl = clockEl.querySelector('.wx');
  const battEl = clockEl.querySelector('.batt');   // 옛 index.html(배터리 칸 없음)이면 null

  /* ---------- 화면 선택 (SPEC 4.9) ---------- */
  function pickScreen(s) {
    const ov = s.overlay;
    if (ov === 'emergency') return 'emergency';
    if (ov === 'danger_door') return 'danger_door';
    if (ov === 'safety_hold') return 'safety_hold';
    if (ov === 'call') return 'call';
    if (ov === 'door_visitor') return 'door_visitor';   // 현관 확인 (2026-12-18) — 쉬는 시간 위에도 뜬다
    if (ov === 'refusal' || s.phase === 'break') return 'refusal';
    if (ov === 'remote') return 'remote';
    switch (s.phase) {
      case 'greeting': return 'greeting';
      case 'supplies': return 'supplies';
      case 'quest_select': return 'quest_select';
      case 'quest_running': {
        const q = UI.activeQuest(s); const t = q && q.type;
        return t === 'reading_quiz' ? 'reading_quiz' : t === 'pack' ? 'pack' : 'toy_rescue';
      }
      case 'mission_clear': case 'done': return 'mission_clear';
      case 'parent_home': return 'parent_home';            // 엄마 귀가 뒤 (2026-12-18)
      default: return 'idle';
    }
  }

  /* 사람이 보일 때만 미션 화면, 아니면 깜빡이는 눈 (presence.js, 2026-12-18). 파일이 없는 옛 조합이면 예전처럼 상태대로 */
  const presence = window.TemiPresence ? window.TemiPresence.create(function () { return Date.now(); }) : null;
  function shownScreen() { const picked = pickScreen(state); return presence ? presence.view(picked, state) : picked; }
  function presenceChanged() { if (state && presence && shownScreen() !== lastScreen) render(); }

  function render() {
    if (!state) return;
    const name = shownScreen();
    const mod = S[name] || S.idle;
    /* 미션 화면에서 눈으로 쉬는 중이면 눈 아래에 선택지 버튼을 겹쳐 두지 않는다 */
    const resting = name === 'idle' && state.phase !== 'idle';
    const out = mod.render(resting ? Object.assign({}, state, { dialog: Object.assign({}, state.dialog, { choices: [] }) }) : state, ctx);
    const key = name + '|' + out.html;
    if (key !== lastKey) {
      ctx.timers.forEach(clearTimeout); ctx.timers = [];
      screenEl.innerHTML = out.html;
      screenEl.dataset.screen = name;
      screenEl.classList.toggle('no-chrome', !!out.noChrome);
      if (mod.mount) mod.mount(screenEl, state, ctx);
      lastKey = key;
      if (name !== lastScreen) { lastScreen = name; if (name !== 'call') ctx.leaveMessageOpen = false; }
    }
    /* 실시간 카메라·표지 자동 전송 */
    if (!out.coverStage && (ctx.cover.tries || ctx.cover.exhausted)) ctx.cover = { tries: 0, exhausted: false };
    syncLive(out.camera || null);
    syncCoverSender(out.camera === 'cover' && ctx.camSource === 'local');
    if (!camModal.hidden && modalScreen && modalScreen !== name) closeCamera();
    /* 공통 선택지 바: 화면이 직접 그리지 않을 때만 */
    const bar = out.choices === false ? '' : UI.choiceButtons(state, { cls: 'floating' });
    if (bar !== lastChoiceBar) { lastChoiceBar = bar; choiceBar.innerHTML = bar; }
    choiceBar.hidden = !bar;
    /* 테마·공통 크롬 */
    const robot = state.robot || {};
    const remoteOn = !!robot.remote_connected || state.overlay === 'remote';
    /* 안전 단어 1회째 띠 (SPEC 16.3): word_prompt_until 이 지나기 전까지. 긴급 화면에는 띄우지 않는다 */
    const sf = state.safety || {};
    const emergencyOn = state.overlay === 'emergency' || !!(sf.emergency && sf.emergency.active);
    const wordOn = wordPromptActive() && !emergencyOn;
    wordPromptShown = wordPromptActive();
    const gameOn = syncGameCard(name);
    stage.className = `theme-${out.theme || 'warm'}${remoteOn ? ' banner-on' : ''}${robot.camera_on ? ' cam-on' : ''}${wordOn ? ' word-on' : ''}${gameOn ? ' game-on' : ''}`;
    if (wordOn) bandEl.textContent = wordBandText();
    bandEl.hidden = !wordOn;
    clockEl.hidden = out.clock === false;
    clockEl.querySelector('.time').textContent = UI.fmtClock(MOCK ? null : state.now);
    /* 날씨 칩 (SPEC 14.7): 화면 모듈이 weather:true 일 때만, weather.status ok 일 때만 */
    const wx = out.weather ? UI.weatherChip(state) : '';
    if (wx !== lastWx) { lastWx = wx; wxEl.innerHTML = wx; }
    wxEl.hidden = !wx;
    clockEl.querySelector('.screen-name').textContent = out.title || '';
    const chromeOk = out.clock !== false && !out.noChrome && !emergencyOn && !wordOn;
    syncAirTag(chromeOk);
    syncBatteryTag(chromeOk);
    const sc = state.score || {};
    scoreEl.hidden = out.score === false;
    scoreEl.querySelector('.today').textContent = sc.today || 0;
    scoreEl.querySelector('.goal').textContent = sc.goal || 60;
    scoreEl.querySelector('.bar i').style.width = `${Math.min(100, Math.round(((sc.today || 0) / (sc.goal || 60)) * 100))}%`;
    camEl.hidden = !robot.camera_on;
    bannerEl.hidden = !remoteOn; remoteWin.hidden = !remoteOn;
    bannerEl.lastChild.textContent = `${robot.remote_by || '엄마'}가 연결 중이야`;
    if (!remoteOn) remoteSay.hidden = true;
    /* 멈춤 버튼 (SPEC 12): 이동(moving_to)·말로 시킨 이동(순찰 route 포함, 12.6)·따라가기 중. 실기기는 이동 중 듣기를 켜지 않으므로(아래 syncListening)
     * '멈춰'를 말로 못 듣는다 → 화면 버튼이 같은 말을 보낸다. 긴급 화면에는 띄우지 않는다. */
    const task = robot.task || null;
    const movingNow = !!robot.moving_to || !!(robot.drive && robot.drive.on) || !!(task && (task.kind === 'follow' || task.kind === 'go' || task.kind === 'go_and_back' || task.kind === 'route'));
    stopBtn.hidden = !movingNow || state.overlay === 'emergency';
    /* 작은 확인 문구(60초 안의 1회째): 띠가 떠 있는 동안은 겹치지 않게 숨긴다 */
    const hits = sf.safety_word_hits || [];
    hintEl.hidden = !(hits.length >= 1 && !emergencyOn && !wordOn);
    updateListenNote();
    tick();
  }

  /* ---------- 가위바위보·묵찌빠 카드 (SPEC 19.7) ----------
   * 게임을 시작할 수 있는 화면(대기·퀘스트 고르기·끝·엄마 귀가 뒤)에서만 위쪽 가운데에 띄운다. 통화·안전·거절 화면, 퀘스트 진행 중에는 숨긴다
   * (서버가 그때 게임을 끝내지만 상태가 엇갈려 와도 화면을 가리지 않게). 카드가 뜨면 #stage 에 game-on — CSS 가 듣기 안내를 카드 아래로,
   * 화면 내용을 카드 아래로 내린다. game_card.js 가 없는 옛 파일 조합이면 아무것도 안 한다.
   * gameSeen: 지금 판 결과를 처음 본 때(dialog.turn) — 카드가 숨어 있어도 매번 새로 받아, 다음 판을 부른 뒤 두 손을 "?"로 되돌린다. */
  const GAME_SCREENS = { idle: true, quest_select: true, mission_clear: true, parent_home: true };
  function syncGameCard(name) {
    const card = window.TemiGameCard;
    gameSeen = card && typeof card.seen === 'function' ? card.seen(gameSeen, state) : null;
    const html = card && GAME_SCREENS[name] === true ? card.render(state, gameSeen) : '';
    if (html !== lastGameCard) { lastGameCard = html; gameEl.innerHTML = html; }
    gameEl.hidden = !html;
    return !!html;
  }

  /* ---------- 공기청정기 켜짐 표시 (SPEC 20.7) ----------
   * room_air.purifier.state 가 on 이면 왼쪽 위 시계 아래에 "🌀 공기청정기". 시계가 있는 화면에서만 — 통화·안전·원격 화면(시계 없음)과
   * 긴급·안전 단어 띠가 떠 있는 동안은 숨긴다. 자리(styles.css .air-tag)는 카메라 창(오른쪽 위)·게임 카드(가운데)·날씨 칩(시계 줄)과 겹치지 않는다.
   * shared/room_air.js 가 없는 옛 파일 조합이면 띄우지 않는다. */
  const AIR_HIDE_OVERLAYS = { call: true, emergency: true, danger_door: true, safety_hold: true };
  function syncAirTag(allowed) {
    if (!airEl) return;                   // 웹뷰가 옛 index.html 을 들고 있는 경우
    const RA = window.TemiRoomAir;
    const show = allowed && AIR_HIDE_OVERLAYS[state.overlay] !== true && !!RA && RA.purifierOn(state);
    airEl.hidden = !show;
  }

  /* ---------- 배터리 부족 표시 (SPEC 23.6) ----------
   * robot.battery 가 20% 이하이고 충전 중이 아니면 시계 옆에 "🔋 15%". 공기청정기 표시와 같은 때(통화·안전 화면, 긴급·안전 단어 띠) 숨긴다.
   * shared/battery.js 가 없는 옛 파일 조합이면 띄우지 않는다. */
  let lastBattTag = '';
  function syncBatteryTag(allowed) {
    if (!battEl) return;
    const TB = window.TemiBattery;
    const text = allowed && AIR_HIDE_OVERLAYS[state.overlay] !== true && TB ? TB.tagText(state) : '';
    if (text !== lastBattTag) { lastBattTag = text; battEl.textContent = text; }
    battEl.hidden = !text;
  }

  /* ---------- 안전 단어 1회째 (SPEC 16.3) ----------
   * safety.word_prompt_until(서버 시각 iso)이 지금보다 뒤면 띠를 보이고 듣기를 원하는 것으로 친다. 기기 시계가 서버와 달라도
   * 20초를 맞게 세도록 상태를 받을 때의 서버 시각(now_iso)과 기기 시각의 차이(serverSkewMs)를 더해 비교한다. */
  let serverSkewMs = 0, wordPromptShown = false, lastWordPromptKey = null;
  function noteServerClock(iso) {
    const t = typeof iso === 'string' ? Date.parse(iso) : NaN;
    if (!isNaN(t)) serverSkewMs = t - Date.now();
  }
  function wordPromptActive() {
    const until = state && state.safety ? state.safety.word_prompt_until : null;
    const t = typeof until === 'string' ? Date.parse(until) : NaN;
    return !isNaN(t) && t > Date.now() + serverSkewMs;
  }
  function safetyWord() {
    const set = state && state.parent && state.parent.settings;
    return (set && set.safety_word) || '살려주세요';
  }
  function wordBandText() {
    const w = safetyWord();
    return `도움이 필요하면 '${w}'${UI.josa(w, '을', '를').slice(w.length)} 한 번 더 말해 줘`;
  }
  /* 새 띠가 뜨면(1회째를 막 들음) 다시 듣기 횟수·보류를 지워 두 번째 말을 바로 들을 수 있게 한다 */
  function noteWordPrompt(s) {
    const key = (s && s.safety && s.safety.word_prompt_until) || null;
    if (key === lastWordPromptKey) return;
    lastWordPromptKey = key;
    if (key && hasBridgeASR) { clearReplyWait(); bridgeResetListen(); }   // 1회째에는 TTS 대답이 없다 → 대답을 기다리지 않는다
  }

  /* ---------- 1초 틱: 카운트다운·경과 시간·링 ---------- */
  function tick() {
    const now = Date.now();
    screenEl.querySelectorAll('[data-countdown]').forEach((el) => {
      const ends = Number(el.dataset.countdown);
      if (!ends) { el.textContent = el.dataset.fallback || ''; return; }
      const left = (ends - now) / 1000;
      el.textContent = UI.mmss(left);
      if (el.dataset.breakEnds && left <= 0 && breakDoneSentFor !== el.dataset.breakEnds) { breakDoneSentFor = el.dataset.breakEnds; client.cmd('break_done', {}); }
    });
    screenEl.querySelectorAll('[data-ring]').forEach((el) => {          // SVG <circle>: Chrome < 55 는 SVG 요소에 dataset 이 없다 → getAttribute
      const ends = Number(el.getAttribute('data-ring')), total = Number(el.getAttribute('data-total')) || 300;
      const circ = Number(el.getAttribute('stroke-dasharray'));
      const frac = ends ? Math.max(0, Math.min(1, (ends - now) / 1000 / total)) : 1;
      el.setAttribute('stroke-dashoffset', String(circ * (1 - frac)));
    });
    screenEl.querySelectorAll('[data-elapsed]').forEach((el) => {
      const st = Number(el.dataset.elapsed);
      el.textContent = st ? UI.mmss2((now - st) / 1000) : '00:00';
    });
    screenEl.querySelectorAll('[data-secs]').forEach((el) => {          // ⑨ "거는 중 N초"
      const st = Number(el.dataset.secs);
      el.textContent = `${st ? Math.max(0, Math.floor((now - st) / 1000)) : 0}초`;
    });
    screenEl.querySelectorAll('[data-rec]').forEach((el) => {           // ⑨ 녹화 "0:02 / 0:30"
      const st = Number(el.dataset.rec), max = Number(el.dataset.max) || 30;
      el.textContent = UI.mmss(st ? Math.min(max, Math.floor((now - st) / 1000)) : 0);
    });
    if (MOCK && state) clockEl.querySelector('.time').textContent = UI.fmtClock(null);
  }
  setInterval(function () {
    tick();
    /* 안전 단어 띠의 20초가 지났다(서버 상태가 아직 안 왔어도) → 띠를 내리고 듣기 상태를 다시 맞춘다 (SPEC 16.3) */
    if (state && wordPromptShown && !wordPromptActive()) { try { render(); } catch (e) { console.error(e); } syncListening(); }
  }, 1000);

  /* ---------- 토스트 ---------- */
  let toastTimer = null;
  function toast(text, ms) {
    toastEl.textContent = text; toastEl.hidden = false;
    clearTimeout(toastTimer); toastTimer = setTimeout(() => { toastEl.hidden = true; }, ms || 2200);
  }

  /* ---------- ⑥ 효과 오버레이 ---------- */
  let effectTimer = null;
  function showEffect(ev) {
    const sc = (state && state.score) || {};
    const total = ev.total != null ? ev.total : (sc.today || 0);
    const goal = sc.goal || 60;
    const pts = Number(ev.points) || 0;
    const from = Math.max(0, total - pts);
    const label = ev.label || { rescue: '집에 왔어!', star: '정답!', combo: '콤보!', clear: '미션 클리어!' }[ev.name] || '';
    if (window.TemiSfx) window.TemiSfx.play(ev.name);
    const stars = [[150, 110, 48], [310, 310, 24], [860, 350, 22], [230, 560, 40], [1000, 520, 44], [1120, 180, 30]]
      .map(([x, y, s], i) => `<span class="star" style="left:${x}px;top:${y}px;width:${s}px;height:${s}px;animation-delay:${i * 0.08}s">${UI.icon('starFill', s)}</span>`).join('');
    let rays = '';
    for (let i = 0; i < 16; i++) rays += `<i class="ray ${i % 2 ? 'short' : ''}" style="transform:rotate(${i * 22.5}deg) translateY(${i % 2 ? 120 : 110}px)"></i>`;
    const comboN = ev.combo || (ev.name === 'combo' ? 2 : 0);
    const comboPts = ev.combo_points != null ? ev.combo_points : (ev.name === 'combo' ? pts : 0);
    const combo = comboN ? `<div class="combo"><small>콤보 보너스</small><b>${comboN}연속! +${comboPts}</b></div>` : '';
    effectEl.innerHTML = `${stars}
      <div class="burst">${rays}<div class="disc"><div class="pts">${pts > 0 ? '+' + pts : '★'}</div><div class="lbl">${UI.esc(label)}</div></div></div>
      ${combo}
      <div class="gauge"><span>오늘의 점수</span><span class="bar"><i style="width:${Math.min(100, from / goal * 100)}%"></i></span><span class="num"><b>${total}</b> <span>/ ${goal}</span></span></div>`;
    effectEl.hidden = false;
    requestAnimationFrame(() => requestAnimationFrame(() => { const bar = effectEl.querySelector('.gauge .bar i'); if (bar) bar.style.width = `${Math.min(100, total / goal * 100)}%`; }));
    clearTimeout(effectTimer);
    effectTimer = setTimeout(() => { effectEl.hidden = true; }, 2000);
  }

  /* ---------- 음성: TTS / ASR ----------
   * - "서버가 듣기를 원하는지"는 listen 이벤트(on/off)를 우선하고, 이벤트가 없으면 서버 상태(quiz.listening / dialog.listening)로 판단한다.
   * - 브라우저 TTS 가 말하는 동안은 마이크를 끄고(노트북 스피커 소리를 아이 말로 인식하지 않도록) 발화가 끝난 뒤 켠다.
   * - Web Speech 인식은 한 구절 뒤 스스로 끝나므로, 서버가 아직 듣기를 원하면 다시 시작한다.
   * - 음성 인식이 없거나 차단되면 본 화면에 "아래 입력창에 적어 줘" 안내(#listen-note)를 띄운다. */
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition || null;
  const hasBridgeASR = !!(bridge && typeof bridge.startListening === 'function');
  let recog = null, lastListenEvent = null, prevStateListening = null;
  let srBlocked = false, srBlockReason = '', fastFails = 0, startedAt = 0, restartTimer = null;
  let speaking = false, currentUtter = null, speakGuard = null;
  let bridgeTtsPending = 0, bridgeRelisten = 0, bridgeRelistenTimer = null, bridgeHold = false;
  let movingRetryTimer = null, movingRetryUsed = false, noteTimer = null;
  let staleMoveSuspected = false;  // 화면은 이동 중이 아닌데 Android 가 moving 으로 듣기를 거절했다 (Android 의 이동 중 표시가 남았을 수 있다)
  const BRIDGE_RELISTEN_MAX = 3;   // Temi 가 스스로 듣기를 끝냈을 때 다시 듣는 횟수 (그 뒤에는 안내 문구를 누르면 다시 듣는다)
  const MOVING_RETRY_MS = 2000;    // Android 가 moving 으로 거절했는데 화면은 이동 중이 아닐 때 한 번 다시 시도하기까지 (SPEC 16.6)
  const NOTE_DELAY_MS = 800;       // 안내 문구는 조건이 이만큼 이어질 때 띄운다 (아이 말을 보낸 뒤 서버 대답을 기다리는 틈에 깜빡이지 않게)
  const NOTE_TAP_TEXT = '다시 말하려면 여기를 눌러 줘';
  /* 아이 말을 서버에 보낸 뒤 대답(say)을 기다리는 시간. 이 동안은 듣기를 새로 켜지 않고 안내 문구도 띄우지 않는다.
   * 서버는 한 대답을 state → say → robot 순서로 보낸다: state 만 보고 듣기(wakeup)를 켜면 바로 뒤의 말·회전(lookAt) 직전에 wakeup 이 나가
   * Temi 가 방금 시작한 움직임을 멈출 수 있다(wakeup 은 약 0.15초 뒤 이동을 취소한다). 대답이 이보다 늦으면(LLM 생각 중) 다시 듣는다. */
  const REPLY_WAIT_MS = 1500;
  let replyWaitTimer = null;
  function clearReplyWait() { clearTimeout(replyWaitTimer); replyWaitTimer = null; }
  function holdForReply() {
    clearReplyWait();
    replyWaitTimer = setTimeout(function () { replyWaitTimer = null; syncListening(); }, REPLY_WAIT_MS);
  }
  function bridgeTtsDone() {
    if (bridgeTtsPending > 0) bridgeTtsPending--;
    if (bridgeTtsPending > 0) return;
    clearTimeout(speakGuard); speaking = false;
    firePendingCall();                // 말이 끝나기를 기다리던 실제 통화 (SPEC 26.2) — 듣기를 켜기 전에
    bridgeResetListen();              // 새로 말했으니 다시 듣기 횟수 초기화
    syncListening();
  }
  /* 자동 다시 듣기 예약(끝난 뒤 0.5초·moving 거절 뒤 2초)을 지운다. 값이 null 이면 예약이 없다는 뜻이다 (안내 문구 조건) */
  function clearRelistenTimers() {
    clearTimeout(bridgeRelistenTimer); bridgeRelistenTimer = null;
    clearTimeout(movingRetryTimer); movingRetryTimer = null;
  }
  function bridgeResetListen() { clearRelistenTimers(); bridgeRelisten = 0; bridgeHold = false; movingRetryUsed = false; }
  /* Temi 가 스스로 듣기를 끝냄 → 상태 수신마다 바로 다시 켜지 않도록 bridgeHold 로 막고, 정해진 횟수만 0.5초 뒤 다시 듣는다 */
  function bridgeListenEnded() {
    clearRelistenTimers();
    bridgeHold = true;
    if (!serverWantsListening() || speaking || bridgeRelisten >= BRIDGE_RELISTEN_MAX) { updateListenNote(); return; }
    bridgeRelisten++;
    bridgeRelistenTimer = setTimeout(function () { bridgeRelistenTimer = null; bridgeHold = false; syncListening(); }, 500);
  }
  /* Android 가 '이동 중'이라며 듣기를 거절함(listen_state off, reason moving). 화면도 이동 중으로 알면 이동이 끝날 때 다시 듣는다.
   * 화면은 이동 중이 아니라고 알면(Android 의 이동 중 표시가 남음) 2초 뒤 한 번만 다시 시도하고, 또 거절되면 안내 문구를 띄운다 (SPEC 16.6) */
  function bridgeListenRejectedMoving() {
    clearRelistenTimers();
    if (robotIsMoving() || appHidden || !serverWantsListening()) { updateListenNote(); return; }
    bridgeHold = true;               // 상태를 받을 때마다 바로 다시 켜지 않게 (안내를 누르거나 새 말이 끝나면 풀린다)
    staleMoveSuspected = true;
    if (!movingRetryUsed) {
      movingRetryUsed = true;
      movingRetryTimer = setTimeout(function () { movingRetryTimer = null; bridgeHold = false; syncListening(); }, MOVING_RETRY_MS);
    }
    updateListenNote();
  }
  /* 안내 문구를 누름 → 다시 듣는다. 바로 앞 거절이 moving 이었는데 화면·서버는 이동 중이 아니면(따라가기 중 제외) 먼저 멈춤을 보내
   * Android 의 남은 이동 중 표시를 지운다 — 그러지 않으면 눌러도 또 거절된다. 그 멈춤의 failed stopped 는 서버에 보내지 않는다 */
  function clearStaleBridgeMove() {
    const task = state && state.robot ? state.robot.task : null;
    if (!staleMoveSuspected || robotIsMoving() || (task && task.kind === 'follow')) return;
    if (!bridge || typeof bridge.stopMovement !== 'function') return;
    stoppedEcho = { loc: null, until: Date.now() + STOPPED_ECHO_MS };
    try { bridge.stopMovement(); clientLog('stale_move_cleared', {}); } catch (e) { console.error(e); stoppedEcho = null; }
  }
  noteEl.addEventListener('click', function () {
    if (!hasBridgeASR) return;
    clearStaleBridgeMove();
    staleMoveSuspected = false;
    clearReplyWait(); bridgeResetListen(); syncListening();
  });

  function stateListening(s) { return !!(s && ((s.quiz && s.quiz.listening) || (s.dialog && s.dialog.listening))); }
  /* 안전 단어 1회째 띠가 떠 있는 동안은 서버가 듣기를 원하는 것으로 친다 (SPEC 16.3) */
  function serverWantsListening() { return wordPromptActive() || (lastListenEvent != null ? lastListenEvent : stateListening(state)); }
  function noteState(s) {
    /* 서버 상태의 listening 값이 바뀌면 그 뒤로는 상태를 믿는다 (이벤트는 그 사이의 명시적 요청) */
    const sl = stateListening(s);
    if (sl !== prevStateListening) { prevStateListening = sl; lastListenEvent = null; if (hasBridgeASR) bridgeResetListen(); }
  }
  /* 「다시 말하려면 여기를 눌러 줘」를 보일 때 (SPEC 16.6): 서버가 듣기를 원하는데 듣고 있지 않고, 곧 다시 들을 예정도 없다.
   * 말하는 중·이동 중·앱이 가려진 동안·자동 다시 듣기 예약 중·방금 보낸 말의 대답을 기다리는 중에는 보이지 않는다. */
  function bridgeNoteWanted() {
    return serverWantsListening() && !ctx.listening && !speaking && !robotIsMoving() && !appHidden
      && !bridgeRelistenTimer && !movingRetryTimer && !replyWaitTimer;
  }
  function updateListenNote() {
    const want = serverWantsListening();
    if (hasBridgeASR) {
      if (!bridgeNoteWanted()) { clearTimeout(noteTimer); noteTimer = null; noteEl.hidden = true; return; }
      if (!noteEl.hidden || noteTimer) return;      // 이미 보이거나 곧 보일 예정
      noteTimer = setTimeout(function () {
        noteTimer = null;
        if (!bridgeNoteWanted()) return;
        noteEl.textContent = NOTE_TAP_TEXT; noteEl.hidden = false;
      }, NOTE_DELAY_MS);
      return;
    }
    const show = want && !ctx.listening && (srBlocked || !SR);
    noteEl.hidden = !show;
    if (show) noteEl.textContent = (srBlocked && srBlockReason !== 'unsupported') ? '마이크를 쓸 수 없어서 말을 못 들어. 아래 입력창에 적어 줘' : '이 화면에서는 말로 안 들려. 아래 입력창에 적어 줘';
  }
  /* 서버 의도와 로컬 마이크 상태를 맞춘다 (상태 수신·listen 이벤트·TTS 종료·인식 종료 때마다 호출) */
  /* 2026-11-10 실기기: Temi 는 듣기(wakeup)가 시작되면 하던 이동을 취소한다(goTo abort, 약 0.15초 뒤).
   * → 이동 중에는 듣기를 새로 켜지 않고, 도착·실패로 이동이 끝나면 그때 듣는다. */
  var bridgeMoving = false;
  var driveOn = false;            // 부모가 방향 버튼을 누르고 있어 움직이는 중 (SPEC 26.1, 아래 방향 조작 절)
  var deferredMove = null, lastBridgeMove = null;   // 가려진 동안 보관한 이동 / 브리지에 마지막으로 보낸 이동 (아래 로봇 명령 절)
  /* 앱이 가려짐(Android app_state hidden — 통화 화면이 덮음, SPEC 15.6). 이 동안은 듣기·말하기를 시작하지 않는다 */
  var appHidden = false, missedSay = null;
  /* lookAt(부른 쪽으로 돌기, SPEC 16.4)의 회전이 끝날 때까지도 듣기를 켜지 않는다 — 듣기(wakeup)를 켜면 Temi 가 하던 움직임을 멈춘다.
   * Android 가 look_state(turning 이 아닌 값)로 회전이 끝났다고 알리거나 LOOK_TURN_HOLD_MS 가 지나면 푼다. */
  const LOOK_TURN_HOLD_MS = 4500;
  var lookTurnHold = false, lookTurnTimer = null;
  function clearLookTurnHold() { lookTurnHold = false; clearTimeout(lookTurnTimer); lookTurnTimer = null; }
  function holdForLookTurn() { clearLookTurnHold(); lookTurnHold = true; lookTurnTimer = setTimeout(endLookTurnHold, LOOK_TURN_HOLD_MS); }
  function endLookTurnHold() { if (!lookTurnHold) return; clearLookTurnHold(); syncListening(); }
  function robotIsMoving() { return hasBridgeASR && (bridgeMoving || driveOn || lookTurnHold || !!(state && state.robot && state.robot.moving_to)); }
  function syncListening() {
    const want = serverWantsListening();
    if (want && !ctx.listening && !speaking && !restartTimer && !(hasBridgeASR && bridgeHold) && !replyWaitTimer && !robotIsMoving() && !appHidden) startListening();
    else if (!want && (ctx.listening || restartTimer)) stopListening();
    updateListenNote();
  }

  function speak(text) {
    if (!text) return;
    if (appHidden && bridge) {
      /* 통화 화면 위로 Temi 가 끼어들어 말하지 않게. 곧 돌아오면 다시 말한다(onAppVisible) */
      missedSay = { text: text, at: Date.now() };
      if (window.console) console.log('앱이 가려져 있어 말하지 않음:', text);
      return;
    }
    if (bridge && typeof bridge.speak === 'function') {
      /* 말하는 동안은 듣지 않는다: 듣기를 먼저 끄고, tts_done 이 모두 올 때까지 speaking 을 유지한다 */
      clearReplyWait();               // 기다리던 대답이 왔다 (말이 끝나면 bridgeTtsDone 이 듣기를 다시 맞춘다)
      if (ctx.listening || restartTimer) stopListening();
      bridgeTtsPending++; speaking = true;
      updateListenNote();             // 떠 있던 「다시 말하려면…」 안내는 말을 시작하면 바로 내린다 (SPEC 16.6 '말하는 중 제외')
      clearTimeout(speakGuard); speakGuard = setTimeout(function () { bridgeTtsPending = 0; bridgeTtsDone(); }, Math.min(25000, 4000 + text.length * 250));
      try { bridge.speak(text); } catch (e) { console.error(e); bridgeTtsPending = 0; bridgeTtsDone(); }
      return;
    }
    if (!('speechSynthesis' in window)) return;
    try {
      clearReplyWait();                                             // 기다리던 대답이 왔다 (말이 끝나면 done 이 듣기를 다시 맞춘다)
      if (ctx.listening || restartTimer) stopListening();           // 말하는 동안은 듣지 않는다
      const u = new SpeechSynthesisUtterance(text); u.lang = 'ko-KR'; u.rate = 1.0;
      const done = () => { if (u !== currentUtter) return; currentUtter = null; speaking = false; clearTimeout(speakGuard); syncListening(); };
      u.onend = done; u.onerror = done;
      currentUtter = u; speaking = true;
      window.speechSynthesis.cancel(); window.speechSynthesis.speak(u);
      clearTimeout(speakGuard); speakGuard = setTimeout(done, Math.min(20000, 2500 + text.length * 180)); // onend 가 안 오는 브라우저 대비
      updateListenNote();
    } catch (e) { console.error(e); currentUtter = null; speaking = false; syncListening(); }
  }
  function onSpeechResult(text) {
    if (presence && text) { presence.noteContact(); presenceChanged(); }
    text = (text || '').trim();
    fastFails = 0;
    if (hasBridgeASR) { ctx.listening = false; if (text) holdForReply(); }   // 보낸 말의 대답이 올 때까지 듣기를 새로 켜지 않는다
    /* 아이 말을 먼저 보낸다: 화면 그리기 오류가 아이 말을 삼키지 않게 render 는 그 뒤에, try 로 감싸서 */
    if (text) { client.cmd('child_say', { text }); setDevHint(`들림: ${text}`); }
    if (hasBridgeASR) { try { render(); } catch (e) { console.error(e); } }
  }
  function startListening() {
    clearTimeout(restartTimer); restartTimer = null;
    if (hasBridgeASR) { try { bridge.startListening(); ctx.listening = true; clientLog('listen_start', {}); } catch (e) { console.error(e); } render(); return; }
    if (!SR) { srBlocked = true; srBlockReason = 'unsupported'; setDevHint('이 브라우저에는 음성 인식이 없어요. 아래 입력창에 적어 주세요'); updateListenNote(); return; }
    if (srBlocked || speaking) { updateListenNote(); return; }   // TTS 가 끝나면 syncListening 이 다시 부른다
    try {
      if (recog) { const r = recog; recog = null; try { r.onend = null; r.abort(); } catch (e) { /* 무시 */ } }
      recog = new SR(); recog.lang = 'ko-KR'; recog.interimResults = false; recog.maxAlternatives = 1; recog.continuous = false;
      recog.onresult = (e) => { const r = e.results[e.results.length - 1]; onSpeechResult(r && r[0] ? r[0].transcript : ''); };
      recog.onerror = (e) => {
        const err = (e && e.error) || 'unknown';
        if (err === 'not-allowed' || err === 'service-not-allowed' || err === 'audio-capture') { srBlocked = true; srBlockReason = err; setDevHint(`음성 인식을 쓸 수 없어요 (${err}). 아래 입력창에 적어 주세요`); }
        else if (err !== 'no-speech' && err !== 'aborted') setDevHint(`음성 인식 오류: ${err}`);
      };
      recog.onend = () => {
        recog = null; ctx.listening = false;
        /* 시작 직후 바로 끝나는 일이 반복되면(권한·장치 문제) 더 이상 재시작하지 않는다 */
        if (Date.now() - startedAt < 1000) { if (++fastFails >= 5) { srBlocked = true; srBlockReason = 'unstable'; setDevHint('음성 인식이 계속 바로 끝나요. 아래 입력창에 적어 주세요'); } }
        else fastFails = 0;
        render(); scheduleRestart();
      };
      recog.start(); startedAt = Date.now(); ctx.listening = true; render();
    } catch (e) { console.error(e); recog = null; ctx.listening = false; fastFails++; scheduleRestart(); }
  }
  /* 인식이 스스로 끝났는데 서버가 아직 듣기를 원하면 잠시 뒤 다시 시작 */
  function scheduleRestart() {
    if (restartTimer || srBlocked || hasBridgeASR) { updateListenNote(); return; }
    if (!serverWantsListening()) { updateListenNote(); return; }
    restartTimer = setTimeout(() => { restartTimer = null; if (serverWantsListening() && !ctx.listening && !speaking) startListening(); }, 400);
  }
  function stopListening() {
    clearTimeout(restartTimer); restartTimer = null;
    if (bridge && typeof bridge.stopListening === 'function') { try { bridge.stopListening(); } catch (e) { /* 무시 */ } }
    if (recog) { const r = recog; recog = null; try { r.onend = null; r.onresult = null; r.abort(); } catch (e) { /* 무시 */ } }
    ctx.listening = false;
  }
  /* 브리지(Android 래퍼) → 화면 */
  /* ---------- 진단 기록 (SPEC 16.8) ----------
   * 브리지 이벤트·듣기 시작·로봇 명령을 temi cmd client_log {kind, data} 로 서버 기록 파일에 남긴다(상태는 바뀌지 않는다).
   * 초당 LOG_PER_SEC 개까지(넘으면 버리고 다음 기록에 dropped 로 센다). 브리지가 없는 노트북 화면·mock·서버와 끊긴 동안에는 보내지 않는다.
   * 아이가 한 말(asr text)은 싣지 않는다 — 길이만. child_say 는 서버가 따로 남긴다. */
  const LOG_PER_SEC = 5, LOG_STR_MAX = 80;
  const LOGGED_EVENTS = ['listen_state', 'arrived', 'failed', 'tts_done', 'wake', 'app_state', 'ready', 'mark', 'look_state', 'asr', 'drive_state', 'call_state', 'call_event'];
  const LOG_FIELDS = ['on', 'reason', 'moving', 'location', 'by', 'status', 'skipped', 'direction', 'yaw', 'state', 'ready', 'ok', 'pending', 'late', 'deg',
    'turned', 'early_abort', 'ms', 'dir'];   // look_state: 실제로 돈 각도·회전 직후 abort 여부 (SPEC 16.4 진단)
  let wsConnected = false, logWindowAt = 0, logWindowCount = 0, logDropped = 0;
  function clientLog(kind, data) {
    if (!bridge || MOCK || !wsConnected) return;
    const now = Date.now();
    if (now - logWindowAt >= 1000) { logWindowAt = now; logWindowCount = 0; }
    if (logWindowCount >= LOG_PER_SEC) { logDropped++; return; }
    logWindowCount++;
    const d = Object.assign({}, data || {});
    if (logDropped) { d.dropped = logDropped; logDropped = 0; }
    try { client.cmd('client_log', { kind: String(kind), data: d }); } catch (err) { console.error(err); }
  }
  function logFields(src) {
    const d = {};
    LOG_FIELDS.forEach(function (k) {
      const v = src[k];
      if (v == null) return;
      d[k] = typeof v === 'string' ? v.slice(0, LOG_STR_MAX) : v;
    });
    return d;
  }
  function logBridgeEvent(e) {
    if (LOGGED_EVENTS.indexOf(e.type) < 0) return;
    clientLog(e.type, e.type === 'asr' ? { len: String(e.text || '').length } : logFields(e));
  }
  /* 서버가 보낸 로봇 명령: 동작·위치·각도만 (통화 연락처 이름 같은 값은 싣지 않는다) */
  function logRobotCmd(msg) {
    const d = { action: String(msg.action || '').slice(0, LOG_STR_MAX) };
    if (msg.location != null) d.location = String(msg.location).slice(0, LOG_STR_MAX);
    if (msg.deg != null) d.deg = msg.deg;
    if (msg.turn != null) d.turn = msg.turn;
    clientLog('robot', d);
  }

  /* 사람 감지기 상태 (SPEC 16.3): 브리지 person 이벤트의 detection 값 → temi cmd person_sensor {available}. 값이 바뀔 때·재연결 때만 */
  let personSensor = null;          // null(아직 모름) | true | false
  function notePersonSensor(detection) {
    if (typeof detection !== 'boolean' || detection === personSensor) return;
    personSensor = detection;
    client.cmd('person_sensor', { available: detection });
  }
  /* 서버가 아는 값이 이 기기가 알린 값과 다르면 다시 알린다 (10초에 한 번까지) — 서버 재시작·시뮬레이터 토글로 어긋날 수 있다.
   * 어긋난 채 두면 감지가 안 되는 기기에서 안전 단어가 '사람 없음'으로 무시된다 (SPEC 16.3) */
  const PERSON_SENSOR_RESEND_MS = 10000;
  let personSensorResentAt = 0;
  function syncPersonSensor(s) {
    if (personSensor == null || !s || !s.safety || s.safety.person_sensor == null) return;
    if (s.safety.person_sensor === (personSensor ? 'on' : 'off')) return;
    if (Date.now() - personSensorResentAt < PERSON_SENSOR_RESEND_MS) return;
    personSensorResentAt = Date.now();
    client.cmd('person_sensor', { available: personSensor });
  }
  /* Temi 배터리 (SPEC 23.3): 브리지 battery {level, charging} → temi cmd battery {level, charging}. 값이 바뀔 때만 바로 보낸다.
   * Android 는 값이 바뀔 때만 알리므로, 다시 붙을 때·서버가 값을 잃었을 때(재시작 → robot.battery null)·서버 값이 5분 넘게 묵었을 때
   * (서버는 10분 넘은 값을 "모름"으로 본다, 23.4) 마지막 값을 다시 알린다(1분에 한 번까지). robot 에 battery 키가 없는 옛 서버에는 다시 알리지 않는다.
   * 화면을 다시 불러오면 Android 가 같은 값을 다시 보내지 않으므로 시작할 때 bridge.getBattery()(브리지 0.6)로 읽는다.
   * 앱이 가려진 동안(appHidden)은 다시 알리지 않는다: Android 가 onStop 에서 배터리 리스너를 떼므로(TemiController.stop) 그동안은
   * "소식 없음 = 그대로"가 아니다 — 서버에서 10분이 지나 "모름"이 되게 둔다. 돌아오면 지금 값을 읽고 묵은 값이면 다시 알린다(refreshBatteryAfterHidden). */
  const BATTERY_REFRESH_MS = 5 * 60 * 1000, BATTERY_RESEND_MS = 60 * 1000;
  let battery = null;               // 이 기기가 마지막으로 안 값 {level, charging} | null
  let batterySentAt = 0;
  function sendBattery() {
    batterySentAt = Date.now();
    client.cmd('battery', { level: battery.level, charging: battery.charging });
  }
  function noteBattery(level, charging) {
    const TB = window.TemiBattery;
    const p = TB ? TB.payload(level, charging) : null;
    if (!p) return;
    if (battery && battery.level === p.level && battery.charging === p.charging) return;
    battery = p;
    sendBattery();
  }
  function readBridgeBattery() {
    if (!bridge || typeof bridge.getBattery !== 'function') return;
    let b = null;
    try { b = JSON.parse(bridge.getBattery() || 'null'); } catch (err) { b = null; }
    if (b && typeof b === 'object') noteBattery(b.level, b.charging);
  }
  /* 앱이 다시 보임 (onAppVisible 정리): 가려진 동안 바뀐 값은 bridge.getBattery() 로 바로 보내고(Android start() 는 직전에 보낸 값과 같으면
   * 다시 보내지 않는다), 같은 값이면 서버 값이 묵었을 때만(5분) 다시 알린다. getBattery 가 없거나 못 읽으면 마지막 값을 쓴다 —
   * 다시 붙은 리스너가 바뀐 값을 곧 알린다. */
  function refreshBatteryAfterHidden() {
    readBridgeBattery();
    syncBattery(state);
  }
  function syncBattery(s) {
    if (appHidden) return;          // 리스너가 떨어진 동안 마지막 값을 새 값처럼 보내지 않는다 (위 설명)
    const r = s && s.robot;
    if (!battery || !r || !Object.prototype.hasOwnProperty.call(r, 'battery')) return;
    if (Date.now() - batterySentAt < BATTERY_RESEND_MS) return;
    const b = r.battery;
    if (b && typeof b === 'object') {
      const at = typeof b.updated_at === 'string' ? Date.parse(b.updated_at) : NaN;
      const now = typeof s.now_iso === 'string' ? Date.parse(s.now_iso) : NaN;
      if (isNaN(at) || isNaN(now) || now - at < BATTERY_REFRESH_MS) return;
    }
    sendBattery();
  }
  /* "헤이 테미"가 들린 방향 (SPEC 16.4) → 서버 robot.wake. 방향 값이 없거나 숫자가 아니면 보내지 않는다 */
  function onWake(e) {
    const dir = Number(e.direction);
    if (e.direction == null || e.direction === '' || !isFinite(dir)) return;
    client.cmd('wake_heard', { direction: Math.round(dir) });
  }
  /* 이동 시간 초과 때 우리가 부른 stopMovement 의 결과(failed stopped)는 이미 timeout 으로 보고했으므로 서버에 또 보내지 않는다 (SPEC 16.6) */
  const STOPPED_ECHO_MS = 5000;
  let stoppedEcho = null;           // { loc(null 이면 어느 위치든), until }
  function swallowStoppedEcho(loc) {
    const s = stoppedEcho;
    if (!s || Date.now() > s.until || (loc && s.loc && loc !== s.loc)) return false;
    stoppedEcho = null;
    return true;
  }

  window.onTemiEvent = function (e) {
    if (!e) return;
    logBridgeEvent(e);
    if (e.type === 'arrived' || e.type === 'failed') {
      /* 가려진 뒤에 실행된 이동을 Android 가 돌려줌(reason background) → 서버에 실패로 보내지 않고 보관했다가 복귀하면 다시 보낸다 */
      if (e.type === 'failed' && e.reason === 'background' && redeferBridgeMove(e.location || null, null)) return;
      if (e.type === 'failed' && e.reason === 'stopped' && swallowStoppedEcho(e.location || null)) return;
      const loc = e.location || (robotPending && robotPending.location) || (state && state.robot && state.robot.moving_to) || '';
      /* 지금 기다리는 이동과 다른 위치의 소식(예전 이동의 늦은 결과)은 지금 이동의 '이동 중' 표시·시간 초과를 지우지 않는다.
       * 서버에는 그대로 알린다(서버가 이미 지난 곳의 소식으로 거른다) */
      if (!(e.location && robotPending && robotPending.location !== e.location)) clearRobotPending();
      if (e.type === 'arrived') client.cmd('robot_arrived', { location: loc });
      else client.cmd('robot_failed', { location: loc, reason: e.reason || 'unknown' });
    }
    else if (e.type === 'asr') onSpeechResult(e.text);
    /* 따라가기(beWithMe) 상태 — 로그용 (SPEC 12.5) */
    else if (e.type === 'follow_state') {
      if (e.status === 'failed' && e.reason === 'background' && redeferBridgeMove(null, 'follow')) return;   // 가려진 뒤라 따라가기를 못 시작함 → 복귀 뒤 다시
      if (window.console) console.log('follow_state', e.status);
    }
    /* 감지 모드를 못 켰다는 알림(present:false, detection:false)도 'person' 으로 온다 → 실제로 사람이 보일 때만 귀가 맞이.
     * detection 값(감지기가 켜져 있는지)은 서버에 알린다: 꺼져 있으면 안전 단어의 사람 감지 조건을 적용하지 않는다 (SPEC 16.3) */
    else if (e.type === 'person') {
      notePersonSensor(e.detection);
      if (presence) { presence.notePerson(e.present === true); presenceChanged(); }
      if (e.present === true) client.cmd('child_detected', {});
    }
    /* Temi 배터리 (SPEC 23.3, 브리지 0.6) */
    else if (e.type === 'battery') noteBattery(e.level, e.charging);
    /* 출발했다는 소식이면 이 이동의 시간 제한을 늘린다(충전대에 붙는 데 1분이 넘는다). 도착·실패는 위의 arrived/failed 가 처리한다 */
    else if (e.type === 'goto_status') {
      if (e.status === 'start' || e.status === 'calculating' || e.status === 'going') extendRobotTimeout(e.location || '');
    }
    /* Temi TTS 가 끝나야 듣기를 시작한다 (실기기: 듣는 동안 TTS 가 밀려 질문이 듣기가 끝난 뒤에야 나왔음) */
    else if (e.type === 'tts_done') {
      /* 앱이 가려지면(onStop) Android 는 남은 TTS 요청 전부에 대해 tts_done 을 한 번만 보낸다(reason stopped) → 남은 수를 한꺼번에 비운다 */
      if (e.reason === 'stopped' && bridgeTtsPending > 1) bridgeTtsPending = 1;
      bridgeTtsDone();
    }
    /* Temi 가 몇 초 듣고 스스로 끝냄(reason ended) → 서버가 아직 듣기를 원하면 다시 듣는다.
     * 이동 중이라 거절(reason moving) → 화면이 이동 중이 아니라고 알면 2초 뒤 한 번 다시 (SPEC 16.6). 그 밖의 꺼짐은 안내 문구 조건만 다시 본다 */
    else if (e.type === 'listen_state' && hasBridgeASR) {
      if (e.on === false) {
        ctx.listening = false;
        if (e.reason === 'ended') bridgeListenEnded();
        else if (e.reason === 'moving') bridgeListenRejectedMoving();
        else updateListenNote();
      } else if (e.on === true) { movingRetryUsed = false; staleMoveSuspected = false; }   // 듣기가 받아들여졌다 → 다음 거절 때 다시 한 번 시도할 수 있다
    }
    /* 로봇 준비 → 연락처 알리기 (SPEC 15.2), 준비 전에 거절된 듣기를 다시 맞춘다 */
    else if (e.type === 'ready') { if (e.ready) { sendContacts(true); syncListening(); } }
    /* "헤이 테미"가 들린 방향 (SPEC 16.4) */
    else if (e.type === 'wake') onWake(e);
    /* lookAt 진행 (turning → watching | skipped): 회전이 끝났으면 듣기 보류를 푼다 */
    else if (e.type === 'look_state') { if (e.status !== 'turning') endLookTurnHold(); }
    /* 부모 방향 조작의 시작·끝 (SPEC 26.1) */
    else if (e.type === 'drive_state') onDriveState(e);
    /* 실제 영상통화 (SPEC 15.3·15.4) */
    else if (e.type === 'call_state') onCallState(e);
    else if (e.type === 'call_event') onCallEvent(e);
    /* 앱 보임/가려짐 (MainActivity onStart/onStop, SPEC 15.6) */
    else if (e.type === 'app_state') { if (e.state === 'hidden') onAppHidden(); else if (e.state === 'visible') onAppVisible('app_state'); }
  };

  /* ---------- 앱 가려짐·복귀 (SPEC 15.6) ---------- */
  function onAppHidden() {
    appHidden = true;
    if (lateCall) lateCall.hidden = true;
    endDrive(false);                           // Android 가 onStop 에서 이미 멈췄다 (SPEC 26.1)
    clearRelistenTimers();
    /* 복귀 정리를 기다리던 중에 다시 가려짐 → 그 정리는 다음 복귀 때 한다 (visibleWasHidden 은 그대로 남는다) */
    clearTimeout(visibleTimer); visibleTimer = null;
    if (hasBridgeASR) ctx.listening = false;   // Android 가 onStop 에서 듣기를 끈다(listen_state stopped)
    updateListenNote();
  }
  var visibleTimer = null, visibleWasHidden = false;
  function onAppVisible(why) {
    /* app_state 와 visibilitychange 가 연달아 온다(어느 쪽이 먼저든). 가려졌었는지는 호출마다 덮어쓰지 않고 모은다 —
     * 두 번째 호출이 false 로 덮어쓰면 아래 복귀 정리(말하는 중 표시 지우기 등)를 건너뛰어 듣기가 speakGuard 까지 막힌다 */
    visibleWasHidden = visibleWasHidden || appHidden;
    appHidden = false;
    clearTimeout(visibleTimer);
    /* 연달아 와도 정리는 한 번만 */
    visibleTimer = setTimeout(function () {
      visibleTimer = null;
      if (appHidden) return;
      var wasHidden = visibleWasHidden;
      visibleWasHidden = false;
      if (hasBridgeASR) {
        if (wasHidden) ctx.listening = false;   // 가려진 동안 Android 가 듣기를 껐다
        bridgeResetListen();
      }
      if (wasHidden && bridge) {
        /* 가려질 때 Android 가 말하던 것을 모두 취소했다 → 말하는 중 표시가 남아 듣기를 막지 않게 */
        bridgeTtsPending = 0; clearTimeout(speakGuard); speaking = false;
      }
      /* 가려진 동안 배터리는 다시 알리지 않았다 → 지금 값으로 (SPEC 23.3·23.4) */
      if (wasHidden) refreshBatteryAfterHidden();
      sendContacts(false);
      try { render(); } catch (err) { console.error(err); }
      /* 가려진 동안 보관한 이동 명령 (위치 리스너가 다시 붙은 뒤에 보낸다) */
      replayDeferredMove();
      /* 가려진 동안 못 한 말: 8초 안에 돌아왔고 실제 통화 화면이 아니면 다시 말한다 (듣기는 말이 끝난 뒤 syncListening 이 켠다) */
      var m = missedSay; missedSay = null;
      if (m && Date.now() - m.at < 8000 && !nativeLive()) speak(m.text);
      syncListening();
      if (why && DEV) setDevHint('앱 복귀 (' + why + ')');
    }, 300);
  }
  document.addEventListener('visibilitychange', function () { if (!document.hidden) onAppVisible('visibility'); });

  /* ---------- 실제 영상통화 (SPEC 15) ---------- */
  var callSessions = {};          // session → { attempt, done } (우리가 건 통화. 늦게 온 소식의 attempt 를 맞게 보내려고)
  var incomingSession = null;     // 걸려 온 통화 세션
  var lastDialAttempt = null;
  function currentAttempt() {
    var c = state && state.call;
    return c && c.attempt != null ? c.attempt : lastDialAttempt;
  }
  function nativeLive() {
    var n = state && state.call && state.call.native;
    return !!(n && (n.state === 'dialing' || n.state === 'connected'));
  }
  /* 부모가 시킨 통화·현관 경계 통화(msg.say_first): Temi 말이 끝난 뒤에 건다 — 통화 화면이 앱을 덮으면 하던 말이 끊긴다.
   * 기다리는 사이 서버가 그 통화를 끝냈거나(취소·긴급) 서버와 끊겼으면 걸지 않는다 */
  var pendingCall = null;         // { msg, timer }
  var CALL_SAY_WAIT_MS = 6000;
  function clearPendingCall() { if (pendingCall) { clearTimeout(pendingCall.timer); pendingCall = null; } }
  function callAfterSpeech(msg) {
    clearPendingCall();
    if (!speaking) { startNativeCall(msg); return; }
    pendingCall = { msg: msg, timer: setTimeout(firePendingCall, CALL_SAY_WAIT_MS) };
  }
  function safetyScreenUp() {
    var ov = state && state.overlay, sf = (state && state.safety) || {};
    return ov === 'danger_door' || ov === 'safety_hold' || ov === 'emergency' || !!sf.safety_mode || !!(sf.emergency && sf.emergency.active);
  }
  function firePendingCall() {
    var p = pendingCall;
    if (!p) return;
    clearPendingCall();
    var c = state && state.call;
    if (!wsConnected || !c || c.status !== 'ringing' || c.attempt !== p.msg.attempt) { clientLog('call_dropped', { reason: 'ended_before_dial' }); return; }
    /* 말하는 사이 안전 화면(주방·때림)이 떴다 → 통화 화면이 그 안내와 주방으로 가는 이동을 덮지 않게 걸지 않고 알린다 (SPEC 15.1·26.5) */
    /* 안전 단어 긴급의 영상통화(msg.emergency)는 긴급 화면 위로 건다 — 그 통화가 긴급 연결이다 (2026-12-22) */
    if (safetyScreenUp() && !p.msg.emergency) { client.cmd('call_native', { state: 'failed', reason: 'safety', attempt: p.msg.attempt }); return; }
    startNativeCall(p.msg);
  }
  /* 앱이 세션을 못 받고 돌아옴(no_session, 브리지 0.7): 실제로는 걸렸을 수 있다(2026-11-17·11-24 실기기: "error" 뒤 앱이 55초쯤 가려짐).
   * LATE_SESSION_MS 안에 outgoing 시작 이벤트가 오면 그 세션으로 "거는 중", 아니면 못 걸었다고 알린다. 앱이 가려졌으면 확인 못 함(unconfirmed) */
  var lateCall = null;            // { attempt, who, hidden, timer }
  var LATE_SESSION_MS = 8000;
  function waitLateSession(attempt, who) {
    if (lateCall) clearTimeout(lateCall.timer);
    lateCall = { attempt: attempt, who: who, hidden: appHidden, timer: setTimeout(function () {
      var l = lateCall;
      lateCall = null;
      client.cmd('call_native', { state: 'failed', reason: l.hidden ? 'unconfirmed' : 'no_session', attempt: l.attempt });
    }, LATE_SESSION_MS) };
  }
  function adoptLateSession(sess) {
    var l = lateCall;
    if (!l || !sess) return false;
    clearTimeout(l.timer); lateCall = null;
    callSessions[sess] = { attempt: l.attempt, done: false };
    client.cmd('call_native', { state: 'dialing', session: sess, attempt: l.attempt });
    return true;
  }
  function startNativeCall(msg) {
    var contact = msg.contact;
    if (!bridge && msg.say_first) return;      // 실제 통화만 하는 통화 — 로봇이 아닌 노트북 화면은 할 일이 없다
    if (!bridge) { toast('🤖 (시뮬) ' + (msg.who || '엄마') + '에게 영상통화 — 연습 통화'); return; }   // 노트북 /temi/: 모의 흐름
    if (contact == null || contact === '' || typeof bridge.startCall !== 'function') {
      /* 연락처 설정 없음(연습 통화) 또는 옛 브리지 → 걸지 않는다. 서버는 모의 흐름(부모 웹앱 받기·30초 부재)으로 진행 */
      if (window.console) console.log('call: 실제 통화 안 함', contact == null ? '(contact 없음)' : '(브리지에 startCall 없음)');
      return;
    }
    if (ctx.listening || restartTimer) stopListening();   // 통화 화면과 Temi 듣기가 겹치지 않게
    if (lateCall) { clearTimeout(lateCall.timer); lateCall = null; }   // 앞 통화의 늦은 세션은 더 기다리지 않는다 — 이번 통화의 시작 소식을 앞 번호로 알리지 않게
    var attempt = msg.attempt;
    lastDialAttempt = attempt;
    var res = null;
    try { res = JSON.parse(bridge.startCall(String(contact), String(msg.who || ''))); } catch (err) { console.error(err); res = null; }
    if (!res || typeof res !== 'object') res = { ok: false, reason: 'error' };
    if (res.ok && res.session) {
      callSessions[res.session] = { attempt: attempt, done: false };
      client.cmd('call_native', { state: 'dialing', session: res.session, attempt: attempt });
      toast('📞 temi 앱으로 ' + (msg.who || '') + '에게 거는 중');
    } else if (res.reason === 'no_session') {
      waitLateSession(attempt, msg.who);
    } else if (msg.say_first) {
      client.cmd('call_native', { state: 'failed', reason: res.reason || 'error', attempt: attempt });
      toast('📞 전화를 걸지 못했어요 (' + (res.reason || 'error') + ')', 3200);
    } else {
      client.cmd('call_native', { state: 'failed', reason: res.reason || 'error', attempt: attempt });
      toast('📞 실제 통화를 못 걸었어요 (' + (res.reason || 'error') + ') · 연습 통화로 해요', 3200);
    }
  }
  function onCallState(e) {
    var st = String(e.state || '').toUpperCase();
    if (st !== 'STARTED' && st !== 'DECLINED' && st !== 'ENDED') return;
    var sess = e.session || '';
    var info = callSessions[sess];
    var attempt = info ? info.attempt : currentAttempt();
    if (info && st !== 'STARTED') info.done = true;
    client.cmd('call_native', { state: st, session: sess, attempt: attempt });
    if (DEV) setDevHint('call_state ' + st + ' ' + sess);
  }
  function onCallEvent(e) {
    var sess = e.session || '';
    if (window.console) console.log('call_event', e.dir, e.state, sess);
    if (e.dir === 'outgoing' && e.state === 'started') { adoptLateSession(sess); return; }   // 세션 없이 돌아왔던 통화가 실제로 걸렸다 (SPEC 26.2)
    if (e.dir !== 'incoming') return;            // 우리가 건 통화의 이벤트는 로그만 (상태는 call_state 로 온다)
    if (e.state === 'started') { incomingSession = sess; client.cmd('call_native', { state: 'incoming', session: sess }); }
    else if (e.state === 'ended') { if (incomingSession === sess) incomingSession = null; client.cmd('call_native', { state: 'ENDED', session: sess }); }
  }
  /* 서버가 통화를 끝냈는데(안전 화면·긴급·끊기) 실제 통화가 아직 끝났다는 소식이 없으면 한 번 알린다 (SPEC 15.1) */
  var nativeWarned = '';
  function checkNativeLeftover(prev, s) {
    var pc = prev && prev.call, c = s && s.call;
    var pn = pc && pc.native;
    if (!pn || !pn.session || (pn.state !== 'dialing' && pn.state !== 'connected')) return;
    var active = c && (c.status === 'ringing' || c.status === 'connected');
    if (active && c.native && c.native.session === pn.session) return;
    var info = callSessions[pn.session];
    var stillOpen = pn.incoming ? incomingSession === pn.session : !!(info && !info.done);
    if (!stillOpen || nativeWarned === pn.session) return;
    nativeWarned = pn.session;
    toast('📞 실제 통화가 이어지고 있으면 Temi 통화 화면에서 끊어 줘', 4500);
  }

  /* 연락처 알리기 (SPEC 15.2): 이름·역할·관리자 여부만 (userId 는 브리지가 넘기지 않는다) */
  var lastContactsKey = null, lastContactsAt = 0, lastContactsCount = 0, contactsRetry = 0, contactsRetryTimer = null;
  function sendContacts(force) {
    if (!bridge || typeof bridge.getContacts !== 'function') return;
    var ready = true;
    try { ready = typeof bridge.isReady !== 'function' || !!bridge.isReady(); } catch (err) { ready = false; }
    if (!ready) {
      /* 로봇 준비 전: ready 이벤트를 놓쳤을 수 있으니 3초마다 10번까지 다시 본다 */
      if (!contactsRetryTimer && contactsRetry < 10) contactsRetryTimer = setTimeout(function () { contactsRetryTimer = null; contactsRetry++; sendContacts(force); }, 3000);
      return;
    }
    var list = null;
    try { list = JSON.parse(bridge.getContacts() || '[]'); } catch (err) { console.error(err); list = null; }
    if (!Array.isArray(list)) return;
    var contacts = list.filter(function (x) { return x && x.name; }).map(function (x) {
      return { name: String(x.name), role: x.role == null ? null : x.role, admin: !!x.admin };
    });
    var key = JSON.stringify(contacts);
    if (!force && key === lastContactsKey && Date.now() - lastContactsAt < 60000) return;
    lastContactsKey = key; lastContactsAt = Date.now(); lastContactsCount = contacts.length;
    client.cmd('call_contacts', { contacts: contacts });
  }

  /* ---------- 로봇 명령 (goto/backoff/goto_mark/stop/tilt/camera/mark_here/follow/look/turn) ----------
   * 브리지가 있어도 도착/실패 이벤트가 안 오면 ROBOT_TIMEOUT_MS 뒤 robot_failed(timeout) 로 보고해 서버 moving_to 가 남지 않게 한다. */
  const ROBOT_TIMEOUT_MS = 60000;
  let robotPending = null;                       // { location, timer } 진행 중인 이동 1건
  function clearRobotPending() { bridgeMoving = false; lastBridgeMove = null; if (robotPending) { clearTimeout(robotPending.timer); robotPending = null; } }
  /* 도착·실패 소식이 ROBOT_TIMEOUT_MS 안에 없으면 robot_failed(timeout). 시간 초과 뒤에도 '이동 중'(bridgeMoving)으로 남아 듣기를 막지 않게 함께 지운다 */
  /* Temi 가 출발했다(goto_status start·calculating·going)고 알려 오면 그 이동의 시간 제한을 이만큼으로 늘린다 — 한 번만.
   * 2026-12-08 실기기: 홈베이스는 가서 충전대에 붙기까지 1분이 넘어 60초 제한에 걸려 멈춰 버렸다 (SPEC 23) */
  const ROBOT_TIMEOUT_GOING_MS = 180000;
  function extendRobotTimeout(loc) {
    if (!robotPending || robotPending.location !== loc || robotPending.extended) return;
    clearTimeout(robotPending.timer);
    armRobotTimeout(loc, ROBOT_TIMEOUT_GOING_MS);
    robotPending.extended = true;
  }
  function armRobotTimeout(loc, ms) {
    robotPending = { location: loc, timer: setTimeout(function () {
      const sentToBridge = bridgeMoving;   // 가려져 보관만 한 이동은 브리지에 보낸 적이 없다
      robotPending = null; bridgeMoving = false; lastBridgeMove = null;
      if (deferredMove && deferredMove.loc === loc) deferredMove = null;   // 가려진 채 시간이 다 됐다 → 복귀해도 다시 보내지 않는다
      toast(`🤖 ${UI.locLabel(loc)} 이동 시간 초과`);
      clientLog('move_timeout', { location: loc, sent: sentToBridge });
      client.cmd('robot_failed', { location: loc, reason: 'timeout' });
      /* Android 쪽 '이동 중' 표시(movingToKey)가 남으면 그 뒤 듣기가 계속 moving 으로 거절된다 → 멈춤을 보내 지운다 (SPEC 16.6).
       * 그 결과로 오는 failed stopped 는 방금 timeout 으로 보고했으므로 서버에 또 보내지 않는다 (swallowStoppedEcho) */
      if (sentToBridge && bridge && typeof bridge.stopMovement === 'function') {
        stoppedEcho = { loc: loc, until: Date.now() + STOPPED_ECHO_MS };
        try { bridge.stopMovement(); } catch (e) { console.error(e); stoppedEcho = null; }
      }
      syncListening();
    }, ms || ROBOT_TIMEOUT_MS) };
  }
  /* 물러나기(backoff): Android 는 0.7초쯤 후진한 뒤 스스로 멈추고 결과를 알리지 않는다 → 60초 시간 초과를 기다리지 않고
   * 잠깐 뒤 '이동 중' 표시만 지운다(서버는 물러나기의 도착을 기다리지 않으므로 보고하지 않는다). 예전에는 60초 동안 듣기가 막혔다 (SPEC 16.6) */
  const BACKOFF_SETTLE_MS = 1500;
  function armBackoffSettle(loc) {
    robotPending = { location: loc, timer: setTimeout(function () {
      robotPending = null; bridgeMoving = false; lastBridgeMove = null;
      syncListening();
    }, BACKOFF_SETTLE_MS) };
  }

  /* 앱이 가려진 동안(통화 화면이 덮음, SPEC 15.6) 받은 이동 명령은 브리지에 보내지 않고 마지막 하나만 보관했다가 다시 보이면 보낸다.
   * 가려진 동안 Android 는 위치 리스너를 떼어 두어 도착·실패를 못 받는다 → 그대로 움직이면 이동이 끝난 줄 몰라 복귀 뒤에도 듣기가 막힌다.
   * Android 도 가려진 동안의 이동은 실행하지 않고 failed / follow_state failed {reason:'background'} 로 돌려준다 → 그것도 여기에 다시 보관한다.
   * 서버에는 실패로 알리지 않는다(서버는 계속 '가는 중'). 끝내 안 돌아오면 60초 시간 초과로 보고한다. 멈춤(stop)·새 이동 명령이 오면 버린다. */
  const MOVE_ACTIONS = ['goto', 'backoff', 'goto_mark', 'follow', 'look', 'turn'];
  const GOTO_LIKE = ['goto', 'backoff', 'goto_mark'];      // 브리지 결과(또는 시간 초과)를 기다리는 이동
  const MOVE_REPLAY_MS = 8000;   // 이보다 오래 가려졌으면 물러나기·쳐다보기·돌기는 다시 하지 않는다 (서버가 아직 그곳으로 가는 중인 goto 는 다시 보낸다)
  /* deferredMove { msg, loc, at }: 보관한 이동. lastBridgeMove { msg, loc, at }: 브리지에 마지막으로 보낸 이동 (Android 가 background 로 돌려주면 다시 보관). 선언은 위 bridgeMoving 옆 */
  function deferMove(msg, loc, at, retried) {
    clearRobotPending();         // 로봇은 아직 움직이지 않는다 (bridgeMoving=false)
    deferredMove = { msg: msg, loc: loc, at: at || Date.now(), retried: retried || 0 };
    if (GOTO_LIKE.indexOf(msg.action) >= 0) armRobotTimeout(loc);
    if (window.console) console.log('앱이 가려져 있어 이동 보류:', msg.action, loc);
  }
  function redeferBridgeMove(loc, action) {
    const m = lastBridgeMove;
    if (!m || (loc != null && m.loc !== loc) || (action && m.msg.action !== action)) return false;
    deferMove(m.msg, m.loc, m.at, m.retried);
    /* 복귀 알림(app_state visible)이 이 실패보다 먼저 왔다 → 다음 복귀 알림을 기다리지 않고 잠시 뒤 한 번만 다시 보낸다 (되풀이 막기: retried) */
    if (!appHidden && !m.retried) {
      deferredMove.retried = 1;
      setTimeout(function () { if (!appHidden && !visibleTimer) replayDeferredMove(); }, 500);
    }
    return true;
  }
  function replayDeferredMove() {
    const d = deferredMove;
    deferredMove = null;
    if (!d) return;
    const rb = (state && state.robot) || null;
    const fresh = Date.now() - d.at < MOVE_REPLAY_MS;
    const pendingOk = !!(robotPending && robotPending.location === d.loc);
    let ok;
    if (GOTO_LIKE.indexOf(d.msg.action) >= 0) {
      /* 서버가 지금 다른 곳으로 가는 중이면 버린다. 서버가 그곳으로 가는 중이면 다시 보내고, 서버가 기다리지 않는 이동(물러나기 등)은 잠깐 사이일 때만 */
      const mv = rb ? rb.moving_to : null;
      ok = pendingOk && (mv ? mv === d.loc : fresh);
    } else if (d.msg.action === 'follow') ok = fresh || !!(rb && rb.task && rb.task.kind === 'follow');
    else ok = fresh;
    if (!ok) {
      if (pendingOk) clearRobotPending();
      if (window.console) console.log('보류한 이동 버림:', d.msg.action, d.loc);
      return;
    }
    onRobot(d.msg);
    /* 처음 받은 시각·다시 보낸 횟수를 이어 간다 (Android 가 또 background 로 돌려줄 때 되풀이하지 않게) */
    if (lastBridgeMove && lastBridgeMove.msg === d.msg) { lastBridgeMove.at = d.at; lastBridgeMove.retried = d.retried; }
  }

  /* ---------- 부모 방향 조작 (SPEC 26.1) ----------
   * 누르는 동안 약 200 ms 마다 drive 가 온다. 하나하나는 기록하지 않는다(logRobotCmd 를 거치지 않음 — 시작·끝만 앱의 drive_state 로 남는다).
   * 가던 이동은 조종이 이어받는다: 앱이 앞 이동을 멈추며 보내는 failed stopped 는 서버가 이미 지운 이동이라 보내지 않는다.
   * 조종 중에 goto·멈춤 등 다른 동작이 오면 그쪽이 이긴다 — 앱도 같은 규칙이다(beginMovement). */
  const DRIVE_LOCAL_EXPIRE_MS = 800;
  /* 묵은 명령 거르기 (SPEC 26.5): drive 에는 서버가 보낸 시각 at(서버 시계 ms)이 실려 온다. 서버 시계는 drive_sync {id, t} 를 보내고 돌아온
   * {t, at} 으로 맞춘다(붙을 때, 조종 중 1초마다). 시계를 못 맞췄으면 나이를 모르므로 움직이지 않는다. 멈춤은 언제나 받는다 */
  const DRIVE_MAX_AGE_MS = 500;   // server/app/drive.py MAX_AGE_MS 와 같은 값
  const DRIVE_SYNC_EVERY_MS = 1000;
  const DRIVE_SYNC_GOOD_MS = 300; // 왕복이 이보다 짧으면 새 값으로 바꾼다. 길면 더 나은 값이 없을 때만
  const DRIVE_LATE_REPORT = 5;    // 묵은 명령이 이만큼 이어지면(약 1초) 서버에 알린다 → 부모 앱이 까닭을 보인다
  const driveSyncId = 't' + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
  let driveClock = null, driveSyncAt = 0, driveLate = 0;      // driveClock { rtt, off }: 서버 시계 = Date.now() + off
  function askDriveSync() {
    if (!bridge || MOCK) return;
    driveSyncAt = Date.now();
    client.cmd('drive_sync', { id: driveSyncId, t: driveSyncAt });
  }
  function onDriveSync(msg) {
    const rtt = Date.now() - Number(msg.t);
    if (msg.id !== driveSyncId || !(rtt >= 0)) return;
    if (!driveClock || rtt <= DRIVE_SYNC_GOOD_MS || rtt <= driveClock.rtt) driveClock = { rtt: rtt, off: Number(msg.at) - Number(msg.t) - rtt / 2 };
  }
  function driveIsLate(msg) {
    if (!driveClock || Date.now() - driveSyncAt >= DRIVE_SYNC_EVERY_MS) askDriveSync();
    return !driveClock || typeof msg.at !== 'number' || Math.abs(Date.now() + driveClock.off - msg.at) > DRIVE_MAX_AGE_MS;
  }
  const DRIVE_SETTLE_MS = 400;    // 조종이 끝난 뒤 듣기를 다시 맞추기까지 — 바로 뒤에 오는 goto 직전에 wakeup 이 나가면 그 이동이 취소된다
  let driveSeq = 0, driveTimer = null, driveReportedAt = 0;
  function beginDrive() {
    deferredMove = null; clearLookTurnHold();
    if (robotPending) { stoppedEcho = { loc: robotPending.location, until: Date.now() + STOPPED_ECHO_MS }; clearRobotPending(); }
    if (ctx.listening || restartTimer) stopListening();
    driveOn = true;
    updateListenNote();
  }
  /* tellBridge: 앱에 멈추라고 할지 (앱이 스스로 멈췄거나 다른 동작이 이어받으면 false) */
  function endDrive(tellBridge) {
    clearTimeout(driveTimer); driveTimer = null;
    if (tellBridge && bridge && typeof bridge.driveStop === 'function') { try { bridge.driveStop(); } catch (e) { console.error(e); } }
    if (!driveOn) return;
    driveOn = false;
    setTimeout(syncListening, DRIVE_SETTLE_MS);
  }
  function reportDrive(reason) {
    endDrive(true);
    if (Date.now() - driveReportedAt < 1000) return;      // 막힌 채 계속 와도 서버에는 1초에 한 번까지
    driveReportedAt = Date.now();
    client.cmd('drive_report', { on: false, reason: reason });
  }
  function onDrive(msg) {
    const seq = Number(msg.seq) || 0;
    if (seq <= driveSeq) return;                          // 멈춤 뒤에 늦게 온 명령
    driveSeq = seq;
    if (msg.action === 'drive_stop') { endDrive(true); return; }
    if (!bridge) { if (!driveOn) toast('🤖 (시뮬) 부모 앱 방향 조작'); driveOn = true; }
    else if (typeof bridge.drive !== 'function') { reportDrive('unsupported'); return; }
    else if (appHidden) { reportDrive('background'); return; }
    else if (driveIsLate(msg)) {                          // 가던 중이면 아래 시간 제한·앱의 500 ms 안전장치가 멈춘다
      driveLate += 1;
      if (driveLate === DRIVE_LATE_REPORT) reportDrive('late');
      return;
    } else {
      driveLate = 0;
      if (!driveOn) beginDrive();
      try { bridge.drive(String(msg.dir || '')); } catch (e) { console.error(e); reportDrive('error'); return; }
    }
    clearTimeout(driveTimer);
    driveTimer = setTimeout(function () { endDrive(true); }, DRIVE_LOCAL_EXPIRE_MS);
  }
  /* 앱이 스스로 끝낸 조종. 손을 뗌(released)·다른 이동(move)은 이 화면이 시킨 것이라 이미 안다(늦게 온 소식이 새 누르기를 끝내지 않게 건너뛴다).
   * 명령이 잠깐 끊긴 것(watchdog)은 서버도 안다 — 새 명령이 오면 이어서 움직인다. 그 밖(가려짐·준비 안 됨·오류)은 서버에 알린다 */
  function onDriveState(e) {
    if (e.on !== false || e.reason === 'released' || e.reason === 'move') return;
    if (e.reason === 'watchdog') endDrive(false);
    else reportDrive(String(e.reason || 'error'));
  }
  /* 앱 버전과 할 수 있는 일 → 서버 robot.bridge. 부모 앱이 "앱을 업데이트해야 해요"를 미리 보일 수 있게 */
  function sendBridgeInfo() {
    if (!bridge || MOCK) return;
    let version = '';
    try { version = typeof bridge.version === 'function' ? String(bridge.version() || '') : ''; } catch (e) { version = ''; }
    client.cmd('bridge_info', { version: version, drive: typeof bridge.drive === 'function' && typeof bridge.driveStop === 'function',
      call: typeof bridge.startCall === 'function' });
  }

  function onRobot(msg) {
    if (msg.action === 'drive_sync') { onDriveSync(msg); return; }
    if (msg.action === 'drive' || msg.action === 'drive_stop') { onDrive(msg); return; }
    if (MOVE_ACTIONS.indexOf(msg.action) >= 0 || msg.action === 'stop') endDrive(false);      // 새 이동·멈춤이 조종을 이어받는다
    const cur = (state && state.robot && state.robot.location) || 'home_base';
    /* goto_mark(SPEC 12.3): mark_here 로 기억한 자리로 돌아간다. 결과는 location 'here' 로 보고한다 */
    const loc = msg.action === 'goto_mark' ? 'here' : (msg.location || cur);
    logRobotCmd(msg);
    if (MOVE_ACTIONS.indexOf(msg.action) >= 0 || msg.action === 'stop') { deferredMove = null; clearLookTurnHold(); }   // 새 이동·멈춤이 보관한 이동·돌아보기 보류를 대신한다
    if (msg.action === 'goto' || msg.action === 'backoff' || msg.action === 'goto_mark') {
      clearRobotPending();
      const label = msg.action === 'backoff' ? '한 걸음 물러남' : `${UI.locLabel(loc)}(으)로 이동`;
      if (bridge && typeof bridge.goTo === 'function') {
        if (msg.action === 'backoff' && typeof bridge.backoff !== 'function') {
          /* 물러나기를 지원하지 않는 브리지: 제자리 goTo 대신 실패로 솔직하게 보고한다 */
          toast('🤖 이 브리지는 물러나기를 지원하지 않아요');
          client.cmd('robot_failed', { location: loc, reason: 'backoff_unsupported' });
          return;
        }
        if (msg.action === 'goto_mark' && typeof bridge.goToMark !== 'function') {
          /* 옛 브리지: 돌아오는 척하지 않고 실패로 보고한다 (서버가 "아직 그건 못 해. 여기 있을게.") */
          toast('🤖 이 브리지는 아까 그 자리로 돌아가기를 지원하지 않아요');
          client.cmd('robot_failed', { location: loc, reason: 'unsupported' });
          return;
        }
        if (appHidden) { deferMove(msg, loc); return; }   // 가려진 동안은 보관 → 복귀하면 보낸다
        bridgeMoving = true;   // 이동이 끝날 때까지 듣기를 켜지 않는다 (syncListening)
        /* 같은 위치로 가는 새 이동의 failed stopped 는 앞선 멈춤의 메아리와 구별할 수 없다 → 메아리 기억을 지워 그대로 서버에 보낸다.
         * 다른 위치로 가는 새 이동이면 남겨 둔다: 앞 위치의 메아리가 이 명령보다 늦게 와도 삼킨다(위치가 달라 새 이동의 소식은 삼키지 않는다) */
        if (stoppedEcho && (!stoppedEcho.loc || stoppedEcho.loc === loc)) stoppedEcho = null;
        lastBridgeMove = { msg: msg, loc: loc, at: Date.now() };
        try { if (msg.action === 'backoff') bridge.backoff(); else if (msg.action === 'goto_mark') bridge.goToMark(); else bridge.goTo(loc); }
        catch (e) { console.error(e); bridgeMoving = false; lastBridgeMove = null; toast('🤖 이동 명령 실패'); client.cmd('robot_failed', { location: loc, reason: 'bridge_error' }); return; }
        toast(`🤖 ${label}`);
        if (msg.action === 'backoff') armBackoffSettle(loc); else armRobotTimeout(loc);
      } else {
        toast(`🤖 (시뮬) ${label}`);
        robotPending = { location: loc, timer: setTimeout(() => { robotPending = null; client.cmd('robot_arrived', { location: loc }); }, 1500) };
      }
    } else if (msg.action === 'stop') {
      /* 안전 단어·때림 3단계의 정지. Android TemiBridge 의 메서드 이름은 stopMovement (stop 은 옛 브리지용 대체).
       * 진행 중 이동은 브리지가 failed(stopped) 로 보고한다. 시뮬 도착 예약·시간 초과 타이머는 여기서 지운다. */
      clearRobotPending();
      const stopFn = bridge ? (typeof bridge.stopMovement === 'function' ? 'stopMovement' : (typeof bridge.stop === 'function' ? 'stop' : null)) : null;
      if (stopFn) { try { bridge[stopFn](); } catch (e) { console.error(e); } toast('🤖 멈춤'); }
      else toast(bridge ? '🤖 이 브리지는 멈추기를 지원하지 않아요' : '🤖 (시뮬) 멈춤');
    }
    else if (msg.action === 'tilt') {
      const tiltFn = bridge ? (typeof bridge.tiltAngle === 'function' ? 'tiltAngle' : (typeof bridge.tilt === 'function' ? 'tilt' : null)) : null;
      if (tiltFn) try { bridge[tiltFn](msg.deg || 0); } catch (e) { /* 무시 */ }
    }
    /* 말로 시키기 (SPEC 12.5): 지금 자리 기억 → markHere */
    else if (msg.action === 'mark_here') {
      if (bridge && typeof bridge.markHere === 'function') { try { bridge.markHere(); } catch (e) { console.error(e); } }
      else if (!bridge) toast('🤖 (시뮬) 지금 자리 기억');
    }
    /* 따라오기(beWithMe)·날 보기(look: constraintBeWith 6초)·돌기(turnBy). 새 동작이 가던 이동을 이어받으므로 대기 중 이동은 지운다.
     * 브리지가 없으면 dev 표시만 한다 (SPEC 12.3). 옛 브리지에 메서드가 없으면 알리기만 한다.
     * look 에 turn(서버 각도: +가 오른쪽, -180~180)이 있고 브리지에 lookAt 이 있으면 부른 쪽으로 먼저 돈다 (SPEC 16.4, 없으면 look) */
    else if (msg.action === 'follow' || msg.action === 'look' || msg.action === 'turn') {
      clearRobotPending();
      const lookTurn = msg.action === 'look' && typeof msg.turn === 'number' && isFinite(msg.turn) ? Math.round(msg.turn) : 0;
      const useLookAt = lookTurn !== 0 && !!bridge && typeof bridge.lookAt === 'function';
      const fn = useLookAt ? 'lookAt' : { follow: 'beWithMe', look: 'look', turn: 'turnBy' }[msg.action];
      const deg = msg.deg || 0;
      const label = msg.action === 'follow' ? '따라가기' : (msg.action === 'look' ? (useLookAt ? `부른 쪽(${lookTurn}도)으로 돌아보기` : '아이 쳐다보기') : `${deg}도 돌기`);
      if (bridge && typeof bridge[fn] === 'function') {
        if (appHidden) { deferMove(msg, loc); return; }   // 가려진 동안은 보관 → 복귀하면 (잠깐 사이였을 때만) 다시
        lastBridgeMove = { msg: msg, loc: loc, at: Date.now() };
        try {
          if (msg.action === 'turn') bridge.turnBy(deg);
          else if (useLookAt) {
            if (ctx.listening || restartTimer) stopListening();   // 듣는 중(Temi 대화 상태)에는 몸을 돌리지 못할 수 있다
            bridge.lookAt(lookTurn);
            holdForLookTurn();                                    // 다 돌 때까지 듣기를 켜지 않는다
          } else bridge[fn]();
        } catch (e) { console.error(e); lastBridgeMove = null; clearLookTurnHold(); }
        toast(`🤖 ${label}`);
      } else toast(bridge ? `🤖 이 브리지는 ${label}를 지원하지 않아요` : `🤖 (시뮬) ${label}`);
    }
    else if (msg.action === 'camera') { if (bridge && bridge.camera) try { bridge.camera(!!msg.on); } catch (e) { /* 무시 */ } }
    /* 실제 영상통화 (SPEC 15.3): {who, slot, contact, attempt} */
    else if (msg.action === 'call') { if (msg.say_first) callAfterSpeech(msg); else startNativeCall(msg); }
  }

  /* ---------- 서버 이벤트 ---------- */
  function onEvent(ev) {
    if (!ev || !ev.kind) return;
    switch (ev.kind) {
      case 'say':
        if (state && state.robot && state.robot.remote_connected && ev.voice === 'neutral') showRemoteSay(ev.text);
        speak(ev.text); break;
      case 'remote_say': showRemoteSay(ev.text); speak(ev.text); break;
      case 'effect': showEffect(ev); break;
      case 'listen': lastListenEvent = !!ev.on; if (!ev.on) stopListening(); syncListening(); render(); break;
      case 'reward_granted': ctx.rewardGranted = true; lastKey = ''; render(); break;   // 즉시 반영만. 다음 상태가 score.reward_granted 로 다시 정한다
      case 'call': if (ev.status === 'none' || ev.status === 'ended') ctx.leaveMessageOpen = false; break;
      default: break;
    }
  }
  let remoteSayTimer = null;
  function showRemoteSay(text) {
    if (!text) return;
    remoteSay.innerHTML = `<small>${UI.esc((state && state.robot && state.robot.remote_by) || '엄마')}</small>${UI.esc(text)}`;
    remoteSay.hidden = false;
    clearTimeout(remoteSayTimer); remoteSayTimer = setTimeout(() => { remoteSay.hidden = true; }, 8000);
  }

  /* 화면을 누르면 사람이 있는 것 — 누른 버튼의 처리가 끝난 다음에 화면을 고른다 */
  if (presence) {
    document.addEventListener('click', function () { presence.noteContact(); setTimeout(presenceChanged, 0); });
    setInterval(presenceChanged, 1000);
  }

  /* ---------- 터치 이벤트 위임 ---------- */
  document.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-cmd],[data-action],[data-dev]');
    if (!btn || btn.disabled) return;
    if (btn.dataset.cmd) {
      let payload = {}; try { payload = JSON.parse(btn.dataset.payload || '{}'); } catch (err) { /* 빈 payload */ }
      if (btn.dataset.cmd === 'choose_quest' && !MOCK) btn.classList.toggle('selected'); // 서버 응답 전 즉시 피드백
      client.cmd(btn.dataset.cmd, payload);
      return;
    }
    if (btn.dataset.dev) { devCmd(btn.dataset.dev); return; }
    switch (btn.dataset.action) {
      case 'dev-toggle': devbar.classList.toggle('collapsed'); document.body.classList.toggle('devbar-collapsed', devbar.classList.contains('collapsed')); fit(); break;
      case 'open-camera': openCamera(btn.dataset.purpose || 'cover'); break;
      case 'supplies-photo': {
        const sp = (state && state.supplies) || {};
        if (sp.step !== 'photo') client.cmd('supplies_choose', { how: 'photo' });
        openCamera('supplies');
        break;
      }
      /* 서버도 자동 프레임 12장에서 멈추므로(SPEC 4.4.4) 다시 세게 한다 */
      case 'cover-retry': ctx.cover = { tries: 0, exhausted: false }; client.cmd('cover_retry', {}); lastKey = ''; render(); break;
      case 'cover-shot': {
        const b64 = live && live.purpose === 'cover' ? live.cam.grab(1024) : null;
        if (!b64) { toast('카메라가 아직 준비되지 않았어요'); break; }
        client.cmd('book_cover', { image_base64: b64 }); toast('표지를 보냈어. 확인 중…');
        break;
      }
      /* 멈춤 버튼: 아이가 '멈춰'라고 말한 것과 같다 — 서버가 순서대로 처리하고 stop 동작을 보낸다(측면 관찰 등 상태도 서버가 정리) */
      case 'robot-stop': client.cmd('child_say', { text: '멈춰', via: 'stop_button' }); toast('🤖 멈춰!'); break;
      case 'camera-cancel': closeCamera(); break;
      case 'camera-shot': shootCamera(); break;
      case 'leave-open': ctx.leaveMessageOpen = true; lastKey = ''; render(); setTimeout(() => { const t = $('leave-text'); if (t) t.focus(); }, 50); break;
      case 'leave-cancel': ctx.leaveMessageOpen = false; lastKey = ''; render(); break;
      case 'leave-send': {
        const t = $('leave-text'); const text = t ? t.value.trim() : '';
        if (!text) { toast('남길 말을 적어 줘'); break; }
        client.cmd('leave_message', { text, duration_sec: Math.max(5, Math.round(text.length / 4)) });
        ctx.leaveMessageOpen = false; lastKey = ''; render(); break;
      }
      default: break;
    }
  });

  /* ---------- 화면 안 실시간 카메라 (camera.js) ---------- */
  const COVER_EVERY_MS = 2500, COVER_MAX = 12;
  let live = null;                               // { purpose, cam }
  function syncLive(purpose) {
    if (live && live.purpose !== purpose) { live.cam.stop(); live = null; ctx.camSource = null; }
    if (!purpose || !window.TemiCamera) return;
    if (!live) {
      const cam = window.TemiCamera.create({
        mirror: purpose === 'message',
        onChange: (src) => setTimeout(() => {    // 비동기로: render 안에서 다시 render 하지 않게
          if (!live || live.cam !== cam) return;
          ctx.camSource = src; lastKey = ''; render();
        }, 0),
      });
      live = { purpose, cam };
      ctx.camSource = 'pending';
      cam.start();
    }
    const box = screenEl.querySelector('[data-live-cam]');
    if (box) live.cam.attach(box);
  }
  /* 표지 단계: 2.5초마다 프레임 1장 → book_cover (서버가 생각 중이면 건너뜀, 12회 뒤 멈추고 "다시 보기") */
  let coverTimer = null;
  function syncCoverSender(on) {
    if (on && !coverTimer) coverTimer = setInterval(coverTick, COVER_EVERY_MS);
    else if (!on && coverTimer) { clearInterval(coverTimer); coverTimer = null; }
  }
  function coverTick() {
    if (!live || live.purpose !== 'cover' || ctx.camSource !== 'local') return;
    if (!state || (state.quiz && state.quiz.cover_verified)) return;
    if (state.dialog && state.dialog.thinking) return;
    if (ctx.cover.tries >= COVER_MAX) { ctx.cover.exhausted = true; syncCoverSender(false); lastKey = ''; render(); return; }
    const b64 = live.cam.grab(640);
    if (!b64) return;
    ctx.cover.tries++;
    client.cmd('book_cover', { image_base64: b64, auto: true });   // 자동 프레임: 서버가 조용히·엄격하게 판정 ("지금 찍어 보내기"·촬영 모달은 auto 없이)
  }

  /* ---------- 촬영 모달 (purpose: cover → book_cover, supplies → supplies_photo) ---------- */
  let modalCam = null, modalPurpose = 'cover', modalScreen = '';
  function openCamera(purpose) {
    closeCamera();
    if (!window.TemiCamera) { toast('이 기기에서는 카메라를 쓸 수 없어요'); return; }
    modalPurpose = purpose === 'supplies' ? 'supplies' : 'cover';
    modalScreen = lastScreen;
    $('camera-shot').textContent = modalPurpose === 'supplies' ? '찰칵! 알림장 보내기' : '찰칵! 표지 보내기';
    $('camera-cap').textContent = modalPurpose === 'supplies' ? '알림장을 펼쳐서 네모 안에 보여줘' : '책 표지를 네모 안에 보여줘';
    camModal.classList.add('pending'); camModal.hidden = false;
    const cam = window.TemiCamera.create({
      onChange: (src) => setTimeout(() => {
        if (modalCam !== cam) return;
        if (src === 'local' || src === 'server') { camModal.classList.remove('pending'); cam.attach($('camera-frame')); }
        else if (src === 'none') {
          closeCamera();
          toast(modalPurpose === 'supplies' ? '카메라를 열 수 없어요 · sim 에서 알림장 글(supplies_text)을 보내 주세요' : '카메라를 열 수 없어요', 3200);
        }
      }, 0),
    });
    modalCam = cam;
    cam.start();
  }
  function closeCamera() {
    camModal.hidden = true; camModal.classList.remove('pending');
    if (modalCam) { modalCam.stop(); modalCam = null; }
  }
  function shootCamera() {
    const b64 = modalCam ? modalCam.grab(1024) : null;
    if (!b64) { toast('카메라가 아직 준비되지 않았어요'); return; }
    if (modalPurpose === 'supplies') { client.cmd('supplies_photo', { image_base64: b64 }); toast('알림장을 보냈어. 읽어 볼게…'); }
    else { client.cmd('book_cover', { image_base64: b64 }); toast('표지를 보냈어. 확인 중…'); }
    closeCamera();
  }

  /* ---------- dev 바 ---------- */
  const MOCK_HINT = 'mock · 1~9,0,-,= ①~⑫ · [ ⑬ · ] ⑭ · q~t 준비물(묻기/듣기/정리/확인/다 답함) · u,i 퀘스트 4·5개(+제안) · o 챙기기 · p 구조대 시간 초과 · '
    + 'a 표지 카메라 · s 칭찬 · d 다시 읽기 · f 같이 골라보자 · g 아주 조금만 · h 나중에 · j 거절 3회 선택지 · k 아빠 · l 영상 메시지 · z 녹화 중 · x 미션 클리어 선택지 · c,v,b,n 실제 통화(거는 중/연결/실패/걸려 옴) · '
    + 'y 퀘스트 제안(추천) · m 안전 단어 띠 · ; 게임 카드(가위바위보) · \' 공기청정기 표시(+게임 카드) · ?preset=키 · 구조대는 "rfid box1 bear"';
  function setDevHint(t) { const el = $('dev-hint'); if (el) { el.textContent = t || ''; el.title = t || ''; } }
  function devCmd(name) {
    if (name === 'give_up_toy') {
      const toys = (state && state.toys) || [];
      const t = toys.find((x) => x.status === 'on_floor' || x.status === 'missing') || toys.find((x) => x.status === 'waiting') || toys[0];
      client.cmd('give_up_toy', { toy_id: t ? t.id : 'rabbit' });
    } else client.cmd(name, {});
  }
  if (!bridge || DEV) {
    devbar.hidden = false; document.body.classList.add('has-devbar');
    $('dev-say').addEventListener('submit', (e) => {
      e.preventDefault();
      const input = $('dev-text'); const text = input.value.trim();
      if (!text) return;
      input.value = '';
      /* mock 모드에서는 "rfid box1 bear [out]" 같은 sim 명령도 받아 구조대 흐름을 볼 수 있게 한다 */
      const m = MOCK ? /^rfid\s+(box\d)\s+(\w+)(\s+out)?$/i.exec(text) : null;
      if (m) { client.cmd('rfid', { reader_id: m[1], tag_uid: m[2], present: !m[3] }); return; }
      client.cmd('child_say', { text });
    });
    setDevHint(MOCK ? MOCK_HINT : (bridge ? '브리지 연결됨' : '브리지 없음 · Web Speech API 사용'));
  }
  /* mock 모드 키보드: 화면 강제 전환 (숫자·기호 = 예전 ①~⑭, 영문 = 2026-11-10 추가 화면, mock.js 머리말 참고) */
  const PRESET_KEYS = { 0: '10', '-': '11', '=': '12', '[': '13', ']': '14', ';': 'game', "'": 'air', '/': 'batt' };   // 키보드 기호 → 예전 프리셋 번호 (; 게임 카드 SPEC 19.7, ' 공기청정기 표시 SPEC 20.7, / 배터리 부족 SPEC 23.6)
  function loadMockPreset(k) {
    k = PRESET_KEYS[k] || k;
    if (!MOCK || !client.hasPreset(k)) return false;
    ctx.rewardGranted = false; ctx.leaveMessageOpen = false; ctx.cover = { tries: 0, exhausted: false };
    closeCamera(); lastKey = '';
    client.loadPreset(k); setDevHint(`mock 프리셋 ${k} 로드 · ${MOCK_HINT}`);
    return true;
  }
  if (MOCK) {
    document.addEventListener('keydown', (e) => {
      if (e.target && (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA')) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const k = PRESET_KEYS[e.key] || (/^[1-9a-z]$/i.test(e.key) ? e.key.toLowerCase() : null);
      if (k) loadMockPreset(k);
    });
  }

  /* ---------- 시작 ---------- */
  bannerEl.querySelector('.ico').innerHTML = UI.icon('wifi', 26);
  let everConnected = false;
  client.onStatus((s) => {
    connEl.hidden = s !== 'disconnected';
    wsConnected = s === 'connected';
    if (s === 'connected') { sendBridgeInfo(); askDriveSync(); }
    else { driveSeq = 0; driveClock = null; driveLate = 0; endDrive(true); }      // 서버와 끊김 → 바로 멈춘다. 번호·시계는 새 연결에서 다시 (서버가 다시 켜졌을 수 있다)
    /* 다시 붙으면 서버가 다시 켜졌을 수 있다 → 연락처를 다시 알린다 (SPEC 15.2 call.available). 첫 연결은 시작 때 보낸 것과 겹치지 않게.
     * 사람 감지기 상태도 다시 알린다 (SPEC 16.3 safety.person_sensor — 서버가 다시 켜지면 unknown 으로 돌아간다) */
    if (s === 'connected') {
      sendContacts(everConnected);
      if (everConnected && personSensor != null) client.cmd('person_sensor', { available: personSensor });
      /* 서버가 다시 켜졌으면 robot.battery 가 비어 있다 (SPEC 23.3). 앱이 가려진 동안은 보내지 않는다 — 돌아올 때 refreshBatteryAfterHidden */
      if (everConnected && battery && !appHidden) sendBattery();
      everConnected = true;
    }
  });
  /* 분마다 오는 시각: 상태가 그대로여도 화면 시계를 바꾼다 (state.now 도 ws.js 가 갱신) */
  if (client.onClock) client.onClock((c) => {
    if (c && c.now_iso) noteServerClock(c.now_iso);
    if (!MOCK && c && c.now) clockEl.querySelector('.time').textContent = UI.fmtClock(c.now);
    syncBattery(state);   // ws.js 가 state.now_iso 를 이미 바꿨다 — 서버 값이 5분 넘게 묵었으면 다시 알린다
  });
  client.onEvent(onEvent);
  client.onRobot(onRobot);
  client.onState((s) => {
    noteServerClock(s && s.now_iso);
    noteState(s);
    noteWordPrompt(s);
    syncPersonSensor(s);
    syncBattery(s);
    const prev = state;
    state = s;
    if (bridge) {
      checkNativeLeftover(prev, s);
      /* 서버가 연락처 목록을 잃었으면(리셋·재시작) 다시 알린다 (30초에 한 번까지) */
      const av = s && s.call ? s.call.available : null;
      if (lastContactsCount > 0 && (!Array.isArray(av) || !av.length) && Date.now() - lastContactsAt > 30000) sendContacts(true);
    }
    ctx.rewardGranted = !!(s && s.score && s.score.reward_granted);   // 서버 reset 뒤 이전 보상 표시가 남지 않게 매번 상태에서
    render(); syncListening();
  });
  /* ---------- 카메라 미리보기 (SPEC 17) ----------
   * Pi 웹캠 영상을 오른쪽 위에 작게. 기본은 /api/camera/stream.mjpg(서버가 프레임을 받는 즉시 흘려보내는 영상, 사람 인식 상자 포함)를
   * <img> 에 걸어 둔다 — 0.8초마다 사진을 다시 받던 때보다 지연이 작다(2026-11-24). 4초 안에 그림이 안 뜨면(옛 웹뷰가 MJPEG 을 못 그림·
   * 서버가 옛 버전) 30초 동안 예전 방식(person.jpg, 없으면 latest.jpg 를 0.8초마다)으로 보여 주고 다시 스트림을 시도한다.
   * 웹캠이 살아 있는지는 3초마다 /api/camera/person 의 frame_age 로 본다(5초 넘게 프레임이 없으면 숨기고 스트림을 끊는다).
   * 통화·위험 화면·촬영 모달·preview=false·접힘이면 스트림을 끊는다(대역을 쓰지 않게). 누르면 접기/펴기(이 기기에 기억). */
  var pipEl = $('cam-pip'), pipImg = $('cam-pip-img'), pipLabel = $('cam-pip-label');
  var PIP_MS = 800, PIP_RETRY_PERSON_MS = 15000, PIP_MAX_FAILS = 4;
  var PIP_STREAM_URL = '/api/camera/stream.mjpg', PIP_STREAM_CHECK_MS = 4000, PIP_STREAM_RETRY_MS = 30000, PIP_STREAM_RENEW_MS = 120000;
  var PIP_ALIVE_MS = 3000, PIP_FRAME_MAX_AGE = 5;
  var PIP_BLANK = 'data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==';
  var pipBusy = false, pipFails = 0, pipUseLatestSince = 0, pipFolded = false;
  var pipStreamOn = false, pipStreamAt = 0, pipStreamFailedAt = 0, pipLive = null, pipAliveAt = 0;
  try { pipFolded = window.localStorage.getItem('temi-cam-pip-folded') === '1'; } catch (e) { pipFolded = false; }
  function pipWanted() {
    if (MOCK || !state || !pipEl) return false;
    var cp = state.camera_person;
    if (cp && cp.preview === false) return false;
    if (/theme-(call|callmsg|danger)/.test(stage.className)) return false;
    var modal = $('camera-modal');
    return !(modal && !modal.hidden);
  }
  function pipPaint() {
    var cp = (state && state.camera_person) || {};
    var seen = !!cp.present;
    pipEl.className = 'cam-pip' + (seen ? ' seen' : '') + (pipFolded ? ' folded' : '');
    pipLabel.textContent = seen ? '사람 보여요' : '카메라';
  }
  function pipStopStream() {
    if (!pipStreamOn) return;
    pipStreamOn = false;
    pipImg.onerror = null;
    pipImg.src = PIP_BLANK;           // 연결을 끊는다
  }
  function pipStartStream() {
    pipStreamOn = true;
    pipStreamAt = Date.now();
    pipImg.onerror = function () { if (pipStreamOn) { pipStopStream(); pipStreamFailedAt = Date.now(); } };
    pipImg.src = PIP_STREAM_URL + '?t=' + Date.now();
  }
  function pipCheckAlive() {
    if (typeof XMLHttpRequest === 'undefined' || Date.now() - pipAliveAt < PIP_ALIVE_MS) return;
    pipAliveAt = Date.now();
    var x = new XMLHttpRequest();
    x.open('GET', '/api/camera/person?t=' + Date.now(), true);
    x.timeout = 2500;
    x.onload = function () {
      try {
        var d = JSON.parse(x.responseText);
        pipLive = d.frame_age === undefined ? null : (d.frame_age !== null && d.frame_age <= PIP_FRAME_MAX_AGE);
      } catch (e) { pipLive = null; }
    };
    x.onerror = function () { pipLive = null; };
    x.send();
  }
  function pipPoll() {
    if (pipBusy) return;
    var useLatest = pipUseLatestSince && Date.now() - pipUseLatestSince < PIP_RETRY_PERSON_MS;
    var url = (useLatest ? '/api/camera/latest.jpg' : '/api/camera/person.jpg') + '?t=' + Date.now();
    var img = new Image();
    pipBusy = true;
    img.onload = function () {
      pipBusy = false; pipFails = 0;
      pipImg.src = img.src; pipPaint(); pipEl.hidden = false;
    };
    img.onerror = function () {
      pipBusy = false;
      if (!useLatest) { pipUseLatestSince = Date.now(); return; }      // 사람 인식 그림이 없다 → 원본 영상으로
      pipFails++;
      if (pipFails >= PIP_MAX_FAILS) pipEl.hidden = true;
    };
    img.src = url;
  }
  function pipTick() {
    if (!pipWanted()) { pipStopStream(); if (pipEl) pipEl.hidden = true; return; }
    pipCheckAlive();
    if (pipLive === false) { pipStopStream(); pipEl.hidden = true; return; }      // 웹캠이 꺼짐
    if (pipFolded) { pipStopStream(); pipPaint(); pipEl.hidden = pipLive !== true && pipFails >= PIP_MAX_FAILS; return; }
    if (Date.now() - pipStreamFailedAt > PIP_STREAM_RETRY_MS) {
      if (pipStreamOn && Date.now() - pipStreamAt > PIP_STREAM_RENEW_MS) pipStopStream();   // 오래 걸린 연결은 가끔 새로 (멈춘 채 남지 않게)
      if (!pipStreamOn) pipStartStream();
      else if (!(pipImg.naturalWidth > 1) && Date.now() - pipStreamAt > PIP_STREAM_CHECK_MS) {   // 첫 그림이 안 옴 → 예전 방식으로
        pipStopStream(); pipStreamFailedAt = Date.now();
      }
      if (pipStreamOn) { pipPaint(); pipEl.hidden = !(pipImg.naturalWidth > 1); return; }
    }
    pipPoll();
  }
  if (pipEl) {
    pipEl.addEventListener('click', function () {
      pipFolded = !pipFolded;
      try { window.localStorage.setItem('temi-cam-pip-folded', pipFolded ? '1' : '0'); } catch (e) { /* 무시 */ }
      pipPaint();
    });
    setInterval(pipTick, PIP_MS);
  }

  if (MOCK && qs.get('preset')) loadMockPreset(String(qs.get('preset')).toLowerCase());
  if (!MOCK) sendContacts(true);   // 로봇이 아직 준비 전이면 ready 이벤트·재시도에서 보낸다
  if (!MOCK) readBridgeBattery();  // 브리지 0.6: 화면을 다시 불러와도 지금 배터리 값을 안다 (모르면 "null" → 다음 battery 이벤트를 기다린다)
  /* 화면이 뜨기 전에 Android 가 쌓아 둔 브리지 이벤트 (MainActivity: onTemiEvent 가 아직 없으면 window.__temiEventQueue 에 쌓는다).
   * 기기 사실(ready·person·battery)만 처리한다 — 도착·깨움·듣기 같은 지난 순간의 소식을 다시 틀면 서버가 지금 일로 받아들인다 */
  (function drainBridgeQueue() {
    const queued = window.__temiEventQueue;
    if (!queued || !queued.length) return;
    window.__temiEventQueue = [];
    for (let i = 0; i < queued.length; i++) {
      const e = queued[i];
      if (!e || (e.type !== 'ready' && e.type !== 'person' && e.type !== 'battery')) continue;
      try { window.onTemiEvent(e); } catch (err) { console.error(err); }
    }
  })();
  fit();
})();
