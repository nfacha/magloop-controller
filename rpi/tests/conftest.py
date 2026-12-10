import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from magloop.backends import MockBackend  # noqa: E402
from magloop.controller import Controller, MotionSettings  # noqa: E402
from magloop.store import SettingsStore  # noqa: E402


@pytest.fixture
def make_ctl(tmp_path):
    made = []

    def _make(realtime=False, saved=None, **settings):
        backend = MockBackend()
        backend.keep_history = True
        store = SettingsStore(tmp_path / "settings.json")
        if saved is not None:
            store.save(saved)
        ctl = Controller(backend, store, MotionSettings(**settings), steps_per_rev=4096,
                         hold_timeout=0.3, realtime=realtime)
        made.append(ctl)
        return ctl

    yield _make
    for c in made:
        c.close()
