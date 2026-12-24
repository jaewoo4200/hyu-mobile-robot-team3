/* 사람이 보일 때만 미션 화면 (2026-12-18 사용자 요청). 화면만 고른다 — 이동·귀가 맞이와는 관계없다(그건 현관문 센서).
 * - 평소: 깜빡이는 눈(idle). 사람이 보이면: 미션 화면.
 * - 사람 = Temi 감지(브리지 person 이벤트) 또는 방금 화면을 누르거나 말함. 웹캠(state.camera_person.present)은 Temi 감지가 꺼져 있을 때만 —
 *   2026-12-18 촬영 중 웹캠이 천장 조명을 얼굴로 보고 미션 화면이 계속 떠 있었다.
 * - 눈으로 쉬는 건 고르는 화면(quest_select)과 끝난 화면(mission_clear)만. 인사·준비물·퀘스트 진행·안전·통화 화면은 건드리지 않는다
 *   (장난감을 찾으러 간 아이가 안 보인다고 화면이 바뀌면 안 된다).
 * - 감지기가 하나도 없으면 예전처럼 미션 화면을 그대로 둔다. */
(function (root) {
  var HOLD_MS = 15000;    // 마지막으로 보인 뒤 이만큼은 있는 것으로 본다 (감지가 깜빡여도 화면이 튀지 않게)
  var LINE_MS = 20000;    // Temi 가 새 말을 한 뒤 이만큼은 미션 화면을 둔다 (말과 버튼이 같이 보이게)
  var RESTABLE = { quest_select: true, mission_clear: true };

  function create(now) {
    var temiSees = false, seenAt = null, lineAt = null, lastLine = null, camWorked = false;

    function isNear(s, t) {
      var temiOn = !!(s.safety && s.safety.person_sensor === 'on');
      var cam = !temiOn && !!(s.camera_person && s.camera_person.present);
      if (cam) camWorked = true;
      if (cam || temiSees) seenAt = t;
      return seenAt !== null && t - seenAt < HOLD_MS;
    }
    function hasSensor(s) {
      return camWorked || !!(s.safety && s.safety.person_sensor === 'on');
    }
    function isBusy(s, t) {
      var robot = s.robot || {}, line = (s.dialog && s.dialog.temi_says) || '';
      if (line !== lastLine) { lastLine = line; lineAt = t; }
      return !!s.game || !!robot.moving_to || !!robot.task || (lineAt !== null && t - lineAt < LINE_MS);
    }

    return {
      notePerson: function (present) { temiSees = present === true; if (temiSees) seenAt = now(); },
      noteContact: function () { seenAt = now(); },
      /* name: 상태로 고른 화면 → 실제로 보일 화면 */
      view: function (name, s) {
        var t = now(), near = isNear(s, t), busy = isBusy(s, t);
        if (name === 'idle') return near && !s.game && (s.quests || []).length ? 'mission_preview' : 'idle';
        if (RESTABLE[name] === true && hasSensor(s) && !near && !busy) return 'idle';
        return name;
      },
    };
  }

  root.TemiPresence = { create: create, HOLD_MS: HOLD_MS, LINE_MS: LINE_MS };
})(window);
