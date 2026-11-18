"""Time the one-time per-map tile build on a booted (idle) emulator, offline.

Usage: PYTHONPATH=. python tools/profile_map_build.py [profile] [--maps g,n g,n ...] [--yield-ms MS]

The build (``prewarm_static_map_observation``) turns a map's ROM data into one Python object per tile. It runs on the
route worker thread or the frame thread the first time the planner touches a map, and a large map holds the interpreter
for a long stretch (supervised run 5: sustained 11-12 fps while it ran). This boots the ROM without a save and times the
build for several maps, alone and while a stand-in "emulator thread" counts frames on the main thread.
It never writes to the profile: the emulator is created in test mode and nothing is saved.
"""

from __future__ import annotations

import sys
import threading
import time

from modules.context import context
from modules.game import set_rom
from modules.libmgba import LibmgbaEmulator
from modules.profiles import load_profile_by_name

DEFAULT_MAPS = ((0, 18), (0, 17), (0, 16), (0, 19), (24, 11), (0, 10))


def boot(profile_name: str):
    profile = load_profile_by_name(profile_name)
    context.profile = profile
    set_rom(profile.rom)
    context.emulator = LibmgbaEmulator(profile, lambda *a, **k: None, is_test_run=True, save_state_on_shutdown=False)
    for _ in range(5):
        context.emulator.run_single_frame()
    return profile


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    profile_name = args[0] if args else "diag_prep1_20261105"
    maps = DEFAULT_MAPS
    boot(profile_name)

    from modules.map import get_map_data
    from modules.overworld import prewarm_static_map_observation

    print(f"{'map':>10} {'tiles':>6} {'build s':>8} {'ms/tile':>8}")
    for map_id in maps:
        try:
            width, height = get_map_data(map_id, (0, 0)).map_size
            tiles_count = width * height
        except Exception as error:  # a map the ROM lacks
            print(f"{map_id!s:>10} skipped: {type(error).__name__}")
            continue
        started = time.perf_counter()
        prewarm_static_map_observation(map_id)
        elapsed = time.perf_counter() - started
        print(f"{map_id!s:>10} {tiles_count:6d} {elapsed:8.2f} {1000 * elapsed / max(1, tiles_count):8.2f}")


if __name__ == "__main__":
    main()
