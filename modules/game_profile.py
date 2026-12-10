"""Per-game facts the campaign needs, in one place (Ruby/Sapphire port, step 1; see docs/ruby-sapphire-port-audit.md).

Only ``trainer_catalog`` imports this module so far (2026-12-01: its strict mode reads party entries by ``trainer_party_entry_sizes``); the rest of the campaign layer is
still to be wired in. It is deliberately pure
(dataclasses only, no emulator and no game modules) so it can be imported anywhere without side effects.

A profile states what is KNOWN about a game, and ``None`` means *not verified*. A consumer that needs a ``None`` must fail closed (raise), never guess:
the trainer catalog guessed a party layout and silently misread 51 Emerald and 49 Ruby trainers (see ``tests/test_game_profile.py``).

How each value was established (2026-12-01, from the ROMs in ``roms/`` and the repo's symbol tables):

* ``trainer_record_size``: ``gTrainers`` is a whole number of 40-byte records in both Emerald (855) and Ruby Rev 2 (694).
* ``trainer_party_entry_sizes``: for every trainer in the ROM with a party, entries parse cleanly (level 1-100, valid species) at 8 bytes for party flags 0 and 2
  and at 16 bytes for flags 1 and 3, in BOTH Emerald and Ruby. (The trainer catalog used 14 for flags 1, which is wrong for both.)
* ``gym_leader_class_id``: the trainer class byte of Roxanne and Norman (trainer ids 265 and 269): 32 in Emerald, 25 in Ruby.
* ``battle_scene_option``: Emerald and FireRed/LeafGreen, checked on the emulator (FireRed Rev 1 by leaving the game's own options menu with each choice changed and reading which bits moved);
  the same byte is believed to hold the bit in Ruby and Sapphire but that is not verified.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


class UnsupportedGameError(RuntimeError):
    """The campaign has no verified profile for this game."""


class UnverifiedLayoutError(RuntimeError):
    """A game fact was asked for that has not been verified for this game."""


@dataclass(frozen=True, slots=True)
class GameProfile:
    profile_id: str
    display_name: str
    family: str  # "rse" (Ruby, Sapphire, Emerald) or "frlg"
    game_codes: frozenset[str]  # the three-letter code of the ROM header (``BPE``, ``AXV``, ...)
    source_repo: str  # the pret decompilation the derived data comes from
    source_revision: str | None  # the pinned commit, ``None`` while not pinned
    campaign_supported: bool  # the campaign may run on this game (every shipped game reaches the first badge; a new port starts ``False`` until it does)
    trainer_record_size: int | None = None
    # Bytes per trainer party entry for the low two party-flag bits (0 default moves, 1 custom moves, 2 held item, 3 both); ``None``: not verified.
    trainer_party_entry_sizes: tuple[int | None, int | None, int | None, int | None] = (None, None, None, None)
    gym_leader_class_id: int | None = None
    # ``TRAINER_CLASS_*`` ids the rival's battles use. Emerald has a class of its own; in Ruby and Sapphire May, Brendan and Wally share ``POKEMON_TRAINER_3``
    # (no other trainer uses it, read from pret/pokeruby's trainers_en.h), so the class id identifies them.
    rival_class_ids: tuple[int, ...] = ()
    battle_scene_option: tuple[int, int] | None = (
        None  # (byte offset in save block 2, bit mask) of ``optionsBattleSceneOff``
    )
    # (byte offset in save block 2, mask, value for FAST) of ``optionsTextSpeed``, for a game whose text speed the bot writes from the overworld (``battle_scene_option``).
    # ``None`` where the campaign sets it through the options menu instead (Emerald, Ruby and Sapphire).
    text_speed_option: tuple[int, int, int] | None = None
    battle_style_option: tuple[int, int] | None = (
        None  # (byte offset, bit mask) of ``optionsBattleStyle`` (1 is Set), where it was checked
    )
    notes: str = ""

    def party_entry_size(self, party_flags: int) -> int:
        """Bytes per party entry for ``party_flags``; raises for a layout that is not verified (never a guess)."""

        size = self.trainer_party_entry_sizes[party_flags & 3]
        if size is None:
            raise UnverifiedLayoutError(
                f"{self.display_name}: the party entry size for flags {party_flags & 3} is not verified"
            )
        return size


EMERALD = GameProfile(
    profile_id="emerald",
    display_name="Pokémon Emerald",
    family="rse",
    game_codes=frozenset({"BPE"}),
    source_repo="pret/pokeemerald",
    source_revision="9103e529c2fbdd7add4a1ff3350c6c1f92112c42",
    campaign_supported=True,
    trainer_record_size=40,
    trainer_party_entry_sizes=(8, 16, 8, 16),
    gym_leader_class_id=32,
    rival_class_ids=(0x32,),
    battle_scene_option=(0x15, 0x04),
)

RUBY = GameProfile(
    profile_id="ruby",
    display_name="Pokémon Ruby",
    family="rse",
    game_codes=frozenset({"AXV"}),
    source_repo="pret/pokeruby",
    source_revision=None,
    campaign_supported=True,
    trainer_record_size=40,
    trainer_party_entry_sizes=(8, 16, 8, 16),
    gym_leader_class_id=25,
    rival_class_ids=(46,),
    notes="Verified on Ruby Rev 2 only. Roxanne is Geodude 14 and Nosepass 15; the gym trainers differ from Emerald's.",
)

SAPPHIRE = GameProfile(
    profile_id="sapphire",
    display_name="Pokémon Sapphire",
    family="rse",
    game_codes=frozenset({"AXP"}),
    source_repo="pret/pokeruby",
    source_revision=None,
    campaign_supported=True,
    trainer_record_size=40,
    trainer_party_entry_sizes=(8, 16, 8, 16),
    gym_leader_class_id=25,
    rival_class_ids=(46,),
    notes=(
        "Verified on Sapphire (USA) Rev 0 only (2026-12-06, read from the ROM): gTrainers is 694 records of 40 bytes, the strict party parse rejects none, "
        "Roxanne (trainer 265) and Norman (269) are class 25, Roxanne is Geodude 14 and Nosepass 15 with two Potions and AI flags 0x7; the same as Ruby Rev 2."
    ),
)

FIRERED = GameProfile(
    profile_id="firered",
    display_name="Pokémon FireRed",
    family="frlg",
    game_codes=frozenset({"BPR"}),
    source_repo="pret/pokefirered",
    source_revision=None,
    campaign_supported=True,
    trainer_record_size=40,
    trainer_party_entry_sizes=(8, 16, 8, 16),
    gym_leader_class_id=84,
    rival_class_ids=(81,),
    battle_scene_option=(0x15, 0x04),
    text_speed_option=(0x14, 0x07, 2),
    battle_style_option=(0x15, 0x02),
    notes=(
        "Verified on FireRed (USA, Europe) Rev 1 only (2026-12-06, read from the ROM): gTrainers is 743 records of 40 bytes, the strict party parse rejects none, "
        "gTrainerClassNames has 107 entries of 13 bytes (class 84 'LEADER', class 81 'RIVAL'); Brock (trainer 414) is class 84 with Geodude 12 and Onix 14, party flags 1, "
        "AI flags 0x7 and NO items (Roxanne has two Potions; Brock has none). FireRed Rev 0 is expected to match (no ROM on hand). Nothing else of the campaign is verified."
    ),
)

LEAFGREEN = GameProfile(
    profile_id="leafgreen",
    display_name="Pokémon LeafGreen",
    family="frlg",
    game_codes=frozenset({"BPG"}),
    source_repo="pret/pokefirered",
    source_revision=None,
    campaign_supported=True,
    trainer_record_size=40,
    trainer_party_entry_sizes=(8, 16, 8, 16),
    gym_leader_class_id=84,
    rival_class_ids=(81,),
    battle_scene_option=(0x15, 0x04),
    text_speed_option=(0x14, 0x07, 2),
    battle_style_option=(0x15, 0x02),
    notes=(
        "Verified on LeafGreen (USA) Rev 0 only (2026-12-06, read from the ROM): the same trainer table facts as FireRed Rev 1 (743 records of 40 bytes, no strict-parse "
        "rejections, class 84 'LEADER', class 81 'RIVAL', Brock 414 Geodude 12 and Onix 14 with no items). LeafGreen Rev 1 is expected to match (no ROM on hand). Nothing else of the campaign is verified."
    ),
)

PROFILES: tuple[GameProfile, ...] = (EMERALD, RUBY, SAPPHIRE, FIRERED, LEAFGREEN)


def profile_for_game_code(game_code: str | None) -> GameProfile | None:
    """The profile for a ROM header game code, or ``None`` for a game the project has no profile for."""

    if not game_code:
        return None
    code = str(game_code).upper()[:3]
    return next((profile for profile in PROFILES if code in profile.game_codes), None)


def profile_for_rom(rom) -> GameProfile | None:
    """The profile for a loaded ROM (anything with a ``game_code``)."""

    return profile_for_game_code(getattr(rom, "game_code", None))


def experimental_profile_ids() -> frozenset[str]:
    """Profile ids a developer has opted into with ``POKEBOT_EXPERIMENTAL_GAME_PROFILES`` (comma separated, for example ``ruby``).

    A game whose port has not yet reached the first badge is not ``campaign_supported`` (none today), so the campaign refuses it. The opt-in lets a developer run it anyway to find the next gap;
    it is never read from a config file, and nothing sets it by default.
    """

    return frozenset(
        item.strip().lower()
        for item in os.environ.get("POKEBOT_EXPERIMENTAL_GAME_PROFILES", "").split(",")
        if item.strip()
    )


def campaign_profile_for(rom) -> GameProfile | None:
    """The profile whose campaign data applies to ``rom``, or ``None`` (an unknown game or one the campaign does not support yet).

    The non-raising form of ``require_campaign_profile``: a caller that must choose Emerald data asks this instead of ``rom.is_rse``, which is
    also true for Ruby and Sapphire and would quietly apply Emerald's registry and Center catalog to them.
    """

    profile = profile_for_rom(rom)
    if profile is None:
        return None
    return profile if profile.campaign_supported or profile.profile_id in experimental_profile_ids() else None


def require_campaign_profile(rom) -> GameProfile:
    """The profile of a game the campaign can run on; raises ``UnsupportedGameError`` otherwise (the fail-closed rule)."""

    profile = profile_for_rom(rom)
    if profile is None:
        raise UnsupportedGameError(f"no game profile for ROM code {getattr(rom, 'game_code', None)!r}")
    if not profile.campaign_supported and profile.profile_id not in experimental_profile_ids():
        raise UnsupportedGameError(f"the campaign does not support {profile.display_name} yet")
    return profile
