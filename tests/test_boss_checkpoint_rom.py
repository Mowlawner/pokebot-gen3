"""The boss readiness check resolves Roxanne's roster from the ROM (emulator tier: needs the ROM and a profile)."""

import pytest

pytestmark = pytest.mark.emulator


@pytest.fixture(scope="module")
def booted():
    try:
        from tools.profile_map_build import boot

        boot("diag_prep1_20261105")
    except Exception as error:  # no ROM or profile on this machine
        pytest.skip(f"emulator boot unavailable: {error}")


def test_roxanne_resolves_to_her_rom_roster(booted):
    from modules.nuzlocke.resource_runtime import _boss_checkpoint

    checkpoint = _boss_checkpoint("defeat_roxanne")
    assert checkpoint is not None and checkpoint.party, "Roxanne's checkpoint did not resolve"
    levels = sorted(int(member.level) for member in checkpoint.party)
    assert levels == [12, 12, 15]
