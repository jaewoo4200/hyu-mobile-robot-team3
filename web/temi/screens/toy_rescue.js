/* ④ 장난감 구조대(아이용 "장난감 집에 데려다주기"): 친구 카드 3개, 남은 시간 링(toy_rescue.timer_ends_at), n/3 집에 왔어, 안내 박스, 말풍선,
 * "못 찾겠어" → give_up_toy(다 왔거나 관찰 중이면 숨김), 서버 선택지(시간 초과 "응, 여기까지 / 조금만 더" 등)는 하단 바에 함께 띄운다. 문구는 SPEC 10.6 쉬운 말. */
(function (S, UI) {
  const STATUS_LABEL = { waiting: '기다리는 중', rescued: '집에 왔어 +10', wrong_box: '다른 상자에 있어', on_floor: '바닥에 있어요', missing: '못 찾았어' };
  const BOX_NO = { box1: '1', box2: '2', box3: '3' };
  function observationText(ob) {
    if (!ob) return null;
    const step = ob.step === 'side' ? '옆에서' : '정면에서';
    if (ob.result === 'ok') return `${step} 확인했어. 바닥에 남은 친구가 없어!`;
    if (ob.result === 'occluded') return ob.step === 'front' ? '정면에서는 가려서 안 보여. 옆에서 같이 볼까?' : '옆에서도 잘 안 보여. 엄마에게 알려 둘게.';
    if (ob.result === 'floor_toys') return '바닥에 아직 친구가 남아 있어!';
    return `${step} 확인하는 중…`;
  }
  S.toy_rescue = {
    render(s) {
      const q = UI.activeQuest(s) || {};
      const toys = (s.toys || []).filter((t) => !q.toy_ids || q.toy_ids.indexOf(t.id) >= 0);
      const tr = s.toy_rescue || {};
      const rescued = tr.rescued != null ? tr.rescued : toys.filter((t) => t.status === 'rescued').length;
      const total = tr.total || toys.length || 3;
      const limit = q.time_limit_sec || 300;
      const ends = UI.parseTime(tr.timer_ends_at);
      const cards = toys.map((t) => {
        const st = t.status || 'waiting';
        let label = STATUS_LABEL[st] || st;
        if (st === 'wrong_box') label = `집은 ${BOX_NO[t.home_box] || ''}번 상자야`;
        return `<div class="toycard ${st}">
          <div class="ball">${UI.icon('bear', 86)}</div>
          <div class="name">${UI.esc(t.name)}</div>
          <div class="status">${st === 'rescued' ? UI.icon('check', 16) + ' ' : ''}${UI.esc(label)}</div>
        </div>`;
      }).join('');
      const obs = observationText(tr.observation);
      const moving = s.robot && s.robot.moving_to ? `Temi가 ${UI.locLabel(s.robot.moving_to)}(으)로 이동 중` : null;
      const info = obs || moving
        ? `<b>${UI.esc(obs || '')}</b><span>${UI.esc(moving || (tr.observation && tr.observation.step === 'side' ? '측면 관찰 중' : ''))}</span>`
        : '<b>상자에 넣으면</b><span>삐빅! +10점</span>';
      const says = (s.dialog && s.dialog.temi_says) || '친구들을 집에 데려다줘!';
      /* "못 찾겠어": 모두 집에 왔거나 Temi 가 관찰 중(observation.result 가 아직 없음)이면 숨긴다 (눌러도 거짓 사유로 partial 이 되므로) */
      const observing = !!(tr.observation && tr.observation.result == null);
      /* 대상: 같이 찾던 장난감 → 안내 중인 장난감 → 바닥 → 남은 장난감 (못 찾음·구조된 건 제외). 같이 찾는 중이면 "그래도 못 찾겠어"(confirm) — SPEC 11.5 */
      const helpId = tr.help && tr.help.toy_id, guideId = tr.guide && tr.guide.toy_id;
      const open = (t) => t && t.status !== 'rescued' && t.status !== 'missing';
      const byId = (id) => toys.find((t) => t.id === id);
      const giveUp = (rescued >= total || observing) ? null
        : ([byId(helpId), byId(guideId)].find(open) || toys.find((t) => t.status === 'on_floor') || toys.find(open) || null);
      const giveUpAgain = !!(giveUp && helpId === giveUp.id);
      const extra = UI.choiceButtons(s, { skipCmds: ['give_up_toy'] });
      const circ = 2 * Math.PI * 76;
      return {
        theme: 'warm', title: UI.kidTitle(q) || '장난감 구조대', clock: true, score: true, choices: false,
        html: `<div class="toy">
          <h1>장난감 친구들을 집에 데려다줘! ${UI.miniChip(q)}</h1>
          <div class="row">
            <div class="cards">${cards}</div>
            <div class="side">
              <div class="ring">
                <svg viewBox="0 0 176 176"><circle class="track" cx="88" cy="88" r="76"/><circle class="prog" cx="88" cy="88" r="76" stroke-dasharray="${circ}" stroke-dashoffset="0" data-ring="${ends || ''}" data-total="${limit}"/></svg>
                <div class="num"><b data-countdown="${ends || ''}" data-fallback="${UI.mmss(limit)}">${ends ? '' : UI.mmss(limit)}</b><span>남은 시간</span></div>
              </div>
              <div class="count">${rescued} / ${total} 집에 왔어</div>
              <div class="info">${info}</div>
            </div>
          </div>
          <div class="bottom${extra ? ' has-choices' : ''}">
            <div class="temi-bubble">${UI.face('neutral', 'sm')}<span>${UI.esc(says)}</span></div>
            <span class="spacer"></span>
            ${extra}
            ${giveUp ? `<button class="pill btn-ghost giveup" data-cmd="give_up_toy" data-payload="${UI.payload(giveUpAgain ? { toy_id: giveUp.id, confirm: true } : { toy_id: giveUp.id })}">${giveUpAgain ? '그래도 못 찾겠어' : '못 찾겠어'}</button>` : ''}
          </div>
        </div>`,
      };
    },
  };
})(window.TemiScreens, window.TemiUI);
