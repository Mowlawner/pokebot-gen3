from types import SimpleNamespace

from modules.map_path import Direction
from modules.nuzlocke.item_pickup_runtime import facing_inputs, stand_options


def grid(blocked=()):
    return {(x, y): SimpleNamespace(blocked=(x, y) in blocked) for x in range(10) for y in range(10)}


def test_a_blocked_item_tile_is_approached_from_each_walkable_neighbour_nearest_first():
    options = stand_options(grid(blocked={(5, 5), (5, 4)}), (5, 5), underfoot=False, start=(1, 5))
    assert [stand for stand, _ in options] == [(4, 5), (5, 6), (6, 5)]
    assert options[0][1] is Direction.East  # standing west of the item, facing east


def test_an_underfoot_item_is_picked_up_from_its_own_tile():
    assert stand_options(grid(), (3, 3), underfoot=True) == [((3, 3), None)]
    assert stand_options(grid(blocked={(3, 3)}), (3, 3), underfoot=True) == []


def test_turning_toward_a_blocked_tile_is_one_press_and_toward_a_walkable_tile_steps_away_and_back():
    assert facing_inputs(Direction.North, Direction.East, target_is_walkable=False) == [Direction.East]
    assert facing_inputs(Direction.North, Direction.East, target_is_walkable=True) == [Direction.West, Direction.East]
    assert facing_inputs(Direction.East, Direction.East, target_is_walkable=True) == []
    assert facing_inputs(Direction.East, None, target_is_walkable=True) == []
