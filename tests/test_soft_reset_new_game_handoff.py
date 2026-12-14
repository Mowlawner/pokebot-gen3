"""A reset with no save reaches the new-game introduction; the soft reset must hand over there, not wait for an overworld."""

import importlib
import unittest
from types import SimpleNamespace
from unittest import mock

from modules.memory import GameState

soft_reset_module = importlib.import_module("modules.modes.util.soft_reset")
scene_module = importlib.import_module("modules.new_game_scene")  # the one definition of "the new game has begun"


class _Emulator:
    def __init__(self):
        self.presses = []
        self.resets = 0

    def reset(self):
        self.resets += 1

    def press_button(self, button):
        self.presses.append(button)


def _run(states, tasks, **kwargs):
    emulator = _Emulator()
    # The handoff check and the main match each read the state once per frame.
    sequence = iter([state for state in states for _ in range(2 if kwargs.get("release_on_new_game") else 1)])
    last = {"state": states[-1]}

    def next_state():
        last["state"] = next(sequence, states[-1])
        return last["state"]

    with (
        mock.patch.object(
            soft_reset_module, "context", SimpleNamespace(emulator=emulator, rom=SimpleNamespace(is_frlg=False))
        ),
        mock.patch.object(soft_reset_module, "get_game_state", side_effect=next_state),
        mock.patch.object(soft_reset_module, "get_tasks", side_effect=lambda: tasks(last["state"])),
        mock.patch.object(
            scene_module, "context", SimpleNamespace(emulator=emulator, rom=SimpleNamespace(is_frlg=False))
        ),
        mock.patch.object(scene_module, "get_game_state", side_effect=next_state),
        mock.patch.object(scene_module, "get_tasks", side_effect=lambda: tasks(last["state"])),
    ):
        generator = soft_reset_module.soft_reset(mash_random_keys=False, **kwargs)
        frames = 0
        try:
            while frames < 60:
                next(generator)
                frames += 1
        except StopIteration:
            return True, frames, emulator
    return False, frames, emulator


class SoftResetNewGameHandoffTests(unittest.TestCase):
    def test_returns_when_the_new_game_speech_starts(self):
        states = [GameState.TITLE_SCREEN, GameState.MAIN_MENU, GameState.OVERWORLD]
        returned, _frames, emulator = _run(
            states,
            lambda state: {"Task_NewGameBirchSpeech_MainSpeech": object()} if state is GameState.OVERWORLD else {},
            release_on_new_game=True,
        )
        self.assertTrue(returned)
        self.assertIn("A", emulator.presses)

    def test_returns_on_the_naming_screen(self):
        returned, _frames, _emulator = _run(
            [GameState.TITLE_SCREEN, GameState.MAIN_MENU, GameState.NAMING_SCREEN],
            lambda state: {},
            release_on_new_game=True,
        )
        self.assertTrue(returned)

    def test_without_the_option_it_still_waits_on_the_naming_screen(self):
        returned, _frames, _emulator = _run(
            [GameState.TITLE_SCREEN, GameState.MAIN_MENU, GameState.NAMING_SCREEN], lambda state: {}
        )
        self.assertFalse(returned)


if __name__ == "__main__":
    unittest.main()
