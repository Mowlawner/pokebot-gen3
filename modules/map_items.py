"""Items the map hands out for free, derived from the game's scripts: ground items, hidden items and NPC gifts.

Three kinds, one source tree walk (the same pret-style trees the scene-battle scanner reads):

* ``ground``: an object event whose script reaches ``finditem ITEM_X``. The object's own flag hides it once taken.
* ``hidden``: a ``hidden_item`` background event. It carries its item, quantity and the flag set once picked up.
* ``gift``: any other object event whose script reaches ``additem``/``giveitem``/``giveitem_msg`` with a literal item. Its completion flag is
  the flag the script tests before giving (``goto_if_set FLAG_GOT_X, ...``) and sets afterwards. A gift with no such flag has *no*
  completion evidence, so it records ``flag=None`` and is never treated as available (AGENTS.md: unknown is not "open").

Every pickup keeps the conditions taken to reach the item (``VAR_X == 1``), whether a trainer battle sits on the way, and the source
revision it came from. The result is a checked-in artifact per game (``modules/data/<game>_map_items.json``) so the bot does not need the
source at run time; ``tests/test_map_items.py`` fails when an artifact is not what its source derives.

This module only records what the source says. Whether an item is worth a detour is decided elsewhere.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

from modules.scene_battles import EMERALD, FIRERED, _CONDITIONAL, SceneReader, condition_holds, detect_game

_DATA = Path(__file__).resolve().parent / "data"
SCANNER_VERSION = "map-items-2"
ARTIFACTS = {EMERALD: "emerald_map_items.json", FIRERED: "firered_map_items.json"}
_MAX_DEPTH = 6
_ITEM_COMMANDS = {"finditem": 0, "additem": 0, "giveitem": 0, "giveitem_msg": 1}
_QUANTITY_AT = {"finditem": 1, "additem": 1, "giveitem": 1, "giveitem_msg": 2}
_NEGATED = {"set": "unset", "unset": "set", "eq": "ne", "ne": "eq", "lt": "ge", "ge": "lt", "gt": "le", "le": "gt"}
_OPERATOR = {"eq": "==", "ne": "!=", "lt": "<", "le": "<=", "gt": ">", "ge": ">="}


def artifact_path(game: str) -> Path:
    return _DATA / ARTIFACTS[game]


@dataclass(frozen=True, slots=True)
class Pickup:
    game: str
    source_revision: str
    scanner_version: str
    map_const: str
    map_name: str
    kind: str  # "ground", "hidden" or "gift"
    item: str  # ITEM_* constant
    quantity: int
    x: int
    y: int
    script: str | None = None  # the interaction script (None for a hidden item)
    flag: str | None = None  # set once taken; None is "no completion evidence"
    local_number: int | None = None  # the object's local id as the ROM numbers it (from 1)
    conditions: tuple[tuple[str, str, str], ...] = ()
    needs_battle: bool = False  # a trainer battle is on the way to the item
    underfoot: bool = False  # hidden items only: picked up by standing on the tile, no interaction
    hidden_by: str | None = None  # a gift giver's own hide flag: the object is not on the map while it is set
    # Parallel to ``conditions``: for a ``VAR_RESULT`` condition, what the script had just asked ("bag_space:ITEM_X:N" after ``checkitemspace``,
    # "choice" after a yes/no box, "unknown" for any other producer); "" for every other condition. ``VAR_RESULT`` is script scratch, so the
    # condition itself says nothing about where its value came from.
    condition_sources: tuple[str, ...] = ()

    @property
    def pickup_id(self) -> str:
        return f"{self.map_const}:{self.kind}:{self.x},{self.y}:{self.item}"

    @property
    def map_id(self) -> tuple[int, int] | None:
        from modules.map_data import MapFRLG, MapRSE

        member = (MapFRLG if self.game == FIRERED else MapRSE).__members__.get(self.map_const.removeprefix("MAP_"))
        return None if member is None else member.value


def _arguments(text: str) -> list[str]:
    return [part.strip() for part in text.split(",") if part.strip()]


def _quantity(parts: list[str], index: int) -> int:
    try:
        return int(parts[index], 0) if len(parts) > index else 1
    except ValueError:
        return 1


def _condition(kind: str, parts: list[str], negate: bool):
    kind = _NEGATED[kind] if negate else kind
    subject = parts[0]
    if kind in ("set", "unset"):
        return (subject, kind, "")
    return (subject, _OPERATOR[kind], parts[1] if len(parts) > 2 else "")


# Commands that overwrite ``VAR_RESULT`` with something this scanner does not model.
_RESULT_WRITERS = frozenset(
    {
        "specialvar",
        "getpartysize",
        "checkitem",
        "checkmoney",
        "checkpartymove",
        "random",
        "multichoice",
        "multichoicedefault",
        "yesnobox",
        "getplayerxy",
        "checkcoins",
        "checkpokemon",
        "countpokemon",
        "getitemquantity",
    }
)


def _source_of(parts: list[str], state: dict) -> str:
    """The producer of the scratch value a conditional jump tests (``""`` when it tests a flag or an ordinary variable)."""

    return state.get("scratch", "unknown") if parts and parts[0] == "VAR_RESULT" else ""


def _walk_items(label, scripts, *, depth=0, seen=frozenset(), conditions=(), sources=(), state=None):
    """Yield ``(item, quantity, conditions, battle, command, sources)`` for every item the script can hand over.

    A conditional jump (``goto_if_set F, L``) takes the branch under ``(F, set)``, and the commands after it run under the negation, so a
    gift behind ``goto_if_set FLAG_GOT_X`` is recorded with ``(FLAG_GOT_X, unset)``, which names its completion flag.
    """

    if depth > _MAX_DEPTH or label in seen or label not in scripts:
        return
    seen = seen | {label}
    for command, text in scripts[label]:
        parts = _arguments(text)
        if command in _ITEM_COMMANDS and len(parts) > _ITEM_COMMANDS[command]:
            item = parts[_ITEM_COMMANDS[command]]
            if item.startswith("ITEM_"):
                yield item, _quantity(parts, _QUANTITY_AT[command]), conditions, state["battle"], command, sources
        elif command.startswith("trainerbattle"):
            state["battle"] = True
        elif command == "checkitemspace" and parts:
            state["scratch"] = f"bag_space:{parts[0]}:{_quantity(parts, 1)}"
        elif command == "msgbox" and parts and parts[-1] == "MSGBOX_YESNO":
            state["scratch"] = "choice"
        elif command in _RESULT_WRITERS:
            state["scratch"] = "unknown"
        elif command in ("goto", "call") and parts:
            yield from _walk_items(
                parts[0], scripts, depth=depth + 1, seen=seen, conditions=conditions, sources=sources, state=state
            )
            if command == "goto":
                return
        elif command in ("end", "return"):
            return
        else:
            match = _CONDITIONAL.match(command)
            if match and parts and match.group(2) in _NEGATED:
                kind = match.group(2)
                source = _source_of(parts, state)
                yield from _walk_items(
                    parts[-1],
                    scripts,
                    depth=depth + 1,
                    seen=seen,
                    conditions=conditions + (_condition(kind, parts, False),),
                    sources=sources + (source,),
                    state=dict(state),
                )
                conditions = conditions + (_condition(kind, parts, True),)
                sources = sources + (source,)


def _sets(label, scripts, *, depth=0, seen=frozenset()) -> list[str]:
    """Every flag the script sets, following jumps."""

    if depth > _MAX_DEPTH or label in seen or label not in scripts:
        return []
    seen = seen | {label}
    found: list[str] = []
    for command, text in scripts[label]:
        parts = _arguments(text)
        if command == "setflag" and parts:
            found.append(parts[0])
        elif (command in ("goto", "call") or _CONDITIONAL.match(command)) and parts:
            found.extend(_sets(parts[-1], scripts, depth=depth + 1, seen=seen))
    return found


def _completion_flag(conditions, sets: list[str], hide_flag: str | None) -> str | None:
    """The flag whose state says the item is already taken: a tested flag the script also sets, else the object's own hide flag."""

    for subject, operator, _value in conditions:
        if operator == "unset" and subject.startswith("FLAG_") and subject in sets:
            return subject
    return hide_flag


def derive_map_items(source_root, game: str | None = None) -> tuple[Pickup, ...]:
    game = game or detect_game(source_root)

    from modules.nuzlocke.gate_discovery import _git_revision
    from modules.nuzlocke.scripted_battle_scan import _parse_scripts

    root = Path(source_root)
    revision = _git_revision(root)
    scripts = _parse_scripts(root)
    found: list[Pickup] = []
    for map_json in sorted((root / "data" / "maps").glob("*/map.json")):
        try:
            data = json.loads(map_json.read_text())
        except ValueError:
            continue
        map_const = str(data.get("id", ""))
        map_name = str(data.get("name", map_json.parent.name))
        base = (game, revision, SCANNER_VERSION, map_const, map_name)
        for index, event in enumerate(data.get("object_events") or ()):
            script = event.get("script")
            if event.get("trainer_type") not in (None, "TRAINER_TYPE_NONE") or script not in scripts:
                continue
            hide = str(event.get("flag", "0"))
            hide_flag = None if hide in ("0", "0x0", "FLAG_NONE") else hide
            sets = _sets(script, scripts)
            seen_items: set = set()
            for item, quantity, conditions, battle, command, sources in _walk_items(
                script, scripts, state={"battle": False}
            ):
                if (item, conditions) in seen_items:
                    continue
                seen_items.add((item, conditions))
                kind = "ground" if command == "finditem" else "gift"
                flag = hide_flag if kind == "ground" else _completion_flag(conditions, sets, None)
                found.append(
                    Pickup(
                        *base,
                        kind,
                        item,
                        quantity,
                        int(event["x"]),
                        int(event["y"]),
                        script,
                        flag,
                        index + 1,
                        tuple(conditions),
                        battle,
                        hidden_by=hide_flag if kind == "gift" else None,
                        condition_sources=tuple(sources),
                    )
                )
        for event in data.get("bg_events") or ():
            if event.get("type") == "hidden_item" and str(event.get("item", "")).startswith("ITEM_"):
                flag = event.get("flag")
                found.append(
                    Pickup(
                        *base,
                        "hidden",
                        event["item"],
                        int(event.get("quantity", 1)),
                        int(event["x"]),
                        int(event["y"]),
                        None,
                        None if flag in (None, "0", "FLAG_NONE") else flag,
                        underfoot=bool(event.get("underfoot")),
                    )
                )
    return tuple(sorted(found, key=lambda p: (p.map_const, p.kind, p.x, p.y, p.item, p.conditions)))


# -- live state ----------------------------------------------------------------------------------------------------------------------


def pickup_available(pickup: Pickup, reader: SceneReader) -> bool | None:
    """Whether the item can still be collected now. ``None`` is unknown (no completion flag, unreadable save); it is never "available"."""

    if pickup.flag is None:
        return None
    taken = reader.flag(pickup.flag)
    if taken is None:
        return None
    if taken:
        return False
    if pickup.hidden_by is not None:
        hidden = reader.flag(pickup.hidden_by)
        if hidden is None:
            return None
        if hidden:
            return False
    states = [holds for _condition_, _source_, holds in _condition_states(pickup, reader)]
    if any(state is False for state in states):
        return False
    return True if all(state is True for state in states) else None


def _condition_states(pickup: Pickup, reader: SceneReader):
    """``(condition, source, holds)`` for every condition except the completion flag's own; ``holds`` is ``None`` when it cannot be read."""

    for index, condition in enumerate(pickup.conditions):
        if condition[0] == pickup.flag:
            continue
        if condition[0] == "VAR_RESULT":
            source = pickup.condition_sources[index] if index < len(pickup.condition_sources) else "unknown"
            yield condition, source, _scratch_condition_holds(condition, source, reader)
        else:
            yield condition, "", condition_holds(condition, reader)


def _scratch_condition_holds(condition: tuple[str, str, str], source: str, reader: SceneReader) -> bool | None:
    """A ``VAR_RESULT`` condition, resolved from live state when the scanner recorded what produced the value.

    Only ``checkitemspace`` is resolvable (the bag says whether the gift fits). A yes/no answer or any other producer stays unknown, and the
    caller reports it: an unreadable condition is never a silent "no".
    """

    if not source.startswith("bag_space:"):
        return None
    _kind, item, quantity = source.split(":", 2)
    room = reader.bag_has_room(item, int(quantity))
    if room is None:
        return None
    _subject, operator, value = condition
    wanted = {"TRUE": 1, "FALSE": 0, "1": 1, "0": 0}.get(value)
    if wanted is None or operator not in ("==", "!="):
        return None
    return (int(room) == wanted) == (operator == "==")


def unresolved_conditions(pickup: Pickup, reader: SceneReader) -> tuple[str, ...]:
    """Why ``pickup_available`` cannot answer, one short phrase per unreadable condition (empty when every condition reads)."""

    if pickup.flag is None:
        return ("no completion flag",)
    reasons = []
    for condition, source, holds in _condition_states(pickup, reader):
        if holds is not None:
            continue
        subject = condition[0]
        if subject != "VAR_RESULT":
            reasons.append(f"{' '.join(part for part in condition if part)} is unreadable")
            continue
        if source.startswith("bag_space:"):
            reasons.append(f"bag space for {source.split(':')[1]} could not be read")
        elif source == "choice":
            reasons.append("depends on a yes/no answer in the script")
        else:
            reasons.append("depends on a script value the scanner does not model")
    return tuple(dict.fromkeys(reasons))


# -- artifact ------------------------------------------------------------------------------------------------------------------------


def map_items_to_json(items: tuple[Pickup, ...]) -> str:
    return json.dumps([asdict(item) for item in items], indent=1, sort_keys=True) + "\n"


def map_items_from_json(text: str) -> tuple[Pickup, ...]:
    out = []
    for raw in json.loads(text):
        raw["conditions"] = tuple(tuple(item) for item in raw["conditions"])
        raw["condition_sources"] = tuple(raw.get("condition_sources", ()))
        out.append(Pickup(**raw))
    return tuple(out)


@lru_cache(maxsize=4)
def _load(game: str) -> tuple[Pickup, ...]:
    try:
        return map_items_from_json(artifact_path(game).read_text())
    except (OSError, ValueError, KeyError, TypeError):
        return ()


def load_map_items(game: str | None = None) -> tuple[Pickup, ...]:
    """The checked-in derivation for ``game`` (default: the booted ROM's); empty (unknown, not "nothing to find") when missing."""

    from modules.scene_battles import active_game

    return _load(game or active_game())


__all__ = [
    "Pickup",
    "SCANNER_VERSION",
    "artifact_path",
    "derive_map_items",
    "load_map_items",
    "map_items_from_json",
    "map_items_to_json",
    "pickup_available",
]
