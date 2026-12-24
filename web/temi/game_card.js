/* 가위바위보·묵찌빠 게임 카드 (SPEC 19.7). app.js 가 대기·퀘스트 고르기·끝 화면에서 state.game 이 있을 때 #game-card 에 넣는다.
 * - 왼쪽 아이 손, 오른쪽 Temi 손: 큰 그림문자(✊ ✌️ ✋) + 글자(바위·가위·보). 판이 아직 없으면 두 쪽 모두 "?".
 *   Temi 의 다음 손은 서버가 내보내지 않는다(19.2) — 카드는 공개된 마지막 판(last)만 그리고 game 의 다른 값은 읽지 않는다.
 * - 다음 판을 부른 뒤(TemiGame.called: 아이가 다시 말함·묵찌빠 비김·공격 전환)에는 두 손을 다시 "?"로 두고 지난 판은 작은 줄로 —
 *   지난 판 손을 크게 두면 아이가 Temi 의 지금 손으로 읽는다. app.js 가 상태를 받을 때마다 seen(prev, state) 으로 기억을 새로 받아 넘긴다.
 * - 가운데: 종류·판, 점수(아이 : Temi), 결과 글자(TemiGame.resultText). 이긴 쪽은 강조(win), 묵찌빠는 공격한 쪽에 「공격」 표시(attack).
 * 문자열만 만든다(DOM 없음). 옛 웹뷰(Chrome 51) 규칙: ?.·??·객체 spread·async 를 쓰지 않는다. */
(function (global) {
  const UI = global.TemiUI, G = global.TemiGame;
  const DEFAULT_NAME = '친구';

  function handHtml(h) {
    const info = G.hand(h);
    if (!info) return '<div class="gc-hand unknown"><span class="gc-emoji">?</span><span class="gc-word"></span></div>';
    return `<div class="gc-hand shown"><span class="gc-emoji">${info.emoji}</span><span class="gc-word">${UI.esc(info.word)}</span></div>`;
  }

  function sideHtml(who, label, hand, opts) {
    const cls = `gc-side ${who}${opts.win ? ' win' : ''}${opts.attack ? ' attack' : ''}`;
    const tag = opts.attack ? ' <span class="gc-tag">공격</span>' : '';   // 이름 옆(줄 안)에: 긴 이름과 겹치지 않게
    return `<div class="${cls}"><div class="gc-who">${UI.esc(label)}${tag}</div>${handHtml(hand)}</div>`;
  }

  function turnOf(s) { return (s && s.dialog && s.dialog.turn) || 0; }

  /* 이 판 결과를 처음 본 때 — 새 값을 돌려준다(prev 를 고치지 않는다). 게임이 없으면 null */
  function seen(prev, s) {
    return G && typeof G.nextSeen === 'function' ? G.nextSeen(prev || null, s && s.game, turnOf(s)) : null;
  }

  function render(s, seenNow) {
    const g = s && s.game;
    if (!G || !UI || !G.isGame(g)) return '';
    const name = (s.child && s.child.name) || DEFAULT_NAME;
    const called = G.called(g, seenNow || null, turnOf(s));
    const shown = called ? null : G.last(g);
    const a = G.attacker(g);
    const sc = G.score(g);
    const won = shown && shown.result !== 'draw' ? shown.result : null;
    const prev = called ? `<div class="gc-prev">${UI.esc(G.prevText(g))}</div>` : '';
    const mid = `<div class="gc-mid"><div class="gc-title">${UI.esc(G.title(g))}</div>`
      + `<div class="gc-score"><b>${sc.child}</b><i>:</i><b>${sc.temi}</b></div>`
      + `<div class="gc-result">${UI.esc(G.resultText(g, name, called))}</div>${prev}</div>`;
    return sideHtml('child', name, shown ? shown.child : null, { win: won === 'child', attack: a === 'child' })
      + mid
      + sideHtml('temi', G.TEMI, shown ? shown.temi : null, { win: won === 'temi', attack: a === 'temi' });
  }

  global.TemiGameCard = { seen, render };
})(window);
