"""Any mandatory fight may open with a member that needs levels when a stronger member is the plan's finisher (owner, 2026-11-22)."""

from dataclasses import replace
from types import SimpleNamespace

from modules.battle_readiness import BattleReadiness, BattleReadinessStatus
from modules.trainer_readiness import TrainerReadinessMember, trainee_opening_indices, with_trainee_opening


def member(index, name, level, hp=20, max_hp=20):
    return TrainerReadinessMember(index, name, "Poochyena", level, hp, max_hp, 10, ())


def ready(lead_index=0, lead_name="Mudkip", **changes):
    base = BattleReadiness(
        "rom:calvin",
        BattleReadinessStatus.READY,
        win_probability=0.98,
        catastrophic_probability=0.02,
        active_faint_probability=0.0,
        required_hp_ratio=0.5,
        reason="roster plan covers 1/1 known opposing slots without requiring one Pokémon to solo the checkpoint",
        lead_party_index=lead_index,
        lead_name=lead_name,
        roster_action="use_party_roster_plan",
        roster_plan=((0, lead_index),),
        roster_covered_opponents=1,
        roster_opponent_count=1,
    )
    return replace(base, **changes)


PARTY = (member(0, "Mudkip", 6), member(1, "Poochyena", 3), member(2, "Wurmple", 3), member(3, "Zigzagoon", 4))
CHECKPOINT = SimpleNamespace(party=(SimpleNamespace(species="Poochyena", level=3),))


def test_the_lowest_member_under_the_floor_opens_and_the_finisher_is_named():
    slots = trainee_opening_indices(PARTY, area_top_level=4, level_cap=15)
    assert slots == frozenset({1, 2})  # floor 4: Poochyena and Wurmple are under it, Zigzagoon is not
    result = with_trainee_opening(ready(), CHECKPOINT, PARTY, slots)
    assert (result.lead_party_index, result.lead_name) == (1, "Poochyena")
    assert "opens and hands the fight to Mudkip" in result.reason
    # the searched figures stay the finisher's
    assert result.win_probability == 0.98 and result.roster_plan == ((0, 0),)


def test_the_same_rule_applies_to_a_gym_leader_style_roster_with_a_strong_finisher():
    party = (member(0, "Mudkip", 15), member(1, "Poochyena", 9), member(2, "Wurmple", 12))
    slots = trainee_opening_indices(party, area_top_level=10, level_cap=15)
    result = with_trainee_opening(
        ready(roster_opponent_count=2, roster_plan=((0, 0), (1, 0))), CHECKPOINT, party, slots
    )
    assert result.lead_party_index == 1  # level 9 is the lowest member under the floor


def test_without_a_member_under_the_floor_the_best_odds_lead_stands():
    party = (member(0, "Mudkip", 9), member(1, "Poochyena", 8))
    slots = trainee_opening_indices(party, area_top_level=8, level_cap=15)
    assert with_trainee_opening(ready(), CHECKPOINT, party, slots) == ready()


def test_a_trainee_that_is_not_below_the_finisher_never_opens():
    party = (member(0, "Mudkip", 4), member(1, "Poochyena", 7))
    result = with_trainee_opening(ready(), CHECKPOINT, party, frozenset({0, 1}))
    assert result == ready()


def test_a_hurt_trainee_does_not_open():
    party = (member(0, "Mudkip", 6), member(1, "Poochyena", 3, hp=5))
    assert with_trainee_opening(ready(), CHECKPOINT, party, frozenset({1})) == ready()


def test_double_battles_unready_results_and_non_roster_plans_are_left_alone():
    slots = frozenset({1, 2})
    for changes in (
        {"double_battle": True},
        {"status": BattleReadinessStatus.PREPARE},
        {"roster_action": "use_party_lead"},
    ):
        assert with_trainee_opening(ready(**changes), CHECKPOINT, PARTY, slots) == ready(**changes)


def test_an_unestablished_or_risky_finisher_line_keeps_the_best_odds_lead():
    slots = frozenset({1, 2})
    assert with_trainee_opening(ready(active_faint_probability=None), CHECKPOINT, PARTY, slots) == ready(
        active_faint_probability=None
    )
    risky = ready(active_faint_probability=0.05)
    assert with_trainee_opening(risky, CHECKPOINT, PARTY, slots) == risky


def test_a_first_foe_that_cannot_be_looked_up_keeps_the_best_odds_lead():
    slots = frozenset({1, 2})
    assert with_trainee_opening(ready(), object(), PARTY, slots) == ready()


def test_a_first_foe_that_traps_keeps_the_best_odds_lead():
    """Shadow Tag keeps the trainee in front: it must not open."""

    trapper = SimpleNamespace(party=(SimpleNamespace(species="Wobbuffet", level=3),))
    assert with_trainee_opening(ready(), trapper, PARTY, frozenset({1, 2})) == ready()
