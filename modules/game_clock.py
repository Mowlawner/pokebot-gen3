"""Game time: emulator frames at 60 per second, independent of how fast the emulator runs.

Watchdog thresholds written in wall-clock seconds meant different things at 1x, unthrottled and under CPU load (a 180 s
stall limit was 10,800 frames at 1x but 27,000 at 150 frames per second). Stall detectors that ask "has the game
shown any progress for this long" use this clock instead, so the same threshold means the same amount of game.
Latency diagnostics (slow steps, step gaps, search budgets) stay on the wall clock on purpose: they measure real time.
"""

from __future__ import annotations

FRAMES_PER_SECOND = 60.0


def game_seconds() -> float:
    """Seconds of game time elapsed (emulator frames / 60); 0.0 before the emulator runs."""

    try:
        from modules.context import context

        return float(context.frame) / FRAMES_PER_SECOND
    except Exception:  # a clock must never raise
        return 0.0


__all__ = ["FRAMES_PER_SECOND", "game_seconds"]
