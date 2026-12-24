/* ⑨ 영상통화 (SPEC 10.5, 스케치 09–12): 엄마 → 아빠 → 영상 메시지.
 * - 왼쪽 아래 "안 받으면 이렇게 할게" 카드: call.chain / chain_idx / chain_log / status 로 줄마다 상태(거는 중 N초 / 안 받음 / 다음 / 마지막 / 지금)
 * - status 'message': 어두운 메시지 화면(타원 얼굴 안내) [안 남길래] → message_record cancel, [● 녹화 시작] → start
 * - call.recording 있음: 빨간 테두리, "● 0:02 / 0:30", 아이가 한 말(recording.text), [다시 찍기] reset, [보내기] send
 * - 프레임 안 카메라 미리보기는 app.js 의 실시간 카메라(camera:'message')가 [data-live-cam] 에 넣는다. 없으면 자리표시.
 * 통화는 Temi 가 거는 쪽이고 받는 것은 부모 앱의 call_answer(SPEC 5.2)이므로 "받기" 버튼은 상태 표시용(비활성)이다.
 * 체인을 모르는 서버(declined/missed/ended)에서는 예전 텍스트 메시지 입력(leave_message)을 dev 대체 경로로 남긴다.
 * 실제 영상통화(SPEC 15.7, call.native): dialing → "temi 앱으로 거는 중…" + 받기 자리에 "{who} 휴대폰 temi 앱에서 받으면 연결돼",
 *   connected(실제) → "Temi 통화 화면에서 이야기하는 중" + 끊기 안내(실제 통화는 Temi 통화 화면에서 끊는다, SDK 0.10.80 에 끊기 API 없음),
 *   부모가 시킨 통화·현관 경계 통화(call.by "parent"·"door_alert", SPEC 26)는 실제 통화만 한다 → "안 받으면 이렇게 할게" 순서 카드를 보이지 않고,
 *   Temi 앱이 걸고 있다고 알리기 전에는 "전화를 걸어 볼게"라고만 한다.
 *   failed → 작은 글씨 "실제 통화를 못 걸어서 연습 통화로 할게"(그 단계는 모의 흐름). native.attempt 가 지금 call.attempt 와 다르면 예전 통화로 보고 무시. */
(function (S, UI) {
  const STATUS_TEXT = { none: '영상통화 준비 중', ringing: '영상통화 거는 중…', connected: '통화 중', declined: '지금은 못 받는대', missed: '받지 않았어', ended: '통화가 끝났어' };

  function chainCard(s, c, ctx) {
    const second = (s.parent && s.parent.second_guardian) || '아빠';
    const chain = (c.chain && c.chain.length ? c.chain : ['엄마', second]);
    const idx = c.chain_idx || 0;
    const log = c.chain_log || [];
    const st = c.status || 'ringing';
    const isMsg = st === 'message';
    const rows = chain.map((who, i) => {
      const entry = log.filter((e) => e && e.who === who).pop();
      let cls = '', right = '';
      if (entry && entry.result === 'connected') { cls = 'done ok'; right = '<span class="r ok">연결됨</span>'; }
      else if (entry) { cls = 'done'; right = '<span class="r">안 받음</span>'; }
      else if (i === idx && !isMsg) {
        if (st === 'ringing') {
          cls = 'now';
          right = `<span class="r now">거는 중 <span data-secs="${ctx.ringSince || ''}">0초</span></span>`;
        } else if (st === 'connected') { cls = 'now ok'; right = '<span class="r ok">통화 중</span>'; }
        else { cls = 'done'; right = `<span class="r">${UI.esc(STATUS_TEXT[st] || '')}</span>`; }
      } else if (i < idx || isMsg) { cls = 'done'; right = '<span class="r">안 받음</span>'; }
      else right = '<span class="r">다음</span>';
      return `<div class="crow ${cls}"><span class="no">${i + 1}</span><b>${UI.esc(who)}</b>${right}</div>`;
    }).join('');
    const msgRow = `<div class="crow ${isMsg ? 'now' : ''}"><span class="no vid">${UI.icon('video', 16)}</span><b>영상 메시지</b><span class="r ${isMsg ? 'now' : ''}">${isMsg ? '지금' : '마지막'}</span></div>`;
    return `<div class="chain"><div class="cap">안 받으면 이렇게 할게</div>${rows}${msgRow}</div>`;
  }

  function avatar(who, connected, second) {
    const dad = who === '아빠' || (who && who === second && who !== '엄마');
    return `<div class="avatar ${dad ? 'dad' : 'mom'} ${connected ? '' : 'placeholder'}"><div class="hair"></div><div class="skin"></div><div class="body"></div></div>`;
  }

  function messageScreen(s, c, ctx) {
    const rec = c.recording;
    const max = (rec && rec.max_sec) || 30;
    const started = rec ? UI.parseTime(rec.started_at) : null;
    const said = rec && rec.text ? `<div class="said">“${UI.esc(rec.text)}”</div>` : '<div class="guide-txt">동그라미 안에 얼굴이 보이게 해줘</div>';
    const counter = rec ? `<div class="rec-counter"><i></i><span data-rec="${started || ''}" data-max="${max}">0:00</span> / ${UI.mmss(max)}</div>` : '';
    const buttons = rec
      ? `<button class="dark" data-cmd="message_record" data-payload="${UI.payload({ action: 'reset' })}">${UI.icon('refresh', 28)} 다시 찍기</button>
         <button class="send" data-cmd="message_record" data-payload="${UI.payload({ action: 'send' })}">${UI.icon('send', 28)} 보내기</button>`
      : `<button class="dark" data-cmd="message_record" data-payload="${UI.payload({ action: 'cancel' })}">안 남길래</button>
         <button class="rec" data-cmd="message_record" data-payload="${UI.payload({ action: 'start' })}"><i class="dot"></i> 녹화 시작</button>`;
    const camOn = ctx.camSource === 'local' || ctx.camSource === 'server';
    const extra = UI.choiceButtons(s, { skipCmds: ['message_record', 'end_call'], cls: 'call-choices' });
    return {
      theme: 'callmsg', title: '', clock: false, score: false, noChrome: true, choices: false, camera: 'message',
      html: `<div class="call msg">
        <div class="who"><b>영상 메시지 남기기</b><span>${rec ? '하고 싶은 말을 해봐. 다 했으면 보내기를 눌러줘' : '엄마 아빠 둘 다 안 받아서, 메시지로 남겨둘게'}</span></div>
        <div class="self">${UI.face('happy', 'none')}</div>
        <div class="msg-frame ${rec ? 'recording' : ''}">
          <div class="live-cam mirror" data-live-cam="message"></div>
          ${camOn ? '' : '<div class="cam-ph"></div>'}
          <div class="oval"></div>
          ${counter}
          ${said}
        </div>
        ${chainCard(s, c, ctx)}
        ${extra}
        <div class="ctl">${buttons}</div>
      </div>`,
    };
  }

  /* 지금 단계의 실제 통화 정보 (SPEC 15.3·15.4). attempt 가 다르면 예전 통화 → null */
  function nativeOf(c) {
    const n = c.native;
    if (!n || !n.state) return null;
    if (!n.incoming && n.attempt != null && c.attempt != null && n.attempt !== c.attempt) return null;
    return n;
  }

  S.call = {
    render(s, ctx) {
      const c = s.call || {};
      const st = c.status || 'ringing';
      const idx = c.chain_idx || 0;
      /* 지금 거는 사람이 바뀌면 "거는 중 N초" 를 0부터 센다 (서버에 울리기 시작 시각이 없어서 화면이 센다) */
      const ringKey = `${idx}|${st}|${c.with || ''}`;
      if (ctx.ringKey !== ringKey) { ctx.ringKey = ringKey; ctx.ringSince = Date.now(); }
      if (st === 'message') return messageScreen(s, c, ctx);

      const second = (s.parent && s.parent.second_guardian) || '아빠';
      const chain = (c.chain && c.chain.length ? c.chain : ['엄마', second]);
      const who = c.with || chain[idx] || '엄마';
      const started = st === 'connected' ? UI.parseTime(c.started_at) : null;
      const noAnswer = st === 'declined' || st === 'missed' || st === 'ended';
      const nat = nativeOf(c);
      const natDial = !!(nat && nat.state === 'dialing' && st === 'ringing');
      const natLive = !!(nat && nat.state === 'connected' && st === 'connected');
      const realOnly = c.by === 'parent' || c.by === 'door_alert';
      const asking = realOnly && st === 'ringing' && !natDial;      // 걸어 달라고 했지만 아직 걸렸는지 모름
      const natFailed = !!(nat && nat.state === 'failed' && (st === 'ringing' || st === 'connected'));
      let sub = STATUS_TEXT[st] || st;
      if (st === 'ringing' && idx >= 1) sub = `${chain[idx - 1] || '엄마'}가 안 받아서 ${who}에게 거는 중…`;
      if (natDial) sub = idx >= 1 ? `${chain[idx - 1] || '엄마'}가 안 받아서 ${who}에게 temi 앱으로 거는 중…` : 'temi 앱으로 거는 중…';
      if (asking) sub = '전화를 걸어 볼게…';
      if (natLive) sub = nat.incoming ? `${who}가 temi 앱으로 걸어 왔어 · Temi 통화 화면에서 이야기하는 중` : 'Temi 통화 화면에서 이야기하는 중';
      if (noAnswer && st !== 'ended') sub = `${who}가 ${STATUS_TEXT[st]}`;
      const natNote = natFailed ? '<div class="native-note">실제 통화를 못 걸어서 연습 통화로 할게</div>' : '';
      const stickers = (c.stickers || []).slice(-3).map((x) => `<span>${UI.esc(x.sticker || x)}</span>`).join(' ');
      const msgbox = ctx.leaveMessageOpen
        ? `<div class="msgbox"><b>${UI.esc(who)}에게 남길 말</b>
            <textarea id="leave-text" placeholder="예: 엄마 나 장난감 두 개 구했어!"></textarea>
            <div class="actions"><button class="pill btn-ghost" data-action="leave-cancel">취소</button><button class="pill btn-primary" data-action="leave-send">메시지 남기기</button></div>
          </div>`
        : '';
      const recorded = c.message_recorded ? `<div class="status-txt">메시지를 남겼어: "${UI.esc(c.message_recorded.text || c.message_recorded)}"</div>` : '';
      const extra = UI.choiceButtons(s, { skipCmds: ['end_call', 'message_record'], cls: 'call-choices' });
      return {
        theme: 'call', title: '', clock: false, score: false, noChrome: true, choices: false,
        html: `<div class="call">
          <div class="who"><b>${UI.esc(who)}</b><span>${UI.esc(sub)}${started ? ' · <span data-elapsed="' + started + '"></span>' : ''}</span></div>
          ${natNote}
          <div class="self">${UI.face('happy', 'none')}</div>
          ${stickers ? `<div class="status-txt">${stickers}</div>` : recorded}
          ${avatar(who, st === 'connected', second)}
          ${realOnly ? '' : chainCard(s, c, ctx)}
          ${extra}
          <div class="ctl">
            <button class="hang" data-cmd="end_call" data-payload="{}">${UI.icon('phoneOff', 30)} ${noAnswer || natLive ? '닫기' : '끊기'}</button>
            ${noAnswer ? `<button class="accept" data-action="leave-open">${UI.icon('video', 30)} 메시지 남기기</button>`
              : natDial ? `<div class="native-wait">${UI.icon('phone', 28)}<span><b>${UI.esc(who)}</b> 휴대폰 temi 앱에서 받으면 연결돼</span></div>`
              : asking ? `<div class="native-wait">${UI.icon('phone', 28)}<span><b>${UI.esc(who)}</b> 휴대폰 temi 앱으로 걸어 보는 중</span></div>`
              : natLive ? `<div class="native-wait">${UI.icon('video', 28)}<span>끊을 때는 Temi 통화 화면에서 끊어 줘</span></div>`
              : `<button class="accept" disabled>${UI.icon('phone', 30)} ${st === 'connected' ? '연결됨' : '받기'}</button>`}
          </div>
          ${msgbox}
        </div>`,
      };
    },
  };
})(window.TemiScreens, window.TemiUI);
