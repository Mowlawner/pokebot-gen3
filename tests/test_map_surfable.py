from types import SimpleNamespace
from unittest.mock import patch

import pytest

import modules.map as map_module
from modules.map import MapLocation


class FakeLocation(MapLocation):
    """A location whose metatile behavior is set directly, bypassing the emulator reads."""

    def __init__(self, behavior):
        self._behavior = behavior

    @property
    def tile_type(self):
        with patch.object(
            map_module, "context", SimpleNamespace(rom=SimpleNamespace(is_rs=False, is_emerald=True, is_frlg=False))
        ):
            return map_module._get_tile_type_name(self._behavior)


def emerald_surfable(behavior):
    location = FakeLocation(behavior)
    with patch.object(
        map_module, "context", SimpleNamespace(rom=SimpleNamespace(is_rs=False, is_emerald=True, is_frlg=False))
    ):
        return location.is_surfable


@pytest.mark.parametrize("behavior", [0x02, 0x03, 0x06, 0x07, 0x0A, 0x0B, 0x17])
def test_emerald_grass_sand_and_shallow_water_are_not_surfable(behavior):
    # Run 26: surfable=True was printed on Route 101's tall grass (behavior 2, and any behavior with bit 1 set).
    assert emerald_surfable(behavior) is False


@pytest.mark.parametrize("behavior", [0x10, 0x11, 0x12, 0x13, 0x15, 0x50, 0x53])
def test_emerald_deep_water_ocean_waterfall_and_currents_are_surfable(behavior):
    assert emerald_surfable(behavior) is True
