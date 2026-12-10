"""Notice a training plan that the live battles do not carry out, and release its targets (a flagged exception).

The plan is a model: it can say a trainee trains alone while the live decision flees every fight (supervised run 9: 42 of
the first ~65 encounters were run from, nobody gained experience). Whatever the cause, the observation is the same: encounter
after encounter and no experience. After ``DEFAULT_LIMIT`` such encounters in a row the targets are released so the blocked
members may fight again, and the release is logged with its reason. This is the last rung of the fallback ladder (cheapest
flagged plan); it never replaces fixing the plan, it bounds what a wrong one can cost.
"""

from __future__ import annotations

DEFAULT_LIMIT = 6
# Experience is also judged over a window: supervised run 181116 fled 53 of its first 60 Route 1 encounters at one tile, but a win now and then reset the
# consecutive count before it reached ``DEFAULT_LIMIT``, so nothing fired. A run of encounters in which nearly all gave nothing is the same fact.
DEFAULT_WINDOW = 10
DEFAULT_WINDOW_FRUITLESS = 8


class FruitlessEncounterTracker:
    """Counts consecutive encounters in which the party's total experience did not change."""

    def __init__(
        self, limit: int = DEFAULT_LIMIT, window: int = DEFAULT_WINDOW, window_fruitless: int = DEFAULT_WINDOW_FRUITLESS
    ) -> None:
        self.limit = int(limit)
        self.window = int(window)
        self.window_fruitless = int(window_fruitless)
        self._started: int | None = None
        self.fruitless = 0
        self._recent: list[bool] = []  # per recent encounter: whether it gained experience
        self.triggered = (
            False  # set when ``end`` reports a loop; ``consume_trigger`` hands it to whoever releases the plan
        )

    def begin(self, total_experience: int | None) -> None:
        self._started = total_experience

    def end(self, total_experience: int | None) -> bool:
        """Record the encounter; ``True`` once ``limit`` fruitless encounters have come in a row, or ``window_fruitless`` of the last ``window``."""

        if self._started is None or total_experience is None:
            return False  # unknown is not evidence
        gained = total_experience > self._started
        self.fruitless = 0 if gained else self.fruitless + 1
        self._recent = (self._recent + [gained])[-self.window :]
        self._started = None
        loop = self.fruitless >= self.limit or self.windowed_fruitless >= self.window_fruitless
        self.triggered = self.triggered or loop
        return loop

    def consume_trigger(self) -> bool:
        """Whether a loop was reported since the last call (the campaign mode counts the battles, the preparation loop releases the plan)."""

        triggered, self.triggered = self.triggered, False
        return triggered

    @property
    def windowed_fruitless(self) -> int:
        """Fruitless encounters among the last ``window`` (only once the window is full)."""

        return self._recent.count(False) if len(self._recent) >= self.window else 0

    def reset(self) -> None:
        self._started = None
        self.fruitless = 0
        self.triggered = False
        self._recent = []


__all__ = ["DEFAULT_LIMIT", "DEFAULT_WINDOW", "DEFAULT_WINDOW_FRUITLESS", "FruitlessEncounterTracker"]
