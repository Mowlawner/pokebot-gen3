"""A ledge hop is one cached action over two tiles; its no-progress limit scales with the span (run 221001: receive_pokedex failed twice on Route 101)."""

from modules.agent_control import _MOVEMENT_WAIT_FRAMES_PER_TILE, _movement_span, _movement_wait_limit
from modules.map_path import Direction
from modules.navigation import NavigationAction, NavigationActionType

MAP = (0, 16)


def move(source, destination, direction=Direction.South):
    return NavigationAction(NavigationActionType.MOVE, direction, (MAP, source), (MAP, destination))


def test_a_step_keeps_the_one_tile_limit_and_a_hop_gets_two():
    assert _movement_wait_limit(move((10, 5), (10, 6))) == _MOVEMENT_WAIT_FRAMES_PER_TILE
    assert _movement_span(move((10, 5), (10, 7))) == 2
    assert _movement_wait_limit(move((10, 5), (10, 7))) == 2 * _MOVEMENT_WAIT_FRAMES_PER_TILE


def test_a_warp_between_maps_counts_as_one_tile():
    action = NavigationAction(NavigationActionType.MOVE, Direction.South, ((0, 16), (10, 19)), ((0, 9), (10, 0)))
    assert _movement_span(action) == 1
