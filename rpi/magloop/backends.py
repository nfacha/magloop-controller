"""GPIO backends: real gpiozero output pins, or an in-memory simulator."""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import List, Sequence, Tuple

log = logging.getLogger("magloop.gpio")


class Backend:
    name = "base"

    def write(self, levels: Sequence[int]) -> None:  # IN1..IN4
        raise NotImplementedError

    def release(self) -> None:
        """De-energise all coils (all pins low)."""
        self.write((0, 0, 0, 0))

    def close(self) -> None:
        pass


class MockBackend(Backend):
    """Simulated driver. Records pin levels and counts writes, for tests and laptop UI work."""

    name = "mock"

    def __init__(self, pins: Sequence[int] = (17, 18, 27, 22)):
        self.pins = list(pins)
        self.levels: Tuple[int, ...] = (0, 0, 0, 0)
        self.writes = 0
        self.history: List[Tuple[int, ...]] = []
        self.keep_history = False

    def write(self, levels: Sequence[int]) -> None:
        self.levels = tuple(int(bool(x)) for x in levels)
        self.writes += 1
        if self.keep_history:
            self.history.append(self.levels)

    @property
    def energised(self) -> bool:
        return any(self.levels)


class GpioZeroBackend(Backend):
    """Drives the ULN2003 (2PH64011A) inputs through gpiozero OutputDevice pins."""

    name = "gpio"

    def __init__(self, pins: Sequence[int], pin_factory: str = ""):
        if pin_factory:
            os.environ["GPIOZERO_PIN_FACTORY"] = pin_factory
        from gpiozero import OutputDevice  # imported lazily so laptops don't need it

        self.pins = list(pins)
        self.devs = [OutputDevice(p, active_high=True, initial_value=False) for p in pins]
        log.info("gpiozero backend on BCM pins %s (factory: %s)", pins,
                 type(self.devs[0].pin_factory).__name__)

    def write(self, levels: Sequence[int]) -> None:
        for dev, lvl in zip(self.devs, levels):
            if lvl:
                dev.on()
            else:
                dev.off()

    def close(self) -> None:
        try:
            self.release()
        finally:
            for d in self.devs:
                d.close()


def is_raspberry_pi() -> bool:
    try:
        return "raspberry pi" in Path("/proc/device-tree/model").read_text(errors="ignore").lower()
    except OSError:
        return False


def make_backend(kind: str, pins: Sequence[int], pin_factory: str = "") -> Backend:
    kind = (kind or "auto").lower()
    if kind == "mock":
        return MockBackend(pins)
    if kind == "gpio":
        return GpioZeroBackend(pins, pin_factory)
    # auto
    if is_raspberry_pi():
        try:
            return GpioZeroBackend(pins, pin_factory)
        except Exception as exc:  # pragma: no cover - only on a Pi with broken GPIO libs
            log.error("GPIO init failed on a Raspberry Pi (%s); falling back to MOCK. "
                      "Set gpio.backend: gpio to make this fatal.", exc)
    else:
        log.warning("Not running on a Raspberry Pi: using the simulated (mock) backend")
    return MockBackend(pins)
