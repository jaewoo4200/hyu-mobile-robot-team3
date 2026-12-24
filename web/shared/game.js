/* 가위바위보·묵찌빠 표시 글자 (SPEC 19.2·19.7). Temi 화면 게임 카드(temi/game_card.js)와 시뮬레이터 상태 줄이 같이 쓴다.
 * 판정은 서버 몫이다 — 여기서는 서버 상태 game 을 글자로만 바꾼다. 잘못된 값(모르는 손·결과)은 그 판이 없는 것처럼 다룬다.
 * game = null | {kind:"rps"|"mjb", stage:"ready"|"over", round, score:{child,temi}, last:{child,temi,result}|null, attacker, idle_since}
 * Temi 의 다음 손은 서버가 공개하지 않는다. 공개된 손은 last.temi 뿐이고, 이 파일도 그것만 읽는다.
 * 다음 판을 불렀는지(called)는 서버가 싣지 않아 화면이 정한다 — 아래 nextSeen·called 설명.
 * 옛 웹뷰(Chrome 51) 규칙: ?.·??·객체 spread·async 를 쓰지 않는다. */
(function (global) {
  const HANDS = {
    rock: { emoji: '✊', word: '바위' },
    scissors: { emoji: '✌️', word: '가위' },   // FE0F: 글자 모양이 아니라 그림문자로 그리게
    paper: { emoji: '✋', word: '보' },
  };
  const KINDS = { rps: '가위바위보', mjb: '묵찌빠' };
  const TEMI = 'Temi';
  const own = (o, k) => typeof k === 'string' && Object.prototype.hasOwnProperty.call(o, k);

  function hand(h) { return own(HANDS, h) ? { emoji: HANDS[h].emoji, word: HANDS[h].word } : null; }
  function isGame(g) { return !!g && typeof g === 'object' && own(KINDS, g.kind); }
  function count(v) { const n = Number(v); return isFinite(n) && n > 0 ? Math.floor(n) : 0; }
  function score(g) { const s = (g && g.score) || {}; return { child: count(s.child), temi: count(s.temi) }; }
  function side(v) { return v === 'child' || v === 'temi' ? v : null; }
  /* 묵찌빠에서만 공격한 쪽이 있다 */
  function attacker(g) { return isGame(g) && g.kind === 'mjb' ? side(g.attacker) : null; }
  /* 마지막 판: 두 손과 결과가 모두 알맞을 때만 */
  function last(g) {
    const l = g && g.last;
    if (!l || typeof l !== 'object' || !hand(l.child) || !hand(l.temi)) return null;
    if (l.result !== 'draw' && !side(l.result)) return null;
    return { child: l.child, temi: l.temi, result: l.result };
  }
  /* 묵찌빠 공격 라운드에서 같은 손 → 공격한 쪽 승리(새 판). 다른 손 → 그 판을 이긴 쪽이 공격 (SPEC 19.4) */
  function mjbWin(l) { return !!l && l.result !== 'draw' && l.child === l.temi; }
  const attackText = (who, name) => (who === 'temi' ? '이제 내가 공격!' : `이제 ${name} 공격!`);

  /* 다음 판을 불렀는가 (SPEC 19.7 "Temi 손은 공개 전엔 ?"). 서버는 stage 를 늘 "ready"로 두므로 화면이 정한다.
   * - 묵찌빠 비김·공격 전환: 결과 말이 곧바로 다음 판을 부른다("… 이제 내가 공격! 묵, 찌, 빠!", "… 비겼다! 다시, 가위, 바위, 보!").
   * - 그 밖("한 판 더?"로 끝나는 결과): 그 결과를 처음 본 뒤 아이가 다시 말하면(dialog.turn 이 오르면) 다음 판이다
   *   ("응" → "좋아! 가위, 바위, 보!", 다른 말을 해도 게임은 다음 손을 기다린다).
   * seen = 이 판 결과를 처음 본 때 {key, turn}. 처음 받은 상태가 이미 다음 판이면 알 수 없어 결과를 보인다(예전과 같음). */
  function roundKey(g) {
    const l = last(g);
    if (!isGame(g) || !l) return '';
    const sc = score(g);
    return [g.kind, count(g.round), sc.child, sc.temi, l.child, l.temi, l.result].join('|');
  }
  /* 새 seen 을 돌려준다(prev 를 고치지 않는다). 판이 없거나 바뀌었거나 turn 이 줄었으면(서버를 다시 켬) 지금 turn 으로 */
  function nextSeen(prev, g, turn) {
    const key = roundKey(g), t = count(turn);
    if (!key) return null;
    return prev && prev.key === key && prev.turn <= t ? prev : { key: key, turn: t };
  }
  function called(g, seen, turn) {
    const l = last(g);
    if (!isGame(g) || !l) return false;
    if (g.kind === 'mjb' && !mjbWin(l)) return true;
    return !!seen && seen.key === roundKey(g) && count(turn) > seen.turn;
  }
  /* 다음 판을 부른 뒤 카드 가운데 작은 줄: 왼쪽 아이 손 vs 오른쪽 Temi 손 */
  function prevText(g) {
    const l = last(g);
    return l ? `지난 판: ${HANDS[l.child].word} vs ${HANDS[l.temi].word}` : '';
  }

  /* 카드 아래 결과 줄. Temi 가 말하는 쪽이라 Temi 는 "나". isCalled: 다음 판을 불렀다 → 다음 손을 기다리는 글자 */
  function resultText(g, name, isCalled) {
    if (!isGame(g)) return '';
    if (g.stage === 'over') return '게임 끝!';
    const l = last(g);
    if (g.kind === 'mjb') {
      if (l && l.result === 'draw') return '비겼다! 다시!';
      if (!l || isCalled) { const a = attacker(g); return a ? attackText(a, name) : '공격 정하기!'; }
      if (mjbWin(l)) return l.result === 'temi' ? '묵찌빠! 내가 이겼다!' : `묵찌빠! ${name} 승리!`;
      return attackText(l.result, name);
    }
    if (!l || isCalled) return '하나, 둘, 셋!';
    if (l.result === 'draw') return '비겼다!';
    return l.result === 'temi' ? '내가 이겼다!' : `${name} 승리!`;
  }

  /* 가위바위보는 "N판". 묵찌빠는 판 수를 쓰지 않는다 — round 가 공격 정하기·비김까지 세서 "4판 0 : 1"처럼 헷갈린다(점수가 이긴 판 수) */
  function title(g) {
    const r = g.kind === 'mjb' ? 0 : count(g.round);
    return KINDS[g.kind] + (r ? ` ${r}판` : '');
  }

  /* 시뮬레이터 한 줄: 종류·판·점수·(묵찌빠 공격)·마지막 판 */
  function summary(g, name) {
    if (!isGame(g)) return '-';
    const sc = score(g), l = last(g), a = attacker(g);
    const who = (s) => (s === 'temi' ? TEMI : name);
    const parts = [title(g), `${name} ${sc.child} : ${sc.temi} ${TEMI}`];
    if (g.kind === 'mjb') parts.push(a ? `공격 ${who(a)}` : '공격 정하는 중');
    parts.push(l ? `마지막 ${name} ${HANDS[l.child].word} / ${TEMI} ${HANDS[l.temi].word} → ${l.result === 'draw' ? '비김' : who(l.result) + ' 승'}` : '마지막 없음');
    if (g.stage === 'over') parts.push('끝');
    return parts.join(' · ');
  }

  global.TemiGame = { HANDS, KINDS, TEMI, hand, isGame, score, attacker, last, mjbWin, nextSeen, called, prevText, resultText, title, summary };
})(window);
