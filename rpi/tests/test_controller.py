import json
import threading
import time

from magloop.controller import HALF_STEP_SEQ, BusyError, NotFoundError
import pytest


def test_half_step_sequence_is_valid():
    assert len(HALF_STEP_SEQ) == 8
    for a, b in zip(HALF_STEP_SEQ, HALF_STEP_SEQ[1:] + HALF_STEP_SEQ[:1]):
        # consecutive half-steps differ by exactly one coil
        assert sum(x != y for x, y in zip(a, b)) == 1
        assert 1 <= sum(a) <= 2


def test_jog_moves_and_deenergises(make_ctl):
    c = make_ctl()
    c.jog(100)
    assert c.wait_idle(5)
    assert c.position == 100
    assert c.backend.levels == (0, 0, 0, 0), "coils must be off after a move"
    # 100 steps + the final release write (+ the release at start-up)
    assert c.backend.writes == 102
    c.jog(-40)
    assert c.wait_idle(5)
    assert c.position == 60
    assert c.backend.levels == (0, 0, 0, 0)


def test_phase_sequence_forward_and_reverse(make_ctl):
    c = make_ctl()
    c.backend.history.clear()
    c.jog(8)
    c.wait_idle(5)
    steps = c.backend.history[:-1]
    assert steps == [HALF_STEP_SEQ[(1 + i) % 8] for i in range(8)]
    c.backend.history.clear()
    c.jog(-3)
    c.wait_idle(5)
    assert c.backend.history[:-1] == [HALF_STEP_SEQ[7], HALF_STEP_SEQ[6], HALF_STEP_SEQ[5]]


def test_invert_reverses_phase_direction_not_position(make_ctl):
    c = make_ctl(invert=True)
    c.backend.history.clear()
    c.jog(2)
    c.wait_idle(5)
    assert c.position == 2
    assert c.backend.history[:-1] == [HALF_STEP_SEQ[7], HALF_STEP_SEQ[6]]


def test_goto_absolute_and_rapid_jogs_accumulate(make_ctl):
    c = make_ctl()
    c.goto(500)
    c.jog(10)
    c.jog(10)
    assert c.target == 520
    assert c.wait_idle(5)
    assert c.position == 520
    c.goto(-250)
    c.wait_idle(5)
    assert c.position == -250


def test_soft_limits_clamp(make_ctl):
    c = make_ctl(limits_enabled=True, min_steps=0, max_steps=300)
    c.set_zero()
    r = c.goto(1000)
    assert r == {"target": 300, "clamped": True}
    c.wait_idle(5)
    assert c.position == 300
    c.jog(-5000)
    c.wait_idle(5)
    assert c.position == 0
    assert c.hold(-1)["holding"] == 0  # already at the limit


def test_limits_disabled_allows_any_position(make_ctl):
    c = make_ctl(limits_enabled=False, min_steps=0, max_steps=10)
    c.goto(-50)
    c.wait_idle(5)
    assert c.position == -50


def test_backlash_applied_only_on_direction_change(make_ctl):
    c = make_ctl(backlash=12)
    c.backend.history.clear()
    c.jog(50)                 # first move after startup: takes up backlash (50 + 12)
    c.wait_idle(5)
    assert len(c.backend.history) - 1 == 62
    c.backend.history.clear()
    c.jog(20)                 # same direction: no backlash
    c.wait_idle(5)
    assert len(c.backend.history) - 1 == 20
    c.backend.history.clear()
    c.jog(-30)                # reversal: 30 + 12 physical steps
    c.wait_idle(5)
    assert len(c.backend.history) - 1 == 42
    assert c.position == 40   # logical position ignores backlash steps


def test_stop_aborts_immediately_and_flushes_queue(make_ctl):
    c = make_ctl(realtime=True, max_speed=400, start_speed=400, accel=100000)
    c.goto(4000)              # ~10 s at 400 steps/s
    c.jog(1000)               # queued behind it
    time.sleep(0.15)
    c.stop()
    assert c.wait_idle(1), "stop must end motion quickly"
    pos = c.position
    assert 0 < pos < 400
    time.sleep(0.1)
    assert c.position == pos, "queued command must have been discarded"
    assert c.backend.levels == (0, 0, 0, 0)
    assert c.target == pos
    # a new command after stop works normally
    c.jog(5)
    c.wait_idle(5)
    assert c.position == pos + 5


def test_ramp_accelerates_and_decelerates(make_ctl):
    c = make_ctl(realtime=True, max_speed=2000, start_speed=200, accel=20000)
    speeds = []
    c.add_listener(lambda s: speeds.append(s["speed"]))
    c._publish = (lambda orig: (lambda force=False: orig(True)))(c._publish)  # unthrottled
    c.jog(600)
    c.wait_idle(5)
    sp = [s for s in speeds if s > 0]
    assert sp[0] < 400, "should start slow"
    assert max(sp) == pytest.approx(2000, rel=0.01), "should reach max speed"
    assert sp[-1] < 400, "should end slow"


def test_hold_runs_until_keepalive_stops(make_ctl):
    c = make_ctl(realtime=True, max_speed=1000, start_speed=200, accel=5000)
    c.hold(1)
    t_end = time.monotonic() + 0.6
    while time.monotonic() < t_end:   # keep-alives for 0.6 s
        c.hold(1)
        time.sleep(0.1)
    assert c.state == "moving"
    assert c.wait_idle(2), "hold must stop once keep-alives end (dead-man)"
    assert c.position > 200
    p = c.position
    time.sleep(0.2)
    assert c.position == p
    assert c.backend.levels == (0, 0, 0, 0)


def test_hold_release_decelerates_quickly(make_ctl):
    c = make_ctl(realtime=True, max_speed=1000, start_speed=200, accel=5000)
    c.hold(-1, speed=300)
    time.sleep(0.2)
    c.release()
    assert c.wait_idle(1)
    assert c.position < 0


def test_hold_respects_limits(make_ctl):
    c = make_ctl(realtime=True, max_speed=2000, start_speed=500, accel=50000,
                 limits_enabled=True, min_steps=-100, max_steps=100)
    c.set_zero()
    c.hold(1)
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline and c.busy:
        c.hold(1)
        time.sleep(0.05)
    assert c.wait_idle(2)
    assert c.position == 100


def test_set_zero_rejected_while_moving(make_ctl):
    c = make_ctl(realtime=True, max_speed=200, start_speed=200)
    c.jog(400)
    time.sleep(0.05)
    with pytest.raises(BusyError):
        c.set_zero()
    c.stop()
    c.wait_idle(2)
    assert not c.zeroed
    c.set_zero()
    assert c.position == 0 and c.target == 0 and c.zeroed


def test_settings_persist_but_position_and_presets_are_per_boot(make_ctl, tmp_path):
    c = make_ctl(backlash=3)
    c.jog(123)
    c.wait_idle(5)
    c.set_zero(0)
    c.jog(77)
    c.wait_idle(5)
    c.update_settings({"max_speed": 321, "invert": True, "limits_enabled": True,
                       "min_steps": -10, "max_steps": 9000})
    c.add_preset("40m FT8")
    assert c.zeroed and c.position == 77
    c.close()

    data = json.loads((tmp_path / "settings.json").read_text())
    assert set(data) == {"version", "settings"}, "only settings may be written to disk"
    assert data["settings"]["max_speed"] == 321
    assert not list(tmp_path.glob(".settings-*.tmp")), "no temp files left behind"

    c2 = make_ctl(backlash=3)  # simulated service restart / reboot
    assert c2.position == 0 and c2.target == 0
    assert c2.zeroed is False
    assert c2.presets == []
    assert c2.phase == 0 and c2.last_dir == 0
    snap = c2.snapshot()
    assert snap["zeroed"] is False and snap["presets"] == []
    # motion settings survived
    assert c2.settings.max_speed == 321 and c2.settings.invert is True
    assert c2.settings.limits_enabled and c2.settings.max_steps == 9000
    assert snap["limits_active"] is False, "limits must stay inactive until zeroed this boot"


def test_old_state_file_contents_are_ignored(make_ctl):
    """A pre-1.1 state file (position/phase/presets) must not restore any position."""
    c = make_ctl(saved={"position": 5000, "phase": 3, "last_dir": 1,
                        "presets": [{"id": "x", "name": "old", "position": 5000}],
                        "settings": {"backlash": 4}})
    assert c.position == 0 and c.phase == 0 and c.presets == [] and not c.zeroed
    assert c.settings.backlash == 4


def test_limits_inactive_until_zeroed(make_ctl):
    c = make_ctl(limits_enabled=True, min_steps=0, max_steps=300)
    s = c.snapshot()
    assert s["zeroed"] is False and s["limits_active"] is False
    r = c.goto(1000)                      # not zeroed: no clamping
    assert r == {"target": 1000, "clamped": False}
    c.wait_idle(5)
    c.goto(-200)
    c.wait_idle(5)
    assert c.position == -200
    c.set_zero()                           # now zero is known: limits apply
    s = c.snapshot()
    assert s["zeroed"] is True and s["limits_active"] is True
    assert c.goto(1000) == {"target": 300, "clamped": True}
    c.wait_idle(5)
    assert c.position == 300
    assert c.jog(-1000)["target"] == 0


def test_set_zero_keeps_presets_on_the_same_knob_position(make_ctl):
    c = make_ctl()
    c.goto(1000)
    c.wait_idle(5)
    p = c.add_preset("20m")              # at 1000 steps since boot
    c.goto(400)
    c.wait_idle(5)
    c.set_zero()                          # 400 becomes 0 -> preset moves to 600
    assert c.presets[0]["position"] == 600
    c.goto_preset(p["id"])
    c.wait_idle(5)
    assert c.position == 600


def test_corrupt_settings_file_is_tolerated(tmp_path, make_ctl):
    (tmp_path / "settings.json").write_text("{not json")
    c = make_ctl(backlash=2)
    assert c.position == 0 and c.settings.backlash == 2
    c.update_settings({"backlash": 5})   # rewrites a valid file
    assert json.loads((tmp_path / "settings.json").read_text())["settings"]["backlash"] == 5


def test_settings_validation(make_ctl):
    c = make_ctl()
    with pytest.raises(ValueError):
        c.update_settings({"min_steps": 10, "max_steps": 5})
    with pytest.raises(ValueError):
        c.update_settings({"bogus": 1})
    with pytest.raises(ValueError):
        c.update_settings({"backlash": 1.5})
    with pytest.raises(ValueError):
        c.update_settings({"start_speed": 900, "max_speed": 500})
    assert c.settings.max_speed == 500
    c.update_settings({"invert": "true"})
    assert c.settings.invert is True
    c.reset_settings()
    assert c.settings.invert is False


def test_presets_crud_and_goto(make_ctl):
    c = make_ctl()
    a = c.add_preset("20m SSB", 1500)
    b = c.add_preset("  40m FT8 ")
    assert b["name"] == "40m FT8" and b["position"] == 0
    c.update_preset(a["id"], name="20m FT8")
    c.update_preset(a["id"], position=1600)
    c.goto_preset(a["id"])
    c.wait_idle(5)
    assert c.position == 1600
    c.update_preset(b["id"], to_current=True)
    assert c.presets[1]["position"] == 1600
    c.delete_preset(a["id"])
    assert [p["name"] for p in c.presets] == ["40m FT8"]
    with pytest.raises(NotFoundError):
        c.goto_preset(a["id"])
    with pytest.raises(ValueError):
        c.add_preset("")
    with pytest.raises(ValueError):
        c.add_preset("x" * 41)


def test_concurrent_commands_are_safe(make_ctl):
    c = make_ctl()

    def spam(sign):
        for _ in range(50):
            c.jog(sign * 3)

    ts = [threading.Thread(target=spam, args=(s,)) for s in (1, 1, -1)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert c.wait_idle(10)
    assert c.position == 150  # 2*50*3 - 50*3


def test_first_move_after_startup_and_invert_takes_up_backlash(make_ctl):
    c = make_ctl(backlash=15)
    c.backend.history.clear()
    c.jog(-20)
    assert c.wait_idle(5)
    assert len(c.backend.history) - 1 == 35  # 15 slack + 20 position
    assert c.position == -20
    assert c.last_dir == -1

    # Changing invert resets engagement to unknown, so next move compensates again
    c.update_settings({"invert": True})
    assert c.last_dir == 0
    c.backend.history.clear()
    c.jog(-10)
    assert c.wait_idle(5)
    assert len(c.backend.history) - 1 == 25  # 15 slack + 10 position
    assert c.position == -30


def test_stop_during_backlash_takeup_tracks_remaining_slack(make_ctl):
    c = make_ctl(realtime=True, backlash=100, max_speed=200, start_speed=200, accel=100000)
    c.jog(10)
    assert c.wait_idle(5)
    assert c.position == 10 and c.last_dir == 1

    # Reverse and stop partway through the 100-step backlash take-up
    c.backend.history.clear()
    c.jog(-20)
    time.sleep(0.15)  # ~30 steps at 200 steps/s (< 100 backlash)
    c.stop()
    assert c.wait_idle(2)
    taken = len(c.backend.history) - 1
    assert 0 < taken < 100
    assert c.position == 10, "knob must not move during backlash take-up"

    # Continuing in the same direction finishes only the remaining slack (100 - taken) + 20
    c.backend.history.clear()
    c.jog(-20)
    assert c.wait_idle(5)
    assert len(c.backend.history) - 1 == (100 - taken) + 20
    assert c.position == -10

    # Now stop partway through a + reversal, then reverse back to - before slack is taken up
    c.backend.history.clear()
    c.jog(20)
    time.sleep(0.15)
    c.stop()
    assert c.wait_idle(2)
    taken_pos = len(c.backend.history) - 1
    assert 0 < taken_pos < 100
    assert c.position == -10

    c.backend.history.clear()
    c.jog(-15)
    assert c.wait_idle(5)
    # Must only take up the `taken_pos` steps we backed off, not a full 100
    assert len(c.backend.history) - 1 == taken_pos + 15
    assert c.position == -25


def test_goto_arriving_in_approach_dir_goes_directly(make_ctl):
    c = make_ctl(backlash=20, approach_dir=1)
    c.jog(10)
    assert c.wait_idle(5)
    c.backend.history.clear()
    c.goto(50)  # +1 matches approach_dir=+1: direct move, no extra backlash
    assert c.wait_idle(5)
    assert len(c.backend.history) - 1 == 40
    assert c.position == 50


def test_goto_against_approach_dir_overshoots_and_returns(make_ctl):
    c = make_ctl(backlash=20, approach_dir=1)
    c.jog(100)
    assert c.wait_idle(5)
    assert c.position == 100 and c.last_dir == 1

    c.backend.history.clear()
    c.goto(40)  # -1 is against approach_dir=+1 -> overshoot to 20, then return to 40
    assert c.wait_idle(5)
    assert c.position == 40
    assert c.last_dir == 1
    # Leg 1 (100->20): 20 backlash + 80 steps = 100, plus release
    # Leg 2 (20->40): 20 backlash + 20 steps = 40, plus release
    assert len(c.backend.history) - 2 == 140

    # Preset goto uses the same approach direction logic
    p = c.add_preset("band", 10)
    c.goto_preset(p["id"])
    assert c.wait_idle(5)
    assert c.position == 10
    assert c.last_dir == 1


def test_goto_overshoot_blocked_by_soft_limit(make_ctl):
    c = make_ctl(backlash=30, approach_dir=1, limits_enabled=True, min_steps=0, max_steps=500)
    c.jog(100)
    assert c.wait_idle(5)
    c.set_zero(100)

    c.backend.history.clear()
    c.goto(20)  # overshoot would be 20 - 30 = -10 < min_steps (0)
    assert c.wait_idle(5)
    assert c.position == 20
    assert c.last_error == "could not finish in approach direction"
    # Direct move without crossing min_steps=0: 30 backlash + 80 steps = 110
    assert len(c.backend.history) - 1 == 110


def test_old_settings_file_without_approach_dir_loads_default(make_ctl):
    c = make_ctl(saved={"version": 2, "settings": {"backlash": 15, "max_speed": 400}})
    assert c.settings.backlash == 15
    assert c.settings.max_speed == 400.0
    assert c.settings.approach_dir == 1
