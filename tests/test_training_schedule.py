"""The schedule that carries out a coverage plan: independent trainability first, then the targets, never overleveling."""

from modules.nuzlocke.training_schedule import (
    Assignment,
    NoRoute,
    TrainRoute,
    choose_assignment,
    may_participate,
    simulate,
)


def exp_curve(name, level):  # a simple medium-fast curve, the same for everyone
    return level**3


def alone(map_id, exp=40.0):
    return TrainRoute(map_id, True, (), exp)


def assisted(map_id, partners, exp=40.0):
    return TrainRoute(map_id, False, tuple(partners), exp)


def test_a_member_at_its_target_may_not_take_part_but_an_unplanned_member_is_unrestricted():
    assert may_participate(8, 9) and not may_participate(9, 9) and not may_participate(10, 9)
    assert may_participate(30, None)


def test_nothing_to_do_when_everyone_is_at_target():
    assert choose_assignment({"A": 9, "B": 8}, {"A": 9, "B": 8}, lambda name: []) is None


def test_a_trainee_that_can_train_alone_does_so_with_no_partner():
    decision = choose_assignment({"A": 9, "B": 4}, {"A": 9, "B": 8}, lambda name: [alone("r101"), alone("r102", 60.0)])
    assert isinstance(decision, Assignment) and decision.trainee == "B" and decision.partner is None
    assert decision.independent and decision.map_id == "r102"  # the richest independent route


def test_a_trainee_without_an_independent_route_is_helped_first_by_the_partner_with_the_most_headroom():
    levels, targets = {"A": 9, "B": 2, "C": 5}, {"A": 9, "B": 9, "C": 12}
    routes = {
        "B": [assisted("r104", ["A", "C"])],
        "C": [alone("r101")],
    }
    decision = choose_assignment(levels, targets, lambda name: routes.get(name, []))
    assert decision.trainee == "B" and decision.independent is False
    assert decision.partner == "C"  # A has no headroom (at its target), C has 7


def test_independent_trainability_comes_before_the_largest_deficit():
    """B is far from independent; C has the larger deficit but can already train alone. B is lifted first."""

    levels, targets = {"B": 4, "C": 2, "P": 5}, {"B": 8, "C": 9, "P": 10}
    routes = {"B": [assisted("r102", ["P"])], "C": [alone("r101")]}
    decision = choose_assignment(levels, targets, lambda name: routes.get(name, []))
    assert decision.trainee == "B" and decision.partner == "P"


def test_no_route_when_help_is_needed_and_no_partner_has_headroom():
    result = choose_assignment(
        {"A": 9, "B": 2}, {"A": 9, "B": 9}, lambda name: [assisted("r104", ["A"])] if name == "B" else []
    )
    assert isinstance(result, NoRoute) and "no partner with headroom" in result.reason
    assert result.trainees == ("B",)


def test_the_sim_reaches_every_target_and_nobody_exceeds_theirs_when_a_route_exists():
    routes = {"B": [alone("r101", 30.0)], "A": []}
    result = simulate({"A": 9, "B": 2}, {"A": 9, "B": 8}, lambda name, levels: routes.get(name, []), exp_curve)
    assert result.reached and result.levels["B"] == 8 and result.levels["A"] == 9
    assert result.exceeded == [] and result.no_route is None


def test_the_sim_uses_the_partners_headroom_and_stops_it_at_its_target():
    """B needs help until Lv5 opens a solo route; the partner spends headroom but never passes its own target."""

    def routes_at(name, levels):
        if name == "B":
            return [alone("r102", 50.0)] if levels["B"] >= 5 else [assisted("r101", ["P"], 50.0)]
        return [alone("r101", 30.0)]  # P can also train alone

    result = simulate({"B": 2, "P": 6}, {"B": 9, "P": 9}, routes_at, exp_curve)
    assert result.reached and result.levels == {"B": 9, "P": 9}
    assert result.exceeded == []
    assert any(partner == "P" for _, _, _, partner in result.steps)  # it did assist, early on


def test_the_sim_reports_no_route_instead_of_overleveling_when_the_partner_runs_out_of_headroom():
    def routes_at(name, levels):
        return [assisted("r101", ["P"], 400.0)] if name == "B" else []  # B never becomes independent

    result = simulate({"B": 2, "P": 6}, {"B": 9, "P": 7}, routes_at, exp_curve)
    assert not result.reached and result.no_route is not None
    assert result.exceeded == []
    assert result.levels["P"] <= 7
