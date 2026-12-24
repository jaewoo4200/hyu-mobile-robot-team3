"""Tapo 플러그 켜짐 여부는 원시 JSON 의 device_on 으로 읽는다 (2026-12-18 현장).

신호용 플러그 2(P110M 펌웨어 1.2.2)는 응답에 charging_status 가 없어서 tapo 0.13.0 의 엄격한
get_device_info() 가 "missing field `charging_status`" 로 실패했다. get_device_info_json() 은 그대로 읽힌다.
"""
import asyncio

from app.plug import PlugService


class OldFirmwarePlug:
    """펌웨어 1.2.2 흉내: 엄격한 읽기는 실패하고 JSON 읽기는 된다."""

    def __init__(self, on: bool):
        self.on_state = on
        self.switched: list[bool] = []

    async def get_device_info(self):
        raise RuntimeError('Serde(Error("missing field `charging_status`"))')

    async def get_device_info_json(self):
        return {"device_on": self.on_state, "model": "P110M", "fw_ver": "1.2.2"}

    async def on(self):
        self.switched = [*self.switched, True]
        self.on_state = True

    async def off(self):
        self.switched = [*self.switched, False]
        self.on_state = False


class StrictOnlyPlug:
    """JSON 읽기가 없는 가짜(기존 시험의 가짜와 같은 모양)는 예전 방식으로 읽는다."""

    class _Info:
        def __init__(self, on: bool):
            self.device_on = on

    def __init__(self, on: bool):
        self.on_state = on

    async def get_device_info(self):
        return self._Info(self.on_state)


def run(coro):
    return asyncio.run(coro)


def test_old_firmware_state_reads_device_on_from_json():
    # Arrange
    plug = OldFirmwarePlug(on=True)
    # Act
    on = run(PlugService._device_on(plug))
    # Assert
    assert on is True


def test_old_firmware_json_off_is_false():
    assert run(PlugService._device_on(OldFirmwarePlug(on=False))) is False


def test_plug_without_json_reader_uses_strict_info():
    assert run(PlugService._device_on(StrictOnlyPlug(on=True))) is True
    assert run(PlugService._device_on(StrictOnlyPlug(on=False))) is False


def test_non_dict_json_counts_as_off():
    class Weird(OldFirmwarePlug):
        async def get_device_info_json(self):
            return None

    assert run(PlugService._device_on(Weird(on=True))) is False


def test_set_and_ensure_on_work_with_old_firmware():
    # Arrange: _set·_ensure_on 은 calls 카운터와 _device_on 만 쓴다 — 가벼운 껍데기로 부른다
    class Shell:
        calls = 0
        _device_on = staticmethod(PlugService._device_on)

    shell = Shell()
    plug = OldFirmwarePlug(on=False)
    # Act
    res_on = run(PlugService._set(shell, plug, True))
    res_again = run(PlugService._set(shell, plug, True))
    plug_off = OldFirmwarePlug(on=False)
    res_fix = run(PlugService._ensure_on(shell, plug_off))
    # Assert
    assert res_on == {"ok": True, "on": True} and plug.switched == [True]
    assert res_again == {"ok": True, "on": True} and plug.switched == [True]     # 이미 켜져 있으면 다시 켜지 않는다
    assert res_fix == {"ok": True, "on": True, "fixed": True} and plug_off.switched == [True]
