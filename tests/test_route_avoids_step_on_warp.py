"""A ladder or stair in the middle of a floor warps the avatar when stepped on, so a same-floor route must walk around it (round 18, Mt. Moon B2F)."""

import unittest

from modules.goals import ReachLocation
from modules.map_path import Direction
from modules.navigation import GoalAwareNavigator, NavigationWorld, NavigableTile, plan_with_world_navigation
from modules.overworld import WarpObservation

MAP = (1, 3)
OTHER = (1, 2)


def floor(width=4, height=3):
    return {
        (MAP, (x, y)): NavigableTile((MAP, (x, y)), False, frozenset(Direction))
        for x in range(width)
        for y in range(height)
    }


def ladder_world(entry=(1, 0)):
    warp = WarpObservation((MAP, entry), (OTHER, (5, 5)))
    return NavigationWorld(floor(), transitions=(warp,), facing=Direction.East)


def walked(plan, start):
    x, y = start
    steps = {Direction.North: (0, -1), Direction.South: (0, 1), Direction.East: (1, 0), Direction.West: (-1, 0)}
    visited = []
    for action in plan.actions:
        dx, dy = steps.get(action.direction, (0, 0))
        x, y = x + dx, y + dy
        visited.append((x, y))
    return visited


class StepOnWarpRouteTests(unittest.TestCase):
    def test_route_walks_around_a_ladder_tile_that_is_not_the_goal(self):
        world = ladder_world()
        plan, _ = plan_with_world_navigation(world, (MAP, (0, 0)), ReachLocation((MAP, (2, 0))), caller="test")
        self.assertNotIn((1, 0), walked(plan, (0, 0)))
        self.assertEqual(plan.destination, (MAP, (2, 0)))

    def test_standing_on_the_ladder_after_arriving_can_step_off(self):
        world = ladder_world(entry=(0, 0))
        plan, _ = plan_with_world_navigation(world, (MAP, (0, 0)), ReachLocation((MAP, (2, 0))), caller="test")
        self.assertEqual(plan.destination, (MAP, (2, 0)))

    def test_the_ladder_can_still_be_taken_on_purpose(self):
        from modules.goals import ReachWarp

        warp = WarpObservation((MAP, (1, 0)), (OTHER, (5, 5)))
        world = NavigationWorld(floor(), transitions=(warp,), facing=Direction.East)
        plan, _ = plan_with_world_navigation(
            world,
            (MAP, (0, 0)),
            ReachWarp(destination_map=OTHER, destination=warp.destination, warp=warp),
            caller="test",
        )
        self.assertEqual(plan.destination, warp.destination)

    def test_the_tile_a_warp_lands_on_can_be_walked_off_even_when_it_is_the_paired_ladder(self):
        down = WarpObservation((MAP, (0, 1)), (OTHER, (0, 0)))
        up = WarpObservation((OTHER, (0, 0)), (MAP, (0, 1)))
        tiles = floor()
        tiles.update({(OTHER, (x, 0)): NavigableTile((OTHER, (x, 0)), False, frozenset(Direction)) for x in range(4)})
        world = NavigationWorld(tiles, transitions=(down, up), facing=Direction.East)
        plan = GoalAwareNavigator(world).plan((MAP, (1, 1)), ReachLocation((OTHER, (3, 0))))
        self.assertEqual(plan.destination, (OTHER, (3, 0)))

    def test_standing_on_the_ladder_the_route_steps_off_and_back_on_instead_of_pressing_into_the_wall(self):
        """Round 20, Mt. Moon B2F (17,31): the avatar stood on the step-on ladder it wanted to take, and the plan was one WARP action (pressing into
        the wall 175 times). The warp fires when the tile is stepped onto, so the plan must leave the tile and come back.
        """
        from modules.goals import ReachWarp
        from modules.navigation import NavigationActionType

        warp = WarpObservation((MAP, (0, 0)), (OTHER, (5, 5)))
        world = NavigationWorld(floor(), transitions=(warp,), facing=Direction.West)
        plan, _ = plan_with_world_navigation(
            world,
            (MAP, (0, 0)),
            ReachWarp(destination_map=OTHER, destination=warp.destination, warp=warp),
            caller="test",
        )
        kinds = [action.action_type for action in plan.actions]
        self.assertGreaterEqual(len(plan.actions), 2)
        self.assertEqual(plan.actions[0].source, (MAP, (0, 0)))
        self.assertNotEqual(plan.actions[0].destination, (MAP, (0, 0)))
        self.assertEqual(plan.actions[-1].destination, warp.destination)
        self.assertIn(NavigationActionType.WARP, kinds)


if __name__ == "__main__":
    unittest.main()
