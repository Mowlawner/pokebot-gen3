"""Notice two objectives that keep replacing each other with nothing changing, and say which one to commit to.

Supervised run 181116 spent 140k frames at one Viridian Forest tile while the frontier alternated ``prepare_brock`` and a Poké Ball pickup every
30 frames: each refresh picked one, the other's precondition then failed, the next refresh picked the other. Every step was individually
reasonable, so no per-objective failure counter ever fired. The only observable fact is the pattern itself: the same two objectives swapping while
the party's experience, the story and the badge count stay put.

Pure bookkeeping. The caller feeds in each selection and a progress key; the guard answers with an :class:`Oscillation` once the pattern holds,
and ``commit_to`` names the objective to keep (mandatory work first, then readiness, then opportunistic work).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

DEFAULT_WINDOW = 12
DEFAULT_MIN_SWAPS = 6


def priority(objective_id: str | None) -> int:
    """Higher wins. Required and safety work outranks preparation, preparation outranks a hunt, a hunt outranks a pickup."""

    text = str(objective_id or "")
    if text.startswith("collect_item:"):
        return 1
    if text.startswith("obtain_encounter"):
        return 2
    if text.startswith("prepare_"):
        return 3
    return 4  # a story, boss or safety objective: mandatory


@dataclass(frozen=True, slots=True)
class Oscillation:
    first: str
    second: str
    swaps: int
    commit_to: str
    give_up: str

    def describe(self) -> str:
        return (
            f"{self.first!r} and {self.second!r} swapped {self.swaps} times in the last refreshes with no progress; "
            f"committing to {self.commit_to!r}, setting {self.give_up!r} aside until the campaign makes progress"
        )


class OscillationGuard:
    """Watches the selected objective at every refresh."""

    def __init__(self, window: int = DEFAULT_WINDOW, min_swaps: int = DEFAULT_MIN_SWAPS) -> None:
        self.window = int(window)
        self.min_swaps = int(min_swaps)
        self._history: deque = deque(maxlen=self.window)

    def reset(self) -> None:
        self._history.clear()

    def observe(self, objective_id: str | None, progress_key) -> Oscillation | None:
        """Record this refresh's selection. ``None`` objectives (a terminal or empty refresh) are not selections and are ignored."""

        if objective_id is None:
            return None
        if self._history and self._history[-1][1] != progress_key:
            self._history.clear()  # something changed: whatever came before is not the same situation
        self._history.append((objective_id, progress_key))
        if len(self._history) < self.window:
            return None
        ids = [entry[0] for entry in self._history]
        distinct = sorted(set(ids))
        if len(distinct) != 2:
            return None
        swaps = sum(1 for before, after in zip(ids, ids[1:]) if before != after)
        if swaps < self.min_swaps:
            return None
        first, second = distinct
        keep, drop = (first, second) if priority(first) >= priority(second) else (second, first)
        self._history.clear()
        return Oscillation(first, second, swaps, keep, drop)


__all__ = ["DEFAULT_MIN_SWAPS", "DEFAULT_WINDOW", "Oscillation", "OscillationGuard", "priority"]
