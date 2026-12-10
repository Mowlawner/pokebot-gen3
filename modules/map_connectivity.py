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
        self._regions: dict[tuple, dict | None] = {}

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
                static_blocked_object_coordinates,
                static_trainer_blocked_coordinates,
            )

            prewarm_static_map_observation(map_id)
            static = _static_map_observations[map_id]
            try:
                # Trainers stand on their tiles (defeated or not); only their sight lines are crossable in a fight.
                metadata = get_map_metadata(map_id)
                # A Cut tree is an object the map's own collision does not show; live perception blocks it, so the derivation must too
                # (Petalburg Woods: with the trees at (19, 10) and (19, 11) invisible no trainer gated the north exit, live runs 37-39).
                trainer_tiles = static_trainer_blocked_coordinates(
                    map_id, metadata
                ) | static_blocked_object_coordinates(map_id, metadata)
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

    # -- regions ---------------------------------------------------------------------------------------------------------

    def _build_regions(self, map_id: MapId, capabilities: frozenset) -> dict | None:
        """``{tile: canonical tile}`` over the map's strongly connected walking areas (Tarjan), or ``None`` when the map is not readable.

        Two tiles of one strongly connected area reach exactly the same tiles (a ledge makes walking one-way, so plain connected components
        would not do), so every reachability answer measured from either is the same. Only tiles that can start a walk are mapped.
        """

        built = self._world(map_id, capabilities)
        if built is None:
            return None
        world = built[0]

        def can_start(location) -> bool:
            tile = world.tiles.get(location)
            return location[0] == map_id and tile is not None and not tile.blocked

        def successors(location) -> list:
            return [
                destination
                for _direction, destination, is_transition in world.neighbors(location)
                if not is_transition and destination[0] == map_id
            ]

        index: dict = {}
        low: dict = {}
        on_stack: set = set()
        stack: list = []
        regions: dict = {}
        counter = 0
        for root in [location for location in world.tiles if can_start(location)]:
            if root in index:
                continue
            index[root] = low[root] = counter
            counter += 1
            stack.append(root)
            on_stack.add(root)
            work = [(root, iter(successors(root)))]
            while work:
                node, pending = work[-1]
                descended = False
                for destination in pending:
                    if destination not in index:
                        index[destination] = low[destination] = counter
                        counter += 1
                        stack.append(destination)
                        on_stack.add(destination)
                        work.append((destination, iter(successors(destination))))
                        descended = True
                        break
                    if destination in on_stack:
                        low[node] = min(low[node], index[destination])
                if descended:
                    continue
                work.pop()
                if work:
                    parent = work[-1][0]
                    low[parent] = min(low[parent], low[node])
                if low[node] == index[node]:
                    members = []
                    while True:
                        member = stack.pop()
                        on_stack.discard(member)
                        members.append(member)
                        if member == node:
                            break
                    starts = [member for member in members if can_start(member)]
                    if starts:
                        representative = min(member[1] for member in starts)
                        for member in starts:
                            regions[member[1]] = representative
        return regions

    def region_representative(
        self, map_id: MapId, coordinate: Coordinate, capabilities: frozenset = frozenset()
    ) -> Coordinate:
        """A canonical tile of the walking area ``coordinate`` belongs to (``coordinate`` itself when the map or tile is not known).

        Every query here depends on a start tile only through what it can reach, so a cache keyed on this tile instead of the exact one gives
        identical answers and survives the player taking a step.
        """

        key = (map_id, "surf" in capabilities)
        if key not in self._regions:
            self._regions[key] = self._build_regions(map_id, capabilities)
        regions = self._regions[key]
        if regions is None:
            return coordinate
        return regions.get(coordinate, coordinate)

    # -- queries ---------------------------------------------------------------------------------------------------------

    def _adjacency(self, map_id: MapId, capabilities: frozenset) -> dict:
        """The per-(map, capabilities) cache of each tile's walkable same-map neighbours, shared by every walk over that map.

        Which tiles can be stepped to does not depend on where a walk starts, but ``world.neighbors`` (enum hashing, elevation rules) is the whole cost
        of a walk, and one route query walks the same map from many different arrival sets: the 9 s Viridian Forest freeze of the 2026-12-09 profile
        was a few dozen walks that each recomputed every tile's neighbours.
        """

        return self.__dict__.setdefault("_adjacency_cache", {}).setdefault((map_id, frozenset(capabilities)), {})

    @staticmethod
    def _same_map_neighbours(world, map_id: MapId, location) -> tuple:
        return tuple(
            destination
            for _direction, destination, is_transition in world.neighbors(location)
            if not is_transition and destination[0] == map_id
        )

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
                adjacency = self._adjacency(map_id, capabilities)
                while queue:
                    here = queue.popleft()
                    neighbours = adjacency.get(here)
                    if neighbours is None:
                        neighbours = adjacency[here] = self._same_map_neighbours(world, map_id, here)
                    for destination in neighbours:
                        if destination in distances:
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
            # When the executable transition catalog has any transition into this destination, it is the whole truth about where the map can be
            # left toward it. A connection edge lists every boundary tile of the overlap, but only those where the destination's arrival tile is
            # standable are transitions: Pallet Town's south shore is walkable at x=2..6, yet only the four water tiles at x=7..10 lead into
            # Route 21, so the walkable tiles read as exits and the port check passed a route the navigator could not walk (run 34/35,
            # Route 21 North). A destination the catalog does not mention keeps the tile fallback (no static data, nothing to contradict it).
            catalogued = any(destination == edge.destination_map for _entry, destination in by_entry)
            for coordinate in edge.source_coordinates:
                found = by_entry.get((coordinate, edge.destination_map))
                if found:
                    tiles |= found
                elif (
                    not catalogued
                    and (map_id, coordinate) in world.tiles
                    and not world.tiles[(map_id, coordinate)].blocked
                ):
                    tiles.add(coordinate)
            # An edge none of whose tiles is a way out has no exit here: an empty set (not reachable), where ``None`` would read as "cannot tell" and
            # let the route pass. Route 22's north edge is a connection to Route 23 on paper, but every tile of it is a wall; the only way on is
            # the gatehouse door. ``None`` stays for an edge the tile world knows nothing about.
            known = any((map_id, coordinate) in world.tiles for coordinate in edge.source_coordinates)
            result = frozenset(tiles) if (tiles or catalogued or known) else None
        self._source_cache[key] = result
        return result

    def exit_distance(
        self, map_id: MapId, arrivals, edge: WorldEdge, capabilities: frozenset = frozenset()
    ) -> int | None:
        """Steps from the nearest arrival to ``edge``'s nearest standable source tile; ``None`` when unknown or unreachable."""

        if arrivals is None:
            return None
        sources = self._edge_sources(map_id, edge, capabilities)
        distances = self._distances(map_id, tuple(arrivals), capabilities)
        if sources is None or distances is None:
            return None
        reachable = [distances[tile] for tile in sources if tile in distances]
        return min(reachable) if reachable else None

    def exit_reachable(
        self, map_id: MapId, arrivals, edge: WorldEdge, capabilities: frozenset = frozenset()
    ) -> bool | None:
        if arrivals is None:
            return None
        sources = self._edge_sources(map_id, edge, capabilities)
        distances = self._distances(map_id, tuple(arrivals), capabilities)
        if sources is None or distances is None:
            return None
        return any(tile in distances for tile in sources)

    # -- trainers as gates ---------------------------------------------------------------------------------------------------

    def _trainer_hazards(self, map_id: MapId) -> dict:
        """``{trainer affordance id: sight-line tiles}`` of the map's UNDEFEATED ROM trainer templates.

        The geometry (every template's sight line as if it were undefeated) is cached per map; who is defeated is NOT: it is read from the ROM's
        trainer flags on every call, so a trainer stops being a gate the moment it is beaten. (The cache used to hold the defeat state read at
        its first build, so ``route_gates`` kept reporting beaten trainers as gates for the rest of the process: the 2026-11-23 audit, run 52 listing
        Route 104's trainers as unavoidable minutes after the fights there.) A flag that cannot be read leaves the trainer a hazard.
        """

        cache = self.__dict__.setdefault("_hazard_cache", {})
        if map_id not in cache:
            geometry: dict = {}
            try:
                from dataclasses import replace

                from modules.map import get_map_metadata
                from modules.overworld import (
                    _static_map_observations,
                    prewarm_static_map_observation,
                    static_trainer_observations,
                    trainer_hazard_locations,
                )

                prewarm_static_map_observation(map_id)
                tiles = _static_map_observations[map_id].tiles
                metadata = get_map_metadata(map_id)
                templates = {
                    getattr(template, "local_id", None): template for template in getattr(metadata, "objects", ())
                }
                # Observed as undefeated so the geometry exists for every trainer; the live flag is applied below.
                trainers = tuple(
                    replace(trainer, trainer_defeated=False)
                    for trainer in static_trainer_observations(map_id, metadata, ())
                )
                for trainer in trainers:
                    hazards = frozenset(
                        location[1]
                        for location in trainer_hazard_locations(trainer, tiles, trainers)
                        if location[0] == map_id
                    )
                    geometry[trainer.trainer_id] = (hazards, templates.get(getattr(trainer, "local_id", None)))
            except Exception:  # static data unavailable: no gates can be derived for this map
                geometry = {}
            cache[map_id] = geometry
        result: dict = {}
        for trainer_id, (hazards, template) in cache[map_id].items():
            try:
                defeated = bool(template.is_trainer_defeated) if template is not None else False
            except Exception:  # an unreadable flag keeps the trainer a hazard
                defeated = False
            if not defeated:
                result[trainer_id] = hazards
        return result

    def _reachable_with_hazards_blocked(
        self, map_id: MapId, arrivals, edge: WorldEdge, capabilities, blocked: frozenset
    ) -> bool | None:
        """Whether ``edge``'s exit can be walked to from ``arrivals`` when the ``blocked`` tiles cannot be entered.

        The map's tiles are not copied (run 32: copying them per search made every campaign evaluation stall the frame thread for
        seconds); a blocked tile is simply never entered, which is what making it a wall did.
        """

        built = self._world(map_id, capabilities)
        sources = self._edge_sources(map_id, edge, capabilities)
        if built is None or sources is None:
            return None
        world = built[0]
        tiles = world.tiles
        starts = [
            (map_id, coordinate)
            for coordinate in arrivals
            if (map_id, coordinate) in tiles and not tiles[(map_id, coordinate)].blocked and coordinate not in blocked
        ]
        seen = set(starts)
        queue = deque(starts)
        # The walkable neighbours of a tile do not depend on which hazard tiles a search blocks (that is applied below), and the same map is searched many
        # times (every exit, with every trainer's sight line blocked in turn): ``world.neighbors`` was most of a 5 s derivation for one large route. Each
        # tile's same-map neighbours are worked out once per (map, capabilities), lazily.
        adjacency = self._adjacency(map_id, capabilities)
        while queue:
            here = queue.popleft()
            if here[1] in sources:
                return True
            neighbours = adjacency.get(here)
            if neighbours is None:
                neighbours = adjacency[here] = self._same_map_neighbours(world, map_id, here)
            for destination in neighbours:
                if destination in seen or destination[1] in blocked:
                    continue
                seen.add(destination)
                queue.append(destination)
        return False

    def gate_trainers(
        self, map_id: MapId, arrivals, edge: WorldEdge, capabilities: frozenset = frozenset()
    ) -> tuple[str, ...] | None:
        """Trainers whose sight line alone cuts the walk from ``arrivals`` to ``edge``'s exit (``()``: none; ``None``: cannot tell).

        The walk is possible with trainers as obstacles (their own tiles) and their sight lines crossable. A trainer is a gate when
        forbidding only its sight line makes the exit unreachable: every way on crosses it (Calvin on Route 102; Gina and Mia on
        Route 104's land strip are two gates in series). Several trainers that only block together, each avoidable alone, are not
        reported individually; that case returns the trainers that stand on the open walk, flagged by an ``~`` prefix.
        Derived from the ROM's tiles and trainer templates, with no list of trainers.
        """

        if arrivals is None:
            return None
        arrivals = tuple(arrivals)
        cache = self.__dict__.setdefault("_gate_cache", {})
        # Keyed by who is still undefeated: a beaten trainer changes the answer, so the cached gates of an earlier state must not be reused.
        key = (map_id, arrivals, edge, frozenset(capabilities), frozenset(self._trainer_hazards(map_id)))
        if key not in cache:
            cache[key] = self._derive_gate_trainers(map_id, arrivals, edge, capabilities)
        return cache[key]

    def _derive_gate_trainers(
        self, map_id: MapId, arrivals: tuple, edge: WorldEdge, capabilities: frozenset
    ) -> tuple[str, ...] | None:
        hazards = self._trainer_hazards(map_id)
        if not hazards:
            return ()
        open_walk = self._reachable_with_hazards_blocked(map_id, arrivals, edge, capabilities, frozenset())
        if open_walk is None:
            return None
        if not open_walk:
            return ()
        everyone = frozenset().union(*hazards.values())
        if self._reachable_with_hazards_blocked(map_id, arrivals, edge, capabilities, everyone):
            return ()
        singles = tuple(
            sorted(
                trainer_id
                for trainer_id, tiles in hazards.items()
                if tiles and not self._reachable_with_hazards_blocked(map_id, arrivals, edge, capabilities, tiles)
            )
        )
        if singles:
            return singles
        # Only together do they cut the way: report the ones whose sight lines the open walk would cross, marked as a joint gate.
        distances = self._distances(map_id, arrivals, capabilities) or {}
        on_walk = tuple(sorted(f"~{trainer_id}" for trainer_id, tiles in hazards.items() if tiles & set(distances)))
        return on_walk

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
