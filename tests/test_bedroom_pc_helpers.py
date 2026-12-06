"""The PC in a player's room: how it is recognised, and how its facing is found in a nested activation key."""

from types import SimpleNamespace

from modules.nuzlocke.resource_runtime import _is_bedroom_pc_trigger, _is_pc_trigger, _key_contains


def _trigger(identity, kind="bg_script"):
    return SimpleNamespace(kind=kind, affordance_id=identity, script_symbol=identity)


def test_a_room_pc_is_a_map_local_script_and_a_center_pc_is_the_shared_one():
    assert _is_bedroom_pc_trigger(_trigger("PalletTown_PlayersHouse_2F_EventScript_PC"))
    assert _is_bedroom_pc_trigger(_trigger("LittlerootTown_BrendansHouse_2F_EventScript_PC"))
    assert not _is_bedroom_pc_trigger(_trigger("EventScript_PC", kind="object_interaction"))
    assert not _is_bedroom_pc_trigger(_trigger("PalletTown_PlayersHouse_2F_EventScript_Sign"))


def test_background_event_pcs_are_pcs_too():
    assert _is_pc_trigger(_trigger("PalletTown_PlayersHouse_2F_EventScript_PC", kind="bg_script"))
    assert _is_pc_trigger(_trigger("EventScript_PC", kind="object_interaction"))
    assert not _is_pc_trigger(_trigger("EventScript_PC", kind="warp"))


def test_the_player_is_found_in_a_plain_or_nested_location_key():
    assert _key_contains(((1, 1), (0, 2)), (0, 2))
    assert _key_contains(((1, 1), ((1, 1), (0, 2))), (0, 2))  # Emerald's keying of a background event's requirement
    assert not _key_contains(((1, 1), ((1, 1), (3, 2))), (0, 2))
