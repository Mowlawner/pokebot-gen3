"""Campaign planning waits for its route tables (perf/frame-hitches, 2026-12-11).

In a live run a planning pass whose port-checked routes need a table still being built is held whole (``PlanningRoutePending``) and run again
once the route-table worker has built it; the controller idles in the meantime. The synchronous mode (tests, replays) builds the table in the
call. Both read every planning route from the same table, so they answer alike; these tests pin that and the hold's mechanics.
"""

import threading
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.context import context
from modules.memory import GameState
from modules.world_navigation import (
    PlanningRoutePending,
    RouteNotReady,
    defer_unready_routes,
    planning_pass,
    planning_pass_mode,
)
from tests.test_world_port_checks import HUB, ROAD, TOWN, FakeReachability, graph


def _gated(world):
    """A live-like graph whose table builds wait for ``gate``."""

    world.background_tables = True
    gate = threading.Event()
    original = world._build_port_table
    world._build_port_table = lambda key: (gate.wait(5.0), original(key))[1]
    return gate


def test_an_async_pass_is_held_while_the_table_builds_and_then_reads_the_table():
    fake = FakeReachability()
    world = graph(fake)
    gate = _gated(world)
    with planning_pass("async"):
        with pytest.raises(PlanningRoutePending):
            world.route(HUB, TOWN, check_ports=True)
        assert fake.asked == []  # nothing was searched on this thread
    gate.set()
    world._table_executor.shutdown(wait=True)
    with planning_pass("async"):
        held_answer = world.route(HUB, TOWN, check_ports=True)
    sync_world = graph(FakeReachability())
    sync_world.background_tables = True
    with planning_pass("sync"):
        sync_answer = sync_world.route(HUB, TOWN, check_ports=True)
    plain_answer = graph(FakeReachability()).route(
        HUB, TOWN, check_ports=True
    )  # the tests' graph: tables built in the call
    assert held_answer == sync_answer == plain_answer
    assert held_answer.maps == (HUB, ROAD, TOWN)


def test_a_sync_pass_builds_the_missing_table_in_the_call_on_a_live_graph():
    world = graph(FakeReachability())
    world.background_tables = True
    with planning_pass("sync"):
        route = world.route(HUB, TOWN, check_ports=True)
    assert route.maps[-1] == TOWN
    assert world._table_executor is None  # no worker was involved
    assert len(world._port_tables) == 1


def test_the_hold_is_not_swallowed_by_code_that_catches_exception_or_runtime_error():
    world = graph(FakeReachability())
    gate = _gated(world)
    swallowed = []

    def planner_code_that_falls_back():
        try:
            return world.route(HUB, TOWN, check_ports=True)
        except Exception as error:  # what "cannot judge" fallbacks in the planner look like
            swallowed.append(error)
            return None

    with planning_pass("async"):
        with pytest.raises(PlanningRoutePending):
            planner_code_that_falls_back()
    assert swallowed == []
    gate.set()
    world._table_executor.shutdown(wait=True)


def test_a_planning_pass_takes_precedence_over_pickup_style_deferral():
    world = graph(FakeReachability())
    gate = _gated(world)
    with planning_pass("async"), defer_unready_routes():
        with pytest.raises(PlanningRoutePending):
            world.route(HUB, TOWN, check_ports=True)
    with defer_unready_routes():  # outside a pass the pickup deferral is unchanged
        with pytest.raises(RouteNotReady):
            world.route(HUB, (9, 9), check_ports=True)
    gate.set()
    world._table_executor.shutdown(wait=True)


def test_outside_a_pass_the_live_route_is_unchanged():
    world = graph(FakeReachability())
    gate = _gated(world)
    assert planning_pass_mode() is None
    assert (
        world.route(HUB, TOWN, check_ports=True).maps[-1] == TOWN
    )  # the per-destination search answers meanwhile, as before
    gate.set()
    world._table_executor.shutdown(wait=True)


def test_nested_passes_keep_the_outermost_mode():
    with planning_pass("async"):
        with planning_pass("sync"):
            assert planning_pass_mode() == "async"
        assert planning_pass_mode() == "async"
    assert planning_pass_mode() is None


def test_table_readiness_is_asked_by_the_walking_area_representative_and_requests_the_build():
    from modules import world_navigation

    world = graph(FakeReachability())
    gate = _gated(world)
    with (
        patch.object(world_navigation, "get_world_map_graph", return_value=world),
        planning_pass("async"),
    ):
        assert not world_navigation.planning_tables_ready(HUB, (1, 1), (frozenset(), frozenset({"surf"})))
        assert len(world._table_pending) == 2
        gate.set()
        world._table_executor.shutdown(wait=True)
        assert world_navigation.planning_tables_ready(HUB, (1, 1), (frozenset(), frozenset({"surf"})))
    with patch.object(world_navigation, "get_world_map_graph", return_value=world):
        assert world_navigation.planning_tables_ready(
            HUB, (5, 5), (frozenset({"cut"}),)
        )  # outside an async pass: nothing to wait for


class _Emulator:
    def __init__(self, held):
        self.held = held

    def reset_held_buttons(self):
        held, self.held = self.held, 0
        return held

    def restore_held_buttons(self, held):
        self.held = held


def test_preparation_polling_idles_with_buttons_released_and_retries_with_the_same_arguments():
    from modules.nuzlocke import resource_runtime

    calls = []

    def call():
        calls.append(planning_pass_mode())
        if len(calls) < 3:
            raise PlanningRoutePending("building")
        return "goal"

    emulator = _Emulator(held=0b10000)
    with (
        patch.object(context, "emulator", emulator),
        patch.object(resource_runtime, "_PLANNING_ROUTE_POLL_SECONDS", 0.0),
        patch("modules.world_navigation.PLANNING_ROUTE_MODE", "async"),
    ):
        generator = resource_runtime._poll_until_evaluated(call)
        frames = 0
        released = []
        try:
            while True:
                next(generator)
                frames += 1
                released.append(emulator.held)
        except StopIteration as stop:
            result = stop.value
    assert result == "goal"
    assert calls == ["async", "async", "async"]  # each try is an async planning pass
    assert frames >= 2 and set(released) == {0}  # idle: nothing held while waiting
    assert emulator.held == 0b10000  # restored once the answer is there


def test_preparation_polling_does_not_restore_buttons_when_the_loop_is_closed_mid_wait():
    from modules.nuzlocke import resource_runtime

    def call():
        raise PlanningRoutePending("building")

    emulator = _Emulator(held=0b1)
    with (
        patch.object(context, "emulator", emulator),
        patch.object(resource_runtime, "_PLANNING_ROUTE_POLL_SECONDS", 0.0),
    ):
        generator = resource_runtime._poll_until_evaluated(call)
        next(generator)
        generator.close()
    assert emulator.held == 0


class _Controller:
    """The two attributes of ``CampaignController`` that ``refresh``'s hold handling touches, around the real method."""

    def __init__(self, impl):
        from modules.nuzlocke.campaign_controller import CampaignController

        self._impl = impl
        self._refresh_required = True
        self._refresh_required_reason = "objective_completed"
        self._tactical_loop = None
        self.current_objective_id = "prepare_brock"
        self.transition_reason = ""
        self.state = SimpleNamespace(status="held")
        self.refresh = CampaignController.refresh.__get__(self)

    def _refresh_impl(self):
        return self._impl()


def test_refresh_turns_a_pending_planning_pass_into_a_hold_with_the_reason_kept():
    attempts = []

    def impl():
        attempts.append(1)
        if len(attempts) == 1:
            raise PlanningRoutePending("building")
        return SimpleNamespace(status="ready")

    controller = _Controller(impl)
    loop = object()
    controller._tactical_loop = loop
    emulator = _Emulator(held=0b100)
    with patch.object(context, "emulator", emulator), patch("modules.nuzlocke.campaign_controller.print_always"):
        held = controller.refresh()
        assert controller.planning_held is True
        assert held is controller.state
        assert controller._refresh_required is True
        assert controller._refresh_required_reason == "objective_completed"  # the refresh it was serving runs again
        assert emulator.held == 0
        assert controller._planning_hold_buttons == (loop, 0b100)
        done = controller.refresh()
    assert controller.planning_held is False
    assert done.status == "ready"


def test_the_controller_step_idles_while_planning_is_held_and_resumes_the_same_loop_afterwards():
    from tests.test_nuzlocke_campaign_controller import CampaignControllerTests

    fixture = CampaignControllerTests()
    fixture.setUp()
    try:
        controller = fixture.controller()
        from modules.nuzlocke.campaign_controller import CampaignControllerStatus

        controller.status = CampaignControllerStatus.READY
        controller.current_objective_id = "complete_intro_rival"
        advanced = []

        def tactical_loop():
            while True:
                advanced.append(True)
                yield

        controller._tactical_loop = tactical_loop()
        controller._tactical_loop_objective_id = controller.current_objective_id
        controller._refresh_required = True
        holds = [True, True]

        def refresh_impl():
            if holds:
                holds.pop()
                raise PlanningRoutePending("building")
            return controller.state

        emulator = _Emulator(held=0b1000)
        with (
            patch.object(controller, "_refresh_impl", side_effect=refresh_impl),
            patch.object(context, "emulator", emulator),
            patch("modules.nuzlocke.campaign_controller.get_game_state", return_value=GameState.OVERWORLD),
            patch("modules.nuzlocke.campaign_controller.get_tasks", return_value=()),
            patch("modules.nuzlocke.campaign_controller.print_always"),
        ):
            controller.step()
            controller.step()
            assert advanced == []  # held: the mounted loop was not stepped
            assert emulator.held == 0
            assert controller._refresh_required
            controller.step()
        assert emulator.held == 0b1000  # the same loop is still mounted: its buttons come back
    finally:
        fixture.tearDown()


def test_a_table_whose_build_failed_is_never_waited_for():
    world = graph(FakeReachability())
    world.background_tables = True
    gate = threading.Event()

    def broken(key):
        gate.wait(5.0)
        raise RuntimeError("unreadable map")

    world._build_port_table = broken
    with planning_pass("async"):
        with pytest.raises(PlanningRoutePending):
            world.route(HUB, TOWN, check_ports=True)  # the first ask queues the build
        gate.set()
        world._table_executor.shutdown(wait=True)
        # The build failed: the per-destination search answers, as it does outside a pass.
        assert world.route(HUB, TOWN, check_ports=True).maps[-1] == TOWN


def test_a_hold_that_reaches_its_limit_builds_the_table_in_the_call():
    world = graph(FakeReachability())
    gate = _gated(world)
    world._PLANNING_HOLD_LIMIT_SECONDS = 0.0
    original = type(world)._build_port_table
    world._build_port_table = lambda key: original(world, key)  # in the call: no gate
    with planning_pass("async"):
        assert world.route(HUB, TOWN, check_ports=True).maps == (HUB, ROAD, TOWN)
    gate.set()
    if world._table_executor is not None:
        world._table_executor.shutdown(wait=True)


def test_nearest_center_pricing_runs_on_a_worker_while_an_async_pass_holds_and_answers_like_the_call():
    from modules.nuzlocke import resource_runtime

    gate = threading.Event()
    seen = []

    def priced(world, start, training_map, candidates):
        seen.append((threading.current_thread().name, planning_pass_mode()))
        gate.wait(5.0)
        return {tile: 10 * tile[0] for tile in candidates}

    snapshot = object()
    arguments = (object(), ((1, 0), (5, 9)), (1, 0), ((1, 2), (3, 4)))
    resource_runtime._CENTER_COST_JOB.clear()
    with patch.object(resource_runtime, "_walking_cost_now", side_effect=priced):
        with planning_pass("async"):
            with pytest.raises(PlanningRoutePending):
                resource_runtime._walking_cost_to_nearest_center(*arguments, snapshot=snapshot)
            with pytest.raises(PlanningRoutePending):  # still running: the retried pass is held again
                resource_runtime._walking_cost_to_nearest_center(*arguments, snapshot=snapshot)
            gate.set()
            resource_runtime._CENTER_COST_JOB["future"].result(5.0)
            held = resource_runtime._walking_cost_to_nearest_center(*arguments, snapshot=snapshot)
        called = resource_runtime._walking_cost_to_nearest_center(*arguments)
    assert held == called == {(1, 2): 10, (3, 4): 30}
    assert (
        seen[0][0].startswith("nuzbot-centercost") and seen[0][1] == "sync"
    )  # the worker reads tables like a synchronous pass
    assert len(seen) == 2  # once on the worker, once in the plain call; the held retries reused the worker's answer
    resource_runtime._CENTER_COST_JOB["executor"].shutdown(wait=True)
    resource_runtime._CENTER_COST_JOB.clear()
