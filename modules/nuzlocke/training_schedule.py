"""Who trains next, on which map, with whom: the schedule that carries out a coverage plan without overleveling anyone.

A coverage plan (``training_plan``) gives each member a target level. Carrying it out has two hard facts behind it:

* experience goes to every member that takes part in a fight, split between them, so a partner that helps a weak trainee also
  levels, and a member at its target must not take part at all (``may_participate``);
* a trainee can only gain safely on a map where it can finish fights within the faint bound. That can change as it levels.

The owner's priority (2026-11-18): independent trainability first, then approaching the targets. So:

1. A trainee with no independent route is the one that needs attention first: it is trained on an assisted route (a partner
   with headroom takes the hits) until its own level opens an independent route. A partner is chosen by the most headroom
   (target minus level), because headroom is the budget that assisting spends.
2. When every trainee has an independent route, each trains on its own, fewest sharing experience; the largest remaining
   deficit goes first so the targets are approached together.
3. If a trainee needs help and no partner has headroom, that is reported as ``NoRoute`` with the reason, never worked around by
   quietly overleveling someone. The caller applies its own fallback ladder.

``simulate`` runs the schedule on an abstract experience model so a plan can be shown to be carried out (every trainee reaches
its target, nobody ever exceeds theirs) before it is trusted live; it is also the trainability check for the planner.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Mapping, Sequence


@dataclass(frozen=True, slots=True)
class TrainRoute:
    """A place the trainee could train. ``independent`` means it can finish the fights alone; otherwise ``partners`` are the
    members that could take the hits for it."""

    map_id: object
    independent: bool
    partners: tuple[str, ...] = ()
    exp_per_win: float = 0.0


@dataclass(frozen=True, slots=True)
class Assignment:
    trainee: str
    map_id: object
    partner: str | None
    independent: bool
    reason: str


@dataclass(frozen=True, slots=True)
class NoRoute:
    trainees: tuple[str, ...]
    reason: str


def may_participate(level: int, target: int | None) -> bool:
    """Whether a member may take part in a preparation fight (lead or switch in): not once it is at its target.

    A member with no target (not part of the plan) is not restricted here. Safety overrides are the caller's, and are logged.
    """

    return target is None or level < target


def choose_assignment(
    levels: Mapping[str, int],
    targets: Mapping[str, int],
    routes: Callable[[str], Sequence[TrainRoute]],
) -> Assignment | NoRoute | None:
    """The next training step, ``NoRoute`` when a trainee cannot be trained without overleveling, ``None`` when done."""

    trainees = sorted(name for name, target in targets.items() if levels.get(name, target) < target)
    if not trainees:
        return None

    def headroom(name: str) -> int:
        return max(0, targets.get(name, levels.get(name, 0)) - levels.get(name, 0))

    independent = {name: [route for route in routes(name) if route.independent] for name in trainees}
    dependent = [name for name in trainees if not independent[name]]

    if dependent:
        # Independent trainability first: lift the most dependent (lowest level) trainee until its level opens a route.
        name = min(dependent, key=lambda n: (levels[n], n))
        options = []
        for route in routes(name):
            if route.independent:
                continue
            partners = [p for p in route.partners if p != name and headroom(p) > 0]
            if partners:
                best = max(partners, key=lambda p: (headroom(p), p))
                options.append((headroom(best), route.exp_per_win, route, best))
        if not options:
            return NoRoute(
                tuple(dependent),
                f"{name} (Lv{levels[name]}, target {targets[name]}) has no route it can finish alone and no partner "
                "with headroom to take the hits; helping would overlevel a member past its target",
            )
        _, _, route, partner = max(options, key=lambda item: (item[0], item[1], str(item[2].map_id)))
        return Assignment(
            name, route.map_id, partner, False,
            f"{name} cannot train alone yet: assisted by {partner} (headroom {headroom(partner)})",
        )

    # Everyone can train alone: largest remaining deficit first, so the targets are approached together.
    name = max(trainees, key=lambda n: (targets[n] - levels[n], n))
    route = max(independent[name], key=lambda r: (r.exp_per_win, str(r.map_id)))
    return Assignment(name, route.map_id, None, True, f"{name} trains alone (deficit {targets[name] - levels[name]})")


@dataclass(slots=True)
class SimulationResult:
    levels: dict
    steps: list = field(default_factory=list)  # (fights, trainee, map, partner)
    fights: int = 0
    reached: bool = False
    no_route: NoRoute | None = None
    exceeded: list = field(default_factory=list)  # (member, level, target): must stay empty


def simulate(
    levels: Mapping[str, int],
    targets: Mapping[str, int],
    routes_at: Callable[[str, Mapping[str, int]], Sequence[TrainRoute]],
    exp_to_reach: Callable[[str, int], int],
    *,
    max_fights: int = 20_000,
) -> SimulationResult:
    """Run the schedule on an abstract model: each win gives its route's experience to the trainee (and a partner), split.

    ``routes_at(member, levels)`` is the member's routes given everyone's current levels; ``exp_to_reach(member, level)`` is the
    total experience needed to be that level. Experience is tracked per member so a fight can cross a level boundary.
    """

    current = dict(levels)
    exp = {name: exp_to_reach(name, level) for name, level in current.items()}
    result = SimulationResult(levels=current)
    while result.fights < max_fights:
        decision = choose_assignment(current, targets, lambda name: routes_at(name, current))
        if decision is None:
            result.reached = True
            break
        if isinstance(decision, NoRoute):
            result.no_route = decision
            break
        route = next(
            r for r in routes_at(decision.trainee, current) if r.map_id == decision.map_id and r.independent == decision.independent
        )
        participants = [decision.trainee] + ([decision.partner] if decision.partner else [])
        share = route.exp_per_win / len(participants)
        for member in participants:
            exp[member] += share
            while exp[member] >= exp_to_reach(member, current[member] + 1):
                current[member] += 1
            target = targets.get(member)
            if target is not None and current[member] > target:
                result.exceeded.append((member, current[member], target))
        result.fights += 1
        if not result.steps or result.steps[-1][1:] != (decision.trainee, decision.map_id, decision.partner):
            result.steps.append((result.fights, decision.trainee, decision.map_id, decision.partner))
    return result


__all__ = ["Assignment", "NoRoute", "SimulationResult", "TrainRoute", "choose_assignment", "may_participate", "simulate"]
