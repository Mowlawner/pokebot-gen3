"""Which native symbol means what in each game family (Ruby/Sapphire port, step 3).

The observation code identifies game states by the name of a ROM task or function (``Task_ShowStartMenu``, ``Task_BagMenu_HandleInput``). Those names are
pret's for Emerald, but Ruby and Sapphire have no name for the same function (the start menu task is ``sub_80712B4`` there) and FireRed names it
``Task_StartMenuHandleInput``. The same ``is_rs`` / ``is_emerald`` / else chain was repeated at every call site.

This module is the single place that says it. The LOGICAL name is the Emerald symbol (what the code has always called the thing); each table maps it to
the name in that family, or to ``None`` when that is not known. ``native_symbol`` returns a name only for a verified entry and raises
``UnverifiedSymbolError`` otherwise: an unknown alias is never replaced by another game's name (the fail-closed rule of ``game_profile``).

Entries here are only ones with evidence. Each carries its source, so a reviewer can tell upstream-tested knowledge from a guess. Sapphire shares Ruby's
table (the names are the same; only addresses differ). ``tools/symbol_inventory.py`` reports, for every logical name the observation code quotes, whether
each game's symbol table even contains a function of that name.

Pure data and one lookup: no emulator import at module level.
"""

from __future__ import annotations

from dataclasses import dataclass

from modules.game_profile import profile_for_rom


class UnverifiedSymbolError(RuntimeError):
    """No verified native symbol is known for this logical name in this game family."""


@dataclass(frozen=True, slots=True)
class SymbolAlias:
    name: str | None  # the symbol in this family's table; ``None``: not known
    evidence: str


_UPSTREAM = "used by the upstream bot's tested is_rs / is_frlg branch (modules/modes/util/items.py, higher_level_actions.py)"
_SAME = "same name in pret's decompilation of this game"


def _same(name: str) -> SymbolAlias:
    return SymbolAlias(name, _SAME)


# family -> logical (Emerald) name -> alias
TABLES: dict[str, dict[str, SymbolAlias]] = {
    "emerald": {
        # the Start menu's input task, the Bag menu's input task, and the item context menu's input task (not used by the Emerald flow)
        "Task_ShowStartMenu": _same("Task_ShowStartMenu"),
        "Task_BagMenu_HandleInput": _same("Task_BagMenu_HandleInput"),
        "Task_FieldItemContextMenuHandleInput": SymbolAlias(None, "the Emerald item-use flow does not wait on this task"),
    },
    "rs": {
        "Task_ShowStartMenu": SymbolAlias("sub_80712B4", _UPSTREAM),
        "Task_BagMenu_HandleInput": SymbolAlias("sub_80A50C8", _UPSTREAM),
        "Task_FieldItemContextMenuHandleInput": SymbolAlias("sub_80A5414", _UPSTREAM),
    },
    "frlg": {
        "Task_ShowStartMenu": SymbolAlias("Task_StartMenuHandleInput", _UPSTREAM),
        "Task_BagMenu_HandleInput": _same("Task_BagMenu_HandleInput"),
        "Task_FieldItemContextMenuHandleInput": _same("Task_FieldItemContextMenuHandleInput"),
    },
}

_FAMILY_OF_PROFILE = {"emerald": "emerald", "ruby": "rs", "sapphire": "rs", "firered": "frlg", "leafgreen": "frlg"}


def family_of(rom) -> str:
    """``"emerald"``, ``"rs"`` or ``"frlg"`` for a ROM: by its game code, and for a ROM object that has none by the legacy ``is_*`` flags."""

    profile = profile_for_rom(rom)
    if profile is not None:
        return _FAMILY_OF_PROFILE[profile.profile_id]
    if getattr(rom, "is_emerald", False):
        return "emerald"
    if getattr(rom, "is_rs", False):
        return "rs"
    if getattr(rom, "is_frlg", False):
        return "frlg"
    raise UnverifiedSymbolError(f"cannot tell which game family ROM code {getattr(rom, 'game_code', None)!r} belongs to")


def native_symbol(logical: str, rom=None) -> str:
    """The symbol that means ``logical`` in ``rom``'s game family (default: the loaded ROM); raises ``UnverifiedSymbolError`` when unknown."""

    if rom is None:
        from modules.context import context

        rom = context.rom
    family = family_of(rom)
    alias = TABLES.get(family, {}).get(logical)
    if alias is None or alias.name is None:
        raise UnverifiedSymbolError(f"{logical!r} has no verified symbol for game family {family!r}")
    return alias.name


__all__ = ["SymbolAlias", "TABLES", "UnverifiedSymbolError", "family_of", "native_symbol"]
