"""Build the no-overleveling training plan for a real party: the glue between the live party and the pure planner.

``plan_capture_training`` turns the living party, the area's wild table, the training maps the campaign can use, the next
boss's roster and the level limits into a ``TrainingPlanOutcome``: per-member target levels (``training_plan``), whether the
plan can actually be carried out (``training_schedule.simulate`` on the real maps), and the first assignment. Every data
source is a parameter, so it is tested with fakes; the controller passes the live ones.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, replace
from typing import Callable, Iterable

from modules.nuzlocke.training_plan import CoveragePlan, MemberCoverage, densify, plan_coverage
from modules.nuzlocke.training_reserve import DEFAULT_RESERVE_GAP, ReserveOutcome, raise_to_floor, reserve_floor
from modules.nuzlocke.training_schedule import Assignment, NoRoute, TrainRoute, choose_assignment, simulate


@dataclass(frozen=True, slots=True)
class TrainingPlanOutcome:
    plan: CoveragePlan
    first: Assignment | NoRoute | None
    carried_out: bool  # the simulation reached every target without anyone passing theirs
    fights: int
    seconds: float
    importance: tuple[tuple[str, float], ...]
    reserve: ReserveOutcome | None = None

    @property
    def targets(self) -> dict[str, int]:
        return dict(self.plan.targets)

    def describe(self) -> str:
        if isinstance(self.first, Assignment):
            first = f"first: {self.first.reason} on {self.first.map_id!r}"
        elif isinstance(self.first, NoRoute):
            first = f"NO ROUTE: {self.first.reason}"
        else:
            first = "nothing to train"
        return (
            f"{self.plan.describe()} carried_out={self.carried_out} sim_fights={self.fights} "
            f"importance={{{', '.join(f'{n}: {v:.2f}' for n, v in self.importance)}}} "
            + (f"{self.reserve.describe()} " if self.reserve is not None else "")
            + f"{first} computed_in={self.seconds:.2f}s"
        )


def _name(member) -> str:
    return str(getattr(member, "nickname", None) or getattr(getattr(member, "species", None), "name", "member"))


def _default_exp_to_reach(member_by_name):
    def exp_to_reach(name: str, level: int) -> int:
        return int(member_by_name[name].species.level_up_type.get_experience_needed_for_level(level))

    return exp_to_reach


# Every level up to this many above a member's current one is a plan option (see ``training_plan.densify``).
DENSE_LEVEL_SPAN = 10


def plan_capture_training(
    party,
    encounters,
    *,
    trainer_level: int | None,
    level_cap: int | None,
    required: float,
    boss_types: Iterable = (),
    train_maps: Iterable[tuple[object, Iterable]] = (),
    member_steps: Callable | None = None,
    member_at_level: Callable | None = None,
    health: Callable | None = None,
    survive_health: Callable | None = None,
    wild_exp: Callable | None = None,
    matchup: Callable | None = None,
    exp_to_reach: Callable | None = None,
    reserve_gap: int | None = DEFAULT_RESERVE_GAP,
    participants_for: Callable | None = None,
    clock: Callable[[], float] = time.perf_counter,
) -> TrainingPlanOutcome | None:
    """The plan to reach ``required`` capture coverage on ``encounters``, or ``None`` when no plan can.

    ``train_maps`` is ``(map_id, encounters)`` for each map the campaign could train on now.
    """

    from modules.nuzlocke.capture_coverage import _member_at_level, coverage_steps
    from modules.nuzlocke.encounter_outlook import matchup_score
    from modules.nuzlocke.training_maps import expected_wild_exp
    from modules.nuzlocke.training_independence import assess_trainee

    member_steps = member_steps or coverage_steps
    member_at_level = member_at_level or _member_at_level
    from modules.nuzlocke.wild_threat import assess_training_health

    # A caller that supplies its own ``health`` supplies the only viability source; the live default asks two questions: can it FINISH the fights
    # (independent / finisher, see training_independence) and can it merely survive one entry hit (a chain member).
    survive_health = survive_health or (health if health is not None else assess_training_health)
    health = health or assess_trainee
    wild_exp = wild_exp or expected_wild_exp
    matchup = matchup or matchup_score
    started = clock()

    members = [
        member
        for member in (party or ())
        if not getattr(member, "is_egg", False) and int(getattr(member, "current_hp", 0)) > 0
    ]
    by_name = {_name(member): member for member in members}
    if not by_name or not encounters:
        return None
    weights: dict[str, int] = {}
    for encounter in encounters:
        weights[encounter.species.name] = weights.get(encounter.species.name, 0) + int(
            getattr(encounter, "encounter_rate", 1) or 1
        )
    boss_types = tuple(boss_types)
    importance: dict[str, float] = {}
    options = []
    for name, member in by_name.items():
        steps = member_steps(member, encounters)
        if not steps:
            continue
        steps = densify(tuple(steps), int(member.level), span=DENSE_LEVEL_SPAN)
        score = matchup(tuple(getattr(member.species, "types", ()) or ()), boss_types) if boss_types else None
        importance[name] = 0.5 if score is None else float(score)
        options.append(MemberCoverage(name, int(member.level), tuple(steps), importance[name]))
    if not options:
        return None
    tables = [(map_id, tuple(table)) for map_id, table in train_maps]
    exp_to_reach = exp_to_reach or _default_exp_to_reach(by_name)

    viability_cache: dict = {}

    def viable(name: str, level: int, map_id, table) -> bool:
        # The schedule is simulated many times (and again for the reserve floor), each time asking the same question about the same
        # member at the same level on the same map: remember the answer.
        key = (name, level, map_id)
        if key not in viability_cache:
            viability_cache[key] = bool(health(member_at_level(by_name[name], level), table).viable_when_healed)
        return viability_cache[key]

    hit_cache: dict = {}

    def survives_a_hit(name: str, level: int, map_id, table) -> bool:
        # A chain member only has to survive the map's worst single wild hit once (it leaves again before it acts): the plain survive test.
        key = (name, level, map_id)
        if key not in hit_cache:
            hit_cache[key] = bool(survive_health(member_at_level(by_name[name], level), table).viable_when_healed)
        return hit_cache[key]

    def routes_at(name: str, levels):
        found = []
        for map_id, table in tables:
            if not table:
                continue
            solo = viable(name, levels[name], map_id, table)
            partners = tuple(other for other in levels if other != name and viable(other, levels[other], map_id, table))
            if solo or partners:
                chain = tuple(
                    other
                    for other in levels
                    if other != name and other not in partners and survives_a_hit(other, levels[other], map_id, table)
                )
                found.append(
                    TrainRoute(
                        map_id,
                        solo,
                        partners,
                        float(wild_exp(table)),
                        chain,
                        participants_for(map_id, table, name) if participants_for is not None else None,
                    )
                )
        return found

    start = {option.name: option.level for option in options}

    # Real experience progress, when the party reports it: it is what lets a member at its target level still assist (room inside its level).
    start_exp = {
        name: float(member.total_exp)
        for name, member in by_name.items()
        if isinstance(getattr(member, "total_exp", None), (int, float))
        and not isinstance(getattr(member, "total_exp", None), bool)
    }
    start_exp = start_exp if len(start_exp) == len(by_name) else None

    def trainable(plan: CoveragePlan) -> bool:
        return simulate(start, dict(plan.targets), routes_at, exp_to_reach, start_exp=start_exp).reached

    plan = plan_coverage(
        options,
        weights,
        required=required,
        trainer_top_level=trainer_level,
        level_cap=level_cap,
        trainable=trainable,
        exp_cost=exp_to_reach,
    )
    if plan is None:
        return None
    reserve = None
    if reserve_gap is not None:
        try:
            # The reserve floor (``training_reserve``): after coverage, raise the weakest members toward the higher of the area's top
            # wild level and the carry's level minus the gap, as far as the schedule can carry it out.
            # "Immediate area" is the objective's own wild table (where the capture happens), not every map the campaign could train on.
            area_top = max([int(getattr(e, "max_level", 0) or 0) for e in encounters], default=None)
            floor = reserve_floor(max(start.values()), area_top, level_cap, reserve_gap)

            def reserve_trainable(candidate) -> bool:
                outcome = simulate(start, dict(candidate), routes_at, exp_to_reach, start_exp=start_exp)
                return outcome.reached and not outcome.exceeded

            reserve = raise_to_floor(dict(plan.targets), start, floor, reserve_trainable, clock=clock)
            if reserve.raised:
                new_targets = dict(reserve.targets)
                plan = replace(
                    plan,
                    targets=reserve.targets,
                    trainees=tuple(
                        name for name, _ in reserve.targets if new_targets[name] > start.get(name, new_targets[name])
                    ),
                    levels_gained=sum(
                        max(0, new_targets[name] - level) for name, level in start.items() if name in new_targets
                    ),
                )
        except Exception:  # the floor is an aid: the coverage plan stands without it
            reserve = None
    targets = dict(plan.targets)
    first = choose_assignment(
        start,
        targets,
        lambda name: routes_at(name, start),
        room=(
            (lambda name: exp_to_reach(name, targets[name] + 1) - 1 - start_exp[name])
            if start_exp is not None
            else None
        ),
    )
    result = simulate(start, targets, routes_at, exp_to_reach, start_exp=start_exp)
    return TrainingPlanOutcome(
        plan=plan,
        first=first,
        carried_out=result.reached and not result.exceeded,
        fights=result.fights,
        seconds=clock() - started,
        importance=tuple(sorted(importance.items())),
        reserve=reserve,
    )


__all__ = ["TrainingPlanOutcome", "plan_capture_training"]
