from modules.world_navigation import WorldEdge


def edge(**changes):
    values = dict(
        source_map=(0, 1),
        destination_map=(0, 2),
        kind="warp",
        source_coordinates=((1, 1),),
        destination_coordinates=((2, 2),),
    )
    values.update(changes)
    return WorldEdge(**values)


def test_the_cached_edge_hash_matches_equality():
    first, same, other = edge(), edge(), edge(destination_coordinates=((3, 3),))
    assert first == same and hash(first) == hash(same) == hash(first)
    assert first != other
    assert {first: 1}[same] == 1 and other not in {first}


def test_an_edge_with_a_changed_field_hashes_independently():
    import dataclasses

    first = edge()
    hash(first)
    changed = dataclasses.replace(first, estimated_cost=99)
    assert changed != first and changed not in {first}
    assert hash(changed) == hash(dataclasses.replace(first, estimated_cost=99))
