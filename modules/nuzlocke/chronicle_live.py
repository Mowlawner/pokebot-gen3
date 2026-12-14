"""Live wiring for the chronicle: the trainer and attack readers, and attaching the recorder to the Nuzlocke runtime.

Kept apart from ``chronicle.py`` so the recorder stays pure and testable. Every reader returns ``None`` instead of raising: a missing symbol or an
unreadable frame costs one chronicle detail, never the run.
"""

from __future__ import annotations

from pathlib import Path

from .chronicle import ChronicleRecorder, ChronicleStore

CHRONICLE_FILE = "chronicle.jsonl"


# Class names (as the ROM spells them, upper-cased) whose battles are set pieces. Names, not ids: every game numbers its trainer classes differently.
_BOSS_CLASS_NAMES = frozenset(
    {"GYM LEADER", "LEADER", "ELITE FOUR", "CHAMPION", "AQUA LEADER", "MAGMA LEADER", "RIVAL"}
)
_CLASS_NAME_SIZE = 13  # ``gTrainerClassNames[][13]`` in every game
_class_names: dict = {}


def rom_trainer_class_name(class_id) -> str | None:
    """The ROM's own name for a trainer class (``GYM LEADER``), read from ``gTrainerClassNames``; ``None`` when it cannot be read."""

    try:
        from modules.context import context
        from modules.game import decode_string
        from modules.memory import read_symbol

        key = getattr(getattr(context, "rom", None), "id", None)
        table = _class_names.get(key)
        if table is None:
            table = read_symbol("gTrainerClassNames")
            _class_names[key] = table
        entry = table[int(class_id) * _CLASS_NAME_SIZE : (int(class_id) + 1) * _CLASS_NAME_SIZE]
        if len(entry) < _CLASS_NAME_SIZE:
            return None
        return decode_string(entry).strip() or None
    except Exception:
        return None


def trainer_class_facts(class_id, profile=None) -> tuple[str | None, bool]:
    """``(label, is_boss)`` for a trainer class from the ROM's class names and the game profile, not from Emerald's numbering."""

    name = rom_trainer_class_name(class_id) if class_id is not None else None
    boss = bool(name and name.upper() in _BOSS_CLASS_NAMES)
    if profile is not None and class_id is not None:
        if class_id == profile.gym_leader_class_id:
            boss, name = True, name or "Gym Leader"
        if class_id in profile.rival_class_ids:
            boss, name = True, "Rival"
    return (name.title() if name and name.isupper() else name), boss


def live_trainer_lookup() -> dict | None:
    """The active trainer: name, class, whether it is a boss, and its roster, read from the ROM's trainer table."""

    try:
        from modules.trainer_checkpoints import _trainer_checkpoint_for_live_battle

        checkpoint = _trainer_checkpoint_for_live_battle()
        if checkpoint is None:
            return None
        class_id = getattr(checkpoint, "trainer_class", None)
        try:
            from modules.context import context
            from modules.game_profile import profile_for_rom

            profile = profile_for_rom(getattr(context, "rom", None))
        except Exception:
            profile = None
        label, is_boss = trainer_class_facts(class_id, profile)
        return {
            "name": checkpoint.display_name,
            "trainer_id": getattr(checkpoint, "rom_trainer_id", None),
            "class_id": class_id,
            "class_name": label,
            "is_boss": is_boss,
            "roster": [{"species": member.species, "level": member.level} for member in checkpoint.party],
        }
    except Exception:
        return None


def live_battle_probe() -> dict | None:
    """The ROM's view of the last attack: who hit whom with what, whether it was a critical hit, every battler's level and its temporary statuses.

    ``gCritMultiplier`` is 2 from a critical hit's damage calculation until the next damaging attack's, so the recorder only trusts it on the
    frame a battler's HP actually drops, for the battler the ROM names as the target.
    """

    try:
        from modules.battle_state import get_battle_state
        from modules.memory import read_symbol, unpack_uint16
        from modules.pokemon import get_move_by_index

        critical = read_symbol("gCritMultiplier", size=1)[0] == 2
        attacker = read_symbol("gBattlerAttacker", size=1)[0]
        target = read_symbol("gBattlerTarget", size=1)[0]
        try:
            move = get_move_by_index(unpack_uint16(read_symbol("gCurrentMove", size=2))).name
        except Exception:
            move = None
        battlers = list(enumerate(get_battle_state().battling_pokemon))
        levels = {slot: mon.level for slot, mon in battlers}
        temporary = {}
        for slot, mon in battlers:
            try:
                temporary[slot] = [status.name for status in mon.status_temporary]
            except Exception:  # one unreadable battler costs only its temporary statuses
                continue
        return {
            "critical": critical,
            "attacker": attacker,
            "target": target,
            "move": move,
            "levels": levels,
            "temporary": temporary,
        }
    except Exception:
        return None


def live_wallet_probe() -> int | None:
    """The player's money, or ``None`` when the read is not a possible amount."""

    try:
        from modules.player import get_player

        return get_player().valid_money
    except Exception:
        return None


def attach_chronicle(runtime, profile_path: Path | str) -> ChronicleRecorder | None:
    """Create the profile's chronicle and register it with ``runtime``. Returns the recorder, or ``None`` if it could not be set up."""

    try:
        store = ChronicleStore(Path(profile_path) / CHRONICLE_FILE)
        recorder = ChronicleRecorder(
            store, trainer_lookup=live_trainer_lookup, battle_probe=live_battle_probe, wallet_probe=live_wallet_probe
        )
        runtime.add_frame_observer(recorder)
        return recorder
    except Exception:
        return None
