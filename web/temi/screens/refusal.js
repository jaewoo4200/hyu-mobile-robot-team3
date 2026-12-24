/* ⑦ 하기 싫을 때 (SPEC 4.6 + 10.4): 얼굴 worried.
 * - refusal.mode 없음: 이유 버튼 3개 → refusal_reason
 * - mode 'pick'(뭐부터 할지 모르겠어): 스케치 06 "같이 골라보자" — 카드/버튼 → refusal_pick {quest_id}
 * - mode 'tiny'(그냥 싫어): 스케치 07 "그런 날도 있어" — 카드/버튼 → refusal_tiny {option}
 * - phase=break: 쉬는 시간 타이머(break_ends_at) → 끝나면 break_done. break_kind 'later' 면 "10분 뒤에 다시 물어볼게".
 * 서버 선택지(예: 거절 3회 "엄마랑 통화 / 그냥 할게")는 하단 바에 띄운다. */
(function (S, UI) {
  const REASONS = [
    { id: 'tired', label: '피곤해', icon: 'clock' },
    { id: 'dont_know', label: '뭐부터 할지 모르겠어', icon: 'list' },
    { id: 'just_no', label: '그냥 싫어', icon: 'x' },
  ];
  const SKIP = ['refusal_reason', 'refusal_pick', 'refusal_tiny', 'break_done'];

  function shell(s, faceHtml, l1, sub, middle, bar, cls) {
    return {
      theme: 'warm', title: '', clock: true, score: true, choices: false,
      html: `<div class="refusal ${cls || ''}">
        <div class="top">${faceHtml}<div class="bubble"><div class="l1">${UI.esc(l1)}</div><div class="sub">${UI.esc(sub)}</div></div></div>
        ${middle}
        <div class="break">${bar}</div>
      </div>`,
    };
  }

  /* 스케치 06: Temi 가 고른 목록 (est_min 짧은 순, 첫 번째 "제일 짧아") */
  function pickMode(s, r) {
    const pk = r.pick || {};
    const opts = pk.options || [];
    const recId = pk.recommended || (opts[0] && opts[0].quest_id);
    const rec = opts.find((o) => o.quest_id === recId) || opts[0] || {};
    const cards = opts.map((o, i) => {
      const q = UI.questById(s, o.quest_id) || {};
      const title = q.kid_title || o.title || q.title || '';
      return `<button class="rcard ${o.quest_id === recId ? 'rec' : ''}" data-cmd="refusal_pick" data-payload="${UI.payload({ quest_id: o.quest_id })}">
        ${i === 0 ? '<span class="tab">제일 짧아</span>' : ''}
        <div class="head"><span class="ic">${UI.icon(UI.typeIcon(q.type), 24)}</span><span class="pts">${o.points != null ? o.points + '점' : ''}</span></div>
        <div class="t">${UI.esc(title)}</div>
        <div class="d">${o.est_min ? o.est_min + '분쯤 걸려' : '금방 끝나'}</div>
      </button>`;
    }).join('');
    const recQ = UI.questById(s, rec.quest_id) || {};
    const recTitle = recQ.kid_title || rec.title || recQ.title || '';
    const extra = UI.choiceButtons(s, { skipCmds: SKIP });
    const bar = `<span class="pause">${UI.icon('check', 24)}</span>
      <span class="txt">${UI.esc(recTitle)}부터 해볼까?${rec.est_min ? ` ${rec.est_min}분이면 끝나` : ''}</span>
      ${extra}
      ${rec.points != null ? `<span class="big-pts">${rec.points}점</span>` : ''}
      ${rec.quest_id ? `<button class="pill btn-primary" data-cmd="refusal_pick" data-payload="${UI.payload({ quest_id: rec.quest_id })}">이거 할래</button>` : ''}`;
    return shell(s, UI.face('worried', 'lg', 'question'), '같이 골라보자', '짧은 것부터 하면 금방 끝나. 내가 하나 골라봤어.',
      `<div class="rcards n${Math.min(opts.length, 4)}">${cards}</div>`, bar, 'mode-pick');
  }

  /* 스케치 07: 아주 조금만 (one / five_min / later) */
  const TINY_ICON = { one: null, five_min: 'timer', later: 'moon' };
  function tinyStartWords(type) {
    if (type === 'reading_quiz') return { verb: '풀면', btn: '1문제 시작' };
    if (type === 'toy_rescue') return { verb: '데려다주면', btn: '1마리 시작' };
    if (type === 'pack') return { verb: '넣으면', btn: '넣으러 가기' };
    return { verb: '하면', btn: '시작' };
  }
  function tinyMode(s, r) {
    const tn = r.tiny || {};
    const opts = tn.options || [];
    const q = UI.questById(s, tn.quest_id) || UI.activeQuest(s) || {};
    const cards = opts.map((o, i) => {
      const ic = TINY_ICON[o.id] ? UI.icon(TINY_ICON[o.id], 24) : '<b class="num">1</b>';
      const pts = o.points != null ? `<span class="pts">+${o.points}</span>`
        : o.id === 'later' ? '<span class="pts muted">나중에</span>' : '<span class="pts">한 만큼</span>';
      return `<button class="rcard ${i === 0 ? 'rec' : ''}" data-cmd="refusal_tiny" data-payload="${UI.payload({ option: o.id })}">
        ${i === 0 ? '<span class="tab">제일 쉬워</span>' : ''}
        <div class="head"><span class="ic">${ic}</span>${pts}</div>
        <div class="t">${UI.esc(o.label || '')}</div>
        <div class="d">${UI.esc(o.sub || '')}</div>
      </button>`;
    }).join('');
    const one = opts.find((o) => o.id === 'one') || opts[0] || {};
    const w = tinyStartWords(q.type);
    const p = one.points != null ? one.points : 10;
    const extra = UI.choiceButtons(s, { skipCmds: SKIP });
    const bar = `<span class="pause">${UI.icon('starFill', 24)}</span>
      <span class="txt">${UI.esc(one.label || '조금만')} ${w.verb} 바로 ${p}점!</span>
      ${extra}
      <span class="big-pts">+${p}</span>
      <button class="pill btn-primary" data-cmd="refusal_tiny" data-payload="${UI.payload({ option: one.id || 'one' })}">${w.btn}</button>`;
    return shell(s, UI.face('blush'), '그런 날도 있어', '그럼 아주 조금만 해볼까? 조금만 해도 점수 줄게.',
      `<div class="rcards n${Math.min(opts.length, 4)}">${cards}</div>`, bar, 'mode-tiny');
  }

  S.refusal = {
    render(s) {
      const r = s.refusal || {};
      const onBreak = s.phase === 'break';
      const says = (s.dialog && s.dialog.temi_says) || '';
      const extra = UI.choiceButtons(s, { skipCmds: SKIP });

      if (onBreak) {
        const later = r.break_kind === 'later';
        const ends = UI.parseTime(r.break_ends_at);
        const fallback = later ? '10:00' : '5:00';
        const bar = `<span class="pause">${UI.icon(later ? 'moon' : 'pause', 24)}</span>
          <span class="txt">${later ? '조금 있다가 다시 물어볼게' : '쉬는 시간이야. 타이머가 끝나면 다시 시작할게'}</span>
          ${extra}
          <span class="time" data-countdown="${ends || ''}" data-fallback="${fallback}" data-break-ends="${ends || ''}">${ends ? '' : fallback}</span>
          <button class="pill btn-primary" data-cmd="break_done" data-payload="{}">${later ? '지금 할래' : '다 쉬었어'}</button>`;
        return later
          ? shell(s, UI.face('happy'), '나중에 하자', says || '알겠어, 10분 뒤에 다시 물어볼게', '', bar, 'on-break')
          : shell(s, UI.face('sleepy'), '잠깐 쉬자', says || '쉬고 나서 다시 같이 해 보자', '', bar, 'on-break');
      }
      if (r.mode === 'pick') return pickMode(s, r);
      if (r.mode === 'tiny') return tinyMode(s, r);

      const sub = !extra && says && !/하기 싫어\?/.test(says) ? says : '괜찮아, 이유를 알려 줄래? 말로 해도 돼';
      const reasons = REASONS.map((x) => `<button class="${r.last_reason === x.id ? 'active' : ''}" data-cmd="refusal_reason" data-payload="${UI.payload({ reason: x.id })}">${UI.icon(x.icon, 26)}<span>${x.label}</span></button>`).join('');
      const bar = extra
        ? `<span class="pause">${UI.icon('chat', 24)}</span><span class="txt">${UI.esc(says || '어떻게 할까?')}</span>${extra}`
        : `<span class="pause">${UI.icon('pause', 24)}</span><span class="txt">피곤하면 5분 쉬고 할까?</span>
           <span class="time">5:00</span>
           <button class="pill btn-primary" data-cmd="refusal_reason" data-payload="${UI.payload({ reason: 'tired' })}">쉬는 시간</button>`;
      return shell(s, UI.face('worried'), '오늘은 하기 싫어?', sub, `<div class="reasons">${reasons}</div>`, bar, '');
    },
  };
})(window.TemiScreens, window.TemiUI);
