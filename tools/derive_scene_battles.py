"""Derive the scene battles of a pret-style tree (pokeemerald or pokefirered, detected) and write that game's checked-in artifact.

Usage: python tools/derive_scene_battles.py /path/to/tree [--write]
Without --write the summary is printed and nothing is changed.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.scene_battles import artifact_path, derive_scene_battles, detect_game, scene_battles_to_json  # noqa: E402

if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    game = detect_game(sys.argv[1])
    scenes = derive_scene_battles(sys.argv[1], game)
    print(
        f"{len(scenes)} scene battles from {scenes[0].game} {scenes[0].source_revision[:12]} ({scenes[0].scanner_version})"
        if scenes
        else "none"
    )
    for scene in scenes:
        print(
            f"  {scene.map_const:34s} {scene.events[0].script:56s} events={len(scene.events)} variants={len(scene.variants)}"
        )
    if "--write" in sys.argv:
        target = artifact_path(game)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(scene_battles_to_json(scenes))
        print(f"wrote {target}")
