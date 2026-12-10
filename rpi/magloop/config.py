"""Configuration loading (YAML) with sane defaults and env overrides.

Lookup order for the config file:
  1. $MAGLOOP_CONFIG
  2. ./config.yaml
  3. /etc/magloop/config.yaml
If none exists, built-in defaults are used.

Env overrides: MAGLOOP_BACKEND (auto|gpio|mock), MAGLOOP_SETTINGS_FILE, MAGLOOP_TOKEN.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any, List, Optional

import yaml


@dataclass
class ServerCfg:
    host: str = "0.0.0.0"
    port: int = 8080


@dataclass
class AuthCfg:
    token: str = ""  # empty = no auth (LAN use)


@dataclass
class GpioCfg:
    backend: str = "auto"  # auto | gpio | mock
    pins: List[int] = field(default_factory=lambda: [17, 18, 27, 22])  # BCM numbers for IN1..IN4
    pin_factory: str = ""  # optional gpiozero pin factory, e.g. "lgpio"


@dataclass
class MotorCfg:
    steps_per_rev: int = 4096  # half-steps per output-shaft (= knob) revolution
    max_speed: float = 500.0  # half-steps / s
    start_speed: float = 150.0  # half-steps / s at the start/end of the ramp
    accel: float = 1500.0  # half-steps / s^2
    backlash: int = 0  # extra steps on direction change
    approach_dir: int = 1  # +1 or -1: direction goto/preset moves must finish in
    invert: bool = False


@dataclass
class LimitsCfg:
    enabled: bool = False
    min: int = 0
    max: int = 40960


@dataclass
class JogCfg:
    hold_timeout: float = 0.6  # s without keep-alive before a held jog stops (dead-man)
    fine_speed: float = 80.0  # half-steps / s for press-and-hold on the fine buttons


@dataclass
class MockCfg:
    realtime: bool = True  # simulate real step timing in mock mode


@dataclass
class Config:
    server: ServerCfg = field(default_factory=ServerCfg)
    auth: AuthCfg = field(default_factory=AuthCfg)
    gpio: GpioCfg = field(default_factory=GpioCfg)
    motor: MotorCfg = field(default_factory=MotorCfg)
    limits: LimitsCfg = field(default_factory=LimitsCfg)
    jog: JogCfg = field(default_factory=JogCfg)
    mock: MockCfg = field(default_factory=MockCfg)
    settings_file: str = "data/settings.json"  # persisted motion settings only (not position/presets)
    config_path: Optional[str] = None


def _merge(dc: Any, data: dict) -> Any:
    for f in fields(dc):
        if f.name not in data:
            continue
        cur = getattr(dc, f.name)
        val = data[f.name]
        if is_dataclass(cur):
            if not isinstance(val, dict):
                raise ValueError(f"config section '{f.name}' must be a mapping")
            _merge(cur, val)
        elif val is None:
            continue
        elif isinstance(cur, bool):
            setattr(dc, f.name, bool(val))
        elif isinstance(cur, int):
            setattr(dc, f.name, int(val))
        elif isinstance(cur, float):
            setattr(dc, f.name, float(val))
        elif isinstance(cur, list):
            setattr(dc, f.name, [int(x) for x in val])
        else:
            setattr(dc, f.name, str(val))
    return dc


def find_config_file() -> Optional[Path]:
    env = os.environ.get("MAGLOOP_CONFIG")
    if env:
        return Path(env)
    for cand in (Path("config.yaml"), Path("/etc/magloop/config.yaml")):
        if cand.exists():
            return cand
    return None


def load_config(path: Optional[str | Path] = None) -> Config:
    cfg = Config()
    p = Path(path) if path else find_config_file()
    base = Path.cwd()
    if p is not None:
        if not p.exists():
            raise FileNotFoundError(f"config file not found: {p}")
        data = yaml.safe_load(p.read_text()) or {}
        if not isinstance(data, dict):
            raise ValueError("config root must be a mapping")
        if "state_file" in data and "settings_file" not in data:  # pre-1.1 key name
            data["settings_file"] = data.pop("state_file")
        _merge(cfg, data)
        cfg.config_path = str(p.resolve())
        base = p.resolve().parent
    if os.environ.get("MAGLOOP_BACKEND"):
        cfg.gpio.backend = os.environ["MAGLOOP_BACKEND"]
    if os.environ.get("MAGLOOP_SETTINGS_FILE"):
        cfg.settings_file = os.environ["MAGLOOP_SETTINGS_FILE"]
    if os.environ.get("MAGLOOP_TOKEN"):
        cfg.auth.token = os.environ["MAGLOOP_TOKEN"]
    sf = Path(os.path.expanduser(cfg.settings_file))
    cfg.settings_file = str(sf if sf.is_absolute() else (base / sf))
    validate(cfg)
    return cfg


def validate(cfg: Config) -> None:
    if len(cfg.gpio.pins) != 4 or len(set(cfg.gpio.pins)) != 4:
        raise ValueError("gpio.pins must list 4 distinct BCM pin numbers (IN1..IN4)")
    if cfg.gpio.backend not in ("auto", "gpio", "mock"):
        raise ValueError("gpio.backend must be auto, gpio or mock")
    m = cfg.motor
    if m.steps_per_rev <= 0:
        raise ValueError("motor.steps_per_rev must be > 0")
    if not (0 < m.start_speed <= m.max_speed):
        raise ValueError("need 0 < motor.start_speed <= motor.max_speed")
    if m.accel <= 0 or m.backlash < 0:
        raise ValueError("motor.accel must be > 0 and motor.backlash >= 0")
    if m.approach_dir not in (1, -1):
        raise ValueError("motor.approach_dir must be 1 or -1")
    if cfg.limits.min >= cfg.limits.max:
        raise ValueError("limits.min must be < limits.max")
