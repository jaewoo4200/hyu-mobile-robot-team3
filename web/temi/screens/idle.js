/* ① 대기 화면: 검은 배경, 흰 눈 두 개(큰 눈동자 + 하이라이트, 3~5초 간격 깜빡임), 좌상단 시각, 하단 안내 */
(function (S, UI) {
  S.idle = {
    render(s) {
      return {
        theme: 'dark', title: '', clock: true, weather: true, score: false, choices: false,
        html: `<div class="idle">
          <div class="eyes" id="idle-eyes"><div class="eye"><i class="pupil"></i></div><div class="eye"><i class="pupil"></i></div></div>
          <div class="hint">가까이 오면 미션을 보여 줄게!</div>
          ${UI.choiceButtons(s, { cls: 'idle-choices' })}
        </div>`,
      };
    },
    mount(el, state, ctx) {
      // 깜빡임: 3~5초 무작위 간격, 화면이 바뀌면 ctx.timers 가 정리한다.
      const eyes = el.querySelector('#idle-eyes');
      const schedule = () => ctx.timers.push(setTimeout(() => {
        if (!eyes.isConnected) return;
        eyes.classList.add('blink');
        ctx.timers.push(setTimeout(() => { eyes.classList.remove('blink'); schedule(); }, 180));
      }, 3000 + Math.random() * 2000));
      schedule();
    },
  };

  /* 대기 중에 사람이 보이면 (presence.js): 오늘 미션을 보여 주기만 한다 — 누르는 버튼은 없다(시작은 현관문 귀가 맞이). */
  S.mission_preview = {
    render(s) {
      const quests = s.quests || [];
      const n = quests.length;
      const cards = quests.map((q) => `<div class="qcard type-${UI.esc(q.type)}">
          <div class="icon">${UI.icon(UI.typeIcon(q.type), n >= 4 ? 30 : 44)}</div>
          <div class="title">${UI.esc(UI.kidTitle(q))}</div>
          <div class="sub">${UI.esc(q.subtitle || '')}</div>
          <div class="badges"><span class="badge-points">+${UI.esc(q.points || 0)}점</span></div>
        </div>`).join('');
      return {
        theme: 'warm', title: '오늘의 미션', clock: true, weather: true, score: true, choices: false,
        html: `<div class="qsel">
          <h1>오늘은 이런 미션이 있어!</h1>
          <div class="cards n${Math.min(n, 6)}${n >= 4 ? ' compact' : ''}">${cards}</div>
          <div class="bottom"><div class="temi-line txt">${UI.face('neutral', 'sm')}<span class="txt">준비되면 같이 시작하자!</span></div></div>
        </div>`,
      };
    },
  };
})(window.TemiScreens, window.TemiUI);
