"""GameProfile: what is known per game, verified against the ROMs when they are present (``roms/`` is git-ignored, so those tests skip without them)."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from modules.game_profile import (
    EMERALD,
    FIRERED,
    PROFILES,
    RUBY,
    SAPPHIRE,
    GameProfile,
    UnsupportedGameError,
    UnverifiedLayoutError,
    profile_for_game_code,
    profile_for_rom,
    require_campaign_profile,
)

ROMS = Path(__file__).resolve().parent.parent / "roms"
SYMBOLS = Path(__file__).resolve().parent.parent / "modules" / "data" / "symbols"
BASE = 0x08000000


def test_a_profile_is_found_by_the_roms_game_code_and_unknown_games_have_none():
    assert profile_for_game_code("BPE") is EMERALD and profile_for_game_code("bpe") is EMERALD
    assert profile_for_game_code("AXV") is RUBY and profile_for_game_code("AXP") is SAPPHIRE
    assert profile_for_game_code("BPEE") is EMERALD  # the full four-letter code works too
    assert (
        profile_for_game_code("XXX") is None
        and profile_for_game_code(None) is None
        and profile_for_game_code("") is None
    )
    assert profile_for_rom(SimpleNamespace(game_code="BPE")) is EMERALD


def test_every_game_code_belongs_to_exactly_one_profile():
    codes = [code for profile in PROFILES for code in profile.game_codes]
    assert len(codes) == len(set(codes))


def test_every_shipped_game_can_run_the_campaign_and_an_unknown_rom_fails_closed():
    """All five games reach the first badge (validated on one commit, runs 62-66), so none is gated; a ROM with no profile is still refused."""

    assert [profile.profile_id for profile in PROFILES if profile.campaign_supported] == [
        profile.profile_id for profile in PROFILES
    ]
    assert require_campaign_profile(SimpleNamespace(game_code="BPE")) is EMERALD
    assert require_campaign_profile(SimpleNamespace(game_code="AXV")) is RUBY
    with pytest.raises(UnsupportedGameError, match="no game profile"):
        require_campaign_profile(SimpleNamespace(game_code="ZZZ"))


def test_an_unverified_layout_raises_instead_of_guessing():
    assert (
        EMERALD.party_entry_size(0) == 8 and EMERALD.party_entry_size(1) == 16 and EMERALD.party_entry_size(3 | 4) == 16
    )  # only the low two bits count
    with pytest.raises(UnverifiedLayoutError):
        GameProfile("x", "X", "rse", frozenset({"XXX"}), "r", None, False).party_entry_size(0)
    assert FIRERED.party_entry_size(0) == 8 and FIRERED.party_entry_size(1) == 16  # read from the FireRed Rev 1 ROM
    assert SAPPHIRE.party_entry_size(0) == 8 and SAPPHIRE.party_entry_size(1) == 16  # read from the Sapphire Rev 0 ROM
    assert GameProfile("x", "X", "rse", frozenset({"XXX"}), "r", None, False).trainer_party_entry_sizes == (
        None,
        None,
        None,
        None,
    )


# -- against the ROMs ------------------------------------------------------------------------------------------------------------


def _rom(code: str, version: int):
    if not ROMS.is_dir():
        return None
    for path in sorted(ROMS.glob("*.gba")):
        with path.open("rb") as handle:
            header = handle.read(0xC0)
        if header[0xAC:0xAF].decode("ascii", "replace") == code and header[0xBC] == version:
            return path.read_bytes()
    return None


def _symbol(symbol_file: str, name: str):
    for line in (SYMBOLS / symbol_file).read_text(errors="replace").splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[3] == name:
            return int(parts[0], 16), int(parts[2], 16)
    raise AssertionError(f"{name} not in {symbol_file}")


def _u16(data, offset):
    return int.from_bytes(data[offset : offset + 2], "little")


def _u32(data, offset):
    return int.from_bytes(data[offset : offset + 4], "little")


def _table(rom, symbol_file):
    address, size = _symbol(symbol_file, "gTrainers")
    return rom[address - BASE : address - BASE + size]


def _clean(rom, pointer, count, entry_size):
    blob = rom[pointer - BASE : pointer - BASE + count * entry_size]
    if len(blob) != count * entry_size:
        return False
    return all(
        1 <= _u16(blob, i * entry_size + 2) <= 100 and 1 <= _u16(blob, i * entry_size + 4) <= 439 for i in range(count)
    )


GAMES = [
    pytest.param(EMERALD, "BPE", 0, "pokeemerald.sym", 855, id="emerald"),
    pytest.param(RUBY, "AXV", 2, "pokeruby_rev1.sym", 694, id="ruby-rev2"),
]


@pytest.mark.parametrize("profile, code, version, symbol_file, trainers", GAMES)
def test_the_profiles_party_layout_parses_every_trainer_in_the_rom_and_the_other_sizes_do_not(
    profile, code, version, symbol_file, trainers
):
    rom = _rom(code, version)
    if rom is None:
        pytest.skip(f"no {profile.display_name} ROM in roms/")
    table = _table(rom, symbol_file)
    assert len(table) % profile.trainer_record_size == 0 and len(table) // profile.trainer_record_size == trainers
    seen = {0: 0, 1: 0, 2: 0, 3: 0}
    wrong_somewhere = {flags: False for flags in seen}
    for index in range(trainers):
        record = table[index * 40 : (index + 1) * 40]
        flags, count, pointer = record[0] & 3, _u32(record, 32), _u32(record, 36)
        if count == 0 or count > 6 or not (BASE <= pointer < 0x0A000000):
            continue
        seen[flags] += 1
        assert _clean(
            rom, pointer, count, profile.party_entry_size(flags)
        ), f"{profile.display_name} trainer {index} (flags {flags}) does not parse"
        if flags == 1 and not _clean(rom, pointer, count, 14):
            wrong_somewhere[1] = True
    assert all(seen.values()), "the ROM should use all four party layouts"
    assert wrong_somewhere[1], "the 14-byte size the trainer catalog used for custom moves must fail for some trainer"


@pytest.mark.parametrize("profile, code, version, symbol_file, trainers", GAMES)
def test_the_gym_leader_class_is_what_the_rom_says_for_roxanne_and_norman(
    profile, code, version, symbol_file, trainers
):
    rom = _rom(code, version)
    if rom is None:
        pytest.skip(f"no {profile.display_name} ROM in roms/")
    table = _table(rom, symbol_file)
    assert [table[trainer * 40 + 1] for trainer in (265, 269)] == [profile.gym_leader_class_id] * 2


@pytest.mark.parametrize("profile, code, version, symbol_file, trainers", GAMES)
def test_the_trainer_catalog_in_strict_mode_reads_every_trainer_as_the_rom_lays_it_out(
    profile, code, version, symbol_file, trainers
):
    from modules.trainer_catalog import parse_trainer_catalog

    rom = _rom(code, version)
    if rom is None:
        pytest.skip(f"no {profile.display_name} ROM in roms/")
    table = _table(rom, symbol_file)
    reader = lambda address, size: rom[address - BASE : address - BASE + size]  # noqa: E731
    catalog = parse_trainer_catalog(table, party_reader=reader, entry_sizes=profile.trainer_party_entry_sizes)
    assert len(catalog) == trainers
    parsed = 0
    for index in range(trainers):
        record = table[index * 40 : (index + 1) * 40]
        count, pointer = _u32(record, 32), _u32(record, 36)
        if count == 0:
            assert catalog[index] is not None and catalog[index].party == ()
            continue
        size = profile.party_entry_size(record[0])
        blob = rom[pointer - BASE : pointer - BASE + count * size]
        expected = tuple((_u16(blob, i * size + 4), _u16(blob, i * size + 2)) for i in range(count))
        assert catalog[index] is not None, f"{profile.display_name} trainer {index} was rejected"
        assert tuple((p.species_index, p.level) for p in catalog[index].party) == expected
        parsed += 1
    assert parsed > 600


def test_chips_whole_custom_moves_party_is_read_as_the_rom_has_it():
    from modules.trainer_catalog import parse_trainer_catalog

    rom = _rom("BPE", 0)
    if rom is None:
        pytest.skip("no Emerald ROM in roms/")
    table = _table(rom, "pokeemerald.sym")
    catalog = parse_trainer_catalog(
        table,
        party_reader=lambda address, size: rom[address - BASE : address - BASE + size],
        entry_sizes=EMERALD.trainer_party_entry_sizes,
    )
    # The legacy 14-byte read gave this party's second Pokémon as species 246 at Level 201.
    party = catalog[45].party
    assert [(p.species_index, p.level) for p in party] == [(318, 27), (27, 27), (28, 27)]
    assert party[0].moves == (60, 120, 201, 246) and party[1].moves == (91, 163, 28, 40)


@pytest.mark.parametrize("profile, code, version, symbol_file, trainers", GAMES)
def test_adjacent_party_arrays_are_exactly_count_times_size_apart(profile, code, version, symbol_file, trainers):
    """The cross-check the strict catalog relies on: no gap and no overlap between consecutive party arrays in these ROMs."""

    rom = _rom(code, version)
    if rom is None:
        pytest.skip(f"no {profile.display_name} ROM in roms/")
    table = _table(rom, symbol_file)
    arrays = sorted(
        {
            (
                _u32(table[i * 40 : i * 40 + 40], 36),
                _u32(table[i * 40 : i * 40 + 40], 32) * profile.party_entry_size(table[i * 40]),
            )
            for i in range(trainers)
            if _u32(table[i * 40 : i * 40 + 40], 32)
        }
    )
    assert all(following - pointer == size for (pointer, size), (following, _) in zip(arrays, arrays[1:]))


# -- the campaign refuses a game it has no profile for ------------------------------------------------------------------------------


def test_campaign_profile_for_is_none_for_a_game_without_a_supported_campaign():
    from modules.game_profile import campaign_profile_for

    assert campaign_profile_for(SimpleNamespace(game_code="BPE")) is EMERALD
    assert campaign_profile_for(SimpleNamespace(game_code="AXV")) is RUBY  # shipped, first badge validated
    assert campaign_profile_for(SimpleNamespace(game_code="ZZZ")) is None
    assert campaign_profile_for(None) is None


def test_emerald_data_is_never_selected_for_a_rom_that_is_merely_rse():
    from modules.nuzlocke.campaign_reachability import _default_access_requirements
    from modules.modes import campaign as campaign_mode

    unknown = SimpleNamespace(
        game_code="ZZZ", is_rse=True, is_rs=True, is_emerald=False
    )  # RSE-shaped, but no profile (a hack, a bad dump)
    emerald = SimpleNamespace(game_code="BPE", is_rse=True, is_rs=False, is_emerald=True)
    from unittest.mock import patch

    with patch.object(campaign_mode, "context", SimpleNamespace(rom=unknown)):
        assert campaign_mode._emerald_campaign_data_applies() is False
    with patch.object(campaign_mode, "context", SimpleNamespace(rom=emerald)):
        assert campaign_mode._emerald_campaign_data_applies() is True
    with patch("modules.context.context", SimpleNamespace(rom=unknown)):
        assert _default_access_requirements() == ()
    with patch("modules.context.context", SimpleNamespace(rom=emerald)):
        assert len(_default_access_requirements()) > 0


def test_the_campaign_mode_refuses_to_run_without_a_supported_profile():
    from unittest.mock import patch

    from modules.modes import campaign as campaign_mode

    mode = campaign_mode.CampaignProgressionMode.__new__(campaign_mode.CampaignProgressionMode)
    with patch.object(campaign_mode, "context", SimpleNamespace(rom=SimpleNamespace(game_code="ZZZ"))):
        with pytest.raises(UnsupportedGameError, match="no game profile"):
            next(mode.run())
        assert campaign_mode.CampaignProgressionMode.is_selectable() is False
    with patch.object(campaign_mode, "context", SimpleNamespace(rom=SimpleNamespace(game_code="BPE"))):
        assert campaign_mode.CampaignProgressionMode.is_selectable() is True


def test_a_game_being_ported_runs_only_when_a_developer_opts_in(monkeypatch):
    """No shipped game is gated now, so the opt-in is exercised on a Ruby copy marked unsupported, as a future port would be."""

    import dataclasses

    from modules import game_profile
    from modules.game_profile import campaign_profile_for, experimental_profile_ids

    monkeypatch.setattr(
        game_profile,
        "PROFILES",
        tuple(dataclasses.replace(p, campaign_supported=False) if p is RUBY else p for p in PROFILES),
    )
    ruby = SimpleNamespace(game_code="AXV")
    monkeypatch.delenv("POKEBOT_EXPERIMENTAL_GAME_PROFILES", raising=False)
    assert experimental_profile_ids() == frozenset() and campaign_profile_for(ruby) is None
    with pytest.raises(UnsupportedGameError):
        require_campaign_profile(ruby)
    monkeypatch.setenv("POKEBOT_EXPERIMENTAL_GAME_PROFILES", "Ruby, ,sapphire")
    assert experimental_profile_ids() == frozenset({"ruby", "sapphire"})
    assert campaign_profile_for(ruby).profile_id == "ruby" and require_campaign_profile(ruby).profile_id == "ruby"
    assert campaign_profile_for(SimpleNamespace(game_code="AXE")) is None  # an unknown game is never opted in
