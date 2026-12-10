"""A trainer source behind another trainer is not selectable until that gate is cleared (the engage walk would trigger the gate's battle unprepared).

Found on Route 104: the navigator's engage mode walks through OTHER trainers' sight lines with ``forced_trainer_exposure=False``.
"""

from types import SimpleNamespace

from modules.navigation import NavigationError, NavigationSearchLimitExceeded
from modules.nuzlocke import resource_runtime as rr

MAP = (0, 19)


def trigger(identity, *tiles):
    return SimpleNamespace(
        affordance_id=identity, hazard_locations=frozenset((MAP, tile) for tile in tiles), hazard_kind="trainer"
    )


WORLD = SimpleNamespace(
    triggers=(
        trigger("trainer:(0, 19):1", (5, 5)),
        trigger("trainer:(0, 19):2", (9, 9)),
        trigger("trainer:(0, 19):3", (2, 2)),
    )
)


def planner(shortest_crosses, avoiding="found"):
    """Fake navigator: the IGNORE search returns a route over ``shortest_crosses`` tiles; the AVOID search per ``avoiding``."""

    calls = []

    def plan(world, start, goal, **kwargs):
        calls.append(
            (goal.constraints.trainer_mode.name, goal.constraints.avoid_trainer_ids, kwargs.get("max_expansions"))
        )
        if goal.constraints.trainer_mode.name == "IGNORE":
            tiles = [(MAP, tile) for tile in shortest_crosses] or [(MAP, (0, 0))]
            return SimpleNamespace(actions=tuple(SimpleNamespace(source=t, destination=t) for t in tiles)), None
        if avoiding == "found":
            return SimpleNamespace(actions=(SimpleNamespace(source=(MAP, (0, 0)), destination=(MAP, (0, 1))),)), None
        if avoiding == "limit":
            raise NavigationSearchLimitExceeded("limit")
        raise NavigationError("No legal route")

    plan.calls = calls
    return plan


def status(monkeypatch, shortest_crosses, avoiding="found", target="trainer:(0, 19):3"):
    plan = planner(shortest_crosses, avoiding)
    monkeypatch.setattr(rr, "plan_with_world_navigation", plan)
    return rr.trainer_gate_status(WORLD, (MAP, (1, 1)), target), plan


def test_a_route_that_crosses_nobody_is_free_after_one_search(monkeypatch):
    result, plan = status(monkeypatch, [])
    assert result == (False, frozenset()) and len(plan.calls) == 1


def test_a_crossing_route_with_a_crossing_free_alternative_is_not_gated(monkeypatch):
    result, plan = status(monkeypatch, [(5, 5)], avoiding="found")
    assert result == (False, frozenset({"trainer:(0, 19):1"}))
    # the second search avoids every OTHER trainer (never the target) and is limited
    mode, avoided, limit = plan.calls[1]
    assert (
        mode == "AVOID"
        and avoided == frozenset({"trainer:(0, 19):1", "trainer:(0, 19):2"})
        and limit == rr._GATE_SEARCH_MAX_EXPANSIONS
    )


def test_no_crossing_free_route_means_gated_by_the_trainers_the_shortest_route_crosses(monkeypatch):
    result, _ = status(monkeypatch, [(5, 5), (9, 9)], avoiding="none")
    assert result == (True, frozenset({"trainer:(0, 19):1", "trainer:(0, 19):2"}))


def test_a_search_limit_on_the_avoiding_search_counts_as_gated_the_conservative_answer(monkeypatch):
    result, _ = status(monkeypatch, [(5, 5)], avoiding="limit")
    assert result == (True, frozenset({"trainer:(0, 19):1"}))


def test_a_trainer_whose_shortest_route_cannot_be_found_is_not_judged(monkeypatch):
    def plan(*_args, **_kwargs):
        raise NavigationSearchLimitExceeded("limit")

    monkeypatch.setattr(rr, "plan_with_world_navigation", plan)
    assert rr.trainer_gate_status(WORLD, (MAP, (1, 1)), "trainer:(0, 19):3") is None


def test_without_other_trainer_hazards_nothing_is_judged():
    world = SimpleNamespace(triggers=(trigger("trainer:(0, 19):3", (2, 2)),))
    assert rr.trainer_gate_status(world, (MAP, (1, 1)), "trainer:(0, 19):3") is None


def test_the_target_trainers_own_other_spelling_is_not_a_crossing(monkeypatch):
    # the same trainer under the named spelling must not count as "another trainer" the route crosses
    world = SimpleNamespace(
        triggers=(trigger("trainer:Route 104 (0, 19):3", (2, 2)), trigger("trainer:(0, 19):1", (5, 5)))
    )
    monkeypatch.setattr(rr, "plan_with_world_navigation", planner([(2, 2)]))
    assert rr.trainer_gate_status(world, (MAP, (1, 1)), "trainer:(0, 19):3") == (False, frozenset())


def test_gates_and_unlock_counts_over_a_candidate_list(monkeypatch):
    def fake_status(world, start, trainer_id):
        return {
            "trainer:(0, 19):3": (True, frozenset({"trainer:(0, 19):1"})),
            "trainer:(0, 19):2": (True, frozenset({"trainer:Route 104 (0, 19):1"})),
        }.get(trainer_id, (False, frozenset()))

    monkeypatch.setattr(rr, "trainer_gate_status", fake_status)
    trainers = [("trainer:(0, 19):1", set()), ("trainer:(0, 19):2", set()), ("trainer:(0, 19):3", set())]
    gated, unlocks = rr._gate_trainers(WORLD, (MAP, (1, 1)), trainers)
    assert set(gated) == {"trainer:(0, 19):2", "trainer:(0, 19):3"}
    assert unlocks == {"trainer:(0, 19):1": 2}  # both spellings of the same gate count together


def test_an_unjudged_trainer_is_never_treated_as_gated(monkeypatch):
    monkeypatch.setattr(rr, "trainer_gate_status", lambda *_: None)
    gated, unlocks = rr._gate_trainers(WORLD, (MAP, (1, 1)), [("trainer:(0, 19):3", set())])
    assert gated == {} and unlocks == {}


def test_the_selection_drops_gated_sources_and_ranks_a_gate_by_what_it_unlocks():
    import inspect

    source = inspect.getsource(rr._preparation_navigation_goal)
    assert "_gate_trainers(world, start, trainers)" in source
    assert "trainers = [item for item in trainers if item[0] not in gated]" in source
    assert "_UNLOCK_BONUS * unlocks.get(canonical_trainer_id(trainer_id), 0)" in source
