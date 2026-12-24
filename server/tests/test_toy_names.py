"""SPEC 24 장난감 이름 설정: config/toys.json · TOY_NAME_<ID> · 받침에 맞는 조사 · 코드에 이름을 적지 않기.

시험의 FIELD 는 받침이 있는 이름(벨리곰)과 없는 이름(오리)을 섞은 예시 배치다 — 실제 상자 배치는 config/toys.json 에 둔다.
내부 id(bear·dino·rabbit)와 바구니는 그대로다.
"""
import io
import json
import logging
import tokenize
from pathlib import Path

import pytest

from app import toys, wording
from app.llm import AnthropicLLM
from app.seed import build_state
from app.state import _converse_context, _status_line
from tests.conftest import REPO_TOYS_CONFIG, arrive, events_of, go, make_store, rfid, start_toy

FIELD = {"bear": "곰돌이", "dino": "벨리곰", "rabbit": "오리"}
DEFAULT_NAMES = {"bear": "곰돌이", "dino": "공룡", "rabbit": "토끼"}
OLD_NAMES = ("공룡", "토끼")
APP_DIR = Path(__file__).resolve().parent.parent / "app"


def names(loaded):
    return {tid: v["name"] for tid, v in loaded.items()}


def write(tmp_path, data):
    p = tmp_path / "toys.json"
    p.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return p


def toy_warnings(caplog):
    return [r for r in caplog.records if r.name == "temiquest.toys" and r.levelno == logging.WARNING]


@pytest.fixture
def no_env(monkeypatch):
    """conftest 가 고정한 TOY_NAME_* 를 지운다 — 파일·기본값만 본다."""
    for tid in toys.TOY_IDS:
        monkeypatch.delenv(f"TOY_NAME_{tid.upper()}", raising=False)


@pytest.fixture
def field_env(monkeypatch):
    """현장 이름(곰돌이·벨리곰·오리)으로 바꾼 서버."""
    for tid, name in FIELD.items():
        monkeypatch.setenv(f"TOY_NAME_{tid.upper()}", name)


@pytest.fixture
def field_store(field_env, clock):
    return make_store(clock)


def says(res):
    return [e["text"] for e in events_of(res, "say")]


# ------------------------------------------------------------ 설정 읽기
def test_defaults_when_no_file_and_no_env(tmp_path, no_env, caplog):
    loaded = toys.load_toys(tmp_path / "없음.json")
    assert names(loaded) == DEFAULT_NAMES
    assert all(v["look"] is None for v in loaded.values())
    assert toy_warnings(caplog) == []


def test_toys_json_applies_names_and_looks(tmp_path, no_env, caplog):
    p = write(tmp_path, {"bear": {"name": "곰돌이", "look": "갈색 곰 인형"}, "dino": {"name": " 벨리곰 ", "look": "분홍색 곰 인형"},
                         "rabbit": {"name": "오리", "look": "노란 오리 인형"}})
    loaded = toys.load_toys(p)
    assert names(loaded) == FIELD                                   # 앞뒤 공백은 뗀다
    assert loaded["dino"]["look"] == "분홍색 곰 인형" and loaded["rabbit"]["look"] == "노란 오리 인형"
    assert toy_warnings(caplog) == []


def test_partial_file_keeps_other_defaults(tmp_path, no_env):
    loaded = toys.load_toys(write(tmp_path, {"dino": {"name": "벨리곰"}}))
    assert names(loaded) == {"bear": "곰돌이", "dino": "벨리곰", "rabbit": "토끼"}
    assert loaded["dino"]["look"] is None                           # look 은 선택


def test_env_overrides_file_and_drops_look_of_renamed_toy(tmp_path, monkeypatch, no_env):
    p = write(tmp_path, {"bear": {"name": "곰돌이", "look": "갈색 곰 인형"}, "dino": {"name": "벨리곰", "look": "분홍색 곰 인형"}})
    monkeypatch.setenv("TOY_NAME_BEAR", "곰돌이")                  # 같은 이름 → 생김새 그대로
    monkeypatch.setenv("TOY_NAME_DINO", " 공룡 ")                  # 다른 인형 → 생김새는 지운다
    monkeypatch.setenv("TOY_NAME_RABBIT", "")                       # 빈 값 = 없는 것
    loaded = toys.load_toys(p)
    assert names(loaded) == DEFAULT_NAMES
    assert loaded["bear"]["look"] == "갈색 곰 인형" and loaded["dino"]["look"] is None


@pytest.mark.parametrize("content", [
    "{ 이건 JSON 이 아니다",
    json.dumps(["곰돌이", "벨리곰", "오리"]),
    json.dumps({"bera": {"name": "곰돌이"}}),                       # 모르는 id(오타)
    json.dumps({"dino": "벨리곰"}),                                 # 객체가 아니다
    json.dumps({"dino": {"look": "분홍색 곰 인형"}}),               # name 없음
    json.dumps({"dino": {"name": "   "}}),                          # 빈 이름
    json.dumps({"dino": {"name": "가" * (toys.NAME_MAX + 1)}}),      # 너무 긴 이름
    json.dumps({"dino": {"name": 3}}),
    json.dumps({"dino": {"name": "벨리곰", "look": 7}}),
    json.dumps({"dino": {"name": "벨리곰", "look": "가" * (toys.LOOK_MAX + 1)}}),
    json.dumps({"dino": {"name": "곰돌이"}}),                       # 1번 곰돌이와 겹침
], ids=["not-json", "not-object", "unknown-id", "entry-not-object", "no-name", "blank-name", "long-name", "name-not-str",
        "look-not-str", "long-look", "duplicate"])
def test_bad_file_falls_back_to_defaults_with_one_warning(tmp_path, no_env, caplog, content):
    loaded = toys.load_toys(write(tmp_path, content))
    assert names(loaded) == DEFAULT_NAMES
    assert all(v["look"] is None for v in loaded.values())
    warns = toy_warnings(caplog)
    assert len(warns) == 1 and "toys.json" in warns[0].getMessage()  # 조용히 넘어가지 않는다


@pytest.mark.parametrize("look", ["", "   "], ids=["empty", "blank"])
def test_blank_look_is_none_and_keeps_names(tmp_path, no_env, caplog, look):
    """생김새 설명만 지운 파일(빈 look)은 그 칸 look 만 없는 것 — 이름은 기본값(공룡·토끼)으로 돌아가지 않는다."""
    loaded = toys.load_toys(write(tmp_path, {"bear": {"name": "곰돌이"}, "dino": {"name": "벨리곰", "look": look},
                                             "rabbit": {"name": "오리", "look": "노란 오리 인형"}}))
    assert names(loaded) == FIELD
    assert loaded["dino"]["look"] is None and loaded["rabbit"]["look"] == "노란 오리 인형"
    assert toy_warnings(caplog) == []


def test_file_with_utf8_bom_is_read(tmp_path, no_env, caplog):
    """윈도 메모장 등이 붙이는 BOM 이 있어도 파일을 버리지 않는다."""
    p = tmp_path / "toys.json"
    p.write_bytes(b"\xef\xbb\xbf" + json.dumps({"dino": {"name": "벨리곰"}, "rabbit": {"name": "오리"}},
                                                ensure_ascii=False).encode("utf-8"))
    assert names(toys.load_toys(p)) == FIELD
    assert toy_warnings(caplog) == []


def test_bad_env_value_is_ignored_with_warning(tmp_path, monkeypatch, no_env, caplog):
    monkeypatch.setenv("TOY_NAME_DINO", "가" * (toys.NAME_MAX + 1))
    monkeypatch.setenv("TOY_NAME_RABBIT", "오리")
    loaded = toys.load_toys(tmp_path / "없음.json")
    assert names(loaded) == {"bear": "곰돌이", "dino": "공룡", "rabbit": "오리"}
    warns = toy_warnings(caplog)
    assert len(warns) == 1 and "TOY_NAME_DINO" in warns[0].getMessage()


def test_env_making_duplicate_names_is_ignored_with_warning(tmp_path, monkeypatch, no_env, caplog):
    p = write(tmp_path, {"dino": {"name": "벨리곰", "look": "분홍색 곰 인형"}})
    monkeypatch.setenv("TOY_NAME_RABBIT", "벨리곰")
    loaded = toys.load_toys(p)
    assert names(loaded) == {"bear": "곰돌이", "dino": "벨리곰", "rabbit": "토끼"}   # 파일 값까지는 쓴다
    assert len(toy_warnings(caplog)) == 1


def test_repo_config_file_is_valid(no_env, caplog):
    """현장에서 고친 config/toys.json 이 틀리면 여기서 먼저 걸린다 (틀리면 서버는 기본 이름으로 돈다)."""
    if not REPO_TOYS_CONFIG.exists():
        pytest.skip("config/toys.json 없음 — 기본 이름")
    loaded = toys.load_toys(REPO_TOYS_CONFIG)
    assert toy_warnings(caplog) == []
    assert len({v["name"] for v in loaded.values()}) == len(toys.TOY_IDS)


def test_conftest_pins_default_names(store):
    assert {t["id"]: t["name"] for t in store.state["toys"]} == DEFAULT_NAMES
    assert all(t["look"] is None for t in store.state["toys"])        # 현장 파일의 생김새도 새지 않는다
    assert toys.CONFIG_PATH != REPO_TOYS_CONFIG and not toys.CONFIG_PATH.exists()


def test_seed_uses_configured_names_and_keeps_ids_boxes_tags(field_env):
    st = build_state("missing_toy")
    assert [(t["id"], t["name"], t["home_box"], t["tag_uid"]) for t in st["toys"]] == [
        ("bear", "곰돌이", "box1", "04A1B2C3"), ("dino", "벨리곰", "box2", "04D4E5F6"), ("rabbit", "오리", "box3", "04A7B8C9")]
    q = next(q for q in st["quests"] if q["id"] == "q_toy")
    assert q["toy_ids"] == ["bear", "dino", "rabbit"]
    assert st["camera"]["floor_toy_ids"] == ["rabbit"]              # 시나리오는 id 로 — 이름은 그 칸의 설정 이름(오리)


# ------------------------------------------------------------ 조사 (받침)
@pytest.mark.parametrize("name, subj, obj_, top, cop, with_", [
    ("곰돌이", "곰돌이가", "곰돌이를", "곰돌이는", "곰돌이야", "곰돌이랑"),
    ("벨리곰", "벨리곰이", "벨리곰을", "벨리곰은", "벨리곰이야", "벨리곰이랑"),
    ("오리", "오리가", "오리를", "오리는", "오리야", "오리랑"),
])
def test_particles_follow_final_consonant(name, subj, obj_, top, cop, with_):
    assert (wording.subject(name), wording.obj(name), wording.topic(name), wording.copula(name), wording.with_(name)) == \
        (subj, obj_, top, cop, with_)


# ------------------------------------------------------------ 현장 이름으로 하는 말
async def test_field_names_rescue_praise_and_where_lines(field_store):
    store = field_store
    await arrive(store)
    await go(store, "choose_quest", {"quest_id": "q_toy"})
    res = await go(store, "start_quest", {"quest_id": "q_toy"})
    assert "곰돌이 집은 1번 상자, 벨리곰 집은 2번 상자, 오리 집은 3번 상자야." in says(res)[0]
    res = await go(store, "robot_arrived", {"location": "toy_box1"})
    assert says(res) == ["여기가 곰돌이 집이야! 곰돌이를 넣어 줘."]
    res = await rfid(store, "bear")
    assert "곰돌이가 집에 왔어! +10점." in says(res)[0] and says(res)[0].endswith("다음은 벨리곰! 2번 상자로 갈게.")
    assert _status_line(store.state).startswith("지금은 장난감 구조대 하는 중이야. 벨리곰을 2번 상자에 넣으면 돼.")
    res = await go(store, "robot_arrived", {"location": "toy_box2"})
    assert says(res) == ["여기가 벨리곰 집이야! 벨리곰을 넣어 줘."]
    res = await rfid(store, "rabbit", reader="box2")                # 오리를 2번 상자에 잘못 넣음
    assert says(res) == ["오리 집은 3번 상자야. 내가 거기 가 있을게, 옮겨 줄래?"]
    await rfid(store, "rabbit", present=False, reader="box2")
    res = await rfid(store, "dino")
    assert "벨리곰이 집에 왔어!" in says(res)[0]
    res = await rfid(store, "dino", present=False)
    assert says(res) == ["벨리곰이 다시 나왔네?"]
    await rfid(store, "dino")
    res = await go(store, "robot_arrived", {"location": "toy_box3"})
    assert says(res) == ["여기가 오리 집이야! 오리를 넣어 줘."]
    res = await rfid(store, "rabbit")
    assert any("오리가 집에 왔어! +10점" in s for s in says(res))


async def test_field_names_give_up_lines_and_parent_notice(field_store):
    store = field_store
    await start_toy(store)
    await rfid(store, "bear")
    res = await go(store, "give_up_toy", {"toy_id": "dino"})
    assert says(res)[0].startswith("괜찮아, 같이 찾아보자! 벨리곰은 소파 밑이나 침대 옆, 이불 속에 잘 숨어. 찾으면 2번 상자에 넣어 줘.")
    res = await go(store, "give_up_toy", {"toy_id": "dino", "confirm": True})
    assert says(res) == ["괜찮아, 벨리곰은 나중에 같이 찾자. 다음은 오리! 3번 상자로 갈게."]
    assert [e["body"] for e in events_of(res, "notify")] == ["지우가 벨리곰을 못 찾았어요. 나머지 장난감은 계속 정리하고 있어요."]


async def test_field_names_missing_toy_scenario(field_env, clock):
    store = make_store(clock, scenario="missing_toy")
    await start_toy(store)
    for t in ("bear", "dino", "rabbit"):
        res = await rfid(store, t)
    assert "오리 친구가 아직 밖에 있네? 상자에 넣어 줄래?" in says(res)
    res = await go(store, "child_say", {"text": "오리 못 찾겠어"})
    assert says(res)[0].startswith("괜찮아, 같이 찾아보자! 오리는 소파 밑이나")
    await go(store, "give_up_toy", {"toy_id": "rabbit", "confirm": True})
    q = next(q for q in store.state["quests"] if q["id"] == "q_toy")
    assert q["status"] == "partial" and q["partial_reason"] == "오리 인형을 못 찾겠어"


async def test_field_names_mission_clear(field_store):
    store = field_store
    from tests.test_mission_clear import finish_both
    await finish_both(store)
    assert store.state["phase"] == "mission_clear"
    assert store.state["dialog"]["temi_says"].startswith("와, ")


# ------------------------------------------------------------ 옛 이름이 새지 않는다
class Recorder:
    """흐름 동안 나온 말·알림·효과·LLM 요청 인자를 모두 모은다."""

    def __init__(self, store):
        self.store = store
        self.texts: list[str] = []

    async def go(self, name, payload=None, role="temi"):
        res = await self.store.dispatch(role, name, payload or {})
        self.texts += [json.dumps(e, ensure_ascii=False) for e in res.events]
        self.texts += [json.dumps(r.get("args"), ensure_ascii=False, default=str) for r in res.llm_requests]
        return res

    async def rfid(self, toy_id, present=True, reader=None):
        box, uid = {"bear": ("box1", "04A1B2C3"), "dino": ("box2", "04D4E5F6"), "rabbit": ("box3", "04A7B8C9")}[toy_id]
        return await self.go("rfid", {"reader_id": reader or box, "tag_uid": uid, "present": present}, role="sim")

    def everything(self) -> str:
        st = self.store.state
        return "\n".join(self.texts + [json.dumps(st, ensure_ascii=False, default=str)])


async def _sweep(rec):
    await rec.go("child_detected")
    await rec.go("set_mood", {"mood": "good"})
    if rec.store.state["phase"] == "supplies":
        await rec.go("supplies_choose", {"how": "none"})
    await rec.go("child_say", {"text": "오늘 학교에서 그림 그렸어"})
    await rec.go("choose_quest", {"quest_id": "q_toy"})
    await rec.go("start_quest", {"quest_id": "q_toy"})
    await rec.go("robot_arrived", {"location": "toy_box1"})
    await rec.go("child_say", {"text": "뭐 남았어?"})
    await rec.go("child_say", {"text": "다 했어"})
    await rec.rfid("bear")
    await rec.rfid("rabbit", reader="box1")
    await rec.rfid("rabbit", present=False, reader="box1")
    await rec.go("robot_arrived", {"location": "toy_box2"})
    await rec.go("child_say", {"text": "못 찾겠어"})
    await rec.go("keep_looking", {"toy_id": "dino"})
    await rec.rfid("dino")
    await rec.rfid("dino", present=False)
    await rec.rfid("dino")
    await rec.go("child_say", {"text": "하기 싫어"})
    await rec.go("robot_arrived", {"location": "toy_box3"})
    await rec.rfid("rabbit")
    await rec.go("make_report", role="parent")


@pytest.mark.parametrize("scenario", ["normal", "missing_toy", "occlusion"])
async def test_field_names_leave_no_old_names_anywhere(field_env, clock, scenario):
    rec = Recorder(make_store(clock, scenario=scenario))
    await _sweep(rec)
    if scenario == "missing_toy":
        await rec.go("give_up_toy", {"toy_id": "rabbit"})
        await rec.go("give_up_toy", {"toy_id": "rabbit", "confirm": True})
    out = rec.everything()
    assert "벨리곰" in out and "오리" in out
    leaked = [w for w in OLD_NAMES if w in out]
    assert leaked == [], [line for line in out.splitlines() if any(w in line for w in OLD_NAMES)][:5]


async def test_llm_prompt_uses_configured_names_and_looks(tmp_path, no_env, clock, monkeypatch):
    """실제 Anthropic 어댑터의 converse 프롬프트(맥락 포함)에 옛 이름이 없고, 설정 이름·생김새가 들어간다."""
    monkeypatch.setattr(toys, "CONFIG_PATH", write(tmp_path, {
        "bear": {"name": "곰돌이", "look": "갈색 곰 인형"}, "dino": {"name": "벨리곰", "look": "분홍색 곰 인형"},
        "rabbit": {"name": "오리", "look": "노란 오리 인형"}}))
    store = make_store(clock)
    await start_toy(store)
    llm = AnthropicLLM("test", "test-model", "test-fast")
    sent = {}

    async def fake_emit(fn, system_extra, content, schema, fast=False):
        sent.update(fn=fn, system=system_extra, content=content)
        return {"intent": "chat", "speech": "응!"}

    monkeypatch.setattr(llm, "_emit", fake_emit)
    await llm.converse("벨리곰 어디 있어?", _converse_context(store.state, store.clock.now()))
    prompt = sent["system"] + "\n" + str(sent["content"])
    assert "'name': '벨리곰'" in prompt and "분홍색 곰 인형" in prompt and "'name': '오리'" in prompt
    assert "toys" in prompt and "이름으로만 부른다" in prompt
    assert not any(w in prompt for w in OLD_NAMES)


# ------------------------------------------------------------ 코드에 옛 이름을 적지 않는다
# 허용: 기본값 표(app/toys.py DEFAULT_TOYS)와 아이가 말한 진짜 공룡 이야기(app/llm.py FACT_TOPICS — 장난감 이름이 아님).
ALLOWED_LITERALS = {("toys.py", '"공룡"'), ("toys.py", '"토끼"'), ("llm.py", 'r"공룡"')}


def _string_tokens(path: Path):
    kinds = {tokenize.STRING} | ({tokenize.FSTRING_MIDDLE} if hasattr(tokenize, "FSTRING_MIDDLE") else set())
    src = path.read_text(encoding="utf-8")
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type in kinds:
            yield tok.start[0], tok.string


def test_app_source_has_no_old_toy_names_outside_defaults():
    found = set()
    stray = []
    for path in sorted(APP_DIR.rglob("*.py")):
        for line, text in _string_tokens(path):
            if any(w in text for w in OLD_NAMES):
                key = (path.name, text)
                if key in ALLOWED_LITERALS:
                    found.add(key)
                else:
                    stray.append(f"{path.name}:{line}: {text[:60]}")
    assert stray == [], stray
    assert {("toys.py", '"공룡"'), ("toys.py", '"토끼"')} <= found     # 기본값 표는 toys.py 한 곳에만
