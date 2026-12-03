"""Walkable areas: the connected regions of a map, the real nodes of overland navigation.

The world graph treats a whole map as one node, which says every entry tile of a map can reach every other tile. That is false
for Route 104 (its north and south halves meet only through the Petalburg Woods) and probably for others, and it has caused the same
failure six times: an exit chosen because it leads to the right *map*, a target on the far half, a map goal "satisfied" on the wrong half.

An area is a strongly connected component of the map's own step graph (warps excluded, one-way ledges respected): from any tile of an area
you can walk to every other tile of it, and to nowhere outside it except through a transition. Everything here is static geometry:
trainers, movable blockers and avoidance constraints stay with the exact search, which remains authoritative. Areas only say what is
possible at all, so they can be optimistic but never close a route that exists.

``strongly_connected_components`` is pure; ``compute_map_areas`` reads the static map build. Nothing here depends on the game.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Hashable, Iterable, Mapping


def strongly_connected_components(
    nodes: Iterable[Hashable], successors: Callable[[Hashable], Iterable[Hashable]]
) -> tuple[frozenset, ...]:
    """Tarjan's algorithm, iterative so a 3,000-tile map cannot hit the recursion limit.

    ``successors`` may return nodes outside ``nodes``; they are ignored. The result is deterministic for a deterministic
    ``successors`` and ``nodes`` order: components are returned sorted by size (largest first), then by their smallest node.
    """

    nodes = tuple(nodes)
    known = set(nodes)
    index_of: dict = {}
    lowlink: dict = {}
    on_stack: set = set()
    stack: list = []
    components: list[frozenset] = []
    counter = 0

    for root in nodes:
        if root in index_of:
            continue
        work = [(root, iter(tuple(successors(root))))]
        index_of[root] = lowlink[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        while work:
            node, children = work[-1]
            advanced = False
            for child in children:
                if child not in known:
                    continue
                if child not in index_of:
                    index_of[child] = lowlink[child] = counter
                    counter += 1
                    stack.append(child)
                    on_stack.add(child)
                    work.append((child, iter(tuple(successors(child)))))
                    advanced = True
                    break
                if child in on_stack:
                    lowlink[node] = min(lowlink[node], index_of[child])
            if advanced:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                lowlink[parent] = min(lowlink[parent], lowlink[node])
            if lowlink[node] == index_of[node]:
                component = set()
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.add(member)
                    if member == node:
                        break
                components.append(frozenset(component))
    return tuple(sorted(components, key=lambda component: (-len(component), min(component, key=repr))))


@dataclass(frozen=True)
class MapAreas:
    """The areas of one map. Area 0 is the largest."""

    map_id: object
    areas: tuple[frozenset, ...]
    area_of: Mapping[object, int]
    # Directed steps between areas of this map, ``(from_area, to_area)``: a one-way ledge, never a way back. Without a link in
    # either direction two areas are disconnected on this map and only another map can join them.
    links: frozenset = frozenset()

    def area_for(self, location) -> int | None:
        """The area index of a ``(map, (x, y))`` location, or None when it is not a walkable tile of this map."""

        return self.area_of.get(location)

    def reachable_from(self, area: int) -> frozenset:
        """Every area reachable from ``area`` on this map alone, including ``area`` itself (steps and one-way ledges)."""

        seen = {area}
        frontier = [area]
        while frontier:
            current = frontier.pop()
            for source, target in self.links:
                if source == current and target not in seen:
                    seen.add(target)
                    frontier.append(target)
        return frozenset(seen)


def areas_from_graph(map_id, tiles: Iterable, successors: Callable) -> MapAreas:
    """Build ``MapAreas`` from walkable tile locations and their directed step edges."""

    tiles = tuple(tiles)
    areas = strongly_connected_components(tiles, successors)
    area_of = {location: index for index, area in enumerate(areas) for location in area}
    links = set()
    for location in tiles:
        source = area_of[location]
        for destination in successors(location):
            target = area_of.get(destination)
            if target is not None and target != source:
                links.add((source, target))
    return MapAreas(map_id, areas, area_of, frozenset(links))


_cache: dict = {}


def compute_map_areas(map_id) -> MapAreas | None:
    """The areas of ``map_id`` from the ROM's static map build, or None when the map cannot be built.

    None is "unknown", never "one big area": callers must keep their existing behaviour for it.
    """

    if map_id in _cache:
        return _cache[map_id]
    try:
        from modules.map_path import Direction
        from modules.navigation import NavigationWorld
        from modules.overworld import OverworldObservation, _static_map_observations, prewarm_static_map_observation

        prewarm_static_map_observation(map_id)
        static = _static_map_observations[map_id]
        walkable = [tile.location for tile in static.tiles if not tile.blocked]
        if not walkable:
            return None
        start = walkable[0]
        world = NavigationWorld.from_overworld(
            OverworldObservation(
                map_id=map_id,
                player_coordinates=start[1],
                facing=Direction.South,
                controllable=True,
                tiles=static.tiles,
                warps=static.warps,
                objects=(),
                triggers=(),
                transitions=(),
                dynamic_blocked_coordinates=frozenset(),
                player_elevation=3,
                player_current_elevation=3,
            )
        )

        def successors(location):
            return [destination for _direction, destination, is_warp in world.neighbors(location) if not is_warp]

        result = areas_from_graph(map_id, walkable, successors)
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        return None
    _cache[map_id] = result
    return result
