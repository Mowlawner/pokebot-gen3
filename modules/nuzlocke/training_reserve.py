"""The reserve floor: keep a usable bench by raising the weakest members toward a minimum level, after coverage is decided.

A coverage plan trains as few members as it can (experience is split between everyone who takes part), which leaves a lopsided
party: in supervised run 9 the carry was Lv10 and three members were Lv3-4, so one faint of the carry left nothing that could fight.
The owner's policy (2026-11-18): every member should be roughly as high as the top wild level in the immediate area, and within
about five levels of the carry. The floor is the higher of the two, never above the carry and never above the level cap.

The floor is the second stage of the plan, not part of its cost: coverage is decided first, then each member below the floor
(weakest first) is raised as far as the schedule can actually carry it out (``trainable``), down to nothing. A member that cannot be
raised at all (no route it can finish alone and no partner with headroom) is skipped with its reason, never forced.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable, Iterable, Mapping

DEFAULT_RESERVE_GAP = 5
DEFAULT_BUDGET_SECONDS = 2.0


def reserve_floor(
    carry_level: int | None, area_top_level: int | None, level_cap: int | None, gap: int = DEFAULT_RESERVE_GAP
) -> int | None:
    """The minimum level the policy asks of every member, or ``None`` when there is nothing to anchor it to."""

    if carry_level is None:
        return None
    floor = max(int(area_top_level or 0), int(carry_level) - int(gap))
    floor = min(floor, int(carry_level))
    if level_cap is not None:
        floor = min(floor, int(level_cap))
    return floor if floor > 0 else None


def members_below_floor(
    levels: Iterable[int], area_top_level: int | None, level_cap: int | None, gap: int = DEFAULT_RESERVE_GAP
) -> tuple[int, ...]:
    """The levels (of living, eligible members) that sit under the reserve floor, weakest first.

    The same floor the training plan raises members to, so an incidental wild encounter can ask the same question
    ("is anyone still under the floor?") without a plan being mounted.
    """

    ordered = sorted(int(level) for level in levels)
    if not ordered:
        return ()
    floor = reserve_floor(ordered[-1], area_top_level, level_cap, gap)
    if floor is None:
        return ()
    return tuple(level for level in ordered if level < floor)


@dataclass(frozen=True, slots=True)
class ReserveOutcome:
    floor: int | None
    targets: tuple[tuple[str, int], ...]  # the plan's targets after raising, same member order
    raised: tuple[tuple[str, int, int], ...] = ()  # (member, target before, target after)
    skipped: tuple[tuple[str, str], ...] = ()  # (member, why)

    def describe(self) -> str:
        if self.floor is None:
            return "no reserve floor"
        raised = ", ".join(f"{name} {before}->{after}" for name, before, after in self.raised) or "none raised"
        skipped = "; ".join(f"{name}: {why}" for name, why in self.skipped)
        return f"reserve_floor={self.floor} raised=[{raised}]" + (f" skipped=[{skipped}]" if skipped else "")


def raise_to_floor(
    targets: Mapping[str, int],
    levels: Mapping[str, int],
    floor: int | None,
    trainable: Callable[[Mapping[str, int]], bool],
    *,
    budget_seconds: float = DEFAULT_BUDGET_SECONDS,
    clock: Callable[[], float] = time.perf_counter,
) -> ReserveOutcome:
    """Raise each target below ``floor`` as high as ``trainable`` allows, weakest member first.

    ``trainable(targets)`` says whether the schedule can carry the whole target set out without anyone passing theirs.
    """

    order = tuple(targets)
    if floor is None:
        return ReserveOutcome(None, tuple(targets.items()))
    current = dict(targets)
    raised: list[tuple[str, int, int]] = []
    skipped: list[tuple[str, str]] = []
    started = clock()
    below = sorted(
        (name for name in order if current[name] < floor), key=lambda name: (levels.get(name, current[name]), name)
    )
    for name in below:
        before = current[name]
        timed_out = False
        for goal in range(floor, before, -1):
            if clock() - started > budget_seconds:
                timed_out = True
                break
            attempt = dict(current)
            attempt[name] = goal
            if trainable(attempt):
                current = attempt
                raised.append((name, before, goal))
                break
        if current[name] > before:
            if current[name] < floor:
                skipped.append((name, f"raised only to {current[name]} of {floor}"))
        elif timed_out:
            skipped.append((name, "reserve search ran out of time"))
        else:
            skipped.append(
                (name, f"no way to carry it above {before} (no route it can finish alone, no partner with headroom)")
            )
    return ReserveOutcome(floor, tuple((name, current[name]) for name in order), tuple(raised), tuple(skipped))


__all__ = ["DEFAULT_RESERVE_GAP", "ReserveOutcome", "members_below_floor", "raise_to_floor", "reserve_floor"]
