"""A ROM script waiting for A/B that no dialogue state answers is released (resume of run 61: stood at Roxanne for 300 s on the trainer intro's last box)."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from modules.interaction_state import InteractionPhase
from modules.memory import GameState
from modules.nuzlocke import emerald_capabilities as ec


def interaction(*, phase=InteractionPhase.SCRIPT_NATIVE_WAIT, native="WaitForAorBPress", state=GameState.OVERWORLD):
    return SimpleNamespace(
        interaction_phase=phase,
        native_function=native,
        game_state=state,
        script_function="EventScript_ShowTrainerIntroMsg",
    )


def run_release(frames, seen):
    emulator = MagicMock()
    with (
        patch.object(ec, "context", SimpleNamespace(emulator=emulator)),
        patch.object(ec, "observe_interaction", return_value=seen),
        patch.object(ec, "print_always") as printed,
    ):
        pressed = ec._release_stuck_native_ab_wait(frames)
    return pressed, emulator, printed


def test_presses_a_after_the_wait_and_logs_once():
    pressed, emulator, printed = run_release(ec._NATIVE_AB_WAIT_RELEASE_AFTER_FRAMES, interaction())
    assert pressed
    emulator.press_button_fresh.assert_called_once_with("A")
    printed.assert_called_once()
    assert "CAMPAIGN_NATIVE_WAIT_RELEASE" in printed.call_args[0][0]()


def test_keeps_pressing_on_the_interval_without_relogging():
    pressed, _emulator, printed = run_release(
        ec._NATIVE_AB_WAIT_RELEASE_AFTER_FRAMES + ec._NATIVE_AB_WAIT_PRESS_EVERY_FRAMES, interaction()
    )
    assert pressed
    printed.assert_not_called()


def test_does_nothing_before_the_wait_or_off_the_interval():
    assert not run_release(
        ec._NATIVE_AB_WAIT_RELEASE_AFTER_FRAMES - ec._NATIVE_AB_WAIT_PRESS_EVERY_FRAMES, interaction()
    )[0]
    assert not run_release(ec._NATIVE_AB_WAIT_RELEASE_AFTER_FRAMES + 1, interaction())[0]


def test_covers_both_phases_the_same_screen_reads_as():
    for phase in (InteractionPhase.SCRIPT_NATIVE_WAIT, InteractionPhase.FIELD_MESSAGE_INPUT_WAIT):
        assert run_release(ec._NATIVE_AB_WAIT_RELEASE_AFTER_FRAMES, interaction(phase=phase))[0], phase


def test_never_presses_for_another_native_wait_another_phase_or_during_a_battle():
    after = ec._NATIVE_AB_WAIT_RELEASE_AFTER_FRAMES
    assert not run_release(after, interaction(native="IsFieldMessageBoxHidden"))[0]
    assert not run_release(after, interaction(phase=InteractionPhase.NONE))[0]
    assert not run_release(after, interaction(state=GameState.BATTLE))[0]


def test_the_unacted_check_defers_to_a_dialogue_the_capability_is_already_answering():
    with patch.object(ec, "observe_interaction", return_value=interaction()):
        assert ec._native_ab_wait_unacted(SimpleNamespace(dialogue_actionable=False)) is True
        assert ec._native_ab_wait_unacted(SimpleNamespace(dialogue_actionable=True)) is False
    with patch.object(ec, "observe_interaction", return_value=interaction(state=GameState.BATTLE)):
        assert ec._native_ab_wait_unacted(SimpleNamespace(dialogue_actionable=False)) is False
