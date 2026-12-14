"""Deterministic search benchmark: a fixed node cap and no time limit, so only speed varies and the result must not.

Usage: PYTHONPATH=. python tools/bench_battle_search.py [--profile]

Prints, for each scenario of ``tools/profile_battle_search.py``, the chosen action and score and the wall time of a search capped at 9,000 nodes. Run it
before and after an optimisation: the ``digest`` line must be identical (same choices and scores), only the seconds drop.
"""

from __future__ import annotations

import cProfile
import hashlib
import pstats
import sys
import time
from dataclasses import replace

from modules import battle_planner
from modules.battle_planner import BattlePlanner
from modules.battle_planner import PlannerMove, PlannerOpponentMove, PlannerSwitch
from tools.profile_battle_search import SCENARIOS, scenario


def _heavy_switch(index, name, hp):
    moves = (
        PlannerMove(0, "Scratch", 4, 6, pp=35),
        PlannerMove(1, "Harden", 0, 0, effect="DEFENSE_UP", pp=30),
        PlannerMove(2, "Leech Life", 5, 7, effect="ABSORB", pp=15),
        PlannerMove(3, "Water Gun", 9, 12, pp=25),
    )
    return PlannerSwitch(index, name, hp, hp, 14, moves=moves, speed=12)


# A Roxanne-shaped decision: a full bench of four-move members against a hard-hitting foe with critical branches.
HEAVY = scenario(
    "boss-like: 5 bench x 4 moves",
    active_hp=41,
    opp_hp=37,
    active_moves=(
        PlannerMove(0, "Pound", 5, 7, pp=35),
        PlannerMove(1, "Water Gun", 10, 13, pp=25),
        PlannerMove(2, "Wing Attack", 6, 8, pp=35),
        PlannerMove(3, "Growl", 0, 0, effect="ATTACK_DOWN", pp=40),
    ),
    opp_moves=(
        PlannerOpponentMove("Rock Throw", 20, 44, accuracy=0.9, critical_damage_max=44),
        PlannerOpponentMove("Tackle", 4, 8),
        PlannerOpponentMove("Harden", 0, 0, effect="DEFENSE_UP"),
        PlannerOpponentMove("Block", 0, 0, effect="MEAN_LOOK"),
    ),
    bench=[
        _heavy_switch(i + 1, n, h) for i, (n, h) in enumerate([("A", 42), ("B", 45), ("C", 34), ("D", 35), ("E", 36)])
    ],
)


def run() -> tuple[str, float, int]:
    base = battle_planner._CAMPAIGN_SEARCH_CONFIG
    battle_planner._CAMPAIGN_SEARCH_CONFIG = replace(
        base, max_nodes=9_000, max_duration_seconds=None, max_wall_seconds=None, cpu_time_budget=False
    )
    digest, total, nodes = hashlib.sha256(), 0.0, 0
    try:
        for name, context in [*SCENARIOS, HEAVY]:
            started = time.perf_counter()
            decision = BattlePlanner().plan(context)
            elapsed = time.perf_counter() - started
            result = getattr(decision, "stochastic_result", None)
            score = getattr(result, "expected_score", None)
            expanded = getattr(result, "expanded_nodes", 0) or 0
            line = f"{name}|{decision.action.name}:{decision.target}|{score!r}|{expanded}|{getattr(result, 'win_probability', None)!r}|{getattr(result, 'loss_probability', None)!r}"
            digest.update(line.encode())
            total += elapsed
            nodes += expanded
            print(f"{name:34s} {decision.action.name}:{decision.target} score={score} nodes={expanded} {elapsed:.2f}s")
    finally:
        battle_planner._CAMPAIGN_SEARCH_CONFIG = base
    return digest.hexdigest()[:12], total, nodes


if __name__ == "__main__":
    if "--profile" in sys.argv:
        profiler = cProfile.Profile()
        profiler.enable()
        digest, total, nodes = run()
        profiler.disable()
        pstats.Stats(profiler).sort_stats("tottime").print_stats(18)
    else:
        digest, total, nodes = run()
    print(f"digest={digest} total={total:.2f}s nodes={nodes} nodes_per_s={nodes / total:.0f}")
