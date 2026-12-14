"""The PC box screens on Ruby/Sapphire: what supervised run 121421 hit when it tried to record a dead Pokémon (the PC was left open and the campaign idled behind it)."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

import modules.modes.util.pc_interaction as pc
from modules.modes import BotModeError


def drain(generator, limit=500):
    steps = 0
    try:
        while steps < limit:
            next(generator)
            steps += 1
    except StopIteration:
        return steps
    raise AssertionError("the generator did not finish")


def ruby_context():
    return SimpleNamespace(rom=SimpleNamespace(is_rs=True, is_frlg=False, is_emerald=False), emulator=MagicMock())


def test_the_ruby_storage_state_reads_the_box_the_chooser_highlights():
    context = ruby_context()
    memory = {0x02000000 + 4: bytes([1]), 0x02000000 + 0x25AC: bytes([13])}
    context.emulator.read_bytes = lambda address, length=1: memory[address]
    symbols = {
        "gPokemonStorageSystemPtr": (0x02000000).to_bytes(4, "little"),
        "gPokemonStorage": bytes([0]),
        "sBoxCursorArea": bytes([1]),
        "sBoxCursorPosition": bytes([4]),
    }
    with patch.object(pc, "context", context), patch.object(
        pc, "read_symbol", lambda name, offset=0, size=0: symbols[name]
    ):
        state = pc._get_storage_state()
    assert (state.state, state.selected_target_box, state.cursor_area, state.cursor_position) == (1, 13, 1, 4)


def test_ready_waits_for_the_cursor_animation_to_finish():
    """State 1 means 'cursor still moving' and also 'slot menu open'; pressing A on the first reading skipped the press (the menu was empty)."""

    states = iter([1, 1, 1, 0])
    with patch.object(pc, "_get_storage_state", lambda: SimpleNamespace(state=next(states))):
        assert drain(pc._wait_for_storage_ready()) == 3


def test_ready_gives_up_when_the_screen_never_settles():
    with patch.object(pc, "_get_storage_state", lambda: SimpleNamespace(state=1)), patch.object(
        pc, "_POKEMON_STORAGE_TRANSITION_TIMEOUT", 5
    ):
        with pytest.raises(BotModeError, match="did not become ready"):
            drain(pc._wait_for_storage_ready())


def _frames(count):
    def wait(number_of_frames):
        for _ in range(count):
            yield

    return wait


def test_the_deposit_option_is_confirmed_until_the_chooser_opens():
    """The first A, a frame or two after the slot menu opened, did nothing on Ruby; the chooser byte (34 when closed) says whether it landed."""

    context = ruby_context()
    readings = iter([34, 34, 0])
    with (
        patch.object(pc, "context", context),
        patch.object(pc, "wait_for_n_frames", _frames(1)),
        patch.object(pc, "_get_storage_state", lambda: SimpleNamespace(selected_target_box=next(readings))),
    ):
        drain(pc._confirm_deposit_option_rs())
    assert [call.args[0] for call in context.emulator.press_button.call_args_list] == ["A", "A", "A"]


def test_a_chooser_that_never_opens_is_an_error_not_a_loop():
    context = ruby_context()
    with (
        patch.object(pc, "context", context),
        patch.object(pc, "wait_for_n_frames", _frames(1)),
        patch.object(pc, "_get_storage_state", lambda: SimpleNamespace(selected_target_box=34)),
    ):
        with pytest.raises(BotModeError, match="box chooser did not open"):
            drain(pc._confirm_deposit_option_rs())


def _interaction_patches(context, controllable, opened):
    return (
        patch.object(pc, "context", context),
        patch.object(
            pc, "get_player_avatar", lambda: SimpleNamespace(map_location_in_front=SimpleNamespace(tile_type="PC"))
        ),
        patch.object(pc, "player_avatar_is_controllable", controllable),
        patch.object(pc, "get_global_script_context", lambda: SimpleNamespace(is_active=False)),
        patch.object(pc, "_open_pc_menu", opened),
    )


def test_a_failed_pc_action_closes_the_screens_and_still_raises():
    context = ruby_context()
    readings = iter([True, False, False, True])  # the precondition, then two B presses until the avatar can walk again

    def opened():
        yield
        raise BotModeError("Option `STORE` is not available in this menu.")

    patches = _interaction_patches(context, lambda: next(readings), opened)
    with patches[0], patches[1], patches[2], patches[3], patches[4]:
        with pytest.raises(BotModeError, match="STORE"):
            drain(pc.interact_with_pc([pc.PCAction.deposit_pokemon_to_box(SimpleNamespace(), target_box=13)]))
    assert [call.args[0] for call in context.emulator.press_button.call_args_list] == ["B", "B"]


def test_a_precondition_failure_presses_nothing():
    context = ruby_context()

    def never_opened():
        raise AssertionError("the PC must not be opened")
        yield

    patches = _interaction_patches(context, lambda: False, never_opened)
    with patches[0], patches[1], patches[2], patches[3], patches[4]:
        with pytest.raises(BotModeError, match="not controllable"):
            drain(pc.interact_with_pc([]))
    context.emulator.press_button.assert_not_called()
