"""Tile-checked walking costs on real Emerald maps (emulator tier: needs the ROM and the static map build).

Route 104 is one map whose north and south parts are joined only through Petalburg Woods; Route 110's trainers cannot be reached
from Route 103 without Surf except by a very long land route (~8x the Surf cost). That route used to be refused because one
connection on it read as "cannot tell"; since aa78e939 an edge's tiles are judged, so the land route is priced instead.
"""

import pytest

pytestmark = pytest.mark.emulator

ROUTE_103, ROUTE_104, ROUTE_110, WOODS = (0, 18), (0, 19), (0, 25), (24, 11)


@pytest.fixture(scope="module")
def graph():
    try:
        from tools.profile_map_build import boot

        boot("diag_prep1_20261105")
    except Exception as error:  # no ROM or profile on this machine
        pytest.skip(f"emulator boot unavailable: {error}")
    from modules.world_navigation import get_world_map_graph

    return get_world_map_graph()


def _trainer_location(map_id, local_id):
    from modules.map import get_map_metadata
    from modules.overworld import static_trainer_observations

    for trainer in static_trainer_observations(map_id, get_map_metadata(map_id)):
        if trainer.trainer_id.endswith(f":{local_id}"):
            return trainer.location
    raise AssertionError(f"no trainer {local_id} on {map_id}")


def test_billy_costs_far_more_from_the_north_half_than_from_the_south_half(graph):
    """The old map-level estimate called both ~35-46; the north half has to go through the Woods and back."""

    billy = _trainer_location(ROUTE_104, 28)
    north = graph.walking_cost((ROUTE_104, (10, 29)), billy)
    south = graph.walking_cost((ROUTE_104, (11, 39)), billy)
    assert north.status == south.status == "reachable"
    assert north.route.maps == (ROUTE_104, WOODS, ROUTE_104)
    assert south.route.maps == (ROUTE_104,)
    assert north.cost > 2 * south.cost


def test_the_unreachable_half_is_not_called_reachable_by_the_old_estimate(graph):
    """Same-map tiles in different parts: the legacy estimate is a straight Manhattan guess; the tiles say walk around."""

    billy = _trainer_location(ROUTE_104, 28)
    legacy = graph.estimate_location_cost((ROUTE_104, (10, 29)), billy)
    assert graph.walking_cost((ROUTE_104, (10, 29)), billy).cost > legacy


def test_route_110_from_route_103_needs_surf_and_is_direct_with_it(graph):
    target = _trainer_location(ROUTE_110, 32)
    source = (ROUTE_103, (11, 21))
    without = graph.walking_cost(source, target)
    with_surf = graph.walking_cost(source, target, frozenset({"surf"}))
    assert without.status == "reachable" and len(without.route.maps) > 8  # the long way round, through many maps
    assert without.cost > 5 * with_surf.cost
    assert with_surf.status == "reachable" and with_surf.route.maps == (ROUTE_103, ROUTE_110)
