"""FireRed and LeafGreen opening observers: the pure tables, and (emulator tier) both real ROMs from the title screen to the rival's naming screen."""

import re
from pathlib import Path

import pytest

from modules.nuzlocke import frlg_opening_observation as fo

ROOT = Path(__file__).resolve().parent.parent
SYMBOLS = ROOT / "modules" / "data" / "symbols"


def test_the_main_menu_items_follow_the_three_layouts():
    item = fo.FrlgMainMenuItem
    assert [fo.main_menu_item(0, c) for c in (0, 1)] == [item.NEW_GAME, None]
    assert [fo.main_menu_item(1, c) for c in (0, 1, 2)] == [item.CONTINUE, item.NEW_GAME, None]
    assert [fo.main_menu_item(2, c) for c in (0, 1, 2, 3)] == [item.CONTINUE, item.NEW_GAME, item.MYSTERY_GIFT, None]
    assert fo.main_menu_item(None, 0) is None and fo.main_menu_item(0, None) is None and fo.main_menu_item(3, 0) is None


@pytest.mark.parametrize(
    "symbols", ["pokefirered.sym", "pokefirered_rev1.sym", "pokeleafgreen.sym", "pokeleafgreen_rev1.sym"]
)
def test_every_oak_speech_task_of_each_revision_is_in_the_step_table(symbols):
    """A task the table misses would read as 'no step' and stall the opening; the symbol tables of all four revisions name the same 39."""

    names = set(re.findall(r"\b(Task_OakSpeech_\w+)$", (SYMBOLS / symbols).read_text(), re.MULTILINE))
    assert names == set(fo._OAK_SPEECH_TASKS)


def test_only_the_three_menus_take_input_and_the_rest_do_not():
    taking_input = {task for task, (_step, ready) in fo._OAK_SPEECH_TASKS.items() if ready}
    assert taking_input == {
        "Task_OakSpeech_HandleGenderInput",
        "Task_OakSpeech_HandleConfirmNameInput",
        "Task_OakSpeech_HandleRivalNameInput",
    }


def test_the_naming_templates_follow_the_games_constants():
    assert [
        target.value
        for target in (
            fo.FrlgNamingTarget.PLAYER,
            fo.FrlgNamingTarget.BOX,
            fo.FrlgNamingTarget.CAUGHT_POKEMON,
            fo.FrlgNamingTarget.NICKNAME,
            fo.FrlgNamingTarget.RIVAL,
        )
    ] == [0, 1, 2, 3, 4]


@pytest.mark.emulator
@pytest.mark.parametrize(
    "pattern,code,revision,profile",
    [("*FireRed*Rev 1*.gba", "BPR", 1, "_probe_firered"), ("*LeafGreen*.gba", "BPG", 0, "_probe_leafgreen")],
)
def test_the_real_roms_are_observed_from_the_title_screen_to_the_rivals_naming_screen(pattern, code, revision, profile):
    rom = next(iter(sorted((ROOT / "roms").glob(pattern))), None)
    if rom is None:
        pytest.skip(f"no ROM matching {pattern} in roms/")
    directory = ROOT / "profiles" / profile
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

    from modules.context import context

    context.emulation_speed = 0
    emulator = context.emulator

    def run(frames):
        for _ in range(frames):
            emulator.run_single_frame()

    def tap(button, wait=8):
        emulator.press_button(button)
        run(2)
        emulator.release_button(button)
        run(wait)

    def until(predicate, limit, press=None):
        for index in range(limit):
            run(1)
            if predicate():
                return True
            if press and index % 20 == 0:
                tap(press, 2)
        return False

    def step():
        observed = fo.observe_frlg_opening()
        return observed.step if observed else None

    run(300)
    assert until(lambda: fo.observe_frlg_main_menu() is not None, 4000, "Start")
    menu = fo.observe_frlg_main_menu()
    assert (menu.menu_type, menu.cursor, menu.selected) == (0, 0, fo.FrlgMainMenuItem.NEW_GAME)

    tap("A")
    assert until(lambda: step() is fo.FrlgOpeningStep.GENDER_MENU, 8000, "A")
    assert fo.observe_frlg_opening().cursor == 0
    tap("Down", 20)
    run(30)
    assert fo.observe_frlg_opening().cursor == 1
    tap("Up", 20)
    run(30)
    assert fo.observe_frlg_opening().cursor == 0

    tap("A")
    assert until(lambda: (fo.observe_frlg_naming() is not None) and fo.observe_frlg_naming().keyboard_ready, 8000, "A")
    assert fo.observe_frlg_naming().target is fo.FrlgNamingTarget.PLAYER
    tap("Start", 20)
    tap("A", 30)
    assert until(lambda: step() is fo.FrlgOpeningStep.CONFIRM_NAME_MENU, 8000)
    assert fo.observe_frlg_opening().cursor == 0
    tap("Down", 20)
    run(20)
    assert fo.observe_frlg_opening().cursor == 1
    tap("Up", 20)
    run(20)

    tap("A")
    assert until(lambda: step() is fo.FrlgOpeningStep.RIVAL_NAME_MENU, 8000, "A")
    assert fo.observe_frlg_opening().cursor == 0
    tap("Down", 20)
    run(20)
    assert fo.observe_frlg_opening().cursor == 1
    tap("Up", 20)
    run(20)
    tap("A")  # NEW NAME: the rival's naming screen
    assert until(lambda: fo.observe_frlg_naming() is not None, 8000, "A")
    assert fo.observe_frlg_naming().target is fo.FrlgNamingTarget.RIVAL


@pytest.mark.emulator
@pytest.mark.parametrize(
    "pattern,code,revision,profile",
    [("*FireRed*Rev 1*.gba", "BPR", 1, "_probe_firered"), ("*LeafGreen*.gba", "BPG", 0, "_probe_leafgreen")],
)
def test_the_facts_are_read_live_after_the_opening_on_each_real_rom(pattern, code, revision, profile):
    """Through Oak's speech to the player's room, then the campaign observation and facts: the family, the flag and variable offsets (two values the game sets itself)
    and the fresh-game boundaries."""

    rom = next(iter(sorted((ROOT / "roms").glob(pattern))), None)
    if rom is None:
        pytest.skip(f"no ROM matching {pattern} in roms/")
    directory = ROOT / "profiles" / profile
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

    from modules.context import context
    from modules.memory import get_game_state
    from modules.nuzlocke.campaign_state import Fact, FactStatus, derive_campaign_facts
    from modules.nuzlocke.snapshots import get_nuzlocke_snapshot

    context.emulation_speed = 0
    emulator = context.emulator

    def run(frames):
        for _ in range(frames):
            emulator.run_single_frame()

    def tap(button, wait=8):
        emulator.press_button(button)
        run(2)
        emulator.release_button(button)
        run(wait)

    run(300)
    reached = False
    for index in range(6000):
        run(6)
        naming, opening = fo.observe_frlg_naming(), fo.observe_frlg_opening()
        if naming is not None and naming.keyboard_ready:
            tap("Start", 20)
            tap("A", 30)
        elif opening is not None and opening.step is fo.FrlgOpeningStep.RIVAL_NAME_MENU:
            tap("Down", 12)
            tap("A", 20)
        elif index % 5 == 0:
            tap("A" if index > 60 else "Start", 4)
        if getattr(get_game_state(), "name", None) == "OVERWORLD":
            reached = True
            break
    assert reached, "the opening did not reach the overworld"
    run(240)

    snapshot = get_nuzlocke_snapshot()
    observation = snapshot.campaign_observation
    assert observation.game_family == "frlg" and observation.available
    flags = {flag.name: flag.value for flag in observation.flags}
    variables = {variable.name: variable.value for variable in observation.variables}
    assert (
        flags["HIDE_ROUTE_22_RIVAL"] is True
    )  # the game hides him until the story reveals him: proves the flag offsets
    assert (
        variables["MAP_SCENE_PALLET_TOWN_PLAYERS_HOUSE_2F"] == 1
    )  # the game sets it on arrival in the player's room: proves the variable offsets
    facts = derive_campaign_facts(snapshot, Fact.known(snapshot.inventory), Fact.unknown())
    assert facts.new_game_setup_complete.value is True and facts.wall_clock_set.value is True
    for name in (
        "starter_obtained",
        "intro_rival_battle_complete",
        "oak_parcel_obtained",
        "pokedex_received",
        "viridian_old_man_tutorial_complete",
        "first_badge_obtained",
    ):
        assert facts[name].status is FactStatus.KNOWN and facts[name].value is False, name


@pytest.mark.emulator
@pytest.mark.parametrize(
    "pattern,code,revision,profile",
    [("*FireRed*Rev 1*.gba", "BPR", 1, "_probe_firered"), ("*LeafGreen*.gba", "BPG", 0, "_probe_leafgreen")],
)
@pytest.mark.parametrize("gender,name", [("female", "Elias"), ("male", "Kai")])
def test_the_new_game_executor_plays_the_whole_opening_on_each_real_rom(pattern, code, revision, profile, gender, name):
    """The executor alone, from the title screen: it must choose the gender, type the player's name, take a preset for the rival and end in the player's room."""

    rom = next(iter(sorted((ROOT / "roms").glob(pattern))), None)
    if rom is None:
        pytest.skip(f"no ROM matching {pattern} in roms/")
    directory = ROOT / "profiles" / profile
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

    from modules.context import context
    from modules.nuzlocke.frlg_scenes import execute_new_game_setup
    from modules.player import get_player
    from modules.start_game import PlayerGender, StartGameInitialization

    context.emulation_speed = 0
    emulator = context.emulator
    for _ in range(300):
        emulator.run_single_frame()
    initialization = StartGameInitialization(PlayerGender(gender), name, rival_name="Zeke")
    executor = execute_new_game_setup(initialization)
    finished = False
    for _ in range(40000):
        try:
            next(executor)
        except StopIteration:
            finished = True
            break
        emulator.run_single_frame()
    assert finished, "the executor did not finish the opening"
    for _ in range(120):
        emulator.run_single_frame()
    player = get_player()
    assert player.name == name
    assert player.gender == gender
    from modules.game import encode_string
    from modules.memory import get_save_block

    assert bytes(encode_string("Zeke")) in get_save_block(1)  # the rival's typed name reached the save, not a preset


@pytest.mark.emulator
@pytest.mark.parametrize(
    "pattern,code,revision,profile",
    [("*FireRed*Rev 1*.gba", "BPR", 1, "_probe_firered"), ("*LeafGreen*.gba", "BPG", 0, "_probe_leafgreen")],
)
def test_text_speed_and_the_battle_scene_are_written_from_the_overworld_on_each_real_rom(
    pattern, code, revision, profile, monkeypatch
):
    rom = next(iter(sorted((ROOT / "roms").glob(pattern))), None)
    if rom is None:
        pytest.skip(f"no ROM matching {pattern} in roms/")
    directory = ROOT / "profiles" / profile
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

    from modules.battle_scene_option import apply_battle_scene_preference, apply_text_speed_preference
    from modules.context import context
    from modules.memory import get_save_block
    from modules.nuzlocke.campaign_state import Fact, derive_campaign_facts
    from modules.nuzlocke.frlg_scenes import execute_new_game_setup
    from modules.nuzlocke.snapshots import get_nuzlocke_snapshot
    from modules.start_game import PlayerGender, StartGameInitialization

    monkeypatch.setenv("POKEBOT_BATTLE_ANIMATIONS", "0")
    context.emulation_speed = 0
    emulator = context.emulator
    for _ in range(300):
        emulator.run_single_frame()
    executor = execute_new_game_setup(StartGameInitialization(PlayerGender.MALE, "Kai"))
    for _ in range(40000):
        try:
            next(executor)
        except StopIteration:
            break
        emulator.run_single_frame()
    for _ in range(120):
        emulator.run_single_frame()

    options = get_save_block(2, offset=0x14, size=2)
    assert options[0] & 0x07 == 1 and not options[1] & 0x04  # a new game: Mid text speed, battle scene on
    assert apply_text_speed_preference(force=True) is True and apply_battle_scene_preference(force=True) is True
    options = get_save_block(2, offset=0x14, size=2)
    assert options[0] & 0x07 == 2 and options[1] & 0x04  # fast, scene off
    assert (
        apply_text_speed_preference(force=True) is False and apply_battle_scene_preference(force=True) is False
    )  # nothing to do the second time
    snapshot = get_nuzlocke_snapshot()
    assert snapshot.campaign_observation.text_speed == 2
    assert derive_campaign_facts(snapshot, Fact.known(snapshot.inventory), Fact.unknown()).text_speed_fast.value is True


@pytest.mark.emulator
@pytest.mark.parametrize(
    "pattern,code,revision,profile",
    [("*FireRed*Rev 1*.gba", "BPR", 1, "_probe_firered"), ("*LeafGreen*.gba", "BPG", 0, "_probe_leafgreen")],
)
@pytest.mark.parametrize("starter", ["Bulbasaur", "Charmander", "Squirtle"])
def test_the_starter_executor_takes_each_starter_on_each_real_rom(pattern, code, revision, profile, starter):
    """From the title screen: the opening, out of the house, Oak's trigger, the lab, the chosen ball, the confirmation and a typed nickname, ending with the rival's pick."""

    rom = next(iter(sorted((ROOT / "roms").glob(pattern))), None)
    if rom is None:
        pytest.skip(f"no ROM matching {pattern} in roms/")
    directory = ROOT / "profiles" / profile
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

    from modules.context import context
    from modules.memory import get_event_flag, get_event_var
    from modules.nuzlocke.frlg_scenes import execute_new_game_setup, execute_obtain_starter
    from modules.pokemon_party import get_party
    from modules.start_game import PlayerGender, StartGameInitialization

    context.emulation_speed = 0
    emulator = context.emulator
    for _ in range(300):
        emulator.run_single_frame()

    def drive(generator, limit):
        for _ in range(limit):
            try:
                next(generator)
            except StopIteration:
                return True
            emulator.run_single_frame()
        return False

    assert drive(execute_new_game_setup(StartGameInitialization(PlayerGender.FEMALE, "Elias")), 40000)
    for _ in range(120):
        emulator.run_single_frame()
    assert drive(execute_obtain_starter(starter), 60000), "the starter executor did not finish"
    assert get_event_var("MAP_SCENE_PALLET_TOWN_PROFESSOR_OAKS_LAB") >= 3 and get_event_flag("SYS_POKEMON_GET")
    party = get_party()
    assert len(party) == 1 and party[0].species.name == starter and party[0].level == 5
    assert party[0].nickname and party[0].nickname != starter.upper()  # the campaign names every Pokémon
