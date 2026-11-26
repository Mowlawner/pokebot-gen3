"""Does the party materially benefit from a Pokémon Center visit, given the road ahead?

Opportunistic healing has two independent questions:

1. Is a Center near, or on the way?  (The recovery worker answers that with distances.)
2. Would the party benefit enough?  This module answers the second, as a pure function.

Benefit has two parts that are measured differently on purpose:

* **HP** is a fraction: missing HP across the usable party over its maximum.  HP does not correspond to a number of turns.
* **PP** is an absolute count of damaging-move uses.  Each PP point is exactly one more use of that move, so a member with
  three uses left on every damaging move is short of ammunition whatever its percentage says.

How much benefit is "enough" scales with the difficulty of the road ahead: an easy road (Route 102) tolerates a half-empty party
while a long, dangerous one (Route 119) asks for a top-up at the first chance.  Difficulty is derived from observed facts (the
wild table's level pressure on the party, trainers on the route, route length), never from a list of routes.

Unknown facts are never guessed: a missing PP figure contributes nothing, and a missing difficulty is a middle road.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

# Benefit thresholds at the two ends of the difficulty scale (0 = trivial road, 1 = long and dangerous).
HP_FRACTION_EASY = 0.35
HP_FRACTION_HARD = 0.10
# Absolute damaging-move uses the party may be short of before a visit is worth it.
PP_SHORTFALL_EASY = 12
PP_SHORTFALL_HARD = 4
# Damaging-move uses a member should carry onto the road, per member.
PP_REQUIRED_EASY = 8
PP_REQUIRED_HARD = 24
# A member this hurt is a benefit on its own.
WORST_MEMBER_RATIO = 0.5
# Route length (movement cost) at which the length term reaches one half.
ROUTE_LENGTH_HALF_POINT = 120.0
DEFAULT_DIFFICULTY = 0.5


def _lerp(easy: float, hard: float, difficulty: float) -> float:
    difficulty = min(1.0, max(0.0, difficulty))
    return easy + (hard - easy) * difficulty


@dataclass(frozen=True, slots=True)
class MemberSupplies:
    """The health and ammunition of one usable party member."""

    hp: int
    max_hp: int
    # Remaining and maximum uses summed over the member's damaging moves; ``None`` when PP was not observed.
    damaging_pp: int | None = None
    damaging_pp_max: int | None = None


def damaging_pp(pokemon) -> tuple[int | None, int | None]:
    """Remaining and maximum uses over a party member's damaging moves, or ``(None, None)`` when unreadable."""

    try:
        remaining = maximum = 0
        for learned in pokemon.moves:
            if learned is None or getattr(learned.move, "base_power", 0) <= 0:
                continue
            remaining += max(0, int(learned.pp))
            maximum += max(0, int(learned.total_pp))
        return remaining, maximum
    except (AttributeError, TypeError, ValueError, IndexError, RuntimeError):
        return None, None


def supplies_from_resources(party) -> list[MemberSupplies]:
    """``MemberSupplies`` for the usable members of ``PartyResource``-like records (hp, max_hp, optional PP)."""

    return [
        MemberSupplies(
            member.current_hp,
            member.max_hp,
            getattr(member, "damaging_pp", None),
            getattr(member, "damaging_pp_max", None),
        )
        for member in party
        if not getattr(member, "fainted", False) and member.current_hp > 0 and member.max_hp > 0
    ]


def supplies_from_pokemon(party) -> list[MemberSupplies]:
    """``MemberSupplies`` for the living members of a live party."""

    return [
        MemberSupplies(pokemon.current_hp, pokemon.total_hp, *damaging_pp(pokemon))
        for pokemon in party
        if not getattr(pokemon, "is_egg", False) and pokemon.current_hp > 0 and pokemon.total_hp > 0
    ]


# Explicit recovery requests (the training planner declined a fight, a trainer is about to be exposed) have already decided that
# healing is wanted. They only check that there is something material to heal, so they use the most permissive end of the scale.
PERMISSIVE_DIFFICULTY = 1.0


@dataclass(frozen=True, slots=True)
class RouteDifficulty:
    value: float
    wild_pressure: float
    trainer_pressure: float
    length: float

    def describe(self) -> str:
        return (
            f"difficulty={self.value:.2f} (wild pressure {self.wild_pressure:.2f}, "
            f"trainers {self.trainer_pressure:.2f}, length {self.length:.2f})"
        )


def route_difficulty(
    *,
    area_top_level: int | None,
    party_levels: Sequence[int],
    trainers_ahead: int = 0,
    route_cost: int | float | None = None,
) -> RouteDifficulty:
    """How hard the road ahead is for this party, from 0 (trivial) to 1 (long and dangerous).

    ``area_top_level`` is the strongest wild level on the maps ahead; ``party_levels`` are the usable members' levels.  Wild
    pressure grows as the top level overtakes the party's median; trainers add up to a full point at three; length is a
    saturating term in the route's movement cost.  The weights favor what actually hurts: wild and trainer pressure.
    """

    levels = sorted(int(level) for level in party_levels)
    if area_top_level is None or not levels:
        wild = DEFAULT_DIFFICULTY
    else:
        median = levels[len(levels) // 2]
        # Even with the top level well below the party, a long walk chips away; the edges are -4 (nothing) and +4 (a lot).
        wild = min(1.0, max(0.0, (int(area_top_level) - median + 4) / 8))
    trainers = min(1.0, max(0, int(trainers_ahead)) / 3)
    if route_cost is None or route_cost < 0:
        length = DEFAULT_DIFFICULTY
    else:
        length = route_cost / (route_cost + ROUTE_LENGTH_HALF_POINT)
    value = min(1.0, max(0.0, 0.5 * wild + 0.3 * trainers + 0.2 * length))
    return RouteDifficulty(value, wild, trainers, length)


@dataclass(frozen=True, slots=True)
class HealBenefit:
    should_heal: bool
    reason: str
    hp_missing_fraction: float
    worst_member_ratio: float | None
    pp_shortfall_uses: int
    hp_threshold: float
    pp_threshold: int
    difficulty: float

    def describe(self) -> str:
        worst = "n/a" if self.worst_member_ratio is None else f"{self.worst_member_ratio:.2f}"
        return (
            f"heal={self.should_heal} ({self.reason}); hp_missing={self.hp_missing_fraction:.2f} "
            f"(threshold {self.hp_threshold:.2f}), worst_member={worst}, "
            f"pp_short={self.pp_shortfall_uses} uses (threshold {self.pp_threshold}), difficulty={self.difficulty:.2f}"
        )


def heal_benefit(
    members: Iterable[MemberSupplies], difficulty: float | None = None, *, full_health: bool = False
) -> HealBenefit:
    """Whether a full heal would benefit these usable members enough for the road ahead.

    ``full_health`` (a boss fight, owner 2026-11-25: run 62 entered Roxanne with the starter at 36/43) turns every missing HP point or
    damaging-move PP use into a benefit: a story fight is not entered below full.
    """

    d = DEFAULT_DIFFICULTY if difficulty is None else min(1.0, max(0.0, float(difficulty)))
    hp_threshold = _lerp(HP_FRACTION_EASY, HP_FRACTION_HARD, d)
    pp_threshold = round(_lerp(PP_SHORTFALL_EASY, PP_SHORTFALL_HARD, d))
    required = _lerp(PP_REQUIRED_EASY, PP_REQUIRED_HARD, d)

    usable = [member for member in members if member.max_hp > 0 and member.hp > 0]
    if not usable:
        return HealBenefit(False, "no usable members observed", 0.0, None, 0, hp_threshold, pp_threshold, d)

    total_max = sum(member.max_hp for member in usable)
    missing = sum(max(0, member.max_hp - member.hp) for member in usable)
    hp_fraction = missing / total_max
    worst = min(member.hp / member.max_hp for member in usable)

    # Uses short of what the road needs: each member should carry min(required, what it could carry) uses of damaging moves.
    shortfall = 0
    for member in usable:
        if member.damaging_pp is None or member.damaging_pp_max is None:
            continue
        want = min(int(required), member.damaging_pp_max)
        shortfall += max(0, want - member.damaging_pp)

    def result(should: bool, reason: str) -> HealBenefit:
        return HealBenefit(should, reason, hp_fraction, worst, shortfall, hp_threshold, pp_threshold, d)

    if full_health:
        pp_missing = sum(
            max(0, member.damaging_pp_max - member.damaging_pp)
            for member in usable
            if member.damaging_pp is not None and member.damaging_pp_max is not None
        )
        if missing > 0 or pp_missing > 0:
            return result(True, "boss fight: enter at full HP and PP")
    if hp_fraction >= hp_threshold:
        return result(True, "missing HP reaches the threshold for this road")
    if worst < WORST_MEMBER_RATIO:
        return result(True, "a member is below half HP")
    if shortfall >= pp_threshold:
        return result(True, "damaging-move PP is short for this road")
    return result(False, "full or close enough to full for this road")
