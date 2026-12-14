"""Does the shared ``MapRSE`` numbering hold between Emerald and Ruby/Sapphire? (read only, from the two pret trees; no ROM, no emulator.)

Usage: python tools/check_map_numbering.py --ruby-tree DIR [--emerald-tree DIR] [--list]

``MapRSE`` is one enum for Ruby, Sapphire and Emerald, with ``exists_on_rs`` marking the Emerald-only maps. That is only sound when a map has the same
(group, number) in both games. pret's ``data/maps/map_groups.json`` lists every group's maps in number order, so the two games can be compared directly: for every
(group, number) present in both, the names must be equal. The tool reports where they are not, which ``MapRSE`` members are affected (those marked as existing on
Ruby), and the Ruby maps that no Emerald id names.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from modules.local_settings import pret_source_tree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def numbering(tree: Path) -> dict[tuple[int, int], str]:
    data = json.loads((tree / "data" / "maps" / "map_groups.json").read_text())
    table: dict[tuple[int, int], str] = {}
    for group, group_name in enumerate(data["group_order"]):
        for number, name in enumerate(data[group_name]):
            table[(group, number)] = name
    return table


def enum_name(map_name: str) -> str:
    return re.sub(r"(?<=[a-z])(?=[A-Z])", "_", map_name).upper()


def compare(emerald: dict, ruby: dict) -> dict:
    mismatched = {
        key: (emerald[key], ruby[key]) for key in sorted(emerald.keys() & ruby.keys()) if emerald[key] != ruby[key]
    }
    ruby_only = {key: name for key, name in ruby.items() if key not in emerald}
    return {"mismatched": mismatched, "ruby_only": ruby_only, "shared": len(emerald.keys() & ruby.keys())}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ruby-tree", required=True)
    parser.add_argument("--emerald-tree", default=str(pret_source_tree("emerald")))
    parser.add_argument("--list", action="store_true", help="list every mismatched id")
    args = parser.parse_args(argv)

    from modules.map_data import MapRSE

    emerald, ruby = numbering(Path(args.emerald_tree)), numbering(Path(args.ruby_tree))
    result = compare(emerald, ruby)
    mismatched = result["mismatched"]
    on_ruby = {member.value: member for member in MapRSE if member.exists_on_rs}
    affected = {key: pair for key, pair in mismatched.items() if key in on_ruby}
    print(f"{len(emerald)} Emerald maps, {len(ruby)} Ruby maps, {result['shared']} ids in both")
    print(
        f"{len(mismatched)} ids have different names in the two games; {len(affected)} of them are MapRSE members marked as existing on Ruby"
    )
    print(f"{len(result['ruby_only'])} Ruby ids have no Emerald id: {sorted(result['ruby_only'].items())[:6]}")
    by_group: dict[int, int] = {}
    for group, _number in mismatched:
        by_group[group] = by_group.get(group, 0) + 1
    print("mismatches per group:", dict(sorted(by_group.items())))
    if args.list:
        for key, (emerald_name, ruby_name) in sorted(mismatched.items()):
            marker = "*" if key in on_ruby else " "
            print(f"  {marker} {key}: Emerald {emerald_name} / Ruby {ruby_name}")
    return 1 if affected else 0


if __name__ == "__main__":
    raise SystemExit(main())
