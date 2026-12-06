"""SaveBlock2's options field: text speed bits 0-2, window frame 3-7, sound 8, battle style 9, battle scene off 10 (values measured on the real ROMs)."""

import pytest

from modules.battle_scene_option import BATTLE_SCENE_OFF_BIT, OPTIONS_BYTE_OFFSET
from modules.nuzlocke.snapshots import BATTLE_STYLE_SET_BIT

ROOT_FIXTURES = {
    # Emerald, a new game after setting Battle Style to SET in the options menu (the bytes read back afterwards)
    "emerald_style_set": (0b0000001000000001, dict(speed=1, style_set=True, scene_off=False)),
    # FireRed Rev 1: Text Speed FAST, Battle Scene OFF and Battle Style SET changed in the game's own menu (byte 0x14 then byte 0x15)
    "firered_fast_scene_off_style_set": (0b00000110_00000010, dict(speed=2, style_set=True, scene_off=True)),
    # a new game, nothing changed
    "new_game": (0b0000000000000001, dict(speed=1, style_set=False, scene_off=False)),
}


@pytest.mark.parametrize("name", list(ROOT_FIXTURES))
def test_the_option_bits_read_back_what_the_games_own_menus_wrote(name):
    value, expected = ROOT_FIXTURES[name]
    assert value & 0x07 == expected["speed"]
    assert bool(value & BATTLE_STYLE_SET_BIT) is expected["style_set"]
    assert bool(value >> 8 & BATTLE_SCENE_OFF_BIT) is expected["scene_off"]


def test_the_old_emerald_mask_would_have_read_set_as_shift():
    """0x10 is inside the window-frame field: with Battle Style SET and frame 0 it read False, which is what the fix is for."""

    value, _ = ROOT_FIXTURES["emerald_style_set"]
    assert not value & 0x10 and value & BATTLE_STYLE_SET_BIT
    assert OPTIONS_BYTE_OFFSET == 0x15 and BATTLE_STYLE_SET_BIT == 0x0200
