"""A Mart clerk script left open with no restock owner is released (live run 47) and a stall names what holds the frame."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from modules.interaction_state import InteractionPhase
from modules.nuzlocke import campaign_controller as cc

MART = (8, 6)


def _interaction(active=True, phase=InteractionPhase.SCRIPT_NATIVE_WAIT):
    return SimpleNamespace(script_active=active, interaction_phase=phase, native_function="WaitForAorBPress")


def _run(frames, *, owner=None, interaction=None, map_id=MART, interior=True):
    emulator = MagicMock()
    ctx = SimpleNamespace(campaign_restock_owner=owner, campaign_restock_phase=None, emulator=emulator)
    with patch.object(cc, "context", ctx), patch.object(
        cc, "_is_restock_interior_map", return_value=interior
    ), patch.object(cc, "observe_interaction", return_value=interaction or _interaction()), patch.object(
        cc, "print_always"
    ) as printed:
        pressed = cc._release_orphaned_mart_script(map_id, frames)
    return pressed, emulator, printed


def test_presses_b_after_the_wait_and_logs_once():
    pressed, emulator, printed = _run(cc._ORPHANED_MART_SCRIPT_AFTER_FRAMES)
    assert pressed
    emulator.press_button_fresh.assert_called_once_with("B")
    printed.assert_called_once()


def test_keeps_pressing_on_the_interval_without_relogging():
    pressed, _emulator, printed = _run(
        cc._ORPHANED_MART_SCRIPT_AFTER_FRAMES + cc._ORPHANED_MART_SCRIPT_PRESS_EVERY_FRAMES
    )
    assert pressed
    printed.assert_not_called()


def test_does_nothing_before_the_wait_or_off_the_interval():
    assert not _run(cc._ORPHANED_MART_SCRIPT_AFTER_FRAMES - cc._ORPHANED_MART_SCRIPT_PRESS_EVERY_FRAMES)[0]
    assert not _run(cc._ORPHANED_MART_SCRIPT_AFTER_FRAMES + 1)[0]


def test_never_presses_while_a_restock_owns_the_shop():
    pressed, emulator, _printed = _run(cc._ORPHANED_MART_SCRIPT_AFTER_FRAMES, owner="restock_pokeballs")
    assert not pressed
    emulator.press_button_fresh.assert_not_called()


def test_never_presses_outside_a_mart_or_without_a_script():
    assert not _run(cc._ORPHANED_MART_SCRIPT_AFTER_FRAMES, interior=False)[0]
    idle = _interaction(active=False, phase=InteractionPhase.NONE)
    assert not _run(cc._ORPHANED_MART_SCRIPT_AFTER_FRAMES, interaction=idle)[0]


def test_stall_context_names_the_interaction_and_restock_state():
    ctx = SimpleNamespace(
        campaign_restock_owner=None,
        campaign_restock_phase="traveling",
        campaign_restock_deferral=None,
        campaign_readiness_diagnostic=None,
    )
    with patch.object(cc, "context", ctx), patch.object(
        cc, "observe_interaction", return_value=_interaction()
    ), patch.object(cc, "_live_game_state", return_value="OVERWORLD"):
        text = cc._stall_context(SimpleNamespace(_tactical_loop=None))
    assert "restock_phase='traveling'" in text
    assert "interaction_phase='SCRIPT_NATIVE_WAIT'" in text
    assert "native_function='WaitForAorBPress'" in text


def test_a_clerk_message_waiting_on_input_counts_as_held_even_when_script_active_reads_false():
    """Run 59: the Mart stalled 723 s on FIELD_MESSAGE_INPUT_WAIT; the first check must not depend on script_active alone."""

    waiting = _interaction(active=False, phase=InteractionPhase.FIELD_MESSAGE_INPUT_WAIT)
    pressed, emulator, _printed = _run(cc._ORPHANED_MART_SCRIPT_AFTER_FRAMES, interaction=waiting)
    assert pressed
    emulator.press_button_fresh.assert_called_once_with("B")


def test_a_script_that_stays_held_after_many_presses_says_so():
    frames = cc._ORPHANED_MART_SCRIPT_AFTER_FRAMES * 5
    pressed, _emulator, printed = _run(frames)
    assert pressed
    printed.assert_called_once()
    assert "CAMPAIGN_MART_SCRIPT_STILL_HELD" in printed.call_args[0][0]()


def test_the_map_sample_reads_the_avatar_not_the_trainer_card():
    """Runs 59 and 70: ``get_player()`` has no map, so the sample was always None and the release never saw a Mart."""

    from types import SimpleNamespace
    from unittest.mock import patch

    from modules.player import Player, PlayerAvatar
    from modules.nuzlocke import campaign_controller as cc

    assert not hasattr(Player, "map_group_and_number") and hasattr(PlayerAvatar, "map_group_and_number")
    with patch("modules.player.get_player_avatar", return_value=SimpleNamespace(map_group_and_number=(8, 6))):
        assert cc._sample_player_map() == (8, 6)
        assert cc._is_restock_interior_map(cc._sample_player_map())
