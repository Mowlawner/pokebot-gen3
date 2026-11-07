"""Whether the party can carry captures on a map, species by species.

A fled first encounter is burned, and the capture planner only accepts a lead
whose chance of fainting over the whole capture sequence stays within a small
bound (3%). That is a matchup question, not just an HP question: a Lv7 Mudkip
cannot carry a Shroomish capture (Absorb is super effective on it) while a
Lv7 Zigzagoon can. Before an encounter objective, this module asks, for each
species in the map's wild table, whether some party member at full HP has a
capture plan within the planner's own bound, using the planner's own math.

The wild Pokémon's moves are not known in advance. It is modeled with its
standard moveset at the table's maximum level, maximum IVs and a helpful
nature (``wild_threat``), and always using its strongest move, as the planner
does. This is an estimate, not a promise about the live encounter.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from types import SimpleNamespace

from modules.battle_capture_planner import CaptureConfig, evaluate_capture_plans
from modules.battle_planner import (
    PlannerContext,
    PlannerMove,
    PlannerOpponentMove,
    RecoveryItem,
)
from modules.nuzlocke.wild_threat import _conservative_wild_stats, wild_moveset
from modules.trainer_readiness import _damage_range

DEFAULT_FAINT_BOUND = 0.03
DEFAULT_REQUIRED_FRACTION = 0.75
_BALLS = 5


def _catch_probability(hp: int, max_hp: int, rate: int) -> float:
    """The Gen III catch formula for a Poké Ball."""

    a = (3 * max_hp - 2 * hp) * rate / (3 * max_hp)
    if a >= 255:
        return 1.0
    b = 1048560 / math.sqrt(math.sqrt(16711680 / a))
    return (b / 65536) ** 4


@dataclass(frozen=True, slots=True)
class SpeciesCoverage:
    species: str
    level: int
    weight: int
    best_member: str | None
    faint_probability: float | None
    capture_probability: float | None
    covered: bool


@dataclass(frozen=True, slots=True)
class CaptureCoverage:
    species: tuple[SpeciesCoverage, ...]
    covered_fraction: float
    required_fraction: float

    @property
    def ready(self) -> bool:
        return self.covered_fraction >= self.required_fraction

    def describe(self) -> str:
        parts = []
        for item in self.species:
            if item.covered:
                parts.append(f"{item.species} Lv{item.level}: {item.best_member} ({item.faint_probability:.1%} faint)")
            elif item.best_member is None:
                parts.append(f"{item.species} Lv{item.level}: no estimate")
            else:
                parts.append(
                    f"{item.species} Lv{item.level}: best {item.best_member} still {item.faint_probability:.1%} faint"
                )
        return (
            f"{self.covered_fraction:.0%} of encounters coverable (need {self.required_fraction:.0%}); "
            + "; ".join(parts)
        )


def _only_ability_is_truant(species) -> bool:
    abilities = [getattr(a, 'name', a) for a in (getattr(species, 'abilities', ()) or ())]
    return bool(abilities) and all(name == 'Truant' for name in abilities)


def _member_name(member) -> str:
    return str(getattr(member, "nickname", None) or getattr(getattr(member, "species", None), "name", "member"))


def best_capture_faint(
    member, wild_species, wild_level: int, *, config: CaptureConfig | None = None, at_current_hp: bool = False
):
    """Return ``(faint, capture)`` of the member's safest plan against one wild species.

    Judged at full HP unless ``at_current_hp`` asks for its HP right now.
    """

    config = config or CaptureConfig()
    level = max(1, int(wild_level))
    wild_stats = _conservative_wild_stats(wild_species, level)
    wild = SimpleNamespace(
        species=wild_species, level=level, stats=wild_stats, types=wild_species.types, ability=None,
        current_hp=wild_stats.hp, total_hp=wild_stats.hp,
    )
    ours = SimpleNamespace(
        species=member.species, level=member.level, stats=member.stats, types=member.species.types,
        ability=getattr(member, "ability", None), current_hp=member.total_hp, total_hp=member.total_hp,
    )
    active_hp = int(member.current_hp) if at_current_hp else int(member.total_hp)
    best_hit = None
    for move in wild_moveset(wild_species, level):
        low, high, critical = _damage_range(move, wild, ours)
        if high <= 0:
            continue
        if best_hit is None or (critical, high) > (best_hit.critical_damage_max, best_hit.damage_max):
            best_hit = PlannerOpponentMove(
                move.name, int(low), int(high), accuracy=float(getattr(move, "accuracy", 1.0) or 1.0),
                critical_damage_max=int(critical),
            )
    if best_hit is None:
        # A wild Pokémon with no damaging move cannot make the lead faint.
        return 0.0, 1.0
    moves = []
    for index, learned in enumerate(getattr(member, "moves", ()) or ()):
        move = getattr(learned, "move", None)
        if move is None or not getattr(move, "base_power", 0):
            continue
        low, high, _ = _damage_range(move, ours, wild)
        if high > 0:
            moves.append(PlannerMove(index, move.name, int(low), int(high), accuracy=float(getattr(move, "accuracy", 1.0) or 1.0)))
    rate = int(getattr(wild_species, "catch_rate", 45))
    context = PlannerContext(
        active_name=_member_name(member), active_hp=active_hp, active_max_hp=int(member.total_hp),
        opponent_name=wild_species.name, opponent_hp=wild.total_hp, opponent_max_hp=wild.total_hp,
        moves=tuple(moves),
        items=(RecoveryItem(SimpleNamespace(name="Poke Ball"), _BALLS, 0, True),),
        opponent_moves=(best_hit,),
        active_speed=int(getattr(member.stats, "speed", 10)), opponent_speed=int(wild_stats.speed),
        is_wild=True, capture_target=True, capture_available=True, capture_ball_count=_BALLS,
        battle_objective="capture", campaign_owned=True, opponent_response_facts_complete=True,
        capture_probability_for_state=lambda state, item: _catch_probability(state.opponent_hp, wild.total_hp, rate),
        # A species whose only ability is Truant (Slakoth) acts every other turn.
        opponent_truant=_only_ability_is_truant(wild_species),
    )
    evaluated = evaluate_capture_plans(context, config)
    if evaluated is None:
        return None
    plans, _ = evaluated
    if not plans:
        return None
    best = min(plans, key=lambda plan: (plan.active_faint_probability, -plan.capture_probability))
    return best.active_faint_probability, best.capture_probability


def assess_capture_coverage(
    party,
    encounters,
    *,
    bound: float = DEFAULT_FAINT_BOUND,
    required_fraction: float = DEFAULT_REQUIRED_FRACTION,
    at_current_hp: bool = False,
) -> CaptureCoverage | None:
    """Rate each wild species in ``encounters`` by whether some member can carry its capture.

    ``None`` means there was nothing to assess (no table or no usable member),
    which callers must treat as unknown rather than ready.
    """

    members = [
        member for member in (party or ())
        if not getattr(member, "is_egg", False) and int(getattr(member, "current_hp", 0)) > 0
    ]
    if not members or not encounters:
        return None
    weights: dict[str, int] = {}
    levels: dict[str, int] = {}
    species_by_name: dict[str, object] = {}
    for encounter in encounters:
        name = encounter.species.name
        weights[name] = weights.get(name, 0) + int(getattr(encounter, "encounter_rate", 1) or 1)
        levels[name] = max(levels.get(name, 0), int(encounter.max_level))
        species_by_name[name] = encounter.species
    results: list[SpeciesCoverage] = []
    covered_weight = 0
    total_weight = sum(weights.values()) or 1
    for name in sorted(weights):
        best_member = None
        best_faint = None
        best_capture = None
        for member in members:
            try:
                outcome = best_capture_faint(
                    member, species_by_name[name], levels[name], at_current_hp=at_current_hp
                )
            except (AttributeError, KeyError, TypeError, ValueError, ZeroDivisionError):
                outcome = None
            if outcome is None:
                continue
            faint, capture = outcome
            if best_faint is None or (faint, -capture) < (best_faint, -(best_capture or 0.0)):
                best_member, best_faint, best_capture = _member_name(member), faint, capture
        covered = best_faint is not None and best_faint <= bound
        if covered:
            covered_weight += weights[name]
        results.append(SpeciesCoverage(name, levels[name], weights[name], best_member, best_faint, best_capture, covered))
    return CaptureCoverage(tuple(results), covered_weight / total_weight, required_fraction)


HEAL_GAIN_THRESHOLD = 0.10


def healing_would_help(now: CaptureCoverage | None, healed: CaptureCoverage | None) -> bool | None:
    """Whether healing raises the coverable share of the table by a meaningful amount.

    This is the exact-probability version of "the party is too hurt for this
    capture": it is True only when the same plan math says healing buys
    coverage, so a heal is never triggered for a member that is already as
    capable as it will get, nor skipped for one that is a single HP short of an
    arbitrary bar.
    """

    if now is None or healed is None:
        return None
    return healed.covered_fraction - now.covered_fraction >= HEAL_GAIN_THRESHOLD


__all__ = [
    "CaptureCoverage",
    "SpeciesCoverage",
    "assess_capture_coverage",
    "best_capture_faint",
    "healing_would_help",
]
