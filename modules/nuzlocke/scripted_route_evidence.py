"""Live proof that a trainer cannot be avoided on the way to a scripted objective.

Supervised run 5 stood still at Petalburg Woods (21, 35): the trainer-safe search to the Aqua Grunt scene's trigger found
"No legal route" every time, because the only walkable route crosses Lyle's sight line, and nothing turned that fact into
"prepare for Lyle and fight him first". The route analysis rated the bystanders from a coarser question (reaching the map).

When the bot's own AVOID search to a scripted goal fails, this asks the same navigator one question per hazard trainer:
"if this one trainer's sight line were allowed, would a route exist?" A trainer for whom the answer is yes is what blocks
the route. That is evidence from the live world, not from a model: the failed search and the successful probe use the same
tiles, hazards and constraints, differing only in that allowance. If no single trainer opens a route but allowing all of
them does, they are jointly the cut. If even that fails, the cause is not trainers and nothing is claimed.

The same question is asked for a travel goal (a map target such as Rustboro): when every observed exit toward it is unreachable
under AVOID, the capability probes the hazard trainers the same way (``travel=True``). Supervised run 7 left Petalburg Woods this
way: James's sight line cut the only path to the north exit, nothing was promoted, and the bot cycled between exits.

The evidence feeds the existing bystander promotion (an unavoidable route trainer on a scripted objective is prepared for
and engaged first). It stays diagnostic for anything the probes cannot prove.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable

MAX_PROBED_TRAINERS = 12


class ProbeInconclusive(RuntimeError):
    """A probe search was cancelled or ran out of budget: it proves nothing, in either direction.

    Run 085401 (Petalburg Woods, (16, 38)): the failed search recorded Lyle as the cut at frame 125624, and 38 frames later the same state recorded
    "no trainer" (every probe failing), which erased the evidence, so the promotion that engages Lyle never held. The controller was remounting
    the capability each time, which cancels the worker's searches; a cancelled probe is not "no route".
    """


@dataclass(frozen=True, slots=True)
class ScriptedRouteEvidence:
    """Trainers whose sight lines (individually or jointly) are the only thing blocking a scripted goal's route."""

    map_id: object
    goal: str
    forced_trainer_ids: tuple[str, ...]
    probed_trainer_ids: tuple[str, ...]
    jointly: bool = False
    frame: int | None = None
    reason: str = ""
    travel: bool = False


_INCONCLUSIVE_ERRORS = frozenset({"NavigationSearchCancelled", "NavigationSearchLimitExceeded"})


def hazard_trainer_ids(world, goal_trigger_ids=frozenset()) -> tuple[str, ...]:
    """Affordance ids of the trainer triggers with a sight-line envelope, minus the goal's own trigger."""

    ids = []
    for trigger in getattr(world, "triggers", ()) or ():
        if not getattr(trigger, "hazard_locations", ()):
            continue
        affordance = getattr(trigger, "affordance_id", None)
        is_trainer = getattr(trigger, "hazard_kind", None) == "trainer" or str(affordance or "").startswith(
            ("trainer:", "rom_trainer:")
        )
        if not is_trainer or not affordance:
            continue
        if affordance in goal_trigger_ids or getattr(trigger, "trigger_id", None) in goal_trigger_ids:
            continue
        if affordance not in ids:
            ids.append(affordance)
    return tuple(ids)


def _with_allowed(goal, extra: frozenset):
    constraints = goal.constraints
    allowed = frozenset(getattr(constraints, "allow_trainer_ids", ()) or ()) | extra
    return replace(goal, constraints=replace(constraints, allow_trainer_ids=allowed))


def find_forced_trainers(
    world,
    start,
    goal,
    plan: Callable,
    *,
    goal_trigger_ids=frozenset(),
) -> tuple[tuple[str, ...], tuple[str, ...], bool]:
    """Return ``(forced trainer ids, probed trainer ids, jointly)`` for a failed AVOID search.

    ``plan(world, start, goal)`` must return a route or raise; it is the same planner that failed.
    """

    allowed = frozenset(getattr(goal.constraints, "allow_trainer_ids", ()) or ())
    candidates = tuple(
        trainer_id for trainer_id in hazard_trainer_ids(world, goal_trigger_ids) if trainer_id not in allowed
    )[:MAX_PROBED_TRAINERS]
    if not candidates:
        return (), (), False

    def reachable(extra: frozenset) -> bool:
        try:
            return plan(world, start, _with_allowed(goal, extra)) is not None
        except ProbeInconclusive:
            raise
        except Exception as error:
            # A genuine "no legal route" answer is evidence; a cancelled or budget-limited search is not.
            if type(error).__name__ in _INCONCLUSIVE_ERRORS:
                raise ProbeInconclusive(type(error).__name__) from error
            return False

    # Ask the cheap, decisive question first: does allowing every candidate restore a route at all? When it does not, the cut is not
    # trainers (Route 104's south half, in supervised run 8, is cut off by geometry) and one search replaces one per trainer.
    if not reachable(frozenset(candidates)):
        return (), candidates, False
    single = tuple(
        trainer_id for trainer_id in candidates if len(candidates) > 1 and reachable(frozenset({trainer_id}))
    )
    if single:
        return single, candidates, False
    if len(candidates) == 1:
        return candidates, candidates, False
    # Several trainers are needed together: keep a minimal set by dropping every trainer whose allowance is not needed, so the
    # promotion never claims a trainer the route does not actually cross.
    needed = list(candidates)
    for trainer_id in candidates:
        without = frozenset(needed) - {trainer_id}
        if reachable(without):
            needed.remove(trainer_id)
    return tuple(needed), candidates, len(needed) > 1


def trainer_route_risks(evidence: ScriptedRouteEvidence | None, current_map, cleared: frozenset = frozenset()) -> tuple:
    """Route risks, one per proven trainer, for the promotion logic; empty when the evidence does not apply now.

    Evidence applies on the map it was gathered on. A trainer that has since been cleared is never promoted again.
    """

    from modules.navigation import TrainerAvoidability, TrainerRouteRisk

    if evidence is None or not evidence.forced_trainer_ids or evidence.map_id != current_map:
        return ()
    reason = (
        "the trainer-safe search to the objective failed and allowing "
        + ("these trainers together" if evidence.jointly else "this trainer")
        + " restored a route (live evidence)"
    )
    return tuple(
        TrainerRouteRisk(
            trainer_id=trainer_id,
            avoidability=TrainerAvoidability.UNAVOIDABLE,
            exposed_on_normal_route=True,
            confidence="known",
            reason=reason,
        )
        for trainer_id in evidence.forced_trainer_ids
        if trainer_id not in cleared
    )


__all__ = [
    "MAX_PROBED_TRAINERS",
    "ProbeInconclusive",
    "ScriptedRouteEvidence",
    "find_forced_trainers",
    "hazard_trainer_ids",
    "trainer_route_risks",
]
