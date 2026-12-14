"""Run the real bot with the frame-time log on and write it to a chosen file.

Usage:
    python tools/frame_profile_run.py OUT.jsonl [--threshold-ms 16.7] -- PROFILE -m "Campaign Progression" -na -nt --no-save-state -s 0 -hl -nv

Everything after ``--`` is passed to ``pokebot.py`` unchanged, plus ``--frame-time-log``; the log (see ``modules/frame_time_log.py``) is redirected to
OUT.jsonl with ``POKEBOT_FRAME_TIME_LOG_FILE``. At ``-s 0`` the numbers are compute cost per frame; the real-time budget at 1x is 16.7 ms for bot
and emulator together. Judge the result with ``tools/check_frame_log.py OUT.jsonl``.
"""

from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    if "--" not in sys.argv:
        print(__doc__)
        return 2
    split = sys.argv.index("--")
    head, bot_args = sys.argv[1:split], sys.argv[split + 1 :]
    threshold = head[head.index("--threshold-ms") + 1] if "--threshold-ms" in head else "16.7"
    os.environ["POKEBOT_FRAME_TIME_LOG_FILE"] = str(Path(head[0]).resolve())
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    sys.argv = ["pokebot.py", *bot_args, "--frame-time-log", "--frame-time-threshold-ms", threshold]
    runpy.run_path(str(ROOT / "pokebot.py"), run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
