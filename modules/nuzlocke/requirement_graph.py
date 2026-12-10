"""A source-derived dependency graph from the game's start to a target script, with the battles on the way.

Mandatory is relative to a target: a battle is mandatory for T when every way of getting T includes it. This module
derives what it can from a pret-style source tree, deterministically and without the emulator:

* **Map graph.** Maps are nodes; ``connections`` and ``warp_events`` are edges. A map whose removal disconnects the
  start from the target is a *cut map* (every route crosses it).
* **Blockers.** A coordinate event guarded by ``var == value`` whose script only moves the player back (player movement,
  no ``setflag``/``setvar``, no battle) blocks a map while that variable holds that value (``PreventExit*``,
  ``BlockedPath``). Leaving the block needs a script that moves the variable on.
* **Scenes.** A coordinate event guarded the same way whose script sets state or starts a battle. Its activation needs
  ``var == value``.
* **Producers.** For each needed fact (a flag, or a variable leaving a value), the entry points whose scripts set it.
  Producers are followed recursively (their own activation guards become needs) with cycle protection.
* **Battles.** ``trainerbattle_*`` and ``dowildbattle`` reached from an entry (calls, gotos and ``case`` tables followed).

What it cannot see: tile geometry inside a map (for example, Route 104's two halves joined only through Petalburg
Woods), and branches decided by ``special`` results. Those need the bot's ROM-backed world (counterfactual routing),
so the report labels every battle with how it was established and never calls a geometry-dependent battle mandatory.
"""

from __future__ import annotations

import json
import re
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from .scripted_battle_scan import _COMMAND, _FOLLOW, _SCRATCH, _SETTERS, _parse_scripts

_PLAYER_IDS = ("LOCALID_PLAYER", "OBJ_EVENT_ID_PLAYER")
_MOVE_COMMANDS = {"applymovement", "applywaitmovement"}
MAX_DEPTH = 6


@dataclass(frozen=True, slots=True)
class Effects:
    sets: tuple[tuple[str, str, str | None], ...] = ()  # (command, name, value)
    battles: tuple[str, ...] = ()
    wild_battle: bool = False
    moves_player: bool = False

    @property
    def pushes_player_back(self) -> bool:
        return self.moves_player and not self.sets and not self.battles and not self.wild_battle


@dataclass(frozen=True, slots=True)
class Entry:
    map_id: str
    kind: str  # coord_event | object_event | bg_event
    script: str
    guard: tuple[str, str] | None  # (variable, value) the trigger needs
    effects: Effects

    @property
    def name(self) -> str:
        return f"{self.map_id}:{self.script}"


@dataclass(slots=True)
class SourceModel:
    entries: list[Entry] = field(default_factory=list)
    edges: dict[str, set[str]] = field(default_factory=dict)  # map -> maps reachable in one step
    map_ids: set[str] = field(default_factory=set)
    # map -> (destination map, destination warp id) for each of its warps; a building's door always returns to the
    # same warp, a pass-through map (Petalburg Woods) returns to two different ones.
    warp_targets: dict[str, list[tuple[str, str]]] = field(default_factory=dict)


def script_effects(label: str, scripts, *, _seen=None, _depth=0) -> Effects:
    seen = _seen if _seen is not None else set()
    if _depth > MAX_DEPTH or label in seen or label not in scripts:
        return Effects()
    seen.add(label)
    sets: list[tuple[str, str, str | None]] = []
    battles: list[str] = []
    wild = moves = False
    for command, arguments in scripts[label]:
        parts = [part.strip() for part in arguments.split(",") if part.strip()]
        if command.startswith("trainerbattle") and parts:
            trainer = parts[0] if command != "trainerbattle" else (parts[1] if len(parts) > 1 else parts[0])
            if trainer.startswith("TRAINER_"):
                battles.append(trainer)
            targets = [part for part in parts[1:] if part in scripts]
        elif command == "dowildbattle":
            wild = True
            targets = []
        elif command in _SETTERS and parts and not parts[0].startswith(_SCRATCH):
            sets.append((command, parts[0], parts[1] if len(parts) > 1 else None))
            targets = []
        elif command in _MOVE_COMMANDS and parts and parts[0] in _PLAYER_IDS:
            moves = True
            targets = []
        elif command == "case" and len(parts) >= 2:
            targets = [parts[-1]]
        elif command in _FOLLOW and parts:
            targets = [parts[-1]]
        else:
            targets = []
        for target in targets:
            nested = script_effects(target, scripts, _seen=seen, _depth=_depth + 1)
            sets.extend(nested.sets)
            battles.extend(nested.battles)
            wild = wild or nested.wild_battle
            moves = moves or nested.moves_player
    return Effects(tuple(dict.fromkeys(sets)), tuple(dict.fromkeys(battles)), wild, moves)


def load(source_root: str | Path) -> SourceModel:
    root = Path(source_root)
    scripts = _parse_scripts(root)
    model = SourceModel()
    for map_json in sorted((root / "data" / "maps").glob("*/map.json")):
        try:
            data = json.loads(map_json.read_text())
        except ValueError:
            continue
        map_id = data.get("id", "")
        model.map_ids.add(map_id)
        neighbours = model.edges.setdefault(map_id, set())
        for connection in data.get("connections") or ():
            if connection.get("map"):
                neighbours.add(connection["map"])
        for warp in data.get("warp_events") or ():
            if warp.get("dest_map"):
                neighbours.add(warp["dest_map"])
                model.warp_targets.setdefault(map_id, []).append((warp["dest_map"], str(warp.get("dest_warp_id"))))
        for event in data.get("coord_events") or ():
            script = event.get("script")
            if script in scripts:
                guard = (event["var"], str(event.get("var_value"))) if event.get("var") else None
                model.entries.append(Entry(map_id, "coord_event", script, guard, script_effects(script, scripts)))
        for event in data.get("object_events") or ():
            script = event.get("script")
            if script in scripts and event.get("trainer_type") in (None, "TRAINER_TYPE_NONE"):
                model.entries.append(Entry(map_id, "object_event", script, None, script_effects(script, scripts)))
        for event in data.get("bg_events") or ():
            script = event.get("script")
            if script in scripts:
                model.entries.append(Entry(map_id, "bg_event", script, None, script_effects(script, scripts)))
        # Map scripts (transition and frame handlers) run without any trigger tile; ``map_script_2 VAR, value, Label``
        # rows are frame scripts guarded by ``VAR == value`` (the Wally tutorial, the Pokédex handoff).
        for command, arguments in scripts.get(f"{data.get('name', '')}_MapScripts", ()):
            parts = [part.strip() for part in arguments.split(",") if part.strip()]
            if command == "map_script" and len(parts) >= 2 and parts[1] in scripts:
                table = scripts[parts[1]]
                if table and all(row[0] == "map_script_2" for row in table):
                    for _row, row_arguments in table:
                        row_parts = [part.strip() for part in row_arguments.split(",") if part.strip()]
                        if len(row_parts) == 3 and row_parts[2] in scripts:
                            model.entries.append(
                                Entry(
                                    map_id,
                                    "map_script",
                                    row_parts[2],
                                    (row_parts[0], row_parts[1]),
                                    script_effects(row_parts[2], scripts),
                                )
                            )
                else:
                    model.entries.append(Entry(map_id, "map_script", parts[1], None, script_effects(parts[1], scripts)))
    return model


def shortest_path(model: SourceModel, start: str, target: str) -> list[str] | None:
    previous = {start: None}
    queue = deque([start])
    while queue:
        current = queue.popleft()
        if current == target:
            path = []
            while current is not None:
                path.append(current)
                current = previous[current]
            return path[::-1]
        for neighbour in sorted(model.edges.get(current, ())):
            if neighbour not in previous:
                previous[neighbour] = current
                queue.append(neighbour)
    return None


def cut_maps(model: SourceModel, start: str, target: str) -> list[str]:
    """Maps (other than the endpoints) that every route from ``start`` to ``target`` crosses, in route order."""

    path = shortest_path(model, start, target) or []
    cuts = []
    for candidate in path[1:-1]:
        reduced = SourceModel(
            entries=[], edges={m: {n for n in ns if n != candidate} for m, ns in model.edges.items() if m != candidate}
        )
        if shortest_path(reduced, start, target) is None:
            cuts.append(candidate)
    return cuts


def detour_maps(model: SourceModel, path: list[str]) -> list[tuple[str, str]]:
    """Pass-through maps: entered by a warp from a route map and left by a different warp back onto the route.

    Petalburg Woods is the example (two warps onto Route 104). Whether the route must use one depends on tile geometry
    inside the route's own maps, which this source-level graph does not have, so they are reported as detours and never
    as cut maps. A building returns through the same warp it was entered by, so it is not a detour.
    """

    on_path = set(path)
    found = []
    for via in path:
        entered = {dest for dest, _id in model.warp_targets.get(via, ())}
        for detour in sorted(entered - on_path):
            returns = {warp_id for dest, warp_id in model.warp_targets.get(detour, ()) if dest in on_path}
            if len(returns) >= 2:
                found.append((via, detour))
    return found


def producers_of(model: SourceModel, variable: str, *, not_value: str | None = None, flag: bool = False) -> list[Entry]:
    found = []
    for entry in model.entries:
        for command, name, value in entry.effects.sets:
            if name != variable:
                continue
            if flag and command == "setflag":
                found.append(entry)
                break
            if not flag and command in {"setvar", "addvar"} and (command == "addvar" or value != not_value):
                found.append(entry)
                break
    return found


@dataclass(slots=True)
class Need:
    description: str
    entries: list[Entry] = field(default_factory=list)
    children: list["Need"] = field(default_factory=list)
    note: str = ""


def blockers_on(model: SourceModel, maps: list[str]) -> list[Entry]:
    return [
        entry
        for entry in model.entries
        if entry.map_id in maps and entry.kind == "coord_event" and entry.guard and entry.effects.pushes_player_back
    ]


def explain(model: SourceModel, start: str, target_map: str, target_script: str | None = None) -> list[str]:
    """A readable dependency report from ``start`` to ``target_map`` (and optionally a script that must run there)."""

    lines: list[str] = []
    path = shortest_path(model, start, target_map)
    if path is None:
        return [f"no map route from {start} to {target_map}"]
    cuts = cut_maps(model, start, target_map)
    lines.append("route (maps): " + " -> ".join(m.replace("MAP_", "") for m in path))
    lines.append(
        "maps every route crosses: " + (", ".join(m.replace("MAP_", "") for m in cuts) or "none beyond the endpoints")
    )
    detours = detour_maps(model, path)
    for via, detour in detours:
        lines.append(
            f"DETOUR (tile geometry decides whether it is required): {via.replace('MAP_', '')} <-> {detour.replace('MAP_', '')}"
        )
        for entry in model.entries:
            if entry.map_id == detour and entry.guard and (entry.effects.battles or entry.effects.wild_battle):
                lines.append(
                    f"    scene on the detour: {entry.script.split('EventScript_')[-1]} fires when {entry.guard[0]} == {entry.guard[1]}"
                    f" -> {', '.join(entry.effects.battles) or 'wild battle'}"
                )
    needs_seen: set = set()

    def need_state_not(variable: str, value: str, depth: int, indent: str) -> None:
        key = (variable, value)
        if key in needs_seen or depth > 5:
            lines.append(f"{indent}(already shown or too deep: {variable} must leave {value})")
            return
        needs_seen.add(key)
        producers = producers_of(model, variable, not_value=value)
        if not producers:
            lines.append(f"{indent}{variable} must leave {value}: NO PRODUCER FOUND in scripts")
            return
        for producer in producers[:4]:
            battle_note = f" [BATTLE {', '.join(producer.effects.battles)}]" if producer.effects.battles else ""
            wild_note = " [WILD BATTLE]" if producer.effects.wild_battle else ""
            lines.append(
                f"{indent}{variable} leaves {value} via {producer.name.replace('MAP_', '')}{battle_note}{wild_note}"
            )
            if producer.guard and producer.guard[0] != variable:
                lines.append(f"{indent}  that trigger needs {producer.guard[0]} == {producer.guard[1]}")
                need_state_not_guard(producer.guard, depth + 1, indent + "    ")

    def need_state_not_guard(guard, depth, indent):
        variable, value = guard
        producers = [
            e for e in model.entries if any(n == variable and v == value for c, n, v in e.effects.sets if c == "setvar")
        ]
        for producer in producers[:3]:
            battle_note = f" [BATTLE {', '.join(producer.effects.battles)}]" if producer.effects.battles else ""
            lines.append(f"{indent}{variable} becomes {value} via {producer.name.replace('MAP_', '')}{battle_note}")

    for blocker in blockers_on(model, path):
        variable, value = blocker.guard
        lines.append(
            f"BLOCKER on {blocker.map_id.replace('MAP_', '')}: {blocker.script.split('EventScript_')[-1]} while {variable} == {value}"
        )
        need_state_not(variable, value, 0, "    ")
    scenes = [
        entry
        for entry in model.entries
        if entry.map_id in path
        and entry.kind == "coord_event"
        and entry.guard
        and (entry.effects.battles or entry.effects.wild_battle)
        and not entry.effects.pushes_player_back
    ]
    for scene in scenes:
        which = "CUT MAP" if scene.map_id in cuts else "on the route's maps"
        lines.append(
            f"SCENE with a battle ({which}): {scene.name.replace('MAP_', '')} fires when {scene.guard[0]} == {scene.guard[1]}"
            f" -> {', '.join(scene.effects.battles) or 'wild battle'}; sets {', '.join(n for _c, n, _v in scene.effects.sets[:3])}"
        )
    if target_script:
        for entry in model.entries:
            if entry.script == target_script:
                lines.append(
                    f"TARGET {entry.name.replace('MAP_', '')}: battles {', '.join(entry.effects.battles) or 'none'}; "
                    f"sets {', '.join(n for _c, n, _v in entry.effects.sets[:4])}"
                )
    return lines


__all__ = [
    "detour_maps",
    "Effects",
    "Entry",
    "SourceModel",
    "blockers_on",
    "cut_maps",
    "explain",
    "load",
    "producers_of",
    "script_effects",
    "shortest_path",
]
