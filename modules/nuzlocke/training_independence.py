"""Whether a member can train a map on its own: it must be able to FINISH the fights, not merely survive them.

The training plan used to call a member independent when ``assess_training_health`` said it survives the map's worst hit
(``viable_when_healed``). The live training decision asks more: ``choose_training_fight`` takes a fight only when the lead can
finish it within the faint bound, and otherwise falls through to the generic search, which flees. Supervised run 9 planned
"Wingull (Lv3) trains alone on Route 102", the live decision could rarely finish a fight with it, and the bot ran from 42 of its
first ~65 encounters with the one strong member blocked at its target and no experience going to anyone.

This module asks the live decision's own question of every species in the map's wild table (weighted by encounter rate) and
calls a member independent only when it can finish at least ``SOLO_MINIMUM_SHARE`` of the table.
"""

from __future__ import annotations

from types import SimpleNamespace

from modules.battle_capture_planner import CaptureConfig, choose_training_fight
from modules.battle_planner import PlannerContext, PlannerMove, PlannerOpponentMove
from modules.nuzlocke.wild_threat import (
    TrainingHealthAssessment,
    _conservative_wild_stats,
    assess_training_health,
    wild_moveset,
)
from modules.trainer_readiness import _damage_range

# The share of the map's wild table (by encounter rate) a member must be able to finish alone to count as independently
# trainable there. More than half: a member that finishes less than that spends most encounters fleeing.
SOLO_MINIMUM_SHARE = 0.5


def can_finish_wild_fight(member, wild_species, wild_level: int, *, config: CaptureConfig | None = None) -> bool | None:
    """Whether the live training decision would take a fight with ``member`` (at full HP) against this wild species.

    ``None`` when the fight cannot be modelled (callers must not treat that as a no).
    """

    if not hasattr(member, "moves") or not hasattr(member, "stats"):
        return None  # a stand-in with no move list or stats cannot be judged (a real Pokémon always has both): unknown, not "cannot"
    config = config or CaptureConfig()
    level = max(1, int(wild_level))
    wild_stats = _conservative_wild_stats(wild_species, level)
    wild = SimpleNamespace(
        species=wild_species,
        level=level,
        stats=wild_stats,
        types=wild_species.types,
        ability=None,
        current_hp=wild_stats.hp,
        total_hp=wild_stats.hp,
    )
    ours = SimpleNamespace(
        species=member.species,
        level=member.level,
        stats=member.stats,
        types=member.species.types,
        ability=getattr(member, "ability", None),
        current_hp=member.total_hp,
        total_hp=member.total_hp,
    )
    best_hit = None
    for move in wild_moveset(wild_species, level):
        low, high, critical = _damage_range(move, wild, ours)
        if high <= 0:
            continue
        if best_hit is None or (critical, high) > (best_hit.critical_damage_max, best_hit.damage_max):
            best_hit = PlannerOpponentMove(
                move.name,
                int(low),
                int(high),
                accuracy=float(getattr(move, "accuracy", 1.0) or 1.0),
                critical_damage_max=int(critical),
            )
    moves = []
    for index, learned in enumerate(getattr(member, "moves", ()) or ()):
        move = getattr(learned, "move", None)
        if move is None or not getattr(move, "base_power", 0):
            continue
        low, high, _ = _damage_range(move, ours, wild)
        if high > 0:
            moves.append(
                PlannerMove(
                    index, move.name, int(low), int(high), accuracy=float(getattr(move, "accuracy", 1.0) or 1.0)
                )
            )
    if not moves:
        return False  # nothing to attack with: it can never finish a fight
    if best_hit is None:
        return True  # the wild Pokémon cannot hurt it
    context = PlannerContext(
        active_name=str(getattr(member, "nickname", None) or getattr(member.species, "name", "member")),
        active_hp=int(member.total_hp),
        active_max_hp=int(member.total_hp),
        opponent_name=wild_species.name,
        opponent_hp=wild.total_hp,
        opponent_max_hp=wild.total_hp,
        moves=tuple(moves),
        opponent_moves=(best_hit,),
        active_speed=int(getattr(member.stats, "speed", 10)),
        opponent_speed=int(wild_stats.speed),
        is_wild=True,
        battle_objective="training",
        campaign_owned=True,
        opponent_response_facts_complete=True,
    )
    try:
        return choose_training_fight(context, config) is not None
    except (AttributeError, KeyError, TypeError, ValueError, ZeroDivisionError):
        return None


def finish_share(member, encounters) -> float | None:
    """The share of ``encounters`` (by encounter rate) ``member`` can finish alone at full HP; ``None`` when unknown.

    Each (species, level) slot counts on its own, at its own highest level, weighted by its encounter rate. This used to take every species at the highest level it
    appears at anywhere in the table, so a table with Pidgey at levels 2 to 5 was judged as if every Pidgey were level 5: a level-6 Bulbasaur with Tackle (0% faint risk
    against the level-2 and level-3 slots, which are most of Route 1) read "finishes 0% alone" and was refused any training there. The live decision judges the foe
    in front of it at its real level, so the estimate has to as well.
    """

    weights: dict[tuple[str, int], int] = {}
    species: dict[str, object] = {}
    for encounter in encounters or ():
        name = encounter.species.name
        key = (name, int(encounter.max_level))
        weights[key] = weights.get(key, 0) + int(getattr(encounter, "encounter_rate", 1) or 1)
        species[name] = encounter.species
    total = sum(weights.values())
    if not total:
        return None
    finished = known = 0
    for (name, level), weight in weights.items():
        outcome = can_finish_wild_fight(member, species[name], level)
        if outcome is None:
            continue
        known += weight
        if outcome:
            finished += weight
    return None if not known else finished / total


def assess_trainee(member, encounters, *, minimum_share: float = SOLO_MINIMUM_SHARE) -> TrainingHealthAssessment:
    """``assess_training_health``, with ``viable_when_healed`` also requiring that the member can finish enough fights alone."""

    base = assess_training_health(member, encounters)
    if not base.viable_when_healed:
        return base
    try:
        share = finish_share(member, encounters)
    except (AttributeError, KeyError, TypeError, ValueError, ZeroDivisionError):
        share = None
    if share is None or share >= minimum_share:
        return base  # unknown stays as permissive as before: the loop's own checks still apply
    return TrainingHealthAssessment(
        base.needs_heal,
        False,
        base.floor if hasattr(base, "floor") else None,
        f"survives this map but can finish only {share:.0%} of its encounters alone (needs {minimum_share:.0%}); {base.reason}",
    )


__all__ = ["SOLO_MINIMUM_SHARE", "assess_trainee", "can_finish_wild_fight", "finish_share"]
