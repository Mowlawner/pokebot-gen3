"""Walkability inside one map, for the world graph's port check (``WorldMapGraph.route(check_ports=True)``).

The world graph treats a map as one node. This module answers, from the map's own static tiles, whether an exit can be walked to
from where the player arrives. It uses the same ``NavigationWorld.neighbors`` the local planner searches with, so the graph cannot
claim a walk the planner would refuse; the price is that a gap in the static model (NPCs, counters, scripted blockers are not in
it) shows up as a gap here too.

Unknown stays unknown: a map whose static data cannot be built, an arrival tile that is not standable, or an exit with no
standable source tile all answer ``None`` and the graph keeps the edge (the behaviour before this check existed).
"""

from __future__ import annotations

from collections import deque

from modules.world_navigation import Coordinate, MapId, WorldEdge


class StaticPortReachability:
    """``PortReachability`` backed by ROM map data (built lazily, one map at a time, cached)."""

    def __init__(self) -> None:
        self._worlds: dict[MapId, tuple | None] = {}
        self._reach_cache: dict[tuple, frozenset | None] = {}
        self._source_cache: dict[tuple, frozenset | None] = {}

    # -- static world per map ---------------------------------------------------------------------------------------------

    def _world(self, map_id: MapId):
        """``(NavigationWorld, {(entry, destination map): standable source tiles})`` for ``map_id``, or ``None``."""

        if map_id in self._worlds:
            return self._worlds[map_id]
        built = None
        try:
            from modules.map_path import Direction
            from modules.navigation import NavigationWorld, transition_approach_position  # noqa: F401
            from modules.overworld import OverworldObservation, _static_map_observations, prewarm_static_map_observation

            prewarm_static_map_observation(map_id)
            static = _static_map_observations[map_id]
            world = NavigationWorld.from_overworld(
                OverworldObservation(
                    map_id=map_id,
                    player_coordinates=(0, 0),
                    facing=Direction.South,
                    controllable=True,
                    tiles=static.tiles,
                    warps=static.warps,
                    objects=(),
                    triggers=static.triggers,
                    transitions=static.transitions,
                )
            )
            sources: dict[tuple, set] = {}
            for tile, transitions in world._transitions_by_source.items():
                if tile[0] != map_id:
                    continue
                for transition in transitions:
                    if transition.destination is None:
                        continue
                    sources.setdefault((transition.entry[1], transition.destination[0]), set()).add(tile[1])
            built = (world, {key: frozenset(value) for key, value in sources.items()})
        except Exception:  # static data unavailable for this map (no ROM, unreadable metadata): stay unknown
            built = None
        self._worlds[map_id] = built
        return built

    # -- queries ---------------------------------------------------------------------------------------------------------

    def _reach(self, map_id: MapId, arrivals: tuple[Coordinate, ...]) -> frozenset | None:
        key = (map_id, arrivals)
        if key in self._reach_cache:
            return self._reach_cache[key]
        built = self._world(map_id)
        result = None
        if built is not None:
            world = built[0]
            starts = [
                (map_id, coordinate)
                for coordinate in arrivals
                if (map_id, coordinate) in world.tiles and not world.tiles[(map_id, coordinate)].blocked
            ]
            if starts:
                seen = set(starts)
                queue = deque(starts)
                while queue:
                    here = queue.popleft()
                    for _direction, destination, is_transition in world.neighbors(here):
                        if is_transition or destination[0] != map_id or destination in seen:
                            continue
                        seen.add(destination)
                        queue.append(destination)
                result = frozenset(coordinate for _map, coordinate in seen)
        self._reach_cache[key] = result
        return result

    def _edge_sources(self, map_id: MapId, edge: WorldEdge) -> frozenset | None:
        key = (map_id, edge)
        if key in self._source_cache:
            return self._source_cache[key]
        built = self._world(map_id)
        result = None
        if built is not None:
            world, by_entry = built
            tiles: set = set()
            for coordinate in edge.source_coordinates:
                found = by_entry.get((coordinate, edge.destination_map))
                if found:
                    tiles |= found
                elif (map_id, coordinate) in world.tiles and not world.tiles[(map_id, coordinate)].blocked:
                    tiles.add(coordinate)
            result = frozenset(tiles) or None
        self._source_cache[key] = result
        return result

    def exit_reachable(self, map_id: MapId, arrivals, edge: WorldEdge) -> bool | None:
        if arrivals is None:
            return None
        sources = self._edge_sources(map_id, edge)
        reach = self._reach(map_id, tuple(arrivals))
        if sources is None or reach is None:
            return None
        return bool(sources & reach)

    def arrival_reaches(self, map_id: MapId, arrivals, coordinate: Coordinate) -> bool | None:
        if arrivals is None:
            return None
        reach = self._reach(map_id, tuple(arrivals))
        built = self._world(map_id)
        if reach is None or built is None:
            return None
        tile = built[0].tiles.get((map_id, coordinate))
        if tile is None or tile.blocked:
            return None  # the destination tile itself may be an interaction target, not a standable tile
        return coordinate in reach
