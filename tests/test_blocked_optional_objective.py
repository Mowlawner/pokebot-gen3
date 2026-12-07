"""Live run 50 ended on NO_PROGRESS: Route 115's first encounter raised "argument of type 'RuntimeError' is not iterable" on every retry.

Two defects: the message test assumed a string where a failed trainer-source search returns an exception, and nothing handed an optional objective that
keeps failing back to the frontier, so the controller retried it (with a growing backoff) until the watchdog stopped the run.
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.nuzlocke import campaign_controller as controller_module
from modules.nuzlocke import campaign_objectives as objectives
from modules.nuzlocke import resource_runtime as runtime


# -- the TypeError ----------------------------------------------------------------------------------------------------


def run_encounter_with_goal_error(error):
    world = SimpleNamespace(map_id=(0, 30), player_coordinates=(1, 1))
    observation = SimpleNamespace(overworld=world)

    def fake_goal(*args, **kwargs):
        return None, error

    def fake_poll(call):
        return call()
        yield

    def fake_travel(map_id, graph):
        return True
        yield

    with (
        patch.object(runtime, "_preparation_training_location", return_value=((0, 30), ((1, 1),))),
        patch.object(runtime, "get_world_map_graph", return_value=object()),
        patch.object(runtime, "_travel_to_map_staged", fake_travel),
        patch.object(runtime, "observe_agent", return_value=observation),
        patch.object(runtime, "_poll_until_evaluated", fake_poll),
        patch.object(runtime, "_preparation_navigation_goal", fake_goal),
        patch.object(runtime, "print_always"),
    ):
        for _ in runtime.execute_campaign_encounter((0, 30)):
            pass


def test_a_failed_trainer_source_search_is_reported_as_no_reachable_tile_not_a_type_error():
    with pytest.raises(runtime.BotModeError, match="no reachable encounter tile"):
        run_encounter_with_goal_error(RuntimeError("no available trainer has a proven safe, cap-compatible preparation line"))


def test_a_string_error_and_a_missing_error_take_the_same_path():
    with pytest.raises(runtime.BotModeError, match="no reachable encounter tile"):
        run_encounter_with_goal_error("grass: not reachable")
    with pytest.raises(runtime.BotModeError, match="no reachable encounter tile"):
        run_encounter_with_goal_error(None)


def test_a_mandatory_trainer_gate_message_is_still_recognised_whatever_its_type():
    # an exception carrying the gate text waits for safe geometry instead of failing: it ends the objective (exhausted gate) without raising
    with patch.object(runtime, "_ENCOUNTER_TRAINER_GATE_WAIT_LIMIT", 0):
        run_encounter_with_goal_error(RuntimeError("trainer:1: mandatory trainer geometry is unsafe"))


# -- the block ---------------------------------------------------------------------------------------------------------


class FakeController:
    def __init__(self, task_kind, signature=("badges", ("a",))):
        self.last_selection = SimpleNamespace(objective=SimpleNamespace(objective_id="obtain_encounter:0:30", task_kind=task_kind))
        self._progress_signature = signature
        self._tactical_loop = object()
        self._refresh_required = False
        self._refresh_required_reason = None
        self._deferred_refresh_at = 123.0
        self.transition_reason = ""


@pytest.fixture
def ctx():
    context = SimpleNamespace()
    with patch.object(controller_module, "context", context), patch.object(objectives, "context", context):
        with patch.object(controller_module, "print_always"):
            yield context


def test_an_optional_objective_is_given_up_after_the_repeated_failure_and_the_frontier_is_asked_again(ctx):
    controller = FakeController("optional")
    assert controller_module._block_failing_optional_objective(controller, RuntimeError("x"), 4) is True
    assert ctx.campaign_blocked_objectives == {"obtain_encounter:0:30": ("badges", ("a",))}
    assert controller._tactical_loop is None and controller._refresh_required is True
    assert controller._deferred_refresh_at is None  # no backoff: replan now
    assert "blocked" in controller.transition_reason


def test_required_and_safety_objectives_are_never_blocked(ctx):
    for kind in ("required", "safety"):
        controller = FakeController(kind)
        assert controller_module._block_failing_optional_objective(controller, RuntimeError("x"), 9) is False
        assert not getattr(ctx, "campaign_blocked_objectives", {})


def test_without_a_progress_signature_nothing_is_blocked(ctx):
    controller = FakeController("optional", signature=None)
    assert controller_module._block_failing_optional_objective(controller, RuntimeError("x"), 9) is False


def test_the_threshold_is_in_the_controller_path():
    assert controller_module._OPTIONAL_OBJECTIVE_ABANDON_AFTER > controller_module._TACTICAL_FAILURE_BACKOFF_AFTER


def test_the_planner_skips_a_blocked_objective_until_the_campaign_makes_progress(ctx):
    state = object()
    signature = ("badges", ("a",))
    ctx.campaign_blocked_objectives = {"obtain_encounter:0:30": signature}
    with patch.object(objectives, "campaign_progress_signature", return_value=signature):
        assert objectives._objective_is_blocked(state, "obtain_encounter:0:30") is True
        assert objectives._objective_is_blocked(state, "obtain_encounter:0:29") is False
    with patch.object(objectives, "campaign_progress_signature", return_value=("badges", ("a", "b"))), patch.object(
        objectives, "print_always"
    ) as printed:
        assert objectives._objective_is_blocked(state, "obtain_encounter:0:30") is False
        printed.assert_called_once()
    assert ctx.campaign_blocked_objectives == {}


def test_the_progress_signature_changes_when_a_story_objective_completes():
    class Done:
        def __init__(self, value):
            self.status = objectives.FactStatus.KNOWN
            self.value = value

    def objective(name, done, kind="required"):
        return SimpleNamespace(
            objective_id=name, task_kind=kind, completion=SimpleNamespace(evaluate=lambda state, done=done: Done(done))
        )

    state = SimpleNamespace(badges=SimpleNamespace(value=()))
    with patch.object(objectives, "initial_emerald_campaign", return_value=(objective("a", True), objective("b", False))):
        first = objectives.campaign_progress_signature(state)
    with patch.object(objectives, "initial_emerald_campaign", return_value=(objective("a", True), objective("b", True))):
        second = objectives.campaign_progress_signature(state)
    with patch.object(objectives, "initial_emerald_campaign", return_value=(objective("a", True), objective("e", True, "optional"))):
        optional_only = objectives.campaign_progress_signature(state)
    assert first != second
    assert optional_only == first  # an optional objective completing (or not) is not campaign progress


# -- an encounter the party could not carry, and no preparation can be planned --------------------------------------------


def _coverage(covered, required=0.6):
    return SimpleNamespace(covered_fraction=covered, required_fraction=required, describe=lambda: f"{covered:.0%} of encounters coverable (need {required:.0%})")


def test_a_party_carrying_under_half_the_needed_share_is_hopeless_and_one_near_it_is_not():
    assert controller_module._capture_is_hopeless(_coverage(0.0)) is True
    assert controller_module._capture_is_hopeless(_coverage(0.29)) is True
    assert controller_module._capture_is_hopeless(_coverage(0.3)) is False
    assert controller_module._capture_is_hopeless(None) is False


def test_only_a_missing_plan_counts_as_preparation_unavailable_not_an_already_ready_party():
    assert controller_module._preparation_unavailable("no known mandatory trainer level to prepare toward")
    assert controller_module._preparation_unavailable("no safe training map from the encounter tables")
    assert not controller_module._preparation_unavailable("the strongest member is already at the level cap (10)")


def test_an_unpreparable_optional_encounter_is_deferred_with_its_own_reason(ctx):
    controller = FakeController("optional")
    assert controller_module._defer_unpreparable_encounter(controller, "obtain_encounter:0:30", "no known mandatory trainer level to prepare toward", _coverage(0.0)) is True
    assert ctx.campaign_blocked_objectives == {"obtain_encounter:0:30": ("badges", ("a",))}
    assert ctx.campaign_blocked_reasons["obtain_encounter:0:30"].startswith("unprepared: no known mandatory trainer level")
    assert controller._refresh_required is True and "deferred" in controller.transition_reason


def test_a_required_encounter_is_never_deferred_and_the_wrong_objective_is_left_alone(ctx):
    assert controller_module._defer_unpreparable_encounter(FakeController("required"), "obtain_encounter:0:30", "x", _coverage(0.0)) is False
    assert controller_module._defer_unpreparable_encounter(FakeController("optional"), "obtain_encounter:9:9", "x", _coverage(0.0)) is False
    assert not getattr(ctx, "campaign_blocked_objectives", {})
