"""Which per-game derived artifacts exist. A game with none silently loses the facts built from it (run 31 sat idle because a boss roster came from a Hoenn-only table).

``derive_scene_battles`` and the trainer catalog take any pret-style tree, so a game's artifact is one derivation away; what is missing
today is the artifact and a loader that picks it by the active game (``load_scene_battles`` reads the Emerald file only).
"""

from pathlib import Path

import pytest

from modules.scene_battles import ARTIFACT

DATA = Path(ARTIFACT).parent


def test_the_emerald_scene_artifact_exists():
    assert (DATA / "emerald_scene_battles.json").is_file()


@pytest.mark.xfail(strict=True, reason="no FireRed/LeafGreen scene-battle artifact; load_scene_battles reads the Emerald file only")
def test_a_firered_scene_artifact_exists():
    assert (DATA / "firered_scene_battles.json").is_file()
