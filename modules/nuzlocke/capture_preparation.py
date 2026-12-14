"""Baseline preparation before a first-encounter capture.

When the party cannot carry captures for enough of a map's wild table
(``capture_coverage``), the bot should lift the members that can be lifted
before spending the area's one encounter, by training on a different map. It
is bounded on purpose:

- one preparation per objective, never a loop;
- it is judged by the carry (the strongest living member): it ends when capture
  coverage is ready or the carry reaches the level cap, and weaker members never
  hold it open (owner's decision, 2026-11-18);
- if the carry is already at the level cap, or no safer map exists, the capture
  simply goes ahead and the planner does its best.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from modules.nuzlocke.training_maps import choose_training_map_options
from modules.nuzlocke.trainer_ceiling import next_milestone_ceiling


@dataclass(frozen=True, slots=True)
class CapturePreparationPlan:
    training_map: tuple[int, int]
    target_level: int
    expected_exp: float
    route_cost: int


_CAPTURE_PREPARATION_MARGIN = 2


def _strongest_wild_level(map_id, encounters_fn: Callable | None) -> int | None:
    """The highest level among the map's land encounters, or ``None`` when the table is unknown or empty."""

    try:
        if encounters_fn is None:
            from modules.nuzlocke.wild_threat import land_encounters_for_map as encounters_fn
        levels = [int(entry.max_level) for entry in encounters_fn(map_id) or ()]
    except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError):
        return None
    return max(levels) if levels else None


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
    ceiling_fn: Callable = next_milestone_ceiling,
    encounters_fn: Callable | None = None,
    reachable_check: Callable | None = None,
    level_cap_fn: Callable | None = None,
    current_map: tuple[int, int] | None = None,
) -> tuple[CapturePreparationPlan | None, str]:
    """Return ``(plan, reason)``; ``plan`` is ``None`` when no preparation should run."""

    target_map = objective_map_id(objective_id)
    if target_map is None:
        return None, "not a first-encounter objective"
    living = [m for m in (party or ()) if not getattr(m, "is_egg", False) and int(getattr(m, "current_hp", 0)) > 0]
    if not living:
        return None, "no living party member"
    # The trainer ceiling is a soft upper bound on how far to train (avoid overleveling past what the next mandatory fight needs); it is not what
    # the capture preparation aims at, and not the level cap (a hard rule, checked below). With no known mandatory trainer there is no bound
    # from it, and the area's own level still gives the target.
    ceiling = ceiling_fn(campaign_facts)
    # A capture needs the carry to survive THIS area, not the next trainer: preparation stops two levels above the strongest wild Pokémon
    # of the capture map (owner, 2026-11-22: Route 101 needs nothing beyond level 5). An unknown table leaves the trainer's level in force.
    area_top = _strongest_wild_level(target_map, encounters_fn)
    if ceiling is None:
        if area_top is None:
            return None, "neither a known mandatory trainer level nor the area's wild levels to prepare toward"
        ceiling = area_top + _CAPTURE_PREPARATION_MARGIN
    elif area_top is not None and area_top + _CAPTURE_PREPARATION_MARGIN < int(ceiling):
        ceiling = area_top + _CAPTURE_PREPARATION_MARGIN
    # The carry (the strongest living member) decides, not the weakest: weaker members cannot be trained by one lead
    # fighting alone, and capture coverage is what the preparation is for. Nothing is left to train only when the carry
    # is already at the level cap.
    if level_cap_fn is None:
        from modules.nuzlocke.resource_runtime import _active_preparation_level_cap_for_runtime as level_cap_fn
    level_cap = level_cap_fn()
    carry = max(int(m.level) for m in living)
    if level_cap is not None:
        ceiling = min(
            int(ceiling), int(level_cap)
        )  # the cap is a hard stop; the ceiling only ever lowers the aim further
    if level_cap is not None and carry >= level_cap:
        return None, f"the strongest member is already at the level cap ({level_cap})"
    if area_top is not None and carry >= int(ceiling) and int(ceiling) == area_top + _CAPTURE_PREPARATION_MARGIN:
        return None, f"the strongest member (level {carry}) already meets the area's preparation level ({ceiling})"
    trainee = min(living, key=lambda m: (int(m.level), int(getattr(m, "total_exp", 0))))
    partners = [m for m in living if m is not trainee]
    if reachable_check is None:
        # The campaign's own reachability (story gates, uncleared mandatory trainers on the way). Run 31 chose
        # Route 116 from Petalburg, beyond Rustboro, and the trip failed with no trainer-safe route.
        from modules.nuzlocke.resource_runtime import _campaign_can_train_on as reachable_check
    # The weakest member's easy map (Route 101 for a Lv3 Wingull) is often nowhere near the objective but right where the bot stands:
    # ``current_map`` (when given) adds the maps near it, and its own map, to the candidates.
    extra = {"also_from": (current_map,)} if current_map is not None else {}
    options = options_fn(
        trainee, target_map, exclude={target_map}, partners=partners, reachable_check=reachable_check, **extra
    )
    if not options:
        return None, "no safe training map from the encounter tables"
    best = options[0]
    return CapturePreparationPlan(best.map_id, int(ceiling), best.expected_exp, best.route_cost), "ok"


__all__ = ["CapturePreparationPlan", "objective_map_id", "plan_capture_preparation"]
