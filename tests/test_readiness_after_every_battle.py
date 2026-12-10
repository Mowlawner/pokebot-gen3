"""Readiness is re-examined after every battle, a flee included, before a trainer is exposed (owner, 2026-11-19)."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.context import context
from modules.goals import EngageTrainer, NavigationGoal
from modules.nuzlocke import campaign_controller as cc
from modules.nuzlocke.campaign_controller import CampaignController
from modules.nuzlocke.readiness_diagnostics import ReadinessDecision, ReadinessReason

TRAINER = "trainer:(0, 17):2"
TARGET = ((0, 17), (5, 5))
STAGING = ((0, 17), (4, 5))


def controller():
    return CampaignController(lambda: None, tactical_loop_factory=lambda goal: iter(()))


def test_every_battle_end_counts_whatever_its_outcome_and_other_rechecks_do_not():
    held = controller()
    for _ in range(3):  # won, lost, fled: the mode requests the same recheck for each
        held.request_readiness_recheck("battle_ended")
    held.request_readiness_recheck("trainer_lead_unavailable")
    held.request_readiness_recheck("map_changed")
    assert held._battle_epoch == 3 and held._readiness_epoch == 0


def test_only_a_completed_evaluation_catches_the_readiness_up_with_the_battles():
    held = controller()
    held.request_readiness_recheck("battle_ended")
    pending = SimpleNamespace(
        readiness_decision=ReadinessDecision.UNKNOWN, readiness_reason=ReadinessReason.TRAINER_BATTLE_UNKNOWN
    )
    with patch.object(cc, "_readiness_calculation_pending", lambda value: True):
        held._note_readiness_evaluated(pending)
    assert held._readiness_epoch == 0  # a pending calculation is not an answer
    with patch.object(cc, "_readiness_calculation_pending", lambda value: False):
        held._note_readiness_evaluated(pending)
    assert held._readiness_epoch == 1


def run_exposure(held, steps):
    world = SimpleNamespace(
        triggers=(SimpleNamespace(affordance_id=TRAINER, hazard_locations=frozenset({TARGET})),),
        tiles={STAGING: SimpleNamespace(blocked=False), TARGET: SimpleNamespace(blocked=False)},
        neighbors=lambda location: (("East", TARGET, False),) if location == STAGING else (),
    )
    plan = SimpleNamespace(
        mode=cc.TrainerEngagementMode.SIGHTLINE, engagement_locations=frozenset({TARGET}), reason="fixture"
    )
    observation = SimpleNamespace(
        overworld=SimpleNamespace(map_id=(0, 17), player_coordinates=STAGING[1], controllable=True)
    )
    events, rechecks, printed = [], [], []

    def rotate(index, **kwargs):
        events.append("lead")
        yield "lead"
        return True

    class Engage:
        def run(self):
            events.append("engage")
            return iter(("engaged",))

    previous = getattr(context, "campaign_trainer_readiness", None)
    context.campaign_trainer_readiness = SimpleNamespace(lead_party_index=1)
    try:
        with (
            patch.object(held, "_trainer_map_for_goal", return_value=(0, 17)),
            patch.object(held, "request_readiness_recheck", side_effect=rechecks.append),
            patch.object(cc, "observe_agent", return_value=observation),
            patch.object(cc.NavigationWorld, "from_overworld", return_value=world),
            patch.object(cc, "resolve_trainer_engagement_plan", return_value=plan),
            patch.object(cc, "ensure_campaign_trainer_lead", new=rotate),
            patch.object(cc, "AgentControlLoop", return_value=Engage()),
            patch.object(cc, "diagnostic_print"),
            patch.object(cc, "print_always", lambda producer: printed.append(producer())),
        ):
            loop = held._trainer_exposure_tactical_loop(NavigationGoal(EngageTrainer(TRAINER)))
            yielded = []
            for _ in range(steps):
                try:
                    yielded.append(next(loop))
                except StopIteration:
                    break
            return events, rechecks, printed, loop, yielded
    finally:
        context.campaign_trainer_readiness = previous


def test_a_trainer_is_not_exposed_while_a_battle_has_ended_since_readiness_was_evaluated():
    held = controller()
    held.request_readiness_recheck("battle_ended")  # a flee on the way to the trainer
    events, rechecks, printed, _loop, _ = run_exposure(held, 3 * cc._LEAD_UNAVAILABLE_RECHECK_FRAMES + 5)
    assert events == []  # no lead rotation, no engagement
    assert rechecks.count("trainer_exposure_battle_boundary") >= 3  # asks again at each interval, not every frame
    assert (
        len([line for line in printed if "CAMPAIGN_TRAINER_EXPOSURE_HELD" in line]) >= 3
        and "battles_ended=1" in printed[0]
    )


def test_the_trainer_is_exposed_once_a_fresh_evaluation_has_seen_the_battle():
    held = controller()
    held.request_readiness_recheck("battle_ended")
    assert run_exposure(held, 5)[0] == []  # held
    held._readiness_epoch = held._battle_epoch  # the controller's refresh finished and said "continue"
    assert run_exposure(held, 50)[0] == ["lead", "engage"]


def test_with_no_battle_since_the_last_evaluation_nothing_changes():
    events, rechecks, printed, _loop, _ = run_exposure(controller(), 50)
    assert events == ["lead", "engage"] and rechecks == [] and printed == []
