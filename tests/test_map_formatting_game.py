"""Map ids collide between games, so the display name follows the loaded game (run 40 printed FireRed's player house as a Lavaridge shop)."""

from types import SimpleNamespace
from unittest.mock import patch

from modules import map_formatting


def _game(is_frlg):
    return patch(
        "modules.context.BotContext.rom", new_callable=lambda: property(lambda self: SimpleNamespace(is_frlg=is_frlg))
    )


def test_firered_names_a_colliding_id_from_firered():
    with _game(True):
        assert "Pallet" in map_formatting.map_display_name((4, 0))
        assert "Lavaridge" not in map_formatting.map_display_name((4, 0))


def test_emerald_keeps_its_own_names():
    with _game(False):
        assert "Lavaridge" in map_formatting.map_display_name((4, 0))
