"""Full-party healing sources of FireRed and LeafGreen (pret/pokefirered ``ce6406d8``; checked against the FireRed Rev 1 and LeafGreen Rev 0 ROMs).

Same contract as ``emerald_healing_catalog``: it says where a healing script can be reached, not the final activation tile. Every Pokémon Center nurse in Kanto is
the ``<Map>_PokemonCenter_1F_EventScript_Nurse`` object of the Center's first floor, and the player's mother in Pallet Town heals the party too. The Center PC approach
tile is not verified for these maps, so ``center_pc_approach`` is ``None`` here (a consumer must fail closed, never reuse Emerald's tile).
"""

from __future__ import annotations

from enum import Enum

from modules.map_data import MapFRLG, PokemonCenter


def _map_id_value(map_id):
    return getattr(map_id, "value", map_id)


def _normalized_location(location):
    if not isinstance(location, tuple) or len(location) != 2:
        return location
    return _map_id_value(location[0]), location[1]


class HealingSourceFRLG(Enum):
    """Kanto full-party healing sources."""

    PALLET_PLAYERS_MOTHER = (
        "players_house:mother",
        PokemonCenter.PalletTown.value,  # the player's house door (6, 7)
        MapFRLG.PALLET_TOWN_PLAYERS_HOUSE_1F,
        "PalletTown_PlayersHouse_1F_EventScript_Mom",
    )
    VIRIDIAN_POKEMON_CENTER = (
        "pokemon_center:viridian",
        PokemonCenter.ViridianCity.value,
        MapFRLG.VIRIDIAN_CITY_POKEMON_CENTER_1F,
        "ViridianCity_PokemonCenter_1F_EventScript_Nurse",
    )
    PEWTER_POKEMON_CENTER = (
        "pokemon_center:pewter",
        PokemonCenter.PewterCity.value,
        MapFRLG.PEWTER_CITY_POKEMON_CENTER_1F,
        "PewterCity_PokemonCenter_1F_EventScript_Nurse",
    )
    ROUTE4_POKEMON_CENTER = (
        "pokemon_center:route4",
        PokemonCenter.Route4.value,
        MapFRLG.ROUTE4_POKEMON_CENTER_1F,
        "Route4_PokemonCenter_1F_EventScript_Nurse",
    )
    CERULEAN_POKEMON_CENTER = (
        "pokemon_center:cerulean",
        PokemonCenter.CeruleanCity.value,
        MapFRLG.CERULEAN_CITY_POKEMON_CENTER_1F,
        "CeruleanCity_PokemonCenter_1F_EventScript_Nurse",
    )
    VERMILION_POKEMON_CENTER = (
        "pokemon_center:vermilion",
        PokemonCenter.VermilionCity.value,
        MapFRLG.VERMILION_CITY_POKEMON_CENTER_1F,
        "VermilionCity_PokemonCenter_1F_EventScript_Nurse",
    )
    ROUTE10_POKEMON_CENTER = (
        "pokemon_center:route10",
        PokemonCenter.Route10.value,
        MapFRLG.ROUTE10_POKEMON_CENTER_1F,
        "Route10_PokemonCenter_1F_EventScript_Nurse",
    )
    LAVENDER_POKEMON_CENTER = (
        "pokemon_center:lavender",
        PokemonCenter.LavenderTown.value,
        MapFRLG.LAVENDER_TOWN_POKEMON_CENTER_1F,
        "LavenderTown_PokemonCenter_1F_EventScript_Nurse",
    )
    CELADON_POKEMON_CENTER = (
        "pokemon_center:celadon",
        PokemonCenter.CeladonCity.value,
        MapFRLG.CELADON_CITY_POKEMON_CENTER_1F,
        "CeladonCity_PokemonCenter_1F_EventScript_Nurse",
    )
    SAFFRON_POKEMON_CENTER = (
        "pokemon_center:saffron",
        # Not ``PokemonCenter.SaffronCity.value``: that says (24, 39), the tile below the door, while the ROM's warp (and pret's map.json) is at (24, 38).
        # Every other Kanto Center in the enum is the warp tile itself (``tools/verify_frlg_catalogs.py``).
        (MapFRLG.SAFFRON_CITY, (24, 38)),
        MapFRLG.SAFFRON_CITY_POKEMON_CENTER_1F,
        "SaffronCity_PokemonCenter_1F_EventScript_Nurse",
    )
    FUCHSIA_POKEMON_CENTER = (
        "pokemon_center:fuchsia",
        PokemonCenter.FuchsiaCity.value,
        MapFRLG.FUCHSIA_CITY_POKEMON_CENTER_1F,
        "FuchsiaCity_PokemonCenter_1F_EventScript_Nurse",
    )
    CINNABAR_POKEMON_CENTER = (
        "pokemon_center:cinnabar",
        PokemonCenter.CinnabarIsland.value,
        MapFRLG.CINNABAR_ISLAND_POKEMON_CENTER_1F,
        "CinnabarIsland_PokemonCenter_1F_EventScript_Nurse",
    )

    @property
    def source_id(self) -> str:
        return self.value[0]

    @property
    def outdoor_location(self):
        return self.value[1]

    @property
    def interior_map(self) -> MapFRLG:
        return self.value[2]

    @property
    def script_symbol(self) -> str:
        return self.value[3]

    @property
    def center_pc_approach(self):
        """Not verified for Kanto's Centers: ``None``, never Emerald's tile."""

        return None


def healing_sources() -> tuple[HealingSourceFRLG, ...]:
    return tuple(HealingSourceFRLG)


def healing_sources_for_map(map_id) -> tuple[HealingSourceFRLG, ...]:
    normalized_map = _map_id_value(map_id)
    return tuple(
        source for source in HealingSourceFRLG if _normalized_location(source.outdoor_location)[0] == normalized_map
    )


def healing_source_for_destination(destination) -> HealingSourceFRLG | None:
    normalized_destination = _normalized_location(destination)
    return next(
        (
            source
            for source in HealingSourceFRLG
            if _normalized_location(source.outdoor_location) == normalized_destination
        ),
        None,
    )
