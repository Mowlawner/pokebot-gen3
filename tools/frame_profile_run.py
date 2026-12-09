"""Run the real bot with a per-frame time profiler attached, without changing any bot module.

Usage:
    python tools/frame_profile_run.py OUT.jsonl [--threshold-ms 16.7] -- PROFILE -m "Campaign Progression" -na -nt --no-save-state -s 0 -hl -nv

Everything after ``--`` is passed to ``pokebot.py`` unchanged. The profiler wraps three things from the outside:

* ``LibmgbaEmulator.run_single_frame``: the interval between two calls is one frame's wall time; the time inside the call is the emulator's share
  (input handling + ``run_frame``), the rest is the bot (state reads, controllers, planners).
* ``rich.console.Console.print``: time and call count spent printing during the frame (formatting, rendering and writing to the stream).
* a sampler thread that records the main thread's Python stack every ~2 ms, so a slow frame is attributed to the code it spent its time in.

Every frame whose total exceeds ``--threshold-ms`` is written as one JSON line: frame number, total/bot/emulator/console milliseconds, bot mode,
campaign objective and target, the controller on top of the stack, the map the player is on, and the three most-sampled stacks of that frame. A
``SUMMARY`` line is written every 30 s and at exit (frame count, mean, p50, p99, max, share of frames over the threshold, total console time).
At ``-s 0`` the numbers are compute cost per frame; the real-time budget at 1x is 16.7 ms for bot + emulator together.
"""

from __future__ import annotations

import atexit
import json
import os
import runpy
import sys
import threading
import time
from collections import Counter, deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

SAMPLE_INTERVAL = 0.002
STACK_DEPTH = 14


def main() -> int:
    if "--" not in sys.argv:
        print(__doc__)
        return 2
    split = sys.argv.index("--")
    head, bot_args = sys.argv[1:split], sys.argv[split + 1 :]
    out_path = Path(head[0])
    threshold_ms = 16.7
    if "--threshold-ms" in head:
        threshold_ms = float(head[head.index("--threshold-ms") + 1])

    out = out_path.open("w", encoding="utf-8")
    lock = threading.Lock()

    def write(row: dict) -> None:
        with lock:
            out.write(json.dumps(row, default=str) + "\n")
            out.flush()

    from modules.context import context
    import modules.libmgba as libmgba
    from rich.console import Console

    main_thread = [None]  # the thread that advances frames (headless runs it off the process main thread)
    samples: deque = deque(maxlen=4000)  # (perf_counter, stack tuple)
    stop = threading.Event()

    def sampler() -> None:
        while not stop.is_set():
            time.sleep(SAMPLE_INTERVAL)
            frame = sys._current_frames().get(main_thread[0]) if main_thread[0] else None
            stack = []
            while frame is not None and len(stack) < STACK_DEPTH:
                code = frame.f_code
                stack.append(f"{frame.f_globals.get('__name__', '?')}.{getattr(code, 'co_qualname', code.co_name)}:{frame.f_lineno}")
                frame = frame.f_back
            samples.append((time.perf_counter(), tuple(stack)))

    threading.Thread(target=sampler, name="frame-profiler-sampler", daemon=True).start()

    state = {"console_s": 0.0, "console_calls": 0, "console_chars": 0, "last_start": None, "emu_s": 0.0}
    totals: list[float] = []
    window = {"console_s": 0.0, "console_calls": 0, "frames": 0, "slow": 0, "started": time.perf_counter()}

    original_print = Console.print

    def timed_print(self, *args, **kwargs):  # noqa: ANN001
        started = time.perf_counter()
        try:
            return original_print(self, *args, **kwargs)
        finally:
            elapsed = time.perf_counter() - started
            state["console_s"] += elapsed
            state["console_calls"] += 1

    Console.print = timed_print  # type: ignore[method-assign]

    original_run = libmgba.LibmgbaEmulator.run_single_frame

    def describe() -> dict:
        status = getattr(context, "campaign_status", None)
        controller = None
        try:
            controller = context.controller_stack[-1].__qualname__ if context.controller_stack else None
        except Exception:  # noqa: BLE001
            pass
        try:
            from modules.player import get_player_location

            location = get_player_location()
            map_id = str(getattr(location[0], "name", location[0]))
        except Exception:  # noqa: BLE001
            map_id = None
        return {
            "bot_mode": getattr(context, "bot_mode", None),
            "objective": str(getattr(status, "objective", None))[:90],
            "target": str(getattr(status, "target", None))[:90],
            "controller": controller,
            "map": map_id,
        }

    def timed_run(self):  # noqa: ANN001
        main_thread[0] = threading.get_ident()
        now = time.perf_counter()
        previous = state["last_start"]
        if previous is not None:
            # previous frame: [previous .. now] wall time, of which emu_s was inside the emulator call
            total = now - previous
            bot_s = total - state["emu_s"]
            window["frames"] += 1
            totals.append(total)
            window["console_s"] += state["console_s"]
            window["console_calls"] += state["console_calls"]
            if total * 1000 > threshold_ms:
                window["slow"] += 1
                counted = Counter(stack for stamp, stack in list(samples) if previous <= stamp <= now)
                top = [{"n": count, "stack": " <- ".join(stack[:9])} for stack, count in counted.most_common(3)]
                row = {
                    "kind": "SLOW_FRAME",
                    "app_frame": context.frame,
                    "total_ms": round(total * 1000, 2),
                    "bot_ms": round(bot_s * 1000, 2),
                    "emu_ms": round(state["emu_s"] * 1000, 2),
                    "console_ms": round(state["console_s"] * 1000, 2),
                    "console_calls": state["console_calls"],
                    "wall": round(time.time(), 3),
                }
                row.update(describe())
                row["stacks"] = top
                write(row)
            if now - window["started"] >= 30:
                flush_summary()
        state["console_s"] = 0.0
        state["console_calls"] = 0
        # The profiler's own bookkeeping for a slow frame (stack counting, the JSON write) must not be billed to the next frame.
        state["last_start"] = time.perf_counter()
        begin = time.perf_counter()
        try:
            return original_run(self)
        finally:
            state["emu_s"] = time.perf_counter() - begin

    libmgba.LibmgbaEmulator.run_single_frame = timed_run  # type: ignore[method-assign]

    def flush_summary() -> None:
        if not totals:
            return
        ordered = sorted(totals)
        n = len(ordered)
        write(
            {
                "kind": "SUMMARY",
                "wall": round(time.time(), 3),
                "frames": n,
                "mean_ms": round(1000 * sum(ordered) / n, 3),
                "p50_ms": round(1000 * ordered[n // 2], 3),
                "p99_ms": round(1000 * ordered[int(n * 0.99)], 3),
                "max_ms": round(1000 * ordered[-1], 3),
                "over_threshold": window["slow"],
                "console_total_s": round(window["console_s"], 3),
                "console_calls": window["console_calls"],
                "app_frame": context.frame,
            }
        )
        totals.clear()
        window.update(console_s=0.0, console_calls=0, frames=0, slow=0, started=time.perf_counter())

    atexit.register(flush_summary)
    sys.argv = ["pokebot.py", *bot_args]
    runpy.run_path(str(ROOT / "pokebot.py"), run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
