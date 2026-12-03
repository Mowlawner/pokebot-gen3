"""Whether a fight is safe enough to manage experience in (owner, 2026-12-03).

Spreading experience costs safety: a trainee leads, members are switched in and take entry hits, the search values a share going to someone who
needs it. That trade is only sound when the fight is already won with room to spare. Run 085045 went into Roxanne with a party at the level cap
and a readiness assessment that said ``prepare`` (no robust line): the search still rotated its way through Nincada, seven Potions and every
member, and the party whited out. A mandatory battle whose readiness is not ``ready`` (settled ``prepare``, or not known) is fought for the win
alone: no experience weight, no trainee-first lead, no participant spreading.

The decision is read from the assessment the campaign already published; nothing here names a trainer, a species or a level.
"""

from __future__ import annotations


def readiness_status_value(readiness) -> str | None:
    status = getattr(readiness, "status", None)
    return getattr(status, "value", status)


def experience_management_is_safe(mandatory_objective, readiness) -> bool:
    """``True`` when experience may shape this fight.

    ``mandatory_objective`` is the campaign's mandatory trainer battle (``None`` outside one: wild and optional fights keep the experience
    policy they have). ``readiness`` is the published assessment of that battle's checkpoint; a missing one is unknown, and unknown is not safe.
    """

    if mandatory_objective is None:
        return True
    return readiness_status_value(readiness) == "ready"
