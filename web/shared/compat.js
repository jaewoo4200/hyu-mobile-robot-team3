/* 오래된 Android WebView(Temi V2, Android 6) 대비 호환 층. ES5로만 쓴다(이 파일 자체가 옛 엔진에서 돌아야 하므로).
 *
 * 1) flex gap 대체: flex 컨테이너의 gap 은 Chrome 84 부터다. 지원하지 않으면 tools/gen_flexgap_fallback.py 가 만든
 *    *.nogap.css(자식 margin 으로 같은 간격)를 페이지 스타일보다 "앞에" 끼워 넣는다 (동점이면 원래 규칙이 이기도록).
 *    <script src="../shared/compat.js" data-nogap="styles.nogap.css"></script> 를 <link rel="stylesheet" href="styles.css"> 바로 앞에 둔다.
 *    ?flexgap=off 를 붙이면 최신 Chrome 에서도 강제로 대체 CSS 를 쓰고 원래 gap 을 0 으로 만든다(같은 화면이 나오는지 검증용).
 * 2) 작은 JS 폴리필: String.prototype.padStart(57), NodeList.prototype.forEach(51), Object.assign(45),
 *    Array.prototype.find/findIndex(45)·includes(47), Array.from(45), Object.entries/values(54), Element.closest(41).
 * 3) window.TemiCompat = { flexGap, forced, chrome } — 화면 dev 바·로그에서 확인용.
 * 이 층으로도 안 되는 것: CSS 변수(Chrome 49+), ES2015 문법(화살표·const·템플릿 문자열, Chrome 49~51+). 그보다 오래된 웹뷰는 업데이트가 필요하다.
 */
(function () {
  'use strict';
  var w = window, d = document;

  /* ---------- JS 폴리필 (없을 때만) ---------- */
  if (!String.prototype.padStart) {
    String.prototype.padStart = function (len, pad) {
      var s = String(this); pad = pad === undefined ? ' ' : String(pad);
      if (s.length >= len || !pad) return s;
      var fill = ''; while (fill.length < len - s.length) fill += pad;
      return fill.slice(0, len - s.length) + s;
    };
  }
  if (w.NodeList && !NodeList.prototype.forEach) NodeList.prototype.forEach = Array.prototype.forEach;
  if (typeof Object.assign !== 'function') {
    Object.assign = function (target) {
      var to = Object(target);
      for (var i = 1; i < arguments.length; i++) {
        var src = arguments[i]; if (src == null) continue;
        for (var k in src) if (Object.prototype.hasOwnProperty.call(src, k)) to[k] = src[k];
      }
      return to;
    };
  }
  if (!Array.prototype.find) {
    Array.prototype.find = function (fn, self) { for (var i = 0; i < this.length; i++) if (fn.call(self, this[i], i, this)) return this[i]; return undefined; };
  }
  if (!Array.prototype.findIndex) {
    Array.prototype.findIndex = function (fn, self) { for (var i = 0; i < this.length; i++) if (fn.call(self, this[i], i, this)) return i; return -1; };
  }
  if (!Array.prototype.includes) {
    Array.prototype.includes = function (v) { for (var i = 0; i < this.length; i++) if (this[i] === v || (v !== v && this[i] !== this[i])) return true; return false; };
  }
  if (!String.prototype.includes) {
    String.prototype.includes = function (s, start) { return this.indexOf(s, start || 0) !== -1; };
  }
  if (!Array.from) {
    Array.from = function (a, fn) { var out = []; for (var i = 0; i < a.length; i++) out.push(fn ? fn(a[i], i) : a[i]); return out; };
  }
  if (!Object.entries) Object.entries = function (o) { return Object.keys(o).map(function (k) { return [k, o[k]]; }); };
  if (!Object.values) Object.values = function (o) { return Object.keys(o).map(function (k) { return o[k]; }); };
  if (w.Element && !Element.prototype.matches) {
    Element.prototype.matches = Element.prototype.webkitMatchesSelector || Element.prototype.msMatchesSelector;
  }
  if (w.Element && !Element.prototype.closest) {
    Element.prototype.closest = function (sel) { var el = this; while (el && el.nodeType === 1) { if (el.matches(sel)) return el; el = el.parentNode; } return null; };
  }

  /* ---------- flex gap 감지 ---------- */
  var chrome = (function () { var m = /Chrome\/(\d+)/.exec(navigator.userAgent || ''); return m ? parseInt(m[1], 10) : null; })();
  var forced = /[?&]flexgap=off\b/.test(location.search);
  function detectFlexGap() {
    try {
      var root = d.documentElement, box = d.createElement('div');
      box.style.cssText = 'display:flex;flex-direction:column;row-gap:1px;position:absolute;visibility:hidden;left:-99px;top:-99px';
      box.appendChild(d.createElement('div')); box.appendChild(d.createElement('div'));
      root.appendChild(box);
      var ok = box.scrollHeight === 1;
      root.removeChild(box);
      return ok;
    } catch (e) {
      return chrome === null ? true : chrome >= 84;
    }
  }
  var flexGap = forced ? false : detectFlexGap();
  w.TemiCompat = { flexGap: flexGap, forced: forced, chrome: chrome };

  if (!flexGap) {
    d.documentElement.className += (d.documentElement.className ? ' ' : '') + 'no-flexgap' + (forced ? ' force-nogap' : '');
    var me = d.currentScript || (function () { var s = d.getElementsByTagName('script'); return s[s.length - 1]; })();
    var href = me && me.getAttribute('data-nogap');
    /* 파싱 중 실행되므로 document.write 가 이 스크립트 바로 뒤(= 페이지 스타일 앞)에 link 를 넣는다 */
    if (href) d.write('<link rel="stylesheet" href="' + href + '">');
    watchBareText();
  }

  /* gap 대체 margin 은 요소에만 붙는다. "<span class=ico></span> 힌트 보기" 처럼 아이콘 옆 맨 글자(텍스트 노드)는
   * flex 항목이지만 선택자로 잡을 수 없어 간격이 0이 된다 → gap 컨테이너 바로 아래 글자를 <span class="gap-txt"> 로 감싼다.
   * 대상 컨테이너는 대체 CSS 의 "S > * + *" 규칙에서 읽는다. 화면이 다시 그려질 때마다(MutationObserver) 다시 감싼다. */
  function watchBareText() {
    var sels = null, queued = false;
    function containers() {
      if (sels && sels.length) return sels;
      sels = [];
      for (var i = 0; i < d.styleSheets.length; i++) {
        var sh = d.styleSheets[i], rules;
        if (!sh.href || sh.href.indexOf('nogap') === -1) continue;
        try { rules = sh.cssRules; } catch (e) { continue; }
        for (var j = 0; rules && j < rules.length; j++) {
          var m = /^(.*\S)\s*>\s*\*\s*\+\s*\*$/.exec(rules[j].selectorText || '');
          if (m) sels.push(m[1]);
        }
      }
      return sels;
    }
    function wrapAll() {
      queued = false;
      var list = containers();
      for (var i = 0; i < list.length; i++) {
        var els;
        try { els = d.querySelectorAll(list[i]); } catch (e) { continue; }
        for (var k = 0; k < els.length; k++) {
          var el = els[k];
          if (el.childNodes.length < 2) continue;
          for (var n = el.firstChild; n; n = n.nextSibling) {
            if (n.nodeType === 3 && /\S/.test(n.nodeValue)) {
              var sp = d.createElement('span');
              sp.className = 'gap-txt';
              el.insertBefore(sp, n);
              sp.appendChild(n);
              n = sp;
            }
          }
        }
      }
    }
    function queue() { if (!queued) { queued = true; setTimeout(wrapAll, 0); } }
    d.addEventListener('DOMContentLoaded', function () {
      queue();
      if (w.MutationObserver) new MutationObserver(queue).observe(d.body, { childList: true, subtree: true });
    });
    w.addEventListener('load', function () { sels = null; queue(); });
  }
})();
