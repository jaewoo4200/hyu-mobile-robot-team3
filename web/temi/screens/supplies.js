/* 내일 준비물 (phase=supplies, SPEC 10.3, 스케치 01–04)
 * 단계 칩: ✓ 기분 — 내일 준비물 — 오늘 퀘스트
 * step ask      → 카드 3개: 말로 알려줄게(supplies_choose voice) / 알림장 보여줄게(supplies_choose photo + 카메라 → supplies_photo) / 내일은 없어(none)
 * step listen   → 파형 + "지우가 말한 거"(supplies.transcript) + [다 했어] → supplies_done_talking
 * step thinking → 정리 중
 * step check    → 준비물마다 [집에 있어]/[없어] → supply_answer {item_id, have}, [바꾸기] → have:null, 공지는 "엄마 아빠한테도 알려줄게"
 *                 모두 답하면 "챙기기 퀘스트 n개 추가, 엄마 아빠한테 부탁 m개!" + "+{10n}점" + [다음] → supplies_next */
(function (S, UI) {
  const PACK_POINTS = 10;

  function stepChips() {
    return `<div class="step-chips">
      <span class="chip done">${UI.icon('check', 16)} 기분</span><i></i>
      <span class="chip now">내일 준비물</span><i></i>
      <span class="chip">오늘 퀘스트</span>
    </div>`;
  }

  function escRe(t) { return t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }
  /* 아이가 한 말에서 준비물·공지 이름을 칠한다 (이름의 2글자 이상 낱말 단위) */
  function highlight(text, items) {
    const safe = UI.esc(text || '');
    const words = [];
    (items || []).forEach((it) => String(it.name || '').split(/\s+/).forEach((w) => {
      const ew = UI.esc(w);
      if (w.length >= 2 && w !== '오기' && w !== '가져오기' && safe.indexOf(ew) >= 0 && words.indexOf(ew) < 0) words.push(ew);
    }));
    if (!words.length) return safe;
    words.sort((a, b) => b.length - a.length);
    return safe.replace(new RegExp(words.map(escRe).join('|'), 'g'), (m) => `<mark>${m}</mark>`);
  }

  function heard(s, sp, items, live) {
    const name = (s.child && s.child.name) || '친구';
    const photo = sp.source === 'photo';
    const label = photo ? `${UI.icon('camera', 18)} 알림장에서 본 거` : `${UI.icon('mic', 18)} ${UI.esc(UI.josa(name, '이가', '가'))} 말한 거`;
    let body = sp.transcript ? highlight(sp.transcript, items) : '';
    if (!body && photo && items.length) body = items.map((it) => `<mark>${UI.esc(it.name)}</mark>`).join(', ');
    if (!body) body = `<span class="muted">${live ? '말하면 여기에 적어 줄게' : '아직 들은 게 없어'}</span>`;
    return `<div class="heard"><div class="cap">${label}</div><div class="txt"><span class="in">${body}${live ? '<i class="caret"></i>' : ''}</span></div></div>`;
  }

  function itemRow(it) {
    const notice = it.kind === 'notice';
    let act;
    if (notice) {
      act = it.acked
        ? `<span class="schip green">${UI.icon('check', 18)} 엄마 아빠가 확인했어</span>`
        : `<span class="schip blue">${UI.icon('send', 18)} 엄마 아빠한테도 알려줄게</span>`;
    } else if (it.parent_status === 'bought' || it.parent_status === 'had') {
      act = `<span class="schip green">${UI.icon('check', 18)} ${it.parent_status === 'bought' ? '엄마 아빠가 사 왔어' : '집에 있었대'}</span>`;
    } else if (it.status === 'have') {
      act = `<span class="schip orange">${UI.icon('check', 18)} 퀘스트에 넣었어 +${PACK_POINTS}</span>
        <button class="relink" data-cmd="supply_answer" data-payload="${UI.payload({ item_id: it.id, have: null })}">바꾸기</button>`;
    } else if (it.status === 'need') {
      act = `<span class="schip blue">${UI.icon('cart', 18)} 엄마 아빠한테 부탁했어</span>
        <button class="relink" data-cmd="supply_answer" data-payload="${UI.payload({ item_id: it.id, have: null })}">바꾸기</button>`;
    } else {
      act = `<button class="pill btn-primary yes" data-cmd="supply_answer" data-payload="${UI.payload({ item_id: it.id, have: true })}">집에 있어</button>
        <button class="pill no" data-cmd="supply_answer" data-payload="${UI.payload({ item_id: it.id, have: false })}">없어</button>`;
    }
    return `<div class="srow ${notice ? 'notice' : 'supply'}">
      <span class="sico">${UI.icon(notice ? 'speaker' : 'bag', 26)}</span>
      <div class="sname"><small>${notice ? '선생님 공지' : '준비물'}</small><b>${UI.esc(it.name)}</b>${it.detail ? `<em>${UI.esc(it.detail)}</em>` : ''}</div>
      <div class="sact">${act}</div>
    </div>`;
  }

  S.supplies = {
    render(s, ctx) {
      const sp = s.supplies || {};
      const step = sp.step || 'ask';
      const school = UI.schoolWord(s);
      const items = sp.items || [];
      const listening = (s.dialog && s.dialog.listening) || ctx.listening;
      const skip = ['supplies_choose', 'supplies_done_talking', 'supply_answer', 'supplies_next', 'supplies_photo'];
      const extra = UI.choiceButtons(s, { skipCmds: skip });
      let faceHtml, h, sub, main, left = '', bar;

      if (step === 'ask' || step === 'photo') {
        faceHtml = UI.face('dots');
        h = `내일 ${school}에 뭐 가져가?`;
        sub = '선생님이 준비물이나 알려준 거 있으면 나한테 말해줘';
        main = `<div class="opts">
          <button class="opt" data-cmd="supplies_choose" data-payload="${UI.payload({ how: 'voice' })}"><span class="oi">${UI.icon('mic', 34)}</span><b>말로 알려줄게</b><small>버튼 누르고<br>말하면 돼</small></button>
          <button class="opt" data-action="supplies-photo"><span class="oi">${UI.icon('camera', 34)}</span><b>알림장 보여줄게</b><small>카메라 앞에<br>펼쳐서 보여줘</small></button>
          <button class="opt" data-cmd="supplies_choose" data-payload="${UI.payload({ how: 'none' })}"><span class="oi gray">${UI.icon('ban', 34)}</span><b>내일은 없어</b><small>바로 퀘스트로<br>넘어갈게</small></button>
        </div>`;
        bar = `<span class="bi">${UI.icon('bag', 22)}</span><span class="txt">집에 있는 준비물은 <em>챙기기 퀘스트</em>로 넣어줄게</span>${extra}`;
        if (step === 'photo') bar += `<button class="pill btn-primary" data-action="supplies-photo">${UI.icon('camera', 22)} 사진 찍기</button>`;
      } else if (step === 'listen') {
        faceHtml = UI.face('dots', 'lg', 'sound');
        h = '듣고 있어';
        sub = '선생님이 뭐 가져오라고 했어?';
        left = heard(s, sp, items, true);
        const bars = [70, 82, 64, 52, 36, 26, 20, 26, 36, 52, 64, 82, 90, 82];
        main = `<div class="wavecard ${listening ? 'on' : ''}">${bars.map((v, i) => `<i style="height:${Math.round(v * 1.4)}px;animation-delay:${(i % 7) * 0.09}s"></i>`).join('')}</div>`;
        bar = `<span class="bi">${UI.icon('mic', 22)}</span><span class="txt">다 말했으면 <em>다 했어</em>를 눌러줘</span>${extra}
          <button class="pill btn-primary" data-cmd="supplies_done_talking" data-payload="{}">다 했어</button>`;
      } else if (step === 'thinking') {
        faceHtml = UI.face('dots');
        h = '잠깐만, 적고 있어';
        sub = '말해 준 걸 하나씩 정리하는 중이야';
        left = heard(s, sp, items, false);
        main = '<div class="thinkcard"><span class="spinner big"></span><span>준비물을 찾는 중…</span></div>';
        bar = `<span class="bi">${UI.icon('clock', 22)}</span><span class="txt">조금만 기다려 줘</span>${extra}`;
      } else if (step === 'skipped') {
        faceHtml = UI.face('happy');
        h = '알겠어!';
        sub = '그럼 바로 오늘 퀘스트 하러 가자';
        main = '';
        bar = `<span class="bi">${UI.icon('starFill', 22)}</span><span class="txt">오늘 퀘스트로 넘어갈게</span>${extra}`;
      } else {
        /* check / done */
        faceHtml = UI.face('happy');
        h = '이거 집에 있어?';
        sub = '있으면 퀘스트로 넣고, 없으면 엄마 아빠한테 부탁할게';
        left = heard(s, sp, items, false);
        const supplies = items.filter((it) => it.kind !== 'notice');
        const left_ = supplies.filter((it) => !it.status || it.status === 'unknown').length;
        const nHave = supplies.filter((it) => it.status === 'have').length;
        const nNeed = supplies.filter((it) => it.status === 'need').length;
        const n = items.length;
        main = n
          ? `<div class="srows ${n >= 5 ? 'tight' : n === 4 ? 'four' : ''}">${items.map(itemRow).join('')}</div>`
          : '<div class="thinkcard"><span>알려 준 준비물이 없어</span></div>';
        if (left_ > 0) {
          bar = `<span class="bi">${UI.icon('starFill', 22)}</span><span class="txt">남은 거 <em>${left_}개</em>, 집에 있는지 알려줘</span>${extra}
            <button class="pill btn-primary" disabled>다음</button>`;
        } else {
          const parts = [];
          if (nHave) parts.push(`챙기기 퀘스트 <em>${nHave}개</em> 추가`);
          if (nNeed) parts.push(`엄마 아빠한테 <em class="blue">부탁 ${nNeed}개</em>`);
          const txt = parts.length ? parts.join(', ') + '!' : (n ? '공지는 엄마 아빠한테도 알려줄게!' : '그럼 오늘 퀘스트 하러 가자!');
          bar = `<span class="bi">${UI.icon('starFill', 22)}</span><span class="txt">${txt}</span>${extra}
            ${nHave ? `<span class="big-pts">+${nHave * PACK_POINTS}점</span>` : ''}
            ${step === 'done' ? '' : '<button class="pill btn-primary" data-cmd="supplies_next" data-payload="{}">다음</button>'}`;
        }
      }
      const dateChip = sp.date_label ? `<span class="date">${UI.esc(sp.date_label)}</span>` : '';
      return {
        theme: 'warm', title: '', clock: true, score: false, choices: false,
        html: `<div class="supplies step-${UI.esc(step)}">
          ${stepChips()}
          <div class="cols">
            <div class="lcol">${faceHtml}${left}</div>
            <div class="rcol">
              <div class="head">${dateChip}<h1>${UI.esc(h)}</h1><p>${UI.esc(sub)}</p></div>
              ${main}
            </div>
          </div>
          <div class="sbar">${bar}</div>
        </div>`,
      };
    },
  };
})(window.TemiScreens, window.TemiUI);
