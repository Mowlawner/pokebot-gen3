# Nuzbot project brief (for a Claude that has never seen this repo)

Written 2026-12-09 at commit `cb6bc9ad` (later amended in status) from reading the code and docs. **[inferred]** marks anything not read directly from code or a doc.

## 1. Goal

- **What it is:** an autonomous Pokémon Gen 3 Nuzlocke bot, built on the PokéBot Gen3 shiny-hunting project (README, `PROJECT_PLAN.md`). Games: Ruby, Sapphire, Emerald, FireRed, LeafGreen. Emerald is the most mature; the other four are ports (`docs/ruby-sapphire-port-audit.md`, `docs/frlg-port-audit.md`). All five are `campaign_supported` (`modules/game_profile.py`); the `POKEBOT_EXPERIMENTAL_GAME_PROFILES` opt-in remains only for a future port.
- **Rules** (`modules/nuzlocke/rule_config.py`). On by default: `one_encounter_per_area` (first wild Pokémon per map), `fainting` (a faint is a death), `species_clause` (dupes clause, with a Wurmple-branch policy), `level_cap` (boss-derived), `whiteout_failure` (whiteout fails the run). Optional: `set_battle_style`.
  - Captures are nicknamed (behavior exists, not a configurable rule).
  - Gift Pokémon do not use up an area by default (`gift_encounter_policy`).
  - Over-cap members are benched in the PC, not dead (`modules/nuzlocke/benching.py`).
  - "No items in battle" is **not** a rule: the bot uses Potions and Antidotes in battle. Revive bans, shiny clause and others are listed as gaps in `docs/nuzlocke-rules-coverage.md`.
  - "Faint means release" is not what the code does as far as I read: deaths are recorded as identities in the rule state **[inferred: I found no release action]**.
- **Done, ultimately:** verified Hall of Fame on each game, resumable, restart-safe (`PROJECT_PLAN.md`, "Definition of done").
- **Done, now:** first badge on all five games from a fresh boot, on one frozen commit, then commit and push. The owner's protocol: any run failure means fix, freeze, restart all five. A timeout from losing the gym fight is a "miss", not a fail: just rerun.

## 2. Architecture

- **Language and emulator:** Python (3.12 in use; `requirements.py` allows 3.11–3.13). Emulator is mGBA through the `libmgba` Python bindings (`modules/libmgba.py`). **No Lua**: grepping for "lua" only hits "evaluate".
- **Control:** per-frame button bitmask (`input_map`, `set_inputs`, `press_button`, `run_single_frame`), save-state load (`load_save_state`). Runs can be unthrottled and headless (`-s 0 -hl -nv`).
- **Perception:** RAM reads by symbol name from the pret decomp `.sym` files in `modules/data/symbols/` (`modules/memory.py::read_symbol`). Pixel/screen capture exists in `libmgba.py` and the GUI/plugins, but I found none in the battle or Nuzlocke decision code **[inferred]**.
- **Main modules** (`modules/`; sizes in lines):
  - Campaign: `nuzlocke/campaign_controller.py` (7.2k), `campaign_objectives.py`, `emerald_campaign_registry.py`, `frlg_campaign_registry.py`, `emerald_capabilities.py` (5.8k, scripted per-scene executors), `frlg_scenes.py`.
  - Resources: `nuzlocke/resource_runtime.py` (8.5k: recovery, restock, preparation).
  - Rules and records: `nuzlocke/rules.py`, `chronicle.py` (the run's story log), `level_cap.py`, `benching.py`.
  - Movement: `navigation.py`, `world_navigation.py`, `overworld.py`, `agent_control.py` (final movement gate).
  - Battle: `battle_planner.py`, `battle_expectiminimax.py` (search), `battle_capture_planner.py`, `battle_action_selection.py` (executor), `battle_handler.py`, `battle_strategies/campaign.py`, `battle_strategies/nuzlocke_level_balancing.py`.
- **Tooling:** `tools/supervised_run.py` (runs a profile copy, watches, stops on stalls), `tools/replay_state.py` (re-plans from a captured stall state offline), `tools/derive_*.py` (generate gates, locked doors, scene battles from pret sources).
- **Design docs:** start with `docs/handoff-and-open-questions.md` (about 2,800 lines, dated, run-by-run) and `docs/campaign-dependency-graph-design.md`.

## 3. Game state reading

- **Party and enemy:** `gPlayerParty`, `gPlayerPartyCount`, `gEnemyParty` (`modules/pokemon_party.py`, `pokemon.py`), 100 bytes per Pokémon.
- **PC:** `gPokemonStorage` / `gPokemonStoragePtr` (`pokemon_storage.py`).
- **Battle:** `gBattleMons` (`battle_state.py`), the main callback via `gMain` (game state), `gTrainerBattleOpponent(_A)`.
- **Save data:** `gSaveBlock1/2`, through the pointer on Emerald (`memory.py::get_save_block`). Event flags and variables use tables in `modules/data/event_flags` and `event_vars`.
- **Maps, trainers, items:** map and object data from the ROM through `map_data.py`, `trainer_catalog.py`, derived JSON in `modules/data/`.
- **Verification:** symbol tables come from specific pret revisions per game (Emerald, Ruby, FireRed rev0/rev1, LeafGreen). Verification evidence is the test suite plus live runs; the Ruby/Sapphire and FRLG catalogs have verifier scripts (`tools/verify_*_catalogs.py`). How trustworthy each address is per game is **not systematically recorded [inferred]**.

## 4. Decision-making

- **Campaign:** a per-game objective registry resolved against live ROM facts (story scenes, mandatory fights, gym, captures, pickups). The design note says the registry is still linear and plans a dependency graph; step 1 (ceiling = next milestone) is done. Scripted: the opening, starter selection, per-scene dialogue and menu handlers (`emerald_capabilities.py`, `frlg_scenes.py`). Generic: gates, locked doors, scene battles and trainer hazards are derived from ROM/pret data.
- **Navigation:** A* over a ROM-derived world graph, with trainer sight-line avoidance as a safety boundary. A final gate in `agent_control.py` can still block a step.
- **Encounters and capture:** first-encounter-per-area logic, an encounter outlook (target species, coverage versus the next boss), a bounded capture planner (weaken, status, throw, flee) with a faint-risk bound that widens with coverage value (`capture_value.py`).
- **Battle:** expectiminimax over moves, switches and items, with a worst-case foe model when moves are unknown. It rejects plans judged to risk a death.
- **Team and healing:** over-cap members are benched; training is assigned per member. Healing is a critical (mandatory) or non-critical (on the way) recovery route to a Center (or the player's house), planned by `plan_route_recovery`.

## 5. Current status

- **Five-game first-badge validation, done on frozen commit `cb6bc9ad`** (the same code is now `ede5904a` after a commit-email rewrite): FireRed run 62, LeafGreen run 63, Emerald run 64, Ruby run 65 and Sapphire run 66 each beat the first gym leader and earned the badge. Sapphire lost its first attempt to the intro rival, the run reset by design, and the second attempt passed. Pushed to `origin/improved-leveling` (the later commit `ae4b0c19` removed the experimental opt-in for these games).
- **Tests:** 4,524 passed, 89 skipped (the emulator tier needs `--run-emulator`).
- **This session's failures, all fixed:** Brock win-text timeout, Route 1 learned-block loop, Route 104 gate stricter than planner, Petalburg Woods scene stall, a beaten trainer re-engaged, recovery search budget (non-critical), executor misreading a battler's status (Antidote), a recovery deadlock in the controller (Ruby run 61).
- **Known live bug (recording only):** the chronicle still records Wally's lent Zigzagoon and the starter's return as joins (seen in Emerald 60 and 64 and Ruby 65).
- **Known flaky tests:** a few timing-sensitive tests fail under load but pass alone.

## 6. Biggest open problems (ranked) and next steps

1. **Everything past the first badge is unbuilt and unvalidated** (registries stop there). Next: graph-based campaign (step 2 of the design note), then gym 2.
2. **Stall robustness.** Runs surface a new controller or planner stall roughly every few runs (two deadlocks this session). Next: keep supervised multi-game runs, replay captured states offline, add self-heal guards for impossible states.
3. **Parked battle and capture policy gaps:** fallback when no safe capture plan exists (KO versus heal-then-throw), item sacrifice on a projected loss, coverage-aware route choice, balls thrown at a full-HP target.
4. **Port parity:** Ruby, Sapphire, FireRed and LeafGreen are younger and lighter-tested than Emerald.
5. **Chronicle correctness** (Wally take-back).
6. **Repo health:** 2,601 commits ahead of `origin/main` (509 ahead of `origin/improved-leveling`); a few 5–8k-line modules; some tests need the pret scan tree under `/private/tmp` (a note says it gets purged by macOS).

## 7. Repo facts

- **Remote:** `https://github.com/Mowlawner/pokebot-gen3.git`. **Branch:** `improved-leveling`.
- **Tests:** `python3 -m pytest tests -q` (config in `pytest.ini`; markers `unit`, `emulator`, `e2e`; add `--run-emulator` for the emulator tier).
- **Run:** `python3 pokebot.py <profile> -m "Campaign Progression" -na -nt --no-save-state -s 0 -hl -nv`, or supervised: `python3 tools/supervised_run.py --profile diag_emerald_boot --minutes 150 --speed 0`.
- **Dependencies:** `requirements.py` (the canonical list, including libmgba 0.2.0) and `requirements-dev.txt` (pytest). ROMs go in `roms/`; `profiles/` holds saves. Both are gitignored and machine-local.
