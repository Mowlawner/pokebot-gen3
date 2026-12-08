"""``spin`` (turn in place while training) must not keep turning into an open field message (run 38: a forest sign nobody closed hung training for 180 s)."""

from types import SimpleNamespace
from unittest.mock import patch

from modules.memory import GameState
from modules.modes.util import higher_level_actions as actions


class Emulator:
    def __init__(self):
        self.pressed = []

    def press_button(self, button):
        self.pressed.append(button)


def run_spin(script_active_frames, frames):
    emulator = Emulator()
    state = {"frame": 0}

    class Script:
        is_active = property(lambda self: state["frame"] < script_active_frames)

    script = Script()
    avatar = SimpleNamespace(
        tile_transition_state=actions.TileTransitionState.NOT_MOVING, running_state=actions.RunningState.NOT_MOVING, facing_direction="Up"
    )
    with (
        patch.object(actions, "context", SimpleNamespace(emulator=emulator)),
        patch.object(actions, "get_game_state", return_value=GameState.OVERWORLD),
        patch.object(actions, "get_player_avatar", return_value=avatar),
        patch("modules.tasks.get_global_script_context", return_value=script),
    ):
        generator = actions.spin(stop_condition=lambda: True)
        for frame in range(frames):
            state["frame"] = frame
            try:
                next(generator)
            except StopIteration:
                return emulator.pressed, frame
    return emulator.pressed, None


def test_an_open_script_gets_B_presses_and_no_turning():
    pressed, returned_at = run_spin(script_active_frames=100, frames=30)
    assert returned_at is None and pressed and set(pressed) == {"B"}


def test_once_the_script_ends_spin_resumes_and_honours_its_stop_condition():
    pressed, returned_at = run_spin(script_active_frames=10, frames=30)
    assert returned_at is not None and returned_at >= 10 and "B" in pressed
