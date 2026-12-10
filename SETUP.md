# Setting up a fresh clone

For moving the repo between machines. The upstream wiki (`wiki/pages/Getting Started.md`) covers the bot itself; this is the short path to a working checkout and a green test run.

## 1. Clone and branch

```
git clone https://github.com/Mowlawner/pokebot-gen3.git
cd pokebot-gen3
git checkout audit-fixes-2026-12-09      # or whichever feature branch you are continuing
```

## 2. Python and dependencies

- Python 3.11, 3.12 or 3.13 (3.13 recommended; the code is developed on 3.12).
- Create a virtual environment and install the application dependencies. They are canonical in `requirements.py` (it resolves platform-specific packages), so the simplest route is to start the bot once and let it install them and download `libmgba-py` into `mgba/`:

  ```
  python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
  pip install -r requirements-dev.txt                    # pytest
  python pokebot.py --help                               # installs missing modules and libmgba-py on first run
  ```
- macOS: `brew install mgba` (0.10.x). Linux: `libmgba0.10`, `python3-tk`, `portaudio19-dev` (see the wiki page).

## 3. ROMs and profiles (not in git)

- Put your legally obtained ROMs in `roms/` (gitignored). Supported: Ruby, Sapphire, Emerald, FireRed (rev 0 and 1), LeafGreen.
- Profiles, saves and logs live in `profiles/` (gitignored). Start `python pokebot.py` without a profile to create one from the menu, then run with `python pokebot.py <profile> -m "Campaign Progression" -s 0 -hl`.
- Profiles do not travel with git. Copy a profile directory between machines yourself if you want to continue a save; a stale save with a mismatched Nuzlocke sidecar gives misleading planner behaviour (see `AGENTS.md`).

## 4. Machine-specific settings

Nothing machine-specific is tracked. Optional overrides go in `local_settings.yml` (gitignored; copy `local_settings.example.yml`) or in environment variables, which win:

| Setting | Environment variable | Default |
| --- | --- | --- |
| pokeemerald checkout | `POKEEMERALD_SOURCE` | `/tmp/pokeemerald_scan` |
| pokefirered checkout | `POKEFIRERED_SOURCE` | `/tmp/pokefirered_scan` |
| pokeruby checkout | `POKERUBY_SOURCE` | `/tmp/pokeruby_scan` |
| supervised-run copies and logs | `NUZBOT_SUPERVISED_ROOT` | `/tmp/nuzbot-supervised` |

The pret checkouts are only needed by the source-analysis tests (they skip when absent). They are revision-specific; the pokeemerald tests were written against revision `9103e529`. The OS may empty `/tmp`, so pin a permanent path if you rely on them.

## 5. Running the tests

```
python -m pytest tests -q                  # unit and fixture tier; no ROM needed, about 75 s
python -m pytest tests -q --run-emulator   # also the emulator tier; needs ROMs in roms/
```

The default run skips about 90 emulator and source-tree tests. A fresh clone should show 0 failures; the skips are expected.

## 6. Formatting

CI runs `black --line-length 120 --check` (Black is pinned in `requirements-dev.txt`). Format before pushing, and enable the checked-in pre-push hook, which runs the same check:

```
pip install -r requirements-dev.txt
black --line-length 120 .
git config core.hooksPath .githooks
git config blame.ignoreRevsFile .git-blame-ignore-revs   # hides the one-off reformat commit from git blame
```

## 7. Working across machines

Feature branches can be pushed freely. Do not merge, force-push or touch `main` without checking first. Audit notes under `docs/audits/` are deliberately untracked (gitignored) and stay on the machine that wrote them.
