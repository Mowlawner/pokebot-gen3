"""Worst-case wild damage for a map, used to decide when training must heal.

The legacy training loop heals only when the lead "cannot battle", and its
HP test is a flat percentage meant for shiny hunting, where a faint costs
nothing. In a Nuzlocke a 19 HP starter at 5 HP is one hit from permadeath, so
the question that matters is whether the lead can survive what this map's wild
table can do to it.

A wild Pokémon's moves are not known before the battle. The estimate uses the
standard Gen 3 wild moveset (the last four level-up moves at or below its
level) and the species' own stats at the table's maximum level, which is a
conservative upper bound on what can be met.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace

from modules.trainer_readiness import _damage_range, _neutral_stats

_WILD_MOVE_COUNT = 4


@dataclass(frozen=True, slots=True)
class WildThreat:
    """Largest single hit the wild table can deal to one party member."""

    normal_max: int
    critical_max: int
    species: str | None
    move: str | None

    def safe_hp_floor(self) -> int:
        """HP above which the member survives two ordinary hits or one critical."""

        return max(2 * self.normal_max, self.critical_max) + 1


def _conservative_wild_stats(species, level: int) -> SimpleNamespace:
    """High-end stats for a wild Pokémon of ``level`` (maximum IVs, a helpful nature).

    The trainer-roster helper assumes the low end (zero IVs, no nature), which
    is right for judging whether *we* win but understates what a live wild
    Pokémon can deal. A safety floor must not be built on the optimistic end.
    """

    level = max(1, int(level))
    base = species.base_stats

    def stat(value: int, boost: float = 1.0) -> int:
        return max(1, int((((2 * value + 31) * level) // 100 + 5) * boost))

    return SimpleNamespace(
        hp=max(1, ((2 * base.hp + 31) * level) // 100 + 10 + level),
        attack=stat(base.attack, 1.1),
        defence=stat(base.defence),
        speed=stat(base.speed),
        special_attack=stat(base.special_attack, 1.1),
        special_defence=stat(base.special_defence),
    )


def wild_moveset(species, level: int) -> tuple:
    """Return the moves a wild Pokémon of ``level`` would normally know."""

    learned = [entry for entry in species.learnset.level_up if entry.level <= level]
    learned.sort(key=lambda entry: entry.level)
    moves: list = []
    for entry in learned:
        if all(entry.move.name != known.name for known in moves):
            moves.append(entry.move)
    return tuple(moves[-_WILD_MOVE_COUNT:])


def _defender_namespace(pokemon) -> SimpleNamespace:
    species = pokemon.species
    return SimpleNamespace(
        species=species,
        level=pokemon.level,
        stats=pokemon.stats,
        types=species.types,
        ability=getattr(pokemon, "ability", None),
        current_hp=pokemon.current_hp,
        total_hp=pokemon.total_hp,
    )


def worst_wild_threat(pokemon, encounters, *, conservative: bool = False) -> WildThreat | None:
    """Return the worst single hit ``encounters`` can deal to ``pokemon``.

    ``None`` means there was nothing to evaluate (no table, or no damaging
    wild move), which callers must treat as unknown rather than safe.

    ``conservative`` assumes maximum IVs and a helpful nature for the wild
    Pokémon. Damage has integer cliffs (a Lv3 Wingull's Water Gun is 8 against
    a Lv5 Torchic at one stat point and 12 at the next), so the expected-case
    default can sit a whole hit below a live opponent. Use it where being too
    cautious only costs a heal (the capture check), not where it can declare a
    map unusable (training health).
    """

    defender = _defender_namespace(pokemon)
    best: WildThreat | None = None
    for encounter in encounters or ():
        species = encounter.species
        level = int(encounter.max_level)
        attacker = SimpleNamespace(
            species=species,
            level=level,
            stats=(_conservative_wild_stats if conservative else _neutral_stats)(species, level),
            types=species.types,
        )
        for move in wild_moveset(species, level):
            low, high, critical = _damage_range(move, attacker, defender)
            if high <= 0:
                continue
            candidate = WildThreat(int(high), int(critical), species.name, move.name)
            if best is None or (candidate.critical_max, candidate.normal_max) > (best.critical_max, best.normal_max):
                best = candidate
    return best


def land_encounters_for_map(map_id) -> tuple:
    """Return the land encounter table for a map, or an empty tuple."""

    from modules.map import get_wild_encounters_for_map

    try:
        group, number = (getattr(map_id, "value", map_id))
        table = get_wild_encounters_for_map(group, number)
    except (AttributeError, KeyError, TypeError, ValueError):
        return ()
    return tuple(getattr(table, "land_encounters", ()) or ()) if table is not None else ()


@dataclass(frozen=True, slots=True)
class TrainingHealthAssessment:
    """Whether a member may keep training on a map, and why."""

    needs_heal: bool
    viable_when_healed: bool
    floor: int | None
    reason: str


def assess_training_health(pokemon, encounters) -> TrainingHealthAssessment:
    """Decide whether the lead should heal, and whether healing would help.

    ``viable_when_healed`` is False when even a full-HP member cannot clear the
    map's worst hit. Healing cannot fix that, so callers must change plan
    instead of cycling through the Pokémon Center.
    """

    threat = worst_wild_threat(pokemon, encounters)
    if threat is None:
        return TrainingHealthAssessment(False, True, None, "no wild threat estimate; not forcing a heal")
    floor = threat.safe_hp_floor()
    total = int(pokemon.total_hp)
    current = int(pokemon.current_hp)
    description = (
        f"worst wild hit {threat.normal_max} (critical {threat.critical_max}) from "
        f"{threat.species} {threat.move}; needs more than {floor - 1} HP"
    )
    if total < floor:
        return TrainingHealthAssessment(
            current < floor, False, floor, f"even at full HP ({total}) the lead is not safe here: {description}"
        )
    if current < floor:
        return TrainingHealthAssessment(True, True, floor, f"HP {current}/{total} is below the safe floor: {description}")
    return TrainingHealthAssessment(False, True, floor, f"HP {current}/{total} clears the safe floor: {description}")


def capture_party_unsafe(party, encounters) -> bool | None:
    """Whether the party must heal before a first-encounter capture on this map.

    A fled first encounter is burned (a flee resolves it as lost), so the party
    must be able to carry the capture before it starts. The capture planner
    only accepts a Pokémon that survives two worst-case wild hits, so that is
    the floor used here: some member must have more current HP than twice its
    worst hit, a critical hit counting as the worst (the planner's own rule). Returns ``True`` only when healing would help (a member clears
    the floor at full HP) and nobody clears it now; ``False`` when somebody
    already does or healing cannot help; ``None`` when there is no estimate.
    """

    capable_now = False
    capable_when_healed = False
    estimated = False
    for pokemon in party or ():
        if getattr(pokemon, "is_egg", False) or int(getattr(pokemon, "current_hp", 0)) <= 0:
            continue
        threat = worst_wild_threat(pokemon, encounters, conservative=True)
        if threat is None:
            continue
        estimated = True
        floor = 2 * threat.critical_max + 1
        capable_now = capable_now or int(pokemon.current_hp) >= floor
        capable_when_healed = capable_when_healed or int(pokemon.total_hp) >= floor
    if not estimated:
        return None
    return capable_when_healed and not capable_now
