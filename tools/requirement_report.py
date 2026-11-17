"""Print the source-derived dependency chain from the start of the game to a target map and script.

Usage: python tools/requirement_report.py /path/to/pokeemerald [START_MAP TARGET_MAP TARGET_SCRIPT]
Defaults: MAP_LITTLEROOT_TOWN -> MAP_RUSTBORO_CITY_GYM, RustboroCity_Gym_EventScript_Roxanne.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.nuzlocke.requirement_graph import explain, load  # noqa: E402

if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    arguments = sys.argv[2:] or ["MAP_LITTLEROOT_TOWN", "MAP_RUSTBORO_CITY_GYM", "RustboroCity_Gym_EventScript_Roxanne"]
    print("\n".join(explain(load(sys.argv[1]), *arguments)))
