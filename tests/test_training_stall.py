"""A plan the live battles do not carry out is released after encounters with no experience (supervised run 9's flee loop)."""

from types import SimpleNamespace
from unittest.mock import patch

from modules.context import context
from modules.nuzlocke import campaign_preparation_loop as cpl
from modules.nuzlocke.training_stall import FruitlessEncounterTracker


def test_consecutive_encounters_without_experience_reach_the_limit_and_any_gain_resets_it():
    tracker = FruitlessEncounterTracker(limit=3)
    outcomes = []
    for before, after in ((100, 100), (100, 100), (100, 180), (180, 180), (180, 180), (180, 180)):
        tracker.begin(before)
        outcomes.append(tracker.end(after))
    assert outcomes == [False, False, False, False, False, True]


def test_an_unknown_experience_total_is_not_evidence():
    tracker = FruitlessEncounterTracker(limit=1)
    tracker.begin(None)
    assert tracker.end(10) is False
    tracker.begin(10)
    assert tracker.end(None) is False
    assert tracker.fruitless == 0


def loop_with(totals):
    controller = cpl.CampaignPreparationLoopController()
    sequence = iter(totals)
    controller._party_total_experience = lambda: next(sequence)  # type: ignore[method-assign]
    return controller


def test_the_loop_releases_the_targets_once_with_a_logged_reason():
    messages = []
    saved = (context.campaign_training_targets, context.campaign_training_plan)
    context.campaign_training_targets = {"Samuel": 9, "Mattie": 8}
    context.campaign_training_plan = object()
    try:
        controller = loop_with([5] * 20)
        with patch.object(cpl, "print_always", lambda producer: messages.append(producer())):
            for _ in range(controller._fruitless.limit - 1):
                controller._fruitless.begin(5)
                controller._release_stalled_plan()
            assert context.campaign_training_targets  # not yet
            controller._fruitless.begin(5)
            controller._release_stalled_plan()
        assert context.campaign_training_targets == {} and context.campaign_training_plan is None
        assert (
            len(messages) == 1
            and "CAMPAIGN_TRAINING_TARGETS_RELEASED" in messages[0]
            and "without any experience" in messages[0]
        )
    finally:
        context.campaign_training_targets, context.campaign_training_plan = saved


def test_without_targets_nothing_is_tracked_or_released():
    saved = context.campaign_training_targets
    context.campaign_training_targets = {}
    try:
        controller = loop_with([5] * 20)
        for _ in range(controller._fruitless.limit + 3):
            controller._fruitless.begin(5)
            controller._release_stalled_plan()
        assert controller._fruitless.fruitless == 0
    finally:
        context.campaign_training_targets = saved


def test_experience_between_encounters_keeps_the_plan():
    saved = context.campaign_training_targets
    context.campaign_training_targets = {"Samuel": 9}
    try:
        controller = loop_with([0] * 3)
        for gained in range(1, 20):
            controller._fruitless.begin(gained * 10)
            controller._party_total_experience = lambda gained=gained: gained * 10 + 5  # type: ignore[method-assign]
            controller._release_stalled_plan()
        assert context.campaign_training_targets == {"Samuel": 9}
    finally:
        context.campaign_training_targets = saved
