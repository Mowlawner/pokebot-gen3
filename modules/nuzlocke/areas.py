"""Encounter areas: the game's own region-map sections, not single maps.

The one-encounter-per-area rule counts an *area*, and the game decides what an area is: every map header carries a
region-map section id (the same id the game stamps as the met location of anything caught or received there). A
multi-floor dungeon is one section: Mt. Moon's 1F, B1F and B2F are one area, as are Granite Cave's floors, Rock Tunnel's,
Seafoam's and the Safari Zone's zones. Keying encounters by map let the bot take a first encounter on every floor
(validation round 16, FireRed: Zubat on 1F, Paras on B1F, Geodude on B2F).

``area_of(location)`` returns the area's key: the lowest-numbered map in the section that has wild encounters, so the key is
always a map the bot can hunt on. A map with no wild encounters, or one whose section cannot be read (no ROM, or a
fixture), is its own area. Nothing here knows any map or game by name; the ROM supplies the grouping.

House rule: ``safari_zone_single_area`` (default on) keeps the whole Safari Zone one area, as its section already makes it;
switched off, each Safari zone is its own area (``configure``).
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Callable, Iterator

Location = tuple[int, int]

_safari_zone_single_area = True
_override: Callable[[Location], Location] | None = None
_index_cache: dict[tuple, dict[Location, Location]] = {}


def configure(*, safari_zone_single_area: bool = True) -> None:
    """Set the house rules that change how areas are grouped."""

    global _safari_zone_single_area
    _safari_zone_single_area = bool(safari_zone_single_area)


@contextmanager
def area_resolver(resolver: Callable[[Location], Location] | None) -> Iterator[None]:
    """Replace the ROM lookup with ``resolver`` (a fixture or test); ``None`` restores it."""

    global _override
    previous = _override
    _override = resolver
    try:
        yield
    finally:
        _override = previous


def section_of(location: Location) -> int | None:
    """The region-map section id of a map (what the game stamps as the met location), or ``None`` when it cannot be read."""

    try:
        from modules.map import get_map_data

        return int(get_map_data(tuple(location), (0, 0)).region_map_section_id)
    except (AttributeError, ImportError, IndexError, KeyError, RuntimeError, TypeError, ValueError):
        return None


def section_name(location: Location) -> str | None:
    """The met-location name of a map's section (``gift_claims`` compares this with a Pokémon's met location)."""

    index = section_of(location)
    if index is None:
        return None
    try:
        from modules.pokemon import LOCATION_MAP

        return LOCATION_MAP[index] if index < len(LOCATION_MAP) else None
    except (ImportError, IndexError, TypeError):
        return None


def _build_index() -> dict[Location, Location]:
    from modules.map import get_maps_with_wild_encounters

    groups: dict[object, list[Location]] = {}
    for location in get_maps_with_wild_encounters():
        section = section_of(location)
        if section is None:
            continue
        name = section_name(location)
        split_safari = name == "Safari Zone" and not _safari_zone_single_area
        groups.setdefault((section, location) if split_safari else section, []).append(tuple(location))
    return {location: min(members) for members in groups.values() for location in members}


def _index() -> dict[Location, Location]:
    from modules.context import context

    try:
        key = (getattr(context.rom, "id", None), _safari_zone_single_area)
    except AttributeError:
        return {}
    if key[0] is None:
        return {}
    cached = _index_cache.get(key)
    if cached is None:
        try:
            cached = _build_index()
        except (AttributeError, ImportError, IndexError, KeyError, RuntimeError, TypeError, ValueError):
            return {}  # not cached: a ROM that is not readable yet may be later
        _index_cache[key] = cached
    return cached


def area_of(location: Location | None) -> Location | None:
    """The key of the area ``location`` belongs to (see the module docstring); ``None`` stays ``None``."""

    if location is None:
        return None
    location = tuple(getattr(location, "value", location))
    if _override is not None:
        return tuple(_override(location))
    return _index().get(location, location)


def clear_cache() -> None:
    _index_cache.clear()


__all__ = ["area_of", "area_resolver", "clear_cache", "configure", "section_name", "section_of"]
