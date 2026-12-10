import random
from typing import Generator

from modules.context import context
from modules.debug import debug
from modules.files import get_rng_state_history, save_rng_state_history
from modules.memory import (
    GameState,
    get_game_state,
    pack_uint32,
    read_symbol,
    unpack_uint32,
    write_symbol,
)
from modules.tasks import get_tasks
from .tasks_scripts import wait_for_task_to_start_and_finish
from .walking import wait_for_player_avatar_to_be_controllable

_FRLG_NEW_GAME_TASK_PREFIXES = ("Task_ControlsGuide", "Task_PikachuIntro", "Task_OakSpeech")


def _new_game_has_begun() -> bool:
    """Whether the game is in its new-game introduction (Birch's or Oak's speech, then the player-name screen)."""

    if get_game_state() is GameState.NAMING_SCREEN:
        return True
    try:
        if getattr(getattr(context, "rom", None), "is_frlg", False):
            # FireRed and LeafGreen open with Oak's speech (``Task_OakSpeech_*``), not Birch's: the Hoenn names never matched, so a failed run's reset never released the
            # controller and the bot stood on the new game for good (live FireRed run 26, after the lab rival was lost).
            # A fresh new game starts with the controls guide, then Oak's introduction (Pikachu intro, then the speech whose tasks the opening observer knows).
            from modules.nuzlocke.frlg_opening_observation import observe_frlg_opening

            return observe_frlg_opening() is not None or any(
                str(name).startswith(_FRLG_NEW_GAME_TASK_PREFIXES)
                for name in (task.symbol for task in get_tasks() or ())
            )
        return any(str(name).startswith("Task_NewGameBirchSpeech") for name in get_tasks())
    except (KeyError, RuntimeError, TypeError, ValueError):
        return False


@debug.track
def soft_reset(mash_random_keys: bool = True, release_on_new_game: bool = False) -> Generator:
    """
    Soft-resets the emulation. This only works if there is a save game, otherwise it will
    get stuck in the main menu.
    :param mash_random_keys: Whether to press random keys while on the title screen, which
                             will advance the RNG value and so result in unique RNG values
                             faster (on FRLG.)
    :param release_on_new_game: Return as soon as the new-game introduction starts, which is what a reset
                             with no save reaches (pressing A on the main menu starts a new game). A failed Nuzlocke run
                             resets into that, and the campaign's own opening capability owns the speech, the player name and
                             the rest; waiting here for an overworld that never comes held the controller on the naming
                             screen for good (live runs 64-65).
    """
    context.emulator.reset()
    yield

    was_in_title_screen = False
    while True:
        if release_on_new_game and _new_game_has_begun():
            return
        match get_game_state():
            case GameState.TITLE_SCREEN:
                was_in_title_screen = True
                if mash_random_keys:
                    context.emulator.press_button(random.choice(["A", "Start", "Left", "Right", "Up"]))
            case GameState.MAIN_MENU:
                context.emulator.press_button("A")
            case GameState.QUEST_LOG:
                context.emulator.press_button("B")
            case GameState.OVERWORLD:
                if was_in_title_screen:
                    if context.rom.is_frlg:
                        while read_symbol("gQuestLogState") != b"\x00":
                            context.emulator.press_button("B")
                            yield
                        yield from wait_for_task_to_start_and_finish("Task_EndQuestLog", "B")
                    yield from wait_for_player_avatar_to_be_controllable()
                    return

        yield


@debug.track
def wait_for_unique_rng_value() -> Generator:
    """
    Wait until the RNG value is unique. This is faster if the `random_soft_reset_rng`
    is enabled.
    """
    rng_history = get_rng_state_history()
    rng_value = unpack_uint32(read_symbol("gRngValue"))

    context.message = "Waiting for a unique frame before continuing..."
    while rng_value in rng_history:
        if context.config.cheats.random_soft_reset_rng:
            rng_value = (1103515245 * rng_value + 24691) & 0xFFFF_FFFF
            write_symbol("gRngValue", pack_uint32(rng_value))
        else:
            rng_value = unpack_uint32(read_symbol("gRngValue"))
            yield
    context.message = ""

    rng_history.add(rng_value)
    save_rng_state_history(rng_history)
