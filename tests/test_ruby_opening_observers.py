"""Ruby opening observers: the pure item mapping, and (emulator tier) the real Ruby Rev 2 ROM from the title screen to the naming screen."""

from pathlib import Path

import pytest

from modules.nuzlocke.emerald_menu_observation import EmeraldMainMenuItem as Item
from modules.nuzlocke.ruby_opening_observation import _main_item

ROOT = Path(__file__).resolve().parent.parent


def test_the_main_menu_items_follow_rubys_three_layouts():
    assert [_main_item(0, c) for c in (0, 1)] == [Item.NEW_GAME, Item.OPTIONS]
    assert [_main_item(1, c) for c in (0, 1, 2)] == [Item.CONTINUE, Item.NEW_GAME, Item.OPTIONS]
    assert [_main_item(2, c) for c in (0, 1, 2, 3)] == [Item.CONTINUE, Item.NEW_GAME, Item.MYSTERY_EVENTS, Item.OPTIONS]
    assert _main_item(0, 2) is None and _main_item(3, 0) is None and _main_item(None, 0) is None and _main_item(0, None) is None


@pytest.mark.emulator
def test_the_real_ruby_rom_is_observed_from_the_title_screen_to_the_naming_screen():
    rom = next((path for path in sorted((ROOT / "roms").glob("*Ruby*.gba"))), None)
    if rom is None:
        pytest.skip("no Ruby ROM in roms/")
    profile = ROOT / "profiles" / "_probe_ruby"
    if not (profile / "metadata.yml").exists():
        profile.mkdir(parents=True, exist_ok=True)
        (profile / "metadata.yml").write_text(f"version: 1\nrom:\n  file_name: {rom.name}\n  game_code: AXV\n  revision: 2\n  language: E\n")
    try:
        from tools.profile_map_build import boot

        boot("_probe_ruby")
    except Exception as error:
        pytest.skip(f"Ruby boot unavailable: {error}")

    from modules.context import context
    from modules.nuzlocke import ruby_opening_observation as ro

    context.emulation_speed = 0
    emulator = context.emulator

    def run(frames):
        for _ in range(frames):
            emulator.run_single_frame()

    def tap(button, wait=6):
        emulator.press_button(button)
        run(2)
        emulator.release_button(button)
        run(wait)

    def until(predicate, limit, press=None):
        for index in range(limit):
            run(1)
            if predicate():
                return True
            if press and index % 12 == 0:
                tap(press, 2)
        return False

    run(200)
    assert until(lambda: (ro.observe_ruby_menu() is not None) and ro.observe_ruby_menu().input_ready, 3000, "Start")
    menu = ro.observe_ruby_menu()
    assert (menu.selected_item, menu.raw_menu_type, menu.cursor_index) == (Item.NEW_GAME, 0, 0)

    tap("A")
    assert until(lambda: ro.ruby_gender_cursor() is not None, 6000, "A")
    assert ro.ruby_active_gender_task() == "Task_NewGameBirchSpeech_ChooseGender" and ro.ruby_gender_cursor() == 0
    tap("Down", 20)
    assert until(lambda: ro.ruby_gender_cursor() is not None, 600)
    assert ro.ruby_gender_cursor() == 1
    tap("Up", 20)
    assert until(lambda: ro.ruby_gender_cursor() is not None, 600)
    assert ro.ruby_gender_cursor() == 0

    tap("A")
    assert until(lambda: ro.ruby_name_menu_cursor() is not None, 6000, "A")
    assert ro.ruby_name_menu_cursor() == 0 and ro.ruby_active_gender_task() is None
    tap("Down", 10)
    assert ro.ruby_name_menu_cursor() == 1
    tap("Up", 10)

    tap("A")
    assert until(lambda: ro.observe_ruby_naming() is not None and ro.observe_ruby_naming().keyboard_ready, 4000)
    naming = ro.observe_ruby_naming()
    assert (naming.target.name, naming.template_number) == ("PLAYER_NAME", 0)
