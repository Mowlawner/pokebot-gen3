"""The navigation searches return exactly what they returned before the frame-time work (perf/frame-hitches, 2026-12-11).

The frame bench put the in-frame route searches (``GoalAwareNavigator.plan`` and ``plan_many_locations``) among the top causes of slow frames,
and the fixes rewrote their hot loops (constant work hoisted out of the neighbour loop, ``Direction`` hashed in C, per-map tile build locks).
Those changes must not change a single decision, so this test replays a fixed set of real searches on FireRed's own maps (Viridian Forest,
Pewter City, Route 2, Viridian City; static ROM data, no live perception) and compares every action list, destination and metric with
``tests/golden/navigation_search_firered.json``, which was recorded from the code at 570f6b15, before any of the changes.

Re-record (only for an intended behaviour change): ``NAVIGATION_GOLDEN_RECORD=1 python -m pytest --run-emulator tests/test_navigation_search_equivalence.py``.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
from pathlib import Path

import pytest

pytestmark = pytest.mark.emulator

STATE = Path(__file__).parent / "states" / "firered" / "viridian_forest_south_half_sammy_cuts_the_way_to_pewter.ss1"
GOLDEN = Path(__file__).parent / "golden" / "navigation_search_firered.json"
MAPS = ("VIRIDIAN_FOREST", "PEWTER_CITY", "ROUTE2", "VIRIDIAN_CITY")
PAIRS_PER_MAP = 8
SEED = 20261211


@pytest.fixture(scope="module")
def firered():
    from tests.utility import _load_test_state

    _load_test_state(STATE)
    from modules.map_data import MapFRLG
    from modules.overworld import prewarm_static_map_observation

    maps = {name: MapFRLG[name].value for name in MAPS}
    for map_id in maps.values():
        prewarm_static_map_observation(map_id)
    return maps


def _observation(map_id, start):
    from modules.map_path import Direction
    from modules.overworld import OverworldObservation, _static_map_observations

    static = _static_map_observations[map_id]
    return OverworldObservation(
        map_id=map_id,
        player_coordinates=start,
        facing=Direction.South,
        controllable=True,
        tiles=static.tiles,
        warps=static.warps,
        objects=(),
        triggers=static.triggers,
        transitions=static.transitions,
        dynamic_blocked_coordinates=frozenset(),
        player_elevation=3,
        player_current_elevation=3,
    )


def _action(action) -> list:
    return [
        action.action_type.name,
        action.direction.name if action.direction is not None else None,
        list(action.source) if action.source is not None else None,
        repr(action.destination),
        action.transition_kind,
        bool(action.run),
    ]


def _plan_record(plan) -> dict:
    metrics = plan.metrics
    return {
        "actions": [_action(action) for action in plan.actions],
        "destination": repr(plan.destination),
        "metrics": None if metrics is None else repr(metrics),
        "candidates": [repr(candidate) for candidate in plan.candidate_metrics],
        "forced": bool(plan.forced_trainer_exposure),
    }


def _attempt(call) -> dict:
    try:
        return _plan_record(call())
    except Exception as error:  # the failure (kind and message) is part of the behaviour
        return {"error": f"{type(error).__name__}: {error}"}


def _searches(maps) -> dict:
    from modules.goals import EncounterMode, GoalConstraints, NavigationGoal, ReachLocation, ReachWarp, TrainerMode
    from modules.navigation import GoalAwareNavigator, NavigationWorld
    from modules.overworld import _static_map_observations

    results: dict = {}
    for name, map_id in maps.items():
        static = _static_map_observations[map_id]
        walkable = sorted(
            tile.location[1] if isinstance(tile.location[0], tuple) else tuple(tile.location)
            for tile in static.tiles
            if not tile.blocked
        )
        rng = random.Random(f"{SEED}:{name}")
        pairs = [(rng.choice(walkable), rng.choice(walkable)) for _ in range(PAIRS_PER_MAP)]
        constraints = GoalConstraints(trainer_mode=TrainerMode.AVOID)
        for index, (start, target) in enumerate(pairs):
            navigator = GoalAwareNavigator(NavigationWorld.from_overworld(_observation(map_id, start)))
            for mode in (EncounterMode.AVOID, EncounterMode.MOSTLY_AVOID, EncounterMode.SEEK):
                for algorithm in ("dijkstra", "astar"):
                    goal = NavigationGoal(ReachLocation((map_id, target)), constraints=constraints, encounter_mode=mode)
                    results[f"{name}/pair{index}/{mode.name}/{algorithm}"] = _attempt(
                        lambda: navigator.plan((map_id, start), goal, algorithm=algorithm)
                    )
            targets = tuple((map_id, coordinate) for _, coordinate in pairs[:5])
            many = None
            try:
                many = navigator.plan_many_locations((map_id, start), targets, constraints=constraints)
                results[f"{name}/pair{index}/many"] = {
                    repr(k): _plan_record(v) for k, v in sorted(many.items(), key=repr)
                }
            except Exception as error:
                results[f"{name}/pair{index}/many"] = {"error": f"{type(error).__name__}: {error}"}
        # Warps and connections: these goals carry an exact final facing, so the search emits turns (the orientation branch).
        start = pairs[0][0]
        navigator = GoalAwareNavigator(NavigationWorld.from_overworld(_observation(map_id, start)))
        for t_index, transition in enumerate(sorted(static.transitions, key=repr)[:6]):
            goal = NavigationGoal(
                ReachWarp(
                    destination_map=transition.destination[0], destination=transition.destination, warp=transition
                ),
                constraints=constraints,
            )
            results[f"{name}/warp{t_index}"] = _attempt(lambda: navigator.plan((map_id, start), goal))
    return results


def _fingerprint(value) -> dict:
    """A search's exact result as a SHA-256 of its canonical JSON, with a readable summary beside it (the full records were 1 MB)."""

    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"))
    if "error" in value:
        summary = value["error"][:120]
    elif "actions" in value:
        summary = f"{len(value['actions'])} actions to {value['destination']}"
    else:
        summary = f"{len(value)} targets"
    return {"sha256": hashlib.sha256(canonical.encode()).hexdigest(), "summary": summary}


def test_the_searches_return_what_they_returned_before(firered):
    results = {key: _fingerprint(value) for key, value in _searches(firered).items()}
    if os.environ.get("NAVIGATION_GOLDEN_RECORD") == "1":
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(json.dumps(results, indent=0, sort_keys=True) + "\n")
        pytest.skip(f"recorded {len(results)} searches to {GOLDEN.name}")
    golden = json.loads(GOLDEN.read_text())
    assert sorted(results) == sorted(golden)
    different = [key for key in golden if results[key] != golden[key]]
    assert not different, f"{len(different)} of {len(golden)} searches changed, first: {different[:5]}"
    # The set must exercise both outcomes, or it proves little (at 570f6b15: 233 plans, up to 166 actions, 21 with turns, 15 "No legal route").
    assert sum(" actions to " in value["summary"] or " targets" in value["summary"] for value in golden.values()) > 100
    assert any(value["summary"].startswith("NavigationError") for value in golden.values())
