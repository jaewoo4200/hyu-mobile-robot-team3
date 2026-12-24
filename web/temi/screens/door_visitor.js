/* 현관 확인(overlay=door_visitor) · 엄마 귀가(phase=parent_home) — 2026-12-18 사용자 결정, 팀 확정 전 반영안.
 * 서버 safety.visitor.step (going|asking|waiting|alert) 마다 제목만 바꾸고, 말은 dialog.temi_says 를 그대로 보인다.
 * 버튼은 없다 — 아이는 말로("엄마 왔어"), 부모는 부모 앱으로 답한다. 모양은 있는 class(.hold·.clear)만 쓴다(새 CSS 없음).
 * 옛 웹뷰 규칙(Chrome 51): ?.·??·객체 spread·async·grid·inset 을 쓰지 않는다. */
(function (S, UI) {
  const STEP_TITLE = {
    going: '누가 왔는지 보고 올게',
    asking: '누구세요?',
    waiting: '엄마한테 확인하는 중',
    alert: '어른이 올 때까지 같이 있자',
  };
  S.door_visitor = {
    render(s) {
      const v = (s.safety && s.safety.visitor) || {};
      const says = (s.dialog && s.dialog.temi_says) || '';
      const alert = v.step === 'alert';
      const foot = alert ? '엄마한테 알렸어 · 문 쪽으로 가지 마' : '엄마 앱으로 확인하고 있어';
      return {
        theme: 'gray', title: '', clock: false, score: false, noChrome: true, choices: false,
        html: `<div class="hold">
          ${UI.face(alert ? 'worried' : 'wide', 'none')}
          <div class="bubble"><div class="l1">${UI.esc(STEP_TITLE[v.step] || '현관문이 열렸어')}</div><div class="sub">${UI.esc(says)}</div></div>
          <div class="safe">${UI.icon('shield', 20)} ${UI.esc(foot)}</div>
        </div>`,
      };
    },
  };

  S.parent_home = {
    render(s) {
      const sc = s.score || {};
      const done = (s.quests || []).filter((q) => q.status === 'done' || q.status === 'partial').length;
      return {
        theme: 'warm', title: '', clock: true, score: false, choices: false,
        html: `<div class="clear plain">
          ${UI.face('happy', 'md')}
          <h1>다녀오셨어요!</h1>
          <div class="score">오늘의 점수 <b>${UI.esc(sc.today || 0)}점</b> · 끝낸 퀘스트 ${UI.esc(done)}개</div>
        </div>`,
      };
    },
  };
})(window.TemiScreens, window.TemiUI);
