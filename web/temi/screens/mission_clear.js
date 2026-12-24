/* ⑧ 미션 클리어 (SPEC 4.7·4.9). 문구는 서버 상태에서 바로 정한다:
 * - 보상 받음: score.reward_granted (reward_granted 이벤트는 app.js 가 ctx.rewardGranted 로 즉시 반영) → "게임 20분 받았어!"
 * - 엄마가 거절: 보상 승인 요청 status=declined → 스피너 없이 "오늘은 보상이 어렵대. 그래도 정말 잘했어!"
 * - 기다리는 중: pending/later → "엄마가 보상을 확인하고 있어"
 * - phase=done 인데 목표 미달: 축하·"목표 달성"·보상 줄 없이 "오늘 할 일 끝!" + 오늘 점수/목표
 * 서버 dialog.choices(cmd 가 붙은 것, 예: "남은 퀘스트 하기" → choose_quest)는 이 화면이 직접 그린다. */
(function (S, UI) {
  const COLORS = ['#FF7B10', '#FFB380', '#22C55E', '#FFD7B8', '#FF9A4D'];
  function confetti(n) {
    let out = '';
    for (let i = 0; i < n; i++) {
      const left = Math.round((i + 0.5) / n * 100);
      const delay = ((i * 7) % 30) / 10;
      out += `<span class="confetti" style="left:${left}%;top:-30px;background:${COLORS[i % COLORS.length]};animation-delay:-${delay}s;animation-duration:${2.6 + (i % 4) * 0.4}s;transform:rotate(${i * 37}deg)"></span>`;
    }
    return out;
  }
  S.mission_clear = {
    render(s, ctx) {
      const sc = s.score || {};
      const today = sc.today || 0, goal = sc.goal || 60;
      const goalMet = today >= goal;
      const approvals = (s.parent && s.parent.approvals) || [];
      const reward = approvals.find((a) => a.type === 'reward');
      const granted = !!sc.reward_granted || !!(ctx && ctx.rewardGranted);
      const choices = UI.choiceButtons(s, { cls: 'clear-choices' });
      const base = { theme: 'warm', title: '', clock: true, score: false, choices: false };

      /* 할 일은 다 했지만 목표 점수에는 못 미침: 축하·보상 문구 없이 */
      if (s.phase === 'done' && !goalMet) {
        return Object.assign(base, {
          html: `<div class="clear plain">
            ${UI.face('happy', 'md')}
            <h1>오늘 할 일 끝!</h1>
            <div class="score">오늘의 점수 <b>${today}점</b> / 목표 ${goal}점</div>
            ${choices}
          </div>`,
        });
      }

      const rewardName = sc.reward || '보상';
      let status = '';
      if (granted) status = `<div class="status granted">${UI.icon('check', 26)} ${UI.esc(rewardName)} 받았어!</div>`;
      else if (reward && reward.status === 'declined') status = '<div class="status">오늘은 보상이 어렵대. 그래도 정말 잘했어!</div>';
      else if (reward || s.phase === 'mission_clear') status = '<div class="status"><span class="spinner"></span> 엄마가 보상을 확인하고 있어</div>';
      return Object.assign(base, {
        html: `<div class="clear">${confetti(14)}
          ${UI.face('happy', 'md')}
          <h1>미션 클리어!</h1>
          <div class="score">오늘의 점수 <b>${today}점</b> · 목표 ${goal}점${goalMet ? ' 달성' : ''}</div>
          ${status}
          ${choices}
        </div>`,
      });
    },
  };
})(window.TemiScreens, window.TemiUI);
