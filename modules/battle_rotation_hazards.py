"""What can punish or prevent swapping a Pokémon out of battle.

A trainee that rotates out (see ``docs/trainee-rotation-design.md``) takes no damage as long as the foe cannot
punish the swap. This module answers that question from facts the battle already has: the foe's possible moves
(by their ROM effect), the foe's ability, and the leaving Pokémon's types and ability. There are no species
lists. Unknown foe moves are reported as unknown, never as safe.

Gen 3 rules encoded here:

- ``PURSUIT`` hits the Pokémon that is switching out, at double power, before the switch completes.
- ``Shadow Tag`` traps every opposing Pokémon.
- ``Arena Trap`` traps grounded opposing Pokémon (not Flying types, not ``Levitate``).
- ``Magnet Pull`` traps Steel types.
- ``MEAN_LOOK``, ``TRAP`` (binding moves) and ``INGRAIN`` effects trap the target once they have landed, so they
  only matter when the swap is not the very first action of the Pokémon's time on the field.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable

PURSUIT_EFFECT = "PURSUIT"
TRAPPING_MOVE_EFFECTS = frozenset({"MEAN_LOOK", "TRAP", "INGRAIN"})

_SHADOW_TAG = "Shadow Tag"
_ARENA_TRAP = "Arena Trap"
_MAGNET_PULL = "Magnet Pull"


@dataclass(frozen=True, slots=True)
class SwapOutHazards:
    """Why swapping the active Pokémon out is unsafe or impossible (empty means none found)."""

    pursuit: tuple[str, ...] = ()
    trapping_moves: tuple[str, ...] = ()
    trapping_ability: str | None = None
    unknown_moves: bool = False

    @property
    def blocks_swap_out(self) -> bool:
        return bool(self.pursuit or self.trapping_moves or self.trapping_ability or self.unknown_moves)

    def describe(self) -> str | None:
        reasons = []
        if self.pursuit:
            reasons.append(f"Pursuit ({', '.join(self.pursuit)}) hits a Pokémon switching out")
        if self.trapping_ability:
            reasons.append(f"{self.trapping_ability} prevents the switch")
        if self.trapping_moves:
            reasons.append(f"trapping move ({', '.join(self.trapping_moves)}) can prevent a delayed switch")
        if self.unknown_moves:
            reasons.append("the foe's moves are not fully known")
        return "; ".join(reasons) if reasons else None


def _default_effect_of(move_name: str) -> str | None:
    from modules.pokemon import get_move_by_name

    try:
        return getattr(get_move_by_name(move_name), "effect", None)
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
        return None


def _effect_name(effect: Any) -> str | None:
    if effect is None:
        return None
    return str(getattr(effect, "name", effect))


def _type_names(types: Iterable[Any] | None) -> set[str]:
    return {str(getattr(item, "name", item)) for item in (types or ()) if item is not None}


def trapping_ability_applies(
    foe_ability: str | None,
    leaving_types: Iterable[Any] | None,
    leaving_ability: str | None,
) -> str | None:
    """The foe's trapping ability if it keeps the leaving Pokémon in, else ``None``."""

    if foe_ability == _SHADOW_TAG:
        return _SHADOW_TAG
    types = _type_names(leaving_types)
    if foe_ability == _ARENA_TRAP and "Flying" not in types and leaving_ability != "Levitate":
        return _ARENA_TRAP
    if foe_ability == _MAGNET_PULL and "Steel" in types:
        return _MAGNET_PULL
    return None


def swap_out_hazards(
    foe_move_names: Iterable[str],
    *,
    foe_ability: str | None = None,
    leaving_types: Iterable[Any] | None = None,
    leaving_ability: str | None = None,
    moves_complete: bool = True,
    swap_is_first_action: bool = True,
    already_trapped: bool = False,
    effect_of: Callable[[str], Any] | None = None,
) -> SwapOutHazards:
    """Evaluate what the foe can do to a Pokémon that swaps out.

    ``moves_complete`` is False when the foe's move set is only partly known; that is a hazard of its own.
    ``swap_is_first_action`` is True when the swap is the first thing the leaving Pokémon does (a lead rotating
    out immediately, or a free entry after a faint): a trapping *move* cannot have landed yet then.
    ``already_trapped`` records a trap that has landed.
    """

    lookup = effect_of or _default_effect_of
    pursuit: list[str] = []
    trapping: list[str] = []
    for name in sorted({str(name) for name in foe_move_names if name}):
        effect = _effect_name(lookup(name))
        if effect == PURSUIT_EFFECT:
            pursuit.append(name)
        elif effect in TRAPPING_MOVE_EFFECTS and not swap_is_first_action:
            trapping.append(name)
    ability = trapping_ability_applies(foe_ability, leaving_types, leaving_ability)
    if already_trapped and not ability:
        ability = "an existing trap"
    return SwapOutHazards(
        pursuit=tuple(pursuit),
        trapping_moves=tuple(trapping),
        trapping_ability=ability,
        unknown_moves=not moves_complete,
    )


def level_up_move_names(species: Any, level: int) -> set[str]:
    """Moves ``species`` can know at ``level`` (the legal level-up envelope)."""

    try:
        return {
            entry.move.name
            for entry in getattr(getattr(species, "learnset", None), "level_up", ())
            if int(getattr(entry, "level", 0) or 0) <= int(level)
            and getattr(getattr(entry, "move", None), "name", None)
        }
    except (AttributeError, TypeError, ValueError):
        return set()


def species_swap_out_hazards(
    species: Any,
    level: int,
    *,
    leaving_types: Iterable[Any] | None = None,
    leaving_ability: str | None = None,
    swap_is_first_action: bool = True,
    effect_of: Callable[[str], Any] | None = None,
) -> SwapOutHazards:
    """Pre-fight worst case for a foe species before it is on the field.

    The foe's exact moves and ability slot are not known yet, so this takes the level-up envelope at ``level`` and
    every ability the species can have: a hazard that any possibility carries is reported. Use it to decide a lead
    or a training map before the Pokémon is committed to the fight; the live check (``swap_out_hazards`` with the
    battler's real moves and ability) still runs in battle.
    """

    moves = level_up_move_names(species, level)
    abilities = [getattr(ability, "name", None) for ability in getattr(species, "abilities", ()) or ()]
    worst = swap_out_hazards(
        moves,
        foe_ability=None,
        leaving_types=leaving_types,
        leaving_ability=leaving_ability,
        moves_complete=bool(moves),
        swap_is_first_action=swap_is_first_action,
        effect_of=effect_of,
    )
    for name in abilities:
        trap = trapping_ability_applies(name, leaving_types, leaving_ability)
        if trap:
            return SwapOutHazards(worst.pursuit, worst.trapping_moves, trap, worst.unknown_moves)
    return worst


__all__ = [
    "level_up_move_names",
    "species_swap_out_hazards",
    "PURSUIT_EFFECT",
    "SwapOutHazards",
    "TRAPPING_MOVE_EFFECTS",
    "swap_out_hazards",
    "trapping_ability_applies",
]
