"""Plan which party members to train, to what level, so the party covers an area's wild table without overleveling anyone.

Capture preparation exists to make the party able to carry the area's captures (``capture_coverage``). Coverage is combined
across members: each species needs one member that can carry it within the faint bound, and a member's coverage grows with
its level. So there are usually several ways to reach the required share, and they differ a lot in cost: raising the sturdy
member far past what the next mandatory trainer asks, or raising a smaller member a few levels (supervised run 6 trained
Mudkip from 9 to 13 when Wurmple 4 to 8 covered the same gap; ``tools/plan_combined_coverage.py``).

This module chooses the plan. It is pure: the caller supplies, per member, the levels at which its coverage grows. The cost
is lexicographic, most important first, following the owner's rules (2026-11-18):

1. going past the boss's level cap, weighted by how likely the member is to be used against the boss (a member over the cap
   cannot be used in that fight);
2. going past the next mandatory trainer's top level, a soft constraint: a plan that stays within it wins whenever one
   exists, otherwise the least bad plan that exceeds it wins; weighted so a member likely to face the boss costs more than one
   that will not;
3. the total experience the plan needs (levels, when the caller gives no experience table);
4. the largest experience any one member needs (a plan that spreads the levels beats one member carrying them: EXP is cheapest and
   most useful on the members that are furthest behind);
5. redundancy, the weight of species covered by more than one member (more is better).

A member that is already above the trainer's level is not charged for what it already is, only for what training adds.

Owner, 2026-12-02: the earlier rule 3, "fewer members sharing experience is better", is gone. It is what made the plan prefer one sturdy member
carrying every fight (Treecko 7 to 14 to cover a Taillow) while the others, who need experience immediately to become viable, were only raised
to a late reserve floor. Now the total levels gained decides, then the largest single gain. Every level is an option for every member
(``densify``): the sturdy member's target is the smallest room the schedule needs to host the others' training, not the next coverage step.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from typing import Callable, Iterable, Mapping

SOFT_WEIGHT_FLOOR = 0.25  # even a member that will not face the boss costs something to overlevel
SEARCH_LIMIT = 400_000


@dataclass(frozen=True, slots=True)
class MemberCoverage:
    """One member's coverage as a function of its level.

    ``steps`` lists ``(level, species covered)`` at each level where the covered set changes; the first entry is the
    member's current level and what it covers now. ``importance`` is 0..1: how likely the member is to be used against
    the boss (so how costly it is to overlevel).
    """

    name: str
    level: int
    steps: tuple[tuple[int, frozenset], ...]
    importance: float = 0.5


@dataclass(frozen=True, slots=True)
class CoveragePlan:
    targets: tuple[tuple[str, int], ...]  # member name -> target level (equal to its level if it is not trained)
    covered_share: float
    covers: tuple[tuple[str, tuple[str, ...]], ...]  # species -> members covering it under this plan
    trainees: tuple[str, ...]
    levels_gained: int
    exceeds_cap: bool
    exceeds_trainer_level: bool
    cost: tuple
    trainable: bool = True  # False when no plan passed the caller's trainability check

    def target_of(self, name: str) -> int | None:
        return dict(self.targets).get(name)

    def describe(self) -> str:
        moves = (
            ", ".join(f"{name}->{level}" for name, level in self.targets if name in self.trainees)
            or "no training needed"
        )
        covers = "; ".join(f"{species}: {'+'.join(who) or 'nobody'}" for species, who in self.covers)
        flags = []
        if self.exceeds_cap:
            flags.append("EXCEEDS LEVEL CAP")
        if self.exceeds_trainer_level:
            flags.append("exceeds the next trainer's level")
        if not self.trainable:
            flags.append("no trainable plan: best by cost")
        return (
            f"train [{moves}] covered={self.covered_share:.0%} levels_gained={self.levels_gained} "
            f"covers=[{covers}]" + (f" flags={flags}" if flags else "")
        )


def densify(steps: tuple[tuple[int, frozenset], ...], level: int, *, span: int) -> tuple[tuple[int, frozenset], ...]:
    """Every level from ``level`` through ``level + span`` (and through the member's last coverage step) as a plan option.

    ``steps`` lists only the levels where coverage changes, so a plan could only ever choose a member's level from those. That is wrong for a member
    that must host other members' training: assisting Dale from 3 to 9 needs Treecko to have room to gain a few levels (to 9), but the only target
    on offer was the next coverage step (14), so the plan overleveled the starter by five levels to give it room it never needed (offline Route 104
    check, 2026-12-02). With every level on offer, the plan takes the smallest room the schedule can actually carry out.
    """

    if not steps:
        return steps
    last = max(steps[-1][0], level + span)
    dense = []
    covered: frozenset = steps[0][1]
    index = 0
    for current in range(level, last + 1):
        while index < len(steps) and steps[index][0] <= current:
            covered = steps[index][1]
            index += 1
        dense.append((current, covered))
    return tuple(dense)


def _cost(choice, members, weights, trainer_top_level, level_cap, exp_cost=None):
    """The lexicographic cost tuple. With ``exp_cost(name, level)`` the "gained" terms are experience, not levels.

    Levels are the wrong currency across members: a level costs far more experience on a medium-slow starter at 14 than on a medium-fast
    Zigzagoon at 5, and the experience is what the schedule has to earn (and what the sturdy member absorbs when it hosts the others' training).
    """

    cap_cost = soft_cost = 0.0
    trainees = gained = largest = 0
    effort = biggest = 0
    for (level, _), member in zip(choice, members):
        if level > member.level:
            trainees += 1
            gained += level - member.level
            largest = max(largest, level - member.level)
            if exp_cost is not None:
                spent = max(0, int(exp_cost(member.name, level)) - int(exp_cost(member.name, member.level)))
                effort += spent
                biggest = max(biggest, spent)
        if level_cap is not None and level > level_cap:
            cap_cost += (0.25 + 0.75 * member.importance) * (level - max(level_cap, member.level))
        if trainer_top_level is not None:
            soft_cost += (SOFT_WEIGHT_FLOOR + (1.0 - SOFT_WEIGHT_FLOOR) * member.importance) * max(
                0, level - max(trainer_top_level, member.level)
            )
    counts: dict = {}
    for _, covered in choice:
        for species in covered:
            counts[species] = counts.get(species, 0) + 1
    redundancy = sum(weights[species] * (min(count, 2) - 1) for species, count in counts.items() if count > 1)
    if exp_cost is not None:
        return (round(cap_cost, 6), round(soft_cost, 6), effort, biggest, -redundancy), trainees, gained
    return (round(cap_cost, 6), round(soft_cost, 6), gained, largest, -redundancy), trainees, gained


def plan_coverage(
    members: Iterable[MemberCoverage],
    weights: Mapping[str, int],
    *,
    required: float,
    trainer_top_level: int | None = None,
    level_cap: int | None = None,
    trainable: Callable[[CoveragePlan], bool] | None = None,
    exp_cost: Callable[[str, int], int] | None = None,
) -> CoveragePlan | None:
    """The best plan reaching ``required`` coverage, or ``None`` when no combination of levels reaches it.

    ``trainable(plan)`` lets the caller reject plans whose trainees have no safe way to gain the levels (independent
    trainability); candidates are tried in cost order. If none passes, the cheapest plan is returned with
    ``trainable=False`` so the caller can see why and decide, never silently dropped.
    """

    members = [member for member in members if member.steps]
    total = sum(weights.values())
    if not members or total <= 0:
        return None
    size = 1
    for member in members:
        size *= len(member.steps)
    if size > SEARCH_LIMIT:
        # Keep the search bounded: a member whose coverage never changes adds one step already; drop the rest of the
        # long-tailed steps (the highest levels) of the members with the most of them.
        members = [
            MemberCoverage(m.name, m.level, m.steps[: max(2, int(SEARCH_LIMIT ** (1 / len(members))))], m.importance)
            for m in members
        ]
    candidates = []
    for choice in itertools.product(*[member.steps for member in members]):
        union = set().union(*[covered for _, covered in choice])
        share = sum(weights[species] for species in union if species in weights) / total
        if share < required:
            continue
        cost, trainees, gained = _cost(choice, members, weights, trainer_top_level, level_cap, exp_cost)
        candidates.append((cost, choice, share, gained))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])

    def build(item, ok: bool) -> CoveragePlan:
        cost, choice, share, gained = item
        targets = tuple((member.name, level) for (level, _), member in zip(choice, members))
        covers = tuple(
            (
                species,
                tuple(member.name for (_, covered), member in zip(choice, members) if species in covered),
            )
            for species in weights
        )
        trainees = tuple(member.name for (level, _), member in zip(choice, members) if level > member.level)
        return CoveragePlan(
            targets=targets,
            covered_share=share,
            covers=covers,
            trainees=trainees,
            levels_gained=gained,
            exceeds_cap=cost[0] > 0,
            exceeds_trainer_level=cost[1] > 0,
            cost=cost,
            trainable=ok,
        )

    if trainable is None:
        return build(candidates[0], True)
    for item in candidates:
        plan = build(item, True)
        if trainable(plan):
            return plan
    return build(candidates[0], False)


__all__ = ["CoveragePlan", "MemberCoverage", "densify", "plan_coverage"]
