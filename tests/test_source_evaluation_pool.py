import pickle
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules import trainer_readiness as tr
from modules.nuzlocke import source_evaluation_pool as pool_module
from modules.nuzlocke import trainer_preparation as tp
from modules.nuzlocke.source_evaluation_pool import SourceEvaluationPending, SourceEvaluationPool
from modules.trainer_readiness import BattleReadiness, BattleReadinessStatus, TrainerReadinessMember

BUDGET_REASON = "readiness assessment exceeded its 6.0s time budget; no ready line was established"


def member(index=0, hp=20):
    return TrainerReadinessMember(
        index,
        "Mudkip",
        "Mudkip",
        8,
        hp,
        28,
        10,
        (SimpleNamespace(move=SimpleNamespace(name="Tackle"), pp=20),),
        SimpleNamespace(hp=28, attack=12, defence=11, speed=10, special_attack=9, special_defence=9),
    )


def checkpoint(name="cp"):
    return SimpleNamespace(
        checkpoint_id=name, party=(SimpleNamespace(species="Zigzagoon", level=7, moves=("Tackle",)),)
    )


def ready(name="cp"):
    return BattleReadiness(name, BattleReadinessStatus.READY, reason="roster plan covers it")


def limited(name="cp"):
    return BattleReadiness(name, BattleReadinessStatus.UNKNOWN, reason=BUDGET_REASON)


@pytest.fixture(autouse=True)
def clean_caches():
    for cache in (tr._budget_limited_cache,):
        cache.clear()
    tr._live_assessment_cache.clear()
    tr._age_providers.clear()
    yield
    tr._budget_limited_cache.clear()
    tr._live_assessment_cache.clear()
    tr._age_providers.clear()


# --- option 3: budget-limited answers are remembered with the budget that produced them -------------------------


def test_a_budget_limited_answer_is_reused_for_the_same_or_a_smaller_budget_only():
    key = ("k",)
    tr.remember_assessment(key, limited(), 6.0)
    assert tr.cached_assessment(key, 6.0) is not None
    assert tr.cached_assessment(key, 3.0) is not None
    assert tr.cached_assessment(key, 12.0) is None  # a bigger budget could do better, so it searches again
    assert tr.cached_assessment(key, None) is None  # an unbounded ask never accepts a truncated answer


def test_a_settled_answer_beats_a_budget_limited_one_and_is_reused_for_any_budget():
    key = ("k",)
    tr.remember_assessment(key, limited(), 6.0)
    tr.remember_assessment(key, ready(), 6.0)
    assert tr.cached_assessment(key, 99.0).status is BattleReadinessStatus.READY
    assert tr.cached_assessment(key, None).status is BattleReadinessStatus.READY


def test_the_synchronous_live_path_does_not_repeat_a_budget_limited_search():
    calls = []

    def fake_assess(*args, **kwargs):
        calls.append(kwargs.get("time_budget_seconds"))
        return limited()

    party = [
        SimpleNamespace(
            is_egg=False,
            current_hp=20,
            total_hp=28,
            level=8,
            species=SimpleNamespace(name="Mudkip"),
            name="M",
            moves=(),
            stats=SimpleNamespace(hp=28, attack=12, defence=11, speed=10, special_attack=9, special_defence=9),
        )
    ]
    with patch.object(tr, "assess_trainer_checkpoint", fake_assess), patch.object(tr, "BACKGROUND_ASSESSMENT", False):
        for budget in (6.0, 6.0, 3.0, 12.0):
            tr.assess_live_trainer_checkpoint(checkpoint(), party, expected_exp=50, time_budget_seconds=budget)
    assert calls == [6.0, 12.0]


# --- plain inputs cross the process boundary ------------------------------------------------------------------


def test_plain_members_and_jobs_are_picklable():
    plain = tr.to_plain_member(member())
    restored = pickle.loads(pickle.dumps((checkpoint("cp").checkpoint_id, plain)))
    assert restored[1].stats.attack == 12 and restored[1].moves[0].move.name == "Tackle"


# --- the pool -------------------------------------------------------------------------------------------------


class ManualExecutor:
    """Executor whose futures the test resolves by hand."""

    def __init__(self):
        self.futures = []

    def submit(self, fn, *args):
        future = Future()
        self.futures.append((future, args))
        return future

    def shutdown(self, **kwargs):
        pass


def make_pool(clock):
    executor = ManualExecutor()
    return SourceEvaluationPool(max_workers=2, executor_factory=lambda n: executor, clock=lambda: clock[0]), executor


def foreground(executor):
    """Jobs submitted with the foreground budget (late jobs use the long one)."""

    return [args for _future, args in executor.futures if args[-1] == 6.0]


def requests(count=2, hp=20):
    return [(checkpoint(f"cp{index}"), [member(hp=hp)], 50) for index in range(count)]


def test_pending_until_every_source_is_done_then_returns_answers_in_order():
    clock = [0.0]
    pool, executor = make_pool(clock)
    with pytest.raises(SourceEvaluationPending):
        pool.evaluate_many(requests(), per_source_seconds=6.0, total_seconds=24.0)
    assert len(executor.futures) == 2
    executor.futures[0][0].set_result(ready("cp0"))
    with pytest.raises(SourceEvaluationPending):
        pool.evaluate_many(requests(), per_source_seconds=6.0, total_seconds=24.0)
    assert len(executor.futures) == 2  # nothing was submitted twice
    executor.futures[1][0].set_result(limited("cp1"))
    answers = pool.evaluate_many(requests(), per_source_seconds=6.0, total_seconds=24.0)
    assert [a.checkpoint_id for a in answers] == ["cp0", "cp1"]
    assert answers[0].status is BattleReadinessStatus.READY


def test_a_source_that_outlives_the_total_budget_is_not_proven_safe_and_is_not_retried():
    clock = [0.0]
    pool, executor = make_pool(clock)
    with pytest.raises(SourceEvaluationPending):
        pool.evaluate_many(requests(1), per_source_seconds=6.0, total_seconds=24.0)
    clock[0] = 25.0
    answers = pool.evaluate_many(requests(1), per_source_seconds=6.0, total_seconds=24.0)
    assert answers[0].status is BattleReadinessStatus.UNKNOWN and "time budget" in answers[0].reason
    again = pool.evaluate_many(requests(1), per_source_seconds=6.0, total_seconds=24.0)  # cached, no new job
    assert again[0].status is BattleReadinessStatus.UNKNOWN
    assert len(foreground(executor)) == 1


def test_an_unchanged_party_is_answered_from_the_cache_without_any_job():
    clock = [0.0]
    pool, executor = make_pool(clock)
    with pytest.raises(SourceEvaluationPending):
        pool.evaluate_many(requests(1), per_source_seconds=6.0, total_seconds=24.0)
    executor.futures[0][0].set_result(limited("cp0"))  # the done-callback stores it
    pool.evaluate_many(requests(1), per_source_seconds=6.0, total_seconds=24.0)
    pool.evaluate_many(requests(1), per_source_seconds=6.0, total_seconds=24.0)
    assert len(foreground(executor)) == 1
    with pytest.raises(SourceEvaluationPending):  # a different party (HP changed) is a new question
        pool.evaluate_many(requests(1, hp=19), per_source_seconds=6.0, total_seconds=24.0)
    assert len(foreground(executor)) == 2


def test_a_pool_that_cannot_start_reports_none_so_the_caller_runs_sequentially():
    def broken_factory(n):
        raise OSError("cannot spawn")

    pool = SourceEvaluationPool(executor_factory=broken_factory)
    assert pool.evaluate_many(requests(), per_source_seconds=6.0, total_seconds=24.0) is None
    assert pool.broken
    assert pool.evaluate_many(requests(), per_source_seconds=6.0, total_seconds=24.0) is None


def test_a_crashed_worker_falls_back_instead_of_failing():
    clock = [0.0]
    pool, executor = make_pool(clock)
    with pytest.raises(SourceEvaluationPending):
        pool.evaluate_many(requests(1), per_source_seconds=6.0, total_seconds=24.0)
    executor.futures[0][0].set_exception(RuntimeError("worker died"))
    assert pool.evaluate_many(requests(1), per_source_seconds=6.0, total_seconds=24.0) is None


def test_pending_work_reports_its_age_to_the_watchdogs():
    clock = [0.0]
    pool, _executor = make_pool(clock)
    with pytest.raises(SourceEvaluationPending):
        pool.evaluate_many(requests(1), per_source_seconds=6.0, total_seconds=24.0)
    clock[0] = 7.0
    assert tr.background_assessment_age() >= 7.0


# --- selection through the pool -------------------------------------------------------------------------------


class FakePool:
    def __init__(self, answers=None, pending=False):
        self.answers, self.pending, self.calls = answers, pending, []

    def evaluate_many(self, reqs, **kwargs):
        self.calls.append((len(reqs), kwargs))
        if self.pending:
            raise SourceEvaluationPending("waiting")
        return self.answers


def sources_and_party():
    growth = SimpleNamespace(get_experience_needed_for_level=lambda level: 1000)
    party = (
        SimpleNamespace(
            is_egg=False,
            current_hp=20,
            total_hp=20,
            level=4,
            total_exp=100,
            name="M",
            species=SimpleNamespace(level_up_type=growth, name="Mudkip"),
            moves=(),
            stats=SimpleNamespace(hp=20, attack=9, defence=9, speed=9, special_attack=9, special_defence=9),
        ),
    )
    cp = SimpleNamespace(checkpoint_id="a", party=(SimpleNamespace(species="Poochyena", level=5),))
    return (tp.TrainerSource("a", cp), tp.TrainerSource("b", cp)), party


def test_selection_through_the_pool_matches_sequential_selection():
    sources, party = sources_and_party()
    safe = SimpleNamespace(status=BattleReadinessStatus.READY, win_probability=0.9, catastrophic_probability=0.02)
    unsure = SimpleNamespace(status=BattleReadinessStatus.UNKNOWN, win_probability=0.0, catastrophic_probability=0.0)
    species = SimpleNamespace(base_experience_yield=50)
    with patch.object(tp, "get_species_by_name", return_value=species):
        with patch.object(tp, "assess_live_trainer_checkpoint", side_effect=(unsure, safe)):
            sequential = tp.select_trainer_source(sources, party, level_cap=5)
        pool = FakePool(answers=[unsure, safe])
        tp.set_source_pool(pool)
        try:
            pooled = tp.select_trainer_source(sources, party, level_cap=5)
        finally:
            tp.set_source_pool(None)
    assert pooled[0].source.trainer_id == sequential[0].source.trainer_id == "b"
    assert [e.rejection_reason for e in pooled[1]] == [e.rejection_reason for e in sequential[1]]
    assert pool.calls and pool.calls[0][0] == 2


def test_selection_raises_pending_while_the_pool_is_still_working():
    sources, party = sources_and_party()
    tp.set_source_pool(FakePool(pending=True))
    try:
        with patch.object(tp, "get_species_by_name", return_value=SimpleNamespace(base_experience_yield=50)):
            with pytest.raises(SourceEvaluationPending):
                tp.select_trainer_source(sources, party, level_cap=5)
    finally:
        tp.set_source_pool(None)


def test_selection_falls_back_to_sequential_when_the_pool_is_unusable():
    sources, party = sources_and_party()
    safe = SimpleNamespace(status=BattleReadinessStatus.READY, win_probability=0.9, catastrophic_probability=0.02)
    tp.set_source_pool(FakePool(answers=None))
    try:
        with patch.object(
            tp, "get_species_by_name", return_value=SimpleNamespace(base_experience_yield=50)
        ), patch.object(tp, "assess_live_trainer_checkpoint", return_value=safe):
            selected, evaluations = tp.select_trainer_source(sources, party, level_cap=5)
    finally:
        tp.set_source_pool(None)
    assert selected is not None and len(evaluations) == 2


# --- the preparation loop yields frames while it waits ---------------------------------------------------------


def test_the_preparation_loop_yields_frames_while_sources_are_pending_then_returns_the_goal():
    from modules.nuzlocke import resource_runtime as rr

    attempts = [0]

    def call():
        attempts[0] += 1
        if attempts[0] < 3:
            raise SourceEvaluationPending("waiting")
        return ("goal", None)

    clock = [0.0]

    def fake_monotonic():
        clock[0] += 0.1
        return clock[0]

    with patch.object(rr, "monotonic", fake_monotonic):
        loop = rr._poll_until_evaluated(call)
        yields = 0
        try:
            while True:
                next(loop)
                yields += 1
        except StopIteration as done:
            result = done.value
    assert result == ("goal", None)
    assert attempts[0] == 3 and yields >= 2


# --- a real worker process gives the same answer as the sequential search --------------------------------------


def test_a_real_process_pool_matches_the_sequential_answer():
    from types import SimpleNamespace as NS

    from modules.pokemon import get_move_by_name
    from modules.trainer_checkpoints import TrainerCheckpoint, TrainerPokemon
    from modules.trainer_readiness import _trainer_battler

    battler = _trainer_battler("Mudkip", 8)
    live = TrainerReadinessMember(
        0,
        "Mudkip",
        "Mudkip",
        8,
        battler.stats.hp,
        battler.stats.hp,
        battler.stats.speed,
        (NS(move=get_move_by_name("Tackle"), pp=20),),
        battler.stats,
    )
    cp = TrainerCheckpoint("t:magikarp", (0, 19), "trainer:t", "T", (TrainerPokemon("Magikarp", 5, ("Splash",)),))
    expected = tr.assess_trainer_checkpoint(cp, (tr.to_plain_member(live),), expected_exp=40)
    pool = SourceEvaluationPool(max_workers=1)
    try:
        import time

        deadline = time.monotonic() + 60
        while True:
            try:
                answers = pool.evaluate_many([(cp, [live], 40)], per_source_seconds=6.0, total_seconds=60.0)
                break
            except SourceEvaluationPending:
                assert time.monotonic() < deadline
                time.sleep(0.05)
    finally:
        pool.shutdown()
    assert answers is not None
    assert repr(answers[0]) == repr(expected)


def test_pool_workers_exit_when_the_bot_is_killed(tmp_path):
    """Supervised run 4 left six idle workers behind after the bot was killed."""

    import os
    import signal
    import subprocess
    import sys
    import time

    script = tmp_path / "start_pool.py"
    script.write_text(
        "import os, sys, time\n"
        f"sys.path.insert(0, {os.getcwd()!r})\n"
        "from modules.nuzlocke.source_evaluation_pool import _default_executor_factory\n"
        "if __name__ == '__main__':\n"
        "    pool = _default_executor_factory(2)\n"
        "    pids = {pool.submit(os.getpid).result(timeout=60) for _ in range(8)}\n"
        "    print(' '.join(str(pid) for pid in sorted(pids)), flush=True)\n"
        "    time.sleep(120)\n"
    )
    child = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.PIPE, text=True)
    try:
        worker_pids = [int(pid) for pid in child.stdout.readline().split()]
        assert worker_pids
        os.kill(child.pid, signal.SIGKILL)  # no clean shutdown
        child.wait(timeout=10)

        def alive(pid):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return False
            return True

        deadline = time.monotonic() + 15
        while any(alive(pid) for pid in worker_pids) and time.monotonic() < deadline:
            time.sleep(0.2)
        assert not any(alive(pid) for pid in worker_pids), "workers outlived the killed bot"
    finally:
        if child.poll() is None:
            child.kill()


# --- a timed-out evaluation is finished in the background and its answer is used later ----------------------------------------


def _time_out_first_batch(pool, executor, count=1, hp=20):
    reqs = requests(count, hp=hp)
    with pytest.raises(SourceEvaluationPending):
        pool.evaluate_many(reqs, per_source_seconds=6.0, total_seconds=24.0)
    for index in range(count):
        executor.futures[index][0].set_result(limited(f"cp{index}"))
    answers = pool.evaluate_many(reqs, per_source_seconds=6.0, total_seconds=24.0)
    return reqs, answers


def test_a_timed_out_source_is_finished_in_the_background_for_the_party_as_it_was_and_healed():
    clock = [0.0]
    pool, executor = make_pool(clock)
    _reqs, answers = _time_out_first_batch(pool, executor)
    assert answers[0].status is BattleReadinessStatus.UNKNOWN  # the foreground answer is still "not proven"
    late = executor.futures[1:]
    assert len(late) == 2  # the party as it was (20/28 HP) and the same party healed
    assert {args[1][0].current_hp for _f, args in late} == {20, 28}
    assert all(args[-1] == pool_module.LATE_BUDGET_SECONDS for _f, args in late)


def test_a_settled_late_answer_is_served_to_the_next_selection_without_another_job():
    clock = [0.0]
    pool, executor = make_pool(clock)
    reqs, _ = _time_out_first_batch(pool, executor)
    for future, args in executor.futures[1:]:
        future.set_result(ready("cp0"))
    jobs_before = len(executor.futures)
    answers = pool.evaluate_many(reqs, per_source_seconds=6.0, total_seconds=24.0)
    assert answers[0].status is BattleReadinessStatus.READY
    assert len(executor.futures) == jobs_before
    assert pool.late_answers == 2
    # Healed party: a later selection after a Center visit finds its own answer too.
    healed = pool.evaluate_many(requests(1, hp=28), per_source_seconds=6.0, total_seconds=24.0)
    assert healed[0].status is BattleReadinessStatus.READY and len(executor.futures) == jobs_before


def test_a_late_job_that_also_runs_out_of_budget_is_not_an_answer():
    clock = [0.0]
    pool, executor = make_pool(clock)
    _time_out_first_batch(pool, executor)
    for future, _args in executor.futures[1:]:
        future.set_result(limited("cp0"))
    assert pool.late_answers == 0
    assert pool.settled_late_answer_applies([]) is False


def test_late_jobs_are_capped_so_they_cannot_starve_the_foreground():
    clock = [0.0]
    pool, executor = make_pool(clock)
    _time_out_first_batch(pool, executor, count=4)
    assert len(executor.futures) - 4 == pool_module.MAX_LATE_JOBS


def test_the_loop_is_told_once_when_a_late_answer_applies_to_the_party_it_has_now():
    clock = [0.0]
    pool, executor = make_pool(clock)
    _time_out_first_batch(pool, executor)
    for future, _args in executor.futures[1:]:
        future.set_result(ready("cp0"))
    with patch("modules.trainer_readiness.live_members_with_exact_stats", return_value=[member(hp=20)]):
        assert pool.settled_late_answer_applies([object()]) is True
        assert pool.settled_late_answer_applies([object()]) is False  # reported once: the loop cannot re-pick forever


def test_a_late_answer_for_a_different_party_does_not_interrupt_training():
    clock = [0.0]
    pool, executor = make_pool(clock)
    _time_out_first_batch(pool, executor)
    for future, _args in executor.futures[1:]:
        future.set_result(ready("cp0"))
    grown = member(hp=20)
    grown = type(grown)(
        *(*[getattr(grown, f) for f in ("party_index", "name", "species")], 9, 20, 30, 11, grown.moves, grown.stats)
    )
    with patch("modules.trainer_readiness.live_members_with_exact_stats", return_value=[grown]):
        assert pool.settled_late_answer_applies([object()]) is False


# --- prefetch: start the evaluations early so the answers are ready when the walk ends -----------------------------------------


def test_a_prefetch_starts_the_jobs_without_touching_the_wait_bookkeeping_and_the_selection_reuses_them():
    clock = [0.0]
    pool, executor = make_pool(clock)
    assert pool.prefetch_many(requests(2), per_source_seconds=6.0) == 2
    assert len(foreground(executor)) == 2
    assert pool._batch_started is None and pool._batch_submitted == 0  # nothing waited, so no wait is reported
    assert pool.prefetch_many(requests(2), per_source_seconds=6.0) == 0  # already in flight
    executor.futures[0][0].set_result(ready("cp0"))
    executor.futures[1][0].set_result(ready("cp1"))
    answers = pool.evaluate_many(requests(2), per_source_seconds=6.0, total_seconds=24.0)
    assert [a.status for a in answers] == [BattleReadinessStatus.READY] * 2
    assert len(foreground(executor)) == 2  # the selection started no new job


def test_a_prefetch_skips_what_is_already_answered_and_a_broken_pool_starts_nothing():
    clock = [0.0]
    pool, executor = make_pool(clock)
    with pytest.raises(SourceEvaluationPending):
        pool.evaluate_many(requests(1), per_source_seconds=6.0, total_seconds=24.0)
    executor.futures[0][0].set_result(ready("cp0"))
    pool.evaluate_many(requests(1), per_source_seconds=6.0, total_seconds=24.0)  # answered and cached
    assert pool.prefetch_many(requests(1), per_source_seconds=6.0) == 0
    pool.broken = True
    assert pool.prefetch_many(requests(3), per_source_seconds=6.0) == 0


def test_the_prefetch_and_the_selection_build_their_requests_the_same_way():
    from unittest.mock import patch

    class RecordingPool:
        def __init__(self):
            self.calls = []

        def prefetch_many(self, reqs, *, required_hp_ratio, per_source_seconds):
            self.calls.append((required_hp_ratio, [r[0].checkpoint_id for r in reqs], per_source_seconds))
            return len(reqs)

    mandatory = tp.TrainerSource("t1", checkpoint("cp-mandatory"), mandatory=True)
    optional = tp.TrainerSource("t2", checkpoint("cp-optional"), mandatory=False)
    pool = RecordingPool()
    old = tp._source_pool
    tp.set_source_pool(pool)
    try:
        with (
            patch.object(tp, "projected_trainer_experience", return_value=50),
            patch.object(tp, "unmodelled_roster_moves", return_value=()),
            patch("modules.trainer_readiness.live_members_with_exact_stats", return_value=[member()]),
        ):
            started = tp.prefetch_trainer_sources([mandatory, optional], party=object())
            prepared = tp.pooled_requests([mandatory, optional], party=object())
    finally:
        tp.set_source_pool(old)
    assert started == 2
    assert {(ratio, ids[0]) for ratio, ids, _budget in pool.calls} == {
        (tp.source_hp_ratio(mandatory), "cp-mandatory"),
        (tp.source_hp_ratio(optional), "cp-optional"),
    }
    assert all(budget == tp.PER_SOURCE_BUDGET_SECONDS for _ratio, _ids, budget in pool.calls)
    assert prepared[0] == [0, 1]


def test_without_a_pool_a_prefetch_does_nothing():
    old = tp._source_pool
    tp.set_source_pool(None)
    try:
        assert tp.prefetch_trainer_sources([], party=object()) == 0
    finally:
        tp.set_source_pool(old)


def test_the_trip_to_the_training_map_starts_a_prefetch_for_its_undefeated_trainers_and_a_failure_never_stops_the_trip():
    from unittest.mock import patch

    from modules.nuzlocke import resource_runtime as rr

    seen = {}

    def fake_prefetch(sources, party):
        seen["sources"] = list(sources)
        return len(seen["sources"])

    checkpoints = (SimpleNamespace(trainer_affordance_id="trainer:(0, 31):27", checkpoint_id="cp1", gym_trainer=False),)
    with (
        patch("modules.trainer_checkpoints.trainer_checkpoints_for_map", return_value=checkpoints),
        patch("modules.nuzlocke.trainer_preparation.prefetch_trainer_sources", fake_prefetch),
        patch.object(rr, "_preparation_encounter_resolved", return_value=True),
        patch.object(rr, "_is_gym_map", return_value=False),
        patch.object(rr, "get_party", return_value=[]),
    ):
        rr._prefetch_training_map_evaluations((0, 31))
    assert [(s.trainer_id, s.mandatory, s.gym_trainer) for s in seen["sources"]] == [
        ("trainer:(0, 31):27", True, False)
    ]

    with patch("modules.trainer_checkpoints.trainer_checkpoints_for_map", side_effect=RuntimeError("boom")):
        rr._prefetch_training_map_evaluations((0, 31))  # must not raise


def test_the_pool_is_asked_about_the_healed_party_whatever_the_current_hp():
    sources, party = sources_and_party()
    party[0].current_hp = 7
    safe = SimpleNamespace(status=BattleReadinessStatus.READY, win_probability=0.9, catastrophic_probability=0.02)
    seen = []

    class Recording(FakePool):
        def evaluate_many(self, reqs, **kwargs):
            seen.append([members for _checkpoint, members, _exp in reqs])
            return [safe] * len(reqs)

    tp.set_source_pool(Recording())
    try:
        with patch.object(tp, "get_species_by_name", return_value=SimpleNamespace(base_experience_yield=50)):
            tp.select_trainer_source(sources, party, level_cap=5)
    finally:
        tp.set_source_pool(None)
    assert [m.current_hp for m in seen[0][0]] == [m.max_hp for m in seen[0][0]] == [20]


def test_a_hurt_party_is_not_given_a_source_proven_only_for_the_healed_party():
    sources, party = sources_and_party()
    party[0].current_hp = 7  # 35%: below the optional-source ratio
    safe = SimpleNamespace(status=BattleReadinessStatus.READY, win_probability=0.9, catastrophic_probability=0.02)
    tp.set_source_pool(FakePool(answers=[safe, safe]))
    try:
        with patch.object(tp, "get_species_by_name", return_value=SimpleNamespace(base_experience_yield=50)):
            selected, evaluations = tp.select_trainer_source(sources, party, level_cap=5)
            party[0].current_hp = 20
            tp.set_source_pool(FakePool(answers=[safe, safe]))
            healed_selected, _ = tp.select_trainer_source(sources, party, level_cap=5)
    finally:
        tp.set_source_pool(None)
    assert selected is None
    assert all(e.heal_first and "heal first" in e.rejection_reason for e in evaluations)
    assert healed_selected is not None
