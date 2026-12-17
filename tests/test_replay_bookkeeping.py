"""The replay companion: what a stalled state needs beyond the save and the sidecar (rounds 8, 9 and 11: Emerald, Route 116)."""

import json
from unittest.mock import patch

import pytest

from modules import replay_bookkeeping
from modules.context import context
from modules.nuzlocke import campaign_controller as cc


@pytest.fixture(autouse=True)
def clean():
    replay_bookkeeping.reset()
    saved = (
        getattr(context, "campaign_blocked_objectives", None),
        getattr(context, "campaign_blocked_reasons", None),
    )
    cc._declined_trainer_engagements.clear()
    cc._unreachable_trainer_engagements.clear()
    yield
    context.campaign_blocked_objectives, context.campaign_blocked_reasons = saved
    cc._declined_trainer_engagements.clear()
    cc._unreachable_trainer_engagements.clear()
    replay_bookkeeping.reset()


def test_a_restored_block_holds_against_any_progress_signature():
    block = replay_bookkeeping.RestoredProgressSignature()
    assert block == ("anything", 1) and block == None  # noqa: E711 - equality with anything is the point


def test_the_blocked_objectives_and_declined_trainers_round_trip():
    context.campaign_blocked_objectives = {"collect_item:MAP_ROUTE104:gift:5,26:ITEM_TM_BULLET_SEED": ("sig", 1)}
    context.campaign_blocked_reasons = {"collect_item:MAP_ROUTE104:gift:5,26:ITEM_TM_BULLET_SEED": "set aside"}
    cc._declined_trainer_engagements["trainer:(0, 31):24"] = (("Mudkip", 15, 50),)
    data = json.loads(json.dumps(replay_bookkeeping.snapshot(None), default=repr))

    context.campaign_blocked_objectives = {}
    context.campaign_blocked_reasons = {}
    cc._declined_trainer_engagements.clear()
    replay_bookkeeping.apply(data, None)

    assert set(context.campaign_blocked_objectives) == {"collect_item:MAP_ROUTE104:gift:5,26:ITEM_TM_BULLET_SEED"}
    assert context.campaign_blocked_reasons["collect_item:MAP_ROUTE104:gift:5,26:ITEM_TM_BULLET_SEED"] == "set aside"
    assert cc._declined_trainer_engagements.get("trainer:(0, 31):24") == (("Mudkip", 15, 50),)


def test_a_replay_that_starts_another_objective_or_another_sidecar_is_a_mismatch(tmp_path):
    sidecar = tmp_path / "nuzlocke_events.json"
    sidecar.write_text("captured")
    data = {"objective_id": "prepare_roxanne", "sidecar_sha256": replay_bookkeeping.sha256_of(sidecar)}
    assert replay_bookkeeping.mismatches(data, objective_id="prepare_roxanne", sidecar_path=sidecar) == []
    assert replay_bookkeeping.mismatches(data, objective_id=None, sidecar_path=sidecar) == []  # no objective chosen yet
    wrong_objective = replay_bookkeeping.mismatches(
        data, objective_id="collect_item:MAP_ROUTE116:ground:80,8:ITEM_HP_UP", sidecar_path=sidecar
    )
    assert wrong_objective and wrong_objective[0].startswith("objective")
    sidecar.write_text("another campaign")
    assert replay_bookkeeping.mismatches(data, objective_id="prepare_roxanne", sidecar_path=sidecar)[0].startswith(
        "sidecar"
    )


def test_the_companion_records_the_campaign_session_for_diagnosis():
    context.campaign.reset()
    context.campaign.preparation.capture_prep_attempts = 7
    try:
        data = json.loads(json.dumps(replay_bookkeeping.snapshot(None), default=repr))
    finally:
        context.campaign.reset()
    assert data["campaign_session"]["preparation"]["capture_prep_attempts"] == "7"


def test_the_defeated_trainer_set_round_trips_and_survives_the_session_check():
    context.campaign_defeated_trainer_ids = {("trainer_affordance_id", "trainer:(0, 31):28"), ("rom_trainer_id", 320)}
    data = json.loads(json.dumps(replay_bookkeeping.snapshot(None), default=repr))
    context.campaign_defeated_trainer_ids = set()
    try:
        replay_bookkeeping.apply(data, None)
        assert context.campaign_defeated_trainer_ids == {
            ("trainer_affordance_id", "trainer:(0, 31):28"),
            ("rom_trainer_id", 320),
        }
    finally:
        context.campaign_defeated_trainer_ids = set()


def test_the_restock_deferral_round_trips_and_an_older_capture_restores_it_from_the_session_record():
    context.campaign_restock_deferral = ("restock_pokeballs", (1, 3))
    context.campaign_restock_deferred = {"restock_pokeballs": (1, 3)}
    data = json.loads(json.dumps(replay_bookkeeping.snapshot(None), default=repr))
    context.campaign_restock_deferral = None
    context.campaign_restock_deferred = None
    try:
        # Whether a player is readable depends on what earlier tests left booted; this test is about the stored values.
        with patch.object(replay_bookkeeping, "_current_map", lambda: None):
            replay_bookkeeping.apply(data, None)
        assert context.campaign_restock_deferral == ("restock_pokeballs", (1, 3))
        assert context.campaign_restock_deferred == {"restock_pokeballs": (1, 3)}
        # A capture from before the fields existed carries it only in the session view.
        old = {"campaign_session": {"objective": {"restock_deferral": "('restock_pokeballs', (1, 3))"}}}
        context.campaign_restock_deferral = None
        with patch.object(replay_bookkeeping, "_current_map", lambda: None):
            replay_bookkeeping.apply(old, None)
        assert context.campaign_restock_deferral == ("restock_pokeballs", (1, 3))
    finally:
        context.campaign_restock_deferral = None
        context.campaign_restock_deferred = None


def test_a_deferral_from_another_map_is_restored_on_the_map_the_replay_starts_on():
    # Round 23: deferred in Viridian Forest (1, 0), captured on Route 2 (3, 20) mid-recovery as prepare_brock. The deferral is moved onto the
    # replay's map, or the first map check clears it and the replay starts restock_recovery_items instead.
    from types import SimpleNamespace
    from unittest.mock import patch

    data = {
        "restock_deferral": "('restock_recovery_items', (1, 0))",
        "restock_deferred": "{'restock_recovery_items': (1, 0)}",
    }
    try:
        with patch("modules.player.get_player_avatar", lambda: SimpleNamespace(map_group_and_number=(3, 20))):
            replay_bookkeeping.apply(data, None)
        assert context.campaign_restock_deferral == ("restock_recovery_items", (3, 20))
        assert context.campaign_restock_deferred == {"restock_recovery_items": (3, 20)}
    finally:
        context.campaign_restock_deferral = None
        context.campaign_restock_deferred = None


def test_an_accepted_preparation_round_trips_so_a_replay_starts_the_captured_objective():
    """Round 25: the capture was on defeat_misty; the replay re-mounted prepare_misty because the acceptance was not carried."""

    record = {"prepare_misty": ((("Mankey", 20), ("Pidgeotto", 18)), "minimum_reached")}
    with patch.object(context, "campaign_preparation_accepted", record, create=True):
        data = replay_bookkeeping.snapshot()
    assert "prepare_misty" in data["preparation_accepted"]
    with patch.object(context, "campaign_preparation_accepted", {}, create=True):
        replay_bookkeeping.apply(json.loads(json.dumps(data)))
        assert context.campaign_preparation_accepted == record
