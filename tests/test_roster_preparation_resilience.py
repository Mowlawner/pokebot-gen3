"""Roster preparation must not spin: at-PC shortcut, clear errors, back off."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.nuzlocke import resource_runtime as rr
from modules.nuzlocke import campaign_controller as cc


class Sentinel(Exception):
    pass


def _storage():
    slot = SimpleNamespace(slot_index=0, pokemon=SimpleNamespace(species="Mudkip", data=b"abcd"))
    return SimpleNamespace(boxes=(SimpleNamespace(slots=(slot,)),))


def _observation():
    overworld = SimpleNamespace(map_id=(1, 5), player_coordinates=(3, 4), triggers=())
    return SimpleNamespace(overworld=overworld)


def _drive(generator):
    while True:
        next(generator)


def test_already_at_a_pc_does_not_plan_a_route_to_a_center():
    trigger = SimpleNamespace(activation_locations=((1, 5, 3, 4),), activation_requirements=())
    calls = []

    def fail_if_called(*args, **kwargs):
        calls.append(1)
        raise AssertionError("route recovery must not be planned when already at a PC")

    class Loop:
        def __init__(self, *args, **kwargs):
            raise Sentinel

    with (
        patch.object(rr, "get_pokemon_storage", _storage),
        patch.object(rr, "observe_agent", lambda **kwargs: _observation()),
        patch.object(rr, "_observed_pc_trigger", lambda observation: trigger),
        patch.object(rr, "observe_route_recovery", fail_if_called),
        patch.object(rr, "get_party", lambda: ()),
        patch.object(rr, "AgentControlLoop", Loop),
    ):
        with pytest.raises(Sentinel):
            _drive(rr.execute_trainer_roster_preparation(-1))
    assert calls == []


def test_away_from_a_pc_still_requires_a_route_and_explains_why_it_failed():
    recovery = SimpleNamespace(
        center_available=True,
        safe_to_reach_center=True,
        route=None,
        calculation_timed_out=True,
        observation_available=True,
        observation_error=None,
    )
    with (
        patch.object(rr, "get_pokemon_storage", _storage),
        patch.object(rr, "observe_agent", lambda **kwargs: _observation()),
        patch.object(rr, "_observed_pc_trigger", lambda observation: None),
        patch.object(rr, "observe_route_recovery", lambda: recovery),
    ):
        with pytest.raises(rr.BotModeError, match="time budget"):
            _drive(rr.execute_trainer_roster_preparation(-1))


@pytest.mark.parametrize(
    "fields,expected",
    [
        ({"calculation_timed_out": True}, "time budget"),
        ({"observation_available": False, "observation_error": "KeyError"}, "observation unavailable"),
        ({"observation_error": "boom"}, "route search failed"),
        ({"center_available": False}, "no reachable Center"),
        ({"center_available": True, "safe_to_reach_center": False}, "not safe"),
        ({"center_available": True, "route": None}, "no executable route"),
    ],
)
def test_pc_route_failure_reasons_are_distinguished(fields, expected):
    base = dict(
        calculation_timed_out=False,
        observation_available=True,
        observation_error=None,
        center_available=True,
        safe_to_reach_center=True,
        route=None,
    )
    base.update(fields)
    assert expected in rr.describe_pc_route_failure(SimpleNamespace(**base))


class FakeController:
    _ROSTER_PREPARATION_MAX_FAILURES = cc.CampaignController._ROSTER_PREPARATION_MAX_FAILURES
    _ROSTER_PREPARATION_COOLDOWN_SECONDS = cc.CampaignController._ROSTER_PREPARATION_COOLDOWN_SECONDS
    note = cc.CampaignController._note_roster_preparation_failure

    def __init__(self):
        self._roster_prep_active = True
        self._roster_prep_failures = 0
        self._roster_prep_suppressed_until = 0.0

    def fail(self):
        self._roster_prep_active = True
        self.note(RuntimeError("no safe executable route to a PC"))


def test_repeated_roster_preparation_failures_trigger_a_cooldown():
    records = []
    controller = FakeController()
    with (
        patch.object(cc, "monotonic", lambda: 1000.0),
        patch.object(cc, "print_always", lambda message: records.append(message() if callable(message) else message)),
    ):
        controller.fail()
        controller.fail()
        assert controller._roster_prep_suppressed_until == 0.0
        controller.fail()
    assert controller._roster_prep_suppressed_until == 1000.0 + controller._ROSTER_PREPARATION_COOLDOWN_SECONDS
    assert controller._roster_prep_failures == 0
    assert len(records) == 1 and "CAMPAIGN_ROSTER_PREPARATION_SUPPRESSED" in records[0]


def test_a_failure_outside_roster_preparation_is_not_counted():
    controller = FakeController()
    controller._roster_prep_active = False
    controller.note(RuntimeError("something else"))
    assert controller._roster_prep_failures == 0


class FakePreparationController:
    _TRAINER_PREPARATION_REPEATED_FAILURES = cc.CampaignController._TRAINER_PREPARATION_REPEATED_FAILURES
    note = cc.CampaignController._note_trainer_preparation_failure
    current_objective_id = "complete_petalburg_woods"

    def __init__(self):
        self._trainer_preparation_failure_signature = None
        self._trainer_preparation_failure_count = 0
        self._trainer_preparation_force_handoff = False
        self._trainer_preparation_setup_failed_objective = None


def test_the_same_preparation_setup_failure_repeating_hands_off_to_the_battle_plan():
    records = []
    controller = FakePreparationController()
    error = RuntimeError("Currently, no encounters can happen on this map.")
    with patch.object(cc, "print_always", lambda message: records.append(message() if callable(message) else message)):
        controller.note(error)
        controller.note(error)
        assert controller._trainer_preparation_force_handoff is False
        controller.note(error)
    assert controller._trainer_preparation_force_handoff is True
    assert controller._trainer_preparation_setup_failed_objective == "complete_petalburg_woods"
    assert len(records) == 1 and "SETUP_FAILING" in records[0] and "no encounters" in records[0]


def test_different_preparation_failures_do_not_accumulate_toward_a_handoff():
    controller = FakePreparationController()
    with patch.object(cc, "print_always", lambda message: None):
        for index in range(6):
            controller.note(RuntimeError(f"distinct failure {index}"))
    assert controller._trainer_preparation_force_handoff is False


def test_the_setup_failure_handoff_stays_after_the_one_cycle_flag_is_cleared():
    controller = FakePreparationController()
    error = RuntimeError("no encounters")
    with patch.object(cc, "print_always", lambda message: None):
        for _ in range(3):
            controller.note(error)
        controller._trainer_preparation_force_handoff = False  # readiness read CONTINUE and cleared it
        controller.note(error)
    assert controller._trainer_preparation_setup_failed_objective == "complete_petalburg_woods"


class FakeSceneController:
    _SCENE_LEAD_ROTATE_WITHIN_TILES = cc.CampaignController._SCENE_LEAD_ROTATE_WITHIN_TILES
    _SCENE_LEAD_MAX_ATTEMPTS = cc.CampaignController._SCENE_LEAD_MAX_ATTEMPTS
    _capability_with_scene_lead = cc.CampaignController._capability_with_scene_lead
    _last_readiness_for_scene = staticmethod(cc.CampaignController._last_readiness_for_scene)
    _scene_hazard_distance = staticmethod(lambda world, trainer_id: world.distance)


def _scene_execution(mandatory=True, log=None, steps=("a", "b", "c", "d")):
    def capability():
        for step in steps:
            log.append(f"step:{step}")
            yield step

    objective = SimpleNamespace(
        objective_id="complete_petalburg_woods",
        resource_policy=SimpleNamespace(mandatory_battle=mandatory),
    )
    return SimpleNamespace(capability=capability, objective=objective)


def _scene_context(lead_index):
    checkpoint = SimpleNamespace(trainer_affordance_id="devon_goods_researcher")
    return SimpleNamespace(
        campaign_trainer_readiness=SimpleNamespace(lead_party_index=lead_index),
        campaign_readiness_diagnostic=SimpleNamespace(trainer_checkpoint=checkpoint),
    )


def _observer(distances):
    remaining = list(distances)

    def observe(*args, **kwargs):
        distance = remaining.pop(0) if len(remaining) > 1 else remaining[0]
        return SimpleNamespace(overworld=SimpleNamespace(distance=distance))

    return observe


def _drive_scene(execution, distances, rotation, printed=None):
    with (
        patch.object(cc, "context", _scene_context(2)),
        patch.object(cc, "ensure_campaign_trainer_lead", rotation),
        patch.object(cc, "observe_agent", _observer(distances)),
        patch.object(cc, "print_always", lambda message: printed.append(message()) if printed is not None else None),
    ):
        return list(FakeSceneController()._capability_with_scene_lead(execution))


def test_the_lead_rotates_once_when_the_avatar_nears_the_scene_and_before_it_enters():
    log = []

    def rotation(index, *, trainer_id, reason):
        log.append(("rotate", index, trainer_id))
        yield None
        return True

    # Far, far, then within four tiles of the sight line: rotation lands between step b and step c.
    _drive_scene(_scene_execution(log=log), [9, 7, 4, 3, 2, 1], rotation)
    assert log == ["step:a", "step:b", ("rotate", 2, "devon_goods_researcher"), "step:c", "step:d"]


def test_no_rotation_is_attempted_once_the_avatar_is_inside_the_sight_line():
    log = []
    printed = []

    def rotation(index, *, trainer_id, reason):
        log.append("rotate")
        yield None
        return True

    _drive_scene(_scene_execution(log=log), [0], rotation, printed)
    assert "rotate" not in log
    assert log == ["step:a", "step:b", "step:c", "step:d"]
    assert any("already inside" in line for line in printed)


def test_a_failed_rotation_holds_the_capability_and_retries_before_the_scene_runs():
    log = []
    printed = []
    attempts = []

    def flaky_rotation(index, *, trainer_id, reason):
        attempts.append(1)
        log.append("rotate")
        yield None
        return len(attempts) == 2  # fails once, succeeds on the retry

    _drive_scene(_scene_execution(log=log), [3], flaky_rotation, printed)
    # No capability step happens between the failed attempt and the retry: the avatar holds still.
    assert log == ["rotate", "rotate", "step:a", "step:b", "step:c", "step:d"]
    assert not any("continuing with the current lead" in line for line in printed)


def test_a_rotation_that_never_succeeds_gives_up_after_the_attempt_limit_and_runs_the_scene():
    log = []
    printed = []

    def failing_rotation(index, *, trainer_id, reason):
        log.append("rotate")
        yield None
        return False

    _drive_scene(_scene_execution(log=log), [3], failing_rotation, printed)
    assert log == ["rotate"] * 3 + ["step:a", "step:b", "step:c", "step:d"]
    assert any("after 3 attempts" in line for line in printed)


def test_a_retry_that_finds_the_avatar_inside_the_sight_line_stops_trying():
    log = []

    def rotation(index, *, trainer_id, reason):
        log.append("rotate")
        yield None
        return False

    _drive_scene(_scene_execution(log=log), [3, 0], rotation)
    assert log == ["rotate", "step:a", "step:b", "step:c", "step:d"]


def test_an_unknown_scene_geometry_never_rotates_and_the_scene_still_runs():
    log = []

    def rotation(index, *, trainer_id, reason):
        log.append("rotate")
        yield None
        return True

    _drive_scene(_scene_execution(log=log), [None], rotation)
    assert "rotate" not in log and len(log) == 4


def test_a_capability_without_a_scripted_trainer_battle_is_not_wrapped():
    log = []
    with patch.object(cc, "context", _scene_context(1)):
        loop = FakeSceneController()._capability_with_scene_lead(_scene_execution(mandatory=False, log=log))
        assert list(loop) == ["a", "b", "c", "d"]


def test_the_scene_distance_is_manhattan_to_the_nearest_sight_line_tile_on_the_same_map():
    trigger = SimpleNamespace(
        affordance_id="devon_goods_researcher",
        trigger_id="devon_goods_researcher",
        hazard_locations=frozenset({((24, 11), (10, 5)), ((24, 11), (10, 6)), ((9, 9), (0, 0))}),
    )
    other = SimpleNamespace(affordance_id="trainer:x", trigger_id="x", hazard_locations=frozenset({((24, 11), (1, 1))}))
    world = SimpleNamespace(map_id=(24, 11), player_coordinates=(6, 5), triggers=(other, trigger))
    distance = cc.CampaignController._scene_hazard_distance
    assert distance(world, "devon_goods_researcher") == 4
    world.player_coordinates = (10, 6)
    assert distance(world, "devon_goods_researcher") == 0
    assert distance(world, "missing") is None


def _stage(reason="stage_unavailable:avoid_and_ignore_unreachable; candidate_count=2", **overrides):
    values = dict(
        reason=reason,
        next_map=(0, 0),
        current_map=(8, 4),
        known_hazard_ids=(),
        unresolved_hazard_ids=(),
        mandatory_hazard_ids=(),
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def test_a_probe_failure_with_no_trainer_evidence_escapes_to_ordinary_travel_after_repeats():
    assert cc._encounter_stage_escape_goal(_stage(), 2) is None
    goal = cc._encounter_stage_escape_goal(_stage(), 3)
    assert goal is not None
    assert goal.target.target_map == (0, 0)
    assert goal.constraints.trainer_mode.name == "AVOID"


def test_a_stage_with_trainer_evidence_or_no_next_map_is_never_escaped():
    for stage in (
        _stage(known_hazard_ids=("trainer:cindy",)),
        _stage(unresolved_hazard_ids=("trainer:x",)),
        _stage(mandatory_hazard_ids=("trainer:y",)),
        _stage(next_map=None),
        _stage(reason="stage_unavailable:trainer_exposure_requires_preparation"),
    ):
        assert cc._encounter_stage_escape_goal(stage, 50) is None
    assert cc._encounter_stage_escape_goal(None, 50) is None


def test_every_unreachable_exit_is_reported_with_its_own_error():
    from modules.nuzlocke import resource_runtime as rr
    from modules.navigation import NavigationError
    from modules.goals import TrainerMode

    transitions = (
        SimpleNamespace(kind="warp", entry=((8, 4), (1, 8)), destination=((0, 0), (1, 1)), required_facing=None),
        SimpleNamespace(kind="warp", entry=((8, 4), (2, 8)), destination=((0, 0), (2, 1)), required_facing=None),
    )
    overworld = SimpleNamespace(map_id=(8, 4), player_coordinates=(7, 4), triggers=())
    printed = []
    rr._encounter_stage_probe_cache.clear()
    rr._last_stage_probe_failure_signature = None
    with (
        patch.object(rr, "_encounter_stage_world_signature", return_value=("pc",)),
        patch.object(rr, "_probe_encounter_stage_route", side_effect=NavigationError("no approach tile")),
        patch.object(rr, "print_always", lambda message: printed.append(message() if callable(message) else message)),
        patch.object(rr, "print_campaign_encounter_stage", lambda evidence: None),
    ):
        selected, mode, reason = rr._encounter_stage_trainer_mode(overworld, transitions, (0, 0))
        rr._encounter_stage_trainer_mode(overworld, transitions, (0, 0))
    assert selected is None and mode is TrainerMode.AVOID and "avoid_and_ignore_unreachable" in reason
    assert len(printed) == 1, "the same failure must be reported once"
    text = printed[0]
    assert "CAMPAIGN_ENCOUNTER_STAGE_PROBE_FAILURE" in text and "no approach tile" in text
    assert "avoid#0" in text and "ignore#1" in text and "NavigationError" in text


class FakeStatusController:
    _publish_status_for_execution = cc.CampaignController._publish_status_for_execution

    def __init__(self, phase, loop):
        self._execution_phase = phase
        self._tactical_loop = loop
        self._last_published_campaign_status = None
        self.current_tactical_goal = None

    def _emit_campaign_snapshot(self, status):
        pass


@pytest.mark.parametrize(
    "phase,loop,kept",
    [("PREPARATION", object(), True), ("PREPARATION", None, False), ("CAMPAIGN", object(), False)],
)
def test_a_status_boundary_keeps_the_preparation_target_only_while_the_preparation_loop_is_mounted(phase, loop, kept):
    fake_context = SimpleNamespace(campaign_preparation_target="Route 102 grass", campaign_status=None)
    with patch.object(cc, "context", fake_context):
        FakeStatusController(phase, loop)._publish_status_for_execution(None, None, "Preparing")
    assert (fake_context.campaign_preparation_target == "Route 102 grass") is kept


class FakeStallController:
    _observe_mounted_stall = cc.CampaignController._observe_mounted_stall

    def __init__(self, phase, seconds, max_gap=0.0):
        self._stall_max_gap = max_gap
        self._stall_last_call = None
        self._execution_phase = phase
        self._tactical_loop = object()
        self.transition_reason = "prepare"
        self.current_objective_id = "complete_petalburg_woods"
        self.current_tactical_goal = None
        self._trainer_preparation_force_handoff = False
        self._refresh_required = False
        self._refresh_required_reason = None
        self.status = None
        self.closed = []
        self._player_sample_age = 10_000
        self._stall_watchdog = SimpleNamespace(observe=lambda signature, active: seconds)
        self.signatures = []

    def _close_tactical_loop(self, reason):
        self.closed.append(reason)


def _observe(controller):
    printed = []
    with (
        patch.object(cc, "print_always", lambda message: printed.append(message() if callable(message) else message)),
        patch.object(cc, "_sample_player_location", lambda: ("map", (1, 2))),
        patch.object(cc, "_sample_party_exp", lambda: 1234),
    ):
        controller._observe_mounted_stall(SimpleNamespace(status=SimpleNamespace(value="ready")))
    return printed


def test_a_preparation_with_no_movement_or_experience_for_three_minutes_hands_off_to_the_battle_plan():
    controller = FakeStallController("PREPARATION", 200.0)
    printed = _observe(controller)
    assert controller._trainer_preparation_force_handoff is True
    assert controller.closed == ["preparation_stalled_watchdog"]
    assert controller._execution_phase == "CAMPAIGN" and controller._refresh_required is True
    assert controller._stall_watchdog is None
    assert any("CAMPAIGN_TRAINER_PREPARATION_STALLED" in line and "source='watchdog'" in line for line in printed)


def test_a_stall_that_is_one_blocked_step_is_reported_and_not_handed_off():
    # Run 33: a 229 s synchronous evaluation inside one step, then a false preparation handoff.
    for phase in ("PREPARATION", "RECOVERY"):
        controller = FakeStallController(phase, 230.0, max_gap=229.5)
        printed = _observe(controller)
        assert controller.closed == [] and controller._trainer_preparation_force_handoff is False
        assert controller._execution_phase == phase and controller._stall_watchdog is None
        assert any("CAMPAIGN_CONTROLLER_BLOCKED_STEP" in line for line in printed)


def test_a_recovery_route_that_makes_no_progress_is_dropped_and_replanned_a_bounded_number_of_times():
    controller = FakeStallController("RECOVERY", 200.0)
    controller._recovery_status = "RUNNING"
    for attempt in range(1, 4):
        controller._execution_phase = "RECOVERY"
        controller._stall_watchdog = SimpleNamespace(observe=lambda signature, active: 200.0)
        printed = _observe(controller)
        assert controller.closed[-1] == "recovery_stalled_watchdog"
        assert controller._execution_phase == "CAMPAIGN" and controller._refresh_required_reason == "recovery_stalled"
        assert controller._recovery_status is None
        assert any("CAMPAIGN_RECOVERY_STALLED" in line and f"handoff={attempt}/3" in line for line in printed)
    # The fourth stall only reports; recovery is not retried forever.
    controller._execution_phase = "RECOVERY"
    controller._stall_watchdog = SimpleNamespace(observe=lambda signature, active: 200.0)
    printed = _observe(controller)
    assert len(controller.closed) == 3
    assert any("CAMPAIGN_CONTROLLER_STALLED" in line for line in printed)


def test_a_stall_outside_preparation_or_under_the_handoff_threshold_only_reports():
    for phase, seconds in (("CAMPAIGN", 500.0), ("PREPARATION", 100.0), ("RECOVERY", 100.0)):
        controller = FakeStallController(phase, seconds)
        printed = _observe(controller)
        assert controller._trainer_preparation_force_handoff is False and controller.closed == []
        assert any("CAMPAIGN_CONTROLLER_STALLED" in line for line in printed)


def test_a_controller_stall_saves_the_failing_state_for_offline_replay():
    """Run 221604 stalled in Petalburg Woods with nothing on disk to replay: the other stall reports save a state, this one now does too."""

    from unittest.mock import patch

    controller = FakeStallController("CAMPAIGN", 500.0)
    with patch("modules.state_capture.capture_stall_state") as capture:
        printed = _observe(controller)
    assert any("CAMPAIGN_CONTROLLER_STALLED" in line for line in printed)
    capture.assert_called_once_with("controller_stalled")


def test_a_recursion_error_names_its_cycle_in_the_money_trainer_failure_hint():
    from modules.nuzlocke.emerald_capabilities import _traceback_hint

    def ping(depth=0):
        return pong(depth + 1)

    def pong(depth):
        return ping(depth)

    try:
        ping()
    except RecursionError as error:
        hint = _traceback_hint(error)
    assert hint.startswith(" [frames: ") and "ping:" in hint and "pong:" in hint
    assert hint.count("ping:") == 1 and hint.count("pong:") == 1, "frames must be deduplicated"
    assert _traceback_hint(ValueError("no traceback")) == ""


def test_the_stall_records_carry_the_largest_gap_between_controller_steps():
    controller = FakeStallController("PREPARATION", 200.0)
    controller._stall_last_call = 100.0
    printed = []
    with (
        patch.object(cc, "monotonic", lambda: 340.0),
        patch.object(cc, "print_always", lambda message: printed.append(message() if callable(message) else message)),
        patch.object(cc, "_sample_player_location", lambda: ("map", (1, 2))),
        patch.object(cc, "_sample_party_exp", lambda: 1234),
    ):
        controller._observe_mounted_stall(SimpleNamespace(status=SimpleNamespace(value="ready")))
    assert any("max_step_gap=240s" in line for line in printed)


class FakeFailureController:
    _note_tactical_failure = cc.CampaignController._note_tactical_failure
    _note_planning_dead_end = cc.CampaignController._note_planning_dead_end
    _observe_planning_dead_end = cc.CampaignController._observe_planning_dead_end
    _report_no_valid_action = cc.CampaignController._report_no_valid_action
    _no_valid_action_trace = cc.CampaignController._no_valid_action_trace
    _current_tactical_failure = cc.CampaignController._current_tactical_failure
    _observe_no_progress = cc.CampaignController._observe_no_progress
    _observe_confinement = cc.CampaignController._observe_confinement
    _observe_revisit = cc.CampaignController._observe_revisit
    _sticky_objective = cc.CampaignController._sticky_objective
    _observe_no_experience = cc.CampaignController._observe_no_experience

    def _try_soft_reset_for_stall(
        self, kind, seconds
    ):  # these tests are about the report; the soft reset has its own tests below
        return False

    def __init__(self):
        self.current_objective_id = "complete_petalburg_woods"
        self.current_tactical_goal = "goal"
        self.transition_reason = ""
        self._tactical_loop = None
        self._refresh_required = True
        self._refresh_required_reason = "tactical_exception"
        self._execution_phase = "CAMPAIGN"
        self.status = SimpleNamespace(value="unknown")


def _failures(controller, count, message="No legal route from X"):
    printed = []
    with patch.object(cc, "print_always", lambda m: printed.append(m() if callable(m) else m)):
        for _ in range(count):
            controller._refresh_required = True
            controller._note_tactical_failure(RuntimeError(message))
    return printed


def test_a_repeated_tactical_failure_is_reported_on_doubling_and_backs_the_retry_off():
    controller = FakeFailureController()
    printed = _failures(controller, 5)
    # Reported at repeats 1, 2 and 4 only.
    assert [line for line in printed if "repeats=" in line].__len__() == 3
    assert any("repeats=4" in line and "No legal route" in line for line in printed)
    # From the third identical failure the immediate refresh is replaced by a deferred one.
    assert controller._refresh_required is False and controller._deferred_refresh_at > 0
    assert "failed 5 times" in controller.transition_reason


def test_a_different_failure_restarts_the_count_and_keeps_the_immediate_refresh():
    controller = FakeFailureController()
    _failures(controller, 4)
    _failures(controller, 1, message="a different error")
    assert controller._refresh_required is True


def test_no_progress_is_reported_whatever_the_controller_state_does():
    controller = FakeFailureController()
    clock = [0.0]
    controller._progress_watchdog = cc._ProgressWatchdog(
        first_report_after=240.0, repeat_every=240.0, clock=lambda: clock[0]
    )
    controller._progress_sample_age = 10_000
    controller._progress_sample = None
    printed = []
    with (
        patch.object(cc, "print_always", lambda m: printed.append(m() if callable(m) else m)),
        patch.object(cc, "_sample_player_location", lambda: ("map", (1, 2))),
        patch.object(cc, "_sample_party_exp", lambda: 500),
        patch.object(cc, "_live_game_state", lambda: "OVERWORLD"),
    ):
        for step in range(0, 300, 30):
            clock[0] = float(step)
            controller._progress_sample_age = 10_000
            controller.transition_reason = f"flip {step % 2}"  # the controller state keeps changing
            controller._observe_no_progress()
    assert any("CAMPAIGN_NO_PROGRESS" in line and "OVERWORLD" in line for line in printed)


def _no_progress_run(pending_age):
    controller = FakeFailureController()
    clock = [0.0]
    controller._progress_watchdog = cc._ProgressWatchdog(
        first_report_after=240.0, repeat_every=240.0, clock=lambda: clock[0]
    )
    controller._progress_sample_age = 10_000
    controller._progress_sample = None
    printed = []
    with (
        patch.object(cc, "print_always", lambda m: printed.append(m() if callable(m) else m)),
        patch.object(cc, "_sample_player_location", lambda: ("map", (1, 2))),
        patch.object(cc, "_sample_party_exp", lambda: 500),
        patch.object(cc, "_live_game_state", lambda: "OVERWORLD"),
        patch.object(cc, "background_assessment_age", lambda: pending_age),
    ):
        for step in range(0, 300, 30):  # 300 game seconds pass, as in a fast unthrottled run
            clock[0] = float(step)
            controller._progress_sample_age = 10_000
            controller._observe_no_progress()
    return printed


def test_no_progress_is_not_reported_while_a_background_assessment_is_inside_its_budget():
    assert not any("CAMPAIGN_NO_PROGRESS" in line for line in _no_progress_run(pending_age=15.0))


def test_no_progress_is_reported_when_the_background_assessment_is_past_its_budget():
    hung = cc.BACKGROUND_ASSESSMENT_SECONDS + cc._PENDING_ASSESSMENT_GRACE_SECONDS + 1
    assert any("CAMPAIGN_NO_PROGRESS" in line for line in _no_progress_run(pending_age=hung))


def test_the_tactical_failure_record_names_the_calls_that_raised_it():
    """Supervised run 11 failed the same plan six times and the record could not say which call raised it."""

    def deepest():
        raise RuntimeError("No legal route from X")

    def middle():
        deepest()

    controller = FakeFailureController()
    printed = []
    with patch.object(cc, "print_always", lambda m: printed.append(m() if callable(m) else m)):
        try:
            middle()
        except RuntimeError as error:
            controller._note_tactical_failure(error)
    assert printed and "where='deepest:" in printed[0] and "<- middle:" in printed[0]


def test_a_failure_with_no_known_objective_still_hands_off_instead_of_being_suppressed_forever():
    """``None == None`` used to read as "already handed off", so the repeat hand-off never fired (run 27 spun 3,500 times)."""

    controller = FakePreparationController()
    controller.current_objective_id = None
    error = RuntimeError("same failure")
    with patch.object(cc, "print_always", lambda message: None):
        for _ in range(3):
            controller.note(error)
    assert controller._trainer_preparation_force_handoff is True


def test_the_stall_limit_can_be_one_round_and_defaults_to_two():
    stalled, hand_off = cc._preparation_stall_decision(True, ("sig",), ("sig",), 0, limit=1)
    assert hand_off is True and stalled == 1
    assert cc._preparation_stall_decision(True, ("sig",), ("sig",), 0)[1] is False  # default: two rounds
    assert cc._preparation_stall_decision(True, ("sig",), ("sig",), 1)[1] is True


def test_only_the_introductory_rival_is_marked_losable():
    from modules.nuzlocke.campaign_objectives import initial_emerald_campaign

    flagged = {
        objective.objective_id
        for objective in initial_emerald_campaign()
        if getattr(getattr(objective, "resource_policy", None), "losing_is_acceptable", False)
    }
    assert flagged == {"complete_intro_rival"}


# --- the confinement watchdog: moving, but never leaving a few tiles (run supervised_1201_092427, Route 104 and the Woods door) ---


def _confined(clock, **kwargs):
    return cc._ConfinementWatchdog(window=300.0, max_tiles=4, clock=lambda: clock[0], **kwargs)


def test_a_bounce_between_a_few_tiles_is_reported_after_the_window():
    clock = [0.0]
    watchdog = _confined(clock)
    tiles = [("r104", (11, 29)), ("r104", (11, 30)), ("woods", (15, 5))]
    reports = []
    for step in range(0, 700, 10):
        clock[0] = float(step)
        seconds = watchdog.observe(tiles[(step // 10) % 3], (500, "objective"))
        if seconds is not None:
            reports.append((step, seconds))
    assert reports and reports[0][0] == 300 and reports[0][1] == 300.0
    assert len(reports) == 2  # and again one window later while it continues


def test_leaving_the_area_gaining_experience_or_changing_objective_restarts_the_window():
    clock = [0.0]
    watchdog = _confined(clock)
    for step in range(0, 280, 10):  # 280 s inside two tiles
        clock[0] = float(step)
        assert watchdog.observe(("m", (step // 10 % 2, 0)), (500, "o")) is None
    clock[0] = 290.0
    assert watchdog.observe(("m", (0, 0)), (520, "o")) is None  # experience gained: a restart
    clock[0] = 580.0
    assert watchdog.observe(("m", (1, 0)), (520, "o")) is None  # 290 s since the restart: still inside the window
    clock[0] = 600.0
    assert watchdog.observe(("m", (1, 0)), (520, "o")) == 310.0  # 310 s since the restart at 290
    clock2 = [0.0]
    walk = _confined(clock2)
    for step in range(0, 1000, 10):  # a walk across many tiles never reports
        clock2[0] = float(step)
        assert walk.observe(("m", (step // 10, 0)), (500, "o")) is None


def test_the_confinement_report_needs_real_time_too():
    clock = [0.0]
    wall = [0.0]
    watchdog = _confined(clock, min_wall_seconds=60.0, wall_clock=lambda: wall[0])
    watchdog.observe(("m", (0, 0)), (1, "o"))
    clock[0] = 400.0  # an unthrottled run: lots of game time, no wall time
    assert watchdog.observe(("m", (1, 0)), (1, "o")) is None
    wall[0] = 61.0
    clock[0] = 410.0
    assert watchdog.observe(("m", (0, 0)), (1, "o")) is not None


def test_the_controller_reports_a_bounce_as_no_progress_and_captures_the_state():
    controller = FakeFailureController()
    clock = [0.0]
    controller._progress_watchdog = cc._ProgressWatchdog(
        first_report_after=240.0, repeat_every=240.0, clock=lambda: clock[0]
    )
    controller._confinement_watchdog = cc._ConfinementWatchdog(window=300.0, max_tiles=12, clock=lambda: clock[0])
    controller._confinement_sample_at = None
    controller._progress_sample_age = 10_000
    controller._progress_sample = None
    position = [(11, 29)]
    printed, captured = [], []
    with (
        patch.object(cc, "print_always", lambda m: printed.append(m() if callable(m) else m)),
        patch.object(cc, "_sample_player_location", lambda: ("r104", position[0])),
        patch.object(cc, "_sample_party_exp", lambda: 500),
        patch.object(cc, "_live_game_state", lambda: "OVERWORLD"),
        patch("modules.state_capture.capture_stall_state", lambda reason: captured.append(reason)),
    ):
        for step in range(0, 400, 10):
            clock[0] = float(step)
            position[0] = (
                11,
                29 + (step // 10) % 2,
            )  # the sample changes every time, so the exact-sample watchdog never fires
            controller._progress_sample_age = 10_000
            controller._observe_no_progress()
    assert captured == ["confined_loop"]
    assert any("CAMPAIGN_NO_PROGRESS" in line and "never left" in line for line in printed)


def test_a_moment_without_an_objective_does_not_hide_a_two_tile_bounce():
    """Run 231152: complete_petalburg_woods flipped to None 161 times between two Woods tiles and every flip restarted the window."""

    controller = FakeFailureController()
    clock = [0.0]
    controller._progress_watchdog = cc._ProgressWatchdog(
        first_report_after=240.0, repeat_every=240.0, clock=lambda: clock[0]
    )
    controller._confinement_watchdog = cc._ConfinementWatchdog(window=300.0, max_tiles=12, clock=lambda: clock[0])
    controller._confinement_sample_at = None
    controller._progress_sample_age = 10_000
    controller._progress_sample = None
    position = [(6, 33)]
    printed, captured = [], []
    with (
        patch.object(cc, "print_always", lambda m: printed.append(m() if callable(m) else m)),
        patch.object(cc, "_sample_player_location", lambda: ("woods", position[0])),
        patch.object(cc, "_sample_party_exp", lambda: 500),
        patch.object(cc, "_live_game_state", lambda: "OVERWORLD"),
        patch("modules.state_capture.capture_stall_state", lambda reason: captured.append(reason)),
    ):
        for step in range(0, 400, 10):
            clock[0] = float(step)
            position[0] = (6 + 2 * ((step // 10) % 2), 33)
            controller.current_objective_id = None if (step // 10) % 3 == 0 else "complete_petalburg_woods"
            controller._progress_sample_age = 10_000
            controller._observe_no_progress()
    assert captured == ["confined_loop"]


# --- the revisit watchdog: a loop longer than the confinement area (run supervised_1201 101833: Petalburg City, 1.3 million frames) ---


def _revisit(clock, **kwargs):
    return cc._RevisitWatchdog(window=300.0, clock=lambda: clock[0], **kwargs)


def test_a_lap_longer_than_the_confinement_area_is_reported():
    clock = [0.0]
    watchdog = _revisit(clock)
    lap = [("petalburg", (x, 12)) for x in range(15, 7, -1)] + [
        ("petalburg", (15, y)) for y in (11, 10)
    ]  # ten distinct tiles, walked again and again
    assert len(lap) > 4
    reports = []
    for step in range(0, 1200, 10):
        clock[0] = float(step)
        seconds = watchdog.observe(lap[(step // 10) % len(lap)], (500, "obtain_encounter"))
        if seconds is not None:
            reports.append(step)
    assert reports and reports[0] >= 300


def test_a_long_confined_loop_of_twenty_five_tiles_is_reported_where_the_confinement_watchdog_is_not():
    clock = [0.0]
    revisit = _revisit(clock)
    confined = cc._ConfinementWatchdog(window=300.0, max_tiles=12, clock=lambda: clock[0])
    lap = [("m", (x, 0)) for x in range(25)]
    revisit_reports = confined_reports = 0
    for step in range(0, 2000, 10):
        clock[0] = float(step)
        tile = lap[(step // 10) % len(lap)]
        revisit_reports += revisit.observe(tile, (1, "o")) is not None
        confined_reports += confined.observe(tile, (1, "o")) is not None
    assert revisit_reports >= 1
    assert confined_reports == 0


def test_straight_travel_experience_and_a_new_objective_never_trip_the_revisit_watchdog():
    clock = [0.0]
    walk = _revisit(clock)
    for step in range(0, 3000, 10):  # a long walk: one sample per tile, never a ratio
        clock[0] = float(step)
        assert walk.observe(("m", (step // 10, 0)), (1, "o")) is None
    clock2 = [0.0]
    watchdog = _revisit(clock2)
    lap = [("m", (x, 0)) for x in range(10)]
    exp = 100
    for step in range(0, 1500, 10):
        clock2[0] = float(step)
        if step % 200 == 0:
            exp += 5  # training: experience keeps arriving, the window keeps restarting
        assert watchdog.observe(lap[(step // 10) % 10], (exp, "o")) is None


def test_the_controller_captures_and_reports_a_long_loop_as_a_revisit():
    controller = FakeFailureController()
    clock = [0.0]
    controller._progress_watchdog = cc._ProgressWatchdog(
        first_report_after=240.0, repeat_every=240.0, clock=lambda: clock[0]
    )
    controller._confinement_watchdog = cc._ConfinementWatchdog(window=300.0, max_tiles=12, clock=lambda: clock[0])
    controller._confinement_sample_at = None
    controller._revisit_watchdog = cc._RevisitWatchdog(window=300.0, clock=lambda: clock[0])
    controller._revisit_sample_at = None
    controller._progress_sample_age = 10_000
    controller._progress_sample = None
    position = [(0, 12)]
    printed, captured = [], []
    with (
        patch.object(cc, "print_always", lambda m: printed.append(m() if callable(m) else m)),
        patch.object(cc, "_sample_player_location", lambda: ("petalburg", position[0])),
        patch.object(cc, "_sample_party_exp", lambda: 500),
        patch.object(cc, "_live_game_state", lambda: "OVERWORLD"),
        patch("modules.state_capture.capture_stall_state", lambda reason: captured.append(reason)),
    ):
        for step in range(0, 2000, 10):
            clock[0] = float(step)
            position[0] = ((step // 10) % 25, 12)  # twenty-five tiles, walked again and again
            controller._progress_sample_age = 10_000
            controller._observe_no_progress()
    assert captured and set(captured) == {"revisit_loop"}
    assert any("CAMPAIGN_NO_PROGRESS" in line and "re-walking" in line for line in printed)


def test_a_report_does_not_carry_the_failure_of_an_earlier_objective():
    controller = FakeFailureController()
    _failures(controller, 1)
    assert controller._current_tactical_failure() is not None
    controller.current_objective_id = "prepare_roxanne"  # the Woods were completed since
    assert controller._current_tactical_failure() is None


def test_standing_still_is_not_re_walking():
    clock = [0.0]
    watchdog = cc._RevisitWatchdog(window=300.0, clock=lambda: clock[0])
    reports = []
    for step in range(0, 2000, 10):  # a Center stay: two tiles, mostly the same one
        clock[0] = float(step)
        reports.append(watchdog.observe(("center", (7, 4) if step % 200 else (7, 5)), (500, "o")))
    assert not any(report is not None for report in reports)


def test_a_loop_report_says_what_the_window_held():
    clock = [0.0]
    watchdog = cc._RevisitWatchdog(window=300.0, clock=lambda: clock[0])
    for step in range(0, 2000, 10):
        clock[0] = float(step)
        watchdog.observe(("woods", ((step // 10) % 25, 12)), (500, "o"))
    text = watchdog.describe()
    assert "moved=" in text and "still=" in text and "woods=" in text


# --- the experience-only watchdog: a preparation that fights and flees without gaining anything (run 123032: 233 fled battles, no report) ---


def test_a_preparation_without_experience_is_reported_wherever_the_avatar_is():
    clock = [0.0]
    watchdog = cc._NoExperienceWatchdog(window=1800.0, clock=lambda: clock[0])
    reports = []
    for step in range(0, 4000, 10):
        clock[0] = float(step)
        seconds = watchdog.observe(1234, "prepare_roxanne", preparing=True)
        if seconds is not None:
            reports.append(step)
    assert reports and reports[0] >= 1800


def test_experience_a_new_objective_or_a_non_preparation_never_trips_it():
    clock = [0.0]
    gaining = cc._NoExperienceWatchdog(window=1800.0, clock=lambda: clock[0])
    for step in range(0, 6000, 10):
        clock[0] = float(step)
        assert (
            gaining.observe(100 + step // 300, "prepare_roxanne", preparing=True) is None
        )  # experience arrives every five minutes
    idle = cc._NoExperienceWatchdog(window=1800.0, clock=lambda: clock[0])
    for step in range(0, 6000, 10):
        clock[0] = float(step)
        assert idle.observe(5, "travel", preparing=False) is None  # not a preparation


# --- the first report of a stall is a soft reset (runs 131851, 194517, 202707: every resume from the captured state carried on) ---


class SoftResetController:
    _SOFT_RESET_WINDOWS = cc.CampaignController._SOFT_RESET_WINDOWS
    _try_soft_reset_for_stall = cc.CampaignController._try_soft_reset_for_stall

    def __init__(self):
        self.current_objective_id = "prepare_roxanne"
        self._execution_phase = "PREPARATION"
        self._progress_sample = (("route104", (10, 38)), 100, "OVERWORLD", "prepare_roxanne")
        self.status = None
        self.transition_reason = None
        self.closed = []
        self.rechecks = []
        self._confinement_watchdog = object()
        self._revisit_watchdog = object()
        self._no_experience_watchdog = object()
        self._progress_watchdog = object()

    def _close_tactical_loop(self, reason):
        self.closed.append(reason)

    def request_readiness_recheck(self, reason):
        self.rechecks.append(reason)


def _soft_reset(controller, clock, kind="confined_loop"):
    printed, captured = [], []
    with (
        patch.object(cc, "active_game_seconds", lambda: clock[0]),
        patch.object(cc, "print_always", lambda m: printed.append(m() if callable(m) else m)),
        patch("modules.state_capture.capture_stall_state", lambda reason: captured.append(reason)),
    ):
        return controller._try_soft_reset_for_stall(kind, 300.0), printed, captured


def test_the_first_stall_drops_the_capability_and_the_memory_and_is_not_reported():
    controller, clock = SoftResetController(), [1000.0]
    done, printed, captured = _soft_reset(controller, clock)
    assert done and controller.closed == ["stall_soft_reset"] and controller.rechecks == ["stall_soft_reset"]
    assert captured == ["soft_reset_confined_loop"] and any("CAMPAIGN_STALL_SOFT_RESET" in line for line in printed)
    assert controller._confinement_watchdog is None and controller._revisit_watchdog is None


def test_the_same_stall_again_within_two_windows_is_a_real_one_and_is_reported():
    controller, clock = SoftResetController(), [1000.0]
    assert _soft_reset(controller, clock)[0]
    clock[0] = 1000.0 + 300.0
    assert _soft_reset(controller, clock)[0] is False
    clock[0] = 1000.0 + 2 * 300.0 + 1.0
    assert _soft_reset(controller, clock)[0] is True


def test_a_stall_outside_the_overworld_is_never_soft_reset():
    controller = SoftResetController()
    controller._progress_sample = (("route104", (10, 38)), 100, "BATTLE", "prepare_roxanne")
    assert _soft_reset(controller, [1000.0])[0] is False


# --- a planning dead end is a plan fact, not a stall (supervised run 160054: 650 s and two soft resets on "No legal route") ---


def _dead_end_controller(clock):
    from modules.navigation import NavigationError

    controller = FakeFailureController()
    controller.current_objective_id = "defeat_brock"
    controller._progress_sample = (("forest", (25, 55)), 7796, "OVERWORLD", "defeat_brock")
    controller.stopped = []
    controller._report_no_valid_action = lambda kind, seconds, resets: controller.stopped.append((kind, resets))
    error = NavigationError("No legal route from ((1, 0), (25, 55)) to Brock")
    printed = []
    with (
        patch.object(cc, "print_always", lambda m: printed.append(m() if callable(m) else m)),
        patch.object(cc, "active_game_seconds", lambda: clock[0]),
    ):
        for _ in range(4):
            controller._note_tactical_failure(error)
    return controller, printed


def test_the_same_no_legal_route_four_times_is_logged_once_as_a_planning_dead_end():
    controller, printed = _dead_end_controller([0.0])
    dead_ends = [line for line in printed if line.startswith("CAMPAIGN_PLANNING_DEAD_END")]
    assert len(dead_ends) == 1 and "objective='defeat_brock'" in dead_ends[0] and "repeats=4" in dead_ends[0]
    assert "no soft reset" in dead_ends[0]


def test_a_planning_dead_end_stops_the_run_after_its_window_without_any_soft_reset():
    clock = [0.0]
    controller, _ = _dead_end_controller(clock)
    with patch.object(cc, "active_game_seconds", lambda: clock[0]):
        assert controller._observe_planning_dead_end() is False  # inside the window
        clock[0] = cc._PLANNING_DEAD_END_SECONDS + 1
        assert cc.CampaignController._try_soft_reset_for_stall(controller, "no_progress", 130.0) is False
        assert controller._observe_planning_dead_end() is True
        assert controller._observe_planning_dead_end() is False  # reported once
    assert controller.stopped == [("planning_dead_end", 0)]


def test_a_planning_dead_end_clears_when_the_avatar_moves_or_the_failure_changes():
    clock = [0.0]
    controller, _ = _dead_end_controller(clock)
    with patch.object(cc, "active_game_seconds", lambda: clock[0]):
        controller._progress_sample = (
            ("forest", (20, 40)),
            7796,
            "OVERWORLD",
            "defeat_brock",
        )  # a trainer engagement started walking
        clock[0] = cc._PLANNING_DEAD_END_SECONDS + 1
        assert controller._observe_planning_dead_end() is False
    assert controller._planning_dead_end is None and controller.stopped == []


def test_a_runtime_error_that_is_not_a_navigation_error_is_not_a_planning_dead_end():
    controller = FakeFailureController()
    printed = _failures(controller, 6)  # RuntimeError("No legal route ..."), as the older tests raise it
    assert not any(line.startswith("CAMPAIGN_PLANNING_DEAD_END") for line in printed)


# --- pickups on one map whose walk keeps failing differently are given up together (round 23 replay: Mt. Moon Rare Candy / TM09, 244 s) ---


def _pickup_controller(objective_id):
    controller = FakeFailureController()
    controller.current_objective_id = objective_id
    controller.last_selection = SimpleNamespace(
        objective=SimpleNamespace(objective_id=objective_id, task_kind="optional")
    )
    controller._progress_signature = ("sig", 1)
    return controller


def test_pickup_travel_failures_that_differ_are_counted_per_map_and_block_every_pickup_there():
    from modules.navigation import NavigationError, NavigationSearchCancelled

    ids = [
        "collect_item:MAP_MT_MOON_1F:ground:11,35:ITEM_TM09",
        "collect_item:MAP_MT_MOON_1F:ground:42,35:ITEM_RARE_CANDY",
    ]
    controller = _pickup_controller(ids[0])
    errors = [
        NavigationError("No legal route from ((3, 21), (0, 12))"),
        NavigationSearchCancelled("navigation search exceeded 10 second budget"),
        NavigationError("No legal route from ((3, 21), (0, 13))"),
        NavigationSearchCancelled("navigation search exceeded 10 second budget"),
    ]
    printed = []
    fake_context = SimpleNamespace()
    pickups = [
        SimpleNamespace(map_const="MAP_MT_MOON_1F", pickup_id=name.removeprefix("collect_item:")) for name in ids
    ]
    with (
        patch.object(cc, "context", fake_context),
        patch.object(cc, "print_always", lambda m: printed.append(m() if callable(m) else m)),
        patch("modules.map_items.load_map_items", lambda *a, **k: tuple(pickups)),
    ):
        for index, error in enumerate(errors):
            controller.current_objective_id = ids[index % 2]  # the planner alternates between the two pickups
            controller._note_tactical_failure(error)
    assert any(line.startswith("CAMPAIGN_PICKUP_TRAVEL_BLOCKED") for line in printed)
    assert ids[0] in fake_context.campaign_blocked_objectives and ids[1] in fake_context.campaign_blocked_objectives


def test_travel_failures_on_other_objectives_or_other_errors_do_not_block_pickups():
    from modules.navigation import NavigationError

    fake_context = SimpleNamespace()
    controller = _pickup_controller("prepare_misty")
    with patch.object(cc, "context", fake_context), patch.object(cc, "print_always", lambda m: None):
        for _ in range(6):
            assert cc._note_pickup_travel_failure(controller, NavigationError("x")) is False
        controller.current_objective_id = "collect_item:MAP_MT_MOON_1F:ground:11,35:ITEM_TM09"
        for _ in range(6):
            assert cc._note_pickup_travel_failure(controller, RuntimeError("PICKUP_NO_STANDING_TILE")) is False
    assert not hasattr(fake_context, "campaign_blocked_objectives")


def test_a_stalled_free_pickup_is_set_aside_by_the_soft_reset_but_preparation_is_not():
    # Round 24: the Mt. Moon Star Piece pickup bounced between two floors for 403 selections; the soft reset forgot its failures and re-selected it.
    fake_context = SimpleNamespace()
    pickup = SoftResetController()
    pickup.current_objective_id = "collect_item:MAP_MT_MOON_B2F:ground:30,26:ITEM_STAR_PIECE"
    pickup._progress_signature = ("sig", 1)
    with patch.object(cc, "context", fake_context):
        assert _soft_reset(pickup, [1000.0])[0] is True
    assert pickup.current_objective_id in fake_context.campaign_blocked_objectives

    prepare = SoftResetController()
    prepare.current_objective_id = "prepare_misty"
    prepare._progress_signature = ("sig", 1)
    other = SimpleNamespace()
    with patch.object(cc, "context", other):
        assert _soft_reset(prepare, [1000.0])[0] is True
    assert not getattr(other, "campaign_blocked_objectives", {})


def test_route_cut_evidence_restarts_the_dead_end_wait_and_forces_a_fresh_readiness():
    """Round 25: the probe's answer arrived while the controller sat in the failure back-off with a cached readiness; the run was stopped 120 s
    after the first failure with the blocking trainers known but never promoted."""

    clock = [0.0]
    controller, _ = _dead_end_controller(clock)
    invalidated = []
    controller._readiness_provider = SimpleNamespace(__self__=SimpleNamespace(invalidate=invalidated.append))
    controller._deferred_refresh_at = 999.0
    controller._refresh_required = False
    evidence = SimpleNamespace(forced_trainer_ids=("trainer:(1, 3):5",))
    clock[0] = cc._PLANNING_DEAD_END_SECONDS + 1  # past the window: it would have stopped here
    with (
        patch.object(cc, "active_game_seconds", lambda: clock[0]),
        patch.object(cc.context, "campaign_scripted_route", evidence, create=True),
        patch.object(cc, "print_always", lambda m: None),
    ):
        assert controller._observe_planning_dead_end() is False
    assert controller._deferred_refresh_at is None and controller._refresh_required is True
    assert invalidated == ["route_cut_evidence"] and controller._readiness_recheck_pending is True
    assert controller.stopped == []


def test_a_probe_still_asking_holds_the_dead_end_stop_back():
    clock = [0.0]
    controller, _ = _dead_end_controller(clock)
    clock[0] = cc._PLANNING_DEAD_END_SECONDS + 1
    with (
        patch.object(cc, "active_game_seconds", lambda: clock[0]),
        patch.object(cc.context, "campaign_scripted_route", None, create=True),
        patch("modules.agent_control.route_probe_in_flight", return_value=True),
    ):
        assert controller._observe_planning_dead_end() is False
    assert controller.stopped == []
