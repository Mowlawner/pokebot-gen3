"""Navigation rules FireRed and LeafGreen need (found by running the starter scene through the campaign's goal-aware navigator on the real ROMs)."""

from types import SimpleNamespace
from unittest.mock import patch

from modules import world_navigation
from modules.memory import GameState


def test_a_warp_event_on_a_plain_tile_is_inert_on_kanto_only():
    """239 of Kanto's warp events sit on plain tiles beside the real doorway and do nothing when stepped on (``IsWarpMetatileBehavior``)."""

    warp = SimpleNamespace(local_coordinates=(5, 8))
    with patch.object(
        world_navigation, "get_map_data", lambda map_id, coordinates: SimpleNamespace(tile_type="Normal")
    ):
        with patch.object(world_navigation, "context", SimpleNamespace(rom=SimpleNamespace(is_frlg=True))):
            assert world_navigation._warp_event_is_inert((4, 0), warp) is True
        with patch.object(world_navigation, "context", SimpleNamespace(rom=SimpleNamespace(is_frlg=False))):
            assert world_navigation._warp_event_is_inert((4, 0), warp) is False  # the other games keep every warp event
    with patch.object(
        world_navigation, "get_map_data", lambda map_id, coordinates: SimpleNamespace(tile_type="South Arrow Warp")
    ):
        with patch.object(world_navigation, "context", SimpleNamespace(rom=SimpleNamespace(is_frlg=True))):
            assert world_navigation._warp_event_is_inert((4, 0), warp) is False  # a real arrow warp is not


def test_an_unreadable_tile_never_hides_a_warp():
    def broken(map_id, coordinates):
        raise RuntimeError("no map data")

    with patch.object(world_navigation, "get_map_data", broken), patch.object(
        world_navigation, "context", SimpleNamespace(rom=SimpleNamespace(is_frlg=True))
    ):
        assert world_navigation._warp_event_is_inert((4, 0), SimpleNamespace(local_coordinates=(1, 1))) is False


def controllable_with(active_tasks):
    from modules import player

    flags = ("heldMovementActive",)
    with (
        patch.object(player, "get_game_state", return_value=GameState.OVERWORLD),
        patch.object(player, "get_player_map_object", return_value=SimpleNamespace(flags=flags)),
        patch.object(player, "get_player_avatar", return_value=SimpleNamespace(flags=())),
        patch.object(player, "task_is_active", side_effect=lambda name: name in active_tasks),
    ):
        return player.player_avatar_is_controllable()


def test_the_player_is_not_controllable_while_the_stair_tasks_own_the_movement():
    """After a stair warp ``Task_ExitStairs`` walks the avatar off the arrival tile for about 15 frames while the avatar reads as controllable; a navigator that steps then
    learns a wall that is not there."""

    assert controllable_with(set()) is True
    assert controllable_with({"Task_ExitStairs"}) is False
    assert controllable_with({"Task_StairWarp"}) is False
    assert controllable_with({"Task_ExitDoor"}) is False  # the existing door tasks still hold


import pytest
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.emulator
@pytest.mark.parametrize(
    "pattern,code,revision,profile",
    [("*FireRed*Rev 1*.gba", "BPR", 1, "_probe_firered"), ("*LeafGreen*.gba", "BPG", 0, "_probe_leafgreen")],
)
def test_a_kanto_counter_reads_as_the_raw_counter_behavior(pattern, code, revision, profile):
    """The Viridian Mart's counter (3, 3) is MB_COUNTER (0x80). It used to read 136 through ``sTileBitAttributes``, so no Kanto clerk had an activation tile across its counter."""

    rom = next(iter(sorted((_ROOT / "roms").glob(pattern))), None)
    if rom is None:
        pytest.skip(f"no ROM matching {pattern} in roms/")
    directory = _ROOT / "profiles" / profile
    if not (directory / "metadata.yml").exists():
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "metadata.yml").write_text(
            f"version: 1\nrom:\n  file_name: {rom.name}\n  game_code: {code}\n  revision: {revision}\n  language: E\n"
        )
    try:
        from tools.profile_map_build import boot

        boot(profile)
    except Exception as error:
        pytest.skip(f"boot unavailable: {error}")
    from modules.map_path import _get_all_maps_metadata

    mart = _get_all_maps_metadata()[(5, 3)]
    width = mart.size[0]
    counter = mart.tiles[3 * width + 3]
    assert counter.tile_type == "Counter" and counter.metatile_behavior == 0x80
    assert mart.tiles[3 * width + 4].metatile_behavior == 0  # the floor in front of it
