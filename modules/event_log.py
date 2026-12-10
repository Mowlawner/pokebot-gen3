"""A structured, timestamped record of the campaign's decisive events.

The console log is Rich panels with frame numbers and no wall-clock time, which made every stall investigation guess at
durations and parse boxes with regular expressions. Every ``print_always`` record whose text starts with an upper-case
``KIND:`` now also becomes one JSON line (``events.jsonl`` in the profile directory, or ``POKEBOT_EVENT_LOG``) with a
wall-clock time, a monotonic time, the emulator frame, the kind, the text and best-effort ``key=value`` fields.
``tools/analyze_run.py`` summarizes a file. Nothing here changes behavior and every failure is swallowed.
"""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic

_KIND = re.compile(r"^([A-Z][A-Z0-9_]{3,}):")
_PAIR = re.compile(r"(\w+)=('[^']*'|\"[^\"]*\"|\([^)]*\)|\[[^\]]*\]|[^\s,;|]+)")
_MAX_TEXT = 4000

_lock = threading.Lock()
_listeners: list = (
    []
)  # callables ``(kind, fields, text)`` told about every ``KIND:`` record, whether or not a log file is open
_handle = None
_path: Path | None = None
_started = monotonic()


def configure(path: str | Path | None) -> Path | None:
    """Open ``path`` for appending (``None`` closes and disables). Returns the active path."""

    global _handle, _path
    with _lock:
        if _handle is not None:
            try:
                _handle.close()
            except OSError:
                pass
        _handle, _path = None, None
        if path is None:
            return None
        try:
            _path = Path(path)
            _handle = open(_path, "a", encoding="utf-8", buffering=1)
        except OSError:
            _handle, _path = None, None
        return _path


def configure_from_environment(default_directory: Path | None = None) -> Path | None:
    target = os.environ.get("POKEBOT_EVENT_LOG")
    if target:
        return configure(target)
    if default_directory is not None:
        return configure(Path(default_directory) / "events.jsonl")
    return None


def add_listener(listener) -> None:
    """Call ``listener(kind, fields, text)`` for every ``KIND: ...`` record (the narrator uses this). Listener errors are swallowed."""

    if listener not in _listeners:
        _listeners.append(listener)


def remove_listener(listener) -> None:
    if listener in _listeners:
        _listeners.remove(listener)


def parse_fields(text: str) -> dict[str, str]:
    return {key: value.strip("'\"") for key, value in _PAIR.findall(text)}


def record_text(text: str, frame: int | None = None) -> bool:
    """Record ``text`` if it is a ``KIND: ...`` event and logging is enabled. Returns whether a line was written."""

    handle = _handle
    if handle is None and not _listeners:
        return False
    match = _KIND.match(text)
    if match is None:
        return False
    if _listeners:
        flat_text = " ".join(text.split())
        fields = parse_fields(flat_text[match.end() :])
        for listener in tuple(_listeners):
            try:
                listener(match.group(1), fields, flat_text[:_MAX_TEXT])
            except Exception:  # a listener must never break the run
                pass
    if handle is None:
        return False
    try:
        if frame is None:
            from modules.context import context

            frame = getattr(context, "frame", None)
        flat = " ".join(text.split())
        line = json.dumps(
            {
                "t": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "mono": round(monotonic() - _started, 3),
                "frame": frame,
                "kind": match.group(1),
                "fields": parse_fields(flat[match.end() :]),
                "text": flat[:_MAX_TEXT],
            },
            sort_keys=True,
        )
        with _lock:
            handle.write(line + "\n")
        return True
    except Exception:  # an event log must never break the run
        return False


__all__ = ["add_listener", "configure", "configure_from_environment", "parse_fields", "record_text", "remove_listener"]
