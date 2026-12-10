"""Truant in the battle search (Slakoth, Slaking) and the damage-dealt record in the battle summary (run 24 review)."""

from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from rich.console import Console

from modules.battle_expectiminimax import (
    Expectiminimax,
    SearchConfig,
    SearchMove,
    SearchState,
    SearchSwitch,
    _apply_residual_damage,
    search_planner_context,
)
from modules.battle_handler import damage_dealt_by_party
from modules.battle_planner import PlannerContext, PlannerMove, PlannerOpponentMove, PlannerSwitch

CONFIG = SearchConfig(max_turns=4)


def duel(**overrides):
    """The player's one move KOs the opponent and the opponent's one move KOs the player; the player is faster."""

    values = dict(
        player_hp=20,
        player_max_hp=20,
        opponent_hp=10,
        opponent_max_hp=10,
        player_moves=(SearchMove(0, "Pound", 10, 10),),
        opponent_moves=(SearchMove(0, "Tackle", 25, 25),),
        player_speed=20,
        opponent_speed=10,
    )
    values.update(overrides)
    return SearchState(**values)


class TestPlayerTruant:
    def test_a_member_that_acts_this_turn_wins_the_race(self):
        result = Expectiminimax(CONFIG).evaluate(duel(player_truant=True, player_loafing=False))
        assert result.win_probability == 1.0 and result.action_name == "Pound"

    def test_a_loafing_member_loses_the_same_race(self):
        result = Expectiminimax(CONFIG).evaluate(duel(player_truant=True, player_loafing=True))
        assert result.win_probability == 0.0 and result.loss_probability > 0

    def test_without_truant_the_loafing_flag_means_nothing(self):
        result = Expectiminimax(CONFIG).evaluate(duel(player_truant=False, player_loafing=True))
        assert result.win_probability == 1.0

    def test_a_loafing_turn_is_the_moment_to_switch(self):
        sturdy = SearchSwitch(1, "Sturdy", 40, 40, (SearchMove(0, "Slam", 10, 10),), 5)
        result = Expectiminimax(CONFIG).evaluate(
            duel(player_truant=True, player_loafing=True, player_switches=(sturdy,), player_party_index=0)
        )
        assert result.principal_variation[0] == "Switch(Sturdy)"  # attacking would lose the race outright
        # The same position with the member free to act does not switch.
        free = Expectiminimax(CONFIG).evaluate(
            duel(player_truant=True, player_loafing=False, player_switches=(sturdy,), player_party_index=0)
        )
        assert free.principal_variation[0] == "Pound"

    def test_the_counter_flips_at_the_end_of_every_turn(self):
        after = _apply_residual_damage(
            duel(player_truant=True, player_loafing=False, opponent_truant=True, opponent_loafing=True)
        )
        assert (after.player_loafing, after.opponent_loafing) == (True, False)
        plain = duel(player_loafing=True)
        assert (
            _apply_residual_damage(plain) is plain
        )  # nothing to flip, nothing to burn: the state is returned unchanged

    def test_a_member_switched_in_acts_on_the_turn_after_the_switch(self):
        truant = SearchSwitch(1, "Slakoth", 30, 30, (SearchMove(0, "Pound", 10, 10),), 5, truant=True)
        switched = Expectiminimax._switch_state(duel(player_party_index=0, player_switches=(truant,)), truant)
        assert (switched.player_truant, switched.player_loafing) == (True, True)
        assert _apply_residual_damage(switched).player_loafing is False  # the end-of-turn flip lets it act next turn

    def test_the_member_switched_out_keeps_its_truant_flag_for_a_later_return(self):
        replacement = SearchSwitch(1, "Other", 30, 30, (SearchMove(0, "Pound", 10, 10),), 5)
        switched = Expectiminimax._switch_state(
            duel(player_party_index=0, player_truant=True, player_switches=(replacement,)), replacement
        )
        assert [s.truant for s in switched.player_switches] == [True]
        assert switched.player_truant is False


class TestOpponentTruant:
    def race(self, loafing):
        # The opponent is faster and would KO first; the player's KO needs the opponent to lose its turn.
        return duel(player_speed=10, opponent_speed=20, opponent_truant=True, opponent_loafing=loafing)

    def test_a_loafing_opponent_does_not_get_its_hit(self):
        result = Expectiminimax(CONFIG).evaluate(self.race(True))
        assert result.win_probability == 1.0

    def test_an_opponent_that_acts_does(self):
        result = Expectiminimax(CONFIG).evaluate(self.race(False))
        assert result.win_probability == 0.0

    def test_the_skipped_turn_is_labelled_for_the_log(self):
        result = Expectiminimax(CONFIG).evaluate(self.race(True))
        assert "TRUANT_LOAF" in result.principal_variation


def test_the_planner_context_carries_the_players_truant_state_into_the_search():
    context = PlannerContext(
        "Slakoth",
        20,
        20,
        "Poochyena",
        10,
        moves=(PlannerMove(0, "Pound", 10, 10),),
        opponent_moves=(PlannerOpponentMove("Tackle", 25, 25),),
        switches=(PlannerSwitch(1, "Sturdy", 40, 40, 5, 10, truant=False),),
        active_speed=20,
        opponent_speed=10,
        player_truant=True,
        player_loafing=True,
        is_wild=True,
        opponent_response_facts_complete=True,
    )
    result = search_planner_context(context, config=CONFIG)
    assert result is not None
    assert (
        result.principal_variation[0] == "Switch(Sturdy)"
    )  # the loafing turn is wasted on an attack; the replacement takes the hit


# -- damage dealt in the battle summary ---------------------------------------------------------------------------------


def observation(frame, active_index):
    return SimpleNamespace(frame=frame, player_active=(SimpleNamespace(party_index=active_index),))


def damage(frame, side, amount, party_index=0):
    return SimpleNamespace(frame=frame, side=side, amount=amount, party_index=party_index)


def test_opponent_hp_lost_is_credited_to_the_member_on_the_field_before_it():
    knowledge = SimpleNamespace(
        observations=(observation(10, 4), observation(20, 4), observation(30, 2), observation(40, 2)),
        damage_history=(
            damage(21, "opponent", 7),
            damage(35, "opponent", 5),
            damage(41, "opponent", 4),
            damage(22, "player", 99),  # damage taken is not damage dealt
        ),
    )
    assert damage_dealt_by_party(knowledge) == {4: 7, 2: 9}


def test_with_no_earlier_observation_the_first_known_active_member_is_credited():
    knowledge = SimpleNamespace(observations=(observation(10, 3),), damage_history=(damage(5, "opponent", 6),))
    assert damage_dealt_by_party(knowledge) == {3: 6}


def test_nothing_known_credits_nobody_and_never_raises():
    assert damage_dealt_by_party(SimpleNamespace(observations=(), damage_history=(damage(5, "opponent", 6),))) == {
        None: 6
    }
    assert damage_dealt_by_party(SimpleNamespace(observations=(), damage_history=())) == {}


def test_the_battle_summary_shows_dealt_and_taken_separately():
    from modules import console as console_module

    output = StringIO()
    with patch.object(console_module, "console", Console(file=output, width=140, force_terminal=False)):
        console_module.print_battle_end(
            outcome="Won",
            battle_type="IsMaster",
            total_damage_taken=18,
            damage_by_pokemon=[("Wingull", 18)],
            total_damage_dealt=30,
            damage_dealt_by_pokemon=[("Wurmple", 20), ("Wingull", 10)],
        )
    rendered = output.getvalue()
    assert "Taken by Pokémon" in rendered and "Wingull=18" in rendered
    assert "Damage dealt" in rendered and "30" in rendered
    assert "Dealt by Pokémon" in rendered and "Wurmple=20" in rendered


# -- the live adapter reads Truant from the battlers and the party --------------------------------------------------------


def test_plan_battle_state_reads_the_active_and_party_truant_state_from_the_live_objects():
    from unittest.mock import Mock

    from modules.battle_observation import BattleKnowledge, KnowledgePolicy
    from modules.battle_planner import plan_battle_state

    move = SimpleNamespace(name="Scratch", base_power=40)
    truant = SimpleNamespace(name="Truant")
    active = SimpleNamespace(
        party_index=0,
        species=SimpleNamespace(name="Slakoth"),
        current_hp=20,
        total_hp=20,
        moves=(SimpleNamespace(move=move, pp=10),),
        disabled_move=None,
        ability=truant,
        is_loafing_around=True,
    )
    opponent = SimpleNamespace(
        species=SimpleNamespace(name="Wurmple"),
        current_hp=12,
        moves=(),
        ability=SimpleNamespace(name="Shield Dust"),
        is_loafing_around=False,
    )
    battle_state = SimpleNamespace(
        own_side=SimpleNamespace(active_battler=active),
        opponent=SimpleNamespace(active_battler=opponent),
        is_trainer_battle=False,
    )

    class PartyMember:
        def __init__(self, name, hp, ability):
            self.name, self.current_hp, self.total_hp, self.is_egg = name, hp, 20, False
            self.moves = (SimpleNamespace(move=move, pp=10),)
            self.ability = SimpleNamespace(name=ability)

    party = [
        PartyMember("Slakoth", 20, "Truant"),
        PartyMember("Slaking", 18, "Truant"),
        PartyMember("Treecko", 18, "Overgrow"),
    ]
    damage_range = SimpleNamespace(min=3, max=4)
    util = SimpleNamespace(
        calculate_move_damage_range=lambda *args: damage_range, can_switch=lambda: True, get_escape_chance=lambda: 0
    )
    captured = []

    def capture(context, config=None):
        captured.append(context)
        return None

    knowledge = BattleKnowledge(
        "battle-1", KnowledgePolicy.HUMAN_KNOWLEDGE, revealed_opponent_moves=((("opponent", None, None), "Tackle"),)
    )
    with (
        patch("modules.pokemon_party.get_party", return_value=party),
        patch("modules.battle_strategies._util.BattleStrategyUtil", return_value=util),
        patch("modules.pokemon.get_move_by_name", return_value=move),
        patch("modules.battle_planner.search_planner_context", side_effect=capture),
    ):
        plan_battle_state(battle_state, knowledge)

    assert captured, "the search was never asked"
    context = captured[0]
    assert (context.player_truant, context.player_loafing) == (True, True)
    assert (context.opponent_truant, context.opponent_loafing) == (False, False)
    assert {switch.name: switch.truant for switch in context.switches} == {"Slaking": True, "Treecko": False}


def test_bench_members_list_their_stat_moves_for_the_search():
    """Sand-Attack has no base power, but it is a real option once the member is in; the bench list used to drop it."""

    from unittest.mock import Mock

    from modules.battle_observation import BattleKnowledge, KnowledgePolicy
    from modules.battle_planner import plan_battle_state

    moves = {
        "Scratch": SimpleNamespace(name="Scratch", base_power=40, effect="HIT", accuracy=1.0, priority=0),
        "Sand-attack": SimpleNamespace(
            name="Sand-attack", base_power=0, effect="ACCURACY_DOWN", accuracy=1.0, priority=0
        ),
        "Splash": SimpleNamespace(name="Splash", base_power=0, effect="SPLASH", accuracy=1.0, priority=0),
        "Tackle": SimpleNamespace(name="Tackle", base_power=35, effect="HIT", accuracy=1.0, priority=0),
    }
    active = SimpleNamespace(
        party_index=0,
        species=SimpleNamespace(name="Wingull"),
        current_hp=20,
        total_hp=20,
        moves=(SimpleNamespace(move=moves["Scratch"], pp=10),),
        disabled_move=None,
        ability=SimpleNamespace(name="Keen Eye"),
        is_loafing_around=False,
    )
    opponent = SimpleNamespace(
        species=SimpleNamespace(name="Nosepass"),
        current_hp=30,
        moves=(),
        ability=SimpleNamespace(name="Sturdy"),
        is_loafing_around=False,
    )
    battle_state = SimpleNamespace(
        own_side=SimpleNamespace(active_battler=active),
        opponent=SimpleNamespace(active_battler=opponent),
        is_trainer_battle=False,
    )

    class PartyMember:
        def __init__(self, name, learned):
            self.name, self.current_hp, self.total_hp, self.is_egg = name, 20, 20, False
            self.moves = tuple(SimpleNamespace(move=moves[move], pp=10) for move in learned)
            self.ability = SimpleNamespace(name="Shed Skin")

    party = [PartyMember("Wingull", ["Scratch"]), PartyMember("Nincada", ["Scratch", "Sand-attack", "Splash"])]
    util = SimpleNamespace(
        calculate_move_damage_range=lambda *args: SimpleNamespace(min=3, max=4),
        can_switch=lambda: True,
        get_escape_chance=lambda: 0,
    )
    captured = []
    knowledge = BattleKnowledge(
        "battle-2", KnowledgePolicy.HUMAN_KNOWLEDGE, revealed_opponent_moves=((("opponent", None, None), "Tackle"),)
    )
    with (
        patch("modules.pokemon_party.get_party", return_value=party),
        patch("modules.battle_strategies._util.BattleStrategyUtil", return_value=util),
        patch("modules.pokemon.get_move_by_name", side_effect=lambda name: moves[name]),
        patch(
            "modules.battle_planner.search_planner_context",
            side_effect=lambda context, config=None: captured.append(context),
        ),
    ):
        plan_battle_state(battle_state, knowledge)

    bench = next(switch for switch in captured[0].switches if switch.name == "Nincada")
    listed = {move.name: (move.damage_min, move.damage_max, move.effect) for move in bench.moves}
    assert listed["Scratch"][1] > 0
    assert listed["Sand-attack"] == (0, 0, "ACCURACY_DOWN")
    assert "Splash" not in listed  # an effect the search does not model stays off the list
    assert bench.offensive_damage_max == 4  # the matchup ceiling still comes from damaging moves only
