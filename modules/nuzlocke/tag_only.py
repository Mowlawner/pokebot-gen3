"""A member that cannot attack can still be trained: it leads, is tagged in and swapped out, and a partner finishes the fight.

The standing training assignment ranks members by the largest deficit first, so the member that needs the most experience goes first. But
the candidate list was built from ``pokemon_can_battle``, which means "knows a usable damaging move", so a Silcoon (Harden only) was never a
candidate: run 131851 trained five attackers to the cap and left the Silcoon at Lv6, although ``delivery_support`` had said a partner could
finish 100% of Route 116's fights for it. Bide and Nature Power count as attacks (the planner models both), so they are not "no attack".
"""

from __future__ import annotations

from modules.battle_move_resolution import effective_banned_moves, is_nature_power


def move_can_attack(learned, banned=()) -> bool:
    """Whether a learned move is an attack the planner can use: damaging (Bide included), Nature Power, PP left, not on the remaining ban list."""

    if learned is None:
        return False
    move = getattr(learned, "move", None)
    if move is None or int(getattr(learned, "pp", 0) or 0) <= 0:
        return False
    if getattr(move, "name", None) in effective_banned_moves(banned):
        return False
    return int(getattr(move, "base_power", 0) or 0) > 0 or is_nature_power(move)


def has_attack(pokemon, banned=()) -> bool:
    return any(move_can_attack(learned, banned) for learned in (getattr(pokemon, "moves", ()) or ()))


def is_tag_only(pokemon, banned=()) -> bool:
    """Alive, not an egg, and no attack to use: a trainee that can only be tagged."""

    if getattr(pokemon, "is_egg", False) or int(getattr(pokemon, "current_hp", 0) or 0) <= 0:
        return False
    return not has_attack(pokemon, banned)
