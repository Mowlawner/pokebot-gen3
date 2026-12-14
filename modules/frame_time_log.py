"""Opt-in log of every frame whose work exceeded the real-time budget, with what the bot was doing.

Enable with ``--frame-time-log`` (threshold ``--frame-time-threshold-ms``, default 16.7 ms: one frame at 60 FPS). Nothing is installed and no
thread runs while it is off; the main loop only tests ``context.frame_time_log is not None``.

A frame's *work* is the interval between two main-loop iterations minus the time the emulator deliberately spent pacing (audio-blocked throttling
or the wait-pacing sleep), so a frame that merely waited for the clock is never reported. For each frame over the threshold one JSON line is
appended to ``frame_times.jsonl`` in the profile directory: ``total_ms`` (work), ``emu_ms`` (the emulator call, pacing excluded), ``bot_ms`` (the rest),
``console_ms``/``console_calls`` (time inside ``rich.console.Console.print``), bot mode, objective, target, the controller on top of the stack,
the map, and the most-sampled stacks of the frame (a daemon thread samples the frame thread every 2 ms). A ``SUMMARY`` line (frame count, mean,
p50, p99, max, console totals) is written every 30 seconds and at exit. ``tools/check_frame_log.py`` turns a log into a pass/fail budget check.

The profiler's own work for a slow frame is excluded from the next frame (audit 2026-12-09: billing it there made fake slow frames).
"""

from __future__ import annotations

import atexit
import json
import sys
import threading
import time
from collections import Counter, deque
from pathlib import Path
from typing import Callable

DEFAULT_THRESHOLD_MS = 16.7
SAMPLE_INTERVAL_SECONDS = 0.002
STACK_DEPTH = 14
SUMMARY_EVERY_SECONDS = 30.0


def percentile(sorted_values: list[float], fraction: float) -> float:
    if not sorted_values:
        return 0.0
    return sorted_values[min(len(sorted_values) - 1, int(len(sorted_values) * fraction))]


class FrameTimeLog:
    def __init__(
        self,
        output: Path,
        threshold_ms: float = DEFAULT_THRESHOLD_MS,
        *,
        describe: Callable[[], dict] | None = None,
        clock: Callable[[], float] = time.perf_counter,
        sample: bool = True,
    ) -> None:
        self.threshold_s = threshold_ms / 1000.0
        self._describe = describe or (lambda: {})
        self._clock = clock
        self._out = Path(output).open("a", encoding="utf-8")
        self._lock = threading.Lock()
        self._frame_started: float | None = None
        self._frame_number = 0
        self._emulator_started = 0.0
        self._emulator_s = 0.0
        self._pacing_s = 0.0
        self._console_s = 0.0
        self._console_calls = 0
        self._work: list[float] = []
        self._over = 0
        self._console_total_s = 0.0
        self._console_total_calls = 0
        self._window_started = clock()
        self._samples: deque = deque(maxlen=4000)
        self._thread_id: int | None = None
        self._stop = threading.Event()
        self._original_print = None
        self._install_console_timer()
        if sample:
            threading.Thread(target=self._sampler, name="frame-time-sampler", daemon=True).start()
        atexit.register(self.close)

    # -- main-loop hooks --------------------------------------------------------------------------------------------------------------

    def start_frame(self, frame_number: int) -> None:
        """Called first thing in every main-loop iteration; closes the previous frame."""

        now = self._clock()
        self._thread_id = threading.get_ident()
        if self._frame_started is not None:
            self._finish_frame(now)
        self._frame_number = frame_number
        self._frame_started = self._clock()  # after any reporting work, so the log never bills itself to the next frame

    def before_emulator(self) -> None:
        self._emulator_started = self._clock()

    def after_emulator(self, pacing_seconds: float = 0.0) -> None:
        self._emulator_s = self._clock() - self._emulator_started
        self._pacing_s = pacing_seconds

    # -- internals --------------------------------------------------------------------------------------------------------------------

    def _finish_frame(self, now: float) -> None:
        started = self._frame_started
        interval = now - started
        work = max(0.0, interval - self._pacing_s)
        self._work.append(work)
        self._console_total_s += self._console_s
        self._console_total_calls += self._console_calls
        if work > self.threshold_s:
            self._over += 1
            emulator = max(0.0, self._emulator_s - self._pacing_s)
            stacks = Counter(stack for stamp, stack in list(self._samples) if started <= stamp <= now)
            row = {
                "kind": "SLOW_FRAME",
                "app_frame": self._frame_number,
                "total_ms": round(work * 1000, 2),
                "bot_ms": round(max(0.0, work - emulator) * 1000, 2),
                "emu_ms": round(emulator * 1000, 2),
                "pacing_ms": round(self._pacing_s * 1000, 2),
                "console_ms": round(self._console_s * 1000, 2),
                "console_calls": self._console_calls,
                "wall": round(time.time(), 3),
            }
            try:
                row.update(self._describe())
            except Exception:  # noqa: BLE001 - a diagnostic must never stop the bot
                pass
            row["stacks"] = [{"n": count, "stack": " <- ".join(stack[:9])} for stack, count in stacks.most_common(3)]
            self._write(row)
        self._console_s = 0.0
        self._console_calls = 0
        self._emulator_s = 0.0
        self._pacing_s = 0.0
        if now - self._window_started >= SUMMARY_EVERY_SECONDS:
            self.flush_summary()

    def flush_summary(self) -> None:
        if not self._work:
            return
        ordered = sorted(self._work)
        self._write(
            {
                "kind": "SUMMARY",
                "wall": round(time.time(), 3),
                "frames": len(ordered),
                "mean_ms": round(1000 * sum(ordered) / len(ordered), 3),
                "p50_ms": round(1000 * percentile(ordered, 0.5), 3),
                "p99_ms": round(1000 * percentile(ordered, 0.99), 3),
                "max_ms": round(1000 * ordered[-1], 3),
                "over_threshold": self._over,
                "console_total_s": round(self._console_total_s, 3),
                "console_calls": self._console_total_calls,
                "app_frame": self._frame_number,
            }
        )
        self._work.clear()
        self._over = 0
        self._console_total_s = 0.0
        self._console_total_calls = 0
        self._window_started = self._clock()

    def _write(self, row: dict) -> None:
        with self._lock:
            if self._out.closed:
                return
            self._out.write(json.dumps(row, default=str) + "\n")
            self._out.flush()

    def _sampler(self) -> None:
        while not self._stop.is_set():
            time.sleep(SAMPLE_INTERVAL_SECONDS)
            thread_id = self._thread_id
            frame = sys._current_frames().get(thread_id) if thread_id is not None else None
            stack = []
            while frame is not None and len(stack) < STACK_DEPTH:
                code = frame.f_code
                stack.append(
                    f"{frame.f_globals.get('__name__', '?')}.{getattr(code, 'co_qualname', code.co_name)}:{frame.f_lineno}"
                )
                frame = frame.f_back
            self._samples.append((self._clock(), tuple(stack)))

    def _install_console_timer(self) -> None:
        from rich.console import Console

        original = Console.print
        self._original_print = original
        log = self

        def timed_print(console, *args, **kwargs):  # noqa: ANN001
            started = log._clock()
            try:
                return original(console, *args, **kwargs)
            finally:
                log._console_s += log._clock() - started
                log._console_calls += 1

        Console.print = timed_print  # type: ignore[method-assign]

    def close(self) -> None:
        if self._stop.is_set():
            return
        self._stop.set()
        self.flush_summary()
        if self._original_print is not None:
            from rich.console import Console

            Console.print = self._original_print  # type: ignore[method-assign]
        with self._lock:
            self._out.close()


def describe_bot_state() -> dict:
    """What the bot was doing, read cheaply from the shared context (called only for a slow frame)."""

    from modules.context import context

    status = getattr(context, "campaign_status", None)
    controller = None
    try:
        controller = context.controller_stack[-1].__qualname__ if context.controller_stack else None
    except Exception:  # noqa: BLE001
        pass
    try:
        from modules.player import get_player_location

        location = get_player_location()
        map_name = str(getattr(location[0], "name", location[0]))
    except Exception:  # noqa: BLE001
        map_name = None
    return {
        "bot_mode": getattr(context, "bot_mode", None),
        "objective": str(getattr(status, "objective", None))[:90],
        "target": str(getattr(status, "target", None))[:90],
        "controller": controller,
        "map": map_name,
    }
