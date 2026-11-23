"""Policy for held items: take what the bot did not put there (owner, 2026-11-22).

A party member can end up holding an item it was never given: a wild Pokémon caught holding one, or an item from the Pickup ability, which rolls for
every party member after every battle (live runs: Zigzagoons carrying a Pickup result for hours). The campaign never gives items on purpose today, so
every held item is incidental and goes back to the bag. A future action that deliberately gives an item records it here
(``record_deliberate_hold``), and only that item, on that Pokémon, is kept.
"""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class HeldItemDecision:
    retain: bool
    reason: str


# Pokémon identity -> names of the items the bot gave it on purpose.
_deliberate_holds: dict = {}


def _identity_of(pokemon: Any):
    try:
        from .identity import PokemonIdentity

        identity = PokemonIdentity.from_pokemon(pokemon)
    except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError):
        identity = None
    return identity or getattr(pokemon, "personality_value", None) or getattr(pokemon, "identity", None)


def record_deliberate_hold(pokemon: Any, item_name: str) -> None:
    """Remember that the bot gave ``item_name`` to ``pokemon`` on purpose, so the maintenance never takes it back."""

    identity = _identity_of(pokemon)
    if identity is not None:
        _deliberate_holds.setdefault(identity, set()).add(str(item_name))


def clear_deliberate_hold(pokemon: Any, item_name: str | None = None) -> None:
    """Forget a deliberate hold (the item was used, or the plan changed). With no name, forget them all for that Pokémon."""

    identity = _identity_of(pokemon)
    if identity is None or identity not in _deliberate_holds:
        return
    if item_name is None:
        del _deliberate_holds[identity]
        return
    _deliberate_holds[identity].discard(str(item_name))
    if not _deliberate_holds[identity]:
        del _deliberate_holds[identity]


def deliberate_item_names(pokemon: Any) -> tuple[str, ...]:
    identity = _identity_of(pokemon)
    return tuple(sorted(_deliberate_holds.get(identity, ()))) if identity is not None else ()


def reset_deliberate_holds() -> None:
    _deliberate_holds.clear()


def evaluate_held_item(pokemon: Any, *, planned_item_names: tuple[str, ...] = ()) -> HeldItemDecision:
    """Classify one held item without opening a menu or mutating the party.

    Keep only an item the bot put there deliberately (recorded with ``record_deliberate_hold``) or that the caller names in ``planned_item_names``.
    Anything else, whether it came from the Pickup ability, from the Pokémon being caught holding it, or from a hold effect that happens to be
    useful, is incidental and goes back to the bag.
    """

    item = getattr(pokemon, "held_item", None)
    if item is None:
        return HeldItemDecision(True, "no held item")

    item_name = getattr(item, "name", str(item))
    if item_name in planned_item_names or item_name in deliberate_item_names(pokemon):
        return HeldItemDecision(True, f"{item_name} was given deliberately and is reserved for a planned campaign use")

    ability = getattr(getattr(pokemon, "ability", None), "name", None)
    if ability == "Pickup":
        return HeldItemDecision(False, f"{item_name} is a Pickup result and should be collected")
    return HeldItemDecision(False, f"{item_name} was not given deliberately and should be collected")


def held_item_needs_removal(pokemon: Any, *, planned_item_names: tuple[str, ...] = ()) -> bool:
    """Return whether a party Pokémon should have its current item removed."""

    return not evaluate_held_item(pokemon, planned_item_names=planned_item_names).retain


def party_held_items_needing_removal(party: Any) -> tuple[int, ...]:
    """Return stable party indices whose incidental item should be collected."""

    return tuple(
        index
        for index, pokemon in enumerate(party)
        if not getattr(pokemon, "is_egg", False) and held_item_needs_removal(pokemon)
    )
