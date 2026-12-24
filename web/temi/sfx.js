/* 효과음 (SPEC 10.8): WebAudio 합성만 사용(파일 없음). TTS 와 겹치지 않게 짧고 작게.
 * window.TemiSfx.play('rescue'|'star'|'combo'|'clear')
 * - 자동재생 정책: 첫 pointerdown/touchstart/mousedown/keydown 에서 AudioContext 를 만들고 resume 한다. 그 전에는 소리를 내지 않는다.
 * - ?mute=1 이면 아무것도 하지 않는다. 오디오가 없거나 실패해도 예외를 밖으로 던지지 않는다. */
(function (global) {
  let muted = false;
  try { muted = /[?&]mute=1(&|$)/.test(global.location.search); } catch (e) { muted = false; }
  const AC = global.AudioContext || global.webkitAudioContext || null;
  let ac = null, master = null, unlocked = false;

  function getCtx() {
    if (muted || !AC) return null;
    if (!ac) {
      try {
        ac = new AC();
        master = ac.createGain();
        master.gain.value = 0.9;
        master.connect(ac.destination);
      } catch (e) { ac = null; master = null; }
    }
    return ac;
  }
  function unlock() {
    const a = getCtx();
    if (!a) return;
    try { if (a.state === 'suspended' && a.resume) a.resume(); } catch (e) { /* 무시 */ }
    if (unlocked) return;
    try {
      /* 무음 버퍼 1개 재생: iOS/구형 WebView 잠금 해제 */
      const b = a.createBuffer(1, 1, 22050);
      const src = a.createBufferSource();
      src.buffer = b; src.connect(a.destination);
      if (src.start) src.start(0); else if (src.noteOn) src.noteOn(0);
      unlocked = true;
    } catch (e) { /* 무시 */ }
  }
  ['pointerdown', 'touchstart', 'mousedown', 'keydown'].forEach((ev) => {
    try { document.addEventListener(ev, unlock, true); } catch (e) { /* 무시 */ }
  });

  /* 음 하나: 짧은 어택 + 지수 감쇠 */
  function tone(a, t0, freq, dur, o) {
    const osc = a.createOscillator(), g = a.createGain();
    osc.type = o.type || 'sine';
    osc.frequency.setValueAtTime(freq, t0);
    if (o.to) osc.frequency.exponentialRampToValueAtTime(o.to, t0 + dur * 0.8);
    const vol = o.vol || 0.15;
    g.gain.setValueAtTime(0.0001, t0);
    g.gain.exponentialRampToValueAtTime(vol, t0 + 0.012);
    g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
    osc.connect(g); g.connect(master);
    osc.start(t0); osc.stop(t0 + dur + 0.05);
  }
  const C5 = 523.25, E5 = 659.25, G5 = 783.99, C6 = 1046.5, E6 = 1318.5, G6 = 1567.98;
  const SOUNDS = {
    /* 삐빅: 짧은 상승음 두 번 */
    rescue(a, t) { tone(a, t, 700, 0.08, { type: 'square', to: 1000, vol: 0.06 }); tone(a, t + 0.09, 1000, 0.13, { type: 'square', to: 1500, vol: 0.06 }); },
    /* 딩동 */
    star(a, t) { tone(a, t, E6, 0.32, { type: 'triangle', vol: 0.2 }); tone(a, t + 0.16, C6, 0.45, { type: 'triangle', vol: 0.2 }); },
    /* 빠바밤 */
    combo(a, t) { tone(a, t, C5, 0.1, { type: 'square', vol: 0.06 }); tone(a, t + 0.1, E5, 0.1, { type: 'square', vol: 0.06 }); tone(a, t + 0.2, G5, 0.3, { type: 'square', vol: 0.07 }); },
    /* 팡파레 (약 1초) */
    clear(a, t) {
      [C5, E5, G5].forEach((f, i) => tone(a, t + i * 0.11, f, 0.12, { type: 'square', vol: 0.06 }));
      tone(a, t + 0.33, C6, 0.16, { type: 'square', vol: 0.06 });
      [C6, E6, G6].forEach((f) => tone(a, t + 0.5, f, 0.6, { type: 'triangle', vol: 0.08 }));
    },
  };
  function play(name) {
    try {
      if (muted || !SOUNDS[name]) return;
      const a = getCtx();
      if (!a || !master) return;
      if (a.state === 'suspended') { if (a.resume && unlocked) a.resume(); if (!unlocked) return; }
      SOUNDS[name](a, a.currentTime + 0.03);
    } catch (e) { /* 소리는 부가 기능: 실패해도 화면은 그대로 */ }
  }
  global.TemiSfx = { play, unlock, get muted() { return muted; } };
})(window);
