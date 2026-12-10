import random

from tools.rollout_planner import Foe, Plan, Rollout, Scenario, SimMon, SimMove, evaluate, generate_plans


def move(name, low=0, high=0, accuracy=1.0, effect="HIT", pp=0, physical=True):
    return SimMove(name, low, high, accuracy, physical, effect, pp=pp, crit_chance=0.0)


def scenario(mons, foe_moves, foe_hp=30, foe_speed=10, **kwargs):
    return Scenario(
        mons=tuple(mons), foe=Foe("Foe", foe_hp, foe_hp, foe_speed, tuple(foe_moves)), active=mons[0].name, **kwargs
    )


def mon(name, hp, moves, speed=20, incoming=None):
    return SimMon(name, hp, hp, speed, tuple(moves), incoming or {"Hit": (5, 5)})


def test_fast_attacker_that_one_shots_never_faints():
    strike = move("Strike", 40, 40)
    outcome = Rollout(
        scenario([mon("A", 50, [strike])], [move("Hit", 5, 5)]), Plan("A", None, 0, "Strike"), random.Random(1)
    ).run()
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


def test_a_member_out_of_pp_everywhere_struggles_and_takes_recoil():
    poke = SimMove("Poke", 4, 4, 1.0, True, "HIT", pp=1, crit_chance=0.0)
    scn = scenario([mon("A", 100, [poke])], [move("Hit", 1, 1)], foe_hp=40, foe_speed=1)
    outcome = Rollout(scn, Plan("A", None, 0, "Poke"), random.Random(1)).run()
    assert outcome.won and outcome.turns > 3  # one Poke, then Struggle (5 damage, recoil 1) until it is done
    assert outcome.hp_lost > outcome.turns - 1  # the foe's 1 per turn plus the recoil


def test_handoff_switches_to_the_named_member_after_the_setup():
    sand = move("Sand", effect="ACCURACY_DOWN")
    scn = scenario(
        [mon("A", 100, [sand, move("Poke", 1, 1)]), mon("B", 100, [move("Strike", 60, 60)])],
        [move("Hit", 1, 1)],
        foe_hp=50,
        foe_speed=1,
    )
    outcome = Rollout(scn, Plan("A", "Sand", 1, "Poke", handoff="B"), random.Random(1)).run()
    assert (
        outcome.won and outcome.faints == () and outcome.turns == 3
    )  # setup, the switch (the foe's free action), the knockout


def test_handoff_is_blocked_when_the_foe_trapped_the_member():
    sand = move("Sand", effect="ACCURACY_DOWN")
    block = move("Block", effect="MEAN_LOOK")
    scn = scenario(
        [mon("A", 100, [sand, move("Poke", 1, 1)]), mon("B", 100, [move("Strike", 60, 60)])],
        [block],
        foe_hp=50,
        foe_speed=1,
    )
    outcome = Rollout(scn, Plan("A", "Sand", 1, "Poke", handoff="B"), random.Random(1)).run()
    assert outcome.turns > 3  # B never came in; A kept poking


def test_team_carries_hp_between_fights():
    from tools.rollout_planner import Team, run_team

    strike = move("Strike", 60, 60)
    foe = move("Hit", 10, 10)
    mons = [
        mon("A", 12, [strike], speed=5, incoming={"Hit": (10, 10)}),
        mon("B", 100, [strike], speed=5, incoming={"Hit": (10, 10)}),
    ]
    stage = scenario(mons, [foe], foe_hp=30, foe_speed=30)
    outcome = run_team(Team((stage, stage)), (Plan("A", None, 0, "Strike"), None), random.Random(1))
    # A takes 10 in the first fight (2 left), the foe is first again in the second fight, and A is gone before it acts
    assert outcome.won and outcome.faints == ("A",) and len(outcome.stage_turns) == 2


def test_team_members_are_matched_by_party_index_not_by_name():
    from tools.rollout_planner import rename_by_party_index

    strike = move("Strike", 1, 1)
    scn = scenario(
        [
            SimMon("Nincada", 10, 10, 5, (strike,), {}, party_index=5),
            SimMon("Other", 10, 10, 5, (strike,), {}, party_index=1),
        ],
        [move("Hit", 1, 1)],
    )
    renamed = rename_by_party_index(scn, {5: "Shelly", 1: "Other"})
    assert [mon.name for mon in renamed.mons] == ["Shelly", "Other"] and renamed.active == "Shelly"


def test_a_held_berry_heals_once_when_the_foe_drops_to_half():
    from dataclasses import replace

    poke = move("Poke", 10, 10)
    base = scenario([mon("A", 1000, [poke])], [move("Hit", 1, 1)], foe_hp=40, foe_speed=1)
    plain = Rollout(base, Plan("A", None, 0, "Poke"), random.Random(1)).run().turns
    berried = Rollout(replace(base, foe_berry=10), Plan("A", None, 0, "Poke"), random.Random(1)).run().turns
    assert plain == 4 and berried == 5  # one extra hit to undo the single 10 HP heal


def test_parse_plan_round_trips_the_compact_form():
    from tools.rollout_planner import parse_plan

    assert parse_plan("Shelly/Sand-attack/6/Leech Life") == Plan("Shelly", "Sand-attack", 6, "Leech Life")
    assert parse_plan("Wingull///Water Gun") == Plan("Wingull", None, 0, "Water Gun")
    assert parse_plan("A/Sand/2/Poke/B") == Plan("A", "Sand", 2, "Poke", "B")


def test_assess_plan_says_keep_for_the_best_plan_and_change_for_a_clearly_worse_one():
    from tools.rollout_planner import assess_plan

    strong, weak = move("Strong", 40, 40), move("Weak", 1, 1)
    scn = scenario(
        [mon("A", 30, [strong, weak], incoming={"Hit": (12, 12)}), mon("B", 200, [strong], incoming={"Hit": (12, 12)})],
        [move("Hit", 12, 12)],
        foe_hp=80,
        foe_speed=30,
    )
    good = assess_plan(scn, Plan("A", None, 0, "Strong"), rollouts=200)
    bad = assess_plan(scn, Plan("A", None, 0, "Weak"), rollouts=200)
    assert good["advice"] == "keep"
    assert bad["advice"] == "change" and bad["regret"] > good["regret"]


def test_only_a_foe_lowering_setup_is_ever_followed_by_a_hand_off():
    """Run 115348 planned 'Dustox uses Harden 3 times, then hands off to Seedot': a raised stage is lost on a switch, so those turns buy nothing."""

    harden = move("Harden", effect="DEFENSE_UP")
    growl = move("Growl", effect="ATTACK_DOWN")
    poke = move("Poke", 3, 3)
    plans = generate_plans(scenario([mon("A", 50, [harden, growl, poke]), mon("B", 50, [poke])], [move("Hit", 5, 5)]))
    handoffs = [plan for plan in plans if plan.handoff]
    assert handoffs and all(plan.setup == "Growl" for plan in handoffs)
    assert any(plan.setup == "Harden" and not plan.handoff for plan in plans)  # staying in with Harden is still a plan


def test_a_raised_stage_does_not_survive_a_switch_in_the_simulation():
    harden = move("Harden", effect="DEFENSE_UP")
    poke = move("Poke", 1, 1)
    simulation = Rollout(
        scenario([mon("A", 5000, [harden, poke]), mon("B", 5000, [poke])], [move("Hit", 1, 1)], foe_hp=5000),
        Plan("A", "Harden", 2, "Poke", handoff="B"),
        random.Random(1),
    )
    simulation.run()  # nobody faints inside the turn guard, so A's table is what the switch left
    assert simulation.my_stage.get("A") == {}
