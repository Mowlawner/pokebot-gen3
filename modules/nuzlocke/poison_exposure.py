"""Which wild species on the road ahead can poison the party?  Derived from game data, never from a list of routes.

A wild Pokémon of level ``L`` knows the last four moves its level-up learnset grants at or below ``L``.  It can poison when one of
those moves has a poisoning effect (``moves.json`` effect names) or when one of its abilities can poison on contact (Poison Point, Effect Spore).  Exposure is the set of
such species across the encounter table of every map on the corridor, so a new route is covered by its own encounter data.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Iterable

# ``moves.json`` effect names whose move inflicts poison (a secondary or a primary effect).
POISONING_EFFECTS = frozenset({"POISON", "POISON_HIT", "POISON_FANG", "POISON_TAIL", "TOXIC", "TWINEEDLE"})
# Contact abilities: Poison Point (Nidoran line), Effect Spore (Shroomish line).
POISONING_ABILITIES = frozenset({"Poison Point", "Effect Spore"})
WILD_MOVE_SLOTS = 4


def _known_moves(species, level: int):
    learned = [entry.move for entry in species.learnset.level_up if entry.level <= level]
    return learned[-WILD_MOVE_SLOTS:]


def species_can_poison(species, max_level: int) -> bool:
    """Whether a wild ``species`` at up to ``max_level`` can poison a party member."""

    if any(getattr(ability, "name", None) in POISONING_ABILITIES for ability in getattr(species, "abilities", ())):
        return True
    return any(move.effect in POISONING_EFFECTS for move in _known_moves(species, int(max_level)))


def poisoning_species(threats: Iterable) -> tuple[str, ...]:
    """Sorted names of the species among ``threats`` (``FieldEncounterThreat``-like) that can poison.

    A threat whose species data cannot be read is skipped: unknown is not evidence of exposure, and the caller's reserve floor
    still applies.
    """

    names = set()
    for threat in threats:
        try:
            if species_can_poison(threat.species, threat.max_level):
                names.add(str(threat.species.name))
        except (AttributeError, TypeError, ValueError):
            continue
    return tuple(sorted(names))
