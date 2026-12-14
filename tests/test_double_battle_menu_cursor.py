"""The right-side Pokémon's action menu cursor is the THIRD byte of gActionSelectionCursor (live run 19)."""

from unittest.mock import patch

import pytest

from modules import battle_menuing


class _Emulator:
    def __init__(self):
        self.pressed = []

    def press_button(self, button):
        self.pressed.append(button)

    def get_frame_count(self):
        return 0


def _run(cursor_bytes, target, right_side):
    emulator = _Emulator()
    generator = (
        battle_menuing.scroll_to_battle_action.__wrapped__(target, right_side)
        if hasattr(battle_menuing.scroll_to_battle_action, "__wrapped__")
        else battle_menuing.scroll_to_battle_action(target, right_side)
    )
    with (
        patch.object(battle_menuing, "read_symbol", lambda *_a, **_k: bytes(cursor_bytes)),
        patch.object(battle_menuing.context, "emulator", emulator, create=True),
    ):
        for _ in range(400):
            try:
                next(generator)
            except StopIteration:
                return emulator.pressed, True
            except RuntimeError:
                return emulator.pressed, False
    return emulator.pressed, False


def test_the_right_side_pokemon_reads_its_own_cursor_byte():
    # The left slot left its cursor on "Pokémon" (2); the right slot's own cursor is already on "Fight" (0).
    pressed, done = _run([2, 0, 0, 0], target=0, right_side=True)
    assert done and pressed == []


def test_the_left_pokemon_still_reads_the_first_byte():
    pressed, done = _run([2, 0, 0, 0], target=0, right_side=False)
    assert pressed and pressed[0] in ("Up", "Left")  # it has to move its own cursor from "Pokémon" to "Fight"


@pytest.mark.parametrize("battler_index, expected", [(0, False), (2, True)])
def test_the_move_executor_selects_fight_with_the_right_cursor_byte(battler_index, expected):
    from types import SimpleNamespace

    from modules import battle_action_selection as selection

    calls = []

    def fake_scroll(action_index, is_right_side_pokemon=False):
        calls.append((action_index, is_right_side_pokemon))
        raise StopIteration  # the executor only needs to reach this call

    generator = selection.battle_action_use_move(selection.TurnAction.UseMove, battler_index, 0, SimpleNamespace())
    with (
        patch.object(selection, "scroll_to_battle_action", fake_scroll),
        patch.object(selection, "get_battle_controller_callback", lambda _index: "HandleInputChooseAction"),
        patch.object(
            selection,
            "context",
            SimpleNamespace(rom=SimpleNamespace(is_rs=False, is_rse=True), battle_decision_source=None, debug=False),
        ),
    ):
        with pytest.raises((StopIteration, RuntimeError)):
            next(generator)
    assert calls == [(0, expected)]
