"""Training must never happen in an area whose one wild encounter is still open: whatever non-duplicate Pokémon is
met there is the encounter, and fighting or fleeing it spends it."""

from dataclasses import replace
from unittest.mock import patch

import pytest

from modules.nuzlocke.rule_config import CampaignRulesConfig
from modules.nuzlocke.rules import CAPTURED, FAINTED, LOST, PENDING, UNKNOWN, LocationEncounter, NuzlockeCampaignState
from modules.nuzlocke.runtime import NuzlockeRuntime

AREA = (1, 2)


def runtime_with(status, *, pokedex=True, rules=("one_encounter_per_area", "species_clause"), recorded=True):
    from tests.test_nuzlocke_runtime import InventorySnapshot, ItemQuantity, snapshot

    runtime = NuzlockeRuntime(rule_config=CampaignRulesConfig.from_names(list(rules)))
    balls = InventorySnapshot((), (ItemQuantity("Poké Ball", 3),), ())
    runtime.update(replace(snapshot(1, pokedex_received=pokedex), inventory=balls))
    encounters = (LocationEncounter(AREA, status, eligible=True),) if recorded else ()
    runtime.rules_projection._state = NuzlockeCampaignState(encounters=encounters)
    return runtime


@pytest.mark.parametrize("status", [PENDING, UNKNOWN])
def test_an_unspent_or_unknown_encounter_is_open(status):
    assert runtime_with(status).area_encounter_open(AREA) is True


@pytest.mark.parametrize("status", [CAPTURED, LOST, FAINTED])
def test_a_spent_encounter_is_not_open(status):
    assert runtime_with(status).area_encounter_open(AREA) is False


def test_an_area_with_no_recorded_encounter_is_open():
    assert runtime_with(PENDING, recorded=False).area_encounter_open(AREA) is True


def test_before_the_pokedex_no_area_is_open():
    assert runtime_with(PENDING, pokedex=False).area_encounter_open(AREA) is False


def test_without_the_one_encounter_rule_no_area_is_open():
    assert runtime_with(PENDING, rules=("species_clause",)).area_encounter_open(AREA) is False


def test_unknown_facts_and_an_unknown_location_count_as_open():
    assert NuzlockeRuntime().area_encounter_open(AREA) is True
    assert runtime_with(CAPTURED).area_encounter_open(None) is True


def test_training_is_only_offered_on_reachable_maps_whose_encounter_is_spent():
    from modules.nuzlocke import resource_runtime as rr

    for open_now, reachable, expected in ((True, True, False), (False, True, True), (False, False, False)):
        with patch.object(rr, "_area_encounter_open", lambda map_id, value=open_now: value), patch.object(
            rr, "_campaign_can_reach_now", lambda map_id, value=reachable: value
        ):
            assert rr._campaign_can_train_on((0, 19)) is expected


def test_with_no_nuzlocke_runtime_nothing_is_open():
    from modules.context import context
    from modules.nuzlocke import resource_runtime as rr

    with patch.object(context, "nuzlocke_runtime", None, create=True):
        assert rr._area_encounter_open((0, 19)) is False


def test_a_failing_check_counts_as_open():
    from types import SimpleNamespace

    from modules.context import context
    from modules.nuzlocke import resource_runtime as rr

    def boom(location):
        raise RuntimeError("unreadable")

    with patch.object(context, "nuzlocke_runtime", SimpleNamespace(area_encounter_open=boom), create=True):
        assert rr._area_encounter_open((0, 19)) is True
