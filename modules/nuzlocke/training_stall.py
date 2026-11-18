"""Notice a training plan that the live battles do not carry out, and release its targets (a flagged exception).

The plan is a model: it can say a trainee trains alone while the live decision flees every fight (supervised run 9: 42 of
the first ~65 encounters were run from, nobody gained experience). Whatever the cause, the observation is the same: encounter
after encounter and no experience. After ``DEFAULT_LIMIT`` such encounters in a row the targets are released so the blocked
members may fight again, and the release is logged with its reason. This is the last rung of the fallback ladder (cheapest
flagged plan); it never replaces fixing the plan, it bounds what a wrong one can cost.
"""

from __future__ import annotations

DEFAULT_LIMIT = 6


class FruitlessEncounterTracker:
    """Counts consecutive encounters in which the party's total experience did not change."""

    def __init__(self, limit: int = DEFAULT_LIMIT) -> None:
        self.limit = int(limit)
        self._started: int | None = None
        self.fruitless = 0

    def begin(self, total_experience: int | None) -> None:
        self._started = total_experience

    def end(self, total_experience: int | None) -> bool:
        """Record the encounter; ``True`` once ``limit`` fruitless encounters have come in a row."""

        if self._started is None or total_experience is None:
            return False  # unknown is not evidence
        if total_experience > self._started:
            self.fruitless = 0
        else:
            self.fruitless += 1
        self._started = None
        return self.fruitless >= self.limit

    def reset(self) -> None:
        self._started = None
        self.fruitless = 0


__all__ = ["DEFAULT_LIMIT", "FruitlessEncounterTracker"]
