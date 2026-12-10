"""One matchup's search is the expensive part of a trainer assessment: identical foes and unchanged members must not repeat it
(supervised run 8: Lyle's four Wurmples cost 24 searches for 6 answers, 25 s with the bot standing still)."""

from types import SimpleNamespace

import pytest

from modules import trainer_readiness as tr
from modules.battle_expectiminimax import SearchResultCategory
from modules.pokemon import get_move_by_name, get_species_by_name
from modules.trainer_checkpoints import TrainerCheckpoint, TrainerPokemon
from modules.trainer_readiness import TrainerReadinessMember, _neutral_stats


def member(index, species_name, level, hp=None):
    species = get_species_by_name(species_name)
    stats = _neutral_stats(species, level)
    moves = tuple(SimpleNamespace(move=get_move_by_name(name), pp=20) for name in ("Tackle", "Growl"))
    return TrainerReadinessMember(
        index, species_name, species_name, level, stats.hp if hp is None else hp, stats.hp, stats.speed, moves, stats
    )


def lyle():
    wurmple = TrainerPokemon("Wurmple", 3, ("Tackle", "String Shot"))
    return TrainerCheckpoint("rom:test:lyle", (24, 11), "trainer:(24, 11):9", "LYLE", (wurmple,) * 4)


@pytest.fixture
def searches(monkeypatch):
    """Count the real search entry point; every call settles at the short horizon (cacheable) unless told otherwise."""

    class Calls(list):
        behavior: dict

    tr.clear_live_assessment_cache()
    calls = Calls()
    behavior = {"cacheable": True}

    def fake(state, search_seconds, deep_budget=None, outcome=None):
        calls.append(state.player_party_index)
        if not behavior["cacheable"] and outcome is not None:
            outcome["cacheable"] = False
        return SimpleNamespace(
            category=SearchResultCategory.TERMINAL_COMPLETE,
            is_safe=True,
            complete=True,
            win_probability=1.0,
            loss_probability=0.0,
            catastrophic_probability=0.0,
            active_faint_probability=0.0,
            action_name="Tackle",
            budget_exhaustion=None,
            reason="",
            experience_utility=0.0,
            expected_experience=0.0,
            party_wipe_probability=0.0,
            run_loss_probability=0.0,
            projection_safe=False,
        )

    monkeypatch.setattr(tr, "_search_pre_battle_line", fake)
    calls.behavior = behavior
    yield calls
    tr.clear_live_assessment_cache()


def party():
    return (member(0, "Mudkip", 7), member(1, "Zigzagoon", 5), member(2, "Poochyena", 4))


def test_identical_foes_are_searched_once_per_member(searches):
    tr.assess_trainer_checkpoint(lyle(), party())
    assert sorted(searches) == [0, 1, 2]  # 4 identical Wurmples x 3 members would be 12


def test_only_the_member_whose_hp_changed_is_searched_again(searches):
    tr.assess_trainer_checkpoint(lyle(), party())
    searches.clear()
    changed = (party()[0], member(1, "Zigzagoon", 5, hp=3), party()[2])
    tr.assess_trainer_checkpoint(lyle(), changed)
    assert searches == [1]


def test_a_result_that_may_not_be_kept_is_still_shared_within_one_assessment(searches):
    searches.behavior["cacheable"] = False
    tr.assess_trainer_checkpoint(lyle(), party())
    assert sorted(searches) == [0, 1, 2]  # still once per member inside the assessment
    searches.clear()
    tr.assess_trainer_checkpoint(lyle(), party())
    assert sorted(searches) == [0, 1, 2]  # but a fresh assessment searches again


def test_a_different_experience_reward_is_a_different_line(searches):
    tr.assess_trainer_checkpoint(lyle(), party(), expected_exp=100)
    searches.clear()
    tr.assess_trainer_checkpoint(lyle(), party(), expected_exp=200)
    assert sorted(searches) == [0, 1, 2]


def test_the_search_is_not_cacheable_only_when_the_assessments_remaining_time_shaped_it(monkeypatch):
    class FakeSearch:
        def __init__(self, config):
            self.config = config

        def evaluate(self, state):
            return SimpleNamespace(
                category=SearchResultCategory.HORIZON_PROJECTION, complete=True, budget_exhaustion=None
            )

    monkeypatch.setattr(tr, "Expectiminimax", FakeSearch)
    monkeypatch.setattr(tr, "_horizon_line_is_sufficient", lambda result: False)
    for deep_allowance in ([0], [1]):  # denied deepening and a deeper search that could not settle are both remembered
        outcome: dict = {}
        tr._search_pre_battle_line(object(), None, deep_allowance, outcome)
        assert outcome.get("cacheable", True) is True

    timed: dict = {}

    class TimedOut(FakeSearch):
        def evaluate(self, state):
            return SimpleNamespace(
                category=SearchResultCategory.HORIZON_PROJECTION, complete=False, budget_exhaustion="time"
            )

    monkeypatch.setattr(tr, "Expectiminimax", TimedOut)
    tr._search_pre_battle_line(object(), 0.5, [1], timed)  # the short search itself was cut by wall time
    assert timed.get("cacheable") is False

    spent: dict = {}
    monkeypatch.setattr(tr, "Expectiminimax", FakeSearch)
    monkeypatch.setattr(tr.time, "monotonic", iter([0.0, 5.0, 5.0, 5.0, 5.0]).__next__)  # no time left to deepen
    tr._search_pre_battle_line(object(), 1.0, [1], spent)
    assert spent.get("cacheable") is False


# --- the parallel prefetch: same answers as the sequential path, in less wall time ---------------------------------

from concurrent.futures import Future  # noqa: E402


class InlineExecutor:
    """Runs every job at submission, so the order of submissions is observable and nothing needs a process."""

    def __init__(self):
        self.jobs = []

    def submit(self, fn, *args):
        self.jobs.append(args[1:3])  # (turns, nodes)
        future = Future()
        try:
            future.set_result(fn(*args))
        except Exception as error:  # pragma: no cover - mirrors a worker failure
            future.set_exception(error)
        return future


class BrokenExecutor:
    def submit(self, fn, *args):
        raise RuntimeError("pool is gone")


def settled(win, category=SearchResultCategory.TERMINAL_COMPLETE, budget=None):
    return SimpleNamespace(
        category=category,
        is_safe=True,
        complete=True,
        win_probability=win,
        loss_probability=0.0,
        catastrophic_probability=0.0,
        active_faint_probability=0.0,
        action_name="Tackle",
        budget_exhaustion=budget,
        reason="",
        experience_utility=0.0,
        expected_experience=0.0,
        party_wipe_probability=0.0,
        run_loss_probability=0.0,
        projection_safe=False,
    )


@pytest.fixture
def fake_search(monkeypatch):
    """Every member's short search is an unresolved horizon; the deep search settles it with the member's own win value."""

    tr.clear_live_assessment_cache()
    monkeypatch.setattr(tr, "_horizon_line_is_sufficient", lambda result: False)

    def run(state, turns, nodes, seconds):
        if turns == tr._PRE_BATTLE_SEARCH_TURNS:
            return settled(0.1 * (state.player_party_index + 1), SearchResultCategory.HORIZON_PROJECTION)
        return settled(0.9 - 0.1 * state.player_party_index)

    monkeypatch.setattr(tr, "_run_search", run)
    yield
    tr.clear_live_assessment_cache()


def test_the_parallel_path_gives_the_same_answer_as_the_sequential_path(fake_search):
    sequential = tr.assess_trainer_checkpoint(lyle(), party())
    tr.clear_live_assessment_cache()
    parallel = tr.assess_trainer_checkpoint(lyle(), party(), line_executor=InlineExecutor())
    assert parallel == sequential


def test_the_deep_allowance_is_granted_in_line_order_and_each_distinct_line_is_submitted_once(fake_search):
    executor = InlineExecutor()
    tr.assess_trainer_checkpoint(lyle(), party(), line_executor=executor)
    short = [job for job in executor.jobs if job[0] == tr._PRE_BATTLE_SEARCH_TURNS]
    deep = [job for job in executor.jobs if job[0] == tr._PRE_BATTLE_DEEP_TURNS]
    assert len(short) == 3  # three members, four identical foes: three distinct lines
    assert (
        len(deep) == tr._PRE_BATTLE_DEEP_SEARCHES_PER_ASSESSMENT
    )  # and only the first lines in order get a deep search


def test_a_broken_pool_falls_back_to_the_sequential_search(fake_search):
    sequential = tr.assess_trainer_checkpoint(lyle(), party())
    tr.clear_live_assessment_cache()
    assert tr.assess_trainer_checkpoint(lyle(), party(), line_executor=BrokenExecutor()) == sequential


def test_a_job_that_never_reports_is_left_to_the_sequential_loop(fake_search):
    class Hanging:
        def submit(self, fn, *args):
            return Future()  # never completes

    sequential = tr.assess_trainer_checkpoint(lyle(), party())
    tr.clear_live_assessment_cache()
    result = tr.assess_trainer_checkpoint(lyle(), party(), time_budget_seconds=0.2, line_executor=Hanging())
    assert result.status.value == "unknown" and "time budget" in result.reason
    tr.clear_live_assessment_cache()
    assert sequential.status.value != "unknown"


def test_parallel_results_are_cached_for_the_next_assessment(fake_search):
    executor = InlineExecutor()
    tr.assess_trainer_checkpoint(lyle(), party(), line_executor=executor)
    first = len(executor.jobs)
    tr.assess_trainer_checkpoint(lyle(), party(), line_executor=executor)
    assert len(executor.jobs) == first


def test_a_real_worker_process_returns_the_same_search_result_as_this_process():
    """The inputs and the result cross a real process boundary (spawn) unchanged."""

    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor

    tr.clear_live_assessment_cache()
    checkpoint = lyle()
    unit = member(0, "Mudkip", 7)
    defender = tr._trainer_battler("Wurmple", 3)
    state = tr._line_state(unit, checkpoint.party[0], defender, 0)
    local = tr._run_search(state, tr._PRE_BATTLE_SEARCH_TURNS, 2000, None)
    with ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn")) as pool:
        remote = pool.submit(tr._run_search, state, tr._PRE_BATTLE_SEARCH_TURNS, 2000, None).result(timeout=60)
    assert remote == local
