"""Whether a free item is worth collecting: value from the ROM item table, cost from detour and danger, readiness before unclaimed grass."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from modules.map_items import load_map_items
from modules.nuzlocke.item_pickups import (
    PickupPolicy,
    PickupSituation,
    PickupVerdict,
    SupplyPosition,
    area_is_risky,
    assess_pickup,
    capture_gap,
    item_facts,
    pickup_value,
)
from modules.scene_battles import FIRERED

SHORT = SupplyPosition(pokeballs=2, pokeball_target=10, antidotes=0, antidote_target=4, potions=1, potion_target=5)
STOCKED = SupplyPosition(pokeballs=12, pokeball_target=10, antidotes=6, antidote_target=4, potions=9, potion_target=5)


def pickup(map_const, item, kind=None):
    return next(
        p
        for p in load_map_items(FIRERED)
        if p.map_const == map_const and p.item == item and (kind is None or p.kind == kind)
    )


def test_items_resolve_by_constant_including_tms_and_odd_spellings():
    assert item_facts("ITEM_POKE_BALL").price == 200
    assert item_facts("ITEM_PARALYZE_HEAL").name == "Parlyz Heal"
    assert item_facts("ITEM_TM28").name == "TM28"
    assert item_facts("ITEM_NOT_AN_ITEM") is None


def test_a_ball_is_worth_its_buy_price_while_the_reserve_is_short_and_its_sell_price_after():
    assert pickup_value("ITEM_POKE_BALL", 1, SHORT).yen == 200
    assert pickup_value("ITEM_POKE_BALL", 1, STOCKED).yen == 100


def test_a_revive_is_only_worth_selling():
    value = pickup_value("ITEM_REVIVE", 1, SHORT)
    assert value.yen == 750 == value.sell


def test_medicine_the_bot_restocks_is_worth_its_buy_price_when_short_and_unknown_stock_is_not_short():
    assert pickup_value("ITEM_POTION", 1, SHORT).yen == 300
    assert pickup_value("ITEM_POTION", 1, STOCKED).yen == 150
    assert pickup_value("ITEM_POTION", 1, SupplyPosition()).yen == 150
    assert pickup_value("ITEM_ANTIDOTE", 1, SHORT).yen == 100
    assert pickup_value("ITEM_ETHER", 1, SHORT).yen == 600


def test_a_key_item_and_an_unknown_item_are_worth_nothing():
    assert pickup_value("ITEM_TOWN_MAP", 1, SHORT).yen == 0
    assert pickup_value("ITEM_SOMETHING_ELSE", 1, SHORT).yen == 0


def situation(**kw):
    base = dict(available=True, detour_steps=0, risky=False, capture_gap=None)
    base.update(kw)
    return PickupSituation(**base)


def test_an_on_route_item_is_collected_and_says_why():
    verdict = assess_pickup(pickup("MAP_ROUTE2", "ITEM_ETHER"), situation(), SHORT)
    assert verdict.verdict is PickupVerdict.COLLECT and "on the route" in verdict.reason


def test_a_far_cheap_item_is_deferred_with_the_arithmetic():
    verdict = assess_pickup(pickup("MAP_ROUTE2", "ITEM_PARALYZE_HEAL"), situation(detour_steps=200), STOCKED)
    assert verdict.verdict is PickupVerdict.DEFER and "200-step round trip" in verdict.reason


def test_danger_raises_the_cost_of_a_detour():
    item = pickup("MAP_VIRIDIAN_FOREST", "ITEM_POKE_BALL", "ground")
    calm = assess_pickup(item, situation(detour_steps=40), SHORT, PickupPolicy(yen_per_step=4))
    risky = assess_pickup(item, situation(detour_steps=40, risky=True), SHORT, PickupPolicy(yen_per_step=4))
    assert calm.verdict is PickupVerdict.COLLECT and risky.verdict is PickupVerdict.DEFER


def test_an_unclaimed_encounter_without_capture_readiness_defers_even_on_route():
    verdict = assess_pickup(pickup("MAP_ROUTE2", "ITEM_ETHER"), situation(capture_gap="no Poké Ball in the bag"), SHORT)
    assert (
        verdict.verdict is PickupVerdict.DEFER
        and "first encounter" in verdict.reason
        and "no Poké Ball" in verdict.reason
    )


def test_unavailable_and_unknown_pickups_are_skipped_never_collected():
    item = pickup("MAP_ROUTE2", "ITEM_ETHER")
    assert assess_pickup(item, situation(available=False), SHORT).verdict is PickupVerdict.SKIP
    assert assess_pickup(item, situation(available=None), SHORT).verdict is PickupVerdict.SKIP
    assert assess_pickup(item, situation(detour_steps=None), SHORT).verdict is PickupVerdict.DEFER


def test_a_pickup_behind_a_trainer_battle_is_skipped():
    assert (
        assess_pickup(replace(pickup("MAP_ROUTE2", "ITEM_ETHER"), needs_battle=True), situation(), SHORT).verdict
        is PickupVerdict.SKIP
    )


def test_capture_gap_names_what_is_missing():
    table = ("a",)
    ready = SimpleNamespace(ready=True, covered_fraction=1.0, required_fraction=0.8)
    short = SimpleNamespace(ready=False, covered_fraction=0.5, required_fraction=0.8)
    assert capture_gap(table, (), 0, first_encounter_open=True) == "no Poké Ball in the bag"
    assert capture_gap(table, (), 3, first_encounter_open=True, coverage_fn=lambda *a: short).startswith(
        "the party carries 50%"
    )
    assert capture_gap(table, (), 3, first_encounter_open=True, coverage_fn=lambda *a: ready) is None
    assert (
        capture_gap(table, (), 0, first_encounter_open=False) is None
    )  # the encounter is already owned: nothing to burn
    assert capture_gap((), (), 0, first_encounter_open=True) is None  # no wild table here


def test_area_risk_follows_the_carry_and_unknown_is_not_risky_or_safe():
    member = SimpleNamespace(level=5, total_hp=20, current_hp=20, is_egg=False)
    clears = lambda m, e: SimpleNamespace(floor=10, viable_when_healed=True)
    fails = lambda m, e: SimpleNamespace(floor=30, viable_when_healed=False)
    assert area_is_risky((member,), ("a",), exposure_fn=clears) is False
    assert area_is_risky((member,), ("a",), exposure_fn=fails) is True
    assert area_is_risky((member,), (), exposure_fn=fails) is None
    assert (
        area_is_risky((member,), ("a",), exposure_fn=lambda m, e: SimpleNamespace(floor=None, viable_when_healed=True))
        is None
    )
