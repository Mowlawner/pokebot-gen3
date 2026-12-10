"""Evaluate trainer sources on worker processes, without holding the frame loop.

Choosing a preparation trainer runs one battle-readiness search per candidate source. Run in sequence on the frame
thread, six Route 104 sources froze the game for 24 s per attempt (supervised run 3). The sources are independent, so
this pool sends them to worker processes together: the wall time becomes that of the slowest source (about 6 s measured
for the same six, with identical answers), and the caller gets ``SourceEvaluationPending`` until they are done, so the
preparation loop yields frames instead of blocking.

Inputs cross the process boundary as plain values (``to_plain_member``); the answers are the same ``BattleReadiness``
the sequential path returns and enter the same assessment caches. A pool that cannot start or breaks reports
``None`` so the caller falls back to the sequential path; it never fails an evaluation.
"""

from __future__ import annotations

import dataclasses
import os
import time
from typing import Callable, Sequence

from modules.trainer_readiness import (
    BACKGROUND_ASSESSMENT_SECONDS,
    BattleReadiness,
    BattleReadinessStatus,
    _is_budget_limited,
    _live_assessment_key,
    assess_plain_job,
    cached_assessment,
    register_age_provider,
    remember_assessment,
    to_plain_member,
)

TIMEOUT_REASON = "readiness assessment exceeded its {budget:.1f}s time budget; the worker did not finish in time"


# A foreground evaluation that runs out of its budget is not an answer, and run 70 showed it never becomes one: all 49 batches ended at
# the 6 s budget, so trainer lines were never proven and the bot trained on grass for three quarters of the run. The same evaluation is
# therefore finished in the background with the long budget, and the settled answer enters the shared cache for later selections.
LATE_BUDGET_SECONDS = BACKGROUND_ASSESSMENT_SECONDS
# At most this many late jobs run at once, so they cannot starve the foreground batches of the six workers.
MAX_LATE_JOBS = 3


class SourceEvaluationPending(Exception):
    """Trainer sources are still being evaluated on the worker pool; ask again later.

    Deliberately not a ``RuntimeError``: callers that swallow runtime errors must not swallow this.
    """


def default_worker_count() -> int:
    return max(1, min(6, (os.cpu_count() or 2) - 2))


def _exit_with_parent() -> None:
    """Worker initializer: end this process when the bot ends.

    A killed or crashed bot leaves idle spawn workers (and a resource tracker) behind, because they only notice the
    call queue closing when the parent shuts the pool down cleanly (supervised run 4 left six).
    """

    import multiprocessing
    import threading

    parent = multiprocessing.parent_process()
    if parent is None:
        return

    def watch() -> None:
        parent.join()  # returns when the parent process is gone
        os._exit(0)

    threading.Thread(target=watch, name="exit-with-parent", daemon=True).start()


def _default_executor_factory(max_workers: int):
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor

    # "spawn" gives clean workers that import only what they need; the entry script is guarded by __main__.
    return ProcessPoolExecutor(
        max_workers=max_workers,
        mp_context=multiprocessing.get_context("spawn"),
        initializer=_exit_with_parent,
    )


class SourceEvaluationPool:
    def __init__(
        self,
        *,
        max_workers: int | None = None,
        executor_factory: Callable[[int], object] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_workers = max_workers or default_worker_count()
        self._factory = executor_factory or _default_executor_factory
        self._clock = clock
        self._executor = None
        self.broken = False
        self._inflight: dict = {}  # key -> (future, submitted_at, budget_seconds)
        self.submitted = 0
        self.completed = 0
        self._batch_started: float | None = None
        self._batch_submitted = 0
        self._late: dict = {}  # key -> future, the evaluations being finished with the long budget
        self._late_arrivals: list = []  # settled late answers not yet reported to ``settled_late_answer_applies``
        self.late_answers = 0
        register_age_provider(self.oldest_pending_age)

    def _late_active(self) -> int:
        for key in [key for key, future in self._late.items() if future.done()]:
            self._late.pop(key, None)
        return len(self._late)

    def _escalate(self, checkpoint, members, expected_exp, required_hp_ratio) -> None:
        """Finish a timed-out evaluation with the long budget, for the party as it was and for the same party healed.

        The healed copy is the question a later selection will ask once the party has been through a Center: the cache key holds every
        member's exact HP, so an answer for a half-hurt party would otherwise match almost nothing.
        """

        healed = tuple(dataclasses.replace(member, current_hp=member.max_hp) for member in members)
        for variant in (tuple(members), healed):
            key = _live_assessment_key(checkpoint, variant, expected_exp, required_hp_ratio)
            if key is None or key in self._late or cached_assessment(key, LATE_BUDGET_SECONDS) is not None:
                continue
            if self._late_active() >= MAX_LATE_JOBS:
                return
            try:
                future = self._ensure_executor().submit(
                    assess_plain_job,
                    checkpoint,
                    tuple(to_plain_member(member) for member in variant),
                    expected_exp,
                    required_hp_ratio,
                    LATE_BUDGET_SECONDS,
                )
            except Exception:  # a late job is a bonus; failing to start one never fails the evaluation
                return
            self._late[key] = future
            future.add_done_callback(
                self._record_late(key, (checkpoint, expected_exp, required_hp_ratio), self._clock())
            )

    def _record_late(self, key, meta, started):
        def done(future):
            try:
                result = future.result()
                remember_assessment(key, result, LATE_BUDGET_SECONDS)
                settled = not _is_budget_limited(result)
                if settled:
                    self.late_answers += 1
                    self._late_arrivals.append((key, *meta))
                from modules.console import print_always

                print_always(
                    lambda: (
                        "CAMPAIGN_LATE_ASSESSMENT: "
                        f"checkpoint={getattr(result, 'checkpoint_id', None)!r} status={getattr(result.status, 'value', result.status)!r} "
                        f"settled={settled} wall_s={self._clock() - started:.1f}"
                    )
                )
            except Exception:  # a late answer is a bonus
                pass

        return done

    def settled_late_answer_applies(self, party) -> bool:
        """Whether a settled late answer exists for the party as it is now. Each arrival is reported once, so it cannot loop.

        The preparation loop stops grass training on this and picks a source again; the pick then finds the answer in the cache.
        """

        if not self._late_arrivals:
            return False
        arrivals = []
        while self._late_arrivals:
            arrivals.append(self._late_arrivals.pop())
        try:
            from modules.trainer_readiness import live_members_with_exact_stats

            members = live_members_with_exact_stats(party)
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
            return False
        for key, checkpoint, expected_exp, ratio in arrivals:
            now = _live_assessment_key(checkpoint, members, expected_exp, ratio)
            if now == key or (now is not None and cached_assessment(now, LATE_BUDGET_SECONDS) is not None):
                return True
        return False

    def oldest_pending_age(self) -> float | None:
        now = self._clock()
        ages = [now - started for future, started, _ in self._inflight.values() if not future.done()]
        return max(ages) if ages else None

    def _ensure_executor(self):
        if self._executor is None:
            self._executor = self._factory(self._max_workers)
        return self._executor

    def executor(self):
        """The worker executor for callers that run their own jobs on the pool, or ``None`` once the pool is unusable."""

        if self.broken:
            return None
        try:
            return self._ensure_executor()
        except Exception:
            self.broken = True
            return None

    def warm(self) -> None:
        """Start every worker and import the readiness module in it now, so the first real assessment is not the slow one."""

        from modules.trainer_readiness import warm_worker

        executor = self.executor()
        if executor is None:
            return
        try:
            for _ in range(self._max_workers):
                executor.submit(warm_worker)
        except Exception:
            self.broken = True

    def shutdown(self) -> None:
        executor, self._executor = self._executor, None
        if executor is not None:
            try:
                executor.shutdown(wait=False, cancel_futures=True)
            except Exception:  # shutting down must never raise into the caller
                pass

    def evaluate_many(
        self,
        requests: Sequence[tuple[object, Sequence[object], int | None]],
        *,
        required_hp_ratio: float = 0.5,
        per_source_seconds: float,
        total_seconds: float,
    ) -> list[BattleReadiness] | None:
        """Readiness for each ``(checkpoint, live members, expected_exp)``; same order.

        Returns ``None`` when the pool is unusable (caller runs sequentially). Raises ``SourceEvaluationPending``
        while any source is still being evaluated and the total budget has not run out; after it, an unfinished source
        is reported as not proven safe within its budget (and is not retried while that budget stands).
        """

        if self.broken:
            return None
        keyed = [
            (
                _live_assessment_key(checkpoint, members, expected_exp, required_hp_ratio),
                checkpoint,
                members,
                expected_exp,
            )
            for checkpoint, members, expected_exp in requests
        ]
        for stale in [key for key, (future, _s, _b) in self._inflight.items() if future.done()]:
            if stale not in {item[0] for item in keyed}:
                self._inflight.pop(stale, None)
        results: list[BattleReadiness | None] = [None] * len(keyed)
        waiting: list[int] = []
        now = self._clock()
        for index, (key, checkpoint, members, expected_exp) in enumerate(keyed):
            if key is None:
                return None
            cached = cached_assessment(key, per_source_seconds)
            if cached is not None:
                results[index] = cached
                if _is_budget_limited(cached):
                    # The worker's own timeout reaches the cache before this call sees the future; finish it in the background (idempotent).
                    self._escalate(checkpoint, members, expected_exp, required_hp_ratio)
                continue
            entry = self._inflight.get(key)
            if entry is None:
                try:
                    executor = self._ensure_executor()
                    future = executor.submit(
                        assess_plain_job,
                        checkpoint,
                        tuple(to_plain_member(member) for member in members),
                        expected_exp,
                        required_hp_ratio,
                        per_source_seconds,
                    )
                except Exception:  # cannot start or already broken: fall back to the sequential path
                    self.broken = True
                    return None
                self._inflight[key] = (future, now, per_source_seconds)
                self.submitted += 1
                self._batch_submitted += 1
                future.add_done_callback(self._record(key, per_source_seconds))
            waiting.append(index)
        pending = []
        for index in waiting:
            key = keyed[index][0]
            future, started, budget = self._inflight[key]
            if future.done():
                result = self._result(key, future)
                if result is None:
                    self.broken = True
                    return None
                results[index] = result
                if _is_budget_limited(result):
                    _key, checkpoint, members, expected_exp = keyed[index]
                    self._escalate(checkpoint, members, expected_exp, required_hp_ratio)
                continue
            pending.append((index, started, budget))
        if pending and self._batch_started is None:
            self._batch_started = now
        if pending:
            oldest = min(started for _, started, _ in pending)
            if self._clock() - oldest < total_seconds:
                raise SourceEvaluationPending(f"{len(pending)} of {len(keyed)} trainer sources still evaluating")
            for index, _started, budget in pending:
                key, checkpoint, _members, expected_exp = keyed[index]
                timeout = BattleReadiness(
                    getattr(checkpoint, "checkpoint_id", None),
                    BattleReadinessStatus.UNKNOWN,
                    expected_exp=expected_exp,
                    reason=TIMEOUT_REASON.format(budget=budget) + " (time budget)",
                )
                remember_assessment(key, timeout, per_source_seconds)
                results[index] = timeout
        if self._batch_started is not None:
            self._report(len(keyed), self._batch_submitted, self._clock() - self._batch_started, timed_out=len(pending))
            self._batch_started = None
            self._batch_submitted = 0
        return [result for result in results]  # type: ignore[misc]

    def prefetch_many(
        self,
        requests: Sequence[tuple[object, Sequence[object], int | None]],
        *,
        required_hp_ratio: float = 0.5,
        per_source_seconds: float,
    ) -> int:
        """Start evaluating ``(checkpoint, live members, expected_exp)`` now, without waiting, so a later ``evaluate_many`` finds the answers.

        The campaign walks back from a Center to the training map for 26-40 game seconds and then used to stand at the map entrance for the
        length of a worker evaluation; started at the beginning of the walk the evaluation is finished on arrival. Jobs are the same ones
        ``evaluate_many`` would submit (same key, same budget), already-cached or in-flight requests are skipped, and the wait bookkeeping
        (``_batch_*``, the pool report) is left alone so waits are measured only where something waits. Returns how many jobs were started.
        """

        if self.broken:
            return 0
        started = 0
        now = self._clock()
        for checkpoint, members, expected_exp in requests:
            key = _live_assessment_key(checkpoint, members, expected_exp, required_hp_ratio)
            if key is None or key in self._inflight or cached_assessment(key, per_source_seconds) is not None:
                continue
            try:
                future = self._ensure_executor().submit(
                    assess_plain_job,
                    checkpoint,
                    tuple(to_plain_member(member) for member in members),
                    expected_exp,
                    required_hp_ratio,
                    per_source_seconds,
                )
            except Exception:  # a prefetch is a bonus: failing to start one never fails the trip
                self.broken = True
                return started
            self._inflight[key] = (future, now, per_source_seconds)
            self.submitted += 1
            future.add_done_callback(self._record(key, per_source_seconds))
            started += 1
        return started

    def _report(self, sources: int, evaluated: int, wall_seconds: float, *, timed_out: int) -> None:
        try:
            from modules.console import print_always

            print_always(
                lambda: (
                    "CAMPAIGN_SOURCE_EVALUATION_POOL: "
                    f"sources={sources} evaluated_on_workers={evaluated} answered_from_cache={sources - evaluated} "
                    f"timed_out={timed_out} wall_s={wall_seconds:.1f} workers={self._max_workers}"
                )
            )
        except Exception:  # a report must never fail an evaluation
            pass

    def _record(self, key, budget_seconds):
        def done(future):
            try:
                remember_assessment(key, future.result(), budget_seconds)
                self.completed += 1
            except Exception:
                pass

        return done

    def _result(self, key, future):
        try:
            result = future.result()
        except Exception:
            self._inflight.pop(key, None)
            return None
        self._inflight.pop(key, None)
        return result


__all__ = ["SourceEvaluationPending", "SourceEvaluationPool", "default_worker_count"]
