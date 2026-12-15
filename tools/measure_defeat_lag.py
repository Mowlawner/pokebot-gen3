"""Measure how many frames the ROM's trainer-defeated flag takes to flip after a trainer battle, in a real (offline, unthrottled) run.

Usage: PYTHONPATH=. python tools/measure_defeat_lag.py OUT.tsv -- pokebot.py PROFILE [pokebot arguments]

It wraps the emulator's frame step: each frame it records the game's main callback and, for the trainers of the current map, the ROM event flag
(``ObjectEventTemplate.is_trainer_defeated``). Only changes are written (callback transitions, flag flips), with the frame number, so the gap between
the battle's end (callback leaves the battle) and the flag flipping is read straight off the file. Nothing is written to the profile by this tool.
"""

from __future__ import annotations

import runpy
import sys


def main() -> None:
    out_path = sys.argv[1]
    rest = sys.argv[sys.argv.index("--") + 1 :]
    out = open(out_path, "w", buffering=1)
    from modules.libmgba import LibmgbaEmulator

    original = LibmgbaEmulator.run_single_frame
    state = {"callback": None, "flags": {}, "map": None, "frame": 0}

    def wrapped(self):
        original(self)
        state["frame"] += 1
        try:
            from modules.context import context
            from modules.map import get_map_data_for_current_position, get_map_metadata
            from modules.memory import get_game_state_symbol

            callback = get_game_state_symbol()
            if callback != state["callback"]:
                out.write(f"{state['frame']}\tcallback\t{callback}\n")
                state["callback"] = callback
            here = get_map_data_for_current_position()
            if here is None:
                return
            map_id = here.map_group_and_number
            if map_id != state["map"]:
                state["map"] = map_id
                state["flags"] = {}
                out.write(f"{state['frame']}\tmap\t{map_id}\n")
            for template in get_map_metadata(map_id).objects:
                if template.trainer_type in (None, "None"):
                    continue
                flag = bool(template.is_trainer_defeated)
                previous = state["flags"].get(template.local_id)
                if previous is not None and previous != flag:
                    out.write(f"{state['frame']}\tflag\t{map_id}:{template.local_id}\t{previous}->{flag}\n")
                state["flags"][template.local_id] = flag
        except Exception as error:  # a measurement never stops the run
            out.write(f"{state['frame']}\terror\t{type(error).__name__}: {error}\n")

    LibmgbaEmulator.run_single_frame = wrapped
    sys.argv = rest
    runpy.run_path(rest[0], run_name="__main__")


if __name__ == "__main__":
    main()
