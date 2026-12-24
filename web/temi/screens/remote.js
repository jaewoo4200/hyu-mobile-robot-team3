/* ⑩ 원격 연결 중 기본 화면(overlay=remote): 큰 얼굴. 배너·작은 창은 app.js 가 robot.remote_connected 로 모든 화면 위에 띄운다. */
(function (S, UI) {
  S.remote = {
    render(s) {
      return {
        theme: 'warm', title: '', clock: false, score: false, noChrome: true, choices: false,
        html: `<div class="remote-face">
          ${UI.face('wide', 'none')}
          ${UI.choiceButtons(s, { cls: 'remote-choices' })}
          <div class="note">이 배너는 연결이 끝날 때까지 모든 화면 위에 떠 있어요</div>
        </div>`,
      };
    },
  };
})(window.TemiScreens, window.TemiUI);
