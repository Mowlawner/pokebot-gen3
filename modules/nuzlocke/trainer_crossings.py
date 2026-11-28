"""Which trainers a route to a place must cross: "to get there I have to go through X (or, instead, Y)".

A failed trainer-avoiding search says only that no route exists while every trainer is avoided. What the campaign needs is the requirement:
the sets of trainers whose sight lines a route to the goal cannot avoid, so it can choose a different place, accept the crossing it is
prepared for, or know that two trainers are alternatives (cross either) and not both. This finds them with the planner's own primitive: a
search that avoids a chosen set of trainers and ignores the rest.

Algorithm: search with nothing avoided (if even that has no route, nothing can reach the goal); the trainers whose sight lines that route
crosses are one requirement. For each of them, avoid it and search again: a different route crossing different trainers is an alternative,
and no route at all means that trainer is mandatory. Repeat to a depth and a budget of searches. Options are reduced to the minimal sets, so
"(X, Z)" is dropped when "(X)" alone suffices, and ``mandatory`` is what every option has in common.

Pure: the caller supplies ``route_tiles`` (the route's locations when the given trainers are avoided, or ``None``) and each trainer's sight
tiles. An exhausted budget is reported as incomplete, never as a finding.
"""

from __future__ import annotations

from dataclasses import dataclass
from time import monotonic
from typing import Callable, Collection, Hashable, Mapping

DEFAULT_MAX_SEARCHES = 24
DEFAULT_MAX_DEPTH = 3


class SearchInconclusive(Exception):
    """A search stopped at its own limit: it proves neither a route nor the absence of one (so a trainer is not called mandatory on it)."""


@dataclass(frozen=True, slots=True)
class TrainerCrossings:
    """What a route to the goal must cross."""

    # Each option is a minimal set of trainer ids a route has to cross; crossing the trainers of ANY one option suffices. Empty: no search found a route.
    options: tuple[frozenset, ...]
    # The trainers in every option: no route avoids them.
    mandatory: frozenset
    # False when the search budget ran out: the options may be missing alternatives (unknown stays unknown).
    complete: bool
    # No route exists even ignoring every trainer (the goal is walled off for another reason).
    walled_off: bool = False

    @property
    def needs_crossing(self) -> bool:
        """A route exists but only by crossing at least one trainer's sight line."""

        return bool(self.options) and all(self.options)

    @property
    def free(self) -> bool:
        """A route exists that crosses no trainer."""

        return any(not option for option in self.options)

    def describe(self) -> str:
        if self.walled_off:
            return "no route even ignoring trainers"
        if self.free:
            return "reachable without crossing a trainer"
        text = " or ".join("{" + ", ".join(sorted(map(str, option))) + "}" for option in self.options)
        suffix = "" if self.complete else " [search incomplete]"
        if len(self.options) == 1:
            return f"must cross {text}{suffix}"
        mandatory = ", ".join(sorted(map(str, self.mandatory))) or "none"
        return f"must cross one of: {text} (always: {mandatory}){suffix}"


def _minimal(options: Collection[frozenset]) -> tuple[frozenset, ...]:
    unique = set(options)
    kept = [option for option in unique if not any(other < option for other in unique)]
    return tuple(sorted(kept, key=lambda option: (len(option), sorted(map(str, option)))))


def trainer_crossings(
    route_tiles: Callable[[frozenset], "Collection[Hashable] | None"],
    hazards: Mapping[Hashable, Collection[Hashable]],
    *,
    max_searches: int = DEFAULT_MAX_SEARCHES,
    max_depth: int = DEFAULT_MAX_DEPTH,
    deadline_seconds: float | None = None,
    clock: Callable[[], float] = monotonic,
) -> TrainerCrossings:
    """Find the minimal sets of trainers a route must cross.

    ``route_tiles(avoided)`` returns the locations of the cheapest route that avoids the trainers in ``avoided`` (and may cross all others), or
    ``None``; it raises ``SearchInconclusive`` when its own limit stopped it. ``hazards`` maps each trainer id to its sight-line locations.
    ``deadline_seconds`` bounds the whole analysis: past it no further search starts and the result is incomplete.
    """

    sight = {trainer: frozenset(tiles) for trainer, tiles in hazards.items()}
    started = clock()
    searches = 0
    seen: set = set()
    found: list[frozenset] = []
    exhausted = False

    def explore(avoided: frozenset, depth: int) -> None:
        nonlocal searches, exhausted
        if avoided in seen:
            return
        seen.add(avoided)
        if searches >= max_searches or (deadline_seconds is not None and clock() - started >= deadline_seconds):
            exhausted = True
            return
        searches += 1
        try:
            route = route_tiles(avoided)
        except SearchInconclusive:
            exhausted = True
            return
        if route is None:
            return
        route = frozenset(route)
        crossed = frozenset(trainer for trainer, tiles in sight.items() if tiles & route)
        found.append(crossed)
        if depth >= max_depth:
            if crossed:
                exhausted = True  # alternatives below this depth were not looked for
            return
        for trainer in sorted(crossed, key=str):
            explore(avoided | {trainer}, depth + 1)

    explore(frozenset(), 0)
    if not found:
        return TrainerCrossings((), frozenset(), complete=not exhausted, walled_off=True)
    options = _minimal(found)
    mandatory = frozenset.intersection(*options) if options else frozenset()
    return TrainerCrossings(options, mandatory, complete=not exhausted)


__all__ = ["DEFAULT_MAX_DEPTH", "DEFAULT_MAX_SEARCHES", "SearchInconclusive", "TrainerCrossings", "trainer_crossings"]
