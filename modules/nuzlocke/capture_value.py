"""What a first encounter is worth to the next boss fight, and how much risk that justifies.

A Nuzlocke area gives one first encounter and fleeing it burns it for good. The capture planner's faint bound (3%) protects the active Pokémon;
with a flat bound, a 3.5% plan that was 96.5% likely to catch a Pokémon was abandoned (Emerald run 44, Shroomish; run 46, Taillow; run 47, Wingull,
where Water coverage was the one thing the party lacked against Roxanne's Nosepass).

The worth of a catch is how much **type coverage** it adds that the owned Pokémon do not already supply. Coverage is read from what the owned party and
PC members can actually do (their damaging moves' types), against the next boss's real roster. It is marginal: when the owned Pokémon already hit
every boss member super-effectively, a new catch adds nothing, so the bound stays at its base and a risky capture is not forced (owner, 2026-12-08:
"we shouldn't put all our hopes on catching a meditite for brawly if we have taillow or combusken with peck").

The allowed faint probability rises from ``base`` toward ``ceiling`` with that marginal gain. Nothing here predicts or influences the game's random
numbers.

Assumption stated plainly: a candidate species is assumed to learn damaging moves of its own types (STAB), so its types stand in for its moves.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Iterable

BASE_FAINT_BOUND = 0.03  # the planner's flat capture bound, kept when a catch adds nothing
CEILING_FAINT_BOUND = 0.08  # the most risk a catch that closes every coverage gap is worth (owner's earlier range for optional fights was 5-10%)
SUPER_EFFECTIVE = 2.0


def _best_multiplier(attack_types: Iterable, defender_types: Iterable) -> float:
    best = 0.0
    defenders = tuple(defender_types)
    for attacker in attack_types:
        multiplier = 1.0
        for defender in defenders:
            multiplier *= float(attacker.get_effectiveness_against(defender))
        best = max(best, multiplier)
    return best


def covered_fraction(boss_member_types: Iterable, attack_types: Iterable) -> float:
    """Share of boss members that at least one of ``attack_types`` hits super-effectively; 0 without a roster or any attack."""

    members = [tuple(types) for types in boss_member_types if types]
    attacks = tuple(attack_types)
    if not members or not attacks:
        return 0.0
    hit = sum(1 for member in members if _best_multiplier(attacks, member) >= SUPER_EFFECTIVE)
    return hit / len(members)


def coverage_gain(boss_member_types: Iterable, owned_attack_types: Iterable, candidate_types: Iterable) -> float:
    """How much more of the boss roster the candidate's own types would hit super-effectively than the owned moves already do (0..1)."""

    members = tuple(tuple(types) for types in boss_member_types if types)
    owned = tuple(owned_attack_types)
    return max(0.0, covered_fraction(members, owned + tuple(candidate_types)) - covered_fraction(members, owned))


def faint_bound_for(gain: float, *, base: float = BASE_FAINT_BOUND, ceiling: float = CEILING_FAINT_BOUND) -> float:
    """Allowed active-faint probability for a first-encounter capture: ``base`` for a catch that adds no coverage, up to ``ceiling`` for one that closes the gap."""

    return base + (ceiling - base) * max(0.0, min(1.0, float(gain)))


def damaging_move_types(pokemon_iterable: Iterable) -> tuple:
    """The types of the damaging moves the given Pokémon know (status moves, base power 0, are not coverage)."""

    types = {}
    for pokemon in pokemon_iterable:
        if getattr(pokemon, "is_empty", False) or getattr(pokemon, "is_egg", False):
            continue
        for learned in getattr(pokemon, "moves", ()) or ():
            move = getattr(learned, "move", None)
            if move is None or int(getattr(move, "base_power", 0) or 0) <= 0:
                continue
            move_type = getattr(move, "type", None)
            if move_type is not None:
                types[getattr(move_type, "index", id(move_type))] = move_type
    return tuple(types.values())


def owned_pokemon() -> tuple:
    """The party and every PC box Pokémon, read from the live game; the party alone when the PC cannot be read."""

    from modules.pokemon_party import get_party

    owned = list(get_party())
    try:
        from modules.pokemon_storage import get_pokemon_storage

        storage = get_pokemon_storage()
        if storage is not None:
            owned.extend(slot.pokemon for box in storage.boxes for slot in box.slots)
    except (AttributeError, RuntimeError, TypeError, ValueError, IndexError, KeyError):
        pass
    return tuple(owned)


def live_faint_bound(opponent_species_name: str) -> tuple[float, str] | None:
    """The faint bound for capturing ``opponent_species_name`` now, with a one-line reason; ``None`` when the next boss or the species is unknown."""

    from modules.nuzlocke.encounter_outlook import active_boss_roster
    from modules.pokemon import get_species_by_name

    boss_name, boss_types = active_boss_roster()
    if not boss_types:
        return None
    candidate = tuple(get_species_by_name(opponent_species_name).types)
    owned = damaging_move_types(owned_pokemon())
    gain = coverage_gain(boss_types, owned, candidate)
    bound = faint_bound_for(gain)
    reason = (
        f"coverage against {boss_name}: owned moves hit {covered_fraction(boss_types, owned):.0%} of its team super-effectively; "
        f"{opponent_species_name} would add {gain:.0%}, so the faint bound is {bound:.1%}"
    )
    return bound, reason


def config_for_capture(context, base_config):
    """``base_config`` with its faint bound set for the species being captured; ``base_config`` itself when the value cannot be read."""

    try:
        result = live_faint_bound(str(getattr(context, "opponent_name", "")))
    except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        return base_config
    if result is None:
        return base_config
    bound, reason = result
    try:
        from modules.console import diagnostic_print

        diagnostic_print(lambda: f"CAPTURE_VALUE: {reason}", trace=True, prefix="CAPTURE_VALUE")
    except (ImportError, AttributeError, TypeError):
        pass
    return replace(base_config, max_active_faint_probability=max(base_config.max_active_faint_probability, bound))
