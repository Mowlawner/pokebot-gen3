"""A dead Pokémon in the record box must never be offered as a PC roster candidate (run 21 tried to withdraw its dead starter)."""

from types import SimpleNamespace
from unittest.mock import patch

from modules.modes import campaign as campaign_mode
from modules.nuzlocke.resource_runtime import FAINTED_POKEMON_BOX
from modules.trainer_readiness import live_storage_readiness_members


def _slot(index, name):
    return SimpleNamespace(slot_index=index, pokemon=SimpleNamespace(name=name, is_egg=False))


def _storage():
    return SimpleNamespace(
        boxes=[
            SimpleNamespace(number=0, slots=[_slot(0, "Zigzagoon")]),
            SimpleNamespace(number=FAINTED_POKEMON_BOX, slots=[_slot(0, "Torchic")]),
        ]
    )


def _member_stub(pokemon, index):
    return SimpleNamespace(party_index=index, current_hp=20, moves=("Tackle",), name=pokemon.name)


def test_the_record_box_is_excluded_from_roster_candidates():
    with patch("modules.trainer_readiness._party_member_from_live", _member_stub):
        everything = live_storage_readiness_members(_storage())
        living_only = live_storage_readiness_members(_storage(), excluded_box_numbers=frozenset({FAINTED_POKEMON_BOX}))
    assert {member.name for member in everything} == {
        "Zigzagoon",
        "Torchic",
    }  # the bug: the boxed corpse reads back at full HP
    assert {member.name for member in living_only} == {"Zigzagoon"}


def test_the_campaign_asks_for_candidates_without_the_record_box():
    with (
        patch("modules.trainer_readiness._party_member_from_live", _member_stub),
        patch("modules.pokemon_storage.get_pokemon_storage", return_value=_storage()),
    ):
        names = {member.name for member in campaign_mode._pc_trainer_readiness_candidates()}
    assert names == {"Zigzagoon"}
