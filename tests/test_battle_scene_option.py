"""Battle animations stay on unless a development run switches them off (owner, 2026-11-30)."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules import battle_scene_option as bso
from modules.memory import GameState


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(bso, "_calls", 0)
    monkeypatch.delenv("POKEBOT_BATTLE_ANIMATIONS", raising=False)


def run(*, wanted, byte=0x00, state=GameState.OVERWORLD, rse=True, force=True, code=None):
    writes = []
    fake_context = SimpleNamespace(
        config=SimpleNamespace(battle=SimpleNamespace(battle_scene_animations=wanted)),
        rom=SimpleNamespace(is_rse=rse, game_code=code or ("BPE" if rse else "BPR")),
    )
    with (
        patch.object(bso, "context", fake_context),
        patch("modules.memory.get_game_state", return_value=state),
        patch("modules.memory.get_save_block", return_value=bytes([byte])),
        patch(
            "modules.memory.write_to_save_block",
            side_effect=lambda data, num, offset: writes.append((data, num, offset)) or True,
        ),
    ):
        return bso.apply_battle_scene_preference(force=force), writes


def test_by_default_the_games_own_setting_is_left_alone():
    changed, writes = run(wanted=True)
    assert not changed and writes == []


def test_switching_animations_off_sets_only_the_battle_scene_bit():
    changed, writes = run(wanted=False, byte=0x02)  # the Battle Style bit must survive
    assert changed and writes == [(bytes([0x06]), 2, 0x15)]


def test_nothing_is_written_when_the_bit_is_already_set():
    changed, writes = run(wanted=False, byte=0x04)
    assert not changed and writes == []


def test_nothing_is_written_outside_the_overworld_or_off_hoenn():
    assert run(wanted=False, state=GameState.TITLE_SCREEN)[1] == []
    assert run(wanted=False, state=GameState.BATTLE)[1] == []
    assert run(wanted=False, rse=False, code="ZZZ")[1] == []  # a game with no verified profile


def test_the_environment_overrides_the_config_both_ways(monkeypatch):
    monkeypatch.setenv("POKEBOT_BATTLE_ANIMATIONS", "0")
    assert run(wanted=True)[1] == [(bytes([0x04]), 2, 0x15)]
    monkeypatch.setenv("POKEBOT_BATTLE_ANIMATIONS", "1")
    assert run(wanted=False)[1] == []  # an explicit "on" wins over a config that says off


def test_the_per_frame_hook_only_looks_twice_a_second():
    fake_context = SimpleNamespace(
        config=SimpleNamespace(battle=SimpleNamespace(battle_scene_animations=False)),
        rom=SimpleNamespace(is_rse=True, game_code="BPE"),
    )
    with (
        patch.object(bso, "context", fake_context),
        patch("modules.memory.get_game_state", return_value=GameState.OVERWORLD) as state,
        patch("modules.memory.get_save_block", return_value=bytes([0x04])),
    ):
        for _ in range(bso.CHECK_EVERY_CALLS * 2):
            bso.apply_battle_scene_preference()
    assert state.call_count == 2


def test_a_failure_never_reaches_the_run():
    with patch.object(bso, "animations_wanted", side_effect=RuntimeError("boom")):
        assert bso.apply_battle_scene_preference(force=True) is False


def test_the_supervisor_passes_the_switch_through_the_environment():
    from pathlib import Path

    from tools.supervised_run import build_command

    _command, env = build_command("p", speed=0, headless=True, event_log=Path("e"), battle_animations=False)
    assert env["POKEBOT_BATTLE_ANIMATIONS"] == "0"
    _command, env = build_command("p", speed=0, headless=True, event_log=Path("e"))
    assert "POKEBOT_BATTLE_ANIMATIONS" not in env or env["POKEBOT_BATTLE_ANIMATIONS"] != "0"


def test_ruby_is_left_alone_until_its_option_byte_is_verified():
    """Ruby and Sapphire are ``is_rse`` but their option byte was not checked on the emulator: no write."""

    fake_context = SimpleNamespace(
        config=SimpleNamespace(battle=SimpleNamespace(battle_scene_animations=False)),
        rom=SimpleNamespace(is_rse=True, game_code="AXV"),
    )
    with (
        patch.object(bso, "context", fake_context),
        patch("modules.memory.get_game_state", return_value=GameState.OVERWORLD),
        patch("modules.memory.get_save_block", return_value=b"\x00") as read,
        patch("modules.memory.write_to_save_block") as write,
    ):
        assert bso.apply_battle_scene_preference(force=True) is False
    assert not read.called and not write.called


def test_firered_and_leafgreen_switch_the_battle_scene_off_with_the_same_bit():
    """Verified on the FireRed Rev 1 ROM: leaving the options menu with Battle Scene set to OFF changes byte 0x15 bit 0x04, as in Emerald."""

    for code in ("BPR", "BPG"):
        changed, writes = run(wanted=False, byte=0x02, rse=False, code=code)
        assert changed and writes == [(bytes([0x06]), 2, 0x15)]


def run_text_speed(*, byte, state=GameState.OVERWORLD, code="BPR", force=True):
    writes = []
    fake_context = SimpleNamespace(rom=SimpleNamespace(is_rse=code in ("BPE", "AXV", "AXP"), game_code=code))
    with (
        patch.object(bso, "context", fake_context),
        patch("modules.memory.get_game_state", return_value=state),
        patch("modules.memory.get_save_block", return_value=bytes([byte])),
        patch(
            "modules.memory.write_to_save_block",
            side_effect=lambda data, num, offset: writes.append((data, num, offset)) or True,
        ),
    ):
        return bso.apply_text_speed_preference(force=force), writes


def test_text_speed_is_set_to_fast_keeping_the_window_frame_bits():
    """Mid is 1 and fast is 2 in the low three bits of byte 0x14; the five frame bits above them stay as they were."""

    assert run_text_speed(byte=0b00001001) == (True, [(bytes([0b00001010]), 2, 0x14)])  # frame 1, mid -> fast
    assert run_text_speed(byte=0b00000000) == (True, [(bytes([0b00000010]), 2, 0x14)])  # slow -> fast
    assert run_text_speed(byte=0b00000110)[1] == [
        (bytes([0b00000010]), 2, 0x14)
    ]  # an out-of-range 6 is not mistaken for fast


def test_text_speed_is_left_alone_when_already_fast_or_not_in_the_overworld_or_on_a_game_that_sets_it_by_menu():
    assert run_text_speed(byte=0b00001010) == (False, [])
    assert run_text_speed(byte=0, state=GameState.TITLE_SCREEN)[1] == []
    assert run_text_speed(byte=0, state=GameState.BATTLE)[1] == []
    assert run_text_speed(byte=0, code="BPE")[1] == []  # Emerald's campaign sets it through the options menu step
    assert run_text_speed(byte=0, code="ZZZ")[1] == []


def test_the_text_speed_hook_only_looks_twice_a_second():
    fake_context = SimpleNamespace(rom=SimpleNamespace(is_rse=False, game_code="BPR"))
    with (
        patch.object(bso, "context", fake_context),
        patch("modules.memory.get_game_state", return_value=GameState.OVERWORLD) as state,
        patch("modules.memory.get_save_block", return_value=bytes([0x02])),
    ):
        bso._text_speed_calls = 0
        for _ in range(bso.CHECK_EVERY_CALLS * 2):
            bso.apply_text_speed_preference()
    assert state.call_count == 2
