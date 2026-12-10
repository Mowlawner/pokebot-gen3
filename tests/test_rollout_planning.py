"""Rollout planning as the bot uses it: the plan's next action, its plain-language intent, and checking that action against the search's roots."""

import random
from types import SimpleNamespace

from modules.battle_planner import BattlePlanner
from modules.battle_rollout import Foe, Plan, Scenario, SimMon, SimMove, choose_live_plan, next_step


def move(name, low=0, high=0, accuracy=1.0, effect="HIT", pp=0):
    return SimMove(name, low, high, accuracy, True, effect, pp=pp, crit_chance=0.0)


def mon(name, hp, moves, party_index, speed=20, incoming=None):
    return SimMon(name, hp, hp, speed, tuple(moves), incoming or {"Hit": (8, 8)}, party_index=party_index)


def duel(**kwargs):
    sand = move("Sand-attack", effect="ACCURACY_DOWN")
    poke = move("Poke", 2, 2)
    mons = [mon("Wingull", 40, [move("Splash")], 0), mon("Shelly", 60, [sand, poke], 5)]
    foe = Foe("Nosepass", 60, 60, 1, (move("Hit", 8, 8),))
    return Scenario(tuple(mons), foe, "Wingull", foe_policy="worst", **kwargs)


def test_a_plan_whose_opener_is_not_on_the_field_starts_with_a_switch():
    assert next_step(duel(), Plan("Shelly", "Sand-attack", 6, "Poke")) == ("switch", "Shelly")


def test_setup_comes_before_the_finisher_and_a_handoff_after_it():
    scenario = Scenario(duel().mons, duel().foe, "Shelly", foe_policy="worst")
    assert next_step(scenario, Plan("Shelly", "Sand-attack", 4, "Poke")) == ("move", "Sand-attack")
    assert next_step(scenario, Plan("Shelly", None, 0, "Poke")) == ("move", "Poke")
    assert next_step(scenario, Plan("Shelly", "Sand-attack", 2, "Poke", handoff="Wingull")) == ("move", "Sand-attack")


def test_choose_live_plan_names_members_by_nickname_and_species_and_states_its_idea():
    scenario = duel(can_switch=True)
    summary = choose_live_plan(
        scenario, {0: "Andres (Wingull)", 5: "Shelly (Nincada)"}, rollouts=200, screen=40, budget_seconds=5.0
    )
    assert summary is not None and summary.opener == "Shelly (Nincada)" and summary.setup == "Sand-attack"
    assert "Shelly (Nincada)" in summary.intent and "foe's accuracy" in summary.intent
    assert (
        summary.next_kind == "switch" and summary.next_target == 5
    )  # a party index, ready to become the switch action
    assert summary.expected_faints <= summary.stay_in_faints
    assert "foe always hits hardest" in summary.assumptions


def roots(*items):
    return tuple(SimpleNamespace(action_kind=kind, action_index=index) for kind, index in items)


def test_the_plans_next_step_is_matched_to_the_search_root_for_it():
    context = SimpleNamespace(
        moves=(SimpleNamespace(index=0, name="Growl"), SimpleNamespace(index=3, name="Sand-attack")),
        items=(
            SimpleNamespace(quantity=0, heal_amount=0, is_capture_ball=True),
            SimpleNamespace(quantity=2, heal_amount=20, is_capture_ball=False),
        ),
    )
    available = roots(("move", 0), ("move", 3), ("switch", 5), ("item", 1))
    find = BattlePlanner._root_for_step
    assert find(context, available, SimpleNamespace(next_kind="move", next_target="Sand-attack")).action_index == 3
    assert find(context, available, SimpleNamespace(next_kind="switch", next_target=5)).action_kind == "switch"
    assert find(context, available, SimpleNamespace(next_kind="potion", next_target=None)).action_index == 1
    assert find(context, available, SimpleNamespace(next_kind="move", next_target="Missing")) is None
    assert find(context, roots(("move", 0)), SimpleNamespace(next_kind="switch", next_target=5)) is None


def test_a_plan_keeps_one_name_per_member_whether_it_is_the_active_one_or_on_the_bench():
    """Contexts call the active member by species and the bench by nickname; the plan's name for it must not change when it moves between them."""

    from dataclasses import replace

    labels = {0: "Andres (Wingull)", 5: "Shelly (Nincada)"}
    on_bench = choose_live_plan(duel(can_switch=True), labels, rollouts=120, screen=30, budget_seconds=5.0)
    active = Scenario(duel().mons, duel().foe, "Shelly", foe_policy="worst", can_switch=True)
    on_field = choose_live_plan(active, labels, rollouts=120, screen=30, budget_seconds=5.0)
    assert "Shelly (Nincada)" in on_bench.label and "Shelly (Nincada)" in on_field.label
    assert on_bench.foe == on_field.foe == "Nosepass"
