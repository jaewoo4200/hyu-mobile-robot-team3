/* 챙기기 퀘스트 진행 (phase=quest_running & active quest type=pack, SPEC 10.3)
 * "⟨이름⟩을 가방에 넣어 줘!" + [가방에 넣었어] → pack_done {}. 확인 수단이 없어 아이 자기 보고로 끝난다. */
(function (S, UI) {
  function itemName(s, q) {
    const items = (s.supplies && s.supplies.items) || [];
    const it = q.item_id ? items.find((x) => x.id === q.item_id) : null;
    if (it && it.name) return it.name;
    return String(q.title || '').replace(/\s*가방에\s*넣기\s*$/, '') || '준비물';
  }
  S.pack = {
    render(s, ctx) {
      const q = UI.activeQuest(s) || {};
      const name = itemName(s, q);
      const school = UI.schoolWord(s);
      const says = (s.dialog && s.dialog.temi_says) || '';
      const listening = (s.dialog && s.dialog.listening) || ctx.listening;
      const extra = UI.choiceButtons(s, { skipCmds: ['pack_done'] });
      const date = (s.supplies && s.supplies.date_label) ? ` · ${UI.esc(s.supplies.date_label)}` : '';
      return {
        theme: 'warm', title: UI.kidTitle(q) || '챙기기', clock: true, score: true, choices: false,
        html: `<div class="pack">
          <div class="top">
            ${UI.face('happy')}
            <div class="bubble"><div class="l1">${UI.esc(UI.josa(name, '을', '를'))}</div><div class="l2">가방에 넣어 줘!</div>
              <div class="sub">다 넣었으면 아래 버튼을 누르거나 "넣었어!"라고 말해 줘</div></div>
          </div>
          <div class="bag-row">
            <div class="bag-card">
              <span class="bag">${UI.icon('bag', 64)}</span>
              <div class="bt"><small>내일 ${school} 준비물${date}</small><b>${UI.esc(name)}</b></div>
              ${UI.miniChip(q)}
              <span class="big-pts">+${q.points || 10}점</span>
            </div>
          </div>
          <div class="bottom">
            <div class="temi-bubble">${UI.face('neutral', 'sm')}<span>${UI.esc(says || '가방에 넣고 알려 줘!')}</span></div>
            ${listening ? `<span class="listening">${UI.icon('mic', 20)} 듣고 있어요</span>` : ''}
            <span class="spacer"></span>
            ${extra}
            <button class="pill btn-primary" data-cmd="pack_done" data-payload="{}">${UI.icon('check', 26)} 가방에 넣었어</button>
          </div>
        </div>`,
      };
    },
  };
})(window.TemiScreens, window.TemiUI);
