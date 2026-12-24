/* ⑪ 때림 대응(overlay=safety_hold) · ⑫ 위험 구역(overlay=danger_door) · ⑬ 안전 단어(overlay=emergency) */
(function (S, UI) {
  S.safety_hold = {
    render(s) {
      const sf = s.safety || {};
      const says = (s.dialog && s.dialog.temi_says) || '';
      const safe = sf.safety_mode;
      const choices = [
        { id: 'upset_quest', label: '퀘스트가 싫어서' },
        { id: 'playing', label: '장난이야' },
        { id: 'no', label: '아니야' },
      ].map((c) => `<button class="pill btn-ghost" data-cmd="impact_response" data-payload="${UI.payload({ choice: c.id })}">${c.label}</button>`).join('')
        + UI.choiceButtons(s, { skipCmds: ['impact_response'], cls: 'inline' });
      return {
        theme: 'gray', title: '', clock: false, score: false, noChrome: true, choices: false,
        html: `<div class="hold">
          ${UI.face('hurt', 'none')}
          <div class="bubble"><div class="l1">${UI.esc(safe ? '잠깐 멈출게' : '아야… 혹시 화났어?')}</div><div class="sub">${UI.esc(safe ? (says || '조금 있다가 다시 이야기하자') : '화났으면 말로 알려 줘. 내가 들을게')}</div></div>
          <div class="choices">${choices}</div>
          ${safe ? `<div class="safe">${UI.icon('shield', 20)} 안전 모드 · 잠깐 멈출게</div>` : `<div class="safe" style="background:var(--gray-200);color:var(--gray-700)">${UI.icon('shield', 20)} 한 걸음 물러났어</div>`}
        </div>`,
      };
    },
  };

  /* 문 열린 시각을 이 기기 시계 기준으로 (SPEC 13.2 걸린 시간). 기기 시계가 서버와 달라도 초가 크게 틀리지 않게
   * 처음 본 순간의 서버 경과(now_iso − started_at)를 빼서 기준을 잡는다. */
  let dangerKey = '', dangerSince = 0;
  function dangerStart(s, d) {
    if (!d || !d.started_at) return 0;
    if (dangerKey !== d.started_at) {
      const st = UI.parseTime(d.started_at), now = UI.parseTime(s.now_iso);
      const ago = st && now ? Math.max(0, now - st) : 0;
      dangerKey = d.started_at; dangerSince = Date.now() - ago;
    }
    return dangerSince;
  }

  S.danger_door = {
    render(s) {
      const c = s.call || {};
      const door = (s.parent && s.parent.settings && s.parent.settings.danger_door) || '주방 안전문';
      const chip = c.status === 'connected' ? '엄마와 통화 중' : c.status === 'ringing' ? '엄마에게 연결 중' : '엄마에게 알렸어';
      const second = (s.parent && s.parent.second_guardian) || '제2보호자';
      const d = (s.safety && s.safety.danger) || null;   // SPEC 13.1 (예전 서버는 없음 → 예전 문구)
      const out = !!(d && d.out_at);
      const closing = !!(d && d.closed_at);   // 문이 닫혀 2초 확인 중 (SPEC 13.3) — 닫힌 채면 곧 해제된다
      const since = dangerStart(s, d);
      const bubble = !d ? '<div class="l1">거기는 위험해,</div><div class="l2">이쪽으로 와줘!</div>'
        : closing ? '<div class="l1">고마워!</div><div class="l2 big">문이 닫혔어</div>'
          : out ? '<div class="l1">고마워!</div><div class="l2 big">문을 닫아 줘!</div>'
            : '<div class="l2 big">주방에서 나와 줘!</div>';
      const timer = d && !closing ? `<div class="danger-time">${UI.icon('clock', 24)} 문 열린 지 <b data-secs="${since || ''}">0초</b></div>` : '';
      const outBtn = d && !out && !closing ? `<button class="pill btn-primary danger-out" data-cmd="danger_out" data-payload="{}">${UI.icon('check', 30)} 나왔어</button>` : '';
      return {
        theme: 'danger', title: '', clock: false, score: false, noChrome: true, choices: false,
        html: `<div class="danger">
          <div class="danger-bar">${UI.icon('warn', 32)} ${UI.esc(door)}이 열렸어요<span class="chip">${UI.icon('wifi', 18)} ${chip}</span></div>
          <div class="top">
            ${UI.face('dizzy')}
            <div>
              <div class="bubble">${bubble}</div>
              ${out || closing ? '' : `<div class="arrow">${UI.icon('arrow', 36)} Temi 쪽으로</div>`}
              ${timer}
              ${outBtn}
              ${UI.choiceButtons(s, { cls: 'danger-choices' })}
            </div>
          </div>
          <div class="foot">Temi는 아이 쪽으로 다가가고, 부모 앱과 ${UI.esc(second)}에게 동시에 알림을 보냅니다.</div>
        </div>`,
      };
    },
  };

  /* 아이에게는 누구와 연결하는지(112·엄마) 말하지 않는다 (SPEC 4.8). 말은 server rules.py — 고치면 같이 고친다. */
  S.emergency = {
    render(s) {
      const em = (s.safety && s.safety.emergency) || {};
      const stage = em.stage || 1;
      const hits = (s.safety && s.safety.safety_word_hits) || [];
      const word = (s.parent && s.parent.settings && s.parent.settings.safety_word) || '살려주세요';
      const started = em.connected || stage >= 2 ? UI.parseTime(em.started_at) : null;
      const chips = `<span>${UI.icon('clock', 16)} "${UI.esc(word)}" ${Math.max(hits.length, 1)}번 들음</span><span>${UI.icon('check', 16)} 한 번 더 확인</span>
        <span class="${stage === 2 ? 'on' : ''}">${UI.icon('wifi', 16)} ${stage === 2 ? '연결됨' : stage === 3 ? '연결 실패' : '연결 중'}</span>`;
      let l1, l2, talk;
      if (stage >= 2 && stage !== 3) { l1 = '연결됐어.'; l2 = '내가 옆에 있을게.'; talk = `<div class="talk"><i></i>통화 중 · <span data-elapsed="${started || ''}">00:00</span></div>`; }
      else if (stage === 3) { l1 = '연결이 조금 늦네.'; l2 = '아빠한테도 문자를 보냈어.'; talk = `<div class="talk wait"><i></i>내가 옆에 있을게</div>`; }
      else { l1 = '도와줄 사람이랑 연결하고 있어.'; l2 = '조금만 기다려, 옆에 있을게.'; talk = `<div class="talk wait"><i></i>연결 중…</div>`; }
      return {
        theme: 'warm', title: '', clock: false, score: false, noChrome: true, choices: false,
        html: `<div class="emerg">
          <div class="chips">${chips}</div>
          <div class="top">${UI.face('wide')}<div class="right"><div class="bubble"><div class="l1">${l1}</div><div class="l2">${l2}</div></div>${talk}</div></div>
          ${stage >= 2 ? `<button class="end" data-cmd="end_emergency" data-payload="{}">${UI.icon('phoneOff', 30)} 통화 끝내기</button>` : ''}
        </div>`,
      };
    },
  };
})(window.TemiScreens, window.TemiUI);
