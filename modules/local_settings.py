"""Machine-specific paths, kept out of tracked files.

Nothing here is required: every setting has an environment variable and a portable default (a scratch directory under the system temp
directory). To pin a setting on one machine, copy ``local_settings.example.yml`` to ``local_settings.yml`` (gitignored) and edit it.

Order of precedence: environment variable, ``local_settings.yml``, default.
"""

from __future__ import annotations

import os
import tempfile
from functools import lru_cache
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LOCAL_SETTINGS_FILE = REPO_ROOT / "local_settings.yml"

# game -> (environment variable, scratch directory name). The pret trees are revision-specific source checkouts used only by source-analysis tests
# and tools; they are not needed to run the bot.
_PRET_TREES = {
    "emerald": ("POKEEMERALD_SOURCE", "pokeemerald_scan"),
    "firered": ("POKEFIRERED_SOURCE", "pokefirered_scan"),
    "ruby": ("POKERUBY_SOURCE", "pokeruby_scan"),
}


def _scratch_root() -> Path:
    # /tmp on POSIX (on macOS it resolves to /private/tmp, where the scan trees already live); the system temp directory elsewhere.
    return Path("/tmp") if os.name == "posix" else Path(tempfile.gettempdir())


@lru_cache(maxsize=1)
def _load_file() -> dict:
    if not LOCAL_SETTINGS_FILE.exists():
        return {}
    from ruamel.yaml import YAML

    data = YAML(typ="safe").load(LOCAL_SETTINGS_FILE.read_text(encoding="utf-8")) or {}
    return data if isinstance(data, dict) else {}


def clear_cache() -> None:
    _load_file.cache_clear()


def pret_source_tree(game: str) -> Path:
    """The pret decompilation checkout for ``game`` (``emerald``, ``firered`` or ``ruby``); it may not exist on this machine."""

    variable, directory = _PRET_TREES[game]
    configured = os.environ.get(variable) or (_load_file().get("pret_trees") or {}).get(game)
    return Path(configured).expanduser() if configured else _scratch_root() / directory


def supervised_run_root() -> Path:
    """Where supervised-run copies and their logs are written."""

    configured = os.environ.get("NUZBOT_SUPERVISED_ROOT") or _load_file().get("supervised_run_root")
    return Path(configured).expanduser() if configured else _scratch_root() / "nuzbot-supervised"
