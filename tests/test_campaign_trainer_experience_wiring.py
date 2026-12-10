"""The trainer-fight experience steps must be reachable in Campaign Progression, and open for any trainer."""

from types import SimpleNamespace
from unittest.mock import patch

from modules.battle_strategies import TurnAction
from modules.battle_strategies import nuzlocke_level_balancing as module
from modules.battle_strategies.campaign import CampaignExpectiminimaxStrategy
from modules.battle_strategies.nuzlocke_level_balancing import NuzlockeLevelBalancingBattleStrategy

PLANNER = ("planner", 0)


def _strategy():
    return NuzlockeLevelBalancingBattleStrategy.__new__(NuzlockeLevelBalancingBattleStrategy)


def _decide(strategy, *, trainee=None, tag=None, double=False):
    battle_state = SimpleNamespace(
        own_side=SimpleNamespace(active_battler=SimpleNamespace(party_index=0)),
        is_trainer_battle=True,
        is_double_battle=double,
    )
    with (
        patch.object(module, "_campaign_progression_is_active", return_value=True),
        patch.object(strategy, "_publish_expectiminimax_experience_facts"),
        patch.object(strategy, "_sync_opponent_participation"),
        patch.object(strategy, "_trainee_first_rotation_action", return_value=trainee) as trainee_step,
        patch.object(strategy, "_continue_exp_tag_line", return_value=tag) as tag_step,
        patch.object(CampaignExpectiminimaxStrategy, "decide_turn", return_value=PLANNER),
    ):
        return strategy.decide_turn(battle_state), trainee_step, tag_step


def test_trainee_swap_runs_before_the_planner_in_a_campaign_battle():
    action, trainee_step, _ = _decide(_strategy(), trainee=TurnAction.rotate_lead(2))
    assert action == TurnAction.rotate_lead(2)
    trainee_step.assert_called_once()


def test_authorized_tag_line_continues_before_the_planner_in_a_campaign_battle():
    action, _, tag_step = _decide(_strategy(), tag=TurnAction.rotate_lead(3))
    assert action == TurnAction.rotate_lead(3)
    tag_step.assert_called_once()


def test_planner_decides_when_neither_step_applies_and_in_double_battles():
    assert _decide(_strategy())[0] == PLANNER
    action, trainee_step, tag_step = _decide(_strategy(), trainee=TurnAction.rotate_lead(2), double=True)
    assert action == PLANNER
    trainee_step.assert_not_called()
    tag_step.assert_not_called()


def _member(level, hp=20):
    return SimpleNamespace(level=level, current_hp=hp, total_hp=20, is_egg=False)


def _marker(
    party, *, active_index=0, partner=1, trainer=True, double=False, campaign=True, blocked=False, considered=False
):
    strategy = _strategy()
    strategy._opening_considered = considered
    battle_state = SimpleNamespace(is_trainer_battle=trainer, is_double_battle=double)
    with (
        patch.object(module, "_campaign_progression_is_active", return_value=campaign),
        patch.object(module, "get_party", return_value=party),
        patch.object(module, "_eligible_indices", return_value=tuple(range(len(party)))),
        patch.object(module, "_field_encounter_level_ceiling", return_value=5),
        patch.object(module, "_active_level_cap", return_value=None),
        patch.object(module, "_training_target_blocks", return_value=blocked),
        patch.object(strategy, "pokemon_can_battle", return_value=True),
        patch.object(strategy, "_battle_finisher_target", return_value=partner) as finisher,
    ):
        marker = strategy._opening_trainee_marker(battle_state, active_index)
    return marker, strategy, finisher


def test_a_lead_under_the_reserve_floor_nominates_a_swap_to_the_finisher():
    marker, _, finisher = _marker([_member(2), _member(10)])
    assert marker[:2] == (0, 1)
    assert finisher.call_args.kwargs["min_survival"] == module._EXP_TAG_FINISHER_MIN_SURVIVAL_PROBABILITY


def test_no_opening_swap_for_a_lead_at_the_floor_a_wild_battle_a_double_or_a_planned_target():
    assert _marker([_member(9), _member(10)])[0] is None
    assert _marker([_member(2), _member(10)], trainer=False)[0] is None
    assert _marker([_member(2), _member(10)], double=True)[0] is None
    assert _marker([_member(2), _member(10)], campaign=False)[0] is None
    assert _marker([_member(2), _member(10)], blocked=True)[0] is None


def test_no_partner_or_a_weaker_partner_means_no_swap():
    assert _marker([_member(2), _member(10)], partner=None)[0] is None
    assert _marker([_member(6), _member(6)], partner=1)[0] is None


def test_the_opening_is_considered_once_per_battle():
    marker, strategy, _ = _marker([_member(2), _member(10)])
    assert marker is not None
    assert _marker([_member(2), _member(10)], considered=True)[0] is None
    assert strategy._opening_considered is True


def _replacement(planner_result, *, campaign=True, tag=2, double=False):
    strategy = _strategy()
    battle_state = SimpleNamespace(is_double_battle=double)
    with (
        patch.object(module, "_campaign_progression_is_active", return_value=campaign),
        patch.object(strategy, "_choose_trainer_replacement_with_expectiminimax", return_value=planner_result),
        patch.object(strategy, "_campaign_free_entry_tag", return_value=tag) as tag_step,
    ):
        return strategy.choose_trainer_replacement(battle_state), tag_step


def test_free_entry_tag_is_authorized_when_the_planner_answers_stay():
    # Run 17: the planner said "stay" at the prompt and the tag logic below the early return was never reached.
    choice, tag_step = _replacement((True, None))
    assert choice == 2
    tag_step.assert_called_once()


def test_a_switch_the_planner_chose_stands_and_no_tag_is_tried():
    choice, tag_step = _replacement((True, 4))
    assert choice == 4
    tag_step.assert_not_called()


def test_no_tag_when_it_is_not_a_campaign_battle_or_no_tag_is_authorized():
    choice, tag_step = _replacement((True, None), campaign=False)
    assert choice is None
    tag_step.assert_not_called()
    choice, _ = _replacement((True, None), tag=None)
    assert choice is None


def test_free_entry_tag_helper_runs_the_authorization_with_the_incoming_foe():
    strategy = _strategy()
    incoming = SimpleNamespace(
        index=1,
        is_empty=False,
        is_valid=True,
        current_hp=20,
        moves=(SimpleNamespace(move=SimpleNamespace(name="Tackle"), pp=10),),
    )
    battle_state = SimpleNamespace(
        is_double_battle=False,
        opponent=SimpleNamespace(active_battler=SimpleNamespace(party_index=0)),
        own_side=SimpleNamespace(active_battler=SimpleNamespace(party_index=0)),
    )
    with (
        patch("modules.pokemon_party.get_opponent_party", return_value=[SimpleNamespace(index=0), incoming]),
        patch.object(strategy, "_sync_opponent_participation"),
        patch.object(strategy, "_authorize_trainer_exp_tag", return_value=3) as authorize,
        patch.object(module, "BattleStrategyUtil"),
    ):
        assert strategy._campaign_free_entry_tag(battle_state) == 3
    kwargs = authorize.call_args.kwargs
    assert kwargs["active_index"] == 0 and kwargs["response_moves"] == ("Tackle",) and kwargs["opponent"] is incoming
