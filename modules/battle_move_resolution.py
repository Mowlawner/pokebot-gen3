"""Moves the battle planner models that the bot's shared ban list still names, and Nature Power's terrain-dependent move.

``config.battle.banned_moves`` is the base bot's list of moves it could not rely on. Two of them are modelled by the campaign planner and the owner wants
them used (2026-12-04): **Bide** (a damaging move that depends on taking damage: the search has a lock, a release and an observed-foe model for it) and
**Nature Power** (a Lv13 move whose real move depends on the battle environment). Run 123032: a Seedot, whose attacks are Bide and (from Lv13) Nature Power,
had no usable move in the planner, so it was never offered as a switch and a trainee needing 39 experience was never sent in: the bot fled 233 wild
training battles in a row.

Nature Power is resolved from the ROM, not typed here: ``sNaturePowerMoves`` holds one move per battle terrain and ``gBattleTerrain`` the terrain of the
fight in progress. When either cannot be read the move is unusable, as before; unknown is never optimistic.
"""

from __future__ import annotations

# Moves the campaign planner models, so the shared ban list does not apply to them there (owner, 2026-12-04):
#   Bide, Nature Power ................ stored damage; the terrain move from the ROM
#   False Swipe ....................... leaves 1 HP (search: damage capped)
#   Flail, Eruption ................... power from the user's HP (damage calculator)
#   Endeavor .......................... target brought down to the user's HP (damage calculator)
#   Counter, Mirror Coat, Focus Punch,
#   Revenge ........................... reactive: resolved against the damage taken in the turn (search)
#   Selfdestruct, Explosion ........... deliberate sacrifice (search: SACRIFICE_PENALTY)
PLANNER_MODELLED_MOVES = frozenset(
    {
        "Bide",
        "Nature Power",
        "False Swipe",
        "Flail",
        "Eruption",
        "Endeavor",
        "Counter",
        "Mirror Coat",
        "Focus Punch",
        "Revenge",
        "Selfdestruct",
        "Explosion",
    }
)
NATURE_POWER_EFFECT = "NATURE_POWER"


def effective_banned_moves(banned) -> frozenset:
    """The configured ban list without the moves the planner models."""

    return frozenset(banned or ()) - PLANNER_MODELLED_MOVES


def is_nature_power(move) -> bool:
    return (
        str(getattr(move, "effect", "") or "").upper() == NATURE_POWER_EFFECT
        or str(getattr(move, "name", "")) == "Nature Power"
    )


def resolve_nature_power(move, *, read_symbol=None, move_by_index=None):
    """The move Nature Power becomes in the battle in progress, or ``None`` when the terrain or the table cannot be read.

    Any other move is returned unchanged.
    """

    if not is_nature_power(move):
        return move
    try:
        if read_symbol is None:
            from modules.memory import read_symbol as read_symbol
        if move_by_index is None:
            from modules.pokemon import get_move_by_index as move_by_index
        terrain = int.from_bytes(read_symbol("gBattleTerrain"), "little")
        table = bytes(read_symbol("sNaturePowerMoves"))
        entries = len(table) // 2
        if not 0 <= terrain < entries:
            return None
        resolved = move_by_index(int.from_bytes(table[2 * terrain : 2 * terrain + 2], "little"))
    except (AttributeError, ImportError, IndexError, KeyError, RuntimeError, TypeError, ValueError):
        return None
    return None if is_nature_power(resolved) else resolved
