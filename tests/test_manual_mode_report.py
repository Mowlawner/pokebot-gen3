"""Entering Manual mode says why (live run 41: ``new_move: stop`` stopped a campaign run inside an evolution scene and nothing was logged)."""

from unittest.mock import Mock

from modules.context import context


def test_manual_mode_is_reported_with_its_message_and_callers(monkeypatch):
    lines = []
    monkeypatch.setattr(
        "modules.console.print_always", lambda message: lines.append(message() if callable(message) else message)
    )
    monkeypatch.setattr(context, "_current_bot_mode", "Campaign Progression")
    monkeypatch.setattr(context, "_current_message", "Dustox is attempting to learn Gust. Switching to manual mode.")
    monkeypatch.setattr(context, "emulator", Mock(), raising=False)
    monkeypatch.setattr(context, "_update_gui", lambda: None)

    context.set_manual_mode(enable_video_and_slow_down=False)

    assert context.bot_mode == "Manual"
    assert len(lines) == 1
    assert "MANUAL_MODE_ENTERED" in lines[0]
    assert "previous_mode='Campaign Progression'" in lines[0]
    assert "Dustox is attempting to learn Gust" in lines[0]
    assert "test_manual_mode_is_reported_with_its_message_and_callers" in lines[0]


def test_an_already_manual_bot_reports_nothing(monkeypatch):
    lines = []
    monkeypatch.setattr("modules.console.print_always", lambda message: lines.append(message))
    monkeypatch.setattr(context, "_current_bot_mode", "Manual")
    context.set_manual_mode(enable_video_and_slow_down=False)
    assert lines == []
