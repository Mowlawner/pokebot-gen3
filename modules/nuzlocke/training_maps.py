"""Choose a training map from encounter tables when the planned one is unsafe.

Preparation trains on the mandatory trainer's own map. When the member being
trained cannot survive that map's wild table even at full HP, healing cannot
help (`TrainingMapUnsafe`). This module ranks nearby maps that have land
encounters by what they offer the member. A map qualifies when the member can survive it at full HP, or when a healthy
partner could lead and finish there while the member rotates in and out (docs/trainee-rotation-design.md).
Qualifying maps are ranked by experience per unit of route cost, so a nearby map competes with a richer
distant one; expected experience and then route cost break ties.

Trainer sight lines are not judged here. The route to the chosen map is still
mounted with `TrainerMode.AVOID`, so a map behind a trainer fails there and
the next option is tried.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from types import SimpleNamespace
from typing import Callable, Iterable

from modules.nuzlocke.exposure_safety import MAX_ROTATION_HAZARD_FRACTION, TrainingMode, assess_training_line
from modules.nuzlocke.training_independence import assess_trainee
from modules.nuzlocke.wild_threat import assess_training_health, land_encounters_for_map  # noqa: F401

# Static route-cost horizon for alternative maps. Training far from the
# trainer is not "nearby"; the selector never goes beyond this.
DEFAULT_MAX_ROUTE_COST = 160
MAX_OPTIONS_TRIED = 3
# Route cost is a proxy for the time spent getting there. The baseline keeps a map that is right here from
# scoring infinitely well: score = expected_exp / (route_cost + baseline).
ROUTE_COST_BASELINE = 40
# Trainers on a map are a one-off supply of experience, a wild table a repeatable one. A map's undefeated trainers count toward its score as if their
# total were this many extra average wild wins (inferred tuning, not a measured figure): enough that a forest of trainers beats bare grass nearby, not
# enough to make a long detour for one Bug Catcher.
TRAINER_EXP_WILD_EQUIVALENT_WINS = 10
# A trainer whose top level is more than this above the trainee is not counted as supply: the fight is not one the trainee should be planned into.
TRAINER_EXP_LEVEL_MARGIN = 4
# Gen 3 gives 1.5x experience for a trainer's Pokémon.
TRAINER_EXP_MULTIPLIER = 1.5


@dataclass(frozen=True, slots=True)
class TrainingMapOption:
    map_id: tuple[int, int]
    route_cost: int
    expected_exp: float
    worst_hit: int
    reason: str
    # True when only a partner can survive this map; the trainee participates by rotating in and out.
    partner_led: bool = False
    # Share (by encounter rate) of the table whose species could punish or block the trainee's swap-out, judged
    # before any of them is on the field (Pursuit, Arena Trap, Shadow Tag, Magnet Pull).
    swap_hazard_fraction: float = 0.0
    # True when the trainee survives this map but cannot finish most of its fights: viable, ranked after every efficient option.
    finish_limited: bool = False
    # Experience one pass over the map's undefeated, level-appropriate trainers awards a lone participant (0 when none or unknown).
    trainer_exp: float = 0.0

    @property
    def score(self) -> float:
        supply = self.expected_exp + self.trainer_exp / TRAINER_EXP_WILD_EQUIVALENT_WINS
        base = supply / (self.route_cost + ROUTE_COST_BASELINE)
        # A partner-led map only pays the trainee when it can rotate, so hazardous encounters discount it.
        return base * (1.0 - self.swap_hazard_fraction) if self.partner_led else base


def expected_wild_exp(encounters) -> float:
    """Average Gen 3 EXP of one wild win, weighted by encounter rate."""

    total_rate = 0
    total = 0.0
    for encounter in encounters or ():
        rate = int(getattr(encounter, "encounter_rate", 0) or 0)
        yield_ = int(getattr(encounter.species, "base_experience_yield", 0) or 0)
        level = (int(encounter.min_level) + int(encounter.max_level)) / 2
        total += rate * (yield_ * level / 7)
        total_rate += rate
    return total / total_rate if total_rate else 0.0


def trainer_exp_supply(
    map_id, trainee_level: int, checkpoints_for_map: Callable | None = None, species_by_name: Callable | None = None
) -> float:
    """Experience a lone participant earns from the undefeated trainers on ``map_id`` (ROM static templates), 0.0 when none can be read.

    Each party member is worth ``base_experience_yield * level * 1.5 / 7``. A trainer whose top level is more than ``TRAINER_EXP_LEVEL_MARGIN`` above
    the trainee is left out. Unknown rosters contribute nothing: an unreadable trainer is never counted as supply.
    """

    try:
        if checkpoints_for_map is None:
            from modules.trainer_checkpoints import trainer_checkpoints_for_map as checkpoints_for_map
        if species_by_name is None:
            from modules.pokemon import get_species_by_name as species_by_name
        checkpoints = tuple(checkpoints_for_map(map_id) or ())
    except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        return 0.0
    total = 0.0
    for checkpoint in checkpoints:
        party = tuple(getattr(checkpoint, "party", ()) or ())
        if not party or getattr(checkpoint, "gym_trainer", False):
            continue
        if max(int(member.level) for member in party) > int(trainee_level) + TRAINER_EXP_LEVEL_MARGIN:
            continue
        try:
            total += sum(
                int(getattr(species_by_name(member.species), "base_experience_yield", 0) or 0)
                * int(member.level)
                * TRAINER_EXP_MULTIPLIER
                / 7
                for member in party
            )
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
            continue
    return total


def largest_wild_exp(encounters) -> int:
    """The most experience one wild win on ``encounters`` can award a lone participant (the highest-level, highest-yield species).

    A cap guard must hold for the worst fight the table can offer, not the average, or a member 20 EXP under the cap is sent into a
    fight worth 58.
    """

    best = 0.0
    for encounter in encounters or ():
        yield_ = int(getattr(encounter.species, "base_experience_yield", 0) or 0)
        best = max(best, yield_ * int(encounter.max_level) / 7)
    return int(best) + 1


def _full_hp(pokemon):
    return SimpleNamespace(
        species=pokemon.species,
        level=pokemon.level,
        stats=pokemon.stats,
        ability=getattr(pokemon, "ability", None),
        nickname=getattr(pokemon, "nickname", None),
        current_hp=pokemon.total_hp,
        total_hp=pokemon.total_hp,
        **({"moves": pokemon.moves} if hasattr(pokemon, "moves") else {}),
    )


# A partner-led map whose table is mostly swap-hazard species gives the trainee no experience; drop it.
MAX_PARTNER_LED_HAZARD_FRACTION = MAX_ROTATION_HAZARD_FRACTION


def swap_hazard_fraction(trainee, encounters) -> float:
    """Encounter-rate share of ``encounters`` that could punish or block ``trainee`` swapping out."""

    from modules.battle_rotation_hazards import species_swap_out_hazards

    total = 0
    hazardous = 0
    for encounter in encounters or ():
        rate = int(getattr(encounter, "encounter_rate", 0) or 0)
        total += rate
        try:
            hazards = species_swap_out_hazards(
                encounter.species,
                int(encounter.max_level),
                leaving_types=getattr(getattr(trainee, "species", None), "types", ()),
                leaving_ability=getattr(getattr(trainee, "ability", None), "name", None),
            )
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
            continue
        if hazards.blocks_swap_out:
            hazardous += rate
    return hazardous / total if total else 0.0


def rank_training_maps(
    trainee,
    candidates: Iterable[tuple[tuple[int, int], int, tuple]],
    *,
    exclude: Iterable[tuple[int, int]] = (),
    partners: Iterable = (),
    trainer_exp_for: Callable | None = None,
) -> tuple[TrainingMapOption, ...]:
    """Rank ``(map_id, route_cost, encounters)`` options for ``trainee``.

    ``trainer_exp_for(map_id, trainee_level)`` supplies the experience of a map's trainers (default: the ROM static templates, :func:`trainer_exp_supply`).

    ``partners`` are the other living members. A map the trainee cannot survive still qualifies when a partner can
    survive it at full HP: the partner leads and finishes, and the trainee rotates in only before the foe acts.
    """

    excluded = set(exclude)
    trainer_exp_for = trainer_exp_for or trainer_exp_supply
    healthy = _full_hp(trainee)
    healthy_partners = [_full_hp(partner) for partner in partners or ()]
    options: list[TrainingMapOption] = []
    for map_id, route_cost, encounters in candidates:
        if map_id in excluded or not encounters:
            continue
        # A member is viable on a map only when it can FINISH most of its fights there, not merely survive them (``training_independence``):
        # the live training decision flees the rest, so a survive-only map is a map where the trainee earns almost nothing.
        hazard = swap_hazard_fraction(trainee, encounters)
        line = assess_training_line(healthy, healthy_partners, encounters, swap_hazard_fraction=hazard)
        if line.mode is TrainingMode.UNSAFE:
            continue
        partner_led = line.mode is TrainingMode.ROTATION
        assessment = line.exposed
        floor = assessment.floor
        options.append(
            TrainingMapOption(
                map_id=map_id,
                route_cost=int(route_cost),
                expected_exp=expected_wild_exp(encounters),
                worst_hit=(floor - 1) if floor is not None else 0,
                reason=("partner-led: " if partner_led else "") + assessment.reason,
                partner_led=partner_led,
                swap_hazard_fraction=hazard,
                finish_limited=not line.efficient,
                trainer_exp=float(trainer_exp_for(map_id, int(getattr(trainee, "level", 0) or 0)) or 0.0),
            )
        )
    options.sort(
        key=lambda option: (
            option.finish_limited,
            -option.score,
            -option.expected_exp,
            option.route_cost,
            option.map_id,
        )
    )
    return tuple(options)


def has_encounter_tiles(map_id: tuple[int, int]) -> bool:
    """Whether the map has at least one walkable tile that can trigger a wild encounter.

    An encounter table alone is not enough: a map can list land encounters
    without any grass the bot can stand on (live run 15 picked such a map and
    the preparation failed with "no land encounter tile is available").
    """

    from modules.map import get_map_all_tiles, get_map_data

    key = tuple(map_id) if isinstance(map_id, (tuple, list)) else map_id
    cached = _encounter_tiles_cache.get(key)
    if cached is not None:
        return cached
    try:
        result = any(tile.has_encounters for tile in get_map_all_tiles(get_map_data(map_id, (0, 0))))
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        return False  # not remembered: a map that could not be read now may be readable later
    # Whether a map has an encounter tile is fixed ROM data; reading every tile of every nearby map took 0.8-1.7 s on the frame
    # thread each time the planner listed training maps (supervised runs 8 and 10).
    _encounter_tiles_cache[key] = result
    return result


_encounter_tiles_cache: dict = {}


def clear_encounter_tiles_cache() -> None:
    _encounter_tiles_cache.clear()


def nearby_encounter_maps(
    from_map: tuple[int, int],
    *,
    max_route_cost: int = DEFAULT_MAX_ROUTE_COST,
    graph=None,
    encounters_for: Callable = land_encounters_for_map,
    walkable_check: Callable | None = None,
    reachable_check: Callable | None = None,
    include_origin: bool = False,
) -> tuple[tuple[tuple[int, int], int, tuple], ...]:
    """Maps reachable from ``from_map`` within ``max_route_cost`` that have land encounters.

    ``include_origin`` also offers ``from_map`` itself (at cost 0): for the map the bot is standing on, not for the objective's own map.

    ``walkable_check`` (default :func:`has_encounter_tiles`) drops maps whose
    encounter table has no tile the bot can actually train on.
    ``reachable_check`` drops maps the campaign cannot execute a route to right
    now (a story gate, or an uncleared mandatory trainer on the way). The ROM
    graph alone offers them: run 24 chose Petalburg Woods for a Lv5 Torchic
    that was still west-blocked at Oldale and walked into the gate forever.
    """

    if walkable_check is None:
        walkable_check = has_encounter_tiles

    if graph is None:
        from modules.world_navigation import get_world_map_graph

        graph = get_world_map_graph()
    found = []
    for map_id, cost in graph.map_costs(from_map):
        if (map_id == from_map and not include_origin) or cost > max_route_cost:
            continue
        encounters = tuple(encounters_for(map_id) or ())
        if not encounters or not walkable_check(map_id):
            continue
        if reachable_check is not None and not reachable_check(map_id):
            continue
        found.append((map_id, int(cost), encounters))
    return tuple(found)


def nearby_encounter_maps_from(
    origins: Iterable[tuple[int, int]],
    *,
    include_origin_of: Iterable[tuple[int, int]] = (),
    **keywords,
) -> tuple[tuple[tuple[int, int], int, tuple], ...]:
    """Training-map candidates near SEVERAL places: the objective's map and where the bot stands now.

    A weak member's easier map (Route 101 for a Lv3 Wingull) is often nowhere near the objective (Petalburg Woods) but right where the bot is.
    A map found from more than one origin keeps its lowest route cost (closest to either end); ``include_origin_of`` lists origins whose own
    map is also a candidate (the one the bot is on).
    """

    include = set(include_origin_of)
    merged: dict = {}
    for origin in dict.fromkeys(origins):
        if origin is None:
            continue
        for map_id, cost, table in nearby_encounter_maps(origin, include_origin=origin in include, **keywords):
            if map_id not in merged or cost < merged[map_id][0]:
                merged[map_id] = (cost, table)
    return tuple((map_id, cost, table) for map_id, (cost, table) in merged.items())


def choose_training_map_options(
    trainee,
    from_map: tuple[int, int],
    *,
    exclude: Iterable[tuple[int, int]] = (),
    max_route_cost: int = DEFAULT_MAX_ROUTE_COST,
    graph=None,
    encounters_for: Callable = land_encounters_for_map,
    walkable_check: Callable | None = None,
    reachable_check: Callable | None = None,
    partners: Iterable = (),
    also_from: Iterable[tuple[int, int]] = (),
) -> tuple[TrainingMapOption, ...]:
    """Ranked training maps near ``from_map`` and near every map in ``also_from`` (where the bot stands; its own map counts too)."""

    also = tuple(also_from or ())
    return rank_training_maps(
        trainee,
        nearby_encounter_maps_from(
            (from_map, *also),
            include_origin_of=also,
            max_route_cost=max_route_cost,
            graph=graph,
            encounters_for=encounters_for,
            walkable_check=walkable_check,
            reachable_check=reachable_check,
        ),
        exclude=exclude,
        partners=partners,
    )[:MAX_OPTIONS_TRIED]


def choose_approach_training_map(
    trainee,
    training_map: tuple[int, int],
    route_maps: Iterable[tuple[int, int]],
    route_costs: dict,
    *,
    partners: Iterable = (),
    encounters_for: Callable = land_encounters_for_map,
    walkable_check: Callable | None = None,
    reachable_check: Callable | None = None,
) -> TrainingMapOption | None:
    """Train on a map the bot already walks through to reach ``training_map`` when it scores at least as well.

    ``route_maps`` is the ROM-backed corridor from the current map to ``training_map``. Every map on it that has
    land encounters, standing room on encounter tiles, a safe table for the trainee (or a partner), and that the
    campaign can execute a route to competes with ``training_map`` itself under the same
    experience-per-route-cost score, so proximity wins when the richer map is not worth the walk. Returns the
    winning option when it is *not* ``training_map``, else ``None`` (keep the planned map).
    """

    if walkable_check is None:
        walkable_check = has_encounter_tiles
    candidates = []
    for map_id in dict.fromkeys(route_maps or ()):
        encounters = tuple(encounters_for(map_id) or ())
        if not encounters:
            continue
        if map_id != training_map:
            if not walkable_check(map_id):
                continue
            if reachable_check is not None and not reachable_check(map_id):
                continue
        candidates.append((map_id, int(route_costs.get(map_id, 0)), encounters))
    ranked = rank_training_maps(trainee, candidates, partners=partners)
    if not ranked or ranked[0].map_id == training_map:
        return None
    return ranked[0]


__all__ = [
    "TrainingMapOption",
    "choose_approach_training_map",
    "choose_training_map_options",
    "expected_wild_exp",
    "nearby_encounter_maps",
    "nearby_encounter_maps_from",
    "rank_training_maps",
]
