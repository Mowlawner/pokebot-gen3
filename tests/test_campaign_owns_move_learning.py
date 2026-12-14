"""The campaign decides move learning itself; the profile's ``new_move: stop`` must not hand a prompt to a person (live run 41)."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from modules.battle_strategies.campaign import CampaignExpectiminimaxStrategy


def move(name, power=0):
    return SimpleNamespace(
        name=name,
        base_power=power,
        accuracy=1.0,
        effect="HIT",
        secondary_accuracy=0.0,
        type=SimpleNamespace(name="Normal"),
        pp=20,
        tm_hm=None,
    )


def pokemon():
    moves = (move("Tackle", 35), move("Scratch", 40), move("Growl"), move("Tail Whip"))
    return SimpleNamespace(
        name="Dustox",
        moves=tuple(SimpleNamespace(move=item) for item in moves),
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


def _pool():
    from modules import move_ranking as mr

    foe = mr.Fighter(
        "Foe", (SimpleNamespace(name="Normal"),), 10, 40, SimpleNamespace(speed=5, attack=10, defence=10), None
    )
    return [mr.Opponent("wild Foe L10", foe, (move("Tackle", 35),), 1.0, False)]


def _ranking_patches(fake_context, lines, pool):
    return (
        patch("modules.battle_strategies.campaign.context", fake_context),
        patch(
            "modules.battle_strategies.campaign.print_always",
            lambda message: lines.append(message() if callable(message) else message),
        ),
        patch("modules.nuzlocke.move_ranking_pool.build_pool", return_value=pool),
        patch(
            "modules.trainer_readiness._damage_range",
            lambda mv, attacker, defender: (mv.base_power, mv.base_power, mv.base_power * 2),
        ),
        patch(
            "modules.nuzlocke.campaign_controller.runtime_campaign_state",
            return_value=SimpleNamespace(campaign_facts=None),
        ),
        patch("modules.pokemon_party.get_party", return_value=[]),
    )


def test_every_campaign_move_decision_is_logged_with_the_sets_compared():
    config = SimpleNamespace(battle=SimpleNamespace(new_move="stop", banned_moves=()))
    fake_context = SimpleNamespace(config=config, message="", set_manual_mode=Mock())
    lines = []
    patches = _ranking_patches(fake_context, lines, _pool())
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
        CampaignExpectiminimaxStrategy().which_move_should_be_replaced(pokemon(), move("Gust", 40))

    assert len(lines) == 1 and lines[0].startswith("CAMPAIGN_MOVE_LEARNING:")
    assert "new_move='Gust'" in lines[0] and "forget " in lines[0] and "model='effect ranking'" in lines[0]
    assert "wild Foe L10" in lines[0]


def test_a_failing_model_still_answers_the_prompt_and_says_which_path_answered():
    config = SimpleNamespace(battle=SimpleNamespace(new_move="stop", banned_moves=()))
    fake_context = SimpleNamespace(config=config, message="", set_manual_mode=Mock())
    lines = []
    patches = _ranking_patches(fake_context, lines, _pool())
    with patches[0], patches[1], patch(
        "modules.nuzlocke.move_ranking_pool.decide", side_effect=RuntimeError("no facts")
    ), patches[4], patches[5]:
        index = CampaignExpectiminimaxStrategy().which_move_should_be_replaced(pokemon(), move("Gust", 40))

    assert index in (2, 3, 4)
    assert "model_unavailable='RuntimeError'" in lines[0] and "fallback='generic policy'" in lines[0]
    fake_context.set_manual_mode.assert_not_called()


def test_with_no_opponent_known_the_generic_policy_answers_and_the_log_says_so():
    config = SimpleNamespace(battle=SimpleNamespace(new_move="stop", banned_moves=()))
    fake_context = SimpleNamespace(config=config, message="", set_manual_mode=Mock())
    lines = []
    patches = _ranking_patches(fake_context, lines, [])
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
        index = CampaignExpectiminimaxStrategy().which_move_should_be_replaced(pokemon(), move("Gust", 40))

    assert index in (2, 3)  # the generic policy still lets a status move give way to the better attack
    assert "no opponent is known" in lines[0] and "fallback='generic policy'" in lines[0]
