"""Preparation picks trainers it can walk to, and returns to its training spot with a navigator that follows warps (run 26)."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.goals import EngageTrainer, NavigationGoal, ReachLocation
from modules.nuzlocke import campaign_preparation_loop as loop_module
from modules.nuzlocke import resource_runtime as runtime
from modules.world_navigation import WalkingCost

MAP = (0, 19)
START = (MAP, (29, 57))


class FakeGraph:
    """A graph with a tile provider; ``verdicts`` maps a target tile to the ``WalkingCost`` it gets."""

    def __init__(self, verdicts):
        self.reachability = object()
        self.verdicts = verdicts
        self.asked = []

    def walking_cost(self, source, target, capabilities=frozenset()):
        self.asked.append((source, target, capabilities))
        return self.verdicts[target[1]]


def patched(graph):
    return (
        patch.object(runtime, "get_world_map_graph", lambda: graph),
        patch("modules.nuzlocke.walking_capabilities.current_walking_capabilities", lambda: frozenset({"surf"})),
    )


class TestTrainerWalkingCosts:
    def run(self, graph, trainers):
        first, second = patched(graph)
        with first, second:
            return runtime._trainer_walking_costs(trainers, START)

    def test_the_best_verdict_among_a_trainers_positions_stands_and_other_maps_are_ignored(self):
        graph = FakeGraph(
            {
                (21, 25): WalkingCost("unreachable"),
                (22, 25): WalkingCost("reachable", 98),
                (23, 25): WalkingCost("unknown"),
            }
        )
        trainers = [("trainer:(0, 19):25", {(MAP, (21, 25)), (MAP, (22, 25)), (MAP, (23, 25)), ((0, 3), (1, 1))})]
        result = self.run(graph, trainers)
        assert result["trainer:(0, 19):25"].status == "reachable" and result["trainer:(0, 19):25"].cost == 98
        assert all(
            source == START and target[0] == MAP for source, target, _ in graph.asked
        )  # the other map's tile was never asked
        assert all(caps == frozenset({"surf"}) for _, _, caps in graph.asked)  # the held field moves are passed through

    def test_a_graph_without_a_tile_provider_cannot_judge(self):
        graph = SimpleNamespace(reachability=None)
        first, second = patched(graph)
        with first, second:
            assert runtime._trainer_walking_costs([("t", {(MAP, (1, 1))})], START) == {}

    def test_a_failing_graph_cannot_judge_either(self):
        class Broken(FakeGraph):
            def walking_cost(self, *args, **kwargs):
                raise RuntimeError("no static data")

        assert self.run(Broken({}), [("t", {(MAP, (1, 1))})]) == {}


class TestWalkableTrainers:
    trainers = [
        ("near-but-cut-off", {(MAP, (21, 25))}),
        ("far-but-walkable", {(MAP, (18, 67))}),
        ("no-verdict", {((0, 3), (1, 1))}),
    ]

    def filtered(self, costs):
        runtime._unwalkable_preparation_trainers_reported.clear()
        reports = []
        with (
            patch.object(runtime, "_trainer_walking_costs", lambda trainers, start: costs),
            patch.object(runtime, "print_always", lambda message: reports.append(message())),
        ):
            return runtime._walkable_trainers(list(self.trainers), START), reports

    def test_unreachable_gated_and_unknown_are_dropped_and_reported_once_each(self):
        for status in ("unreachable", "gated", "unknown"):
            costs = {"near-but-cut-off": WalkingCost(status), "far-but-walkable": WalkingCost("reachable", 43)}
            (kept, _), reports = self.filtered(costs)
            assert sorted(trainer_id for trainer_id, _ in kept) == ["far-but-walkable", "no-verdict"]
            assert "near-but-cut-off" not in [trainer_id for trainer_id, _ in kept]
            assert len(reports) == 1 and f"status='{status}'" in reports[0] and "near-but-cut-off" in reports[0]

    def test_walkable_trainers_are_ordered_by_the_exact_cost(self):
        costs = {"near-but-cut-off": WalkingCost("reachable", 98), "far-but-walkable": WalkingCost("reachable", 43)}
        (kept, returned), _ = self.filtered(costs)
        assert [trainer_id for trainer_id, _ in kept][:2] == ["far-but-walkable", "near-but-cut-off"]
        assert returned is costs

    def test_a_trainer_with_no_position_on_this_map_is_left_as_it_was(self):
        (kept, _), _ = self.filtered({"far-but-walkable": WalkingCost("reachable", 5)})
        assert "no-verdict" in [trainer_id for trainer_id, _ in kept]

    def test_without_a_judgement_the_list_is_unchanged(self):
        (kept, costs), reports = self.filtered({})
        assert kept == self.trainers and costs == {} and reports == []


def test_preparation_selects_the_walkable_trainer_not_the_nearest_one():
    """Run 26: Winston stood in Route 104's north half, nearest by Manhattan distance, walkable only through the Woods."""

    from modules.overworld import ObjectObservation

    near = ObjectObservation(
        local_id=3, location=(MAP, (30, 55)), trainer_type="Normal", trainer_range=3, trainer_defeated=False
    )
    far = ObjectObservation(
        local_id=4, location=(MAP, (18, 67)), trainer_type="Normal", trainer_range=3, trainer_defeated=False
    )
    overworld = SimpleNamespace(map_id=MAP, player_coordinates=(29, 57), objects=(near, far))
    costs = {near.trainer_id: WalkingCost("unreachable"), far.trainer_id: WalkingCost("reachable", 43)}

    def plan(_world, _start, goal):
        if isinstance(getattr(goal, "target", goal), ReachLocation):
            from modules.navigation import NavigationError

            raise NavigationError("no grass")
        return object(), None

    runtime._unwalkable_preparation_trainers_reported.clear()
    with (
        patch("modules.nuzlocke.resource_runtime.NavigationWorld.from_overworld", return_value=object()),
        patch("modules.nuzlocke.resource_runtime.plan_with_world_navigation", side_effect=plan),
        patch.object(runtime, "_trainer_walking_costs", lambda trainers, start: costs),
        patch.object(runtime, "print_always", lambda message: None),
    ):
        selected, error = runtime._preparation_navigation_goal(overworld, MAP, ((8, 8),))
    assert error is None and isinstance(selected.target, EngageTrainer)
    assert selected.target.trainer_id == far.trainer_id


# -- returning to the training spot -------------------------------------------------------------------------------------------


class RecordingLoop:
    runs = []

    def __init__(self, observe, goal):
        self.goal = goal

    def run(self):
        RecordingLoop.runs.append(self.goal)
        return iter(())


class TestReturnToTrainingSpot:
    WOODS = (24, 11)

    def go(self, current_map):
        RecordingLoop.runs = []
        trips = []
        with (
            patch.object(runtime, "get_player_location", lambda: (current_map, (1, 1))),
            patch.object(runtime, "AgentControlLoop", RecordingLoop),
            patch.object(runtime, "observe_agent", lambda goal=None: None),
            patch.object(
                runtime, "_travel_to_training_map", lambda target, spot=None: trips.append(target) or iter(())
            ),
        ):
            for _ in runtime._return_to_training_spot(self.WOODS, (4, 17)):
                pass
        return trips, RecordingLoop.runs

    def test_from_another_map_it_travels_to_the_map_first_then_to_the_tile(self):
        trips, goals = self.go((0, 0))
        assert trips == [self.WOODS]
        assert len(goals) == 1 and isinstance(goals[0].target, ReachLocation)
        assert goals[0].target.location == (self.WOODS, (4, 17))

    def test_already_on_the_map_it_only_walks_to_the_tile(self):
        trips, goals = self.go(self.WOODS)
        assert trips == [] and len(goals) == 1

    def test_the_trip_keeps_the_trainer_safe_policy(self):
        _, goals = self.go(self.WOODS)
        assert goals[0].constraints.trainer_mode.name == "AVOID" and goals[0].encounter_mode.name == "AVOID"


class TestLoopTravelHook:
    def travel(self, handler):
        loop = loop_module.CampaignPreparationLoopController(travel_handler=handler)
        for _ in loop._travel_to_spot("MAP", (4, 17)):
            pass

    def test_the_campaign_handler_replaces_the_legacy_walk(self):
        calls = []
        with patch.object(loop_module, "walk_to_tile", lambda *a: calls.append(("default", a)) or iter(())):
            self.travel(lambda map_enum, position: calls.append(("handler", (map_enum, position))) or iter(()))
        assert calls == [("handler", ("MAP", (4, 17)))]

    def test_without_a_handler_the_goal_aware_walk_runs(self):
        calls = []
        with patch.object(loop_module, "walk_to_tile", lambda *a: calls.append(a) or iter(())):
            self.travel(None)
        assert calls == [("MAP", (4, 17))]


def test_the_campaign_mounts_the_loop_with_the_warp_capable_handler():
    """The preparation builds its loop with the observation-driven return trip (a source check: the loop needs a live emulator)."""

    import inspect

    assert "travel_handler=_return_to_training_spot" in inspect.getsource(runtime._execute_campaign_preparation)


def test_the_loops_run_goes_back_to_its_spot_through_the_travel_hook():
    """``run`` needs a live emulator, so this is a source check: the return trip must be the hook, not the legacy walk."""

    import inspect

    source = inspect.getsource(loop_module.CampaignPreparationLoopController.run)
    assert "self._travel_to_spot(get_map_enum(encounter_spot)" in source
    assert "yield from navigate_to(get_map_enum(encounter_spot)" not in source
