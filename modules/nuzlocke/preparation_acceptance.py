"""A preparation that ended for a reason other than "everyone reached the target level".

Preparation's goal is the whole party at the level cap (owner, 2026-11-20: common practice, not a hard constraint). Two other
endings are legitimate: the party already has a ready line against the boss (readiness says so and nobody is below the boss's lowest
level), and a bounded stall where nothing can be trained safely any more. In both the planner must move on to the fight; without a
record of that, the objective stays "incomplete" and the capability remounts forever (the stall class that ended runs 24 and 25).

The record is tied to the party it was made for (members and levels, not HP): when the party changes it no longer applies and the
question is asked again. It lives on ``context`` like the restock deferral does.
"""

from __future__ import annotations

from modules.context import context

# Exhausted preparation passes (every nearby map tried and rejected) before the best available line is accepted.
STALL_LIMIT = 3


def _identity(pokemon):
    return (
        getattr(pokemon, "identity", None)
        or getattr(pokemon, "personality_value", None)
        or getattr(getattr(pokemon, "species", None), "name", None)
    )


def party_signature(party) -> tuple:
    """Who is in the party and at what level: the facts an acceptance depends on. HP does not change it."""

    members = []
    for pokemon in party or ():
        if getattr(pokemon, "is_egg", False) or getattr(pokemon, "egg", False):
            continue
        members.append((str(_identity(pokemon)), int(getattr(pokemon, "level", 0) or 0)))
    return tuple(sorted(members))


def _store(name: str) -> dict:
    value = getattr(context, name, None)
    if not isinstance(value, dict):
        value = {}
        setattr(context, name, value)
    return value


def accept(objective_id: str, party, reason: str) -> None:
    """Record that preparing is finished for this party."""

    _store("campaign_preparation_accepted")[objective_id] = (party_signature(party), reason)


def accepted(objective_id: str, party) -> bool:
    record = _store("campaign_preparation_accepted").get(objective_id)
    return bool(record and record[0] == party_signature(party))


def accepted_reason(objective_id: str) -> str | None:
    record = _store("campaign_preparation_accepted").get(objective_id)
    return record[1] if record else None


def note_stall(objective_id: str, party) -> int:
    """Count one exhausted pass for this party; a different party starts again from one."""

    stalls = _store("campaign_preparation_stalls")
    signature = party_signature(party)
    previous_signature, count = stalls.get(objective_id, (None, 0))
    count = count + 1 if previous_signature == signature else 1
    stalls[objective_id] = (signature, count)
    return count


def reset(objective_id: str | None = None) -> None:
    for name in ("campaign_preparation_accepted", "campaign_preparation_stalls"):
        store = _store(name)
        if objective_id is None:
            store.clear()
        else:
            store.pop(objective_id, None)
