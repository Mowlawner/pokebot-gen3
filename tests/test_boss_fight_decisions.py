"""Run 62's Roxanne fight (owner, 2026-11-25): lead selection, trapping, the cost of losing the active member, and boss-fight settings.

The starter died on turn one to a 5% crit after leading into a 22% matchup while a 100% member sat on the bench; Lotad stayed in on a
completed line with a 79% chance of fainting because it outranked an unfinished switch measured at 5%, and the search believed it could
still leave a battle Nosepass's Block had closed.
"""

import dataclasses
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules import battle_expectiminimax as bx
from modules.battle_expectiminimax import (
    Expectiminimax,
    SearchMove,
    SearchResultCategory,
    SearchState,
    SearchSwitch,
    _Value,
    _value_selection_key,
)
from modules.battle_planner import _CAMPAIGN_SEARCH_CONFIG, _scaled_campaign_config

# -- the cost of losing the active member --------------------------------------------------------------------------------


def values():
    # Lotad's Absorb: a completed line with a real chance to win and a 79% chance to lose the active member.
    completed = _Value(
        -59568.9, 0.20, 0.80, ("Absorb",), category=SearchResultCategory.TERMINAL_COMPLETE, active_faint=0.80
    )
    # The switch to Beautifly, unfinished, measured at 5%.
    unfinished = _Value(
        -5203.9, 0.0, 0.0, ("Switch",), category=SearchResultCategory.HORIZON_PROJECTION, active_faint=0.05
    )
    return completed, unfinished


def key(value, limit):
    return _value_selection_key(value, category=value.category, prefer_unresolved=True, faint_limit=limit)


def test_without_a_limit_the_completed_line_outranks_the_unfinished_switch():
    completed, unfinished = values()
    assert key(completed, None) > key(unfinished, None)  # the old behaviour


def test_with_a_limit_a_line_that_probably_loses_the_active_member_no_longer_wins_on_completeness():
    completed, unfinished = values()
    assert key(unfinished, 0.25) > key(completed, 0.25)


def test_a_completed_line_with_an_acceptable_faint_chance_still_beats_an_unfinished_one():
    completed = dataclasses.replace(values()[0], active_faint=0.10)
    assert key(completed, 0.25) > key(values()[1], 0.25)


def test_a_certain_win_that_costs_the_active_member_is_demoted_but_stays_above_a_proven_failure():
    sacrifice = _Value(
        50000.0, 1.0, 0.0, ("Absorb",), category=SearchResultCategory.TERMINAL_COMPLETE, active_faint=1.0
    )
    failure = _Value(
        -100000.0,
        0.0,
        1.0,
        ("x",),
        category=SearchResultCategory.TERMINAL_COMPLETE,
        active_faint=1.0,
        objective_failed=True,
    )
    assert key(sacrifice, 0.25)[0] == 2.5
    assert key(sacrifice, 0.25) > key(failure, 0.25)


def test_the_campaign_config_turns_the_limit_on_and_the_search_applies_it_only_to_campaign_states():
    assert _CAMPAIGN_SEARCH_CONFIG.maximum_acceptable_active_faint == 0.25
    assert bx.SearchConfig().maximum_acceptable_active_faint is None


# -- not exposing the whole party ----------------------------------------------------------------------------------------


def penalty(participants):
    state = SearchState(10, 10, 10, 10, (), (), experience_participants=frozenset(participants), campaign_owned=True)
    return Expectiminimax(_CAMPAIGN_SEARCH_CONFIG)._ordinary_switch_penalty(state)


def test_a_rescue_or_rotation_costs_the_base_penalty_but_a_third_member_costs_more():
    base = _CAMPAIGN_SEARCH_CONFIG.ordinary_switch_penalty
    assert penalty({0}) == base
    assert penalty({0, 1}) == base  # lead plus one partner: an ordinary rotation or rescue
    assert penalty({0, 1, 2}) == base * 2  # a third member exposed to the same foe
    assert penalty({0, 1, 2, 3}) == base * 3


def test_a_free_trainer_switch_stays_free():
    state = SearchState(
        10, 10, 10, 10, (), (), experience_participants=frozenset({0, 1, 2, 3}), campaign_owned=True, free_switch=True
    )
    assert Expectiminimax(_CAMPAIGN_SEARCH_CONFIG)._ordinary_switch_penalty(state) == 0.0


# -- trapping --------------------------------------------------------------------------------------------------------------


def trapped_fixture(**changes):
    values = dict(
        player_hp=14,
        player_max_hp=36,
        opponent_hp=2,
        opponent_max_hp=37,
        player_moves=(SearchMove(0, "Absorb", 7, 7),),
        opponent_moves=(SearchMove(0, "Rock Tomb", 17, 21),),
        player_speed=10,
        opponent_speed=20,
        player_party_index=3,
        player_switches=(SearchSwitch(2, "Beautifly", 42, 42, (SearchMove(0, "Absorb", 6, 8),), 30),),
        campaign_owned=True,
        battle_objective="defeat",
    )
    values.update(changes)
    return SearchState(**values)


def test_a_trapped_member_has_no_switch_root():
    result = Expectiminimax(dataclasses.replace(_CAMPAIGN_SEARCH_CONFIG, max_turns=3)).evaluate(
        trapped_fixture(player_trapped=True)
    )
    assert {candidate.action_kind for candidate in result.root_evaluations} == {"move"}


def test_a_member_that_is_not_trapped_can_switch():
    result = Expectiminimax(dataclasses.replace(_CAMPAIGN_SEARCH_CONFIG, max_turns=3)).evaluate(trapped_fixture())
    assert "switch" in {candidate.action_kind for candidate in result.root_evaluations}


def test_a_free_switch_after_the_trapper_faints_is_allowed_even_when_trapped():
    state = trapped_fixture(player_trapped=True, free_switch=True)
    assert Expectiminimax._switch_candidates(state)


def test_block_in_the_opponent_moves_traps_the_player_for_the_rest_of_the_line():
    block = SearchMove(0, "Block", 0, 0, accuracy=1.0, secondary_effect="MEAN_LOOK")
    state = trapped_fixture(opponent_moves=(block,), opponent_hp=37)
    outcomes = bx._move_outcomes(block, attacker_is_player=False)
    after = bx._apply_secondary(state, "MEAN_LOOK", target_is_player=True)
    assert after.player_trapped is True
    assert bx._apply_secondary(state, "MEAN_LOOK", target_is_player=False).player_trapped is False
    assert bx._secondary_effect_is_modelled(block)
    assert Expectiminimax._switch_candidates(after) == ()
    assert [(o.label, o.probability) for o in outcomes] == [
        ("TRAP", 1.0)
    ]  # Block never misses, and lands as a trap, not a no-op


def test_the_live_battle_reporting_no_switch_becomes_the_root_state():
    from tests.test_battle_capture_planner import capture_context

    context = capture_context(
        capture_target=False, capture_available=False, battle_objective="defeat", switch_blocked=True
    )
    state = {}
    original = Expectiminimax.evaluate

    def spy(self, search_state):
        state["trapped"] = search_state.player_trapped
        return original(self, search_state)

    with patch.object(Expectiminimax, "evaluate", spy):
        bx.search_planner_context(context)
    assert state["trapped"] is True


# -- boss-fight settings ----------------------------------------------------------------------------------------------------


def test_the_boss_strategy_trades_experience_for_safety():
    from modules.battle_strategies.nuzlocke_level_balancing import (
        EmeraldIntroRivalBattleStrategy,
        NuzlockeLevelBalancingBattleStrategy,
        RoxanneBattleStrategy,
    )

    boss, ordinary = RoxanneBattleStrategy, NuzlockeLevelBalancingBattleStrategy
    assert boss._experience_weight == 0.5 and ordinary._experience_weight is None
    # no category switch: both weigh experience; the boss just values it much less (``swap_worth`` decides)
    assert boss._uses_experience_tags is True and ordinary._uses_experience_tags is True
    assert boss._experience_cap_applies is False and ordinary._experience_cap_applies is True
    assert boss._search_budget_scale == 3.0 and ordinary._search_budget_scale == 1.0
    assert EmeraldIntroRivalBattleStrategy._experience_weight is None


def test_the_planner_scales_budget_and_weight_only_when_the_fight_asks():
    plain = _scaled_campaign_config(
        _CAMPAIGN_SEARCH_CONFIG, SimpleNamespace(experience_weight=None, search_budget_scale=1.0)
    )
    assert plain == _CAMPAIGN_SEARCH_CONFIG
    boss = _scaled_campaign_config(
        _CAMPAIGN_SEARCH_CONFIG, SimpleNamespace(experience_weight=0.5, search_budget_scale=3.0)
    )
    assert boss.experience_weight == 0.5
    assert boss.max_nodes == _CAMPAIGN_SEARCH_CONFIG.max_nodes * 3
    assert boss.max_duration_seconds == pytest.approx(_CAMPAIGN_SEARCH_CONFIG.max_duration_seconds * 3)
    assert _CAMPAIGN_SEARCH_CONFIG.experience_weight == 6.0  # unchanged for everything else


def test_the_cap_that_matters_in_a_boss_fight_is_the_next_bosss():
    from modules.nuzlocke import level_cap
    from modules.nuzlocke.emerald_campaign_registry import EmeraldBossDefinition

    roxanne = EmeraldBossDefinition(
        "roxanne", "defeat_roxanne", "Roxanne", 15, "first_badge_obtained", 15, minimum_level=12
    )
    brawly = EmeraldBossDefinition(
        "brawly", "defeat_brawly", "Brawly", 19, "second_badge_obtained", 19, minimum_level=16
    )
    progression = SimpleNamespace(status=level_cap.FactStatus.KNOWN, active_boss=roxanne)
    with patch.object(level_cap.game_data, "active_boss", return_value=progression):
        with patch.object(level_cap.game_data, "bosses", return_value=(roxanne, brawly)):
            assert level_cap.next_boss_level_cap(SimpleNamespace()) == 19
        with patch.object(level_cap.game_data, "bosses", return_value=(roxanne,)):
            assert (
                level_cap.next_boss_level_cap(SimpleNamespace()) is None
            )  # none registered yet: no cap constrains the experience
    unknown = SimpleNamespace(status=level_cap.FactStatus.UNKNOWN, active_boss=None)
    with patch.object(level_cap.game_data, "active_boss", return_value=unknown):
        assert level_cap.next_boss_level_cap(SimpleNamespace()) is None


# -- entering a boss fight at full health -----------------------------------------------------------------------------------


def test_a_boss_fight_is_entered_at_full_hp_and_pp():
    from modules.nuzlocke.healing_benefit import MemberSupplies, heal_benefit

    one_point_short = [MemberSupplies(42, 43), MemberSupplies(38, 38)]
    assert not heal_benefit(one_point_short, 1.0).should_heal  # an ordinary hard road tolerates it
    boss = heal_benefit(one_point_short, 1.0, full_health=True)
    assert boss.should_heal and "boss fight" in boss.reason
    pp_short = [MemberSupplies(43, 43, 20, 25), MemberSupplies(38, 38, 25, 25)]
    assert heal_benefit(pp_short, 1.0, full_health=True).should_heal
    full = [MemberSupplies(43, 43, 25, 25)]
    assert not heal_benefit(full, 1.0, full_health=True).should_heal


def test_only_registered_boss_objectives_use_the_full_health_rule():
    from modules.nuzlocke.readiness_diagnostics import _is_boss_objective

    assert _is_boss_objective("defeat_roxanne")
    assert not _is_boss_objective("prepare_roxanne") and not _is_boss_objective(None)


# -- the opponent's damage depends on who is on the field ---------------------------------------------------------------------
#
# Run 62 ranked a switch to Beautifly at 95% because the search kept the damage Rock Tomb did to Lotad (17-21) after the switch; Beautifly takes
# four times that and dies. Run 63 kept Beautifly's numbers for everyone: with Beautifly in front, every root showed an 80% faint chance.

ROCK_TOMB_VS_LOTAD = SearchMove(0, "Rock Tomb", 17, 21, accuracy=0.8, critical_damage_max=42)
ROCK_TOMB_VS_BEAUTIFLY = (("Rock Tomb", 68, 84, 168),)
ROCK_TOMB_VS_JACK = (("Rock Tomb", 17, 21, 42),)


def lotad_turn():
    return SearchState(
        14,
        36,
        2,
        37,
        (SearchMove(0, "Absorb", 6, 8, secondary_effect="ABSORB"),),
        (ROCK_TOMB_VS_LOTAD,),
        player_speed=9,
        opponent_speed=20,
        player_party_index=3,
        player_switches=(
            SearchSwitch(
                2,
                "Joseph",
                42,
                42,
                (SearchMove(0, "Absorb", 6, 8, secondary_effect="ABSORB"),),
                65,
                incoming_moves=ROCK_TOMB_VS_BEAUTIFLY,
            ),
            SearchSwitch(1, "Jack", 38, 38, (SearchMove(0, "Bite", 7, 9),), 20, incoming_moves=ROCK_TOMB_VS_JACK),
        ),
        campaign_owned=True,
        battle_objective="defeat",
    )


def test_installing_a_member_retargets_the_opponents_damage_to_that_member():
    state = lotad_turn()
    joseph = next(s for s in state.player_switches if s.name == "Joseph")
    switched = Expectiminimax._switch_state(state, joseph)
    assert (switched.opponent_moves[0].damage_min, switched.opponent_moves[0].damage_max) == (68, 84)
    assert switched.opponent_moves[0].critical_damage_max == 168
    # the member that left carries what the opponent did to it, so switching back re-targets the numbers again
    previous = next(s for s in switched.player_switches if s.name == "previous active")
    assert previous.incoming_moves == (("Rock Tomb", 17, 21, 42),)
    back = Expectiminimax._switch_state(switched, previous)
    assert (back.opponent_moves[0].damage_min, back.opponent_moves[0].damage_max) == (17, 21)


def test_moves_the_table_does_not_mention_and_empty_tables_keep_their_numbers():
    tackle = SearchMove(1, "Tackle", 8, 10)
    assert bx._retarget_opponent_moves((ROCK_TOMB_VS_LOTAD, tackle), ROCK_TOMB_VS_BEAUTIFLY)[1] == tackle
    assert bx._retarget_opponent_moves((ROCK_TOMB_VS_LOTAD,), ()) == (ROCK_TOMB_VS_LOTAD,)


def test_a_rock_weak_member_no_longer_looks_safe_to_switch_in_against_rock_tomb():
    config = dataclasses.replace(_CAMPAIGN_SEARCH_CONFIG, max_turns=6, max_nodes=20000, max_duration_seconds=8.0)
    result = Expectiminimax(config).evaluate(lotad_turn())
    roots = {
        candidate.action_name: candidate for candidate in result.root_evaluations if candidate.action_kind == "switch"
    }
    assert roots["Joseph"].active_faint_probability > 0.5  # it was 0.05 when the search used Lotad's damage
    assert roots["Jack"].active_faint_probability < roots["Joseph"].active_faint_probability
    assert (result.action_kind, result.action_name) == ("switch", "Jack")


def test_the_planner_carries_per_member_incoming_damage_into_the_search_switches():
    from modules.battle_planner import PlannerSwitch
    from tests.test_battle_capture_planner import capture_context

    switch = PlannerSwitch(2, "Joseph", 42, 42, 84, 8, 168, None, (), 65, incoming_moves=(("Rock Tomb", 68, 84, 168),))
    context = capture_context(
        capture_target=False, capture_available=False, battle_objective="defeat", switches=(switch,)
    )
    seen = {}
    original = Expectiminimax.evaluate

    def spy(self, search_state):
        seen["switches"] = search_state.player_switches
        return original(self, search_state)

    with patch.object(Expectiminimax, "evaluate", spy):
        bx.search_planner_context(context)
    assert seen["switches"][0].incoming_moves == (("Rock Tomb", 68, 84, 168),)
