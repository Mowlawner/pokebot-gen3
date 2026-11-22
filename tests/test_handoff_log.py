"""Every change of who owns the campaign controller is in the normal log (live run 34's 23-minute cycle named neither side)."""

from modules.nuzlocke.campaign_controller import _HandoffLog, _goal_description


def test_the_first_state_and_each_change_are_reported_and_a_repeat_is_not():
    log = _HandoffLog()
    assert log.changed(("a", "CAMPAIGN", False, "none", None, None), 0)[0] is True
    assert log.changed(("a", "CAMPAIGN", False, "none", None, None), 5)[0] is False
    report, suppressed, previous = log.changed(("a", "PREPARATION", True, "none", None, None), 100)
    assert report is True and suppressed == 0 and previous == ("a", "CAMPAIGN", False, "none", None, None)


def test_a_flapping_state_is_rate_limited_and_the_flips_are_counted_on_the_next_report():
    log = _HandoffLog()
    log.changed(("x",), 0)
    reported = [log.changed((f"s{n}",), 1 + n)[0] for n in range(5)]  # five flips inside the window
    assert reported == [False] * 5 and log.suppressed == 5
    report, suppressed, _ = log.changed(("later",), _HandoffLog.MIN_FRAMES + 50)
    assert report is True and suppressed == 5 and log.suppressed == 0


def test_a_promoted_trainer_goal_names_its_trainer_and_other_goals_their_kind():
    from types import SimpleNamespace

    from modules.goals import EngageTrainer, NavigationGoal, SemanticTarget

    assert _goal_description(NavigationGoal(EngageTrainer("trainer:(0, 19):23"))) == "EngageTrainer(trainer:(0, 19):23)"
    assert _goal_description(NavigationGoal(SemanticTarget.map((0, 19)))) == "SemanticTarget"
    assert _goal_description(None) == "none"
    assert _goal_description(SimpleNamespace(target=None)) == "none"
