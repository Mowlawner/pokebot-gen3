"""Banned moves the planner now models (owner, 2026-12-04): False Swipe, the reactive moves, the HP-driven moves, Endeavor and the self-faint pair."""

from types import SimpleNamespace

from modules import variable_damage
from modules.battle_expectiminimax import SACRIFICE_PENALTY, Expectiminimax, SearchConfig, SearchMove, SearchState
from modules.battle_planner import _foe_type_names, _mechanic_damage, _player_mechanics_supported


def move(index, name, low, high, effect=None, priority=0, accuracy=1.0, stat=None):
    return SearchMove(index, name, low, high, accuracy, priority, secondary_effect=effect, damage_stat=stat)


def search(player_hp, opponent_hp, player_moves, opponent_moves, **kw):
    state = SearchState(
        player_hp,
        50,
        opponent_hp,
        50,
        tuple(player_moves),
        tuple(opponent_moves),
        player_speed=kw.pop("player_speed", 10),
        opponent_speed=kw.pop("opponent_speed", 20),
        campaign_owned=True,
        response_facts_complete=True,
        battle_objective=kw.pop("objective", "defeat"),
        **kw,
    )
    return Expectiminimax(SearchConfig()).evaluate(state)


def root(result, name):
    return next(item for item in result.root_evaluations if item.action_name == name)


def test_false_swipe_never_faints_the_foe():
    swipe = move(0, "False Swipe", 40, 40, "FALSE_SWIPE")
    result = search(40, 12, [swipe], [move(0, "Tackle", 1, 1)])
    assert root(result, "False Swipe").win_probability == 0.0  # it leaves 1 HP, the foe is never defeated by it alone


def test_counter_doubles_a_physical_hit_taken_this_turn():
    counter = move(0, "Counter", 20, 20, "COUNTER", priority=-5)
    physical_foe = [move(0, "Tackle", 10, 10)]
    assert root(search(40, 20, [counter], physical_foe), "Counter").win_probability == 1.0
    special_foe = [move(0, "Psybeam", 10, 10, stat="special_attack")]
    assert root(search(40, 20, [counter], special_foe), "Counter").win_probability == 0.0


def test_mirror_coat_answers_only_a_special_hit():
    coat = move(0, "Mirror Coat", 20, 20, "MIRROR_COAT", priority=-5)
    assert (
        root(search(40, 20, [coat], [move(0, "Psybeam", 10, 10, stat="special_attack")]), "Mirror Coat").win_probability
        == 1.0
    )
    assert root(search(40, 20, [coat], [move(0, "Tackle", 10, 10)]), "Mirror Coat").win_probability == 0.0


def test_counter_used_before_the_foe_hits_does_nothing():
    counter = move(0, "Counter", 20, 20, "COUNTER", priority=-5)
    # the player is the faster side and a priority -5 move still goes last when the foe also uses a lower-priority move
    result = search(40, 20, [counter], [move(0, "Roar", 0, 0, priority=-6)])
    assert root(result, "Counter").win_probability == 0.0


def test_focus_punch_is_lost_when_the_user_is_hit_first():
    punch = move(0, "Focus Punch", 150, 150, "FOCUS_PUNCH", priority=-3)
    assert root(search(40, 30, [punch], [move(0, "Tackle", 5, 5)]), "Focus Punch").win_probability == 0.0
    assert root(search(40, 30, [punch], [move(0, "Growl", 0, 0)]), "Focus Punch").win_probability == 1.0


def test_revenge_doubles_after_a_hit():
    revenge = move(0, "Revenge", 20, 20, "REVENGE", priority=-4)
    hit_first = search(40, 40, [revenge], [move(0, "Tackle", 5, 5)])
    no_hit = search(40, 40, [revenge], [move(0, "Growl", 0, 0)])
    # 40 after a hit: the foe (40 HP) goes down in one turn; unhit it takes two uses
    assert len(hit_first.principal_variation) < len(no_hit.principal_variation)


def test_an_explosion_that_wins_is_a_sacrifice_priced_below_a_clean_win():
    explosion = move(0, "Explosion", 60, 60, "EXPLOSION")
    tackle = move(1, "Tackle", 60, 60)
    both = search(40, 50, [explosion, tackle], [move(0, "Tackle", 1, 1)])
    clean = root(both, "Tackle")
    sacrifice = root(both, "Explosion")
    assert clean.win_probability == 1.0 and sacrifice.win_probability == 1.0
    assert sacrifice.expected_score <= clean.expected_score - SACRIFICE_PENALTY + 1
    assert both.action_name == "Tackle"


def test_an_explosion_is_chosen_when_every_other_line_loses():
    explosion = move(0, "Explosion", 60, 60, "EXPLOSION")
    weak = move(1, "Scratch", 1, 1)
    deadly_foe = [move(0, "Hyper Beam", 45, 45)]
    result = search(40, 50, [explosion, weak], deadly_foe, player_speed=30, opponent_speed=20)
    assert result.action_name == "Explosion"


def test_an_explosion_that_leaves_the_foe_standing_is_just_a_faint():
    explosion = move(0, "Explosion", 10, 10, "EXPLOSION")
    survivor = move(1, "Tackle", 1, 1)
    result = search(40, 50, [explosion, survivor], [move(0, "Growl", 0, 0)])
    assert result.action_name == "Tackle"


def test_planner_figures_for_the_modelled_moves():
    explosion = SimpleNamespace(effect="EXPLOSION")
    assert _mechanic_damage(explosion, 30, 40, ()) == (60, 80)
    counter = SimpleNamespace(effect="COUNTER")
    foe = (
        SimpleNamespace(damage_min=8, damage_max=12, damage_stat="attack"),
        SimpleNamespace(damage_min=3, damage_max=30, damage_stat="special_attack"),
    )
    assert _mechanic_damage(counter, 1, 1, foe) == (16, 24)
    assert _mechanic_damage(SimpleNamespace(effect="MIRROR_COAT"), 1, 1, foe) == (6, 60)
    assert _mechanic_damage(counter, 1, 1, ()) == (0, 0)  # nothing to reflect


def test_a_reflecting_move_is_unusable_against_its_immune_type_and_only_for_the_player():
    counter = SimpleNamespace(effect="COUNTER", name="Counter")
    assert _player_mechanics_supported(counter, frozenset({"Normal"}))
    assert not _player_mechanics_supported(counter, frozenset({"Ghost"}))
    assert not _player_mechanics_supported(
        SimpleNamespace(effect="MIRROR_COAT", name="Mirror Coat"), frozenset({"Dark"})
    )
    assert _player_mechanics_supported(SimpleNamespace(effect="ENDEAVOR", name="Endeavor"))
    from modules.battle_planner import _mechanics_supported

    assert not _mechanics_supported(counter)  # the foe's Counter stays conservative


def test_hp_driven_power_and_endeavor():
    flail = SimpleNamespace(effect="FLAIL")
    assert variable_damage.attacker_power(flail, SimpleNamespace(current_hp=50, total_hp=50)) == 20
    assert variable_damage.attacker_power(flail, SimpleNamespace(current_hp=1, total_hp=50)) == 200
    assert variable_damage.attacker_power(flail, SimpleNamespace(current_hp=9, total_hp=50)) == 100
    eruption = SimpleNamespace(effect="ERUPTION")
    assert variable_damage.attacker_power(eruption, SimpleNamespace(current_hp=25, total_hp=50)) == 75
    assert (
        variable_damage.attacker_power(SimpleNamespace(effect="HIT"), SimpleNamespace(current_hp=1, total_hp=50))
        is None
    )
    endeavor = SimpleNamespace(effect="ENDEAVOR")
    assert variable_damage.fixed_damage(
        endeavor, SimpleNamespace(current_hp=10, total_hp=40), SimpleNamespace(current_hp=35, total_hp=40)
    ) == (25, 25)
    assert variable_damage.fixed_damage(
        endeavor, SimpleNamespace(current_hp=30, total_hp=40), SimpleNamespace(current_hp=20, total_hp=40)
    ) == (0, 0)


def test_foe_type_names_reads_species_types():
    ghost = SimpleNamespace(name="Ghost")
    assert _foe_type_names(SimpleNamespace(species=SimpleNamespace(types=(ghost,)))) == frozenset({"Ghost"})
