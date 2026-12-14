"""Leech Seed in the search: it lands with its accuracy, drains 1/8 of the seeded side each turn for the other side, ends on a switch and
never works on a Grass-type foe. In campaign defeat/training the default move filter still keeps non-damaging moves out of the tree when a
damaging one exists (``keep_setup_moves``); capture and the audit replay can include it."""

from dataclasses import replace

from modules.battle_expectiminimax import (
    SearchMove,
    SearchState,
    _apply_residual_damage,
    _apply_secondary,
    _compute_move_outcomes,
)
from modules.battle_planner import PlannerContext, PlannerMove, PlannerOpponentMove, _player_mechanics_supported

SEED = SearchMove(2, "Leech Seed", 0, 0, 0.9, 0, secondary_effect="LEECH_SEED")
TACKLE = SearchMove(0, "Tackle", 3, 4, 1.0, 0)


def state(**kw):
    base = dict(
        player_hp=20,
        player_max_hp=32,
        opponent_hp=40,
        opponent_max_hp=40,
        player_moves=(TACKLE, SEED),
        opponent_moves=(TACKLE,),
    )
    base.update(kw)
    return SearchState(**base)


def test_the_move_lands_with_its_accuracy_and_seeds_the_foe():
    outcomes = _compute_move_outcomes(SEED, attacker_is_player=True)
    assert {(o.label, round(o.probability, 2)) for o in outcomes} == {("MISS", 0.1), ("SEED", 0.9)}
    seeded = _apply_secondary(state(), "LEECH_SEED", target_is_player=False)
    assert seeded.opponent_seeded and not seeded.player_seeded


def test_each_turn_the_seeded_side_loses_an_eighth_of_its_maximum_and_the_other_side_regains_it():
    after = _apply_residual_damage(state(opponent_seeded=True))
    assert after.opponent_hp == 40 - 5 and after.player_hp == 20 + 5
    back = _apply_residual_damage(state(player_seeded=True, player_hp=20, opponent_hp=30))
    assert back.player_hp == 20 - 4 and back.opponent_hp == 30 + 4


def test_the_gain_is_capped_at_the_maximum_and_a_fainting_side_gives_nothing():
    capped = _apply_residual_damage(state(opponent_seeded=True, player_hp=30))
    assert capped.player_hp == 32
    dying = _apply_residual_damage(state(opponent_seeded=True, opponent_hp=2))
    assert dying.opponent_hp == 0 and dying.player_hp == 22


def test_a_seeded_foe_cannot_be_seeded_twice():
    once = _apply_secondary(state(opponent_seeded=True), "LEECH_SEED", target_is_player=False)
    assert once.opponent_seeded and once == state(opponent_seeded=True)


def test_a_grass_foe_is_immune_so_the_planner_drops_the_move():
    move = PlannerMove(2, "Leech Seed", 0, 0, effect="LEECH_SEED")
    assert _player_mechanics_supported(move, frozenset({"Grass"})) is False
    assert _player_mechanics_supported(move, frozenset({"Rock", "Ground"})) is True


def test_with_setup_moves_kept_the_search_weighs_leech_seed_against_the_attacks():
    from modules import battle_planner
    from modules.battle_planner import BattlePlanner

    attack = PlannerMove(0, "Tackle", 1, 2)
    seed = PlannerMove(2, "Leech Seed", 0, 0, effect="LEECH_SEED")
    context = PlannerContext(
        active_name="Alejandro",
        active_hp=29,
        active_max_hp=29,
        opponent_name="Onix",
        opponent_hp=120,
        opponent_max_hp=120,
        moves=(attack, seed),
        switches=(),
        opponent_moves=(PlannerOpponentMove("Tackle", 1, 2),),
        active_speed=10,
        opponent_speed=5,
        is_trainer=True,
        is_wild=False,
        can_switch=False,
        campaign_owned=True,
        opponent_response_facts_complete=True,
        battle_objective="defeat",
        active_party_index=0,
        experience_reward=60,
    )
    base = battle_planner._CAMPAIGN_SEARCH_CONFIG
    try:
        battle_planner._CAMPAIGN_SEARCH_CONFIG = replace(base, keep_setup_moves=True)
        roots = [root.action_name for root in BattlePlanner().plan(context).stochastic_result.root_evaluations]
    finally:
        battle_planner._CAMPAIGN_SEARCH_CONFIG = base
    assert "Leech Seed" in roots and "Tackle" in roots
    # By default a campaign defeat objective keeps non-damaging moves out of the tree while a damaging one exists.
    assert [root.action_name for root in BattlePlanner().plan(context).stochastic_result.root_evaluations] == ["Tackle"]
