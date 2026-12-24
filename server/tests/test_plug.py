"""SPEC 20.6 공기청정기 플러그 서비스 (app/plug.py): 공급자 off·mock·tapo, 오류 갈래 나누기, 계정 오류 막힘(다시 보내지 않음),
세션 만료 한 번 다시, 시간 제한, 상태를 먼저 읽고 다를 때만 보내기, 계정 값이 repr·로그·오류 글에 나오지 않음, tapo 지연 임포트.
tapo 는 가짜 클라이언트(client_factory)로만 시험한다 — 실제 플러그·네트워크에 보내지 않는다."""
import asyncio
import logging
import subprocess
import sys
from pathlib import Path

import pytest

from app import plug
from app.plug import PlugService, classify_error

USER = "plug-user-SECRET@example.invalid"
PASSWORD = "pw-SECRET-9f3k"
IP = "10.255.255.1"          # 가짜 클라이언트만 받는 값 — 실제로 연결하지 않는다
# tapo 0.13.0 이 실제로 내는 글 (리뷰에서 라이브러리로 확인): 세션 만료와 계정 오류가 같은 겉 이름 Unauthorized 로 온다
REAL_SESSION_TIMEOUT = ('Tapo(Unauthorized { kind: "SESSION_TIMEOUT", '
                        'description: "Session has expired. Re-authentication is required." })')
REAL_HASH_MISMATCH = ('Tapo(Unauthorized { kind: "HASH_MISMATCH", description: "The device response did not match the '
                      'challenge issued by the library. Please verify that your email and password are correct - both are '
                      'case-sensitive." })')


class FakeInfo:
    def __init__(self, on):
        self.device_on = on


class FakePower:
    def __init__(self, w):
        self.current_power = w


class FakeDevice:
    def __init__(self, owner):
        self.owner = owner

    async def _maybe_fail(self, op):
        self.owner.ops.append(op)
        if self.owner.op_errors:
            raise Exception(self.owner.op_errors.pop(0))
        if self.owner.slow:
            await asyncio.sleep(self.owner.slow)

    async def get_device_info(self):
        await self._maybe_fail("info")
        return FakeInfo(self.owner.on)

    async def on(self):
        await self._maybe_fail("on")
        self.owner.on = True

    async def off(self):
        await self._maybe_fail("off")
        self.owner.on = False

    async def get_current_power(self):
        await self._maybe_fail("power")
        return FakePower(self.owner.power if self.owner.on else 0)


class FakeTapo:
    """tapo.ApiClient 대신 — p110() 로그인 실패·조작 실패를 차례로 낼 수 있다."""

    def __init__(self):
        self.created = []          # (username, password, timeout)
        self.logins = 0
        self.login_errors: list[str] = []
        self.op_errors: list[str] = []
        self.ops: list[str] = []
        self.on = False
        self.power = 30
        self.slow = 0.0

    def factory(self, username, password, timeout):
        self.created.append((username, password, timeout))
        return self

    async def p110(self, ip):
        self.logins += 1
        if self.login_errors:
            raise Exception(self.login_errors.pop(0))
        return FakeDevice(self)


def tapo_service(fake, **kw):
    return PlugService(provider="tapo", ip=IP, username=USER, password=PASSWORD, client_factory=fake.factory, **kw)


# ================================================================ 1) 오류 갈래
@pytest.mark.parametrize("message, kind", [
    ("Tapo(HASH_MISMATCH)", "auth"),
    ("TPAP_CREDENTIALS: Please verify that your password is correct", "auth"),
    ("TPAP_AUTH_ATTEMPTS_LIMIT", "auth"),
    ("Http(... status: 403 FORBIDDEN)", "auth"),
    ("Tapo(LOGIN)", "auth"),
    ("Unauthorized: ", "auth"),
    ("Tapo(SESSION_TIMEOUT)", "session"),
    ("SESSION_EXPIRED Session has expired. Re-authentication is required.", "session"),
    ("TPAP_SESSION_INVALID", "session"),
    ('Http(reqwest::Error { kind: Request, source: ConnectError("tcp connect error", Os { kind: ConnectionRefused }) })', "unreachable"),
    ("operation timed out", "unreachable"),
    ("Serde(missing field device_on)", "other"),
    (REAL_SESSION_TIMEOUT, "session"),
    ('Tapo(Unauthorized { kind: "TPAP_SESSION_INVALID", description: "..." })', "session"),
    (REAL_HASH_MISMATCH, "auth"),
    ('Tapo(Unauthorized { kind: "TPAP_HASH_MISMATCH", description: "..." })', "auth"),
    ('Tapo(Unauthorized { kind: "TPAP_AUTH_ATTEMPTS_LIMIT", description: "..." })', "auth"),
    ('Tapo(Unauthorized { kind: "SOMETHING_NEW", description: "..." })', "auth"),   # 모르는 kind 는 다시 보내지 않는 쪽
])
def test_classify_error_by_words(message, kind):
    assert classify_error(message)[0] == kind


def test_real_session_timeout_is_not_an_account_error():
    # 겉 이름 Unauthorized 보다 kind 값을 먼저 본다
    assert classify_error(REAL_SESSION_TIMEOUT) == ("session", "SESSION_TIMEOUT")
    assert classify_error(REAL_HASH_MISMATCH) == ("auth", "HASH_MISMATCH")


def test_login_word_in_lowercase_sentence_is_not_auth():
    # "protocol not yet initialized (login first)" 은 계정 오류가 아니다 (대문자 코드만 본다)
    assert classify_error("Cannot execute request: protocol not yet initialized (login first)")[0] == "other"


# ================================================================ 2) 공급자 off·설정 안 됨
async def test_off_provider_sends_nothing():
    # Arrange
    svc = PlugService(provider="off")
    # Act
    res = await svc.set_on(True)
    # Assert
    assert res["ok"] is False and res["error_kind"] == "config" and svc.calls == 0
    assert svc.usable is False and svc.state_fields()["provider"] == "off"


async def test_tapo_without_settings_is_config_error_and_never_calls():
    fake = FakeTapo()
    svc = PlugService(provider="tapo", ip="", username="", password="", client_factory=fake.factory)
    res = await svc.get_state()
    assert res == {"ok": False, "error": plug.CONFIG_ERROR, "error_kind": "config"}
    assert fake.created == [] and svc.usable is False
    assert svc.state_fields() == {"provider": "tapo", "error": plug.CONFIG_ERROR, "error_kind": "config", "mock": None}


def test_env_settings_are_read(monkeypatch):
    monkeypatch.setenv("PLUG_PROVIDER", "TAPO")
    monkeypatch.setenv("PLUG_PURIFIER_IP", IP)
    monkeypatch.setenv("TAPO_USERNAME", USER)
    monkeypatch.setenv("TAPO_PASSWORD", PASSWORD)
    monkeypatch.setenv("PLUG_TIMEOUT_SEC", "7")
    monkeypatch.setenv("PURIFIER_MIN_W", "abc")          # 숫자가 아니면 기본값
    svc = plug.make_plug()
    assert svc.provider == "tapo" and svc.configured and svc.timeout_sec == 7.0 and svc.min_w == plug.MIN_W


def test_unknown_provider_falls_back_to_off(monkeypatch):
    monkeypatch.setenv("PLUG_PROVIDER", "kasa")
    assert plug.make_plug().provider == "off"


# ================================================================ 3) mock
async def test_mock_on_off_state_and_power():
    svc = PlugService(provider="mock")
    assert (await svc.set_on(True)) == {"ok": True, "on": True}
    assert (await svc.get_state()) == {"ok": True, "on": True}
    assert (await svc.read_power()) == {"ok": True, "power_w": plug.MOCK_POWER_W}
    svc.set_mock(power_w=0)
    assert (await svc.read_power())["power_w"] == 0
    assert (await svc.set_on(False))["on"] is False and (await svc.read_power())["power_w"] == 0


async def test_mock_unreachable_and_auth_failures():
    svc = PlugService(provider="mock")
    svc.set_mock(fail="unreachable")
    res = await svc.set_on(True)
    assert res["ok"] is False and res["error_kind"] == "unreachable" and svc.mock_on is False
    svc.set_mock(fail="auth")
    assert (await svc.get_state())["error_kind"] == "auth" and svc.auth_blocked
    calls = svc.calls
    assert (await svc.set_on(True))["error_kind"] == "auth" and svc.calls == calls      # 막힘 — 보내지 않는다
    svc.set_mock(fail="none")                                                          # mock 만 시험용으로 풀린다
    assert (await svc.set_on(True))["ok"] is True


def test_set_mock_only_for_mock_provider():
    with pytest.raises(ValueError):
        PlugService(provider="off").set_mock(fail="auth")


# ================================================================ 4) tapo (가짜 클라이언트)
async def test_tapo_set_on_reads_state_first_and_sends_only_when_different():
    # Arrange
    fake = FakeTapo()
    svc = tapo_service(fake)
    # Act
    first = await svc.set_on(True)
    again = await svc.set_on(True)
    # Assert
    assert first == again == {"ok": True, "on": True}
    assert fake.ops == ["info", "on", "info"]                 # 두 번째는 이미 켜져 있어 on 을 보내지 않는다
    assert fake.logins == 1 and fake.created == [(USER, PASSWORD, svc.timeout_sec)]


async def test_tapo_state_and_power():
    fake = FakeTapo()
    fake.on, fake.power = True, 42
    svc = tapo_service(fake)
    assert (await svc.get_state()) == {"ok": True, "on": True}
    assert (await svc.read_power()) == {"ok": True, "power_w": 42.0}


async def test_tapo_session_expiry_reopens_and_retries_once():
    fake = FakeTapo()
    svc = tapo_service(fake)
    await svc.get_state()
    fake.op_errors = ["Tapo(SESSION_TIMEOUT)"]
    res = await svc.set_on(True)
    assert res == {"ok": True, "on": True} and fake.logins == 2       # 세션을 새로 열고 한 번 더
    fake.op_errors = ["SESSION_EXPIRED", "SESSION_EXPIRED"]
    res = await svc.get_state()
    assert res["ok"] is False and res["error_kind"] == "session" and fake.logins == 3   # 한 번만 다시
    assert svc.auth_blocked is False


async def test_tapo_real_session_timeout_text_reopens_and_retries_once():
    # Arrange: 세션이 열린 뒤 플러그가 세션을 끊었다 (플러그 재시작·Wi-Fi 재연결·다른 클라이언트 로그인)
    fake = FakeTapo()
    svc = tapo_service(fake)
    await svc.get_state()
    fake.op_errors = [REAL_SESSION_TIMEOUT]
    # Act
    res = await svc.set_on(True)
    later = await svc.get_state()
    # Assert: 새 세션으로 한 번 다시 해서 성공, 계정 오류로 막지 않는다
    assert res == {"ok": True, "on": True} and later == {"ok": True, "on": True}
    assert fake.logins == 2 and svc.auth_blocked is False and svc.usable is True


async def test_tapo_real_hash_mismatch_text_blocks():
    fake = FakeTapo()
    fake.login_errors = [REAL_HASH_MISMATCH]
    svc = tapo_service(fake)
    res = await svc.get_state()
    again = await svc.set_on(True)
    assert res["error_kind"] == "auth" and "HASH_MISMATCH" in res["error"] and svc.auth_blocked is True
    assert again["error_kind"] == "auth" and fake.logins == 1


async def test_tapo_auth_error_blocks_every_later_call():
    # Arrange
    fake = FakeTapo()
    fake.login_errors = ["Tapo(TPAP_CREDENTIALS) Please verify that your password is correct"]
    svc = tapo_service(fake)
    # Act
    first = await svc.set_on(True)
    later = [await svc.set_on(True), await svc.get_state(), await svc.read_power()]
    # Assert
    assert first["ok"] is False and first["error_kind"] == "auth" and "TPAP_CREDENTIALS" in first["error"]
    assert all(r["error_kind"] == "auth" for r in later)
    assert fake.logins == 1 and fake.ops == []                 # 잠김을 막으려고 다시 로그인하지 않는다
    assert svc.usable is False and svc.public_info() == {"provider": "tapo", "configured": True, "auth_blocked": True}


async def test_tapo_unreachable_and_timeout():
    fake = FakeTapo()
    fake.login_errors = ['Http(reqwest::Error { source: ConnectError("tcp connect error") })']
    svc = tapo_service(fake)
    res = await svc.get_state()
    assert res["error_kind"] == "unreachable" and res["error"].startswith(plug.UNREACHABLE_ERROR)
    fake.slow = 1.0
    slow = tapo_service(fake, timeout_sec=0.05)
    res = await slow.get_state()
    assert res["ok"] is False and res["error_kind"] == "unreachable" and "timeout" in res["error"]
    assert slow.auth_blocked is False


async def test_requests_run_one_at_a_time():
    fake = FakeTapo()
    fake.slow = 0.02
    svc = tapo_service(fake)
    await asyncio.gather(svc.set_on(True), svc.set_on(False), svc.get_state())
    assert fake.ops == ["info", "on", "info", "off", "info"]   # 섞이지 않고 차례로


async def test_missing_tapo_package_is_reported_without_crash():
    def no_tapo(*_):
        raise ImportError("No module named 'tapo'")
    svc = PlugService(provider="tapo", ip=IP, username=USER, password=PASSWORD, client_factory=no_tapo)
    res = await svc.set_on(True)
    assert res["ok"] is False and res["error_kind"] == "other" and "tapo" in res["error"]


# ================================================================ 5) 계정 값을 밖으로 내보내지 않는다
async def test_secrets_never_in_results_repr_or_logs(caplog):
    # Arrange: 라이브러리 예외 글에 계정 값이 들어 있어도
    fake = FakeTapo()
    fake.login_errors = [f"Tapo(Unknown) user={USER} password={PASSWORD}", f"HASH_MISMATCH for {USER}:{PASSWORD}"]
    svc = tapo_service(fake)
    caplog.set_level(logging.INFO, logger="temiquest.plug")
    # Act
    results = [await svc.get_state(), await svc.set_on(True)]
    # Assert
    text = " ".join(str(r) for r in results) + repr(svc) + str(svc.public_info()) + str(svc.state_fields()) + caplog.text
    assert USER not in text and PASSWORD not in text
    assert "***" in caplog.text                       # 로그에는 가린 글이 남는다
    assert results[1]["error_kind"] == "auth"


def test_tapo_is_imported_lazily():
    server_dir = Path(__file__).resolve().parent.parent
    code = "import sys, app.main, app.plug; print('tapo' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], cwd=server_dir, capture_output=True, text=True, timeout=60,
                         env={"PATH": "/usr/bin:/bin", "PLUG_PROVIDER": "off", "LLM_PROVIDER": "mock", "CAMERA_PERSON": "off",
                              "EVENT_LOG": "off", "WEATHER_PROVIDER": "mock"})
    assert out.returncode == 0, out.stderr[-400:]
    assert out.stdout.strip() == "False"


def test_default_test_store_never_gets_a_real_plug_from_env():
    # Arrange: .env 에 tapo 계정을 채운 것처럼 env 를 둔 채 conftest 를 불러 기본 store 를 만든다 (실제로 연결하지 않는다)
    server_dir = Path(__file__).resolve().parent.parent
    code = ("from tests.conftest import make_store; from app.clock import Clock; "
            "p = make_store(Clock()).plug; print(p.provider, p.usable)")
    env = {"PATH": "/usr/bin:/bin", "PLUG_PROVIDER": "tapo", "PLUG_PURIFIER_IP": IP, "TAPO_USERNAME": USER,
           "TAPO_PASSWORD": PASSWORD}
    # Act
    out = subprocess.run([sys.executable, "-c", code], cwd=server_dir, capture_output=True, text=True, timeout=60, env=env)
    # Assert
    assert out.returncode == 0, out.stderr[-400:]
    assert out.stdout.strip().splitlines()[-1] == "off False"
