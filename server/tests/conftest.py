"""테스트 공통: mock LLM 강제, 고정 시계, 자주 쓰는 흐름."""
import os
from datetime import datetime
from pathlib import Path

import pytest

os.environ["LLM_PROVIDER"] = "mock"
os.environ["WEATHER_PROVIDER"] = "mock"
os.environ["CAMERA_PERSON"] = "off"            # 카메라 사람 인식은 끈다 (SPEC 17 — 켜는 시험은 test_camera_person.py 가 직접)          # 날씨도 네트워크 없이 (SPEC 14.2 mock 공급자)
os.environ["EVENT_LOG"] = "off"                  # 진단 기록 파일은 끈다 (SPEC 16.8) — 켜는 테스트는 임시 폴더의 EventLog 를 넘긴다
# 아래 값은 지우지(pop) 않고 기본값으로 고정한다: app.main 이 import 될 때 load_dotenv(poc/.env, override=False)가 돌아서,
# 지워 두기만 하면 .env 에 적은 값(실기기에서 맞춘 LOOK_DIR_SIGN=-1 등)이 되살아나 테스트 기대값이 달라진다.
os.environ["PUBLIC_BASE_URL"] = ""               # 빈 값 = 없는 것 (lan._public_base)
os.environ["LOOK_DIR_SIGN"] = "1"                # '날 봐' 방향 부호 기본값 (SPEC 16.4)
os.environ["CALL_CONTACT_PARENT"] = "admin"      # 영상통화 연결은 기본값(엄마=admin, 둘째=None)으로 (SPEC 15.2)
os.environ["CALL_CONTACT_SECOND"] = ""           # 빈 값 = 모의 통화 (seed._contact_env)
# 공기청정기 플러그는 끈다 (SPEC 20.6 "테스트는 mock") — .env 에 tapo 계정을 채운 뒤에도 기본 store 가 실제 플러그에 붙지 않게.
# 켜는 시험은 PlugService(provider=..., client_factory=가짜) 를 직접 넘기거나 monkeypatch 로 env 를 바꾼다.
os.environ["PLUG_PROVIDER"] = "off"
os.environ["DOOR_ENTRANCE_INVERT"] = ""          # 현장에서 뒤집어 쓰는 값이 시험에 새지 않게 (2026-12-18)
os.environ["PLUG_PURIFIER_IP"] = ""
os.environ["PLUG_SIGNAL_IP"] = ""                # 신호 플러그 모드(SPEC 20.13)도 끈다 — 켜는 시험은 signal_ip 를 직접 넘긴다
os.environ["TAPO_USERNAME"] = ""
os.environ["TAPO_PASSWORD"] = ""
# 충격 기준은 코드 기본값으로 고정한다 (SPEC 4.8, 2026-12-18) — .env 에 현장에서 맞춘 값을 적어도 시험이 흔들리지 않게.
# 예전 기준(최소 없음·큰 충격 2.5g·이동 구분 없음)으로 쓴 시험은 impact_limits_1124 fixture 를 쓴다.
os.environ["IMPACT_MIN_G"] = "3.5"
os.environ["IMPACT_BIG_G"] = "6.0"
os.environ["IMPACT_MOVING_MIN_G"] = "6.0"
os.environ["IMPACT_MOVING_BIG_G"] = "9.0"
os.environ["IMPACT_MOTION_GRACE_SEC"] = "6"
# 현관 확인·방 온습도 기준도 코드 기본값으로 고정한다 (SPEC 25·20.15, 2026-12-18) — .env 에 현장 값을 적어도 시험이 흔들리지 않게.
os.environ["DOOR_VISITOR_TIMEOUT_SEC"] = "60"
for _k, _v in (("CLIMATE_DRY_HUM", "30"), ("CLIMATE_HUMID_HUM", "70"), ("CLIMATE_HOT_C", "28"), ("CLIMATE_COLD_C", "18"),
               ("CLIMATE_EVERY_SEC", "3600")):
    os.environ[_k] = _v
# 장난감 태그는 시험용 UID 로 고정한다 — 현장에서 config/tags.json 에 실제 태그를 등록해도(2026-12-15 곰돌이) 시험이 흔들리지 않게.
# 환경변수 TAG_<ID> 가 tags.json 보다 앞선다 (seed._load_tags).
os.environ["TAG_BEAR"] = "04A1B2C3"
os.environ["TAG_DINO"] = "04D4E5F6"
os.environ["TAG_RABBIT"] = "04A7B8C9"
# 장난감 이름도 기본값(곰돌이·공룡·토끼)으로 고정한다 — config/toys.json 에 현장 인형 이름(2026-12-18 곰돌이·벨리곰·오리)을
# 적어도 시험 기대 문장이 흔들리지 않게. 환경변수 TOY_NAME_<ID> 가 toys.json 보다 앞선다 (toys.load_toys).
os.environ["TOY_NAME_BEAR"] = "곰돌이"
os.environ["TOY_NAME_DINO"] = "공룡"
os.environ["TOY_NAME_RABBIT"] = "토끼"
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ.pop("FIREBASE_DATABASE_URL", None)

# 이름만 고정하면 이름이 같은 칸(곰돌이)의 생김새(look)가 config/toys.json 에서 새어 들어온다 (toys._with_env).
# 그래서 설정 파일 자체를 없는 파일로 돌려 둔다 — 기본 store 는 기본값(생김새 없음)만 본다.
# app.main 이 import 될 때 store 를 하나 만들므로 그보다 먼저 바꾼다. 실제 파일을 검사하는 시험은 REPO_TOYS_CONFIG 를 쓴다.
from app import toys as _toys  # noqa: E402

REPO_TOYS_CONFIG = _toys.CONFIG_PATH
_toys.CONFIG_PATH = Path(__file__).resolve().parent / "_no_such_dir" / "toys.json"
# 책 목록도 코드 기본값(80일 세계일주·구름빵 기본, 산타·수박은 원하면 승인)으로 고정한다 — config/books.json 을 현장에서 고쳐도
# 시험이 흔들리지 않게 (SPEC 4.4.2). 실제 파일을 검사하는 시험은 REPO_BOOKS_CONFIG 를 쓴다.
from app import book_catalog as _books  # noqa: E402

REPO_BOOKS_CONFIG = _books.CONFIG_PATH
_books.CONFIG_PATH = Path(__file__).resolve().parent / "_no_such_dir" / "books.json"

from app.clock import KST, Clock  # noqa: E402
from app.llm import MockLLM  # noqa: E402
from app.main import Store  # noqa: E402

TAGS = {"bear": ("box1", "04A1B2C3"), "dino": ("box2", "04D4E5F6"), "rabbit": ("box3", "04A7B8C9")}


@pytest.fixture
def clock():
    c = Clock()
    c.set_fixed(datetime(2026, 11, 2, 16, 0, 0, tzinfo=KST))
    return c


@pytest.fixture
def store(clock):
    return Store(llm=MockLLM(), clock=clock, scenario="normal")


@pytest.fixture
def impact_limits_1124(monkeypatch):
    """2026-12-18 이전 충격 기준: 1g 부터 세고, 2.5g 이상이 큰 충격, 움직이는 중에도 같은 기준 (SPEC 4.8).
    작은 g(1.0~1.4)로 1단계·3회 안전 모드를, 3.0g 로 큰 충격을 시험하던 흐름 시험이 그 뜻 그대로 돌게 한다."""
    for name, value in (("IMPACT_MIN_G", "1.0"), ("IMPACT_BIG_G", "2.5"),
                        ("IMPACT_MOVING_MIN_G", "1.0"), ("IMPACT_MOVING_BIG_G", "2.5")):
        monkeypatch.setenv(name, value)


def make_store(clock, scenario="normal"):
    return Store(llm=MockLLM(), clock=clock, scenario=scenario)


async def go(store, name, payload=None, role="temi"):
    res = await store.dispatch(role, name, payload or {})
    return res


async def arrive(store, mood="good", supplies="none"):
    """귀가 → 기분 → (내일 준비물 단계는 기본으로 건너뜀, SPEC 10.3) → quest_select."""
    await go(store, "child_detected")
    await go(store, "set_mood", {"mood": mood})
    if supplies and store.state["phase"] == "supplies":
        await go(store, "supplies_choose", {"how": supplies})
    return store.state


async def start_toy(store):
    await arrive(store)
    await go(store, "choose_quest", {"quest_id": "q_toy"})
    await go(store, "start_quest", {"quest_id": "q_toy"})
    await go(store, "robot_arrived", {"location": "toy_box1"})  # 첫 안내 바구니(곰돌이 집) 앞 (SPEC 11)
    return store.state


async def rfid(store, toy, present=True, reader=None):
    box, uid = TAGS[toy]
    return await go(store, "rfid", {"reader_id": reader or box, "tag_uid": uid, "present": present}, role="sim")


async def start_book(store, mood="good"):
    await arrive(store, mood)
    if store.state["refusal"]["pending_suggestion"]:
        await go(store, "answer_suggestion", {"accept": True})
    await go(store, "choose_quest", {"quest_id": "q_book"})
    await go(store, "start_quest", {"quest_id": "q_book"})
    await go(store, "present_book", {"title": "구름빵"}, role="sim")
    return store.state


def vision_on(store):
    """표지를 볼 수 있는 LLM 이 붙어 있는 것처럼 — 모의 공급자면 표지 단계에서 바로 제목을 묻는다 (SPEC 4.4.4)."""
    store.llm.provider = "anthropic"
    store.llm.status = "ok"
    store.state["llm"].update(store.llm.meta())


def quest(store, qid):
    return next(q for q in store.state["quests"] if q["id"] == qid)


def toy(store, tid):
    return next(t for t in store.state["toys"] if t["id"] == tid)


async def close_kitchen(store):
    """주방 안전문 닫기 → 닫힌 채 rules.DANGER_CLOSE_GRACE_SEC 가 지나 tick 이 해제 (SPEC 13.3).
    닫기 명령과 해제 tick 의 events·robot_actions 를 합쳐 하나의 결과처럼 돌려준다."""
    from app import rules
    from app.state import ApplyResult
    r1 = await go(store, "door", {"door_id": "kitchen", "open": False}, role="sim")
    store.clock.advance(seconds=rules.DANGER_CLOSE_GRACE_SEC)
    r2 = await go(store, "tick", {}, role="system")
    return ApplyResult(r2.state, r1.events + r2.events, r1.robot_actions + r2.robot_actions, r1.llm_requests + r2.llm_requests)


def events_of(res, kind):
    return [e for e in res.events if e.get("kind") == kind]
