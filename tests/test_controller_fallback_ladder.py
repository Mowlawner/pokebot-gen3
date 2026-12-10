"""A parked controller whose unknown never changes climbs the fallback ladder instead of idling (live runs 31, 66, 67)."""

from types import SimpleNamespace
from unittest.mock import patch

from modules.nuzlocke import campaign_controller as cc
from modules.nuzlocke.campaign_controller import CampaignController, _objective_is_optional_work
from modules.nuzlocke.uncertainty import UncertaintyTracker

MODULE = "modules.nuzlocke.campaign_controller"


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


def controller(objective="prepare_roxanne", reason="readiness deferred: RECOVERY_UNAVAILABLE"):
    instance = object.__new__(CampaignController)
    clock = Clock()
    instance._uncertainty = UncertaintyTracker(clock)
    instance._ladder_attempts = {}
    instance.transition_reason = reason
    instance._refresh_required = False
    instance._refresh_required_reason = None
    instance.current_objective_id = objective
    instance._clock = clock
    return instance


def escalate(instance, state, at=0.0):
    instance._clock.now = at
    with (
        patch(f"{MODULE}.context", state),
        patch(f"{MODULE}._sample_player_location", return_value=("MapRSE.ROUTE104", (21, 24))),
        patch(f"{MODULE}.print_always") as printed,
        patch("modules.nuzlocke.resource_runtime.get_player_location", return_value=((0, 19), (21, 24))),
        patch(f"{MODULE}.monotonic", return_value=1000.0),
    ):
        instance._escalate_parked_uncertainty()
    return printed


def fresh_state():
    return SimpleNamespace(
        campaign_training_assignment=object(),
        campaign_training_on_deck=object(),
        campaign_rejected_training_maps={},
        campaign_recovery_research_requested=False,
    )


def test_nothing_happens_before_the_deadline():
    instance, state = controller(), fresh_state()
    escalate(instance, state, at=0)
    escalate(instance, state, at=cc._PARKED_UNCERTAINTY_SECONDS - 1)
    assert state.campaign_training_assignment is not None and not state.campaign_rejected_training_maps
    assert instance._refresh_required is False


def test_the_ladder_releases_the_assignment_then_refuses_the_area_then_holds_and_asks_for_a_fresh_search():
    instance, state = controller(), fresh_state()
    deadline = cc._PARKED_UNCERTAINTY_SECONDS
    escalate(instance, state, at=0)
    printed = escalate(instance, state, at=deadline)
    assert state.campaign_training_assignment is None and instance._refresh_required_reason == "fallback_ladder"
    assert "release_optional_work" in printed.call_args[0][0]()

    instance._refresh_required = False
    escalate(instance, state, at=2 * deadline)
    assert state.campaign_rejected_training_maps == {(0, 19): 1000.0 + cc._REFUSED_AREA_SECONDS}

    instance._refresh_required = False
    printed = escalate(instance, state, at=3 * deadline)
    assert state.campaign_recovery_research_requested is True
    assert "CAMPAIGN_FALLBACK_EXHAUSTED" in printed.call_args[0][0]()
    assert instance._refresh_required is False  # a hold does not spin the controller


def test_required_story_work_is_never_released_only_held():
    instance, state = controller(objective="defeat_roxanne"), fresh_state()
    deadline = cc._PARKED_UNCERTAINTY_SECONDS
    escalate(instance, state, at=0)
    printed = escalate(instance, state, at=deadline)
    assert state.campaign_training_assignment is not None and not state.campaign_rejected_training_maps
    assert "hold_and_report" in printed.call_args[0][0]()


def test_reasons_that_are_not_the_recovery_latch_are_left_alone():
    instance, state = controller(reason="readiness deferred: OVERWORLD_UNAVAILABLE"), fresh_state()
    escalate(instance, state, at=0)
    escalate(instance, state, at=10_000)
    assert state.campaign_training_assignment is not None


def test_the_player_moving_restarts_the_deadline():
    instance, state = controller(), fresh_state()
    deadline = cc._PARKED_UNCERTAINTY_SECONDS
    instance._clock.now = 0
    with (
        patch(f"{MODULE}.context", state),
        patch(f"{MODULE}.print_always"),
        patch("modules.nuzlocke.resource_runtime.get_player_location", return_value=((0, 19), (1, 1))),
    ):
        with patch(f"{MODULE}._sample_player_location", return_value=("R", (1, 1))):
            instance._escalate_parked_uncertainty()
        instance._clock.now = deadline - 1
        with patch(f"{MODULE}._sample_player_location", return_value=("R", (2, 2))):
            instance._escalate_parked_uncertainty()
        instance._clock.now = deadline + 5
        with patch(f"{MODULE}._sample_player_location", return_value=("R", (2, 2))):
            instance._escalate_parked_uncertainty()
    assert state.campaign_training_assignment is not None


def test_optional_work_is_preparation_and_encounter_hunts_only():
    assert _objective_is_optional_work("prepare_roxanne") and _objective_is_optional_work("obtain_encounter:0:17")
    assert not _objective_is_optional_work("defeat_roxanne") and not _objective_is_optional_work(None)


def test_preparation_refuses_an_area_the_ladder_refused_until_the_refusal_lapses():
    import pytest

    from modules.nuzlocke import resource_runtime as rr

    TrainingMapUnreachable = rr.TrainingMapUnreachable

    state = SimpleNamespace(campaign_rejected_training_maps={(0, 19): 500.0})
    with patch.object(rr, "context", state), patch.object(rr, "monotonic", return_value=100.0):
        with pytest.raises(TrainingMapUnreachable, match="refused by the fallback ladder"):
            rr._require_map_the_trainee_can_train((0, 19))
    # once the refusal lapses the normal checks run again (with nothing to read here they leave the old behaviour)
    with (
        patch.object(rr, "context", state),
        patch.object(rr, "monotonic", return_value=900.0),
        patch.object(rr, "get_party", return_value=()),
    ):
        rr._require_map_the_trainee_can_train((0, 19))


def test_a_repeating_tactical_error_is_a_ladder_situation_too():
    from modules.nuzlocke.campaign_controller import _ladder_reason

    text = "tactical execution failed 16 times with the same error; retrying in 30s: NavigationError: No legal route from X to Y"
    assert _ladder_reason(text) == "TACTICAL_EXCEPTION"
    assert _ladder_reason("readiness deferred: RECOVERY_UNAVAILABLE") == "RECOVERY_UNAVAILABLE"
    assert _ladder_reason("readiness deferred: OVERWORLD_UNAVAILABLE") is None


def test_the_ladder_releases_optional_work_that_keeps_failing_with_the_same_navigation_error():
    reason = "tactical execution failed 16 times with the same error; retrying in 30s: NavigationError: No legal route"
    instance, state = controller(reason=reason), fresh_state()
    deadline = cc._PARKED_UNCERTAINTY_SECONDS
    escalate(instance, state, at=0)
    printed = escalate(instance, state, at=deadline)
    assert state.campaign_training_assignment is None and "TACTICAL_EXCEPTION" in printed.call_args[0][0]()
