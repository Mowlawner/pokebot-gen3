"""FireRed and LeafGreen scene executors (the counterpart of ``emerald_capabilities``' ``observation_driven_emerald_campaign``, written per scene instead of as one loop).

Each executor is a generator that re-observes every frame, presses at most one button, and yields; it can be mounted at any point of its scene and ends when the game's own
state says the scene is over. They use the readers of ``frlg_opening_observation`` and return no hidden state.

Written so far: the new-game opening (``execute_new_game_setup``) and the starter (``execute_obtain_starter``). Every other objective of the slice raises ``UnsupportedGameError``
from ``frlg_campaign_capability``, so the campaign stops at the first executor that does not exist instead of running another game's. The slice's remaining scenes, in the order the
game plays them: the lab rival battle, Oak's Parcel at the Viridian Mart, the Pokédex scene, the old man's catching tutorial, then restocking, preparation and Brock.

How a scripted scene is driven (all measured on the ROMs): while ``get_global_script_context().is_active`` the game owns the player, and A advances every text box and answers
the default (YES) of a yes/no; the script stack names exactly which script is running (``PalletTown_ProfessorOaksLab_EventScript_ConfirmBulbasaur``), so a scene can be told apart
from another by name. When no script is active for a few frames the player is free and the executor navigates. Warps: a stair warp is taken by walking in its direction while standing on
it, an arrow warp by holding its direction; ``navigate_to`` stops on the warp tile and the executor adds that last step.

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


KANTO_STARTERS = ("Bulbasaur", "Charmander", "Squirtle")
QUIET_FRAMES_BEFORE_ACTING = 40  # a script's gaps (a movement ending, a flag set) are not freedom: wait this long with no script before navigating
POKEMON_NICKNAME_MAX_LENGTH = 10


def configured_kanto_starter(rng: random.Random | None = None) -> str:
    """The starter ``start_game.starter`` names for a Kanto game; ``Random`` is one draw among the three, stable for the session. Refuses another region's name."""

    configured = getattr(getattr(context.config, "start_game", None), "starter", None)
    if configured not in (*KANTO_STARTERS, "Random"):
        raise ValueError(f"start_game.starter must be Bulbasaur, Charmander, Squirtle or Random for FireRed/LeafGreen campaign progression; got {configured!r}")
    if configured != "Random":
        return configured
    if rng is None:
        rng = random.Random(getattr(getattr(context, "nuzlocke_runtime", None), "session_id", None))
    return rng.choice(KANTO_STARTERS)


def _hold(button: str, frames: int = 24) -> Iterator[object]:
    context.emulator.hold_button(button)
    try:
        for _ in range(frames):
            yield
    finally:
        context.emulator.release_button(button)


def _current_map() -> tuple[int, int] | None:
    from modules.player import get_player_avatar

    avatar = get_player_avatar()
    return avatar.map_group_and_number if avatar is not None else None


def _warp_directions(map_id, coordinates) -> tuple[str, ...]:
    """The directions to try on a warp tile, from its kind: a stair warp is taken in the directions its type names, an arrow warp in its own, a plain one by stepping on it."""

    from modules.map_path import _get_map_metadata

    try:
        tile_type = _get_map_metadata(map_id).get_tile(coordinates).tile_type
    except Exception:
        return ("Down", "Left", "Right", "Up")
    if tile_type.startswith("Stair Warp"):
        return tuple(tile_type.split(" ", 2)[2].replace(" and ", "/").split("/"))
    for direction in ("North", "South", "East", "West"):
        if tile_type.startswith(direction):
            return ({"North": "Up", "South": "Down", "East": "Right", "West": "Left"}[direction],)
    return ("Down", "Left", "Right", "Up")


def take_warp(map_id, coordinates) -> Iterator[object]:
    """Walk onto the warp tile at ``coordinates`` and take it; ends when the map has changed (or after every direction was tried)."""

    from modules.modes.util.walking import navigate_to

    from modules.player import get_player_avatar

    origin = _current_map()
    yield from navigate_to(map_id, coordinates, expecting_script=True)
    for _ in range(30):
        if _current_map() != origin:
            return
        yield
    # Horizontal directions first: on FireRed's house stairs ("Stair Warp Down/Left") Left takes the stairs while Down just walks off the tile.
    for direction in sorted(_warp_directions(map_id, coordinates), key=lambda name: name not in ("Left", "Right")):
        if tuple(get_player_avatar().local_coordinates) != tuple(coordinates):
            yield from navigate_to(map_id, coordinates, expecting_script=True)  # the last try walked off the tile
        yield from _hold(direction)
        for _ in range(60):
            if _current_map() != origin:
                return
            yield


def _scene_frame(script_context, frame: int) -> None:
    """One frame of a scripted scene: A every few frames (advances text, answers a yes/no with its default YES)."""

    if frame % 8 == 0:
        _press("A")


def _lab_state() -> int:
    from modules.memory import get_event_var

    return get_event_var("MAP_SCENE_PALLET_TOWN_PROFESSOR_OAKS_LAB")


def _starter_obtained() -> bool:
    from modules.memory import get_event_flag

    return _lab_state() >= 3 and get_event_flag("SYS_POKEMON_GET")


def _ball_location(species: str) -> tuple[int, int]:
    """Where the lab's ball for ``species`` is, from the map's own object templates (``..._EventScript_<Species>Ball``)."""

    from modules.map import get_map_metadata
    from modules.map_data import MapFRLG

    wanted = f"PalletTown_ProfessorOaksLab_EventScript_{species}Ball"
    for template in get_map_metadata(MapFRLG.PALLET_TOWN_PROFESSOR_OAKS_LAB.value).objects:
        if template.script_symbol == wanted:
            return tuple(template.local_coordinates)
    raise UnsupportedGameError(f"no {wanted} object on the Oak's lab map")


def execute_obtain_starter(species: str | None = None) -> Iterator[object]:
    """From anywhere before the starter: out of the house, Oak's trigger, the lab, the ball, the confirmation and the nickname; ends when the rival has taken his.

    The nickname prompt is answered YES and the nickname typed (a generated human name, as the Hoenn campaign does), because the campaign names every Pokémon.
    """

    from modules.keyboard import type_in_naming_screen
    from modules.map_data import MapFRLG
    from modules.modes.util.walking import ensure_facing_direction, navigate_to
    from modules.nuzlocke.pokemon_naming import generate_pokemon_nickname
    from modules.player import player_avatar_is_controllable
    from modules.tasks import get_global_script_context

    species = species or configured_kanto_starter()
    if species not in KANTO_STARTERS:
        raise ValueError(f"{species!r} is not a Kanto starter")
    ball = _ball_location(species)
    nickname = None
    quiet = frame = 0
    while True:
        frame += 1
        naming = observe_frlg_naming()
        if naming is not None:
            quiet = 0
            if naming.keyboard_ready and naming.species_name is not None:
                nickname = nickname or generate_pokemon_nickname(naming.species_name, naming.pokemon_gender)
                yield from type_in_naming_screen(nickname, max_length=POKEMON_NICKNAME_MAX_LENGTH)
            yield
            continue
        script = get_global_script_context()
        if script.is_active or not player_avatar_is_controllable():
            quiet = 0
            _scene_frame(script, frame)
            yield
            continue
        quiet += 1
        if quiet < QUIET_FRAMES_BEFORE_ACTING:
            yield
            continue
        if _starter_obtained():
            return
        here = _current_map()
        if here == MapFRLG.PALLET_TOWN_PROFESSOR_OAKS_LAB.value:
            if _lab_state() >= 2:
                yield from navigate_to(MapFRLG.PALLET_TOWN_PROFESSOR_OAKS_LAB, (ball[0], ball[1] + 1), expecting_script=True)
                yield from ensure_facing_direction("Up")
                for _ in range(20):
                    yield
                _press("A")
            else:
                yield  # Oak has just led the player in: the lab's own scene starts on the next frames
        elif here == MapFRLG.PALLET_TOWN_PLAYERS_HOUSE_2F.value:
            yield from take_warp(MapFRLG.PALLET_TOWN_PLAYERS_HOUSE_2F, (10, 2))
        elif here == MapFRLG.PALLET_TOWN_PLAYERS_HOUSE_1F.value:
            yield from take_warp(MapFRLG.PALLET_TOWN_PLAYERS_HOUSE_1F, (4, 8))
        elif here == MapFRLG.PALLET_TOWN.value:
            yield from navigate_to(MapFRLG.PALLET_TOWN, (12, 1), expecting_script=True)  # Oak's trigger: he stops the player at the grass
        else:
            raise UnsupportedGameError(f"the starter executor was mounted on map {here}, which is not part of its scene")
        yield


def frlg_campaign_capability(objective_id: str) -> Iterator[object]:
    """Mount the executor of a FireRed/LeafGreen objective; one that has not been written raises ``UnsupportedGameError``."""

    if objective_id == "complete_new_game_setup":
        yield from execute_new_game_setup()
        return
    if objective_id == "obtain_starter":
        yield from execute_obtain_starter()
        return
    raise UnsupportedGameError(f"the FireRed/LeafGreen scene executor for {objective_id!r} is not written yet")
