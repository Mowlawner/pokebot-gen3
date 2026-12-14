"""The one seam between the campaign layer and a game's own data (Ruby/Sapphire port, step 2).

The generic campaign code used to import the ``emerald_*`` modules directly (the boss table, the objective registry, the Center and Mart catalogs, the
scene executors), so a second game could only be added by copying them. It now asks this module, which resolves the active game's profile and returns
that game's data. Emerald is the only implementation today; a game without one raises ``UnsupportedGameError`` (the fail-closed rule from
``modules.game_profile``), never another game's data.

With no ROM loaded (offline analysis, fixtures) the Emerald data is the default, as the access-requirement lookup always did.

Every function imports lazily: the ``emerald_*`` modules are large, and the capability module pulls in the emulator-facing code.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from modules.game_profile import EMERALD, RUBY, GameProfile, UnsupportedGameError, require_campaign_profile


def active_profile() -> GameProfile:
    """The profile whose campaign data applies now (Emerald when no ROM is loaded); raises for an unsupported game."""

    from modules.context import context

    rom = getattr(context, "rom", None)
    if rom is None:
        return EMERALD
    return require_campaign_profile(rom)


def _emerald_registry():
    from . import emerald_campaign_registry

    return emerald_campaign_registry


def _emerald_healing():
    from . import emerald_healing_catalog

    return emerald_healing_catalog


def _emerald_pokeball():
    from . import emerald_pokeball_catalog

    return emerald_pokeball_catalog


def _emerald_capabilities():
    from . import emerald_capabilities

    return emerald_capabilities


def _frlg_registry():
    """FireRed and LeafGreen's registry under the names the seam reads (the module's own functions are not named after Emerald)."""

    from types import SimpleNamespace

    from . import frlg_campaign_registry as frlg
    from .emerald_campaign_registry import EmeraldBossProgression

    return SimpleNamespace(
        emerald_bosses=frlg.frlg_bosses,
        emerald_objectives=frlg.frlg_objectives,
        emerald_capability_definition=frlg.frlg_capability_definition,
        emerald_map_access_requirements=frlg.frlg_map_access_requirements,
        evaluate_emerald_fact=frlg.evaluate_frlg_fact,
        active_emerald_boss=frlg.active_frlg_boss,
        EmeraldBossProgression=EmeraldBossProgression,
    )


def _frlg_healing():
    from types import SimpleNamespace

    from . import frlg_healing_catalog as frlg

    return SimpleNamespace(
        emerald_healing_sources=frlg.healing_sources,
        emerald_healing_sources_for_map=frlg.healing_sources_for_map,
        emerald_healing_source_for_destination=frlg.healing_source_for_destination,
    )


def _frlg_pokeball():
    from types import SimpleNamespace

    from . import frlg_pokeball_catalog as frlg

    return SimpleNamespace(emerald_pokeball_sources=frlg.pokeball_sources)


def _frlg_capabilities():
    from types import SimpleNamespace

    from . import frlg_scenes

    def campaign_capability(objective_id):
        if objective_id in ("restock_pokeballs", "restock_recovery_items"):
            # The shopping transaction is the campaign's own (route to a reachable shop, validate the plan against the live buy list, buy, leave); its Mart
            # tasks and catalogs come from the game's profile (``native_symbol``, this module's catalogs), so FireRed and LeafGreen reuse it.
            from .emerald_capabilities import execute_pokeball_restock

            return execute_pokeball_restock(objective_id=objective_id)
        return frlg_scenes.frlg_campaign_capability(objective_id)

    return SimpleNamespace(emerald_campaign_capability=campaign_capability)


# FireRed and LeafGreen have their data (registry, healing, pokeball) and the first scene executors. An objective whose executor is not written yet raises
# ``UnsupportedGameError`` when mounted (``frlg_scenes.frlg_campaign_capability``): the campaign stops at the first executor it needs instead of running another game's.
_FRLG_DATA: dict[str, Callable[[], object]] = {
    "registry": _frlg_registry,
    "healing": _frlg_healing,
    "pokeball": _frlg_pokeball,
    "capabilities": _frlg_capabilities,
}

# profile id -> loaders of the module that implements each kind of data for that game
_IMPLEMENTATIONS: dict[str, dict[str, Callable[[], object]]] = {
    "emerald": {
        "registry": _emerald_registry,
        "healing": _emerald_healing,
        "pokeball": _emerald_pokeball,
        "capabilities": _emerald_capabilities,
    },
    # Ruby is being ported and is reachable only through ``POKEBOT_EXPERIMENTAL_GAME_PROFILES=ruby``. Through the first badge it tells the same story as
    # Emerald, so it reads Emerald's objective registry, boss table and scene executors (the executors identify scripts by Emerald names, which the Ruby
    # symbol table now carries) and Emerald's Center and Mart catalogs (same maps); each of those still has to be verified on the ROM before Ruby is supported.
    "ruby": {
        "registry": _emerald_registry,
        "healing": _emerald_healing,
        "pokeball": _emerald_pokeball,
        "capabilities": _emerald_capabilities,
    },
    # Sapphire is Ruby's twin through the first badge (same maps, scripts and trainers; verified on the Rev 0 ROM, see ``game_profile.SAPPHIRE``), so it reads the
    # same data. Reachable only through ``POKEBOT_EXPERIMENTAL_GAME_PROFILES=sapphire``.
    "sapphire": {
        "registry": _emerald_registry,
        "healing": _emerald_healing,
        "pokeball": _emerald_pokeball,
        "capabilities": _emerald_capabilities,
    },
    "firered": dict(_FRLG_DATA),
    "leafgreen": dict(_FRLG_DATA),
}


def _implementation(kind: str):
    profile = active_profile()
    try:
        return _IMPLEMENTATIONS[profile.profile_id][kind]()
    except KeyError as error:
        raise UnsupportedGameError(f"{profile.display_name} has no {kind} data for the campaign") from error


# -- the story: bosses, level caps, objectives, scene capabilities -------------------------------------------------------------------


# Where a game's boss differs from the Emerald table. Ruby's Roxanne has Geodude 14 and Nosepass 15, no pair of Geodude 12 (the ROM trainer catalog, read by
# ``tools/verify_ruby_catalogs.py``: trainer 265, class 25, party [(74, 14), (320, 15)]), so nobody should enter below 14 there; her highest level, the cap, is 15 in both.
_BOSS_OVERRIDES: dict[str, dict[str, dict[str, int]]] = {
    # Ruby's Brawly has no Meditite: Machop 17 and Makuhita 18 (pret/pokeruby ``gTrainerParty_Brawly``), so the cap and the preparation level are 18 and nobody should enter below 15.
    "ruby": {
        "roxanne": {"minimum_level": 14},
        "brawly": {"level_cap": 18, "preparation_level": 18, "minimum_level": 15},
    },
    "sapphire": {
        "roxanne": {
            "minimum_level": 14
        },  # the Sapphire Rev 0 ROM trainer catalog gives the same party: [(74, 14), (320, 15)]
        "brawly": {"level_cap": 18, "preparation_level": 18, "minimum_level": 15},
    },
}


def bosses():
    """The ordered boss definitions (level caps, preparation levels, objective ids) of the active game."""

    from dataclasses import replace

    overrides = _BOSS_OVERRIDES.get(active_profile().profile_id, {})
    return tuple(
        replace(boss, **overrides[boss.boss_id]) if boss.boss_id in overrides else boss
        for boss in _implementation("registry").emerald_bosses()
    )


def active_boss(facts):
    """The boss progression (current boss and the next) for the given campaign facts, over the active game's table."""

    from .campaign_state import FactStatus

    registry = _implementation("registry")
    for boss in bosses():
        completed = facts[boss.completion_fact]
        if completed.status is not FactStatus.KNOWN:
            return registry.EmeraldBossProgression(None, completed.status)
        if not completed.value:
            return registry.EmeraldBossProgression(boss, FactStatus.KNOWN)
    return registry.EmeraldBossProgression(None, FactStatus.KNOWN)


def evaluate_fact(state, name):
    """Evaluate one registry milestone fact against a campaign state."""

    return _implementation("registry").evaluate_emerald_fact(state, name)


def map_access_requirements():
    """The gates on entering maps (badges, story flags) for the active game."""

    return _implementation("registry").emerald_map_access_requirements()


def capability_definition(objective_id: str):
    """The capability definition that executes ``objective_id``, or ``None``."""

    return _implementation("registry").emerald_capability_definition(objective_id)


def campaign_capability(objective_id: str):
    """Mount the scene executor of ``objective_id`` (the observation-driven generator)."""

    return _implementation("capabilities").emerald_campaign_capability(objective_id)


# -- the world: Pokémon Centers and Marts ---------------------------------------------------------------------------------------------


def healing_sources():
    return _implementation("healing").emerald_healing_sources()


def healing_sources_for_map(map_id):
    return _implementation("healing").emerald_healing_sources_for_map(map_id)


def healing_source_for_destination(destination):
    return _implementation("healing").emerald_healing_source_for_destination(destination)


def pokeball_sources():
    return _implementation("pokeball").emerald_pokeball_sources()


# -- the screens: what the opening and the menus look like to the policy -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Observers:
    """The game's own readers of the title menu, the naming screen, the yes/no confirmations and the new-game gender/name steps.

    Each returns the Emerald-typed observation the shared policy consumes (``None`` when that screen is not up), and ``gender_task`` reports the
    active step by its Emerald LOGICAL task name. A reader a game does not have yet raises ``UnsupportedGameError`` when called.
    """

    menu: Callable[[], object]
    naming: Callable[[], object]
    confirmation: Callable[[], object]
    gender_task: Callable[[], str | None]
    gender_cursor: Callable[[], int | None]  # 0 boy row, 1 girl row while the gender menu takes input, else None


def _emerald_observers() -> Observers:
    from . import emerald_capabilities
    from .emerald_confirmation import observe_emerald_confirmation
    from .emerald_menu_observation import observe_emerald_menu
    from .emerald_naming import observe_emerald_naming

    return Observers(
        observe_emerald_menu,
        observe_emerald_naming,
        observe_emerald_confirmation,
        emerald_capabilities._active_gender_task,
        emerald_capabilities._emerald_gender_cursor,
    )


def _ruby_observers() -> Observers:
    from . import ruby_opening_observation as ruby

    return Observers(
        ruby.observe_ruby_menu,
        ruby.observe_ruby_naming,
        ruby.observe_ruby_confirmation,
        ruby.ruby_active_gender_task,
        ruby.ruby_gender_cursor,
    )


def _frlg_observers() -> Observers:
    """FireRed/LeafGreen: the Emerald-typed compatibility observation (title menu, naming, yes/no, Birch's gender task) has no counterpart.

    The FireRed/LeafGreen scene executors read their own screens (``frlg_opening_observation``), so the shared observation reports none of them: ``None`` is
    "no such screen is up", which is what the shared shopping and dialogue code needs after the opening.
    """

    return Observers(lambda: None, lambda: None, lambda: None, lambda: None, lambda: None)


_OBSERVERS: dict[str, Callable[[], Observers]] = {
    "emerald": _emerald_observers,
    "ruby": _ruby_observers,
    "sapphire": _ruby_observers,
    "firered": _frlg_observers,
    "leafgreen": _frlg_observers,
}


def observers(profile: GameProfile | None = None) -> Observers:
    """The screen readers of ``profile`` (default: the active campaign game); a game without any raises ``UnsupportedGameError``."""

    profile = profile or active_profile()
    try:
        return _OBSERVERS[profile.profile_id]()
    except KeyError as error:
        raise UnsupportedGameError(f"{profile.display_name} has no screen observers") from error


# -- the story: where the two games' scripts differ -----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StoryRules:
    """Facts about the first scenes that differ between games and cannot be a rename (each carries its source in a comment where it is built)."""

    # After setting the clock, the script on the player's 1F that the campaign walks to before the rival's house (``None``: there is none).
    post_clock_script_suffix: str | None
    # The script of the thing the player interacts with in the rival's bedroom to meet the rival.
    rival_meeting_script_suffix: str


def story_rules(profile: GameProfile | None = None) -> StoryRules:
    profile = profile or active_profile()
    if profile.profile_id == "emerald":
        # pokeemerald: the rival's room holds the Poké Ball (``LittlerootTown_*House_2F_EventScript_RivalsPokeBall``), and the 1F coordinate script
        # ``..._EventScript_GoSeeRoom`` precedes the walk to the rival's house.
        return StoryRules("_EventScript_GoSeeRoom", "_EventScript_RivalsPokeBall")
    if profile.profile_id in ("ruby", "sapphire"):
        # pokeruby (Sapphire shares the script): after the clock (``VAR_LITTLEROOT_INTRO_STATE`` 6) the mother's gym-report scene is a map frame script (``map_script_2``) that plays by
        # itself, and the rival is a person in the room upstairs: ``RivalsHouse_2F_EventScript_Rival`` sets ``VAR_LITTLEROOT_RIVAL_STATE`` to 3.
        return StoryRules(None, "RivalsHouse_2F_EventScript_Rival")
    raise UnsupportedGameError(f"{profile.display_name} has no story rules")


__all__ = [
    "StoryRules",
    "story_rules",
    "Observers",
    "observers",
    "active_boss",
    "active_profile",
    "bosses",
    "campaign_capability",
    "capability_definition",
    "evaluate_fact",
    "healing_source_for_destination",
    "healing_sources",
    "healing_sources_for_map",
    "map_access_requirements",
    "pokeball_sources",
]
