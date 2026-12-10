"""Exercise the real gpiozero backend against gpiozero's own MockFactory (no Pi needed)."""
import pytest

gpiozero = pytest.importorskip("gpiozero")


def test_gpiozero_backend_drives_pins(tmp_path):
    from gpiozero import Device
    from gpiozero.pins.mock import MockFactory

    from magloop.backends import GpioZeroBackend
    from magloop.controller import HALF_STEP_SEQ, Controller, MotionSettings
    from magloop.store import SettingsStore

    Device.pin_factory = MockFactory()
    try:
        be = GpioZeroBackend([17, 18, 27, 22])
        pins = [Device.pin_factory.pin(n) for n in (17, 18, 27, 22)]
        c = Controller(be, SettingsStore(tmp_path / "s.json"), MotionSettings(), realtime=False)
        seen = []
        orig = be.write

        def spy(levels):
            orig(levels)
            seen.append(tuple(int(p.state) for p in pins))

        be.write = spy
        c.jog(3)
        assert c.wait_idle(5)
        assert seen[:3] == [HALF_STEP_SEQ[1], HALF_STEP_SEQ[2], HALF_STEP_SEQ[3]]
        assert [int(p.state) for p in pins] == [0, 0, 0, 0], "coils must be off when idle"
        c.close()
    finally:
        Device.pin_factory.close()
        Device.pin_factory = None
