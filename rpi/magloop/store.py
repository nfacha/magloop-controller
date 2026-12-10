"""Persistent JSON settings file (motion-settings overrides only) with atomic writes.

Position, zero and presets are deliberately NOT stored: they are per boot.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict

log = logging.getLogger("magloop.store")


class SettingsStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def load(self) -> Dict[str, Any]:
        try:
            data = json.loads(self.path.read_text())
            if isinstance(data, dict):
                return data
            log.warning("settings file %s is not an object; using config defaults", self.path)
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as exc:
            log.error("could not read settings file %s: %s (using config defaults)", self.path, exc)
        return {}

    def save(self, data: Dict[str, Any]) -> None:
        """Write to a temp file in the same dir, fsync, then rename over the old file."""
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".settings-", suffix=".tmp", dir=str(self.path.parent))
            try:
                with os.fdopen(fd, "w") as f:
                    json.dump(data, f, indent=2, sort_keys=True)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, self.path)
                if hasattr(os, "O_DIRECTORY"):
                    try:  # make the rename durable
                        dfd = os.open(str(self.path.parent), os.O_DIRECTORY)
                        try:
                            os.fsync(dfd)
                        finally:
                            os.close(dfd)
                    except OSError:
                        pass
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
