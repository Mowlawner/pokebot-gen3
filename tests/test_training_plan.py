"""Planning a combined-coverage path that does not overlevel anyone (owner's rules, 2026-11-18)."""

import pytest

from modules.nuzlocke.training_plan import MemberCoverage, plan_coverage

WEIGHTS = {"Poochyena": 30, "Wurmple": 25, "Shroomish": 15, "Silcoon": 10, "Cascoon": 10, "Taillow": 5, "Slakoth": 5}
BASE = frozenset({"Cascoon", "Poochyena", "Silcoon", "Slakoth", "Wurmple"})


def steps(*pairs):
    return tuple((level, frozenset(covered)) for level, covered in pairs)


def run6_party(**importance):
    """Run 6's party at the Woods: Mudkip covers 80% now and only Shroomish at 13; Wurmple covers Shroomish at 8."""

    return [
        MemberCoverage(
            "Mudkip",
            9,
            steps((9, BASE), (10, BASE | {"Taillow"}), (13, BASE | {"Taillow", "Shroomish"})),
            importance.get("Mudkip", 0.8),
        ),
        MemberCoverage(
            "Poochyena",
            2,
            steps(
                (2, {"Cascoon", "Silcoon"}),
                (9, {"Cascoon", "Silcoon", "Poochyena", "Wurmple"}),
                (10, BASE | {"Shroomish"}),
            ),
            importance.get("Poochyena", 0.3),
        ),
        MemberCoverage(
            "Wurmple",
            4,
            steps((4, {"Cascoon", "Silcoon"}), (8, {"Cascoon", "Silcoon", "Shroomish"}), (9, BASE | {"Shroomish"})),
            importance.get("Wurmple", 0.2),
        ),
        MemberCoverage(
            "Wingull",
            4,
            steps(
                (4, {"Cascoon", "Silcoon"}),
                (8, {"Cascoon", "Silcoon", "Poochyena", "Wurmple"}),
                (9, BASE | {"Shroomish", "Taillow"}),
            ),
            importance.get("Wingull", 0.2),
        ),
    ]


def test_a_plan_that_keeps_everyone_within_the_trainers_level_beats_overleveling_the_sturdy_member():
    plan = plan_coverage(run6_party(), WEIGHTS, required=0.9, trainer_top_level=9)
    assert not plan.exceeds_trainer_level
    assert plan.target_of("Mudkip") == 9  # the sturdy member is not trained past the trainer's level
    assert plan.covered_share >= 0.9


def test_a_plan_does_not_prefer_one_member_carrying_the_levels_just_because_it_is_one_member():
    """Owner, 2026-12-02: the old "fewer members share experience" rule is gone; at equal total levels the plan that spreads them wins."""

    party = [
        MemberCoverage("Sturdy", 5, steps((5, BASE), (9, BASE | {"Shroomish", "Taillow"})), 0.5),
        MemberCoverage("A", 5, steps((5, BASE), (7, BASE | {"Shroomish"})), 0.5),
        MemberCoverage("B", 5, steps((5, BASE), (7, BASE | {"Taillow"})), 0.5),
    ]
    plan = plan_coverage(party, WEIGHTS, required=1.0)
    # Sturdy alone is +4 levels; A and B are +2 each (+4 in total): the same total, spread, and nobody is carried to 9.
    assert set(plan.trainees) == {"A", "B"} and plan.target_of("Sturdy") == 5
    assert plan.levels_gained == 4


def test_cheaper_in_total_levels_still_wins_over_spreading():
    party = [
        MemberCoverage("Sturdy", 5, steps((5, BASE), (6, BASE | {"Shroomish", "Taillow"})), 0.5),
        MemberCoverage("A", 5, steps((5, BASE), (8, BASE | {"Shroomish"})), 0.5),
        MemberCoverage("B", 5, steps((5, BASE), (8, BASE | {"Taillow"})), 0.5),
    ]
    plan = plan_coverage(party, WEIGHTS, required=1.0)
    assert plan.trainees == ("Sturdy",) and plan.levels_gained == 1


def test_densify_offers_every_level_with_the_coverage_in_force_at_it():
    from modules.nuzlocke.training_plan import densify

    dense = densify(steps((3, {"Cascoon"}), (9, BASE | {"Taillow"})), 3, span=4)
    assert [level for level, _ in dense] == list(range(3, 10))  # through the last coverage step
    assert dense[0][1] == frozenset({"Cascoon"}) and dense[5][1] == frozenset({"Cascoon"})
    assert dense[6] == (9, frozenset(BASE | {"Taillow"}))
    assert densify((), 3, span=4) == ()
    assert [level for level, _ in densify(steps((5, {"Cascoon"})), 5, span=3)] == [5, 6, 7, 8]


def test_a_carry_hosting_training_is_given_only_the_room_it_needs():
    """Dale (3) covers Taillow at 9 but can only get there with Treecko assisting. With every level on offer, Treecko is planned to the room the
    assist needs (9), not to the next coverage step (14)."""

    from modules.nuzlocke.training_plan import densify

    taillow = frozenset(BASE | {"Taillow"})
    treecko = MemberCoverage("Treecko", 7, densify(steps((7, BASE), (14, taillow)), 7, span=10), 0.5)
    dale = MemberCoverage("Dale", 3, densify(steps((3, {"Cascoon"}), (9, taillow)), 3, span=10), 0.5)

    def trainable(plan):
        # The schedule model: a trainee below 7 cannot train alone and needs the carry to gain at least as many levels as the trainee closes toward 7.
        targets = dict(plan.targets)
        needs_room = max(0, targets["Dale"] - 3) // 3
        return targets["Treecko"] - 7 >= needs_room

    # Experience is the currency: Treecko 7 -> 14 is 2,401 (cubic growth), Dale 3 -> 9 plus Treecko 7 -> 9 is 1,088. In levels the first is cheaper (7 against 8).
    plan = plan_coverage(
        [treecko, dale], WEIGHTS, required=0.85, trainable=trainable, exp_cost=lambda name, level: level**3
    )
    assert plan is not None and plan.trainable
    assert plan.target_of("Dale") == 9
    assert plan.target_of("Treecko") < 14  # the starter is not carried to the next coverage step
    without_exp = plan_coverage([treecko, dale], WEIGHTS, required=0.85, trainable=trainable)
    assert without_exp.target_of("Treecko") == 14  # counting levels instead of experience brings the old answer back


def test_when_every_plan_exceeds_the_trainers_level_the_least_bad_one_wins():
    party = [
        MemberCoverage("Sturdy", 9, steps((9, BASE), (13, BASE | {"Shroomish", "Taillow"})), 0.9),
        MemberCoverage("Minor", 4, steps((4, {"Cascoon"}), (12, BASE | {"Shroomish", "Taillow"})), 0.1),
    ]
    plan = plan_coverage(party, WEIGHTS, required=0.9, trainer_top_level=9)
    assert plan.exceeds_trainer_level
    # Overleveling the member unlikely to face the boss (to 12, +3 over the trainer level) beats the likely one (to 13, +4).
    assert plan.target_of("Minor") == 12 and plan.target_of("Sturdy") == 9


def test_overleveling_a_likely_boss_member_costs_more_than_a_member_that_will_not_face_the_boss():
    """Beautifly-before-Roxanne versus Treecko: the same overshoot is cheaper on the member that will not be used."""

    def party(importance_a, importance_b):
        return [
            MemberCoverage("A", 9, steps((9, BASE), (11, BASE | {"Shroomish", "Taillow"})), importance_a),
            MemberCoverage("B", 9, steps((9, BASE), (11, BASE | {"Shroomish", "Taillow"})), importance_b),
        ]

    assert plan_coverage(party(0.9, 0.1), WEIGHTS, required=0.9, trainer_top_level=9).trainees == ("B",)
    assert plan_coverage(party(0.1, 0.9), WEIGHTS, required=0.9, trainer_top_level=9).trainees == ("A",)


def test_exceeding_the_level_cap_is_the_worst_cost_whatever_else_it_saves():
    party = [
        MemberCoverage("Boss lead", 14, steps((14, BASE), (16, BASE | {"Shroomish", "Taillow"})), 0.9),
        MemberCoverage("Other", 4, steps((4, {"Cascoon"}), (12, BASE | {"Shroomish", "Taillow"})), 0.1),
    ]
    plan = plan_coverage(party, WEIGHTS, required=0.9, trainer_top_level=9, level_cap=15)
    assert not plan.exceeds_cap
    assert plan.target_of("Boss lead") == 14 and plan.target_of("Other") == 12


def test_a_member_already_above_the_trainers_level_is_not_charged_for_what_it_already_is():
    party = [MemberCoverage("Mudkip", 13, steps((13, BASE | {"Shroomish", "Taillow"})), 0.9)]
    plan = plan_coverage(party, WEIGHTS, required=0.9, trainer_top_level=9)
    assert plan.trainees == () and not plan.exceeds_trainer_level and plan.levels_gained == 0


def test_no_plan_when_no_combination_reaches_the_required_share():
    party = [MemberCoverage("Weak", 3, steps((3, {"Cascoon"})), 0.5)]
    assert plan_coverage(party, WEIGHTS, required=0.9) is None


def test_redundant_coverage_breaks_ties():
    party = [
        MemberCoverage("A", 9, steps((9, BASE | {"Shroomish", "Taillow"})), 0.5),
        MemberCoverage("B", 9, steps((9, BASE | {"Shroomish", "Taillow"})), 0.5),
    ]
    plan = plan_coverage(party, WEIGHTS, required=0.9, trainer_top_level=9)
    assert dict(plan.covers)["Poochyena"] == ("A", "B")


def test_a_trainability_check_rejects_plans_and_the_next_best_is_used():
    seen = []

    def trainable(plan):
        seen.append(plan.trainees)
        return "Wurmple" not in plan.trainees  # Wurmple has no safe route to gain levels

    plan = plan_coverage(run6_party(), WEIGHTS, required=0.9, trainer_top_level=9, trainable=trainable)
    assert plan.trainable and "Wurmple" not in plan.trainees
    assert ("Wurmple",) in seen  # the cheapest plan was considered and rejected, not skipped


def test_if_nothing_is_trainable_the_cheapest_plan_is_returned_and_flagged():
    plan = plan_coverage(run6_party(), WEIGHTS, required=0.9, trainer_top_level=9, trainable=lambda plan: False)
    assert plan is not None and plan.trainable is False
    assert "no trainable plan" in plan.describe()


def test_describe_names_who_is_trained_and_who_covers_what():
    text = plan_coverage(run6_party(), WEIGHTS, required=0.9, trainer_top_level=9).describe()
    assert "Wurmple->8" in text and "Shroomish: Wurmple" in text
