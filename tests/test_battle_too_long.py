"""A battle that never ends must stop the bot instead of lasting the rest of the run."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules import battle_handler
from modules.modes._interface import BotModeError


def _emulator(frame):
    return SimpleNamespace(get_frame_count=lambda: frame[0])


def test_a_battle_within_the_limit_is_left_alone():
    frame = [1000]
    with patch.object(battle_handler.context, "emulator", _emulator(frame), create=True), patch("modules.state_capture.capture_stall_state") as capture:
        frame[0] = 1000 + battle_handler._BATTLE_MAXIMUM_FRAMES - 1
        battle_handler._stop_if_battle_never_ends(1000)
    assert not capture.called


def test_a_battle_past_the_limit_captures_the_state_and_raises():
    frame = [1000]
    with (
        patch.object(battle_handler.context, "emulator", _emulator(frame), create=True),
        patch("modules.state_capture.capture_stall_state") as capture,
        patch.object(battle_handler, "get_main_battle_callback", return_value="sub_8012324"),
        patch.object(battle_handler, "get_current_battle_script_instruction", return_value="BattleScript_MoveEnd"),
        patch.object(battle_handler, "get_battle_controller_callback", return_value="sub_802C098"),
        patch.object(battle_handler, "get_game_state", return_value="BATTLE"),
    ):
        frame[0] = 1000 + battle_handler._BATTLE_MAXIMUM_FRAMES
        with pytest.raises(BotModeError, match="single battle"):
            battle_handler._stop_if_battle_never_ends(1000)
    capture.assert_called_once_with("battle_too_long")
