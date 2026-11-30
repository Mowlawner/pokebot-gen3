"""Live wiring for the chronicle: the trainer and attack readers, and attaching the recorder to the Nuzlocke runtime.

Kept apart from ``chronicle.py`` so the recorder stays pure and testable. Every reader returns ``None`` instead of raising: a missing symbol or an
unreadable frame costs one chronicle detail, never the run.
"""

from __future__ import annotations

from pathlib import Path

from .chronicle import BOSS_TRAINER_CLASSES, ChronicleRecorder, ChronicleStore

CHRONICLE_FILE = "chronicle.jsonl"


def live_trainer_lookup() -> dict | None:
    """The active trainer: name, class, whether it is a boss, and its roster, read from the ROM's trainer table."""

    try:
        from modules.trainer_checkpoints import _trainer_checkpoint_for_live_battle

        checkpoint = _trainer_checkpoint_for_live_battle()
        if checkpoint is None:
            return None
        class_id = getattr(checkpoint, "trainer_class", None)
        return {
            "name": checkpoint.display_name,
            "trainer_id": getattr(checkpoint, "rom_trainer_id", None),
            "class_id": class_id,
            "class_name": BOSS_TRAINER_CLASSES.get(class_id),
            "is_boss": class_id in BOSS_TRAINER_CLASSES,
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
        return {"critical": critical, "attacker": attacker, "target": target, "move": move, "levels": levels, "temporary": temporary}
    except Exception:
        return None


def attach_chronicle(runtime, profile_path: Path | str) -> ChronicleRecorder | None:
    """Create the profile's chronicle and register it with ``runtime``. Returns the recorder, or ``None`` if it could not be set up."""

    try:
        store = ChronicleStore(Path(profile_path) / CHRONICLE_FILE)
        recorder = ChronicleRecorder(store, trainer_lookup=live_trainer_lookup, battle_probe=live_battle_probe)
        runtime.add_frame_observer(recorder)
        return recorder
    except Exception:
        return None
