"""How experience reaches the member that needs it in one fight: the delivery method.

Experience management is the strategy; swapping the lead is only one way to carry it out. Who needs experience is decided elsewhere
(``training_assignment``). Given that member and this fight, the cheapest safe way to give it experience is, in order:

* ``FIGHT``: the trainee fights it itself, because its own best line wins at low risk. The battle search plays the turns and weighs
  experience as one of its values; nothing preempts it. A partner stays available through the search's ordinary switches.
* ``OPENING_SWAP``: the trainee is on the field when the foe appears, then swaps to a partner that finishes the fight. The trainee shares
  the experience, and the partner takes the foe's free action. Only when the trainee cannot win by itself and a partner can.
* ``SKIP``: no experience move this fight (nobody needs it, or neither the trainee nor a partner is safe); the
  ordinary policy plays.

Pure: the caller measures the facts (a search of the trainee's own line, the partner checks) and this chooses.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Delivery(Enum):
    FIGHT = "fight"
    OPENING_SWAP = "opening_swap"
    SKIP = "skip"


@dataclass(frozen=True, slots=True)
class DeliveryConfig:
    """First guesses, to be tuned from live fights: a solo fight must be both very likely won and very unlikely to cost a member."""

    solo_min_win_probability: float = 0.95
    solo_max_active_faint_probability: float = 0.02
    solo_max_party_wipe_probability: float = 0.01


@dataclass(frozen=True, slots=True)
class SwapConfig:
    """First guesses. ``reference_weight`` is the campaign search's own experience weight: a fight that values experience less than
    that (a boss) needs a proportionally bigger benefit to justify exposing a partner, and may still decide it is worth it.
    """

    reference_weight: float = 6.0
    hp_loss_coefficient: float = 0.3
    status_move_coefficient: float = 0.04
    status_move_cap: int = 3


@dataclass(frozen=True, slots=True)
class SwapWorth:
    worth: bool
    benefit: float
    cost: float

    def describe(self) -> str:
        return f"benefit {self.benefit:.3f} vs cost {self.cost:.3f}"


def swap_worth(
    *,
    share: float,
    usable: float,
    experience_weight: float | None,
    exposed_faint_probability: float,
    exposed_expected_hp_fraction: float,
    foe_non_damaging_moves: int = 0,
    config: SwapConfig = SwapConfig(),
) -> SwapWorth:
    """Weigh what a swap delivers against what it exposes, in one unit (a chance of losing a member).

    Benefit: the share of the experience the beneficiary can use that this fight would give it (0..1), scaled by how much the fight
    values experience relative to the campaign default. Cost: the exposed member's chance of fainting on entry, plus the share of its
    HP the foe's response is expected to take, plus a small charge for each setup/status move the foe may use on the free action
    (Howl, Sand-Attack, Harden). How much a fight matters needs no flag of its own: it is in the experience weight and in the risk.
    """

    weight = config.reference_weight if experience_weight is None else max(0.0, float(experience_weight))
    benefit = 0.0 if usable <= 0 else min(1.0, max(0.0, share) / usable) * (weight / config.reference_weight)
    cost = (
        max(0.0, exposed_faint_probability)
        + config.hp_loss_coefficient * min(1.0, max(0.0, exposed_expected_hp_fraction))
        + config.status_move_coefficient * min(max(0, foe_non_damaging_moves), config.status_move_cap)
    )
    return SwapWorth(benefit > 0.0 and benefit >= cost, benefit, cost)


@dataclass(frozen=True, slots=True)
class DeliveryFacts:
    trainee_needs_experience: bool
    # The trainee's own best line against this foe; ``solo_known`` is false when it could not be measured (unknown never counts as safe).
    solo_known: bool = False
    solo_complete: bool = False
    solo_win_probability: float = 0.0
    solo_active_faint_probability: float = 1.0
    solo_party_wipe_probability: float = 1.0
    partner_ready: bool = False
    # What the opening swap would deliver and cost (``swap_worth``); ``None`` when not measured, which never counts as worth it.
    swap: SwapWorth | None = None


@dataclass(frozen=True, slots=True)
class DeliveryChoice:
    method: Delivery
    reason: str


def choose_delivery(facts: DeliveryFacts, config: DeliveryConfig = DeliveryConfig()) -> DeliveryChoice:
    """Pick how this fight gives the trainee experience."""

    if not facts.trainee_needs_experience:
        return DeliveryChoice(Delivery.SKIP, "the trainee does not need experience from this fight")
    if (
        facts.solo_known
        and facts.solo_complete
        and facts.solo_win_probability >= config.solo_min_win_probability
        and facts.solo_active_faint_probability <= config.solo_max_active_faint_probability
        and facts.solo_party_wipe_probability <= config.solo_max_party_wipe_probability
    ):
        return DeliveryChoice(
            Delivery.FIGHT,
            f"the trainee wins alone ({facts.solo_win_probability:.1%} win, "
            f"{facts.solo_active_faint_probability:.1%} faint): no swap needed",
        )
    if facts.partner_ready:
        if facts.swap is None or not facts.swap.worth:
            measured = "not measured" if facts.swap is None else facts.swap.describe()
            return DeliveryChoice(Delivery.SKIP, f"the partner's exposure is not worth the experience ({measured})")
        why = "its own line is not safe enough" if facts.solo_known else "its own line could not be measured"
        return DeliveryChoice(
            Delivery.OPENING_SWAP, f"the trainee cannot carry the fight ({why}) and a partner can finish it"
        )
    return DeliveryChoice(Delivery.SKIP, "neither the trainee nor a partner can take this fight safely")


__all__ = [
    "Delivery",
    "DeliveryChoice",
    "DeliveryConfig",
    "DeliveryFacts",
    "SwapConfig",
    "SwapWorth",
    "choose_delivery",
    "swap_worth",
]
