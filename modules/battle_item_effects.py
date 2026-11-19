"""Which battle item cures which status: one definition for the planner, the executor and the strategies.

The planner chose ``UseItem(Antidote)`` for a poisoned Torchic and the executor rejected it as "no effect" four times in a row, because
the two kept separate tables and compared different spellings of the status: the game's ``StatusCondition.Poison`` has the value
``"poisoned"``, the executor's table listed ``"poison"``. With HP frozen and nothing executed, the progress guard stopped the bot and put it
in manual mode (supervised run 12). The same split hid ``Parlyz Heal`` (the item is not called "Paralyze Heal" in this game) from both.

No imports from the rest of the project, so every layer can use it.
"""

from __future__ import annotations

# Normalized status names (see ``normalize_status``) that each item cures. Keys are lower-cased item names; ``paralyze heal`` is kept as an
# alias of ``parlyz heal`` (the name other regions' games use).
STATUS_CURE_ITEMS: dict[str, frozenset[str]] = {
    "antidote": frozenset({"poison", "badly poisoned"}),
    "burn heal": frozenset({"burned"}),
    "ice heal": frozenset({"frozen"}),
    "awakening": frozenset({"asleep"}),
    "parlyz heal": frozenset({"paralysed"}),
    "paralyze heal": frozenset({"paralysed"}),
}
# Items that cure every status condition.
FULL_STATUS_ITEMS: frozenset[str] = frozenset({"full heal", "full restore"})

_STATUS_ALIASES = {
    "healthy": "none",
    "normal": "none",
    "poisoned": "poison",
    "paralyzed": "paralysed",
    "badpoison": "badly poisoned",
    "bad poison": "badly poisoned",
}


def normalize_status(status) -> str:
    """One spelling per status: the enum value (``poisoned``), its name (``Poison``) or a synthetic caller's string all agree."""

    value = getattr(status, "value", status)
    normalized = str(value or "").strip().casefold().replace("_", " ")
    return _STATUS_ALIASES.get(normalized, normalized)


def status_is_healthy(status) -> bool:
    return normalize_status(status) in {"", "none"}


def status_cures_for(item_name) -> frozenset[str]:
    """The normalized statuses the named item cures (empty when it is not a targeted status cure)."""

    return STATUS_CURE_ITEMS.get(str(item_name or "").strip().casefold(), frozenset())


def item_cures_status(item_name, status) -> bool:
    """Whether the named item removes ``status`` from a Pokémon."""

    if status_is_healthy(status):
        return False
    if str(item_name or "").strip().casefold() in FULL_STATUS_ITEMS:
        return True
    return normalize_status(status) in status_cures_for(item_name)


__all__ = [
    "FULL_STATUS_ITEMS",
    "STATUS_CURE_ITEMS",
    "item_cures_status",
    "normalize_status",
    "status_cures_for",
    "status_is_healthy",
]
