"""Capture (and, with ``--stop``, end) a supervised run that is standing still, so the stalled state can be replayed offline.

Usage: ``python tools/stall_watch.py RUN_ROOT [TIMEOUT_SECONDS]``. Writes ``RUN_ROOT/stall_watch.fired`` when it fires.

It fires on ``CAMPAIGN_CONTROLLER_STALLED``, or when the newest events file's tail is nothing but ``CAMPAIGN_HANDOFF`` lines at one
position for ``STILL_HANDOFFS`` in a row: validation rounds 8 and 9 (Emerald, Route 116 (37, 14)) logged ~55,000 such hand-offs, never logged
a stall, and ended at the 150-minute cap with no state to replay. On a still-handoff fire it also stops the run after the capture
(``STOP_AFTER_CAPTURE_SECONDS``), so a stalled game costs minutes, not the rest of its time limit.
"""

import glob
import os
import re
import signal
import subprocess
import sys
import time

STILL_HANDOFFS = 2000  # ~600 bytes each: the 2 MB tail holds about 3400
STOP_AFTER_CAPTURE_SECONDS = 20
_HANDOFF_AT = re.compile(r"CAMPAIGN_HANDOFF: frame=\d+ at=(\([^)]*\)[^ ]*)")


def still_handoffs(tail_text: str) -> int:
    """How many of the newest ``CAMPAIGN_HANDOFF`` lines in ``tail_text`` name the same position, counting back until one differs."""

    positions = _HANDOFF_AT.findall(tail_text)
    if not positions:
        return 0
    count = 0
    for position in reversed(positions):
        if position != positions[-1]:
            break
        count += 1
    return count


def _tail(path: str, size: int = 2_000_000) -> str:
    with open(path, "rb") as handle:  # the tail only: a 40 MB events file re-read five times a second is itself a load
        handle.seek(0, os.SEEK_END)
        handle.seek(max(0, handle.tell() - size))
        return handle.read().decode("utf-8", "replace")


def main() -> None:
    root = sys.argv[1]
    timeout = float(sys.argv[2]) if len(sys.argv) > 2 else 6 * 3600.0  # the whole five-game chain
    start = time.time()
    checked = 0.0
    while time.time() - start < timeout:
        files = sorted(glob.glob(os.path.join(root, "*.events.jsonl")), key=os.path.getmtime)
        if files and os.path.getmtime(files[-1]) > start - 5:
            try:
                tail = _tail(files[-1])
                stalled = "CAMPAIGN_CONTROLLER_STALLED" in tail
                still = time.time() - checked > 5 and still_handoffs(tail) >= STILL_HANDOFFS
                if time.time() - checked > 5:
                    checked = time.time()
                if stalled or still:
                    pids = subprocess.run(["pgrep", "-f", "pokebot.py"], capture_output=True, text=True).stdout.split()
                    for pid in pids:
                        os.kill(int(pid), signal.SIGUSR1)
                    with open(os.path.join(root, "stall_watch.fired"), "w") as out:
                        out.write(f"{time.time()} {files[-1]} {pids} {'still_handoffs' if still else 'stalled'}\n")
                    if still:
                        time.sleep(STOP_AFTER_CAPTURE_SECONDS)
                        for pid in pids:
                            os.kill(int(pid), signal.SIGTERM)
                    return
            except OSError:
                pass
        time.sleep(0.2)


if __name__ == "__main__":
    main()
