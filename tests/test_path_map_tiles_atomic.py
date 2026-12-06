"""A PathMap's tile grid is published whole or not at all (Petalburg City stall: a live grid with 0 tiles, cached for the run)."""

import threading
import time

import pytest

from modules.map_path import PathMap


def make_map():
    return PathMap((0, 0), (2, 1), None, -1, [None] * 4, None)


def test_a_failed_build_is_not_cached_and_the_next_read_rebuilds(monkeypatch):
    path_map = make_map()
    attempts = []

    def build():
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("memory read failed mid-build")
        return ["a", "b"]

    monkeypatch.setattr(path_map, "_build_tiles", build, raising=False)
    with pytest.raises(RuntimeError):
        path_map.tiles
    assert path_map._tiles is None
    assert path_map.tiles == ["a", "b"]


def test_a_reader_on_another_thread_never_sees_a_partial_grid(monkeypatch):
    path_map = make_map()
    building = threading.Event()

    def slow_build():
        building.set()
        time.sleep(0.2)
        return ["a", "b"]

    monkeypatch.setattr(path_map, "_build_tiles", slow_build, raising=False)
    seen = []
    first = threading.Thread(target=lambda: seen.append(path_map.tiles))
    first.start()
    assert building.wait(2)
    seen.append(path_map.tiles)  # arrives mid-build: waits for the finished grid instead of reading an empty one
    first.join()
    assert seen == [["a", "b"], ["a", "b"]]
