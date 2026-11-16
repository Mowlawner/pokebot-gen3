"""Baseline preparation before a first-encounter capture.

When the party cannot carry captures for enough of a map's wild table
(``capture_coverage``), the bot should lift the members that can be lifted
before spending the area's one encounter, by training on a different map. It
is bounded on purpose:

- one preparation per objective, never a loop;
- the level target is the next mandatory trainer's top level, so it never
  trains past what that trainer asks (the owner's no-overleveling rule);
- if every living member is already at that level, or no safer map exists,
  the capture simply goes ahead and the planner does its best.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from modules.nuzlocke.training_maps import choose_training_map_options
from modules.nuzlocke.trainer_ceiling import next_mandatory_trainer_ceiling


@dataclass(frozen=True, slots=True)
class CapturePreparationPlan:
    training_map: tuple[int, int]
    target_level: int
    expected_exp: float
    route_cost: int


def objective_map_id(objective_id: str | None) -> tuple[int, int] | None:
    """Parse ``obtain_encounter:<group>:<number>``; ``None`` for anything else."""

    if not isinstance(objective_id, str) or not objective_id.startswith("obtain_encounter:"):
        return None
    try:
        _, group, number = objective_id.split(":")[:3]
        return int(group), int(number)
    except ValueError:
        return None


def plan_capture_preparation(
    objective_id: str | None,
    party,
    campaign_facts,
    *,
    options_fn: Callable = choose_training_map_options,
    ceiling_fn: Callable = next_mandatory_trainer_ceiling,
    reachable_check: Callable | None = None,
) -> tuple[CapturePreparationPlan | None, str]:
    """Return ``(plan, reason)``; ``plan`` is ``None`` when no preparation should run."""

    target_map = objective_map_id(objective_id)
    if target_map is None:
        return None, "not a first-encounter objective"
    living = [m for m in (party or ()) if not getattr(m, "is_egg", False) and int(getattr(m, "current_hp", 0)) > 0]
    if not living:
        return None, "no living party member"
    ceiling = ceiling_fn(campaign_facts)
    if ceiling is None:
        return None, "no known mandatory trainer level to prepare toward"
    lowest = min(int(m.level) for m in living)
    if lowest >= ceiling:
        return None, f"every living member is already at the next mandatory trainer's level ({ceiling})"
    trainee = min(living, key=lambda m: (int(m.level), int(getattr(m, "total_exp", 0))))
    partners = [m for m in living if m is not trainee]
    if reachable_check is None:
        # The campaign's own reachability (story gates, uncleared mandatory trainers on the way). Run 31 chose
        # Route 116 from Petalburg, beyond Rustboro, and the trip failed with no trainer-safe route.
        from modules.nuzlocke.resource_runtime import _campaign_can_reach_now as reachable_check
    options = options_fn(trainee, target_map, exclude={target_map}, partners=partners, reachable_check=reachable_check)
    if not options:
        return None, "no safe training map from the encounter tables"
    best = options[0]
    return CapturePreparationPlan(best.map_id, int(ceiling), best.expected_exp, best.route_cost), "ok"


__all__ = ["CapturePreparationPlan", "objective_map_id", "plan_capture_preparation"]
