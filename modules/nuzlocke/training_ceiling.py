"""Relax a preparation's training ceiling one member and one level at a time, weakest first (owner, 2026-12-03).

A trainer or boss preparation gives every member a ceiling: a member at or above it may not take experience, so the strong members cannot hog the fights.
Run 174845 showed the other side: the strong members were AT the ceiling (10 and 11, with the cap at 15), the trainees were Lv4-5 and could not fight a wild
Zigzagoon alone, so every encounter ended in an escape, a Center trip and the walk back, with no experience for anyone. The old exit released every target at
once after six fruitless encounters, but its counter lived on the loop object and the controller remounts the loop (so it never reached six), and everyone
being released at once is exactly the strongest member running away with the levels.

The rule here, from the owner:

* a relaxation raises the target of the WEAKEST blocked member by one level (never past the level cap), so the party is lifted from below and the most useful
  member is not the one that ends up at the cap;
* it happens only after ``limit`` encounters in a row without any experience, and the count starts again after each step, so it is staggered, one level at a time;
* members below their target (the trainees) stay the primary training targets: relaxing a blocked member lets it take part, it does not make it the focus;
* nothing to relax (everyone blocked is at the cap) means the old release of all targets stands as the last resort.

The relaxations and the fruitless count are held here, not on the loop object, so a remount does not forget them, and they belong to one objective: a new
objective starts clean. Pure functions plus a small process-wide state; nothing reads the emulator.
"""

from __future__ import annotations

from dataclasses import dataclass

from .training_stall import FruitlessEncounterTracker


@dataclass(frozen=True, slots=True)
class Relaxation:
    identity: object
    name: str
    level: int
    old_target: int
    new_target: int


def blocked_members(levels: dict, targets: dict) -> list:
    """Identities at or above their own target: the members that may not take part."""

    return [
        identity for identity, target in targets.items() if identity in levels and int(levels[identity]) >= int(target)
    ]


def relax_weakest_blocked(levels: dict, targets: dict, cap: int | None, names: dict | None = None) -> Relaxation | None:
    """The one relaxation to make now, or ``None`` when no blocked member can be given room.

    The weakest blocked member (lowest level, then lowest target) gets a target one level above its level, never past ``cap``. Members at the cap cannot be given
    room, and a weaker member that cannot is skipped in favour of the next.
    """

    names = names or {}
    candidates = sorted(
        blocked_members(levels, targets),
        key=lambda identity: (int(levels[identity]), int(targets[identity]), repr(identity)),
    )
    for identity in candidates:
        level = int(levels[identity])
        new_target = level + 1
        if cap is not None and new_target > int(cap):
            continue
        return Relaxation(identity, str(names.get(identity, identity)), level, int(targets[identity]), new_target)
    return None


def next_preparation_target(last_target: int, trainee_levels) -> int:
    """The ceiling for the next preparation round: one level up only once every member that can still train has reached the current one.

    The ceiling used to rise by one every round the party changed, so it climbed to the cap while a weak member stayed far below it (run 101632: five
    members at Lv15, the Seedot trainee at Lv8; owner, 2026-12-04: stop a little before the cap until the others reach the same point). A member counts
    in ``trainee_levels`` when it is alive, is not benched and can attack; with none of them left there is nobody to wait for. If the party stops
    changing at a held ceiling the stall rule hands the fight to the battle plan, so holding cannot loop forever.
    """

    levels = [int(level) for level in trainee_levels]
    if not levels or min(levels) >= int(last_target):
        return int(last_target) + 1
    return int(last_target)


# -- process-wide state, owned by one objective -------------------------------------------------------------------------

_objective = None
_relaxed: dict = {}
shared_tracker = FruitlessEncounterTracker()


def begin_objective(objective_id) -> None:
    """A preparation for ``objective_id`` is starting or restarting: keep what it has learned, forget what another objective learned."""

    global _objective
    if objective_id != _objective:
        _objective = objective_id
        _relaxed.clear()
        shared_tracker.reset()


def record(relaxation: Relaxation) -> None:
    _relaxed[relaxation.identity] = relaxation.new_target


def apply_relaxations(targets: dict) -> dict:
    """``targets`` with the relaxations made so far applied (a relaxation only ever raises a target)."""

    for identity, relaxed in _relaxed.items():
        if identity in targets and int(relaxed) > int(targets[identity]):
            targets[identity] = int(relaxed)
    return targets


def reset() -> None:
    """Forget everything (tests, a new campaign)."""

    global _objective
    _objective = None
    _relaxed.clear()
    shared_tracker.reset()
