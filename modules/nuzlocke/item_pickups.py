"""Whether a free item (ground, hidden, an NPC's gift) is worth collecting, and when it should wait.

``modules/map_items.py`` derives *where* free items are. This module decides *whether to go for one*; it is pure (no emulator), so every
input is an argument and every verdict carries the reason the bot logs.

Value (yen, from the ROM item table, never from item names the policy lists by hand):

* Every item can be sold, so its floor is the sell price (half the buy price). Items with no price (key items) are worth nothing here.
* An item the bot would otherwise *buy* is worth its buy price while the stock is short: Poké Balls below the reserve target, HP medicine below
  the Potion target, a poison cure below the Antidote target (the same ``RecoverySupplyPolicy``/``PokeballRestockPolicy`` the restock objective
  uses). Beyond the target it is only worth selling.
* A Revive is worth its sell price: in a Nuzlocke a fainted member stays dead, so it never gets used.

Cost: the detour in player steps (zero on the progression corridor; elsewhere the round trip on foot) priced at ``yen_per_step``, raised when the wild fights there are dangerous.
An item on the corridor is collected unless something below defers it; an off-route one only when its value beats that cost.

Capture readiness: a map whose first encounter is still unclaimed and which has a wild table can burn that encounter on any wild fight, so its
items wait until the party could carry a capture there and has a ball. The deferral names the missing piece.

Nothing here promotes a pickup to route ownership; it is optional work (AGENTS.md: item retrieval must not outrank required progression).
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import Callable

from modules.map_items import Pickup


class PickupVerdict(str, Enum):
    COLLECT = "collect"
    DEFER = "defer"  # worth having, but not now: the reason says what is missing
    SKIP = "skip"  # not available (taken, hidden, ruled out) or worth nothing


@dataclass(frozen=True, slots=True)
class PickupPolicy:
    """The exchange rate between walking and money. ``yen_per_step`` is a tunable preference, not a ROM fact."""

    yen_per_step: int = 4
    risky_detour_multiplier: float = 2.0
    minimum_value: int = 1


@dataclass(frozen=True, slots=True)
class SupplyPosition:
    """What the bag holds against the restock targets. ``None`` is unknown (never "short")."""

    pokeballs: int | None = None
    pokeball_target: int = 10
    antidotes: int | None = None
    antidote_target: int = 4
    potions: int | None = None
    potion_target: int = 5


@dataclass(frozen=True, slots=True)
class ItemFacts:
    name: str
    price: int
    pocket: str
    battle_use: str | None
    hp_restore: int  # the ROM item parameter for HP medicine (0 for everything else)


@dataclass(frozen=True, slots=True)
class PickupValue:
    sell: int
    use: int
    reason: str

    @property
    def yen(self) -> int:
        return max(self.sell, self.use)


@dataclass(frozen=True, slots=True)
class PickupAssessment:
    pickup_id: str
    item: str
    quantity: int
    verdict: PickupVerdict
    reason: str
    value: int = 0
    detour_steps: int | None = None
    risky: bool | None = None


# -- the ROM item table ---------------------------------------------------------------------------------------------------------------

_ALIASES = {"PARALYZEHEAL": "PARLYZHEAL"}


def _compact(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().upper()
    return re.sub(r"[^A-Z0-9]+", "", plain)


@lru_cache(maxsize=1)
def _item_table() -> dict[str, ItemFacts]:
    data = Path(__file__).resolve().parents[1] / "data"
    items = json.loads((data / "items.json").read_text())
    moves = json.loads((data / "moves.json").read_text())
    table: dict[str, ItemFacts] = {}
    for item in items:
        facts = ItemFacts(
            item["name"],
            int(item["price"]),
            str(item["pocket"]),
            item.get("battle_use"),
            int(item["parameter"]) if item.get("battle_use") == "healing" or item.get("field_use") == "healing" else 0,
        )
        if _compact(item["name"]):
            table.setdefault(_compact(item["name"]), facts)
        move_id = item.get("tm_hm_move_id")
        if move_id and move_id < len(moves) and item["name"][:2] in ("TM", "HM"):
            table.setdefault(_compact(item["name"][:2] + moves[move_id]["name"]), facts)
    return table


def item_facts(constant: str) -> ItemFacts | None:
    """The ROM facts for an ``ITEM_*`` constant; ``None`` when the item table has no such item."""

    key = _compact(constant.removeprefix("ITEM_"))
    table = _item_table()
    if key in table:
        return table[key]
    return table.get(_ALIASES[key]) if key in _ALIASES else None


# -- value ----------------------------------------------------------------------------------------------------------------------------


def _shortfall(have: int | None, target: int) -> int:
    return 0 if have is None else max(0, target - have)


def pickup_value(item: str, quantity: int, supply: SupplyPosition) -> PickupValue:
    """What ``quantity`` of ``item`` is worth to the bot right now."""

    facts = item_facts(item)
    if facts is None:
        return PickupValue(0, 0, f"{item} is not in the item table")
    if facts.price <= 0:
        return PickupValue(0, 0, f"{facts.name} has no price (a key item): nothing to buy or sell")
    sell = facts.price // 2
    needed = 0
    kind = ""
    if facts.battle_use == "catch" or facts.pocket == "poke_balls":
        needed, kind = _shortfall(supply.pokeballs, supply.pokeball_target), "Poké Ball reserve"
    elif facts.hp_restore > 0:
        needed, kind = _shortfall(supply.potions, supply.potion_target), "HP medicine reserve"
    elif _cures_only_poison(facts):
        needed, kind = _shortfall(supply.antidotes, supply.antidote_target), "poison-cure reserve"
    useful = min(quantity, needed)
    use = useful * facts.price + (quantity - useful) * sell
    if useful:
        return PickupValue(
            sell * quantity,
            use,
            f"{quantity} {facts.name}: {useful} fill the short {kind} (buy price {facts.price}), the rest sell for {sell}",
        )
    return PickupValue(sell * quantity, use, f"{quantity} {facts.name}: sells for {sell} each (no reserve needs it)")


def _cures_only_poison(facts: ItemFacts) -> bool:
    from modules.nuzlocke.resource_policy import RecoveryKind, classify_recovery_item

    return (
        facts.battle_use == "healing"
        and facts.hp_restore == 0
        and classify_recovery_item(facts.name, 0) is RecoveryKind.POISON
    )


# -- the decision ---------------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PickupSituation:
    """What the world says about one pickup; ``None`` is unknown.

    ``available`` comes from the flags (``map_items.pickup_available``); ``detour_steps`` (player steps; ``pickup_tasks`` measures them); ``risky`` from the wild
    table against the party; ``capture_gap`` is ``None`` when a capture here is not at stake or the party could make it, else why it could not.
    """

    available: bool | None
    detour_steps: int | None
    risky: bool | None
    capture_gap: str | None = None
    reachable_without_battle: bool = True
    # Which trainer(s) make it False, for the reason text.
    battle_gate: str | None = None


def assess_pickup(
    pickup: Pickup, situation: PickupSituation, supply: SupplyPosition, policy: PickupPolicy = PickupPolicy()
) -> PickupAssessment:
    def result(verdict, reason, value=0):
        return PickupAssessment(
            pickup.pickup_id,
            pickup.item,
            pickup.quantity,
            verdict,
            reason,
            value,
            situation.detour_steps,
            situation.risky,
        )

    if situation.available is False:
        return result(PickupVerdict.SKIP, "already taken, hidden, or ruled out by the game's flags")
    if situation.available is None:
        return result(PickupVerdict.SKIP, "no readable completion evidence; unknown is not available")
    if pickup.needs_battle:
        return result(PickupVerdict.SKIP, "a trainer battle comes first")
    worth = pickup_value(pickup.item, pickup.quantity, supply)
    if worth.yen < policy.minimum_value:
        return result(PickupVerdict.SKIP, worth.reason)
    if situation.detour_steps is None:
        return result(PickupVerdict.DEFER, f"the route to {pickup.map_name} is not known ({worth.reason})", worth.yen)
    if not situation.reachable_without_battle:
        return result(
            PickupVerdict.DEFER,
            f"{situation.battle_gate or 'a trainer'} cuts the way to it, and an optional pickup does not make that fight ({worth.reason})",
            worth.yen,
        )
    if situation.capture_gap is not None:
        return result(
            PickupVerdict.DEFER,
            f"{pickup.map_name} still has its first encounter and the bot could not catch one there yet: {situation.capture_gap}",
            worth.yen,
        )
    if situation.detour_steps == 0:
        return result(PickupVerdict.COLLECT, f"on the route; {worth.reason}", worth.yen)
    weight = policy.risky_detour_multiplier if situation.risky else 1.0
    cost = round(situation.detour_steps * policy.yen_per_step * weight)
    if worth.yen >= cost:
        return result(
            PickupVerdict.COLLECT,
            f"a {situation.detour_steps}-step round trip costs ~{cost}, worth {worth.yen}; {worth.reason}",
            worth.yen,
        )
    danger = " (wild fights there are risky for this party)" if situation.risky else ""
    return result(
        PickupVerdict.DEFER,
        f"a {situation.detour_steps}-step round trip costs ~{cost}{danger} but the item is worth {worth.yen}: {worth.reason}",
        worth.yen,
    )


def capture_gap(
    encounters,
    party,
    pokeballs: int | None,
    *,
    first_encounter_open: bool | None,
    coverage_fn: Callable | None = None,
) -> str | None:
    """Why a first-encounter capture on this map could not happen yet, or ``None`` when it could (or is not at stake)."""

    if not encounters or first_encounter_open is not True:
        return None
    if pokeballs is not None and pokeballs <= 0:
        return "no Poké Ball in the bag"
    if coverage_fn is None:
        from modules.nuzlocke.capture_coverage import assess_capture_coverage as coverage_fn
    coverage = coverage_fn(party, encounters)
    if coverage is None:
        return "no estimate of how the party carries this wild table"
    if not coverage.ready:
        return f"the party carries {coverage.covered_fraction:.0%} of its wild table, below the required {coverage.required_fraction:.0%}"
    return None


def area_is_risky(party, encounters, *, exposure_fn: Callable | None = None) -> bool | None:
    """Whether wild fights on this map are dangerous for the party's strongest living member; ``None`` when there is no table or estimate.

    A map the party "breezes through" (the carry clears the worst wild hit with its safety margin) is not risky.
    """

    living = [m for m in (party or ()) if not getattr(m, "is_egg", False) and int(getattr(m, "current_hp", 0)) > 0]
    if not encounters or not living:
        return None
    if exposure_fn is None:
        from modules.nuzlocke.wild_threat import assess_training_health as exposure_fn
    carry = max(living, key=lambda m: (int(m.level), int(getattr(m, "total_hp", 0))))
    verdict = exposure_fn(carry, encounters)
    if verdict.floor is None:
        return None
    return not verdict.viable_when_healed


__all__ = [
    "ItemFacts",
    "PickupAssessment",
    "PickupPolicy",
    "PickupSituation",
    "PickupValue",
    "PickupVerdict",
    "SupplyPosition",
    "area_is_risky",
    "assess_pickup",
    "capture_gap",
    "item_facts",
    "pickup_value",
]
