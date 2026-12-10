"""The worker-process search is optional: it never blocks on start-up and every failure leaves the thread path in charge."""

import pickle

import pytest

from modules import battle_search_pool as pool
from modules.battle_planner import BattlePlanner, PlannerContext, PlannerMove, PlannerOpponentMove


@pytest.fixture(autouse=True)
def fresh_pool(monkeypatch):
    monkeypatch.setattr(pool, "_executor", None)
    monkeypatch.setattr(pool, "_warm", None)
    monkeypatch.setattr(pool, "_disabled_reason", None)
    monkeypatch.setattr(pool, "_reported", set())


def simple_context():
    return PlannerContext(
        active_name="Lead",
        active_hp=24,
        active_max_hp=24,
        opponent_name="Foe",
        opponent_hp=20,
        opponent_max_hp=20,
        moves=(PlannerMove(0, "Pound", 5, 7),),
        opponent_moves=(PlannerOpponentMove("Tackle", 4, 5),),
        active_speed=17,
        opponent_speed=9,
        is_trainer=True,
        campaign_owned=True,
        opponent_response_facts_complete=True,
        battle_objective="defeat",
    )


def test_a_planner_context_and_its_decision_survive_the_process_boundary():
    context = pickle.loads(pickle.dumps(simple_context()))
    local = BattlePlanner().plan(simple_context())
    sent = pickle.loads(pickle.dumps(pool._plan(context)))
    assert (sent.action, sent.target) == (local.action, local.target)


def test_a_cold_worker_is_not_ready_and_submit_returns_none(monkeypatch):
    monkeypatch.setattr(pool, "start", lambda: None)  # no process in a unit test
    assert pool.ready() is False
    assert pool.submit(simple_context()) is None


def test_a_disabled_pool_stays_disabled_and_reports_why():
    pool.disable("worker died")
    assert pool.disabled_reason() == "worker died"
    pool.start()
    assert pool.ready() is False


def test_an_unpicklable_context_falls_back_and_is_reported_once(monkeypatch, capsys):
    class Ready:
        def done(self):
            return True

        def exception(self):
            return None

    monkeypatch.setattr(pool, "start", lambda: None)
    monkeypatch.setattr(pool, "_executor", object())
    monkeypatch.setattr(pool, "_warm", Ready())
    context = simple_context()
    object.__setattr__(context, "capture_probability_for_state", lambda *args: 1.0)  # a closure cannot be pickled
    assert pool.submit(context) is None
    assert pool.submit(context) is None
    assert len(pool._reported) == 1


def test_the_trapped_attrition_experiment_is_off_unless_asked_for():
    from modules.battle_expectiminimax import SearchConfig

    assert SearchConfig().trapped_attrition is False


def test_the_setup_move_and_progress_experiments_default_to_the_stock_behaviour():
    from modules.battle_expectiminimax import SearchConfig

    config = SearchConfig()
    assert config.keep_setup_moves is False
    assert config.horizon_progress_weight == 100.0
