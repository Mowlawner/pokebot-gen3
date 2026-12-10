from types import SimpleNamespace
from unittest.mock import patch

from modules.cache_contract import ContractCache


def test_only_final_values_are_stored_and_rejections_are_counted():
    cache = ContractCache("t", is_final=lambda value: value != "pending")
    assert cache.put("a", "done") is True
    assert cache.put("b", "pending") is False
    cache["c"] = "pending"
    assert "a" in cache and "b" not in cache and "c" not in cache
    assert cache.get("a") == "done" and len(cache) == 1 and cache.rejected == 2


def test_invalidation_is_counted_by_reason_and_can_be_selective():
    cache = ContractCache("t")
    for key in ("x1", "x2", "y1"):
        cache[key] = key
    assert cache.invalidate("party_changed", lambda key, value: key.startswith("x")) == 2
    assert list(cache) == ["y1"]
    cache.clear("new_run")
    assert cache.stats()["invalidations"] == {"party_changed": 2, "new_run": 1} and len(cache) == 0


def test_the_limit_evicts_instead_of_growing_without_bound():
    cache = ContractCache("t", limit=2)
    cache["a"], cache["b"], cache["c"] = 1, 2, 3
    assert cache.evictions == 1 and list(cache) == ["c"]


def test_the_trainer_assessment_cache_refuses_a_pending_answer():
    from modules import trainer_readiness as tr

    tr._live_assessment_cache.clear("test")
    pending = SimpleNamespace(reason=tr.PENDING_REASON)
    superseded = SimpleNamespace(reason=tr.SUPERSEDED_REASON)
    settled = SimpleNamespace(reason="roster plan covers 1/1")
    for index, value in enumerate((pending, superseded, settled)):
        tr._live_assessment_cache[index] = value
    assert list(tr._live_assessment_cache) == [2]
    tr._live_assessment_cache.clear("test")


def test_background_assessment_age_tracks_unfinished_work_only():
    from concurrent.futures import Future

    from modules import trainer_readiness as tr

    pending, done = Future(), Future()
    done.set_result(None)
    with patch.dict(tr._assessment_futures, {"a": pending, "b": done}, clear=True), patch.dict(
        tr._assessment_started, {"a": tr.time.monotonic() - 12.0, "b": tr.time.monotonic() - 99.0}, clear=True
    ):
        age = tr.background_assessment_age()
    assert age is not None and 11.5 < age < 13.0
    with patch.dict(tr._assessment_futures, {"b": done}, clear=True), patch.dict(
        tr._assessment_started, {"b": 0.0}, clear=True
    ):
        assert tr.background_assessment_age() is None


def test_a_background_assessment_reports_wall_and_cpu_time():
    from modules import trainer_readiness as tr

    printed = []
    checkpoint = SimpleNamespace(checkpoint_id="route102:x")
    key = ("k",)
    with (
        patch.dict(tr._assessment_latest, {"route102:x": key}, clear=True),
        patch.object(
            tr, "assess_trainer_checkpoint", lambda *a, **k: SimpleNamespace(status=SimpleNamespace(value="ready"))
        ),
        patch("modules.console.print_always", lambda m: printed.append(m() if callable(m) else m)),
    ):
        tr._assessment_worker(key, checkpoint, (), None, 0.5)
    assert any("BACKGROUND_ASSESSMENT_DONE" in line and "wall_s=" in line and "cpu_s=" in line for line in printed)
