"""SPEC 20.12 보내는 간격과 상관없이: 주방 D1 이 3초(또는 5초)마다 보내도 공기청정기 자동 켜기는 '나쁨 연속 2번 + 약 10초'
(사용자 결정 2026-12-15 — 예전 30초). 30초 간격은 예전과 같게(두 번째 값에서 켠다, 조금 일찍 와도), 3·5초 간격은 기준 바로 앞
값까지 그대로·기준 값에서 한 번만 켠다, 사이에 나쁨이 아닌 값·stale 이면 처음부터 다시, 시각이 없거나 이상하면 앞당기지 않는다,
시뮬레이터 「나쁨 2번 보내기」는 그대로, 자동 끄기 10분은 그대로, 상태 로그 꼬리는 "나쁨 N초째/분째", 진단 기록 파일의
env_reading 줄 솎기(등급·판단이 바뀔 때·60초에 한 줄, 다른 cmd 는 그대로), 사람이 끈 뒤 멈춤은 나쁘지 않은 값이 기준만큼 이어져야 풀린다,
도착 시각이 초 아래까지 있어도 기준보다 일찍 켜거나 풀지 않는다.
시각은 room_air 상수에서 끌어내지 않고 SPEC 20.12 문장대로 아래 숫자(ON_NEED_SEC·ON_AT·LIFT_NEED_SEC·LIFT_AT)로 못 박는다 —
흔들림·멈춤 풀기 상수가 바뀌면 시험이 따라 움직이지 않고 실패한다. 기준을 바꾸면 room_air 상수·이 숫자·SPEC 20.12 를 함께 고친다.
플러그는 mock 만 쓴다 — 실제 장치에 보내지 않는다."""
import json
from datetime import datetime, timedelta

import pytest

from app import room_air as air
from app.clock import iso, iso_exact, parse_iso
from app.eventlog import ENV_LOG_EVERY_SEC, EnvThinner, EventLog, env_log_key
from app.state import apply
from tests.conftest import go, start_toy
from tests.test_room_air import BAD, GOOD, NORMAL, drain, env, make, notes, pur, tick

FAST_STEP_SEC = 5                # 고를 수 있는 다른 간격
FASTEST_STEP_SEC = 3             # 지금 주방 D1 간격 (config.h ENV_SEND_INTERVAL_MS 3000, 2026-12-15)
OLD_STEP_SEC = 30                # 예전 간격
FAST_STEPS = [FASTEST_STEP_SEC, FAST_STEP_SEC]
DECIDED_HOLD_SEC = 10            # 사용자 결정 (2026-12-15, SPEC 20.12) — 자동 켜기 기준 10초
# SPEC 20.12 에 적은 동작 (상수에서 끌어내지 않는다)
ON_NEED_SEC = 9                  # 첫 나쁨 값부터 9초가 지난 값이면 켠다 (10초, 흔들림 1초 봐줌), 그보다 짧으면 켜지 않는다
ON_AT = {FASTEST_STEP_SEC: 9, FAST_STEP_SEC: 10, OLD_STEP_SEC: 30}   # 간격 → 첫 나쁨 값부터 켜는 값까지의 초
LIFT_NEED_SEC = 9                # 사람이 끈 멈춤: 마지막 나쁨 값부터 9초 나쁘지 않으면 푼다 (HOLD_LIFT_SEC = BAD_HOLD_SEC — Claude 제안,
                                 # 사용자 미확인, SPEC 20.12)
LIFT_AT = {FASTEST_STEP_SEC: 9, FAST_STEP_SEC: 10}                  # 간격 → 마지막 나쁨 값부터 푸는 값까지의 초
LONG_BAD_SEC = 3 * 60            # 기준보다 훨씬 긴 나쁨 (한 번만 켜는지 볼 때)
VERY_BAD = {"device_id": "panel1", "pm25": 90.0, "pm10": 160.0}
SIM_BAD = {"device_id": air.SIM_DEVICE_ID, "pm25": 60.0, "pm10": 90.0}
UPS = {"battery_mv": 8100, "input_mv": 5100, "current_ma": 350, "charging": True, "low": False, "fail": False}


@pytest.fixture
def store(clock):
    return make(clock)


def test_hold_constant_is_the_user_decision():
    assert air.BAD_HOLD_SEC == DECIDED_HOLD_SEC, (
        f"room_air.BAD_HOLD_SEC={air.BAD_HOLD_SEC} 인데 사용자 결정(SPEC 20.12)은 {DECIDED_HOLD_SEC}초 — "
        "결정이 바뀌었으면 DECIDED_HOLD_SEC·ON_*·LIFT_*·SPEC 20.12 도 고친다")


def on_index(step: int) -> int:
    """step 초마다 나쁨 값이 올 때 켜는 값의 순번 (첫 값 = 0): 3초 간격 → 3 (0·3·6·9초의 9초 값), 5초 → 2 (10초 값),
    30초 → 1 (예전처럼 두 번째 값)."""
    return ON_AT[step] // step


def on_at(step: int) -> int:
    """step 초 간격에서 첫 나쁨 값부터 켜는 값까지의 초 (3초 → 9, 5초 → 10, 30초 → 30)."""
    return ON_AT[step]


def lift_index(step: int) -> int:
    """마지막 나쁨 값 뒤 step 초마다 나쁘지 않은 값이 올 때 멈춤을 푸는 값의 순번 (마지막 나쁨 값 다음 값 = 1, 3초 → 3, 5초 → 2)."""
    return LIFT_AT[step] // step


def count_plug_sets(store):
    """플러그에 보낸 켜기·끄기를 센다 (mock 플러그를 감싼다)."""
    sent = []
    original = store.plug.set_on

    async def counting(on):
        sent.append(on)
        return await original(on)

    store.plug.set_on = counting
    return sent


async def bad_every(store, step, until_sec, values=None):
    """0초부터 until_sec 까지 step 초마다 나쁨 값 (첫 값은 지금)."""
    for i, _ in enumerate(range(0, until_sec + 1, step)):
        if i:
            store.clock.advance(seconds=step)
        await env(store, values or BAD)
    await drain(store)


def env_lines(tmp_path, cmd="env_reading"):
    rows = [json.loads(line) for p in sorted(tmp_path.glob("*.jsonl")) for line in p.read_text(encoding="utf-8").splitlines()]
    return [r for r in rows if r["cmd"] == cmd]


# ================================================================ 1) 30초 간격은 예전과 같다
async def test_old_cadence_turns_on_at_second_report(store):
    # Arrange
    assert on_index(OLD_STEP_SEC) == air.BAD_STREAK - 1                # 30초 간격이면 기준이 두 번째 값 안에 든다
    sent = count_plug_sets(store)
    await env(store)
    assert pur(store)["state"] == "unknown"
    # Act
    store.clock.advance(seconds=OLD_STEP_SEC)
    await env(store)
    await drain(store)
    # Assert
    assert pur(store)["state"] == "on" and pur(store)["by"] == "auto" and sent == [True]


@pytest.mark.parametrize("gap", [OLD_STEP_SEC - 1, DECIDED_HOLD_SEC, ON_NEED_SEC],
                         ids=["old_cadence_a_bit_early", "exactly_hold", "early_within_jitter"])
async def test_two_reports_with_small_jitter_still_turn_on(store, gap):
    # 보드 타이머·네트워크로 두 값 사이가 간격(30초)이나 기준보다 조금 짧게 도착해도(흔들림 폭 안) 두 번째 값에서 켠다
    await env(store)
    store.clock.advance(seconds=gap)
    await env(store)
    await drain(store)
    assert pur(store)["state"] == "on"


async def test_two_reports_just_inside_hold_do_not_turn_on(store):
    # 흔들림 폭보다 1초 더 짧으면 아직 켜지 않는다 (연속 2번은 됐다)
    await env(store)
    store.clock.advance(seconds=ON_NEED_SEC - 1)
    await env(store)
    await drain(store)
    assert store.state["room_air"]["bad_count"] == air.BAD_STREAK and pur(store)["state"] == "unknown"


# ================================================================ 2) 3초·5초 간격
@pytest.mark.parametrize("step", FAST_STEPS)
async def test_fast_cadence_waits_until_bad_for_hold_seconds(store, step):
    # Arrange
    sent = count_plug_sets(store)
    # Act: 기준 바로 앞 값까지 나쁨 (3초 간격이면 0·3·6초, 5초 간격이면 0·5초)
    await bad_every(store, step, on_at(step) - step)
    # Assert: 연속 횟수는 넘었지만 아직 기준 시간이 안 됐다
    count = store.state["room_air"]["bad_count"]
    assert count == on_index(step) and count >= air.BAD_STREAK
    assert pur(store)["state"] == "unknown" and sent == []
    # Act: 기준 값 (3초 간격이면 9초째, 5초 간격이면 10초째)
    store.clock.advance(seconds=step)
    await env(store)
    await drain(store)
    # Assert
    assert pur(store)["state"] == "on" and pur(store)["by"] == "auto" and sent == [True]


@pytest.mark.parametrize("step", FAST_STEPS)
async def test_fast_cadence_turns_on_only_once(store, step):
    # Arrange
    sent = count_plug_sets(store)
    start = store.clock.now()
    # Act: step 초마다 나쁨 3분
    await bad_every(store, step, LONG_BAD_SEC)
    # Assert: 기준 값에서 한 번 켰고, 그 뒤 3분 동안 다시 보내지 않았다
    assert pur(store)["state"] == "on" and sent == [True]
    assert datetime.fromisoformat(pur(store)["since"]) - start == timedelta(seconds=on_at(step))
    asks = [x for x in store.state["log"] if x["text"] == "공기청정기 켜기 요청 (자동)"]
    assert len(asks) == 1
    assert len([n for n in store.state["parent"]["notifications"] if n["body"].endswith("공기청정기를 켰어요.")]) == 1


@pytest.mark.parametrize("step", FAST_STEPS)
def test_fast_cadence_does_not_resend_while_pending(clock, step):
    # 순수 reducer: 플러그 답을 기다리는 사이(step 초마다 값) 다시 보내지 않는다 — 요청은 기준 값에서 한 번
    store = make(clock)
    st, now, requests = store.state, clock.now(), []
    for i in range(0, 60, step):
        r = apply(st, "sim", "env_reading", BAD, now + timedelta(seconds=i))
        requests += [(i, x["ctx"]) for x in r.svc_requests if x["fn"] == "plug"]
        st = r.state
    assert requests == [(on_at(step), {"want": "on", "by": "auto"})] and st["room_air"]["purifier"]["pending"] == "on"


# ================================================================ 3) 처음부터 다시 세는 때
@pytest.mark.parametrize("between", [GOOD, NORMAL])
@pytest.mark.parametrize("step", FAST_STEPS)
async def test_not_bad_reading_in_between_restarts_the_streak(store, step, between):
    # Arrange: 기준 바로 앞까지 나쁨, 그 사이 나쁘지 않은 값 하나
    await bad_every(store, step, on_at(step) - step)
    store.clock.advance(seconds=step)
    await env(store, between)
    assert store.state["room_air"]["bad_since"] is None and store.state["room_air"]["bad_count"] == 0
    # Act: 다시 기준 바로 앞까지 나쁨
    store.clock.advance(seconds=step)
    await bad_every(store, step, on_at(step) - step)
    # Assert: 처음 나쁨 값부터 치면(2 × on_at 초) 기준을 넘었지만 켜지 않는다
    assert 2 * on_at(step) >= ON_NEED_SEC and pur(store)["state"] == "unknown"
    store.clock.advance(seconds=step)
    await env(store)
    await drain(store)
    assert pur(store)["state"] == "on"


@pytest.mark.parametrize("step", FAST_STEPS)
async def test_stale_restarts_the_streak(store, step):
    # Arrange: 기준 바로 앞까지 나쁨, 그 뒤 값이 끊겨 stale
    await bad_every(store, step, on_at(step) - step)
    await tick(store, seconds=air.STALE_SEC + 1)
    ra = store.state["room_air"]
    assert ra["status"] == "stale" and ra["bad_count"] == 0 and ra["bad_since"] is None
    # Act: 다시 오기 시작한 나쁨 값 — 기준 바로 앞까지
    await bad_every(store, step, on_at(step) - step)
    # Assert: stale 앞의 나쁨은 치지 않는다
    assert pur(store)["state"] == "unknown"
    store.clock.advance(seconds=step)
    await env(store)
    await drain(store)
    assert pur(store)["state"] == "on"


@pytest.mark.parametrize("step", FAST_STEPS)
async def test_worse_grade_keeps_the_streak(store, step):
    # 나쁨 → 매우 나쁨은 같은 나쁨 이상이라 이어서 센다: 기준 바로 앞까지 나쁨, 기준 값은 매우 나쁨
    await bad_every(store, step, on_at(step) - step)
    assert pur(store)["state"] == "unknown"
    store.clock.advance(seconds=step)
    await env(store, VERY_BAD)
    await drain(store)
    assert store.state["room_air"]["grade"] == "매우 나쁨" and pur(store)["state"] == "on"


# ================================================================ 4) 시각이 없거나 이상할 때 (앞당기지 않는다)
NOW_ISO = "2026-11-02T16:00:00+09:00"


def streak(**kw):
    base = air.updated(None, air.clean_reading(BAD), NOW_ISO)
    return {**base, **kw}


@pytest.mark.parametrize("since", [None, "", "아무 글", 12345, "2026-11-02T16:10:00+09:00"])
def test_odd_bad_since_restarts_from_now(since):
    # Arrange: 연속 3번째인데 시작 시각이 없거나·읽을 수 없거나·지금보다 뒤
    old = streak(bad_count=2, bad_since=since)
    # Act
    new = air.updated(old, air.clean_reading(BAD), NOW_ISO)
    # Assert
    assert new["bad_count"] == 3 and new["bad_since"] == NOW_ISO and old["bad_since"] == since


@pytest.mark.parametrize("since", [None, "아무 글", 12345, "2026-11-02T16:10:00+09:00"])
def test_auto_want_never_fires_on_odd_bad_since(clock, since):
    ra = streak(bad_count=5, bad_since=since)
    assert not air.bad_held(ra, clock.now()) and air.auto_want(ra, clock.now()) is None


def test_bad_held_needs_both_count_and_time(clock):
    now = clock.now()
    enough = (now - timedelta(seconds=ON_NEED_SEC)).isoformat()
    assert not air.bad_held(streak(bad_count=air.BAD_STREAK - 1, bad_since=enough), now)   # 기준 시간은 됐지만 한 번뿐
    assert not air.bad_held(streak(bad_count=9, bad_since=now.isoformat()), now)           # 여러 번이지만 방금 시작
    assert air.bad_held(streak(bad_count=air.BAD_STREAK, bad_since=enough), now)


def test_bad_held_boundary_is_nine_seconds(clock):
    # 첫 나쁨 값부터 9초(10초 − 흔들림 1초)면 켜고, 1초·1밀리초 모자라면 켜지 않는다
    now = clock.now()
    since = lambda secs: streak(bad_count=air.BAD_STREAK, bad_since=(now - timedelta(seconds=secs)).isoformat())  # noqa: E731
    assert air.bad_held(since(ON_NEED_SEC), now) and air.auto_want(since(ON_NEED_SEC), now) == "on"
    for short in (ON_NEED_SEC - 1, ON_NEED_SEC - 0.001):
        assert not air.bad_held(since(short), now) and air.auto_want(since(short), now) is None


def test_naive_bad_since_is_read_as_kst(clock):
    now = clock.now()
    naive = (now - timedelta(seconds=40)).replace(tzinfo=None).isoformat()
    assert air.bad_secs(streak(bad_count=2, bad_since=naive), now) == pytest.approx(40)


def test_stale_and_initial_have_no_bad_since(clock):
    assert air.initial()["bad_since"] is None
    ra = streak(bad_count=2, bad_since=NOW_ISO, updated_at=NOW_ISO)
    s = air.stale(ra, clock.now() + timedelta(seconds=air.STALE_SEC + 1))
    assert s["bad_since"] is None and ra["bad_since"] == NOW_ISO


# ================================================================ 5) 시뮬레이터 「나쁨 2번 보내기」는 그대로
async def test_sim_bad_twice_button_still_turns_on_at_once(store):
    await env(store, SIM_BAD)
    await env(store, SIM_BAD)
    await drain(store)
    assert pur(store)["state"] == "on" and pur(store)["by"] == "auto"


async def test_board_readings_at_the_same_instant_do_not_turn_on(store):
    await env(store)
    await env(store)
    await drain(store)
    assert pur(store)["state"] == "unknown"


# ================================================================ 6) 자동 끄기 10분은 그대로
async def test_auto_off_after_ten_good_minutes_with_fast_cadence(store):
    # Arrange: 자동으로 켜졌다
    await bad_every(store, FAST_STEP_SEC, on_at(FAST_STEP_SEC))
    assert pur(store)["state"] == "on"
    # Act: 5초마다 좋음 10분
    store.clock.advance(seconds=FAST_STEP_SEC)
    await env(store, GOOD)
    for _ in range(air.AUTO_OFF_GOOD_SEC // FAST_STEP_SEC):
        store.clock.advance(seconds=FAST_STEP_SEC)
        await env(store, GOOD)
    # Assert: 딱 10분은 아직, 그다음 값에서 끈다
    assert pur(store)["state"] == "on"
    store.clock.advance(seconds=FAST_STEP_SEC)
    await env(store, GOOD)
    await drain(store)
    assert pur(store)["state"] == "off" and pur(store)["by"] == "auto"


# ================================================================ 7) 상태 로그 꼬리는 시간으로
def test_bad_for_text_uses_elapsed_time(clock):
    now = clock.now()
    at = lambda secs: streak(bad_count=2, bad_since=(now - timedelta(seconds=secs)).isoformat())  # noqa: E731
    on_secs = on_at(FASTEST_STEP_SEC)                                      # D1 간격에서 자동으로 켜는 때 (지금 9초)
    assert air.bad_for_text(at(0), now) is None
    assert air.bad_for_text(at(on_secs), now) == f"나쁨 {on_secs}초째"
    assert air.bad_for_text(at(185), now) == "나쁨 3분째"
    assert air.bad_for_text({**at(185), "grade": "보통"}, now) is None


async def test_state_log_line_shows_time_not_count(store):
    # Arrange: 5초마다 나쁨 2분
    await bad_every(store, FAST_STEP_SEC, 120)
    # Act: 매우 나쁨으로 바뀌어 등급 줄이 남는다
    store.clock.advance(seconds=FAST_STEP_SEC)
    await env(store, VERY_BAD)
    # Assert
    texts = [x["text"] for x in store.state["log"] if x["kind"] == "air" and "(초미세먼지" in x["text"]]
    assert texts[0] == "방 공기 나쁨 (초미세먼지 41, 미세먼지 55)"                     # 막 시작한 나쁨엔 꼬리 없음
    assert texts[-1] == "방 공기 매우 나쁨 (초미세먼지 90, 미세먼지 160) · 나쁨 2분째"
    assert not any("연속" in t for t in texts)


# ================================================================ 8) 진단 기록 파일 솎기
@pytest.fixture
def logged(clock, tmp_path):
    return make(clock, eventlog=EventLog(directory=tmp_path, enabled=True))


async def test_same_grade_readings_are_logged_once_a_minute(logged, tmp_path):
    # Act: 5초마다 '보통' 3분 (값 37개)
    for i in range(37):
        if i:
            logged.clock.advance(seconds=FAST_STEP_SEC)
        await env(logged, NORMAL)
    # Assert: 0·60·120·180초 네 줄, 뒤의 줄은 건너뛴 값 수를 적는다
    lines = env_lines(tmp_path)
    assert len(lines) == 4
    assert "skipped" not in lines[0] and [x.get("skipped") for x in lines[1:]] == [11, 11, 11]


@pytest.mark.parametrize("step", FAST_STEPS)
async def test_grade_change_and_auto_on_are_always_logged(logged, tmp_path, step):
    # Arrange
    await env(logged, NORMAL)
    start = logged.clock.now()
    # Act: step 초 뒤 나쁨(등급 바뀜), 기준 값에서 자동 켜기(판단·말·플러그 요청), 그 뒤 켜짐 상태로 바뀐 첫 값
    for _ in range(on_index(step) + 2):
        logged.clock.advance(seconds=step)
        await env(logged, BAD)
    await drain(logged)
    # Assert
    lines = env_lines(tmp_path)
    ts = [datetime.fromisoformat(x["ts"]) - start for x in lines]
    assert len(lines) == 4
    assert lines[1]["payload"]["pm25"] == 41.0 and ts[1] == timedelta(seconds=step)       # 나쁨으로 바뀐 값
    assert lines[2]["says"] == [air.LINE_ON_OUT_UNKNOWN] and ts[2] == timedelta(seconds=step + on_at(step))  # 자동 켜기
    assert lines[2]["skipped"] == on_index(step) - 1                                       # 그 사이 나쁨 값은 건너뜀
    assert ts[3] == timedelta(seconds=step + on_at(step) + step)                           # 켜짐으로 바뀐 뒤의 첫 값


async def test_bad_readings_are_logged_once_a_minute_with_skip_count(logged, tmp_path):
    # Act: 같은 오류(값 범위 밖)가 5초마다 1분
    for i in range(13):
        if i:
            logged.clock.advance(seconds=FAST_STEP_SEC)
        with pytest.raises(ValueError):
            await go(logged, "env_reading", {"pm25": 41, "pm10": 5000}, role="sim")
    # Assert
    lines = env_lines(tmp_path)
    assert len(lines) == 2 and all("pm10" in x["error"] for x in lines) and lines[1]["skipped"] == 11


async def test_other_commands_are_not_thinned(logged, tmp_path):
    for i in range(6):
        logged.clock.advance(seconds=FAST_STEP_SEC)
        await go(logged, "ups_reading", UPS, role="sim")
        await env(logged, NORMAL)
    assert len(env_lines(tmp_path, "ups_reading")) == 6 and len(env_lines(tmp_path)) == 1


def test_thinner_keeps_line_when_clock_goes_back(clock):
    # Arrange
    thinner, now, key = EnvThinner(), clock.now(), ("x",)
    assert thinner.keep(now, key, acted=False) == 0
    assert thinner.keep(now + timedelta(seconds=10), key, acted=False) is None
    # Act / Assert: 시계가 뒤로 가면 남긴다, 60초가 지나도 남긴다, 무언가를 했으면(acted) 남긴다
    assert thinner.keep(now - timedelta(seconds=5), key, acted=False) == 1
    assert thinner.keep(now - timedelta(seconds=5) + timedelta(seconds=ENV_LOG_EVERY_SEC), key, acted=False) == 0
    assert thinner.keep(now + timedelta(seconds=ENV_LOG_EVERY_SEC + 1), key, acted=True) == 0


# ================================================================ 9) 플러그 없을 때의 판단 줄도 남긴다 (리뷰 뒤 보강)
async def test_auto_decision_without_plug_is_logged_while_screen_busy(clock, tmp_path):
    # Arrange: 플러그 없음, 퀘스트 중 — 자동 켜기 판단은 말을 미루고(pending_line) 부모에게만 알린다
    store = make(clock, provider="off", eventlog=EventLog(directory=tmp_path, enabled=True))
    await start_toy(store)
    await env(store, NORMAL)
    decided_at = store.clock.now() + timedelta(seconds=FAST_STEP_SEC + on_at(FAST_STEP_SEC))   # 5초째 나쁨 시작 → 기준 값
    # Act: 5초마다 나쁨 1분
    for _ in range(12):
        store.clock.advance(seconds=FAST_STEP_SEC)
        await env(store, BAD)
    # Assert: 판단한 값의 줄이 진단 기록 파일에 있다
    assert store.state["phase"] == "quest_running" and store.state["room_air"]["pending_line"]["at"] == decided_at.isoformat()
    assert len(notes(store, air.NOTE_TITLE)) == 1
    assert decided_at in [datetime.fromisoformat(x["ts"]) for x in env_lines(tmp_path)]


def test_env_log_key_sees_newly_deferred_air_talk():
    # 미룬 말이 생기거나(10분 뒤 버린 다음) 다시 생기면 '판단이 바뀜'
    ra = air.initial("off")
    later = "2026-11-02T16:11:00+09:00"
    keys = [env_log_key({"room_air": {**ra, "pending_line": pl}}, None)
            for pl in (None, {"text": air.LINE_NO_PURIFIER, "at": NOW_ISO}, {"text": air.LINE_NO_PURIFIER, "at": later})]
    assert len(set(keys)) == 3


# ================================================================ 10) 사람이 끈 뒤의 자동 켜기 멈춤도 시간으로 푼다 (리뷰 뒤 보강)
BORDER_BAD = {"device_id": "panel1", "pm25": 37.0, "pm10": 40.0}    # '나쁨' 경계 바로 위 (보통은 35까지)
BORDER_OK = {"device_id": "panel1", "pm25": 35.0, "pm10": 40.0}     # 경계에서 잠깐 내려간 '보통'


async def parent_off_after_auto_on(store, step):
    """step 초마다 경계 나쁨 → 기준 값에서 자동으로 켜짐 → 부모가 끔(auto_hold)."""
    await bad_every(store, step, on_at(step), BORDER_BAD)
    assert pur(store)["state"] == "on" and pur(store)["by"] == "auto"
    await go(store, "purifier_set", {"on": False}, role="parent")
    await drain(store)
    assert pur(store)["state"] == "off" and pur(store)["auto_hold"]


@pytest.mark.parametrize("step", FAST_STEPS)
async def test_short_dip_does_not_lift_parent_off_at_fast_cadence(store, step):
    # Arrange
    await parent_off_after_auto_on(store, step)
    # Act: 멈춤을 푸는 값 바로 앞까지만 '보통'(3초 간격이면 3·6초 두 번, 5초 간격이면 5초 한 번), 그 뒤 step 초마다 나쁨 1분
    dips = lift_index(step) - 1
    assert dips >= 1
    for _ in range(dips):
        store.clock.advance(seconds=step)
        await env(store, BORDER_OK)
    for _ in range(60 // step):
        store.clock.advance(seconds=step)
        await env(store, BORDER_BAD)
    await drain(store)
    # Assert: 부모가 끈 것을 되돌리지 않는다
    p = pur(store)
    assert p["state"] == "off" and p["by"] == "parent" and p["auto_hold"] and store.plug.mock_on is False


@pytest.mark.parametrize("step", FAST_STEPS)
async def test_hold_lifts_after_hold_seconds_not_bad_at_fast_cadence(store, step):
    # Arrange: 마지막 나쁨 값 뒤 부모가 껐다
    await parent_off_after_auto_on(store, step)
    # Act: 멈춤을 푸는 값 바로 앞까지 step 초마다 '보통' (3초 간격이면 3·6초, 5초 간격이면 5초)
    for _ in range(lift_index(step) - 1):
        store.clock.advance(seconds=step)
        await env(store, NORMAL)
    # Assert: 아직 멈춤
    assert pur(store)["auto_hold"]
    # Act: 멈춤을 푸는 값 (3초 간격이면 9초째, 5초 간격이면 10초째 — 흔들림 봐줌)
    store.clock.advance(seconds=step)
    await env(store, NORMAL)
    # Assert: 풀렸고, 다시 나쁨이 기준만큼 이어지면 자동으로 켠다
    assert pur(store)["auto_hold"] is None
    store.clock.advance(seconds=step)
    await bad_every(store, step, on_at(step), BORDER_BAD)
    assert pur(store)["state"] == "on" and pur(store)["by"] == "auto"


def test_hold_lifts_boundary_is_nine_seconds(clock):
    # 마지막 나쁨 값부터 9초 나쁘지 않으면 풀고, 1초·1밀리초 모자라면 풀지 않는다
    now = clock.now()
    last_bad = lambda secs: (now - timedelta(seconds=secs)).isoformat()  # noqa: E731
    assert air.hold_lifts("보통", last_bad(LIFT_NEED_SEC), "panel1", now.isoformat())
    for short in (LIFT_NEED_SEC - 1, LIFT_NEED_SEC - 0.001):
        assert not air.hold_lifts("보통", last_bad(short), "panel1", now.isoformat())


async def test_sim_not_bad_value_lifts_hold_at_once(store):
    # 시뮬레이터 「좋음 보내기」는 시간 조건 없이 바로 푼다 (「나쁨 2번 보내기」와 같게)
    await parent_off_after_auto_on(store, FASTEST_STEP_SEC)
    await env(store, {**GOOD, "device_id": air.SIM_DEVICE_ID})
    assert pur(store)["auto_hold"] is None


@pytest.mark.parametrize("last_bad", ["아무 글", 12345, "2026-11-02T16:10:00+09:00"])
def test_odd_last_bad_at_keeps_hold_and_restarts_from_now(last_bad):
    # Arrange: 사람이 끈 멈춤이 있고, 마지막 나쁨 시각이 읽을 수 없거나 지금보다 뒤(시계가 뒤로 감)
    old = {**streak(last_bad_at=last_bad), "purifier": {**air.initial_purifier("mock"), "auto_hold": NOW_ISO}}
    # Act
    new = air.updated(old, air.clean_reading(NORMAL), NOW_ISO)
    # Assert: 앞당겨 풀지 않고 지금부터 다시 센다 (old 는 그대로)
    assert new["purifier"]["auto_hold"] == NOW_ISO and new["last_bad_at"] == NOW_ISO and old["last_bad_at"] == last_bad


def test_last_bad_at_follows_bad_readings_and_stays_through_not_bad():
    first = air.updated(None, air.clean_reading(BAD), NOW_ISO)
    later = "2026-11-02T16:00:05+09:00"
    after = air.updated(first, air.clean_reading(NORMAL), later)
    assert air.initial()["last_bad_at"] is None and first["last_bad_at"] == NOW_ISO and after["last_bad_at"] == NOW_ISO


async def test_parent_off_can_come_back_on_after_lift_and_new_bad_streak(store):
    # SPEC 20.12 멈춤 풀기(Claude 제안, 사용자 미확인)의 비용을 숫자로 남긴다: 3초 간격·경계 값이면 부모가 끈 뒤
    # '보통' 3·6·9초(9초 값에서 풀림) → 나쁨 12·15·18·21초 → 21초 값에서 다시 자동으로 켠다
    step = FASTEST_STEP_SEC
    await parent_off_after_auto_on(store, step)
    off_at = store.clock.now()
    sent = count_plug_sets(store)
    for _ in range(lift_index(step)):
        store.clock.advance(seconds=step)
        await env(store, BORDER_OK)
    assert pur(store)["auto_hold"] is None
    for _ in range(on_index(step) + 1):
        store.clock.advance(seconds=step)
        await env(store, BORDER_BAD)
    await drain(store)
    p = pur(store)
    assert p["state"] == "on" and p["by"] == "auto" and sent == [True]
    assert datetime.fromisoformat(p["since"]) - off_at == timedelta(seconds=LIFT_AT[step] + step + ON_AT[step]) == timedelta(seconds=21)


# ================================================================ 11) 초 아래 도착 시각 (리뷰 뒤 보강 — 나쁨 시각을 초로 잘라 남기면
#                                                                    자른 만큼 일찍 켜고 일찍 풀었다)
def later(store, ms):
    store.clock.set_fixed(store.clock.now() + timedelta(milliseconds=ms))


def test_iso_exact_keeps_sub_seconds_and_matches_iso_on_whole_seconds(clock):
    whole = clock.now()
    assert iso_exact(whole) == iso(whole)
    assert parse_iso(iso_exact(whole + timedelta(milliseconds=300))) - whole == timedelta(milliseconds=300)


def test_updated_keeps_sub_second_bad_times_but_whole_second_updated_at(clock):
    now = clock.now() + timedelta(milliseconds=950)
    ra = air.updated(None, air.clean_reading(BAD), iso(now), iso_exact(now))
    assert ra["updated_at"] == iso(now)
    assert parse_iso(ra["bad_since"]) == now and parse_iso(ra["last_bad_at"]) == now


@pytest.mark.parametrize("offset_ms", [0, 300, 500, 950])
async def test_sub_second_arrivals_never_turn_on_before_nine_seconds(store, offset_ms):
    # 2.9초마다 나쁨, 첫 값이 16:00:00.xxx — 0·2.9·5.8·8.7초 값으로는 켜지 않고 11.6초 값에서 켠다 (초를 자르면 8.7초 값에서 켰다)
    later(store, offset_ms)
    start, sent, fired = store.clock.now(), count_plug_sets(store), []
    for i in range(6):
        if i:
            later(store, 2900)
        await env(store)
        await drain(store)
        if sent and not fired:
            fired.append(store.clock.now() - start)
    assert sent == [True] and fired == [timedelta(milliseconds=11600)]


@pytest.mark.parametrize("offset_ms", [0, 300, 950])
async def test_three_second_cadence_with_sub_second_start_turns_on_at_nine_seconds(store, offset_ms):
    later(store, offset_ms)
    start = store.clock.now()
    await bad_every(store, FASTEST_STEP_SEC, ON_AT[FASTEST_STEP_SEC] - FASTEST_STEP_SEC)
    assert pur(store)["state"] == "unknown"
    store.clock.advance(seconds=FASTEST_STEP_SEC)
    await env(store)
    await drain(store)
    assert pur(store)["state"] == "on" and store.clock.now() - start == timedelta(seconds=ON_AT[FASTEST_STEP_SEC])


async def test_sub_second_last_bad_does_not_lift_parent_off_early(store):
    # 경계 나쁨 0.9·3.9·6.9·9.9초 → 9.9초 값에서 자동으로 켬 → 부모가 끔. '보통' 18.0초(마지막 나쁨에서 8.1초)는 아직, 18.9초(9.0초)에 푼다
    later(store, 900)
    await parent_off_after_auto_on(store, FASTEST_STEP_SEC)
    last_bad = parse_iso(store.state["room_air"]["last_bad_at"])
    assert last_bad == store.clock.now()
    later(store, 8100)
    await env(store, BORDER_OK)
    assert pur(store)["auto_hold"]
    later(store, 900)
    await env(store, BORDER_OK)
    assert pur(store)["auto_hold"] is None and (store.clock.now() - last_bad).total_seconds() == LIFT_NEED_SEC
