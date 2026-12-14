"""Does a cheaper battle search change decisions? Offline, over random campaign-like scenarios.

Usage: PYTHONPATH=. python tools/compare_early_stop.py [count] [reference_seconds] [candidate_seconds]

For each random scenario, runs the campaign planner with the old 3 s / 120,000 node budget (the reference),
then with the candidate configuration, and reports agreement on the chosen action and on safety, plus the time saved.
"""

from __future__ import annotations

import random
import sys
import time
from dataclasses import replace

from modules import battle_planner
from modules.battle_planner import BattlePlanner, PlannerContext, PlannerMove, PlannerOpponentMove, PlannerSwitch


def random_context(rng: random.Random) -> PlannerContext:
    def move_set():
        base = rng.randint(2, 14)
        moves = [PlannerMove(0, "Strike", base, base + rng.randint(1, 3), accuracy=rng.choice((0.95, 1.0)))]
        if rng.random() < 0.7:
            moves.append(PlannerMove(1, "Second", max(1, base - 2), base + 1))
        if rng.random() < 0.5:
            moves.append(PlannerMove(len(moves), "Growl", 0, 0, effect="ATTACK_DOWN"))
        return tuple(moves)

    bench = []
    for index in range(1, rng.randint(1, 5) + 1):
        hp = rng.randint(10, 30)
        bench.append(
            PlannerSwitch(
                index,
                f"B{index}",
                hp,
                hp,
                rng.randint(2, 12),
                moves=(PlannerMove(0, "Tackle", rng.randint(2, 8), rng.randint(5, 10)),),
                speed=rng.randint(5, 20),
            )
        )
    foe_damage = rng.randint(3, 12)
    active_hp = rng.randint(8, 32)
    trainer = rng.random() < 0.6
    return PlannerContext(
        active_name="Lead",
        active_hp=active_hp,
        active_max_hp=max(active_hp, 20),
        opponent_name="Foe",
        opponent_hp=rng.randint(10, 36),
        opponent_max_hp=40,
        moves=move_set(),
        switches=tuple(bench),
        opponent_moves=(
            PlannerOpponentMove(
                "Hit", foe_damage, foe_damage + rng.randint(0, 3), accuracy=0.95, critical_damage_max=foe_damage * 2
            ),
        ),
        active_speed=rng.randint(5, 20),
        opponent_speed=rng.randint(5, 20),
        is_trainer=trainer,
        is_wild=not trainer,
        can_switch=bool(bench),
        campaign_owned=True,
        opponent_response_facts_complete=True,
        battle_objective="defeat",
    )


def decide(context, config):
    battle_planner._CAMPAIGN_SEARCH_CONFIG = config
    started = time.perf_counter()
    decision = BattlePlanner().plan(context)
    elapsed = time.perf_counter() - started
    result = getattr(decision, "stochastic_result", None)
    return f"{decision.action.name}:{decision.target}", bool(getattr(result, "is_safe", False)), elapsed


if __name__ == "__main__":
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 40
    full_seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 3.0
    base = battle_planner._CAMPAIGN_SEARCH_CONFIG
    reference_config = replace(base, max_nodes=120_000, max_duration_seconds=full_seconds)  # the old campaign budget
    # With no candidate argument the candidate is the configuration now shipped in battle_planner.
    early_config = base if len(sys.argv) <= 3 else replace(base, max_duration_seconds=float(sys.argv[3]))
    rng = random.Random(20261117)
    action_same = safety_same = 0
    full_total = early_total = 0.0
    flips = []
    for index in range(count):
        context = random_context(rng)
        full_action, full_safe, full_time = decide(context, reference_config)
        early_action, early_safe, early_time = decide(context, early_config)
        full_total += full_time
        early_total += early_time
        action_same += full_action == early_action
        safety_same += full_safe == early_safe
        if full_action != early_action or full_safe != early_safe:
            flips.append((index, full_action, full_safe, early_action, early_safe))
    battle_planner._CAMPAIGN_SEARCH_CONFIG = base
    print(f"{count} scenarios: same action {action_same}/{count}, same safety verdict {safety_same}/{count}")
    print(f"mean search time: full {full_total / count:.2f}s, candidate {early_total / count:.2f}s")
    for flip in flips[:10]:
        print("  differs:", flip)
