/* ③ 오늘의 퀘스트(순서 고르기): 카드 터치 → choose_quest, 모두 고르면 "시작" → start_quest, 제안 말풍선 → answer_suggestion
 * 카드가 3개면 한 줄, 4개 이상이면 두 줄(작은 카드)로 놓는다. 챙기기(pack) 퀘스트도 같은 카드로 보인다.
 * 퀘스트 제안(SPEC 16.2): dialog.pending_offer.kind 가 "quest" 면 그 퀘스트 카드 위쪽 가장자리에 작은 "추천" 표시를 단다
 * (고른 순서 동그라미·완료 표시는 카드 오른쪽 위라 겹치지 않는다). 대답 버튼(offer_answer 응, 그거 할래 / 다른 거 할래)은
 * 서버 dialog.choices 를 아래 줄에 그대로 그린다. 제안이 떠 있는 동안은 「시작」 버튼을 같이 띄우지 않는다 — 「시작」은 순서 1번을
 * 시작하므로 제안한 퀘스트와 다를 수 있다(카드를 누르면 서버가 제안을 지우고 「시작」이 다시 뜬다). */
(function (S, UI) {
  function isSelected(q) { return q.chosen === true || (q.chosen === undefined && q.order != null); }
  function defaultSub(q) {
    if (q.type === 'reading_quiz') return `『${q.book_title || ''}』을 읽고 퀴즈 3문제`;
    if (q.type === 'toy_rescue') return '친구 3마리를 상자에 데려다줘';
    if (q.type === 'pack') return '내일 가져갈 거 가방에 넣기';
    return '';
  }
  S.quest_select = {
    render(s, ctx) {
      const quests = (s.quests || []).slice().sort((a, b) => (a.order || 99) - (b.order || 99));
      const open = quests.filter((q) => q.status === 'pending' || q.status === 'active' || q.status === 'hold');
      const allChosen = open.length > 0 && open.every(isSelected);
      const chosenOrders = open.filter(isSelected).map((x) => x.order || 99);
      const first = open.find((q) => isSelected(q) && q.order === Math.min.apply(Math, chosenOrders)) || open[0];
      const n = quests.length;
      const compact = n >= 4;
      const offer = s.dialog && s.dialog.pending_offer;
      const offeredId = offer && offer.kind === 'quest' ? offer.quest_id : null;
      const offerOn = offeredId != null && open.some((q) => q.id === offeredId);
      const cards = quests.map((q) => {
        const done = q.status === 'done' || q.status === 'partial';
        const sel = !done && isSelected(q);
        const offered = !done && offeredId != null && q.id === offeredId;
        const right = done ? `<span class="state">${UI.icon('check', 20)} ${q.status === 'done' ? '완료' : '부분 완료'}</span>`
          : `<span class="order">${sel ? UI.esc(q.order || '✓') : ''}</span>`;
        const badges = [`<span class="badge-points">+${q.points || 0}점</span>`];
        if (q.est_min) badges.push(`<span class="badge-deadline est">${q.est_min}분쯤</span>`);
        if (q.deadline) badges.push(`<span class="badge-deadline">${UI.esc(q.deadline)} 마감</span>`);
        return `<button class="qcard ${sel ? 'selected' : ''} ${done ? 'done' : ''} ${offered ? 'offered' : ''} type-${UI.esc(q.type)}" ${done ? 'disabled' : ''} data-cmd="choose_quest" data-payload="${UI.payload({ quest_id: q.id })}">
          ${offered ? `<span class="offer-tag">${UI.icon('starFill', 18)} 추천</span>` : ''}
          <div class="icon">${UI.icon(UI.typeIcon(q.type), compact ? 30 : 44)}</div>${right}
          <div class="title">${UI.esc(UI.kidTitle(q))}</div>
          <div class="sub">${UI.esc(q.subtitle || defaultSub(q))}</div>
          <div class="badges">${badges.join('')}</div>
        </button>`;
      }).join('');

      const sug = s.refusal && s.refusal.pending_suggestion;
      const listening = (s.dialog && s.dialog.listening) || ctx.listening;
      const skip = ['choose_quest', 'start_quest'];
      if (sug) skip.push('answer_suggestion');
      const extra = UI.choiceButtons(s, { skipCmds: skip });
      let bottom;
      if (sug) {
        bottom = `<div class="temi-line txt">${UI.face('neutral', 'sm')}<span class="txt">${UI.esc(sug.text)}</span></div>
          <div class="actions">
            ${extra}
            <button class="pill btn-ghost" data-cmd="answer_suggestion" data-payload="${UI.payload({ accept: false })}">싫어</button>
            <button class="pill btn-primary" data-cmd="answer_suggestion" data-payload="${UI.payload({ accept: true })}">좋아</button>
          </div>`;
      } else {
        const says = (s.dialog && s.dialog.temi_says) || (allChosen ? '순서를 정했네! 시작할까?' : '카드를 누르거나 말로 알려 줘');
        bottom = `<div class="temi-line txt">${UI.face('neutral', 'sm')}<span class="txt">${UI.esc(says)}</span></div>
          <div class="actions">${extra}${allChosen && first && !offerOn ? `<button class="pill btn-primary" data-cmd="start_quest" data-payload="${UI.payload({ quest_id: first.id })}">시작</button>` : ''}</div>`;
      }
      return {
        theme: 'warm', title: '오늘의 퀘스트', clock: true, weather: true, score: true, choices: false,
        html: `<div class="qsel">
          <h1>뭐부터 할까? 카드를 누르거나 말로 알려 줘</h1>
          ${listening ? `<div class="listening">${UI.icon('mic', 20)} 듣고 있어요</div>` : ''}
          <div class="cards n${Math.min(n, 6)}${compact ? ' compact' : ''}">${cards}</div>
          <div class="bottom">${bottom}</div>
        </div>`,
      };
    },
  };
})(window.TemiScreens, window.TemiUI);
