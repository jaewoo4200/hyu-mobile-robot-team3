"""Temi 긴급 화면(overlay=emergency, web/temi/screens/safety.js) 문구 시험 (SPEC 4.8).

화면 JS 를 node 의 vm 안에서 그대로 돌린다(가짜 DOM 없음). node 가 없으면 건너뛴다.
아이에게는 누구와 연결하는지(112·엄마) 말하지 않는다 — 사용자 결정 2026-12-19. 말(rules.py)과 화면이 어긋나지 않아야 한다.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[2] / "web"
NODE = shutil.which("node")

HARNESS = r"""
'use strict';
const vm = require('vm');
const fs = require('fs');
const path = require('path');
const ctx = { console, setTimeout() { return 0; }, clearTimeout() {}, TemiScreens: {} };
ctx.window = ctx;
vm.createContext(ctx);
['temi/screens/common.js', 'temi/screens/safety.js'].forEach((f) =>
  vm.runInContext(fs.readFileSync(path.join(process.argv[2], f), 'utf8'), ctx, { filename: f }));
const at = '2026-12-19T10:00:00+09:00';
const render = (stage) => ctx.TemiScreens.emergency.render({
  now_iso: at, dialog: {}, parent: { second_guardian: '아빠', settings: { safety_word: '살려주세요' } },
  safety: { safety_word_hits: ['10:00:00', '10:00:05'], emergency: { active: true, stage, connected: stage === 2, started_at: at } },
}).html;
process.stdout.write(JSON.stringify({ connecting: render(1), connected: render(2), failed: render(3) }));
"""


@pytest.fixture(scope="module")
def screens(tmp_path_factory):
    if not NODE:
        pytest.skip("node 가 없어 긴급 화면 시험을 건너뜀")
    harness = tmp_path_factory.mktemp("temi_emergency") / "harness.js"
    harness.write_text(HARNESS, encoding="utf-8")
    p = subprocess.run([NODE, str(harness), str(WEB)], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


@pytest.mark.parametrize("stage,lines", [
    ("connecting", ["도와줄 사람이랑 연결하고 있어.", "조금만 기다려, 옆에 있을게."]),
    ("connected", ["연결됐어.", "내가 옆에 있을게.", "통화 중 · "]),
    ("failed", ["연결이 조금 늦네.", "아빠한테도 문자를 보냈어."]),
])
def test_screen_shows_agreed_lines(screens, stage, lines):
    for line in lines:
        assert line in screens[stage]


@pytest.mark.parametrize("stage,chip", [("connecting", "연결 중"), ("connected", "연결됨"), ("failed", "연결 실패")])
def test_status_chip_matches_stage(screens, stage, chip):
    shown = [c for c in ("연결 중", "연결됨", "연결 실패") if f"{c}</span>" in screens[stage]]

    assert shown == [chip]


@pytest.mark.parametrize("stage", ["connecting", "connected", "failed"])
def test_screen_does_not_name_112_or_mother(screens, stage):
    assert "112" not in screens[stage] and "엄마" not in screens[stage]
