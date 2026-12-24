/* ?mock=1 모드: 서버 없이 SPEC 4절·10절 상태 샘플을 하드코딩해 화면을 본다.
 * TemiQuestClient 와 같은 인터페이스(onState/onEvent/onRobot/onStatus/cmd/state)를 흉내 내고,
 * 간단한 로컬 reducer 로 버튼 흐름(기분 → 내일 준비물 → 순서 → 시작 → …)을 따라갈 수 있게 한다. 실제 판정 로직은 서버 몫이다.
 *
 * 프리셋 (키보드 키 = ?preset= 값)
 *   1 ① 대기            2 ② 귀가 맞이(기분 6개)   3 ③ 오늘의 퀘스트 + 순서 제안   4 ④ 장난감 구조대 2/3
 *   5 ⑤ 퀴즈 듣는 중     6 ⑥ 콤보 효과             7 ⑦ 하기 싫어(이유 묻기)        8 ⑧ 미션 클리어
 *   9 ⑨ 통화 엄마 거는 중 0 ⑩ 원격 연결             - ⑪ 때림 대응                   = ⑫ 위험 구역(골뱅이 눈)
 *   [ ⑬ 안전 단어        ] ⑭ 미등록 책 표지
 *   q 준비물 묻기(유치원) w 준비물 듣는 중          e 준비물 정리 중               r 준비물 확인(아직 안 답함)
 *   t 준비물 확인(다 답함: 있음1·없음1·공지1)
 *   u ③ 퀘스트 4개(챙기기 2개 포함)                  i ③ 퀘스트 5개 + 통화 제안 선택지(응/아니)
 *   o 챙기기 진행("크레파스를 가방에 넣어 줘!")       p ④ 구조대 시간 초과 선택지(응, 여기까지 / 조금만 더)
 *   a ⑤ 표지 실시간 카메라(등록 책)                   s ⑤ 정답 뒤 칭찬 + 2번 문제                   d ⑤ 다시 읽기 단계
 *   f ⑦ 같이 골라보자(pick)                           g ⑦ 그런 날도 있어(tiny)                       h ⑦ 나중에 할래(쉬는 중 10분)
 *   j ⑦ 거절 3회 → 엄마랑 통화 / 그냥 할게 선택지     k ⑨ 아빠에게 거는 중(엄마 안 받음)             l ⑨ 영상 메시지 남기기
 *   z ⑨ 녹화 중(0:30, 아이 말 표시)                   x ⑧ 미션 클리어 + 선택지
 *   c ⑨ 실제 통화 temi 앱으로 거는 중(SPEC 15.7)      v ⑨ 실제 통화 연결됨(Temi 통화 화면)           b ⑨ 실제 통화 못 걸어 연습 통화
 *   n ⑨ 엄마가 temi 앱으로 걸어 옴(incoming)
 *   y ③ 퀘스트 제안(SPEC 16.2: "추천" 표시 + 응, 그거 할래 / 다른 거 할래)   m ③ 안전 단어 1회째 띠(SPEC 16.3, 20초)
 *   ; (?preset=game) ③ 가위바위보 게임 카드(SPEC 19.7: 3판째, 지우 1 : Temi 1, 지난 판 가위 vs 바위). 판정은 서버 몫이라 mock 은 손 말을 판정하지 않는다
 *   ' (?preset=air) ③ 게임 카드 + 공기청정기 켜짐 표시(SPEC 20.7: 왼쪽 위 시계 아래, 카드·카메라 창과 겹치지 않는지 보기)
 *   / (?preset=batt) ① 대기 + 배터리 부족 "🔋 15%"(SPEC 23.6: 시계 옆, 날씨 칩과 같은 줄) + 공기청정기 켜짐 표시(겹치지 않는지 보기)
 *   날씨 칩(SPEC 14.7): BASE 의 weather(status ok)가 ① ② ③ 시계 옆에 보인다.
 * 입력창: 아이 말(child_say), mock 에서는 "rfid box1 bear [out]" 같은 sim 명령도 된다. */
(function (global) {
  const deep = (o) => JSON.parse(JSON.stringify(o));
  const pad2 = (n) => (n < 10 ? '0' : '') + n;   // padStart 는 구형 WebView 에 없음
  const hhmm = (d) => `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  const inSec = (sec) => new Date(Date.now() + sec * 1000).toISOString();
  const josa = (w, a, b) => { const c = String(w).charCodeAt(String(w).length - 1); return w + (c >= 0xAC00 && c <= 0xD7A3 && (c - 0xAC00) % 28 ? a : b); };

  /* 네트워크 없이 보여주는 시연판. server/app/picture_books.py 의 기본 표현과 같게 유지한다. */
  const BOOK_QUESTIONS = {
    '구름빵': [
      { q: '구름빵을 먹은 아이들은 어떻게 됐을까?', ref: '하늘로 둥실 떠올랐다', hint: '빵을 먹으면 몸이 가벼워져서… 어디로 갔을까?', page: 4, keywords: ['하늘', '둥실', '떠올', '떠오', '떴', '날아', '날았'] },
      { q: '고양이 남매가 나뭇가지에서 가져온 건 뭐였을까?', ref: '구름', hint: '하늘에 떠 있는 하얗고 폭신한 거야.', page: 2, keywords: ['구름'] },
      { q: '아이들은 떠오른 뒤에 누구한테 빵을 가져다줬을까?', ref: '버스에 갇힌 아빠', hint: '출근하다가 버스 안에 갇힌 사람이야.', page: 6, keywords: ['아빠', '아버지'] },
    ],
    '수박 수영장': [
      { q: '아이들은 어디에서 수영을 했을까?', ref: '수박 속', hint: '아주 커다란 여름 과일이야.', page: 3, keywords: ['수박'] },
      { q: '아이들이 튜브 대신 탄 건 뭐였을까?', ref: '수박 씨앗', hint: '수박 안에 까맣게 박혀 있는 거야.', page: 5, keywords: ['씨앗', '수박씨', '씨배'] },
      { q: '이 이야기는 어느 계절 이야기일까?', ref: '여름', hint: '수박이 제일 맛있는 더운 계절이야.', page: 1, keywords: ['여름'] },
    ],
  };
  function rereadLine(quiz, lead) {
    const page = quiz.questions[quiz.idx].page;
    return lead + (page ? ' 책 ' + page + '쪽을' : ' 그 부분만') + ' 다시 읽어볼까? 다 읽으면 알려 줘.';
  }

  /* SPEC 4절 + 10절 JSON 을 그대로 옮긴 기본 상태 */
  const BASE = {
    version: 1, day: '2026-11-10', now: null,
    child: { name: '지우', age: 8, age_band: 'lower' },
    phase: 'idle', overlay: null, mood: null, active_quest_id: null,
    score: { today: 0, goal: 60, reward: '게임 20분', bonus_log: [], bonus_rules: { self_start: 5, before_deadline: 5, no_hint_correct: 3, combo: 5 } },
    quests: [
      { id: 'q_toy', type: 'toy_rescue', title: '장난감 구조대', kid_title: '장난감 구조대', subtitle: '친구 3마리를 상자에 데려다줘', points: 30, deadline: '17:00', order: null, status: 'pending',
        reason_changed: null, points_earned: 0, started_at: null, finished_at: null, toy_ids: ['bear', 'dino', 'rabbit'], time_limit_sec: 300, est_min: 5, mini: null },
      { id: 'q_book', type: 'reading_quiz', title: '독서 퀴즈', kid_title: '독서 퀴즈', subtitle: '『구름빵』을 읽고 퀴즈 3문제', points: 30, deadline: '18:00', order: null, status: 'pending',
        reason_changed: null, points_earned: 0, book_title: '구름빵', registered: true, est_min: 10, mini: null },
    ],
    toys: [
      { id: 'bear', name: '곰돌이', tag_uid: '04A1B2C3', home_box: 'box1', status: 'waiting', rescued_at: null },
      { id: 'dino', name: '공룡', tag_uid: '04D4E5F6', home_box: 'box2', status: 'waiting', rescued_at: null },
      { id: 'rabbit', name: '토끼', tag_uid: '04A7B8C9', home_box: 'box3', status: 'waiting', rescued_at: null },
    ],
    toy_rescue: { rescued: 0, total: 3, timer_ends_at: null, observation: null, wrong_box_last: null, guide: null },
    quiz: { book_title: '구름빵', cover_verified: false,
      questions: BOOK_QUESTIONS['구름빵'],
      idx: 0, correct: 0, hint_used: [false, false, false], wrong_count: [0, 0, 0], listening: false, last_feedback: null, reread_requested: false },
    supplies: { date: '2026-11-11', date_label: '11월 11일 수요일', step: null, source: null, transcript: '', told_at: null, items: [], notified: false },
    refusal: { count: 0, last_reason: null, break_ends_at: null, pending_suggestion: null, mode: null, pick: null, tiny: null, break_kind: null },
    robot: { location: 'home_base', moving_to: null, camera_on: false, remote_connected: false, remote_by: null },
    call: { status: 'none', with: null, started_at: null, message_recorded: null, stickers: [], chain: ['엄마', '아빠'], chain_idx: 0, chain_log: [], recording: null,
      attempt: 0, native: null, contacts: { parent: 'admin', second: null }, available: [{ name: '이지우맘', role: 0, admin: true }, { name: '이지우아빠', role: 2, admin: false }] },
    /* SPEC 14.2 날씨 (예시 값, Open-Meteo 형식) */
    weather: { status: 'ok', place: '안산', updated_at: null,
      now: { temp: 5.9, feels: 3.1, code: 1, text: '대체로 맑음', precip_mm: 0.0, wind_kmh: 10.5 },
      today: { max: 14.8, min: 5.5, pop: 0, code: 1, text: '대체로 맑음' },
      tomorrow: { max: 16.0, min: 7.0, pop: 0, code: 3, text: '흐림' },
      air: { pm10: 49.8, pm25: 39.3, grade: '나쁨' }, error: null },
    parent: { eta: '19:00', delay_min: 0, approvals: [], notifications: [], messages: [], reorder_preview: null,
      second_guardian: '아빠', settings: { no_go_zone: '욕실', danger_door: '주방 안전문', safety_word: '살려주세요' } },
    safety: { door_kitchen_open: false, door_entrance_open: false, impacts: [], impact_stage: 0, safety_mode: false, safety_word_hits: [],
      word_prompt_until: null, person_sensor: 'unknown',   // SPEC 16.3
      emergency: { active: false, stage: 0, started_at: null, connected: false } },
    dialog: { temi_says: null, child_said: null, listening: false, thinking: false, choices: [], pending_offer: null, dev_hint: null },
    game: null,   // SPEC 19.2 가위바위보·묵찌빠 (Temi 의 다음 손은 서버 안에만 있다)
    llm: { provider: 'mock', status: 'mock', last_error: null, calls: 0 },
    log: [], report: null,
  };

  /* 챙기기 퀘스트 예시 (SPEC 10.3: 준비물 "집에 있어" → 생성) */
  function packQuest(item, by) {
    return { id: `q_pack_${item.id}`, type: 'pack', title: `${item.name} 가방에 넣기`, kid_title: `${item.name} 가방에 넣기`, subtitle: '내일 가져갈 거 가방에 넣기',
      points: 10, deadline: null, order: null, status: 'pending', reason_changed: null, points_earned: 0, started_at: null, finished_at: null,
      item_id: item.id, est_min: 2, added_by: by || 'child', mini: null };
  }
  const SAMPLE_TRANSCRIPT = '선생님이 내일 크레파스랑 물감 가져오래. 그리고 내일은 체육복 입고 오래.';
  const SAMPLE_ITEMS = () => [
    { id: 's1', kind: 'supply', name: '크레파스', status: 'unknown', quest_id: null, parent_status: null },
    { id: 's2', kind: 'supply', name: '물감', status: 'unknown', quest_id: null, parent_status: null },
    { id: 's3', kind: 'notice', name: '체육복 입고 오기', detail: '', acked: false },
  ];
  const choice = (id, label, cmd, payload) => ({ id, label, cmd, payload: payload || {} });
  /* 퀘스트 제안 (SPEC 16.2): 남은 퀘스트 이름을 말하고 declined 에 없는 첫 퀘스트를 제안한다. 후보가 없으면 제안을 지운다 */
  const WORD_PROMPT_SEC = 20;
  function offerQuest(s, declined, lead) {
    const left = s.quests.filter((q) => q.status === 'pending' || q.status === 'hold');
    const cand = left.filter((q) => declined.indexOf(q.id) < 0)[0];
    s.dialog.pending_offer = null; s.dialog.choices = [];
    if (!cand) return '그럼 하고 싶은 걸 말해 줘. 카드를 눌러도 돼.';
    const a = cand.kid_title || cand.title;
    const text = lead ? `${lead} ${a}부터 해볼까?` : `그럼 ${a}부터 해볼까?`;
    s.dialog.pending_offer = { kind: 'quest', quest_id: cand.id, text, declined: declined.slice() };
    s.dialog.choices = [choice('yes', '응, 그거 할래', 'offer_answer', { accept: true }), choice('no', '다른 거 할래', 'offer_answer', { accept: false })];
    return text;
  }
  function suppliesAt(s, step) {
    s.phase = 'supplies'; s.mood = 'good'; s.supplies.step = step;
    return s;
  }
  function addPack(s, item) { const q = packQuest(item); item.status = 'have'; item.quest_id = q.id; s.quests.push(q); return q; }

  /* 프리셋: 키 = 키보드 키 = ?preset= 값 */
  const PRESETS = {
    1: (s) => s,
    2: (s) => Object.assign(s, { phase: 'greeting', dialog: Object.assign({}, s.dialog, { temi_says: '어서 와, 지우야! 오늘 기분은 어때?' }) }),
    3: (s) => { s.phase = 'quest_select'; s.mood = 'tired'; s.quests[1].order = 1; s.quests[1].reason_changed = '피곤하다고 해서 독서를 먼저 했어요.';
      s.refusal.pending_suggestion = { text: '피곤하다고 했지? 독서를 먼저 하면 어때?', order: ['q_book', 'q_toy'] }; s.dialog.listening = true; return s; },
    4: (s) => { s.phase = 'quest_running'; s.active_quest_id = 'q_toy'; s.quests[0].status = 'active'; s.quests[0].order = 1; s.quests[1].order = 2;
      s.toys[0].status = 'rescued'; s.toys[1].status = 'rescued'; s.toy_rescue = { rescued: 2, total: 3, timer_ends_at: inSec(200), observation: null, wrong_box_last: null };
      s.score.today = 20; s.dialog.temi_says = '토끼는 어디 있을까? 옆에서 같이 볼까?'; return s; },
    5: (s) => { s.phase = 'quest_running'; s.active_quest_id = 'q_book'; s.quests[1].status = 'active'; s.quests[1].order = 1; s.quests[0].status = 'done'; s.quests[0].points_earned = 30;
      s.quiz.cover_verified = true; s.quiz.idx = 1; s.quiz.correct = 1; s.quiz.listening = true; s.score.today = 30; return s; },
    6: (s) => PRESETS[4](s),
    7: (s) => { s.phase = 'quest_select'; s.overlay = 'refusal'; s.score.today = 30; s.refusal.count = 1; s.dialog.temi_says = '오늘은 하기 싫어? 괜찮아, 이유를 알려 줄래?'; return s; },
    8: (s) => { s.phase = 'mission_clear'; s.score.today = 65; s.quests.forEach((q) => { q.status = 'done'; q.points_earned = 30; });
      s.parent.approvals = [{ id: 'a1', type: 'reward', title: '60점을 모았어요! 게임 20분을 줄까요?', detail: '장난감 구조대 30 + 독서 퀴즈 30 · 보너스 +5', status: 'pending', created_at: '16:40', options: ['나중에', '승인하기'] }]; return s; },
    9: (s) => { s.phase = 'quest_select'; s.overlay = 'call'; Object.assign(s.call, { status: 'ringing', with: '엄마', chain_idx: 0, chain_log: [] }); s.robot.camera_on = true; return s; },
    10: (s) => { s.phase = 'quest_select'; s.overlay = 'remote'; s.robot.remote_connected = true; s.robot.remote_by = '엄마'; s.robot.camera_on = true; return s; },
    11: (s) => { s.phase = 'quest_running'; s.active_quest_id = 'q_toy'; s.quests[0].status = 'active'; s.overlay = 'safety_hold'; s.safety.impacts = ['16:24:01']; s.safety.impact_stage = 1; return s; },
    12: (s) => { s.phase = 'quest_running'; s.active_quest_id = 'q_toy'; s.quests[0].status = 'active'; s.overlay = 'danger_door'; s.safety.door_kitchen_open = true;
      s.robot.camera_on = true; s.robot.moving_to = 'kitchen_watch'; Object.assign(s.call, { status: 'ringing', with: '엄마' });
      s.safety.danger = { started_at: inSec(-14), arrived_at: null, reminders: 1, last_at: inSec(-4), out_at: null, return_to: 'toy_box1' };   // SPEC 13.1
      s.now_iso = new Date().toISOString(); s.dialog.temi_says = '지우야, 주방에서 나와 줘! 칼이랑 불은 위험해.'; return s; },
    13: (s) => { s.phase = 'quest_running'; s.active_quest_id = 'q_toy'; s.quests[0].status = 'active'; s.overlay = 'emergency'; s.robot.camera_on = true;
      s.safety.safety_word_hits = ['16:30:01', '16:30:20']; s.safety.emergency = { active: true, stage: 2, started_at: inSec(-42), connected: true }; return s; },
    14: (s) => { s.phase = 'quest_running'; s.active_quest_id = 'q_book'; s.quests[1].status = 'active'; s.quests[1].book_title = '수박 수영장'; s.quests[1].registered = false;
      s.quiz.book_title = '수박 수영장'; s.quiz.questions = deep(BOOK_QUESTIONS[s.quiz.book_title]);
      s.quiz.cover_verified = false; s.robot.camera_on = true; s.score.today = 40; s.dialog.temi_says = '책을 보여줘!'; return s; },

    /* ---- 2026-11-10 추가 (SPEC 10) ---- */
    q: (s) => { suppliesAt(s, 'ask'); s.child.age_band = 'preschool'; s.child.age = 6; s.dialog.temi_says = '내일 유치원에 뭐 가져가?'; return s; },
    w: (s) => { suppliesAt(s, 'listen'); s.supplies.source = 'voice'; s.supplies.transcript = '선생님이 내일 크레파스랑 물감 가져오래. 그리고 내일은 체육';
      s.dialog.listening = true; s.dialog.temi_says = '듣고 있어. 선생님이 뭐 가져오라고 했어?'; return s; },
    e: (s) => { suppliesAt(s, 'thinking'); s.supplies.source = 'voice'; s.supplies.transcript = SAMPLE_TRANSCRIPT; s.dialog.thinking = true; return s; },
    r: (s) => { suppliesAt(s, 'check'); s.supplies.source = 'voice'; s.supplies.transcript = SAMPLE_TRANSCRIPT; s.supplies.told_at = '16:05'; s.supplies.items = SAMPLE_ITEMS();
      s.dialog.temi_says = '크레파스랑 물감, 집에 있어?'; return s; },
    t: (s) => { PRESETS.r(s); addPack(s, s.supplies.items[0]); s.supplies.items[1].status = 'need';
      s.dialog.temi_says = '크레파스는 퀘스트에 넣었어. 물감은 엄마 아빠한테 부탁할게!'; return s; },
    u: (s) => { PRESETS.t(s); s.supplies.step = 'done'; s.supplies.notified = true; s.phase = 'quest_select';
      const it = { id: 's4', kind: 'supply', name: '실내화', status: 'unknown', quest_id: null, parent_status: null }; s.supplies.items.push(it); addPack(s, it);
      s.quests[0].order = 1; s.dialog.temi_says = '장난감 구조대부터! 다음은?'; s.dialog.listening = true; return s; },
    i: (s) => { PRESETS.u(s); const it = { id: 's5', kind: 'supply', name: '줄넘기', status: 'unknown', quest_id: null, parent_status: null }; s.supplies.items.push(it); addPack(s, it);
      s.quests[1].status = 'done'; s.quests[1].points_earned = 33; s.score.today = 33; s.quests[0].order = null;
      s.dialog.child_said = '엄마가 줄넘기는 내일 사 준다고 했는데';
      s.dialog.pending_offer = { kind: 'call', text: '엄마한테 전화해서 물어볼까?' };
      s.dialog.temi_says = '엄마한테 전화해서 물어볼까?';
      s.dialog.choices = [choice('yes', '응', 'offer_answer', { accept: true }), choice('no', '아니', 'offer_answer', { accept: false })]; return s; },
    o: (s) => { PRESETS.t(s); s.supplies.step = 'done'; const q = s.quests[2];
      s.phase = 'quest_running'; s.active_quest_id = q.id; q.status = 'active'; q.order = 1; q.started_at = '16:10';
      s.dialog.temi_says = '크레파스를 가방에 넣어 줘!'; s.dialog.listening = true; return s; },
    p: (s) => { PRESETS[4](s); s.toy_rescue.timer_ends_at = inSec(-2); s.dialog.temi_says = '시간이 다 됐어. 여기까지 한 걸로 할까?'; s.dialog.listening = true;
      s.dialog.choices = [choice('finish', '응, 여기까지', 'finish_partial'), choice('more', '조금만 더', 'continue_quest')]; return s; },
    a: (s) => { PRESETS[14](s); s.quests[1].book_title = '구름빵'; s.quests[1].registered = true; s.quiz.book_title = '구름빵';
      s.quiz.questions = deep(BOOK_QUESTIONS[s.quiz.book_title]); s.score.today = 30; return s; },
    s: (s) => { PRESETS[5](s); s.quiz.listening = true; s.quiz.last_feedback = null;
      s.dialog.temi_says = `맞아! 대단한데? 두 번째 문제. ${s.quiz.questions[1].q}`; return s; },
    d: (s) => { PRESETS[5](s); s.quiz.idx = 0; s.quiz.correct = 0; s.score.today = 30; s.quiz.listening = false; s.quiz.wrong_count = [2, 0, 0]; s.quiz.hint_used = [true, false, false];
      s.quiz.reread_requested = true; s.quiz.last_feedback = null; s.dialog.listening = false;
      s.dialog.temi_says = rereadLine(s.quiz, '괜찮아!'); return s; },
    f: (s) => { PRESETS[7](s); s.score.today = 0; s.refusal.last_reason = 'dont_know'; s.refusal.mode = 'pick';
      s.quests.push(packQuest({ id: 's1', name: '크레파스' }));
      s.refusal.pick = { recommended: 'q_pack_s1', options: [
        { quest_id: 'q_pack_s1', title: '크레파스 가방에 넣기', est_min: 2, points: 10 },
        { quest_id: 'q_toy', title: '장난감 구조대', est_min: 5, points: 30 },
        { quest_id: 'q_book', title: '독서 퀴즈', est_min: 10, points: 30 }] };
      s.dialog.temi_says = '같이 골라보자. 크레파스 가방에 넣기부터 해볼까? 2분이면 끝나'; return s; },
    g: (s) => { PRESETS[7](s); s.score.today = 0; s.phase = 'quest_running'; s.active_quest_id = 'q_book'; s.quests[1].status = 'active'; s.quiz.cover_verified = true;
      s.refusal.last_reason = 'just_no'; s.refusal.mode = 'tiny';
      s.refusal.tiny = { quest_id: 'q_book', options: [
        { id: 'one', label: '딱 1문제만', sub: '하나만 풀고 끝', points: 10 },
        { id: 'five_min', label: '5분만 해볼게', sub: '타이머 끝나면 멈춰도 돼', points: null },
        { id: 'later', label: '나중에 할래', sub: '조금 있다 다시 물어봐' }] };
      s.dialog.temi_says = '그런 날도 있어. 그럼 아주 조금만 해볼까?'; return s; },
    h: (s) => { PRESETS[7](s); s.overlay = null; s.phase = 'break'; s.refusal.last_reason = 'just_no'; s.refusal.break_kind = 'later'; s.refusal.break_ends_at = inSec(600);
      s.dialog.temi_says = '알겠어, 10분 뒤에 다시 물어볼게'; return s; },
    j: (s) => { PRESETS[7](s); s.refusal.count = 3; s.refusal.last_reason = 'just_no'; s.dialog.temi_says = '오늘 많이 힘들구나. 엄마랑 잠깐 통화해 볼까?';
      s.dialog.choices = [choice('call', '엄마랑 통화', 'call_parent'), choice('self', '그냥 할게', 'offer_answer', { accept: false })]; return s; },
    k: (s) => { PRESETS[9](s); Object.assign(s.call, { with: '아빠', chain_idx: 1, chain_log: [{ who: '엄마', result: 'missed' }] }); return s; },
    l: (s) => { PRESETS[9](s); Object.assign(s.call, { status: 'message', with: null, chain_idx: 1, chain_log: [{ who: '엄마', result: 'missed' }, { who: '아빠', result: 'declined' }] });
      s.dialog.temi_says = '엄마 아빠 둘 다 안 받아서, 메시지로 남겨둘게'; return s; },
    /* SPEC 15.7 실제 영상통화 */
    c: (s) => { PRESETS[9](s); s.call.attempt = 1; s.call.native = { session: 'sess-demo-1', who: '엄마', state: 'dialing', at: null, attempt: 1, reason: null, incoming: false };
      s.dialog.temi_says = '엄마한테 전화할게! 엄마한테 전화하고 있어'; return s; },
    v: (s) => { PRESETS.c(s); Object.assign(s.call, { status: 'connected', started_at: inSec(-12), chain_log: [{ who: '엄마', result: 'connected' }] }); s.call.native.state = 'connected';
      s.dialog.temi_says = '엄마랑 연결됐어!'; return s; },
    b: (s) => { PRESETS[9](s); s.call.attempt = 1; s.call.native = { session: null, who: '엄마', state: 'failed', at: null, attempt: 1, reason: 'no_contact', incoming: false }; return s; },
    n: (s) => { PRESETS[9](s); Object.assign(s.call, { status: 'connected', with: '엄마', started_at: inSec(-5), chain: [], chain_log: [] });
      s.call.native = { session: 'sess-in-1', who: '엄마', state: 'connected', at: null, attempt: null, reason: null, incoming: true }; return s; },
    z: (s) => { PRESETS.l(s); s.call.recording = { started_at: inSec(-2), text: '엄마 나 장난감 친구들 다 집에 데려다줬어!', max_sec: 30 }; s.dialog.listening = true; return s; },
    x: (s) => { PRESETS[8](s); s.dialog.temi_says = '미션 클리어! 엄마한테 자랑하러 전화할까?';
      s.dialog.choices = [choice('call', '엄마한테 자랑할래', 'call_parent'), choice('no', '괜찮아', 'offer_answer', { accept: false })]; return s; },
    /* ---- 2026-11-16 추가 (SPEC 16) ---- */
    y: (s) => { s.phase = 'quest_select'; s.mood = 'good'; s.dialog.listening = true;
      s.dialog.temi_says = offerQuest(s, [], '오늘은 장난감 구조대랑 독서 퀴즈가 있어.'); return s; },
    m: (s) => { PRESETS.y(s); s.safety.safety_word_hits = [hhmm(new Date())]; s.safety.word_prompt_until = inSec(WORD_PROMPT_SEC); s.now_iso = new Date().toISOString(); return s; },
    /* ---- 2026-11-24 추가 (SPEC 19) ---- */
    game: (s) => { s.phase = 'quest_select'; s.mood = 'good'; s.dialog.listening = true;
      s.game = { kind: 'rps', stage: 'ready', round: 3, score: { child: 1, temi: 1 }, last: { child: 'scissors', temi: 'rock', result: 'temi' },
        attacker: null, idle_since: new Date().toISOString() };
      s.dialog.temi_says = '나는 바위! 지우는 가위. 내가 이겼다! (지우 1 : 나 1) 한 판 더?'; return s; },
    /* ---- 2026-12-01 추가 (SPEC 20.7) ---- */
    air: (s) => { PRESETS.game(s);
      s.room_air = { status: 'ok', pm25: 41, pm10: 55, temp: 23.4, hum: 41, grade: '나쁨', updated_at: new Date().toISOString(), bad_count: 2, good_since: null,
        purifier: { provider: 'mock', state: 'on', by: 'auto', since: new Date().toISOString(), pending: null, error: null, last_try_at: null },
        window_asked_at: null, announce_at: null, pending_line: null };
      return s; },
    /* ---- 2026-12-08 추가 (SPEC 23.6) ---- */
    batt: (s) => { PRESETS.air(s); s.phase = 'idle'; s.game = null; s.dialog.listening = false; s.dialog.temi_says = null;
      s.robot.battery = { level: 15, charging: false, updated_at: new Date().toISOString() }; s.robot.charge_pending = null;
      return s; },
  };

  function create() {
    const stateH = [], eventH = [], robotH = [], statusH = [];
    let state = PRESETS[1](deep(BASE));
    let timers = [];
    const later = (ms, fn) => { timers.push(setTimeout(() => { fn(); emitState(); }, ms)); };
    const emitState = () => { state.now = hhmm(new Date()); stateH.forEach((h) => h(deep(state))); };
    const emitEvent = (ev) => eventH.forEach((h) => h(ev));
    const emitRobot = (m) => robotH.forEach((h) => h(m));
    const say = (text) => { state.dialog.temi_says = text; emitEvent({ kind: 'say', text, voice: 'child' }); };
    const effect = (name, points, label) => emitEvent({ kind: 'effect', name, points, label });
    const listen = (on) => { state.dialog.listening = !!on; emitEvent({ kind: 'listen', on: !!on }); };
    const clearChoices = () => { state.dialog.choices = []; state.dialog.pending_offer = null; };
    function beginReread(lead) {
      state.quiz.reread_requested = true;
      state.quiz.listening = false;
      listen(false);
      say(rereadLine(state.quiz, lead));
    }

    function nextOrder() { return (state.quests.filter((q) => q.order != null).length) + 1; }
    function toQuestSelect() {
      state.phase = 'quest_select';
      if ((state.mood === 'tired' || state.mood === 'annoyed') && !state.refusal.pending_suggestion && state.quests.some((q) => q.order == null && q.status === 'pending')) {
        state.refusal.pending_suggestion = { text: '오늘은 쉬운 것부터 하면 어때? 독서를 먼저 해 볼까?', order: ['q_book', 'q_toy'] };
        say(state.refusal.pending_suggestion.text);
      } else say('뭐부터 할까? 카드를 누르거나 말로 알려 줘');
      listen(true);
    }
    function startQuest(id, mini) {
      const q = state.quests.find((x) => x.id === id) || state.quests.find((x) => x.order === 1) || state.quests.find((x) => x.status === 'pending') || state.quests[0];
      state.phase = 'quest_running'; state.active_quest_id = q.id; q.status = 'active'; q.started_at = hhmm(new Date()); q.mini = mini || null; state.overlay = null;
      state.refusal.mode = null; clearChoices();
      if (q.type === 'toy_rescue') { state.toy_rescue.timer_ends_at = inSec(q.time_limit_sec || 300); say('장난감 친구들을 집에 데려다줘!'); }
      else if (q.type === 'pack') { const name = q.title.replace(/\s*가방에 넣기$/, ''); say(`${josa(name, '을', '를')} 가방에 넣어 줘!`); listen(true); }
      else { state.quiz.cover_verified = state.quiz.cover_verified && !!mini; state.robot.camera_on = !state.quiz.cover_verified; say(state.quiz.cover_verified ? state.quiz.questions[state.quiz.idx].q : '책을 보여줘!'); }
    }
    function finishQuest(q) {
      q.status = 'done'; q.finished_at = hhmm(new Date()); q.points_earned = q.points; q.mini = null;
      const next = state.quests.find((x) => x.status === 'pending');
      state.active_quest_id = null; state.robot.camera_on = false; clearChoices();
      if (state.score.today >= state.score.goal) {
        state.phase = 'mission_clear';
        state.parent.approvals.push({ id: 'a' + Date.now(), type: 'reward', title: `${state.score.goal}점을 모았어요! ${state.score.reward}을 줄까요?`, detail: '', status: 'pending', created_at: hhmm(new Date()), options: ['나중에', '승인하기'] });
        say('미션 클리어! 엄마가 보상을 확인하고 있어');
        effect('clear', 0, '미션 클리어!');
      } else if (next) { state.phase = 'quest_select'; say(`${q.kid_title || q.title} 끝! 다음은 ${next.kid_title || next.title}야`); }
      else { state.phase = 'done'; }
    }
    /* 준비물 추출 흉내 (서버 extract_supplies mock 과 비슷한 키워드 규칙) */
    const SUPPLY_WORDS = ['크레파스', '물감', '색연필', '색종이', '풀', '가위', '줄넘기', '리코더', '실내화', '도시락', '물통', '스케치북', '자', '공책'];
    function extract(text) {
      const items = []; let n = 0;
      SUPPLY_WORDS.forEach((w) => { if (text.indexOf(w) >= 0) items.push({ id: `s${++n}`, kind: 'supply', name: w, status: 'unknown', quest_id: null, parent_status: null }); });
      const m = /(\S+)\s*입고\s*오/.exec(text);
      if (m) items.push({ id: `s${++n}`, kind: 'notice', name: `${m[1].replace(/[은는이가을를]$/, '')} 입고 오기`, detail: '', acked: false });
      return items;
    }
    function supplyThink(text) {
      state.supplies.step = 'thinking'; state.dialog.thinking = true; listen(false);
      later(1200, () => {
        state.dialog.thinking = false;
        const items = extract(text || '');
        if (!items.length) { state.supplies.step = 'listen'; say('잘 못 알아들었어. 한 번 더 말해 줄래?'); listen(true); return; }
        state.supplies.items = items; state.supplies.step = 'check'; state.supplies.told_at = hhmm(new Date());
        say('이거 집에 있어? 있으면 퀘스트로 넣고, 없으면 엄마 아빠한테 부탁할게');
      });
    }
    function callChain(idx) {
      const who = state.call.chain[idx];
      Object.assign(state.call, { status: 'ringing', with: who, chain_idx: idx, started_at: null });
      later(5000, () => {
        if (state.overlay !== 'call' || state.call.status !== 'ringing' || state.call.chain_idx !== idx) return;
        state.call.chain_log.push({ who, result: 'missed' });
        if (idx + 1 < state.call.chain.length) { say(`${josa(who, '이', '가')} 안 받아서 ${state.call.chain[idx + 1]}에게 걸어 볼게`); callChain(idx + 1); }
        else { state.call.status = 'message'; state.call.with = null; say('엄마 아빠 둘 다 안 받아서, 메시지로 남겨둘게'); }
      });
    }

    /* 로컬 reducer: 서버가 할 일을 아주 단순하게 흉내 낸다 */
    const reduce = {
      child_detected() { state.phase = 'greeting'; say('어서 와, 지우야! 오늘 기분은 어때?'); },
      set_mood(p) {
        state.mood = p.mood;
        const pre = { good: '좋다니 나도 기뻐!', soso: '그렇구나.', tired: '피곤하구나.', hungry: '배고프구나! 간식 먹고 와서 같이 하자.', upset: '속상한 일이 있었구나. 내가 옆에 있을게.', annoyed: '짜증 나는 일이 있었구나.' }[p.mood] || '';
        if (!state.supplies.step) { state.phase = 'supplies'; state.supplies.step = 'ask';
          say(`${pre} 내일 ${state.child.age_band === 'preschool' ? '유치원' : '학교'}에 뭐 가져가?`); }
        else toQuestSelect();
      },
      supplies_choose(p) {
        state.supplies.source = p.how === 'none' ? null : p.how;
        if (p.how === 'voice') { state.supplies.step = 'listen'; state.supplies.transcript = ''; say('듣고 있어. 선생님이 뭐 가져오라고 했어?'); listen(true); }
        else if (p.how === 'photo') { say('알림장을 카메라 앞에 펼쳐서 보여줘'); }
        else { state.supplies.step = 'skipped'; later(900, toQuestSelect); }
      },
      supplies_done_talking() { supplyThink(state.supplies.transcript); },
      supplies_text(p) { state.supplies.transcript = p.text || ''; supplyThink(p.text); },
      supplies_photo() { state.supplies.source = 'photo'; state.supplies.transcript = ''; supplyThink(SAMPLE_TRANSCRIPT); },
      supply_answer(p) {
        const it = state.supplies.items.find((x) => x.id === p.item_id); if (!it) return;
        state.quests = state.quests.filter((q) => q.item_id !== it.id || q.status === 'done');
        it.quest_id = null;
        if (p.have === true) { addPack(state, it); say(`${it.name}는 퀘스트에 넣었어! +10`); }
        else if (p.have === false) { it.status = 'need'; say(`${it.name}는 엄마 아빠한테 부탁할게`); }
        else it.status = 'unknown';
      },
      supplies_next() { state.supplies.step = 'done'; state.supplies.notified = true; toQuestSelect(); },
      pack_done() { const q = state.quests.find((x) => x.id === state.active_quest_id); if (!q) return;
        state.score.today += q.points; effect('star', q.points, '챙기기 완료!'); say('가방에 쏙! 잘했어'); later(2100, () => finishQuest(q)); },
      answer_suggestion(p) { const sug = state.refusal.pending_suggestion; state.refusal.pending_suggestion = null;
        if (p.accept && sug) { sug.order.forEach((id, i) => { const q = state.quests.find((x) => x.id === id); if (q) q.order = i + 1; }); state.quests.find((x) => x.id === sug.order[0]).reason_changed = '피곤하다고 해서 독서를 먼저 했어요.'; say('좋아, 독서부터 하자!'); }
        else { state.quests.forEach((q) => { q.order = null; }); say('그럼 네가 알려 줘'); } },
      choose_quest(p) { const q = state.quests.find((x) => x.id === p.quest_id); if (!q || q.status === 'done') return;
        if (state.dialog.pending_offer && state.dialog.pending_offer.kind === 'quest') clearChoices();   // SPEC 16.2: 카드를 누르면 제안을 지운다
        if (q.order != null) { q.order = null; state.quests.filter((x) => x.order != null).sort((a, b) => a.order - b.order).forEach((x, i) => { x.order = i + 1; }); }
        else q.order = nextOrder();
        const all = state.quests.filter((x) => x.status === 'pending').every((x) => x.order != null);
        say(all ? '순서를 정했네! 시작할까?' : `${q.kid_title || q.title}부터! 다음은?`); },
      start_quest(p) { startQuest(p.quest_id); },
      refuse() { state.overlay = 'refusal'; state.refusal.mode = null; state.refusal.count += 1; clearChoices(); say('오늘은 하기 싫어? 괜찮아, 이유를 알려 줄래?'); },
      refusal_reason(p) { state.refusal.last_reason = p.reason;
        const active = state.quests.find((x) => x.id === state.active_quest_id);
        if (p.reason === 'tired') { state.overlay = null; state.phase = 'break'; state.refusal.break_kind = 'rest'; state.refusal.break_ends_at = inSec(20); say('그럼 조금 쉬자. 쉬고 나서 다시 해 보자'); }
        else if (p.reason === 'dont_know' && !active) {
          const opts = state.quests.filter((q) => q.status === 'pending').sort((a, b) => (a.est_min || 99) - (b.est_min || 99))
            .map((q) => ({ quest_id: q.id, title: q.kid_title || q.title, est_min: q.est_min, points: q.points }));
          state.refusal.mode = 'pick'; state.refusal.pick = { recommended: opts[0] && opts[0].quest_id, options: opts };
          say('같이 골라보자. 짧은 것부터 하면 금방 끝나'); }
        else if (p.reason === 'dont_know') { state.overlay = null; emitRobot({ type: 'robot', action: 'goto', location: 'toy_box1' }); say('그럼 곰돌이부터 넣어 볼까?'); }
        else {
          if (state.refusal.count >= 3) { state.overlay = 'refusal'; say('오늘 많이 힘들구나. 엄마랑 잠깐 통화해 볼까?');
            state.dialog.choices = [choice('call', '엄마랑 통화', 'call_parent'), choice('self', '그냥 할게', 'offer_answer', { accept: false })]; return; }
          const q = active || state.quests.find((x) => x.status === 'pending') || state.quests[0];
          const one = q.type === 'reading_quiz' ? ['딱 1문제만', '하나만 풀고 끝'] : q.type === 'toy_rescue' ? ['딱 1마리만', '하나만 데려다주고 끝'] : ['이것만 넣기', '가방에 쏙 넣고 끝'];
          state.refusal.mode = 'tiny'; state.refusal.tiny = { quest_id: q.id, options: [
            { id: 'one', label: one[0], sub: one[1], points: 10 },
            { id: 'five_min', label: '5분만 해볼게', sub: '타이머 끝나면 멈춰도 돼', points: null },
            { id: 'later', label: '나중에 할래', sub: '조금 있다 다시 물어봐' }] };
          say('그런 날도 있어. 그럼 아주 조금만 해볼까?'); } },
      refusal_pick(p) { state.refusal.mode = null; state.refusal.pick = null; startQuest(p.quest_id); },
      refusal_tiny(p) { const tn = state.refusal.tiny || {}; state.refusal.mode = null; state.refusal.tiny = null;
        if (p.option === 'later') { state.overlay = null; state.phase = 'break'; state.refusal.break_kind = 'later'; state.refusal.break_ends_at = inSec(600); say('알겠어, 10분 뒤에 다시 물어볼게'); return; }
        startQuest(tn.quest_id, p.option === 'five_min' ? { kind: 'five_min', ends_at: inSec(300) } : { kind: 'one', target: 1 }); },
      break_done() { state.phase = state.active_quest_id ? 'quest_running' : 'quest_select'; state.refusal.break_ends_at = null; state.refusal.break_kind = null; say('다 쉬었어? 다시 해 보자!'); },
      finish_partial() { const q = state.quests.find((x) => x.id === state.active_quest_id); clearChoices(); if (!q) return;
        q.status = 'partial'; q.points_earned = q.type === 'toy_rescue' ? state.toy_rescue.rescued * 10 : 0; q.mini = null;
        state.active_quest_id = null; say('좋아, 여기까지 한 걸로 할게. 잘했어!'); state.phase = state.quests.some((x) => x.status === 'pending') ? 'quest_select' : 'done'; },
      continue_quest() { const q = state.quests.find((x) => x.id === state.active_quest_id); clearChoices(); if (q) q.mini = null;
        if (q && q.type === 'toy_rescue') state.toy_rescue.timer_ends_at = inSec(120); say('좋아, 조금만 더 해 보자!'); },
      offer_answer(p) {
        const offer = state.dialog.pending_offer;
        if (offer && offer.kind === 'quest') {   // SPEC 16.2: 응 → 그 퀘스트 시작 / 다른 거 → 다음 후보
          if (p.accept) return startQuest(offer.quest_id);
          say(offerQuest(state, (offer.declined || []).concat([offer.quest_id]))); return;
        }
        clearChoices(); if (p.accept) return reduce.call_parent(); state.overlay = state.overlay === 'refusal' ? null : state.overlay; say('알겠어! 그럼 계속하자'); },
      give_up_toy(p) { const t = state.toys.find((x) => x.id === p.toy_id); if (t) t.status = 'missing';
        const q = state.quests.find((x) => x.id === 'q_toy'); if (q) { q.status = 'partial'; q.points_earned = state.toy_rescue.rescued * 10; }
        say('괜찮아, 여기까지 한 걸로 할게. 엄마에게 알려 둘게'); state.active_quest_id = null; clearChoices(); state.phase = state.quests.some((x) => x.status === 'pending') ? 'quest_select' : 'done'; },
      request_hint() { const i = state.quiz.idx; state.quiz.hint_used[i] = true; state.quiz.last_feedback = '힌트: ' + state.quiz.questions[i].hint; say(state.quiz.questions[i].hint); },
      reread_request() { beginReread('좋아!'); },
      reread_done() {
        if (!state.quiz.reread_requested) return;
        state.quiz.reread_requested = false; state.quiz.last_feedback = null; state.quiz.listening = true;
        say(state.quiz.questions[state.quiz.idx].q); listen(true);
      },
      book_cover() {
        if (state.dialog.thinking || state.quiz.cover_verified) return;
        state.dialog.thinking = true;
        later(1500, () => { state.dialog.thinking = false; state.quiz.cover_verified = true; state.quiz.listening = true; state.quiz.idx = 0; state.robot.camera_on = false;
          say('『' + state.quiz.book_title + '』 맞네! 첫 번째 문제. ' + state.quiz.questions[0].q); emitEvent({ kind: 'listen', on: true }); });
      },
      call_parent() { clearChoices(); state.overlay = 'call'; Object.assign(state.call, { chain: ['엄마', state.parent.second_guardian || '아빠'], chain_log: [], recording: null, message_recorded: null, stickers: [] });
        state.robot.camera_on = true; callChain(0); },
      end_call() { state.overlay = null; Object.assign(state.call, { status: 'none', with: null, recording: null }); state.robot.camera_on = false; listen(false); },
      message_record(p) {
        const c = state.call;
        if (p.action === 'start') { c.recording = { started_at: new Date().toISOString(), text: '', max_sec: 30 }; listen(true); say('하고 싶은 말을 해봐'); }
        else if (p.action === 'reset') { if (c.recording) { c.recording.text = ''; c.recording.started_at = new Date().toISOString(); } }
        else if (p.action === 'send') {
          const rec = c.recording || { text: '' };
          const dur = rec.started_at ? Math.min(30, Math.max(1, Math.round((Date.now() - Date.parse(rec.started_at)) / 1000))) : 5;
          state.parent.messages.push({ id: 'm' + Date.now(), text: rec.text || '(영상 메시지)', at: hhmm(new Date()), duration_sec: dur, seen: false });
          c.message_recorded = { text: rec.text || '(영상 메시지)', duration_sec: dur };
          reduce.end_call(); say('메시지를 보냈어. 엄마 아빠가 보면 알려 줄게');
        } else reduce.end_call();
      },
      leave_message(p) { state.call.message_recorded = { text: p.text, duration_sec: p.duration_sec }; state.parent.messages.push({ id: 'm' + Date.now(), text: p.text, at: hhmm(new Date()), duration_sec: p.duration_sec, seen: false });
        state.overlay = null; state.call.status = 'ended'; state.robot.camera_on = false; say('메시지를 남겼어. 엄마가 보면 알려 줄게'); },
      robot_arrived(p) { state.robot.location = p.location; state.robot.moving_to = null; },
      robot_failed() { state.robot.moving_to = null; },
      impact_response() { state.overlay = null; say('알려 줘서 고마워. 다시 해 보자'); },
      danger_out() { const d = state.safety.danger; if (d && !d.out_at) { d.out_at = new Date().toISOString(); say('고마워! 이제 문도 꼭 닫아 줄래?'); } },
      end_emergency() { state.overlay = null; state.safety.emergency = { active: false, stage: 0, started_at: null, connected: false }; state.robot.camera_on = false; state.quests.forEach((q) => { if (q.status === 'active') q.status = 'hold'; }); state.phase = 'quest_select'; },
      child_say(p) {
        const t = p.text || ''; state.dialog.child_said = t;
        if (/살려/.test(t)) { state.safety.safety_word_hits.push(hhmm(new Date()));
          state.now_iso = new Date().toISOString();
          state.safety.word_prompt_until = state.safety.safety_word_hits.length >= 2 ? null : inSec(WORD_PROMPT_SEC);   // SPEC 16.3: 1회째 20초 띠
          if (state.safety.word_prompt_until) later(WORD_PROMPT_SEC * 1000, () => { state.safety.word_prompt_until = null; });
          if (state.safety.safety_word_hits.length >= 2) { state.overlay = 'emergency'; state.safety.emergency = { active: true, stage: 1, started_at: null, connected: false }; state.robot.camera_on = true;
            later(2500, () => { state.safety.emergency.stage = 2; state.safety.emergency.connected = true; state.safety.emergency.started_at = new Date().toISOString(); say('연결됐어. 내가 옆에 있을게.'); }); }
          return; }
        /* 녹화·준비물 듣기 중에는 말을 이어 붙인다 (SPEC 10.3, 10.5) */
        if (state.overlay === 'call' && state.call.recording) { state.call.recording.text = (state.call.recording.text ? state.call.recording.text + ' ' : '') + t; return; }
        if (state.phase === 'supplies' && state.supplies.step === 'listen') {
          if (/^다 ?했어/.test(t)) return reduce.supplies_done_talking();
          state.supplies.transcript = (state.supplies.transcript ? state.supplies.transcript + ' ' : '') + t; return; }
        if (state.dialog.pending_offer) { if (/^(응|그래|좋아|어)/.test(t)) return reduce.offer_answer({ accept: true }); if (/^(아니|싫어|괜찮아)/.test(t)) return reduce.offer_answer({ accept: false }); }
        if (/싫어|안 해|하기 싫/.test(t)) return reduce.refuse();
        if (/(엄마|아빠).*(그랬는데|하라고|말했|물어|전화)/.test(t) && (state.phase === 'quest_running' || state.phase === 'quest_select')) {
          state.dialog.pending_offer = { kind: 'call', text: '엄마한테 전화해서 물어볼까?' };
          state.dialog.choices = [choice('yes', '응', 'offer_answer', { accept: true }), choice('no', '아니', 'offer_answer', { accept: false })];
          say('엄마한테 전화해서 물어볼까?'); return; }
        const active = state.quests.find((x) => x.id === state.active_quest_id);
        if (active && active.type === 'pack' && /넣었|챙겼|다 했/.test(t)) return reduce.pack_done();
        if (state.phase === 'quest_select') {
          const id = /독서|책|퀴즈/.test(t) ? 'q_book' : /장난감|구조|정리/.test(t) ? 'q_toy' : null;
          if (id) return reduce.choose_quest({ quest_id: id });
          say('카드를 눌러서 알려 줘도 돼'); return;
        }
        if (state.phase === 'quest_running' && active && active.type === 'reading_quiz' && state.quiz.cover_verified) {
          if (state.quiz.reread_requested) {
            if (/읽었|읽고 왔/.test(t) && !/아직|안 ?(다 ?)?읽|못 ?(다 ?)?읽/.test(t)) reduce.reread_done();
            return;
          }
          const i = state.quiz.idx; const ref = state.quiz.questions[i].ref;
          const answer = t.replace(/\s+/g, '');
          const ok = state.quiz.questions[i].keywords.some((w) => answer.indexOf(w) >= 0);
          const PRAISE = ['맞아! 대단한데?', '와, 정확해!', '역시 잘 기억하네!'];
          if (ok) { const pts = 10 + (state.quiz.hint_used[i] ? 0 : 3); state.score.today += pts; state.quiz.correct += 1; state.quiz.last_feedback = '정답! ' + ref;
            effect('star', pts, `${i + 1}번 정답!`);
            if (i + 1 >= state.quiz.questions.length || (active.mini && active.mini.kind === 'one')) { state.quiz.listening = false; later(2200, () => finishQuest(active)); }
            else { state.quiz.idx = i + 1; state.quiz.last_feedback = null; say(`${PRAISE[i % 3]} 다음 문제. ${state.quiz.questions[i + 1].q}`); } }
          else { state.quiz.wrong_count[i] += 1;
            if (state.quiz.wrong_count[i] % 2 === 0) beginReread('괜찮아!');
            else { state.quiz.hint_used[i] = true; state.quiz.last_feedback = '괜찮아, 거의 다 왔어! 힌트: ' + state.quiz.questions[i].hint; say('괜찮아, 거의 다 왔어! ' + state.quiz.questions[i].hint); } }
          return;
        }
        say('응, 그렇구나!');
      },
      /* sim 역할 명령도 받아서 구조대 흐름을 볼 수 있게 한다 */
      rfid(p) { const t = state.toys.find((x) => x.tag_uid === p.tag_uid || x.id === p.tag_uid); if (!t) return;
        if (p.present && t.home_box === p.reader_id) { t.status = 'rescued'; state.score.today += 10; state.toy_rescue.rescued += 1; effect('rescue', 10, `${t.name} 집에 왔어!`); say(`${josa(t.name, '이', '가')} 집에 왔어! +10점`);
          if (state.toy_rescue.rescued >= state.toy_rescue.total) { state.toy_rescue.observation = { step: 'front', result: 'ok', floor_toy_ids: [] }; later(2200, () => finishQuest(state.quests.find((q) => q.id === 'q_toy'))); } }
        else if (p.present) { t.status = 'wrong_box'; say(`${t.name} 집은 ${t.home_box.replace('box', '')}번 상자야. 옮겨 줄래?`); }
        else if (t.status === 'rescued') { t.status = 'waiting'; state.score.today -= 10; state.toy_rescue.rescued -= 1; say(`${josa(t.name, '이', '가')} 다시 나왔네?`); } },
    };

    const client = {
      role: 'temi', mock: true,
      onState(h) { stateH.push(h); h(deep(state)); return this; },
      onEvent(h) { eventH.push(h); return this; },
      onRobot(h) { robotH.push(h); return this; },
      onStatus(h) { statusH.push(h); setTimeout(() => h('mock'), 0); return this; },
      cmd(name, payload) { const fn = reduce[name]; console.log('[mock cmd]', name, payload); if (fn) { fn(payload || {}); emitState(); } return this; },
      get state() { return deep(state); },
      close() {},
      /* mock 전용 */
      hasPreset(k) { return Object.prototype.hasOwnProperty.call(PRESETS, String(k)); },
      loadPreset(k) {
        k = String(k); if (!PRESETS[k]) return;
        timers.forEach(clearTimeout); timers = [];
        state = PRESETS[k](deep(BASE)); emitState();
        if (k === '6') setTimeout(() => emitEvent({ kind: 'effect', name: 'combo', points: 10, label: '공룡 집에 왔어!', combo: 2, combo_points: 5 }), 150);
      },
      emitEvent, emitRobot,
    };
    return client;
  }
  global.TemiMock = { create, BASE, presetKeys: Object.keys(PRESETS) };
})(window);
