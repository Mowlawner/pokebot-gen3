"""Derive the refusal doors of a pokeemerald tree and write the checked-in artifact.

Usage: python tools/derive_locked_doors.py /path/to/pokeemerald [--write]
Without --write the summary is printed and nothing is changed.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.locked_doors import ARTIFACT, derive_locked_tiles, locked_tiles_to_json  # noqa: E402

if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    tiles = derive_locked_tiles(sys.argv[1])
    print(f"{len(tiles)} locked tiles from {tiles[0].game} {tiles[0].source_revision[:12]} ({tiles[0].scanner_version})" if tiles else "none")
    for tile in tiles:
        print(f"  {tile.map_const:30s} ({tile.x:3d},{tile.y:3d}) {tile.script:52s} while {tile.variable} {tile.operator} {tile.value}")
    if "--write" in sys.argv:
        ARTIFACT.parent.mkdir(parents=True, exist_ok=True)
        ARTIFACT.write_text(locked_tiles_to_json(tiles))
        print(f"wrote {ARTIFACT}")
