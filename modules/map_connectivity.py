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
    """``PortReachability`` backed by ROM map data (built lazily, one map at a time, cached).

    ``capabilities`` names field moves the player holds. Only ``"surf"`` changes the static model today: water tiles stop being
    walls and the elevation rule lets the avatar step onto them (the two are modelled separately in the tiles, so both must open).
    Cut trees, boulders and scripted blockers are not in the static tiles and stay as they are.
    """

    def __init__(self) -> None:
        self._worlds: dict[tuple, tuple | None] = {}
        self._distance_cache: dict[tuple, dict | None] = {}
        self._source_cache: dict[tuple, frozenset | None] = {}

    # -- static world per map ---------------------------------------------------------------------------------------------

    def _world(self, map_id: MapId, capabilities: frozenset = frozenset()):
        """``(NavigationWorld, {(entry, destination map): standable source tiles})`` for ``map_id``, or ``None``."""

        surf = "surf" in capabilities
        key = (map_id, surf)
        if key in self._worlds:
            return self._worlds[key]
        built = None
        try:
            from dataclasses import replace

            from modules.map_path import Direction
            from modules.navigation import NavigationWorld
            from modules.map import get_map_metadata
            from modules.overworld import (
                OverworldObservation,
                _static_map_observations,
                prewarm_static_map_observation,
                static_trainer_blocked_coordinates,
            )

            prewarm_static_map_observation(map_id)
            static = _static_map_observations[map_id]
            try:
                # Trainers stand on their tiles (defeated or not); only their sight lines are crossable in a fight.
                trainer_tiles = static_trainer_blocked_coordinates(map_id, get_map_metadata(map_id))
            except Exception:  # metadata unreadable: leave the map's own collision as it is
                trainer_tiles = frozenset()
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
                    static_blocked_coordinates=trainer_tiles,
                )
            )
            if surf:
                water = {
                    (map_id, tile.local_coordinates)
                    for tile in static.path_tiles
                    if str(getattr(tile, "tile_type", "")).endswith("Water") and "Waterfall" not in str(tile.tile_type)
                }
                opened = {
                    location: replace(tile, blocked=False) if location in water else tile
                    for location, tile in world.tiles.items()
                }
                world = replace(world, tiles=opened, surfing=True)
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
        self._worlds[key] = built
        return built

    # -- queries ---------------------------------------------------------------------------------------------------------

    def _distances(self, map_id: MapId, arrivals: tuple[Coordinate, ...], capabilities: frozenset) -> dict | None:
        """Walking steps from the nearest of ``arrivals`` to every tile of the map they can reach (``None``: cannot tell)."""

        key = (map_id, arrivals, "surf" in capabilities)
        if key in self._distance_cache:
            return self._distance_cache[key]
        built = self._world(map_id, capabilities)
        result = None
        if built is not None:
            world = built[0]
            starts = [
                (map_id, coordinate)
                for coordinate in arrivals
                if (map_id, coordinate) in world.tiles and not world.tiles[(map_id, coordinate)].blocked
            ]
            if starts:
                distances = {start: 0 for start in starts}
                queue = deque(starts)
                while queue:
                    here = queue.popleft()
                    for _direction, destination, is_transition in world.neighbors(here):
                        if is_transition or destination[0] != map_id or destination in distances:
                            continue
                        distances[destination] = distances[here] + 1
                        queue.append(destination)
                result = {coordinate: steps for (_map, coordinate), steps in distances.items()}
        self._distance_cache[key] = result
        return result

    def _edge_sources(self, map_id: MapId, edge: WorldEdge, capabilities: frozenset) -> frozenset | None:
        key = (map_id, edge, "surf" in capabilities)
        if key in self._source_cache:
            return self._source_cache[key]
        built = self._world(map_id, capabilities)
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

    def exit_distance(self, map_id: MapId, arrivals, edge: WorldEdge, capabilities: frozenset = frozenset()) -> int | None:
        """Steps from the nearest arrival to ``edge``'s nearest standable source tile; ``None`` when unknown or unreachable."""

        if arrivals is None:
            return None
        sources = self._edge_sources(map_id, edge, capabilities)
        distances = self._distances(map_id, tuple(arrivals), capabilities)
        if sources is None or distances is None:
            return None
        reachable = [distances[tile] for tile in sources if tile in distances]
        return min(reachable) if reachable else None

    def exit_reachable(self, map_id: MapId, arrivals, edge: WorldEdge, capabilities: frozenset = frozenset()) -> bool | None:
        if arrivals is None:
            return None
        sources = self._edge_sources(map_id, edge, capabilities)
        distances = self._distances(map_id, tuple(arrivals), capabilities)
        if sources is None or distances is None:
            return None
        return any(tile in distances for tile in sources)

    def arrival_distance(
        self, map_id: MapId, arrivals, coordinate: Coordinate, capabilities: frozenset = frozenset()
    ) -> int | None:
        """Steps to ``coordinate`` (or to a standable tile beside it, for an NPC or other interaction target), else ``None``."""

        if arrivals is None:
            return None
        distances = self._distances(map_id, tuple(arrivals), capabilities)
        built = self._world(map_id, capabilities)
        if distances is None or built is None:
            return None
        tile = built[0].tiles.get((map_id, coordinate))
        if tile is not None and not tile.blocked:
            return distances.get(coordinate)
        x, y = coordinate
        beside = [distances[n] + 1 for n in ((x, y - 1), (x + 1, y), (x, y + 1), (x - 1, y)) if n in distances]
        return min(beside) if beside else None

    def arrival_reaches(
        self, map_id: MapId, arrivals, coordinate: Coordinate, capabilities: frozenset = frozenset()
    ) -> bool | None:
        if arrivals is None:
            return None
        if self._distances(map_id, tuple(arrivals), capabilities) is None:
            return None
        return self.arrival_distance(map_id, arrivals, coordinate, capabilities) is not None
