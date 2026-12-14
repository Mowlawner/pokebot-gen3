"""The search follows self-heals and pure status moves (they were no-ops: live run 44's Shroomish used Stun Spore and Absorb, and a roster
with Recover could not be predicted at all)."""

from dataclasses import replace

from modules.battle_expectiminimax import (
    Expectiminimax,
    SearchConfig,
    SearchMove,
    SearchState,
    _apply_move_effect,
    _compute_move_outcomes,
)


def effect_move(name, effect, accuracy=1.0):
    return SearchMove(0, name, 0, 0, accuracy, secondary_effect=effect)


def state(**changes):
    return replace(SearchState(10, 31, 12, 29, (), ()), **changes)


def apply(move, base, *, attacker_is_player):
    outcomes = _compute_move_outcomes(move, attacker_is_player=attacker_is_player)
    landed = [o for o in outcomes if o.hit]
    assert landed, "the move has an outcome that lands"
    return _apply_move_effect(
        base, move, landed[0], attacker_is_player=attacker_is_player, target_is_player=not attacker_is_player
    )


def test_a_half_heal_restores_half_the_users_maximum_hp_and_no_more_than_the_maximum():
    recover = effect_move("Recover", "RESTORE_HP")
    assert _compute_move_outcomes(recover, attacker_is_player=True)[0].label == "HEAL"
    assert apply(recover, state(), attacker_is_player=True).player_hp == 25  # 10 + 15
    assert apply(recover, state(player_hp=25), attacker_is_player=True).player_hp == 31
    assert (
        apply(effect_move("Softboiled", "SOFTBOILED"), state(), attacker_is_player=False).opponent_hp == 26
    )  # 12 + 14
    for name, effect in (("Synthesis", "SYNTHESIS"), ("Moonlight", "MOONLIGHT"), ("Morning Sun", "MORNING_SUN")):
        assert apply(effect_move(name, effect), state(), attacker_is_player=True).player_hp == 25


def test_rest_restores_everything_and_puts_the_user_to_sleep():
    healed = apply(effect_move("Rest", "REST"), state(), attacker_is_player=True)
    assert (healed.player_hp, healed.player_status) == (31, "SLEEP")
    assert apply(effect_move("Rest", "REST"), state(), attacker_is_player=False).opponent_status == "SLEEP"


def test_a_pure_status_move_lands_with_its_accuracy_on_the_target():
    spore = effect_move("Stun Spore", "PARALYZE", accuracy=0.75)
    outcomes = _compute_move_outcomes(spore, attacker_is_player=False)
    assert sorted((o.label, round(o.probability, 2)) for o in outcomes) == [("MISS", 0.25), ("STATUS", 0.75)]
    assert apply(spore, state(), attacker_is_player=False).player_status == "PARALYZE"  # the foe's spore lands on us
    assert (
        apply(effect_move("Sleep Powder", "SLEEP", 0.75), state(), attacker_is_player=True).opponent_status == "SLEEP"
    )
    assert apply(effect_move("Toxic", "TOXIC", 0.85), state(), attacker_is_player=True).opponent_status == "POISON"


def test_a_status_move_does_not_replace_an_existing_condition_and_a_move_without_an_effect_still_does_nothing():
    spore = effect_move("Stun Spore", "PARALYZE")
    assert apply(spore, state(player_status="BURN"), attacker_is_player=False).player_status == "BURN"
    splash = effect_move("Splash", "SPLASH")
    assert _compute_move_outcomes(splash, attacker_is_player=True)[0].label == "NO_DAMAGE"


def fight(opponent_moves):
    attack = SearchMove(0, "Scratch", 5, 7, 1.0)
    return SearchState(
        40, 40, 30, 30, (attack,), opponent_moves, player_speed=20, opponent_speed=10, campaign_owned=True
    )


def test_a_foe_that_can_heal_more_than_we_deal_is_no_longer_an_easy_win():
    hit = SearchMove(0, "Tackle", 2, 3, 1.0)
    recover = SearchMove(1, "Recover", 0, 0, 1.0, secondary_effect="RESTORE_HP")
    config = SearchConfig(max_turns=9, max_nodes=60000)
    without = Expectiminimax(config).evaluate(fight((hit,)))
    with_heal = Expectiminimax(config).evaluate(fight((hit, recover)))
    assert without.win_probability > with_heal.win_probability
