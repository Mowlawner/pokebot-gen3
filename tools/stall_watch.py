"""Send SIGUSR1 to pokebot when the newest supervised run logs CAMPAIGN_CONTROLLER_STALLED, so the stalled state is captured.

Usage: ``python tools/stall_watch.py RUN_ROOT [TIMEOUT_SECONDS]``. Writes ``RUN_ROOT/stall_watch.fired`` when it fires.
"""

import glob
import os
import signal
import subprocess
import sys
import time


def main() -> None:
    root = sys.argv[1]
    timeout = float(sys.argv[2]) if len(sys.argv) > 2 else 9000.0
    start = time.time()
    while time.time() - start < timeout:
        files = sorted(glob.glob(os.path.join(root, "*.events.jsonl")), key=os.path.getmtime)
        if files and os.path.getmtime(files[-1]) > start - 5:
            try:
                with open(files[-1]) as handle:
                    stalled = "CAMPAIGN_CONTROLLER_STALLED" in handle.read()
                if stalled:
                    pids = subprocess.run(["pgrep", "-f", "pokebot.py"], capture_output=True, text=True).stdout.split()
                    for pid in pids:
                        os.kill(int(pid), signal.SIGUSR1)
                    with open(os.path.join(root, "stall_watch.fired"), "w") as out:
                        out.write(f"{time.time()} {files[-1]} {pids}\n")
                    return
            except OSError:
                pass
        time.sleep(0.2)


if __name__ == "__main__":
    main()
