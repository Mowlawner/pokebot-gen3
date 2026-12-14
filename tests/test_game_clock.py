from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules import game_clock
from modules.nuzlocke import campaign_controller as cc


def test_game_seconds_follow_frames_not_wall_time():
    with patch("modules.context.context", SimpleNamespace(frame=600)):
        assert game_clock.game_seconds() == 10.0
    with patch("modules.context.context", SimpleNamespace(frame=0)):
        assert game_clock.game_seconds() == 0.0


def test_the_clock_never_raises():
    with patch("modules.context.context", SimpleNamespace()):
        assert game_clock.game_seconds() == 0.0


def test_the_controller_stall_detectors_run_on_game_time():
    frames = [0]
    with patch.object(cc, "game_seconds", lambda: frames[0] / 60.0):
        watchdog = cc._ProgressWatchdog(first_report_after=180.0, repeat_every=60.0, clock=cc.game_seconds)
        assert watchdog.observe("same", active=True) is None
        frames[0] = 60 * 179
        assert watchdog.observe("same", active=True) is None
        frames[0] = 60 * 181  # 181 game seconds with no change, however fast the emulator ran them
        assert watchdog.observe("same", active=True) == 181.0


# --- battle time is paused, not reset ----------------------------------------------------------------------------


def _clock_at(frames):
    holder = SimpleNamespace(frame=0)
    patcher = patch("modules.context.context", holder)
    patcher.start()
    game_clock.reset()
    return holder, patcher


def test_time_inside_a_battle_is_excluded_from_active_game_seconds():
    holder, patcher = _clock_at(0)
    try:
        holder.frame = 600  # 10 s
        game_clock.battle_started()
        holder.frame = 600 + 60 * 30  # a 30 s battle
        assert game_clock.active_game_seconds() == 10.0  # an open battle is already excluded
        game_clock.battle_ended()
        holder.frame += 60 * 5
        assert game_clock.active_game_seconds() == 15.0
        assert game_clock.game_seconds() == 45.0  # the plain clock is unchanged
    finally:
        patcher.stop()
        game_clock.reset()


def test_ending_a_battle_that_never_started_and_starting_one_twice_are_harmless():
    holder, patcher = _clock_at(0)
    try:
        game_clock.battle_ended()
        holder.frame = 60
        game_clock.battle_started()
        holder.frame = 120
        game_clock.battle_started()  # the second start must not move the first one
        holder.frame = 180
        game_clock.battle_ended()
        assert game_clock.active_game_seconds() == 0.0 + (180 - 180) / 60.0 + 1.0  # only the first second is outside
    finally:
        patcher.stop()
        game_clock.reset()


def test_one_battle_never_pauses_the_clock_beyond_the_cap():
    holder, patcher = _clock_at(0)
    try:
        game_clock.battle_started()
        holder.frame = game_clock.MAX_BATTLE_PAUSE_FRAMES + 60 * 100  # a "battle" that never reports its end
        assert game_clock.active_game_seconds() == 100.0
    finally:
        patcher.stop()
        game_clock.reset()


def test_battle_wall_seconds_accumulate_across_battles():
    holder, patcher = _clock_at(0)
    now = [100.0]
    try:
        with patch.object(game_clock.time, "monotonic", lambda: now[0]):
            game_clock.battle_started()
            now[0] = 130.0
            assert game_clock.battle_wall_seconds() == 30.0
            game_clock.battle_ended()
            now[0] = 200.0
            game_clock.battle_started()
            now[0] = 210.0
            game_clock.battle_ended()
            assert game_clock.battle_wall_seconds() == 40.0
    finally:
        patcher.stop()
        game_clock.reset()


# --- the watchdogs use it ----------------------------------------------------------------------------------------


def _no_progress_controller():
    from tests.test_roster_preparation_resilience import FakeFailureController

    controller = FakeFailureController()
    controller._progress_watchdog = None  # created lazily on the active (battle-excluding) clock
    controller._progress_sample_age = 10_000
    controller._progress_sample = None
    return controller


def _observe(controller, printed):
    controller._progress_sample_age = 10_000
    with (
        patch.object(cc, "print_always", lambda m: printed.append(m() if callable(m) else m)),
        patch.object(cc, "_sample_player_location", lambda: ("map", (1, 2))),
        patch.object(cc, "_sample_party_exp", lambda: 500),
        patch.object(cc, "_live_game_state", lambda: "OVERWORLD"),
        patch.object(cc, "background_assessment_age", lambda: None),
    ):
        controller._observe_no_progress()


def test_a_long_battle_does_not_make_the_no_progress_watchdog_fire():
    holder, patcher = _clock_at(0)
    printed = []
    try:
        controller = _no_progress_controller()
        _observe(controller, printed)  # starts the watchdog at frame 0
        holder.frame = 600
        game_clock.battle_started()
        holder.frame = 600 + 60 * 400  # a 400 s battle: the controller is not stepped meanwhile
        game_clock.battle_ended()
        _observe(controller, printed)
        assert not any("CAMPAIGN_NO_PROGRESS" in line for line in printed)
        holder.frame += 60 * 200  # 200 s of idleness outside battle: still under the 240 s threshold
        _observe(controller, printed)
        assert not any("CAMPAIGN_NO_PROGRESS" in line for line in printed)
    finally:
        patcher.stop()
        game_clock.reset()


def test_a_loop_that_keeps_entering_battles_without_progress_is_still_caught():
    holder, patcher = _clock_at(0)
    printed = []
    wall_floor = patch.object(
        cc, "_WATCHDOG_MIN_WALL_SECONDS", 0.0
    )  # the frames are synthetic; this test has no real time to wait
    wall_floor.start()
    try:
        controller = _no_progress_controller()
        _observe(controller, printed)
        for _ in range(12):  # 40 s of idling, then a 20 s battle that gains nothing (a flee), over and over
            holder.frame += 60 * 40
            _observe(controller, printed)
            game_clock.battle_started()
            holder.frame += 60 * 20
            game_clock.battle_ended()
            _observe(controller, printed)
        assert any("CAMPAIGN_NO_PROGRESS" in line for line in printed)
    finally:
        wall_floor.stop()
        patcher.stop()
        game_clock.reset()


# --- a real-time floor on the game-time watchdogs (live runs 51 and 54) -----------------------------------------------


def test_game_time_alone_does_not_report_while_little_real_time_has_passed():
    """Unthrottled, 240 game seconds is about 35 s of real time, which a controller waiting on a worker can spend doing nothing visible."""

    game = [0.0]
    wall = [0.0]
    watchdog = cc._ProgressWatchdog(
        first_report_after=240.0,
        repeat_every=240.0,
        clock=lambda: game[0],
        min_wall_seconds=60.0,
        wall_clock=lambda: wall[0],
    )
    assert watchdog.observe("same", active=True) is None
    game[0], wall[0] = 300.0, 35.0  # game threshold passed, real floor not
    assert watchdog.observe("same", active=True) is None
    game[0], wall[0] = 900.0, 61.0  # both passed: a real stall
    assert watchdog.observe("same", active=True) == 900.0


def test_at_one_times_speed_the_real_floor_changes_nothing():
    game = [0.0]
    wall = [0.0]
    watchdog = cc._ProgressWatchdog(
        first_report_after=240.0,
        repeat_every=240.0,
        clock=lambda: game[0],
        min_wall_seconds=60.0,
        wall_clock=lambda: wall[0],
    )
    watchdog.observe("same", active=True)
    game[0], wall[0] = 241.0, 241.0
    assert watchdog.observe("same", active=True) == 241.0


def test_a_change_restarts_both_clocks():
    game = [0.0]
    wall = [0.0]
    watchdog = cc._ProgressWatchdog(
        first_report_after=240.0,
        repeat_every=240.0,
        clock=lambda: game[0],
        min_wall_seconds=60.0,
        wall_clock=lambda: wall[0],
    )
    watchdog.observe("a", active=True)
    game[0], wall[0] = 200.0, 50.0
    assert watchdog.observe("b", active=True) is None  # changed: both restart here
    game[0], wall[0] = 440.0, 100.0  # 240 game seconds since the change but only 50 real
    assert watchdog.observe("b", active=True) is None
    game[0], wall[0] = 441.0, 111.0
    assert watchdog.observe("b", active=True) == 241.0


def test_the_controller_watchdogs_carry_the_real_time_floor():
    assert cc._WATCHDOG_MIN_WALL_SECONDS >= 30.0


# -- worker waits are shown at real-time speed (owner, 2026-11-30) ---------------------------------------------------------------


class _PacingEmulator:
    def __init__(self):
        self.calls = []

    def set_wait_pacing(self, enabled):
        self.calls.append(enabled)


def _with_emulator(emulator):
    from modules.context import context

    previous = context.emulator
    context.emulator = emulator
    return context, previous


def test_a_wait_is_a_state_not_a_count_so_repeated_starts_and_one_end_leave_pacing_off():
    """``_poll_until_evaluated`` calls ``worker_wait_started`` on every pending retry and ``worker_wait_ended`` once (run 74 stayed paced at 60 fps)."""

    from modules import game_clock

    game_clock.reset()
    emulator = _PacingEmulator()
    context, previous = _with_emulator(emulator)
    try:
        for _ in range(7):  # seven pending retries
            game_clock.worker_wait_started()
        assert emulator.calls == [True]  # switched on once, not seven times
        game_clock.worker_wait_ended()
        assert emulator.calls == [True, False]
        game_clock.worker_wait_ended()  # an end with no wait open (the other wait sites end in a ``finally``) changes nothing
        assert emulator.calls == [True, False]
    finally:
        context.emulator = previous
        game_clock.reset()


def test_an_end_without_a_start_never_turns_pacing_on_or_off():
    from modules import game_clock

    game_clock.reset()
    emulator = _PacingEmulator()
    context, previous = _with_emulator(emulator)
    try:
        game_clock.worker_wait_ended()
        assert emulator.calls == []
    finally:
        context.emulator = previous
        game_clock.reset()


def test_the_emulator_lets_pacing_lapse_if_an_end_is_never_reported():
    from unittest.mock import patch

    # modules.libmgba loads the native mGBA library; CI's unit tier has only the Python extension, so this skips there.
    pytest.importorskip("mgba.audio", exc_type=ImportError)
    from modules.libmgba import LibmgbaEmulator

    emulator = LibmgbaEmulator.__new__(LibmgbaEmulator)  # no ROM needed: only the pacing state is exercised
    with patch("modules.libmgba.time.monotonic", return_value=1000.0):
        emulator.set_wait_pacing(True)
        assert emulator._wait_pacing_active() is True
    with patch("modules.libmgba.time.monotonic", return_value=1000.0 + emulator.WAIT_PACING_LIMIT_SECONDS + 1):
        assert emulator._wait_pacing_active() is False  # a lost end cannot hold the game at real-time speed for good
        emulator.set_wait_pacing(True)  # a later, real wait works again
        assert emulator._wait_pacing_active() is True
    emulator.set_wait_pacing(False)
    assert emulator._wait_pacing_active() is False


def test_reset_drops_a_wait_that_never_ended():
    from modules import game_clock

    game_clock.reset()
    emulator = _PacingEmulator()
    context, previous = _with_emulator(emulator)
    try:
        game_clock.worker_wait_started()
        game_clock.reset()
        assert emulator.calls == [True, False]
    finally:
        context.emulator = previous
        game_clock.reset()


def test_a_missing_emulator_never_breaks_the_clock():
    from modules import game_clock

    game_clock.reset()
    context, previous = _with_emulator(None)
    try:
        game_clock.worker_wait_started()
        game_clock.worker_wait_ended()
    finally:
        context.emulator = previous
        game_clock.reset()
