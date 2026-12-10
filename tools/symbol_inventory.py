"""Which Emerald symbols does the observation code quote, and which games' symbol tables contain them?

Usage: python tools/symbol_inventory.py [--source-tree DIR_OF_POKERUBY] [--missing]

Scans the modules that identify game states by native task, function, variable and event-script names, keeps the string literals that are Emerald symbols
(``modules/data/symbols/pokeemerald.sym``), and reports for each one:

* whether the Ruby, Sapphire, FireRed and LeafGreen tables contain a symbol of that NAME (existence only: the same name is not proof of the same behaviour,
  and a missing name usually means the function exists under a ``sub_XXXXXXXX`` name or is not decompiled);
* whether ``modules/game_symbols.py`` has a verified alias for it in each family;
* with ``--source-tree`` (a pret/pokeruby checkout), whether the name occurs anywhere in that source (event scripts are data labels there, not symbols).

It prints counts and, with ``--missing``, the names that have no entry in Ruby's table. It changes nothing.
"""

from __future__ import annotations

import argparse
import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SCANNED = (
    "modules/nuzlocke/emerald_dialogue.py",
    "modules/nuzlocke/emerald_confirmation.py",
    "modules/nuzlocke/emerald_menu_observation.py",
    "modules/nuzlocke/emerald_naming.py",
    "modules/nuzlocke/emerald_opening_state.py",
    "modules/nuzlocke/emerald_observation.py",
    "modules/nuzlocke/emerald_clock.py",
    "modules/nuzlocke/emerald_capabilities.py",
    "modules/modes/opening.py",
    "modules/interaction_state.py",
    "modules/agent_control.py",
    "modules/nuzlocke/resource_runtime.py",
    "modules/menuing.py",
)
TABLE_FILES = {
    "emerald": "pokeemerald.sym",
    "ruby": "pokeruby_rev1.sym",
    "sapphire": "pokesapphire_rev1.sym",
    "firered": "pokefirered_rev1.sym",
    "leafgreen": "pokeleafgreen_rev1.sym",
}


def symbol_names(symbol_file: str) -> set[str]:
    path = ROOT / "modules" / "data" / "symbols" / symbol_file
    names: set[str] = set()
    if not path.exists():
        return names
    for line in path.read_text(errors="replace").splitlines():
        parts = line.split()
        if len(parts) >= 4:
            names.add(parts[3])
    return names


def kind_of(name: str) -> str:
    if "_EventScript_" in name:
        return "event_script"
    if name.startswith(("Task_", "sub_")):
        return "task"
    if name[:1] in ("g", "s") and name[1:2].isupper():
        return "variable"
    return "function"


def quoted_symbols() -> dict[str, list[str]]:
    emerald = symbol_names(TABLE_FILES["emerald"])
    found: dict[str, set[str]] = {}
    for relative in SCANNED:
        path = ROOT / relative
        if not path.exists():
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and len(node.value) > 5
                and node.value in emerald
            ):
                found.setdefault(node.value, set()).add(Path(relative).name)
    return {name: sorted(files) for name, files in sorted(found.items())}


def in_source_tree(name: str, tree: Path) -> bool:
    result = subprocess.run(
        ["grep", "-rlw", name, str(tree / "src"), str(tree / "asm"), str(tree / "data"), str(tree / "include")],
        capture_output=True,
        text=True,
    )
    return bool(result.stdout.split())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--source-tree", help="a pret/pokeruby checkout to search for the names that Ruby's symbol table lacks"
    )
    parser.add_argument("--missing", action="store_true", help="list the names Ruby's symbol table lacks")
    args = parser.parse_args(argv)

    from modules.game_symbols import TABLES

    tables = {game: symbol_names(file) for game, file in TABLE_FILES.items()}
    names = quoted_symbols()
    print(f"{len(names)} Emerald symbols are quoted by the observation code")
    by_kind: dict[str, list[str]] = {}
    for name in names:
        by_kind.setdefault(kind_of(name), []).append(name)
    for kind, group in sorted(by_kind.items()):
        counts = ", ".join(f"{game} {sum(1 for name in group if name in table)}" for game, table in tables.items())
        print(f"  {kind:13} {len(group):3} names; a symbol of that name exists in: {counts}")
    aliased = {family: sum(1 for alias in table.values() if alias.name) for family, table in TABLES.items()}
    print("verified aliases in modules/game_symbols.py:", aliased)
    if args.missing or args.source_tree:
        tree = Path(args.source_tree) if args.source_tree else None
        absent = [name for name in names if name not in tables["ruby"]]
        print(f"\n{len(absent)} names have no symbol in Ruby's table:")
        for name in absent:
            note = ""
            if tree is not None:
                note = "  (in the pokeruby source)" if in_source_tree(name, tree) else "  (not in the pokeruby source)"
            print(f"  {kind_of(name):13} {name}{note}  <- {', '.join(names[name])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
