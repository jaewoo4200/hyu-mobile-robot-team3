"""충격 기준 (SPEC 4.8, 2026-12-18 현장 보정 전 반영안).
이동 중 4.19·2.53g 로 가던 이동이 멈추고, 시킨 움직임이 없을 때도 3.26·2.64g 로 안전 모드·자동 통화가 잘못 켜졌다 →
작은 흔들림은 기록만, 움직이는 중·직후(돌기·'날 봐'·영상통화 포함)는 기준을 올린다. 보드는 2.2g 넘는 것만 보낸다.
기본값은 conftest 가 코드 기본값으로 고정한다."""
import logging
from datetime import datetime, timedelta

import pytest

from app import rules
from app.clock import KST, iso_exact
from app.seed import build_state
from app.state import LOOK_TASK_SEC, LOOK_TURN_TASK_SEC, TURN_MOTION_SEC, apply
from tests.conftest import arrive, events_of, go

NOW = datetime(2026, 12, 18, 17, 0, 0, tzinfo=KST)


def fresh_state() -> dict:
    return build_state("normal", NOW)


def moving_state(**robot) -> dict:
    """로봇 칸만 바꾼 새 상태 (가는 중·따라가는 중 등)."""
    st = fresh_state()
    st["robot"] = {**st["robot"], **robot}
    return st


def hit(st: dict, g: float, at: datetime = NOW):
    return apply(st, "sim", "impact", {"g": g}, at)


def actions(res) -> list:
    return [a["action"] for a in res.robot_actions]


def last_log(res) -> str:
    return res.state["log"][-1]["text"]


def assert_ignored(res, before: dict) -> None:
    s = res.state["safety"]
    assert actions(res) == [] and res.events == []
    assert s["impacts"] == before["safety"]["impacts"] and s["impact_stage"] == 0 and s["safety_mode"] is False
    assert res.state["overlay"] is None and res.state["call"]["status"] == "none"
    assert last_log(res).startswith("작은 흔들림 무시")


def assert_stage1(res) -> None:
    s = res.state["safety"]
    assert s["impact_stage"] == 1 and s["safety_mode"] is False and res.state["overlay"] == "safety_hold"
    assert actions(res) == ["stop", "backoff"] and "화났어" in res.state["dialog"]["temi_says"]
    assert res.state["call"]["status"] == "none"


def assert_safety_with_call(res) -> None:
    s = res.state["safety"]
    assert s["impact_stage"] == 3 and s["safety_mode"] is True and res.state["overlay"] == "safety_hold"
    assert actions(res) == ["stop"] and "멈출게" in res.state["dialog"]["temi_says"]
    assert res.state["call"]["status"] == "ringing" and res.state["call"]["auto"] is True
    assert any(e["level"] == "danger" for e in events_of(res, "notify"))


# ---------------------------------------------------------------- 서 있을 때
def test_board_minimum_report_while_standing_is_only_logged():
    """보드는 |a| − 1g > 1.2g 일 때만 보낸다 → 실제 보고의 가장 작은 값(2.2g)은 서 있을 때 최소(3.5g) 아래다."""
    # Arrange
    st = fresh_state()
    # Act
    res = hit(st, 2.2)
    # Assert
    assert_ignored(res, st)
    assert last_log(res) == "작은 흔들림 무시 2.2g (기준 3.5g, 서 있음)"
    assert rules.IMPACT_MIN_G > 2.2


def test_stationary_4g_is_stage1():
    res = hit(fresh_state(), 4.0)
    assert_stage1(res)
    assert last_log(res) == "충격 감지 4.0g → 1단계 (기준 3.5g · 큰 충격 6.0g, 서 있음, 10분 내 1회)"


def test_stationary_6_5g_is_safety_mode_with_auto_call():
    res = hit(fresh_state(), 6.5)
    assert_safety_with_call(res)
    assert "안전 모드(큰 충격)" in last_log(res) and "서 있음" in last_log(res)


def test_field_values_from_2026_12_18_while_stationary():
    """시킨 움직임 없이 온 현장 값 2.64·3.26g 는 서 있을 때 기록만, 4.19g 도 1단계까지만 — 자동 통화는 하지 않는다."""
    for g in (2.64, 3.26):
        st = fresh_state()
        assert_ignored(hit(st, g), st)
    res = hit(fresh_state(), 4.19)
    assert res.state["safety"]["impact_stage"] == 1 and res.state["call"]["status"] == "none"


# ---------------------------------------------------------------- 움직이는 중
@pytest.mark.parametrize("robot", [
    {"moving_to": "entrance"},
    {"task": {"kind": "follow", "to": None, "step": "going", "at": "2026-12-18T16:59:50+09:00"}},
    {"task": {"kind": "route", "to": "toy1", "step": "going", "at": "2026-12-18T16:59:50+09:00"}},
])
def test_moving_4_2g_is_ignored(robot):
    st = moving_state(**robot)
    res = hit(st, 4.2)
    assert_ignored(res, st)
    assert last_log(res) == "작은 흔들림 무시 4.2g (기준 6.0g, 움직이는 중)"


def test_moving_7g_is_stage1():
    res = hit(moving_state(moving_to="entrance"), 7.0)
    assert_stage1(res)
    assert "1단계 (기준 6.0g · 큰 충격 9.0g, 움직이는 중" in last_log(res)
    assert res.state["robot"]["moving_to"] is None   # 1단계는 멈춘다 (가던 곳은 없다)


def test_moving_9_5g_is_safety_mode():
    res = hit(moving_state(moving_to="entrance"), 9.5)
    assert_safety_with_call(res)
    assert "안전 모드(큰 충격)" in last_log(res) and "움직이는 중" in last_log(res)


# ---------------------------------------------------------------- 움직임 직후 (도착·멈춤·돌기)
def test_within_grace_after_arrival_is_ignored_and_counted_after_grace():
    # Arrange: 입구로 가다가 도착
    arrived = apply(moving_state(moving_to="entrance"), "temi", "robot_arrived", {"location": "entrance"}, NOW).state
    assert arrived["robot"]["moving_to"] is None and arrived["robot"]["motion_changed_at"] == iso_exact(NOW)
    # Act + Assert: 2초 뒤는 아직 직후 — 움직일 때 기준
    soon = hit(arrived, 4.2, NOW + timedelta(seconds=2))
    assert_ignored(soon, arrived)
    assert "움직임 2.0초 뒤" in last_log(soon)
    # 직후 여유가 지나면 서 있을 때 기준
    later = hit(soon.state, 4.2, NOW + timedelta(seconds=rules.IMPACT_MOTION_GRACE_SEC))
    assert_stage1(later)
    assert "서 있음" in last_log(later)


def test_within_grace_after_failed_move_is_ignored():
    stopped = apply(moving_state(moving_to="entrance"), "temi", "robot_failed", {"location": "entrance", "reason": "abort"}, NOW).state
    res = hit(stopped, 4.0, NOW + timedelta(seconds=1))
    assert_ignored(res, stopped)


def test_turn_counts_as_moving_until_it_should_have_ended():
    """돌기는 끝 보고가 없다 → 끝날 무렵(지금 + TURN_MOTION_SEC)부터 직후 여유를 센다."""
    st = fresh_state()
    st["robot"] = {**st["robot"], "motion_changed_at": iso_exact(NOW + timedelta(seconds=TURN_MOTION_SEC))}
    turning = hit(st, 4.0, NOW + timedelta(seconds=2))
    assert_ignored(turning, st)
    assert "도는 중" in last_log(turning)
    after = hit(st, 4.0, NOW + timedelta(seconds=TURN_MOTION_SEC + rules.IMPACT_MOTION_GRACE_SEC))
    assert_stage1(after)


def test_unreadable_motion_time_counts_as_stationary(caplog):
    st = fresh_state()
    st["robot"] = {**st["robot"], "motion_changed_at": "어제쯤"}
    with caplog.at_level(logging.WARNING, logger="temiquest.rules"):
        res = hit(st, 4.0)
    assert_stage1(res)
    assert any("motion_changed_at" in r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------- 움직임 시각 기록 (state.apply)
async def test_motion_time_is_recorded_on_goto_and_arrival(store, clock):
    await arrive(store)
    await go(store, "remote_connect", {"on": True}, role="parent")
    res = await go(store, "remote_goto", {"location": "entrance"}, role="parent")
    assert "goto" in actions(res) and store.state["robot"]["motion_changed_at"] == iso_exact(clock.now())
    clock.advance(seconds=30)
    # 가는 중 4.2g 는 무시, 도착 보고 시각이 새로 적힌다
    res = await go(store, "impact", {"g": 4.2}, role="sim")
    assert res.robot_actions == [] and store.state["safety"]["impacts"] == []
    await go(store, "robot_arrived", {"location": "entrance"})
    assert store.state["robot"]["motion_changed_at"] == iso_exact(clock.now())


async def test_follow_start_and_stop_are_recorded(store, clock):
    await arrive(store)
    await go(store, "child_say", {"text": "따라와"})
    assert store.state["robot"]["task"]["kind"] == "follow"
    started = store.state["robot"]["motion_changed_at"]
    assert started == iso_exact(clock.now())
    clock.advance(seconds=20)
    res = await go(store, "impact", {"g": 5.0}, role="sim")   # 따라가는 중 → 움직일 때 기준(6g)
    assert res.robot_actions == [] and store.state["safety"]["impacts"] == []
    await go(store, "child_say", {"text": "멈춰"})
    assert store.state["robot"]["motion_changed_at"] == iso_exact(clock.now())


async def test_stop_while_standing_and_head_tilt_do_not_open_grace(store, clock):
    # Arrange: 귀가 맞이로 입구에 도착해 서 있는 Temi
    await arrive(store)
    await go(store, "robot_arrived", {"location": store.state["robot"]["moving_to"]})
    arrived_at = store.state["robot"]["motion_changed_at"]
    clock.advance(seconds=10)
    # Act: 서 있을 때의 '멈춰'(몸이 움직이지 않는다)와 고개 들기
    stop = await go(store, "child_say", {"text": "멈춰"})
    tilt = await go(store, "child_say", {"text": "고개 들어"})
    # Assert
    assert "stop" in actions(stop) and "tilt" in actions(tilt)
    assert store.state["robot"]["motion_changed_at"] == arrived_at


def test_stage1_backoff_records_motion():
    res = hit(fresh_state(), 4.0)   # 1단계: 멈춤 + 한 걸음 물러나기 → 물러나기는 움직임
    assert res.state["robot"]["motion_changed_at"] == iso_exact(NOW)


def test_stage1_backoff_shake_is_not_counted_again():
    """1단계의 한 걸음 물러나기가 낸 흔들림이 다시 충격으로 세어지면 3회 안전 모드까지 간다 — 직후 여유로 막는다."""
    first = hit(fresh_state(), 4.0)
    second = hit(first.state, 4.5, NOW + timedelta(seconds=1))
    assert second.robot_actions == [] and second.state["safety"]["impacts"] == first.state["safety"]["impacts"]


# ---------------------------------------------------------------- 2026-12-18 리뷰 보강: 늦은 보고·'날 봐'·덮어쓰기·영상통화
def test_retried_report_5s_after_arrival_is_still_moving():
    """보드는 보내기에 실패하면 3초 뒤 다시 보낸다(보고에 일어난 시각 없음) → 도착 흔들림이 5초 뒤에 와도 움직일 때 기준."""
    arrived = apply(moving_state(moving_to="entrance"), "temi", "robot_arrived", {"location": "entrance"}, NOW).state
    res = hit(arrived, 4.2, NOW + timedelta(seconds=5))
    assert_ignored(res, arrived)
    assert "움직임 5.0초 뒤" in last_log(res)


async def test_look_without_turn_counts_as_moving_while_watching(store, clock):
    """'날 봐'(방향 모름)도 Android 가 6초 몸을 돌리며 본다 → 끝날 무렵(지금 + LOOK_TASK_SEC)까지 + 직후 여유."""
    # Arrange
    res = await go(store, "child_say", {"text": "날 봐"})
    assert res.robot_actions == [{"action": "look", "turn": None}] and store.state["robot"]["task"]["kind"] == "look"
    assert store.state["robot"]["motion_changed_at"] == iso_exact(clock.now() + timedelta(seconds=LOOK_TASK_SEC))
    # Act: 2초 뒤 몸을 돌리며 난 흔들림
    clock.advance(seconds=2)
    res = await go(store, "impact", {"g": 4.0}, role="sim")
    # Assert
    assert res.robot_actions == [] and store.state["safety"]["impacts"] == []
    assert "도는 중" in store.state["log"][-1]["text"]


async def test_look_with_turn_covers_turn_and_watch(store, clock):
    """부른 쪽으로 돈 뒤(최대 4초) 6초 본다 → 10초쯤까지 몸이 돈다. 8.5초 뒤 흔들림도 움직일 때 기준."""
    await go(store, "wake_heard", {"direction": 90})
    res = await go(store, "child_say", {"text": "날 봐"})
    assert res.robot_actions == [{"action": "look", "turn": 90}]
    assert store.state["robot"]["motion_changed_at"] == iso_exact(clock.now() + timedelta(seconds=LOOK_TURN_TASK_SEC))
    clock.advance(seconds=8.5)
    res = await go(store, "impact", {"g": 4.0}, role="sim")
    assert res.robot_actions == [] and store.state["safety"]["impacts"] == []


async def test_later_report_does_not_pull_turn_end_earlier(store, clock):
    """돌기가 적어 둔 끝날 무렵을 뒤이은 이동 실패 보고(돌기가 취소한 goto)가 앞당기지 않는다."""
    # Arrange: 서 있다가 거실로 가는 중에 '뒤로 돌아'
    await arrive(store)
    await go(store, "robot_arrived", {"location": store.state["robot"]["moving_to"]})
    clock.advance(seconds=10)
    await go(store, "child_say", {"text": "거실로 가"})
    assert store.state["robot"]["moving_to"] == "living"
    clock.advance(seconds=2)
    res = await go(store, "child_say", {"text": "뒤로 돌아"})
    assert "turn" in actions(res)
    turn_end = iso_exact(clock.now() + timedelta(seconds=TURN_MOTION_SEC))
    assert store.state["robot"]["motion_changed_at"] == turn_end
    # Act: 1초 뒤 취소된 goto 의 실패 보고
    clock.advance(seconds=1)
    await go(store, "robot_failed", {"location": "living", "reason": "abort"})
    # Assert: 끝날 무렵은 그대로 → 실패 보고 + 직후 여유가 지난 뒤에도(돌기 끝 + 여유 안) 움직일 때 기준
    assert store.state["robot"]["motion_changed_at"] == turn_end
    clock.advance(seconds=rules.IMPACT_MOTION_GRACE_SEC + 1)
    res = await go(store, "impact", {"g": 4.0}, role="sim")
    assert res.robot_actions == [] and store.state["safety"]["impacts"] == []


def test_far_future_motion_time_is_replaced():
    """적어 둔 시각이 적을 수 있는 앞날보다 멀면(시계가 뒤로 감) 새 시각을 쓴다 — 끝없이 '도는 중'이 되지 않게."""
    st = moving_state(moving_to="entrance", motion_changed_at=iso_exact(NOW + timedelta(hours=1)))
    res = apply(st, "temi", "robot_arrived", {"location": "entrance"}, NOW)
    assert res.state["robot"]["motion_changed_at"] == iso_exact(NOW)


def test_connected_temi_call_counts_as_moving():
    """연결된 temi 영상통화 중에는 부모(로봇 관리자 계정)가 temi 폰 앱으로 몰 수 있다(서버는 못 봄) → 움직일 때 기준."""
    # Arrange: 부모가 temi 앱으로 걸어 와 연결됨
    st = apply(fresh_state(), "temi", "call_native", {"state": "incoming", "session": "s-1"}, NOW).state
    assert st["call"]["native"]["state"] == "connected" and st["overlay"] == "call"
    later = NOW + timedelta(seconds=30)
    # Act
    small = hit(st, 4.0, later)
    jolt = hit(st, 6.5, later)
    # Assert: 4g 는 기록만(통화 화면 그대로), 6.5g 도 1단계까지만 (서 있을 때라면 큰 충격 + 자동 통화)
    assert small.robot_actions == [] and small.state["overlay"] == "call" and small.state["safety"]["impacts"] == []
    assert last_log(small) == "작은 흔들림 무시 4.0g (기준 6.0g, 영상통화 중(원격 조종될 수 있음))"
    assert jolt.state["safety"]["impact_stage"] == 1 and jolt.state["safety"]["safety_mode"] is False


# ---------------------------------------------------------------- 10분 3회는 기준을 넘은 충격만
def test_repeat_rule_counts_only_impacts_that_passed():
    st = fresh_state()
    t = NOW
    res = hit(st, 4.0, t)                                       # 1회
    st = apply(res.state, "temi", "impact_response", {"choice": "no"}, t).state
    for i in range(5):                                          # 작은 흔들림 5번 — 세지 않는다
        t += timedelta(seconds=10)
        st = hit(st, 1.5, t).state
    t += timedelta(seconds=10)
    res = hit(st, 4.0, t)                                       # 2회 → 아직 1단계, 부모 경고
    assert_stage1(res)
    assert [e["title"] for e in events_of(res, "notify")] == ["충격 감지"]
    assert len(res.state["safety"]["impacts"]) == 2
    st = apply(res.state, "temi", "impact_response", {"choice": "no"}, t).state
    t += timedelta(seconds=10)
    res = hit(st, 4.0, t)                                       # 3회 → 안전 모드 (큰 충격이 아니라 통화는 없다)
    s = res.state["safety"]
    assert s["safety_mode"] is True and res.state["call"]["status"] == "none"
    assert "안전 모드(반복)" in last_log(res) and "10분 내 3회" in last_log(res)
    assert [e["title"] for e in events_of(res, "notify")] == ["안전 모드"]


# ---------------------------------------------------------------- env
def test_env_overrides_each_limit(monkeypatch):
    monkeypatch.setenv("IMPACT_MIN_G", "1.0")
    monkeypatch.setenv("IMPACT_BIG_G", "4")
    monkeypatch.setenv("IMPACT_MOVING_MIN_G", "3")
    monkeypatch.setenv("IMPACT_MOVING_BIG_G", "5")
    monkeypatch.setenv("IMPACT_MOTION_GRACE_SEC", "10")
    assert rules.impact_limits() == rules.ImpactLimits(1.0, 4.0, 3.0, 5.0, 10.0)
    assert hit(fresh_state(), 1.5).state["safety"]["impact_stage"] == 1
    assert hit(fresh_state(), 4.5).state["safety"]["impact_stage"] == 3
    assert hit(moving_state(moving_to="entrance"), 3.2).state["safety"]["impact_stage"] == 1
    assert hit(moving_state(moving_to="entrance"), 5.5).state["safety"]["impact_stage"] == 3
    st = fresh_state()
    st["robot"] = {**st["robot"], "motion_changed_at": iso_exact(NOW)}
    assert hit(st, 2.5, NOW + timedelta(seconds=8)).state["safety"]["impact_stage"] == 0   # 10초 직후 여유 안


@pytest.mark.parametrize("bad", ["abc", "-1", "0", "nan", "inf", " "])
def test_bad_env_value_falls_back_with_one_warning(monkeypatch, caplog, bad):
    monkeypatch.setattr(rules, "_impact_warned", set())
    monkeypatch.setenv("IMPACT_MOVING_MIN_G", bad)
    with caplog.at_level(logging.WARNING, logger="temiquest.rules"):
        first = rules.impact_limits()
        second = rules.impact_limits()
        hit(moving_state(moving_to="entrance"), 4.2)
    assert first == second == rules.IMPACT_DEFAULTS
    warned = [r for r in caplog.records if "IMPACT_MOVING_MIN_G" in r.getMessage()]
    assert len(warned) == (0 if not bad.strip() else 1)   # 빈 값은 '없음'이라 경고하지 않는다


@pytest.mark.parametrize("env", [
    {"IMPACT_MOVING_MIN_G": "1.5"},                           # 움직일 때 최소 < 서 있을 때 최소(3.5)
    {"IMPACT_MIN_G": "7"},                                    # 큰 충격(6.0) < 최소
    {"IMPACT_MOVING_BIG_G": "5"},                             # 움직일 때 큰 충격 < 움직일 때 최소(6.0)
])
def test_inconsistent_limits_fall_back_to_defaults_with_one_warning(monkeypatch, caplog, env):
    monkeypatch.setattr(rules, "_impact_warned", set())
    monkeypatch.setenv("IMPACT_MOTION_GRACE_SEC", "5")
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    with caplog.at_level(logging.WARNING, logger="temiquest.rules"):
        lims = [rules.impact_limits() for _ in range(3)]
    assert all(lim == rules.IMPACT_DEFAULTS._replace(grace_sec=5.0) for lim in lims)
    assert len([r for r in caplog.records if "서로 맞지 않아요" in r.getMessage()]) == 1


# ---------------------------------------------------------------- 입력 검사
@pytest.mark.parametrize("g", [-1, float("nan"), float("inf")])
def test_impact_rejects_negative_or_non_finite_g(g):
    with pytest.raises(ValueError):
        hit(fresh_state(), g)
