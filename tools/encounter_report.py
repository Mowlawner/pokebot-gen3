"""Print a profile's captured encounters with the map name next to each map id.

Usage: python tools/encounter_report.py PROFILE_DIR [--game frlg|emerald|rs]

PROFILE_DIR is a profile directory (``profiles/<name>``). The map names come from the game's own map table, so a report never has to guess
that ``(3, 41)`` is Route 22.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def map_names(game: str) -> dict[tuple[int, int], str]:
    from modules import map_data

    table = {"frlg": "MapFRLG", "emerald": "MapRSE", "rs": "MapRSE"}[game]
    return {tuple(entry.value): entry.name for entry in getattr(map_data, table)}


def captures(profile: Path) -> list[dict]:
    rows = []
    for line in (profile / "nuzlocke_events.json").read_text().splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        payload = event.get("payload", {})
        if "species" in payload and "identity" in payload and "location" in payload and "evolution_branch" in payload:
            rows.append(payload)
    return rows


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("profile")
    parser.add_argument("--game", default="frlg", choices=("frlg", "emerald", "rs"))
    args = parser.parse_args(argv)
    names = map_names(args.game)
    for row in captures(Path(args.profile)):
        location = tuple(row["location"])
        print(f"frame {row['frame']:>9}  {row['species']:<12} {location} {names.get(location, '?')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
