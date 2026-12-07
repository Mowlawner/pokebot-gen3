"""The party/Start menu exit pulses B instead of holding it (a held B is one edge, so a menu that ignored it never sees another)."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

from modules import menuing
from modules.memory import GameState


def _run_exit(frames):
    emulator = Mock()
    fake_context = SimpleNamespace(emulator=emulator, set_manual_mode=Mock(), message="")
    with (
        patch.object(menuing, "context", fake_context),
        patch.object(menuing, "get_game_state", lambda: GameState.PARTY_MENU),
        patch.object(menuing, "parse_start_menu", lambda: {"open": False}),
        patch.object(menuing, "get_tasks", lambda: ()),
    ):
        navigator = menuing.PartyMenuExit().exit_menu()
        for _ in range(frames):
            try:
                next(navigator)
            except StopIteration:
                break
    return emulator, fake_context


def test_a_menu_that_ignores_b_is_pulsed_with_neutral_frames_between_presses_never_held():
    emulator, _ = _run_exit(60)

    assert emulator.press_button.call_count == 0
    assert emulator.press_button_fresh.call_count == 10  # one fresh B every 6 frames
    assert all(call.args == ("B",) for call in emulator.press_button_fresh.call_args_list)


def test_a_menu_that_never_closes_ends_in_manual_mode_after_the_bounded_wait():
    emulator, fake_context = _run_exit(200)

    fake_context.set_manual_mode.assert_called_once()
    assert "Error closing menu" in fake_context.message
    assert emulator.press_button_fresh.call_count == 20  # 120 frames / 6
