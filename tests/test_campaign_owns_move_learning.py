"""The campaign decides move learning itself; the profile's ``new_move: stop`` must not hand a prompt to a person (live run 41)."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from modules.battle_strategies.campaign import CampaignExpectiminimaxStrategy


def move(name, power=0):
    return SimpleNamespace(
        name=name, base_power=power, accuracy=1.0, effect="HIT", secondary_accuracy=0.0,
        type=SimpleNamespace(name="Normal"), pp=20, tm_hm=None,
    )


def pokemon():
    moves = (move("Tackle", 35), move("Scratch", 40), move("Growl"), move("Tail Whip"))
    return SimpleNamespace(
        name="Dustox", moves=tuple(SimpleNamespace(move=item) for item in moves),
        species=SimpleNamespace(types=(SimpleNamespace(name="Bug"),)),
    )


@pytest.mark.parametrize("setting", ["stop", "cancel", "learn_best"])
def test_the_profile_setting_does_not_stop_or_cancel_a_campaign_move_decision(setting):
    config = SimpleNamespace(battle=SimpleNamespace(new_move=setting, banned_moves=()))
    fake_context = SimpleNamespace(config=config, message="", set_manual_mode=Mock())
    strategy = CampaignExpectiminimaxStrategy()
    with patch("modules.battle_strategies.campaign.context", fake_context):
        index = strategy.which_move_should_be_replaced(pokemon(), move("Gust", 40))

    fake_context.set_manual_mode.assert_not_called()
    assert index in (2, 3)  # a status move gives way to the better attack
    assert "Gust" in fake_context.message


def test_the_owners_block_list_still_applies():
    config = SimpleNamespace(battle=SimpleNamespace(new_move="stop", banned_moves=("Gust",)))
    fake_context = SimpleNamespace(config=config, message="", set_manual_mode=Mock())
    with patch("modules.battle_strategies.campaign.context", fake_context):
        assert CampaignExpectiminimaxStrategy().which_move_should_be_replaced(pokemon(), move("Gust", 40)) == 4
    fake_context.set_manual_mode.assert_not_called()


def test_every_campaign_move_decision_is_logged_with_the_sets_compared():
    config = SimpleNamespace(battle=SimpleNamespace(new_move="stop", banned_moves=()))
    fake_context = SimpleNamespace(config=config, message="", set_manual_mode=Mock())
    lines = []
    with (
        patch("modules.battle_strategies.campaign.context", fake_context),
        patch("modules.battle_strategies.campaign.print_always", lambda message: lines.append(message() if callable(message) else message)),
        patch("modules.battle_move_learning.upcoming_opponents", return_value=()),
        patch("modules.nuzlocke.campaign_controller.runtime_campaign_state", return_value=SimpleNamespace(campaign_facts=None)),
    ):
        CampaignExpectiminimaxStrategy().which_move_should_be_replaced(pokemon(), move("Gust", 40))

    assert len(lines) == 1 and lines[0].startswith("CAMPAIGN_MOVE_LEARNING:")
    assert "new_move='Gust'" in lines[0] and "forget " in lines[0]


def test_a_failing_model_still_answers_the_prompt_and_says_which_path_answered():
    config = SimpleNamespace(battle=SimpleNamespace(new_move="stop", banned_moves=()))
    fake_context = SimpleNamespace(config=config, message="", set_manual_mode=Mock())
    lines = []
    with (
        patch("modules.battle_strategies.campaign.context", fake_context),
        patch("modules.battle_strategies.campaign.print_always", lambda message: lines.append(message() if callable(message) else message)),
        patch("modules.battle_move_learning.upcoming_opponents", side_effect=RuntimeError("no facts")),
        patch("modules.nuzlocke.campaign_controller.runtime_campaign_state", return_value=SimpleNamespace(campaign_facts=None)),
    ):
        index = CampaignExpectiminimaxStrategy().which_move_should_be_replaced(pokemon(), move("Gust", 40))

    assert index in (2, 3, 4)
    assert "model_unavailable='RuntimeError'" in lines[0] and "fallback='generic policy'" in lines[0]
    fake_context.set_manual_mode.assert_not_called()
