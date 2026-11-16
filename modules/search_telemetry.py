"""Per-worker tally of what a route search actually did.

A cancelled or timed-out search used to leave only its elapsed time (run 31: 52 searches of 10 s each, run 29: 84
background analyses of 8 s). This keeps, per worker thread, how many local searches ran, how many nodes they
expanded, which maps they started on, how many cooperative yields the throttle took, and the slowest single search,
so a timeout can say whether it was one huge search or thousands of small ones.

Nothing here changes planning; every call is cheap and failure-proof.
"""

from __future__ import annotations

import threading
from collections import Counter
from time import perf_counter

_state = threading.local()


def begin() -> None:
    """Start a fresh tally for the current worker thread."""

    _state.data = {
        "started": perf_counter(),
        "searches": 0,
        "expanded": 0,
        "by_map": Counter(),
        "yields": 0,
        "yield_ms": 0.0,
        "slowest_ms": 0.0,
        "slowest_map": None,
    }


def note_search(map_id, expanded: int, duration_ms: float) -> None:
    data = getattr(_state, "data", None)
    if data is None:
        return
    data["searches"] += 1
    data["expanded"] += int(expanded or 0)
    data["by_map"][map_id] += 1
    if duration_ms > data["slowest_ms"]:
        data["slowest_ms"] = float(duration_ms)
        data["slowest_map"] = map_id


def note_yield(milliseconds: float) -> None:
    data = getattr(_state, "data", None)
    if data is None:
        return
    data["yields"] += 1
    data["yield_ms"] += float(milliseconds)


def summary(top: int = 6) -> str:
    """One line describing the current worker's tally, or ``'none'`` when no tally was started."""

    data = getattr(_state, "data", None)
    if data is None:
        return "search_stats=none"
    elapsed_ms = (perf_counter() - data["started"]) * 1000.0
    maps = ", ".join(f"{map_id}x{count}" for map_id, count in data["by_map"].most_common(top))
    return (
        f"search_stats=elapsed_ms={elapsed_ms:.0f} local_searches={data['searches']} "
        f"expanded={data['expanded']} yields={data['yields']} yield_ms={data['yield_ms']:.0f} "
        f"slowest_ms={data['slowest_ms']:.1f} slowest_map={data['slowest_map']!r} "
        f"distinct_start_maps={len(data['by_map'])} top_start_maps=[{maps}]"
    )


__all__ = ["begin", "note_search", "note_yield", "summary"]
