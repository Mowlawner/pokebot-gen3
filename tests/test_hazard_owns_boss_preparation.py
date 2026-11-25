"""A hazard trainer on the training map must not own a boss preparation (run 59: Karen's L9 set the ceiling, everyone stopped at L10, cap 15)."""

from types import SimpleNamespace
from unittest.mock import patch

from modules.modes import campaign as campaign_module


def fact(trainer_id, *, mandatory=False, kind="hazard"):
    return SimpleNamespace(trainer_affordance_id=trainer_id, mandatory=mandatory, checkpoint_kind=kind)


def run(trainer_id, facts):
    with patch.object(campaign_module, "context", SimpleNamespace(campaign_trainer_facts=facts)):
        return campaign_module._hazard_may_not_own_boss_preparation(trainer_id)


def test_a_plain_hazard_may_not_own_it():
    assert run("trainer:Route 116 (0, 31):17", (fact("trainer:Route 116 (0, 31):17"),)) is True


def test_a_mandatory_or_story_trainer_may():
    assert run("trainer:a", (fact("trainer:a", mandatory=True),)) is False
    assert run("trainer:b", (fact("trainer:b", kind="story"),)) is False
    assert run("trainer:c", (fact("trainer:c", mandatory=True, kind="mandatory_battle"),)) is False
    # route-derived facts default to kind "mandatory_battle" while mandatory is False (Karen, Gina & Mia): they are hazards
    assert run("trainer:d", (fact("trainer:d", kind="mandatory_battle"),)) is True


def test_an_unknown_trainer_keeps_the_old_behaviour():
    assert run("trainer:unknown", (fact("trainer:other"),)) is False
    assert run("trainer:unknown", ()) is False
