"""Roxanne's items and Nosepass's held item, read from the real Emerald ROM (skipped when the ROM is not in ``roms/``)."""

import re
from pathlib import Path

import pytest

from modules.game_profile import profile_for_game_code
from modules.trainer_catalog import parse_trainer_catalog

ROM = Path(__file__).resolve().parents[1] / "roms" / "Pokemon - Emerald Version (USA, Europe).gba"
SYMBOLS = Path(__file__).resolve().parents[1] / "modules" / "data" / "symbols" / "pokeemerald.sym"
POTION, ORAN_BERRY, NOSEPASS = 13, 139, 320


@pytest.mark.skipif(not ROM.exists(), reason="Emerald ROM not present")
def test_roxanne_carries_two_potions_and_her_nosepass_an_oran_berry():
    rom = ROM.read_bytes()
    match = re.search(r"^([0-9a-f]{8}) g ([0-9a-f]{8}) gTrainers$", SYMBOLS.read_text(), re.M)
    start, size = int(match.group(1), 16) - 0x08000000, int(match.group(2), 16)
    profile = profile_for_game_code("BPEE")
    catalog = parse_trainer_catalog(
        rom[start : start + size],
        party_reader=lambda address, length: rom[address - 0x08000000 : address - 0x08000000 + length],
        entry_sizes=profile.trainer_party_entry_sizes,
    )
    roxanne = catalog[265]
    assert roxanne.items == (POTION, POTION) and roxanne.ai_flags == 0x7
    nosepass = roxanne.party[2]
    assert (nosepass.species_index, nosepass.held_item_index) == (NOSEPASS, ORAN_BERRY)
