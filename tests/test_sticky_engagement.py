"""A promoted trainer engagement survives the maps between the player and the trainer (supervised run 174252, Route 104 / Woods)."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.modes import campaign
from modules.modes.campaign import _apply_sticky_engagement, clear_sticky_engagements
from modules import console
from modules.nuzlocke import log_once as log_once_module

ROUTE = (0, 19)
WOODS = (24, 11)
TRAINER = "trainer:(0, 19):26"
OBJECTIVE = SimpleNamespace(objective_id="prepare_roxanne")


def at(map_id):
    return SimpleNamespace(map_id=map_id)


@pytest.fixture(autouse=True)
def clean():
    clear_sticky_engagements()
    log_once_module.reset()
    with patch.object(
        campaign.context, "campaign_trainer_facts", (SimpleNamespace(trainer_affordance_id=TRAINER),), create=True
    ), patch.object(campaign, "_trainer_checkpoint_is_defeated", return_value=False), patch.object(
        campaign, "trainer_engagement_declined", return_value=False
    ):
        yield
    clear_sticky_engagements()


def test_a_selection_is_remembered_and_returned_unchanged():
    assert _apply_sticky_engagement(OBJECTIVE, at(ROUTE), TRAINER, now=0.0) == TRAINER


def test_the_engagement_is_restored_while_the_player_is_on_another_map():
    _apply_sticky_engagement(OBJECTIVE, at(ROUTE), TRAINER, now=0.0)
    assert _apply_sticky_engagement(OBJECTIVE, at(WOODS), None, now=60.0) == TRAINER


def test_on_the_trainers_own_map_the_normal_selection_is_authoritative():
    _apply_sticky_engagement(OBJECTIVE, at(ROUTE), TRAINER, now=0.0)
    assert _apply_sticky_engagement(OBJECTIVE, at(ROUTE), None, now=60.0) is None
    # ... and it forgot: leaving the map again does not bring it back.
    assert _apply_sticky_engagement(OBJECTIVE, at(WOODS), None, now=61.0) is None


def test_it_expires():
    _apply_sticky_engagement(OBJECTIVE, at(ROUTE), TRAINER, now=0.0)
    assert _apply_sticky_engagement(OBJECTIVE, at(WOODS), None, now=campaign._STICKY_ENGAGEMENT_SECONDS + 1) is None


def test_a_defeated_trainer_is_not_restored():
    _apply_sticky_engagement(OBJECTIVE, at(ROUTE), TRAINER, now=0.0)
    with patch.object(campaign, "_trainer_checkpoint_is_defeated", return_value=True):
        assert _apply_sticky_engagement(OBJECTIVE, at(WOODS), None, now=10.0) is None


def test_a_declined_trainer_is_not_restored():
    _apply_sticky_engagement(OBJECTIVE, at(ROUTE), TRAINER, now=0.0)
    with patch.object(campaign, "trainer_engagement_declined", return_value=True):
        assert _apply_sticky_engagement(OBJECTIVE, at(WOODS), None, now=10.0) is None


def test_it_is_per_objective_and_only_for_optional_work():
    _apply_sticky_engagement(OBJECTIVE, at(ROUTE), TRAINER, now=0.0)
    other = SimpleNamespace(objective_id="obtain_encounter:0:31")
    assert _apply_sticky_engagement(other, at(WOODS), None, now=10.0) is None
    required = SimpleNamespace(objective_id="complete_petalburg_woods")
    assert _apply_sticky_engagement(required, at(ROUTE), TRAINER, now=0.0) == TRAINER
    assert _apply_sticky_engagement(required, at(WOODS), None, now=10.0) is None


def test_an_unknown_trainer_fact_is_not_restored():
    _apply_sticky_engagement(OBJECTIVE, at(ROUTE), TRAINER, now=0.0)
    with patch.object(campaign.context, "campaign_trainer_facts", (), create=True):
        assert _apply_sticky_engagement(OBJECTIVE, at(WOODS), None, now=10.0) is None


def test_each_decision_is_logged_once(monkeypatch):
    lines = []
    monkeypatch.setattr(
        console, "print_always", lambda message: lines.append(message() if callable(message) else message)
    )
    _apply_sticky_engagement(OBJECTIVE, at(ROUTE), TRAINER, now=0.0)
    _apply_sticky_engagement(OBJECTIVE, at(WOODS), None, now=60.0)
    _apply_sticky_engagement(OBJECTIVE, at(WOODS), None, now=61.0)  # the same restore again: silent
    _apply_sticky_engagement(OBJECTIVE, at(ROUTE), None, now=70.0)
    text = "\n".join(lines)
    assert text.count("event='remembered'") == 1
    assert text.count("event='restored'") == 1
    assert text.count("event='forgotten'") == 1 and "reason='on_the_trainers_map'" in text


# --- split maps and alternating selections (run 215025: Route 104's south half and the Woods chose different trainers and the avatar walked between them) ---

OTHER = "trainer:(0, 31):17"


@pytest.fixture
def both_facts():
    facts = (SimpleNamespace(trainer_affordance_id=TRAINER), SimpleNamespace(trainer_affordance_id=OTHER))
    with patch.object(campaign.context, "campaign_trainer_facts", facts, create=True):
        yield


def test_a_different_selection_does_not_displace_a_held_trainer_that_cannot_be_reached_from_here(both_facts):
    _apply_sticky_engagement(OBJECTIVE, at(WOODS), TRAINER, now=0.0)
    with patch.object(campaign, "_trainer_reachable_from_here", return_value=False):
        # back on Route 104's south half the selection names a Route 116 trainer; the Route 104 trainer is held
        assert _apply_sticky_engagement(OBJECTIVE, at(ROUTE), OTHER, now=60.0) == TRAINER
        assert (
            _apply_sticky_engagement(OBJECTIVE, at(ROUTE), None, now=61.0) == TRAINER
        )  # and still restored on its own map


def test_once_the_held_trainer_is_reachable_the_new_selection_wins(both_facts):
    _apply_sticky_engagement(OBJECTIVE, at(WOODS), TRAINER, now=0.0)
    with patch.object(campaign, "_trainer_reachable_from_here", return_value=True):
        assert _apply_sticky_engagement(OBJECTIVE, at(ROUTE), OTHER, now=60.0) == OTHER


def test_a_held_trainer_that_is_defeated_or_expired_never_holds(both_facts):
    _apply_sticky_engagement(OBJECTIVE, at(WOODS), TRAINER, now=0.0)
    with patch.object(campaign, "_trainer_reachable_from_here", return_value=False), patch.object(
        campaign, "_trainer_checkpoint_is_defeated", return_value=True
    ):
        assert _apply_sticky_engagement(OBJECTIVE, at(ROUTE), OTHER, now=60.0) == OTHER
    clear_sticky_engagements()
    _apply_sticky_engagement(OBJECTIVE, at(WOODS), TRAINER, now=0.0)
    with patch.object(campaign, "_trainer_reachable_from_here", return_value=False):
        assert (
            _apply_sticky_engagement(OBJECTIVE, at(ROUTE), OTHER, now=campaign._STICKY_ENGAGEMENT_SECONDS + 1) == OTHER
        )


def test_reachability_is_unknown_without_a_trigger_and_that_means_reachable():
    assert (
        campaign._trainer_reachable_from_here(
            SimpleNamespace(map_id=ROUTE, player_coordinates=(1, 1), triggers=()), TRAINER
        )
        is True
    )
