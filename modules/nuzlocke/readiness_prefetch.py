"""Ask for the next mandatory trainer's readiness before the bot gets there, so the gate finds the answer waiting.

The trainer-readiness gate used to ask for its assessment only when the trainer's objective was mounted, and the bot
stood still until it came back (supervised run 8: seconds to 25 s before the Lyle fight, at 500+ fps). The next mandatory
checkpoint in campaign order is known long before that, so while the bot travels, trains or recovers this requests the
assessment against the live party in the background. The request is the gate's own call (same checkpoint, same experience
reward), so its answer lands in the same caches the gate reads: a whole-party hit if the party is unchanged on arrival,
and otherwise only the members whose state changed are searched again (see ``trainer_readiness._line_cache``).

It never blocks: a background assessment answers ``pending`` immediately, and nothing here raises into the controller.
"""

from __future__ import annotations

import time
from typing import Callable, Iterable

from modules.nuzlocke.campaign_state import FactStatus

DEFAULT_INTERVAL_SECONDS = 3.0


def _is_cleared(campaign_facts, checkpoint) -> bool:
    fact_name = getattr(checkpoint, "clearance_fact", None)
    if campaign_facts is None or not isinstance(fact_name, str):
        return False
    fact = getattr(campaign_facts, fact_name, None)
    return fact is not None and fact.status is FactStatus.KNOWN and fact.value is True


def next_uncleared_mandatory_checkpoint(campaign_facts, checkpoints: Iterable, resolver: Callable | None = None):
    """The first uncleared mandatory checkpoint in campaign order with a known roster, or ``None``.

    An unresolved roster stops the search instead of skipping ahead to a later trainer, as ``trainer_ceiling`` does.
    """

    for checkpoint in checkpoints:
        if not getattr(checkpoint, "mandatory", False) or _is_cleared(campaign_facts, checkpoint):
            continue
        if getattr(checkpoint, "party", ()):
            return checkpoint
        if resolver is None:
            return None
        try:
            resolved = resolver(checkpoint)
        except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError, IndexError):
            return None
        return resolved if resolved is not None and getattr(resolved, "party", ()) else None
    return None


class ReadinessPrefetcher:
    """Requests the next mandatory trainer's assessment at most every ``interval_seconds`` of wall time."""

    def __init__(
        self, *, interval_seconds: float = DEFAULT_INTERVAL_SECONDS, clock: Callable[[], float] = time.monotonic
    ):
        self.interval_seconds = interval_seconds
        self._clock = clock
        self._last = None
        self.requests = 0

    def poll(
        self,
        *,
        enabled: bool,
        campaign_facts,
        party_provider: Callable,
        assess: Callable,
        checkpoints: Iterable,
        resolver: Callable | None = None,
        expected_exp: Callable | None = None,
    ):
        """Returns the checkpoint whose assessment was requested, or ``None`` (disabled, too soon, or nothing to ask)."""

        if not enabled:
            return None
        now = self._clock()
        if self._last is not None and now - self._last < self.interval_seconds:
            return None
        self._last = now
        try:
            checkpoint = next_uncleared_mandatory_checkpoint(campaign_facts, checkpoints, resolver)
            if checkpoint is None:
                return None
            party = party_provider()
            if not party:
                return None
            assess(checkpoint, party, expected_exp=expected_exp(checkpoint) if expected_exp is not None else None)
        except Exception:  # a prefetch is an aid and must never raise into the controller
            return None
        self.requests += 1
        return checkpoint


__all__ = ["DEFAULT_INTERVAL_SECONDS", "ReadinessPrefetcher", "next_uncleared_mandatory_checkpoint"]
