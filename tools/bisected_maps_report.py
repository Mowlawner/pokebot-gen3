"""List the maps whose ports (warps and connection endpoints) are not all mutually reachable on foot, offline.

Usage: PYTHONPATH=. python tools/bisected_maps_report.py [profile] [--json PATH]

A map is one node in the world graph, but a map such as Emerald's Route 104 (its north and south parts are joined only through
Petalburg Woods) is not one connected walking area. This boots the ROM without a save, builds each map's static navigation
tiles and, for every port, computes which other ports can be reached on foot inside that map (no warps, no connections taken).
It reports, per map, the groups of ports that reach each other both ways and any one-way pairs (ledges).

Status: exploratory. The counts are an upper bound, not a list of real bisections. Known gaps: the "Surf open" view does not
change the groups (water collision and the elevation rule are modelled separately in the static tiles, so opening one does not
open the other), static perception has no NPCs, counters or scripted blockers (Pokémon Center 2F link-room doors report as
separate groups), and Cut trees, boulders and ledges are not told apart from walls. Use it to look at one map (Route 104
splits as expected), not to count maps. A cause label per boundary tile is the missing piece.
Output is sorted by map id so it is stable across runs.
"""

from __future__ import annotations

import json
import sys
from collections import deque

from tools.profile_map_build import boot


def main() -> None:
    argv = sys.argv[1:]
    json_path = None
    if "--json" in argv:
        index = argv.index("--json")
        json_path = argv[index + 1]
        del argv[index : index + 2]
    positional = [a for a in argv if not a.startswith("--")]
    profile = positional[0] if positional else "diag_prep1_20261105"
    boot(profile)

    from modules.map_data import MapRSE
    from modules.map_path import Direction
    from modules.navigation import NavigationWorld, transition_approach_position
    from modules.overworld import OverworldObservation, _static_map_observations, prewarm_static_map_observation

    from dataclasses import replace

    def groups_for(world, map_id, ports):
        """Mutual-reachability groups of ``ports`` (standable source tiles), plus the count of one-way pairs."""

        def reach(start):
            seen = {start}
            queue = deque([start])
            while queue:
                here = queue.popleft()
                for _direction, destination, is_transition in world.neighbors(here):
                    if is_transition or destination[0] != map_id or destination in seen:
                        continue
                    seen.add(destination)
                    queue.append(destination)
            return seen

        order = sorted(ports)
        reachable = {port: reach(port) for port in order}
        groups: list[list] = []
        for port in order:
            for group in groups:
                if group[0] in reachable[port] and port in reachable[group[0]]:
                    group.append(port)
                    break
            else:
                groups.append([port])
        one_way = sum(1 for a in order for b in order if a != b and b in reachable[a] and a not in reachable[b])
        return groups, one_way

    rows = []
    for map_address in sorted(MapRSE, key=lambda m: tuple(m.value)):
        map_id = tuple(map_address.value)
        try:
            prewarm_static_map_observation(map_id)
            static = _static_map_observations[map_id]
            observation = OverworldObservation(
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
            walking = NavigationWorld.from_overworld(observation)
            # The "Surf open" view really opens water: ``neighbors`` ignores the avatar's surfing flag, so the water tiles
            # themselves are made walkable (``tile_type`` names them in the ROM's own words).
            water = {
                (map_id, tile.local_coordinates)
                for tile in static.path_tiles
                if str(getattr(tile, "tile_type", "")).endswith("Water") and "Waterfall" not in str(tile.tile_type)
            }
            opened = {
                location: replace(tile, blocked=False) if location in water else tile
                for location, tile in walking.tiles.items()
            }
            surfing = replace(walking, tiles=opened)
        except Exception as error:  # a map the static build cannot materialize is reported, never guessed at
            rows.append(
                {"map": map_id, "name": map_address.name, "status": "unavailable", "error": type(error).__name__}
            )
            continue

        # A port is a tile where some transition can actually be taken: the entry tile, an activation tile, or a
        # connection's approach tile. The world indexes exactly those sources.
        ports = {
            source
            for source in walking._transitions_by_source
            if source[0] == map_id
            and any(
                t.destination is not None and t.destination[0] != map_id for t in walking._transitions_by_source[source]
            )
        }
        if len(ports) < 2:
            rows.append(
                {
                    "map": map_id,
                    "name": map_address.name,
                    "status": "ok",
                    "ports": len(ports),
                    "groups": 1,
                    "groups_surfing": 1,
                }
            )
            continue
        walking_groups, one_way = groups_for(walking, map_id, ports)
        surfing_groups, _ = groups_for(surfing, map_id, ports)
        rows.append(
            {
                "map": map_id,
                "name": map_address.name,
                "status": "ok",
                "ports": len(ports),
                "groups": len(walking_groups),
                "groups_surfing": len(surfing_groups),
                "group_sizes": sorted((len(group) for group in walking_groups), reverse=True),
                "group_sizes_surfing": sorted((len(group) for group in surfing_groups), reverse=True),
                "one_way_pairs": one_way,
            }
        )

    land = [row for row in rows if row.get("groups_surfing", 1) > 1]
    surf_gated = [row for row in rows if row.get("groups", 1) > 1 and row.get("groups_surfing", 1) == 1]
    one_way_only = [row for row in rows if row.get("groups", 1) == 1 and row.get("one_way_pairs", 0)]
    unavailable = [row for row in rows if row["status"] == "unavailable"]
    print(
        f"maps={len(rows)} bisected_even_with_surf={len(land)} bisected_only_without_surf={len(surf_gated)} "
        f"one_way_only={len(one_way_only)} unavailable={len(unavailable)}"
    )
    for row in land:
        print(
            f"LAND_BISECTED {row['map']} {row['name']}: ports={row['ports']} groups={row['groups']}/{row['groups_surfing']} "
            f"sizes={row['group_sizes_surfing']} one_way_pairs={row['one_way_pairs']}"
        )
    for row in surf_gated:
        print(
            f"SURF_GATED   {row['map']} {row['name']}: ports={row['ports']} groups={row['groups']} sizes={row['group_sizes']}"
        )
    for row in one_way_only:
        print(f"ONE_WAY   {row['map']} {row['name']}: ports={row['ports']} one_way_pairs={row['one_way_pairs']}")
    for row in unavailable:
        print(f"UNAVAILABLE {row['map']} {row['name']}: {row['error']}")
    if json_path:
        with open(json_path, "w") as handle:
            json.dump(rows, handle, indent=1, sort_keys=True)


if __name__ == "__main__":
    main()
