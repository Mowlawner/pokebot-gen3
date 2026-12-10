"""A recovery search where every destination failed is retried from a fresh observation, a bounded number of times (run 56)."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.modes import campaign as campaign_module
from modules.modes.campaign import CampaignProgressionMode
from modules.nuzlocke.resource_policy import RecoveryCandidateDiagnostic


class FailedSearch(RuntimeError):
    def __init__(self, outcomes):
        super().__init__("no safe cataloged healing route")
        self.candidate_diagnostics = tuple(
            RecoveryCandidateDiagnostic(rank=index, source_id=f"c{index}", destination=None, outcome=outcome)
            for index, outcome in enumerate(outcomes)
        )


class Planner:
    def __init__(self, error):
        self.error, self.polls, self.discards = error, 0, 0

    def poll(self, key, operation, **_kwargs):
        self.polls += 1
        return "error", None, self.error

    def discard(self, key):
        self.discards += 1

    def is_pending(self, key):
        return False


def make_mode(error):
    mode = CampaignProgressionMode.__new__(CampaignProgressionMode)
    mode._background_route_planner = Planner(error)
    mode._prepared_recovery_request = None
    mode._prepared_recovery_anchor = None
    mode._last_recovery_request_panel_key = None
    mode._last_recovery_destination_panel_key = None
    mode._last_recovery_calculation_panel_key = None
    mode._pending_route_analysis = None
    mode._route_analysis_anchor = None
    return mode


class Clock:
    now = 1000.0

    def monotonic(self):
        return self.now


@pytest.fixture
def harness(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(campaign_module.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(
        campaign_module.CampaignProgressionMode, "_recovery_anchor", staticmethod(lambda: ("map", (5, 9), 0))
    )
    monkeypatch.setattr(
        campaign_module,
        "prepare_route_recovery",
        lambda **_kwargs: SimpleNamespace(key=("k", clock.now), critical=False, location=("map", (5, 9))),
    )
    monkeypatch.setattr(campaign_module, "print_recovery_request", lambda **_kwargs: None)
    monkeypatch.setattr(campaign_module, "print_recovery_destinations", lambda *_args, **_kwargs: None)
    return clock


def test_all_failed_search_is_retried_after_a_wait_with_a_fresh_request(harness):
    mode = make_mode(FailedSearch(["failed", "failed"]))
    first = mode._observe_route_recovery_async()
    assert first.calculation_timed_out is True  # retryable, not a final answer
    assert mode._background_route_planner.discards >= 1 and mode._prepared_recovery_request is None
    polls = mode._background_route_planner.polls
    waiting = mode._observe_route_recovery_async()
    assert waiting.calculation_pending is True and mode._background_route_planner.polls == polls  # gated, no new search
    harness.now += 2.5
    mode._observe_route_recovery_async()
    assert mode._background_route_planner.polls == polls + 1  # searched again from a fresh request


def test_the_retries_are_bounded_and_the_last_failure_is_final(harness):
    mode = make_mode(FailedSearch(["failed", "failed"]))
    results = []
    for _ in range(campaign_module._RECOVERY_FAILED_RETRIES + 1):
        harness.now += 100.0
        results.append(mode._observe_route_recovery_async())
    assert [r.calculation_timed_out for r in results] == [True] * campaign_module._RECOVERY_FAILED_RETRIES + [False]


def test_a_timeout_or_an_incomplete_search_is_not_counted_as_all_failed(harness):
    mode = make_mode(FailedSearch(["failed", "pruned"]))
    mode._observe_route_recovery_async()
    assert getattr(mode, "_recovery_failed_state", None) is None
