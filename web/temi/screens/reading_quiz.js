/* ⑤ 독서 퀴즈: 표지 확인 단계(실시간 카메라 미리보기 + 2.5초마다 자동 전송, SPEC 10.7) → 문제 n/3, 칭찬·맞장구 말풍선, 듣는 중 파형,
 * 힌트 보기(request_hint), 다시 읽기(reread_request / reread_done, 일반 크기 버튼). 힌트·다시 읽기는 quiz.questions 가 생긴 뒤에만 보인다.
 * 카메라 세션·자동 전송은 app.js 가 맡는다: 이 모듈은 render 결과에 camera:'cover' 를 넣고 [data-live-cam] 자리만 만든다.
 * 카메라로 확인하지 못하면(SPEC 4.4.4) 서버가 quiz.cover_ask 로 제목을 묻거나(title) 책 버튼·「그냥 시작」을 보낸다(buttons, dialog.choices).
 * ctx.camSource: 'pending' | 'local'(이 기기 getUserMedia) | 'server'(/api/camera/latest.jpg) | 'none', ctx.cover: {tries, exhausted} */
(function (S, UI) {
  function coverStage(s, ctx, q, quiz, title, says) {
    /* 자동 프레임 12장을 다 썼다: 이 기기가 센 것(ctx.cover) 또는 서버가 센 것(quiz.auto_done — Pi 웹캠 프레임) */
    const exhausted = !!((ctx.cover && ctx.cover.exhausted) || quiz.auto_done);
    const src = ctx.camSource || 'pending';
    const thinking = !!(s.dialog && s.dialog.thinking);
    const placeholder = `<div class="cover ${q.registered !== false ? 'known' : ''}">${UI.esc(title)}</div>`;
    let inner, status = '', actions = '';
    if (exhausted) {
      inner = `<div class="cam-off">${placeholder}</div>`;
      status = quiz.cover_ask ? '표지가 잘 안 보였어' : '책이 잘 안 보였어. 표지를 네모 안에 크게 보여줘';
      actions = `<button class="pill ${quiz.cover_ask ? 'btn-ghost small' : 'btn-primary'}" data-action="cover-retry">${UI.icon('refresh', 24)} 다시 보기</button>`;
    } else if (src === 'local' || src === 'server') {
      inner = `<div class="live-cam" data-live-cam="cover"></div>${thinking ? '<div class="cam-busy"><span class="spinner"></span> 확인하는 중…</div>' : ''}`;
      status = `<i class="rec-dot"></i>${src === 'local' ? '보고 있어 · 표지를 네모 안에 보여줘' : 'Temi 카메라로 보고 있어'}`;
      if (src === 'local') actions = `<button class="pill btn-ghost small" data-action="cover-shot">${UI.icon('camera', 20)} 지금 찍어 보내기</button>`;
    } else if (src === 'pending') {
      inner = '<div class="live-cam" data-live-cam="cover"></div><div class="cam-busy">카메라 켜는 중…</div>';
    } else {
      inner = `<div class="cam-off">${placeholder}</div>`;
      status = '';
      if (!quiz.cover_ask) actions = '<span class="nocam">이 기기에서는 카메라를 쓸 수 없어요 · sim 화면의 "책 보여주기"로 대신 보내 주세요</span>';
    }
    return {
      theme: 'warm', title: '독서 퀴즈 (표지 인식)', clock: true, score: true, choices: false,
      camera: exhausted ? null : 'cover', coverStage: true,
      html: `<div class="cover-stage">
        <div class="note">카메라가 켜지면<br>모든 화면 오른쪽 위에 항상 표시 ↗</div>
        <div class="frame ${!exhausted && (src === 'local' || src === 'server') ? 'live' : ''}">${inner}</div>
        <h2>${UI.esc(says || '책을 보여줘!')}</h2>
        <div class="cam-status">${status}</div>
        <div class="shot">${actions}${UI.choiceButtons(s, { skipCmds: ['book_cover'] })}</div>
      </div>`,
    };
  }

  /* 말·버튼으로 고른 책을 읽는 중(SPEC 4.4.3): 카메라·자동 전송을 쉬고 「다 읽었어!」 버튼만. 버튼은 quiz.reading_book 을 보고 그린다
   * (대화 한마디로 서버 dialog.choices 가 바뀌어도 사라지지 않게). coverStage:false 라 다 읽은 뒤 표지 자동 전송 횟수가 새로 시작된다. */
  function readingStage(s, title, says) {
    return {
      theme: 'warm', title: '독서 퀴즈 (책 읽는 중)', clock: true, score: true, choices: false,
      camera: null, coverStage: false,
      html: `<div class="cover-stage">
        <div class="frame"><div class="cam-off"><div class="cover known">${UI.esc(title)}</div></div></div>
        <h2>${UI.esc(says || '천천히 읽어 봐!')}</h2>
        <div class="cam-status">다 읽으면 아래 버튼을 누르거나 "다 읽었어"라고 말해 줘</div>
        <div class="shot"><button class="pill btn-primary" data-cmd="reading_done" data-payload="{}">${UI.icon('check', 24)} 다 읽었어!</button>${UI.choiceButtons(s, { skipCmds: ['book_cover', 'reading_done'] })}</div>
      </div>`,
    };
  }

  /* 4지선다·O/X 보기 (2026-12-18): 누르거나 소리 내어 읽으면 답. 이미 고른 오답(tried)은 흐리게 */
  function optionButtons(cur) {
    const ox = cur.kind === 'ox';
    const tried = cur.tried || [];
    return `<div class="opts ${ox ? 'ox' : 'four'}">${cur.options.map((label, i) => {
      const off = tried.indexOf(i) >= 0;
      const mark = ox ? '' : `<span class="num">${i + 1}</span>`;
      const text = ox ? `<b>${UI.esc(label)}</b><span>${i === 0 ? '맞아' : '틀려'}</span>` : `<span>${UI.esc(label)}</span>`;
      return `<button class="opt opt-${i}${off ? ' tried' : ''}" ${off ? 'disabled' : ''} data-cmd="quiz_answer" data-payload="${UI.payload({ option: i })}">${mark}${text}</button>`;
    }).join('')}</div>`;
  }

  S.reading_quiz = {
    render(s, ctx) {
      const q = UI.activeQuest(s) || {};
      const quiz = s.quiz || {};
      /* 책 고르는 중(SPEC 4.4.2): 표지 자리에 고를 책들을 함께 보인다. 버튼은 서버 dialog.choices(choose_book) */
      const choosing = quiz.choosing && quiz.choosing.length ? quiz.choosing : null;
      const title = choosing ? choosing.join(' · ') : (quiz.book_title || q.book_title || '');
      const says = (s.dialog && s.dialog.temi_says) || '';

      /* 표지 확인 전: 고른 책을 읽는 중이면 읽기 화면, 아니면 표지 단계 */
      if (!quiz.cover_verified && quiz.reading_book) return readingStage(s, title, says);
      if (!quiz.cover_verified) return coverStage(s, ctx, q, quiz, title, says);

      /* 문제 단계 */
      const qs = quiz.questions || [];
      const idx = quiz.idx || 0;
      const total = qs.length || 3;
      const cur = qs[idx] || {};
      const page = quiz.reread_requested && Number.isInteger(cur.page) && cur.page > 0 ? cur.page : null;
      const listening = !quiz.reread_requested && (quiz.listening || (s.dialog && s.dialog.listening) || ctx.listening);
      const prevOk = idx > 0 && quiz.correct >= idx;
      const prev = idx > 0 ? `<span class="prev ${prevOk ? 'ok' : ''}">${prevOk ? UI.icon('check', 18) + ' ' : ''}${idx}번 ${prevOk ? '정답 +10' : '지나감'}</span>` : '';
      const fb = quiz.last_feedback;
      const hintUsed = quiz.hint_used && quiz.hint_used[idx];
      /* Temi 가 한 말(칭찬·맞장구): 질문 문장은 카드에 이미 있으니 뺀다 */
      let line = says;
      const ask = cur.ask || cur.q;
      if (ask && line.indexOf(ask) >= 0) line = line.replace(ask, '');
      line = line.trim();
      if (line === (fb || '').trim()) line = '';
      const sayRow = line ? `<div class="says"><div class="temi-bubble">${UI.face('happy', 'sm')}<span>${UI.esc(line)}</span></div></div>` : '';
      let listen;
      if (listening) listen = `<div class="listen">${UI.icon('mic', 28)}<div class="wave"><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i></div><span>듣고 있어요…</span></div>`;
      else if (quiz.reread_requested) listen = `<div class="listen listen-off">${UI.icon('book', 28)}<span class="fb">다 읽으면 아래 버튼을 눌러 줘</span></div>`;
      else if (fb) listen = `<div class="listen listen-off">${UI.icon('chat', 28)}<span class="fb">${UI.esc(fb)}</span></div>`;
      else listen = `<div class="listen listen-off">${UI.icon('mic', 28)}<span class="fb">답을 말해 줘</span></div>`;

      /* 힌트·다시 읽기는 문제가 생긴 뒤에만 (LLM 이 문제를 만드는 동안 서버는 request_hint 를 거절한다) */
      const ready = qs.length > 0 && idx < qs.length;
      const opts = ready && !quiz.reread_requested && cur.options && cur.options.length ? optionButtons(cur) : '';
      let btns = '';
      if (quiz.reread_requested) btns = `<button class="primary" data-cmd="reread_done" data-payload="{}">${UI.icon('check', 22)} 다 읽었어!</button>`;
      else if (ready) {
        btns = `<button data-cmd="request_hint" data-payload="{}" ${hintUsed ? 'disabled' : ''}>${UI.icon('star', 22)} ${hintUsed ? '힌트를 썼어' : '힌트 보기'}</button>
           <button data-cmd="reread_request" data-payload="{}">${UI.icon('book', 22)} 그 부분만 다시 읽어볼까?</button>`;
      }
      const extra = UI.choiceButtons(s, { skipCmds: ['request_hint', 'reread_request', 'reread_done'] });
      const hintLine = !quiz.reread_requested && hintUsed && cur.hint && !fb ? `<div class="reread-note">힌트: ${UI.esc(cur.hint)}</div>` : '';

      return {
        theme: 'warm', title: `독서 퀴즈 『${title}』`, clock: true, score: true, choices: false,
        html: `<div class="quiz${opts ? ' has-opts' : ''}">
          <div class="left">
            <div class="bookcard">
              <div class="cover">${UI.esc(title)}${page ? '<strong class="reread-page">' + page + '쪽</strong>' : ''}</div>
              <span class="verified">${quiz.reread_requested ? '다시 읽기' : quiz.cover_how === 'skipped' ? '표지는 건너뛰었어' : '표지 확인 완료'}</span>
            </div>
            <div class="cap">${page ? '책 아래 숫자를 찾아봐!' : '"책을 보여줘!" 단계 완료'}</div>
          </div>
          <div class="right">
            <div class="meta"><span class="no">문제 ${Math.min(idx + 1, total)} / ${total}</span>${prev}${UI.miniChip(q)}</div>
            <div class="q">${UI.esc(ask || says || '문제를 준비하고 있어…')}</div>
            ${opts}
            ${sayRow}
            ${listen}
            ${btns ? `<div class="btns ${quiz.reread_requested ? 'single' : ''}">${btns}</div>` : ''}
            ${extra ? `<div class="quiz-choices">${extra}</div>` : ''}
            ${hintLine}
          </div>
        </div>`,
      };
    },
  };
})(window.TemiScreens, window.TemiUI);
