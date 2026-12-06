"""Whether to take an optional fight (``rival_route22_fight``: FireRed and LeafGreen's rival on Route 22, before the first gym).

The setting is ``always`` (fight), ``never`` (skip) or ``random``. With ``random`` the bot decides for itself, once, when the question is first asked, and the
answer is persisted in the profile (``optional_fights.json``) so a restart keeps it: an objective is evaluated many times and must not change its mind between
evaluations. The draw is a coin flip from the operating system's random source and has nothing to do with the game's random number generator. Every draw is
announced so a run can be explained afterwards.

Pure apart from the optional file: no emulator access.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Callable

ALWAYS = "always"
NEVER = "never"
RANDOM = "random"
SETTINGS = (ALWAYS, NEVER, RANDOM)
FILE_NAME = "optional_fights.json"


def validate_fight_setting(value) -> str:
    """Return the setting in its canonical lower-case form, or raise ``ValueError``."""

    if isinstance(value, str) and value.strip().lower() in SETTINGS:
        return value.strip().lower()
    raise ValueError(f"an optional-fight setting must be one of {SETTINGS}, not {value!r}")


class FightDecisions:
    """The persisted draws of one run: ``{fight key: bool}``. With no path it lives in memory only."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._data: dict[str, bool] = {}
        if path is not None and path.exists():
            try:
                loaded = json.loads(path.read_text())
                if isinstance(loaded, dict):
                    self._data = {str(key): value for key, value in loaded.items() if isinstance(value, bool)}
            except (OSError, ValueError):
                pass  # an unreadable file is a fresh run; the next draw rewrites it

    def _save(self) -> None:
        if self._path is None:
            return
        try:
            self._path.write_text(json.dumps(self._data, indent=1, sort_keys=True) + "\n")
        except OSError:
            pass  # not persisting loses repeatability, never the run

    def should_fight(
        self,
        key: str,
        setting,
        rng: random.Random | None = None,
        announce: Callable[[str, bool], None] | None = None,
    ) -> bool:
        setting = validate_fight_setting(setting)
        if setting == ALWAYS:
            return True
        if setting == NEVER:
            return False
        if key not in self._data:
            self._data[key] = (rng or random.SystemRandom()).random() < 0.5
            self._save()
            if announce:
                announce(key, self._data[key])
        return self._data[key]


def default_store(profile_path: Path | None) -> FightDecisions:
    return FightDecisions(profile_path / FILE_NAME if profile_path is not None else None)
