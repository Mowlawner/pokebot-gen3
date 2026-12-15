"""Encounter areas are the game's region-map sections: every floor of a multi-floor dungeon is one area (round 16, FireRed Mt. Moon)."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.map_data import MapFRLG, MapRSE
from modules.nuzlocke import areas, encounter_catalog
from modules.nuzlocke.campaign_objectives import encounter_task
from modules.nuzlocke.events import BattleEnded, BattleStarted, PokemonCaptured
from modules.nuzlocke.gift_claims import ClaimStatus
from modules.nuzlocke.identity import PokemonIdentity
from modules.nuzlocke.rule_config import CampaignRuleId, CampaignRulesConfig, GiftEncounterPolicy
from modules.nuzlocke.runtime import NuzlockeRuntime
from modules.nuzlocke.rules import CAPTURED, reduce_rules

MOON_1F, MOON_B1F, MOON_B2F = MapFRLG.MT_MOON_1F.value, MapFRLG.MT_MOON_B1F.value, MapFRLG.MT_MOON_B2F.value
ROUTE_3 = MapFRLG.ROUTE3.value
MOON_SECTION = 127  # LOCATION_MAP[127] == "Mt. Moon"

SECTIONS = {MOON_1F: 127, MOON_B1F: 127, MOON_B2F: 127, ROUTE_3: 100, MapFRLG.ROUTE4.value: 101}


@pytest.fixture
def mt_moon_is_one_area():
    with areas.area_resolver(lambda location: MOON_1F if location in (MOON_1F, MOON_B1F, MOON_B2F) else location):
        encounter_catalog._cached_encounter_opportunities.cache_clear()
        yield
    encounter_catalog._cached_encounter_opportunities.cache_clear()


def _start(frame, location, identity):
    return BattleStarted(
        frame, ("WILD",), False, True, False, (PokemonIdentity(1, 2, 3),), (identity,), location, opponent_species=()
    )


def _end(frame, location, identity, outcome="Caught"):
    return BattleEnded(
        frame, outcome, ("WILD",), False, True, False, (PokemonIdentity(1, 2, 3),), (identity,), location
    )


def _reduce(events):
    return reduce_rules(events)


def test_the_area_key_is_the_lowest_wild_map_of_a_section_and_a_lone_map_is_its_own_area():
    with patch("modules.map.get_maps_with_wild_encounters", return_value=tuple(SECTIONS)), patch.object(
        areas, "section_of", side_effect=lambda location: SECTIONS[tuple(location)]
    ), patch.object(areas, "section_name", return_value="Mt. Moon"):
        index = areas._build_index()
    assert index[MOON_B1F] == index[MOON_B2F] == index[MOON_1F] == min(MOON_1F, MOON_B1F, MOON_B2F)
    assert index[ROUTE_3] == ROUTE_3 and index[MapFRLG.ROUTE4.value] == MapFRLG.ROUTE4.value


def test_without_a_readable_rom_a_map_is_its_own_area():
    areas.clear_cache()
    assert areas.area_of(MOON_B2F) == MOON_B2F and areas.area_of(None) is None


def test_the_safari_zone_is_one_area_unless_the_house_rule_is_switched_off():
    zones = ((7, 1), (7, 2), (7, 3))
    patches = (
        patch("modules.map.get_maps_with_wild_encounters", return_value=zones),
        patch.object(areas, "section_of", return_value=57),
        patch.object(areas, "section_name", return_value="Safari Zone"),
    )
    try:
        for p in patches:
            p.start()
        areas.configure(safari_zone_single_area=True)
        assert set(areas._build_index().values()) == {(7, 1)}
        areas.configure(safari_zone_single_area=False)
        assert areas._build_index() == {zone: zone for zone in zones}
    finally:
        areas.configure(safari_zone_single_area=True)
        for p in patches:
            p.stop()
    assert CampaignRulesConfig().safari_zone_single_area is True
    assert CampaignRulesConfig.from_names([], safari_zone_single_area=False).safari_zone_single_area is False


def test_one_capture_on_the_first_floor_spends_the_whole_area(mt_moon_is_one_area):
    zubat, paras, geodude = (PokemonIdentity(n, 20, 30) for n in (10, 11, 12))
    state = _reduce(
        (
            _start(1, MOON_1F, zubat),
            PokemonCaptured(2, zubat, MOON_1F),
            _end(3, MOON_1F, zubat),
            _start(4, MOON_B1F, paras),
            _end(5, MOON_B1F, paras, "Fainted"),
            _start(6, MOON_B2F, geodude),
            PokemonCaptured(7, geodude, MOON_B2F),
            _end(8, MOON_B2F, geodude),
        )
    )
    eligible = [item for item in state.encounters if item.eligible]
    assert len(eligible) == 1 and eligible[0].status == CAPTURED and eligible[0].pokemon_identity == zubat
    for floor in (MOON_1F, MOON_B1F, MOON_B2F):
        assert state.encounter_for(floor).status == CAPTURED
    assert zubat in state.caught_first_encounters and geodude not in state.caught_first_encounters


def test_a_first_encounter_on_a_lower_floor_is_the_areas_and_the_upper_floors_are_then_repeats(mt_moon_is_one_area):
    paras = PokemonIdentity(11, 20, 30)
    state = _reduce((_start(1, MOON_B1F, paras), PokemonCaptured(2, paras, MOON_B1F), _end(3, MOON_B1F, paras)))
    assert state.encounter_for(MOON_1F).status == CAPTURED


def test_one_objective_is_offered_per_area_and_it_is_consumed_with_the_area(mt_moon_is_one_area):
    world = (MOON_1F, MOON_B1F, MOON_B2F, ROUTE_3)
    open_area = encounter_catalog._cached_encounter_opportunities(world, ("known", ()))
    assert [item.location for item in open_area] == sorted((MOON_1F, ROUTE_3)) and not any(
        item.consumed for item in open_area
    )
    spent = encounter_catalog._cached_encounter_opportunities(world, ("known", ((MOON_1F, CAPTURED, True),)))
    assert {item.location: item.consumed for item in spent} == {MOON_1F: True, ROUTE_3: False}


def test_the_objective_for_a_sibling_floor_reads_the_areas_record(mt_moon_is_one_area):
    from modules.nuzlocke.campaign_state import Fact

    record = SimpleNamespace(location=MOON_1F, status=CAPTURED, eligible=True)
    from modules.nuzlocke.campaign_state import CampaignState

    state = CampaignState.__new__(CampaignState)
    object.__setattr__(state, "encounters", Fact.known((record,)))
    assert state.encounter_for(MOON_B2F).value.status == CAPTURED
    assert encounter_task(MOON_B2F).objective_id == f"obtain_encounter:{MOON_B2F[0]}:{MOON_B2F[1]}"


# --- gifts never use up an area -------------------------------------------------------------------------------


def _runtime(policy, owned=()):
    snapshot = SimpleNamespace(
        party_available=True, pc_available=True, party=tuple(owned), pc=SimpleNamespace(pokemon=())
    )
    config = CampaignRulesConfig(gift_encounter_policy=policy)
    rt = SimpleNamespace(
        _rule_config=config,
        _latest_snapshot=snapshot,
        _rules_projection=SimpleNamespace(state=SimpleNamespace(encounters=()), rule_config=config),
        _latest_campaign_facts=SimpleNamespace(
            pokedex_received=SimpleNamespace(is_known=True, value=True, status=SimpleNamespace(value="known"))
        ),
    )
    rt.gift_claim_for = lambda location: NuzlockeRuntime.gift_claim_for(rt, location)
    return rt


def _starter(met="Route 101"):
    return SimpleNamespace(identity=PokemonIdentity(5, 1, 2), species="Treecko", nickname="Sprig", met_location=met)


@pytest.mark.parametrize("game", ["emerald", "ruby", "sapphire"])
def test_route_101_stays_open_after_the_starter_is_received(game):
    """The starter's met location is Route 101, yet by default a gift never uses up an area (gift_encounter_policy: exempt)."""

    route_101 = MapRSE.ROUTE101.value
    rt = _runtime(GiftEncounterPolicy.EXEMPT, [_starter()])
    with patch("modules.map.get_map_data", return_value=SimpleNamespace(region_map_section_id=16)):
        assert NuzlockeRuntime.gift_claim_for(rt, route_101).status is ClaimStatus.NONE
        assert NuzlockeRuntime.area_encounter_open(rt, route_101) is True
    assert CampaignRuleId.ONE_ENCOUNTER_PER_AREA in CampaignRulesConfig().enabled_rules


def test_gift_claims_and_area_of_agree_on_what_an_area_is():
    """Under the opt-in met_location policy a gift met on one Mt. Moon floor claims every floor, exactly the floors ``area_of`` groups."""

    sections = {MOON_1F: 127, MOON_B1F: 127, MOON_B2F: 127, ROUTE_3: 100}

    def map_data(location, _position):
        return SimpleNamespace(region_map_section_id=sections[tuple(location)])

    rt = _runtime(GiftEncounterPolicy.MET_LOCATION, [_starter(met="Mt. Moon")])
    with patch("modules.map.get_map_data", side_effect=map_data), patch(
        "modules.map.get_maps_with_wild_encounters", return_value=tuple(sections)
    ):
        areas.clear_cache()
        claims = {loc: NuzlockeRuntime.gift_claim_for(rt, loc).status for loc in sections}
        with patch.object(areas, "_index", side_effect=areas._build_index):
            same_area = {loc: areas.area_of(loc) == areas.area_of(MOON_1F) for loc in sections}
    assert claims == {loc: (ClaimStatus.CLAIMED if same_area[loc] else ClaimStatus.NONE) for loc in sections}
    assert same_area == {MOON_1F: True, MOON_B1F: True, MOON_B2F: True, ROUTE_3: False}
