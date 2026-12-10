"""List the scripted (non-object) trainer battles of a pret-style source tree, so promotion candidates are found, not remembered.

Ordinary trainers are already derived generically: the ROM's object events carry a trainer type, and campaign readiness
resolves their rosters from the ROM catalog. What is hand-listed today is the scripted story battles that start from a
coordinate event or a map script rather than from a trainer's sight line (the rival on Route 103, the Aqua Grunt in
Petalburg Woods, the Rusturf Tunnel grunt, gym leaders). This scanner finds every coordinate or background event whose
script, followed through ``call``/``goto``/``trainerbattle`` continuations up to a small depth, reaches a
``trainerbattle_*`` command, and reports the trainer, the flags and variables the scripts set (the completion evidence
candidates), and whether the repository's registry already covers it. It reports; it never promotes. AGENTS.md still
requires route impact, completion evidence and semantic confidence before a checkpoint may claim route ownership.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

_LABEL = re.compile(r"^([A-Za-z0-9_]+)::?\s*(?:@.*)?$")
_COMMAND = re.compile(r"^\s+([a-z_0-9]+)\b\s*(.*?)\s*(?:@.*)?$")
_FOLLOW = {
    "call",
    "goto",
    "call_if_set",
    "call_if_unset",
    "goto_if_set",
    "goto_if_unset",
    "call_if_eq",
    "call_if_ne",
    "goto_if_eq",
    "goto_if_ne",
    "goto_if_lt",
    "goto_if_ge",
    "goto_if_gt",
    "goto_if_le",
}
_SETTERS = {"setflag": 0, "setvar": 0, "addvar": 0}
MAX_DEPTH = 5
_SCRATCH = ("VAR_0x", "VAR_RESULT", "VAR_TEMP_")  # script scratch variables, never completion evidence


@dataclass(frozen=True, slots=True)
class ScriptedBattle:
    map_name: str
    map_id: str
    event: str  # "coord_event", "bg_event" or "object_event"
    entry_script: str
    trainers: tuple[str, ...]
    sets: tuple[str, ...]
    covered_by: str | None
    # Flags and variables the scripts test BEFORE the battle starts (a set "done" flag usually skips the fight), and
    # those they set AFTER it. A guard that is also set afterwards is the strongest static completion-evidence candidate.
    guards: tuple[str, ...] = ()
    sets_after_battle: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "map": self.map_id,
            "event": self.event,
            "script": self.entry_script,
            "trainers": list(self.trainers),
            "sets": list(self.sets),
            "covered_by": self.covered_by,
            "guards": list(self.guards),
            "sets_after_battle": list(self.sets_after_battle),
        }

    @property
    def completion_candidates(self) -> tuple[str, ...]:
        """Names tested before the battle and set after it: what the game flips to say this fight is done."""

        after = {entry.split(" ", 1)[1] for entry in self.sets_after_battle if " " in entry}
        return tuple(name for name in self.guards if name in after)


def _parse_scripts(root: Path) -> dict[str, tuple[tuple[str, str], ...]]:
    """label -> ((command, argument text), ...) for every ``*.inc`` under data/maps and data/scripts."""

    labels: dict[str, list[tuple[str, str]]] = {}
    paths = list((root / "data" / "maps").glob("*/scripts.inc")) + list((root / "data" / "scripts").glob("*.inc"))
    for path in sorted(paths):
        current = None
        for raw in path.read_text(errors="replace").splitlines():
            label = _LABEL.match(raw)
            if label:
                current = label.group(1)
                labels.setdefault(current, [])
                continue
            command = _COMMAND.match(raw)
            if command and current is not None:
                labels[current].append((command.group(1), command.group(2)))
    return {key: tuple(value) for key, value in labels.items()}


def _walk(label: str, scripts, seen: set, depth: int, found_trainers: list, sets: list, state=None) -> None:
    if depth > MAX_DEPTH or label in seen or label not in scripts:
        return
    seen.add(label)
    if state is None:
        state = {"battle": False, "guards": [], "after": []}
    for command, arguments in scripts[label]:
        parts = [part.strip() for part in arguments.split(",") if part.strip()]
        if command in _FOLLOW and parts and not state["battle"] and ("_if_" in command):
            guard = parts[0]
            if guard.startswith(("FLAG_", "VAR_")) and not guard.startswith(_SCRATCH):
                state["guards"].append(guard)
        if command.startswith("trainerbattle") and parts:
            state["battle"] = True
            trainer = parts[0] if command != "trainerbattle" else parts[1] if len(parts) > 1 else parts[0]
            if trainer.startswith("TRAINER_"):
                found_trainers.append(trainer)
            # Continuation scripts named by the battle command are followed too.
            for part in parts[1:]:
                if re.fullmatch(r"[A-Za-z0-9_]+", part) and part in scripts:
                    _walk(part, scripts, seen, depth + 1, found_trainers, sets, state)
        elif command in _SETTERS and parts:
            sets.append(f"{command} {parts[0]}")
            if state["battle"] and not parts[0].startswith(_SCRATCH):
                state["after"].append(f"{command} {parts[0]}")
        elif command == "case" and len(parts) >= 2:
            # ``switch VAR_X`` / ``case 0, Label``: the jump tables pret uses for per-starter and per-gender branches.
            if parts[-1] in scripts:
                _walk(parts[-1], scripts, seen, depth + 1, found_trainers, sets, state)
        elif command in _FOLLOW and parts:
            target = parts[-1]
            if target in scripts:
                _walk(target, scripts, seen, depth + 1, found_trainers, sets, state)


def scan(source_root: str | Path, known_checkpoints=()) -> tuple[ScriptedBattle, ...]:
    """Scan ``source_root`` and return the scripted battles, sorted by map id then script."""

    root = Path(source_root)
    scripts = _parse_scripts(root)
    known_by_script: dict[str, str] = {}
    for checkpoint in known_checkpoints:
        names = (getattr(checkpoint, "script_symbol", None), *getattr(checkpoint, "alternate_script_symbols", ()))
        for name in names:
            if name:
                known_by_script[name] = getattr(checkpoint, "checkpoint_id", str(checkpoint))
    results: list[ScriptedBattle] = []
    for map_json in sorted((root / "data" / "maps").glob("*/map.json")):
        try:
            data = json.loads(map_json.read_text())
        except ValueError:
            continue
        events = [("coord_event", event.get("script")) for event in data.get("coord_events") or ()]
        events += [
            ("bg_event", event.get("script"))
            for event in data.get("bg_events") or ()
            if event.get("type") == "sign" or event.get("script")
        ]
        # An object that fights but has no trainer type is a story battle started by interaction (the rival, a gym
        # leader, a Team Aqua grunt in a tunnel), not a sight-line trainer; sight-line trainers are derived generically.
        events += [
            ("object_event", event.get("script"))
            for event in data.get("object_events") or ()
            if event.get("trainer_type") in (None, "TRAINER_TYPE_NONE")
        ]
        for kind, entry in events:
            if not isinstance(entry, str) or entry not in scripts:
                continue
            trainers: list[str] = []
            sets: list[str] = []
            state = {"battle": False, "guards": [], "after": []}
            _walk(entry, scripts, set(), 0, trainers, sets, state)
            if trainers:
                results.append(
                    ScriptedBattle(
                        data.get("name", map_json.parent.name),
                        data.get("id", ""),
                        kind,
                        entry,
                        tuple(dict.fromkeys(trainers)),
                        tuple(dict.fromkeys(sets)),
                        known_by_script.get(entry),
                        tuple(dict.fromkeys(state["guards"])),
                        tuple(dict.fromkeys(state["after"])),
                    )
                )
    return tuple(sorted(results, key=lambda item: (item.map_id, item.entry_script)))


def format_report(battles: tuple[ScriptedBattle, ...]) -> str:
    lines = [f"{len(battles)} scripted trainer battles"]
    uncovered = [item for item in battles if item.covered_by is None]
    lines.append(f"{len(battles) - len(uncovered)} covered by the registry, {len(uncovered)} not")
    for item in battles:
        mark = f"covered by {item.covered_by}" if item.covered_by else "NOT COVERED"
        lines.append(f"  {item.map_id:34s} {item.entry_script:58s} {','.join(item.trainers)} [{mark}]")
        if item.completion_candidates:
            lines.append(f"      likely done-switch: {', '.join(item.completion_candidates)}")
        if item.sets:
            lines.append(f"      sets: {', '.join(item.sets[:6])}")
    return "\n".join(lines)


__all__ = ["ScriptedBattle", "format_report", "scan"]
