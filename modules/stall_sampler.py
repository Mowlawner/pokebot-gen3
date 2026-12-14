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


class RateSampler:
    """Explain a frame RATE that drops without any single frame being slow (run 34: half speed entering Route 103).

    Opt in with ``POKEBOT_SLOW_RATE_RATIO=<fraction>`` (for example ``0.7``). Every 10 ms a watcher records where the
    main thread is and what every other Python thread is doing. Each window (2 s) it compares the frame rate with
    the best recent window; a window below ``ratio`` of that best is reported with the share of samples per thread
    and the top stacks, which names both the main-thread work and any background thread competing for the interpreter.
    """

    def __init__(
        self,
        ratio: float,
        emit: Callable[[str], None],
        *,
        window_seconds: float = 2.0,
        interval_seconds: float = 0.01,
        thread_id: int | None = None,
        context_fn: Callable[[], str] | None = None,
        minimum_best_fps: float = 20.0,
    ) -> None:
        self.ratio = ratio
        self._emit = emit
        self.window = window_seconds
        self.interval = interval_seconds
        self._thread_id = thread_id if thread_id is not None else threading.get_ident()
        self._context_fn = context_fn
        self._minimum_best_fps = minimum_best_fps
        self._beats = 0
        self._samples: Counter = Counter()
        self._thread_counts: Counter = Counter()
        self._window_started = perf_counter()
        self._recent_fps: list[float] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def beat(self) -> None:
        self._beats += 1

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="rate-sampler", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            sleep(self.interval)
            self.poll()

    def poll(self) -> None:
        names = {thread.ident: thread.name for thread in threading.enumerate()}
        own = threading.get_ident()
        for ident, frame in sys._current_frames().items():
            if ident == own:
                continue
            depth = _STACK_DEPTH if ident == self._thread_id else 4
            stack = []
            while frame is not None and len(stack) < depth:
                code = frame.f_code
                stack.append(
                    f"{frame.f_globals.get('__name__', '?')}.{getattr(code, 'co_qualname', code.co_name)}:{frame.f_lineno}"
                )
                frame = frame.f_back
            name = "main" if ident == self._thread_id else names.get(ident, str(ident))
            self._thread_counts[name] += 1
            self._samples[(name, tuple(stack[:_REPORT_FRAMES]))] += 1
        now = perf_counter()
        elapsed = now - self._window_started
        if elapsed < self.window:
            return
        fps = self._beats / elapsed
        best = max(self._recent_fps[-15:], default=0.0)
        if best >= self._minimum_best_fps and fps < self.ratio * best:
            self._report(fps, best, elapsed)
        self._recent_fps.append(fps)
        self._recent_fps = self._recent_fps[-30:]
        self._beats = 0
        self._samples = Counter()
        self._thread_counts = Counter()
        self._window_started = now

    def _report(self, fps: float, best: float, elapsed: float) -> None:
        total = sum(self._thread_counts.values()) or 1
        shares = ", ".join(f"{name}={100 * count // total}%" for name, count in self._thread_counts.most_common())
        by_thread: dict[str, list] = {}
        for (name, stack), count in self._samples.most_common():
            by_thread.setdefault(name, [])
            if len(by_thread[name]) < 3:
                by_thread[name].append(f"{count} " + " <- ".join(stack))
        lines = " || ".join(f"[{name}] " + " | ".join(entries) for name, entries in by_thread.items())
        extra = ""
        if self._context_fn is not None:
            try:
                extra = f" {self._context_fn()}"
            except Exception as error:
                extra = f" context_unavailable={type(error).__name__}"
        self._emit(
            f"SLOW_RATE: fps={fps:.0f} best_recent={best:.0f} window_s={elapsed:.1f}{extra} "
            f"thread_samples=[{shares}] stacks=[{lines}]"
        )


_sampler: StallSampler | None = None
_rate_sampler: RateSampler | None = None


def configured_threshold_seconds() -> float | None:
    raw = os.environ.get("POKEBOT_STALL_SAMPLER_MS")
    try:
        value = float(raw) if raw else 0.0
    except ValueError:
        return None
    return value / 1000.0 if value > 0 else None


def start_from_environment(
    emit: Callable[[str], None], context_fn: Callable[[], str] | None = None
) -> StallSampler | None:
    """Start the sampler on the calling (main) thread when the environment asks for it."""

    global _sampler
    threshold = configured_threshold_seconds()
    if threshold is None or _sampler is not None:
        return _sampler
    _sampler = StallSampler(threshold, emit, context_fn=context_fn)
    _sampler.start()
    return _sampler


def start_rate_from_environment(
    emit: Callable[[str], None], context_fn: Callable[[], str] | None = None
) -> RateSampler | None:
    global _rate_sampler
    raw = os.environ.get("POKEBOT_SLOW_RATE_RATIO")
    try:
        ratio = float(raw) if raw else 0.0
    except ValueError:
        ratio = 0.0
    if not 0.0 < ratio < 1.0 or _rate_sampler is not None:
        return _rate_sampler
    _rate_sampler = RateSampler(ratio, emit, context_fn=context_fn)
    _rate_sampler.start()
    return _rate_sampler


# The interpreter hands the GIL to a waiting thread only every ``sys.getswitchinterval()`` (5 ms by default). The
# emulator thread releases the GIL on every frame step, so a CPU-bound background search (route analysis, readiness
# assessment, navigation) takes it and the frame thread then waits up to 5 ms to get it back, several times per
# frame. Measured with a stand-in loop: 1,760 frames/s alone, 150 with a busy background thread, 494 with the 1 ms
# yield per 5 ms of work, and 1,402 with a 0.2 ms switch interval plus that yield, while the background thread
# keeps 92% of its throughput. That is the half-speed frame rate seen entering Route 103 (where the route and
# readiness workers run).
DEFAULT_SWITCH_INTERVAL_SECONDS = 0.0002


def configure_switch_interval() -> float:
    """Apply ``POKEBOT_SWITCH_INTERVAL_MS`` (default 0.2) and return the interval now in effect."""

    raw = os.environ.get("POKEBOT_SWITCH_INTERVAL_MS")
    try:
        interval = float(raw) / 1000.0 if raw else DEFAULT_SWITCH_INTERVAL_SECONDS
    except ValueError:
        interval = DEFAULT_SWITCH_INTERVAL_SECONDS
    if interval <= 0:
        interval = DEFAULT_SWITCH_INTERVAL_SECONDS
    sys.setswitchinterval(interval)
    return sys.getswitchinterval()


def beat() -> None:
    if _sampler is not None:
        _sampler.beat()
    if _rate_sampler is not None:
        _rate_sampler.beat()


__all__ = [
    "DEFAULT_SWITCH_INTERVAL_SECONDS",
    "configure_switch_interval",
    "RateSampler",
    "start_rate_from_environment",
    "StallSampler",
    "beat",
    "capture_stack",
    "configured_threshold_seconds",
    "start_from_environment",
]
