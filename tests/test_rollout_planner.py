import random

from tools.rollout_planner import Foe, Plan, Rollout, Scenario, SimMon, SimMove, evaluate, generate_plans


def move(name, low=0, high=0, accuracy=1.0, effect="HIT", pp=0, physical=True):
    return SimMove(name, low, high, accuracy, physical, effect, pp=pp, crit_chance=0.0)


def scenario(mons, foe_moves, foe_hp=30, foe_speed=10, **kwargs):
    return Scenario(mons=tuple(mons), foe=Foe("Foe", foe_hp, foe_hp, foe_speed, tuple(foe_moves)), active=mons[0].name, **kwargs)


def mon(name, hp, moves, speed=20, incoming=None):
    return SimMon(name, hp, hp, speed, tuple(moves), incoming or {"Hit": (5, 5)})


def test_fast_attacker_that_one_shots_never_faints():
    strike = move("Strike", 40, 40)
    outcome = Rollout(scenario([mon("A", 50, [strike])], [move("Hit", 5, 5)]), Plan("A", None, 0, "Strike"), random.Random(1)).run()
    assert outcome.won and outcome.faints == () and outcome.turns == 1


def test_accuracy_setup_lowers_foe_hit_rate():
    sand = move("Sand", effect="ACCURACY_DOWN")
    poke = move("Poke", 1, 1)
    foe_hit = move("Hit", 5, 5)
    base = scenario([mon("A", 400, [sand, poke])], [foe_hit], foe_hp=200, foe_speed=1)
    def damage_taken(plan):
        total = 0
        for seed in range(300):
            total += Rollout(base, plan, random.Random(seed)).run().hp_lost
        return total
    assert damage_taken(Plan("A", "Sand", 6, "Poke")) < damage_taken(Plan("A", None, 0, "Poke")) * 0.85


def test_foe_runs_out_of_pp():
    scn = scenario([mon("A", 1000, [move("Poke", 1, 1)])], [move("Hit", 5, 5, pp=2)], foe_hp=40)
    outcome = Rollout(scn, Plan("A", None, 0, "Poke"), random.Random(1)).run()
    assert outcome.hp_lost <= 10 and outcome.won


def test_plans_come_from_move_data_and_include_setup_counts():
    sand = move("Sand", effect="ACCURACY_DOWN")
    plans = generate_plans(scenario([mon("A", 30, [sand, move("Poke", 1, 1)])], [move("Hit", 5, 5)]))
    assert {(plan.setup, plan.count) for plan in plans} == {(None, 0), ("Sand", 2), ("Sand", 4), ("Sand", 6)}


def test_evaluate_prefers_the_plan_that_loses_fewer_members():
    sand = move("Sand", effect="ACCURACY_DOWN")
    poke = move("Poke", 2, 2)
    scn = scenario([mon("A", 40, [sand, poke]), mon("B", 40, [poke])], [move("Hit", 8, 8)], foe_hp=60, foe_speed=1)
    ranked = evaluate(scn, rollouts=200, screen=50, keep=20)
    assert ranked[0].plan.setup == "Sand"


def test_free_opener_skips_the_free_foe_action_on_a_switch():
    from dataclasses import replace

    poke = move("Poke", 40, 40)
    scn = scenario([mon("A", 50, [poke]), mon("B", 50, [poke])], [move("Hit", 5, 5)], foe_hp=30)
    plan = Plan("B", None, 0, "Poke")
    paid = Rollout(scn, plan, random.Random(1)).run()
    free = Rollout(replace(scn, free_opener=True), plan, random.Random(1)).run()
    assert paid.hp_lost > free.hp_lost == 0


def test_lead_table_has_one_row_per_opener_best_first():
    from tools.rollout_planner import lead_table

    strong, weak = move("Strong", 40, 40), move("Weak", 1, 1)
    scn = scenario([mon("Weak", 50, [weak]), mon("Strong", 50, [strong])], [move("Hit", 5, 5)], foe_hp=30)
    rows = lead_table(scn, rollouts=100)
    assert [row.plan.opener for row in rows][0] == "Strong"
    assert len({row.plan.opener for row in rows}) == len(rows) == 2


def test_robust_table_gives_the_dominant_plan_zero_regret():
    from tools.rollout_planner import robust_table

    strong, weak = move("Strong", 40, 40), move("Weak", 1, 1)
    scn = scenario([mon("A", 50, [strong, weak])], [move("Hit", 5, 5)], foe_hp=30)
    rows = robust_table(scn, generate_plans(scn), rollouts=50)
    assert rows[0]["plan"].finisher == "Strong" and rows[0]["regret"] == 0
