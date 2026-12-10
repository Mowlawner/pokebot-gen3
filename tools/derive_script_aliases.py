"""Derive the Ruby/Sapphire names of the Emerald event scripts the campaign code identifies by name.

Usage: python tools/derive_script_aliases.py --ruby-tree DIR_OF_POKERUBY [--emerald-tree DIR_OF_POKEEMERALD] [--profile _probe_ruby] [--write]

The campaign identifies scenes by the name of the ROM script behind an object, a coordinate trigger or a sign (``Route101_EventScript_BirchsBag``), and
some code matches a name by its suffix (``..._EventScript_WallClock``), so EVERY Emerald event script that has a Ruby counterpart is aliased, not only the
names the code quotes (the quoted ones are reported separately). Emerald's
pret decompilation names every one of them. Ruby's symbol table names a script only when pret's source did at the time it was built (otherwise a
synthetic ``<Map>_EventScript_<address>``), and the names differ between the games, so the identity has to be derived rather than looked up.

The method rests on the one thing the two games share, the map: for each Emerald script name the code quotes, find every event that uses it in pokeemerald's
``data/maps/*/map.json`` (map, kind, tile), look for an event of the same kind on the same tile of the same-named map in pokeruby's ``map.json``, read the script
pointer of that event from the Ruby ROM (the bot's own map reader), and take the name the Ruby symbol table gives that pointer. The result is a row per Emerald
name with its evidence (the map, the kind, the tile, both source labels and the ROM address); a name with no match, or with different Ruby scripts on different
maps, is reported as unresolved or as a set. Nothing is guessed: an event that does not line up on the same tile is not matched.

With ``--write`` the table is stored in ``modules/data/rs_script_aliases.json`` (with both source revisions and the ROM), which ``game_symbols`` reads.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from modules.local_settings import pret_source_tree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUTPUT = ROOT / "modules" / "data" / "rs_script_aliases.json"
KINDS = {"object_events": "object", "coord_events": "coord", "bg_events": "bg"}


def revision(tree: Path) -> str | None:
    result = subprocess.run(["git", "-C", str(tree), "rev-parse", "HEAD"], capture_output=True, text=True)
    return result.stdout.strip() or None


def load_events(tree: Path) -> dict[str, list[tuple[str, int, int, str, str | None]]]:
    """``{map name: [(kind, x, y, script label, graphics id or None)]}`` for every event with a named script in a pret tree's map JSON."""

    events: dict[str, list[tuple[str, int, int, str, str | None]]] = {}
    for path in sorted((tree / "data" / "maps").glob("*/map.json")):
        data = json.loads(path.read_text())
        name = data.get("name") or path.parent.name
        rows = []
        for field, kind in KINDS.items():
            for event in data.get(field, []) or []:
                script = event.get("script")
                if script and script != "0x0" and "x" in event and "y" in event:
                    rows.append((kind, int(event["x"]), int(event["y"]), script, event.get("graphics_id")))
        events[name] = rows
    return events


def emerald_uses(emerald: dict, labels: set[str]) -> dict[str, list[tuple[str, str, int, int, str | None]]]:
    """``{label: [(map name, kind, x, y, graphics id)]}`` for the wanted labels."""

    uses: dict[str, list[tuple[str, str, int, int, str | None]]] = {label: [] for label in labels}
    for map_name, rows in emerald.items():
        for kind, x, y, script, graphics in rows:
            if script in uses:
                uses[script].append((map_name, kind, x, y, graphics))
    return uses


def rom_script_symbol(map_name: str, kind: str, x: int, y: int) -> tuple[int, str] | None:
    """The script pointer and the Ruby symbol name of the event at a tile of a map, read from the loaded Ruby ROM; ``None`` when the ROM has no such event."""

    from modules.map import get_map_metadata
    from modules.map_data import MapRSE
    from modules.memory import get_symbol_name  # noqa: F401  (the symbol table is loaded with the ROM)

    try:
        member = MapRSE[_enum_name(map_name)]
    except KeyError:
        return None
    if not member.exists_on_rs:
        return None
    metadata = get_map_metadata(member.value)
    if kind == "object":
        candidates = [(t.local_coordinates, t.script_pointer) for t in metadata.objects]
    elif kind == "coord":
        candidates = [(e.local_coordinates, e.script_pointer) for e in metadata.coord_events]
    else:
        candidates = [
            (e.local_coordinates, e.script_pointer) for e in metadata.bg_events if getattr(e, "kind", "") == "Script"
        ]
    from modules.game import get_symbol_name as symbol_name

    for coordinates, pointer in candidates:
        if tuple(coordinates) == (x, y) and pointer:
            # The same spelling the map reader's ``script_symbol`` gives (the pretty name, else the hex pointer).
            return pointer, symbol_name(pointer, pretty_name=True) or hex(pointer)
    return None


def _enum_name(map_name: str) -> str:
    """``LittlerootTown_MaysHouse_2F`` to ``LITTLEROOT_TOWN_MAYS_HOUSE_2F`` (the shared ``MapRSE`` spelling)."""

    import re

    # Split only where a lower-case letter meets a capital: "2F" and "1F" stay whole, as in ``MapRSE``.
    return re.sub(r"(?<=[a-z])(?=[A-Z])", "_", map_name).upper()


LABEL = re.compile(r"^(\w+)::?(?:\s*@\s*([0-9A-Fa-f]{7}))?", re.MULTILINE)


def labels_with_addresses(tree: Path) -> dict[str, str | None]:
    """``{label: address hex without the leading 8 (six digits), or None}`` for every script label in a pret tree's ``data`` (pokeruby comments each with its address)."""

    labels: dict[str, str | None] = {}
    for path in sorted((tree / "data").rglob("*.inc")):
        for match in LABEL.finditer(path.read_text(errors="replace")):
            address = match.group(2)
            labels.setdefault(match.group(1), address[-6:].upper() if address else None)
    return labels


def symbols_by_address_suffix() -> dict[str, list[str]]:
    """``{six hex digits: [symbol names]}`` for the loaded symbol table's synthetic ``<Map>_EventScript_<hex>`` names (pretty spelling)."""

    from modules import game

    result: dict[str, list[str]] = {}
    for upper, (address, _length) in game._symbols.items():
        match = re.search(r"_([0-9A-F]{6})$", upper)
        if match:
            result.setdefault(match.group(1), []).append(game._reverse_symbols.get(address, (upper, upper, 0))[1])
    return result


def match_by_label_name(
    unresolved: set[str], emerald_labels: set[str], ruby_labels: dict[str, str | None]
) -> dict[str, dict]:
    """Aliases for Emerald labels the event matching could not place: a label of the SAME NAME in pokeruby, found in the symbol table by the address its source comments.

    This covers the scripts other scripts call (``..._EventScript_GiveStarterEvent``, ``..._EventScript_GoSeeRival``). Only an exact name match with one symbol at that
    address counts.
    """

    by_suffix = symbols_by_address_suffix()
    found: dict[str, dict] = {}
    for label in sorted(unresolved & emerald_labels):
        suffix = ruby_labels.get(label)
        if suffix is None:
            continue
        names = by_suffix.get(suffix, [])
        if len(names) == 1:
            found[label] = {
                "symbols": names,
                "evidence": [
                    {
                        "matched_by": "label",
                        "ruby_source_label": label,
                        "source_address": "0x8" + suffix,
                        "ruby_symbol": names[0],
                    }
                ],
            }
    return found


def derive(emerald_tree: Path, ruby_tree: Path, labels: set[str] | None = None) -> dict:
    emerald = load_events(emerald_tree)
    ruby = load_events(ruby_tree)
    if labels is None:
        labels = {row[3] for rows in emerald.values() for row in rows}
    aliases: dict[str, dict] = {}
    unresolved: dict[str, str] = {}
    for label, uses in emerald_uses(emerald, labels).items():
        if not uses:
            unresolved[label] = (
                "no event in pokeemerald's map JSON uses it (a map script or an event created by script)"
            )
            continue
        evidence = []
        for map_name, kind, x, y, graphics in uses:
            match_by = "tile"
            ruby_hits = [
                (rx, ry, script) for k, rx, ry, script, g in ruby.get(map_name, []) if (k, rx, ry) == (kind, x, y)
            ]
            if not ruby_hits and kind == "object" and graphics:
                # A different tile, but the same character: the one object with this graphics id on both maps (never when either map has several).
                same_emerald = [row for row in emerald.get(map_name, []) if row[0] == "object" and row[4] == graphics]
                same_ruby = [
                    (rx, ry, script)
                    for k, rx, ry, script, g in ruby.get(map_name, [])
                    if k == "object" and g == graphics
                ]
                if len(same_emerald) == 1 and len(same_ruby) == 1:
                    ruby_hits, match_by = same_ruby, "graphics"
            if not ruby_hits:
                continue
            rx, ry, ruby_label = ruby_hits[0]
            found = rom_script_symbol(map_name, kind, rx, ry)
            if found is None:
                continue
            pointer, symbol = found
            evidence.append(
                {
                    "map": map_name,
                    "kind": kind,
                    "emerald_tile": [x, y],
                    "ruby_tile": [rx, ry],
                    "matched_by": match_by,
                    "ruby_source_label": ruby_label,
                    "rom_pointer": hex(pointer),
                    "ruby_symbol": symbol,
                }
            )
        if not evidence:
            unresolved[label] = (
                f"{len(uses)} Emerald event(s), none with a same-kind event on the same tile of the same-named Ruby map"
            )
            continue
        aliases[label] = {"symbols": sorted({row["ruby_symbol"] for row in evidence}), "evidence": evidence}
    still = set(unresolved) | (set(labels_with_addresses(emerald_tree)) - set(aliases) - set(unresolved))
    aliases.update(
        match_by_label_name(still, set(labels_with_addresses(emerald_tree)), labels_with_addresses(ruby_tree))
    )
    for label in list(unresolved):
        if label in aliases:
            del unresolved[label]
    return {"aliases": aliases, "unresolved": unresolved}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ruby-tree", required=True)
    parser.add_argument("--emerald-tree", default=str(pret_source_tree("emerald")))
    parser.add_argument("--profile", default="_probe_ruby")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)

    from tools.profile_map_build import boot
    from tools.symbol_inventory import kind_of, quoted_symbols

    # Read the Ruby symbol table's own names: with the current aliases applied the derivation would record the Emerald names as the Ruby ones.
    from modules.game import set_script_aliases_enabled

    set_script_aliases_enabled(False)
    boot(args.profile)
    from modules.context import context

    quoted = {name for name in quoted_symbols() if kind_of(name) == "event_script"}
    result = derive(Path(args.emerald_tree), Path(args.ruby_tree))
    labels = set(result["aliases"]) | set(result["unresolved"])
    result["quoted"] = {
        name: ("resolved" if name in result["aliases"] else result["unresolved"].get(name, "not an event label"))
        for name in sorted(quoted)
    }
    if not args.write:
        pass
    result.update(
        {
            "schema": 1,
            "rom": f"{context.rom.game_code} revision {context.rom.revision} {context.rom.language.name}",
            "ruby_source_revision": revision(Path(args.ruby_tree)),
            "emerald_source_revision": revision(Path(args.emerald_tree)),
        }
    )
    print(
        f"{len(result['aliases'])} of {len(labels)} Emerald event script labels have a Ruby counterpart, {len(result['unresolved'])} do not"
    )
    resolved_quoted = [name for name, status in result["quoted"].items() if status == "resolved"]
    print(f"the {len(quoted)} labels the code quotes: {len(resolved_quoted)} resolved")
    for name, status in result["quoted"].items():
        print(f"  {'OK ' if status == 'resolved' else '-- '}{name}" + ("" if status == "resolved" else f": {status}"))
    if args.write:
        compact = dict(result)
        compact["aliases"] = {label: row["symbols"] for label, row in sorted(result["aliases"].items())}
        compact["unresolved"] = {label: why for label, why in sorted(result["unresolved"].items()) if label in quoted}
        compact["unresolved_count"] = len(result["unresolved"])
        OUTPUT.write_text(json.dumps(compact, indent=1, sort_keys=True) + "\n")
        print("wrote", OUTPUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
