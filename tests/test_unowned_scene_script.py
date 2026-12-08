"""Run 46: an overworld scene script nobody owns must be advanced, not waited on (Petalburg Woods researcher, 838 s)."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

from modules.memory import GameState
from modules.nuzlocke import campaign_controller as controller


def _emulator():
    emulator = Mock()
    emulator.press_button_fresh = Mock()
    return emulator


def _run(frames, *, state=GameState.OVERWORLD, active=True, restock_owner=None):
    emulator = _emulator()
    fake_context = SimpleNamespace(emulator=emulator, campaign_restock_owner=restock_owner)
    with (
        patch.object(controller, "context", fake_context),
        patch.object(controller, "get_game_state", return_value=state),
        patch("modules.tasks.get_global_script_context", return_value=SimpleNamespace(is_active=active)),
    ):
        pressed = controller._advance_unowned_scene_script(frames)
    return pressed, emulator


def test_it_waits_a_moment_before_taking_over():
    assert _run(60)[0] is False


def test_it_presses_a_on_an_active_overworld_script():
    pressed, emulator = _run(120)
    assert pressed is True
    emulator.press_button_fresh.assert_called_once_with("A")


def test_it_presses_on_a_cadence_not_every_frame():
    assert _run(121)[0] is False
    assert _run(140)[0] is True


def test_it_leaves_battles_and_idle_overworld_alone():
    assert _run(120, state=GameState.BATTLE)[0] is False
    assert _run(120, active=False)[0] is False


def test_it_leaves_a_restock_owned_script_to_its_owner():
    assert _run(120, restock_owner=object())[0] is False
