"""Maps near a badge boss's gym that still hold undefeated trainers: fights to take before the boss.

Owner rule (2026-12-16): every reachable trainer is a fight to take when it is safe, for experience and money, and the badge boss comes after them. A boss
preparation already trains on the boss's own gym first (``resource_runtime._extra_trainer_map_pass``); this names the other maps worth the same pass: those
within ``hops`` map transitions of the gym (the city outside it and the routes beyond: in Kanto the Cerulean rival, Nugget Bridge and Routes 24/25 for
Misty). It only lists candidates. Reachability and safety stay where they were: a pass ends quietly when the map is unreachable or no trainer on it is rated
safe for the party as it stands, and is repeated only when the party changes.

The function is pure: the graph walk and the trainer test are passed in, so it is testable without an emulator.
"""

from __future__ import annotations

from collections import deque
from typing import Callable, Iterable

DEFAULT_HOPS = 3


def trainer_corridor_maps(
    graph,
    gym_maps: Iterable,
    *,
    has_undefeated_trainers: Callable[[object], bool],
    hops: int = DEFAULT_HOPS,
) -> tuple:
    """Maps within ``hops`` transitions of ``gym_maps`` (not the gym maps themselves) with an undefeated trainer, nearest first.

    Ties break in the order the graph lists its edges, which is stable for a given ROM.
    """

    gyms = tuple(gym_maps)
    seen = set(gyms)
    queue = deque((gym, 0) for gym in gyms)
    found: list = []
    while queue:
        current, depth = queue.popleft()
        if depth >= hops:
            continue
        for edge in graph.outgoing(current):
            destination = edge.destination_map
            if destination in seen:
                continue
            seen.add(destination)
            queue.append((destination, depth + 1))
            if has_undefeated_trainers(destination):
                found.append(destination)
    return tuple(found)
