"""What to do, in order, when a needed capability stays unavailable and the controller is parked.

The controller used to answer a permanent "no route to a Center" the same way as a momentary one: wait. The ladder gives a parked state a
sequence of different things to try, each once per stuck situation, and ends in an explicit, logged hold instead of a silent idle:

1. ``RELEASE_OPTIONAL_WORK``: if the work that put the party here is optional (preparation, training, an encounter hunt), end the standing
   training assignment. The next selection can choose differently.
2. ``REJECT_AREA``: stop training in this area for a while; the preparation wrapper then picks another map (or ends the preparation).
3. ``HOLD_AND_REPORT``: nothing else is safe to try. Report it once (``CAMPAIGN_FALLBACK_EXHAUSTED``) and keep the controller re-reading on a
   slow timer. Not a rung: healing from the bag. That is the recovery planner's own bag ``RecoveryStop`` (``use_best_bag_healing_item``), which runs
   as soon as recovery is KNOWN through bag medicine, ahead of this ladder; only a forced route through trainers is absent (``TrainerMode.AVOID`` may
   never be downgraded silently; it needs an explicit opt-in).

Pure: the caller passes the facts and remembers the attempts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Rung(Enum):
    RELEASE_OPTIONAL_WORK = "release_optional_work"
    REJECT_AREA = "reject_area"
    HOLD_AND_REPORT = "hold_and_report"


@dataclass(frozen=True, slots=True)
class LadderFacts:
    objective_is_optional: bool
    assignment_active: bool
    area_known: bool
    attempted: frozenset = field(default_factory=frozenset)


def next_rung(facts: LadderFacts) -> Rung:
    """The first rung not yet tried for this stuck situation that can apply."""

    if facts.objective_is_optional and facts.assignment_active and Rung.RELEASE_OPTIONAL_WORK not in facts.attempted:
        return Rung.RELEASE_OPTIONAL_WORK
    if facts.objective_is_optional and facts.area_known and Rung.REJECT_AREA not in facts.attempted:
        return Rung.REJECT_AREA
    return Rung.HOLD_AND_REPORT


__all__ = ["LadderFacts", "Rung", "next_rung"]
