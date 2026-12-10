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
    assert (
        _main_item(0, 2) is None
        and _main_item(3, 0) is None
        and _main_item(None, 0) is None
        and _main_item(0, None) is None
    )


@pytest.mark.emulator
def test_the_real_ruby_rom_is_observed_from_the_title_screen_to_the_naming_screen():
    rom = next((path for path in sorted((ROOT / "roms").glob("*Ruby*.gba"))), None)
    if rom is None:
        pytest.skip("no Ruby ROM in roms/")
    profile = ROOT / "profiles" / "_probe_ruby"
    if not (profile / "metadata.yml").exists():
        profile.mkdir(parents=True, exist_ok=True)
        (profile / "metadata.yml").write_text(
            f"version: 1\nrom:\n  file_name: {rom.name}\n  game_code: AXV\n  revision: 2\n  language: E\n"
        )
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
    # On NEW NAME the step is Emerald's "wait for A before the name choice"; on a preset name it is withheld, so the policy would not press A.
    assert (
        ro.ruby_name_menu_cursor() == 0
        and ro.ruby_active_gender_task() == "Task_NewGameBirchSpeech_WaitPressBeforeNameChoice"
    )
    tap("Down", 10)
    assert ro.ruby_name_menu_cursor() == 1 and ro.ruby_active_gender_task() is None
    tap("Up", 10)
    assert ro.ruby_gender_cursor() is None

    tap("A")
    assert until(lambda: ro.observe_ruby_naming() is not None and ro.observe_ruby_naming().keyboard_ready, 4000)
    naming = ro.observe_ruby_naming()
    assert (naming.target.name, naming.template_number) == ("PLAYER_NAME", 0)
    assert ro.observe_ruby_confirmation() is None  # no yes/no is up at the keyboard

    # Finish the preset name the game puts in the keyboard (Start jumps to OK), then the "So it's (name)?" yes/no.
    tap("Start", 12)
    tap("A", 12)
    assert until(
        lambda: ro.observe_ruby_confirmation() is not None and ro.observe_ruby_confirmation().input_ready, 2500
    )
    confirmation = ro.observe_ruby_confirmation()
    assert (
        confirmation.context.name == "PLAYER_NAME"
        and confirmation.selected.name == "YES"
        and confirmation.task_name == "Task_NewGameSpeech25"
    )
    tap("Down", 8)
    assert ro.observe_ruby_confirmation().selected.name == "NO"
    tap("Up", 8)
    assert ro.observe_ruby_confirmation().selected.name == "YES"


@pytest.mark.emulator
def test_the_emerald_executor_drives_the_ruby_opening_from_the_title_screen_to_littleroot():
    """The shared campaign executor, with Ruby as the active profile, takes the real Ruby ROM through the options menu, the new-game speech, the
    naming screen and the truck into Littleroot, answering the Ruby-only name menu and typing a name on Ruby's keyboard (it stops later, in the town,
    at the overworld navigation, which is not ported yet)."""

    rom = next((path for path in sorted((ROOT / "roms").glob("*Ruby*.gba"))), None)
    if rom is None:
        pytest.skip("no Ruby ROM in roms/")
    try:
        from tools.profile_map_build import boot

        boot("_probe_ruby")
    except Exception as error:
        pytest.skip(f"Ruby boot unavailable: {error}")

    from unittest.mock import patch

    from modules.context import context
    from modules.game import decode_string
    from modules.game_profile import RUBY
    from modules.memory import GameState, get_game_state, read_symbol
    from modules.nuzlocke import emerald_capabilities, game_data
    from modules.player import get_player_location

    context.emulation_speed = 0
    emulator = context.emulator
    with patch.object(game_data, "active_profile", lambda: RUBY):
        executor = emerald_capabilities.observation_driven_emerald_campaign("complete_new_game_setup")
        for _ in range(4400):
            next(executor)
            emulator.run_single_frame()
    assert get_game_state() is GameState.OVERWORLD
    assert decode_string(read_symbol("gSaveBlock2", size=8)).strip()
    assert "LITTLEROOT" in str(get_player_location()[0])


@pytest.mark.emulator
def test_the_ruby_wall_clock_is_set_in_the_players_bedroom():
    """After the truck, the shared executor walks the Ruby house to the clock upstairs, finds it by its aliased script name (Ruby's own label is a hex
    address), sets the time through the Ruby clock tasks and answers its yes/no, which raises ``SET_WALL_CLOCK``."""

    rom = next((path for path in sorted((ROOT / "roms").glob("*Ruby*.gba"))), None)
    if rom is None:
        pytest.skip("no Ruby ROM in roms/")
    try:
        from tools.profile_map_build import boot

        boot("_probe_ruby")
    except Exception as error:
        pytest.skip(f"Ruby boot unavailable: {error}")

    from unittest.mock import patch

    from modules.context import context
    from modules.game_profile import RUBY
    from modules.memory import get_event_flag
    from modules.nuzlocke import emerald_capabilities, game_data
    from modules.player import get_player_location

    context.emulation_speed = 0
    emulator = context.emulator
    with patch.object(game_data, "active_profile", lambda: RUBY):
        executor = emerald_capabilities.observation_driven_emerald_campaign("complete_new_game_setup")
        for frame in range(9000):
            if frame > 3000 and str(get_player_location()[0]).endswith("HOUSE_1F"):
                executor = emerald_capabilities.observation_driven_emerald_campaign("set_wall_clock")
                break
            next(executor)
            emulator.run_single_frame()
        else:
            pytest.fail("never reached the player's house")
        assert not get_event_flag("SET_WALL_CLOCK")
        for _ in range(9000):
            next(executor)
            emulator.run_single_frame()
            if get_event_flag("SET_WALL_CLOCK"):
                break
    assert get_event_flag("SET_WALL_CLOCK")


@pytest.mark.emulator
def test_the_ruby_story_reaches_the_rival_and_the_starter_chooser_and_picks_a_starter():
    """Clock, rival (the person in the neighbour's room, not a Poké Ball), Birch's bag on Route 101 and the starter chooser, on the real Ruby ROM."""

    rom = next((path for path in sorted((ROOT / "roms").glob("*Ruby*.gba"))), None)
    if rom is None:
        pytest.skip("no Ruby ROM in roms/")
    try:
        from tools.profile_map_build import boot

        boot("_probe_ruby")
    except Exception as error:
        pytest.skip(f"Ruby boot unavailable: {error}")

    from unittest.mock import patch

    from modules.context import context
    from modules.game_profile import RUBY
    from modules.memory import GameState, get_event_flag, get_event_var, get_game_state
    from modules.nuzlocke import emerald_capabilities, game_data
    from modules.player import get_player_location

    context.emulation_speed = 0
    emulator = context.emulator
    objectives = [
        ("complete_new_game_setup", lambda: get_event_var("LITTLEROOT_INTRO_STATE") >= 3),
        ("set_wall_clock", lambda: get_event_flag("SET_WALL_CLOCK")),
        ("meet_rival", lambda: get_event_var("LITTLEROOT_RIVAL_STATE") >= 3),
        ("rescue_birch", lambda: get_event_flag("RESCUED_BIRCH")),
        ("obtain_starter", lambda: False),
    ]
    index = 0
    with patch.object(game_data, "active_profile", lambda: RUBY), patch.object(
        emerald_capabilities, "configured_emerald_starter", lambda: "Mudkip"
    ):
        executor = emerald_capabilities.observation_driven_emerald_campaign(objectives[0][0])
        reached = []
        for frame in range(30000):
            if index < len(objectives) - 1 and objectives[index][1]() and get_game_state() is GameState.OVERWORLD:
                reached.append(objectives[index][0])
                index += 1
                executor = emerald_capabilities.observation_driven_emerald_campaign(objectives[index][0])
            try:
                next(executor)
            except StopIteration:
                executor = emerald_capabilities.observation_driven_emerald_campaign(objectives[index][0])
            emulator.run_single_frame()
            if get_game_state() is GameState.BATTLE and index == len(objectives) - 1:
                break  # Birch's Poochyena: the battle handler is not ported to Ruby yet
    assert reached == ["complete_new_game_setup", "set_wall_clock", "meet_rival", "rescue_birch"]
    assert get_game_state() is GameState.BATTLE and str(get_player_location()[0]).endswith("ROUTE101")
    assert get_event_var("LITTLEROOT_RIVAL_STATE") >= 3 and get_event_flag("RESCUED_BIRCH")
