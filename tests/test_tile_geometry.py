import tempfile
import unittest
from pathlib import Path

from modules.nuzlocke.tile_geometry import Grid, World, behavior_names, edge_tiles, reachable


def _two_halves() -> World:
    # Route: two 5x1 halves split by a wall at x=2; a Cave joins them through two warps. Trigger tile in the cave.
    route = Grid("ROUTE", 5, 1, blocked={(2, 0)}, warps=[(1, 0, "CAVE", 0), (3, 0, "CAVE", 1)])
    cave = Grid("CAVE", 5, 1, warps=[(0, 0, "ROUTE", 0), (4, 0, "ROUTE", 1)])
    return World.from_grids([route, cave])


class TileGeometryTests(unittest.TestCase):
    def test_halves_join_only_through_the_cave(self):
        world = _two_halves()
        start, goal = [("ROUTE", 0, 0)], {("ROUTE", 4, 0)}
        self.assertIsNone(reachable(world, start, goal, use_warps=False))
        self.assertIsNotNone(reachable(world, start, goal))

    def test_blocking_the_only_corridor_makes_the_goal_unreachable(self):
        world = _two_halves()
        path = reachable(world, [("ROUTE", 0, 0)], {("ROUTE", 4, 0)}, blocked=frozenset({("CAVE", 2, 0)}))
        self.assertIsNone(path)

    def test_a_second_corridor_makes_the_trigger_avoidable(self):
        world = _two_halves()
        world.grids["CAVE"].blocked.clear()
        cave = Grid("CAVE", 5, 2, warps=[(0, 0, "ROUTE", 0), (4, 0, "ROUTE", 1)])
        world = World.from_grids([world.grids["ROUTE"], cave])
        path = reachable(world, [("ROUTE", 0, 0)], {("ROUTE", 4, 0)}, blocked=frozenset({("CAVE", 2, 0)}))
        self.assertIsNotNone(path)
        self.assertNotIn(("CAVE", 2, 0), path)

    def test_ledges_are_one_way(self):
        grid = Grid("L", 3, 1, jumps={(1, 0): "right"})
        world = World.from_grids([grid])
        self.assertIsNotNone(reachable(world, [("L", 0, 0)], {("L", 2, 0)}))
        self.assertIsNone(reachable(world, [("L", 2, 0)], {("L", 0, 0)}))

    def test_edge_tiles_follow_connection_offset(self):
        world = World.from_grids([Grid("A", 4, 10), Grid("B", 4, 3)])
        self.assertEqual([y for _, y in edge_tiles(world, "A", "right", "B", 5)], [5, 6, 7])

    def test_behavior_enum_honours_explicit_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            header = Path(tmp) / "include" / "constants"
            header.mkdir(parents=True)
            (header / "metatile_behaviors.h").write_text("enum {\n MB_A, // c\n MB_B = 0x10,\n MB_C,\n};\n")
            self.assertEqual(behavior_names(Path(tmp)), {0: "MB_A", 0x10: "MB_B", 0x11: "MB_C"})


if __name__ == "__main__":
    unittest.main()
