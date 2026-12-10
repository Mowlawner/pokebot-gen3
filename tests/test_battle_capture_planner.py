import math
import unittest
from dataclasses import replace
from types import SimpleNamespace

from modules.battle_capture_planner import (
    CaptureConfig,
    choose_capture_plan,
    describe_switch_candidates,
    evaluate_capture_plans,
)
from modules.battle_planner import (
    BattlePlanner,
    PlannerAction,
    PlannerConfidence,
    PlannerContext,
    PlannerDecisionClass,
    PlannerMove,
    PlannerOpponentMove,
    PlannerSafety,
    PlannerSwitch,
    RecoveryItem,
)


def catch_probability(hp: int, max_hp: int, rate: int = 255, ball: float = 1.0) -> float:
    """The Gen III catch formula, so these tests use realistic odds."""

    a = (3 * max_hp - 2 * hp) * rate * ball / (3 * max_hp)
    if a >= 255:
        return 1.0
    b = 1048560 / math.sqrt(math.sqrt(16711680 / a))
    return (b / 65536) ** 4


def ball(quantity: int):
    return RecoveryItem(SimpleNamespace(name="Poke Ball"), quantity, 0, True)


def capture_context(**changes) -> PlannerContext:
    max_hp = changes.pop("target_max_hp", 19)
    values = dict(
        active_name="Lead",
        active_hp=40,
        active_max_hp=40,
        opponent_name="Wurmple",
        opponent_hp=19,
        opponent_max_hp=max_hp,
        moves=(PlannerMove(0, "Tackle", 3, 4),),
        items=(ball(5),),
        opponent_moves=(PlannerOpponentMove("Tackle", 3, 5, accuracy=0.95, critical_damage_max=10),),
        active_speed=20,
        opponent_speed=10,
        is_wild=True,
        capture_target=True,
        capture_available=True,
        capture_ball_count=5,
        battle_objective="capture",
        campaign_owned=True,
        opponent_response_facts_complete=True,
        capture_probability_for_state=lambda state, item: catch_probability(state.opponent_hp, max_hp),
    )
    values.update(changes)
    return PlannerContext(**values)


class CapturePlanChoiceTests(unittest.TestCase):
    def test_a_sturdy_lead_weakens_the_target_before_throwing(self):
        choice = choose_capture_plan(capture_context())

        self.assertIsNotNone(choice)
        self.assertGreater(choice.plan.weaken_turns, 0)
        self.assertEqual(choice.plan.move_name, "Tackle")
        self.assertGreater(choice.plan.capture_probability, 0.95)
        self.assertEqual(choice.plan.target_ko_probability, 0.0)

    def test_weakening_beats_throwing_at_full_hp(self):
        plans, _ = evaluate_capture_plans(capture_context())
        throw_now = next(plan for plan in plans if plan.weaken_turns == 0)
        best = max(plans, key=lambda plan: plan.capture_probability)

        self.assertGreater(best.capture_probability, throw_now.capture_probability + 0.1)

    def test_a_target_already_low_is_thrown_at_not_attacked(self):
        choice = choose_capture_plan(capture_context(opponent_hp=3))

        self.assertEqual(choice.plan.weaken_turns, 0)
        self.assertEqual(choice.plan.first_action, "throw")

    def test_a_move_that_would_knock_out_the_target_is_not_used(self):
        # 8-12 damage against 10 HP knocks the target out most of the time.
        choice = choose_capture_plan(capture_context(opponent_hp=10, moves=(PlannerMove(0, "Slam", 8, 12),)))

        self.assertEqual(choice.plan.weaken_turns, 0)

    def test_false_swipe_is_used_because_it_cannot_knock_out(self):
        choice = choose_capture_plan(
            capture_context(
                opponent_hp=10,
                moves=(PlannerMove(0, "False Swipe", 8, 12, effect="FALSE_SWIPE"),),
            )
        )

        self.assertGreater(choice.plan.weaken_turns, 0)
        self.assertEqual(choice.plan.target_ko_probability, 0.0)

    def test_fewer_balls_make_weakening_more_valuable(self):
        many = choose_capture_plan(capture_context(items=(ball(10),), capture_ball_count=10)).plan
        one_ball = choose_capture_plan(capture_context(items=(ball(1),), capture_ball_count=1)).plan

        self.assertGreaterEqual(one_ball.weaken_turns, many.weaken_turns)
        self.assertGreater(one_ball.weaken_turns, 0)

    def test_when_no_plan_is_safe_the_least_risky_one_is_chosen_and_marked(self):
        # A 5 HP lead against 6-7 damage cannot be kept safe by any plan.
        context = capture_context(
            active_hp=5,
            active_max_hp=5,
            opponent_moves=(PlannerOpponentMove("Tackle", 6, 7),),
        )
        plans, _ = evaluate_capture_plans(context)

        choice = choose_capture_plan(context)

        self.assertTrue(choice.risk_accepted)
        self.assertEqual(
            choice.plan.active_faint_probability,
            min(plan.active_faint_probability for plan in plans),
        )

    def test_a_fragile_lead_with_no_one_to_switch_to_takes_the_least_risky_plan(self):
        # The live Woods case: a 13 HP lead against a Tackle that can crit for 14.
        context = capture_context(
            active_hp=13,
            active_max_hp=13,
            opponent_moves=(PlannerOpponentMove("Tackle", 5, 7, accuracy=0.95, critical_damage_max=14),),
        )
        plans, _ = evaluate_capture_plans(context)
        choice = choose_capture_plan(context)

        self.assertTrue(all(plan.active_faint_probability > 0.03 for plan in plans))
        self.assertTrue(choice.risk_accepted)
        # Throwing now exposes the lead to the fewest opponent actions.
        self.assertEqual(choice.plan.weaken_turns, 0)

    def test_a_safe_choice_is_not_marked_as_risk_accepted(self):
        self.assertFalse(choose_capture_plan(capture_context()).risk_accepted)

    def test_probabilities_are_consistent(self):
        plans, _ = evaluate_capture_plans(capture_context(active_hp=14, active_max_hp=14))

        for plan in plans:
            with self.subTest(plan=plan.summary()):
                total = plan.capture_probability + plan.active_faint_probability + plan.target_ko_probability
                self.assertLessEqual(total, 1.0 + 1e-9)
                for value in (plan.capture_probability, plan.active_faint_probability, plan.target_ko_probability):
                    self.assertGreaterEqual(value, 0.0)

    def test_the_tradeoff_between_ko_risk_and_running_out_of_balls_is_weighed(self):
        # With one ball, taking some KO risk to land the throw at low HP wins.
        plans, _ = evaluate_capture_plans(capture_context(items=(ball(1),), capture_ball_count=1))
        throw_now = next(plan for plan in plans if plan.weaken_turns == 0)
        risky = max(plans, key=lambda plan: plan.capture_probability)

        self.assertGreater(risky.capture_probability, throw_now.capture_probability)
        self.assertGreaterEqual(risky.target_ko_probability, 0.0)


class CaptureCriticalHitTests(unittest.TestCase):
    def test_our_critical_hit_is_a_knockout_risk_even_when_normal_damage_is_not(self):
        # Tackle 3-4 cannot knock out a 7 HP target, but a critical hit (double
        # the maximum, 8) can: exactly the 1-in-16 critical chance.
        plans, _ = evaluate_capture_plans(capture_context(opponent_hp=7, moves=(PlannerMove(0, "Tackle", 3, 4),)))
        one_move = next(plan for plan in plans if plan.weaken_turns == 1)

        self.assertAlmostEqual(one_move.target_ko_probability, 1 / 16, places=4)

    def test_an_opponent_critical_that_exceeds_the_leads_hp_raises_the_faint_risk(self):
        def throw_now_faint(critical_damage):
            context = capture_context(
                active_hp=12,
                active_max_hp=12,
                opponent_moves=(
                    PlannerOpponentMove("Tackle", 5, 7, accuracy=1.0, critical_damage_max=critical_damage),
                ),
            )
            plans, _ = evaluate_capture_plans(context)
            return next(plan for plan in plans if plan.weaken_turns == 0).active_faint_probability

        # 14 can one-shot a 12 HP lead; 11 cannot.
        self.assertGreater(throw_now_faint(14), throw_now_faint(11))

    def test_a_replan_after_a_critical_uses_the_live_target_hp(self):
        # The plan is recomputed from the observed state each turn: after a
        # critical drops the target to 3 HP the planner throws instead of
        # attacking, because another hit would knock it out.
        before = choose_capture_plan(capture_context(opponent_hp=19))
        after_crit = choose_capture_plan(capture_context(opponent_hp=3))

        self.assertGreater(before.plan.weaken_turns, 0)
        self.assertEqual(after_crit.plan.weaken_turns, 0)


class CapturePreconditionTests(unittest.TestCase):
    def assertDefers(self, **changes):
        self.assertIsNone(choose_capture_plan(capture_context(**changes)))

    def test_not_a_capture_objective(self):
        self.assertDefers(battle_objective="defeat")

    def test_trainer_battle(self):
        self.assertDefers(is_trainer=True)

    def test_not_a_legal_capture_target(self):
        self.assertDefers(capture_target=False)

    def test_no_usable_ball(self):
        self.assertDefers(capture_available=False)
        self.assertDefers(items=(ball(0),))

    def test_no_capture_probability_model(self):
        self.assertDefers(capture_probability_for_state=None)

    def test_incomplete_opponent_facts_cannot_support_a_safety_claim(self):
        self.assertDefers(opponent_response_facts_complete=False)

    def test_unsupported_opponent_moves(self):
        self.assertDefers(unsupported_opponent_moves=("Counter",))

    def test_unknown_opponent_damage(self):
        self.assertDefers(opponent_moves=(), opponent_damage_max=None)

    def test_a_bare_damage_ceiling_is_enough_to_model_the_response(self):
        self.assertIsNotNone(choose_capture_plan(capture_context(opponent_moves=(), opponent_damage_max=4)))

    def test_status_and_unsupported_moves_are_never_used_to_weaken(self):
        context = capture_context(
            opponent_hp=19,
            moves=(
                PlannerMove(0, "Growl", 0, 0, effect="ATTACK_DOWN"),
                PlannerMove(1, "Counter", 5, 6, mechanics_supported=False),
                PlannerMove(2, "Explosion", 100, 120, effect="EXPLOSION"),
                PlannerMove(3, "Bide", 0, 0, effect="BIDE"),
            ),
        )
        plans, _ = evaluate_capture_plans(context)

        self.assertEqual([plan.weaken_turns for plan in plans], [0])

    def test_an_exhausted_move_is_not_used(self):
        plans, _ = evaluate_capture_plans(capture_context(moves=(PlannerMove(0, "Tackle", 3, 4, pp=0),)))

        self.assertEqual([plan.weaken_turns for plan in plans], [0])

    def test_planning_is_fast_even_with_many_balls_and_moves(self):
        import time

        context = capture_context(
            items=(ball(99),),
            capture_ball_count=99,
            moves=tuple(PlannerMove(index, f"Move{index}", 2 + index, 5 + index) for index in range(4)),
        )
        started = time.perf_counter()
        choose_capture_plan(context)

        self.assertLess(time.perf_counter() - started, 1.0)


class CapturePlannerIntegrationTests(unittest.TestCase):
    def test_the_planner_uses_the_capture_solver_for_a_wild_capture(self):
        decision = BattlePlanner().plan(capture_context())

        self.assertEqual(decision.evaluation_method, "capture_planner")
        self.assertIs(decision.action, PlannerAction.UseMove)
        self.assertEqual(decision.target, 0)
        self.assertIs(decision.safety, PlannerSafety.SAFE)
        self.assertIs(decision.classification, PlannerDecisionClass.SAFE)
        self.assertTrue(decision.is_safe_to_execute)
        self.assertIn("capture=", decision.rationale)

    def test_a_ball_decision_targets_the_ball_and_the_active_slot(self):
        context = capture_context(opponent_hp=3, active_party_index=2)
        decision = BattlePlanner().plan(context)

        self.assertEqual(decision.evaluation_method, "capture_planner")
        self.assertIs(decision.action, PlannerAction.UseItem)
        item, party_index = decision.target
        self.assertEqual(item.name, "Poke Ball")
        self.assertEqual(party_index, 2)

    def test_the_generic_search_still_owns_trainer_and_defeat_battles(self):
        for changes in (dict(is_trainer=True), dict(battle_objective="defeat")):
            with self.subTest(changes=changes):
                decision = BattlePlanner().plan(capture_context(**changes))
                self.assertNotEqual(decision.evaluation_method, "capture_planner")

    def test_a_risk_accepted_capture_is_not_labeled_safe_but_the_campaign_may_proceed(self):
        context = capture_context(
            active_hp=5,
            active_max_hp=5,
            opponent_moves=(PlannerOpponentMove("Tackle", 6, 7),),
        )
        decision = BattlePlanner().plan(context)

        self.assertEqual(decision.evaluation_method, "capture_planner")
        self.assertIs(decision.safety, PlannerSafety.UNSAFE_OR_UNCERTAIN)
        self.assertIs(decision.classification, PlannerDecisionClass.BEST_AVAILABLE)
        self.assertFalse(decision.is_safe_to_execute)
        self.assertIn("RISK ACCEPTED", decision.rationale)
        # The campaign gate proceeds only for a result that declares itself an
        # autonomous root; it must not claim the line is safe.
        self.assertTrue(decision.stochastic_result.is_autonomous_root)
        self.assertFalse(decision.stochastic_result.is_safe)

    def test_an_unmodelable_capture_still_falls_back_to_the_generic_search(self):
        decision = BattlePlanner().plan(capture_context(opponent_response_facts_complete=False))

        self.assertNotEqual(decision.evaluation_method, "capture_planner")


def switch_candidate(
    party_index=1,
    name="Sturdy",
    hp=60,
    moves=(PlannerMove(0, "Tackle", 3, 4),),
    incoming=None,
    incoming_critical=None,
):
    """A bench member.  ``incoming=None`` means no figure of its own, so the lead's numbers apply."""

    return PlannerSwitch(
        party_index,
        name,
        hp,
        hp,
        incoming,
        incoming_critical_damage_max=incoming_critical,
        moves=moves,
        speed=15,
    )


def fragile_context(**changes):
    values = dict(
        active_hp=13,
        active_max_hp=13,
        opponent_moves=(PlannerOpponentMove("Tackle", 5, 7, accuracy=0.95, critical_damage_max=14),),
        can_switch=True,
        switches=(switch_candidate(),),
    )
    values.update(changes)
    return capture_context(**values)


class CaptureSwitchTests(unittest.TestCase):
    def test_a_fragile_lead_switches_to_a_member_who_can_take_two_hits(self):
        choice = choose_capture_plan(fragile_context())

        self.assertIsNotNone(choice.plan.switch_party_index)
        self.assertEqual(choice.plan.switch_party_index, 1)
        self.assertFalse(choice.risk_accepted)
        self.assertLessEqual(choice.plan.active_faint_probability, 0.03)

    def test_a_bench_catcher_just_over_the_bound_is_thrown_in_rather_than_burning_the_encounter(self):
        # 40 HP is far safer than the 13 HP lead (about 4% against about 36% chance of fainting). 4.1% is over the 3% bound but within the
        # last-resort allowance, so it is chosen (not flagged as accepted risk) and says which allowance applied (run 63, Route 22 Mankey).
        choice = choose_capture_plan(fragile_context(switches=(switch_candidate(hp=40),)))
        lead_plans, _ = evaluate_capture_plans(fragile_context())

        self.assertEqual(choice.plan.switch_party_index, 1)
        self.assertFalse(choice.risk_accepted)
        self.assertEqual(choice.relaxed_bench_bound, 0.06)
        self.assertGreater(choice.plan.active_faint_probability, 0.03)
        self.assertLess(
            choice.plan.active_faint_probability, min(plan.active_faint_probability for plan in lead_plans) / 4
        )

    def test_a_bench_catcher_with_a_likely_knockout_is_never_relaxed_into(self):
        # 36 HP is about 7.5% (past the cap) and 33 HP about 11%: both stay risk-accepted least-risky plans, which the planner turns into a flee.
        for hp in (36, 33):
            choice = choose_capture_plan(fragile_context(switches=(switch_candidate(hp=hp),)))
            self.assertTrue(choice.risk_accepted, hp)
            self.assertIsNone(choice.relaxed_bench_bound, hp)

    def test_the_relaxed_bench_choice_logs_why_fleeing_was_the_last_resort(self):
        decision = BattlePlanner().plan(fragile_context(switches=(switch_candidate(hp=40),)))

        self.assertIs(decision.action, PlannerAction.SwitchPokemon)
        self.assertIn("LAST RESORT before fleeing", decision.rationale)

    def test_the_switch_becomes_a_planner_switch_decision(self):
        decision = BattlePlanner().plan(fragile_context())

        self.assertEqual(decision.evaluation_method, "capture_planner")
        self.assertIs(decision.action, PlannerAction.SwitchPokemon)
        self.assertEqual(decision.target, 1)
        self.assertIs(decision.safety, PlannerSafety.SAFE)

    def test_a_member_who_cannot_survive_even_one_worst_case_hit_is_not_eligible(self):
        # The worst single attack is a 14 damage critical: a 14 HP member could be knocked out
        # on the way in, so it is never switched to.
        doomed = switch_candidate(hp=14)
        choice = choose_capture_plan(fragile_context(switches=(doomed,)))

        self.assertIsNone(choice.plan.switch_party_index)
        self.assertTrue(choice.risk_accepted)

    def test_a_member_that_survives_one_hit_is_scored_by_its_exact_faint_risk_not_excluded_up_front(self):
        # 27 HP used to be rejected for needing > 28 to survive two critical hits. It is now a
        # candidate, and whether it is chosen depends on the plan's exact faint probability.
        (line,) = describe_switch_candidates(fragile_context(switches=(switch_candidate(hp=27),)))

        self.assertIn("eligible", line)
        self.assertIn("exact faint risk decides", line)

    def test_a_full_hp_24_hp_member_the_old_filter_excluded_is_chosen_on_its_exact_faint_risk(self):
        # Live run 15 (Route 104 Marill): a full-HP 24 HP Treecko has a 0.0% exact faint risk, but
        # "survive two worst-case hits" (critical 12, so more than 24 HP) excluded it by one HP and
        # the encounter was abandoned. The exact risk here is within the 3% bound.
        choice = choose_capture_plan(
            fragile_context(switches=(switch_candidate(name="Frank", hp=24, incoming=2, incoming_critical=12),))
        )

        self.assertEqual(choice.plan.switch_party_index, 1)
        self.assertFalse(choice.risk_accepted)
        self.assertLessEqual(choice.plan.active_faint_probability, 0.03)

    def test_a_member_exactly_at_the_threshold_is_eligible(self):
        choice = choose_capture_plan(fragile_context(switches=(switch_candidate(hp=29),)))

        self.assertEqual(choice.plan.switch_party_index, 1)

    def test_no_switch_when_switching_is_not_legal(self):
        choice = choose_capture_plan(fragile_context(can_switch=False))

        self.assertIsNone(choice.plan.switch_party_index)

    def test_no_second_switch_in_the_same_stretch_of_battle(self):
        choice = choose_capture_plan(fragile_context(switch_streak=1))

        self.assertIsNone(choice.plan.switch_party_index)

    def test_a_member_just_switched_out_is_not_switched_back_in(self):
        choice = choose_capture_plan(fragile_context(switch_history=(1,)))

        self.assertIsNone(choice.plan.switch_party_index)

    def test_a_healthy_lead_never_considers_switching(self):
        choice = choose_capture_plan(capture_context(can_switch=True, switches=(switch_candidate(),)))

        self.assertIsNone(choice.plan.switch_party_index)
        self.assertFalse(choice.risk_accepted)

    def test_a_switch_costs_an_opponent_action(self):
        context = fragile_context()
        lead_plans, balls = evaluate_capture_plans(context)
        from modules.battle_capture_planner import CaptureConfig as Config, evaluate_switch_plans

        switch_plans = evaluate_switch_plans(context, Config(), balls)
        throw_after_switch = next(
            plan for plan in switch_plans if plan.weaken_turns == 0 and plan.switch_party_index == 1
        )
        # The same sturdy member in the lead faces one fewer opponent action.
        hp = switch_candidate().hp
        sturdy_lead = capture_context(active_hp=hp, active_max_hp=hp, opponent_moves=context.opponent_moves)
        direct, _ = evaluate_capture_plans(sturdy_lead)
        throw_now = next(plan for plan in direct if plan.weaken_turns == 0)

        self.assertGreaterEqual(throw_after_switch.active_faint_probability, throw_now.active_faint_probability)


if __name__ == "__main__":
    unittest.main()


class CaptureFleeTests(unittest.TestCase):
    """Abandon the encounter only when neither the lead nor a safe switch can continue."""

    def hopeless(self, **changes):
        values = dict(
            active_hp=5,
            active_max_hp=5,
            opponent_moves=(PlannerOpponentMove("Tackle", 6, 7),),
            can_run=True,
            escape_confidence=PlannerConfidence.HIGH,
        )
        values.update(changes)
        return capture_context(**values)

    def test_a_hopeless_capture_flees_when_escape_is_legal(self):
        decision = BattlePlanner().plan(self.hopeless())

        self.assertIs(decision.action, PlannerAction.RunAway)
        self.assertEqual(decision.evaluation_method, "capture_planner")
        self.assertTrue(decision.is_safe_to_execute)
        self.assertIn("abandoned", decision.rationale)

    def test_it_still_takes_the_least_risky_plan_when_escape_is_not_legal(self):
        decision = BattlePlanner().plan(self.hopeless(can_run=False))

        self.assertIsNot(decision.action, PlannerAction.RunAway)
        self.assertIn("RISK ACCEPTED", decision.rationale)

    def test_it_does_not_flee_on_an_unknown_escape_chance(self):
        decision = BattlePlanner().plan(self.hopeless(escape_confidence=PlannerConfidence.INSUFFICIENT))

        self.assertIsNot(decision.action, PlannerAction.RunAway)

    def test_a_safe_switch_is_preferred_to_fleeing(self):
        decision = BattlePlanner().plan(fragile_context(can_run=True, escape_confidence=PlannerConfidence.HIGH))

        self.assertIs(decision.action, PlannerAction.SwitchPokemon)

    def test_a_healthy_lead_captures_rather_than_flees(self):
        decision = BattlePlanner().plan(capture_context(can_run=True, escape_confidence=PlannerConfidence.HIGH))

        self.assertIsNot(decision.action, PlannerAction.RunAway)


class SwitchCandidateDescriptionTests(unittest.TestCase):
    """The rationale must show what the switch rule saw, not only what it chose."""

    def test_no_bench_members(self):
        self.assertEqual(describe_switch_candidates(fragile_context(switches=())), ("no bench members",))

    def test_switching_not_legal(self):
        lines = describe_switch_candidates(fragile_context(can_switch=False))

        self.assertEqual(lines, ("switching is not legal now",))

    def test_a_member_that_cannot_survive_one_hit_is_rejected_with_the_numbers(self):
        # The worst single attack is a 14 damage critical.
        (line,) = describe_switch_candidates(fragile_context(switches=(switch_candidate(hp=14),)))

        self.assertIn("Sturdy (slot 1) HP 14", line)
        self.assertIn("rejected", line)
        self.assertIn("HP > 14", line)
        self.assertIn("worst hit 14", line)

    def test_a_sturdy_member_is_reported_eligible(self):
        (line,) = describe_switch_candidates(fragile_context(switches=(switch_candidate(hp=60),)))

        self.assertIn("eligible", line)

    def test_a_member_just_switched_out_is_named(self):
        (line,) = describe_switch_candidates(fragile_context(switch_history=(1,)))

        self.assertIn("just switched out", line)

    def test_the_active_member_is_not_listed(self):
        context = fragile_context(switches=(switch_candidate(party_index=0, name="Lead"),), active_party_index=0)

        self.assertEqual(describe_switch_candidates(context), ("no bench members",))

    def test_the_bench_appears_in_the_flee_and_the_chosen_plan_rationale(self):
        flee = BattlePlanner().plan(
            fragile_context(
                switches=(switch_candidate(hp=14),),
                can_run=True,
                escape_confidence=PlannerConfidence.HIGH,
            )
        )
        chosen = BattlePlanner().plan(capture_context(can_switch=True, switches=(switch_candidate(hp=60),)))

        self.assertIs(flee.action, PlannerAction.RunAway)
        self.assertIn("Bench: Sturdy (slot 1) HP 14: rejected", flee.rationale)
        self.assertIn("Bench: Sturdy (slot 1) HP 60: eligible", chosen.rationale)


class PerMemberIncomingDamageTests(unittest.TestCase):
    """A bench member is judged against the damage the opponent does to it, not to the lead."""

    def live_case(self, **member):
        # Live Woods case: a Lv2 lead with 13 HP against a Wurmple whose Tackle does
        # 5-7 and can critically hit for 14, with a Lv9 Treecko (28 HP) on the bench.
        return fragile_context(
            switches=(switch_candidate(name="Treecko", hp=28, **member),),
        )

    def test_a_member_is_scored_against_its_own_incoming_damage_not_the_leads(self):
        # With the lead's numbers (critical 14) the 28 HP member is a poor carrier; with its
        # own smaller numbers (critical 8) the same plan carries a much lower faint risk.
        with_leads_numbers = choose_capture_plan(self.live_case())
        with_own_numbers = choose_capture_plan(self.live_case(incoming=4, incoming_critical=8))

        self.assertEqual(with_own_numbers.plan.switch_party_index, 1)
        self.assertLess(
            with_own_numbers.plan.active_faint_probability,
            with_leads_numbers.plan.active_faint_probability,
        )

    def test_a_bulkier_member_uses_its_own_smaller_incoming_damage(self):
        # The same Wurmple does only 3-4 (critical 8) to the sturdier Treecko.
        choice = choose_capture_plan(self.live_case(incoming=4, incoming_critical=8))

        self.assertEqual(choice.plan.switch_party_index, 1)
        self.assertFalse(choice.risk_accepted)

    def test_the_planner_switches_instead_of_fleeing_in_the_live_case(self):
        decision = BattlePlanner().plan(
            replace(
                self.live_case(incoming=4, incoming_critical=8),
                can_run=True,
                escape_confidence=PlannerConfidence.HIGH,
            )
        )

        self.assertIs(decision.action, PlannerAction.SwitchPokemon)

    def test_a_frailer_member_is_judged_against_the_larger_hit_it_would_take(self):
        # The lead barely notices the Tackle; a frail member would take 20 per hit.
        context = capture_context(
            opponent_moves=(PlannerOpponentMove("Tackle", 2, 3, accuracy=1.0, critical_damage_max=6),),
            can_switch=True,
            switches=(switch_candidate(hp=30, incoming=20, incoming_critical=40),),
        )

        (line,) = describe_switch_candidates(context)

        self.assertIn("rejected", line)
        self.assertIn("worst hit 40", line)

    def test_a_missing_critical_figure_scales_the_leads_critical(self):
        # incoming=14 is double the lead's 7, so the lead's critical of 14 becomes 28.
        (line,) = describe_switch_candidates(fragile_context(switches=(switch_candidate(hp=100, incoming=14),)))

        self.assertIn("worst hit 28", line)

    def test_the_description_reports_the_members_own_worst_hit(self):
        (line,) = describe_switch_candidates(self.live_case(incoming=4, incoming_critical=8))

        self.assertIn("eligible", line)
        self.assertIn("worst hit 8", line)


class TruantTests(unittest.TestCase):
    """Truant (Slakoth) acts every other turn, so it deals about half the damage over a capture."""

    def test_faint_table_counts_only_the_attack_turns(self):
        from modules.battle_capture_planner import _faint_table
        from modules.battle_model import DamageOutcome

        certain_hit = (DamageOutcome(1.0, 6),)
        normal = _faint_table(10, certain_hit, 4)
        truant = _faint_table(10, certain_hit, 4, truant=True)
        loafing_first = _faint_table(10, certain_hit, 4, truant=True, loafing=True)

        self.assertEqual(normal, [0.0, 0.0, 1.0, 1.0, 1.0])  # dead on the second hit
        self.assertEqual(truant, [0.0, 0.0, 0.0, 1.0, 1.0])  # attacks on actions 1, 3: second hit lands on action 3
        self.assertEqual(loafing_first, [0.0, 0.0, 0.0, 0.0, 1.0])  # skips action 1, attacks on 2 and 4

    def test_a_truant_opponent_lowers_the_planned_faint_risk(self):
        from dataclasses import replace

        normal = evaluate_capture_plans(capture_context(active_hp=14, active_max_hp=14))
        truant = evaluate_capture_plans(capture_context(active_hp=14, active_max_hp=14, opponent_truant=True))
        best = lambda result: min(plan.active_faint_probability for plan in result[0])
        self.assertLess(best(truant), best(normal))


def potion(quantity=2, heal=20):
    return RecoveryItem(SimpleNamespace(name="Potion"), quantity, heal)


class HealPlanTests(unittest.TestCase):
    def hurt(self, **changes):
        # A 40 HP lead at 7 HP against a weak Tackle that can still critical for 8: it is not within the faint
        # bound as it stands, but 27 HP after a Potion is.
        values = dict(
            active_hp=7,
            active_max_hp=40,
            opponent_moves=(PlannerOpponentMove("Tackle", 2, 4, accuracy=0.95, critical_damage_max=8),),
            items=(ball(5), potion()),
        )
        values.update(changes)
        return capture_context(**values)

    def test_a_hurt_lead_with_no_bench_heals_then_continues_instead_of_abandoning(self):
        context = self.hurt()
        choice = choose_capture_plan(context)

        self.assertIsNotNone(choice)
        self.assertFalse(choice.risk_accepted)
        self.assertEqual(choice.plan.first_action, "use Potion")
        self.assertEqual(choice.plan.healed_hp, 27)
        self.assertLessEqual(choice.plan.active_faint_probability, CaptureConfig().max_active_faint_probability)

    def test_without_an_item_the_same_lead_is_risk_accepted(self):
        choice = choose_capture_plan(self.hurt(items=(ball(5),)))
        self.assertTrue(choice.risk_accepted)
        self.assertIsNone(choice.plan.heal_item)

    def test_a_healthy_lead_never_considers_healing(self):
        from modules.battle_capture_planner import evaluate_heal_plans

        context = capture_context(items=(ball(5), potion()))
        self.assertEqual(evaluate_heal_plans(context, CaptureConfig(), [ball(5)]), [])
        self.assertIsNone(choose_capture_plan(context).plan.heal_item)

    def test_a_free_switch_is_preferred_to_spending_an_item(self):
        bench = PlannerSwitch(
            party_index=1,
            name="Bench",
            hp=40,
            max_hp=40,
            incoming_damage_max=4,
            incoming_critical_damage_max=8,
            moves=(PlannerMove(0, "Tackle", 3, 4),),
        )
        context = self.hurt(switches=(bench,), can_switch=True, active_party_index=0)
        choice = choose_capture_plan(context)
        self.assertIsNone(choice.plan.heal_item)
        self.assertEqual(choice.plan.switch_party_index, 1)

    def test_the_smallest_sufficient_item_is_used_first(self):
        from modules.battle_capture_planner import evaluate_heal_plans

        # Missing 33 HP: a Potion heals 20 to 27, a Hyper Potion 200 to 40. They reach different HP, so both are
        # kept; with only 5 HP missing both would reach 40 and just the weaker one is kept.
        hyper = RecoveryItem(SimpleNamespace(name="Hyper Potion"), 1, 200)
        nearly_full = self.hurt(active_hp=35, items=(ball(5), hyper, potion()))
        plans = evaluate_heal_plans(nearly_full, CaptureConfig(), [ball(5)])
        self.assertEqual({plan.heal_name for plan in plans}, {"Potion"})


class HealPlanDecisionTests(unittest.TestCase):
    def test_the_planner_turns_a_heal_plan_into_a_use_item_action_on_the_active_member(self):
        context = HealPlanTests().hurt(active_party_index=0)
        decision = BattlePlanner().plan(context)

        self.assertEqual(decision.evaluation_method, "capture_planner")
        self.assertIs(decision.action, PlannerAction.UseItem)
        item, party_index = decision.target
        self.assertEqual(item.name, "Potion")
        self.assertEqual(party_index, 0)
        self.assertIs(decision.safety, PlannerSafety.SAFE)
        self.assertIn("use Potion", decision.rationale)


class TrainingFightTests(unittest.TestCase):
    def training_context(self, **changes):
        # Run 25: a Lv3 Poochyena (17 HP) against a Lotad (17 HP) whose Astonish does 1 to 2.
        values = dict(
            active_name="Edna",
            active_hp=17,
            active_max_hp=17,
            opponent_name="Lotad",
            opponent_hp=17,
            opponent_max_hp=17,
            moves=(PlannerMove(0, "Tackle", 3, 4, accuracy=1.0),),
            opponent_moves=(PlannerOpponentMove("Astonish", 1, 2, accuracy=1.0, critical_damage_max=4),),
            items=(),
            is_wild=True,
            capture_target=False,
            capture_available=False,
            battle_objective="training",
            can_run=True,
            opponent_response_facts_complete=True,
            campaign_owned=True,
        )
        values.update(changes)
        return capture_context(**values)

    def test_a_lead_that_wins_a_wild_fight_safely_takes_it_instead_of_escaping(self):
        from modules.battle_capture_planner import choose_training_fight

        fight = choose_training_fight(self.training_context())
        self.assertIsNotNone(fight)
        self.assertEqual(fight.move_name, "Tackle")
        self.assertLessEqual(fight.active_faint_probability, CaptureConfig().max_active_faint_probability)

    def test_the_planner_turns_it_into_an_attack(self):
        decision = BattlePlanner().plan(self.training_context())
        self.assertEqual(decision.evaluation_method, "training_planner")
        self.assertIs(decision.action, PlannerAction.UseMove)
        self.assertEqual(decision.target, 0)
        self.assertIs(decision.safety, PlannerSafety.SAFE)

    def test_a_fight_the_lead_cannot_survive_is_left_to_the_generic_search(self):
        from modules.battle_capture_planner import choose_training_fight

        frail = self.training_context(
            active_hp=5, opponent_moves=(PlannerOpponentMove("Tackle", 4, 6, accuracy=1.0, critical_damage_max=12),)
        )
        self.assertIsNone(choose_training_fight(frail))
        self.assertNotEqual(BattlePlanner().plan(frail).evaluation_method, "training_planner")

    def test_a_target_that_would_take_too_many_turns_is_left_to_the_generic_search(self):
        from modules.battle_capture_planner import choose_training_fight

        tough = self.training_context(opponent_hp=60, opponent_max_hp=60)
        self.assertIsNone(choose_training_fight(tough))

    def test_a_trainee_attacks_first_while_the_next_foe_action_cannot_knock_it_out(self):
        """Owner, 2026-11-22: a reasonably leveled member should try to finish the fight on its own until safety becomes an issue."""

        from modules.battle_capture_planner import choose_training_fight

        slow_kill = self.training_context(
            opponent_hp=40, opponent_max_hp=40
        )  # cannot be shown to finish: too many turns
        self.assertIsNone(choose_training_fight(slow_kill))
        attempt = choose_training_fight(slow_kill, until_unsafe=True)
        self.assertIsNotNone(attempt)
        self.assertEqual(attempt.move_name, "Tackle")
        decision = BattlePlanner().plan(slow_kill)
        self.assertEqual(decision.evaluation_method, "training_planner")
        self.assertIs(decision.action, PlannerAction.UseMove)
        self.assertIn("trainee first", decision.rationale)

    def test_the_attempt_ends_as_soon_as_the_next_foe_action_could_knock_the_trainee_out(self):
        from modules.battle_capture_planner import choose_training_fight

        worn = self.training_context(
            opponent_hp=40,
            opponent_max_hp=40,
            active_hp=4,
            opponent_moves=(PlannerOpponentMove("Tackle", 3, 4, accuracy=1.0, critical_damage_max=8),),
        )
        self.assertIsNone(choose_training_fight(worn, until_unsafe=True))

    def test_a_lead_at_its_planned_target_does_not_take_training_fights(self):
        from modules.battle_capture_planner import choose_training_fight

        blocked = self.training_context(active_party_index=0, ceiling_blocked_indices=(0,))
        self.assertIsNone(choose_training_fight(blocked))
        self.assertIsNone(choose_training_fight(blocked, until_unsafe=True))
        other = self.training_context(active_party_index=0, ceiling_blocked_indices=(2,))
        self.assertIsNotNone(choose_training_fight(other))

    def test_capture_targets_and_trainers_are_never_treated_as_training(self):
        from modules.battle_capture_planner import choose_training_fight

        self.assertIsNone(choose_training_fight(self.training_context(is_trainer=True)))
        self.assertIsNone(choose_training_fight(self.training_context(capture_target=True, capture_available=True)))


class TrainingRotationTests(unittest.TestCase):
    """A lead that cannot finish a wild fight (Ralts with only Growl) leaves before the foe acts."""

    def context(self, partner=None, **changes):
        partner = partner or PlannerSwitch(
            1,
            "Partner",
            30,
            30,
            3,
            moves=(PlannerMove(0, "Tackle", 6, 8, accuracy=1.0),),
        )
        values = dict(
            active_name="Ralts",
            active_hp=17,
            active_max_hp=17,
            opponent_name="Zigzagoon",
            opponent_hp=17,
            opponent_max_hp=17,
            moves=(PlannerMove(0, "Growl", 0, 0, effect="ATTACK_DOWN"),),
            switches=(partner, PlannerSwitch(2, "Backup", 28, 28, 3, moves=(PlannerMove(0, "Scratch", 3, 4),))),
            opponent_moves=(PlannerOpponentMove("Tackle", 2, 3, accuracy=1.0, critical_damage_max=6),),
            items=(),
            is_wild=True,
            capture_target=False,
            capture_available=False,
            battle_objective="training",
            can_run=True,
            can_switch=True,
            opponent_response_facts_complete=True,
            campaign_owned=True,
        )
        values.update(changes)
        return capture_context(**values)

    def test_no_attack_lead_rotates_to_a_healthy_partner(self):
        from modules.battle_capture_planner import choose_training_rotation

        alone = self.context(
            switches=(PlannerSwitch(1, "Partner", 30, 30, 3, moves=(PlannerMove(0, "Tackle", 6, 8, accuracy=1.0),)),)
        )
        rotation = choose_training_rotation(alone)
        self.assertIsNotNone(rotation)
        self.assertEqual(rotation.party_index, 1)
        self.assertFalse(rotation.chain)
        decision = BattlePlanner().plan(alone)
        self.assertEqual(decision.evaluation_method, "training_rotation")
        self.assertIs(decision.action, PlannerAction.SwitchPokemon)
        self.assertEqual(decision.target, 1)

    def test_a_partner_at_its_planned_target_is_never_the_rotation_partner(self):
        """The no-overleveling plan: the sturdy member must not take the hit (and the experience) for the trainee."""

        from modules.battle_capture_planner import choose_training_rotation

        partner = PlannerSwitch(1, "Partner", 30, 30, 3, moves=(PlannerMove(0, "Tackle", 6, 8, accuracy=1.0),))
        # A bench member with no attack: it can share experience in a chain but can never finish, so it is no substitute finisher.
        helper = PlannerSwitch(2, "Helper", 28, 28, 3, moves=(PlannerMove(0, "Growl", 0, 0, effect="ATTACK_DOWN"),))
        base = dict(partner=partner, switches=(partner, helper))
        self.assertIsNotNone(choose_training_rotation(self.context(**base)))
        self.assertIsNone(choose_training_rotation(self.context(ceiling_blocked_indices=(1,), **base)))
        self.assertIsNotNone(
            choose_training_rotation(self.context(ceiling_blocked_indices=(2,), **base))
        )  # another slot: no effect

    def test_a_lead_that_can_finish_safely_does_not_rotate(self):
        decision = BattlePlanner().plan(self.context(moves=(PlannerMove(0, "Tackle", 6, 8, accuracy=1.0),)))
        self.assertEqual(decision.evaluation_method, "training_planner")

    def test_a_swap_out_hazard_blocks_the_rotation(self):
        from modules.battle_capture_planner import choose_training_rotation

        self.assertIsNone(
            choose_training_rotation(self.context(swap_out_hazard="Pursuit hits a Pokémon switching out"))
        )

    def test_a_hurt_partner_is_never_used(self):
        from modules.battle_capture_planner import choose_training_rotation

        hurt = PlannerSwitch(1, "Partner", 15, 30, 3, moves=(PlannerMove(0, "Tackle", 6, 8, accuracy=1.0),))
        no_backup = self.context(partner=hurt, switches=(hurt,))
        self.assertIsNone(choose_training_rotation(no_backup))

    def test_partner_that_cannot_survive_the_entry_hit_is_rejected(self):
        from modules.battle_capture_planner import choose_training_rotation

        frail = PlannerSwitch(1, "Partner", 6, 6, 3, moves=(PlannerMove(0, "Tackle", 6, 8, accuracy=1.0),))
        self.assertIsNone(choose_training_rotation(self.context(partner=frail, switches=(frail,))))

    def test_incomplete_foe_moves_and_illegal_switches_block_it(self):
        from modules.battle_capture_planner import choose_training_rotation

        self.assertIsNone(choose_training_rotation(self.context(opponent_response_facts_complete=False)))
        self.assertIsNone(choose_training_rotation(self.context(can_switch=False)))

    def test_trainers_and_capture_targets_never_use_the_wild_rotation(self):
        from modules.battle_capture_planner import choose_training_rotation

        self.assertIsNone(choose_training_rotation(self.context(is_trainer=True)))
        self.assertIsNone(choose_training_rotation(self.context(capture_target=True, capture_available=True)))


class TrainingChainTests(unittest.TestCase):
    """Chain the bench through a wild training fight before the finisher: the starter's share is 1 / participants."""

    # The finisher is close to its planned target: one share of the reward (30 of 60) uses up all its remaining room (30), the only thing a longer
    # chain saves (``participant_limit``). Bench members are as sturdy as the finisher, so one entry hit is a small part of a whole fight.
    FINISHER = PlannerSwitch(
        1, "Starter", 30, 30, 3, moves=(PlannerMove(0, "Tackle", 6, 8, accuracy=1.0),), level=9, exp_room=30.0
    )

    def bench(self, index, level, hp=30, **changes):
        values = dict(moves=(PlannerMove(0, "Growl", 0, 0, effect="ATTACK_DOWN"),), level=level)
        values.update(changes)
        return PlannerSwitch(index, f"Bench{index}", hp, hp, 3, **values)

    def context(self, *switches, **changes):
        values = dict(
            active_name="Wingull",
            active_party_index=0,
            active_hp=13,
            active_max_hp=13,
            opponent_name="Wurmple",
            opponent_hp=17,
            opponent_max_hp=17,
            moves=(PlannerMove(0, "Growl", 0, 0, effect="ATTACK_DOWN"),),
            switches=(self.FINISHER, *switches),
            opponent_moves=(PlannerOpponentMove("Tackle", 2, 3, accuracy=1.0, critical_damage_max=6),),
            items=(),
            is_wild=True,
            capture_target=False,
            capture_available=False,
            battle_objective="training",
            can_run=True,
            can_switch=True,
            opponent_response_facts_complete=True,
            campaign_owned=True,
            experience_participants=(0,),
            experience_reward=60,
        )
        values.update(changes)
        return capture_context(**values)

    def test_the_bench_member_shares_the_fight_before_the_finisher_and_the_lowest_level_goes_first(self):
        from modules.battle_capture_planner import choose_training_rotation

        rotation = choose_training_rotation(self.context(self.bench(2, level=4), self.bench(3, level=3)))
        self.assertTrue(rotation.chain)
        self.assertEqual(rotation.party_index, 3)  # Lv3 before Lv4
        decision = BattlePlanner().plan(self.context(self.bench(2, level=4), self.bench(3, level=3)))
        self.assertIn("training chain", decision.rationale)

    def test_the_finisher_follows_once_the_chain_is_full_or_nobody_else_qualifies(self):
        from modules.battle_capture_planner import choose_training_rotation

        # Bench 3 is already in (switch streak 1, two participants so far): another bench member may still join before the finisher.
        # (A four-member chain only pays against a long fight, so the foe has more HP here: the finisher needs several turns.)
        tight = PlannerSwitch(
            1, "Starter", 30, 30, 3, moves=(PlannerMove(0, "Tackle", 6, 8, accuracy=1.0),), level=9, exp_room=20.0
        )
        one_in = self.context(
            self.bench(2, level=4),
            switch_streak=1,
            experience_participants=(0, 3),
            active_party_index=3,
            active_name="Bench3",
            opponent_hp=40,
            opponent_max_hp=40,
            switches=(tight, self.bench(2, level=4)),
        )
        step = choose_training_rotation(one_in)
        self.assertTrue(step.chain and step.party_index == 2)
        # Three participants are in (the cap is four, one place is kept for the finisher): the next step is the finisher.
        packed = self.context(
            self.bench(2, level=4),
            switch_streak=2,
            experience_participants=(0, 3, 4),
            active_party_index=4,
            active_name="Bench4",
        )
        finisher = choose_training_rotation(packed)
        self.assertFalse(finisher.chain)
        self.assertEqual(finisher.party_index, 1)

    def test_the_chain_is_only_extended_when_it_saves_more_than_it_risks(self):
        from modules.battle_capture_planner import choose_training_rotation

        member = self.bench(2, level=3)
        # Baseline: the finisher is at its target, the bench is sturdy: the chain forms.
        self.assertTrue(choose_training_rotation(self.context(member)).chain)
        # The finisher still has room: its share is not wasted, so a second participant is all there is to gain (straight to the finisher).
        roomy = PlannerSwitch(
            1, "Starter", 30, 30, 3, moves=(PlannerMove(0, "Tackle", 6, 8, accuracy=1.0),), level=9, exp_room=500.0
        )
        self.assertFalse(choose_training_rotation(self.context(member, switches=(roomy, member))).chain)
        # Nothing known about the finisher's room or the reward: never enlarge the chain on a guess.
        unknown = PlannerSwitch(1, "Starter", 30, 30, 3, moves=(PlannerMove(0, "Tackle", 6, 8, accuracy=1.0),), level=9)
        self.assertFalse(choose_training_rotation(self.context(member, switches=(unknown, member))).chain)
        self.assertFalse(choose_training_rotation(self.context(member, experience_reward=0)).chain)
        # A frail bench takes a hit that is a big share of its HP: against a short fight the chain costs more than the wasted share.
        frail = self.bench(2, level=3, hp=15)
        self.assertFalse(choose_training_rotation(self.context(frail)).chain)

    def test_a_member_that_cannot_survive_the_switch_in_hit_is_left_out_of_the_chain(self):
        from modules.battle_capture_planner import choose_training_rotation

        frail = self.bench(2, level=2, hp=3)  # the worst entry hit is 6 (a critical): it would be knocked out
        rotation = choose_training_rotation(self.context(frail))
        self.assertFalse(rotation.chain)  # straight to the finisher
        self.assertEqual(rotation.party_index, 1)

    def test_members_at_their_target_already_sent_out_or_recently_switched_are_not_chained(self):
        from modules.battle_capture_planner import choose_training_rotation

        member = self.bench(2, level=3)
        self.assertTrue(choose_training_rotation(self.context(member)).chain)
        self.assertFalse(choose_training_rotation(self.context(member, ceiling_blocked_indices=(2,))).chain)
        self.assertFalse(choose_training_rotation(self.context(member, experience_participants=(0, 2))).chain)
        self.assertFalse(choose_training_rotation(self.context(member, switch_history=(2,))).chain)

    def test_a_ping_pong_is_refused_but_a_growing_chain_is_allowed(self):
        from modules.battle_capture_planner import _rotation_may_continue

        make = lambda streak, participants: SimpleNamespace(switch_streak=streak, experience_participants=participants)
        self.assertTrue(_rotation_may_continue(make(0, (0,))))
        self.assertTrue(_rotation_may_continue(make(1, (0, 2))))  # one switch, a new participant
        self.assertTrue(_rotation_may_continue(make(2, (0, 2, 3))))
        self.assertFalse(_rotation_may_continue(make(2, (0, 2))))  # A -> B -> A: no new participant
        self.assertFalse(_rotation_may_continue(make(4, (0, 2, 3, 4, 5))))  # beyond the chain's length

    def test_no_chain_without_a_finisher_to_end_it(self):
        from modules.battle_capture_planner import choose_training_rotation

        no_finisher = self.context(self.bench(2, level=3), ceiling_blocked_indices=(1,))
        self.assertIsNone(choose_training_rotation(no_finisher))

    def test_training_accepts_more_risk_than_a_capture(self):
        from modules.battle_capture_planner import CaptureConfig

        config = CaptureConfig()
        self.assertEqual(config.max_active_faint_probability, 0.03)  # a burned first encounter is permanent
        self.assertEqual(config.training_max_active_faint_probability, 0.05)


class OpponentBideTests(unittest.TestCase):
    """Live runs 64-65: Seedot Bide (release 8) against a 7 HP lead; the planner read the Bide's 0 damage and attacked, and the only
    caught Pokémon fainted (Nuzlocke run failed)."""

    def bide_context(self, **changes):
        values = dict(
            active_name="Danny",
            active_hp=7,
            active_max_hp=13,
            opponent_name="Seedot",
            opponent_hp=11,
            opponent_max_hp=15,
            moves=(PlannerMove(0, "Tackle", 2, 3),),
            opponent_moves=(PlannerOpponentMove("Bide", 0, 0), PlannerOpponentMove("Harden", 0, 0)),
            opponent_bide_turns=1,
            opponent_bide_damage=4,
            switches=(switch_candidate(1, "Marvin", 19, moves=(PlannerMove(0, "Scratch", 3, 4),)),),
            can_switch=True,
        )
        values.update(changes)
        return capture_context(**values)

    def test_a_lead_that_the_release_would_knock_out_does_not_attack_or_throw(self):
        choice = choose_capture_plan(self.bide_context())
        self.assertIsNotNone(choice)
        self.assertEqual(choice.plan.switch_name, "Marvin", choice.plan.summary())
        self.assertLess(choice.plan.active_faint_probability, 0.03)

    def test_a_lead_that_survives_the_release_is_not_forced_out(self):
        choice = choose_capture_plan(self.bide_context(active_hp=40, active_max_hp=40))
        self.assertIsNotNone(choice)
        self.assertIsNone(choice.plan.switch_party_index)

    def test_our_attacks_feed_the_release(self):
        # stored 2 and 2 turns left: one Tackle (3) before the release makes it (2 + 3) * 2 = 10, which a 9 HP lead cannot take.
        plans, _balls = evaluate_capture_plans(
            self.bide_context(active_hp=9, opponent_bide_turns=1, opponent_bide_damage=2)
        )
        attack = next(plan for plan in plans if plan.move_name == "Tackle" and plan.weaken_turns == 1)
        self.assertGreater(attack.active_faint_probability, 0.9)

    def test_a_release_the_lead_survives_does_not_end_the_encounter(self):
        """Live Ruby run 134200, Route 102: Hubert 22/22 against a Seedot at 9/18 with 9 damage stored (a release of 18). The planner assumed a release of
        22 and ran, burning the route; with the true stored damage a ball is simply thrown."""

        choice = choose_capture_plan(
            self.bide_context(
                active_hp=22,
                active_max_hp=22,
                opponent_hp=9,
                opponent_max_hp=18,
                opponent_bide_turns=1,
                opponent_bide_damage=9,
                switches=(),
            )
        )
        self.assertIsNotNone(choice)
        self.assertFalse(choice.risk_accepted, choice.plan.summary())
        self.assertLess(choice.plan.active_faint_probability, 0.03, choice.plan.summary())

    def test_without_a_bide_nothing_changes(self):
        plans, _ = evaluate_capture_plans(self.bide_context(opponent_bide_turns=0, opponent_bide_damage=0))
        self.assertTrue(all(plan.active_faint_probability < 0.01 for plan in plans))


class AbortAwareCaptureTests(unittest.TestCase):
    """A capture is judged turn by turn when the bot can always run, not as a committed sequence of every ball (supervised run 121421, Taillow).

    Lv8 Treecko, 25 HP, against a Lv5 Taillow, 19 HP: Peck does 8 to 12 (super effective), 24 on a critical. The open-loop model scored throwing a ball now
    at about 42% "faint" (it keeps throwing five balls while being pecked) and chose the Pound plan that knocks the target out (0% capture), so the
    encounter was abandoned. The first ball cannot knock the lead out (24 < 25) and the bot re-plans before the second.
    """

    @staticmethod
    def taillow(**changes):
        values = dict(
            active_name="Treecko",
            active_hp=25,
            active_max_hp=25,
            opponent_name="Taillow",
            opponent_hp=19,
            target_max_hp=19,
            moves=(PlannerMove(0, "Pound", 6, 8), PlannerMove(2, "Absorb", 3, 4)),
            items=(ball(5),),
            capture_ball_count=5,
            opponent_moves=(PlannerOpponentMove("Peck", 8, 12, accuracy=1.0, critical_damage_max=24),),
            capture_probability_for_state=lambda state, item: catch_probability(state.opponent_hp, 19, 200),
            can_run=True,
            escape_confidence=PlannerConfidence.HIGH,
        )
        values.update(changes)
        return capture_context(**values)

    def test_a_ball_at_full_hp_is_thrown_when_the_first_action_cannot_faint_the_lead(self):
        choice = choose_capture_plan(self.taillow())

        self.assertFalse(choice.risk_accepted)
        self.assertEqual(choice.plan.weaken_turns, 0)
        self.assertEqual(choice.plan.active_faint_probability, 0.0)
        self.assertAlmostEqual(choice.plan.capture_probability, catch_probability(19, 19, 200), places=6)
        decision = BattlePlanner().plan(self.taillow())
        self.assertIs(decision.action, PlannerAction.UseItem)

    def test_weakening_first_gains_nothing_because_the_next_action_could_faint_the_lead(self):
        plans, _ = evaluate_capture_plans(self.taillow())

        for plan in plans:
            if plan.weaken_turns > 0:
                # Pound leaves the lead at 13 to 17 HP; a critical Peck (24) could faint it on the throw's turn, so the bot runs instead
                self.assertEqual(plan.capture_probability, 0.0)
                self.assertEqual(plan.active_faint_probability, 0.0)

    def test_after_a_peck_the_lead_is_in_critical_range_and_the_encounter_is_given_up(self):
        decision = BattlePlanner().plan(self.taillow(active_hp=15))

        self.assertIs(decision.action, PlannerAction.RunAway)

    def test_a_lead_already_in_range_gets_no_credit_the_first_action_is_counted_in_full(self):
        plans, _ = evaluate_capture_plans(self.taillow(active_hp=12))
        throw_now = next(plan for plan in plans if plan.weaken_turns == 0)

        self.assertGreater(throw_now.active_faint_probability, 0.03)

    def test_without_certain_escape_the_open_loop_model_is_unchanged(self):
        for changes in (
            dict(can_run=False),
            dict(escape_confidence=PlannerConfidence.MEDIUM),
            dict(escape_confidence=PlannerConfidence.INSUFFICIENT),
        ):
            plans, _ = evaluate_capture_plans(self.taillow(**changes))
            throw_now = next(plan for plan in plans if plan.weaken_turns == 0)
            self.assertGreater(throw_now.active_faint_probability, 0.3, changes)

    def test_a_sturdy_lead_still_weakens_first_and_keeps_its_zero_risk(self):
        choice = choose_capture_plan(capture_context(can_run=True, escape_confidence=PlannerConfidence.HIGH))

        self.assertFalse(choice.risk_accepted)
        self.assertGreater(choice.plan.weaken_turns, 0)
        self.assertEqual(choice.plan.active_faint_probability, 0.0)
        self.assertGreater(choice.plan.capture_probability, 0.95)

    def test_a_running_bide_keeps_the_open_loop_model(self):
        plans, _ = evaluate_capture_plans(self.taillow(opponent_bide_turns=2, opponent_bide_damage=10))
        throw_now = next(plan for plan in plans if plan.weaken_turns == 0)

        self.assertGreater(throw_now.active_faint_probability, 0.0)


class TraineeSwitchInTests(unittest.TestCase):
    """Supervised run 181116, Route 1: Robert the Pidgey (at its target, 20/20) fled 53 fights it won with no risk; Rodney the Bulbasaur waited."""

    def route_1(self, **changes):
        values = dict(
            active_name="Robert",
            active_hp=20,
            active_max_hp=20,
            opponent_name="Rattata",
            opponent_hp=15,
            opponent_max_hp=15,
            moves=(PlannerMove(0, "Tackle", 5, 7, accuracy=0.95), PlannerMove(1, "Sand-attack", 0, 0)),
            opponent_moves=(
                PlannerOpponentMove("Tackle", 3, 6, accuracy=0.95, critical_damage_max=12),
                PlannerOpponentMove("Tail Whip", 0, 0),
            ),
            active_speed=20,
            opponent_speed=15,
            is_wild=True,
            capture_target=False,
            capture_available=False,
            battle_objective="training",
            can_run=True,
            can_switch=True,
            campaign_owned=True,
            opponent_response_facts_complete=True,
            active_party_index=1,
            ceiling_blocked_indices=(1,),
            switches=(
                PlannerSwitch(
                    0,
                    "Rodney",
                    23,
                    23,
                    incoming_damage_max=6,
                    incoming_critical_damage_max=12,
                    moves=(PlannerMove(0, "Tackle", 4, 5, accuracy=0.95), PlannerMove(1, "Growl", 0, 0)),
                    level=6,
                ),
            ),
            items=(),
        )
        values.update(changes)
        return capture_context(**values)

    def test_the_lead_at_its_target_hands_the_fight_to_the_healthy_trainee(self):
        from modules.battle_capture_planner import choose_trainee_switch_in

        switch = choose_trainee_switch_in(self.route_1())
        self.assertIsNotNone(switch)
        self.assertEqual((switch.party_index, switch.name, switch.move_name), (0, "Rodney", "Tackle"))
        # Rodney cannot show he finishes five turns of Rattata alone inside the bound, but the next foe action cannot knock him out: he attacks.
        self.assertFalse(switch.finishes_alone)
        self.assertLessEqual(switch.faint_probability, CaptureConfig().training_max_active_faint_probability)

    def test_the_planner_turns_it_into_a_switch_instead_of_a_flee(self):
        decision = BattlePlanner().plan(self.route_1())
        self.assertEqual(decision.evaluation_method, "training_trainee_switch_in")
        self.assertIs(decision.action, PlannerAction.SwitchPokemon)
        self.assertEqual(decision.target, 0)
        self.assertIs(decision.safety, PlannerSafety.SAFE)

    def test_a_lead_that_can_still_earn_experience_is_not_swapped_out(self):
        from modules.battle_capture_planner import choose_trainee_switch_in

        self.assertIsNone(choose_trainee_switch_in(self.route_1(ceiling_blocked_indices=())))

    def test_a_trainee_that_cannot_take_the_entry_hit_with_margin_stays_on_the_bench(self):
        from modules.battle_capture_planner import choose_trainee_switch_in

        frail = PlannerSwitch(
            0,
            "Rodney",
            17,
            23,
            incoming_damage_max=6,
            incoming_critical_damage_max=12,
            moves=(PlannerMove(0, "Tackle", 4, 5),),
            level=6,
        )
        self.assertIsNone(
            choose_trainee_switch_in(self.route_1(switches=(frail,)))
        )  # 17 HP is under 1.5 x the 12-damage critical, and under 75%

    def test_a_trainee_that_cannot_finish_the_fight_inside_the_faint_bound_is_not_brought_in(self):
        from modules.battle_capture_planner import choose_trainee_switch_in

        slow = PlannerSwitch(
            0,
            "Rodney",
            23,
            23,
            incoming_damage_max=9,
            incoming_critical_damage_max=18,
            moves=(PlannerMove(0, "Tackle", 1, 2),),
            level=6,
        )
        self.assertIsNone(choose_trainee_switch_in(self.route_1(switches=(slow,))))

    def test_a_member_at_its_own_target_or_a_swap_out_hazard_means_no_switch_in(self):
        from modules.battle_capture_planner import choose_trainee_switch_in

        self.assertIsNone(choose_trainee_switch_in(self.route_1(ceiling_blocked_indices=(0, 1))))
        self.assertIsNone(choose_trainee_switch_in(self.route_1(swap_out_hazard="the foe traps")))
