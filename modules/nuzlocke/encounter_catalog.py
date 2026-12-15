"""World-owned encounter opportunity catalog.

The ROM supplies existence; the Nuzlocke projection supplies campaign state.
"""

from dataclasses import dataclass
from functools import lru_cache

from modules.context import context
from modules.map import get_map_all_tiles, get_map_data, get_maps_with_wild_encounters
from modules.map import get_wild_encounters_for_map

from .areas import area_of
from .campaign_state import CampaignState
from .capture_policy import EncounterCandidate, EncounterMethod


@dataclass(frozen=True, slots=True)
class EncounterOpportunity:
    """World encounter location overlaid with observed Nuzlocke state."""

    location: tuple[int, int]
    observed: bool
    consumed: bool
    eligible: bool


_world_encounter_locations_cache: dict[tuple[int, str], tuple[tuple[int, int], ...]] = {}


# Encounter acquisition is intentionally conservative while the campaign
# runtime only has a land-encounter executor.  The ROM catalog remains broad;
# this boundary controls which methods may be mounted by campaign planning.
CAMPAIGN_EXECUTABLE_ENCOUNTER_METHODS = frozenset({EncounterMethod.LAND})


_LAND_TILE_CACHE_FILE = "land_encounter_tiles.json"
_land_tile_disk_cache: dict | None = None


def _land_tile_cache_path():
    """The per-profile file holding this ROM's answers, or ``None`` outside a live profile."""

    try:
        return context.profile.path / _LAND_TILE_CACHE_FILE
    except (AttributeError, TypeError):
        return None


def _land_tile_cache_key(location: tuple[int, int]) -> str:
    return f"{getattr(getattr(context, 'rom', None), 'id', None)}:{location[0]}:{location[1]}"


def _load_land_tile_disk_cache() -> dict:
    global _land_tile_disk_cache
    if _land_tile_disk_cache is None:
        _land_tile_disk_cache = {}
        path = _land_tile_cache_path()
        if path is not None and path.exists():
            try:
                import json

                loaded = json.loads(path.read_text())
                if isinstance(loaded, dict):
                    _land_tile_disk_cache = {key: bool(value) for key, value in loaded.items()}
            except (OSError, ValueError):
                _land_tile_disk_cache = {}
    return _land_tile_disk_cache


_land_tile_last_write = 0.0
_land_tile_flush_registered = False
_LAND_TILE_WRITE_INTERVAL_SECONDS = 20.0


def _flush_land_tile_cache() -> None:
    path = _land_tile_cache_path()
    if path is None or _land_tile_disk_cache is None:
        return
    try:
        import json

        path.write_text(json.dumps(_land_tile_disk_cache, sort_keys=True))
    except OSError:
        pass  # a cache that cannot be written only costs the scan again next run


def _remember_land_tile_answer(location: tuple[int, int], answer: bool) -> None:
    """Record one answer; the file is rewritten at most every 20 s and at exit.

    Writing the whole file after every map was itself a frame stall (0.9 s in run 36).
    """

    global _land_tile_last_write, _land_tile_flush_registered
    import time

    cache = _load_land_tile_disk_cache()
    cache[_land_tile_cache_key(location)] = answer
    if not _land_tile_flush_registered:
        import atexit

        atexit.register(_flush_land_tile_cache)
        _land_tile_flush_registered = True
    now = time.monotonic()
    if now - _land_tile_last_write >= _LAND_TILE_WRITE_INTERVAL_SECONDS:
        _land_tile_last_write = now
        _flush_land_tile_cache()


@lru_cache(maxsize=512)
def _land_encounter_tiles_available(location: tuple[int, int]) -> bool:
    """Return whether the ROM map exposes a tile for the land executor.

    The answer is a ROM constant, but computing it builds a ``MapLocation`` for every tile of the map through
    emulator reads (0.5 to 1 s of frame time per map; run 35's stall sampler caught the first scan inside
    ``available_campaign_tasks``). Answers are kept per profile on disk so only the first run pays for each map.
    """

    disk = _load_land_tile_disk_cache()
    key = _land_tile_cache_key(location)
    if key in disk:
        return disk[key]
    try:
        map_data = get_map_data(location, (0, 0))
        answer = any(tile.has_encounters for tile in get_map_all_tiles(map_data))
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        # Offline fixtures can provide encounter tables without a tile map.
        # Preserve their catalog behavior; live profiles have this metadata.
        return True
    _remember_land_tile_answer(location, answer)
    return answer


def _party_has_move(state: CampaignState, move_name: str) -> bool:
    """Return whether an observed party member knows a field move."""

    if not state.party.is_known:
        return False
    return any(
        not getattr(member, "egg", getattr(member, "is_egg", False))
        and any(getattr(move, "name", None) == move_name for move in member.moves)
        for member in state.party.value or ()
    )


def _badge_is_observed(state: CampaignState, badge_name: str) -> bool:
    """Return whether an observed badge flag is set."""

    badge = state.has_badge(badge_name)
    return badge.is_known and badge.value is True


def available_encounter_methods(state: CampaignState) -> frozenset[EncounterMethod]:
    """Return methods the current save can perform in principle.

    This is deliberately separate from the campaign executor support set. A
    Surf-capable save should remain visible to future catalog consumers even
    while the campaign encounter executor supports land only.
    """

    methods = {EncounterMethod.LAND}
    if _badge_is_observed(state, "BADGE05_GET") and _party_has_move(state, "Surf"):
        methods.add(EncounterMethod.SURF)
    if _badge_is_observed(state, "BADGE03_GET") and _party_has_move(state, "Rock Smash"):
        methods.add(EncounterMethod.ROCK_SMASH)

    if state.inventory.is_known:
        for item_name, method in (
            ("Old Rod", EncounterMethod.FISHING_OLD_ROD),
            ("Good Rod", EncounterMethod.FISHING_GOOD_ROD),
            ("Super Rod", EncounterMethod.FISHING_SUPER_ROD),
        ):
            if state.item_quantity(item_name).value > 0:
                methods.add(method)
    return frozenset(methods)


def campaign_encounter_methods(state: CampaignState) -> frozenset[EncounterMethod]:
    """Return methods that are both save-usable and campaign-executable."""

    return available_encounter_methods(state) & CAMPAIGN_EXECUTABLE_ENCOUNTER_METHODS


def _world_encounter_locations() -> tuple[tuple[int, int], ...]:
    """Return the static encounter-map catalog for the active ROM."""

    game_key = (id(context.rom), context.rom.id)
    locations = _world_encounter_locations_cache.get(game_key)
    if locations is None:
        locations = get_maps_with_wild_encounters()
        _world_encounter_locations_cache[game_key] = locations
    return locations


def _encounter_projection_signature(state: CampaignState) -> tuple[object, tuple[tuple[object, ...], ...]]:
    """Return only encounter facts that affect opportunity eligibility."""

    if not state.encounters.is_known:
        return (state.encounters.status.value, ())
    records = tuple(
        sorted(
            (
                encounter.location,
                encounter.status,
                encounter.eligible,
            )
            for encounter in state.encounters.value or ()
        )
    )
    return (state.encounters.status.value, records)


@lru_cache(maxsize=32)
def _cached_encounter_opportunities(
    world_locations: tuple[tuple[int, int], ...],
    encounter_signature: tuple[object, tuple[tuple[object, ...], ...]],
) -> tuple[EncounterOpportunity, ...]:
    """Overlay one immutable encounter projection onto the static catalog."""

    status, records = encounter_signature
    # Repeat battles are retained as ineligible history, but they do not
    # consume an area's still-open legal encounter. Reduce by location using
    # the eligible first-encounter record only. This also prevents a later
    # ineligible history row from overwriting an earlier captured/lost result.
    observed: dict[tuple[int, int], tuple[bool, bool, bool]] = {}
    for location, encounter_status, eligible in records:
        previous = observed.get(location)
        if previous is None:
            observed[location] = (True, encounter_status != "none", bool(eligible))
            continue
        observed[location] = (
            True,
            previous[1] if previous[2] else encounter_status != "none",
            previous[2] or bool(eligible),
        )
    result = []
    # One opportunity per area: a sibling floor of a multi-floor area (Mt. Moon's B1F and B2F) is not a second encounter, so only the area's key
    # map is offered, and the area's record (kept under that key) decides whether it is consumed.
    for location in sorted({area_of(item) for item in world_locations}):
        record = observed.get(location)
        if status != "known" or record is None:
            result.append(EncounterOpportunity(location, False, False, True))
            continue
        was_observed, consumed, has_eligible_record = record
        result.append(
            EncounterOpportunity(
                location,
                was_observed,
                consumed if has_eligible_record else False,
                True,
            )
        )
    return tuple(result)


def encounter_candidates_for_location(
    location: tuple[int, int],
    *,
    pending: bool = True,
    reachable: bool = True,
    available_methods: frozenset[EncounterMethod] | None = None,
) -> tuple[EncounterCandidate, ...]:
    """Convert ROM encounter tables into policy candidates for one area.

    The returned candidates describe possible species, not a guaranteed
    result. Legality and route reachability remain inputs from the caller.
    When ``available_methods`` is supplied, tables requiring unavailable
    capabilities are omitted; the unfiltered catalog remains available for
    future-capability planning.
    """

    encounters = get_wild_encounters_for_map(*location)
    if encounters is None:
        return ()
    tables = (
        (EncounterMethod.LAND, encounters.land_encounters),
        (EncounterMethod.SURF, encounters.surf_encounters),
        (EncounterMethod.ROCK_SMASH, encounters.rock_smash_encounters),
        (EncounterMethod.FISHING_OLD_ROD, encounters.old_rod_encounters),
        (EncounterMethod.FISHING_GOOD_ROD, encounters.good_rod_encounters),
        (EncounterMethod.FISHING_SUPER_ROD, encounters.super_rod_encounters),
    )
    result = []
    for method, entries in tables:
        method_is_available = (
            available_methods is None
            or method in available_methods
            or (
                method
                in {
                    EncounterMethod.FISHING_OLD_ROD,
                    EncounterMethod.FISHING_GOOD_ROD,
                    EncounterMethod.FISHING_SUPER_ROD,
                }
                and EncounterMethod.FISHING in available_methods
            )
        )
        if not entries or not method_is_available:
            continue
        if method is EncounterMethod.LAND and not _land_encounter_tiles_available(location):
            continue
        species = tuple(dict.fromkeys(entry.species.name for entry in entries))
        types = tuple(dict.fromkeys(type_.name.lower() for entry in entries for type_ in entry.species.types))
        species_rates_by_name: dict[str, float] = {}
        species_types: dict[str, tuple[str, ...]] = {}
        for entry in entries:
            name = entry.species.name
            species_rates_by_name[name] = species_rates_by_name.get(name, 0.0) + float(entry.encounter_rate)
            species_types[name] = tuple(type_.name.lower() for type_ in entry.species.types)
        result.append(
            EncounterCandidate(
                location,
                method,
                species,
                types,
                reachable=reachable,
                pending=pending,
                species_rates=tuple(species_rates_by_name.items()),
                species_types=tuple(species_types.items()),
                min_level=min((int(entry.min_level) for entry in entries), default=None),
                max_level=max((int(entry.max_level) for entry in entries), default=None),
            )
        )
    return tuple(result)


def encounter_opportunities(
    state: CampaignState,
    locations: tuple[tuple[int, int], ...] | None = None,
) -> tuple[EncounterOpportunity, ...]:
    """Overlay observed Nuzlocke facts on the authoritative world catalog."""
    world_locations = _world_encounter_locations() if locations is None else tuple(locations)
    return _cached_encounter_opportunities(world_locations, _encounter_projection_signature(state))
