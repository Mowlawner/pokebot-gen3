"""Run the battle search in a worker process, so it does not share the interpreter lock with the frame loop.

On a worker thread a boss search got about 43% of a core (BATTLE_PLAN_LATENCY: 10.4 s wall for a 4.5 s CPU budget) while the emulator thread competed for
the lock. A process gets all of one core: the same search, with the same CPU-time budget and so the same decision, answers in roughly its CPU time.

The pool is optional by construction: it is used only once a warm-up job has completed (the first search never waits on a process starting), and a
context or decision that cannot cross the process boundary, a broken pool, or any worker error makes the caller use its thread path instead.
"""

from __future__ import annotations

import multiprocessing
import os
import pickle
import threading
from concurrent.futures import Future, ProcessPoolExecutor
from typing import Any

_lock = threading.Lock()
_executor: ProcessPoolExecutor | None = None
_warm: Future | None = None
_disabled_reason: str | None = None


def _exit_with_parent() -> None:
    parent = multiprocessing.parent_process()
    if parent is None:
        return

    def watch() -> None:
        parent.join()
        os._exit(0)

    threading.Thread(target=watch, name="exit-with-parent", daemon=True).start()


def _warm_up() -> bool:
    from modules import battle_planner  # noqa: F401 - the import is the warm-up

    return True


def _plan(planner_context):
    from modules.battle_planner import BattlePlanner

    return BattlePlanner().plan(planner_context)


def start() -> None:
    """Create the worker and begin its warm-up (idempotent; never raises)."""

    global _executor, _warm, _disabled_reason
    with _lock:
        if _executor is not None or _disabled_reason is not None:
            return
        try:
            _executor = ProcessPoolExecutor(
                max_workers=1, mp_context=multiprocessing.get_context("spawn"), initializer=_exit_with_parent
            )
            _warm = _executor.submit(_warm_up)
        except Exception as error:  # a platform that cannot spawn keeps the thread path
            _disabled_reason = f"{type(error).__name__}: {error}"
            _executor = None


def disabled_reason() -> str | None:
    return _disabled_reason


def disable(reason: str) -> None:
    global _disabled_reason
    _disabled_reason = reason


def ready() -> bool:
    """Whether a search can go to the process now (the worker is up and warm)."""

    start()
    if _executor is None or _warm is None or not _warm.done():
        return False
    if _warm.exception() is not None:
        disable(f"warm-up failed: {_warm.exception()!r}")
        return False
    return True


def submit(planner_context) -> Future | None:
    """Send ``planner_context`` to the worker, or return None (caller falls back) when it cannot be sent."""

    if not ready():
        return None
    try:
        pickle.dumps(planner_context)  # surface an unpicklable context here, not as an opaque worker failure
    except Exception as error:
        _note_unpicklable(error)
        return None
    try:
        return _executor.submit(_plan, planner_context)
    except Exception as error:  # a broken pool
        disable(f"submit failed: {error!r}")
        return None


_reported: set[str] = set()


def _note_unpicklable(error: Exception) -> None:
    text = f"{type(error).__name__}: {str(error)[:160]}"
    if text in _reported:
        return
    _reported.add(text)
    from modules.console import print_always

    print_always(
        lambda: f"BATTLE_SEARCH_POOL: context cannot be sent to the worker process ({text}); using the thread path"
    )


def shutdown() -> None:
    global _executor, _warm
    with _lock:
        if _executor is not None:
            _executor.shutdown(wait=False, cancel_futures=True)
        _executor, _warm = None, None
