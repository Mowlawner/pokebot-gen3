"""The campaign's one way to walk to a tile: the goal-aware navigator.

Campaign code does not use the legacy single-map A* (``navigate_to`` / ``calculate_path``): it cannot follow warps, cannot avoid an unbattled
trainer's sight line and has no ``TrainerMode``, so the rule that ``TrainerMode.AVOID`` is never silently downgraded cannot hold on it.
``tests/test_single_navigation_engine.py`` fails if campaign code calls it. This is the replacement for the one place that still needed a plain
"walk to this tile": a goal (``ReachLocation``) run through ``AgentControlLoop``, trainer-safe and encounter-averse by default.
"""

from __future__ import annotations

from collections.abc import Iterator

from modules.goals import EncounterMode, GoalConstraints, NavigationGoal, ReachLocation, TrainerMode


def walk_to_tile(
    map_id,
    tile,
    *,
    trainer_mode: TrainerMode = TrainerMode.AVOID,
    encounter_mode: EncounterMode = EncounterMode.AVOID,
    allow_trainer_ids: frozenset = frozenset(),
) -> Iterator[object]:
    """Walk to ``tile`` on ``map_id`` (a ``MapRSE``/``MapFRLG`` member or a ``(group, number)`` tuple) with the goal-aware navigator.

    ``allow_trainer_ids`` names trainer hazards the walk may cross (a scene battle the caller owns); every other trainer stays avoided.
    """

    from modules.agent_control import AgentControlLoop, observe_agent

    goal = NavigationGoal(
        ReachLocation((getattr(map_id, "value", map_id), tuple(tile))),
        constraints=GoalConstraints(trainer_mode=trainer_mode, allow_trainer_ids=frozenset(allow_trainer_ids)),
        encounter_mode=encounter_mode,
    )
    return AgentControlLoop(lambda: observe_agent(goal=goal), goal=goal).run()


__all__ = ["walk_to_tile"]
