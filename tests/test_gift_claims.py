from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.nuzlocke import campaign_objectives as objectives_module
from modules.nuzlocke.campaign_objectives import encounter_task
from modules.nuzlocke.campaign_state import FactStatus
from modules.nuzlocke.gift_claims import ClaimStatus, GiftClaim, area_claim
from modules.nuzlocke.identity import PokemonIdentity
from modules.nuzlocke.rule_config import CampaignRulesConfig, GiftEncounterPolicy
from modules.nuzlocke.runtime import NuzlockeRuntime
from modules.nuzlocke.rules import CAPTURED


def mon(personality, species="Treecko", nickname="Sprig", met="Route 101"):
    return SimpleNamespace(
        identity=PokemonIdentity(personality, 1, 2), species=species, nickname=nickname, met_location=met
    )


def test_a_gift_met_in_the_area_claims_it():
    claim = area_claim("Route 101", [mon(1)], [])
    assert claim.status is ClaimStatus.CLAIMED and claim.holder == "Sprig"
    assert "was met at 'Route 101'" in claim.reason


def test_a_recorded_wild_capture_never_claims_its_own_area():
    caught = mon(2, "Poochyena", "Kelli")
    assert area_claim("Route 101", [caught], [caught.identity]).status is ClaimStatus.NONE


def test_a_gift_met_elsewhere_claims_nothing_here():
    assert area_claim("Route 102", [mon(1)], []).status is ClaimStatus.NONE


def test_anything_unobservable_is_unknown_not_open():
    assert area_claim(None, [mon(1)], []).status is ClaimStatus.UNKNOWN
    assert area_claim("Route 101", None, []).status is ClaimStatus.UNKNOWN
    assert area_claim("Route 101", [mon(1, met=None)], []).status is ClaimStatus.UNKNOWN


def runtime(policy, owned, captured=(), area_index=16):
    snapshot = SimpleNamespace(
        party_available=True, pc_available=True, party=tuple(owned), pc=SimpleNamespace(pokemon=())
    )
    encounters = tuple(SimpleNamespace(status=CAPTURED, pokemon_identity=identity) for identity in captured)
    return SimpleNamespace(
        _rule_config=CampaignRulesConfig(gift_encounter_policy=policy),
        _latest_snapshot=snapshot,
        _rules_projection=SimpleNamespace(state=SimpleNamespace(encounters=encounters)),
    )


def claim_for(rt, location=(0, 16), area_index=16):
    with patch("modules.map.get_map_data", return_value=SimpleNamespace(region_map_section_id=area_index)):
        return NuzlockeRuntime.gift_claim_for(rt, location)


def test_the_runtime_claims_route_101_for_the_starter_only_under_the_met_location_policy():
    owned = [mon(1)]
    assert claim_for(runtime(GiftEncounterPolicy.MET_LOCATION, owned)).status is ClaimStatus.CLAIMED
    assert claim_for(runtime(GiftEncounterPolicy.EXEMPT, owned)).status is ClaimStatus.NONE
    # Route 102's section id (17) names a different met location.
    assert claim_for(runtime(GiftEncounterPolicy.MET_LOCATION, owned), (0, 17), 17).status is ClaimStatus.NONE


def test_a_recorded_capture_in_the_area_does_not_make_the_area_claimed():
    kelli = mon(2, "Poochyena", "Kelli")
    rt = runtime(GiftEncounterPolicy.MET_LOCATION, [kelli], captured=[kelli.identity])
    assert claim_for(rt).status is ClaimStatus.NONE


def test_the_policy_is_validated_and_defaults_to_exempt():
    assert CampaignRulesConfig().gift_encounter_policy is GiftEncounterPolicy.EXEMPT
    assert CampaignRulesConfig.from_names(
        ["one_encounter_per_area"], gift_encounter_policy="met_location"
    ).gift_encounter_policy is (GiftEncounterPolicy.MET_LOCATION)
    with pytest.raises(ValueError):
        CampaignRulesConfig.from_names([], gift_encounter_policy="bogus")


def test_the_yaml_schema_accepts_only_the_two_policies():
    from pydantic import ValidationError

    from modules.config.schemas_v1 import NuzlockeRules

    assert NuzlockeRules().gift_encounter_policy == "exempt"
    assert NuzlockeRules(gift_encounter_policy="met_location").gift_encounter_policy == "met_location"
    with pytest.raises(ValidationError):
        NuzlockeRules(gift_encounter_policy="count")


@pytest.mark.parametrize(
    "status,expected", [(ClaimStatus.CLAIMED, False), (ClaimStatus.UNKNOWN, None), (ClaimStatus.NONE, True)]
)
def test_a_claimed_area_is_not_an_accessible_encounter_objective(status, expected):
    # The objective must not stay open when capture is refused, or the bot would loop on the area forever.
    from modules.map_data import MapRSE

    task = encounter_task(MapRSE.ROUTE101.value)
    predicate = next(p for p in task.prerequisites if getattr(p, "predicate_id", "").startswith("encounter_accessible"))
    state = SimpleNamespace(
        raw_map=SimpleNamespace(is_known=True, status=FactStatus.KNOWN),
        encounters=SimpleNamespace(is_known=True, status=FactStatus.KNOWN),
        encounter_for=lambda location: SimpleNamespace(value=SimpleNamespace(status="none", eligible=True)),
    )
    with (
        patch.object(objectives_module, "_gift_claim_for", return_value=GiftClaim(status)),
        patch.object(objectives_module, "_has_current_campaign_encounter", return_value=True),
    ):
        fact = predicate.evaluate(state)
    assert fact.value is expected
