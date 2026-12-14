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
    # Members that can survive a switch-in hit on this map: in an assisted fight they take part first (a chain), so the finisher's share of the
    # experience is 1 / participants instead of 1 / 2 (``battle_capture_planner.TRAINING_MAX_PARTICIPANTS``).
    chain: tuple[str, ...] = ()
    # How many members share one foe's experience here, lead and finisher included (``participant_limit.plan_participants``): the safe
    # chain length for this map's foes. ``None`` keeps the simulation's own ``max_participants``.
    participants: int | None = None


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


# Experience a member standing AT its target level must still have in hand, below the next level, to take part in a fight (about one wild
# win's share when the fight is split four ways). The level is a coarse measure: a Lv8 member with 100 points left before Lv9 can still
# finish dozens of chained fights without ever leveling.
MIN_EXP_ROOM_TO_PARTICIPATE = 20


def exp_room_at_target(pokemon, target) -> float | None:
    """Experience ``pokemon`` can still gain without passing ``target`` (Lv target + 1 starts at the next threshold), or ``None`` if unknown."""

    try:
        needed = pokemon.species.level_up_type.get_experience_needed_for_level(int(target) + 1)
        return float(needed - 1 - int(pokemon.total_exp))
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def may_participate(level: int, target: int | None, exp_room: float | None = None) -> bool:
    """Whether a member may take part in a preparation fight (lead or switch in): below its target, or at it with room left in the level.

    A member with no target (not part of the plan) is not restricted here. Safety overrides are the caller's, and are logged.
    """

    if target is None or level < target:
        return True
    return level == target and exp_room is not None and exp_room >= MIN_EXP_ROOM_TO_PARTICIPATE


def choose_assignment(
    levels: Mapping[str, int],
    targets: Mapping[str, int],
    routes: Callable[[str], Sequence[TrainRoute]],
    *,
    room: Callable[[str], float] | None = None,
) -> Assignment | NoRoute | None:
    """The next training step, ``NoRoute`` when a trainee cannot be trained without overleveling, ``None`` when done."""

    trainees = sorted(name for name, target in targets.items() if levels.get(name, target) < target)
    if not trainees:
        return None

    def headroom(name: str) -> int:
        return max(0, targets.get(name, levels.get(name, 0)) - levels.get(name, 0))

    def can_assist(name: str) -> bool:
        """A partner needs whole levels below its target, or (when progress is known) enough experience left inside its level."""

        return headroom(name) > 0 or (room is not None and room(name) >= MIN_EXP_ROOM_TO_PARTICIPATE)

    independent = {name: [route for route in routes(name) if route.independent] for name in trainees}
    dependent = [name for name in trainees if not independent[name]]

    if dependent:
        # Independent trainability first: lift the most dependent (lowest level) trainee until its level opens a route.
        name = min(dependent, key=lambda n: (levels[n], n))
        options = []
        for route in routes(name):
            if route.independent:
                continue
            partners = [p for p in route.partners if p != name and can_assist(p)]
            if partners:
                best = max(partners, key=lambda p: (headroom(p), room(p) if room is not None else 0.0, p))
                options.append((headroom(best), route.exp_per_win, route, best))
        if not options:
            return NoRoute(
                tuple(dependent),
                f"{name} (Lv{levels[name]}, target {targets[name]}) has no route it can finish alone and no partner "
                "with headroom to take the hits; helping would overlevel a member past its target",
            )
        _, _, route, partner = max(options, key=lambda item: (item[0], item[1], str(item[2].map_id)))
        return Assignment(
            name,
            route.map_id,
            partner,
            False,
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
    max_participants: int = 4,
    start_exp: Mapping[str, float] | None = None,
) -> SimulationResult:
    """Run the schedule on an abstract model: each win gives its route's experience to the trainee (and a partner), split.

    ``routes_at(member, levels)`` is the member's routes given everyone's current levels; ``exp_to_reach(member, level)`` is the
    total experience needed to be that level. Experience is tracked per member so a fight can cross a level boundary.
    """

    current = dict(levels)
    exp = {name: (start_exp or {}).get(name, exp_to_reach(name, level)) for name, level in current.items()}

    def room(name: str) -> float:
        target = targets.get(name)
        return float("inf") if target is None else exp_to_reach(name, target + 1) - 1 - exp[name]

    result = SimulationResult(levels=current)
    while result.fights < max_fights:
        # Experience room inside a level is only used when the members' real progress is known (``start_exp``): without it every member would
        # look as if it had just reached its level.
        decision = choose_assignment(
            current, targets, lambda name: routes_at(name, current), room=room if start_exp is not None else None
        )
        if decision is None:
            result.reached = True
            break
        if isinstance(decision, NoRoute):
            result.no_route = decision
            break
        route = next(
            r
            for r in routes_at(decision.trainee, current)
            if r.map_id == decision.map_id and r.independent == decision.independent
        )
        participants = [decision.trainee] + ([decision.partner] if decision.partner else [])
        if decision.partner:
            # The chain: other members below their target that survive the entry hit join the fight before the finisher, lowest level first.
            joiners = sorted(
                (
                    name
                    for name in route.chain
                    if name not in participants and name in targets and current[name] < targets[name]
                ),
                key=lambda name: (current[name], name),
            )
            limit = (
                max_participants
                if route.participants is None
                else max(2, min(max_participants, int(route.participants)))
            )
            participants += joiners[: max(0, limit - len(participants))]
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


__all__ = [
    "Assignment",
    "MIN_EXP_ROOM_TO_PARTICIPATE",
    "NoRoute",
    "SimulationResult",
    "TrainRoute",
    "choose_assignment",
    "exp_room_at_target",
    "may_participate",
    "simulate",
]
