"""Tile-level walkability and counterfactual reachability from a pret-style source tree, without the emulator.

The source-level requirement graph cannot say whether a scripted battle is unavoidable when the cut is inside a map
(Route 104's two halves are joined only through Petalburg Woods). This module reads the same tile data the game does:
``map.bin`` (metatile id, collision bits), the tilesets' ``metatile_attributes.bin`` (behavior), the map's warps,
connections and objects. It answers the counterfactual question the bot needs: block these trigger tiles; can the player
still get from here to there?

Approximations, all stated in results rather than hidden: ledges are modelled as one-way jumps; water and waterfalls
and impassable behaviors are blocked (no Surf); cuttable trees, breakable rocks and boulders are blocked (no HM);
other objects (people, items) are treated as passable; elevation is ignored; a connection is treated as reached on any
edge tile that overlaps the neighbouring map.
"""

from __future__ import annotations

import json
import re
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

NUM_METATILES_IN_PRIMARY = 512
_DIRECTIONS = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}
_HM_OBSTACLES = ("CUTTABLE_TREE", "BREAKABLE_ROCK", "PUSHABLE_BOULDER", "STRENGTH_BOULDER")
_BLOCKED_BEHAVIOR_WORDS = ("IMPASSABLE", "WATERFALL", "POND_WATER", "DEEP_WATER", "OCEAN_WATER")


@dataclass(slots=True)
class Grid:
    map_id: str
    width: int
    height: int
    blocked: set = field(default_factory=set)  # (x, y) tiles nobody can stand on
    jumps: dict = field(default_factory=dict)  # (x, y) -> direction name the ledge can be crossed in
    warps: list = field(default_factory=list)  # (x, y, dest_map, dest_warp_id)
    connections: list = field(default_factory=list)  # (direction, neighbour map id, offset)
    triggers: dict = field(default_factory=dict)  # (x, y) -> script label of coordinate events


def snake_case(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def behavior_names(root: Path) -> dict[int, str]:
    """Behavior id -> ``MB_*`` name, read from the enum in ``metatile_behaviors.h`` (explicit ``= n`` honoured)."""

    header = root / "include" / "constants" / "metatile_behaviors.h"
    names: dict[int, str] = {}
    if not header.exists():
        return names
    text = re.sub(r"//[^\n]*|/\*.*?\*/", "", header.read_text(), flags=re.S)
    body = re.search(r"enum\s*\{(.*?)\}", text, flags=re.S)
    value = 0
    for item in (body.group(1).split(",") if body else ()):
        match = re.match(r"\s*(MB_[A-Z0-9_]+)\s*(?:=\s*(0x[0-9A-Fa-f]+|\d+))?\s*$", item)
        if match:
            if match.group(2) is not None:
                value = int(match.group(2), 0)
            names[value] = match.group(1)
            value += 1
    return names


def _attributes(root: Path, tileset: str) -> list[int]:
    kind = "primary" if tileset == "gTileset_General" or tileset.lower().startswith("gtileset_general") else "secondary"
    folder = snake_case(tileset.replace("gTileset_", ""))
    path = root / "data" / "tilesets" / kind / folder / "metatile_attributes.bin"
    if not path.exists():
        return []
    data = path.read_bytes()
    return [int.from_bytes(data[index : index + 2], "little") & 0x00FF for index in range(0, len(data) - 1, 2)]


def load_grid(root: str | Path, map_name: str) -> Grid:
    root = Path(root)
    data = json.loads((root / "data" / "maps" / map_name / "map.json").read_text())
    layouts = {
        item["id"]: item for item in json.loads((root / "data" / "layouts" / "layouts.json").read_text())["layouts"]
    }
    layout = layouts[data["layout"]]
    width, height = layout["width"], layout["height"]
    blocks = (root / layout["blockdata_filepath"]).read_bytes()
    primary = _attributes(root, layout["primary_tileset"])
    secondary = _attributes(root, layout["secondary_tileset"])
    names = behavior_names(root)
    grid = Grid(data["id"], width, height)
    for index in range(width * height):
        entry = int.from_bytes(blocks[index * 2 : index * 2 + 2], "little")
        metatile, collision = entry & 0x03FF, (entry >> 10) & 0x3
        x, y = index % width, index // width
        if metatile < NUM_METATILES_IN_PRIMARY:
            table, local = primary, metatile
        else:
            table, local = secondary, metatile - NUM_METATILES_IN_PRIMARY
        behavior = names.get(table[local], "") if local < len(table) else ""
        if collision != 0 or any(word in behavior for word in _BLOCKED_BEHAVIOR_WORDS):
            grid.blocked.add((x, y))
        elif behavior.startswith("MB_JUMP_"):
            grid.jumps[(x, y)] = behavior.removeprefix("MB_JUMP_").lower()
    for event in data.get("object_events") or ():
        if any(word in str(event.get("graphics_id", "")) for word in _HM_OBSTACLES):
            grid.blocked.add((event["x"], event["y"]))
    grid.warps = [(w["x"], w["y"], w["dest_map"], int(w["dest_warp_id"])) for w in data.get("warp_events") or ()]
    grid.connections = [(c["direction"], c["map"], c.get("offset", 0)) for c in data.get("connections") or ()]
    grid.triggers = {(e["x"], e["y"]): e.get("script") for e in data.get("coord_events") or () if e.get("script")}
    return grid


@dataclass(slots=True)
class World:
    grids: dict[str, Grid]
    warp_arrivals: dict = field(default_factory=dict)  # (map, warp id) -> (x, y) of that warp in its own map

    @classmethod
    def from_grids(cls, grids: list[Grid]) -> "World":
        world = cls({grid.map_id: grid for grid in grids})
        for grid in grids:
            for index, (x, y, _dest, _id) in enumerate(grid.warps):
                world.warp_arrivals[(grid.map_id, index)] = (x, y)
        return world


def load_world(root: str | Path, map_names: list[str]) -> World:
    return World.from_grids([load_grid(root, name) for name in map_names])


def edge_tiles(world: World, map_id: str, direction: str, neighbour: str, offset: int) -> list[tuple[int, int]]:
    """Walkable tiles of ``map_id`` on its ``direction`` edge that overlap ``neighbour`` (connection offset applied)."""

    grid, other = world.grids[map_id], world.grids[neighbour]
    if direction in ("left", "right"):
        rows = range(max(0, offset), min(grid.height, offset + other.height))
        column = 0 if direction == "left" else grid.width - 1
        tiles = [(column, row) for row in rows]
    else:
        columns = range(max(0, offset), min(grid.width, offset + other.width))
        row = 0 if direction == "up" else grid.height - 1
        tiles = [(column, row) for column in columns]
    return [tile for tile in tiles if tile not in grid.blocked]


def reachable(
    world: World,
    starts: list[tuple[str, int, int]],
    goals: set[tuple[str, int, int]],
    *,
    blocked: frozenset = frozenset(),
    use_warps: bool = True,
) -> list[tuple[str, int, int]] | None:
    """Breadth-first search over (map, x, y); returns the path to the nearest goal, or None.

    ``blocked`` is a set of (map, x, y) tiles the player may not enter (the counterfactual).
    """

    previous: dict = {}
    queue: deque = deque()
    for start in starts:
        if start not in blocked and start not in previous:
            previous[start] = None
            queue.append(start)
    while queue:
        current = queue.popleft()
        if current in goals:
            path = []
            while current is not None:
                path.append(current)
                current = previous[current]
            return path[::-1]
        map_id, x, y = current
        grid = world.grids[map_id]
        candidates = []
        for direction, (dx, dy) in _DIRECTIONS.items():
            nx, ny = x + dx, y + dy
            if not (0 <= nx < grid.width and 0 <= ny < grid.height) or (nx, ny) in grid.blocked:
                continue
            ledge = grid.jumps.get((nx, ny))
            if ledge is not None:
                if ledge != direction:
                    continue
                nx, ny = nx + dx, ny + dy
                if not (0 <= nx < grid.width and 0 <= ny < grid.height) or (nx, ny) in grid.blocked:
                    continue
            candidates.append((map_id, nx, ny))
        if use_warps:
            for index, (wx, wy, dest_map, dest_id) in enumerate(grid.warps):
                if (wx, wy) == (x, y) and dest_map in world.grids:
                    arrival = world.warp_arrivals.get((dest_map, dest_id))
                    if arrival is not None:
                        candidates.append((dest_map, arrival[0], arrival[1]))
        for candidate in candidates:
            if candidate in blocked or candidate in previous:
                continue
            previous[candidate] = current
            queue.append(candidate)
    return None


__all__ = ["Grid", "World", "behavior_names", "edge_tiles", "load_grid", "load_world", "reachable", "snake_case"]
