"""The preparation loop answers poison before it walks on (supervised run 12: poisoned Torchic, 13/29, walked toward a trainer with Antidotes in the bag)."""

import ast
import inspect
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.nuzlocke import campaign_preparation_loop as cpl
from modules.nuzlocke import resource_runtime as rr
from modules.nuzlocke.resource_policy import HealingResource, PartyResource, ResourceSnapshot
from modules.pokemon import StatusCondition


def mon(status, hp=20, egg=False):
    return SimpleNamespace(status_condition=status, current_hp=hp, is_egg=egg)


def loop(handler):
    return cpl.CampaignPreparationLoopController(poison_handler=handler)


@pytest.mark.parametrize("status", [StatusCondition.Poison, StatusCondition.BadPoison])
def test_a_living_poisoned_member_after_a_battle_is_noted_whichever_poison_it_is(status):
    controller = loop(lambda: iter(()))
    with patch.object(cpl, "get_party", lambda: [mon(StatusCondition.Healthy), mon(status)]):
        controller._note_poison_after_battle()
    assert controller._poison_pending is True


def test_nothing_is_noted_for_a_healthy_party_a_fainted_or_egg_member_or_no_handler():
    controller = loop(lambda: iter(()))
    with patch.object(
        cpl,
        "get_party",
        lambda: [
            mon(StatusCondition.Healthy),
            mon(StatusCondition.Poison, hp=0),
            mon(StatusCondition.Poison, egg=True),
        ],
    ):
        controller._note_poison_after_battle()
    assert controller._poison_pending is False
    plain = cpl.CampaignPreparationLoopController()
    with patch.object(cpl, "get_party", lambda: [mon(StatusCondition.Poison)]):
        plain._note_poison_after_battle()
    assert plain._poison_pending is False


@pytest.mark.parametrize("outcome, heals_at_center", [("cured", False), ("center", True), ("none", False)])
def test_the_handler_runs_once_and_only_a_center_answer_sends_the_loop_to_heal(outcome, heals_at_center):
    calls = []

    def handler():
        calls.append(1)
        yield "working"
        return outcome

    controller = loop(handler)
    controller._poison_pending = True
    assert list(controller._respond_to_poison()) == ["working"]
    assert list(controller._respond_to_poison()) == []  # answered: not asked again until another battle notes poison
    assert calls == [1] and controller._needs_healing is heals_at_center and controller._poison_pending is False


def snapshot(*statuses, items=()):
    return ResourceSnapshot(
        party=tuple(PartyResource(current_hp=hp, max_hp=29, status=status) for hp, status in statuses),
        bag_healing_items=tuple(items),
    )


def run_handler(resources, route):
    used = []

    def fake_use(item):
        used.append(item.name)
        yield "using"

    with patch.object(rr, "observe_resource_snapshot", lambda: resources), patch.object(
        rr, "observe_route_recovery", lambda: route
    ), patch.object(rr, "_use_field_recovery_item", fake_use), patch.object(
        rr, "print_always", lambda producer: producer()
    ):
        generator = rr._respond_to_poison_in_preparation()
        steps = []
        while True:
            try:
                steps.append(next(generator))
            except StopIteration as stop:
                return stop.value, used, steps


ANTIDOTE = HealingResource("Antidote", 3, 0)
FAR = SimpleNamespace(center_available=True, safe_to_reach_center=True, distance_to_center=120)
NEAR = SimpleNamespace(center_available=True, safe_to_reach_center=True, distance_to_center=20)
NONE = SimpleNamespace(center_available=False, safe_to_reach_center=False, distance_to_center=None)


@pytest.mark.parametrize("status", ["poisoned", "badly poisoned"])
def test_a_weak_poisoned_member_far_from_a_center_is_cured_from_the_bag(status):
    outcome, used, _ = run_handler(snapshot((13, status), items=(ANTIDOTE,)), FAR)
    assert (outcome, used) == ("cured", ["Antidote"])


def test_a_survivable_walk_keeps_the_consumable_and_answers_center():
    assert run_handler(snapshot((29, "poisoned"), items=(ANTIDOTE,)), NEAR)[:2] == ("center", [])


def test_no_center_route_with_a_cure_in_the_bag_cures_and_without_one_answers_center():
    assert run_handler(snapshot((29, "poisoned"), items=(ANTIDOTE,)), NONE)[:2] == ("cured", ["Antidote"])
    assert run_handler(snapshot((13, "poisoned")), FAR)[:2] == (
        "center",
        [],
    )  # nothing to cure with: the Center, flagged in the log


def test_a_healthy_party_is_left_alone():
    assert run_handler(snapshot((29, "none"), items=(ANTIDOTE,)), FAR)[:2] == ("none", [])


def test_the_preparation_loop_is_built_with_the_poison_handler():
    """Wiring guard: the controller builds the loop in ``_execute_campaign_preparation``; without the keyword the response never runs."""

    tree = ast.parse(inspect.getsource(rr))
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "CampaignPreparationLoopController"
    ]
    assert calls and all(any(keyword.arg == "poison_handler" for keyword in call.keywords) for call in calls)


def test_poison_during_the_walk_to_the_spot_stops_the_walk(monkeypatch):
    """Run 56: a lead poisoned on the walk back from the Center kept walking to a spot far from any Center."""

    import modules.nuzlocke.campaign_preparation_loop as cpl

    steps = []

    def walk(_map, _position):
        for index in range(1000):
            steps.append(index)
            yield None

    controller = cpl.CampaignPreparationLoopController(poison_handler=lambda: iter(()), travel_handler=walk)
    poisoned_after = {"frames": 95}

    def note():
        if len(steps) >= poisoned_after["frames"]:
            controller._poison_pending = True

    monkeypatch.setattr(controller, "_note_poison_after_battle", note)
    generator = controller._travel_to_spot("MAP", (1, 1))
    result = None
    try:
        while True:
            next(generator)
    except StopIteration as stop:
        result = stop.value
    assert result is True
    assert len(steps) < 200  # stopped at the first check after poisoning, not at the end of the walk


def test_a_clean_walk_to_the_spot_reports_no_interruption():
    import modules.nuzlocke.campaign_preparation_loop as cpl

    controller = cpl.CampaignPreparationLoopController(
        poison_handler=lambda: iter(()), travel_handler=lambda m, p: iter([None] * 70)
    )
    generator = controller._travel_to_spot("MAP", (1, 1))
    result = None
    try:
        while True:
            next(generator)
    except StopIteration as stop:
        result = stop.value
    assert result is False
