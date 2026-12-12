"""Static map-level routing built from the repository's ROM map metadata."""

from collections import deque
import heapq
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from typing import Mapping, Protocol

from modules.context import context
from modules.map import get_map_data
from modules.map_data import MapFRLG, MapRSE
from modules.stutter_trace import traced

MapId = tuple[int, int]
Coordinate = tuple[int, int]


@dataclass(frozen=True)
class WorldEdge:
    source_map: MapId
    destination_map: MapId
    kind: str
    source_coordinates: tuple[Coordinate, ...]
    destination_coordinates: tuple[Coordinate, ...]
    warp_index: int | None = None
    required_facing: object | None = None
    connection_direction: str | None = None
    # A conservative map-level estimate.  Callers that have better movement
    # information (for example a test graph or a cached map planner) can
    # supply it without changing the graph topology.
    # One transition is deliberately more expensive than a handful of local
    # inputs.  This keeps a direct goal advance ahead of a cheap exit, while
    # callers can provide measured estimates when they have them.
    estimated_cost: int = 10

    def __hash__(self) -> int:
        # The generated hash re-hashes every field on every dictionary operation, including coordinate tuples of up to 80 tiles (tuples do not
        # cache their hash), and the port-checked Dijkstra keys its states on edges. Caching the value made cold searches about three times
        # faster (400 routes out of Rustboro: 19.9 s to 6.3 s). The edge is frozen, so the value never changes.
        cached = self.__dict__.get("_hash")
        if cached is None:
            cached = hash(
                (
                    self.source_map,
                    self.destination_map,
                    self.kind,
                    self.source_coordinates,
                    self.destination_coordinates,
                    self.warp_index,
                    self.required_facing,
                    self.connection_direction,
                    self.estimated_cost,
                )
            )
            object.__setattr__(self, "_hash", cached)
        return cached


@dataclass(frozen=True)
class WorldRoute:
    maps: tuple[MapId, ...]
    edges: tuple[WorldEdge, ...]
    estimated_cost: int = 0
    # When a portal-aware planner specializes the route, retain the exact
    # executable transition chosen for each edge.  Static map-only callers
    # leave this empty and continue to use the topology-only route contract.
    selected_transitions: tuple[object, ...] = ()


class WorldNavigationError(RuntimeError):
    pass


class RouteNotReady(RuntimeError):
    """A port-checked route was asked for under ``defer_unready_routes`` and the background table that answers it is still being built.

    Not a ``WorldNavigationError``: this is not "no route", it is "no answer yet", and a caller must never read it as either an open or a closed way.
    """


_deferral = threading.local()


@contextmanager
def defer_unready_routes():
    """Inside the block a port-checked route whose background table is not ready raises ``RouteNotReady`` instead of searching on the calling thread.

    A frame-thread caller with something it can finish next refresh (pickup discovery priced hundreds of round trips synchronously, up to 4.5 s in a
    single frame) opts in; the table is built in the background and the answer is there on a later call.
    """

    previous = getattr(_deferral, "active", False)
    _deferral.active = True
    try:
        yield
    finally:
        _deferral.active = previous


class PlanningRoutePending(BaseException):
    """A campaign planning pass needs a port-checked route whose table is still being built on the route-table worker.

    The pass is abandoned whole and run again once the table is there: the controller idles (no input, no tactical step) in the meantime,
    so no decision is ever made on a partial answer. A ``BaseException`` on purpose: planning code that
    catches ``Exception`` (or ``RuntimeError``, which ``RouteNotReady`` is) to fall back to "cannot judge" must not turn "no answer yet"
    into an answer, or cache it as one.
    """


_planning = threading.local()

# ``"async"``: a planning pass whose route tables are not ready is held (``PlanningRoutePending``) until the worker has built them. ``"sync"``:
# the pass builds a missing table itself, on the calling thread. Both read every port-checked planning route from the same table, so they
# reach the same decisions; only when a decision is made can differ. Live runs switch to ``"async"`` at start-up (``modules/main.py``) unless
# ``POKEBOT_SYNC_PLANNING_ROUTES=1``; tests and anything that does not run the frame loop stay ``"sync"``.
PLANNING_ROUTE_MODE = "sync"


def planning_route_mode() -> str:
    return PLANNING_ROUTE_MODE


def set_planning_route_mode(mode: str) -> None:
    global PLANNING_ROUTE_MODE
    if mode not in ("async", "sync"):
        raise ValueError(f"unknown planning route mode {mode!r}")
    PLANNING_ROUTE_MODE = mode


@contextmanager
def planning_pass(mode: str | None = None):
    """A campaign planning pass: every port-checked route inside it is answered by the route table (built in the call when ``"sync"``,
    ``PlanningRoutePending`` while the worker builds it when ``"async"``). Nested passes keep the outermost mode."""

    previous = getattr(_planning, "mode", None)
    if previous is None:
        _planning.mode = mode or PLANNING_ROUTE_MODE
    try:
        yield
    finally:
        _planning.mode = previous


def planning_pass_mode() -> str | None:
    """The mode of the planning pass running on this thread, or ``None`` outside one."""

    return getattr(_planning, "mode", None)


def planning_tables_ready(source_map: MapId, from_coordinate: Coordinate | None, capability_sets) -> bool:
    """Whether the live graph's route tables from this tile are built for every capability set; missing ones are requested on the worker.

    ``True`` outside an ``"async"`` pass, for a graph without background tables, or for an unknown tile: there is then nothing to wait for.
    """

    if planning_pass_mode() != "async" or from_coordinate is None:
        return True
    graph = get_world_map_graph()
    if not graph.background_tables or graph.reachability is None:
        return True
    ready = True
    for capabilities in capability_sets:
        coordinate, capabilities = tuple(from_coordinate), frozenset(capabilities)
        if graph.table_for(
            source_map, coordinate, capabilities, request=True
        ) is None and not graph.planning_need_not_wait(source_map, coordinate, capabilities):
            ready = False
    return ready


class PortReachability(Protocol):
    """Answers whether a map's exit can be walked to from where the player arrives, inside that one map.

    A map is one node of the world graph, but a map such as Emerald's Route 104 is not one walking area: its north and south parts
    are joined only through Petalburg Woods. Implementations answer from the map's own tiles (the same walkability the local
    planner uses). ``None`` means "cannot tell"; the graph then keeps the edge, exactly as it did before this check existed.
    ``capabilities`` names field moves the player holds (``"surf"``): reachability is judged with them.
    """

    def exit_reachable(
        self,
        map_id: MapId,
        arrivals: tuple[Coordinate, ...] | None,
        edge: "WorldEdge",
        capabilities: frozenset = frozenset(),
    ) -> bool | None:
        """Whether ``edge``'s exit can be reached on foot from any of ``arrivals`` (``None`` arrivals: anywhere)."""

    def arrival_reaches(
        self,
        map_id: MapId,
        arrivals: tuple[Coordinate, ...] | None,
        coordinate: Coordinate,
        capabilities: frozenset = frozenset(),
    ) -> bool | None:
        """Whether ``coordinate`` (or a standable tile beside it) can be reached on foot from any of ``arrivals``."""

    def exit_distance(
        self,
        map_id: MapId,
        arrivals: tuple[Coordinate, ...] | None,
        edge: "WorldEdge",
        capabilities: frozenset = frozenset(),
    ) -> int | None:
        """Walking steps from the nearest arrival to ``edge``'s exit; ``None`` when unknown or unreachable."""

    def arrival_distance(
        self,
        map_id: MapId,
        arrivals: tuple[Coordinate, ...] | None,
        coordinate: Coordinate,
        capabilities: frozenset = frozenset(),
    ) -> int | None:
        """Walking steps from the nearest arrival to ``coordinate``; ``None`` when unknown or unreachable."""


@dataclass(frozen=True)
class WalkingCost:
    """What it takes to walk between two locations across maps, judged tile by tile.

    ``status`` is ``reachable`` (with the capabilities held), ``gated`` (reachable only with ``requires``, e.g. Surf),
    ``unreachable`` (not even then) or ``unknown`` (the tiles could not say; ``cost`` is then the old map-level estimate when there
    is one). ``cost`` is the exact walking steps plus each transition's constant for the route the port check chose.
    """

    status: str
    cost: int | None = None
    requires: frozenset = frozenset()
    route: "WorldRoute | None" = None


def route_with_edge_filter(graph: "WorldMapGraph", source_map: MapId, target_map: MapId, edge_allowed) -> WorldRoute:
    """Return a shortest map route using only edges accepted by ``edge_allowed``."""
    if source_map == target_map:
        return WorldRoute((source_map,), ())
    queue: list[tuple[int, int, MapId]] = [(0, 0, source_map)]
    distances: dict[MapId, int] = {source_map: 0}
    came_from: dict[MapId, tuple[MapId, WorldEdge] | None] = {source_map: None}
    order = 0
    while queue:
        distance, _, current = heapq.heappop(queue)
        if distance != distances[current]:
            continue
        if current == target_map:
            return WorldMapGraph._unroll(came_from, target_map, distance)
        for edge in graph.outgoing(current):
            if not edge_allowed(edge):
                continue
            next_distance = distance + max(1, edge.estimated_cost)
            if next_distance >= distances.get(edge.destination_map, float("inf")):
                continue
            distances[edge.destination_map] = next_distance
            came_from[edge.destination_map] = (current, edge)
            order += 1
            heapq.heappush(queue, (next_distance, order, edge.destination_map))
    raise WorldNavigationError(f"No filtered map route from {source_map!r} to {target_map!r}")


def _connection_coordinates(
    source_size: tuple[int, int],
    destination_size: tuple[int, int],
    direction: str,
    offset: int,
) -> tuple[tuple[Coordinate, Coordinate], ...]:
    """Return boundary coordinate pairs described by a MapConnection.

    MapConnection does not contain one singular warp coordinate.  Its
    direction/offset describe the overlapping boundary, so retain every
    geometrically valid pair and let local BFS choose a usable one.
    """
    source_width, source_height = source_size
    destination_width, destination_height = destination_size
    pairs: list[tuple[Coordinate, Coordinate]] = []
    if direction in ("North", "South"):
        first = max(0, offset)
        last = min(source_width, offset + destination_width)
        for source_x in range(first, last):
            destination_x = source_x - offset
            pairs.append(
                (
                    (source_x, 0 if direction == "North" else source_height - 1),
                    (destination_x, destination_height - 1 if direction == "North" else 0),
                )
            )
    elif direction in ("East", "West"):
        first = max(0, offset)
        last = min(source_height, offset + destination_height)
        for source_y in range(first, last):
            destination_y = source_y - offset
            pairs.append(
                (
                    (source_width - 1 if direction == "East" else 0, source_y),
                    (0 if direction == "East" else destination_width - 1, destination_y),
                )
            )
    return tuple(pairs)


def _warp_event_is_inert(source_map: MapId, warp) -> bool:
    """Whether a warp event can never be started by walking: on FireRed and LeafGreen a warp event on a plain tile does nothing.

    The games start a warp only from a door, ladder, escalator, cave, stair, arrow, pad or fall tile (``IsWarpMetatileBehavior`` and the directional checks in
    ``field_control_avatar.c``), and 239 of Kanto's warp events sit on plain tiles beside the real doorway. A route through one never completes: the player's house
    has one on its front mat, and the navigator walked onto it and waited. Other games keep every warp event (their data was never found to carry decoys).
    """

    if not getattr(getattr(context, "rom", None), "is_frlg", False):
        return False
    try:
        return get_map_data(source_map, warp.local_coordinates).tile_type == "Normal"
    except Exception:
        return False


class WorldMapGraph:
    # Pairs the port check may reject before the search gives up and keeps the last route (each rejection re-runs one small
    # search; real routes need one or two).
    _MAX_PORT_REJECTIONS = 32
    _ROUTE_FAILURE_LIMIT = 8192

    def __init__(self, edges: tuple[WorldEdge, ...] = (), reachability: PortReachability | None = None):
        self.edges = edges
        self.reachability = reachability
        self.unresolved_warps: tuple[
            tuple[MapId, int, str], ...
        ] = ()  # (source map, warp index, reason) of warps with no describable destination
        self._route_failures: dict = {}  # route arguments -> the message of the WorldNavigationError they raise
        self._port_tables: dict = (
            {}
        )  # (source, arrival tile, capabilities, reachability) -> the port-checked search from that source
        # ``True`` (the live graph): a table is built on a worker thread and the per-destination search answers until it is ready, so the frame
        # thread never waits for the walkability of the whole world. ``False`` (the default, and every test): the table is built in the call.
        self.background_tables = False
        self._table_executor = None
        self._table_pending: set = set()
        self._table_failed: set = set()  # tables whose build raised: a planning pass never waits for them
        self._table_waits: dict = {}  # table key -> when a planning pass first waited for it
        self._outgoing: dict[MapId, tuple[WorldEdge, ...]] = {}
        self._incoming: dict[MapId, tuple[WorldEdge, ...]] = {}
        for edge in edges:
            self._outgoing.setdefault(edge.source_map, ())
            self._outgoing[edge.source_map] += (edge,)
            self._incoming.setdefault(edge.destination_map, ())
            self._incoming[edge.destination_map] += (edge,)

    @classmethod
    def from_map_data(cls, maps: Mapping[MapId, object]) -> "WorldMapGraph":
        edges: list[WorldEdge] = []
        unresolved: list[tuple[MapId, int, str]] = []
        for source_map, map_data in maps.items():
            for warp_index, warp in enumerate(map_data.warps):
                if _warp_event_is_inert(source_map, warp):
                    continue
                try:
                    destination = warp.destination_location
                    destination_map = destination.map_group_and_number
                except (ValueError, IndexError, KeyError) as error:
                    # A warp whose destination the ROM does not describe (Ruby's Lilycove department store points at map (13, 23), which the shared
                    # map table has no entry for) is no edge: unknown is never an open route. It is kept for diagnostics, and one such warp must not
                    # stop the whole world graph from being built.
                    unresolved.append((source_map, warp_index, str(error)))
                    continue
                edges.append(
                    WorldEdge(
                        source_map=source_map,
                        destination_map=destination_map,
                        kind="warp",
                        source_coordinates=(warp.local_coordinates,),
                        destination_coordinates=(destination.local_position,),
                        warp_index=warp_index,
                    )
                )
            for connection in map_data.connections:
                destination_map = (connection.destination_map_group, connection.destination_map_number)
                destination_data = maps.get(destination_map)
                if destination_data is None:
                    continue
                pairs = _connection_coordinates(
                    map_data.map_size,
                    destination_data.map_size,
                    connection.direction,
                    connection.offset,
                )
                if not pairs:
                    continue
                edges.append(
                    WorldEdge(
                        source_map=source_map,
                        destination_map=destination_map,
                        kind="connection",
                        source_coordinates=tuple(source for source, _ in pairs),
                        destination_coordinates=tuple(destination for _, destination in pairs),
                        connection_direction=connection.direction,
                    )
                )
        graph = cls(tuple(edges))
        graph.unresolved_warps = tuple(unresolved)
        return graph

    def outgoing(self, map_id: MapId) -> tuple[WorldEdge, ...]:
        return self._outgoing.get(map_id, ())

    @lru_cache(maxsize=8192)
    @traced("world_map_costs_calculation")
    def map_costs(self, source_map: MapId) -> tuple[tuple[MapId, int], ...]:
        """Return static shortest-path costs from one map to every reachable map.

        Campaign planning often needs to compare one current map with many
        encounter maps. Calling :meth:`route` once per destination reruns the
        same Dijkstra search each time. This immutable distance table keeps
        the ROM/static graph as the source of routing avenues while avoiding
        that repeated work.
        """

        return self._costs(source_map, reverse=False)

    @lru_cache(maxsize=8192)
    @traced("world_map_reverse_costs_calculation")
    def map_costs_to(self, target_map: MapId) -> tuple[tuple[MapId, int], ...]:
        """Return static shortest-path costs from every map to ``target_map``."""

        return self._costs(target_map, reverse=True)

    @staticmethod
    def _manhattan(left: Coordinate, right: Coordinate) -> int:
        return abs(left[0] - right[0]) + abs(left[1] - right[1])

    @lru_cache(maxsize=16384)
    @traced("world_location_route_estimate")
    def estimate_location_cost(
        self,
        source: tuple[MapId, Coordinate],
        target: tuple[MapId, Coordinate],
    ) -> int | None:
        """Estimate tile work between two locations using the static graph.

        This is deliberately a cheap ranking heuristic, not a replacement for
        live collision-aware navigation.  It accounts for the walk from the
        current position to the chosen map exit, the walk from each map
        entrance to its next exit, and the final walk to the destination.
        Consequently a geographically nearby center behind a long dungeon is
        not ranked as though the dungeon were one free warp.
        """
        source_map, source_coordinate = source
        target_map, target_coordinate = target
        if source_map == target_map:
            return self._manhattan(source_coordinate, target_coordinate)
        try:
            route = self.route(source_map, target_map)
        except WorldNavigationError:
            return None
        frontier: dict[Coordinate, int] = {source_coordinate: 0}
        for edge in route.edges:
            pairs = tuple(zip(edge.source_coordinates, edge.destination_coordinates))
            if not pairs:
                return None
            next_frontier: dict[Coordinate, int] = {}
            for current, current_cost in frontier.items():
                for entry, destination in pairs:
                    candidate = current_cost + self._manhattan(current, entry) + 1
                    previous = next_frontier.get(destination)
                    if previous is None or candidate < previous:
                        next_frontier[destination] = candidate
            if not next_frontier:
                return None
            frontier = next_frontier
        return min(
            (cost + self._manhattan(coordinate, target_coordinate) for coordinate, cost in frontier.items()),
            default=None,
        )

    def _costs(self, source_map: MapId, *, reverse: bool) -> tuple[tuple[MapId, int], ...]:
        """Run one Dijkstra search over outgoing or reversed static edges."""

        queue: list[tuple[int, int, MapId]] = []
        order = 0
        distances: dict[MapId, int] = {source_map: 0}
        heapq.heappush(queue, (0, order, source_map))
        while queue:
            distance, _, current = heapq.heappop(queue)
            if distance != distances[current]:
                continue
            edges = self._incoming.get(current, ()) if reverse else self.outgoing(current)
            for edge in edges:
                edge_cost = max(1, edge.estimated_cost)
                next_map = edge.source_map if reverse else edge.destination_map
                next_distance = distance + edge_cost
                if next_distance >= distances.get(next_map, float("inf")):
                    continue
                distances[next_map] = next_distance
                order += 1
                heapq.heappush(queue, (next_distance, order, next_map))
        return tuple(sorted(distances.items()))

    def route(
        self,
        source_map: MapId,
        target_map: MapId,
        *,
        prefer_interior: bool = False,
        check_ports: bool = False,
        from_coordinate: Coordinate | None = None,
        to_coordinate: Coordinate | None = None,
        capabilities: frozenset = frozenset(),
    ) -> WorldRoute:
        """``_route`` with the starting tile replaced by a canonical tile of the walking area it is in, so the route cache is shared by every tile
        of that area (a port-checked route depends on the start only through what it can reach).

        Run 73 blocked the frame loop for 651 s (78% of all its stalls) recomputing identical routes for about 25 candidate encounter areas at
        every campaign refresh: the cache was keyed on the exact tile and the player moves. Providers without ``region_representative`` (test
        doubles) keep the exact tile.
        """

        capabilities = frozenset(capabilities)
        if check_ports and from_coordinate is not None and self.reachability is not None:
            representative = getattr(self.reachability, "region_representative", None)
            if callable(representative):
                try:
                    from_coordinate = representative(source_map, from_coordinate, capabilities)
                except Exception:  # an unreadable map keeps the exact tile
                    pass
        # ``lru_cache`` does not remember an exception, and most candidate areas have NO walkable route: every refresh redid those searches in
        # full (up to 32 rejection rounds each). A failure is as pure a function of the arguments as a route, so it is remembered too.
        failure_key = (
            source_map,
            target_map,
            prefer_interior,
            check_ports,
            from_coordinate,
            to_coordinate,
            capabilities,
            id(self.reachability),
        )
        failure = self._route_failures.get(failure_key)
        if failure is not None:
            raise WorldNavigationError(failure)
        if check_ports and not prefer_interior and self.reachability is not None and source_map != target_map:
            # One search from the source answers every destination (``_port_table``); the per-destination search below stays for the cases it
            # does not cover (a destination tile, an interior preference, the same map) and for the moments before a background table is ready.
            pass_mode = getattr(_planning, "mode", None)
            table_key = (source_map, from_coordinate, capabilities, id(self.reachability))
            if pass_mode is not None and table_key in self._table_failed:
                table = None  # a planning pass answers a table that cannot be built with the per-destination search
            elif pass_mode == "sync":
                # A synchronous planning pass reads the same table an asynchronous one waits for, built here when it is missing.
                table = self._port_tables.get(table_key)
                if table is None:
                    try:
                        table = self._build_port_table(table_key)
                    except Exception:  # as on the worker: the per-destination search answers this table's routes
                        self._table_failed.add(table_key)
                        table = None
            else:
                table = self._port_table(source_map, from_coordinate, capabilities)
            if table is not None:
                route = table.route_to(target_map, to_coordinate, self.reachability, capabilities)
                if route is None:
                    raise WorldNavigationError(f"No port-checked map route from {source_map!r} to {target_map!r}")
                return route
            if pass_mode == "async" and self.background_tables and table_key not in self._table_failed:
                now = time.monotonic()
                waited = now - self._table_waits.setdefault(table_key, now)
                if waited < self._PLANNING_HOLD_LIMIT_SECONDS:
                    raise PlanningRoutePending(f"the route table from {source_map!r} is still being built")
                # A worker that has not delivered in this long is not going to soon: build it here, as the synchronous pass does,
                # rather than hold the campaign indefinitely. The answer is the same table.
                table = self._port_tables.get(table_key) or self._build_port_table(table_key)
                route = table.route_to(target_map, to_coordinate, self.reachability, capabilities)
                if route is None:
                    raise WorldNavigationError(f"No port-checked map route from {source_map!r} to {target_map!r}")
                return route
            if getattr(_deferral, "active", False) and self.background_tables:
                raise RouteNotReady(f"the route table from {source_map!r} is still being built")
        misses_before = self._route.cache_info().misses
        started = time.perf_counter()
        try:
            route = self._route(
                source_map,
                target_map,
                prefer_interior=prefer_interior,
                check_ports=check_ports,
                from_coordinate=from_coordinate,
                to_coordinate=to_coordinate,
                capabilities=capabilities,
            )
        except WorldNavigationError as error:
            self._note_route_miss(misses_before, started, failure_key, failed=True)
            if len(self._route_failures) >= self._ROUTE_FAILURE_LIMIT:
                self._route_failures.clear()
            self._route_failures[failure_key] = str(error)
            raise
        self._note_route_miss(misses_before, started, failure_key, failed=False)
        return route

    _PORT_TABLE_LIMIT = 256
    _PLANNING_HOLD_LIMIT_SECONDS = 20.0

    def table_for(
        self, source_map: MapId, from_coordinate: Coordinate | None, capabilities: frozenset, *, request: bool = False
    ) -> "_PortTable | None":
        """The built route table for a route from this tile (its walking area's representative), or ``None``; ``request`` queues a missing one."""

        key = self._table_key(source_map, from_coordinate, capabilities)
        table = self._port_tables.get(key)
        if table is None and request:
            table = self._port_table(key[0], key[1], key[2])
        return table

    def _table_key(self, source_map: MapId, from_coordinate: Coordinate | None, capabilities: frozenset) -> tuple:
        """The route-table key ``route`` uses for a port-checked route from this tile: its walking area's representative tile."""

        capabilities = frozenset(capabilities)
        if from_coordinate is not None and self.reachability is not None:
            representative = getattr(self.reachability, "region_representative", None)
            if callable(representative):
                try:
                    from_coordinate = representative(source_map, from_coordinate, capabilities)
                except Exception:  # an unreadable map keeps the exact tile, as ``route`` does
                    pass
        return (source_map, from_coordinate, capabilities, id(self.reachability))

    def planning_need_not_wait(
        self, source_map: MapId, from_coordinate: Coordinate | None, capabilities: frozenset
    ) -> bool:
        """Whether a planning pass should stop waiting for this tile's table: its build failed, or the wait reached the hold limit (``route``
        then answers without it, as it would in a synchronous pass)."""

        key = self._table_key(source_map, from_coordinate, capabilities)
        if key in self._table_failed:
            return True
        now = time.monotonic()
        return now - self._table_waits.setdefault(key, now) >= self._PLANNING_HOLD_LIMIT_SECONDS

    def _port_table(
        self, source_map: MapId, from_coordinate: Coordinate | None, capabilities: frozenset
    ) -> "_PortTable | None":
        """The port-checked search from ``source_map``, built once and answering every destination (``None``: still being built).

        The per-destination search found a route, asked the port check about the edges on it, forbade a rejected pair and searched again; a
        sweep over a few hundred candidate areas (the encounter opportunities of every task refresh) ran that for each area, and most areas have
        no walkable route and so used every rejection round (and, past 32 rounds, returned a route that failed the check). This search asks the
        port check while it expands: a state is (map, edge it arrived by), so the tile it arrived on is known, and an edge whose exit cannot be
        walked to from there is simply not an edge of that state. One Dijkstra then holds the answer for every destination: on Ruby's graph a
        sweep of 6,465 destinations took 3.7 s against 174.9 s, with the same answer except where the old route failed the check (76).
        """

        key = (source_map, from_coordinate, capabilities, id(self.reachability))
        table = self._port_tables.get(key)
        if table is not None:
            return table
        if not self.background_tables:
            return self._build_port_table(key)
        if key not in self._table_pending:
            self._table_pending.add(key)
            try:
                if self._table_executor is None:
                    from concurrent.futures import ThreadPoolExecutor

                    self._table_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="nuzbot-routetable")
                self._table_executor.submit(self._build_port_table_quietly, key)
            except Exception:  # no worker: the per-destination search keeps answering
                self._table_pending.discard(key)
                self._table_failed.add(key)
        return None

    def _build_port_table_quietly(self, key: tuple) -> None:
        try:
            self._build_port_table(key)
        except Exception:  # a failed build leaves the per-destination search in charge
            self._table_failed.add(key)
        finally:
            self._table_pending.discard(key)

    def _build_port_table(self, key: tuple) -> "_PortTable":
        source_map, from_coordinate, capabilities, _reachability = key
        if len(self._port_tables) >= self._PORT_TABLE_LIMIT:
            self._port_tables.clear()
        started = time.perf_counter()
        table = _PortTable.build(self, source_map, from_coordinate, capabilities)
        self._port_tables[key] = table
        self._table_waits.pop(
            key, None
        )  # a later wait for this key (after the table cache is cleared) starts its own clock
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        if elapsed_ms >= 5.0:
            try:
                from modules.console import print_always

                print_always(
                    lambda: (
                        "WORLD_ROUTE_TABLE_BUILT: "
                        f"source={source_map!r} from={from_coordinate!r} capabilities={sorted(capabilities)!r} "
                        f"reachable_maps={len(table.best)} states={table.states} ms={elapsed_ms:.1f} "
                        f"thread={'worker' if self.background_tables else 'caller'}"
                    )
                )
            except Exception:  # a diagnostic never fails a route
                pass
        return table

    _ROUTE_MISS_LOG_LIMIT = 400

    def _note_route_miss(self, misses_before: int, started: float, key: tuple, *, failed: bool) -> None:
        """Log a route search the cache did not answer, with its key, so a repeating miss shows which part of the key keeps changing.

        Run 000557 showed bursts of route searches on the frame thread that a per-region cache should have absorbed after the first visit;
        which key field varied was not recorded. Capped per process, and silent for answers that came from the cache.
        """

        if self._route.cache_info().misses == misses_before:
            return
        self._route_miss_count = getattr(self, "_route_miss_count", 0) + 1
        if self._route_miss_count > self._ROUTE_MISS_LOG_LIMIT:
            return
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        if elapsed_ms < 5.0:
            return
        try:
            from modules.console import print_always

            source, target, interior, ports, origin, destination, capabilities, _reach = key
            print_always(
                lambda: (
                    "WORLD_ROUTE_CACHE_MISS: "
                    f"n={self._route_miss_count} source={source!r} target={target!r} from={origin!r} to={destination!r} "
                    f"ports={ports!r} interior={interior!r} capabilities={sorted(capabilities)!r} failed={failed!r} ms={elapsed_ms:.1f}"
                )
            )
        except Exception:  # a diagnostic never fails a route
            pass

    @lru_cache(maxsize=8192)
    @traced("world_map_route_calculation")
    def _route(
        self,
        source_map: MapId,
        target_map: MapId,
        *,
        prefer_interior: bool = False,
        check_ports: bool = False,
        from_coordinate: Coordinate | None = None,
        to_coordinate: Coordinate | None = None,
        capabilities: frozenset = frozenset(),
    ) -> WorldRoute:
        """Return the cheapest route, optionally preferring interior warps.

        The ordinary route remains a weighted shortest path.  Interaction
        targets may opt into a large boundary penalty so an all-warp route
        through a building (for example, first floor to second floor) beats
        an outdoor detour that only happens to be globally reachable.

        With ``check_ports`` the route must also be walkable inside every map it crosses: each exit has to be reachable from the
        tile where the previous edge arrives (``from_coordinate`` for the first map, ``to_coordinate`` for the last). A map that
        is not one walking area, like Route 104, otherwise lets the cheapest edge lead into a half with no road onward.
        """
        if check_ports and self.reachability is not None:
            return self._route_with_ports(
                source_map, target_map, prefer_interior, from_coordinate, to_coordinate, frozenset(capabilities)
            )
        if source_map == target_map:
            return WorldRoute((source_map,), ())
        # Dijkstra retains the old insertion-order behavior for equal-cost
        # edges, while allowing a longer warp sequence to win when its
        # estimated movement cost is lower.
        queue: list[tuple[int, int, MapId]] = []
        order = 0
        heapq.heappush(queue, (0, order, source_map))
        distances: dict[MapId, int] = {source_map: 0}
        came_from: dict[MapId, tuple[MapId, WorldEdge] | None] = {source_map: None}
        while queue:
            distance, _, current = heapq.heappop(queue)
            if distance != distances[current]:
                continue
            if current == target_map:
                return self._unroll(came_from, target_map, distance)
            for edge in self.outgoing(current):
                edge_cost = max(1, edge.estimated_cost)
                if prefer_interior and edge.kind == "connection":
                    edge_cost += 1_000_000
                next_distance = distance + edge_cost
                if next_distance >= distances.get(edge.destination_map, float("inf")):
                    continue
                distances[edge.destination_map] = next_distance
                came_from[edge.destination_map] = (current, edge)
                order += 1
                heapq.heappush(queue, (next_distance, order, edge.destination_map))
        raise WorldNavigationError(f"No map route from {source_map!r} to {target_map!r}")

    def map_gates(self, map_id: MapId, capabilities: frozenset = frozenset()) -> tuple[str, ...]:
        """Trainers that gate the walk across ``map_id`` between any road that enters it and any road that leaves it (cached).

        The same derivation as ``route_gates`` without a route: an encounter map or a current map is judged by its own ports.
        ``()`` when the provider cannot tell.
        """

        cache = self.__dict__.setdefault("_map_gate_cache", {})
        key = (map_id, frozenset(capabilities))
        if key in cache:
            return cache[key]
        gate_trainers = getattr(self.reachability, "gate_trainers", None)
        found: set[str] = set()
        if gate_trainers is not None:
            for edge_in in (edge for edge in self.edges if edge.destination_map == map_id):
                for edge_out in self.outgoing(map_id):
                    if edge_out.destination_map == edge_in.source_map:
                        continue
                    for trainer_id in (
                        gate_trainers(map_id, tuple(edge_in.destination_coordinates), edge_out, frozenset(capabilities))
                        or ()
                    ):
                        found.add(trainer_id.lstrip("~"))
        cache[key] = tuple(sorted(found))
        return cache[key]

    def route_gates(self, route: WorldRoute, capabilities: frozenset = frozenset()) -> tuple[tuple[MapId, str], ...]:
        """``(map, trainer id)`` for every trainer that gates the walk across an intermediate map of ``route``.

        Derived from the ROM's tiles and trainer templates (``PortReachability.gate_trainers``): the first map is where the player
        already stands and the last is the destination, so neither is crossed. A provider that cannot tell contributes nothing here;
        callers keep "unknown" separate from "open". An ``~`` prefix marks trainers that only gate together.
        """

        provider = self.reachability
        gate_trainers = getattr(provider, "gate_trainers", None)
        if gate_trainers is None:
            return ()
        gates: list[tuple[MapId, str]] = []
        for index in range(1, len(route.maps) - 1):
            arrivals = route.edges[index - 1].destination_coordinates
            found = gate_trainers(route.maps[index], tuple(arrivals), route.edges[index], frozenset(capabilities))
            gates.extend((route.maps[index], trainer_id) for trainer_id in (found or ()))
        return tuple(gates)

    def route_cost(
        self,
        route: WorldRoute,
        from_coordinate: Coordinate | None,
        to_coordinate: Coordinate | None,
        capabilities: frozenset = frozenset(),
    ) -> int | None:
        """Exact cost of walking ``route``: steps inside each map to its exit, plus each transition's constant.

        ``None`` when any leg is unknown (no start tile, or tiles that could not say). The route itself is whatever the search
        chose; this prices it, it does not search again.
        """

        if self.reachability is None or from_coordinate is None:
            return None
        arrivals: tuple | None = (from_coordinate,)
        total = 0
        for edge in route.edges:
            steps = self.reachability.exit_distance(edge.source_map, arrivals, edge, capabilities)
            if steps is None:
                return None
            total += steps + max(1, edge.estimated_cost)
            arrivals = edge.destination_coordinates
        if to_coordinate is not None:
            steps = self.reachability.arrival_distance(route.maps[-1], arrivals, to_coordinate, capabilities)
            if steps is None:
                return None
            total += steps
        return total

    def walking_cost(
        self,
        source: tuple[MapId, Coordinate],
        target: tuple[MapId, Coordinate],
        capabilities: frozenset = frozenset(),
    ) -> WalkingCost:
        """Reachability and exact cost between two locations, with the gate that would open it.

        Tries the capabilities held first, then with Surf added: a trainer behind water is ``gated`` (requires Surf), not merely
        unreachable, and a trainer in a part of a map with no road to the player is ``unreachable`` whatever is held.
        """

        capabilities = frozenset(capabilities)
        if self.reachability is None:
            return WalkingCost("unknown", self.estimate_location_cost(source, target))
        (source_map, from_coordinate), (target_map, to_coordinate) = source, target
        for tried, status in ((capabilities, "reachable"), (capabilities | {"surf"}, "gated")):
            if status == "gated" and tried == capabilities:
                break
            try:
                route = self.route(
                    source_map,
                    target_map,
                    check_ports=True,
                    from_coordinate=from_coordinate,
                    to_coordinate=to_coordinate,
                    capabilities=tried,
                )
            except WorldNavigationError:
                continue
            except RouteNotReady:
                return WalkingCost("pending")
            cost = self.route_cost(route, from_coordinate, to_coordinate, tried)
            if cost is None:
                return WalkingCost("unknown", self.estimate_location_cost(source, target), route=route)
            return WalkingCost(status, cost, tried - capabilities, route)
        return WalkingCost("unreachable")

    def _route_with_ports(
        self,
        source_map: MapId,
        target_map: MapId,
        prefer_interior: bool,
        from_coordinate: Coordinate | None,
        to_coordinate: Coordinate | None,
        capabilities: frozenset = frozenset(),
    ) -> WorldRoute:
        """Cheapest route whose consecutive edges are walkable inside each map (lazy constraint generation).

        Start from the plain shortest route, ask the reachability provider about only the (arrival, exit) pairs on that route, and
        forbid any pair it rejects, then search again. Only maps on candidate routes are ever examined, so the first query does
        not build connectivity for the whole world.
        """

        if source_map == target_map:
            # Same map: free unless the destination tile is in another part of it (Route 104's south part from its north
            # part), which has to be walked around through other maps.
            if from_coordinate is None or to_coordinate is None:
                return WorldRoute((source_map,), ())
            if (
                self.reachability.arrival_reaches(source_map, (from_coordinate,), to_coordinate, capabilities)
                is not False
            ):
                return WorldRoute((source_map,), ())
        forbidden_pairs: set[tuple[WorldEdge | None, WorldEdge]] = set()
        forbidden_ends: set[WorldEdge] = set()
        route = None
        for _ in range(self._MAX_PORT_REJECTIONS + 1):
            route = self._search_edge_states(source_map, target_map, prefer_interior, forbidden_pairs, forbidden_ends)
            violation = self._first_port_violation(route, target_map, from_coordinate, to_coordinate, capabilities)
            if violation is None:
                return route
            kind, previous_edge, edge = violation
            if kind == "pair":
                forbidden_pairs.add((previous_edge, edge))
            else:
                forbidden_ends.add(edge)
        # Out of rejection rounds: the last candidate FAILS the check. Returning it let a caller walk a route that is not one (east through Oldale to reach
        # Route 104), and an unknown route must never be read as an open one.
        raise WorldNavigationError(
            f"No port-checked map route from {source_map!r} to {target_map!r} within {self._MAX_PORT_REJECTIONS} rejections"
        )

    def _first_port_violation(
        self,
        route: WorldRoute,
        target_map: MapId,
        from_coordinate: Coordinate | None,
        to_coordinate: Coordinate | None,
        capabilities: frozenset = frozenset(),
    ):
        arrivals = (from_coordinate,) if from_coordinate is not None else None
        previous_edge: WorldEdge | None = None
        for edge in route.edges:
            if self.reachability.exit_reachable(edge.source_map, arrivals, edge, capabilities) is False:
                return ("pair", previous_edge, edge)
            arrivals = edge.destination_coordinates
            previous_edge = edge
        if to_coordinate is not None and previous_edge is not None:
            if self.reachability.arrival_reaches(target_map, arrivals, to_coordinate, capabilities) is False:
                return ("end", previous_edge, previous_edge)
        return None

    def _search_edge_states(
        self,
        source_map: MapId,
        target_map: MapId,
        prefer_interior: bool,
        forbidden_pairs: set,
        forbidden_ends: set,
    ) -> WorldRoute:
        """Dijkstra over (map, incoming edge) states so a forbidden (incoming, outgoing) pair removes only that pairing."""

        start = (source_map, None)
        queue: list[tuple[int, int, tuple]] = [(0, 0, start)]
        order = 0
        distances: dict[tuple, int] = {start: 0}
        came_from: dict[tuple, tuple | None] = {start: None}
        while queue:
            distance, _, state = heapq.heappop(queue)
            if distance != distances[state]:
                continue
            current, incoming = state
            if current == target_map and incoming is not None and incoming not in forbidden_ends:
                edges: list[WorldEdge] = []
                walker = state
                while came_from[walker] is not None:
                    previous_state = came_from[walker]
                    edges.append(walker[1])
                    walker = previous_state
                edges.reverse()
                return WorldRoute((source_map, *(edge.destination_map for edge in edges)), tuple(edges), distance)
            for edge in self.outgoing(current):
                if (incoming, edge) in forbidden_pairs:
                    continue
                edge_cost = max(1, edge.estimated_cost)
                if prefer_interior and edge.kind == "connection":
                    edge_cost += 1_000_000
                next_state = (edge.destination_map, edge)
                next_distance = distance + edge_cost
                if next_distance >= distances.get(next_state, float("inf")):
                    continue
                distances[next_state] = next_distance
                came_from[next_state] = state
                order += 1
                heapq.heappush(queue, (next_distance, order, next_state))
        raise WorldNavigationError(f"No port-checked map route from {source_map!r} to {target_map!r}")

    @staticmethod
    def _unroll(
        came_from: Mapping[MapId, tuple[MapId, WorldEdge] | None],
        destination: MapId,
        estimated_cost: int = 0,
    ) -> WorldRoute:
        maps = [destination]
        edges: list[WorldEdge] = []
        current = destination
        while came_from[current] is not None:
            previous, edge = came_from[current]
            maps.append(previous)
            edges.append(edge)
            current = previous
        maps.reverse()
        edges.reverse()
        return WorldRoute(tuple(maps), tuple(edges), estimated_cost)


class _PortTable:
    """Dijkstra over (map, incoming edge) states with the port check applied as edges are expanded (see ``WorldMapGraph._port_table``)."""

    __slots__ = ("source_map", "best", "came_from", "states", "_routes", "distances")

    def __init__(self, source_map: MapId):
        self.source_map = source_map
        self._routes: dict = {}
        self.distances: dict = {}
        self.best: dict[MapId, tuple[int, tuple]] = {}  # map -> (distance, the first state that reached it)
        self.came_from: dict[tuple, tuple | None] = {}
        self.states = 0

    @classmethod
    def build(
        cls, graph: "WorldMapGraph", source_map: MapId, from_coordinate: Coordinate | None, capabilities: frozenset
    ) -> "_PortTable":
        table = cls(source_map)
        reachability = graph.reachability
        start = (source_map, None)
        distances: dict[tuple, int] = table.distances
        distances[start] = 0
        came_from = table.came_from
        came_from[start] = None
        queue: list[tuple[int, int, tuple]] = [(0, 0, start)]
        order = 0
        while queue:
            distance, _, state = heapq.heappop(queue)
            if distance != distances[state]:
                continue
            table.states += 1
            current, incoming = state
            if incoming is not None and current not in table.best:
                table.best[current] = (distance, state)
            arrivals = (
                (from_coordinate,)
                if incoming is None and from_coordinate is not None
                else (None if incoming is None else incoming.destination_coordinates)
            )
            for edge in graph.outgoing(current):
                if reachability.exit_reachable(current, arrivals, edge, capabilities) is False:
                    continue
                next_state = (edge.destination_map, edge)
                next_distance = distance + max(1, edge.estimated_cost)
                if next_distance >= distances.get(next_state, float("inf")):
                    continue
                distances[next_state] = next_distance
                came_from[next_state] = state
                order += 1
                heapq.heappush(queue, (next_distance, order, next_state))
        return table

    def route_to(
        self, target_map: MapId, to_coordinate=None, reachability=None, capabilities: frozenset = frozenset()
    ) -> "WorldRoute | None":
        """The cheapest port-checked route to ``target_map``; with ``to_coordinate`` the arrival must also walk to that tile.

        A map can be entered by more than one edge (Route 104's south half from Petalburg, its north half out of the Woods), and which entry reaches a given tile is the
        whole question, so every state that stands on ``target_map`` is a candidate, cheapest first. The per-destination search used to settle this with
        rejection rounds and, after 32, to return its last candidate even though it failed the check: a route from Petalburg City to a Route 104 tile that went east
        through Oldale and Route 103, and from Route 103 one that went back west (the Oldale / Route 103 loop of runs 160059, 174845 and 211559).
        """

        key = (target_map, to_coordinate)
        route = self._routes.get(key)
        if route is not None:
            return route  # the same object each time, as the cached per-destination search returned
        if to_coordinate is None:
            found = self.best.get(target_map)
        else:
            found = None
            candidates = sorted(
                (
                    (distance, state)
                    for state, distance in self.distances.items()
                    if state[0] == target_map and state[1] is not None
                ),
                key=lambda item: item[0],
            )
            for distance, state in candidates:
                if (
                    reachability is None
                    or reachability.arrival_reaches(
                        target_map, state[1].destination_coordinates, to_coordinate, capabilities
                    )
                    is not False
                ):
                    found = (distance, state)
                    break
        if found is None:
            return None
        distance, state = found
        edges: list[WorldEdge] = []
        walker = state
        while self.came_from[walker] is not None:
            edges.append(walker[1])
            walker = self.came_from[walker]
        edges.reverse()
        route = WorldRoute((self.source_map, *(edge.destination_map for edge in edges)), tuple(edges), distance)
        self._routes[key] = route
        return route


_world_graph_cache: dict[str, WorldMapGraph] = {}


@traced("WorldMapGraph_lookup_or_construction")
def get_world_map_graph() -> WorldMapGraph:
    """Build/cache the static graph from the active ROM's map metadata."""
    game_key = context.rom.id
    if game_key not in _world_graph_cache:
        map_enum = MapRSE if context.rom.is_rse else MapFRLG
        maps = {
            map_address.value: get_map_data(map_address, (0, 0))
            for map_address in map_enum
            if not context.rom.is_rs or map_address.exists_on_rs
        }
        graph = WorldMapGraph.from_map_data(maps)
        from modules.map_connectivity import StaticPortReachability

        graph.reachability = StaticPortReachability()
        graph.background_tables = True
        _world_graph_cache[game_key] = graph
    return _world_graph_cache[game_key]
