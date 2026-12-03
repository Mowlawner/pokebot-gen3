"""A wild Pokémon that cannot hurt the party is free experience (owner, 2026-12-03).

Silcoon and Cascoon only know Harden; Metapod and Kakuna the same; a Magikarp below level 15 only Splash. Fleeing from them in transit wastes
experience the bench needs, and fighting them risks nothing but turns. "Harmless" is read from the ROM: every level-up move the species can know
at the foe's level changes only stats (or does nothing). Nothing here names a species.

A species whose learnset is unknown is not harmless, and neither is one with any damaging or damage-over-time move.
"""

from __future__ import annotations

# Effects that change stats or do nothing; anything else (a hit, poison, burn, leech seed, a counter, a weather) is not inert.
_INERT_EFFECT_SUFFIXES = ("_UP", "_DOWN", "_UP_2", "_DOWN_2")
_INERT_EFFECTS = frozenset({"SPLASH", "FOCUS_ENERGY", "MINIMIZE", "DEFENSE_CURL"})


def _move_is_inert(move) -> bool:
    if int(getattr(move, "base_power", 1) or 0) > 0:
        return False
    effect = str(getattr(move, "effect", "") or "")
    return effect in _INERT_EFFECTS or effect.endswith(_INERT_EFFECT_SUFFIXES)


def species_is_harmless(species, level: int) -> bool:
    """Whether a wild ``species`` at ``level`` has no move that can hurt (``species`` is a ``Species`` with a ``learnset``)."""

    entries = tuple(getattr(getattr(species, "learnset", None), "level_up", ()) or ())
    if not entries:
        return False  # unknown is not harmless
    known = [entry for entry in entries if int(getattr(entry, "level", 0)) <= int(level)]
    # The data keeps one entry per move: a move taught at level 1 and again later appears once, at the later level. A species whose whole
    # learnset is inert is harmless at any level; otherwise judge the moves it can know now.
    considered = known or list(entries)
    return all(_move_is_inert(getattr(entry, "move", None)) for entry in considered)


def foe_is_harmless(species_name: str, level: int) -> bool:
    """``species_is_harmless`` by species name; ``False`` when the species cannot be looked up."""

    try:
        from modules.pokemon import get_species_by_name

        return species_is_harmless(get_species_by_name(species_name), level)
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        return False
