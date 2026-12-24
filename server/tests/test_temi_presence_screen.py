"""평소엔 깜빡이는 눈, 사람이 보이면 미션 화면 (2026-12-18 사용자 요청, web/temi/presence.js)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[2] / "web" / "temi"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node 없음")

HARNESS = r"""
const fs = require('fs'), vm = require('vm');
const window = { TemiScreens: {}, TemiUI: null };
const ctx = vm.createContext({ window, console, setTimeout, document: { createElement: () => ({}) }, Math, Date, JSON });
['screens/common.js', 'screens/idle.js', 'presence.js'].forEach(f => vm.runInContext(fs.readFileSync(process.argv[2] + '/' + f, 'utf8'), ctx));
let t = 1000000;
const P = window.TemiPresence;
const make = () => P.create(() => t);
const st = (o) => Object.assign({ phase: 'quest_select', robot: {}, dialog: { temi_says: '뭐부터 할까?' }, game: null,
  safety: { person_sensor: 'on' }, camera_person: { present: false }, score: {},
  quests: [{ id: 'q_toy', type: 'toy_rescue', title: '장난감 구조대', subtitle: '친구 3마리', points: 30, status: 'pending' }] }, o || {});
const out = {};
"""


def run(body: str) -> dict:
    src = HARNESS + body + "\nconsole.log(JSON.stringify(out));"
    r = subprocess.run(["node", "-e", src, "x", str(WEB)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_idle_shows_eyes_until_someone_is_seen():
    r = run("""
      const p = make(), s = st({ phase: 'idle' });
      out.empty = p.view('idle', s);
      p.notePerson(true); out.temi = p.view('idle', s);
      p.notePerson(false); t += P.HOLD_MS - 1; out.hold = p.view('idle', s);
      t += 1; out.gone = p.view('idle', s);
      const cam = { present: true };
      out.camIgnored = p.view('idle', st({ phase: 'idle', camera_person: cam }));       // 천장 조명을 얼굴로 본 경우
      out.camOnly = p.view('idle', st({ phase: 'idle', camera_person: cam, safety: { person_sensor: 'off' } }));
    """)
    assert r == {"empty": "idle", "temi": "mission_preview", "hold": "mission_preview", "gone": "idle",
                 "camIgnored": "idle", "camOnly": "mission_preview"}


def test_mission_screen_rests_only_when_nobody_is_near():
    r = run("""
      const p = make(), s = st();
      out.justSpoke = p.view('quest_select', s);
      t += P.LINE_MS; out.rest = p.view('quest_select', s);
      p.notePerson(true); out.back = p.view('quest_select', s);
      p.notePerson(false); t += P.HOLD_MS; out.restAgain = p.view('quest_select', s);
      p.noteContact(); out.touch = p.view('quest_select', s);
      t += P.HOLD_MS; out.newLine = p.view('quest_select', st({ dialog: { temi_says: '같이 해 볼까?' } }));
    """)
    assert r == {"justSpoke": "quest_select", "rest": "idle", "back": "quest_select", "restAgain": "idle",
                 "touch": "quest_select", "newLine": "quest_select"}


def test_other_screens_games_and_moves_never_turn_into_eyes():
    r = run("""
      const p = make(); p.view('quest_select', st()); t += 600000;
      ['greeting', 'supplies', 'toy_rescue', 'reading_quiz', 'pack', 'danger_door', 'emergency', 'call', 'remote', 'door_visitor']
        .forEach(n => { out[n] = p.view(n, st()); });
      out.game = p.view('quest_select', st({ game: { kind: 'rps' } }));
      out.moving = p.view('quest_select', st({ robot: { moving_to: 'living' } }));
      out.gameIdle = (p.notePerson(true), p.view('idle', st({ phase: 'idle', game: { kind: 'rps' } })));
    """)
    assert r.pop("game") == "quest_select" and r.pop("moving") == "quest_select" and r.pop("gameIdle") == "idle"
    assert all(k == v for k, v in r.items())


def test_without_any_sensor_the_mission_screen_stays():
    r = run("""
      const p = make(), s = st({ safety: { person_sensor: 'off' }, camera_person: null });
      p.view('quest_select', s); t += 600000; out.v = p.view('quest_select', s);
    """)
    assert r["v"] == "quest_select"


def test_preview_lists_missions_without_buttons():
    r = run("""
      const v = window.TemiScreens.mission_preview.render(st({ phase: 'idle' }), {});
      out.html = v.html; out.choices = v.choices;
    """)
    assert "장난감 구조대" in r["html"] and "<button" not in r["html"] and "data-cmd" not in r["html"]
    assert r["choices"] is False


def test_app_wires_presence_before_render():
    app = (WEB / "app.js").read_text(encoding="utf-8")
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert html.index('src="presence.js"') < html.index('src="app.js"')
    assert "presence.view(" in app and "presence.notePerson(" in app and "presence.noteContact(" in app
