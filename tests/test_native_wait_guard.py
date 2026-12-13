from modules.native_wait_guard import NativeWaitGuard


def run(guard, waiting_frames, total):
    pressed = []
    for frame in range(total):
        if guard.step():
            pressed.append(frame)
    return pressed


def make(waiting, **keywords):
    state = {"waiting": waiting}
    presses = []
    guard = NativeWaitGuard(lambda: state["waiting"], lambda: presses.append(1), **keywords)
    return guard, state, presses


def test_nothing_is_pressed_before_the_wait_has_lasted_long_enough():
    guard, _, presses = make(True, release_after=90, press_every=30)
    for _ in range(89):
        assert guard.step() is False
    assert presses == []


def test_a_is_pressed_at_the_threshold_and_then_every_interval():
    guard, _, presses = make(True, release_after=90, press_every=30)
    pressed_at = [frame for frame in range(1, 160) if guard.step()]
    assert pressed_at == [90, 120, 150]
    assert len(presses) == 3


def test_a_wait_that_ends_resets_the_count():
    guard, state, presses = make(True, release_after=5, press_every=2)
    for _ in range(4):
        guard.step()
    state["waiting"] = False
    guard.step()
    state["waiting"] = True
    for _ in range(4):
        assert guard.step() is False  # counting again from one
    assert presses == []


def test_an_unreadable_game_is_not_a_wait():
    def broken():
        raise RuntimeError("memory unavailable")

    guard = NativeWaitGuard(broken, lambda: (_ for _ in ()).throw(AssertionError("must not press")))
    assert guard.step() is False


def test_the_release_is_reported_on_the_first_press():
    reports = []
    guard, _, _ = make(
        True, release_after=1, press_every=1, report=lambda frames, presses: reports.append((frames, presses))
    )
    guard.step()
    assert reports == [(1, 1)]


import pytest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.emulator
def test_the_captured_viridian_forest_sign_wait_is_released_by_the_guard():
    """Run e1 stalled here for 340,000 frames: the forest exit sign's message is up, the script waits in WaitForAorBPress, and no capability answers it."""

    rom = next(iter(sorted((ROOT / "roms").glob("*FireRed*Rev 1*.gba"))), None)
    if rom is None:
        pytest.skip("no FireRed Rev 1 ROM in roms/")
    directory = ROOT / "profiles" / "_probe_firered"
    if not (directory / "metadata.yml").exists():
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "metadata.yml").write_text(
            f"version: 1\nrom:\n  file_name: {rom.name}\n  game_code: BPR\n  revision: 1\n  language: E\n"
        )
    try:
        from tools.profile_map_build import boot

        boot("_probe_firered")
    except Exception as error:
        pytest.skip(f"boot unavailable: {error}")

    from modules.context import context
    from modules.native_wait_guard import NativeWaitGuard, live_native_wait
    from modules.tasks import get_global_script_context

    context.emulator.load_save_state(
        (ROOT / "tests" / "states" / "firered" / "viridian_forest_exit_sign_waiting_for_a.ss1").read_bytes()
    )
    for _ in range(5):
        context.emulator.run_single_frame()
    assert get_global_script_context().native_function_name == "WaitForAorBPress"
    assert live_native_wait() is True

    guard = NativeWaitGuard(live_native_wait, lambda: context.emulator.press_button("A"))
    for _ in range(400):
        guard.step()
        context.emulator.run_single_frame()
        if not live_native_wait():
            break
    assert guard.presses >= 1
    assert live_native_wait() is False, "the sign message was never dismissed"


def test_an_orphaned_start_menu_is_closed_with_b_after_ten_seconds():
    from modules.native_wait_guard import (
        ORPHANED_START_MENU_PRESS_EVERY_FRAMES,
        ORPHANED_START_MENU_RELEASE_AFTER_FRAMES,
    )

    guard, _, presses = make(
        True,
        release_after=ORPHANED_START_MENU_RELEASE_AFTER_FRAMES,
        press_every=ORPHANED_START_MENU_PRESS_EVERY_FRAMES,
    )
    for _ in range(ORPHANED_START_MENU_RELEASE_AFTER_FRAMES - 1):
        guard.step()
    assert presses == []
    guard.step()
    assert len(presses) == 1
