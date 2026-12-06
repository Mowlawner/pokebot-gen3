"""A wild Pokémon's moves are the last four level-up moves for its level and it picks one at random each turn (pret ROM); the search models that."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.battle_expectiminimax import Expectiminimax, OpponentPolicy, SearchConfig, SearchMove, SearchState
from modules.battle_planner import _wild_initial_moveset_names, _wild_level_up_move_names


def learnset(*entries):
    return SimpleNamespace(level_up=tuple(SimpleNamespace(level=level, move=SimpleNamespace(name=name)) for level, name in entries))


def wild(level, *entries):
    return SimpleNamespace(level=level, species=SimpleNamespace(name="Foo", learnset=learnset(*entries)))


ENTRIES = ((1, "Tackle"), (1, "Growl"), (5, "Bite"), (9, "Ember"), (13, "Slash"), (20, "Fire Spin"))


def test_a_fifth_move_pushes_out_the_oldest_and_later_levels_are_not_learned_yet():
    assert _wild_initial_moveset_names(wild(15, *ENTRIES)) == {"Growl", "Bite", "Ember", "Slash"}
    assert _wild_initial_moveset_names(wild(9, *ENTRIES)) == {"Tackle", "Growl", "Bite", "Ember"}
    assert _wild_initial_moveset_names(wild(3, *ENTRIES)) == {"Tackle", "Growl"}
    # the old envelope is every move up to the level: wider than what the game gives
    assert _wild_level_up_move_names(wild(15, *ENTRIES)) == {"Tackle", "Growl", "Bite", "Ember", "Slash"}


def test_a_move_already_known_is_not_learned_twice():
    assert _wild_initial_moveset_names(wild(10, (1, "Tackle"), (5, "Tackle"), (7, "Bite"))) == {"Tackle", "Bite"}


def test_unreadable_learnset_gives_nothing():
    assert _wild_initial_moveset_names(None) == set()
    assert _wild_initial_moveset_names(SimpleNamespace(level=5, species=SimpleNamespace(learnset=None))) == set()


def deadly_state(foe_moves):
    return SearchState(
        player_hp=10, player_max_hp=10, opponent_hp=10, opponent_max_hp=10, player_moves=(SearchMove(0, "Tackle", 10, 10),),
        opponent_moves=foe_moves, player_speed=10, opponent_speed=20,
    )


def evaluate(state, policy):
    return Expectiminimax(SearchConfig(max_turns=3, opponent_policy=policy)).evaluate(state)


def test_uniform_policy_averages_over_the_foes_moves_where_conservative_assumes_the_worst():
    state = deadly_state((SearchMove(0, "Growl", 0, 0), SearchMove(1, "Slam", 10, 10)))
    assert evaluate(state, OpponentPolicy.CONSERVATIVE).loss_probability == pytest.approx(1.0)
    uniform = evaluate(state, OpponentPolicy.UNIFORM)
    assert uniform.loss_probability == pytest.approx(0.5)
    assert uniform.win_probability == pytest.approx(0.5)


def test_uniform_policy_counts_every_move_slot_even_when_two_look_identical():
    state = deadly_state((SearchMove(0, "Growl", 0, 0), SearchMove(1, "Leer", 0, 0), SearchMove(2, "Slam", 10, 10)))
    assert evaluate(state, OpponentPolicy.UNIFORM).loss_probability == pytest.approx(1 / 3)


def plan_wild(*, trainer=False, opted_out=False, first_battle=False):
    from modules.battle_observation import BattleKnowledge, KnowledgePolicy
    from modules import battle_planner as planner_module
    from modules.battle_planner import plan_battle_state

    move = SimpleNamespace(name="Scratch", base_power=40)
    active = SimpleNamespace(
        party_index=0, species=SimpleNamespace(name="Treecko"), current_hp=20, total_hp=20, moves=(SimpleNamespace(move=move, pp=10),),
        disabled_move=None, ability=SimpleNamespace(name="Overgrow"), is_loafing_around=False,
    )
    opponent = SimpleNamespace(
        species=SimpleNamespace(name="Foo", learnset=learnset(*ENTRIES)), level=15, current_hp=30, moves=(), ability=SimpleNamespace(name="Blaze"),
        is_loafing_around=False,
    )
    battle_state = SimpleNamespace(own_side=SimpleNamespace(active_battler=active), opponent=SimpleNamespace(active_battler=opponent), is_trainer_battle=trainer)
    util = SimpleNamespace(calculate_move_damage_range=lambda *args: SimpleNamespace(min=3, max=4), can_switch=lambda: True, get_escape_chance=lambda: 0)
    captured = []
    knowledge = BattleKnowledge("wild-1", KnowledgePolicy.HUMAN_KNOWLEDGE)
    with (
        patch("modules.pokemon_party.get_party", return_value=[]),
        patch("modules.battle_strategies._util.BattleStrategyUtil", return_value=util),
        patch("modules.pokemon.get_move_by_name", return_value=move),
        patch("modules.battle_planner.search_planner_context", side_effect=lambda ctx, config=None: captured.append((ctx, config))),
        patch.object(planner_module.context, "campaign_wild_foe_model", not opted_out, create=True),
    ):
        plan_battle_state(battle_state, knowledge)
    return captured[0][0]


def test_a_wild_foe_gets_its_exact_four_moves_and_is_flagged_exact():
    planner_context = plan_wild()
    assert planner_context.opponent_moveset_exact
    assert {move.name for move in planner_context.opponent_moves} == {"Growl", "Bite", "Ember", "Slash"}


def test_the_operator_opt_out_restores_the_wide_envelope_and_clears_the_flag():
    planner_context = plan_wild(opted_out=True)
    assert not planner_context.opponent_moveset_exact
    assert {move.name for move in planner_context.opponent_moves} == {"Tackle", "Growl", "Bite", "Ember", "Slash"}


def test_a_trainer_is_never_flagged_exact():
    assert not plan_wild(trainer=True).opponent_moveset_exact
