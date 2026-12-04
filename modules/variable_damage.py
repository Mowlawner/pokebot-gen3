"""Damage rules for moves whose move-data ``base_power`` is only a placeholder.

The move table stores ``base_power == 1`` for moves whose damage is not a plain
power formula (Low Kick, Seismic Toss, ...).  Treating that placeholder as real
power makes a Low Kick look like 2 HP of damage.  These helpers resolve such
moves by their ROM ``effect`` (not by display name, which differs by ROM text)
and stay conservative where an input is not observable: Low Kick depends on the
target's weight, which the species data does not carry, so its power is bounded
by the Gen III table (20..120) instead of guessed.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

# Gen III Low Kick weight table: power is 20 below 10 kg and 120 from 200 kg.
LOW_KICK_POWER_RANGE = (20, 120)

# Effects whose power is a bounded function of hidden or changing state.
_POWER_RANGES: dict[str, tuple[int, int]] = {
    "LOW_KICK": LOW_KICK_POWER_RANGE,
    "FLAIL": (20, 200),
    "RETURN": (1, 102),
    "FRUSTRATION": (1, 102),
    "MAGNITUDE": (10, 150),
    "PRESENT": (40, 120),
}


def _effect(move: Any) -> str:
    return str(getattr(move, "effect", "") or "").strip().upper()


@lru_cache(maxsize=1)
def _species_weights() -> dict[int, int]:
    path = Path(__file__).parent / "data" / "species_weights.json"
    try:
        raw = json.loads(path.read_text())["weights"]
    except (OSError, KeyError, ValueError):
        return {}
    return {int(number): int(weight) for number, weight in raw.items()}


def low_kick_power(weight_hectograms: int) -> int:
    """Gen III ``sWeightToDamageTable``: power by target weight in hectograms."""

    for limit, power in ((100, 20), (250, 40), (500, 60), (1000, 80), (2000, 100)):
        if weight_hectograms < limit:
            return power
    return 120


def power_range(move: Any, defender: Any = None) -> tuple[int, int] | None:
    """Return (low, high) power for hidden-state power moves, else None.

    Low Kick collapses to its exact power when the defender's species weight is known.
    """

    effect = _effect(move)
    if effect == "LOW_KICK" and defender is not None:
        number = getattr(getattr(defender, "species", None), "national_dex_number", None)
        weight = _species_weights().get(int(number)) if number else None
        if weight is not None:
            power = low_kick_power(weight)
            return power, power
    return _POWER_RANGES.get(effect)


def _hp_pair(pokemon: Any) -> tuple[int, int] | None:
    """(current HP, maximum HP) of a battler or party member, or ``None`` when either cannot be read."""

    current = getattr(pokemon, "current_hp", None)
    maximum = getattr(pokemon, "total_hp", None)
    if maximum is None:
        maximum = getattr(getattr(pokemon, "stats", None), "hp", None)
    try:
        current, maximum = int(current), int(maximum)
    except (TypeError, ValueError):
        return None
    return (current, maximum) if maximum > 0 else None


def flail_power(current_hp: int, max_hp: int) -> int:
    """Gen III Flail / Reversal: power by the user's remaining HP (``pixels = hp * 48 / max``)."""

    pixels = max(0, current_hp) * 48 // max(1, max_hp)
    for limit, power in ((2, 200), (5, 150), (10, 100), (17, 80), (33, 40)):
        if pixels < limit:
            return power
    return 20


def eruption_power(current_hp: int, max_hp: int) -> int:
    """Gen III Eruption / Water Spout: ``150 * HP / max HP`` (at least 1)."""

    return max(1, 150 * max(0, current_hp) // max(1, max_hp))


def attacker_power(move: Any, attacker: Any) -> int | None:
    """Exact power of a move whose power is the USER's own HP, or ``None`` for any other move.

    The ROM stores 1 (Flail) or the full 150 (Eruption, Water Spout) in the move table. The damage is right for the HP the user has when the
    plan is made; a later turn in a search uses the same figure, which is exact for the first turn and close for the next.
    """

    effect = _effect(move)
    if effect not in {"FLAIL", "ERUPTION"}:
        return None
    hp = _hp_pair(attacker)
    if hp is None:
        return None
    return flail_power(*hp) if effect == "FLAIL" else eruption_power(*hp)


def fixed_damage(move: Any, attacker: Any, defender: Any) -> tuple[int, int] | None:
    """Return (min, max) HP for fixed or HP-relative damage moves, else None.

    Returns None for ordinary power moves.  ``defender`` needs ``current_hp``
    (and ``stats.hp`` for OHKO moves); missing values fall back to the move's
    own known ceiling rather than to zero.
    """

    effect = _effect(move)
    level = max(1, int(getattr(attacker, "level", 1) or 1))
    if effect == "SONICBOOM":
        return 20, 20
    if effect == "DRAGON_RAGE":
        return 40, 40
    if effect == "LEVEL_DAMAGE":
        return level, level
    if effect == "PSYWAVE":
        return level, level * 3 // 2
    if effect == "ENDEAVOR":
        # Brings the target down to the user's HP (nothing when the target already has no more than the user).
        user, target = _hp_pair(attacker), _hp_pair(defender)
        if user is None or target is None:
            return None
        damage = max(0, target[0] - user[0])
        return damage, damage
    if effect == "SUPER_FANG":
        hp = int(getattr(defender, "current_hp", 0) or 0)
        return max(1, hp // 2), max(1, hp // 2)
    if effect == "OHKO":
        if level < int(getattr(defender, "level", 1) or 1):
            return 0, 0
        hp = int(getattr(defender, "current_hp", 0) or 0)
        if hp <= 0:
            hp = int(getattr(getattr(defender, "stats", None), "hp", 0) or 0)
        return hp, hp
    return None
