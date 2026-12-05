"""A short memory of what the bot was just doing, printed with a stall report.

Runs 131851, 163259 and 194517 each ended in a stall whose cause the normal log could not show: the console panels are throttled, and the events file
does not carry navigation searches. A stall report now ends with this ring: the last navigation searches (start, goal, result, and which code asked),
repeats folded into a count, so a loop such as "zero-action map goal, 11,000 times" is visible in one line.
"""

from __future__ import annotations

import os
import traceback
from collections import deque

_records: deque = deque(maxlen=60)
_SKIP_FILES = ("console.py", "navigation.py", "world_navigation.py", "stutter_trace.py", "profiler.py", "debug.py", "recent_activity.py", "threading.py")


def caller_summary(limit: int = 2) -> str:
    """The nearest code, outside the navigation machinery, that asked for a search: ``file:function`` for the first ``limit`` frames."""

    names = []
    for frame in reversed(traceback.extract_stack()[:-1]):
        base = os.path.basename(frame.filename)
        if base in _SKIP_FILES or "site-packages" in frame.filename or "concurrent" in frame.filename:
            continue
        names.append(f"{base.removesuffix('.py')}.{frame.name}")
        if len(names) >= limit:
            break
    return "<-".join(names) or "unknown"


def note(kind: str, text: str, frame=None) -> None:
    """Remember one thing; an identical record in a row is counted, not repeated."""

    if _records and _records[-1][0] == kind and _records[-1][1] == text:
        _records[-1][2] += 1
        _records[-1][3] = frame
        return
    _records.append([kind, text, 1, frame])


def summary(limit: int = 12) -> str:
    items = list(_records)[-limit:]
    return " | ".join(f"{kind}{f' @{frame}' if frame is not None else ''}: {text}" + (f" x{count}" if count > 1 else "") for kind, text, count, frame in items) or "nothing recorded"


def clear() -> None:
    _records.clear()
