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
        released = [m for m in messages if "CAMPAIGN_TRAINING_TARGETS_RELEASED" in m]
        assert len(released) == 1 and "without any experience" in released[0]
        assert any("CAMPAIGN_TRAINING_FLEE_LOOP" in m and "planning problem" in m for m in messages)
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


# The outcomes of supervised run 181116's 60 Route 1 training encounters, in order (W won, F fled): 53 flees, 7 wins.
ROUTE_1_RUN_181116 = "WWFFFFFFFFWFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFWWWW"


def feed(tracker, outcomes):
    """Feed W/F outcomes (each a battle that did or did not gain experience); returns the 1-based index it first reported a loop at."""

    total = 0
    for index, outcome in enumerate(outcomes, 1):
        tracker.begin(total)
        total += 10 if outcome == "W" else 0
        if tracker.end(total):
            return index
    return None


def test_the_windowed_rate_fires_on_route_1_even_without_a_run_of_consecutive_flees():
    from modules.nuzlocke.training_stall import DEFAULT_WINDOW

    assert feed(FruitlessEncounterTracker(), ROUTE_1_RUN_181116) == 8  # six flees in a row
    assert (
        feed(FruitlessEncounterTracker(limit=99), ROUTE_1_RUN_181116) == DEFAULT_WINDOW
    )  # the windowed rate alone: 8 flees in the first 10
    sparse_wins = "FFFFFFFFWFFFFFFFFFFWFFFFFFFF"  # never six flees in a row after the first stretch, still a loop
    assert feed(FruitlessEncounterTracker(limit=99), sparse_wins) is not None


def test_a_healthy_mix_of_wins_and_flees_is_not_a_loop():
    assert feed(FruitlessEncounterTracker(), "WFWWFWWWFWWFWWWWFWWW") is None


def test_the_campaign_mode_counts_the_battles_and_the_preparation_loop_releases_on_that_count():
    """The nested loop is never told a battle started, so ``end`` alone recorded nothing: the mode feeds the shared tracker instead."""

    from modules.modes import campaign
    from modules.nuzlocke import training_ceiling

    saved = (context.campaign_training_targets, context.campaign_training_plan)
    context.campaign_training_targets = {"Robert": 7, "Rodney": 9}
    context.campaign_training_plan = object()
    training_ceiling.reset()
    try:
        totals = iter([100] * 40)
        with patch.object(campaign, "get_party", lambda: [SimpleNamespace(total_exp=next(totals), is_egg=False)]):
            for _ in range(12):
                campaign._count_wild_battle_experience(begin=True)
                campaign._count_wild_battle_experience(begin=False)
        assert training_ceiling.shared_tracker.triggered
        controller = cpl.CampaignPreparationLoopController()
        controller._party_total_experience = lambda: 100  # type: ignore[method-assign]
        with patch.object(cpl, "print_always", lambda producer: None):
            controller._release_stalled_plan()
        assert not training_ceiling.shared_tracker.triggered
        assert context.campaign_training_targets != {"Robert": 7, "Rodney": 9} or context.campaign_training_plan is None
    finally:
        context.campaign_training_targets, context.campaign_training_plan = saved
        training_ceiling.reset()
