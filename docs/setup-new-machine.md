# Moving work to a new machine

This is a checklist for continuing work (currently on `perf/frame-hitches`) on another machine. `SETUP.md` covers the general clone, Python and macOS mgba steps. This page lists everything git does *not* carry and the commands that show the machine is ready.

## 1. Clone, branch, Python

```
git clone https://github.com/Mowlawner/pokebot-gen3.git
cd pokebot-gen3
git checkout perf/frame-hitches
python3.12 -m venv .venv && source .venv/bin/activate      # 3.11-3.13 work; this branch is developed on 3.12
pip install -r requirements-dev.txt
python pokebot.py --help                                    # first run installs the app dependencies and libmgba-py into mgba/
```

On Apple Silicon, if `import mgba.core` fails with `Library not loaded`, relink `mgba/` as described at the end of `SETUP.md` §5. You have to redo this whenever `mgba/` is downloaded again.

## 2. ROMs: `roms/` (gitignored)

Keep the file names below. A profile's `metadata.yml` records the ROM file name, so these names match the profiles and the archive. These are the ROMs on the laptop.

| ROM | File in `roms/` | Needed by |
| --- | --- | --- |
| FireRed (USA, Europe) Rev 1 | `Pokemon - FireRed Version (USA, Europe) (Rev 1).gba` | perf states, frame bench, most FRLG emulator tests |
| LeafGreen (USA, Europe) Rev 1 | `Pokemon - LeafGreen Version (USA, Europe) (Rev 1).gba` | LeafGreen emulator tests |
| Emerald (U) | `Pokemon - Emerald Version (U).gba` | Emerald emulator tests |
| Ruby (USA, Europe) Rev 2 | `Pokemon - Ruby Version (USA, Europe) (Rev 2).gba` | Ruby emulator tests |
| Sapphire (USA, Europe) Rev 2 | `Pokemon - Sapphire Version (USA, Europe) (Rev 2).gba` | Sapphire emulator tests |

Only FireRed Rev 1 is needed for the perf work. The unit tier needs no ROM; the emulator tier was last run green with all five present.

## 3. Gitignored config and profiles

- **`profiles/*.yml`:** the bot's global config. Missing files fall back to the defaults in `modules/config/templates/`. The only file that differs from its template on the laptop is `profiles/start_game.yml`, which sets `starter: Random`. Copy it over, or set the starter from the menu.
- **`profiles/perf_firered/metadata.yml`:** the source profile for the frame bench and the async/sync equivalence test. It only names the ROM (FireRed BPR, Rev 1, language E). It is included in the perf-state archive. Put it at that path.
- **Other profiles** (`_probe_*`, `smoke_firered`, `supervised_*`, `perf_resume_forest`) are machine-local. Tests that need `_probe_firered` or `_probe_ruby` skip without them. Copy a profile directory only if you want to continue that save, and keep its Nuzlocke sidecar with it.
- **`local_settings.yml`:** optional machine paths. Copy `local_settings.example.yml` and adjust it. Environment variables win over this file.
- **`.last-update-check`:** the updater writes this to the repo root after its first run. A checkout or worktree without it asks "Download now?" on start, which fails in a headless run (EOFError). Start the bot once interactively, or copy the file into extra worktrees.
- **`docs/audits/`:** gitignored. Audit notes stay on the machine that wrote them.

## 4. pret source trees (optional)

The source-analysis tests read revision-specific pret decompilations and skip when they are absent. Leaving them out costs only those skips.

```
git clone https://github.com/pret/pokeemerald ~/src/pokeemerald && git -C ~/src/pokeemerald checkout 9103e529
git clone https://github.com/pret/pokefirered ~/src/pokefirered
git clone https://github.com/pret/pokeruby    ~/src/pokeruby
```

Then point the tests at them in `local_settings.yml` (`pret_trees: {emerald: ..., firered: ..., ruby: ...}`) or with `POKEEMERALD_SOURCE`, `POKEFIRERED_SOURCE` and `POKERUBY_SOURCE`. The defaults are under `/tmp`, which macOS may empty.

## 5. Perf states (`POKEBOT_PERF_STATES`)

The six FireRed perf states (`.ss1` + Nuzlocke sidecar + provenance) travel as an archive, never through git. Unpack it and follow its README:

```
tar xzf nuzbot-perf-states-YYYY-MM-DD.tar.gz
mkdir -p ~/nuzbot-supervised profiles/perf_firered
cp -R nuzbot-perf-states/perf_states ~/nuzbot-supervised/
cp nuzbot-perf-states/perf_firered/metadata.yml profiles/perf_firered/
```

`tests/test_planning_async_equivalence.py` reads `POKEBOT_PERF_STATES`, which defaults to `~/nuzbot-supervised/perf_states`, and skips when the directory is missing. Set `supervised_run_root: ~/nuzbot-supervised` in `local_settings.yml` (or `NUZBOT_SUPERVISED_ROOT`) so supervised runs write there too.

## 6. Run both test tiers

```
python -m pytest tests -q                       # unit tier, no ROM needed
python -m pytest tests -q --run-emulator        # unit + emulator tier, needs the ROMs; about 6 min of it is the equivalence test
python -m pytest -q -m unit                     # what CI runs
black --line-length 120 --check .               # what CI's lint job runs
```

On the laptop (2026-12-11, `fa8430c7`), the unit tier gave 4,733 passed. The full run gave 4,808 passed and 56 skipped, all of them environment skips (missing pret trees and machine-local profiles). Any failure on a fresh machine means a real problem. A higher skip count usually means a missing ROM, profile or `POKEBOT_PERF_STATES`. Run with `-ra` to see the skip reasons.

## 7. Frame bench

```
S=${POKEBOT_PERF_STATES:-~/nuzbot-supervised/perf_states}
python tools/frame_bench.py run $S/*.ss1 --source-profile perf_firered \
    --frames 6600 --warmup 600 --repeats 3 --out /tmp/bench.json --label baseline
python tools/frame_bench.py compare /tmp/before.json /tmp/bench.json
```

- The bench writes throwaway profiles named `profiles/_bench_<state>` and removes them when it finishes.
- `--attribute` shows what slow frames were doing, but it costs frame time itself. Don't compare its timings with runs made without it.
- Planning modes: async is the default. `POKEBOT_SYNC_PLANNING_ROUTES=1` selects the synchronous path that tests and replays use. `POKEBOT_BACKGROUND_WARM=0` turns off the background warmer.
- Timings depend on the machine, so compare only runs made on the same machine. Re-measure a baseline on the new machine before comparing against the laptop's numbers. To get a baseline for older code, run the bench from a `git worktree` of that commit, with `mgba/` and `roms/` symlinked in and `.last-update-check` copied.

## 8. Branch rules

- Push feature branches freely, but don't open PRs unasked.
- Never commit `.ss1` files.
- Don't merge, push to or force-push `main`.
- While a validation is running on `audit-fixes-2026-12-09` (freeze `570f6b15`), leave that branch alone.
