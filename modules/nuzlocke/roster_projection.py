"""Project a party or PC member to the level cap: its stats, evolutions and moves at that level (design: ``docs/boss-roster-projection-design.md``).

The campaign judges every member as it is now. A Lv 9 boxed Lotad looks weak, yet at the cap it is a Lv 15 Lotad with Water Gun and Mega Drain. This module
answers "what will this member be at the cap" from facts the ROM and the Pokémon itself carry, and nothing else:

* **stats** from the species' base stats, the member's own IVs, EVs (assumed unchanged: owner decision, 2026-12-03) and nature, with Gen III's formulas;
* **evolution** for every level the member will certainly reach by the cap: ``level`` evolutions, and Wurmple's branch, which the personality value fixes
  (upper 16 bits modulo 10: 0-4 Silcoon, 5-9 Cascoon). Evolutions that need an item, friendship or a free party slot (Shedinja) are not applied;
* **moves** learned at each level on the way (evolving first, then the new species' moves of that level), with the best four of the pool kept.

Unknown facts leave a member as it is: a member with no readable learnset, IVs or species is returned unchanged with a note, never optimistically.
Pure functions; nothing here reads the emulator. Stage 1 of the design: nothing calls it yet.
"""

from __future__ import annotations

from dataclasses import dataclass, field

STAT_NAMES = ("hp", "attack", "defence", "speed", "special_attack", "special_defence")

# Evolution methods applied by level alone (the ROM's EVO_LEVEL, and the two personality-split Wurmple branches).
_LEVEL_METHODS = frozenset({"level", "level_silcoon", "level_cascoon"})
# Moves kept per member (Gen III).
MOVE_SLOTS = 4


@dataclass(frozen=True, slots=True)
class ProjectedMember:
    """One member as it is expected to be at ``level``."""

    name: str
    species: str
    level: int
    stats: dict  # stat name -> value; empty when the stats could not be projected
    moves: tuple  # move names, best first
    evolved_from: str | None = None
    notes: tuple = field(default_factory=tuple)

    @property
    def projected(self) -> bool:
        return bool(self.stats)


def stat_value(stat: str, base: int, iv: int, ev: int, level: int, nature_modifier: float = 1.0) -> int:
    """Gen III stat at ``level`` (the in-game integer formula)."""

    core = (2 * int(base) + int(iv) + int(ev) // 4) * int(level) // 100
    if stat == "hp":
        return core + int(level) + 10
    value = core + 5
    if nature_modifier > 1.0:
        return value * 11 // 10
    if nature_modifier < 1.0:
        return value * 9 // 10
    return value


def stats_at_level(species, ivs, evs, nature_modifiers: dict, level: int) -> dict:
    """The six stats of ``species`` at ``level``; ``{}`` when a value needed for the formula is missing."""

    try:
        return {
            stat: stat_value(
                stat,
                getattr(species.base_stats, stat),
                getattr(ivs, stat),
                getattr(evs, stat),
                level,
                float((nature_modifiers or {}).get(stat, 1.0)),
            )
            for stat in STAT_NAMES
        }
    except (AttributeError, TypeError, ValueError):
        return {}


def evolution_target(species, level: int, personality_value: int | None, species_by_index):
    """The species ``species`` evolves into at exactly ``level``, or ``None`` (applies the level methods only)."""

    upper = None if personality_value is None else (int(personality_value) >> 16) % 10
    for evolution in getattr(species, "evolutions", ()) or ():
        method = getattr(evolution, "method", None)
        if method not in _LEVEL_METHODS or int(evolution.method_param) != int(level):
            continue
        if method == "level_silcoon" and (upper is None or upper > 4):
            continue
        if method == "level_cascoon" and (upper is None or upper <= 4):
            continue
        target = species_by_index(evolution.target_species_index)
        if target is not None:
            return target
    return None


def _learned_at(species, level: int) -> tuple:
    return tuple(
        entry.move
        for entry in getattr(getattr(species, "learnset", None), "level_up", ()) or ()
        if int(getattr(entry, "level", 0)) == int(level)
    )


def move_value(move, types) -> float:
    """A plain damage proxy for choosing among moves: power times accuracy, with STAB. Status moves are worth 0 here (stage 2 prices them by effect)."""

    power = int(getattr(move, "base_power", 0) or 0)
    if power <= 0:
        return 0.0
    stab = 1.5 if getattr(move, "type", None) in tuple(types or ()) else 1.0
    return power * float(getattr(move, "accuracy", 1.0) or 0.0) * stab


def choose_moves(current: tuple, learned: tuple, types) -> tuple:
    """Up to four moves from the current moves and the ones learned on the way: best value first, an existing move before a new one of equal value."""

    pool: dict = {}
    for move in current:
        pool.setdefault(move.name, (move, True))
    for move in learned:
        pool.setdefault(move.name, (move, False))
    ranked = sorted(pool.values(), key=lambda item: (-move_value(item[0], types), not item[1], item[0].name))
    return tuple(move.name for move, _ in ranked[:MOVE_SLOTS])


def project_member(
    *,
    name: str,
    species,
    level: int,
    cap: int,
    ivs,
    evs,
    nature_modifiers: dict,
    personality_value: int | None,
    current_moves: tuple,
    species_by_index,
) -> ProjectedMember:
    """``species`` at ``level`` carried to ``cap``: evolving where the level methods say it will, learning what each level teaches.

    A member already at or above the cap is returned at its own level (it is benched above the cap, never raised).
    """

    notes: list = []
    start = species
    target_level = max(int(level), int(cap))
    learned: list = []
    current_species = species
    evolved_from = None
    for stage_level in range(int(level) + 1, target_level + 1):
        evolved = evolution_target(current_species, stage_level, personality_value, species_by_index)
        if evolved is not None:
            notes.append(f"evolves into {evolved.name} at {stage_level}")
            evolved_from = evolved_from or start.name
            current_species = evolved
        learned.extend(_learned_at(current_species, stage_level))
    if not getattr(getattr(current_species, "learnset", None), "level_up", ()):
        notes.append("no readable learnset: moves unchanged")
    stats = stats_at_level(current_species, ivs, evs, nature_modifiers, target_level)
    if not stats:
        notes.append("stats could not be projected (IVs, EVs or nature unreadable)")
    moves = choose_moves(tuple(current_moves), tuple(learned), getattr(current_species, "types", ()))
    return ProjectedMember(
        name=name,
        species=current_species.name,
        level=target_level,
        stats=stats,
        moves=moves,
        evolved_from=evolved_from,
        notes=tuple(notes),
    )


def project_pokemon(pokemon, cap: int, species_by_index) -> ProjectedMember:
    """``project_member`` for a live party or storage Pokémon object (reads its species, IVs, EVs, nature, personality and moves)."""

    return project_member(
        name=str(getattr(pokemon, "nickname", None) or getattr(pokemon.species, "name", "member")),
        species=pokemon.species,
        level=int(pokemon.level),
        cap=int(cap),
        ivs=getattr(pokemon, "ivs", None),
        evs=getattr(pokemon, "evs", None),
        nature_modifiers=getattr(getattr(pokemon, "nature", None), "modifiers", None) or {},
        personality_value=getattr(pokemon, "personality_value", None),
        current_moves=tuple(item.move for item in (getattr(pokemon, "moves", ()) or ()) if item is not None),
        species_by_index=species_by_index,
    )


def to_readiness_member(projected: ProjectedMember, party_index: int):
    """A ``TrainerReadinessMember`` for the projected member at full HP, so the readiness search can judge the roster as it will be at the cap.

    ``None`` when the member could not be projected (no stats) or has no usable move: unknown is not offered to the search as if it were known.
    """

    if not projected.stats:
        return None
    from types import SimpleNamespace

    from modules.pokemon import get_move_by_name
    from modules.trainer_readiness import TrainerReadinessMember

    try:
        moves = tuple(
            SimpleNamespace(move=get_move_by_name(name), pp=get_move_by_name(name).pp) for name in projected.moves
        )
    except (KeyError, ValueError):
        return None
    if not moves:
        return None
    stats = SimpleNamespace(**projected.stats)
    return TrainerReadinessMember(
        party_index,
        projected.name,
        projected.species,
        projected.level,
        projected.stats["hp"],
        projected.stats["hp"],
        projected.stats["speed"],
        moves,
        stats,
    )
