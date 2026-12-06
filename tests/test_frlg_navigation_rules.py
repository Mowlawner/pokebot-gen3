"""Navigation rules FireRed and LeafGreen need (found by running the starter scene through the campaign's goal-aware navigator on the real ROMs)."""

from types import SimpleNamespace
from unittest.mock import patch

from modules import world_navigation
from modules.memory import GameState


def test_a_warp_event_on_a_plain_tile_is_inert_on_kanto_only():
    """239 of Kanto's warp events sit on plain tiles beside the real doorway and do nothing when stepped on (``IsWarpMetatileBehavior``)."""

    warp = SimpleNamespace(local_coordinates=(5, 8))
    with patch.object(world_navigation, "get_map_data", lambda map_id, coordinates: SimpleNamespace(tile_type="Normal")):
        with patch.object(world_navigation, "context", SimpleNamespace(rom=SimpleNamespace(is_frlg=True))):
            assert world_navigation._warp_event_is_inert((4, 0), warp) is True
        with patch.object(world_navigation, "context", SimpleNamespace(rom=SimpleNamespace(is_frlg=False))):
            assert world_navigation._warp_event_is_inert((4, 0), warp) is False  # the other games keep every warp event
    with patch.object(world_navigation, "get_map_data", lambda map_id, coordinates: SimpleNamespace(tile_type="South Arrow Warp")):
        with patch.object(world_navigation, "context", SimpleNamespace(rom=SimpleNamespace(is_frlg=True))):
            assert world_navigation._warp_event_is_inert((4, 0), warp) is False  # a real arrow warp is not


def test_an_unreadable_tile_never_hides_a_warp():
    def broken(map_id, coordinates):
        raise RuntimeError("no map data")

    with patch.object(world_navigation, "get_map_data", broken), patch.object(world_navigation, "context", SimpleNamespace(rom=SimpleNamespace(is_frlg=True))):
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
