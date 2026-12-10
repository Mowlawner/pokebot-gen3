"""A failed run resets into the new game; the campaign must treat that scene as a fresh start, not as an unavailable run."""

from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _tasks(*symbols):
    return lambda: [SimpleNamespace(symbol=symbol) for symbol in symbols]


@pytest.mark.unit
@pytest.mark.parametrize(
    "task", ["Task_ControlsGuide_HandleInput", "Task_PikachuIntro_LoadPikachuIntro", "Task_OakSpeech_Init"]
)
def test_the_frlg_introduction_tasks_count_as_a_begun_new_game(monkeypatch, task):
    from modules import new_game_scene as scene

    monkeypatch.setattr(scene, "get_game_state", lambda: scene.GameState.UNKNOWN)
    monkeypatch.setattr(scene, "context", SimpleNamespace(rom=SimpleNamespace(is_frlg=True)))
    monkeypatch.setattr(scene, "get_tasks", _tasks(task))
    monkeypatch.setattr("modules.nuzlocke.frlg_opening_observation.get_tasks", _tasks(task))
    assert scene.new_game_has_begun() is True


@pytest.mark.unit
def test_an_ordinary_overworld_is_not_a_new_game(monkeypatch):
    from modules import new_game_scene as scene

    monkeypatch.setattr(scene, "get_game_state", lambda: scene.GameState.OVERWORLD)
    monkeypatch.setattr(scene, "context", SimpleNamespace(rom=SimpleNamespace(is_frlg=True)))
    monkeypatch.setattr(scene, "get_tasks", _tasks("Task_WeatherMain"))
    monkeypatch.setattr("modules.nuzlocke.frlg_opening_observation.get_tasks", _tasks("Task_WeatherMain"))
    assert scene.new_game_has_begun() is False


@pytest.mark.emulator
def test_the_scene_a_failed_run_resets_into_is_a_fresh_start():
    """Supervised run 230443: after intro_rival_lost the reset released the controller on the controls guide; the lifecycle read 'unavailable', no
    objective was selected, and the campaign idled for 677 seconds."""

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
    from modules.new_game_scene import new_game_has_begun
    from modules.nuzlocke.snapshots import CampaignObservationLifecycle, get_nuzlocke_snapshot

    context.emulator.load_save_state(
        (ROOT / "tests" / "states" / "firered" / "new_game_controls_guide_after_failed_run_reset.ss1").read_bytes()
    )
    for _ in range(5):
        context.emulator.run_single_frame()
    assert new_game_has_begun() is True
    assert get_nuzlocke_snapshot().campaign_observation.lifecycle is CampaignObservationLifecycle.FRESH_START


@pytest.mark.emulator
def test_a_real_emerald_boot_is_not_a_new_game_until_birchs_speech_starts():
    """Hoenn path of the shared check, on a real reset: false on the title screen and main menu, true once Birch's speech begins."""

    rom = next(iter(sorted((ROOT / "roms").glob("*Emerald*.gba"))), None)
    if rom is None:
        pytest.skip("no Emerald ROM in roms/")
    directory = ROOT / "profiles" / "_probe_emerald"
    if not (directory / "metadata.yml").exists():
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "metadata.yml").write_text(
            f"version: 1\nrom:\n  file_name: {rom.name}\n  game_code: BPE\n  revision: 0\n  language: E\n"
        )
    try:
        from tools.profile_map_build import boot

        boot("_probe_emerald")
    except Exception as error:
        pytest.skip(f"boot unavailable: {error}")

    from modules.context import context
    from modules.new_game_scene import new_game_has_begun
    from modules.tasks import get_tasks

    emulator = context.emulator
    emulator.reset()
    seen_before_speech, speech_seen = [], False
    for frame in range(1, 1200):
        if frame % 40 == 0:
            emulator.press_button("A")
        emulator.run_single_frame()
        if frame % 20:
            continue
        in_speech = any(str(task.symbol).startswith("Task_NewGameBirchSpeech") for task in get_tasks() or ())
        if not in_speech and not speech_seen:
            seen_before_speech.append(new_game_has_begun())
        if in_speech:
            speech_seen = True
            assert new_game_has_begun() is True
    assert speech_seen, "Birch's speech never started"
    assert seen_before_speech and not any(seen_before_speech)
