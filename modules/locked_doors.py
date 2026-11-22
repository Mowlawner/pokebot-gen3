"""Doors the ROM refuses while a game variable holds a value, derived from the source and read live.

The static tile model cannot see a locked door. In Emerald's Petalburg Gym the trainer rooms hang off the entrance hall by door tiles;
each door's script reads ``goto_if_lt VAR_PETALBURG_GYM_STATE, 6, ..._DoorLocked`` and the locked branch only shows "the door appears
locked". The tiles and warps look walkable, so the money search called the gym's trainers reachable at the start of the game
(supervised run 42: 49 funding passes through the Poké Mart, each ranking Petalburg Gym trainers as ``reachable prepare``).

A refusal door is derived, not listed: a ``bg_event`` script whose first conditional jump leads to a script that can only talk
(``msgbox`` and the commands that frame one) and then ends. The tile is closed while that condition holds. The condition is read from
the live game (``scene_battles.LiveSceneReader``); an unreadable variable keeps the tile closed (unknown is never an open door).

The scan is revision-specific like the scene-battle artifact, and carries its game, source revision and scanner version.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

GAME = "pokeemerald"
SCANNER_VERSION = "emerald-locked-doors-1"
ARTIFACT = Path(__file__).resolve().parent / "data" / "emerald_locked_doors.json"

_CONDITIONAL = re.compile(r"^(goto|call)_if_(eq|ne|lt|le|gt|ge)$")
_OPERATORS = {"eq": "==", "ne": "!=", "lt": "<", "le": "<=", "gt": ">", "ge": ">="}
# What a refusal script may contain: it talks and ends. Anything that moves the player, starts a battle, or changes the world is not one.
_REFUSAL_COMMANDS = frozenset(
    {
        "msgbox", "message", "waitmessage", "waitbuttonpress", "closemessage", "release", "releaseall", "end", "lock", "lockall",
        "faceplayer", "playse", "delay", "return",
    }
)
_SCRATCH = ("VAR_0x", "VAR_TEMP_")


@dataclass(frozen=True, slots=True)
class LockedTile:
    """A tile whose script refuses while ``variable operator value`` holds."""

    game: str
    source_revision: str
    scanner_version: str
    map_const: str
    map_name: str
    x: int
    y: int
    script: str
    variable: str
    operator: str
    value: str
    refusal_script: str

    @property
    def map_id(self) -> tuple[int, int] | None:
        from modules.map_data import MapRSE

        member = MapRSE.__members__.get(self.map_const.removeprefix("MAP_"))
        return None if member is None else member.value


def _arguments(text: str) -> list[str]:
    return [part.strip() for part in text.split(",") if part.strip()]


def _is_refusal(label: str, scripts) -> bool:
    body = scripts.get(label)
    if not body:
        return False
    commands = [command for command, _text in body]
    return "msgbox" in commands and all(command in _REFUSAL_COMMANDS for command in commands)


def _locking_condition(script: str, scripts) -> tuple[str, str, str, str] | None:
    """``(variable, operator, value, refusal label)`` when ``script``'s first conditional jump leads to a refusal, else ``None``.

    Only the leading run of framing commands (``lockall``, ``faceplayer``...) may precede the jump: a script that does anything
    first is not a door guard but a scene.
    """

    for command, text in scripts.get(script, ()):
        if command in ("lock", "lockall", "faceplayer", "delay", "playse"):
            continue
        match = _CONDITIONAL.match(command)
        if match is None:
            return None
        parts = _arguments(text)
        if len(parts) < 3 or not parts[0].startswith("VAR_") or parts[0].startswith(_SCRATCH) or parts[0] == "VAR_RESULT":
            return None
        if not _is_refusal(parts[-1], scripts):
            return None
        return parts[0], _OPERATORS[match.group(2)], parts[1], parts[-1]
    return None


def derive_locked_tiles(source_root) -> tuple[LockedTile, ...]:
    """Every refusal door of a pret-style source tree, in a deterministic order."""

    from modules.nuzlocke.gate_discovery import _git_revision
    from modules.nuzlocke.scripted_battle_scan import _parse_scripts

    root = Path(source_root)
    revision = _git_revision(root)
    scripts = _parse_scripts(root)
    tiles: list[LockedTile] = []
    for map_json in sorted((root / "data" / "maps").glob("*/map.json")):
        try:
            data = json.loads(map_json.read_text())
        except ValueError:
            continue
        for event in data.get("bg_events") or ():
            script = event.get("script")
            if not script or script not in scripts:
                continue
            found = _locking_condition(script, scripts)
            if found is None:
                continue
            variable, operator, value, refusal = found
            tiles.append(
                LockedTile(
                    GAME, revision, SCANNER_VERSION, str(data.get("id", "")), str(data.get("name", map_json.parent.name)),
                    int(event["x"]), int(event["y"]), str(script), variable, operator, value, refusal,
                )
            )
    return tuple(sorted(tiles, key=lambda tile: (tile.map_const, tile.y, tile.x, tile.script)))


def locked_tiles_to_json(tiles: tuple[LockedTile, ...]) -> str:
    return json.dumps([asdict(tile) for tile in tiles], indent=1, sort_keys=True) + "\n"


def locked_tiles_from_json(text: str) -> tuple[LockedTile, ...]:
    return tuple(LockedTile(**raw) for raw in json.loads(text))


@lru_cache(maxsize=1)
def load_locked_tiles() -> tuple[LockedTile, ...]:
    """The checked-in derivation; empty (an unknown, not "no locked doors") when the artifact is missing."""

    try:
        return locked_tiles_from_json(ARTIFACT.read_text())
    except (OSError, ValueError, KeyError, TypeError):
        return ()


def tile_is_locked(tile: LockedTile, reader) -> bool:
    """Whether the refusal applies now. A variable that cannot be read keeps the door closed."""

    from modules.scene_battles import condition_holds

    holds = condition_holds((tile.variable, tile.operator, tile.value), reader)
    return holds is not False


def locked_tile_coordinates(map_id, reader=None, tiles: tuple[LockedTile, ...] | None = None) -> frozenset[tuple[int, int]]:
    """Tiles of ``map_id`` the ROM currently refuses, from the derivation and the live game."""

    from modules.scene_battles import LiveSceneReader

    reader = LiveSceneReader() if reader is None else reader
    wanted = tuple(map_id) if isinstance(map_id, (tuple, list)) else getattr(map_id, "value", map_id)
    candidates = load_locked_tiles() if tiles is None else tiles
    return frozenset(
        (tile.x, tile.y) for tile in candidates if tile.map_id == wanted and tile_is_locked(tile, reader)
    )


__all__ = [
    "ARTIFACT", "LockedTile", "derive_locked_tiles", "load_locked_tiles", "locked_tile_coordinates", "locked_tiles_from_json",
    "locked_tiles_to_json", "tile_is_locked",
]
