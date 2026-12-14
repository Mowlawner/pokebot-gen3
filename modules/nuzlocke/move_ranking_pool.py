"""Feed the move-ranking model (``modules/move_ranking.py``) from the live campaign: the opponents ahead, the party, and the learner.

The pool, in order of how much it counts:

* the **active boss's roster** (species, level and moves from the trainer catalog), each member weight 1.0 and "heavy": a boss member counts for the
  team-coverage guard whatever the rest of the pool holds. The boss is what the party is preparing for, and it was missing from the old decision (the old
  decision judged only "the next uncleared mandatory checkpoint", which after the Petalburg Woods was the Rusturf Tunnel grunt, a fight that comes later);
* the **next uncleared mandatory trainers** (``battle_move_learning.upcoming_opponents``), each member weight 0.5;
* the **wild table of the current map**, the fights happening now, 1.0 in total spread by encounter rate.

Opponent stats are the neutral ones the readiness model uses (``trainer_readiness._trainer_battler``); wild opponents use the last four level-up moves, a
trainer its ROM moves (or the same default set). The party's own members are fighters with their REAL stats and moves, so the team term and the coverage guard
see what the team can really do.
"""

from __future__ import annotations

from typing import Callable, Iterable, Sequence

from modules import move_ranking as ranking
from modules.battle_move_policy import MoveSetDecision, _set_score

BOSS_WEIGHT = 1.0
TRAINER_WEIGHT = 0.5
WILD_TOTAL_WEIGHT = 1.0


def _moves_of(pokemon) -> tuple:
    return tuple(
        getattr(item, "move", None) if item is not None else None for item in (getattr(pokemon, "moves", ()) or ())
    )


def fighter_for(pokemon) -> ranking.Fighter:
    """A party member as the fight model sees it: its real stats, types and level."""

    species = getattr(pokemon, "species", None)
    return ranking.Fighter(
        str(getattr(pokemon, "nickname", None) or getattr(pokemon, "name", None) or getattr(species, "name", "member")),
        tuple(getattr(species, "types", ()) or ()),
        int(getattr(pokemon, "level", 1)),
        max(1, int(getattr(pokemon, "total_hp", None) or getattr(pokemon, "max_hp", 1) or 1)),
        getattr(pokemon, "stats", None),
        species,
        getattr(pokemon, "ability", None),
    )


def _opponent_fighter(species_name: str, level: int) -> ranking.Fighter:
    from modules import trainer_readiness as readiness

    battler = readiness._trainer_battler(species_name, int(level))
    return ranking.Fighter(
        species_name,
        tuple(battler.types),
        int(level),
        int(battler.total_hp),
        battler.stats,
        battler.species,
        getattr(battler, "ability", None),
    )


def _moves_by_name(names: Iterable[str]) -> tuple:
    from modules.pokemon import get_move_by_name

    found = []
    for name in names:
        try:
            found.append(get_move_by_name(name))
        except (KeyError, ValueError):
            continue
    return tuple(found)


def _likely_moves(species_name: str, level: int) -> tuple:
    from modules.pokemon import get_species_by_name

    species = get_species_by_name(species_name)
    seen: list = []
    for entry in sorted(getattr(species.learnset, "level_up", ()), key=lambda item: int(getattr(item, "level", 0))):
        if int(getattr(entry, "level", 0)) <= int(level) and all(entry.move.name != other.name for other in seen):
            seen.append(entry.move)
    return tuple(seen[-4:])


def _trainer_opponent(label: str, member, weight: float, heavy: bool):
    species_name = str(getattr(member, "species", ""))
    level = int(getattr(member, "level", 1))
    moves = _moves_by_name(getattr(member, "moves", ()) or ()) or _likely_moves(species_name, level)
    return ranking.Opponent(
        f"{label}: {species_name} L{level}", _opponent_fighter(species_name, level), moves, weight, heavy
    )


def boss_party(campaign_facts) -> tuple[str | None, tuple]:
    """The active boss's display name and its roster as ``TrainerPokemon`` (species, level, moves), from the trainer catalog."""

    from modules.nuzlocke.game_data import active_boss
    from modules.trainer_catalog import active_trainer_catalog
    from modules.trainer_checkpoints import _checkpoint_from_catalog_record

    try:
        definition = active_boss(campaign_facts).active_boss
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        return None, ()
    if definition is None:
        return None, ()
    wanted = str(definition.display_name).strip().casefold()
    for record in active_trainer_catalog() or ():
        if record is not None and str(record.name).strip().casefold() == wanted:
            checkpoint = _checkpoint_from_catalog_record(record, map_id=(0, 0), trainer_affordance_id=f"boss:{wanted}")
            return str(definition.display_name), tuple(getattr(checkpoint, "party", ()) or ())
    return str(definition.display_name), ()


def wild_pool(encounters: Sequence) -> list:
    total = sum(float(getattr(e, "encounter_rate", 1) or 1) for e in encounters) or 1.0
    pool = []
    for entry in encounters:
        species_name = str(getattr(getattr(entry, "species", None), "name", "") or "")
        if not species_name:
            continue
        level = int(getattr(entry, "max_level", 0) or getattr(entry, "min_level", 1) or 1)
        weight = WILD_TOTAL_WEIGHT * float(getattr(entry, "encounter_rate", 1) or 1) / total
        pool.append(
            ranking.Opponent(
                f"wild {species_name} L{level}",
                _opponent_fighter(species_name, level),
                _likely_moves(species_name, level),
                weight,
                False,
            )
        )
    return pool


def build_pool(
    *,
    campaign_facts=None,
    current_map=None,
    boss: Callable | None = None,
    upcoming: Callable | None = None,
    wild: Callable | None = None,
) -> list:
    """The opponent pool; each source is a parameter so it can be tested, and a source that fails contributes nothing."""

    pool: list = []
    try:
        name, party = (boss or boss_party)(campaign_facts)
        pool.extend(_trainer_opponent(f"boss {name}", member, BOSS_WEIGHT, True) for member in party)
    except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        pass
    try:
        if upcoming is None:
            from modules.battle_move_learning import upcoming_opponents

            members = upcoming_opponents(campaign_facts)
        else:
            members = upcoming(campaign_facts)
        pool.extend(_trainer_opponent("next trainer", member, TRAINER_WEIGHT, False) for member in members)
    except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        pass
    try:
        if wild is None:
            from modules.nuzlocke.wild_threat import land_encounters_for_map

            encounters = land_encounters_for_map(current_map) if current_map is not None else ()
        else:
            encounters = wild(current_map)
        pool.extend(wild_pool(tuple(encounters)))
    except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        pass
    return pool


def teammates(party: Iterable, learner) -> list:
    """The other living members as ``(fighter, moves)`` with their real stats and moves."""

    others = []
    learner_id = getattr(learner, "personality_value", None)
    for member in party or ():
        if member is learner or getattr(member, "is_egg", False) or getattr(member, "is_empty", False):
            continue
        if learner_id is not None and getattr(member, "personality_value", None) == learner_id:
            continue
        if int(getattr(member, "current_hp", 1) or 0) <= 0:
            continue
        others.append((fighter_for(member), tuple(move for move in _moves_of(member) if move is not None)))
    return others


def describe(pokemon, new_move, result: ranking.MoveRanking, pool: Sequence) -> str:
    labels = ", ".join(f"{o.label}(w={o.weight:.2f}{',boss' if o.heavy else ''})" for o in pool[:10]) + (
        " ..." if len(pool) > 10 else ""
    )
    sets = " | ".join(item.summary() for item in result.evaluations) or "no sets compared"
    return (
        f"CAMPAIGN_MOVE_LEARNING: pokemon={getattr(pokemon, 'name', None)!r} new_move={getattr(new_move, 'name', None)!r} "
        f"replacement_index={result.replacement_index!r} reason={result.reason!r} protected_slots={list(result.protected)!r} "
        f"model='effect ranking' pool=[{labels}] sets=[{sets}]"
    )


def decide(
    pokemon,
    new_move,
    *,
    party: Iterable | None = None,
    campaign_facts=None,
    current_map=None,
    banned: Iterable[str] = (),
    pool: Sequence | None = None,
    damage_range: Callable | None = None,
) -> tuple[MoveSetDecision, ranking.MoveRanking, Sequence]:
    """Which move to forget for ``new_move`` (0-3) or 4 to decline, by effect against the pool and the team."""

    if damage_range is None:
        from modules import trainer_readiness as readiness

        damage_range = readiness._damage_range
    if pool is None:
        pool = build_pool(campaign_facts=campaign_facts, current_map=current_map)
    existing = _moves_of(pokemon)[:4]
    result = ranking.choose_replacement(
        existing,
        new_move,
        fighter_for(pokemon),
        pool,
        damage_range,
        others=teammates(party, pokemon) if party is not None else (),
        banned=banned,
    )
    species_types = tuple(getattr(getattr(pokemon, "species", None), "types", ()) or ())
    current_score = _set_score(existing, species_types)
    if result.replacement_index < 4:
        candidate = tuple(new_move if i == result.replacement_index else move for i, move in enumerate(existing))
        candidate_score = _set_score(candidate, species_types)
    else:
        candidate_score = current_score
    return MoveSetDecision(result.replacement_index, result.reason, current_score, candidate_score), result, pool


__all__ = ["boss_party", "build_pool", "decide", "describe", "fighter_for", "teammates", "wild_pool"]
