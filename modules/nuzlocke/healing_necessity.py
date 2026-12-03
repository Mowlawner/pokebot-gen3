"""Is a heal required before the next battle? A requirement is planned as critical recovery, whatever the HP ratio says.

Recovery has two planning modes. Critical recovery is a safety decision: it prefers the strict encounter-free route but has a bounded emergency
retry, so it finds a Center when a little encounter exposure is the only way. Non-critical recovery is optional work and is deliberately a
bounded speculative search with no retry. Which mode a heal is planned in used to depend on one HP ratio, so a heal that was REQUIRED (the next
fight is a first-encounter capture that only a healed member can carry, or a trainer whose readiness needs more HP than the party has) could be
planned as optional, fail its bounded search, read as RECOVERY_CAPABILITY_UNKNOWN and wait forever (supervised run 170031: a party at 29%
worst-member HP, no heal, 240 s idle).

Owner, 2026-12-02: escalate by how necessary healing is before the next battle, wild or trainer, so critical healing is reached at higher HP when the path is not
safe. This module is the pure decision; the facts come from the verdicts the campaign already computes (capture coverage at current versus
full HP, and the trainer checkpoint's modeled health floor), not from new constants.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class HealingNecessity:
    necessary: bool
    reasons: tuple[str, ...] = ()

    def describe(self) -> str:
        return ", ".join(self.reasons) if self.reasons else "not required"


def healing_necessity(
    *,
    capture_unsafe: bool | None = None,
    trainer_floor: float | None = None,
    lowest_hp_ratio: float | None = None,
    trainer_ahead: bool = False,
) -> HealingNecessity:
    """Whether healing changes the outcome of the next battle.

    ``capture_unsafe``: nobody can carry the capture at current HP but someone could once healed (``heal_is_worthwhile``); ``None`` is unknown
    and counts as not required. ``trainer_floor``: the HP ratio the modeled trainer checkpoint needs; with ``trainer_ahead`` and a party whose
    lowest ratio is under it, healing is what lets the fight be taken. Unknown inputs never create a requirement.
    """

    reasons: list[str] = []
    if capture_unsafe is True:
        reasons.append("capture_needs_a_healed_member")
    if (
        trainer_ahead
        and isinstance(trainer_floor, (int, float))
        and not isinstance(trainer_floor, bool)
        and isinstance(lowest_hp_ratio, (int, float))
        and not isinstance(lowest_hp_ratio, bool)
        and lowest_hp_ratio < trainer_floor
    ):
        reasons.append("trainer_needs_more_hp")
    return HealingNecessity(bool(reasons), tuple(reasons))
