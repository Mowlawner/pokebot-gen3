"""The game's Battle Scene option as a development switch (owner, 2026-11-30), and text speed set to fast where the campaign has no menu step for it.

Battle animations are about 30% of a battle's game time (measured: one gym fight took 2,182 frames with them and 1,510 without), and battles are
half of a run. For a livestream the owner wants them ON, so the default leaves the game's own setting alone; a development run can turn them off:

* ``battle.yml``: ``battle_scene_animations: false``, or
* the environment variable ``POKEBOT_BATTLE_ANIMATIONS=0`` (``tools/supervised_run.py --no-battle-animations`` sets it).

The option is one bit of the options block in save block 2 (``optionsBattleSceneOff``, bit 2 of byte 0x15 in Ruby, Sapphire and Emerald). The game
copies it into its battle flags when a battle STARTS, so it is applied from the overworld, which is always before the next battle. Nothing is written
while the setting already matches, and nothing is written at all when animations are wanted.
"""

from __future__ import annotations

import os

from modules.context import context

OPTIONS_BYTE_OFFSET = 0x15
BATTLE_SCENE_OFF_BIT = 0x04
CHECK_EVERY_CALLS = 120  # the campaign loop calls this every frame; the bit is looked at twice a second at most

_calls = 0


def animations_wanted() -> bool:
    """Whether battle animations should stay on: the environment overrides the ``battle.yml`` setting."""

    override = os.environ.get("POKEBOT_BATTLE_ANIMATIONS")
    if override is not None and override.strip() != "":
        return override.strip().lower() not in ("0", "off", "false", "no")
    try:
        return bool(context.config.battle.battle_scene_animations)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return True


def apply_battle_scene_preference(*, force: bool = False) -> bool:
    """Set the option bit to match the preference when they differ; returns whether a write was made. Never raises."""

    global _calls
    _calls += 1
    if not force and _calls % CHECK_EVERY_CALLS != 1:
        return False
    try:
        from modules.game_profile import profile_for_rom

        profile = profile_for_rom(context.rom)
        # Only a game whose option byte and bit were checked (Emerald, FireRed and LeafGreen, on the emulator); Ruby and Sapphire are believed to match but are not verified.
        if (
            animations_wanted()
            or profile is None
            or profile.battle_scene_option != (OPTIONS_BYTE_OFFSET, BATTLE_SCENE_OFF_BIT)
        ):
            return False
        from modules.memory import GameState, get_game_state, get_save_block, write_to_save_block

        if get_game_state() is not GameState.OVERWORLD:
            return False  # the save block is only known to be set up in the overworld
        current = get_save_block(2, offset=OPTIONS_BYTE_OFFSET, size=1)[0]
        if current & BATTLE_SCENE_OFF_BIT:
            return False
        return bool(write_to_save_block(bytes([current | BATTLE_SCENE_OFF_BIT]), num=2, offset=OPTIONS_BYTE_OFFSET))
    except Exception:  # a convenience switch must never reach the run
        return False


_text_speed_calls = 0


def apply_text_speed_preference(*, force: bool = False) -> bool:
    """Set the text speed to FAST from the overworld, for a game whose profile says the bot writes it; returns whether a write was made. Never raises.

    FireRed and LeafGreen show their options only from the Start menu, so unlike Emerald's opening there is no earlier menu step to do it in; the campaign writes the three
    ``optionsTextSpeed`` bits the same way it writes the Battle Scene bit (the game reads the option each time it prints text, so it takes effect at once). Only those bits
    change: the rest of the byte (window frame) is kept. Nothing is written while the speed is already fast, or outside the overworld.
    """

    global _text_speed_calls
    _text_speed_calls += 1
    if not force and _text_speed_calls % CHECK_EVERY_CALLS != 1:
        return False
    try:
        from modules.game_profile import profile_for_rom

        profile = profile_for_rom(context.rom)
        if profile is None or profile.text_speed_option is None:
            return False
        offset, mask, fast = profile.text_speed_option
        from modules.memory import GameState, get_game_state, get_save_block, write_to_save_block

        if get_game_state() is not GameState.OVERWORLD:
            return False
        current = get_save_block(2, offset=offset, size=1)[0]
        if current & mask == fast:
            return False
        return bool(write_to_save_block(bytes([(current & ~mask & 0xFF) | fast]), num=2, offset=offset))
    except Exception:  # a convenience switch must never reach the run
        return False
