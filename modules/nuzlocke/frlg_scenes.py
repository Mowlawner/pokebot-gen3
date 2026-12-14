"""FireRed and LeafGreen scene executors (the counterpart of ``emerald_capabilities``' ``observation_driven_emerald_campaign``, written per scene instead of as one loop).

Each executor is a generator that re-observes every frame, presses at most one button, and yields; it can be mounted at any point of its scene and ends when the game's own
state says the scene is over. They use the readers of ``frlg_opening_observation`` and return no hidden state.

Written so far: the new-game opening (``execute_new_game_setup``), the starter (``execute_obtain_starter``) and the lab rival (``execute_complete_intro_rival``). Every other objective of the slice raises ``UnsupportedGameError``
from ``frlg_campaign_capability``, so the campaign stops at the first executor that does not exist instead of running another game's. The slice's remaining scenes, in the order the
game plays them: Oak's Parcel at the Viridian Mart, the Pokédex scene, the old man's catching tutorial, then restocking, preparation and Brock.

How a scripted scene is driven (all measured on the ROMs): while ``get_global_script_context().is_active`` the game owns the player, and A advances every text box and answers
the default (YES) of a yes/no; the script stack names exactly which script is running (``PalletTown_ProfessorOaksLab_EventScript_ConfirmBulbasaur``), so a scene can be told apart
from another by name. When no script is active for a few frames the player is free and the executor navigates. Warps: a stair warp is taken by walking in its direction while standing on
it, an arrow warp by holding its direction; the campaign's goal-aware navigator (``campaign_walk.walk_to_tile``) knows both and crosses maps on its own.

Text speed is not a scene: the campaign writes it to FAST from the overworld (``battle_scene_option.apply_text_speed_preference``).
"""

from __future__ import annotations

import random
from dataclasses import replace
from typing import Iterator

from modules.context import context
from modules.game_profile import UnsupportedGameError
from modules.start_game import (
    PlayerGender,
    StartGameInitialization,
    resolve_rival_name,
    resolve_start_game_initialization,
)

from .resource_runtime import (
    withdraw_bedroom_pc_medicine,
)  # noqa: F401  (the generic step; the FireRed/LeafGreen starter scene calls it)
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
RIVAL_NAME_MAX_LENGTH = 7
RIVAL_NEW_NAME_CURSOR = 0  # the rival-name menu: cursor 0 is NEW NAME (the naming screen), 1 to 4 are the game's presets (Gary or Ash among them)


def configured_initialization(rng: random.Random | None = None) -> StartGameInitialization:
    """The player's gender and name from ``start_game.yml``, resolved once (random choices come from a session-stable generator)."""

    config = getattr(context.config, "start_game", None)
    name, gender = getattr(config, "player_name", "random"), getattr(config, "player_gender", "random")
    if rng is None:
        rng = random.Random(getattr(getattr(context, "nuzlocke_runtime", None), "session_id", None))
    initialization = resolve_start_game_initialization(name, gender, rng)
    return replace(
        initialization,
        rival_name=resolve_rival_name(getattr(config, "rival_name", "random"), max_length=RIVAL_NAME_MAX_LENGTH),
    )


def _press(button: str) -> None:
    context.emulator.press_button(button)


def _game_is_running() -> bool:
    from modules.memory import GameState, game_has_started, get_game_state

    return get_game_state() is GameState.OVERWORLD and game_has_started()


def execute_new_game_setup(initialization: StartGameInitialization | None = None) -> Iterator[object]:
    """Title screen, NEW GAME, Oak's speech, the gender, the player's name, the rival's name; ends once the game is running in the player's room.

    An existing save is never overwritten: if the main menu offers CONTINUE the executor continues it. Both names are typed through the naming screen: the player's from the
    configuration, the rival's a male human name (the preset menu would give Gary or Ash). Gender: ``MALE`` is the boy row (cursor 0), ``FEMALE`` the girl row (1).
    """

    from modules.keyboard import type_in_naming_screen
    from modules.memory import GameState, get_game_state

    initialization = initialization or configured_initialization()
    rival_name = initialization.rival_name or resolve_rival_name(max_length=RIVAL_NAME_MAX_LENGTH)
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
                elif naming.target is FrlgNamingTarget.RIVAL:
                    yield from type_in_naming_screen(rival_name, max_length=RIVAL_NAME_MAX_LENGTH)
                elif frame % 8 == 0:
                    # Not expected (only the player's and the rival's keyboards are), but a keyboard that is up must be left: Start moves to OK and A confirms an
                    # empty name, which the game replaces with its default.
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
                if opening.cursor == RIVAL_NEW_NAME_CURSOR:
                    _press("A")
                elif frame % 4 == 0:
                    _press("Down" if (opening.cursor or 0) < RIVAL_NEW_NAME_CURSOR else "Up")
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
OAK_TRIGGER_TILE = (
    12,
    1,
)  # ``PalletTown_EventScript_OakTriggerLeft`` (the right one is (13, 1)): coord events of Pallet Town while ``VAR_MAP_SCENE_PALLET_TOWN_OAK`` is 0
QUIET_FRAMES_BEFORE_ACTING = 40  # a script's gaps (a movement ending, a flag set) are not freedom: wait this long with no script before navigating
POKEMON_NICKNAME_MAX_LENGTH = 10


def configured_kanto_starter(rng: random.Random | None = None) -> str:
    """The starter ``start_game.starter`` names for a Kanto game; ``Random`` is one draw among the three, stable for the session. Refuses another region's name."""

    configured = getattr(getattr(context.config, "start_game", None), "starter", None)
    if configured not in (*KANTO_STARTERS, "Random"):
        raise ValueError(
            f"start_game.starter must be Bulbasaur, Charmander, Squirtle or Random for FireRed/LeafGreen campaign progression; got {configured!r}"
        )
    if configured != "Random":
        return configured
    if rng is None:
        rng = random.Random(getattr(getattr(context, "nuzlocke_runtime", None), "session_id", None))
    return rng.choice(KANTO_STARTERS)


def _current_map() -> tuple[int, int] | None:
    from modules.player import get_player_avatar

    avatar = get_player_avatar()
    return avatar.map_group_and_number if avatar is not None else None


def _walk(map_id, tile, **walk_options) -> Iterator[object]:
    """Walk to ``tile`` with the campaign's navigator, but give the frame back the moment a script takes the player.

    The navigator waits out a script it did not expect for as long as it lasts and never presses A; a trigger tile (Oak's) is exactly such a script. So this stops
    the walk as soon as a script is active () and returns to the executor, which drives the scene and then decides again from where
    the scene left the player (it may be on another map).
    """

    from modules.nuzlocke.campaign_walk import walk_to_tile
    from modules.tasks import get_global_script_context

    walker = walk_to_tile(map_id, tile, **walk_options)
    try:
        while True:
            if get_global_script_context().is_active:
                return
            try:
                next(walker)
            except StopIteration:
                return
            yield
    finally:
        walker.close()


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
    from modules.modes.util.walking import ensure_facing_direction
    from modules.nuzlocke.pokemon_naming import generate_pokemon_nickname
    from modules.player import player_avatar_is_controllable
    from modules.tasks import get_global_script_context

    species = species or configured_kanto_starter()
    if species not in KANTO_STARTERS:
        raise ValueError(f"{species!r} is not a Kanto starter")
    ball = _ball_location(species)
    nickname = None
    quiet = frame = 0
    bedroom_pc_done = False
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
                yield from _walk(MapFRLG.PALLET_TOWN_PROFESSOR_OAKS_LAB, (ball[0], ball[1] + 1))
                yield from ensure_facing_direction("Up")
                for _ in range(20):
                    yield
                _press("A")
            else:
                yield  # Oak has just led the player in: the lab's own scene starts on the next frames
        elif here == MapFRLG.PALLET_TOWN_PLAYERS_HOUSE_2F.value and not bedroom_pc_done:
            bedroom_pc_done = True
            yield from withdraw_bedroom_pc_medicine()
        elif here in (
            MapFRLG.PALLET_TOWN_PLAYERS_HOUSE_2F.value,
            MapFRLG.PALLET_TOWN_PLAYERS_HOUSE_1F.value,
            MapFRLG.PALLET_TOWN.value,
        ):
            # Oak's trigger tile: he stops the player at the grass. The navigator crosses the house's stairs and door by itself.
            yield from _walk(MapFRLG.PALLET_TOWN, OAK_TRIGGER_TILE)
        else:
            raise UnsupportedGameError(
                f"the starter executor was mounted on map {here}, which is not part of its scene"
            )
        yield


LAB_RIVAL_SCENE_SCRIPT = "PalletTown_ProfessorOaksLab_EventScript_RivalBattleTriggerLeft"  # the derived scene this executor owns (``scene_battles``)


def _lab_rival_walk() -> tuple[tuple[int, int], frozenset]:
    """The tile to walk to and the trainer hazards the walk may cross, both from the derived scene: the middle of its trigger row, and its own trigger."""

    from modules.trigger_bindings import scene_binding_for

    binding = scene_binding_for(LAB_RIVAL_SCENE_SCRIPT)
    if binding is None or not binding.trigger_tiles:
        raise UnsupportedGameError(f"no derived scene for {LAB_RIVAL_SCENE_SCRIPT}")
    tiles = sorted(binding.trigger_tiles)
    return tiles[len(tiles) // 2], frozenset({binding.affordance_id or binding.script_symbol})


def _lab_rival_beaten() -> bool:
    from modules.memory import get_event_flag

    return _lab_state() >= 4 or get_event_flag("BEAT_RIVAL_IN_OAKS_LAB")


def execute_complete_intro_rival() -> Iterator[object]:
    """From the lab after the starter: walk toward the exit; the rival stops the player on the trigger row, the battle runs (the campaign's battle layer owns it), and the scene ends.

    The executor only presses A in the scripted text around the battle. During the battle it yields and presses nothing. The scene ends once the lab variable is 4
    (``..._EndRivalBattle`` sets it and ``FLAG_BEAT_RIVAL_IN_OAKS_LAB`` whether the player won or lost, after healing the party). A lost fight ends the run in the rules runtime
    (``NuzlockeRuntime._end_the_run_on_a_lost_intro_rival``), not here: the controller unmounts this executor once the starter is dead.
    """

    from modules.map_data import MapFRLG
    from modules.memory import GameState, get_game_state
    from modules.player import player_avatar_is_controllable
    from modules.tasks import get_global_script_context

    quiet = frame = 0
    while True:
        frame += 1
        if get_game_state() in (GameState.BATTLE, GameState.BATTLE_STARTING):
            quiet = 0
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
        if _lab_rival_beaten():
            return
        if _current_map() == MapFRLG.PALLET_TOWN_PROFESSOR_OAKS_LAB.value:
            tile, owned = _lab_rival_walk()
            yield from _walk(MapFRLG.PALLET_TOWN_PROFESSOR_OAKS_LAB, tile, allow_trainer_ids=owned)
        else:
            raise UnsupportedGameError(
                f"the lab rival executor was mounted on map {_current_map()}, which is not part of its scene"
            )
        yield


def _parcel_obtained() -> bool:
    """The Viridian Mart's scene variable moves to 1 in the script that hands the parcel over (``..._EventScript_ParcelScene``)."""

    from modules.memory import get_event_var

    return get_event_var("MAP_SCENE_VIRIDIAN_CITY_MART") >= 1


VIRIDIAN_MART_ENTRY_TILE = (
    4,
    6,
)  # one step inside the door row (the warps are at y = 7); the scene starts on the first controllable frame after the map loads


def execute_obtain_oaks_parcel() -> Iterator[object]:
    """From anywhere after the lab rival: walk to the Viridian Mart, where the clerk's scene (``..._ParcelScene``) hands the parcel over; ends when the scene variable says so.

    The scene is the map's own on-frame script: the executor only presses A in its text and walks to the door. Wild encounters on the way belong to the campaign's battle layer
    (the executor yields during a battle and presses nothing).
    """

    from modules.goals import EncounterMode
    from modules.map_data import MapFRLG
    from modules.memory import GameState, get_game_state
    from modules.player import player_avatar_is_controllable
    from modules.tasks import get_global_script_context

    quiet = frame = 0
    while True:
        frame += 1
        if get_game_state() in (GameState.BATTLE, GameState.BATTLE_STARTING):
            quiet = 0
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
        if _parcel_obtained():
            return
        # Route 1 is mostly tall grass: grass is avoided where a way around exists and crossed where there is none (the route is the only one to Viridian).
        yield from _walk(
            MapFRLG.VIRIDIAN_CITY_MART, VIRIDIAN_MART_ENTRY_TILE, encounter_mode=EncounterMode.MOSTLY_AVOID
        )
        yield


def _pokedex_received() -> bool:
    from modules.memory import get_event_flag

    return get_event_flag("SYS_POKEDEX_GET")


def _oak_standing_tile() -> tuple[int, int]:
    """The tile in front of Oak's lab desk where talking to him starts the delivery scene (``..._EventScript_ProfOak``), from the map's own object templates."""

    from modules.map import get_map_metadata
    from modules.map_data import MapFRLG

    for template in get_map_metadata(MapFRLG.PALLET_TOWN_PROFESSOR_OAKS_LAB.value).objects:
        if template.script_symbol == "PalletTown_ProfessorOaksLab_EventScript_ProfOak":
            x, y = template.local_coordinates
            return (x, y + 1)  # Oak faces down; the player stands below him and faces up
    raise UnsupportedGameError("no ProfOak object on the Oak's lab map")


def execute_receive_pokedex() -> Iterator[object]:
    """From anywhere with the parcel: back to Oak's lab and talk to him; he takes the parcel, the rival comes in, and the Pokédex and five Poké Balls are handed over.

    Ends when ``FLAG_SYS_POKEDEX_GET`` is set and the scene (which runs to the rival leaving) is over. Wild encounters on the way belong to the campaign's battle layer.
    """

    from modules.goals import EncounterMode
    from modules.map_data import MapFRLG
    from modules.memory import GameState, get_game_state
    from modules.modes.util.walking import ensure_facing_direction
    from modules.player import player_avatar_is_controllable
    from modules.tasks import get_global_script_context

    quiet = frame = 0
    while True:
        frame += 1
        if get_game_state() in (GameState.BATTLE, GameState.BATTLE_STARTING):
            quiet = 0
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
        if _pokedex_received():
            return
        here = _current_map()
        if here == MapFRLG.PALLET_TOWN_PROFESSOR_OAKS_LAB.value:
            tile = _oak_standing_tile()
            yield from _walk(MapFRLG.PALLET_TOWN_PROFESSOR_OAKS_LAB, tile)
            if not get_global_script_context().is_active:
                yield from ensure_facing_direction("Up")
                for _ in range(20):
                    yield
                _press("A")
        else:
            yield from _walk(
                MapFRLG.PALLET_TOWN_PROFESSOR_OAKS_LAB, _oak_standing_tile(), encounter_mode=EncounterMode.MOSTLY_AVOID
            )
        yield


def _old_man_tutorial_done() -> bool:
    from modules.memory import get_event_var

    return get_event_var("MAP_SCENE_VIRIDIAN_CITY_OLD_MAN") >= 2


VIRIDIAN_OLD_MAN_TRIGGER_TILE = (
    20,
    8,
)  # ``ViridianCity_EventScript_TutorialTriggerLeft`` (a coordinate event while the scene variable is 1); the right one is at (22, 8)


def execute_complete_viridian_old_man() -> Iterator[object]:
    """From anywhere after the Pokédex: walk to the old man's trigger tile in Viridian City; his scene runs, including the forced catching tutorial battle, and ends with a Teachy TV.

    The tutorial cannot be skipped (the road north is closed until the scene variable reaches 2). It is the game's scripted demonstration: the executor presses A in its text
    and yields during the battle. Wild encounters on the way belong to the campaign's battle layer.
    """

    from modules.goals import EncounterMode
    from modules.map_data import MapFRLG
    from modules.memory import GameState, get_game_state
    from modules.player import player_avatar_is_controllable
    from modules.tasks import get_global_script_context

    quiet = frame = 0
    while True:
        frame += 1
        if get_game_state() in (GameState.BATTLE, GameState.BATTLE_STARTING):
            quiet = 0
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
        if _old_man_tutorial_done():
            return
        yield from _walk(
            MapFRLG.VIRIDIAN_CITY, VIRIDIAN_OLD_MAN_TRIGGER_TILE, encounter_mode=EncounterMode.MOSTLY_AVOID
        )
        yield


def _badge_earned(flag: str = "BADGE01_GET") -> bool:
    from modules.memory import get_event_flag

    return get_event_flag(flag)


def _run_goal(goal) -> Iterator[object]:
    """Run the campaign's goal-aware navigator toward ``goal`` but hand the frame back the moment a script takes the player (as ``_walk`` does for a tile)."""

    from modules.agent_control import AgentControlLoop, observe_agent
    from modules.tasks import get_global_script_context

    loop = AgentControlLoop(lambda: observe_agent(goal=goal), goal=goal).run()
    try:
        while True:
            if get_global_script_context().is_active:
                return
            try:
                next(loop)
            except StopIteration:
                return
            yield
    finally:
        loop.close()


def _execute_defeat_gym_leader(objective_id: str, badge_flag: str) -> Iterator[object]:
    """Walk to a gym leader and fight them; ends when the badge flag is set and the leader's scene is over.

    The goal is the capability definition's own (the interaction with the leader's script, other trainers avoided). The battle belongs to the campaign's
    battle layer (the executor yields during it); the executor presses A in the scripted text around it and in the badge ceremony.
    """

    from modules.memory import GameState, get_game_state
    from modules.nuzlocke.frlg_campaign_registry import frlg_capability_definition
    from modules.player import player_avatar_is_controllable
    from modules.tasks import get_global_script_context

    goal = frlg_capability_definition(objective_id).readiness_goal
    quiet = frame = 0
    while True:
        frame += 1
        if get_game_state() in (GameState.BATTLE, GameState.BATTLE_STARTING):
            quiet = 0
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
        if _badge_earned(badge_flag):
            return
        yield from _run_goal(goal)
        if not get_global_script_context().is_active and not _badge_earned(badge_flag):
            # The navigator stops beside the leader without sending the interaction input; the executor talks to them.
            _press("A")
        yield


def execute_defeat_brock() -> Iterator[object]:
    """Walk to Brock in the Pewter gym and fight him; ends when the Boulder Badge flag is set."""

    yield from _execute_defeat_gym_leader("defeat_brock", "BADGE01_GET")


def execute_defeat_misty() -> Iterator[object]:
    """Walk to Misty in the Cerulean gym and fight her; ends when the Cascade Badge flag is set."""

    yield from _execute_defeat_gym_leader("defeat_misty", "BADGE02_GET")


def frlg_campaign_capability(objective_id: str) -> Iterator[object]:
    """Mount the executor of a FireRed/LeafGreen objective; one that has not been written raises ``UnsupportedGameError``."""

    if objective_id == "complete_new_game_setup":
        yield from execute_new_game_setup()
        return
    if objective_id == "obtain_starter":
        yield from execute_obtain_starter()
        return
    if objective_id == "complete_intro_rival":
        yield from execute_complete_intro_rival()
        return
    if objective_id == "obtain_oaks_parcel":
        yield from execute_obtain_oaks_parcel()
        return
    if objective_id == "receive_pokedex":
        yield from execute_receive_pokedex()
        return
    if objective_id == "complete_viridian_old_man":
        yield from execute_complete_viridian_old_man()
        return
    if objective_id == "defeat_brock":
        yield from execute_defeat_brock()
        return
    if objective_id == "defeat_misty":
        yield from execute_defeat_misty()
        return
    raise UnsupportedGameError(f"the FireRed/LeafGreen scene executor for {objective_id!r} is not written yet")
