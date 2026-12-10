"""Stepper motion controller for a 28BYJ-48 on a ULN2003 (2PH64011A) board.

* Half-step drive (8-phase sequence), trapezoidal accel/decel ramp.
* One background worker thread, one command queue. stop() aborts immediately
  (the running move breaks out before its next step and the queue is flushed).
* Coils are de-energised (all inputs low) after every move.
* Position, "zeroed" flag and presets are PER BOOT (memory only): the knob may have
  been turned by hand while the Pi was off, so every start begins at 0 / "not zeroed"
  with no presets. Only motion settings are saved (settings file, atomic write).
* Soft limits are relative to zero and only take effect after Set zero this session.
* Backlash compensation, direction invert, named presets.
"""
from __future__ import annotations

import logging
import math
import queue
import threading
import time
import uuid
from dataclasses import asdict, dataclass, fields
from typing import Any, Callable, Dict, List, Optional

from .backends import Backend
from .store import SettingsStore

log = logging.getLogger("magloop.controller")

# IN1..IN4 levels for each half-step phase
HALF_STEP_SEQ = (
    (1, 0, 0, 0),
    (1, 1, 0, 0),
    (0, 1, 0, 0),
    (0, 1, 1, 0),
    (0, 0, 1, 0),
    (0, 0, 1, 1),
    (0, 0, 0, 1),
    (1, 0, 0, 1),
)

FAR = 10**9  # "infinite" target for press-and-hold jogging without limits


class BusyError(RuntimeError):
    pass


class NotFoundError(KeyError):
    pass


@dataclass
class MotionSettings:
    max_speed: float = 500.0
    start_speed: float = 150.0
    accel: float = 1500.0
    backlash: int = 0
    approach_dir: int = 1
    invert: bool = False
    limits_enabled: bool = False
    min_steps: int = 0
    max_steps: int = 40960
    fine_speed: float = 80.0

    @classmethod
    def keys(cls) -> List[str]:
        return [f.name for f in fields(cls)]

    def validate(self) -> None:
        if not (1 <= self.max_speed <= 5000):
            raise ValueError("max_speed must be between 1 and 5000 steps/s")
        if not (1 <= self.start_speed <= self.max_speed):
            raise ValueError("start_speed must be between 1 and max_speed")
        if not (1 <= self.fine_speed <= 5000):
            raise ValueError("fine_speed must be between 1 and 5000 steps/s")
        if not (1 <= self.accel <= 100000):
            raise ValueError("accel must be between 1 and 100000 steps/s^2")
        if not (0 <= self.backlash <= 4096):
            raise ValueError("backlash must be between 0 and 4096 steps")
        if self.approach_dir not in (1, -1):
            raise ValueError("approach_dir must be 1 or -1")
        if self.min_steps >= self.max_steps:
            raise ValueError("min_steps must be smaller than max_steps")


def _coerce(name: str, value: Any) -> Any:
    kind = {f.name: f.type for f in fields(MotionSettings)}[name]
    kind = kind if isinstance(kind, str) else kind.__name__
    if kind == "bool":
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)
    if kind == "int":
        if isinstance(value, bool) or float(value) != int(float(value)):
            raise ValueError(f"{name} must be an integer")
        return int(float(value))
    v = float(value)
    if not math.isfinite(v):
        raise ValueError(f"{name} must be finite")
    return v


class Controller:
    def __init__(
        self,
        backend: Backend,
        store: SettingsStore,
        defaults: MotionSettings,
        steps_per_rev: int = 4096,
        hold_timeout: float = 0.6,
        realtime: bool = True,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.backend = backend
        self.store = store
        self.steps_per_rev = int(steps_per_rev)
        self.hold_timeout = float(hold_timeout)
        self.realtime = realtime
        self._sleep = sleep
        self._clock = clock
        self._lock = threading.RLock()
        self._listeners: List[Callable[[Dict[str, Any]], None]] = []
        self._last_pub = 0.0

        data = store.load()  # settings overrides only
        self._defaults = MotionSettings(**asdict(defaults))
        self._overrides: Dict[str, Any] = {}
        for k, v in (data.get("settings") or {}).items():
            if k in MotionSettings.keys():
                try:
                    self._overrides[k] = _coerce(k, v)
                except (TypeError, ValueError):
                    log.warning("ignoring bad saved setting %s=%r", k, v)
        self.settings = self._build_settings(self._overrides)
        try:
            self.settings.validate()
        except ValueError as exc:
            log.warning("saved settings invalid (%s); using config defaults", exc)
            self._overrides = {}
            self.settings = self._build_settings({})

        # per-boot state: never loaded from disk
        self.position: int = 0
        self.zeroed: bool = False
        self.phase: int = 0
        self.last_dir: int = 0
        self._gap_pos: Optional[int] = None  # None = unknown; 0 = -1 engaged; B = +1 engaged
        self._unknown_dir: int = 0
        self._unknown_taken: int = 0
        self.presets: List[Dict[str, Any]] = []
        self.target: int = self.position
        self.state = "idle"
        self.moving_dir = 0
        self.speed = 0.0
        self.last_error: Optional[str] = None
        self.last_event: Optional[str] = None
        self.total_moves = 0

        self._gen = 0
        self._q: "queue.Queue[Optional[tuple]]" = queue.Queue()
        self._hold: Optional[Dict[str, Any]] = None
        self._closed = False

        self.backend.release()
        self._thread = threading.Thread(target=self._worker, name="stepper", daemon=True)
        self._thread.start()

    # ------------------------------------------------------------------ helpers
    def _build_settings(self, overrides: Dict[str, Any]) -> MotionSettings:
        s = MotionSettings(**asdict(self._defaults))
        for k, v in overrides.items():
            setattr(s, k, v)
        return s

    @property
    def limits_active(self) -> bool:
        """Soft limits are relative to zero, so they only apply once zeroed this boot."""
        return self.settings.limits_enabled and self.zeroed

    def _clamp(self, t: int) -> tuple[int, bool]:
        s = self.settings
        if not self.limits_active:
            return int(t), False
        c = max(s.min_steps, min(s.max_steps, int(t)))
        return c, c != int(t)

    def add_listener(self, fn: Callable[[Dict[str, Any]], None]) -> None:
        self._listeners.append(fn)

    def _publish(self, force: bool = False) -> None:
        now = self._clock()
        if not force and now - self._last_pub < 0.05:
            return
        self._last_pub = now
        snap = self.snapshot()
        for fn in list(self._listeners):
            try:
                fn(snap)
            except Exception:  # pragma: no cover
                log.exception("listener failed")

    def _save_settings(self) -> None:
        with self._lock:
            data = {"version": 2, "settings": dict(self._overrides)}
        try:
            self.store.save(data)
        except OSError as exc:
            self.last_error = f"could not save settings: {exc}"
            log.error(self.last_error)

    @property
    def busy(self) -> bool:
        return self.state != "idle" or not self._q.empty()

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            spr = self.steps_per_rev
            holding = self._hold["dir"] if self._hold else 0
            target = self.position if holding else self.target
            return {
                "position": self.position,
                "zeroed": self.zeroed,
                "limits_active": self.limits_active,
                "target": target,
                "state": self.state,
                "busy": self.busy,
                "holding": holding,
                "direction": self.moving_dir,
                "speed": round(self.speed, 1),
                "angle": round((self.position % spr) * 360.0 / spr, 2),
                "target_angle": round((target % spr) * 360.0 / spr, 2),
                "turns": round(self.position / spr, 4),
                "steps_per_rev": spr,
                "coils_on": self.state == "moving",
                "settings": asdict(self.settings),
                "presets": [dict(p) for p in self.presets],
                "backend": self.backend.name,
                "queue": self._q.qsize(),
                "last_error": self.last_error,
                "last_event": self.last_event,
            }

    # ------------------------------------------------------------------ commands
    def _stop_locked(self, reason: str = "stopped") -> None:
        self._gen += 1
        try:
            while True:
                self._q.get_nowait()
        except queue.Empty:
            pass
        self._hold = None
        self.target = self.position
        self.last_event = reason

    def stop(self) -> Dict[str, Any]:
        """Abort the current move immediately and flush the queue."""
        with self._lock:
            self._stop_locked()
        self._publish(force=True)
        return self.snapshot()

    def _enqueue_move(self, target: int) -> Dict[str, Any]:
        if self._hold:  # a jog/goto overrides a held jog
            self._stop_locked("hold cancelled")
        new, clamped = self._clamp(target)
        if new != self.target:
            self._q.put(("move", self._gen, new))
            self.target = new
        self.last_error = None
        return {"target": new, "clamped": clamped}

    def jog(self, steps: int) -> Dict[str, Any]:
        """Move relative to the current target (so rapid taps add up)."""
        with self._lock:
            res = self._enqueue_move(self.target + int(steps))
        self._publish(force=True)
        return res

    def goto(self, position: int) -> Dict[str, Any]:
        with self._lock:
            if self._hold:  # a jog/goto overrides a held jog
                self._stop_locked("hold cancelled")
            new, clamped = self._clamp(int(position))
            start = self.target
            self.last_error = None
            if new != start:
                a = self.settings.approach_dir
                b = self.settings.backlash
                d = 1 if new > start else -1
                if d != a and b > 0:
                    overshoot = new - a * b
                    _, over_clamped = self._clamp(overshoot)
                    if over_clamped:
                        self._q.put(("move", self._gen, new))
                        self.target = new
                        self.last_error = "could not finish in approach direction"
                    else:
                        self._q.put(("move", self._gen, overshoot))
                        self._q.put(("move", self._gen, new))
                        self.target = new
                else:
                    self._q.put(("move", self._gen, new))
                    self.target = new
            res = {"target": new, "clamped": clamped}
        self._publish(force=True)
        return res

    def hold(self, direction: int, speed: Optional[float] = None) -> Dict[str, Any]:
        """Press-and-hold jog. Must be refreshed at least every hold_timeout seconds."""
        d = 1 if direction > 0 else -1
        with self._lock:
            now = self._clock()
            h = self._hold
            if h and h["dir"] == d and h["gen"] == self._gen:
                h["deadline"] = now + self.hold_timeout
                h["speed"] = speed
                return {"holding": d}
            if self.busy:
                self._stop_locked("hold started")
            far, _ = self._clamp(self.position + d * FAR)
            if far == self.position:
                self.last_error = "at soft limit"
                self._publish(force=True)
                return {"holding": 0, "at_limit": True}
            self._hold = {"dir": d, "deadline": now + self.hold_timeout, "gen": self._gen, "speed": speed}
            self._q.put(("hold", self._gen, far))
            self.target = far
            self.last_error = None
        self._publish(force=True)
        return {"holding": d}

    def release(self) -> Dict[str, Any]:
        """End a press-and-hold jog with a short deceleration."""
        with self._lock:
            if self._hold:
                self._hold["deadline"] = 0.0
        return self.snapshot()

    def set_zero(self, value: int = 0) -> Dict[str, Any]:
        """Declare the current knob position to be step `value` and mark the session zeroed.

        Presets made before this are shifted so they still point at the same knob positions.
        """
        with self._lock:
            if self.busy:
                raise BusyError("motor is moving; stop first")
            shift = int(value) - self.position
            for p in self.presets:
                p["position"] += shift
            self.position = int(value)
            self.target = self.position
            self.zeroed = True
            self.last_event = f"zeroed at {value}"
        self._publish(force=True)
        return self.snapshot()

    def _apply_settings_transition(self, old_s: MotionSettings, new_s: MotionSettings) -> None:
        if new_s.invert != old_s.invert:
            self.last_dir = 0  # engagement is unknown after a direction flip
            self._gap_pos = None
            self._unknown_dir = 0
            self._unknown_taken = 0
        elif new_s.backlash != old_s.backlash and self._gap_pos is not None:
            if self.last_dir == 1 and self._gap_pos >= old_s.backlash:
                self._gap_pos = new_s.backlash
            elif self.last_dir == -1 and self._gap_pos <= 0:
                self._gap_pos = 0
            else:
                self._gap_pos = max(0, min(new_s.backlash, self._gap_pos))

    def update_settings(self, changes: Dict[str, Any]) -> Dict[str, Any]:
        unknown = set(changes) - set(MotionSettings.keys())
        if unknown:
            raise ValueError(f"unknown setting(s): {', '.join(sorted(unknown))}")
        with self._lock:
            ov = dict(self._overrides)
            for k, v in changes.items():
                if v is not None:
                    ov[k] = _coerce(k, v)
            new = self._build_settings(ov)
            new.validate()
            self._apply_settings_transition(self.settings, new)
            # only keep values that differ from the config defaults
            self._overrides = {k: v for k, v in ov.items() if getattr(self._defaults, k) != v}
            self.settings = new
        self._save_settings()
        self._publish(force=True)
        return asdict(self.settings)

    def reset_settings(self) -> Dict[str, Any]:
        with self._lock:
            new = self._build_settings({})
            self._apply_settings_transition(self.settings, new)
            self._overrides = {}
            self.settings = new
        self._save_settings()
        self._publish(force=True)
        return asdict(self.settings)

    # ------------------------------------------------------------------ presets
    @staticmethod
    def _clean_name(name: Any) -> str:
        n = str(name or "").strip()
        if not n or len(n) > 40:
            raise ValueError("preset name must be 1-40 characters")
        return n

    def _find(self, pid: str) -> Dict[str, Any]:
        for p in self.presets:
            if p["id"] == pid:
                return p
        raise NotFoundError(pid)

    def add_preset(self, name: str, position: Optional[int] = None) -> Dict[str, Any]:
        with self._lock:
            p = {"id": uuid.uuid4().hex[:8], "name": self._clean_name(name),
                 "position": int(self.position if position is None else position)}
            self.presets.append(p)
        self._publish(force=True)
        return dict(p)

    def update_preset(self, pid: str, name: Optional[str] = None,
                      position: Optional[int] = None, to_current: bool = False) -> Dict[str, Any]:
        with self._lock:
            p = self._find(pid)
            if name is not None:
                p["name"] = self._clean_name(name)
            if to_current:
                p["position"] = self.position
            elif position is not None:
                p["position"] = int(position)
            out = dict(p)
        self._publish(force=True)
        return out

    def delete_preset(self, pid: str) -> None:
        with self._lock:
            p = self._find(pid)
            self.presets.remove(p)
        self._publish(force=True)

    def goto_preset(self, pid: str) -> Dict[str, Any]:
        with self._lock:
            pos = self._find(pid)["position"]
        return self.goto(pos)

    # ------------------------------------------------------------------ worker
    def _step(self, d: int, invert: bool) -> None:
        pd = -d if invert else d
        self.phase = (self.phase + pd) % 8
        self.backend.write(HALF_STEP_SEQ[self.phase])

    def _worker(self) -> None:
        while True:
            cmd = self._q.get()
            if cmd is None:
                break
            kind, gen, target = cmd
            if gen != self._gen:
                continue
            try:
                self._run_move(target, gen, hold=(kind == "hold"))
            except Exception as exc:  # pragma: no cover - hardware errors
                log.exception("move failed")
                with self._lock:
                    self.last_error = f"move failed: {exc}"
                    self._stop_locked("error")
            finally:
                try:
                    self.backend.release()  # coils off after every move
                except Exception:  # pragma: no cover
                    log.exception("release failed")
                with self._lock:
                    if kind == "hold" and self._hold and self._hold["gen"] == gen:
                        self._hold = None
                    self.speed = 0.0
                    self.moving_dir = 0
                    if self._q.empty():
                        self.state = "idle"
                        self.target = self.position
                self._publish(force=True)

    def _calc_extra(self, d: int, backlash: int) -> int:
        if backlash <= 0:
            return 0
        if self._gap_pos is not None:
            return (backlash - self._gap_pos) if d == 1 else self._gap_pos
        if self._unknown_dir == d:
            return max(0, backlash - self._unknown_taken)
        return backlash

    def _run_move(self, target: int, gen: int, hold: bool) -> None:
        with self._lock:
            s = MotionSettings(**asdict(self.settings))
            start = self.position
            delta = target - start
            if delta == 0:
                return
            d = 1 if delta > 0 else -1
            b = s.backlash
            extra = self._calc_extra(d, b)
            if self._gap_pos is None and self._unknown_dir != d:
                self._unknown_dir = d
                self._unknown_taken = 0
            total = abs(delta) + extra
            a = s.accel
            self.state = "moving"
            self.moving_dir = d
            self.total_moves += 1
            self.last_event = None
        self._publish(force=True)

        v0 = s.start_speed
        v = v0
        done = 0
        stopping = False
        t_next = self._clock()
        while done < total:
            if gen != self._gen:
                break  # stop(): abort right now
            vmax = s.max_speed
            if hold:
                h = self._hold
                if not stopping and (h is None or h["gen"] != gen or self._clock() > h["deadline"]):
                    stopping = True
                    dist = math.ceil(max(v * v - v0 * v0, 0.0) / (2 * a)) if v > v0 else 0
                    # decelerate over `dist` steps, but always finish any backlash take-up
                    total = min(total, max(done + dist, extra))
                    if done >= total:
                        break
                if h and h.get("speed"):
                    vmax = max(1.0, min(float(h["speed"]), s.max_speed))
            vstart = min(v0, vmax)
            remaining = total - done
            v = min(vmax,
                    math.sqrt(vstart * vstart + 2 * a * done),
                    math.sqrt(vstart * vstart + 2 * a * max(remaining - 1, 0)))
            self._step(d, s.invert)
            done += 1
            with self._lock:
                if done <= extra:
                    if self._gap_pos is not None:
                        self._gap_pos += d
                        if (d == 1 and self._gap_pos >= b) or (d == -1 and self._gap_pos <= 0):
                            self._gap_pos = b if d == 1 else 0
                            self.last_dir = d
                    else:
                        self._unknown_taken += 1
                        if self._unknown_taken >= b:
                            self._gap_pos = b if d == 1 else 0
                            self._unknown_dir = 0
                            self._unknown_taken = 0
                            self.last_dir = d
                else:
                    if self._gap_pos is None:
                        self._gap_pos = b if d == 1 else 0
                    self.last_dir = d
                    self.position += d
                self.speed = v
            self._publish()
            if self.realtime:
                t_next += 1.0 / v
                dt = t_next - self._clock()
                if dt > 0:
                    self._sleep(dt)
                elif dt < -0.05:  # we fell behind (scheduler hiccup): don't sprint to catch up
                    t_next = self._clock()
        if hold and gen == self._gen and not stopping:
            with self._lock:
                self.last_error = "reached soft limit"

    # ------------------------------------------------------------------ lifecycle
    def wait_idle(self, timeout: float = 10.0) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if not self.busy:
                return True
            time.sleep(0.005)
        return False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        with self._lock:
            self._stop_locked("shutdown")
        self._q.put(None)
        self._thread.join(timeout=3)
        try:
            self.backend.release()
        finally:
            self.backend.close()
