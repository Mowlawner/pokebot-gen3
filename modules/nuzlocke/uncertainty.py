"""A deadline for "unknown": the same unknown with the same inputs for too long is a failure, not a wait.

``Availability.UNKNOWN`` and the readiness reasons built on it (``RECOVERY_CAPABILITY_UNKNOWN``, ``RECOVERY_UNAVAILABLE``, ...) are meant to clear
by themselves. Some are permanent: a search that failed from this tile fails again from this tile, and a timer that re-asks it with the same
inputs gets the same answer. Live runs 31, 66 and 67 each idled for minutes on exactly that. The tracker answers one question for a parked
state: has it been unchanged long enough that waiting is no longer a plan? It does not decide what to do next (``fallback_ladder`` does).

Pure: the clock is a parameter.
"""

from __future__ import annotations

from dataclasses import dataclass
from time import monotonic
from typing import Callable, Hashable


@dataclass(frozen=True, slots=True)
class UncertaintyVerdict:
    expired: bool
    age_seconds: float


class UncertaintyTracker:
    """Per key, the time its signature has been unchanged. A changed signature (the player moved, the party changed) restarts the clock."""

    def __init__(self, clock: Callable[[], float] = monotonic) -> None:
        self._clock = clock
        self._seen: dict[Hashable, tuple[Hashable, float]] = {}

    def observe(self, key: Hashable, signature: Hashable, *, deadline_seconds: float) -> UncertaintyVerdict:
        now = self._clock()
        previous = self._seen.get(key)
        if previous is None or previous[0] != signature:
            self._seen[key] = (signature, now)
            return UncertaintyVerdict(False, 0.0)
        age = now - previous[1]
        return UncertaintyVerdict(age >= deadline_seconds, age)

    def restart(self, key: Hashable) -> None:
        """Start the deadline over for ``key`` (after an escalation, so the next one waits its own full deadline)."""

        previous = self._seen.get(key)
        if previous is not None:
            self._seen[key] = (previous[0], self._clock())

    def clear(self, key: Hashable | None = None) -> None:
        if key is None:
            self._seen.clear()
        else:
            self._seen.pop(key, None)


__all__ = ["UncertaintyTracker", "UncertaintyVerdict"]
