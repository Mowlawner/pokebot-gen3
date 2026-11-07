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
    _capability_with_scene_lead = cc.CampaignController._capability_with_scene_lead
    _last_readiness_for_scene = staticmethod(cc.CampaignController._last_readiness_for_scene)


def _scene_execution(mandatory=True, log=None):
    def capability():
        log.append("capability")
        yield "scene"

    objective = SimpleNamespace(
        objective_id="complete_petalburg_woods",
        resource_policy=SimpleNamespace(mandatory_battle=mandatory),
    )
    return SimpleNamespace(capability=capability, objective=objective)


def _scene_context(lead_index):
    checkpoint = SimpleNamespace(trainer_affordance_id="devon_goods_researcher")
    return (
        SimpleNamespace(
            campaign_trainer_readiness=SimpleNamespace(lead_party_index=lead_index),
            campaign_readiness_diagnostic=SimpleNamespace(trainer_checkpoint=checkpoint),
        )
    )


def test_a_scripted_trainer_scene_rotates_to_the_readiness_lead_before_the_capability_runs():
    log = []

    def fake_rotation(index, *, trainer_id, reason):
        log.append(("rotate", index, trainer_id))
        yield None
        return True

    with patch.object(cc, "context", _scene_context(2)), patch.object(cc, "ensure_campaign_trainer_lead", fake_rotation):
        loop = FakeSceneController()._capability_with_scene_lead(_scene_execution(log=log))
        assert list(loop) == [None, "scene"]
    assert log == [("rotate", 2, "devon_goods_researcher"), "capability"]


def test_a_failed_scene_lead_rotation_still_runs_the_capability():
    log = []

    def failing_rotation(index, *, trainer_id, reason):
        yield None
        return False

    with (
        patch.object(cc, "context", _scene_context(1)),
        patch.object(cc, "ensure_campaign_trainer_lead", failing_rotation),
        patch.object(cc, "print_always", lambda message: None),
    ):
        loop = FakeSceneController()._capability_with_scene_lead(_scene_execution(log=log))
        assert "scene" in list(loop)
    assert log == ["capability"]


def test_a_capability_without_a_scripted_trainer_battle_is_not_wrapped():
    log = []
    with patch.object(cc, "context", _scene_context(1)):
        loop = FakeSceneController()._capability_with_scene_lead(_scene_execution(mandatory=False, log=log))
        assert list(loop) == ["scene"]
    assert log == ["capability"]
