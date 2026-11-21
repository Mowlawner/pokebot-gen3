"""Scene battles: trainer battles that start from a scripted scene rather than a trainer's sight line, derived from the game's scripts.

A trainer object with a sight line is already derived from the ROM (object events carry a trainer type). Some battles are started by a
script instead: the rival you meet on Route 103, the Aqua Grunt in Petalburg Woods, the Rusturf Tunnel grunt, gym leaders. They used to be
listed by hand in three places (the checkpoint registry, the trigger bindings and the starter/gender tables). This module derives them.

Derivation (``derive_scene_battles``, needs a pret-style source tree): every object, coordinate and background event whose script reaches a
``trainerbattle*`` command, following ``call``/``goto``/``switch``-``case`` jumps. For each reachable battle the conditions taken on the way
are kept (``player_gender == MALE``, ``VAR_STARTER_MON == 0``), so the variant that will actually run can be chosen from live values. Events
that reach the same trainers are one scene (the two Petalburg Woods coordinate events are one scene). The result is a checked-in artifact
(``modules/data/emerald_scene_battles.json``) with the game, source revision and scanner version of the tree it came from, so the bot does not
need the source at run time; ``tests/test_scene_battles.py`` fails when the artifact is not what the source derives.

Nothing here promotes a scene to a route owner (AGENTS.md: route impact, completion evidence and semantic confidence are all required).
It only records what the source says.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

SCANNER_VERSION = "emerald-scene-1"
GAME = "pokeemerald"
ARTIFACT = Path(__file__).resolve().parents[1] / "data" / "emerald_scene_battles.json"
TRAINER_FLAGS_START = 0x500  # a trainer's defeat flag is 0x500 + its trainer id (the same rule the object trainers use)
_MAX_DEPTH = 6
_JUMPS = ("call", "goto")
_CONDITIONAL = re.compile(r"^(goto|call)_if_(eq|ne|lt|le|gt|ge|set|unset|defeated|not_defeated)$")
_SCRATCH = ("VAR_0x", "VAR_TEMP_")
_OPPONENT = re.compile(r"^#define\s+(TRAINER_[A-Z0-9_]+)\s+(\d+)\s*$", re.M)


@dataclass(frozen=True, slots=True)
class BattleVariant:
    """One ``trainerbattle*`` the scene can reach, with the conditions taken to reach it."""

    trainer: str
    trainer_id: int | None
    conditions: tuple[tuple[str, str, str], ...] = ()

    @property
    def defeat_flag(self) -> int | None:
        return None if self.trainer_id is None else TRAINER_FLAGS_START + self.trainer_id


@dataclass(frozen=True, slots=True)
class SceneEvent:
    """How the game can start the scene: an object (hidden while ``hide_flag`` is set) or a coordinate tile (fires while var == value)."""

    kind: str  # "object", "coord" or "bg"
    ref: str
    script: str
    x: int | None = None
    y: int | None = None
    guard_variable: str | None = None
    guard_value: str | None = None
    hide_flag: str | None = None
    # An object's local id as the ROM numbers it (its position in the map's object list, from 1); ``None`` for other events.
    local_number: int | None = None


@dataclass(frozen=True, slots=True)
class SceneBattle:
    game: str
    source_revision: str
    scanner_version: str
    map_const: str
    map_name: str
    events: tuple[SceneEvent, ...]
    variants: tuple[BattleVariant, ...]
    guards: tuple[str, ...] = ()
    sets_after_battle: tuple[str, ...] = ()

    @property
    def scene_id(self) -> str:
        return f"{self.map_const}:{self.events[0].script}"

    @property
    def scripts(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(event.script for event in self.events))

    @property
    def map_id(self) -> tuple[int, int] | None:
        """The (group, number) of the map in this repository's tables; ``None`` when the map is not one of them."""

        from modules.map_data import MapRSE

        member = MapRSE.__members__.get(self.map_const.removeprefix("MAP_"))
        return None if member is None else member.value


def _trainer_ids(root: Path) -> dict[str, int]:
    path = root / "include" / "constants" / "opponents.h"
    return {name: int(value) for name, value in _OPPONENT.findall(path.read_text(errors="replace"))} if path.exists() else {}


def _arguments(text: str) -> list[str]:
    return [part.strip() for part in text.split(",") if part.strip()]


def _walk(label, scripts, ids, *, depth=0, seen=frozenset(), conditions=(), state=None):
    """Yield ``(trainer, conditions)`` for every battle reachable from ``label``; ``state`` collects guards and later setters."""

    if depth > _MAX_DEPTH or label in seen or label not in scripts:
        return
    seen = seen | {label}
    pending_special = None
    switch_variable = None
    for command, text in scripts[label]:
        parts = _arguments(text)
        if command == "checkplayergender":
            pending_special = "player_gender"
        elif command == "switch" and parts:
            switch_variable = parts[0]
        if command.startswith("trainerbattle") and parts:
            trainer = parts[1] if command == "trainerbattle" and len(parts) > 1 else parts[0]
            if trainer.startswith("TRAINER_"):
                state["battle"] = True
                yield trainer, conditions
            for target in parts[1:]:
                if re.fullmatch(r"[A-Za-z0-9_]+", target) and target in scripts:
                    yield from _walk(target, scripts, ids, depth=depth + 1, seen=seen, conditions=conditions, state=state)
        elif command in ("setflag", "setvar", "addvar") and parts and not parts[0].startswith(_SCRATCH):
            if state["battle"]:
                state["after"].append(f"{command} {parts[0]}")
        elif command == "case" and len(parts) >= 2 and switch_variable:
            condition = (switch_variable, "==", parts[0])
            yield from _walk(parts[-1], scripts, ids, depth=depth + 1, seen=seen, conditions=conditions + (condition,), state=state)
        elif command in _JUMPS and parts:
            yield from _walk(parts[0], scripts, ids, depth=depth + 1, seen=seen, conditions=conditions, state=state)
        elif _CONDITIONAL.match(command) and parts:
            kind = _CONDITIONAL.match(command).group(2)
            target = parts[-1]
            subject = parts[0]
            if kind in ("set", "unset", "defeated", "not_defeated"):
                condition = (subject, kind, "")
            else:
                subject = "player_gender" if subject == "VAR_RESULT" and pending_special == "player_gender" else subject
                condition = (subject, {"eq": "==", "ne": "!=", "lt": "<", "le": "<=", "gt": ">", "ge": ">="}[kind], parts[1] if len(parts) > 2 else "")
            if not state["battle"] and subject.startswith(("FLAG_", "VAR_")) and not subject.startswith(_SCRATCH):
                state["guards"].append(subject)
            yield from _walk(target, scripts, ids, depth=depth + 1, seen=seen, conditions=conditions + (condition,), state=state)


def derive_scene_battles(source_root) -> tuple[SceneBattle, ...]:
    """Derive every scene battle of a pret-style source tree, in a deterministic order."""

    from modules.nuzlocke.gate_discovery import _git_revision
    from modules.nuzlocke.scripted_battle_scan import _parse_scripts

    root = Path(source_root)
    revision = _git_revision(root)
    scripts = _parse_scripts(root)
    ids = _trainer_ids(root)
    scenes: list[SceneBattle] = []
    for map_json in sorted((root / "data" / "maps").glob("*/map.json")):
        try:
            data = json.loads(map_json.read_text())
        except ValueError:
            continue
        candidates: list[tuple[SceneEvent, list, dict]] = []

        def consider(event: SceneEvent):
            if event.script not in scripts:
                return
            state = {"battle": False, "guards": [], "after": []}
            found = list(_walk(event.script, scripts, ids, state=state))
            if found:
                candidates.append((event, found, state))

        for object_index, event in enumerate(data.get("object_events") or ()):
            if event.get("trainer_type") in (None, "TRAINER_TYPE_NONE"):
                flag = str(event.get("flag", "0"))
                consider(
                    SceneEvent(
                        "object", str(event.get("local_id", "")), str(event.get("script")), int(event["x"]), int(event["y"]),
                        hide_flag=None if flag in ("0", "0x0", "FLAG_NONE") else flag,
                        local_number=object_index + 1,
                    )
                )
        for index, event in enumerate(data.get("coord_events") or ()):
            consider(
                SceneEvent(
                    "coord", str(index), str(event.get("script")), int(event["x"]), int(event["y"]),
                    guard_variable=event.get("var"), guard_value=None if event.get("var_value") is None else str(event.get("var_value")),
                )
            )
        for index, event in enumerate(data.get("bg_events") or ()):
            if event.get("script"):
                consider(SceneEvent("bg", str(index), str(event.get("script")), int(event["x"]), int(event["y"])))
        grouped: dict[frozenset, list] = {}
        for event, found, state in candidates:
            grouped.setdefault(frozenset(trainer for trainer, _ in found), []).append((event, found, state))
        for _trainers, members in sorted(grouped.items(), key=lambda item: sorted(item[0])):
            variants: dict[tuple, BattleVariant] = {}
            guards: list[str] = []
            after: list[str] = []
            for _event, found, state in members:
                guards.extend(state["guards"])
                after.extend(state["after"])
                for trainer, conditions in found:
                    variants.setdefault((trainer, conditions), BattleVariant(trainer, ids.get(trainer), tuple(conditions)))
            scenes.append(
                SceneBattle(
                    GAME, revision, SCANNER_VERSION, str(data.get("id", "")), str(data.get("name", map_json.parent.name)),
                    tuple(event for event, _found, _state in members),
                    tuple(sorted(variants.values(), key=lambda v: (v.trainer, v.conditions))),
                    tuple(dict.fromkeys(guards)), tuple(dict.fromkeys(after)),
                )
            )
    return tuple(sorted(scenes, key=lambda scene: (scene.map_const, scene.events[0].script)))


# -- artifact ---------------------------------------------------------------------------------------------------------------------

def scene_battles_to_json(scenes: tuple[SceneBattle, ...]) -> str:
    return json.dumps([asdict(scene) for scene in scenes], indent=1, sort_keys=True) + "\n"


def scene_battles_from_json(text: str) -> tuple[SceneBattle, ...]:
    def variant(raw):
        return BattleVariant(raw["trainer"], raw["trainer_id"], tuple(tuple(item) for item in raw["conditions"]))

    scenes = []
    for raw in json.loads(text):
        scenes.append(
            SceneBattle(
                raw["game"], raw["source_revision"], raw["scanner_version"], raw["map_const"], raw["map_name"],
                tuple(SceneEvent(**event) for event in raw["events"]), tuple(variant(item) for item in raw["variants"]),
                tuple(raw["guards"]), tuple(raw["sets_after_battle"]),
            )
        )
    return tuple(scenes)


@lru_cache(maxsize=1)
def load_scene_battles() -> tuple[SceneBattle, ...]:
    """The checked-in derivation; empty (an unknown, not "no scenes") when the artifact is missing."""

    try:
        return scene_battles_from_json(ARTIFACT.read_text())
    except (OSError, ValueError, KeyError, TypeError):
        return ()


__all__ = [
    "ARTIFACT", "BattleVariant", "SceneBattle", "SceneEvent", "derive_scene_battles", "load_scene_battles",
    "scene_battles_from_json", "scene_battles_to_json",
]
