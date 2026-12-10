from dataclasses import fields
from unittest.mock import patch

from modules.campaign_session import LEGACY_FIELDS, CampaignSession
from modules.context import BotContext, context


def test_every_legacy_name_is_a_property_over_exactly_one_session_field():
    owners = {}
    for legacy, (record_name, field_name) in LEGACY_FIELDS.items():
        assert isinstance(getattr(BotContext, legacy), property), legacy
        assert (
            record_name,
            field_name,
        ) not in owners, f"{legacy} and {owners[(record_name, field_name)]} share a field"
        owners[(record_name, field_name)] = legacy
    # Every field of every record is reachable under a legacy name: nothing is hidden state.
    session = CampaignSession()
    for record_field in fields(session):
        for item in fields(getattr(session, record_field.name)):
            assert (record_field.name, item.name) in owners, f"{record_field.name}.{item.name} has no legacy name"


def test_records_stay_small_so_the_session_cannot_become_a_god_object():
    session = CampaignSession()
    assert len(fields(session)) <= 6
    for record_field in fields(session):
        assert len(fields(getattr(session, record_field.name))) <= 10, record_field.name


def test_assignments_through_the_legacy_names_land_in_the_session_and_back():
    fresh = BotContext()
    fresh.campaign_preparation_ceiling = 9
    fresh.campaign.recovery.retry_count = 3
    assert fresh.campaign.preparation.ceiling == 9 and fresh.campaign_recovery_retry_count == 3
    fresh.campaign_capture_prep_done.add("obtain_encounter:0:18")
    assert fresh.campaign.preparation.capture_prep_done == {"obtain_encounter:0:18"}


def test_two_contexts_never_share_mutable_defaults():
    first, second = BotContext(), BotContext()
    first.campaign_capture_prep_done.add("x")
    first.campaign_defeated_trainer_ids.add(("a",))
    assert not second.campaign_capture_prep_done and not second.campaign_defeated_trainer_ids


def test_reset_and_snapshot():
    session = CampaignSession()
    assert session.snapshot() == {}
    session.preparation.ceiling = 9
    session.objective.mandatory_battle_objective = "complete_petalburg_woods"
    assert session.snapshot() == {
        "preparation": {"ceiling": "9"},
        "objective": {"mandatory_battle_objective": "'complete_petalburg_woods'"},
    }
    session.reset()
    assert session.snapshot() == {} and session.preparation.capture_prep_done == set()


def test_patch_object_on_a_legacy_name_works_and_leaves_the_default_afterwards():
    assert context.campaign_preparation_ceiling is None
    with patch.object(context, "campaign_preparation_ceiling", 7):
        assert context.campaign.preparation.ceiling == 7
    assert context.campaign_preparation_ceiling is None
