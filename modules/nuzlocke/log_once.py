"""One normal-level log line per distinct decision.

Several campaign decisions are re-made every refresh with the same answer (a route choice, a gate verdict, a restored engagement). A line per
refresh would bury the log; a trace-only line is invisible in a routine run. ``log_once(key, message)`` prints the first time a key is seen
and again only when the key changes, so a run's log shows each decision once, in order, and ``tools/analyze_run.py`` style filters can find it.
The key set is bounded (oldest dropped), and a failing message never breaks the caller.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Callable

_LIMIT = 512
_seen: "OrderedDict[object, None]" = OrderedDict()


def log_once(key, message: str | Callable[[], str]) -> bool:
    """Print ``message`` the first time ``key`` is seen; returns whether it printed."""

    if key in _seen:
        _seen.move_to_end(key)
        return False
    _seen[key] = None
    while len(_seen) > _LIMIT:
        _seen.popitem(last=False)
    try:
        from modules.console import print_always

        print_always(message)
    except Exception:  # logging must never break a decision
        return False
    return True


def reset() -> None:
    _seen.clear()
