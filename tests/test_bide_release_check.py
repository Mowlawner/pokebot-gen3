"""The Bide release diagnostic: the predicted release against the HP the active Pokémon then lost (Ruby run 065920's unexplained Wingull faint)."""

from modules.battle_planner import _last_bide_observation, _record_bide_release_check, bide_release_check

PREVIOUS = {"opponent": "Seedot", "release_damage": 4, "active": "Wurmple", "active_hp": 14}


def test_a_release_no_larger_than_predicted_matches():
    line = bide_release_check(
        PREVIOUS, opponent_species="Seedot", opponent_turns=0, active_species="Wurmple", active_hp=10
    )
    assert "lost=4" in line and "outcome='matches'" in line


def test_a_release_larger_than_predicted_is_flagged():
    line = bide_release_check(
        PREVIOUS, opponent_species="Seedot", opponent_turns=0, active_species="Wurmple", active_hp=3
    )
    assert "lost=11" in line and "EXCEEDS the prediction" in line


def test_a_fainted_or_replaced_active_is_reported_as_unmeasured():
    line = bide_release_check(
        PREVIOUS, opponent_species="Seedot", opponent_turns=0, active_species="Mudkip", active_hp=24
    )
    assert "unmeasured" in line and "active_before='Wurmple'" in line


def test_nothing_is_compared_before_the_release_or_for_another_foe():
    assert (
        bide_release_check(None, opponent_species="Seedot", opponent_turns=0, active_species="Wurmple", active_hp=10)
        is None
    )
    assert (
        bide_release_check(
            PREVIOUS, opponent_species="Seedot", opponent_turns=1, active_species="Wurmple", active_hp=14
        )
        is None
    )
    assert (
        bide_release_check(
            PREVIOUS, opponent_species="Zigzagoon", opponent_turns=0, active_species="Wurmple", active_hp=10
        )
        is None
    )


def test_a_bide_that_restarts_straight_after_its_release_is_still_compared():
    line = bide_release_check(
        PREVIOUS, opponent_species="Seedot", opponent_turns=2, active_species="Wurmple", active_hp=10
    )
    assert line is not None and "lost=4" in line


def test_the_recorder_remembers_the_release_turn_and_forgets_it_after_the_comparison(capsys):
    _last_bide_observation.clear()
    _record_bide_release_check(
        opponent_species="Seedot", opponent_turns=1, release_damage=4, active_species="Wurmple", active_hp=14
    )
    assert _last_bide_observation["last"]["release_damage"] == 4
    _record_bide_release_check(
        opponent_species="Seedot", opponent_turns=0, release_damage=0, active_species="Wurmple", active_hp=10
    )
    assert "last" not in _last_bide_observation
