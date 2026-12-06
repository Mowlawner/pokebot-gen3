"""FireRed and LeafGreen scene executors (the counterpart of ``emerald_capabilities``' ``observation_driven_emerald_campaign``, written per scene instead of as one loop).

Each executor is a generator that re-observes every frame, presses at most one button, and yields; it can be mounted at any point of its scene and ends when the game's own
state says the scene is over. They use the readers of ``frlg_opening_observation`` and return no hidden state.

Written so far: the new-game opening (``execute_new_game_setup``). Every other objective of the slice raises ``UnsupportedGameError`` from ``frlg_campaign_capability``, so
the campaign stops at the first executor that does not exist instead of running another game's. The slice's remaining scenes, in the order the game plays them: the starter table,
the lab rival battle, Oak's Parcel at the Viridian Mart, the Pokédex scene, the old man's catching tutorial, then restocking, preparation and Brock.

Text speed is not a scene: the campaign writes it to FAST from the overworld (``battle_scene_option.apply_text_speed_preference``).
"""

from __future__ import annotations

import random
from typing import Iterator

from modules.context import context
from modules.game_profile import UnsupportedGameError
from modules.start_game import PlayerGender, StartGameInitialization, resolve_start_game_initialization

from .frlg_opening_observation import (
    FrlgMainMenuItem,
    FrlgNamingTarget,
    FrlgOpeningStep,
    observe_frlg_main_menu,
    observe_frlg_naming,
    observe_frlg_opening,
)

# Text boxes advance on A; a press every few frames is fast enough and never skips a menu, because the menus are handled by their own branches below.
ADVANCE_EVERY_FRAMES = 6
# The rival's name menu is NEW NAME (0) then four presets: the first preset avoids typing a second name.
RIVAL_NAME_PRESET_CURSOR = 1


def configured_initialization(rng: random.Random | None = None) -> StartGameInitialization:
    """The player's gender and name from ``start_game.yml``, resolved once (random choices come from a session-stable generator)."""

    config = getattr(context.config, "start_game", None)
    name, gender = getattr(config, "player_name", "random"), getattr(config, "player_gender", "random")
    if rng is None:
        rng = random.Random(getattr(getattr(context, "nuzlocke_runtime", None), "session_id", None))
    return resolve_start_game_initialization(name, gender, rng)


def _press(button: str) -> None:
    context.emulator.press_button(button)


def _game_is_running() -> bool:
    from modules.memory import GameState, game_has_started, get_game_state

    return get_game_state() is GameState.OVERWORLD and game_has_started()


def execute_new_game_setup(initialization: StartGameInitialization | None = None) -> Iterator[object]:
    """Title screen, NEW GAME, Oak's speech, the gender, the player's name, the rival's name; ends once the game is running in the player's room.

    An existing save is never overwritten: if the main menu offers CONTINUE the executor continues it. The player's name is typed through the naming screen; the rival's is
    one of the four presets, because the preset menu is the only way to avoid a second keyboard. Gender: ``MALE`` is the boy row (cursor 0), ``FEMALE`` the girl row (1).
    """

    from modules.keyboard import type_in_naming_screen
    from modules.memory import GameState, get_game_state

    initialization = initialization or configured_initialization()
    gender_cursor = 0 if initialization.gender is PlayerGender.MALE else 1
    frame = 0
    while True:
        frame += 1
        if _game_is_running():
            return
        naming = observe_frlg_naming()
        opening = observe_frlg_opening()
        menu = observe_frlg_main_menu()
        if naming is not None:
            if naming.keyboard_ready:
                if naming.target is FrlgNamingTarget.PLAYER:
                    yield from type_in_naming_screen(initialization.name, max_length=7)
                elif frame % 8 == 0:
                    # Not expected (the rival's name is a preset), but a keyboard that is up must be left: Start moves to OK and A confirms an empty name, which
                    # the game replaces with its default.
                    _press("Start" if frame % 16 else "A")
        elif opening is not None:
            step = opening.step
            if step is FrlgOpeningStep.GENDER_MENU:
                if opening.cursor == gender_cursor:
                    _press("A")
                elif frame % 4 == 0:
                    _press("Down" if (opening.cursor or 0) < gender_cursor else "Up")
            elif step is FrlgOpeningStep.CONFIRM_NAME_MENU:
                if opening.cursor == 0:
                    _press("A")
                elif frame % 4 == 0:
                    _press("Up")
            elif step is FrlgOpeningStep.RIVAL_NAME_MENU:
                if opening.cursor == RIVAL_NAME_PRESET_CURSOR:
                    _press("A")
                elif frame % 4 == 0:
                    _press("Down" if (opening.cursor or 0) < RIVAL_NAME_PRESET_CURSOR else "Up")
            elif frame % ADVANCE_EVERY_FRAMES == 0:
                _press("A")
        elif menu is not None:
            if frame % 10 == 0:
                if menu.selected in (FrlgMainMenuItem.NEW_GAME, FrlgMainMenuItem.CONTINUE):
                    _press("A")
                else:
                    _press("Up")
        elif get_game_state() is GameState.TITLE_SCREEN:
            if frame % 20 == 0:
                _press("Start")
        elif frame % (2 * ADVANCE_EVERY_FRAMES) == 0:
            # Between screens (the fade after NEW GAME, the intro before Oak's first task exists) nothing is recognized; the game waits for A there, as it does in a text box.
            _press("A")
        yield


def frlg_campaign_capability(objective_id: str) -> Iterator[object]:
    """Mount the executor of a FireRed/LeafGreen objective; one that has not been written raises ``UnsupportedGameError``."""

    if objective_id == "complete_new_game_setup":
        yield from execute_new_game_setup()
        return
    raise UnsupportedGameError(f"the FireRed/LeafGreen scene executor for {objective_id!r} is not written yet")
