"""The standing decision "train member X": made once, kept until it is done or the situation stops supporting it.

A person who wants a Pokémon trained puts it in front and leaves it there until it reaches the level they want, and changes the plan
only when the situation no longer supports good training (nothing safe to fight, the member cannot finish fights, it is gone).
Re-deriving the lead from the current party at every boundary made the lead thrash (a run saw it move through slots 0, 1, 2, 0, 2
and 3 inside 13 minutes) and let a "lowest level leads" rule run the trainee-first opening whether or not anyone had decided that
member needed the experience.

This module is pure. The caller supplies one :class:`TrainingMember` per living candidate; the ledger returns the assignment to keep
(or none), the member on deck for when it ends, and the reason for any change. Nothing here reads the emulator.

Release conditions, and only these:
* the member is gone (not in the party, fainted, an egg);
* it reached its target level;
* the situation no longer supports training it (``supports`` false, with the caller's reason: no foe here it can safely fight or
  finish, the area's foes teach it nothing).
Low HP is not a release: the member is healed and resumes. A better candidate appearing is not a release either.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Hashable, Iterable


@dataclass(frozen=True, slots=True)
class TrainingMember:
    """One living candidate, as the caller sees it now."""

    identity: Hashable
    party_index: int
    level: int
    target_level: int | None
    alive: bool = True
    supports: bool = True
    support_reason: str = ""
    matchup_score: float = 0.0
    hp_ratio: float = 1.0
    # How much the next boss fight leans on this member (``boss_plan.counter_weights``). Within the level band the counters train first.
    boss_priority: float = 0.0

    @property
    def deficit(self) -> int:
        return 0 if self.target_level is None else max(0, int(self.target_level) - int(self.level))


@dataclass(frozen=True, slots=True)
class TrainingAssignment:
    identity: Hashable
    target_level: int
    assigned_at_level: int
    reason: str


@dataclass(frozen=True, slots=True)
class AssignmentOutcome:
    assignment: TrainingAssignment | None
    on_deck: Hashable | None
    changed: bool
    note: str


def _trainable(member: TrainingMember) -> bool:
    return member.alive and member.supports and member.deficit > 0 and member.hp_ratio > 0.0


def _rank(member: TrainingMember) -> tuple:
    # The boss's counters first (every member's target already sits inside the level band, so this only orders who reaches it first), then the
    # largest deficit (the member that needs the most), then the best matchup, then the healthiest, then the lowest slot.
    return (member.boss_priority, member.deficit, member.matchup_score, member.hp_ratio, -member.party_index)


def release_reason(assignment: TrainingAssignment, member: TrainingMember | None) -> str | None:
    """Why the standing assignment ends now, or ``None`` when it stands."""

    if member is None or not member.alive:
        return "the trainee is gone or has fainted"
    if member.target_level is not None and int(member.level) >= int(member.target_level):
        return f"the trainee reached its target level {member.target_level}"
    if int(member.level) >= int(assignment.target_level):
        return f"the trainee reached the level {assignment.target_level} it was assigned to"
    if not member.supports:
        return f"the situation no longer supports training it: {member.support_reason or 'no reason given'}"
    return None


def maintain(current: TrainingAssignment | None, members: Iterable[TrainingMember]) -> AssignmentOutcome:
    """Keep the standing assignment while it holds; otherwise choose the next trainee and the one on deck."""

    roster = list(members)
    by_identity = {member.identity: member for member in roster}
    note = ""
    if current is not None:
        why = release_reason(current, by_identity.get(current.identity))
        if why is None:
            deck = [
                member
                for member in sorted(roster, key=_rank, reverse=True)
                if _trainable(member) and member.identity != current.identity
            ]
            return AssignmentOutcome(current, deck[0].identity if deck else None, False, "standing assignment holds")
        note = f"released: {why}"
    ranked = [member for member in sorted(roster, key=_rank, reverse=True) if _trainable(member)]
    if not ranked:
        return AssignmentOutcome(None, None, current is not None, note or "nobody needs or can be trained here")
    chosen = ranked[0]
    assignment = TrainingAssignment(
        chosen.identity,
        int(chosen.target_level),
        int(chosen.level),
        f"deficit {chosen.deficit} to level {chosen.target_level}",
    )
    started = f"assigned slot {chosen.party_index}: {assignment.reason}"
    return AssignmentOutcome(
        assignment,
        ranked[1].identity if len(ranked) > 1 else None,
        True,
        f"{note}; {started}" if note else started,
    )


__all__ = ["AssignmentOutcome", "TrainingAssignment", "TrainingMember", "maintain", "release_reason"]
