"""Which event flags and variables the campaign observation reads, per game family (the names are the compiled lists in ``modules/data/event_flags`` and ``event_vars``).

``memory.get_event_flag`` answers False and ``get_event_var`` answers -1 for a name the loaded game does not have, so a name typed here that the game lacks would read as
"not set" forever without any error. ``tests/test_frlg_campaign_facts.py`` therefore checks every name below against the compiled list of its family.

* ``rse`` is the Ruby, Sapphire and Emerald set the campaign has always read (Ruby and Sapphire resolve the Emerald names through their own tables).
* ``frlg`` is FireRed and LeafGreen's: scene variables are called ``MAP_SCENE_*`` there (``VAR_MAP_SCENE_*`` in the source).
"""

from __future__ import annotations

RSE_FLAGS = (
    "SET_WALL_CLOCK",
    "RESCUED_BIRCH",
    "ADVENTURE_STARTED",
    "DEFEATED_RIVAL_ROUTE103",
    "HIDE_ROUTE_103_RIVAL",
    "SYS_POKEMON_GET",
    "SYS_POKEDEX_GET",
    "RECEIVED_POKEDEX_FROM_BIRCH",
    "VISITED_PETALBURG_CITY",
    "DEVON_GOODS_STOLEN",
    "RECOVERED_DEVON_GOODS",
    "RETURNED_DEVON_GOODS",
    "DELIVERED_DEVON_GOODS",
    "INTERACTED_WITH_DEVON_EMPLOYEE_GOODS_STOLEN",
    "VISITED_RUSTBORO_CITY",
    "DEFEATED_RUSTBORO_GYM",
    "DEFEATED_DEWFORD_GYM",
    "VISITED_DEWFORD_TOWN",
)

RSE_VARIABLES = (
    "LITTLEROOT_INTRO_STATE",
    "LITTLEROOT_RIVAL_STATE",
    "LITTLEROOT_TOWN_STATE",
    "ROUTE101_STATE",
    "BIRCH_LAB_STATE",
    "OLDALE_RIVAL_STATE",
    "PETALBURG_CITY_STATE",
    "PETALBURG_GYM_STATE",
    "PETALBURG_WOODS_STATE",
    "RUSTBORO_CITY_STATE",
    "RUSTURF_TUNNEL_STATE",
    "DEVON_CORP_3F_STATE",
)

FRLG_FLAGS = (
    "SYS_POKEMON_GET",
    "SYS_POKEDEX_GET",
    "BEAT_RIVAL_IN_OAKS_LAB",
    "BADGE01_GET",
    "BADGE02_GET",
    "HIDE_ROUTE_22_RIVAL",
    "OAK_SKIP_22_RIVAL_CHECK",
    "GOT_POKEBALLS_FROM_OAK_AFTER_22_RIVAL",
)

FRLG_VARIABLES = (
    "MAP_SCENE_PALLET_TOWN_OAK",
    "MAP_SCENE_PALLET_TOWN_PROFESSOR_OAKS_LAB",
    "MAP_SCENE_PALLET_TOWN_PLAYERS_HOUSE_2F",
    "MAP_SCENE_VIRIDIAN_CITY_MART",
    "MAP_SCENE_VIRIDIAN_CITY_OLD_MAN",
    "MAP_SCENE_ROUTE22",
    "MAP_SCENE_PEWTER_CITY",
)

_FAMILIES = {"rse": (RSE_FLAGS, RSE_VARIABLES), "frlg": (FRLG_FLAGS, FRLG_VARIABLES)}


def game_family(rom) -> str:
    """``"frlg"`` for FireRed and LeafGreen, else ``"rse"`` (the family every other game of the campaign belongs to)."""

    return "frlg" if getattr(rom, "is_frlg", False) else "rse"


def names_for(family: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """``(flag names, variable names)`` the observation reads for a game family."""

    return _FAMILIES[family]
