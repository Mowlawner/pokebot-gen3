"""A target on the player's own map, in a part of it with no local road (Route 104's other half), is planned through the maps that join them.

Synthetic worlds, no ROM. ``ROAD`` has a west and an east walking area (no tile joins them); the west area exits into ``HUB`` and ``HUB``
returns to the east area, like Route 104 and Petalburg Woods.
"""

import pytest

from modules.goals import EngageTrainer, GoalConstraints, NavigationGoal, ReachLocation, TrainerMode
from modules.map_path import Direction
from modules.navigation import (
    NavigableTile,
    NavigationError,
    NavigationWorld,
    _goal_target_coordinates,
    plan_with_world_navigation,
)
from modules.overworld import TriggerObservation, WorldTransition
from modules.world_navigation import WorldEdge, WorldMapGraph

ROAD, HUB = (900, 0), (900, 1)
WEST = ((0, 0), (1, 0), (2, 0))
EAST = ((4, 0), (5, 0), (6, 0))
HUB_TILES = ((0, 0), (1, 0), (2, 0))


class AreaReachability:
    """Walkability from the areas of ``ROAD``: west and east are separate; ``HUB`` is one area."""

    def _area(self, map_id, coordinate):
        if map_id == HUB:
            return "hub"
        return "west" if coordinate in WEST else "east" if coordinate in EAST else None

    def _same(self, map_id, arrivals, coordinate):
        if arrivals is None:
            return True
        return any(self._area(map_id, arrival) == self._area(map_id, coordinate) for arrival in arrivals)

    def exit_reachable(self, map_id, arrivals, edge, capabilities=frozenset()):
        return any(self._same(map_id, arrivals, coordinate) for coordinate in edge.source_coordinates)

    def arrival_reaches(self, map_id, arrivals, coordinate, capabilities=frozenset()):
        return self._same(map_id, arrivals, coordinate)

    def exit_distance(self, map_id, arrivals, edge, capabilities=frozenset()):
        return 1 if self.exit_reachable(map_id, arrivals, edge) else None

    def arrival_distance(self, map_id, arrivals, coordinate, capabilities=frozenset()):
        return 1 if self.arrival_reaches(map_id, arrivals, coordinate) else None


ROAD_TO_HUB = WorldEdge(ROAD, HUB, "warp", ((2, 0),), ((0, 0),))
HUB_TO_ROAD = WorldEdge(HUB, ROAD, "warp", ((2, 0),), ((4, 0),))


def graph(reachability=AreaReachability()):
    return WorldMapGraph((ROAD_TO_HUB, HUB_TO_ROAD), reachability=reachability)


TRANSITIONS = (
    WorldTransition((ROAD, (2, 0)), (HUB, (0, 0))),
    WorldTransition((HUB, (2, 0)), (ROAD, (4, 0))),
)


def build_world(maps, triggers=()):
    tiles = {
        (map_id, xy): NavigableTile((map_id, xy), False, frozenset(Direction))
        for map_id, coordinates in maps
        for xy in coordinates
    }
    return NavigationWorld(
        tiles=tiles,
        transitions=TRANSITIONS,
        facing=Direction.East,
        static_metadata_frozen=True,
        triggers=tuple(triggers),
    )


def world(triggers=()):
    """What perception gives: only the player's own map's tiles."""

    return build_world(((ROAD, WEST + EAST),), triggers)


@pytest.fixture(autouse=True)
def global_world(monkeypatch):
    """The lazy static overlay of the maps on the route (the real one reads the ROM): here, every tile of both maps."""

    full = build_world(((ROAD, WEST + EAST), (HUB, HUB_TILES)))
    monkeypatch.setattr("modules.navigation._global_navigation_world", lambda *args, **kwargs: full)


def test_a_target_in_the_other_half_is_planned_through_the_other_map():
    plan, route = plan_with_world_navigation(
        world(), (ROAD, (0, 0)), NavigationGoal(ReachLocation((ROAD, (6, 0)))), graph()
    )
    assert plan.destination == (ROAD, (6, 0))
    assert route.maps == (ROAD, HUB, ROAD)


def test_a_target_in_the_same_half_is_still_planned_locally_without_a_route():
    plan, route = plan_with_world_navigation(
        world(), (ROAD, (0, 0)), NavigationGoal(ReachLocation((ROAD, (2, 0)))), graph()
    )
    assert plan.destination == (ROAD, (2, 0))
    assert route is None


def test_a_target_the_tiles_cannot_judge_keeps_the_local_failure():
    """Parser uncertainty is not an open route: with no tile provider the original error stands."""

    with pytest.raises(NavigationError):
        plan_with_world_navigation(
            world(), (ROAD, (0, 0)), NavigationGoal(ReachLocation((ROAD, (6, 0)))), graph(reachability=None)
        )


def test_a_target_with_no_way_round_keeps_the_local_failure():
    no_way_back = WorldMapGraph((ROAD_TO_HUB,), reachability=AreaReachability())
    with pytest.raises(NavigationError):
        plan_with_world_navigation(world(), (ROAD, (0, 0)), NavigationGoal(ReachLocation((ROAD, (6, 0)))), no_way_back)


def test_a_trainer_goal_resolves_its_tiles_from_the_published_triggers():
    trigger = TriggerObservation(
        trigger_id="t",
        locations=frozenset({(ROAD, (6, 0))}),
        hazard_locations=frozenset({(ROAD, (5, 0)), (HUB, (1, 0))}),
        affordance_id="trainer:(900, 0):7",
        kind="trainer",
    )
    goal = NavigationGoal(
        EngageTrainer("trainer:(900, 0):7"), constraints=GoalConstraints(trainer_mode=TrainerMode.ENGAGE)
    )
    assert _goal_target_coordinates(world([trigger]), goal, ROAD) == ((5, 0), (6, 0))
    other = NavigationGoal(EngageTrainer("trainer:(900, 0):8"))
    assert _goal_target_coordinates(world([trigger]), other, ROAD) == ()


# --- a target on ANOTHER map: the door must lead to the target's own walking area (live runs 37 to 39, Petalburg Woods -> Route 104 north) ---

START_MAP = (900, 2)
START_TILES = ((0, 0), (1, 0), (2, 0))


def two_door_graph():
    """``START_MAP`` has two doors into ``ROAD``: the nearer one arrives in the west area, the farther one in the east area."""

    near_west = WorldEdge(START_MAP, ROAD, "warp", ((0, 0),), ((0, 0),), estimated_cost=5)
    far_east = WorldEdge(START_MAP, ROAD, "warp", ((2, 0),), ((4, 0),), estimated_cost=20)
    return WorldMapGraph((near_west, far_east), reachability=AreaReachability())


def two_door_world(transitions):
    tiles = {
        (map_id, xy): NavigableTile((map_id, xy), False, frozenset(Direction))
        for map_id, coordinates in ((START_MAP, START_TILES), (ROAD, WEST + EAST))
        for xy in coordinates
    }
    return NavigationWorld(tiles=tiles, transitions=transitions, facing=Direction.East, static_metadata_frozen=True)


def test_a_tile_on_another_map_is_reached_through_the_door_that_leads_to_its_walking_area(monkeypatch):
    transitions = (
        WorldTransition((START_MAP, (0, 0)), (ROAD, (0, 0))),
        WorldTransition((START_MAP, (2, 0)), (ROAD, (4, 0))),
    )
    full = two_door_world(transitions)
    monkeypatch.setattr("modules.navigation._global_navigation_world", lambda *args, **kwargs: full)
    plan, route = plan_with_world_navigation(
        two_door_world(transitions),
        (START_MAP, (1, 0)),
        NavigationGoal(ReachLocation((ROAD, (6, 0)))),
        two_door_graph(),
    )
    assert plan.destination == (ROAD, (6, 0))
    arrivals = [action.destination for action in plan.actions if action.destination[0] == ROAD]
    assert arrivals[0] == (ROAD, (4, 0))  # the east door, not the nearer west one


def test_a_trainer_on_another_map_is_reached_through_the_door_that_leads_to_its_walking_area(monkeypatch):
    """Petalburg Woods -> Cindy on Route 104's south half: perception holds no trigger for her, her ROM template does.

    Without the template the plan fell back to the map-level route (nearest door = back where the bot came from) and the bot looped for
    25 minutes (live run supervised_1201_092427).
    """

    transitions = (
        WorldTransition((START_MAP, (0, 0)), (ROAD, (0, 0))),
        WorldTransition((START_MAP, (2, 0)), (ROAD, (4, 0))),
    )
    trigger = TriggerObservation(
        trigger_id="t",
        locations=frozenset({(ROAD, (6, 0))}),
        activation_locations=frozenset({(ROAD, (5, 0))}),
        hazard_locations=frozenset({(ROAD, (5, 0))}),
        engagement_locations=frozenset({(ROAD, (5, 0))}),
        affordance_id="trainer:(900, 0):7",
        kind="trainer",
    )
    tiles = two_door_world(transitions).tiles
    full = NavigationWorld(
        tiles=tiles, transitions=transitions, facing=Direction.East, static_metadata_frozen=True, triggers=(trigger,)
    )
    monkeypatch.setattr("modules.navigation._global_navigation_world", lambda *args, **kwargs: full)
    goal = NavigationGoal(
        EngageTrainer("trainer:(900, 0):7"), constraints=GoalConstraints(trainer_mode=TrainerMode.ENGAGE)
    )
    plan, route = plan_with_world_navigation(two_door_world(transitions), (START_MAP, (0, 0)), goal, two_door_graph())
    arrivals = [action.destination for action in plan.actions if action.destination[0] == ROAD]
    assert arrivals[0] == (ROAD, (4, 0))  # the east door, not the nearer west one
