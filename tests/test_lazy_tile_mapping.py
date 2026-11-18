"""The lazy static tile mapping builds each map once per search, however many tiles are looked up."""

import time
from types import SimpleNamespace

from modules.navigation import _LazyStaticTileMapping

MAP = (0, 17)


def tile(name, blocked=False):
    return SimpleNamespace(name=name, blocked=blocked)


def mapping(width=60, height=50, observed_columns=20):
    static = [(((MAP), (x, y)), tile(f"static{x},{y}")) for x in range(width) for y in range(height)]
    observed = {(MAP, (x, 0)): tile(f"observed{x},0", blocked=True) for x in range(observed_columns)}
    return _LazyStaticTileMapping(observed, [MAP], static_maps=(MAP,), static_models=[(MAP, static)])


def test_the_model_is_built_once_and_later_lookups_return_the_same_dict():
    lazy = mapping()
    first = lazy._load(MAP)
    again = lazy._load(MAP)
    assert again is first  # it used to be a fresh copy on every call


def test_observed_tiles_overlay_the_static_model_and_win():
    lazy = mapping()
    assert lazy.get((MAP, (3, 0))).name == "observed3,0"  # observed occupancy keeps precedence
    assert lazy.get((MAP, (3, 1))).name == "static3,1"
    assert lazy.get((MAP, (59, 49))).name == "static59,49"
    assert lazy.get((MAP, (999, 999))) is None


def test_a_route_sized_burst_of_lookups_is_fast():
    """A search on the current map: 100,000 lookups on a 6,000-tile map with 2,000 observed tiles.

    The old behavior re-copied the static model and re-merged the observed tiles on every lookup (about 10 s here);
    building once per search takes a fraction of a second.
    """

    lazy = mapping(width=100, height=60, observed_columns=100)
    lazy._observed[MAP].update({(MAP, (x, y)): tile("o", blocked=True) for x in range(100) for y in range(20)})
    started = time.perf_counter()
    for index in range(100_000):
        lazy.get((MAP, (index % 100, (index // 100) % 60)))
    assert time.perf_counter() - started < 2.0


def test_unknown_maps_and_frozen_metadata_are_still_handled_once():
    lazy = _LazyStaticTileMapping({}, [MAP], metadata_frozen=True)
    first = lazy._load((9, 9))
    assert first == {} and lazy._load((9, 9)) is first
