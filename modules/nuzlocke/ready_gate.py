"""Ask "is the party ready?" once per party state, but keep asking while the answer is not final.

The boss assessment runs in the background: for a new party state it first answers "unknown". The preparation loop used to cache that "no"
for the party's signature (species, levels, HP flags) and not ask again until the signature changed, so a guaranteed win stayed unseen while
the party trained on (supervised run 112455: 59,000 frames from 843k to 903k, with the assessment unknown the whole time). An unsettled answer
is re-asked every ``REASK_FRAMES``; a settled one (ready, or a proven "not ready") is kept until the signature changes.
"""

from __future__ import annotations

REASK_FRAMES = 60


class ReadyGate:
    def __init__(self) -> None:
        self.signature = None
        self.ready = False
        self._pending = False
        self._asked_at: int | None = None

    def ask(self, signature, check, frame: int) -> bool:
        """The cached answer for ``signature``; re-asks ``check`` when the signature changed or the last answer was still unsettled."""

        changed = signature != self.signature
        stale = self._pending and (self._asked_at is None or frame - self._asked_at >= REASK_FRAMES)
        if not (changed or stale):
            return self.ready
        self.signature = signature
        self._asked_at = frame
        try:
            self.ready = bool(check())
        except (AttributeError, IndexError, KeyError, RuntimeError, TypeError, ValueError):
            self.ready = False
        settled = getattr(check, "settled", None)
        self._pending = (not self.ready) and callable(settled) and not _settled(settled)
        return self.ready


def _settled(settled) -> bool:
    try:
        return bool(settled())
    except (AttributeError, IndexError, KeyError, RuntimeError, TypeError, ValueError):
        return False
