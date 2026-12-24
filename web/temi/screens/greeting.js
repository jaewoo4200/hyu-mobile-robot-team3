/* ② 귀가 맞이: 인사 + 기분 버튼 6개(3×2, SPEC 10.2) → cmd set_mood */
(function (S, UI) {
  const MOODS = [
    { id: 'good', label: '좋아' },
    { id: 'soso', label: '그냥 그래' },
    { id: 'tired', label: '피곤해' },
    { id: 'hungry', label: '배고파' },
    { id: 'upset', label: '속상해' },
    { id: 'annoyed', label: '짜증나' },
  ];
  S.greeting = {
    render(s) {
      const name = (s.child && s.child.name) || '친구';
      const pending = (s.quests || []).filter((q) => q.status !== 'done').length;
      const goal = (s.score && s.score.goal) || 60;
      const reward = (s.score && s.score.reward) || '보상';
      const says = (s.dialog && s.dialog.temi_says) || `어서 와, ${name}야!`;
      const first = says.split(/[!?]/)[0] + (says.indexOf('!') >= 0 ? '!' : '');
      const moods = MOODS.map((m) => `
        <button class="mood-btn ${s.mood === m.id ? 'active' : ''}" data-cmd="set_mood" data-payload="${UI.payload({ mood: m.id })}">
          ${UI.face(UI.MOOD_FACE[m.id], 'sm')}<span>${m.label}</span>
        </button>`).join('');
      const extra = UI.choiceButtons(s, { skipCmds: ['set_mood'] });
      return {
        theme: 'warm', title: '', clock: true, weather: true, score: false, choices: false,
        html: `<div class="greeting">
          <div class="top">
            ${UI.face('happy')}
            <div class="right">
              <div class="bubble"><div class="l1">${UI.esc(first)}</div><div class="l2">오늘 기분은 어때?</div></div>
              <div class="moods">${moods}</div>
            </div>
          </div>
          <div class="info">
            <span class="star">${UI.icon('starFill', 26)}</span>
            <span>오늘 퀘스트 <b>${pending}개</b> · 목표 <b>${goal}점</b></span>
            ${extra || `<span class="right-note">${goal}점이면 ${UI.esc(reward)}!</span>`}
          </div>
        </div>`,
      };
    },
  };
})(window.TemiScreens, window.TemiUI);
