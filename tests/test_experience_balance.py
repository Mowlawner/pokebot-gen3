"""Experience is managed at all times: it is valued by need, so the lagging members get fights (owner, 2026-11-24, run 57).

Run 57: James (Mudkip) took 871 of the party's 1,343 experience in 17 fights, 13 of them alone, while four members stayed at L4-5. Valued by
headroom under the cap, every member could use every share, so the search saw no experience reason to put anyone but the lead in front.
"""

import dataclasses
from types import SimpleNamespace
from unittest.mock import patch

from modules.battle_expectiminimax import (
    Expectiminimax,
    OpponentPolicy,
    SearchConfig,
    SearchMove,
    SearchState,
    SearchSwitch,
)
from modules.battle_planner import _CAMPAIGN_SEARCH_CONFIG
from modules.battle_strategies import nuzlocke_level_balancing as nlb


def member(level, total_exp):
    growth = SimpleNamespace(get_experience_needed_for_level=lambda lvl: lvl**3)
    return SimpleNamespace(
        level=level, total_exp=total_exp, current_hp=20, is_egg=False, species=SimpleNamespace(level_up_type=growth)
    )


def test_the_reference_level_is_the_rounded_up_mean_of_the_living_members():
    party = [member(12, 1728), member(5, 125), member(5, 125), member(4, 64), member(4, 64)]
    assert nlb._balance_reference_level(party) == 6
    assert nlb._balance_reference_level([member(7, 343)]) is None
    fainted = member(3, 27)
    fainted.current_hp = 0
    assert nlb._balance_reference_level([member(7, 343), fainted]) is None


def test_experience_needed_is_zero_at_the_reference_and_positive_below_it():
    assert nlb._experience_to_reach_level(member(12, 1728), 6) == 0
    assert nlb._experience_to_reach_level(member(4, 64), 6) == 6**3 - 64
    assert nlb._experience_to_reach_level(SimpleNamespace(), 6) is None


def published(balance, reward=60, targets=None):
    party = [member(12, 1728), member(4, 64), member(4, 64)]
    fake_context = SimpleNamespace(campaign_training_targets=targets or {})
    with (
        patch.object(nlb, "get_party", return_value=party),
        patch.object(nlb, "context", fake_context),
        patch.object(nlb, "_encounter_experience_reward", return_value=reward),
        patch.object(nlb, "_active_level_cap", return_value=15),
        patch.object(nlb, "_experience_headroom", return_value=5000),
        patch.object(nlb, "_training_target_blocks", return_value=False),
        patch.object(nlb.NuzlockeLevelBalancingBattleStrategy, "_read_sent_pokes_to_opponent", return_value=()),
    ):
        nlb.NuzlockeLevelBalancingBattleStrategy._publish_expectiminimax_experience_facts(
            SimpleNamespace(), balance=balance
        )
    return dict(fake_context.battle_experience_values)


def test_balancing_values_the_lagging_members_and_leaves_the_leader_a_residual():
    values = published(balance=True)
    # reference level is 7 (mean 6.67 rounded up): the L12 lead needs nothing and keeps only the residual share
    assert values[0] == nlb._BALANCE_RESIDUAL_SHARE * 60
    assert values[1] == values[2] == (7**3 - 64) + nlb._BALANCE_RESIDUAL_SHARE * 60


def test_without_balancing_every_member_is_valued_by_its_headroom_as_before():
    assert published(balance=False) == {0: 5000.0, 1: 5000.0, 2: 5000.0}


def test_a_published_training_plan_keeps_its_own_targets_instead_of_the_balance_reference():
    assert published(balance=True, targets={"someone": 9}) == {0: 5000.0, 1: 5000.0, 2: 5000.0}


def test_boss_and_intro_fights_do_not_spread_experience():
    assert nlb.NuzlockeLevelBalancingBattleStrategy._balances_experience is True
    assert nlb.RoxanneBattleStrategy._balances_experience is False
    assert nlb.EmeraldIntroRivalBattleStrategy._balances_experience is False


def one_shot_state(reward, values):
    return SearchState(
        player_hp=40,
        player_max_hp=40,
        opponent_hp=25,
        opponent_max_hp=25,
        player_moves=(SearchMove(0, "Tackle", 30, 30),),
        opponent_moves=(SearchMove(0, "Tackle", 3, 3),),
        player_speed=20,
        opponent_speed=10,
        player_party_index=0,
        player_switches=(SearchSwitch(1, "Wurmple", 20, 20, (SearchMove(0, "Tackle", 6, 6),), 10),),
        experience_reward=reward,
        experience_values=values,
        battle_objective="defeat",
    )


def test_the_campaign_search_puts_a_lagging_member_in_even_when_the_lead_would_win_in_one_hit():
    config = dataclasses.replace(_CAMPAIGN_SEARCH_CONFIG, max_turns=5)
    for reward in (30, 60, 100):
        values = ((0, 0.2 * reward), (1, 300.0 + 0.2 * reward))
        result = Expectiminimax(config).evaluate(one_shot_state(reward, values))
        assert (result.action_kind, result.action_index) == ("switch", 1), reward


def test_the_same_fight_without_a_need_difference_stays_with_the_lead():
    config = dataclasses.replace(_CAMPAIGN_SEARCH_CONFIG, max_turns=5)
    result = Expectiminimax(config).evaluate(one_shot_state(60, ((0, 5000.0), (1, 5000.0))))
    assert result.action_kind == "move"
