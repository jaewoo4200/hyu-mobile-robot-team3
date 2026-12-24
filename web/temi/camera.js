/* 실시간 카메라 세션 (SPEC 10.7): 화면 안 미리보기와 프레임 캡처.
 * 출처 우선순위: ① 이 기기 getUserMedia (facingMode 'user' — Temi 화면 카메라는 아이 쪽을 본다)
 *               ② 서버 GET /api/camera/latest.jpg?t=… 를 0.5초마다 불러 보여 줌 (Pi 웹캠 등이 올린 프레임. 인식은 서버가 직접 한다)
 *               ③ 없음
 * const cam = TemiCamera.create({ onChange(source) {}, mirror: bool, local: true, server: true }); cam.start();
 * cam.attach(container) — 미디어 요소를 container 로 옮긴다(같은 작업 안에서 다시 붙이면 video 가 멈추지 않는다)
 * cam.grab(maxW) → JPEG base64(접두어 없음) 또는 null, cam.stop() — 트랙·타이머 정리
 * source: 'pending' | 'local' | 'server' | 'none' */
(function (global) {
  const hasGUM = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
  const SERVER_URL = '/api/camera/latest.jpg';
  const POLL_MS = 500;
  const SERVER_FAILS_TO_NONE = 6;          // 연속 실패 6번(약 3초)이면 '없음'으로 본다
  const GUM_WAIT_MS = 4000;                // getUserMedia 가 답이 없으면(권한 창 대기 등) 그동안 서버 프레임을 먼저 본다

  function create(opts) {
    const o = opts || {};
    const useLocal = o.local !== false, useServer = o.server !== false;
    let source = 'pending', stopped = false;
    let stream = null, video = null, img = null, container = null;
    let pollTimer = null, inflight = false, fails = 0, lastUrl = '', gumTimer = null;

    function setSource(src) {
      if (stopped || src === source) return;
      source = src;
      try { if (o.onChange) o.onChange(src); } catch (e) { console.error(e); }
    }
    function stopTracks(st) { try { st.getTracks().forEach((t) => t.stop()); } catch (e) { /* 무시 */ } }

    function stopPoll() { clearInterval(pollTimer); pollTimer = null; }
    function startPoll() {
      if (pollTimer) return;
      if (!useServer || stopped) { setSource('none'); return; }
      if (location.protocol === 'file:') { setSource('none'); return; }   // mock(파일로 열기)에는 서버가 없다
      const once = () => {
        if (stopped || inflight) return;
        inflight = true;
        const im = new Image();
        const url = `${SERVER_URL}?t=${Date.now()}`;
        im.onload = () => {
          inflight = false; if (stopped) return;
          fails = 0; lastUrl = url;
          if (img) img.src = url;
          if (source !== 'server') setSource('server');
        };
        im.onerror = () => {
          inflight = false; if (stopped) return;
          fails++;
          if (source === 'pending' || (source === 'server' && fails >= SERVER_FAILS_TO_NONE)) setSource('none');
        };
        im.src = url;
      };
      once();
      pollTimer = setInterval(once, POLL_MS);
    }

    function start() {
      if (useLocal && hasGUM) {
        let p;
        try { p = navigator.mediaDevices.getUserMedia({ video: { facingMode: 'user', width: { ideal: 640 }, height: { ideal: 480 } }, audio: false }); }
        catch (e) { p = null; }
        if (!p || typeof p.then !== 'function') { startPoll(); return; }
        gumTimer = setTimeout(() => { gumTimer = null; if (!stopped && source === 'pending') startPoll(); }, GUM_WAIT_MS);
        p.then((st) => {
          clearTimeout(gumTimer); gumTimer = null;
          if (stopped) { stopTracks(st); return; }
          stream = st;
          stopPoll();                                 // 늦게라도 이 기기 카메라가 열리면 그쪽을 쓴다
          if (img && img.parentNode) img.parentNode.removeChild(img);
          img = null;
          setSource('local');
        }).catch(() => { clearTimeout(gumTimer); gumTimer = null; if (!stopped) startPoll(); });
      } else startPoll();
    }

    function ensureMedia() {
      if (source === 'local' && stream) {
        if (!video) {
          video = document.createElement('video');
          video.autoplay = true; video.muted = true;
          video.setAttribute('playsinline', ''); video.setAttribute('muted', '');
          try {
            if ('srcObject' in video) video.srcObject = stream;
            else video.src = (global.URL || global.webkitURL).createObjectURL(stream);   // 구형 WebView
          } catch (e) { console.error(e); }
        }
        return video;
      }
      if (source === 'server') {
        if (!img) { img = document.createElement('img'); img.alt = ''; if (lastUrl) img.src = lastUrl; }
        return img;
      }
      return null;
    }
    function attach(box) {
      if (!box || stopped) return;
      const el = ensureMedia();
      if (!el) return;
      if (o.mirror) el.className = 'mirror'; else el.className = '';
      if (el.parentNode !== box) box.appendChild(el);
      container = box;
      if (el === video && video.paused && video.play) { try { const pr = video.play(); if (pr && pr.catch) pr.catch(() => {}); } catch (e) { /* 무시 */ } }
    }
    function grab(maxW) {
      try {
        const el = source === 'local' ? video : source === 'server' ? img : null;
        if (!el) return null;
        const w = el.videoWidth || el.naturalWidth, h = el.videoHeight || el.naturalHeight;
        if (!w || !h) return null;
        const sc = Math.min(1, (maxW || 640) / w);
        const c = document.createElement('canvas');
        c.width = Math.round(w * sc); c.height = Math.round(h * sc);
        c.getContext('2d').drawImage(el, 0, 0, c.width, c.height);
        return c.toDataURL('image/jpeg', 0.75).split(',')[1] || null;
      } catch (e) { console.error(e); return null; }
    }
    function stop() {
      stopped = true;
      stopPoll(); clearTimeout(gumTimer); gumTimer = null;
      if (stream) { stopTracks(stream); stream = null; }
      if (video) { try { video.srcObject = null; } catch (e) { /* 무시 */ } if (video.parentNode) video.parentNode.removeChild(video); video = null; }
      if (img) { if (img.parentNode) img.parentNode.removeChild(img); img = null; }
      container = null;
    }
    return { start, attach, grab, stop, get source() { return source; }, get container() { return container; } };
  }
  global.TemiCamera = { create, hasLocal: hasGUM };
})(window);
