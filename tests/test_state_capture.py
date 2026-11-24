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
    with patch("modules.context.context", SimpleNamespace(emulator=emulator, frame=5)), patch("modules.console.print_always") as printed:
        assert state_capture.capture_state_for("defeat_roxanne") is True
        assert state_capture.capture_state_for("defeat_roxanne") is False  # once per objective
        assert state_capture.capture_state_for("other") is True
        assert state_capture.capture_state_for(None) is False
    assert [call.kwargs["suffix"] for call in emulator.create_save_state.call_args_list] == ["at_defeat_roxanne", "at_other"]
    assert printed.call_count == 2


def test_a_failing_save_is_reported_never_raised_and_not_retried_every_step(monkeypatch):
    monkeypatch.setenv(state_capture.ENVIRONMENT_VARIABLE, "defeat_roxanne")
    emulator = MagicMock()
    emulator.create_save_state.side_effect = OSError("disk full")
    with patch("modules.context.context", SimpleNamespace(emulator=emulator, frame=5)), patch("modules.console.print_always") as printed:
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
    assert [p.name for p in supervised_run.captured_states("copy", root=tmp_path)] == ["2026-11-24_10-00-00_at_defeat_roxanne.ss1"]
