"""Kanto locations that sell ordinary Poké Balls (pret/pokefirered ``ce6406d8``; clerk scripts checked against the FireRed Rev 1 and LeafGreen Rev 0 ROMs).

Only ordinary Marts: the Celadon department store and the Cerulean bike shop are not listed (their clerks are not ordinary Poké Ball shops), and no Mart here is
assumed to stock anything: the live inventory stays the authority at execution time. Viridian's Mart is also where the parcel scene runs, which is a story
objective of its own and not a purchase.
"""

from __future__ import annotations

from enum import Enum

from modules.map_data import MapFRLG


class PokeballSourceFRLG(Enum):
    """Known Kanto Poké Ball purchase sources."""

    VIRIDIAN_POKEMART = (
        "pokemart:viridian",
        MapFRLG.VIRIDIAN_CITY,
        MapFRLG.VIRIDIAN_CITY_MART,
        ("ViridianCity_Mart_EventScript_Clerk",),
        "pokemart",
    )
    PEWTER_POKEMART = (
        "pokemart:pewter",
        MapFRLG.PEWTER_CITY,
        MapFRLG.PEWTER_CITY_MART,
        ("PewterCity_Mart_EventScript_Clerk",),
        "pokemart",
    )
    CERULEAN_POKEMART = (
        "pokemart:cerulean",
        MapFRLG.CERULEAN_CITY,
        MapFRLG.CERULEAN_CITY_MART,
        ("CeruleanCity_Mart_EventScript_Clerk",),
        "pokemart",
    )
    VERMILION_POKEMART = (
        "pokemart:vermilion",
        MapFRLG.VERMILION_CITY,
        MapFRLG.VERMILION_CITY_MART,
        ("VermilionCity_Mart_EventScript_Clerk",),
        "pokemart",
    )
    LAVENDER_POKEMART = (
        "pokemart:lavender",
        MapFRLG.LAVENDER_TOWN,
        MapFRLG.LAVENDER_TOWN_MART,
        ("LavenderTown_Mart_EventScript_Clerk",),
        "pokemart",
    )
    SAFFRON_POKEMART = (
        "pokemart:saffron",
        MapFRLG.SAFFRON_CITY,
        MapFRLG.SAFFRON_CITY_MART,
        ("SaffronCity_Mart_EventScript_Clerk",),
        "pokemart",
    )
    FUCHSIA_POKEMART = (
        "pokemart:fuchsia",
        MapFRLG.FUCHSIA_CITY,
        MapFRLG.FUCHSIA_CITY_MART,
        ("FuchsiaCity_Mart_EventScript_Clerk",),
        "pokemart",
    )
    CINNABAR_POKEMART = (
        "pokemart:cinnabar",
        MapFRLG.CINNABAR_ISLAND,
        MapFRLG.CINNABAR_ISLAND_MART,
        ("CinnabarIsland_Mart_EventScript_Clerk",),
        "pokemart",
    )

    @property
    def source_id(self) -> str:
        return self.value[0]

    @property
    def outdoor_map(self) -> MapFRLG:
        return self.value[1]

    @property
    def interior_map(self) -> MapFRLG:
        return self.value[2]

    @property
    def clerk_symbols(self) -> tuple[str, ...]:
        return self.value[3]

    @property
    def source_type(self) -> str:
        return self.value[4]

    @property
    def interaction_id(self) -> str:
        return "pokemart_clerk"


def pokeball_sources() -> tuple[PokeballSourceFRLG, ...]:
    return tuple(PokeballSourceFRLG)
