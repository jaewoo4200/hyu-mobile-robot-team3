/*
 * 하원 퀘스트 Temi · 공통 WebSocket 클라이언트
 * 사용법:
 *   const client = TemiQuestClient.connect({ role: 'temi' });   // role: temi | parent | sim | caller
 *   client.onState(state => render(state));                      // 서버가 보내는 전체 상태 스냅샷
 *   client.onEvent(ev => { if (ev.kind === 'say') speak(ev.text) });
 *   client.cmd('set_mood', { mood: 'tired' });                   // 명령 전송 (SPEC.md 5절)
 * 서버 메시지: {type:'state', state} | {type:'event', event} | {type:'robot', action, ...} | {type:'clock', now, now_iso, day} | {type:'ack', name, ok, error?}
 *   clock: 분이 바뀔 때만 오는 가벼운 시각 알림 (전체 state 는 바뀐 게 있을 때만 온다) → client.onClock(c => …)
 * 클라이언트 메시지: {type:'cmd', name, payload}
 */
(function (global) {
  function connect(opts) {
    const role = (opts && opts.role) || 'temi';
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    const base = (opts && opts.url) || `${proto}://${location.host}/ws?role=${encodeURIComponent(role)}`;
    const stateHandlers = [], eventHandlers = [], robotHandlers = [], statusHandlers = [], clockHandlers = [];
    let ws = null, closedByUser = false, retry = 0, lastState = null;

    function emitStatus(s) { statusHandlers.forEach(h => { try { h(s); } catch (e) { console.error(e); } }); }
    function open() {
      ws = new WebSocket(base);
      ws.onopen = () => { retry = 0; emitStatus('connected'); };
      ws.onclose = () => {
        emitStatus('disconnected');
        if (closedByUser) return;
        const delay = Math.min(8000, 500 * Math.pow(2, retry++));
        setTimeout(open, delay);
      };
      ws.onerror = () => { /* onclose follows */ };
      ws.onmessage = (m) => {
        let msg; try { msg = JSON.parse(m.data); } catch (e) { return; }
        if (msg.type === 'state') { lastState = msg.state; stateHandlers.forEach(h => h(msg.state)); }
        else if (msg.type === 'event') { eventHandlers.forEach(h => h(msg.event)); }
        else if (msg.type === 'robot') { robotHandlers.forEach(h => h(msg)); }
        else if (msg.type === 'clock') {
          /* 2026-11-10 실기기: 이 메시지를 버려서 상태 변화가 없으면 화면 시계가 멈춰 있었다 */
          if (lastState) { lastState.now = msg.now; if (msg.now_iso) lastState.now_iso = msg.now_iso; if (msg.day) lastState.day = msg.day; }
          clockHandlers.forEach(h => { try { h(msg); } catch (e) { console.error(e); } });
        }
      };
    }
    open();
    return {
      role,
      onState(h) { stateHandlers.push(h); if (lastState) h(lastState); return this; },
      onEvent(h) { eventHandlers.push(h); return this; },
      onRobot(h) { robotHandlers.push(h); return this; },
      onStatus(h) { statusHandlers.push(h); return this; },
      onClock(h) { clockHandlers.push(h); return this; },
      cmd(name, payload) {
        const msg = JSON.stringify({ type: 'cmd', name, payload: payload || {}, role });
        if (ws && ws.readyState === WebSocket.OPEN) ws.send(msg);
        else fetch('/api/cmd', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ role, name, payload: payload || {} }) }).catch(() => {});
        return this;
      },
      get state() { return lastState; },
      close() { closedByUser = true; if (ws) ws.close(); },
    };
  }
  global.TemiQuestClient = { connect };
})(window);
