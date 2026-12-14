"""Name the code that holds the frame thread: a decorator that logs any call slower than a threshold.

Run 131851 stood still at one tile for 11,000 frames and the stall report's stack sampled the main thread inside a trainee assessment; a
resume from the same state did not stall, but its first controller step was a 9.6 s recovery-route calculation. Nothing recorded which call
was slow, so the cause could not be told apart. ``CAMPAIGN_SLOW_CALL`` lines (``print_always``, so they reach the events file) give the
name, the seconds and how often it has happened.
"""

from __future__ import annotations

import functools
from collections import Counter
from time import perf_counter

from modules.console import print_always

DEFAULT_THRESHOLD_SECONDS = 0.5
_counts: Counter = Counter()


def slow_call(name: str | None = None, threshold: float = DEFAULT_THRESHOLD_SECONDS):
    def decorate(function):
        label = name or f"{function.__module__}.{function.__qualname__}"

        @functools.wraps(function)
        def wrapper(*args, **kwargs):
            started = perf_counter()
            try:
                return function(*args, **kwargs)
            finally:
                elapsed = perf_counter() - started
                if elapsed >= threshold:
                    _counts[label] += 1
                    print_always(
                        lambda: f"CAMPAIGN_SLOW_CALL: call={label!r} elapsed_s={elapsed:.2f} occurrence={_counts[label]}"
                    )

        return wrapper

    return decorate
