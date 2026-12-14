"""Validation round 12a (Emerald): a dropped poison cure left the start menu open on BAG in Petalburg Woods for 33,000 frames.

The state is the capture the stall watcher took 33,000 frames into it. Emulator tier.
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.emulator

STATE = Path(__file__).parent / "states" / "emerald" / "at_orphaned_start_menu_petalburg_woods.ss1"


@pytest.fixture()
def stalled():
    try:
        from tests.utility import _load_test_state

        _load_test_state(STATE)
        from modules.menu_parsers import parse_start_menu

        opened = parse_start_menu()["open"]
    except Exception as error:  # no ROM on this machine
        pytest.skip(f"emulator state unavailable: {error}")
    assert opened, "the capture no longer shows an open start menu"


def test_the_guard_closes_the_start_menu_the_capture_was_stuck_in(stalled):
    from modules.context import context
    from modules.menu_parsers import parse_start_menu
    from modules.native_wait_guard import ORPHANED_START_MENU_RELEASE_AFTER_FRAMES, live_start_menu_guard

    guard = live_start_menu_guard()
    pressed_at = None
    for frame in range(ORPHANED_START_MENU_RELEASE_AFTER_FRAMES + 600):
        if guard.step() and pressed_at is None:
            pressed_at = frame
        context.emulator.run_single_frame()
        if pressed_at is not None and not parse_start_menu()["open"]:
            break
    assert pressed_at is not None and pressed_at >= ORPHANED_START_MENU_RELEASE_AFTER_FRAMES - 1
    assert not parse_start_menu()["open"], "the start menu is still open after the guard pressed B"


def test_without_the_guard_the_menu_stays_open(stalled):
    from modules.context import context
    from modules.menu_parsers import parse_start_menu

    for _ in range(900):
        context.emulator.run_single_frame()
    assert parse_start_menu()["open"]
