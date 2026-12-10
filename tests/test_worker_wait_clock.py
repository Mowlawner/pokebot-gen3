"""Waiting on a background worker is not stalled game time (live run 51).

The funding search waited 7-8 s of wall time per trainer assessment. The emulator runs unthrottled meanwhile, so 21 s of wall time was 216 game seconds
and the 180-game-second stall watchdog stopped a search that was working. Worker waits are now excluded from the game clock like battle time.
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules import game_clock
from modules.nuzlocke import emerald_capabilities as capabilities
from modules.nuzlocke import resource_runtime as runtime


@pytest.fixture
def clock():
    holder = SimpleNamespace(frame=0)
    with patch("modules.context.context", holder):
        game_clock.reset()
        yield holder
        game_clock.reset()


def test_time_spent_waiting_on_a_worker_is_excluded_from_active_game_seconds(clock):
    clock.frame = 600
    game_clock.worker_wait_started()
    clock.frame = 600 + 60 * 300  # five game minutes pass while the worker computes
    assert game_clock.active_game_seconds() == pytest.approx(10.0)
    game_clock.worker_wait_ended()
    clock.frame += 60 * 5
    assert game_clock.active_game_seconds() == pytest.approx(15.0)  # the clock resumes where it paused
    assert game_clock.game_seconds() == pytest.approx(10.0 + 300 + 5)  # real game time is untouched


def test_a_battle_and_a_worker_wait_that_overlap_are_counted_once(clock):
    game_clock.battle_started()
    clock.frame = 60 * 10
    game_clock.worker_wait_started()
    clock.frame = 60 * 20
    game_clock.battle_ended()  # the worker wait is still open: still paused
    clock.frame = 60 * 30
    assert game_clock.active_game_seconds() == pytest.approx(0.0)
    game_clock.worker_wait_ended()
    clock.frame = 60 * 35
    assert game_clock.active_game_seconds() == pytest.approx(5.0)


def test_ending_a_wait_that_never_started_and_a_repeated_start_are_harmless(clock):
    game_clock.worker_wait_ended()
    game_clock.worker_wait_started()
    game_clock.worker_wait_started()
    clock.frame = 60 * 10
    game_clock.worker_wait_ended()
    clock.frame = 60 * 12
    assert game_clock.active_game_seconds() == pytest.approx(2.0)


def test_one_wait_never_pauses_the_clock_longer_than_the_cap(clock):
    game_clock.worker_wait_started()
    clock.frame = int(game_clock.MAX_BATTLE_PAUSE_FRAMES) + 60 * 100
    assert game_clock.active_game_seconds() == pytest.approx(100.0)  # a wait that never ends cannot hide a hang forever


def test_the_stall_watchdog_does_not_fire_during_a_worker_wait(clock):
    from modules.nuzlocke import campaign_controller as cc

    watchdog = cc._ProgressWatchdog(first_report_after=180.0, repeat_every=120.0, clock=game_clock.active_game_seconds)
    assert watchdog.observe("same", active=True) is None
    game_clock.worker_wait_started()
    clock.frame = 60 * 216  # the 216 game seconds run 51 spent inside one 21 s wait
    assert watchdog.observe("same", active=True) is None
    game_clock.worker_wait_ended()
    clock.frame += 60 * 181  # ...but 181 more with nothing changing, outside a wait, still reports
    assert watchdog.observe("same", active=True) == pytest.approx(181.0)


# -- the two waiting loops ---------------------------------------------------------------------------------------------


def _target():
    return capabilities._MoneyTrainerTarget((0, 17), "trainer:(0, 17):3", 10, "catalog")


def test_the_money_assessment_pauses_the_clock_while_pending_and_resumes_when_done_or_closed(clock):
    answers = [(SimpleNamespace(readiness_status=capabilities._MONEY_PENDING), False)] * 3 + [
        (SimpleNamespace(readiness_status="prepare"), True)
    ]
    with patch.object(capabilities, "_assess_money_trainer", side_effect=lambda *a, **k: answers.pop(0)):
        generator = capabilities._assess_money_trainer_in_background(_target())
        next(generator)
        clock.frame = 60 * 500
        assert game_clock.active_game_seconds() == pytest.approx(0.0)  # paused while pending
        with pytest.raises(StopIteration):
            while True:
                next(generator)
    clock.frame = 60 * 510
    assert game_clock.active_game_seconds() == pytest.approx(10.0)  # resumed when it finished

    game_clock.reset()
    clock.frame = 0
    pending = [(SimpleNamespace(readiness_status=capabilities._MONEY_PENDING), False)] * 5
    with patch.object(capabilities, "_assess_money_trainer", side_effect=lambda *a, **k: pending.pop(0)):
        generator = capabilities._assess_money_trainer_in_background(_target())
        next(generator)
        generator.close()  # the controller dropped the loop mid-wait
    clock.frame = 60 * 20
    assert game_clock.active_game_seconds() == pytest.approx(20.0)


def test_the_source_evaluation_poll_pauses_while_pending_and_resumes_on_the_answer(clock):
    calls = {"n": 0}

    def call():
        calls["n"] += 1
        if calls["n"] < 3:
            raise runtime.SourceEvaluationPending()
        return "done"

    with patch.object(runtime, "_SOURCE_EVALUATION_POLL_SECONDS", 0.0):
        generator = runtime._poll_until_evaluated(call)
        outcome = None
        try:
            while True:
                next(generator)
                clock.frame += 60 * 100
        except StopIteration as stop:
            outcome = stop.value
    assert outcome == "done"
    assert game_clock.active_game_seconds() == pytest.approx(
        0.0, abs=1e-6
    )  # the 200 game seconds of waiting were excluded
    clock.frame += 60 * 7
    assert game_clock.active_game_seconds() == pytest.approx(7.0)  # running again after the answer
