"""Build cold static caches on a worker thread when a state loads and when the player enters a map.

The frame bench (2026-12-11, ``tools/frame_bench.py``) put the worst frames on cold static data the campaign planner builds on the frame thread
the first time it asks: the per-tile model of every map a ROM-backed route crosses (about half of the 4 s first planning tick after a load) and,
for the nearest-Center pricing of a training map, one walk over the map from every grass tile (0.8 s frames). Everything built here is a pure
function of ROM data and of its cache key, so building it earlier on another thread changes when it is computed, never what the planner reads.

What one job builds, for the map the player is on and then outwards:

1. The port-check world of the map, with and without Surf, and its complete same-map adjacency (``StaticPortReachability``).
2. Walking distances from every encounter tile of the map, the ``_distances`` entries ``_walking_cost_to_nearest_center`` reads.
3. The static map model (``prewarm_static_map_observation`` and the navigation tile index, the main-thread ``MapWarmer``'s unit of work) for
   every map, nearest first. A newer map entry stops the job at the next map and starts again from the new map.

``POKEBOT_BACKGROUND_WARM=0`` turns it off.
"""

from __future__ import annotations

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

# Walks from encounter tiles are one breadth-first search each; a map with more encounter tiles than this is warmed only up to the limit.
ENCOUNTER_TILE_LIMIT = 1200


def enabled() -> bool:
    return os.environ.get("POKEBOT_BACKGROUND_WARM") != "0"


class BackgroundWarmer:
    def __init__(self, *, report=None) -> None:
        self._executor: ThreadPoolExecutor | None = None
        self._noted_map = None
        self._generation = 0
        self._report = report
        self._lock = threading.Lock()
        self.jobs = 0

    def note_map(self, map_id) -> bool:
        """Start a warm job when ``map_id`` differs from the last map noted; ``True`` when one was started. Cheap when it does not."""

        if map_id is None or map_id == self._noted_map:
            return False
        self._noted_map = map_id
        with self._lock:
            self._generation += 1
            generation = self._generation
        if self._executor is None:
            self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="nuzbot-mapwarm")
        self._executor.submit(self._run_quietly, map_id, generation)
        self.jobs += 1
        return True

    def superseded(self, generation: int) -> bool:
        return generation != self._generation

    def _run_quietly(self, map_id, generation: int) -> None:
        started = time.perf_counter()
        counts = {"maps": 0, "walks": 0}
        try:
            warm_map(map_id, counts, lambda: self.superseded(generation))
        except Exception:  # a warm-up is an optimisation: whatever it could not build is built on demand, as before
            pass
        if self._report is not None:
            elapsed = time.perf_counter() - started
            try:
                self._report(
                    f"BACKGROUND_WARM_DONE: map={map_id!r} maps_built={counts['maps']} walks={counts['walks']} "
                    f"superseded={self.superseded(generation)!r} s={elapsed:.2f}"
                )
            except Exception:
                pass

    def shutdown(self) -> None:
        if self._executor is not None:
            self._executor.shutdown(wait=False, cancel_futures=True)


def warm_reachability(map_id, counts: dict | None = None) -> None:
    """The port-check world and complete adjacency of ``map_id`` (with and without Surf), and walks from each of its encounter tiles."""

    from modules.world_navigation import get_world_map_graph

    reachability = getattr(get_world_map_graph(), "reachability", None)
    if reachability is None or not hasattr(reachability, "_world"):
        return
    for capabilities in (frozenset(), frozenset({"surf"})):
        built = reachability._world(map_id, capabilities)
        if built is None:
            continue
        world = built[0]
        adjacency = reachability._adjacency(map_id, capabilities)
        for location, tile in tuple(world.tiles.items()):
            if location[0] != map_id or tile.blocked or location in adjacency:
                continue
            adjacency[location] = reachability._same_map_neighbours(world, map_id, location)
    from modules.overworld import _static_map_observations, prewarm_static_map_observation

    prewarm_static_map_observation(map_id)
    static = _static_map_observations.get(map_id)
    if static is None:
        return
    # ``_walking_cost_to_nearest_center`` prices every encounter tile of the training map, and ``route_cost`` walks the first map from the
    # exact tile, so each tile is one ``_distances`` entry under the key ``(map, (tile,), surf=False)``.
    encounter_tiles = [tile.location[1] for tile in static.tiles if getattr(tile, "has_encounters", False)]
    for coordinate in encounter_tiles[:ENCOUNTER_TILE_LIMIT]:
        reachability._distances(map_id, (coordinate,), frozenset())
        if counts is not None:
            counts["walks"] += 1


def warm_map(map_id, counts: dict, superseded) -> None:
    from modules.map_warmer import _default_build, _default_is_built, _default_order

    warm_reachability(map_id, counts)
    for other in _default_order(map_id):
        if superseded():
            return
        if _default_is_built(other):
            continue
        try:
            _default_build(other)
            counts["maps"] += 1
        except Exception:  # a map the ROM cannot describe is skipped, as the main-thread warmer does
            continue


__all__ = ["BackgroundWarmer", "enabled", "warm_map", "warm_reachability"]
