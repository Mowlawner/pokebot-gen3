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


def run(*, wanted, byte=0x00, state=GameState.OVERWORLD, rse=True, force=True):
    writes = []
    fake_context = SimpleNamespace(
        config=SimpleNamespace(battle=SimpleNamespace(battle_scene_animations=wanted)), rom=SimpleNamespace(is_rse=rse, game_code="BPE" if rse else "BPR")
    )
    with (
        patch.object(bso, "context", fake_context),
        patch("modules.memory.get_game_state", return_value=state),
        patch("modules.memory.get_save_block", return_value=bytes([byte])),
        patch("modules.memory.write_to_save_block", side_effect=lambda data, num, offset: writes.append((data, num, offset)) or True),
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
    assert run(wanted=False, rse=False)[1] == []


def test_the_environment_overrides_the_config_both_ways(monkeypatch):
    monkeypatch.setenv("POKEBOT_BATTLE_ANIMATIONS", "0")
    assert run(wanted=True)[1] == [(bytes([0x04]), 2, 0x15)]
    monkeypatch.setenv("POKEBOT_BATTLE_ANIMATIONS", "1")
    assert run(wanted=False)[1] == []  # an explicit "on" wins over a config that says off


def test_the_per_frame_hook_only_looks_twice_a_second():
    fake_context = SimpleNamespace(config=SimpleNamespace(battle=SimpleNamespace(battle_scene_animations=False)), rom=SimpleNamespace(is_rse=True, game_code="BPE"))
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
        config=SimpleNamespace(battle=SimpleNamespace(battle_scene_animations=False)), rom=SimpleNamespace(is_rse=True, game_code="AXV")
    )
    with patch.object(bso, "context", fake_context), patch("modules.memory.get_game_state", return_value=GameState.OVERWORLD), patch(
        "modules.memory.get_save_block", return_value=b"\x00"
    ) as read, patch("modules.memory.write_to_save_block") as write:
        assert bso.apply_battle_scene_preference(force=True) is False
    assert not read.called and not write.called
