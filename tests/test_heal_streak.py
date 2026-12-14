"""A heal, hit, heal loop must end (run 214859: 17 healing items against Roxanne's Nosepass, Poochyena never attacked).

A 36 HP Poochyena against a Nosepass whose critical Rock Throw does 30 was always "inside the band": any hit put it at 24 or less, only a heal
was labelled safe, and the foe never took damage. The streak of heals since the foe last took damage is rebuilt from the battle events; after
three of them a critical hit no longer sets the response ceiling, so an attack that makes progress becomes executable.
"""

from dataclasses import replace

from modules.battle_expectiminimax import HEAL_STREAK_ACCEPTS_CRITS, Expectiminimax, SearchMove, SearchState
from modules.battle_observation import DamageOccurred, HealingOccurred, PokemonFainted
from modules.battle_planner import _observed_heal_streak
from types import SimpleNamespace


def heal(side="player", amount=20):
    return HealingOccurred(1, side, 0, amount, 10, 10 + amount)


def hit(side, amount=10):
    return DamageOccurred(1, side, 0, amount, 30, 30 - amount)


def knowledge(*events):
    return SimpleNamespace(events=events)


def test_the_streak_counts_player_heals_since_the_foe_last_took_damage():
    assert _observed_heal_streak(knowledge(hit("opponent"), heal(), hit("player"), heal(), hit("player"), heal())) == 3
    assert _observed_heal_streak(knowledge(heal(), heal(), hit("opponent"), heal())) == 1
    assert _observed_heal_streak(knowledge(heal(), PokemonFainted(1, "opponent", 0, "Nosepass"), heal())) == 1


def test_foe_heals_empty_or_missing_knowledge_count_as_none():
    assert _observed_heal_streak(None) == 0
    assert _observed_heal_streak(knowledge()) == 0
    assert _observed_heal_streak(knowledge(heal("opponent"))) == 0
    assert _observed_heal_streak(knowledge(heal(amount=0))) == 0


def state(streak, objective="defeat"):
    rock_throw = SearchMove(0, "Rock Throw", 12, 15, 1.0, critical_damage_max=30)
    return replace(
        SearchState(
            24,
            36,
            25,
            37,
            (SearchMove(0, "Bite", 5, 7, 1.0),),
            (rock_throw,),
            campaign_owned=True,
            response_facts_complete=True,
        ),
        observed_heal_streak=streak,
        battle_objective=objective,
    )


def test_a_critical_hit_sets_the_ceiling_until_the_streak_reaches_the_limit():
    ceiling = Expectiminimax._response_ceiling
    assert ceiling(state(0)) == 30
    assert ceiling(state(HEAL_STREAK_ACCEPTS_CRITS - 1)) == 30
    assert ceiling(state(HEAL_STREAK_ACCEPTS_CRITS)) == 15


def test_the_streak_does_not_relax_avoid_or_transit_fights():
    assert Expectiminimax._response_ceiling(state(5, objective="avoid")) == 30
    assert Expectiminimax._response_ceiling(state(5, objective="transit")) == 30


def test_the_search_heals_at_first_and_attacks_once_the_streak_has_built_up():
    from modules.battle_expectiminimax import SearchConfig, SearchItem

    bite = SearchMove(3, "Bite", 9, 12, 1.0)
    rock_throw = SearchMove(0, "Rock Throw", 12, 15, 1.0, critical_damage_max=30)
    potion = SearchItem(0, "Potion", 3, heal_amount=20)
    base = replace(
        SearchState(24, 36, 25, 37, (bite,), (rock_throw,), campaign_owned=True, response_facts_complete=True),
        player_items=(potion,),
        battle_objective="defeat",
    )
    fresh = Expectiminimax(SearchConfig()).evaluate(base)
    looped = Expectiminimax(SearchConfig()).evaluate(replace(base, observed_heal_streak=HEAL_STREAK_ACCEPTS_CRITS))
    assert (fresh.action_kind, fresh.action_name) == ("item", "Potion")
    assert (looped.action_kind, looped.action_name) == ("move", "Bite")
