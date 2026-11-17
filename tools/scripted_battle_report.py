"""Report scripted trainer battles in a pokeemerald checkout and which ones the registry already covers.

Usage: python tools/scripted_battle_report.py /path/to/pokeemerald [--map PETALBURG] [--uncovered]
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.nuzlocke.scripted_battle_scan import format_report, scan  # noqa: E402
from modules.trainer_checkpoints import KNOWN_TRAINER_CHECKPOINTS  # noqa: E402

if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    battles = scan(sys.argv[1], KNOWN_TRAINER_CHECKPOINTS)
    if "--map" in sys.argv:
        needle = sys.argv[sys.argv.index("--map") + 1].upper()
        battles = tuple(item for item in battles if needle in item.map_id)
    if "--uncovered" in sys.argv:
        battles = tuple(item for item in battles if item.covered_by is None)
    print(format_report(battles))
