"""The reserve floor: a usable bench, as high as the area's top wild level and within a gap of the carry (owner policy, 2026-11-18)."""

from modules.nuzlocke.training_reserve import DEFAULT_RESERVE_GAP, raise_to_floor, reserve_floor


def test_the_floor_is_the_higher_of_the_area_top_and_the_carry_minus_the_gap():
    assert reserve_floor(5, 4, 15) == 4  # out of the gate: Routes 101-103 top out at Lv4
    assert reserve_floor(9, 6, 15) == 6  # the Woods top is Lv6; carry - 5 would only be 4
    assert reserve_floor(15, 6, 20) == 10  # later the gap to the carry dominates the area
    assert DEFAULT_RESERVE_GAP == 5


def test_the_floor_never_passes_the_carry_or_the_level_cap_and_needs_an_anchor():
    assert reserve_floor(5, 9, 15) == 5  # a strong area cannot ask more of the bench than the carry has
    assert reserve_floor(14, 6, 8) == 8  # capped (carry - 5 would be 9)
    assert reserve_floor(None, 6, 15) is None
    assert reserve_floor(0, None, None) is None


def accepting(limits):
    """A schedule that can carry each member only up to the level in ``limits``."""

    return lambda targets: all(targets[name] <= limits.get(name, targets[name]) for name in targets)


def test_each_member_is_raised_as_far_as_the_schedule_can_carry_it_weakest_first():
    targets = {"Carry": 9, "Mid": 5, "Weak": 3}
    levels = {"Carry": 9, "Mid": 5, "Weak": 3}
    outcome = raise_to_floor(targets, levels, 6, accepting({"Weak": 5}))
    assert dict(outcome.targets) == {"Carry": 9, "Mid": 6, "Weak": 5}
    assert [name for name, _, _ in outcome.raised] == ["Weak", "Mid"]  # weakest first
    assert outcome.skipped == (("Weak", "raised only to 5 of 6"),)


def test_a_member_that_cannot_be_raised_is_skipped_with_its_reason_and_never_forced():
    targets = {"Carry": 9, "Weak": 3}
    outcome = raise_to_floor(targets, targets, 6, accepting({"Weak": 3}))
    assert dict(outcome.targets) == targets and outcome.raised == ()
    assert outcome.skipped[0][0] == "Weak" and "no way to carry it" in outcome.skipped[0][1]


def test_members_already_at_the_floor_and_a_missing_floor_change_nothing():
    targets = {"Carry": 9, "Mid": 6}
    assert dict(raise_to_floor(targets, targets, 6, lambda t: True).targets) == targets
    unchanged = raise_to_floor(targets, targets, None, lambda t: True)
    assert unchanged.floor is None and dict(unchanged.targets) == targets and unchanged.describe() == "no reserve floor"


def test_the_search_stops_when_its_time_is_spent_and_says_so():
    clock = iter(range(100))
    outcome = raise_to_floor(
        {"Carry": 9, "Weak": 3},
        {"Carry": 9, "Weak": 3},
        6,
        lambda t: False,
        budget_seconds=0,
        clock=lambda: next(clock),
    )
    assert outcome.raised == () and outcome.skipped == (("Weak", "reserve search ran out of time"),)


def test_the_plan_reports_the_floor_and_raises_the_bench_from_the_objectives_table(monkeypatch):
    from tests.test_training_independence import (
        _plans,
        assess_trainee,
    )  # the real Woods / Route 102 / Route 104 tables of run 9

    plan = _plans(monkeypatch, 9)(assess_trainee)
    assert plan.reserve is not None and plan.reserve.floor == 6  # the Woods' top level, not a farther map's
    raised = {name: after for name, _before, after in plan.reserve.raised}
    assert raised and all(after <= 6 for after in raised.values())
    assert plan.plan.target_of("Wingull") == raised["Wingull"] and "reserve_floor=6" in plan.describe()
