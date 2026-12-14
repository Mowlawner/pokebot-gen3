"""Exactness tests for the frame-hitch fixes (perf/frame-hitches, 2026-12-11).

Each fix changes how a result is computed, not what it is. The navigation search itself is proven unchanged by
``test_navigation_search_equivalence`` (emulator tier, golden recorded on the unfixed code). These tests cover the rest.
"""

import dataclasses
import threading
import typing

from modules import map_path
from modules.map_path import Direction, PathMap
from modules.nuzlocke import persistence


def test_direction_hash_is_the_member_value_as_before():
    for direction in Direction:
        # The old ``__hash__`` returned ``self.value``; dict and set order for (tile, facing) states depends on it.
        assert hash(direction) == direction.value
        assert hash(direction) == hash(int(direction))
    assert {Direction.North: "n"}[0] == "n"
    assert {(1, 2, Direction.West)} == {(1, 2, 3)}


def _nested_dataclasses(cls, seen):
    if cls in seen:
        return
    seen.add(cls)
    for annotation in typing.get_type_hints(cls).values():
        stack = [annotation]
        while stack:
            current = stack.pop()
            stack.extend(typing.get_args(current))
            if isinstance(current, type) and dataclasses.is_dataclass(current):
                _nested_dataclasses(current, seen)


def test_cached_type_hints_equal_get_type_hints_for_every_event_class():
    classes = set()
    for event_type in persistence._EVENT_TYPES.values():
        _nested_dataclasses(event_type, classes)
    assert len(classes) >= len(persistence._EVENT_TYPES)
    for cls in classes:
        assert persistence._type_hints(cls) == typing.get_type_hints(cls)
        # Cached: the second call returns the same mapping without recomputing.
        assert persistence._type_hints(cls) is persistence._type_hints(cls)


def test_type_hints_failure_is_not_cached():
    calls = []

    class Broken:
        x: "NoSuchName"  # noqa: F821

    def hints():
        calls.append(1)
        return persistence._type_hints(Broken)

    for _ in range(2):
        try:
            hints()
        except NameError:
            pass
        else:
            raise AssertionError("expected NameError")
    assert Broken not in persistence._type_hints_cache


def _path_map(group_and_number):
    return PathMap(
        map_group_and_number=group_and_number, size=(1, 1), offset=None, level=0, connections=[], _tiles=None
    )


def test_tile_build_of_one_map_does_not_block_another_map(monkeypatch):
    building_a = threading.Event()
    release_a = threading.Event()
    builds = []

    def fake_build(self):
        builds.append(tuple(self.map_group_and_number))
        if tuple(self.map_group_and_number) == (90, 1):
            building_a.set()
            assert release_a.wait(5)
        return [tuple(self.map_group_and_number)]

    monkeypatch.setattr(PathMap, "_build_tiles", fake_build)
    map_a, map_b = _path_map((90, 1)), _path_map((90, 2))
    worker = threading.Thread(target=lambda: map_a.tiles)
    worker.start()
    try:
        assert building_a.wait(5)
        # Map A is mid-build on the worker; map B builds at once on this thread.
        assert map_b.tiles == [(90, 2)]
    finally:
        release_a.set()
        worker.join(5)
    assert map_a.tiles == [(90, 1)]
    assert sorted(builds) == [(90, 1), (90, 2)]


def test_same_map_is_built_once_by_concurrent_readers(monkeypatch):
    builds = []
    started = threading.Event()
    release = threading.Event()

    def fake_build(self):
        builds.append(1)
        started.set()
        assert release.wait(5)
        return ["tile"]

    monkeypatch.setattr(PathMap, "_build_tiles", fake_build)
    path_map = _path_map((91, 1))
    results = []
    threads = [threading.Thread(target=lambda: results.append(path_map.tiles)) for _ in range(4)]
    for thread in threads:
        thread.start()
    assert started.wait(5)
    release.set()
    for thread in threads:
        thread.join(5)
    assert builds == [1]
    assert results == [["tile"]] * 4
    assert map_path._tile_build_lock((91, 1)) is map_path._tile_build_lock((91, 1))
