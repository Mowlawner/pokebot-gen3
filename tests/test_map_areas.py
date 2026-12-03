from modules.map_areas import areas_from_graph, strongly_connected_components


def grid(width, height, walls=frozenset(), ledges=frozenset()):
    """A 4-connected grid; ``ledges`` are one-way edges (source, destination) added on top of the walls."""

    tiles = [(x, y) for x in range(width) for y in range(height) if (x, y) not in walls]
    tile_set = set(tiles)

    def successors(tile):
        x, y = tile
        for neighbour in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if neighbour in tile_set and (tile, neighbour) not in ledges and (neighbour, tile) not in ledges:
                yield neighbour
        for source, destination in ledges:
            if source == tile and destination in tile_set:
                yield destination

    return tiles, successors


def test_an_open_map_is_one_area():
    tiles, successors = grid(4, 3)
    assert len(strongly_connected_components(tiles, successors)) == 1


def test_a_wall_across_the_map_makes_two_areas():
    walls = frozenset((2, y) for y in range(3))
    tiles, successors = grid(5, 3, walls)
    areas = areas_from_graph("m", tiles, successors)
    assert len(areas.areas) == 2
    assert areas.area_for((0, 0)) != areas.area_for((4, 0))
    assert areas.area_for((2, 1)) is None


def test_a_one_way_ledge_does_not_join_two_areas():
    # Two rooms joined only by a ledge you can jump down, never climb: walkable one way, so not one strongly connected area.
    walls = frozenset((2, y) for y in range(3))
    ledges = frozenset({((1, 1), (3, 1))})
    tiles, successors = grid(5, 3, walls, ledges)
    areas = areas_from_graph("m", tiles, successors)
    assert len(areas.areas) == 2
    assert areas.area_for((0, 0)) != areas.area_for((4, 2))


def test_components_are_ordered_largest_first_and_deterministically():
    walls = frozenset((1, y) for y in range(3))
    tiles, successors = grid(5, 3, walls)
    first = strongly_connected_components(tiles, successors)
    second = strongly_connected_components(reversed(tiles), successors)
    assert [len(area) for area in first] == [9, 3]
    assert first == second


def test_a_long_corridor_does_not_hit_the_recursion_limit():
    tiles, successors = grid(5000, 1)
    assert len(strongly_connected_components(tiles, successors)) == 1


def test_a_ledge_is_a_one_way_link_between_areas():
    walls = frozenset((2, y) for y in range(3))
    ledges = frozenset({((1, 1), (3, 1))})
    tiles, successors = grid(5, 3, walls, ledges)
    areas = areas_from_graph("m", tiles, successors)
    high, low = areas.area_for((0, 0)), areas.area_for((4, 0))
    assert (high, low) in areas.links and (low, high) not in areas.links
    assert low in areas.reachable_from(high)
    assert high not in areas.reachable_from(low)


def test_walled_off_areas_have_no_links():
    walls = frozenset((2, y) for y in range(3))
    tiles, successors = grid(5, 3, walls)
    areas = areas_from_graph("m", tiles, successors)
    assert areas.links == frozenset()
    assert areas.reachable_from(0) == frozenset({0})
