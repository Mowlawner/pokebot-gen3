"""Lookups that find a trainer's object, trigger, script or fact by id must accept either spelling of that id (supervised runs 10-13: James)."""

from types import SimpleNamespace

from modules.modes.campaign import _trainer_script_for_id
from modules.nuzlocke import preparation_status

LIVE = "trainer:(24, 11):10"
STATIC = "trainer:Petalburg Woods (24, 11):10"


def overworld():
    return SimpleNamespace(
        objects=(SimpleNamespace(trainer_id=LIVE, script="PetalburgWoods_EventScript_James"),),
        triggers=(
            SimpleNamespace(
                affordance_id=STATIC,
                trigger_id="static_object:10:PetalburgWoods_EventScript_James",
                script_symbol="PetalburgWoods_EventScript_James",
            ),
        ),
    )


def test_a_script_is_found_for_a_trainer_asked_for_in_either_spelling():
    for asked in (LIVE, STATIC):
        assert _trainer_script_for_id(overworld(), asked) == "PetalburgWoods_EventScript_James"


def test_a_trigger_only_world_still_finds_the_script_for_the_other_spelling():
    only_static = SimpleNamespace(objects=(), triggers=overworld().triggers)
    assert _trainer_script_for_id(only_static, LIVE) == "PetalburgWoods_EventScript_James"


def test_the_preparation_status_finds_the_source_in_either_spelling():
    world = SimpleNamespace(objects=(), triggers=(SimpleNamespace(affordance_id=STATIC),))
    assert preparation_status._trainer_source(world, LIVE) is world.triggers[0]
    assert preparation_status._trainer_source(world, "trainer:(24, 11):9") is None  # another trainer on the same map
