"""Funding-trainer readiness is lazy, capped, cached and bounded."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.nuzlocke import emerald_capabilities as caps
from modules.nuzlocke.emerald_capabilities import _MoneyTrainerTarget


def target(index: int, cost: int) -> _MoneyTrainerTarget:
    return _MoneyTrainerTarget((0, 17), f"trainer:{index}", cost, "observed")


def pokemon(level=5, hp=20, total=20, species="Torchic"):
    return SimpleNamespace(
        species=SimpleNamespace(name=species),
        level=level,
        current_hp=hp,
        total_hp=total,
        is_egg=False,
        moves=(SimpleNamespace(move=SimpleNamespace(name="Scratch")),),
    )


class Harness:
    def __init__(self, statuses, party=None):
        self.statuses = dict(statuses)
        self.party = [pokemon()] if party is None else party
        self.calls: list[str] = []

    def assess(self, checkpoint, party, **kwargs):
        self.calls.append(checkpoint.trainer_id)
        self.budget = kwargs.get("time_budget_seconds")
        status = self.statuses[checkpoint.trainer_id]
        return SimpleNamespace(status=SimpleNamespace(value=status), reason=f"{status} reason")

    def patches(self, candidates):
        return (
            patch.object(
                caps,
                "trainer_checkpoint_for_source",
                lambda trainer_id, script_symbol=None: SimpleNamespace(trainer_id=trainer_id, party=(1,)),
            ),
            patch.object(caps, "assess_live_trainer_checkpoint", self.assess),
            patch.object(caps, "get_party", lambda: self.party),
            patch.object(caps, "_observed_money_trainer_candidates", lambda observation: tuple(candidates)),
            patch("modules.nuzlocke.trainer_preparation.projected_trainer_experience", lambda checkpoint: 0),
        )


def run(harness, candidates, **kwargs):
    patches = harness.patches(candidates)
    for item in patches:
        item.start()
    try:
        stream = caps._cooperative_money_trainer_candidates(object(), **kwargs)
        while True:
            try:
                next(stream)
            except StopIteration as stop:
                return stop.value
    finally:
        for item in patches:
            item.stop()


@pytest.fixture(autouse=True)
def fresh_cache():
    caps.clear_money_readiness_cache()
    yield
    caps.clear_money_readiness_cache()


def test_assessment_stops_at_first_ready_candidate_in_given_order():
    harness = Harness({"trainer:1": "prepare", "trainer:2": "ready", "trainer:3": "ready"})
    result = run(harness, [target(1, 10), target(2, 20), target(3, 30)])
    assert harness.calls == ["trainer:1", "trainer:2"]
    statuses = {item.trainer_id: item.readiness_status for item in result}
    assert statuses == {"trainer:1": "prepare", "trainer:2": "ready", "trainer:3": "not_assessed"}


def test_assessment_cap_limits_fresh_searches_and_leaves_rest_unselectable():
    harness = Harness({f"trainer:{i}": "prepare" for i in range(8)})
    result = run(harness, [target(i, i) for i in range(8)], max_assessed=4)
    assert len(harness.calls) == 4
    unassessed = [item for item in result if item.readiness_status == "not_assessed"]
    assert len(unassessed) == 4
    assert not any(caps._money_trainer_is_ready(item) for item in unassessed)
    assert "cap of 4" in unassessed[0].readiness_reason


def test_cached_result_is_reused_only_for_the_same_party_state():
    harness = Harness({"trainer:1": "ready"})
    run(harness, [target(1, 1)])
    run(harness, [target(1, 1)])  # same party, same HP
    assert harness.calls == ["trainer:1"]
    harness.party = [pokemon(hp=15)]  # a different HP can change the answer, so it is recomputed
    run(harness, [target(1, 1)])
    assert harness.calls == ["trainer:1", "trainer:1"]


@pytest.mark.parametrize(
    "changed",
    [
        lambda: [pokemon(level=6)],
        lambda: [pokemon(total=25)],
        lambda: [pokemon(hp=5)],  # crosses the half-HP line
        lambda: [pokemon(), pokemon(species="Lotad")],
    ],
)
def test_cache_is_invalidated_when_the_party_changes(changed):
    harness = Harness({"trainer:1": "ready"})
    run(harness, [target(1, 1)])
    harness.party = changed()
    run(harness, [target(1, 1)])
    assert harness.calls == ["trainer:1", "trainer:1"]


def test_skip_excludes_attempted_trainers_without_assessing_them():
    harness = Harness({"trainer:1": "ready", "trainer:2": "ready"})
    result = run(harness, [target(1, 1), target(2, 2)], skip=frozenset({((0, 17), "trainer:1")}))
    assert harness.calls == ["trainer:2"]
    assert [item.trainer_id for item in result] == ["trainer:2"]


def test_each_search_receives_a_time_budget():
    harness = Harness({"trainer:1": "ready"})
    run(harness, [target(1, 1)])
    assert harness.budget == caps._MONEY_READINESS_BUDGET_SECONDS


def test_fresh_and_cached_assessments_are_logged_in_the_normal_log():
    # ``print_always`` is the unconditional channel (``diagnostic_print`` is
    # silent without --debug), so the record must go through it.
    records: list[str] = []
    harness = Harness({"trainer:1": "ready"})
    with patch.object(
        caps, "print_always", lambda message: records.append(message() if callable(message) else message)
    ):
        run(harness, [target(1, 1)])
        run(harness, [target(1, 1)])
    assert len(records) == 2
    assert all("CAMPAIGN_MONEY_TRAINER_ASSESSED" in record for record in records)
    assert "elapsed=" in records[0] and "cached" in records[1]
