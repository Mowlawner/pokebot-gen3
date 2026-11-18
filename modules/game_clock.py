"""Game time: emulator frames at 60 per second, independent of how fast the emulator runs.

Watchdog thresholds written in wall-clock seconds meant different things at 1x, unthrottled and under CPU load (a 180 s
stall limit was 10,800 frames at 1x but 27,000 at 150 frames per second). Stall detectors that ask "has the game
shown any progress for this long" use this clock instead, so the same threshold means the same amount of game.
Latency diagnostics (slow steps, search budgets) stay on the wall clock on purpose: they measure real time.

Battle time is paused, not reset. The campaign controller is not stepped while a battle runs, so a long trainer fight
looked like 30 s of controller idleness to the step-gap check and like stalled progress to the stall watchdogs
(supervised runs 4 and 5). ``active_game_seconds`` excludes the time spent in battle; ``battle_wall_seconds`` is the
same for wall time. A watchdog that is not reset by a battle still catches a loop that keeps entering and leaving
battles without progress (flee, train, flee), because only the time inside the battles is excluded.
"""

from __future__ import annotations

import time

FRAMES_PER_SECOND = 60.0
# A single battle never pauses the clock for longer than this. A battle that somehow never reports its end must not
# hide a real stall forever (a long trainer fight is a few game-minutes at most).
MAX_BATTLE_PAUSE_FRAMES = 20 * 60 * FRAMES_PER_SECOND

_paused_frames = 0.0
_paused_wall = 0.0
_open_since_frame: float | None = None
_open_since_wall: float | None = None


def _frame() -> float:
    try:
        from modules.context import context

        return float(context.frame)
    except Exception:  # a clock must never raise
        return 0.0


def game_seconds() -> float:
    """Seconds of game time elapsed (emulator frames / 60); 0.0 before the emulator runs."""

    return _frame() / FRAMES_PER_SECOND


def battle_started() -> None:
    """A battle began. Time in it is excluded from ``active_game_seconds`` until ``battle_ended``."""

    global _open_since_frame, _open_since_wall
    if _open_since_frame is None:
        _open_since_frame = _frame()
        _open_since_wall = time.monotonic()


def battle_ended() -> None:
    """The battle that ``battle_started`` opened ended (a no-op if none is open)."""

    global _paused_frames, _paused_wall, _open_since_frame, _open_since_wall
    if _open_since_frame is None:
        return
    _paused_frames += min(MAX_BATTLE_PAUSE_FRAMES, max(0.0, _frame() - _open_since_frame))
    _paused_wall += max(0.0, time.monotonic() - (_open_since_wall or time.monotonic()))
    _open_since_frame = None
    _open_since_wall = None


def _paused_frame_total() -> float:
    total = _paused_frames
    if _open_since_frame is not None:
        total += min(MAX_BATTLE_PAUSE_FRAMES, max(0.0, _frame() - _open_since_frame))
    return total


def active_game_seconds() -> float:
    """Game seconds outside battles: what the stall watchdogs measure."""

    return max(0.0, _frame() - _paused_frame_total()) / FRAMES_PER_SECOND


def battle_wall_seconds() -> float:
    """Wall seconds spent in battle so far (including one still open); for the step-gap check."""

    total = _paused_wall
    if _open_since_wall is not None:
        total += max(0.0, time.monotonic() - _open_since_wall)
    return total


def reset() -> None:
    """Forget all battle time (a fresh run or a test)."""

    global _paused_frames, _paused_wall, _open_since_frame, _open_since_wall
    _paused_frames = _paused_wall = 0.0
    _open_since_frame = _open_since_wall = None


__all__ = [
    "FRAMES_PER_SECOND",
    "MAX_BATTLE_PAUSE_FRAMES",
    "active_game_seconds",
    "battle_ended",
    "battle_started",
    "battle_wall_seconds",
    "game_seconds",
    "reset",
]
