"""A hazard that preparation could not make a good fight is avoided, not exposed on the best available line (owner, 2026-11-24)."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.nuzlocke import campaign_controller as cc


@pytest.fixture(autouse=True)
def clean():
    cc._declined_trainer_engagements.clear()
    yield
    cc._declined_trainer_engagements.clear()


def test_a_plain_hazard_may_be_declined_but_a_story_or_mandatory_battle_may_not():
    assert cc.checkpoint_may_be_declined(SimpleNamespace(mandatory=False, checkpoint_kind="hazard"))
    assert cc.checkpoint_may_be_declined(SimpleNamespace(mandatory=False, checkpoint_kind="strategic"))
    assert not cc.checkpoint_may_be_declined(SimpleNamespace(mandatory=True, checkpoint_kind="hazard"))
    assert not cc.checkpoint_may_be_declined(SimpleNamespace(mandatory=False, checkpoint_kind="story"))
    assert not cc.checkpoint_may_be_declined(None)


def test_a_decline_holds_for_the_same_party_and_lifts_when_the_party_changes():
    signature = [("Mudkip", 12, 37)]
    with patch.object(cc, "_preparation_party_signature", side_effect=lambda: tuple(signature)):
        cc.decline_trainer_engagement("trainer:Route 116 (0, 31):17", signature)
        assert cc.trainer_engagement_declined("trainer:Route 116 (0, 31):17")
        assert not cc.trainer_engagement_declined("trainer:other")
        signature.append(("Wurmple", 6, 24))  # a level gained
        assert not cc.trainer_engagement_declined("trainer:Route 116 (0, 31):17")


def test_unknown_trainer_is_never_declined():
    assert not cc.trainer_engagement_declined(None)


def test_a_declined_engagement_keeps_its_refresh_pending_so_the_controller_is_not_stranded():
    """Run 57 idled 614 s: the decline returned READY with nothing mounted and its refresh request was cleared as 'consumed'."""

    assert "trainer_engagement_declined" in cc._REFRESH_REASONS_KEPT_WHEN_READY


def test_a_decline_recorded_under_the_checkpoint_id_is_found_by_the_object_id():
    """Run 60: the decline was stored as 'trainer:Route 116 (0, 31):17' and looked up as 'trainer:(0, 31):17', so Karen was declined 58 times."""

    signature = [("Mudkip", 12, 37)]
    with patch.object(cc, "_preparation_party_signature", side_effect=lambda: tuple(signature)):
        cc.decline_trainer_engagement("trainer:Route 116 (0, 31):17", signature)
        assert cc.trainer_engagement_declined("trainer:(0, 31):17")
        assert cc.trainer_engagement_declined("trainer:Route 116 (0, 31):17")
        assert not cc.trainer_engagement_declined("trainer:(0, 19):23")


def test_mandatory_decides_not_the_derived_kind():
    assert cc.checkpoint_may_be_declined(SimpleNamespace(mandatory=False, checkpoint_kind="mandatory_battle"))
    assert not cc.checkpoint_may_be_declined(SimpleNamespace(mandatory=True, checkpoint_kind="mandatory_battle"))
    assert not cc.checkpoint_may_be_declined(SimpleNamespace(mandatory=False, checkpoint_kind="story"))
