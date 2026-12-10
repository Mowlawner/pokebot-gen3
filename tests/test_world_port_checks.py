"""The world graph's opt-in port check: a route must be walkable inside every map it crosses (Route 104 / Petalburg Woods).

Synthetic graph, no ROM. ``HUB`` has two exits into ``ROAD`` (a map that is not one walking area: the north arrival cannot reach the
road onward to ``TOWN``, the south arrival can), like Petalburg Woods and Route 104.
"""

import pytest

from modules.world_navigation import WorldEdge, WorldMapGraph, WorldNavigationError

HUB, ROAD, TOWN = (1, 1), (2, 2), (3, 3)
NORTH_ARRIVAL, SOUTH_ARRIVAL = (10, 30), (10, 38)


def edge(source, destination, source_xy, destination_xy, kind="warp"):
    return WorldEdge(source, destination, kind, (source_xy,), (destination_xy,))


# Insertion order makes the north exit the first of two equal-cost choices, as in the live graph.
HUB_NORTH = edge(HUB, ROAD, (14, 5), NORTH_ARRIVAL)
HUB_SOUTH = edge(HUB, ROAD, (16, 38), SOUTH_ARRIVAL)
ROAD_TO_HUB_NORTH = edge(ROAD, HUB, NORTH_ARRIVAL, (14, 6))
ROAD_TO_HUB_SOUTH = edge(ROAD, HUB, SOUTH_ARRIVAL, (16, 37))
ROAD_TO_TOWN = edge(ROAD, TOWN, (39, 50), (0, 50), kind="connection")
ROAD_TO_TOWN_ONLY_FROM_SOUTH = {SOUTH_ARRIVAL}


class FakeReachability:
    """Road exits to the town only from the south arrival; every other exit is open. Records what it was asked."""

    def __init__(self, answer=None):
        self.answer = answer
        self.asked = []

    def exit_reachable(self, map_id, arrivals, edge, capabilities=frozenset()):
        self.asked.append((map_id, arrivals, edge))
        if self.answer is not None:
            return self.answer(map_id, arrivals, edge)
        if edge is not ROAD_TO_TOWN or arrivals is None:
            return True
        return bool(set(arrivals) & ROAD_TO_TOWN_ONLY_FROM_SOUTH)

    def arrival_reaches(self, map_id, arrivals, coordinate, capabilities=frozenset()):
        return bool(arrivals) and SOUTH_ARRIVAL in arrivals


def graph(reachability):
    return WorldMapGraph(
        (HUB_NORTH, HUB_SOUTH, ROAD_TO_HUB_NORTH, ROAD_TO_HUB_SOUTH, ROAD_TO_TOWN), reachability=reachability
    )


def test_the_unchecked_route_takes_the_dead_end_north_exit():
    """The defect this check exists for: one graph node for ROAD, so the first equal-cost edge wins."""

    route = graph(FakeReachability()).route(HUB, TOWN)
    assert route.edges[0] is HUB_NORTH


def test_the_checked_route_takes_the_south_exit():
    fake = FakeReachability()
    route = graph(fake).route(HUB, TOWN, check_ports=True)
    assert route.edges == (HUB_SOUTH, ROAD_TO_TOWN)
    assert route.maps == (HUB, ROAD, TOWN)


def test_the_search_from_one_source_asks_each_arrival_and_exit_pair_once():
    """The search answers every destination, so it explores the world, but it never asks the provider the same question twice."""

    fake = FakeReachability()
    graph(fake).route(HUB, TOWN, check_ports=True)
    questions = [(asked[0], asked[1], repr(asked[2])) for asked in fake.asked]
    assert len(questions) == len(set(questions))
    assert {HUB_NORTH, HUB_SOUTH, ROAD_TO_TOWN} <= {asked[2] for asked in fake.asked}


def test_one_search_answers_every_destination_for_the_same_source_and_tile():
    fake = FakeReachability()
    world = graph(fake)
    world.route(HUB, TOWN, check_ports=True)
    asked = len(fake.asked)
    world.route(HUB, ROAD, check_ports=True)
    assert len(fake.asked) == asked


def test_a_background_table_leaves_the_per_destination_search_in_charge_until_it_is_ready():
    import threading

    fake = FakeReachability()
    world = graph(fake)
    world.background_tables = True
    gate = threading.Event()
    original = world._build_port_table

    def slow_build(key):
        gate.wait(5.0)
        return original(key)

    world._build_port_table = slow_build
    first = world.route(
        HUB, TOWN, check_ports=True
    )  # the table is still building: answered by the per-destination search
    assert first.maps[-1] == TOWN
    gate.set()
    world._table_executor.shutdown(wait=True)
    assert world.route(HUB, TOWN, check_ports=True).maps[-1] == TOWN
    assert world._port_tables


def test_starting_in_the_dead_end_half_walks_back_out_first():
    route = graph(FakeReachability()).route(ROAD, TOWN, check_ports=True, from_coordinate=NORTH_ARRIVAL)
    assert route.edges == (
        ROAD_TO_HUB_NORTH,
        HUB_SOUTH,
        ROAD_TO_TOWN,
    )  # back out the way it came, then in by the south exit


def test_starting_in_the_good_half_goes_straight_on():
    route = graph(FakeReachability()).route(ROAD, TOWN, check_ports=True, from_coordinate=SOUTH_ARRIVAL)
    assert route.edges == (ROAD_TO_TOWN,)


def test_the_destination_tile_must_be_reachable_from_the_arrival():
    route = graph(FakeReachability()).route(HUB, ROAD, check_ports=True, to_coordinate=(1, 1))
    assert route.edges == (HUB_SOUTH,)  # only the south arrival reaches the requested tile
    unchecked = graph(FakeReachability()).route(HUB, ROAD, check_ports=True)
    assert unchecked.edges == (HUB_NORTH,)  # no destination tile asked for: the cheapest edge stands


def test_unknown_answers_keep_the_edge_as_before():
    route = graph(FakeReachability(lambda *_: None)).route(HUB, TOWN, check_ports=True)
    assert route.edges[0] is HUB_NORTH


def test_without_a_provider_or_without_the_flag_nothing_changes():
    assert graph(None).route(HUB, TOWN, check_ports=True).edges[0] is HUB_NORTH
    assert graph(FakeReachability()).route(HUB, TOWN).edges[0] is HUB_NORTH


def test_a_route_with_no_walkable_way_is_not_found():
    closed = FakeReachability(lambda map_id, arrivals, edge: edge is not ROAD_TO_TOWN)
    with pytest.raises(WorldNavigationError):
        graph(closed).route(HUB, TOWN, check_ports=True)


def test_the_same_map_needs_no_check():
    fake = FakeReachability()
    assert graph(fake).route(HUB, HUB, check_ports=True).edges == ()
    assert fake.asked == []


# -- exact costs and gates ------------------------------------------------------------------------------------------------

from modules.world_navigation import WalkingCost  # noqa: E402


class DistanceReachability(FakeReachability):
    """Adds step distances: 3 steps to every exit, 2 to a destination tile; ``surf`` opens the way to the town."""

    def __init__(self, needs_surf_for_town=False, distance=3):
        super().__init__()
        self.needs_surf = needs_surf_for_town
        self.distance = distance

    def exit_reachable(self, map_id, arrivals, edge, capabilities=frozenset()):
        if self.needs_surf and edge is ROAD_TO_TOWN and "surf" not in capabilities:
            return False
        return super().exit_reachable(map_id, arrivals, edge, capabilities)

    def exit_distance(self, map_id, arrivals, edge, capabilities=frozenset()):
        return None if self.distance is None or arrivals is None else self.distance

    def arrival_distance(self, map_id, arrivals, coordinate, capabilities=frozenset()):
        return None if self.distance is None else 2

    def arrival_reaches(self, map_id, arrivals, coordinate, capabilities=frozenset()):
        return True


def test_the_exact_cost_is_steps_plus_each_transitions_constant():
    g = graph(DistanceReachability())
    route = g.route(HUB, TOWN, check_ports=True)
    assert (
        g.route_cost(route, (1, 1), (4, 4)) == (3 + 10) + (3 + 10) + 2
    )  # two edges (south exit, road onward) and the last leg
    assert g.route_cost(route, None, None) is None  # no start tile: unknown, never guessed


def test_walking_cost_reachable_gated_unreachable_and_unknown():
    town = (TOWN, (4, 4))
    here = (HUB, (1, 1))
    reachable = graph(DistanceReachability()).walking_cost(here, town)
    assert (reachable.status, reachable.cost, reachable.requires) == ("reachable", 28, frozenset())
    assert reachable.route.edges == (HUB_SOUTH, ROAD_TO_TOWN)

    gated = graph(DistanceReachability(needs_surf_for_town=True)).walking_cost(here, town)
    assert (gated.status, gated.requires) == ("gated", frozenset({"surf"}))
    held = graph(DistanceReachability(needs_surf_for_town=True)).walking_cost(here, town, frozenset({"surf"}))
    assert (held.status, held.requires) == ("reachable", frozenset())

    never = DistanceReachability()
    never.answer = lambda map_id, arrivals, edge: edge is not ROAD_TO_TOWN
    assert graph(never).walking_cost(here, town).status == "unreachable"

    unknown = graph(DistanceReachability(distance=None)).walking_cost(here, town)
    assert (
        unknown.status == "unknown" and unknown.route is not None
    )  # a route exists in the graph; its legs cannot be priced


def test_a_graph_without_a_provider_reports_unknown_not_reachable():
    assert graph(None).walking_cost((HUB, (1, 1)), (TOWN, (4, 4))).status == "unknown"


def test_a_tile_in_another_part_of_the_same_map_is_walked_around_through_other_maps():
    class TwoHalves(DistanceReachability):
        def arrival_reaches(self, map_id, arrivals, coordinate, capabilities=frozenset()):
            return bool(arrivals) and SOUTH_ARRIVAL in arrivals  # the tile is in the south part

    g = graph(TwoHalves())
    route = g.route(ROAD, ROAD, check_ports=True, from_coordinate=NORTH_ARRIVAL, to_coordinate=(18, 67))
    assert route.edges == (ROAD_TO_HUB_NORTH, HUB_SOUTH)
    same = g.route(ROAD, ROAD, check_ports=True, from_coordinate=SOUTH_ARRIVAL, to_coordinate=(18, 67))
    assert same.edges == ()


class TestFundingCatalogUsesTileCosts:
    """The catalog drops trainers the tiles cannot confirm and ranks the rest by the exact cost."""

    def candidates(self, walk):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        from modules.nuzlocke import emerald_capabilities as caps

        current_map, target_map = (0, 99), (0, 25)
        graph_double = Mock()
        graph_double.map_costs.return_value = ((current_map, 0), (target_map, 3))
        graph_double.estimate_location_cost.return_value = 12
        graph_double.walking_cost.return_value = walk
        observed = SimpleNamespace(
            trainer_id="trainer:(0, 25):7", trainer_defeated=False, location=(target_map, (8, 6)), script="x"
        )
        observation = SimpleNamespace(overworld=SimpleNamespace(map_id=current_map, player_coordinates=(3, 4)))
        caps._unwalkable_money_trainers_reported.clear()
        reports = []
        with (
            patch("modules.world_navigation.get_world_map_graph", return_value=graph_double),
            patch("modules.nuzlocke.campaign_controller.runtime_campaign_state", return_value=None),
            patch.object(caps, "get_map_metadata", return_value=SimpleNamespace()),
            patch.object(
                caps, "static_trainer_observations", side_effect=lambda m, _md: (observed,) if m == target_map else ()
            ),
            patch.object(caps, "_money_trainer_source_is_payout_capable", return_value=True),
            patch.object(caps, "print_always", side_effect=lambda m: reports.append(m() if callable(m) else m)),
        ):
            found = [c for batch in caps._catalogued_money_trainer_candidate_batches(observation) for c in batch]
        return found, reports

    def test_a_walkable_trainer_is_ranked_by_the_exact_cost(self):
        found, reports = self.candidates(WalkingCost("reachable", 98))
        assert [(c.trainer_id, c.estimated_route_cost) for c in found] == [("trainer:(0, 25):7", 98)] and reports == []

    @pytest.mark.parametrize("status", ["gated", "unreachable", "unknown"])
    def test_a_trainer_the_tiles_cannot_confirm_is_dropped_and_reported_once(self, status):
        requires = frozenset({"surf"}) if status == "gated" else frozenset()
        found, reports = self.candidates(WalkingCost(status, None, requires))
        assert found == []
        assert len(reports) == 1 and f"status='{status}'" in reports[0]

    def test_a_graph_that_cannot_judge_keeps_the_old_estimate(self):
        found, _ = self.candidates(None)  # Mock result is not a WalkingCost: legacy estimate (12) applies
        assert [c.estimated_route_cost for c in found] == [12]


# -- the route cache: shared by a whole walking area, and it remembers failures ------------------------------------------------------


class RegionReachability(FakeReachability):
    """Like ``FakeReachability`` but with a ``region_representative``: tiles x <= 5 are one walking area, the rest another."""

    def region_representative(self, map_id, coordinate, capabilities=frozenset()):
        return (0, 0) if coordinate[0] <= 5 else (9, 9)


def test_every_tile_of_one_walking_area_shares_one_route_search():
    fake = RegionReachability()
    world = graph(fake)
    first = world.route(HUB, TOWN, check_ports=True, from_coordinate=(1, 1))
    asked = len(fake.asked)
    for tile in ((2, 3), (4, 4), (5, 0)):  # the player takes steps inside the same area
        assert world.route(HUB, TOWN, check_ports=True, from_coordinate=tile) is first
    assert len(fake.asked) == asked  # nothing was asked of the provider again
    world.route(HUB, TOWN, check_ports=True, from_coordinate=(8, 8))  # another area is a new question
    assert len(fake.asked) > asked


def test_a_provider_without_regions_keeps_the_exact_tile():
    fake = FakeReachability()
    world = graph(fake)
    world.route(HUB, TOWN, check_ports=True, from_coordinate=(1, 1))
    asked = len(fake.asked)
    world.route(HUB, TOWN, check_ports=True, from_coordinate=(2, 3))
    assert len(fake.asked) > asked


def test_a_route_that_does_not_exist_is_searched_once_and_raises_every_time():
    """``lru_cache`` does not remember exceptions, so every refresh redid the failing searches of the ~25 unreachable areas."""

    fake = RegionReachability(answer=lambda map_id, arrivals, edge: False)
    world = graph(fake)
    with pytest.raises(WorldNavigationError) as first:
        world.route(HUB, TOWN, check_ports=True, from_coordinate=(1, 1))
    asked = len(fake.asked)
    assert asked > 0
    for tile in ((1, 1), (3, 2), (5, 5)):
        with pytest.raises(WorldNavigationError) as again:
            world.route(HUB, TOWN, check_ports=True, from_coordinate=tile)
        assert str(again.value) == str(first.value)
    assert len(fake.asked) == asked


def test_a_different_capability_set_is_a_different_question_for_a_failure_too():
    fake = RegionReachability(answer=lambda map_id, arrivals, edge: False)
    world = graph(fake)
    with pytest.raises(WorldNavigationError):
        world.route(HUB, TOWN, check_ports=True, from_coordinate=(1, 1))
    asked = len(fake.asked)
    with pytest.raises(WorldNavigationError):
        world.route(HUB, TOWN, check_ports=True, from_coordinate=(1, 1), capabilities=frozenset({"surf"}))
    assert len(fake.asked) > asked


# -- the real provider's walking areas ----------------------------------------------------------------------------------------------


class _Tile:
    def __init__(self, blocked=False):
        self.blocked = blocked


class _World:
    """Tiles on a line with explicit one-way steps: 1<->2 (one area), 2->3 (a ledge: one-way), 3<->4 (another area), 5 is blocked."""

    def __init__(self, map_id):
        self.map_id = map_id
        self.tiles = {(map_id, (x, 0)): _Tile(blocked=(x == 5)) for x in range(1, 6)}
        self._steps = {1: [2], 2: [1, 3], 3: [4], 4: [3], 5: [4]}

    def neighbors(self, location):
        for target in self._steps[location[1][0]]:
            yield "East", (self.map_id, (target, 0)), False
        yield "Warp", (9, (0, 0)), True  # transitions never join areas


def test_the_real_providers_walking_areas_respect_one_way_steps_and_unknown_tiles():
    from modules.map_connectivity import StaticPortReachability

    provider = StaticPortReachability()
    map_id = (4, 4)
    provider._worlds[(map_id, False)] = (_World(map_id), {})
    rep = lambda x: provider.region_representative(map_id, (x, 0))  # noqa: E731
    assert rep(1) == rep(2) == (1, 0)  # a cycle is one area, named by its smallest tile
    assert rep(3) == rep(4) == (3, 0)
    assert rep(2) != rep(3)  # the ledge makes them different areas: 2 reaches 3 but 3 cannot come back
    assert rep(5) == (5, 0)  # a blocked tile cannot start a walk, so it keeps its own key
    assert provider.region_representative((7, 7), (2, 2)) == (2, 2)  # a map that is not readable keeps the exact tile


def test_a_warp_to_a_map_the_rom_does_not_describe_is_no_edge_and_does_not_stop_the_graph():
    """Ruby's Lilycove department store has warps to map (13, 23), which the shared map table lacks: the graph must still build, without that edge."""

    from types import SimpleNamespace

    from modules.world_navigation import WorldMapGraph

    def good(destination_map):
        return SimpleNamespace(
            local_coordinates=(1, 1),
            destination_location=SimpleNamespace(map_group_and_number=destination_map, local_position=(2, 2)),
        )

    class Bad:
        local_coordinates = (3, 3)

        @property
        def destination_location(self):
            raise ValueError("Tried to access invalid map: ((13, 23))")

    maps = {
        (0, 0): SimpleNamespace(warps=[good((0, 1)), Bad()], connections=[], map_size=(10, 10)),
        (0, 1): SimpleNamespace(warps=[good((0, 0))], connections=[], map_size=(10, 10)),
    }
    graph = WorldMapGraph.from_map_data(maps)
    assert [(edge.source_map, edge.destination_map) for edge in graph.edges] == [((0, 0), (0, 1)), ((0, 1), (0, 0))]
    assert [(source, index) for source, index, _ in graph.unresolved_warps] == [((0, 0), 1)]


def test_a_connection_exit_counts_only_where_the_transition_catalog_has_one():
    """Run 34/35: Pallet Town's south shore is walkable at x=2..6 but only x=7..10 lead into Route 21, and those tiles are water.

    The edge lists every boundary tile of the overlap. A tile with no transition is not an exit when the catalog speaks for that destination.
    """

    from types import SimpleNamespace

    from modules.map_connectivity import StaticPortReachability

    pallet, route21 = (3, 0), (3, 39)
    walkable = SimpleNamespace(blocked=False)
    tiles = {(pallet, (x, 19)): walkable for x in range(2, 7)}
    connection = WorldEdge(
        pallet, route21, "connection", tuple((x, 19) for x in range(0, 12)), tuple((x, 0) for x in range(0, 12))
    )

    reachability = StaticPortReachability()
    world = SimpleNamespace(tiles=tiles)
    # The catalog's one transition into Route 21 starts from a tile the player cannot stand on, so it is not in ``tiles``.
    reachability._worlds[(pallet, False)] = (world, {((7, 19), route21): frozenset({(7, 18)})})
    assert reachability._edge_sources(pallet, connection, frozenset()) == frozenset({(7, 18)})

    # A destination the catalog does not mention keeps the walkable-tile fallback.
    other = WorldEdge(pallet, (9, 9), "connection", ((3, 19),), ((0, 0),))
    assert reachability._edge_sources(pallet, other, frozenset()) == frozenset({(3, 19)})


def test_a_connection_edge_whose_every_tile_is_a_wall_is_not_an_exit_rather_than_unknown():
    """Route 22's north edge is a connection to Route 23 on paper, but every tile is a wall (the gatehouse door is the way on).

    ``None`` means "cannot tell" and lets the route pass; an edge the tile world knows is all wall is positively not an exit.
    """

    from types import SimpleNamespace

    from modules.map_connectivity import StaticPortReachability

    route22, route23 = (3, 41), (3, 42)
    wall = SimpleNamespace(blocked=True)
    tiles = {(route22, (x, 0)): wall for x in range(0, 4)}
    edge = WorldEdge(
        route22, route23, "connection", tuple((x, 0) for x in range(0, 4)), tuple((x, 9) for x in range(0, 4))
    )
    reachability = StaticPortReachability()
    reachability._worlds[(route22, False)] = (SimpleNamespace(tiles=tiles), {})
    assert reachability._edge_sources(route22, edge, frozenset()) == frozenset()

    unknown = WorldEdge(route22, route23, "connection", ((50, 0),), ((0, 9),))  # a tile the world has no record of
    assert reachability._edge_sources(route22, unknown, frozenset()) is None


def test_every_walk_over_a_map_shares_one_neighbour_computation_per_tile():
    """The Viridian Forest freeze (9 s, 2026-12-09 profile): many walks from different arrival sets each recomputed every tile's neighbours."""

    from types import SimpleNamespace

    from modules.map_connectivity import StaticPortReachability

    map_id = (1, 0)
    width = 6
    tiles = {(map_id, (x, 0)): SimpleNamespace(blocked=False) for x in range(width)}
    calls = []

    class World:
        def __init__(self):
            self.tiles = tiles

        def neighbors(self, location):
            calls.append(location)
            x = location[1][0]
            return [("Right", (map_id, (x + 1, 0)), False)] * (x + 1 < width) + [
                ("Left", (map_id, (x - 1, 0)), False)
            ] * (x > 0)

    reachability = StaticPortReachability()
    reachability._worlds[(map_id, False)] = (World(), {})
    first = reachability._distances(map_id, ((0, 0),), frozenset())
    after_first = len(calls)
    second = reachability._distances(
        map_id, ((5, 0),), frozenset()
    )  # a different arrival set: a new walk, but no new neighbour work
    third = reachability._distances(map_id, ((0, 0), (5, 0)), frozenset())
    assert first == {(x, 0): x for x in range(width)}
    assert second == {(x, 0): width - 1 - x for x in range(width)}
    assert third == {(x, 0): min(x, width - 1 - x) for x in range(width)}
    assert len(calls) == after_first == width


def test_a_deferring_caller_gets_route_not_ready_instead_of_a_frame_thread_search():
    import threading

    from modules.world_navigation import RouteNotReady, defer_unready_routes

    fake = FakeReachability()
    world = graph(fake)
    world.background_tables = True
    gate = threading.Event()
    original = world._build_port_table
    world._build_port_table = lambda key: (gate.wait(5.0), original(key))[1]
    with defer_unready_routes():
        with pytest.raises(RouteNotReady):
            world.route(HUB, TOWN, check_ports=True)
        assert world.walking_cost((HUB, (1, 1)), (TOWN, (2, 2))).status == "pending"
    assert fake.asked == []  # nothing was searched on this thread
    assert (
        world.route(HUB, TOWN, check_ports=True).maps[-1] == TOWN
    )  # outside the block the per-destination search still answers
    gate.set()
    world._table_executor.shutdown(wait=True)
    with defer_unready_routes():
        assert world.route(HUB, TOWN, check_ports=True).maps[-1] == TOWN  # the table is ready: no deferral


def test_without_background_tables_deferral_changes_nothing():
    from modules.world_navigation import defer_unready_routes

    with defer_unready_routes():
        assert graph(FakeReachability()).route(HUB, TOWN, check_ports=True).maps[-1] == TOWN
