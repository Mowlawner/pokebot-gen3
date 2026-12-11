"""A run can save its state the first time an objective is selected, so a failure an hour in can be replayed in seconds (runs 53 and 54)."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from modules import state_capture
from tools import supervised_run


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.delenv(state_capture.ENVIRONMENT_VARIABLE, raising=False)
    state_capture.reset()
    yield
    state_capture.reset()


def test_nothing_is_captured_unless_the_environment_names_the_objective(monkeypatch):
    emulator = MagicMock()
    with patch("modules.context.context", SimpleNamespace(emulator=emulator, frame=5)):
        assert state_capture.capture_state_for("defeat_roxanne") is False
        monkeypatch.setenv(state_capture.ENVIRONMENT_VARIABLE, "prepare_roxanne")
        assert state_capture.capture_state_for("defeat_roxanne") is False
    emulator.create_save_state.assert_not_called()


def test_the_named_objective_is_captured_once_with_a_suffix(monkeypatch):
    monkeypatch.setenv(state_capture.ENVIRONMENT_VARIABLE, "defeat_roxanne, other")
    emulator = MagicMock()
    with patch("modules.context.context", SimpleNamespace(emulator=emulator, frame=5)), patch(
        "modules.console.print_always"
    ) as printed:
        assert state_capture.capture_state_for("defeat_roxanne") is True
        assert state_capture.capture_state_for("defeat_roxanne") is False  # once per objective
        assert state_capture.capture_state_for("other") is True
        assert state_capture.capture_state_for(None) is False
    assert [call.kwargs["suffix"] for call in emulator.create_save_state.call_args_list] == [
        "at_defeat_roxanne",
        "at_other",
    ]
    assert printed.call_count == 2


def test_a_failing_save_is_reported_never_raised_and_not_retried_every_step(monkeypatch):
    monkeypatch.setenv(state_capture.ENVIRONMENT_VARIABLE, "defeat_roxanne")
    emulator = MagicMock()
    emulator.create_save_state.side_effect = OSError("disk full")
    with patch("modules.context.context", SimpleNamespace(emulator=emulator, frame=5)), patch(
        "modules.console.print_always"
    ) as printed:
        assert state_capture.capture_state_for("defeat_roxanne") is False
        assert state_capture.capture_state_for("defeat_roxanne") is False
    assert emulator.create_save_state.call_count == 1
    assert "CAPTURE_FAILED" in printed.call_args[0][0]()


def test_the_supervisor_passes_the_option_to_the_bot_and_finds_what_it_captured(tmp_path):
    command, env = supervised_run.build_command(
        "copy", speed=0, headless=True, event_log=tmp_path / "e.jsonl", capture_state_at="defeat_roxanne"
    )
    assert env["POKEBOT_CAPTURE_STATE_AT"] == "defeat_roxanne" and "--no-save-state" in command
    _command, plain = supervised_run.build_command("copy", speed=0, headless=True, event_log=tmp_path / "e.jsonl")
    assert "POKEBOT_CAPTURE_STATE_AT" not in plain
    states = tmp_path / "copy" / "states"
    states.mkdir(parents=True)
    (states / "2026-11-24_10-00-00_at_defeat_roxanne.ss1").write_bytes(b"x")
    (states / "2026-11-24_09-00-00.ss1").write_bytes(b"x")  # an ordinary shutdown state is not a capture
    assert [p.name for p in supervised_run.captured_states("copy", root=tmp_path)] == [
        "2026-11-24_10-00-00_at_defeat_roxanne.ss1"
    ]


def test_a_stall_saves_its_state_at_most_twice_and_can_be_turned_off(monkeypatch):
    emulator = MagicMock()
    with patch("modules.context.context", SimpleNamespace(emulator=emulator, frame=9)), patch(
        "modules.console.print_always"
    ):
        assert state_capture.capture_stall_state("no_progress") is True
        assert state_capture.capture_stall_state("no progress!") is True
        assert (
            state_capture.capture_stall_state("no_progress") is False
        )  # a long stall is saved once or twice, not per report
    assert [call.kwargs["suffix"] for call in emulator.create_save_state.call_args_list] == [
        "at_stall_no_progress",
        "at_stall_no_progress_",
    ]
    state_capture.reset()
    monkeypatch.setenv(state_capture.STALL_ENVIRONMENT_VARIABLE, "0")
    assert state_capture.capture_stall_state("x") is False


def test_a_failed_stall_capture_never_reaches_the_run():
    emulator = MagicMock()
    emulator.create_save_state.side_effect = RuntimeError("disk full")
    with patch("modules.context.context", SimpleNamespace(emulator=emulator, frame=9)):
        assert state_capture.capture_stall_state("no_progress") is False


def test_the_replay_tool_prefers_the_newest_stall_state(tmp_path):
    import os
    import time

    from tools import replay_state

    states = tmp_path / "states"
    states.mkdir()
    (states / "a_at_defeat_roxanne.ss1").write_bytes(b"x")
    stall = states / "b_at_stall_no_progress.ss1"
    stall.write_bytes(b"x")
    os.utime(states / "a_at_defeat_roxanne.ss1", (time.time() + 100, time.time() + 100))  # newer, but not a stall state
    assert replay_state.newest_state(tmp_path) == stall
    stall.unlink()
    assert replay_state.newest_state(tmp_path).name == "a_at_defeat_roxanne.ss1"
    assert replay_state.newest_state(tmp_path / "missing") is None


def test_battle_capture_is_off_unless_asked_and_bounded(monkeypatch):
    from unittest.mock import MagicMock

    from modules import state_capture
    from modules.context import context

    state_capture.reset()
    saved = MagicMock()
    monkeypatch.setattr(context, "emulator", saved, raising=False)
    monkeypatch.delenv(state_capture.BATTLE_ENVIRONMENT_VARIABLE, raising=False)
    assert state_capture.capture_battle_state("wild") is False
    monkeypatch.setenv(state_capture.BATTLE_ENVIRONMENT_VARIABLE, "2")
    assert [state_capture.capture_battle_state(kind) for kind in ("wild", "trainer", "wild")] == [True, True, False]
    assert [call.kwargs["suffix"] for call in saved.create_save_state.call_args_list] == [
        "at_battle_1_wild",
        "at_battle_2_trainer",
    ]
    state_capture.reset()


def test_battle_start_hook_reaches_the_capture(monkeypatch):
    """The hook once sat between ``@debug.track`` and ``handle_battle``, so the decorator wrapped it and it never ran in a real run."""

    import inspect
    from unittest.mock import MagicMock

    from modules import battle_handler, state_capture

    calls = []
    monkeypatch.setattr(state_capture, "capture_battle_state", lambda kind: calls.append(kind))
    monkeypatch.setattr(battle_handler, "get_battle_state", lambda: MagicMock(is_trainer_battle=True))
    battle_handler._capture_battle_start_state()
    assert calls == ["trainer"]
    assert not inspect.isgeneratorfunction(battle_handler._capture_battle_start_state)
    assert inspect.getsourcefile(battle_handler._capture_battle_start_state).endswith("battle_handler.py")
    assert inspect.getsourcefile(battle_handler.handle_battle.__wrapped__).endswith("battle_handler.py")


def test_a_captured_stall_reports_which_code_pressed_a_recently():
    emulator = MagicMock()
    emulator.recent_a_presses = [(100, "press_button_fresh", "execute:2028 <- _step:5230")]
    with patch("modules.context.context", SimpleNamespace(emulator=emulator, frame=105)), patch(
        "modules.console.print_always"
    ) as printed:
        assert state_capture.capture_stall_state("manual_mode") is True
    lines = [call.args[0]() for call in printed.call_args_list]
    assert any("RECENT_A_PRESS: frame=100" in line and "execute:2028 <- _step:5230" in line for line in lines)


def test_a_boss_plan_state_is_saved_once_per_distinct_plan_and_capped(monkeypatch):
    from types import SimpleNamespace

    from modules import state_capture
    from modules.context import context

    saved = []
    monkeypatch.setattr(
        type(context),
        "emulator",
        property(lambda self: SimpleNamespace(create_save_state=lambda suffix="": saved.append(suffix))),
        raising=False,
    )
    state_capture.reset()
    assert state_capture.capture_boss_plan_state("defeat_brock", "plan A") is True
    assert state_capture.capture_boss_plan_state("defeat_brock", "plan A") is False  # the same plan again saves nothing
    assert state_capture.capture_boss_plan_state("defeat_brock", "plan B") is True
    assert saved == ["at_boss_plan_defeat_brock_1", "at_boss_plan_defeat_brock_2"]
    for index in range(10):
        state_capture.capture_boss_plan_state("defeat_brock", f"more {index}")
    assert len(saved) == 6  # capped per process
    state_capture.reset()


def test_boss_plan_capture_can_be_turned_off(monkeypatch):
    from modules import state_capture

    state_capture.reset()
    monkeypatch.setenv(state_capture.BOSS_PLAN_ENVIRONMENT_VARIABLE, "0")
    assert state_capture.capture_boss_plan_state("defeat_brock", "plan A") is False
    state_capture.reset()


def test_a_requested_state_is_saved_as_a_diagnostic_and_the_run_keeps_going(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from modules import state_capture
    from modules.context import context

    saved = []
    emulator = SimpleNamespace(create_save_state=lambda suffix="", diagnostic=False: saved.append((suffix, diagnostic)))
    monkeypatch.setattr(type(context), "emulator", property(lambda self: emulator), raising=False)
    monkeypatch.setattr(context, "profile", SimpleNamespace(path=tmp_path), raising=False)
    state_capture.reset()
    assert state_capture.poll_capture_request() is False  # nothing asked
    state_capture.request_capture()  # what the SIGUSR1 handler does
    assert state_capture.poll_capture_request() is True
    assert saved == [("requested", True)]  # diagnostic: current_state.ss1 and the Nuzlocke events are left alone
    assert state_capture.poll_capture_request() is False  # one request, one state


def test_a_request_file_in_the_profile_is_polled_taken_and_deleted(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from modules import state_capture
    from modules.context import context

    saved = []
    emulator = SimpleNamespace(create_save_state=lambda suffix="", diagnostic=False: saved.append(suffix))
    monkeypatch.setattr(type(context), "emulator", property(lambda self: emulator), raising=False)
    monkeypatch.setattr(context, "profile", SimpleNamespace(path=tmp_path), raising=False)
    state_capture.reset()
    flag = tmp_path / state_capture.REQUEST_FILE_NAME
    flag.write_text("")
    results = [state_capture.poll_capture_request() for _ in range(state_capture._REQUEST_POLL_FRAMES)]
    assert results.count(True) == 1 and saved == ["requested"] and not flag.exists()


def test_requests_can_be_turned_off(monkeypatch, tmp_path):
    from modules import state_capture

    state_capture.reset()
    monkeypatch.setenv(state_capture.REQUEST_ENVIRONMENT_VARIABLE, "0")
    state_capture.request_capture()
    assert state_capture.poll_capture_request() is False and state_capture.install_request_handler() is False
    state_capture.reset()


def test_sigusr1_asks_for_a_state_when_the_handler_is_installed(monkeypatch):
    import os
    import signal

    from modules import state_capture

    if not hasattr(signal, "SIGUSR1"):
        return
    state_capture.reset()
    monkeypatch.setattr(state_capture, "_handler_installed", False)
    previous = signal.getsignal(signal.SIGUSR1)
    try:
        assert state_capture.install_request_handler() is True
        os.kill(os.getpid(), signal.SIGUSR1)
        assert state_capture._requested is True
    finally:
        signal.signal(signal.SIGUSR1, previous)
        state_capture.reset()


def test_guard_captures_do_not_use_up_the_budget_of_a_real_stall():
    """Run 000912: two objective_oscillation captures were on disk when the controller stalled for good, and the stall itself saved nothing."""

    emulator = MagicMock()
    with patch("modules.context.context", SimpleNamespace(emulator=emulator, frame=9)), patch(
        "modules.console.print_always"
    ):
        assert state_capture.capture_stall_state("objective_oscillation") is True
        assert state_capture.capture_stall_state("objective_oscillation") is True
        assert state_capture.capture_stall_state("objective_oscillation") is False
        assert state_capture.capture_stall_state("controller_stalled") is True
        assert state_capture.capture_stall_state("soft_reset_no_progress") is True
        assert state_capture.capture_stall_state("controller_stalled") is False
