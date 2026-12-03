"""The trainer's HP floor is carried to the next pass's recovery planning (``campaign._remember_trainer_floor``)."""

from types import SimpleNamespace

import pytest

from modules.modes import campaign
from modules.modes.campaign import _recent_trainer_floor, _remember_trainer_floor, clear_trainer_floors
from modules.nuzlocke.healing_necessity import healing_necessity

OBJECTIVE = SimpleNamespace(objective_id="prepare_roxanne")
CHECKPOINT = SimpleNamespace(checkpoint_id="rom:358")


@pytest.fixture(autouse=True)
def clean():
    clear_trainer_floors()
    yield
    clear_trainer_floors()


def readiness(floor):
    return SimpleNamespace(required_hp_ratio=floor)


def test_a_trainer_ahead_with_a_floor_is_remembered_for_the_objective_only():
    _remember_trainer_floor(OBJECTIVE, CHECKPOINT, readiness(0.6), True, now=0.0)
    assert _recent_trainer_floor("prepare_roxanne", now=30.0) == 0.6
    assert _recent_trainer_floor("restock_pokeballs", now=30.0) is None


def test_it_expires_and_a_pass_without_a_trainer_forgets_it():
    _remember_trainer_floor(OBJECTIVE, CHECKPOINT, readiness(0.6), True, now=0.0)
    assert _recent_trainer_floor("prepare_roxanne", now=campaign._TRAINER_FLOOR_SECONDS + 1) is None
    _remember_trainer_floor(OBJECTIVE, CHECKPOINT, readiness(0.6), True, now=0.0)
    _remember_trainer_floor(OBJECTIVE, None, None, False, now=10.0)
    assert _recent_trainer_floor("prepare_roxanne", now=11.0) is None


def test_a_checkpoint_that_is_not_being_engaged_or_has_no_floor_is_not_remembered():
    _remember_trainer_floor(OBJECTIVE, CHECKPOINT, readiness(0.6), False, now=0.0)
    assert _recent_trainer_floor("prepare_roxanne", now=1.0) is None
    _remember_trainer_floor(OBJECTIVE, CHECKPOINT, readiness(None), True, now=0.0)
    assert _recent_trainer_floor("prepare_roxanne", now=1.0) is None


def test_the_carried_floor_makes_a_hurt_party_ahead_of_a_trainer_a_required_heal():
    _remember_trainer_floor(OBJECTIVE, CHECKPOINT, readiness(0.6), True, now=0.0)
    floor = _recent_trainer_floor("prepare_roxanne", now=5.0)
    assert healing_necessity(trainer_floor=floor, lowest_hp_ratio=0.29, trainer_ahead=floor is not None).necessary
    assert not healing_necessity(trainer_floor=floor, lowest_hp_ratio=0.9, trainer_ahead=floor is not None).necessary
    assert not healing_necessity(trainer_floor=None, lowest_hp_ratio=0.29, trainer_ahead=False).necessary
