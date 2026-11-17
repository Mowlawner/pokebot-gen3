"""Name the code that holds the frame thread when a frame takes too long.

Opt in with ``POKEBOT_STALL_SAMPLER_MS=<threshold>`` (for example ``500``). The main loop calls :func:`beat` once per
frame. A daemon thread watches the heartbeat; while it is overdue it samples the main thread's Python stack with
``sys._current_frames()`` (no external profiler, no change to what the main thread executes) and, when the frame
completes, reports the episode's length and the stacks it spent its time in. This is how a slowdown observed as
"the game froze" (run 33: 229 s and 169 s controller steps) becomes a function and a line.
"""

from __future__ import annotations

import os
import sys
import threading
from collections import Counter
from time import perf_counter, sleep
from typing import Callable

_STACK_DEPTH = 40
_REPORT_FRAMES = 10
_TOP_STACKS = 4


def capture_stack(thread_id: int, depth: int = _STACK_DEPTH) -> tuple[str, ...]:
    """The Python stack of ``thread_id``, innermost frame first, as ``module.function:line``."""

    frame = sys._current_frames().get(thread_id)
    frames = []
    while frame is not None and len(frames) < depth:
        code = frame.f_code
        module = frame.f_globals.get("__name__", "?")
        frames.append(f"{module}.{getattr(code, 'co_qualname', code.co_name)}:{frame.f_lineno}")
        frame = frame.f_back
    return tuple(frames)


class StallSampler:
    def __init__(
        self,
        threshold_seconds: float,
        emit: Callable[[str], None],
        *,
        interval_seconds: float = 0.05,
        thread_id: int | None = None,
        context_fn: Callable[[], str] | None = None,
        clock: Callable[[], float] = perf_counter,
    ) -> None:
        self.threshold = threshold_seconds
        self.interval = interval_seconds
        self._emit = emit
        self._thread_id = thread_id if thread_id is not None else threading.get_ident()
        self._context_fn = context_fn
        self._clock = clock
        self._last_beat = clock()
        self._episode: Counter = Counter()
        self._episode_started: float | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def beat(self) -> None:
        self._last_beat = self._clock()

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="stall-sampler", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            sleep(self.interval)
            self.poll()

    def poll(self) -> None:
        """One watch step; separate from the thread so it can be driven directly."""

        now = self._clock()
        last = self._last_beat
        if now - last >= self.threshold:
            if self._episode_started is None:
                self._episode_started = last
            self._episode[capture_stack(self._thread_id)[:_REPORT_FRAMES]] += 1
        elif self._episode_started is not None:
            self._report(last - self._episode_started)

    def _report(self, duration_seconds: float) -> None:
        episode, self._episode, self._episode_started = self._episode, Counter(), None
        total = sum(episode.values()) or 1
        lines = []
        for stack, count in episode.most_common(_TOP_STACKS):
            lines.append(f"{100 * count // total}% " + " <- ".join(stack))
        extra = ""
        if self._context_fn is not None:
            try:
                extra = f" {self._context_fn()}"
            except Exception as error:  # diagnostics must never break the run
                extra = f" context_unavailable={type(error).__name__}"
        self._emit(
            f"FRAME_STALL: duration_s={duration_seconds:.1f} samples={total}{extra} stacks=[" + " | ".join(lines) + "]"
        )


_sampler: StallSampler | None = None


def configured_threshold_seconds() -> float | None:
    raw = os.environ.get("POKEBOT_STALL_SAMPLER_MS")
    try:
        value = float(raw) if raw else 0.0
    except ValueError:
        return None
    return value / 1000.0 if value > 0 else None


def start_from_environment(emit: Callable[[str], None], context_fn: Callable[[], str] | None = None) -> StallSampler | None:
    """Start the sampler on the calling (main) thread when the environment asks for it."""

    global _sampler
    threshold = configured_threshold_seconds()
    if threshold is None or _sampler is not None:
        return _sampler
    _sampler = StallSampler(threshold, emit, context_fn=context_fn)
    _sampler.start()
    return _sampler


def beat() -> None:
    if _sampler is not None:
        _sampler.beat()


__all__ = ["StallSampler", "beat", "capture_stack", "configured_threshold_seconds", "start_from_environment"]
