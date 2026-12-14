from types import SimpleNamespace

from modules.nuzlocke.stall_policy import MAX_SOFT_RESETS, next_stall_action, stall_signature


def sample(location=("MapFRLG.VIRIDIAN_FOREST", (6, 13)), exp=1590, state="OVERWORLD", objective="prepare_brock"):
    return (location, exp, SimpleNamespace(name=state), objective)


def test_experience_drift_does_not_make_a_different_stall():
    assert stall_signature(sample(exp=1590)) == stall_signature(sample(exp=1649))
    assert stall_signature(sample(location=("x", (1, 1)))) != stall_signature(sample())


def test_the_same_stall_gets_a_bounded_number_of_soft_resets_and_then_no_valid_action():
    signature = stall_signature(sample())
    previous, streak, actions = None, 0, []
    for _ in range(MAX_SOFT_RESETS + 2):
        action, streak = next_stall_action(previous, streak, signature)
        actions.append(action)
        if action == "soft_reset":
            previous = signature
    assert actions == ["soft_reset"] * MAX_SOFT_RESETS + ["no_valid_action"] * 2


def test_a_different_stall_starts_over():
    first, second = stall_signature(sample()), stall_signature(sample(objective="restock"))
    assert next_stall_action(first, MAX_SOFT_RESETS, second) == ("soft_reset", 1)
    assert next_stall_action(first, MAX_SOFT_RESETS, None) == (
        "soft_reset",
        1,
    )  # an unreadable sample is never called a deadlock


def test_the_controller_stops_with_a_rule_trace_instead_of_a_third_soft_reset():
    from unittest.mock import patch

    from modules.nuzlocke import campaign_controller as cc

    messages, stops, clock = [], [], [0.0]
    controller = SimpleNamespace(
        _progress_sample=sample(),
        _SOFT_RESET_WINDOWS=cc.CampaignController._SOFT_RESET_WINDOWS,
        current_objective_id="prepare_brock",
        _execution_phase="CAMPAIGN",
        _close_tactical_loop=lambda reason: None,
        request_readiness_recheck=lambda reason: None,
        _current_tactical_failure=lambda: None,
    )
    controller._no_valid_action_trace = lambda: cc.CampaignController._no_valid_action_trace(controller)
    controller._report_no_valid_action = lambda kind, seconds, count: cc.CampaignController._report_no_valid_action(
        controller, kind, seconds, count
    )

    def attempt():
        clock[0] += 10 * cc._CONFINED_WINDOW_SECONDS  # well past the two-window gap between soft resets
        return cc.CampaignController._try_soft_reset_for_stall(controller, "confined_loop", 600.0)

    with patch.object(cc, "active_game_seconds", lambda: clock[0]), patch.object(
        cc, "print_always", lambda message: messages.append(message() if callable(message) else message)
    ), patch("modules.state_capture.capture_stall_state", lambda kind: None), patch.object(
        cc.context, "set_manual_mode", lambda *a, **k: stops.append(1), create=True
    ):
        assert [attempt() for _ in range(MAX_SOFT_RESETS + 1)] == [True] * (MAX_SOFT_RESETS + 1)

    resets = [m for m in messages if m.startswith("CAMPAIGN_STALL_SOFT_RESET")]
    alerts = [m for m in messages if m.startswith("CAMPAIGN_NO_VALID_ACTION")]
    assert len(resets) == MAX_SOFT_RESETS and len(alerts) == 1
    assert "rule_trace=" in alerts[0] and "Stopping instead of resetting again" in alerts[0]
    assert stops == [1]
