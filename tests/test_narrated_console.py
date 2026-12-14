"""The default console is narrated: diagnostic panels and KIND: lines go to the event log only, failures stay visible, --verbose-console restores everything."""

import io
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from rich.panel import Panel
from rich.table import Table

import modules.console as mc
from modules import event_log
from modules.narrator import game_map_label


@pytest.fixture()
def captured():
    stream = io.StringIO()
    console = mc.NarratedConsole(file=stream, width=100, force_terminal=False)
    with patch.object(mc, "console", console):
        yield stream


def set_verbose(value):
    return patch("modules.context.context", SimpleNamespace(verbose_console=value))


def test_a_diagnostic_panel_is_dropped_by_default_and_printed_when_verbose(captured):
    with patch.object(mc, "_console_is_verbose", return_value=False):
        mc.console.print(Panel("details", title="Navigation Pathfinding"))
        mc.console.print(Table.grid())
    assert captured.getvalue() == ""
    with patch.object(mc, "_console_is_verbose", return_value=True):
        mc.console.print(Panel("details", title="Navigation Pathfinding"))
    assert "details" in captured.getvalue()


def test_failure_panels_and_the_encounter_announcement_stay_visible(captured):
    with patch.object(mc, "_console_is_verbose", return_value=False):
        mc.console.print(Panel("boom", title="[bold red]Battle Safety Stop[/]"))
        mc.console.print(Panel("x", title="Rattata encountered at Route 1"))
        mc.console.print("a plain string line")
    out = captured.getvalue()
    assert "boom" in out and "Rattata" in out and "plain string line" in out


def test_print_always_goes_to_the_event_log_only_unless_it_is_a_failure(captured):
    seen = []
    event_log.add_listener(lambda kind, fields, text: seen.append(kind))
    try:
        with patch.object(mc, "_console_is_verbose", return_value=False):
            mc.print_always("CAMPAIGN_HANDOFF: frame=1 objective='x'")
            mc.print_always("CAMPAIGN_PICKUPS_FAILED: KeyError: boom")
    finally:
        event_log._listeners.clear()
    out = captured.getvalue()
    assert "CAMPAIGN_HANDOFF" not in out and "CAMPAIGN_PICKUPS_FAILED" in out
    assert seen == ["CAMPAIGN_HANDOFF", "CAMPAIGN_PICKUPS_FAILED"]  # the narrator still hears both


def test_verbose_prints_every_diagnostic_line(captured):
    with patch.object(mc, "_console_is_verbose", return_value=True):
        mc.print_always("CAMPAIGN_HANDOFF: frame=1 objective='x'")
    assert "CAMPAIGN_HANDOFF" in captured.getvalue()


def test_listeners_hear_records_even_with_no_event_log_file_and_errors_are_swallowed():
    heard = []

    def bad(kind, fields, text):
        raise RuntimeError("listener bug")

    event_log.add_listener(bad)
    event_log.add_listener(lambda kind, fields, text: heard.append((kind, fields.get("objective"))))
    try:
        with patch.object(event_log, "_handle", None):
            assert event_log.record_text("CAMPAIGN_OBJECTIVE_COMPLETED: objective='defeat_brock'") is False
            event_log.record_text("not an event line")
    finally:
        event_log._listeners.clear()
    assert heard == [("CAMPAIGN_OBJECTIVE_COMPLETED", "defeat_brock")]


def test_the_map_label_follows_the_active_game():
    with patch("modules.context.context", SimpleNamespace(rom=SimpleNamespace(is_frlg=True))):
        assert game_map_label((3, 19)) == "Route 1"
    with patch("modules.context.context", SimpleNamespace(rom=SimpleNamespace(is_frlg=False))):
        assert game_map_label((0, 16)) == "Route 101"
    with patch("modules.context.context", SimpleNamespace(rom=None)):
        assert game_map_label((3, 19)) == "map (3, 19)"
