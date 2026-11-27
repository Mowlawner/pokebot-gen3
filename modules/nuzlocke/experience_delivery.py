"""How experience reaches the member that needs it in one fight: the delivery method.

Experience management is the strategy; swapping the lead is only one way to carry it out. Who needs experience is decided elsewhere
(``training_assignment``). Given that member and this fight, the cheapest safe way to give it experience is, in order:

* ``FIGHT``: the trainee fights it itself, because its own best line wins at low risk. The battle search plays the turns and weighs
  experience as one of its values; nothing preempts it. A partner stays available through the search's ordinary switches.
* ``OPENING_SWAP``: the trainee is on the field when the foe appears, then swaps to a partner that finishes the fight. The trainee shares
  the experience, and the partner takes the foe's free action. Only when the trainee cannot win by itself and a partner can.
* ``SKIP``: no experience move this fight (nobody needs it, the stakes are too high, or neither the trainee nor a partner is safe); the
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
class DeliveryFacts:
    trainee_needs_experience: bool
    # The trainee's own best line against this foe; ``solo_known`` is false when it could not be measured (unknown never counts as safe).
    solo_known: bool = False
    solo_complete: bool = False
    solo_win_probability: float = 0.0
    solo_active_faint_probability: float = 1.0
    solo_party_wipe_probability: float = 1.0
    partner_ready: bool = False
    high_stakes: bool = False


@dataclass(frozen=True, slots=True)
class DeliveryChoice:
    method: Delivery
    reason: str


def choose_delivery(facts: DeliveryFacts, config: DeliveryConfig = DeliveryConfig()) -> DeliveryChoice:
    """Pick how this fight gives the trainee experience."""

    if not facts.trainee_needs_experience:
        return DeliveryChoice(Delivery.SKIP, "the trainee does not need experience from this fight")
    if facts.high_stakes:
        return DeliveryChoice(Delivery.SKIP, "the fight is too important to build around experience")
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
        why = "its own line is not safe enough" if facts.solo_known else "its own line could not be measured"
        return DeliveryChoice(Delivery.OPENING_SWAP, f"the trainee cannot carry the fight ({why}) and a partner can finish it")
    return DeliveryChoice(Delivery.SKIP, "neither the trainee nor a partner can take this fight safely")


__all__ = ["Delivery", "DeliveryChoice", "DeliveryConfig", "DeliveryFacts", "choose_delivery"]
