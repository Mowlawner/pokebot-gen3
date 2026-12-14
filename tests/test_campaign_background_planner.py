"""The campaign search runs on a worker thread while the battle loop keeps advancing frames."""

import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.battle_planner import PlanPending
from modules.battle_strategies import TurnAction
from modules.battle_strategies import campaign as campaign_module
from modules.battle_strategies.campaign import CampaignExpectiminimaxStrategy
from modules.context import context


def _strategy():
    strategy = CampaignExpectiminimaxStrategy.__new__(CampaignExpectiminimaxStrategy)
    strategy._pending_plan = None
    return strategy


def _state(hp=20, turn=3):
    return SimpleNamespace(
        own_side=SimpleNamespace(active_battler=SimpleNamespace(party_index=0, current_hp=hp)),
        opponent=SimpleNamespace(
            active_battler=SimpleNamespace(current_hp=15, species=SimpleNamespace(name="Wurmple"))
        ),
        current_turn=turn,
    )


class _Harness:
    """plan_battle_state is replaced by a stand-in that builds a context and calls the runner, like the real one."""

    def __init__(self, capture=False):
        self.gate = threading.Event()
        self.search_thread = None
        self.builds = 0
        self.capture = capture

    def plan_battle_state(self, battle_state, knowledge=None, planner_runner=None, **_):
        self.builds += 1
        planner_context = SimpleNamespace(capture_probability_for_state=(lambda *a: 1.0) if self.capture else None)
        if planner_runner is None:
            return "sync-decision"
        return planner_runner(planner_context)

    def plan(self, planner_context):
        self.search_thread = threading.current_thread().name
        assert self.gate.wait(timeout=5), "the test never released the search"
        return "background-decision"


def _patched(harness, *, enabled=True):
    return (
        patch.object(campaign_module, "plan_battle_state", harness.plan_battle_state),
        patch.object(campaign_module.BattlePlanner, "plan", lambda self, ctx: harness.plan(ctx)),
        patch.object(campaign_module, "finish_planner_decision"),
        patch.object(campaign_module, "default_battle_recorder", SimpleNamespace(knowledge=None)),
        patch.object(campaign_module, "_background_planning_enabled", return_value=enabled),
    )


def _run(harness, fn, *, enabled=True):
    patches = _patched(harness, enabled=enabled)
    for item in patches:
        item.start()
    try:
        return fn()
    finally:
        for item in reversed(patches):
            item.stop()


def _wait_done(strategy):
    pending = strategy._pending_plan
    deadline = time.monotonic() + 5
    while not pending.future.done() and time.monotonic() < deadline:
        time.sleep(0.005)


def test_the_search_runs_on_a_worker_thread_and_the_caller_waits_then_gets_the_answer():
    harness, strategy = _Harness(), _strategy()
    state = _state()

    def first():
        with pytest.raises(PlanPending):
            strategy._plan_without_blocking(state)
        # still searching: waiting again builds nothing new and does not block
        for _ in range(3):
            with pytest.raises(PlanPending):
                strategy._plan_without_blocking(state)
        return harness.builds

    assert _run(harness, first) == 1
    harness.gate.set()
    _wait_done(strategy)
    assert _run(harness, lambda: strategy._plan_without_blocking(state)) == "background-decision"
    assert harness.search_thread.startswith("nuzbot-battle-plan")
    assert strategy._pending_plan is None


def test_a_changed_battle_state_discards_the_pending_search_and_plans_again():
    harness, strategy = _Harness(), _strategy()

    def go():
        with pytest.raises(PlanPending):
            strategy._plan_without_blocking(_state(hp=20))
        with pytest.raises(PlanPending):
            strategy._plan_without_blocking(_state(hp=7))  # the active member lost HP: the first answer would be stale
        return harness.builds

    assert _run(harness, go) == 2
    harness.gate.set()


def test_a_capture_search_stays_synchronous():
    harness, strategy = _Harness(capture=True), _strategy()
    harness.gate.set()
    result = _run(harness, lambda: strategy._plan_without_blocking(_state()))
    assert result == "background-decision"
    assert harness.search_thread == threading.current_thread().name
    assert strategy._pending_plan is None


def test_outside_the_live_campaign_the_path_is_synchronous():
    harness, strategy = _Harness(), _strategy()
    assert _run(harness, lambda: strategy._plan_without_blocking(_state()), enabled=False) == "sync-decision"


def test_an_unanswered_search_is_abandoned_for_a_synchronous_decision():
    harness, strategy = _Harness(), _strategy()
    state = _state()

    def go():
        with pytest.raises(PlanPending):
            strategy._plan_without_blocking(state)
        strategy._pending_plan.started -= strategy._background_plan_timeout(strategy._pending_plan.planner_context) + 1
        return strategy._plan_without_blocking(state)

    assert _run(harness, go) == "sync-decision"
    harness.gate.set()


def test_waiting_asks_the_executor_for_a_frame_without_input_and_is_not_counted_as_a_retry():
    before = getattr(context, "battle_planner_retry_count", 0)
    with patch.object(campaign_module, "_BACKGROUND_PLAN_WAIT_SLEEP_SECONDS", 0):
        action = CampaignExpectiminimaxStrategy._wait_for_background_plan()
    assert action == TurnAction.switch_to_manual()
    assert context.battle_planner_retry_requested is True
    assert getattr(context, "battle_planner_retry_count", 0) == before
    context.battle_planner_retry_requested = False
