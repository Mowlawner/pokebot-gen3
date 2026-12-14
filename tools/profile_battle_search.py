"""Compare campaign battle decisions across search budgets, offline.

Usage: PYTHONPATH=. python tools/profile_battle_search.py [seconds ...]

Runs ``BattlePlanner().plan`` on a spread of trainer and wild scenarios with several time budgets and reports, for
each scenario, the chosen action and how long the search actually took. If a short budget picks the same action as
the 3 s campaign budget everywhere, the long budget is buying nothing but pauses.
"""

from __future__ import annotations

import sys
import time
from dataclasses import replace

from modules import battle_planner
from modules.battle_planner import BattlePlanner, PlannerContext, PlannerMove, PlannerOpponentMove, PlannerSwitch


def switch(index, name, hp, damage=(3, 4)):
    return PlannerSwitch(
        index,
        name,
        hp,
        hp,
        4,
        moves=(PlannerMove(0, "Tackle", damage[0], damage[1]), PlannerMove(1, "Growl", 0, 0, effect="ATTACK_DOWN")),
        speed=10,
    )


def scenario(name, *, active_hp, active_moves, opp_hp, opp_moves, bench, trainer=True, speed=(17, 9)):
    return name, PlannerContext(
        active_name="Lead",
        active_hp=active_hp,
        active_max_hp=active_hp,
        opponent_name="Foe",
        opponent_hp=opp_hp,
        opponent_max_hp=opp_hp,
        moves=active_moves,
        switches=tuple(bench),
        opponent_moves=opp_moves,
        active_speed=speed[0],
        opponent_speed=speed[1],
        is_trainer=trainer,
        is_wild=not trainer,
        can_switch=bool(bench),
        campaign_owned=True,
        opponent_response_facts_complete=True,
        battle_objective="defeat",
    )


STRONG = (
    PlannerMove(0, "Pound", 5, 7),
    PlannerMove(1, "Leer", 0, 0, effect="DEFENSE_DOWN"),
    PlannerMove(2, "Absorb", 11, 14, effect="ABSORB"),
)
WEAK = (PlannerMove(0, "Tackle", 2, 3), PlannerMove(1, "Growl", 0, 0, effect="ATTACK_DOWN"))
FOE = (
    PlannerOpponentMove("Tackle", 4, 5, accuracy=0.95, critical_damage_max=10),
    PlannerOpponentMove("Howl", 0, 0, effect="ATTACK_UP"),
)
HARD = (PlannerOpponentMove("Bite", 8, 10, critical_damage_max=20), PlannerOpponentMove("Tackle", 4, 5))
BENCH = [switch(1, "A", 25), switch(2, "B", 21), switch(3, "C", 17), switch(4, "D", 15), switch(5, "E", 14)]

SCENARIOS = [
    scenario("starter vs rival, no bench", active_hp=24, active_moves=STRONG, opp_hp=20, opp_moves=FOE, bench=[]),
    scenario("starter vs grunt, full bench", active_hp=27, active_moves=STRONG, opp_hp=28, opp_moves=FOE, bench=BENCH),
    scenario("weak lead vs trainer, bench", active_hp=15, active_moves=WEAK, opp_hp=28, opp_moves=FOE, bench=BENCH),
    scenario(
        "hurt lead vs hard hitter, bench", active_hp=9, active_moves=STRONG, opp_hp=28, opp_moves=HARD, bench=BENCH
    ),
    scenario(
        "wild easy, bench", active_hp=24, active_moves=STRONG, opp_hp=14, opp_moves=FOE, bench=BENCH[:2], trainer=False
    ),
    scenario(
        "wild hard, bench", active_hp=16, active_moves=WEAK, opp_hp=30, opp_moves=HARD, bench=BENCH, trainer=False
    ),
    scenario(
        "slower lead vs trainer",
        active_hp=24,
        active_moves=STRONG,
        opp_hp=30,
        opp_moves=HARD,
        bench=BENCH[:3],
        speed=(7, 12),
    ),
]


def run(budgets):
    base = battle_planner._CAMPAIGN_SEARCH_CONFIG
    rows = {}
    for seconds in budgets:
        battle_planner._CAMPAIGN_SEARCH_CONFIG = replace(base, max_duration_seconds=seconds)
        for name, context in SCENARIOS:
            started = time.perf_counter()
            decision = BattlePlanner().plan(context)
            elapsed = time.perf_counter() - started
            result = getattr(decision, "stochastic_result", None)
            quality = (
                f"{getattr(getattr(result, 'category', None), 'value', '?')[:4]}/"
                f"{'safe' if getattr(result, 'is_safe', False) else 'unsafe'}"
            )
            rows.setdefault(name, {})[seconds] = (f"{decision.action.name}:{decision.target}|{quality}", elapsed)
    battle_planner._CAMPAIGN_SEARCH_CONFIG = base
    return rows


if __name__ == "__main__":
    budgets = [float(arg) for arg in sys.argv[1:]] or [0.25, 0.5, 1.0, 3.0]
    rows = run(budgets)
    reference = budgets[-1]
    agree = {seconds: 0 for seconds in budgets}
    for name, by_budget in rows.items():
        cells = "  ".join(f"{seconds:g}s={by_budget[seconds][0]}({by_budget[seconds][1]:.2f}s)" for seconds in budgets)
        print(f"{name:34s} {cells}")
        for seconds in budgets:
            agree[seconds] += by_budget[seconds][0] == by_budget[reference][0]
    print(
        "agreement with the",
        reference,
        "s decision:",
        {seconds: f"{count}/{len(rows)}" for seconds, count in agree.items()},
    )
