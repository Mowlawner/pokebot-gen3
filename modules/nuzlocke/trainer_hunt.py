"""Which reachable trainer to fight next under ``trainer_policy: engage``.

Trainers are finite, pay money and give experience, so every reachable trainer is a fight to take, as long as the battle planner rates it safe for the
party as it stands (level cap and faint rules included, through the trainer readiness assessment). A trainer that is not safe yet is *deferred*, not
prepared for on the spot: the campaign carries on and the trainer is judged again the next time the party changes. Trainers the route itself requires
keep their own path (preparation gates them); this module only decides the optional ones.

The function is pure: the caller passes the readiness lookup and the log sink, so the routing boundary is testable without an emulator.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable


@dataclass(frozen=True, slots=True)
class HuntDecision:
    trainer_id: str
    action: str  # "engage" or "defer"
    reason: str


def select_engagement(
    ranked_risks: Iterable,
    *,
    is_optional: Callable[[object], bool],
    readiness_of: Callable[[str], object | None],
    declined: Callable[[str], bool],
    log: Callable[[HuntDecision], None] = lambda decision: None,
):
    """The risk to engage, or ``None``. ``ranked_risks`` come strongest first; a required risk is returned as it is (its own gate prepares for it).

    An optional risk is engaged only when ``readiness_of`` says READY (a status whose ``value`` is ``"ready"``). Declined, unknown and not-ready
    trainers are deferred with the reason logged; the search then continues down the ranking, so one deferred trainer does not hide a ready one.
    """

    for risk in ranked_risks:
        trainer_id = str(getattr(risk, "trainer_id", ""))
        if not is_optional(risk):
            return risk
        if declined(trainer_id):
            log(HuntDecision(trainer_id, "defer", "declined with this party: preparation found no good line"))
            continue
        readiness = readiness_of(trainer_id)
        status = getattr(getattr(readiness, "status", None), "value", None)
        if status == "ready":
            log(HuntDecision(trainer_id, "engage", "the planner rates the fight safe for the current party"))
            return risk
        if status is None:
            log(HuntDecision(trainer_id, "defer", "no readiness assessment is available (unknown stays unsafe)"))
        else:
            reason = getattr(readiness, "reason", None) or f"readiness is {status}"
            log(HuntDecision(trainer_id, "defer", f"not safe yet: {reason}"))
    return None
