"""Time ceilings for the work the frame thread (or its workers) does, set at several times the measured cost.

Each one corresponds to a stall seen in a live run. A failure means a change made that work much slower, not that the
machine is slow: the ceilings leave 4 to 10 times of headroom over the cost measured when they were written.
"""

import sys
import time
from dataclasses import replace

import pytest

sys.path.insert(0, ".")


def _best_of(function, repeats=3):
    best = None
    for _ in range(repeats):
        started = time.perf_counter()
        function()
        elapsed = time.perf_counter() - started
        best = elapsed if best is None else min(best, elapsed)
    return best


def test_overworld_geometry_for_a_trainer_heavy_route_costs_milliseconds():
    from tools.profile_perception import build, one_frame

    tiles, objects = build(60, 60, 12)
    # Measured 0.2 ms; it was 10.5 ms before the tile index was shared (run 39, slowdown B).
    assert _best_of(lambda: one_frame(tiles, objects, (60, 60)), repeats=5) < 0.004


def test_copying_a_search_state_stays_cheap():
    from modules.battle_expectiminimax import SearchMove, SearchState, replace as fast_replace

    state = SearchState(
        player_hp=20,
        player_max_hp=20,
        opponent_hp=10,
        opponent_max_hp=10,
        player_moves=(SearchMove(0, "Tackle", 10, 10),),
        opponent_moves=(SearchMove(0, "Tackle", 5, 5),),
    )

    def many():
        for hp in range(20_000):
            fast_replace(state, opponent_hp=hp % 10)

    # Measured about 0.05 s for 20,000 copies; dataclasses.replace needed about 0.25 s.
    assert _best_of(many) < 0.3


def test_a_single_starter_readiness_assessment_is_quick():
    from tools.profile_readiness import SCENARIOS, build_party
    from modules.trainer_readiness import assess_trainer_checkpoint

    party = build_party()[:1]
    # Measured 0.26 s for the rival and 0.39 s for the grunt (rival slow steps of 2 to 12 s in runs 33 and 34).
    assert _best_of(lambda: assess_trainer_checkpoint(SCENARIOS["rival"], party), repeats=2) < 2.5
    assert _best_of(lambda: assess_trainer_checkpoint(SCENARIOS["grunt"], party), repeats=2) < 4.0


def test_a_campaign_battle_decision_with_a_bench_ends_by_its_node_cap():
    from modules import battle_planner
    from modules.battle_planner import BattlePlanner
    from tools.profile_battle_search import SCENARIOS

    name, context = next(item for item in SCENARIOS if item[0] == "starter vs grunt, full bench")
    config = battle_planner._CAMPAIGN_SEARCH_CONFIG
    assert config.max_nodes <= 12_000 and config.max_duration_seconds <= 2.0
    started = time.perf_counter()
    BattlePlanner().plan(context)
    elapsed = time.perf_counter() - started
    # Measured about 1.0 s (the node cap); it was the full 3.0 s deadline before (runs 37 to 39, slowdowns A and C).
    assert elapsed < 2.2, f"{name}: {elapsed:.2f}s"
