"""Accuracy and evasion stages change how often moves land (ROM ``sAccuracyStageRatios``); Sand-Attack and its relatives are modelled."""

from dataclasses import replace

import pytest

from modules.battle_expectiminimax import SearchMove, SearchState, _move_outcomes_for_state, _stat_effect_info


def state(*, foe_accuracy=0, own_evasion=0):
    return SearchState(
        40,
        40,
        37,
        37,
        (SearchMove(0, "Tackle", 3, 5, 0.95),),
        (SearchMove(0, "Tackle", 9, 11, 0.95),),
        player_stat_stages=(("evasion", own_evasion),) if own_evasion else (),
        opponent_stat_stages=(("accuracy", foe_accuracy),) if foe_accuracy else (),
        campaign_owned=True,
        response_facts_complete=True,
    )


def landing(outcomes):
    return sum(outcome.probability for outcome in outcomes if outcome.hit and outcome.damage > 0)


def foe_tackle():
    return SearchMove(0, "Tackle", 9, 11, 0.95)


def test_minus_six_accuracy_scales_the_game_way_with_integer_percent():
    outcomes = _move_outcomes_for_state(state(foe_accuracy=-6), foe_tackle(), attacker_is_player=False)
    assert landing(outcomes) == pytest.approx(0.31)  # 95 * 33 // 100
    assert sum(outcome.probability for outcome in outcomes) == pytest.approx(1.0)
    rock_tomb = SearchMove(2, "Rock Tomb", 8, 10, 0.8, secondary_effect="SPEED_DOWN_HIT")
    assert landing(
        _move_outcomes_for_state(state(foe_accuracy=-6), rock_tomb, attacker_is_player=False)
    ) == pytest.approx(0.26)


def test_each_stage_follows_the_rom_table_and_evasion_counts_against_accuracy():
    expected = {-1: 0.71, -2: 0.57, -3: 0.47, -4: 0.40, -5: 0.35, 0: 0.95, 1: 1.0}
    for stage, chance in expected.items():
        got = landing(_move_outcomes_for_state(state(foe_accuracy=stage), foe_tackle(), attacker_is_player=False))
        assert got == pytest.approx(chance, abs=0.011), stage
    assert landing(
        _move_outcomes_for_state(state(own_evasion=2), foe_tackle(), attacker_is_player=False)
    ) == pytest.approx(0.57, abs=0.011)


def test_a_never_miss_move_and_a_self_aimed_move_ignore_the_stages():
    swift = SearchMove(1, "Swift", 5, 6, 1.0, secondary_effect="ALWAYS_HIT")
    assert landing(_move_outcomes_for_state(state(foe_accuracy=-6), swift, attacker_is_player=False)) == pytest.approx(
        1.0
    )
    harden = SearchMove(3, "Harden", 0, 0, 1.0, secondary_effect="DEFENSE_UP")
    outcomes = _move_outcomes_for_state(state(foe_accuracy=-6), harden, attacker_is_player=False)
    assert all(outcome.hit for outcome in outcomes)


def test_sand_attack_lowers_the_foes_accuracy_stage_and_double_team_raises_evasion():
    sand = SearchMove(3, "Sand-attack", 0, 0, 1.0, secondary_effect="ACCURACY_DOWN")
    assert _stat_effect_info(sand, attacker_is_player=True) == (False, "accuracy", -1)
    double_team = SearchMove(2, "Double Team", 0, 0, 1.0, secondary_effect="EVASION_UP")
    assert _stat_effect_info(double_team, attacker_is_player=True) == (True, "evasion", 1)
