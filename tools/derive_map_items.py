"""Derive the free items (ground, hidden, NPC gifts) of a pret-style tree and write that game's checked-in artifact.

Usage: python tools/derive_map_items.py /path/to/tree [--write]
"""

from __future__ import annotations

import collections
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.map_items import artifact_path, derive_map_items, map_items_to_json  # noqa: E402
from modules.scene_battles import detect_game  # noqa: E402

if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    game = detect_game(sys.argv[1])
    items = derive_map_items(sys.argv[1], game)
    print(f"{len(items)} pickups from {game}", dict(collections.Counter(item.kind for item in items)))
    print("  without completion flag:", sum(1 for item in items if item.flag is None))
    if "--write" in sys.argv:
        target = artifact_path(game)
        target.write_text(map_items_to_json(items))
        print(f"wrote {target}")
