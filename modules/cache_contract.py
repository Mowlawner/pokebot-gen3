"""A small cache that only keeps final answers and says why it dropped anything.

Several live stalls were a cache holding something that was not an answer: a pending result stored as if settled (run
35), a verdict that outlived the fact it described (runs 30 and 36), evidence with no owner (run 31). ``ContractCache``
makes the contract explicit: a value is stored only if ``is_final(value)`` says so, every drop and invalidation is
counted with its reason, and the cache stays dict-like so existing callers do not change.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Callable, Iterator


class ContractCache:
    def __init__(self, name: str, *, limit: int = 256, is_final: Callable[[Any], bool] = lambda value: True) -> None:
        self.name = name
        self.limit = limit
        self._is_final = is_final
        self._items: dict = {}
        self.rejected = 0
        self.evictions = 0
        self.invalidations: Counter = Counter()

    def __contains__(self, key) -> bool:
        return key in self._items

    def __getitem__(self, key):
        return self._items[key]

    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self) -> Iterator:
        return iter(self._items)

    def get(self, key, default=None):
        return self._items.get(key, default)

    def __setitem__(self, key, value) -> None:
        self.put(key, value)

    def put(self, key, value) -> bool:
        """Store ``value`` if it is final; return whether it was stored."""

        if not self._is_final(value):
            self.rejected += 1
            return False
        if key not in self._items and len(self._items) >= self.limit:
            self._items.clear()
            self.evictions += 1
        self._items[key] = value
        return True

    def clear(self, reason: str = "cleared") -> None:
        self.invalidations[reason] += len(self._items) or 1
        self._items.clear()

    def invalidate(self, reason: str, predicate: Callable[[Any, Any], bool] | None = None) -> int:
        """Drop every entry (or those where ``predicate(key, value)`` is true); return how many."""

        doomed = [key for key, value in self._items.items() if predicate is None or predicate(key, value)]
        for key in doomed:
            del self._items[key]
        self.invalidations[reason] += len(doomed)
        return len(doomed)

    def stats(self) -> dict:
        return {
            "name": self.name,
            "size": len(self._items),
            "rejected": self.rejected,
            "evictions": self.evictions,
            "invalidations": dict(self.invalidations),
        }


__all__ = ["ContractCache"]
