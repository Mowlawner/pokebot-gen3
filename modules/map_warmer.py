"""Build the world's static map data a little at a time during normal play, nearest maps first.

Planning needs a per-tile model of every map a route could cross. Building one costs 0.01-0.6 s of pure Python and the
whole 309-map world about 7 s (``tools/profile_map_build.py``). It used to happen all at once the first time the planner
asked about a distant map: a 6 s freeze at the Pokémart (supervised runs 3 and 4), and 11-12 fps stretches when the
route worker thread built maps and starved the emulator (run 5).

The warmer spreads that cost over normal play on the main thread, where ROM-backed caches are safe to touch: each call
builds at most one map, then stays quiet for a multiple of how long that took (``duty``), so the game keeps most of its
time. Maps already built (by the planner or by an earlier call) are skipped, and a map that fails to build is never
retried. The nearest maps to the player go first, because they are the ones the planner asks about first.
"""

from __future__ import annotations

import time
from typing import Callable, Iterable

DEFAULT_DUTY = 0.25  # share of wall time the warmer may take while it has work
RETRY_AFTER_NO_ORDER_SECONDS = 1.0  # when the player's map gives no build order, ask again after this long


def _default_order(current_map) -> list:
    from modules.world_navigation import get_world_map_graph

    return [map_id for map_id, _cost in sorted(get_world_map_graph().map_costs(current_map), key=lambda item: item[1])]


def _default_is_built(map_id) -> bool:
    from modules.navigation import _static_navigation_tiles
    from modules.overworld import _static_map_observations

    return map_id in _static_map_observations and map_id in _static_navigation_tiles


def _default_build(map_id) -> None:
    from modules.navigation import prewarm_navigation_tiles
    from modules.overworld import prewarm_static_map_observation

    prewarm_navigation_tiles(map_id, prewarm_static_map_observation(map_id))


class MapWarmer:
    def __init__(
        self,
        *,
        duty: float = DEFAULT_DUTY,
        order: Callable[[object], Iterable] = _default_order,
        is_built: Callable[[object], bool] = _default_is_built,
        build: Callable[[object], None] = _default_build,
        clock: Callable[[], float] = time.perf_counter,
        report: Callable[[str], None] | None = None,
    ) -> None:
        if not 0.0 < duty <= 1.0:
            raise ValueError("duty must be in (0, 1]")
        self._rest_factor = 1.0 / duty - 1.0
        self._order, self._is_built, self._build, self._clock = order, is_built, build, clock
        self._report = report
        self._queue: list = []
        self._ordered_from = None
        self._next_allowed = 0.0
        self.failed: set = set()
        self.built = 0
        self.busy_seconds = 0.0
        self._announced = False

    @property
    def done(self) -> bool:
        return self._ordered_from is not None and not self._queue

    def ready(self) -> bool:
        """Whether a ``step`` could do work now. Cheap: the caller reads the player's map only when this is true."""

        return not self.done and self._clock() >= self._next_allowed

    def _refresh_queue(self, current_map) -> None:
        try:
            ordered = list(self._order(current_map))
        except Exception:  # an unreadable graph
            ordered = []
        if not ordered:
            # An unknown map (the game's opening, a transition) or a graph that cannot be read yields no order. That is
            # not "nothing left to build": supervised run 6 declared itself done at frame 1 with nothing built and never
            # warmed anything. Stay unordered and ask again after a pause.
            self._next_allowed = self._clock() + RETRY_AFTER_NO_ORDER_SECONDS
            return
        self._ordered_from = current_map
        self._queue = [map_id for map_id in ordered if map_id not in self.failed and not self._is_built(map_id)]

    def step(self, current_map) -> bool:
        """Build at most one map if it is time; return whether one was built."""

        if current_map is None:
            return False
        now = self._clock()
        if now < self._next_allowed:
            return False
        if current_map != self._ordered_from:
            self._refresh_queue(current_map)
            if self._ordered_from is None:
                return False
        while self._queue and (self._queue[0] in self.failed or self._is_built(self._queue[0])):
            self._queue.pop(0)
        if not self._queue:
            self._announce()
            return False
        map_id = self._queue.pop(0)
        started = self._clock()
        try:
            self._build(map_id)
            self.built += 1
            built = True
        except Exception:  # a map the ROM cannot describe stays out of the queue for good
            self.failed.add(map_id)
            built = False
        spent = self._clock() - started
        self.busy_seconds += spent
        self._next_allowed = self._clock() + spent * self._rest_factor
        if not self._queue:
            self._announce()
        return built

    def _announce(self) -> None:
        if self._announced or self._report is None:
            return
        self._announced = True
        self._report(
            f"MAP_WARMER_DONE: built={self.built} failed={len(self.failed)} busy_s={self.busy_seconds:.1f}"
        )


__all__ = ["MapWarmer", "DEFAULT_DUTY"]
