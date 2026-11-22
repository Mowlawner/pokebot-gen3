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
