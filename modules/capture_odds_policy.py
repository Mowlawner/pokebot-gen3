"""How good a capture the party must be able to make before an area's first encounter is attempted (``capture_min_odds``).

Readiness calls a species carried when the lead is inside the faint bound AND captures with at least this probability (``capture_coverage``). The setting is
a number from 0.5 to 0.99, or one of two words that make the bot draw the number itself:

* ``run``: one draw when the run starts, persisted in the profile (``capture_odds.json``), so a restart keeps it;
* ``encounter``: a new draw for each capture encounter. An encounter is an area's wild table, so the draw is made the first time that table is assessed and
  then kept (persisted too): readiness is evaluated many times per objective and must not change its mind between evaluations.

The draw is uniform over 0.5 to 0.99 at two decimals and comes from the operating system's random source. It is a policy parameter of the bot and has nothing
to do with the game's random number generator. Every draw is announced (``CAPTURE_ODDS_DRAWN``) so a run can be explained afterwards.

Pure apart from the optional file: no emulator access.
"""

from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path
from typing import Callable

MIN_ODDS = 0.5
MAX_ODDS = 0.99
RUN = "run"
ENCOUNTER = "encounter"
SENTINELS = (RUN, ENCOUNTER)
FILE_NAME = "capture_odds.json"


def validate_setting(value) -> float | str:
    """Return the setting if it is a number in range or a sentinel, else raise ``ValueError``."""

    if isinstance(value, str) and value.strip().lower() in SENTINELS:
        return value.strip().lower()
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not MIN_ODDS <= float(value) <= MAX_ODDS:
        raise ValueError(f"capture_min_odds must be a number from {MIN_ODDS} to {MAX_ODDS}, or one of {SENTINELS}")
    return float(value)


def table_scope(encounters) -> str:
    """A stable key for one area's wild table (species with their level range): one capture encounter."""

    rows = sorted(
        (
            str(getattr(getattr(entry, "species", None), "name", "?")),
            int(getattr(entry, "min_level", 0) or 0),
            int(getattr(entry, "max_level", 0) or 0),
        )
        for entry in encounters or ()
    )
    return hashlib.sha1(json.dumps(rows).encode()).hexdigest()[:12]


def draw(rng: random.Random | None = None) -> float:
    return round((rng or random.SystemRandom()).uniform(MIN_ODDS, MAX_ODDS), 2)


class OddsStore:
    """The persisted draws of one run: ``{"run": float | None, "encounters": {table key: float}}``. With no path it lives in memory only."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._data: dict = {"run": None, "encounters": {}}
        if path is not None and path.exists():
            try:
                loaded = json.loads(path.read_text())
                if isinstance(loaded, dict):
                    self._data["run"] = loaded.get("run")
                    self._data["encounters"] = dict(loaded.get("encounters") or {})
            except (OSError, ValueError):
                pass  # an unreadable file is a fresh run; the next draw rewrites it

    def _save(self) -> None:
        if self._path is None:
            return
        try:
            self._path.write_text(json.dumps(self._data, indent=1, sort_keys=True) + "\n")
        except OSError:
            pass  # not persisting is a loss of repeatability, never a failure of the run

    @staticmethod
    def _valid(value) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and MIN_ODDS <= float(value) <= MAX_ODDS

    def run_value(self, rng=None, announce: Callable[[str, float], None] | None = None) -> float:
        if not self._valid(self._data["run"]):
            self._data["run"] = draw(rng)
            self._save()
            if announce:
                announce("run", self._data["run"])
        return float(self._data["run"])

    def encounter_value(self, key: str, rng=None, announce: Callable[[str, float], None] | None = None) -> float:
        value = self._data["encounters"].get(key)
        if not self._valid(value):
            value = draw(rng)
            self._data["encounters"][key] = value
            self._save()
            if announce:
                announce(f"encounter {key}", value)
        return float(value)


def resolve(setting, encounters, store: OddsStore, rng=None, announce=None) -> float:
    """The capture odds to require for this area's table under ``setting``."""

    setting = validate_setting(setting)
    if setting == RUN:
        return store.run_value(rng, announce)
    if setting == ENCOUNTER:
        return store.encounter_value(table_scope(encounters), rng, announce)
    return float(setting)
