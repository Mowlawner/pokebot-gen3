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
STILL_TERMINALS = 300  # controller terminal failures at one position: round 15 logged 2,257 and was never caught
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


class StillTracker:
    """Counts hand-offs (and controller terminal failures) at one position across everything read so far, not just a tail window.

    Round 15 (FireRed, Route 3 (16, 6)) logged 2,260 hand-offs and 2,257 ``CAMPAIGN_CONTROLLER_TERMINAL`` lines at one position, but
    ``FRAME_STALL`` and slow-call lines sat between them, so the newest 2 MB held only 123 hand-offs and the tail count never reached
    ``STILL_HANDOFFS``. Reading the file incrementally keeps the count independent of how noisy the log is.
    """

    def __init__(self) -> None:
        self.path = None
        self.offset = 0
        self.carry = b""
        self.position = None
        self.handoffs = 0
        self.terminals = 0
        self.stalled = False

    def feed_text(self, text: str) -> None:
        if "CAMPAIGN_CONTROLLER_STALLED" in text:
            self.stalled = True
        for line in text.splitlines():
            match = _HANDOFF_AT.search(line)
            if match:
                if match.group(1) != self.position:
                    self.position = match.group(1)
                    self.handoffs = 0
                    self.terminals = 0
                self.handoffs += 1
            elif "CAMPAIGN_CONTROLLER_TERMINAL" in line and '"kind"' in line:
                self.terminals += 1

    def poll(self, path: str) -> None:
        if path != self.path:
            self.__init__()
            self.path = path
        size = os.path.getsize(path)
        if size < self.offset:
            self.__init__()
            self.path = path
        with open(path, "rb") as handle:
            handle.seek(self.offset)
            data = self.carry + handle.read(size - self.offset)
            self.offset = size
        cut = data.rfind(b"\n") + 1
        self.carry = data[cut:]
        self.feed_text(data[:cut].decode("utf-8", "replace"))

    @property
    def still(self) -> bool:
        return self.handoffs >= STILL_HANDOFFS or self.terminals >= STILL_TERMINALS


def main() -> None:
    root = sys.argv[1]
    timeout = float(sys.argv[2]) if len(sys.argv) > 2 else 6 * 3600.0  # the whole five-game chain
    start = time.time()
    checked = 0.0
    tracker = StillTracker()
    while time.time() - start < timeout:
        files = sorted(glob.glob(os.path.join(root, "*.events.jsonl")), key=os.path.getmtime)
        if files and os.path.getmtime(files[-1]) > start - 5:
            try:
                stalled = False
                still = False
                if time.time() - checked > 5:
                    checked = time.time()
                    tracker.poll(files[-1])
                    stalled = tracker.stalled
                    still = tracker.still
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
