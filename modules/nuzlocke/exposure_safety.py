"""One definition of "can this member be exposed to this threat", and of "can this trainee train here".

Run 25 stopped because three parts of the preparation code answered the same question differently. The map ranking said a map was
fine because a healthy partner could lead its fights; the loop that then trained there judged the trainee alone and called the map
unsafe, so the bot cycled until the supervisor ended the run. This module is where that question is answered, once:

* ``assess_exposure(member, encounters, plan)``: an HP verdict for a member that will be exposed to a map's worst wild hit under an
  :class:`ExposurePlan`. The plan is what differs between callers: a member that fights an encounter to its end is exposed to many
  hits; a partner that enters mid-fight, to one; a trainee that leaves before the foe acts, to none.
* ``assess_training_line(trainee, partners, encounters)``: whether the trainee can train a map alone, by rotation (it leads, swaps
  out before the foe acts, and a partner takes the entry hit and finishes), or not at all.

The standard is worst case (owner decision, 2026-11-20): a member must survive the largest hit the table can deal, including a
critical hit. ``SafetyStandard`` exists so a probability bound can replace it in this one place later; nothing else may compute a
floor of its own (``tests/test_exposure_safety.py`` enforces that for the preparation code).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .wild_threat import TrainingHealthAssessment, WildThreat, worst_wild_threat


class SafetyStandard(Enum):
    """How much risk a verdict tolerates. Only the worst case exists today."""

    WORST_CASE = "worst_case"


@dataclass(frozen=True, slots=True)
class ExposurePlan:
    """How many foe actions a member takes while it is on the field for one encounter.

    ``foe_actions`` is ``None`` for a member that fights the encounter until it ends.
    """

    name: str
    foe_actions: int | None = None


FIGHTS_THE_ENCOUNTER = ExposurePlan("fights the encounter to its end", None)
ENTERS_MID_FIGHT = ExposurePlan("enters mid-fight and takes one foe action", 1)
SWAPS_OUT_FIRST = ExposurePlan("swaps out before the foe acts", 0)


def hp_floor(threat: WildThreat, plan: ExposurePlan, standard: SafetyStandard = SafetyStandard.WORST_CASE) -> int:
    """HP a member must exceed to be exposed to ``threat`` under ``plan``."""

    if standard is not SafetyStandard.WORST_CASE:
        raise ValueError(f"unsupported safety standard {standard!r}")
    if plan.foe_actions is None:
        return threat.safe_hp_floor()  # survives two ordinary hits or one critical
    if plan.foe_actions == 0:
        return 1  # alive is enough: the foe never acts on it
    return max(plan.foe_actions * threat.normal_max, threat.critical_max) + 1


def assess_exposure(
    member,
    encounters,
    plan: ExposurePlan = FIGHTS_THE_ENCOUNTER,
    standard: SafetyStandard = SafetyStandard.WORST_CASE,
) -> TrainingHealthAssessment:
    """Verdict for ``member`` exposed to the worst hit ``encounters`` can deal, under ``plan``.

    ``viable_when_healed`` is False when even a full-HP member cannot clear the floor, so healing cannot help. No threat estimate
    is not "safe": the verdict says so and does not force a heal.
    """

    threat = worst_wild_threat(member, encounters)
    if threat is None:
        return TrainingHealthAssessment(False, True, None, "no wild threat estimate; not forcing a heal")
    floor = hp_floor(threat, plan, standard)
    total = int(member.total_hp)
    current = int(member.current_hp)
    description = (
        f"worst wild hit {threat.normal_max} (critical {threat.critical_max}) from "
        f"{threat.species} {threat.move}; needs more than {floor - 1} HP"
    )
    subject = "the lead" if plan.foe_actions is None else "the member"
    if total < floor:
        return TrainingHealthAssessment(
            current < floor, False, floor, f"even at full HP ({total}) {subject} is not safe here: {description}"
        )
    if current < floor:
        return TrainingHealthAssessment(True, True, floor, f"HP {current}/{total} is below the safe floor: {description}")
    return TrainingHealthAssessment(False, True, floor, f"HP {current}/{total} clears the safe floor: {description}")


class TrainingMode(Enum):
    """How a trainee trains a map."""

    ALONE = "alone"
    ROTATION = "rotation"
    UNSAFE = "unsafe"


# A rotation map whose table is mostly swap-hazard species (Pursuit, Arena Trap, Shadow Tag, Magnet Pull) gives the trainee nothing.
MAX_ROTATION_HAZARD_FRACTION = 0.5


@dataclass(frozen=True, slots=True)
class TrainingLine:
    """Whether and how a trainee can train a map, with the member that carries it."""

    mode: TrainingMode
    # The assessment of the member that is exposed to the foe: the trainee itself alone, the finisher in a rotation.
    exposed: TrainingHealthAssessment | None
    reason: str
    partner: object | None = None

    @property
    def viable(self) -> bool:
        return self.mode is not TrainingMode.UNSAFE

    @property
    def needs_heal(self) -> bool:
        return bool(self.exposed is not None and self.exposed.needs_heal)

    @property
    def floor(self) -> int | None:
        return self.exposed.floor if self.exposed is not None else None


def assess_training_line(
    trainee,
    partners,
    encounters,
    *,
    swap_hazard_fraction: float = 0.0,
) -> TrainingLine:
    """Can ``trainee`` train on this table alone, by rotation with one of ``partners``, or not at all?

    Alone: it must survive the worst hit and finish most of the table's fights (``training_independence.assess_trainee``).
    Rotation: the trainee leads and leaves before the foe acts (exposure zero), so it only has to be alive; a partner that could
    train the map alone takes the entry hit and finishes the fight, and the table must not be mostly swap-hazard species.
    The members are assessed as given: pass healed stand-ins to ask "could this ever work", live members to ask "right now".
    """

    from .training_independence import assess_trainee

    alone = assess_trainee(trainee, encounters)
    if alone.viable_when_healed:
        return TrainingLine(TrainingMode.ALONE, alone, alone.reason)
    candidates = []
    for partner in partners or ():
        verdict = assess_trainee(partner, encounters)
        if verdict.viable_when_healed:
            candidates.append((verdict, partner))
    if not candidates:
        return TrainingLine(
            TrainingMode.UNSAFE, alone, f"{alone.reason}; no partner could train this map for it either"
        )
    if swap_hazard_fraction > MAX_ROTATION_HAZARD_FRACTION:
        return TrainingLine(
            TrainingMode.UNSAFE,
            alone,
            f"{alone.reason}; rotation is blocked: {swap_hazard_fraction:.0%} of the table can punish or block a swap-out",
        )
    # Prefer a partner that is healthy enough now; otherwise the first viable one (it needs a heal).
    candidates.sort(key=lambda item: item[0].needs_heal)
    verdict, partner = candidates[0]
    return TrainingLine(
        TrainingMode.ROTATION,
        verdict,
        f"rotation: the trainee leaves before the foe acts and a partner finishes ({verdict.reason})",
        partner,
    )


__all__ = [
    "ENTERS_MID_FIGHT",
    "ExposurePlan",
    "FIGHTS_THE_ENCOUNTER",
    "MAX_ROTATION_HAZARD_FRACTION",
    "SWAPS_OUT_FIRST",
    "SafetyStandard",
    "TrainingLine",
    "TrainingMode",
    "assess_exposure",
    "assess_training_line",
    "hp_floor",
]
