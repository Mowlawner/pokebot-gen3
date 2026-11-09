"""Areas claimed by Pokémon the player did not catch in a wild encounter.

The game stamps every Pokémon with the region-map section of the map it was received or caught on (its *met
location*), and a map header carries the same section id, so the game itself says which area a Pokémon belongs
to. With ``GiftEncounterPolicy.MET_LOCATION`` an owned Pokémon that is not one of the run's recorded wild
captures (a starter, a gift) claims the area its met location names. Nothing here knows any starter or map.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Iterable


class ClaimStatus(str, Enum):
    NONE = "none"
    CLAIMED = "claimed"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class GiftClaim:
    status: ClaimStatus
    holder: str | None = None
    reason: str = ""


def area_claim(
    area_met_location: str | None,
    owned: Iterable[Any] | None,
    recorded_wild_captures: Iterable[Any],
) -> GiftClaim:
    """Whether an owned, non-recorded-capture Pokémon was met in the area named ``area_met_location``.

    ``owned`` are snapshot-like objects (``identity``, ``met_location``, ``species``, ``nickname``). ``None``
    for ``owned`` or an unknown area name is reported as ``UNKNOWN``, never as "no claim".
    """

    if not area_met_location:
        return GiftClaim(ClaimStatus.UNKNOWN, None, "the area's met-location name is unavailable")
    if owned is None:
        return GiftClaim(ClaimStatus.UNKNOWN, None, "owned Pokémon are not observable yet")
    recorded = {identity for identity in recorded_wild_captures if identity is not None}
    for pokemon in owned:
        identity = getattr(pokemon, "identity", None)
        if identity is None or identity in recorded:
            continue
        met = getattr(pokemon, "met_location", None)
        if met is None:
            return GiftClaim(ClaimStatus.UNKNOWN, None, "an owned Pokémon's met location is unreadable")
        if met == area_met_location:
            name = getattr(pokemon, "nickname", None) or getattr(pokemon, "species", "Pokémon")
            return GiftClaim(
                ClaimStatus.CLAIMED,
                str(name),
                f"{name} ({getattr(pokemon, 'species', '?')}) was met at {met!r} and is not a recorded wild capture",
            )
    return GiftClaim(ClaimStatus.NONE)


__all__ = ["ClaimStatus", "GiftClaim", "area_claim"]
