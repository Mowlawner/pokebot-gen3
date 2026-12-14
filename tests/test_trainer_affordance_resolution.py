"""A route trainer outside the camera is resolved from the ROM's static map template (supervised run 10: James, TRAINER_BATTLE_UNKNOWN)."""

from types import SimpleNamespace

import pytest

from modules import trainer_checkpoints as tc
from modules.trainer_checkpoints import (
    TrainerCheckpoint,
    TrainerPokemon,
    parse_trainer_affordance,
    trainer_checkpoint_for_route_risk,
)

JAMES = TrainerCheckpoint(
    "rom:BPEE0:621",
    (24, 11),
    "trainer:(24, 11):10",
    "JAMES",
    (TrainerPokemon("Nincada", 6, ("Scratch",)),),
    mandatory=False,
)


@pytest.mark.parametrize(
    "trainer_id, expected",
    [
        ("trainer:(24, 11):10", ((24, 11), 10)),
        ("trainer:Petalburg Woods (24, 11):10", ((24, 11), 10)),
        ("trainer:Route 104 (0, 19):26", ((0, 19), 26)),
        ("trainer:MapRSE.PETALBURG_WOODS:10", None),
        ("devon_goods_researcher", None),
        (None, None),
    ],
)
def test_both_spellings_of_a_trainer_id_name_the_same_map_and_object(trainer_id, expected):
    assert parse_trainer_affordance(trainer_id) == expected


def test_the_map_id_helper_accepts_the_named_spelling_too():
    assert tc._map_id_from_affordance("trainer:Petalburg Woods (24, 11):10") == (24, 11)
    assert tc._map_id_from_affordance("trainer:(24, 11):10") == (24, 11)


@pytest.fixture
def static_map(monkeypatch):
    template = SimpleNamespace(
        local_id=10, kind="normal", trainer_type="TRAINER_TYPE_NORMAL", script_symbol="PetalburgWoods_EventScript_James"
    )
    other = SimpleNamespace(local_id=3, kind="normal", trainer_type=None, script_symbol="Script_NotATrainer")
    monkeypatch.setattr("modules.map.get_map_metadata", lambda map_id: SimpleNamespace(objects=(other, template)))
    calls = []

    def resolver(trainer_id, *, script_symbol=None):
        calls.append((trainer_id, script_symbol))
        return JAMES if script_symbol == "PetalburgWoods_EventScript_James" else None

    monkeypatch.setattr(tc, "trainer_checkpoint_for_source", resolver)
    return calls


def test_an_out_of_camera_trainer_is_resolved_from_the_static_template_and_keeps_the_requested_id(static_map):
    asked = "trainer:Petalburg Woods (24, 11):10"
    checkpoint = trainer_checkpoint_for_route_risk(asked)
    assert checkpoint.display_name == "JAMES" and checkpoint.party[0].species == "Nincada"
    assert checkpoint.trainer_affordance_id == asked  # downstream matching uses the id the evidence named
    assert static_map[-1] == ("trainer:(24, 11):10", "PetalburgWoods_EventScript_James")


def test_a_live_script_still_wins_and_the_static_template_is_only_a_fallback(static_map, monkeypatch):
    live = SimpleNamespace(display_name="LIVE", trainer_affordance_id="trainer:(24, 11):10")
    monkeypatch.setattr(tc, "trainer_checkpoint_for_source", lambda trainer_id, *, script_symbol=None: live)
    assert trainer_checkpoint_for_route_risk("trainer:(24, 11):10", script_symbol="Live_Script") is live


def test_nothing_is_invented_for_a_missing_object_a_non_trainer_or_an_unparseable_id(static_map):
    assert trainer_checkpoint_for_route_risk("trainer:(24, 11):99") is None  # no such object
    assert trainer_checkpoint_for_route_risk("trainer:(24, 11):3") is None  # an NPC, not a trainer
    assert trainer_checkpoint_for_route_risk("devon_goods_researcher") is None


def test_ordinary_source_resolution_does_not_use_the_static_fallback(monkeypatch):
    """Only route-risk promotion falls back: ordinary resolution keeps its narrower meaning (it changes preparation behavior)."""

    reads = []
    monkeypatch.setattr(
        "modules.map.get_map_metadata", lambda map_id: reads.append(map_id) or SimpleNamespace(objects=())
    )
    tc.trainer_checkpoint_for_source(
        "trainer:(24, 11):10"
    )  # whatever it resolves to, it must not consult the static map
    assert reads == []
