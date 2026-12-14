from types import SimpleNamespace as NS

import pytest

from modules.nuzlocke.flee_reason import classify_flee

pytestmark = pytest.mark.unit


def root(kind="move", category="terminal_complete", win=1.0, loss=0.0, faint=0.0):
    return NS(
        action_kind=kind,
        category=NS(value=category),
        win_probability=win,
        loss_probability=loss,
        active_faint_probability=faint,
    )


def test_route_1_training_flee_from_a_safe_fight_by_a_member_at_its_target_is_no_exp_value():
    """Run 181116: Pidgey (at its target) fled 53 Rattata/Pidgey fights whose Tackle line was win 1.00, faint 0.000."""

    assert classify_flee(objective="training", active_blocked=True, roots=(root(), root("run"))) == "no_exp_value"


def test_a_safe_fight_run_from_by_a_member_with_room_is_low_value():
    assert classify_flee(objective="training", active_blocked=False, roots=(root(),)) == "low_value"


def test_no_safe_attack_line_is_an_unsafe_matchup():
    unsafe = root(category="horizon_projection", win=0.0)
    assert classify_flee(objective="training", roots=(unsafe, root(faint=0.4, win=0.6))) == "unsafe_matchup"


def test_transit_avoid_and_no_balls_are_named_as_such():
    assert classify_flee(objective="transit", roots=(root(),)) == "transit"
    assert classify_flee(objective="avoid", roots=(root(),)) == "avoid"
    assert classify_flee(objective="capture", no_balls=True, roots=()) == "no_balls"


def test_without_root_detail_the_old_word_remains():
    assert classify_flee(objective="training") == "safety"
