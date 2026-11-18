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
        MemberCoverage("Mudkip", 9, steps((9, BASE), (10, BASE | {"Taillow"}), (13, BASE | {"Taillow", "Shroomish"})), importance.get("Mudkip", 0.8)),
        MemberCoverage("Poochyena", 2, steps((2, {"Cascoon", "Silcoon"}), (9, {"Cascoon", "Silcoon", "Poochyena", "Wurmple"}), (10, BASE | {"Shroomish"})), importance.get("Poochyena", 0.3)),
        MemberCoverage("Wurmple", 4, steps((4, {"Cascoon", "Silcoon"}), (8, {"Cascoon", "Silcoon", "Shroomish"}), (9, BASE | {"Shroomish"})), importance.get("Wurmple", 0.2)),
        MemberCoverage("Wingull", 4, steps((4, {"Cascoon", "Silcoon"}), (8, {"Cascoon", "Silcoon", "Poochyena", "Wurmple"}), (9, BASE | {"Shroomish", "Taillow"})), importance.get("Wingull", 0.2)),
    ]


def test_a_plan_that_keeps_everyone_within_the_trainers_level_beats_overleveling_the_sturdy_member():
    plan = plan_coverage(run6_party(), WEIGHTS, required=0.9, trainer_top_level=9)
    assert not plan.exceeds_trainer_level
    assert plan.target_of("Mudkip") == 9  # the sturdy member is not trained past the trainer's level
    assert plan.covered_share >= 0.9


def test_fewer_members_sharing_experience_is_preferred_at_equal_overlevel_cost():
    plan = plan_coverage(run6_party(), WEIGHTS, required=0.9, trainer_top_level=9)
    assert len(plan.trainees) == 1  # one member is trained, not several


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
