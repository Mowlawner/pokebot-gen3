"""Derive which Ruby/Sapphire story variable is Emerald's, from the conditions both games attach to the same scenes (read only, from the two pret trees).

Usage: python tools/derive_event_var_aliases.py --ruby-tree DIR_OF_POKERUBY [--emerald-tree DIR_OF_POKEEMERALD] [--write]

The campaign reads story progress through named event variables (``PETALBURG_CITY_STATE``). Pret names them per game and not always the same: Emerald's
``VAR_PETALBURG_CITY_STATE`` is Ruby's ``VAR_PETALBURG_STATE``. The games expose which variable gates a scene in two places both trees carry, and the scene itself
is the shared identity:

* a coordinate event (``map.json``): the variable and value that must hold for the trigger to fire, placed on a tile of a map, with a script label;
* a map frame script (``map_script_2``/``map_script_4`` in ``scripts.inc``): the variable and value that start a script, again with a label.

A pair of (Emerald variable, Ruby variable) is evidence when the same-named map has an event of the same kind on the same tile or with the same script label whose
condition differs only by variable name, with the same value. A variable is aliased only when ALL the evidence for the Emerald name points at one Ruby name, the
values agree and at least two distinct scenes say so; a name with conflicting evidence is reported, never guessed. The Ruby name must also exist in the Ruby variable table the bot loads.
Pairs whose names are equal are checked too: if the evidence says the same-named variable gates a different scene on the other game, that is reported as a conflict.

With ``--write`` the table goes to ``modules/data/rs_event_var_aliases.json`` with both source revisions and every evidence row.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from modules.local_settings import pret_source_tree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUTPUT = ROOT / "modules" / "data" / "rs_event_var_aliases.json"
MIN_SCENES = 2  # a rename rests on at least two distinct scenes; one scene is reported, never applied
FRAME = re.compile(r"map_script_[24]\s+(VAR_\w+)\s*,\s*(\w+)\s*,\s*(\w+)")


def revision(tree: Path) -> str | None:
    result = subprocess.run(["git", "-C", str(tree), "rev-parse", "HEAD"], capture_output=True, text=True)
    return result.stdout.strip() or None


def conditions(tree: Path) -> dict[str, list[tuple[str, int, int, str, str, str]]]:
    """``{map name: [(kind, x, y, var, value, script label)]}``; frame scripts have no tile (``-1``)."""

    result: dict[str, list[tuple[str, int, int, str, str, str]]] = {}
    for path in sorted((tree / "data" / "maps").glob("*/map.json")):
        data = json.loads(path.read_text())
        name = data.get("name") or path.parent.name
        rows = []
        for event in data.get("coord_events", []) or []:
            var, script = event.get("var"), event.get("script")
            if var and var != "0" and script and "x" in event and "y" in event:
                rows.append(("coord", int(event["x"]), int(event["y"]), var, str(event.get("var_value")), script))
        scripts = path.parent / "scripts.inc"
        if scripts.exists():
            for match in FRAME.finditer(scripts.read_text(errors="replace")):
                rows.append(("frame", -1, -1, match.group(1), match.group(2), match.group(3)))
        result[name] = rows
    return result


def pair_up(emerald: dict, ruby: dict) -> list[dict]:
    pairs = []
    for map_name, e_rows in emerald.items():
        r_rows = ruby.get(map_name, [])
        for kind, ex, ey, evar, evalue, escript in e_rows:
            matched_by, hits = None, []
            if kind == "coord":
                hits = [row for row in r_rows if row[0] == "coord" and (row[1], row[2]) == (ex, ey)]
                matched_by = "tile"
            if not hits:
                hits = [row for row in r_rows if row[0] == kind and row[5] == escript]
                matched_by = "script label"
            for rkind, rx, ry, rvar, rvalue, rscript in hits:
                pairs.append(
                    {
                        "map": map_name,
                        "kind": kind,
                        "matched_by": matched_by,
                        "emerald_var": evar,
                        "ruby_var": rvar,
                        "emerald_value": evalue,
                        "ruby_value": rvalue,
                        "emerald_script": escript,
                        "ruby_script": rscript,
                        "tile": [ex, ey] if kind == "coord" else None,
                    }
                )
    return pairs


def derive(emerald_tree: Path, ruby_tree: Path, ruby_names: set[str] | None = None) -> dict:
    pairs = pair_up(conditions(emerald_tree), conditions(ruby_tree))
    by_var: dict[str, list[dict]] = defaultdict(list)
    for pair in pairs:
        by_var[pair["emerald_var"]].append(pair)
    aliases: dict[str, dict] = {}
    conflicts: dict[str, str] = {}
    weak: dict[str, str] = {}
    for evar, rows in sorted(by_var.items()):
        targets = {row["ruby_var"] for row in rows}
        logical = evar.removeprefix("VAR_")
        if len(targets) != 1:
            conflicts[logical] = f"evidence points at {sorted(targets)}"
            continue
        rvar = next(iter(targets))
        if any(row["emerald_value"] != row["ruby_value"] for row in rows):
            conflicts[logical] = (
                f"{rvar} but a condition value differs: {[(r['map'], r['emerald_value'], r['ruby_value']) for r in rows if r['emerald_value'] != r['ruby_value']][:3]}"
            )
            continue
        native = rvar.removeprefix("VAR_")
        if ruby_names is not None and native not in ruby_names:
            conflicts[logical] = f"{native} is not in the Ruby variable table"
            continue
        scenes = {(row["map"], row["emerald_script"]) for row in rows}
        if len(scenes) < MIN_SCENES and logical != native:
            weak[logical] = f"{native} on one scene only ({next(iter(scenes))}); not applied"
            continue
        aliases[logical] = {"native": native, "evidence": rows}
    return {"aliases": aliases, "conflicts": conflicts, "weak": weak}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ruby-tree", required=True)
    parser.add_argument("--emerald-tree", default=str(pret_source_tree("emerald")))
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)

    from modules.game import _load_event_flags_and_vars
    import modules.game as game

    _load_event_flags_and_vars("rs.txt")
    ruby_names = set(game._event_vars)
    result = derive(Path(args.emerald_tree), Path(args.ruby_tree), ruby_names)
    renamed = {k: v for k, v in result["aliases"].items() if k != v["native"]}
    same = [k for k, v in result["aliases"].items() if k == v["native"]]
    print(
        f"{len(result['aliases'])} Emerald variables have scene evidence in both games: {len(same)} keep their name, {len(renamed)} are named differently"
    )
    for logical, row in sorted(renamed.items()):
        first = row["evidence"][0]
        print(
            f"  {logical} -> {row['native']}  ({len(row['evidence'])} scene(s), e.g. {first['map']} {first['kind']} {first['matched_by']} {first['emerald_script']}={first['emerald_value']})"
        )
    for logical, why in sorted(result["weak"].items()):
        print(f"  WEAK {logical}: {why}")
    for logical, why in sorted(result["conflicts"].items()):
        print(f"  CONFLICT {logical}: {why}")
    if args.write:
        compact = {
            "schema": 1,
            "ruby_source_revision": revision(Path(args.ruby_tree)),
            "emerald_source_revision": revision(Path(args.emerald_tree)),
            "aliases": {k: v["native"] for k, v in sorted(renamed.items())},
            "evidence": {
                k: [
                    {
                        f: row[f]
                        for f in ("map", "kind", "matched_by", "emerald_script", "ruby_script", "emerald_value", "tile")
                    }
                    for row in v["evidence"]
                ]
                for k, v in sorted(renamed.items())
            },
            "conflicts": result["conflicts"],
            "weak": result["weak"],
        }
        OUTPUT.write_text(json.dumps(compact, indent=1, sort_keys=True) + "\n")
        print("wrote", OUTPUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
