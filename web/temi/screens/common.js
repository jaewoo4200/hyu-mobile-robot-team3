/* 공통 헬퍼: HTML 이스케이프, Temi 얼굴, 아이콘, 시간 포맷, 공통 선택지 버튼. 모든 화면 모듈이 window.TemiUI 로 사용한다. */
(function (global) {
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const payload = (obj) => esc(JSON.stringify(obj || {}));

  /* Temi 얼굴: 검은 둥근 사각형 + 표정별 눈 (viewBox 200×120).
   * 기본 선은 흰색 stroke(styles.css). 색·굵기가 다른 부분은 화면별 CSS 덮어쓰기에 흔들리지 않도록 인라인 style 로 준다. */
  const FILL = 'style="fill:#fff;stroke:none"';
  const TEAR = 'style="fill:#60A5FA;stroke:none"';
  const CHEEKS = '<ellipse cx="44" cy="92" rx="14" ry="8" fill="#E8846B"/><ellipse cx="156" cy="92" rx="14" ry="8" fill="#E8846B"/>';
  const HAPPY = '<path d="M36 72 Q60 38 84 72"/><path d="M116 72 Q140 38 164 72"/>';
  const EYES = {
    happy: HAPPY,
    neutral: '<ellipse cx="60" cy="60" rx="17" ry="24" fill="#fff"/><circle cx="64" cy="55" r="6" fill="#1B1B1B"/><ellipse cx="140" cy="60" rx="17" ry="24" fill="#fff"/><circle cx="144" cy="55" r="6" fill="#1B1B1B"/>',
    tired: '<path class="brow" d="M36 30 L76 42"/><path class="brow" d="M164 30 L124 42"/><ellipse cx="60" cy="68" rx="15" ry="20" fill="#fff"/><circle cx="60" cy="64" r="5" fill="#1B1B1B"/><ellipse cx="140" cy="68" rx="15" ry="20" fill="#fff"/><circle cx="140" cy="64" r="5" fill="#1B1B1B"/>',
    hurt: '<path d="M40 36 L78 60 L40 84"/><path d="M160 36 L122 60 L160 84"/>',
    plain: '<circle cx="60" cy="60" r="20" fill="#fff"/><circle cx="140" cy="60" r="20" fill="#fff"/>',
    wide: '<ellipse cx="60" cy="60" rx="18" ry="26" fill="#fff"/><circle cx="66" cy="52" r="6" fill="#1B1B1B"/><ellipse cx="140" cy="60" rx="18" ry="26" fill="#fff"/><circle cx="146" cy="52" r="6" fill="#1B1B1B"/>',
    sad: '<path d="M36 48 Q60 82 84 48"/><path d="M116 48 Q140 82 164 48"/>',
    /* 10.2 기분 6개 · 10.8 표정 (2026-11-10) */
    dots: '<ellipse cx="60" cy="60" rx="12" ry="15" fill="#fff"/><circle cx="62" cy="57" r="5.5" fill="#1B1B1B"/><ellipse cx="140" cy="60" rx="12" ry="15" fill="#fff"/><circle cx="142" cy="57" r="5.5" fill="#1B1B1B"/>',
    /* 반쯤 감은 눈: 눈꺼풀은 수평(화난 얼굴처럼 기울이지 않음) + 작은 z */
    sleepy: `<path ${FILL} d="M40 60 A20 16 0 0 0 80 60 Z"/><circle cx="60" cy="65" r="6" fill="#1B1B1B"/><path d="M36 60 H84"/>`
      + `<path ${FILL} d="M120 60 A20 16 0 0 0 160 60 Z"/><circle cx="140" cy="65" r="6" fill="#1B1B1B"/><path d="M116 60 H164"/>`
      + '<path style="stroke-width:5" d="M164 18 h13 l-13 14 h13"/><path style="stroke-width:4" d="M184 4 h9 l-9 10 h9"/>',
    /* 배고파: 위를 보는 눈 + 작은 입 + 침 한 방울 */
    hungry: '<ellipse cx="62" cy="52" rx="14" ry="18" fill="#fff"/><circle cx="64" cy="43" r="6.5" fill="#1B1B1B"/><ellipse cx="138" cy="52" rx="14" ry="18" fill="#fff"/><circle cx="140" cy="43" r="6.5" fill="#1B1B1B"/>'
      + '<ellipse cx="100" cy="94" rx="9" ry="10" style="fill:none;stroke:#fff;stroke-width:6"/>'
      + `<path ${TEAR} d="M110 100 Q118 111 111 116 Q103 112 110 100 Z"/>`,
    /* 속상해: 안쪽 눈썹이 올라감 + 눈물 */
    teary: '<path style="stroke-width:7" d="M36 38 L78 27"/><path style="stroke-width:7" d="M164 38 L122 27"/>'
      + '<ellipse cx="60" cy="66" rx="13" ry="16" fill="#fff"/><circle cx="61" cy="61" r="5.5" fill="#1B1B1B"/><ellipse cx="140" cy="66" rx="13" ry="16" fill="#fff"/><circle cx="139" cy="61" r="5.5" fill="#1B1B1B"/>'
      + `<path ${TEAR} d="M146 86 Q156 102 146 109 Q136 102 146 86 Z"/>`,
    /* 짜증나: 안쪽으로 내려간 눈꺼풀(찡그림) + 주황 화남 표시 */
    grumpy: `<path ${FILL} d="M40 56 L82 66 Q78 82 60 82 Q42 80 40 56 Z"/><circle cx="64" cy="72" r="5.5" fill="#1B1B1B"/><path d="M36 53 L85 65"/>`
      + `<path ${FILL} d="M160 56 L118 66 Q122 82 140 82 Q158 80 160 56 Z"/><circle cx="136" cy="72" r="5.5" fill="#1B1B1B"/><path d="M164 53 L115 65"/>`
      + '<path style="stroke:#FF7B10;stroke-width:4" d="M172 14 Q177 14 177 9 M187 9 Q187 14 192 14 M192 24 Q187 24 187 29 M177 29 Q177 24 172 24"/>',
    /* 걱정: 안쪽 눈썹이 올라가고 눈동자는 위를 봄 (거절 화면, 화나 보이지 않게) */
    worried: '<path style="stroke-width:7" d="M34 34 L80 22"/><path style="stroke-width:7" d="M166 34 L120 22"/>'
      + '<ellipse cx="60" cy="68" rx="16" ry="20" fill="#fff"/><circle cx="61" cy="57" r="6.5" fill="#1B1B1B"/><ellipse cx="140" cy="68" rx="16" ry="20" fill="#fff"/><circle cx="139" cy="57" r="6.5" fill="#1B1B1B"/>',
    /* 어지러움(골뱅이 눈): 반원 호를 번갈아 이어 붙인 나선 */
    dizzy: '<path style="stroke-width:6" d="M57 60 a6 6 0 1 1 12 0 a12 12 0 1 1 -24 0 a18 18 0 1 1 36 0 a24 24 0 1 1 -48 0"/>'
      + '<path style="stroke-width:6" d="M137 60 a6 6 0 1 1 12 0 a12 12 0 1 1 -24 0 a18 18 0 1 1 36 0 a24 24 0 1 1 -48 0"/>',
    /* 볼 빨간 웃는 얼굴 (스케치 07 "그런 날도 있어") */
    blush: HAPPY + CHEEKS,
  };
  /* 얼굴 위에 덧그리는 요소: face(expr, size, 'question sound') 처럼 공백으로 여러 개 */
  const EXTRAS = {
    blush: CHEEKS,
    question: '<path style="stroke:#FF7B10;stroke-width:6" d="M170 14 Q170 3 181 3 Q192 3 192 13 Q192 20 182 24 L182 31"/><circle cx="182" cy="41" r="4" fill="#FF7B10"/>',
    sound: '<path style="stroke-width:6" d="M178 44 Q188 60 178 76"/><path style="stroke-width:6;stroke:#9CA3AF" d="M191 34 Q205 60 191 86"/>',
  };
  function face(expr, size, extra) {
    const cls = size === 'sm' ? 'face face-sm' : size === 'md' ? 'face face-md' : size === 'none' ? 'face' : 'face face-lg';
    const ex = extra ? String(extra).split(' ').map((k) => EXTRAS[k] || '').join('') : '';
    return `<div class="${cls} face-${esc(expr)}" aria-hidden="true"><svg viewBox="0 0 200 120">${EYES[expr] || EYES.neutral}${ex}</svg></div>`;
  }
  /* 기분 → 얼굴 키 (SPEC 10.2) */
  const MOOD_FACE = { good: 'happy', soso: 'dots', tired: 'sleepy', hungry: 'hungry', upset: 'teary', annoyed: 'grumpy' };

  /* 작은 인라인 아이콘 (currentColor) */
  const ICONS = {
    mic: '<path d="M12 15a4 4 0 0 0 4-4V6a4 4 0 0 0-8 0v5a4 4 0 0 0 4 4z"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
    star: '<path d="M12 3l2.7 5.6 6.1.8-4.5 4.3 1.1 6.1L12 17l-5.4 2.8 1.1-6.1L3.2 9.4l6.1-.8z"/>',
    starFill: '<path fill="currentColor" stroke="none" d="M12 2.8l2.6 5.6 6.1.7-4.5 4.2 1.2 6.1L12 16.5 6.6 19.4l1.2-6.1L3.3 9.1l6.1-.7z"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    list: '<path d="M8 6h12M8 12h12M8 18h12"/><circle cx="4" cy="6" r="1" fill="currentColor"/><circle cx="4" cy="12" r="1" fill="currentColor"/><circle cx="4" cy="18" r="1" fill="currentColor"/>',
    x: '<path d="M6 6l12 12M18 6L6 18"/>',
    check: '<path d="M5 12l5 5L20 7"/>',
    phone: '<path d="M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2z"/>',
    phoneOff: '<path d="M3 12c4-4 14-4 18 0"/><path d="M7 12v3h-3M17 12v3h3" />',
    video: '<rect x="3" y="7" width="13" height="10" rx="2"/><path d="M16 11l5-3v8l-5-3z"/>',
    wifi: '<path d="M2 9a16 16 0 0 1 20 0M5.5 12.5a11 11 0 0 1 13 0M9 16a5 5 0 0 1 6 0"/><circle cx="12" cy="19" r="1.2" fill="currentColor"/>',
    shield: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/>',
    warn: '<path d="M12 3l10 18H2z"/><path d="M12 10v5M12 18v.5"/>',
    arrow: '<path d="M4 12h16M13 5l7 7-7 7"/>',
    chat: '<path d="M4 5h16v11H9l-5 4z"/>',
    bear: '<circle cx="12" cy="13" r="6.5"/><circle cx="6.5" cy="7.5" r="2.5"/><circle cx="17.5" cy="7.5" r="2.5"/><circle cx="10" cy="12.5" r=".8" fill="currentColor"/><circle cx="14" cy="12.5" r=".8" fill="currentColor"/>',
    book: '<path d="M4 4h7a2 2 0 0 1 2 2v14a2 2 0 0 0-2-2H4zM20 4h-7a2 2 0 0 0-2 2v14a2 2 0 0 1 2-2h7z"/>',
    pause: '<path d="M8 5v14M16 5v14"/>',
    camera: '<path d="M4 8h3l2-3h6l2 3h3v11H4z"/><circle cx="12" cy="13" r="3.5"/>',
    gear: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M5 19l2-2M17 7l2-2"/>',
    bag: '<path d="M5.5 8h13l-1.2 12.5H6.7z"/><path d="M9 10V6.5a3 3 0 0 1 6 0V10"/>',
    ban: '<circle cx="12" cy="12" r="9"/><path d="M5.7 5.7l12.6 12.6"/>',
    speaker: '<path d="M4 10v4h3l5 4V6L7 10z"/><path d="M15.5 9a4 4 0 0 1 0 6M18 6.5a7.5 7.5 0 0 1 0 11"/>',
    send: '<path d="M21 3L10.5 13.5"/><path d="M21 3l-6.5 18-4-7.5L3 9.5z"/>',
    cart: '<path d="M3 4h2.2l2.2 11h10.4l2-8H6.3"/><circle cx="9" cy="19.5" r="1.3"/><circle cx="16.5" cy="19.5" r="1.3"/>',
    timer: '<circle cx="12" cy="13.5" r="7.5"/><path d="M12 10v3.5l2.5 2M9.5 2.5h5"/>',
    moon: '<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    refresh: '<path d="M20 12a8 8 0 1 1-2.3-5.6"/><path d="M20 4v5h-5"/>',
    /* 날씨 (SPEC 14.7, WMO 코드 → weatherIcon) */
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4"/>',
    cloudSun: '<path d="M8 4.5v1.2M3.6 8.6h1.2M4.9 5.5l.9.9M11.1 5.5l-.9.9"/><path d="M5.6 11.2a3.2 3.2 0 0 1 5.9-2.4"/><path d="M8 19.5h9.5a3.5 3.5 0 0 0 .3-7 5 5 0 0 0-9.6 1.2A2.9 2.9 0 0 0 8 19.5z"/>',
    cloud: '<path d="M7 18.5h10.5a4 4 0 0 0 .4-8 5.5 5.5 0 0 0-10.6 1.4A3.3 3.3 0 0 0 7 18.5z"/>',
    fog: '<path d="M7 13.5h10.5a3.5 3.5 0 0 0 .3-7 5 5 0 0 0-9.6 1.2A2.9 2.9 0 0 0 7 13.5z"/><path d="M4 17h16M6 20.5h12"/>',
    rain: '<path d="M7 14.5h10.5a3.5 3.5 0 0 0 .3-7 5 5 0 0 0-9.6 1.2A2.9 2.9 0 0 0 7 14.5z"/><path d="M8.5 17.5l-1 2.5M12.5 17.5l-1 2.5M16.5 17.5l-1 2.5"/>',
    snow: '<path d="M7 14h10.5a3.5 3.5 0 0 0 .3-7 5 5 0 0 0-9.6 1.2A2.9 2.9 0 0 0 7 14z"/><circle cx="8.5" cy="18" r=".9" fill="currentColor"/><circle cx="12.5" cy="20" r=".9" fill="currentColor"/><circle cx="16" cy="18" r=".9" fill="currentColor"/>',
    storm: '<path d="M7 14h10.5a3.5 3.5 0 0 0 .3-7 5 5 0 0 0-9.6 1.2A2.9 2.9 0 0 0 7 14z"/><path d="M12.5 14.5l-2 3.5h3l-2 3.5"/>',
  };
  function icon(name, size) {
    const d = ICONS[name] || '';
    const s = size ? ` style="width:${size}px;height:${size}px"` : '';
    return `<span class="ico"${s}><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${d}</svg></span>`;
  }

  /* 시간 유틸 */
  const pad2 = (n) => (n < 10 ? '0' : '') + n;   // padStart 는 구형 WebView 에 없음
  function fmtClock(hhmm) {
    // "16:12" → "오후 4:12". 값이 없으면 현재 로컬 시각.
    let h, m;
    if (typeof hhmm === 'string' && /^\d{1,2}:\d{2}/.test(hhmm)) { [h, m] = hhmm.split(':').map(Number); }
    else { const d = new Date(); h = d.getHours(); m = d.getMinutes(); }
    const ap = h < 12 ? '오전' : '오후';
    const h12 = h % 12 || 12;
    return `${ap} ${h12}:${pad2(m)}`;
  }
  function parseTime(v) {
    // 서버 시각 표현을 epoch ms 로. 숫자(초/밀리초), ISO 문자열, "HH:MM[:SS]"(오늘) 모두 허용. 실패 시 null.
    if (v == null || v === '') return null;
    if (typeof v === 'number') return v < 1e12 ? v * 1000 : v;
    if (typeof v !== 'string') return null;
    if (/^\d{1,2}:\d{2}(:\d{2})?$/.test(v)) {
      const [h, m, s] = v.split(':').map(Number);
      const d = new Date(); d.setHours(h, m, s || 0, 0);
      return d.getTime();
    }
    const t = Date.parse(v);
    return Number.isNaN(t) ? null : t;
  }
  const mmss = (sec) => { sec = Math.max(0, Math.round(sec)); return `${Math.floor(sec / 60)}:${pad2(sec % 60)}`; };
  const mmss2 = (sec) => { sec = Math.max(0, Math.round(sec)); return `${pad2(Math.floor(sec / 60))}:${pad2(sec % 60)}`; };

  /* 상태 접근 헬퍼 */
  const activeQuest = (s) => (s.quests || []).find((q) => q.id === s.active_quest_id) || (s.quests || []).find((q) => q.status === 'active') || null;
  const questById = (s, id) => (s.quests || []).find((q) => q.id === id) || null;
  const LOCATION_LABEL = { home_base: '홈베이스', entrance: '현관', toy_box: '정리 구역 정면', toy_box_side: '측면 관찰점', toy_box1: '1번 바구니 앞', toy_box2: '2번 바구니 앞', toy_box3: '3번 바구니 앞', reading: '독서 구역', kitchen_watch: '주방 안전문 관찰 위치', living: '거실', child_room: '아이 방', here: '아까 그 자리' };
  const locLabel = (l) => LOCATION_LABEL[l] || l || '';
  /* 아이에게 보이는 퀘스트 제목 (SPEC 10.6: 서버가 kid_title 을 계산해 넣는다) */
  const kidTitle = (q) => (q && (q.kid_title || q.title)) || '';
  /* 학교 낱말: preschool → 유치원 */
  const schoolWord = (s) => (s && s.child && s.child.age_band === 'preschool' ? '유치원' : '학교');
  /* 받침에 따라 조사 고르기: josa('크레파스','을','를') → '크레파스를' */
  function hasBatchim(word) {
    const w = String(word || '').trim();
    if (!w) return false;
    const c = w.charCodeAt(w.length - 1);
    if (c >= 0xAC00 && c <= 0xD7A3) return (c - 0xAC00) % 28 !== 0;
    return /[013678LMNR]$/i.test(w);   // 숫자·영문 끝: 대략적인 읽기 기준
  }
  const josa = (word, withB, withoutB) => `${word}${hasBatchim(word) ? withB : withoutB}`;
  /* 퀘스트 종류별 아이콘 */
  const TYPE_ICON = { reading_quiz: 'chat', toy_rescue: 'bear', pack: 'bag' };
  const typeIcon = (t) => TYPE_ICON[t] || 'star';

  /* SPEC 10.9 공통 선택지: dialog.choices 중 cmd 가 붙은 것만. skipCmds 는 화면이 이미 같은 버튼을 그리는 명령. */
  function cmdChoices(s, skipCmds) {
    const list = (s && s.dialog && s.dialog.choices) || [];
    return list.filter((c) => c && c.cmd && !(skipCmds && skipCmds.indexOf(c.cmd) >= 0));
  }
  function choiceButtons(s, opts) {
    const o = opts || {};
    const list = cmdChoices(s, o.skipCmds);
    if (!list.length) return '';
    return `<div class="choice-btns${o.cls ? ' ' + o.cls : ''}">${list.map((c, i) =>
      `<button class="pill ${i === 0 ? 'btn-primary' : 'btn-ghost'} choice-btn" data-cmd="${esc(c.cmd)}" data-payload="${payload(c.payload)}">${esc(c.label || c.id || '')}</button>`).join('')}</div>`;
  }
  /* 아주 조금만(mini) 진행 중 표시: SPEC 10.4 */
  function miniChip(q) {
    const m = q && q.mini;
    if (!m) return '';
    if (m.kind === 'five_min') {
      const ends = parseTime(m.ends_at);
      return `<span class="mini-chip">${icon('timer', 20)} 5분만 해 보기 <b data-countdown="${ends || ''}" data-fallback="5:00">${ends ? '' : '5:00'}</b></span>`;
    }
    const n = m.target || 1;
    const unit = q.type === 'reading_quiz' ? '문제' : q.type === 'toy_rescue' ? '마리' : '개';
    return `<span class="mini-chip">${icon('starFill', 20)} 딱 ${n}${unit}만!</span>`;
  }

  /* 날씨 (SPEC 14.2 WMO 코드 · 14.7 머리 칩) */
  function weatherIcon(code) {
    const c = Number(code);
    if (c === 0) return 'sun';
    if (c === 1 || c === 2) return 'cloudSun';
    if (c === 3) return 'cloud';
    if (c === 45 || c === 48) return 'fog';
    if ((c >= 51 && c <= 67) || (c >= 80 && c <= 82)) return 'rain';
    if ((c >= 71 && c <= 77) || c === 85 || c === 86) return 'snow';
    if (c >= 95 && c <= 99) return 'storm';
    return 'cloud';
  }
  /* 시계 옆 작은 칩: 아이콘 + "6°". weather.status 가 ok 이고 지금 기온이 있을 때만 (없으면 '') */
  function weatherChip(s) {
    const w = s && s.weather;
    const now = w && w.status === 'ok' ? w.now : null;
    if (!now || now.temp == null || isNaN(Number(now.temp))) return '';
    const t = Math.round(Number(now.temp));
    return `${icon(weatherIcon(now.code), 22)}<b>${t}°</b>`;
  }

  global.TemiUI = { esc, payload, face, MOOD_FACE, icon, fmtClock, parseTime, mmss, mmss2, activeQuest, questById, locLabel, kidTitle, schoolWord, josa, typeIcon, cmdChoices, choiceButtons, miniChip, weatherIcon, weatherChip };
  global.TemiScreens = global.TemiScreens || {};
})(window);
