# Handoff and open questions

Second checkpoint, written 2026-11-05 so work can move to another computer. It replaces
the first checkpoint (commit `9aca98a8`). Read this first, then `AGENTS.md`, then the
documents it links. Everything here is on branch `improved-leveling`.

## 0. Do this before you move

1. **Branch state.** When this was written the agent had not pushed (pushing is outward-facing). The owner
   has since pushed: `origin/improved-leveling` equals local `improved-leveling` (`916cccaf`, verified
   2026-11-05). Check with `git status -sb` and `git fetch` before relying on this.
2. **Never commit** anything under `profiles/`, `roms/`, or save states. They are gitignored and
   must stay machine-local.
3. **Machine-local leftovers on the Windows machine** (safe to delete, not deleted): five
   throwaway profiles `profiles/diag_live_20261105`, `diag_live2_...` to `diag_live5_...`, and the
   run logs, stack dumps, and edit scripts in `%LOCALAPPDATA%\Temp\nuzbot-diag\`. Delete them
   yourself, or ask the agent to; the findings that matter are written down in this document and
   in `campaign-progression-audit-followup.md`.

### Commits since the first checkpoint (oldest first)

| Commit | What it does |
| --- | --- |
| `638c19ef` | `NUZLOCKE_CAMPAIGN_FIELD_LEAD` is always on, once per distinct decision, and lists the whole party |
| `b70e4272` | Capture planner flees when no lead plan or safe switch fits the faint bound and escape is legal |
| `d5acc465` | Route-cut guard: a trainer is promoted to must-fight only if it has a ROM checkpoint **and** exact hazard geometry (`trainer_hazard_geometry_is_exact`, `modules/overworld.py`) |
| `5aba9a15` | Records the owner decisions (first checkpoint's open questions) |
| `25a19f87`, `df890d5b` | Windows console crash fix: redirected stdout/stderr are written as UTF-8 (`modules/console.py`) |
| `ba9b3a9f` | Stall dump is a Python watchdog thread, not `faulthandler` (`modules/stall_dump.py`) |
| `bcc65f35` | Capture rationale lists each bench member with HP and why it was eligible or rejected (`Bench:`) |
| `5897d074` | Capture switch check and faint table use each bench member's **own** incoming damage |
| `9f699c50` | Records the live-run findings |
| `14ca5f4b`, `a64051ff` | `CAMPAIGN_PREPARATION_NO_LINE`: explains, stage by stage, why preparation found nothing to train on |
| `6990521f`, `f9ea3c87` | `CAMPAIGN_CONTROLLER_STALLED`: reports a mounted capability with no visible progress (real time, 3 min) |

### Test status

On the Windows machine with the project `.venv`: **18 failed, 2289 passed, 39 skipped**. The first
checkpoint's baseline on the original machine was 2258 passed, 34 skipped, no failures. The 18
failures are identical with and without this checkpoint's changes (checked by stashing):

- **4 in `tests/test_nuzlocke_fixture_state.py`** need the gitignored fixture profile
  `profiles/test_begin_nuzlocke/`, which is not on the Windows machine. Environment, not a bug.
- **14** (7 in `CampaignObjectiveTests` in each of `tests/test_nuzlocke_campaign_objectives.py` and
  `tests/test_nuzlocke_campaign_controller.py`) fail only in the full suite and pass when their file
  runs alone (the objectives file alone: 90 passed). The cause is **not established**. First check:
  run the full suite on a machine that has the fixture profile. If they pass there, they are
  environmental; if not, find the earlier test that pollutes shared state.

## 1. Where things stand

The bot starts a fresh Emerald run and reliably gets through: the opening, the starter, the intro
rival on Route 103, captures on Routes 101 to 104, Mart and Center trips, Wally's tutorial, Route 104
past Cindy and Billy, the Petalburg Woods warp, and into Aqua Grunt preparation. It also won
Calvin (Route 102) and Lyle (an optional Woods trainer). **No live run has reached the grunt fight
or the first badge.** Preparation for the grunt fails in the Woods; section 2 is the evidence.

### Validated in live runs

macOS runs 1 to 9 are summarized in `campaign-progression-audit-followup.md`. Windows runs are named
W1 to W5 here to avoid clashing with those numbers.

| Area | Evidence |
| --- | --- |
| Route 103 training, intro rival, Route 104 corridor with no trainer exposure, Woods warp | macOS runs 2 to 9, Windows W4, W5 |
| Staged trainer-safe travel fallback for preparation | macOS runs 8, 9 |
| Capture planner, plan comparison | macOS run 9; W4, W5 |
| **Capture switch using the bench member's own damage** | W5: Poochyena 8 HP led, planner switched to Mudkip "Albert" 18/24 (worst hit 6), about 98% capture, 1.8% faint |
| **Capture flee** | W4: Wingull, lead at 5/13 HP, best plan 28% capture / 72% faint, ran away safely. W5: Taillow |
| `Bench:` rationale lines | W5 |
| Console UTF-8 fix | W4, W5 ran without `PYTHONUTF8`; no encoding errors |
| Python stall dump | W4 survived four dumps; W5 |
| `CAMPAIGN_PREPARATION_NO_LINE` | W5 (first form; see the caveat in section 2) |

### Implemented and unit-tested, **not yet validated live**

- Route-cut guard (`d5acc465`): it only matters when the safe search fails; no run exercised it.
- Readiness that accepts a horizon projection with small unresolved mass, and preparation that ends
  as soon as the party has a ready line (`CAMPAIGN_PREPARATION_READY`): no run reached it.
- Capture planner's risk-accepted fallback (when escape is not legal).
- Species Clause duplicate cap (`species_clause_max_duplicates_per_area`).
- The improved trainer-readiness explanation (`a64051ff`) and the time-based
  `CAMPAIGN_CONTROLLER_STALLED` (`f9ea3c87`): both written after the last run.
- Recovery from the Woods: it timed out on a 10 s search in macOS runs 2 and 3 and did not recur;
  the cause is unexplained.

## 2. The blocking problem: preparing for the Aqua Grunt in the Petalburg Woods

Evidence is from W4 and W5. Code is in `modules/nuzlocke/resource_runtime.py` unless noted.

1. **(Addressed 2026-11-05; unit-tested, not yet live.) Grass training is skipped once the area's first encounter
   counts as resolved.** See the decision under section 4 and `_preparation_goal_for_area`.
   `execute_campaign_preparation` passes `allow_wild=not _preparation_encounter_resolved(...)` to
   `_preparation_navigation_goal`, and that function only considers grass inside `if allow_wild:`.
   The docstring of `_preparation_encounter_resolved` says the opposite ("later wild battles remain
   legal training opportunities"). W5 logged: `grass: not used, the first encounter of this area is
   already resolved`. Note the Woods encounter was "resolved" without a Woods capture in the party.
2. **Every observed Woods trainer was rejected as "battle line is not proven safe".** That is
   `readiness.status != "ready"` in `trainer_preparation.select_trainer_source`. The W5 party was
   Poochyena Lv2, Mudkip Lv8 26/26, Wurmple Lv2, Lotad Lv4, target level 9, cap 15, with plenty of EXP
   headroom. The first `NO_LINE` record printed `win=0% catastrophic=0%` for each trainer, but that
   was **a display error**: `BattleReadiness.win_probability` is `None` when no search established the
   outcome, and `None` was shown as 0%. The record now gives each trainer's readiness status, reason,
   and the top party members' roster coverage and probabilities. **That fuller record has not been seen
   live.** To see it: run to the Woods and read `CAMPAIGN_PREPARATION_NO_LINE`.
   `assess_trainer_checkpoint` also skips, silently, any roster-versus-member pairing that raises; if every
   pairing is skipped the result looks like "no evidence". Whether that happens here is unknown.
3. **Preparation raises `BotModeError` and the controller retries forever.** The exception record is
   rate limited, so after the first two it is quiet. The party never changes and the readiness gate stays
   `PREPARE: TRAINER_BATTLE_UNREADY`. There is no backoff or escalation (first checkpoint's item 4).
4. **Silent wait on the scene trigger (W4).** After recovery the bot returned to the Woods with goal
   `ActivateTrigger devon_goods_researcher` under AVOID. That search always returns not found: the trigger
   is registered as a trainer hazard (`hazard_kind="trainer"` in `modules/trigger_bindings.py`), so
   `devon_goods_researcher:8` is in the AVOID hazard list while being the goal. Nothing is re-issued, the
   mounted capability waits, and the log stops. The idle watchdog did not cover it because it only counts
   steps with nothing mounted. `CAMPAIGN_CONTROLLER_STALLED` now reports this. The comment above
   `_objective_requires_trainer_battle` in `campaign_controller.py` says a generic `ActivateTrigger` is
   promoted to `EngageTrainer` by route-aware readiness; **that promotion did not happen** and was not
   investigated further. Under AVOID the bot never walked into an unprepared grunt fight.
5. **Lyle (W4).** The bot fought the optional Woods trainer Lyle (trainer 616, Wurmple) through an
   `EngageTrainer` goal, a "clearing trainer" training fight, and won. Whether this is intended under the
   AVOID rules is question 3 below.

## 3. Open questions (need the owner's decision)

1. **(Decided and implemented, see section 4.)** Wild grass training after the first encounter is resolved:
   trainers preferred, grass the fallback, in both the first stage and the continuation stage.
2. **Switch eligibility.** The capture planner only switches to a bench member who can survive two worst-case
   hits (a critical counts as one), applied before the exact calculation. In W5 a Lv8 Mudkip with 23/24 HP
   was rejected against a Taillow because 2 x 12 = 24 > 23, so a 13/13 Lv2 lead fled a capture. The exact
   faint probability for that switch is probably within the 3% bound. Options: keep the hard filter, or let
   the exact faint probability decide within the bound (the filter becomes a ranking hint).
3. **Optional trainer fights for training.** Run W4 engaged Lyle on purpose to gain XP. Confirm this is
   intended given `TrainerMode.AVOID` is a safety boundary, and under what conditions (proven-safe line only?).
4. **Does a fled first encounter use up the area?** After a flee the campaign re-selected
   `obtain_encounter:Route 102`, so the bot treats the area's encounter as still open. Confirm what your rules
   say. (The rules projection decides; the agent did not read `one_encounter_per_area`'s handling of flees.)
5. **Funding policy seeks trainers.** In W2 the bot, short of money for Poké Balls ($180 wallet), logged "restock plan
   is unaffordable; searching reachable undefeated trainers" to fund the restock. The agent did not read that code.
   Check it is consistent with the AVOID rules.
6. **Capture opportunity cost (future).** Weigh the wild Pokémon's value against the party member at risk, instead
   of fleeing whenever no plan is within the bound.
7. **`no_resets` (deferred).** Distinguish resuming from a save state from undoing progress. Sketch: start as a
   warning; on resume compare the game against the bot's own event history (a game behind the history was rewound).
8. **Defaults.** Capture faint bound 3% (`max_active_faint_probability`); readiness unresolved mass 2%
   (`_PRE_BATTLE_MAX_UNRESOLVED_PROBABILITY`). Confirm or tune.
9. **Experience spreading.** A weak preference for spreading XP so every member becomes ready sooner. Not
   implemented. `NUZLOCKE_CAMPAIGN_FIELD_LEAD` is now visible and lists the party, which is the evidence needed;
   W4 and W5 show Poochyena Lv2 staying the lead while a Lv8 to Lv9 member sits on the bench.

## 4. Decisions already made

- Every Nuzlocke rule beyond the two basic ones is optional and configurable, off by default. ROM hacks and
  randomizers are unsupported. See `nuzlocke-rules-coverage.md`.
- Species Clause duplicate cap: configurable, default unlimited.
- Preparation readiness is "a robust line exists", target level as a hint, level cap respected.
- **Route-cut rule (2026-11-05).** If a route runs any risk of meeting the trainer, prepare for that trainer; if a
  risk-free path exists, take it; a failed search is never proof. The AVOID search already uses the ROM's facing
  envelope and walk loops, so no separate "narrow" search was needed. The gap was promoting a trainer whose hazard
  area was partly a guess; now only an exact-geometry trainer with a ROM checkpoint is promoted.
- **Preparation after the area's first encounter is resolved (2026-11-05).** Prefer trainers as an experience source
  but do not lock to them: `_preparation_goal_for_area` tries trainers first and falls back to grass training when no
  trainer line is acceptable (wild battles stay training-only). While the encounter is still open, grass stays first.
  It logs `CAMPAIGN_PREPARATION_GRASS_FALLBACK` once per distinct trainer reason, and when neither works the error
  names both reasons. The continuation stage (after the first training loop) uses the same helper, and grass training
  stops and re-picks whenever the party grows (species, level, or max HP change), so a trainer that was not feasible
  earlier is chosen once the party can handle it; the cost is one trainer assessment per growth event, not per frame.
  Verified by unit tests; the macOS runs 8 and 9 trained in Woods grass after a capture, so the live state that
  triggers the first-stage failure (a resolved area when preparation starts) was seen only on Windows.
- **Funding trainer assessment (2026-11-06; live run 10 evidence).** Seeking a trainer for money stays the funding
  policy. Run 10 spent about 6 minutes (Petalburg Mart), about 10 (Oldale Mart) and 3+ (Route 102) in silent,
  main-thread readiness searches because every reachable candidate was assessed, and every candidate again after each
  attempt. Now: candidates are assessed in route-cost order and assessment stops at the first ready one or after 4
  fresh searches (`_MONEY_ASSESSMENTS_PER_PASS`); the rest are `not_assessed` and never selectable; attempted trainers
  are skipped on refresh; each search has a 20 s budget (`time_budget_seconds`; a spent budget gives UNKNOWN, never
  ready); results are cached by trainer plus party composition and the half-HP band (growth, a new member, a death or
  crossing half HP invalidates; a heal that does not cross it reuses); each assessment is logged in the normal log as
  `CAMPAIGN_MONEY_TRAINER_ASSESSED` with elapsed time or `cached`. The main readiness gate is unchanged. Not yet
  built and approved: a cheap damage-model pre-screen for funding only, and an encounter-table-aware grass training
  plan (the bot does not read the wild table today; Pursuit and other switch punishers are unmodeled). Not yet
  live-validated.
- **Roster-preparation spin (2026-11-06; live run 11).** The bot stood in the Petalburg Pokémon Center for ~30 minutes
  while `execute_trainer_roster_preparation` raised "no safe executable route to a PC" more than 1,000 times, with
  no backoff (65 background route searches also hit their 8 s budget). The exact cause was not recorded; either the
  route planner returns no route from inside a Center or its search timed out. Now: a player already at a PC skips the
  route to a Center (`CAMPAIGN_ROSTER_PREPARATION: already at a PC`); a failed route says why
  (`describe_pc_route_failure`: time budget, observation unavailable, no Center, unsafe, no executable route); after 3
  consecutive roster-preparation failures the controller sets roster preparation aside for 300 s
  (`CAMPAIGN_ROSTER_PREPARATION_SUPPRESSED`) and the ordinary preparation path runs. Skipping the route also skips the
  heal that normally happens on arrival; the next readiness pass covers it. Not yet live-validated.
- **Low-HP training grind (2026-11-06; live run 12 lost a run to it).** The lone Lv5 Torchic (19 HP) trained in Route 101
  grass from 19/19 down to 5/19 with no heal, then a Wingull ("Can't escape!") killed it. The inherited loop heals only when
  the lead "cannot battle", and its HP test is `hp_threshold` (default 20 %), so 5/19 (26 %) counted as fine. Now the campaign
  preparation loop heals when the lead cannot clear the map's worst wild hit (`modules/nuzlocke/wild_threat.py`: standard Gen 3
  wild moveset at the table's max level; floor = max(2 x ordinary hit, critical hit) + 1; the Torchic's floor on Route 101 is
  17). If even full HP is below the floor, healing cannot help, so the loop stops with `TrainingMapUnsafe` instead of cycling
  through the Center. **Not built:** choosing a different, safer training map in that case; today the controller's retry backoff
  takes over. Unit tested only.
- **Preparation ceiling and training-map choice (2026-11-06; owner direction).** (a) Preparation is finished (ceiling reached)
  only when every living member is at or above the ceiling (trainer top level + 1), not when any one is; a safe line
  (`ready_check`) still ends it earlier. The first round targets the trainer's top level (margin 0) and escalates by one only
  when no safe line was found. (b) `context.campaign_preparation_ceiling` (set for the duration of
  `execute_campaign_preparation`, cleared in a `finally`) makes lead selection treat members below it as the ones to train
  (`choose_training_lead` deficit rule, which already requires a safe matchup); outside preparation the same hint comes from
  the first uncleared mandatory checkpoint (`trainer_ceiling.py`, its ROM-resolved top level), so experience on the way to the
  rival already favors weaker members. Strong members are used when needed, not held back; the gym cap stays the hard limit.
  (c) When the lead cannot survive the planned map even at full HP, `training_maps.py` ranks nearby maps by the encounter
  tables (only maps the lead survives at full HP; then best expected EXP, then nearest) and preparation switches to the best
  of at most three (`CAMPAIGN_PREPARATION_MAP_SWITCH`, `CAMPAIGN_PREPARATION_NO_SAFER_MAP`). Trainer sight lines are judged by
  the AVOID route to that map, not by the ranking. Not yet live-validated. Not changed: the best-effort fight when no safe
  line exists (the expectiminimax planner already picks the best available line; not re-verified here).
- **A fled first encounter is burned (2026-11-06, owner decision).** Unless it was skipped as a Species Clause duplicate, a
  flee uses up the area's first encounter. The rules module already behaves this way (`FirstEncounterRule` resolves a
  `BattleEnded` with `RanAway` as lost); an earlier note here that the campaign re-selected the area was not confirmed
  in run 13, where Route 103 and Route 104 were each tried once and not revisited. Consequence: the party must be able
  to carry a capture before it starts. Live run 13 lost both areas to planner flees because the bench was hurt (Torchic
  12/23 and 8/25, Poochyena 6/18) and the Lv3 Wurmple lead has 15 HP. Now: (a) `capture_party_unsafe` (readiness reason
  `CAPTURE_PARTY_UNSAFE`) makes the party recover before an `obtain_encounter` objective unless some member already clears
  the planner's own bound (HP above twice its worst wild hit, a critical counting as the worst); it does not block when
  healing cannot help; (b) `choose_field_lead` picks the sturdiest eligible member (largest HP margin over that bound) as the
  lead for `obtain_encounter` objectives, instead of the training rule's weakest. Unit tested only.
- **Aqua Grunt hand-off reaches an unreachable goal (2026-11-06; live run 22).** The Woods training loop failed its start check
  ("no encounters can happen on this map"; cause still unknown) and `CAMPAIGN_TRAINER_PREPARATION_SETUP_FAILING` handed off after
  three identical failures. The hand-off worked as designed (`CONTINUE: TRAINER_PREPARATION_CEILING`, "exposing trainer"), but the
  goal that mounted was still the generic `ActivateTrigger devon_goods_researcher` under `TrainerMode.AVOID`
  (`forced_exposure_allowed=False`). `NavigationWorld._is_undesirable` treats every trainer trigger's hazard tiles as forbidden,
  including the trigger that is the goal, so the search returned `not found` (1,172 nodes, hazards `devon_goods_researcher:8`).
  Readiness then read `PREPARE` again and the loop repeated (16 repeats, 73 cancelled searches). This is the open item 4 of section 2:
  the promotion from `ActivateTrigger` to `EngageTrainer` that `_objective_requires_trainer_battle` describes only happens when
  route analysis supplies `evaluated.navigation_goal`; a story-scene trigger never gets one. The trigger's `affordance_id` and the
  checkpoint's `trainer_affordance_id` are both `devon_goods_researcher`, so `EngageTrainer("devon_goods_researcher")` would match
  the trainer-exposure loop. Not yet changed: it decides when forced exposure is authorized (AGENTS.md: explicit opt-in).
  Resolved (unit-tested, not live): the search no longer treats the goal's own trigger as a hazard
  (`NavigationWorld._goal_trigger_ids`; every other trainer stays forbidden), and a capability that owns a scripted trainer
  battle now rotates to the readiness-selected lead when the avatar comes within four tiles of the scene trigger's sight line, never once inside it (`CampaignController._capability_with_scene_lead`, best effort,
  logged as `CAMPAIGN_SCENE_LEAD`). Promotion to `EngageTrainer` was not needed and is still skipped for scripted battles
  (`_objective_owns_scripted_trainer_battle`).
  Also fixed the same day: `print_always` dropped bracketed text as Rich markup (the diagnostic suffix and `covering_level=[...]`).
- **Weak lead through the Woods, free hits, and heal trips (2026-11-07; live run 23).** Every Woods wild fight was a flee
  (`wild_flee`, intent `avoid`) and began with a switch: Rose (Lv2 Zigzagoon, 14 HP) led, escaped at roughly 50% per attempt, so
  the planner's line was `Switch(Ronald) -> opponent hit -> Run Away -> ESCAPED` (guaranteed escape, one free hit on Ronald, 7
  damage once). Rose led because `_capture_lead_candidate` required a positive margin (HP minus twice the worst conservative wild
  crit) and no member had one on the Woods table (Torchic: 23 HP vs a Lv6 Slakoth crit of 18, margin negative), so the
  training rule's weakest-member lead stayed in charge ("lowest-level eligible member below route encounter-level"). Fixed
  (unit-tested, not live): when nobody has a positive margin the member with the largest margin still leads. The planner's
  switch-to-flee choice is unchanged; it is correct when the current lead cannot escape reliably.
  Each lost Ronald HP then raised the exact faint risk of the heavy-weight Woods species (a fixture Torchic at 25 HP carries
  Wurmple at 3.5%, at 23 HP 6.0%, at 18 HP 14%; live full-HP figures were 0.4 to 1.9% against the 3% bound), so a 2 HP loss
  could push Wurmple over the bound, drop coverage by 10 points or more, and fire `CAPTURE_PARTY_UNSAFE`: three Petalburg round
  trips, and once a field item spent on 2 HP on Route 104. `CAMPAIGN_CAPTURE_READINESS` now also prints `at_current_hp=` so
  the species that flipped is visible. Not changed: whether a heal for a few HP is worth a trip or an item.
- **Observed blocks (2026-11-09; owner preference: observation-driven, few hard-coded rules).** `modules/nuzlocke/observed_blocks.py`
  learns closed map connections from outcomes, with no map, flag or script knowledge. `AgentControlLoop._note_script_interrupted_step`
  records a cached `MOVE` step that ends in a field script (battles excluded); the same step ending that way three times without the
  avatar leaving the map becomes a learned block on the goal's destination map (`OBSERVED_BLOCK` report) and the loop raises
  `NavigationBoundaryBlocked`, so callers fail over (the training-map switch loop already catches it) instead of repeating. Blocks
  are keyed to a snapshot of the known campaign facts; when it changes they are dropped and `CAMPAIGN_OBSERVED_BLOCK_LIFTED` names the
  facts that changed since, which is the observed explanation of what opened the way. `_campaign_can_reach_now` refuses a map whose
  route crosses a current learned block. Not done: choosing the lifting objective before it has ever been observed to lift (that
  needs either one observed lift to remember or reading the guard from the map's scripts), persisting learned blocks across runs,
  and using blocks in objective reachability beyond training-map selection. Unit-tested only.
  Correction recorded the same day: the Oldale west gate is already a reviewed access requirement
  (`route102:oldale_adventure_started`, requires `pokedex_received`, producer `GivePokedex`), so `assess_campaign_reachability`
  already refuses Route 102 and the Woods before the Pokédex; run 24 looped only because the training-map picker never consulted
  it. A learned block is now matched to the reviewed requirement for the map it leads into (`observed_blocks.explain_block`), and
  `CAMPAIGN_OBSERVED_BLOCK` prints the requirement, the unmet facts evaluated live, the producer script and the completing fact,
  or says the block is unexplained (a gap in the reviewed catalog). Making the lifter the next objective is still unwired: the
  explanation exposes the completing fact, but the objective selector does not take a priority hint, and for required story
  gates the dependency frontier already orders the lifter first.
- **Interrupted capture preparation was never resumed (2026-11-16; live run 29).** With the 90% bar the Woods readiness read 20%
  and `CAMPAIGN_CAPTURE_PREPARATION_MOUNTED` fired (training map Route 102, target Lv9). One wild encounter during the approach was
  fled ('avoid': the preparation target is only published once the navigator selects a grass tile, so encounters on the approach
  read as transit), the party was hurt, a recovery trip to the Pokémon Center replaced the loop, and `_mount_capture_preparation`
  had already recorded the objective as done at mount, so the bot never resumed training and went to the Woods at the same levels
  (James Lv2, Daniel Lv7, Aurea Lv3, Dawne Lv3); the Cascoon happened to be covered by James. Now a capture preparation may be
  remounted up to three times per objective (`campaign_capture_prep_attempts`, `_CAPTURE_PREPARATION_MAX_MOUNTS`); a skipped plan still
  retires the objective at once. Unit-tested only. Open: encounters on the approach to the training map are still fled.
- **Run 29 follow-up findings (2026-11-16).** (1) The Aqua Grunt fight began with a Lv2 Wurmple: readiness named Daniel as the
  best available lead but `lead=Daniel (party); roster=use_party_lead; coverage=0/1` carries no lead index, so the scene-lead wrapper
  did not run, and the field-lead policy kept the training rule's weakest member (`Campaign Field Lead: kept current lead`,
  candidate 0). `campaign_mandatory_battle_objective` (set by the controller for an objective that owns a mandatory battle) now
  makes `choose_field_lead` use the highest-level, largest-HP member once preparation is over (`_mandatory_battle_lead_candidate`).
  (2) The 13 MB log was not an exit-search storm: 84 identical background `analysis` route searches
  (`key=f142a21d1366`, worker `campaign_route`) were cancelled at the 8 s budget and resubmitted after a 1 s cooldown, about eleven
  minutes, while readiness reported "calculating" (the same wait as run 28's idle reports). Each consecutive timeout of one request
  now doubles its budget (8, 16, 32, 60 s) and its cooldown; at the third it logs `CAMPAIGN_ROUTE_ANALYSIS_GAVE_UP` and is reported as
  timed out, not pending, for 120 s so readiness proceeds with the analysis unknown. Why that analysis (Petalburg to Rustboro) needs
  over 8 s is not known. (3) The Petalburg Pokémon Center's unmatched two-door group is still unexplained; `CAMPAIGN_EXIT_GROUP_UNMATCHED`
  now prints the group plan's final action and the doors. (4) The preparation-target fix is not confirmed: the flees in run 29 were
  mostly transit (snapshots 'Settling navigation transition', 'Calculating recovery route'), by design. Unit-tested only.
  Owner direction the same day: the mandatory-battle lead is chosen by best odds, not highest level (a Mudkip starter can be bad against a
  Grass-type trainer): `_mandatory_battle_lead_candidate` takes the best-`rank` entry of `campaign_trainer_readiness.lead_assessments`
  (safe line, complete coverage, minimum win probability, lowest faint chance) among members still eligible, and falls back to the
  highest level and HP only when there is no assessment; the in-battle policy still earns experience in mandatory fights.
  The 'trainer battles with no outcome row' were a parsing artifact: `BATTLE_KIND` is logged once per opposing Pokémon (10 lines for 8
  trainer panels) and the outcome row follows the last. Added instrumentation for the remaining unknowns: `CAMPAIGN_WILD_BATTLE_INTENT`
  (per wild battle: source, intent, preparation target, ceiling, controller phase, loop mounted), `max_step_gap` on the stall records
  (a blocked controller step delays the watchdog: run 28 reported 438 s against a 180 s threshold), `CAMPAIGN_ROUTE_ANALYSIS_TIMEOUT`
  (budget, map, edge, candidates, owner) on each advisory-analysis timeout, and `CAMPAIGN_EXIT_GROUP_UNMATCHED`.
- **Capture coverage bar raised to 90% and made configurable (2026-11-09; owner request after the burned Woods encounter).** Run 28's
  Woods record read 80% against the 75% bar, so no capture preparation was mounted, and the Shroomish slice that the party could not
  carry arrived and was abandoned (burned). `capture_coverage_required_fraction` (`nuzlocke_rules.yml`, default 0.9, 0 to 1) is now read
  by `assess_capture_coverage` through `configured_required_fraction()` from the runtime's `CampaignRulesConfig`; a pure call without a
  runtime still defaults to 0.75. Below the bar the campaign trains (capture preparation) toward the next mandatory trainer's level;
  `covering_level` shows the cheapest members (William Lv2 would have covered Shroomish at Lv8). Effects to watch: more preparation
  before first encounters (the point: more of the roster trained), the pre-heal gate fires when coverage at the current HP is under
  the higher bar (still needs a member missing 25% HP), and an uncoverable table (Taillow needed Lv9 or more for most members) still
  hands off once the ceiling is reached (one capture preparation per objective). Unit-tested only.
- **Run 28 (2026-11-09; stopped at about 40 minutes): watchdog handoff worked once, then a money-trainer recursion storm.** The
  Woods first encounter was a Shroomish: the capture planner abandoned it (best carrier Shayne 16.3% faint; the readiness record had
  80% coverage against the 75% bar, and `covering_level` said William, a Lv2 Wurmple, would have covered it at Lv8), so the area's
  encounter is burned. In the Aqua Grunt preparation the new stall watchdog fired for the first time
  (`CAMPAIGN_TRAINER_PREPARATION_STALLED seconds=438 player=(Woods (9,34)) exp=496 source='watchdog'`) and handed off; the next
  objective, `restock_recovery_items`, then tried 19 money-trainer candidates from the Petalburg Pokémon Center, each failing with
  `RecursionError: maximum recursion depth exceeded` after about 960 identical `ReachWarp(Petalburg City)` searches in one frame (about
  17,000 searches, a 50 MB log, minutes of CPU). The recursion's origin is not found: the log has only the exception class.
  `_traceback_hint` now appends the innermost distinct `function:line` frames to the money-trainer failure, and a `RecursionError` now
  ends the candidate loop (it is in the navigation machinery, not the trainer), so the restock defers on this map after one attempt.
  Unit-tested only for the hint; the loop break is untested.
  Recursion found (2026-11-09, offline): `_observed_exit_goal`'s indirect-fallback branch (no locally ranked exit but indirect
  relevant transitions) re-calls itself with `fallback_transitions`; when those are every observed transition the recursive call
  recomputes the identical empty ranking and recurses until the interpreter limit, one exit-group search per level. Reproduced
  by `ExitSearchRecursionTests` (RecursionError without the guard, `None` with it). The branch now recurses only when the fallback
  is a strict subset, and `CAMPAIGN_EXIT_SEARCH_EXHAUSTED` records why candidates were rejected (`navigation_error`, `no_plan`,
  `no_matching_transition`, plus the first errors). Still unknown: why every candidate was rejected from the Petalburg Pokémon
  Center (the logged searches found a 4-action plan), so a money trainer on another map may still be unreachable from there; the
  new record names the reason on the next occurrence.
  Answered (2026-11-16, live run 29): `CAMPAIGN_EXIT_SEARCH_EXHAUSTED: map=Petalburg City, Pokémon Center (1F) (8, 4) player=(7, 4)
  rejected={'no_matching_transition': 1}`. The two-door group plan found a 4-action route, but no transition in the group matched
  its final action, so the exit was discarded; with no exit the controller stalled for 180 s at (7, 4) on
  `complete_rustboro_goods_stolen` and kept re-searching about every seventh frame (4,771 searches, a 13 MB log in 10 minutes;
  the recursion guard had turned run 28's crash into this quieter storm). Now a group whose plan cannot be matched is planned
  door by door (`ReachWarp` per transition) and the cheapest executable door is chosen; unit-tested only. Open: why the
  Petalburg Pokémon Center's group plan does not match (the same code worked at the Oldale and Littleroot Centers), and why
  `failed_exit_search` suppression did not stop the per-frame re-search.
- **Wild battles fled during training, and 3 to 7 minute preparation stalls (2026-11-09; live run 27).** On Route 102 about three of
  four wild encounters during preparation were classed `wild_flee` (intent `avoid`) and escaped with no EXP, interleaved with
  `wild_training` wins (Perry +31 and +40 EXP). The wild-battle intent reads `context.campaign_preparation_target`, which the preparation
  navigator publishes when it selects a concrete target; `CampaignController._publish_status_for_execution` cleared it at every
  status boundary, including each battle-end refresh, so encounters between a boundary and the next target selection read as
  transit. The `CAMPAIGN_CONTROLLER_STALLED` windows (406 s in the Woods, 238 s and 182 s on Route 102) were the same loop: the
  avatar stood on grass, every encounter fled, and neither position nor EXP changed. Fixed (unit-tested, not live): the target is
  kept while a preparation loop is mounted (`_execution_phase == "PREPARATION"` with a loop); the stall watchdog signature now
  includes total party EXP (`_sample_party_exp`), so training that earns experience is not a stall; and a mounted preparation with
  neither movement nor EXP for 180 s hands off to the battle plan (`CAMPAIGN_TRAINER_PREPARATION_STALLED ... source='watchdog'`)
  instead of waiting. Open: why the target is only republished at target selection (a mounted loop could publish it each step).
- **Gift encounter policy (2026-11-09; owner request).** Route 101's met location is shared by the starter and the wild first
  encounter. `gift_encounter_policy` (`exempt` default, or `met_location`) is configurable in `nuzlocke_rules.yml`. Under
  `met_location` an owned Pokémon that is not a recorded wild capture claims the area its met location names: `gift_claims.area_claim`
  compares the snapshot's `met_location` (the game's own `LOCATION_MAP` name) with the area's name read from the map header's
  region-map section id (`MapLocation.region_map_section_id`, the same id the game stamps on the Pokémon). The claim refuses
  `capture_eligibility_for` and also closes the `obtain_encounter` objective (`encounter_task`'s accessibility predicate), so a refused
  capture cannot leave an open objective to loop on; an unreadable met location is `unknown`, never open. Slow Start (the
  Pokédex-receipt boundary) stays fixed and should become configurable later. Open: Species Clause for a gift that duplicates a
  species (owner idea: keep it boxed and use it only if the earlier member of that species dies); unit-tested only.
- **Root cause of "no encounters can happen on this map" (2026-11-09; found from the run 26 diagnostic).** The new suffix printed
  `map=Route 101 (0, 16) surfable=True repel_level=0 ... table_land=12 table_surf=0 effective_land=3 effective_surf=0`. For
  Ruby/Sapphire/Emerald `MapLocation.is_surfable` was `bool(self._tile_behaviour & 2)`. `_tile_behaviour` had been changed to the raw
  metatile behavior (the old `sTileBitAttributes` flag word, whose bit 1 meant "surfable", was dropped), so `& 2` is true for Tall Grass
  (behavior 2) and every other behavior with bit 1 set. `CampaignPreparationLoopController.verify_on_start` (and the Pokémon Center
  loop) then took the surf branch, found no surf encounters, and raised, whenever the avatar stood on grass when the loop mounted:
  intermittent by position, which is why some runs trained on grass and the Petalburg Woods arrival at (9, 32) (grass) failed
  repeatedly in runs 21 to 23. `is_surfable` now tests the tile type against the water names (pond, deep, interior deep,
  Sootopolis, ocean, waterfall, currents); shallow water and puddles stay walkable. The "no encounters" retry loop and the Aqua
  Grunt preparation failure in runs 21 to 23 should not recur for this reason. Unit-tested only.
- **Training fights fled instead of fought (2026-11-09; live run 25, stopped at about 40 minutes).** Capture preparation on Route 102
  (target Lv9) spent its last ten minutes in 34 wild training battles that all ended `RanAway` with `EXP gained none`; the controller
  logged `CAMPAIGN_CONTROLLER_STALLED` twice (183 to 184 s). Each decision was the generic expectiminimax with intent 'training'
  selecting `Run Away` (`terminal_complete`, immediate p=100% escape) over fight lines that were `incomplete`/`HORIZON` (a Lotad whose
  Astonish does 1 to 2 damage, against a 17 HP lead), because a complete flee line outranks an incomplete fight line when the bench
  makes the search unable to finish (the known generic-search performance problem). Added `choose_training_fight` and
  `BattlePlanner._training_decision`: for a wild training battle, if the best plain attack finishes the target within ten turns with an
  exact lead faint probability within the 3% bound, that attack is taken (`evaluation_method='training_planner'`); otherwise the generic
  search decides, so a lead that cannot win safely still flees or switches. Unit-tested only. The run also showed the capture-readiness
  record, the pre-heal gate and `at_current_hp=` working live (Woods 65% coverage, no heal requested at 21/26).
- **Training-map switch into a story gate (2026-11-09; live run 24, stopped at about 11 minutes).** A solo Lv5 Torchic preparing for
  the intro rival could not survive Route 103 even at full HP (Wingull Water Gun critical 24 against 19 HP), so
  `CAMPAIGN_PREPARATION_MAP_SWITCH` chose Petalburg Woods (expected exp 45.5, route cost 50). The static ROM graph offered it, but
  Oldale's west exit is blocked until `FLAG_ADVENTURE_STARTED` (Pokédex) and Calvin on Route 102 was uncleared, so the staged travel
  stepped onto the Oldale (0, 10) edge, was pushed back to (1, 10) by the scripted guard (`non_overworld_interaction`), and repeated
  (about 90 searches with `actions=0`). `training_maps.nearby_encounter_maps` now takes a `reachable_check`, and
  `resource_runtime._campaign_can_reach_now` applies `assess_campaign_reachability` (fail closed on anything it cannot assess), so
  a map the campaign cannot execute a route to now is not offered. Open: staged travel to a training map still has no no-progress
  detection, so any other unreachable-but-offered map would loop the same way instead of failing over to the next option.
- **Pre-heal gate and in-battle heal plan (2026-11-07).** `capture_coverage.heal_is_worthwhile` now gates a heal before a
  first-encounter capture: coverage must rise by 10 points or more, coverage at the current HP must be below the required
  share, and some living member must be missing 25% or more of its HP; a 2 HP loss is left to the battle. The capture planner
  gained `evaluate_heal_plans`: after the lead and every switch have failed the faint bound, a plan that uses a healing item
  on the active member (the opponent acts against the healed HP during the item turn) is compared exactly; the weakest
  sufficient item is used, and a plan with no item still risk-accepts or flees. Order: lead, switch, heal, risk accepted.
  Unit-tested only: the item action reuses the existing `UseItem (item, party index)` shape that balls use, and has not been
  executed live.
- **Encounter stage blocked inside a Pokémon Center (2026-11-07; live run 23).** The stage reported `avoid_and_ignore_unreachable`
  for both exits of the Petalburg Pokémon Center although a direct warp search from the same tile succeeded; with no trainer
  evidence the blocked-retry backoff never changed and the controller idled (up to 25,800 steps). Added
  `CAMPAIGN_ENCOUNTER_STAGE_PROBE_FAILURE` (each probe's kind, entry, approach, status and error) and an escape: after three
  identical blocked retries with no trainer evidence the controller travels to the stage's next map under AVOID
  (`CAMPAIGN_ENCOUNTER_STAGE_ESCAPE`). The probe failure's cause is still unknown.
- **Controller stranded after a recovery search timeout (2026-11-06; live run 13).** After the Aqua Grunt fight the Torchic was at
  13/27, the recovery search from the Woods hit its 15 s budget, recovery had no executable stop (`mount_blocked`), and the
  controller then sat idle for the rest of the run (21 `CAMPAIGN_CONTROLLER_IDLE` reports, up to 69,000 steps). Mechanism:
  `refresh()` set `_refresh_required` for `recovery_stop_unavailable`, and the bookkeeping right after the refresh erased every
  request not on a short whitelist, so nothing ever re-evaluated. Fixed in two parts: (a) a refresh that asked to be refreshed
  again (or left recovery `RETRYABLE_UNAVAILABLE`) while nothing is mounted and the status is UNKNOWN now re-requests after 2 s
  (`CAMPAIGN_REFRESH_DEFERRED`), bounded, not per frame; (b) each consecutive recovery search timeout doubles the next budget
  (15, 30, 60, 120 s ceiling; `CAMPAIGN_RECOVERY_SEARCH_TIMEOUT`), and a completed search resets it. Caveat: I ran the full test
  suite while run 13 was live, so some of those searches may have been slowed by my own CPU load; the earlier 10 s timeouts in
  runs 2 and 3 were never explained either. Unit tested only.
- **Grass fallback lost to a one-frame check (2026-11-06; runs 13 and 14).** On arrival in the Woods the grass fallback raised
  "Currently, no encounters can happen on this map" from `verify_on_start`, once in each run, and the preparation was thrown away
  (the bot then fought the grunt without that training). Hypothesis, not confirmed: right after the warp the player avatar is
  unreadable, and `get_effective_encounter_rates_for_current_map` returns an empty table in that case. `_verify_training_loop_ready`
  now retries for up to 120 frames and still fails for a map that truly has none. Unit tested only.
- **Capture eligibility: the filter is not the binding constraint (2026-11-06; corrected after running the planner's own math).** Runs 13
  and 14 lost four first encounters (Route 103 and 104 in run 13; Route 104 and the Woods in run 14) to planner flees. The earlier
  proposal to replace the bench "survive two worst-case hits" filter with the exact faint probability would NOT have saved them: the
  exact faint probability of a whole capture sequence is usually higher than the filter implies. With ordinary hits of 4 to 6 and a
  critical of 12 (Shroomish-class), a lead needs about HP 26 to be even eligible, but its exact faint risk is still 8.8% there and
  12.2% at HP 24, against the 3% bound. With ordinary 2 to 4 and critical 8, HP 17 passes the filter but has 6.7% exact faint risk,
  and about HP 20 is needed to reach 2.7%. So the 3% bound itself is what rejects captures at this level range. Real options, all owner
  decisions: (a) a higher faint bound for a first encounter, since fleeing burns the area (opportunity-cost weighing); (b) baseline
  preparation that produces a good matchup and enough HP before the encounter (for example a Lv7 Zigzagoon against Shroomish),
  training on an already-consumed route or an unconsumed trainer; (c) accept the burn. The pre-capture heal and sturdiest-lead rule
  already built help only where a member clears the bound once healed.
- **Baseline capture preparation (2026-11-06, owner direction).** Some matchups are simply bad (Shroomish's Absorb against a Mudkip;
  Wingull against a Torchic), and a flee burns the area. `capture_coverage.py` rates each species in the objective map's wild table:
  can some member, at full HP, run a capture plan whose faint risk is within the planner's 3% bound? It reuses the planner's own
  math (`evaluate_capture_plans`) with the wild modeled at its table's top level, standard moveset, maximum IVs and a helpful nature;
  its Mudkip-versus-Shroomish figure (22.4%) matched the live planner's 21.9%. If less than 75% of the table (weighted by encounter
  rate) is coverable, readiness answers `PREPARE: CAPTURE_PARTY_UNPREPARED` (after healing, which comes first). The controller then
  mounts one preparation per objective (`_mount_capture_preparation`): train on the best other map from the encounter tables
  (`training_maps`), aiming at the next mandatory trainer's top level and ending early once coverage is reached. It is skipped, and
  the capture goes ahead, when everyone is already at that level, no trainer level is known, or no safe map exists (no
  overleveling past the trainer, and the early game is never blocked). Logged as `CAMPAIGN_CAPTURE_READINESS`,
  `CAMPAIGN_CAPTURE_PREPARATION_MOUNTED` and `CAMPAIGN_CAPTURE_PREPARATION_SKIPPED`. The 3% bound and the 75% threshold are
  unchanged defaults awaiting the owner's tuning. Unit tested only.
- **Exact faint risk replaces the two-hit bench filter, and the heal uses it too (2026-11-06; owner approved after live run 15).** Run 15's
  Route 104 Marill capture was abandoned although a full-HP 24 HP Treecko has a 0.0% exact faint risk against it: "survive two
  worst-case hits" (critical 12, so more than 24 HP) excluded it by one HP, and the party was not healed first because the old heal
  check used the same bar. Now (a) a bench member is eligible if it survives one worst-case hit (it takes a hit coming in), and the
  plans are then chosen by their exact faint probability within the unchanged 3% bound (`_eligible_switches`,
  `describe_switch_candidates`); (b) the pre-capture heal fires when healing raises the coverable share of the map's wild table by at
  least 10 points under the same exact math (`capture_coverage.healing_would_help`; `wild_threat.capture_party_unsafe` now delegates
  to it). Against Shroomish-class wilds the exact risk stays high, so those captures still need a matchup, which is what the baseline
  preparation is for. Also fixed: capture preparation offered a map with an encounter table but no walkable encounter tiles
  (`training_maps.has_encounter_tiles`). Unit tested only; the next live run should show Route 104 and the Woods.
- **Readiness assessments are cached for every caller (2026-11-06; live run 15).** Run 15 sat in the Woods for ~20 minutes with
  `CAMPAIGN_CONTROLLER_STALLED`: the main thread was re-running the trainer readiness search for each candidate every preparation round
  (`_preparation_navigation_goal` -> `assess_live_trainer_checkpoint`), the same cost problem as the funding stage. The cache now lives
  in `assess_live_trainer_checkpoint` itself (`_live_assessment_key`): keyed by trainer roster and each member's species, level, max HP,
  speed, stats, move names and whether it clears the required HP ratio; a heal that does not cross that band reuses the answer; a
  result cut short by a time budget is not kept. Caveat: a cached result's text can mention HP from when it was computed. Unit tested
  only.
- **Trainer re-selection livelock in preparation (2026-11-06; runs 15 and 16).** Both runs sat in the Woods after the Aqua Grunt fight
  re-planning the same 29-action `EngageTrainer` route (`trainer:Petalburg Woods (24, 11):9`, found each time, ~325 ms) from the same tile
  over 100 times with no movement and no battle (182 EngageTrainer log entries in 2,000 lines; `CAMPAIGN_CONTROLLER_STALLED`). The search
  is not slow; the loop is. After an `EngageTrainer` goal returned, both preparation loops (`_execute_campaign_preparation` first stage
  and continuation) `continue`d and re-selected, with no check that anything happened. Why the goal returned without a fight is not
  established (trace-only); the controller-idle stall at the same point in run 13 may be the same boundary. `_TrainerProgressGuard`
  now excludes a trainer after two engagements in a row that change nothing observable (player position, defeated-trainer count, party
  experience, party HP), logs `CAMPAIGN_PREPARATION_TRAINER_EXCLUDED`, and the exclusion is threaded through
  `_preparation_goal_for_area` / `_preparation_navigation_goal`. This breaks the loop; it does not explain it. Unit tested only.
- **Why pathfinding was slow, and why the engage goal returned without a fight (2026-11-06; runs 15 and 16, measured).** Run 16 logged
  2,285 searches totaling 659 s; 1,587 of them (511 s, 78%) were `EngageTrainer` searches repeated in the livelock. Cost per expanded
  node had a median of 0.36 ms (p90 0.44 ms) against 0.024 ms in the fast cases, which pointed at per-node work rather than the
  algorithm. Found: `NavigationWorld.neighbors()` rebuilt a set of every transition entry in the world on every call, so one node cost
  grew linearly with the world (micro-benchmark: 3 us with 5 transitions, 90 us with 2,000, 262 us with 5,000). The set is now built once in
  `__post_init__` (about 3 us regardless of size, up to ~90x on large worlds); a test fails if `neighbors` iterates the transitions again.
  The livelock mechanism (code evidence, not directly observed because the defeated-set contents are not logged): the live-object path in
  `_preparation_navigation_goal` skipped defeated trainers but the ROM hazard-trigger path did not, and `agent_control` completes an
  `EngageTrainer` goal at once when the trainer is in `campaign_defeated_trainer_ids`. So a defeated trainer stayed selectable, its goal
  "completed" instantly, and the loop re-selected it. Now `_cleared_trainer_ids()` filters candidates by the recorded affordance and checkpoint
  ids (not ROM ids or display-name tuples), with the `_TrainerProgressGuard` as a backstop. Not yet validated live.
- **Pathfinding facts about the owner's concerns (2026-11-06).** `NavigationMetrics` counts `turns_on_encounter_terrain` and
  `encounter_opportunities`, and `encounter_cost_components` prices opportunities per `EncounterMode` (AVOID/NORMAL: 1 lexicographic and weighted;
  MOSTLY_AVOID: weighted by a penalty; IGNORE/SEEK: 0). Whether the search itself minimizes turns on encounter terrain as an objective was
  not verified. Conditional traversal modeled today: an active Surf state and the elevation rule (`_elevation_allows_step`); no bike or
  dive modeling was found in `navigation.py`.
- **Turn pricing and search states (2026-11-06, owner rule: turning in place on encounter terrain rolls an encounter; turns elsewhere must
  not be penalized).** (1) The Dijkstra state for ordinary location goals was `(tile, arrival direction)` although direction changed no cost,
  so each tile could be expanded up to four times. It is now `(tile, direction)` only on encounter tiles and `(tile, None)` elsewhere; a
  known facing on a grass tile prices a turn there as an encounter opportunity, so grass routes minimize turns (from a South-facing start in
  a 4x4 field the old search chose two grass turns, the new one chooses one). Goals that need an exact final facing (warp, interaction,
  trainer) keep the full direction state, unchanged. (2) Implicit turns off encounter terrain are still counted in
  `turns_on_non_encounter_terrain` for diagnostics but no longer add to `total_route_cost` or the candidate tiebreaks (the portal cost tuple
  keeps six slots with the last fixed at 0). Explicit TURN actions that interaction goals need are unchanged. Measured on synthetic grids:
  30x30 open ground 49 -> 13 ms, 50x50 141 -> 33 ms; with grass columns 51 -> 23 ms and 171 -> 66 ms. Unit tested (three new tests fail on the
  old code); not yet validated live.
- **A failed battle item menu killed the bot (2026-11-06; live run 18).** During a Route 102 trainer fight (TIANA, ID 603, Shroomish) the
  planner chose a Potion ("defeat -> restore HP"); `battle_action_use_item` pressed Bag, the bag menu did not open within 180 frames, and the
  `RuntimeError("Battle item 'Potion' did not open the bag menu")` unwound through `main_loop`. The process stayed up but the bot did nothing for
  the rest of the run (log silent for 5+ minutes after the traceback). Why the menu did not open is not established (the game state at the
  timeout is trace-only). Now `_recover_failed_battle_item` logs `BATTLE_ITEM_MENU_FAILED` (always on, with game state and callback),
  presses B until the action prompt is back, and returns so the battle re-plans; only the third consecutive failure raises (the counter resets
  when an item use completes). Same treatment for the party-target menu. Unit tested only.
- **Capture preparation target is the wrong shape (2026-11-06; live run 18 evidence).** The mount trains toward the next mandatory trainer's top
  level (9 for the Woods grunt) and `target_reached` ends when every living member is at that level or coverage is ready. Coverage needs about
  Treecko Lv10 (Wurmple 0.8% faint; Lv9 is 5.6%, Lv8 7.2%), above the cap, and Slakoth needs about Lv12 and Taillow more than Lv12 (13.3%), so
  within the cap coverage never becomes ready and the stop rule is "everyone at 9" (a Lv2 member to Lv9). Lead selection also trains the weakest
  members first, so the carrier that matters (the strongest) is the one that does not gain. Proposal: pick the training target from what raises
  coverage (which member, to what level), end on coverage-ready or on that carrier reaching the ceiling, and treat the rest as best effort.
  Awaiting the owner.
- **Run 19 BLOCKED at Calvin: a regression of mine plus a stale cache (2026-11-06).** The controller ended `phase='BLOCKED'`, "known trainer
  remains unsafe at active level cap; manual review required", with `CAMPAIGN_PREPARATION_READY` logged 11 times (preparation's own ready check said
  ready every time) while the gate kept saying `PREPARE: TRAINER_BATTLE_UNREADY` for Calvin (Treecko/Mudkip Lv7 vs Poochyena Lv5: win 94.9%,
  faint 5.1% against a 5% limit). Each round ended at once and the controller escalated the target level by one per round until it passed the cap.
  Three causes: (1) my readiness cache keyed on a half-HP band, so the gate kept a "prepare" computed while the party was hurt after it had healed;
  the key now includes exact current HP (the funding cache too); (2) my change to require every living member to reach the ceiling meant a party
  with a Lv7 and Lv3 members never counted as at the ceiling, where the old rule (strongest member) handed off to the battle plan; (3) the
  controller escalated even when a round left the party unchanged, and at the cap it BLOCKED, against the owner's rule that a mandatory trainer with
  no explicit safe line is fought on the best available line. Now two preparation rounds in a row that leave the party unchanged
  (`CAMPAIGN_TRAINER_PREPARATION_STALLED`), or a target that would pass the level cap (`CAMPAIGN_TRAINER_PREPARATION_CAP`), hand the fight to the
  battle plan; nothing sets BLOCKED for this any more. Unit tested only.
- **Truant is modeled in capture risk (2026-11-06, owner point: Slakoth acts every other turn).** Neither the capture planner nor the coverage
  estimate modeled the wild Pokémon's ability, so Slakoth was treated as attacking every turn. `PlannerContext` now carries `opponent_truant` and
  `opponent_loafing` (the live battle state already exposes `is_loafing_around`), `_faint_table` counts only the attack turns (ceil(n/2), or
  floor(n/2) when its next action is the skipped one), and the coverage check treats a species whose only ability is Truant as such. Effect on the
  estimate against a Lv6 Slakoth (faint risk, best capture plan): Treecko Lv9 19.3% -> 3.6%, Mudkip Lv9 8.3% -> 0.3%, Zigzagoon Lv9 11.7% -> 0.4%.
  So a Lv9 Zigzagoon would now cover Wurmple, Slakoth and Taillow in the Woods table. The generic expectiminimax search does not model Truant
  (battle search for trainer fights; not changed). Unit tested; run 20 started before this change.
- **Calvin was "unready" because the readiness search stopped too early (2026-11-06; live runs 19 and 20).** `_PRE_BATTLE_SEARCH_TURNS` is 5, and a Lv7
  Mudkip's line against Calvin's Lv5 Poochyena (Tackle, Mud-Slap) needs about nine turns, so it was an unresolved `horizon_projection` with `win=?`
  and the gate said `PREPARE` while the bot ground wild battles for nothing (run 20: 26 flees, one win in five minutes). Measured offline (Mudkip Lv7,
  24 HP): 5 turns: horizon projection, prepare, 1.5 s; 8 turns: terminal-complete, win 99.8%, faint 0.18%, ready, 3.6 s; 10 turns: 99.9%, 4.9 s;
  12 turns: 7.7 s. Now `_search_pre_battle_line` re-searches an unresolved line once at 9 turns and 60,000 nodes and keeps the deeper result only
  if it resolves; at most two deep searches per assessment (about 4 s each on the frame thread). Preparation also trained the members below the
  ceiling while the gate judged the strongest lead, so training others could never change that verdict. A Pound-only Treecko vs a Lv5 Torchic now
  reports an established 18% win instead of an unresolved horizon (still PREPARE). Unit tested; the Calvin case is a regression test.
- **Panel shows trainer role (2026-11-06).** `Trainer facts` and `Checkpoint` now print `role=mandatory; cleared by
  <fact>` (or `not marked mandatory`). Calvin is `mandatory=True` in the reviewed manifest and run 10 did engage and
  beat him; the panel simply never said so.
- **Capture flee (2026-11-05).** Flee only if no safe switch can continue the capture and escape is legal with high
  or medium confidence; otherwise take the least risky plan, marked risk accepted.
- **Lead logging (2026-11-05).** Always on, once per distinct decision.
- **Stall dump** uses ordinary Python, not `faulthandler`, after a silent death on Windows.
- One shared battle model with a solver per battle kind; see `battle-decision-architecture.md`.

## 5. Next steps (suggested order)

1. **Validate the Woods preparation fix live** (needs permission): run to the Woods and read
   `CAMPAIGN_PREPARATION_NO_LINE` and `CAMPAIGN_PREPARATION_GRASS_FALLBACK`. Decide the continuation-stage follow-up
   in question 1.
2. **Preparation retry backoff and escalation.** A failed preparation should not retry identically forever;
   escalate (grass, a different training map, or a clear stop with the reason).
3. **Promote the Woods scene trigger to `EngageTrainer` when the party is ready**, or stop planning it under AVOID
   when it is the goal itself. Understand why route-aware readiness did not promote it.
4. **Switch eligibility (question 2).**
5. **Generic search pruning or iterative deepening.** Largest battle item. A Lv8 lead against a Lv9 trainer finishes
   in 33 ms with no bench but is incomplete after 30 s with four bench members, so nearly every campaign turn burns
   its 3 s budget and returns `BEST_AVAILABLE`.
6. Resolve the 14 order-dependent test failures (section 0).
7. Investigate the Woods recovery search that exceeded its 10 s budget (macOS runs 2, 3). Use
   `POKEBOT_DUMP_SLOW_SEARCH` if it recurs.
8. Capture v3: status moves as capture aids; move the damage model into `battle_model.py`.
9. The remaining optional-rule backlog in `nuzlocke-rules-coverage.md`.

## 6. Resuming on a new computer

The bot must run on Windows, macOS (Apple silicon), and Linux; this checkpoint was exercised on Windows (Git Bash)
after the first one on macOS.

1. **ROM.** `roms/` is gitignored. You need Pokemon Emerald (English), SHA1
   `f3ae088181bf583e55daf962a92bb46f4f1d07b7` (see `tests/README.md`).
2. **Interpreter.** Use the project's configured environment. The macOS machine used Python 3.12; the Windows
   `.venv` is Python 3.13.2 managed with `uv`. The Windows `.venv` had no pytest; the agent installed only the
   pinned one: `uv pip install --python .venv/Scripts/python.exe "pytest~=8.3.0"` (see `requirements-dev.txt`).
   Run tests with `python -m pytest -q`; emulator tests are skipped unless `--run-emulator` is given.
3. **A throwaway profile per run.** `profiles/` is gitignored. Create `profiles/<name>/` with `states/` (empty),
   `nuzlocke_events.json` containing `{"schema_version": 2}`, and `metadata.yml`:
   ```yaml
   version: 1
   rom:
     file_name: Pokemon - Emerald Version (USA, Europe).gba
     game_code: BPE
     revision: 0
     language: E
   ```
   A metadata-only profile gets an mGBA placeholder save and starts a fresh run. Use a new profile per run so the
   Nuzlocke sidecar starts clean.
4. **A diagnostic run** (do not add `--debug-trace` unless you want the very large, slow trace log):
   ```
   timeout 2700 python pokebot.py <name> -m "Campaign Progression" -hl -nv -na -s 0 \
       --no-save-state --debug-log <path-outside-the-repo>.log
   ```
   A fresh profile reaches the Woods in roughly 6 minutes on macOS and about 12 on the Windows machine.
5. **Optional stall tools** (environment variables set before the command): `POKEBOT_STALL_DUMP=<file>` with
   `POKEBOT_STALL_DUMP_SECONDS` (default 60) writes every Python thread's stack on an interval;
   `POKEBOT_DUMP_SLOW_SEARCH=<dir>` pickles a navigation search that failed after more than 3 s.
6. **Running in the background and watching it.** When launching with `nohup ... &` from a task shell, the shell's
   own "completed" notification is not the run ending. Watch the log with a monitor that reports process exit,
   log silence for 2 minutes, and the records in section 7. `PYTHONUTF8=1` is no longer needed.

Do not start live runs without the owner's permission; the owner has asked for that. The owner permitted Windows runs
W1 to W5 during this checkpoint and asked for no further run before this handoff.

## 7. Diagnostics worth knowing

- **`diagnostic_print` is silent unless `--debug` or `--debug-trace` is passed, even with `trace=False`.** Records that
  must be visible in an ordinary run use `print_always` (`modules/console.py`). Always on:
  `BATTLE_KIND`, `NAVIGATION_SEARCH_FAILURE`, `NAVIGATION_SEARCH_DUMP`, `CAMPAIGN_CONTROLLER_EXCEPTION` (rate limited),
  `CAMPAIGN_CONTROLLER_IDLE`, **`CAMPAIGN_CONTROLLER_STALLED`**, `CAMPAIGN_PREPARATION_MAP_ROUTE`,
  `CAMPAIGN_PREPARATION_READY`, **`CAMPAIGN_PREPARATION_NO_LINE`**, `CAMPAIGN_PREPARATION_TARGET_UNDESCRIBED`,
  `NUZLOCKE_CAMPAIGN_FIELD_LEAD`, `BATTLE_BIDE_OBSERVED`, `BATTLE_BIDE_DAMAGE_UNKNOWN`, and the bounded post-warp
  waits. Bold items are new in this checkpoint.
- **Capture rationale.** Every capture decision's rationale ends with `Bench:` lines: each bench member, its HP, its own
  worst-case hit, and why it was eligible or rejected. A flee says `so the encounter is abandoned`.
- **Preparation failure.** `CAMPAIGN_PREPARATION_NO_LINE` names the grass stage (disabled, no tiles, or counts and
  rejection reasons), each trainer's EXP, headroom, rejection reason, readiness status and reason and top members'
  coverage, trainers with no ROM checkpoint, and the target level and cap. It is also appended to the
  `BotModeError`. It is logged once per distinct text.
- **Silent-stall limits.** The stall dump runs in a Python thread, so it shows any Python-level stall but cannot show
  a thread stuck in native code that never releases the interpreter lock. Suspended generators (the controller's
  capabilities) do not appear in a stack dump; `CAMPAIGN_CONTROLLER_STALLED` reports the controller's view instead.
- **Reading logs.** The console wraps long records across lines and the logs can contain non-UTF-8 bytes; use
  `LC_ALL=C grep -a` (or strip non-ASCII first), and read the lines after a match.
- **Benign record:** `CAMPAIGN_CONTROLLER_EXCEPTION kind='refresh'` with `Could not find the template for local object
  #255` appears once per run at the Petalburg Wally stage (confirmed again in W5). It is probably the player's own
  map object; not confirmed.
- **macOS stack tip:** `lldb --batch -p <pid> -o 'expr (void)_Py_DumpTracebackThreads(2, (void*)0, (void*)0)' -o detach -o quit`
  writes all Python stacks to the process's stderr.
- **Live-run logs are not in the repository.** The findings that matter are in this document and in
  `campaign-progression-audit-followup.md`.

## 8. Suggested additions to `AGENTS.md` (not applied; it is the owner's file)

- `diagnostic_print` is silent without `--debug`; use `print_always` for records that must appear in an ordinary run.
- Do not start live emulator runs without permission, and use a throwaway profile with `--no-save-state`.
- Tools for silent stalls: `POKEBOT_STALL_DUMP`, `POKEBOT_DUMP_SLOW_SEARCH`, `CAMPAIGN_CONTROLLER_STALLED`.
- When a capture planner decision looks wrong, read the `Bench:` lines first; a bench member's eligibility depends on
  its own incoming damage, not the lead's.
- Never commit anything under `profiles/` or `roms/`.

## 2026-11-16 — run 31 (HEAD 9b8baf8f), stopped at 15:59 (`exit=143`)

- Evidence (`/tmp/nuzbot-diag/run31.log`, 7.5 MB at kill): the party grew to 4 (three captures), then capture preparation for the
  Petalburg Woods objective (`obtain_encounter:24:11`) was mounted with training map `(0, 31)` (Route 116, beyond Rustboro),
  target level 9. It failed twice with `preparation could not reach training map (0, 31): no trainer-safe staged route`
  (`CAMPAIGN_CONTROLLER_EXCEPTION`, log lines 29235 and 29605). The frontier then selected `obtain_encounter:0:19` on Route 104;
  `CAMPAIGN_ENCOUNTER_STAGE_PROBE_FAILURE` reported `avoid_and_ignore_unreachable` for both north exits, and
  `CAMPAIGN_ENCOUNTER_STAGE_ESCAPE action='travel_to_next_map'` repeated 53 times with no progress until the kill.
- Fixed (offline, unit-tested): `plan_capture_preparation` never passed `reachable_check`, so the capture-preparation map choice
  ignored the campaign's own reachability (story gates, trainers on the way); it now defaults to `_campaign_can_reach_now`. A
  `TrainingMapUnreachable` failure now makes the preparation wrapper try the next map instead of re-raising.
- Open, not fixed: the Route 104 stage stall. Both probe modes report `not_found` from `(39, 63)`, which is consistent with the
  documented Route 104 / Billy / Cindy incident (AGENTS.md) and with the south half of Route 104 only connecting north through
  Petalburg Woods; the encounter stage only probes map connections. The exact cause is not established from this log.
- Not exercised in run 31: `NUZLOCKE_TRAINEE_LEAD`, `training_rotation`, the skipped-preparation refresh path. The approach-map
  choice fired once (`planned=(0, 18) chosen=(0, 16)`).

### 2026-11-16 — offline diagnosis of the open items (no run started)

- **Route 104 stall (run 31): cause found.** `context.campaign_encounter_stage` is a global that nothing ever cleared or
  attributed. Preparation's staged travel toward Route 116 published a blocked stage (`next_map=(0, 3)`, `avoid_and_ignore_unreachable`,
  log line 29049, the only probe failure in the run). When the frontier then selected `obtain_encounter:0:19` on the same map, the
  controller's `encounter_stage_blocks_owner` check (objective starts with `obtain_encounter:`, `blocked`, same `current_map`) accepted
  that foreign evidence as the encounter capability's own block, never mounted the capability, and the escape (`travel_to_next_map`)
  ran 52 times (52 `NavigationSearchCancelled`, 10 s each, about 520 s) with no stage probe in between. Fix: evidence now carries
  `owner` (the objective of the loop being stepped, `context.campaign_tactical_owner`); a block owned by another objective is ignored.
  Unit tested (`test_blocked_stage_published_by_another_objective_does_not_block_this_capability`); not yet live.
- **Still open from that stall:** the escape's `SemanticTarget.map((0, 3))` AVOID search from the south half of Route 104 burns the full
  10 s budget (3200 tiles, 53 hazard tiles from six trainers) instead of failing fast like the local probes (7 ms). It most likely expands
  across the Woods through the warp; the log does not record the expanded count for a cancelled search. A genuine stage block would
  still pay 10 s per escape.
- **Advisory route analysis timeouts (run 31):** four, all `budget=8s`, each a distinct door candidate (Route 101 `(10, 1)` and the
  three Petalburg City doors `(28, 18)`, `(19, 18)`, `(15, 17)` into the Gym `(8, 1)`, target `PetalburgCity_Gym_EventScript_Norman`).
  The slow analyses are door-to-Gym interaction searches, not Rustboro. Backoff held; not harmful. Why a Gym interior search exceeds
  8 s is not established (no expanded count in the timeout record).
- **`CAMPAIGN_EXIT_GROUP_UNMATCHED`:** zero occurrences in runs 29, 30 and 31; the Petalburg PC two-door mismatch has not been
  reproduced since the instrumentation. Nothing to diagnose until it fires.
- **Run 28 watchdog delay (438 s):** no run since has produced a `CAMPAIGN_CONTROLLER_STALLED` record, so `max_step_gap` has no
  data. The one 520 s stall seen (run 31) was the Route 104 escape loop above, whose steps were 10 s searches, which is consistent
  with a long single step but is not proof for run 28.
- **Confirmed live in run 31:** training battles during preparation (`CAMPAIGN_WILD_BATTLE_INTENT intent='training'`, source
  `objective_preparation`); odds-based mandatory lead (`NUZLOCKE_CAMPAIGN_FIELD_LEAD ... best odds against the mandatory trainer
  battle`, rival fight won); approach-map choice (`CAMPAIGN_PREPARATION_APPROACH_MAP`); the party grew to four.
- **Not exercised live yet:** trainee-first lead, wild `training_rotation`, free-entry tag, the skipped-preparation refresh fix, the
  reachable-map default for capture preparation.

### 2026-11-16 — instrumentation and worker-throttle fix before run 32

- **Cause of the 10 s / 8 s search timeouts (code-level, not yet confirmed live):** `GoalAwareNavigator._yield_to_frame_loop` slept 1 ms
  every 4 expansions on any worker thread (`background_work_suppressed()`), capping a worker near 2,000 nodes per second against about
  80,000 per second in the foreground (546 nodes in 7 ms in the log). A cross-map target that is unreachable under AVOID makes the world
  planner run many local searches over the reachable maps (the cancelled records started on Littleroot and Route 101), so it exhausted
  the budget. The yield is now paced by elapsed work (1 ms after every 5 ms of work), so a worker keeps about 80% of foreground speed.
  Watch run 32 for frame stutter; the throttle exists to protect the emulator thread.
- **New records:** `search_stats=` on `NAVIGATION_SEARCH_FAILURE` and `CAMPAIGN_ROUTE_ANALYSIS_TIMEOUT` (elapsed, local searches, nodes
  expanded, yields and their cost, slowest search and its map, distinct start maps, top start maps); `CAMPAIGN_CONTROLLER_SLOW_STEP`
  (one step over 2 s, with phase, objective, refresh reason); `CAMPAIGN_CONTROLLER_STEP_GAP` (over 20 s outside the controller, with
  game state and bot mode); `CAMPAIGN_ENCOUNTER_STAGE_FOREIGN_EVIDENCE_IGNORED` (a blocked stage owned by another objective).
  `CAMPAIGN_EXIT_GROUP_UNMATCHED` was already armed. The route-analysis `map=` field still prints `None` (it reads a variable that is
  never set), so use `edge=` and `request_key=`.

### 2026-11-16 — run 32 (HEAD 1ac9ea3e), killed 17:41 (`exit=143`) after a 7-minute silent stall

- **Evidence:** the log stopped at 17:33:08 (frame 38419, 1,120,808 bytes). Last records: `CAMPAIGN_RECOVERY_HANDOFF phase=route_mounted`
  ("recovery generator mounted; awaiting first executable action", Oldale Pokémon Center route, 18 actions) and one
  `CAMPAIGN_CONTROLLER_STALLED phase='RECOVERY' goal=None player=(Route 101, (0, 5)) max_step_gap=54s`. The python process kept running
  (27% CPU average, 4 s of CPU per 15 s); a `sample` of the main thread showed 82% of samples inside `Pa_Sleep` in PortAudio
  `WriteStream` (the audio-paced 1x frame throttle, which is how every run is paced: frame 99,997 at 28 minutes in run 31) and 8% in
  generator `next()`. So frames kept advancing and the controller kept stepping, but the recovery loop produced no action and logged
  nothing. Not explained: the log has no record of where the recovery generator waited.
- **Context:** the stall followed a first-encounter capture (Poochyena "Tom" Lv2), a field-lead rotation (`Campaign Field Lead
  status='rotated'`), and a recovery plan whose calculation was requested several times (duplicate `calculation_complete` records).
  Readiness had reported `OVERWORLD_UNAVAILABLE: player avatar is not controllable` at log lines 9594, 9607 and 9919, before the rotation.
- **Instrumentation added:** `CAMPAIGN_CONTROLLER_STALLED` and `CAMPAIGN_CONTROLLER_SLOW_STEP` now carry `suspended_at=[...]` (the
  `yield from` generator chain with function and line, innermost last), the live game state, and the last readiness overworld
  status; `STEP_GAP` uses the live game state (it printed `None` before because `context.game_state` does not exist); the stall repeat
  interval is 120 s instead of 600 s.
- **Route-analysis timeouts in run 32 were not heavy searches:** `search_stats` showed 1 local search, 114 to 136 nodes, 116 to 439 ms
  of worker time against an 8 s and 16 s budget, for the Oldale Pokémon Center warp. The budget was consumed before the worker ran, so the
  single worker thread was busy or the job queued behind another; the throttle fix was not the cause there.

- **Self-heal for a stalled recovery route (added before run 33):** `_observe_mounted_stall` now drops a RECOVERY loop that has shown no
  change for 180 s (`CAMPAIGN_RECOVERY_STALLED`, with `suspended_at`), forces a refresh (`recovery_stalled`) so recovery is planned
  again, and does this at most three times per objective before it only reports. This treats the symptom of run 32's stall; the cause is
  still unknown until a stall prints its `suspended_at` chain.

### 2026-11-16 — run 33 (HEAD 46a02bb6), killed 18:34 (`exit=143`) after a 5.5-minute silent stall in Petalburg Woods

- **Reached:** party of 5 (Mudkip Lv8, Wurmple, Seedot, Poochyena Lv3, Marill Lv4 from Route 104), Petalburg Woods with objective
  `complete_petalburg_woods` (Aqua Grunt `devon_goods_researcher` scene). 5 caught, 6 won, 9 ran, 0 lost in 42 minutes at 1x.
- **Capture preparation never completed.** Two false `CAMPAIGN_TRAINER_PREPARATION_STALLED handoff='battle_plan'` records (230 s and 204 s,
  `max_step_gap` 230 s and 200 s) abandoned it. One controller step ran 229.5 s and another 169.5 s inside the preparation generator with
  only a few hundred frames elapsed, so the frame thread was blocked; the candidate is the synchronous trainer evaluation
  (`select_trainer_source`, six Route 104 trainers). Not timed in run 33. Same pattern as run 28's 438 s delay.
- **The stall:** the bot stood at `(21, 35)` in the Woods, `ActivateTrigger(devon_goods_researcher)` was searched ten times under
  `trainer_mode=AVOID` and failed each time (`hazards=['devon_goods_researcher:8', 'trainer:Petalburg Woods (24, 11):10:9', ...:9:9]`,
  about 40 ms each), and then the log stopped (last write 18:28:44, frame 101579). `sample` showed the same signature as run 32: frames
  still advancing (about 68% of main-thread samples in the PortAudio frame pacing) and Python generators running, with no further record.
  The 180 s `CAMPAIGN_CONTROLLER_STALLED` report never printed in 5.5 minutes, so either `step()` was not being called or the watchdog
  signature kept changing. Readiness showed `required=2375 deficit=2375` EXP, i.e. the party was not ready for the grunt, and its
  preparation had been abandoned by the false handoffs. Hypothesis, not verified: a mandatory scene whose only route is through the
  trainer's own sight line has no transition from "unreachable under AVOID" to "readiness: exposure required, prepare", so the capability
  waits silently. Run 29 fought the same grunt, so the AVOID search is not always unreachable there.
- **Changes after the run:** the preparation and recovery stall watchdogs no longer hand off when the longest controller step is at least 80%
  of the stalled time (`CAMPAIGN_CONTROLLER_BLOCKED_STEP`); `CAMPAIGN_TRAINER_SOURCE_EVALUATION_TIMING` reports any evaluation over 1 s;
  `CAMPAIGN_ROUTE_ANALYSIS_TIMEOUT` now carries `queued_ms` (submission to worker start).
- **Route-analysis timeouts, run 33:** six, each with 0 to 2 local searches, 0 to 45 nodes and 97 to 333 ms of worker time against 8 to 16 s
  budgets; the budget is spent before the worker starts. `queued_ms` will say whether it is queueing.

### 2026-11-16 — offline work after run 33 (before run 34)

- **Silent livelock found in code (explains the run 32 and run 33 silent stalls, not yet confirmed live):** a capability that raises
  (run 33: the Woods scene's `ActivateTrigger(devon_goods_researcher)` search, `NavigationError` under AVOID, hazards include the
  grunt's own scene trigger and two other trainers) takes the generic `except Exception` path in `CampaignController._step_impl`:
  loop dropped, `refresh_required_reason='tactical_exception'`, status UNKNOWN, and only a trace-only record. The next refresh remounts
  the same capability, which fails again; the planner caches the failed key so no new `NAVIGATION_SEARCH_FAILURE` prints after the
  first ten. The controller state flips between "failed" and "selected", so neither the idle nor the stall watchdog sees an unchanged
  state. (`capability_boundary`, the other remount path, has the same shape.)
- **Readiness did not assess the Woods grunt in run 33.** The gate read `CONTINUE: PARTY_HEALTHY` with `required=2375 deficit=2375`
  and a `Trainer facts` line for the Aqua Grunt but no `Trainer plan`; run 29 had a plan (Poochyena Lv9 lead, `prepare`) at the same
  point. For objectives that own a scripted battle, route promotion is skipped by design
  (`_objective_owns_scripted_trainer_battle`), so which input produced the checkpoint in run 29 and not in run 33 is open. The
  capability's navigation policy allows forced trainer exposure only for `complete_intro_rival`.
- **Added:** `CAMPAIGN_TACTICAL_EXCEPTION` (first failure and each doubling, with goal and suspended chain) and a retry backoff after
  three identical failures (2 s doubling to 30 s); `CAMPAIGN_NO_PROGRESS` (avatar, party EXP, game state and objective unchanged for 240 s,
  whatever the controller state does); a 24 s total and 6 s per-source budget on the trainer-source evaluation (a skipped or timed-out
  source is reported not proven safe and stays unselected); `CAMPAIGN_SCRIPTED_TRAINER_READINESS` (route trainer, promoted trainer,
  checkpoint, readiness status, route analysis facts) once per distinct answer for scripted-battle objectives.

### 2026-11-16 — scripted-battle readiness and the trainer allow-list (before run 34)

- **Correction to an earlier reading of run 33.** The search that failed at Petalburg Woods `(21, 35)` was not blocked by the objective's own
  trigger. `GoalAwareNavigator._goal_trigger_ids` already exempts an `ActivateTrigger` goal's own hazard (live run 22). The hazard summary
  lists every trainer with sight-line tiles whether or not the goal exempts it: `devon_goods_researcher:8` (exempt), plus
  `trainer:Petalburg Woods (24, 11):10:9` and `:9:9`, the two bystander trainers. The two bystanders' sight lines (9 tiles each) are what
  cut the route under AVOID. Run 29 listed only trainer 10 at the same point and had a route.
- **Why readiness missed the grunt (code path, not yet observed live):** `_known_trainer_checkpoint_on_route` returns nothing when
  `route_analysis.normal_route` is `None`, which is what an AVOID search that finds no route produces; scripted-battle objectives are also
  excluded from route-trainer promotion. With nothing identified the gate read `CONTINUE: PARTY_HEALTHY`. `_trainer_risks` can still
  list trainers via an IGNORE baseline route, so whether the bystanders appeared in `route_analysis.trainer_risks` is open;
  `CAMPAIGN_SCRIPTED_TRAINER_READINESS` records it.
- **Built:**
  - `objective_owned_checkpoints(objective)` (`trainer_checkpoints.py`): the mandatory registry checkpoint whose `clearance_fact` is the
    fact the objective completes. Resolves `complete_intro_rival`, `complete_petalburg_woods` and `recover_devon_goods`; `defeat_roxanne`
    owns none (no registry checkpoint), so its behavior is unchanged.
  - Readiness now assesses that checkpoint for a scripted-battle objective whenever no other route trainer was assessed, independent of
    route analysis; an unresolved roster or failed assessment is `UNKNOWN`, never open (`campaign.py`).
  - `GoalConstraints.allow_trainer_ids`: an empty-by-default allow-list; trainers outside it remain hard hazards under AVOID. It is part of
    the navigation request keys. The campaign capability passes only the objective's own trainer ids
    (`context.campaign_objective_trainer_ids`, set by the controller). The `allow_forced_trainer_exposure` IGNORE-all fallback still exists
    and is still used only for `complete_intro_rival`; nothing else uses it.
- **Not built (needs a live observation first):** promotion of bystander trainers on a scripted objective's route to prepared, deliberate
  engagement, and any use of the allow-list for them. A bystander that blocks the route is an `EngageTrainer` case under the existing
  promotion machinery, which skips scripted-battle objectives. If `CAMPAIGN_SCRIPTED_TRAINER_READINESS` shows the bystanders in
  `route_trainer_risks`, the next change is to promote them (preparation first, then engage in ENGAGE mode, which clears them), not to allow them.

### 2026-11-17 — run 34 result, bystander promotion, stall sampler, and battle-search profiling (before run 35)

- **Run 34 (unthrottled, GUI window, 22 minutes) reached the Woods in about 13 minutes** with a party of 6, then stalled for more than
  4 minutes inside the new bounded retry (`CAMPAIGN_TACTICAL_EXCEPTION` repeats 1..16, `CAMPAIGN_NO_PROGRESS` at 240 s). The final
  `CAMPAIGN_SCRIPTED_TRAINER_READINESS` record showed `readiness='ready'` for the grunt, `route_analysis=present`,
  `normal_route_found=True`, `route_trainer_risks=3` (the grunt plus the two bystanders). Nothing promoted the bystanders because
  scripted-battle objectives skipped promotion. Fixed: for a scripted-battle objective the objective's own trainer ids are excluded from
  `_trainer_risk_selected_for_engagement`, and a promoted bystander is prepared for and engaged in ENGAGE mode first (its own checkpoint
  follows once the bystanders are defeated). Unit tested at the selection function only; the readiness integration is not yet seen live.
- **Where the freezes come from (offline `tools/profile_readiness.py`, run with `PYTHONPATH=. python tools/profile_readiness.py [rival|grunt|route104] [--profile]`):**
  - The readiness search (`assess_trainer_checkpoint`) ran 43.0 s (rival), 5.3 s (grunt), 36.6 s (Route 104, 3 trainers) for a run-34-like
    party. One hopeless matchup (a Lv6 Marill against the Lv5 rival starter) took 24 s on its own: the 5-turn search leaves 100% of the mass
    unresolved and the 9-turn deep search again returns a horizon projection, so 20 s bought nothing.
  - `dataclasses.replace` copying the 41-field `SearchState` was 38 of 80 profiled seconds (2.3M calls).
  - A trainer battle turn costs the full 3.00 s campaign search budget (`_CAMPAIGN_SEARCH_CONFIG.max_duration_seconds`) for a 6-member
    party with a bench (measured with `BattlePlanner().plan` on a fixture: 3.01 s twice). Each trainer-battle decision is a visible pause.
- **Changes:** (1) `battle_expectiminimax.replace` copies a `SearchState` through its slot descriptors with an unrolled generated function
  (identical results, tested against `dataclasses.replace`); (2) the readiness deep search gets at most 6 s per matchup
  (`_PRE_BATTLE_DEEP_SECONDS`); together 43.0 -> 15.6 s (rival), 5.3 -> 3.6 s (grunt), 36.6 -> 19.3 s (Route 104), same statuses and reasons;
  (3) in live runs `trainer_readiness.BACKGROUND_ASSESSMENT` is on (set in `modules/main.py`; `POKEBOT_SYNC_ASSESSMENT=1` restores the
  synchronous path): `assess_live_trainer_checkpoint` runs on one worker thread, returns UNKNOWN `readiness assessment calculation pending`
  until done, caches settled and budget-limited results (150 s budget), and skips queued assessments for an older party state;
  (4) `modules/stall_sampler.py`: `POKEBOT_STALL_SAMPLER_MS=<ms>` starts a watcher that samples the main thread's Python stack while a
  frame is overdue and prints `FRAME_STALL: duration_s=... stacks=[...]` (function and line, innermost first) with the frame, mode and
  objective; combine with `--stutter-trace --stutter-threshold-ms <ms>` (writes `stutter_trace.jsonl` in the profile directory).
- **Not done (options, with measurements to take first):** the in-battle search is still bounded by wall time rather than by need. Options:
  iterative deepening that stops when the best root action is stable or one root is terminal-complete and safe; a cheap analytic
  damage-race bound to skip roots that cannot change the decision; running the battle search on the background worker (the frame loop keeps
  running, decision latency unchanged); and precomputing trainer assessments while idle (for example in a Pokémon Center). The party-HP
  component of the assessment cache key makes every battle invalidate the cache; a coarser key for ranking-only questions is open.

- **Run 35 (headless, -s 0, sampler on) killed after 6 minutes: a defect in the background-assessment change.** The bot idled at
  `complete_intro_rival` with `UNKNOWN: TRAINER_BATTLE_UNKNOWN` (`readiness assessment calculation pending`), `CAMPAIGN_NO_PROGRESS` at
  240 s, and 177,000 controller steps while the frame rate fell to about 29 fps. Cause: `ReadinessObservationScheduler` caches every result
  that is not flagged `calculation_pending`, so the pending UNKNOWN was cached and the assessment was never polled again. Fixed:
  `_readiness_calculation_pending` also reports a trainer readiness whose reason is `PENDING_REASON` (scheduler test added). Not yet seen
  working live.
- **First `FRAME_STALL` (0.8 s at frame 2907, objective 'Complete New Game Setup'):** the stack was `available_campaign_tasks` ->
  `encounter_task.accessible` -> `_land_encounter_tiles_available` -> `get_map_all_tiles` -> `get_map_data`, i.e. a full tile scan of a
  map through emulator reads on the frame thread. `_land_encounter_tiles_available` is a ROM constant; its answers are now persisted per
  profile in `land_encounter_tiles.json` (first run pays per map, later runs do not) and the in-memory cache holds 512 maps instead of 128.
  This is the first confirmed contributor to the map-transition pauses (slowdown B); the rest of A, B and C still needs more `FRAME_STALL`
  records from a longer run.

- **Run 36 (headless, -s 0) killed at 11:51 after an endless skip loop at the Oldale Mart.** The pending-assessment fix worked (the bot passed
  the rival fight and the Pokédex step in 5 minutes at about 103 frames per second). Then `CAMPAIGN_CAPTURE_PREPARATION_SKIPPED` repeated about
  200,000 controller steps (log 28 MB -> 68 MB in 5 minutes, `CAMPAIGN_NO_PROGRESS` at 240 and 480 s, `CAMPAIGN_CONTROLLER_IDLE` x57, objective
  None, `refresh_reason='capture_preparation_skipped'`). This is run 30's stall. The earlier fix (keep the refresh pending) was necessary but not
  sufficient: the readiness scheduler reuses its cached diagnostic, which still said `CAPTURE_PARTY_UNPREPARED`, so every refresh re-read the
  stale verdict and skipped again even though `campaign_capture_prep_done` already held the objective. Fixed: the skip path invalidates the
  scheduler, and a repeat skip no longer prints (test added).
- **`FRAME_STALL` records from runs 35 and 36 (map to the three slowdowns):**
  - A, rival fight: 0.9 s inside `Expectiminimax._next_turn` ... `_apply_move_damage` (the in-battle campaign search, 3.00 s budget per decision).
  - B, map transitions: 0.7 s and 5.8 s inside `overworld.prewarm_static_map_observation` <- `static_map_transitions` <-
    `campaign_objectives._rom_backed_campaign_route` <- `available_campaign_tasks` / `evaluate_encounter_opportunity` (a full per-map static
    observation built through emulator reads, in memory only, on the frame thread), and 0.8 s to 0.9 s in the land tile scan (now on disk).
  - C, Route 102 catch: not observed yet (neither run got that far).
  - The disk cache for land tile scans rewrites its whole JSON on every new map and itself showed up as a 0.9 s stall; writes should be batched.

### 2026-11-17 — half-speed frame rate entering Route 103: cause found (GIL switch interval)

- **Symptom:** the frame rate drops to about half speed when the bot enters Route 103 on the way to the rival (user observation, not a single long pause).
- **Measurement (run 37, `POKEBOT_SLOW_RATE_RATIO=0.7`, 46 `SLOW_RATE` windows):** the main thread spent its samples in `Core.run_frame`
  (the emulation itself); the windows that fell to 423 of 616 fps and 428 of 1,008 fps had the `nuzbot-route` (route analysis),
  `nuzbot-assessment` (readiness search) or `pokebot-navigation` worker active in `GoalAwareNavigator.plan` /
  `plan_many_locations`. Route 103 is where these workers run continuously (rival readiness, route trainer analysis).
- **Mechanism (reproduced with a stand-in loop, not the real bot):** the frame thread releases the GIL on every emulator step; a CPU-bound
  worker takes it, and the default 5 ms `sys.getswitchinterval()` means the frame thread waits up to 5 ms to get it back, several times per
  frame. Stand-in numbers: 1,760 frames/s alone, 150 with a busy worker, 494 with the existing 1 ms yield per 5 ms of work, 856 with a 0.5 ms
  switch interval, 1,402 with a 0.2 ms interval plus the yield (worker keeps 92% of its throughput), 1,703 with 0.1 ms.
- **Fix:** `stall_sampler.configure_switch_interval()` sets the interval to 0.2 ms at startup (`POKEBOT_SWITCH_INTERVAL_MS` overrides,
  logged as `GIL_SWITCH_INTERVAL`). Not yet validated on the real bot.

### 2026-11-17 — unthrottled speed halving at Route 103 (second cause: per-frame geometry cost scales with trainers)

- **Observation (user):** unthrottled, the bot runs above 2x and drops to about 1x on entering Route 103 for the rival, after the GIL switch interval
  fix (that fix roughly doubled the average frame rate, 158 -> 352 fps, but did not remove this).
- **Measurement:** in run 38 the `SLOW_RATE` windows during `complete_intro_rival` (frames 14,187 to 26,330) ran at 113 to 464 fps against a recent
  best of 692 to 837, and the main-thread samples in the slowest ones were in `overworld.trainer_hazard_locations` and
  `overworld.resolve_object_activation_positions`, both called from `_perceive_overworld_uncached` once per object per frame.
- **Cause:** each of those helpers, and `_trainer_hazard_locations_for_centers`, rebuilt `{tile.location: tile}` over every tile of the map on every
  call. Offline (`tools/profile_perception.py`): 10.5 ms per perception frame for 3,600 tiles and 12 trainers, 4.1 ms for 2,000 tiles and 8 trainers,
  against a 16.7 ms frame at 60 fps and about 1 to 2 ms of emulation. Cost scales with trainers times tiles, so trainer-heavy maps (Route 103) cost
  several times what Route 101 does.
- **Fix:** `overworld._tile_index` builds the index once per tile collection (identity and length keyed). Same benchmark: 0.2 ms and 0.1 ms. Unit
  test covers sharing and rebuild on new tiles. Not yet validated on the real bot.

### 2026-11-17 — in-battle search budget (slowdowns A and C)

- **Cause of the 2 to 3 s pauses in the rival fight and on Route 102 (run 39 `FRAME_STALL` stacks all in `battle_expectiminimax` on the main thread):** the campaign
  search ran until its 3.00 s deadline on nearly every decision with a bench; the full-depth round never finishes there, so the time bought nothing. In the
  benchmark scenarios the category and the action did not change from 0.25 s to 3 s.
- **Measured on 40 random scenarios against the old budget (3 s, 120,000 nodes), `tools/compare_early_stop.py`:** a stability early stop (skip the full-depth
  round when the leader is unchanged across the shallow rounds) saved 74% of the time but changed the action or safety verdict in 5 of 40, so it was rejected
  and removed. Budgets without it: 0.5 s picks the same action in 37/40, 1.0 s in 38/40, 1.5 s in 39/40, with the same safety verdict in 40/40.
- **Shipped:** `_CAMPAIGN_SEARCH_CONFIG` is now 9,000 nodes with a 1.5 s safety deadline (38/40 same action, 40/40 same safety verdict, mean 1.07 s against
  2.63 s). The node cap normally ends the search, so effort no longer depends on CPU load. The exact stop is kept: deepening ends when every root is
  terminal-complete. The two differing scenarios have all verdicts unsafe; a lead with a bench in a hard matchup still returns an incomplete, unsafe result
  either way (that is a modelling limit, not a budget one).

### 2026-11-17 — what "hand-authored scope" actually is, and a scanner for it

- **Ordinary sight-line trainers are already derived generically** from the ROM's object events and rosters (`trainer_checkpoints_for_overworld`,
  `source=active_rom`). What is hand-listed is the scripted story battles that start from a coordinate event or an interaction, not a sight line:
  `KNOWN_TRAINER_CHECKPOINTS` has four entries (Route 102 Poochyena, the Route 103 rival, the Petalburg Woods grunt, the Rusturf grunt), plus the
  objective list (`initial_emerald_campaign`).
- **`tools/scripted_battle_report.py /path/to/pokeemerald`** (`modules/nuzlocke/scripted_battle_scan.py`) finds every coordinate event, background event
  or no-trainer-type object whose script reaches a `trainerbattle_*` command (following calls and continuations to depth 5), with the flags and variables
  those scripts set and whether the registry covers it. On the pinned source it reports 43, 3 covered. It reports; it does not promote (AGENTS.md:
  route impact, completion evidence and semantic confidence are still required before a checkpoint claims route ownership).
- **Not built, needs a decision:** automatic promotion. The honest version feeds the uncovered scripted battles that lie on the progression corridor into
  `gate_compilation` as diagnostic (non-claiming) checkpoints with their set flags as completion-evidence candidates, and promotes one only when live
  observation confirms the flag changed across the fight. The rival on Route 103 is absent from the scan (its battle is reached some other way) and
  needs a look.

- **Correction to the scanner's headline number (2026-11-17):** the first report said 43 "scripted trainer battles"; that counted (map, entry script) pairs
  and missed jump tables (`switch`/`case`), which hid the Route 103 rival and Norman. With `case` followed it is 62 entry points and 65 distinct trainer
  symbols, 3 covered by the registry. These are entry points, not distinct story fights: one fight can have several (left and right triggers, a variant
  per starter and gender, rematch stages; Gabby and Ty alone are 16), and some are optional. The scanner now also reports, per entry, the flags and
  variables tested before the battle (`guards`) and set after it (`sets_after_battle`); a name in both is its likely "done" switch (19 of 62 have one;
  gym leaders and the Rusturf grunt show only after-battle sets such as `FLAG_DEFEATED_RUSTBORO_GYM`, `FLAG_BADGE01_GET`, `FLAG_RECOVERED_DEVON_GOODS`).
  Script scratch variables (`VAR_RESULT`, `VAR_0x*`, `VAR_TEMP_*`) are excluded. The live half (snapshot event flags and variables before and after a
  fight and report what flipped) is not built.

### 2026-11-17 — source-derived requirement graph (up to Roxanne), first cut

- `modules/nuzlocke/requirement_graph.py` and `tools/requirement_report.py /path/to/pokeemerald` build, from the game source alone: the map graph
  (connections and warps), every entry point (coordinate, object, background events and map-script frame tables) with its activation guard
  (`var == value`), its effects (flags and variables set, trainer and wild battles reached through calls, gotos and case tables), blockers (a guarded
  trigger whose script only pushes the player back), producers (which entry points move a variable off a blocking value, recursively), cut maps (maps
  every route crosses) and pass-through detours (a map with two different warps back onto the route).
- **Result for LITTLEROOT_TOWN -> Roxanne:** the derived chain recovers the user's example: Oldale's blocker (`VAR_OLDALE_TOWN_STATE == 0`) is lifted by
  the Birch lab Pokédex event, which needs `VAR_BIRCH_LAB_STATE == 4`, which the Route 103 rival battle sets; Route 101's `PreventExit*` blockers need the
  Birch rescue scripts; the Petalburg gym-guide trigger needs the Wally tutorial. Cut maps are Route 101, Oldale Town and Rustboro City. Petalburg Woods
  appears only as a detour with its grunt scene (`VAR_PETALBURG_WOODS_STATE == 0`).
- **Known limits (reported, not hidden):** (1) tile geometry is not in the source graph, so the Woods is not provably mandatory from it; that needs the
  bot's ROM-backed counterfactual routing (block the trigger's tiles, test reachability), or a tile-level parse of `map.bin`; (2) the Petalburg
  `ShowGymToPlayer*` triggers are mislabelled blockers (a scene whose state change happens in a later script); (3) AND/OR alternatives are listed as
  producers, not yet intersected into a proven "mandatory" verdict; (4) variable values are matched exactly, with no ordering semantics; (5) optional
  sidequest opt-in (the user's idea: take optional fights that unlock milestones) is not modelled yet.

### 2026-11-17 — supervised runs 1-3 and trainer-source evaluation off the frame thread

- **Run 1 and 2 stalled at `complete_petalburg_wally`.** Not the search and not starvation: Calvin's assessment took 2 s of wall time and returned `ready`.
  With a healthy party, a still-pending background assessment made readiness UNKNOWN (`TRAINER_BATTLE_UNKNOWN`); the controller parked with
  `refresh_required=False` and nothing re-asked it. Fixed in `03e1d8ce` (poll while pending; flag kept only while status is UNKNOWN).
  The game-time no-progress watchdog also defers while a background assessment is inside its wall budget (`7d64248f`).
- **Run 3 passed Wally** (frame 99,400, no stall reports) but broke the 8 s frame-stall invariant four times (24.1, 24.1, 24.1, 48.1 s). Cause: the
  preparation step evaluated six Route 104 trainer sources in sequence on the frame thread, each capped at 6 s, 24 s in total; four of the six cannot be
  proven safe within 6 s (a lone Zigzagoon Lv7 takes 15.7 s to settle as `prepare`). The same evaluation then repeated for an unchanged party.
- **Fix, built and tested offline, not yet live:** `modules/nuzlocke/source_evaluation_pool.py` evaluates the sources on worker processes in parallel
  (24.2 s -> 6.7 s wall, identical answers; the longest call on the caller thread was 43 ms) and `select_trainer_source` raises
  `SourceEvaluationPending` until they are done; the three preparation loops in `resource_runtime` yield frames meanwhile
  (`_poll_until_evaluated`). A budget-limited answer is now cached with the budget that produced it (`remember_assessment` / `cached_assessment`), so an
  unchanged party is answered at once and a larger budget searches again. A pool that cannot start or crashes falls back to the sequential path.
  `POKEBOT_SOURCE_POOL=0` turns the pool off. Log record to look for: `CAMPAIGN_SOURCE_EVALUATION_POOL`.
- **Still open:** the Woods loop (flee, train, re-evaluate for 24,000 frames; the lead cannot survive Taillow's Peck), the 5.9 s static-map warm-up stall at
  the Pokémart, and the one `Could not find the template for local object #255` refresh exception.
- Tools: `tools/profile_source_evaluation.py` reproduces the stall offline from a pokeemerald tree.

### 2026-11-18 — duplicates, Wurmple, training maps, map warm-up; the Woods route diagnosis

- **Duplicate flag (fixed, `d979c1e8`).** `capture_eligibility_for` checked the species clause before the area's encounter state, so an owned
  species was a "duplicate" even in an area whose encounter was captured, lost or fainted; the wild-battle intent then chose AVOID over
  preparation's TRAIN (supervised runs 4 and 5 fled 15 of 16 preparation fights). A duplicate is now reported only while the encounter can
  still be taken, and only with the species clause active. An UNKNOWN outcome is not "spent" (stays conservative).
- **Wurmple (`d979c1e8`).** Never two Wurmple; never two of one branch (Silcoon+Beautifly, or a Silcoon-branch Wurmple+Silcoon); one of each branch
  is fine (Cascoon+Beautifly). A wild Wurmple's personality is read only when one branch is already settled by an evolved form and no Wurmple is
  owned; unknown personality or unknown stored branch is a conflict. `wurmple_clause: branch|family` (default branch) in the nuzlocke rules config.
- **Training maps (`929e033e`).** `NuzlockeRuntime.area_encounter_open` (unknown counts as open; before the Pokédex or without the one-encounter
  rule nothing is open) keeps a map whose first encounter is still open out of every training-map selection (`_campaign_can_train_on`).
  Watch the next run for `CAPTURE_PREPARATION_SKIPPED` if no consumed map is near: that is the new failure mode.
- **Map warm-up (`4e2a1c6f`).** The 6 s Pokémart freeze was the planner building most of the 309-map world model at once (7.1 s of Python in total,
  0.01-0.6 s per map, +327 MB); run 5's 11-12 fps stretches were the same build on the route worker thread starving the emulator.
  `modules/map_warmer.py` builds one map per step, nearest first, on the main thread at a 25% duty cycle (34 s wall, longest hitch 0.53 s).
  `POKEBOT_MAP_WARMER=0` turns it off; log record `MAP_WARMER_DONE`. Not yet validated live.
- **Run 5 ended at `complete_petalburg_woods`: Woods (21, 35) to the researcher trigger had "No legal route" under AVOID.** Geometry
  (`tile_geometry`, approximate) shows the only walkable route runs along row 32 through (9, 32) and (10, 32), inside Lyle's sight range
  (Lyle at (7, 32), range 3, faces down/left/right); with his sight line blocked the trigger is unreachable. So Lyle is unavoidable on the way to
  the grunt scene. The bot logged `route_trainer_risks=3`, `promoted_risk_trainer=None`: the route analysis classified the bystanders below
  `practically_unavoidable`, most likely because its AVOID comparison targets the Woods map, not the trigger inside it (hypothesis, not yet
  confirmed in code). **Decision needed:** prove "unavoidable" from live evidence (the objective's own AVOID search fails and a permissive search
  shows the exposure, as the encounter stage already does) or from source geometry; either must still prepare for Lyle before engaging.
- **Agreed, not built yet:** watchdogs pause during a battle instead of resetting on its boundaries (so a flee loop is still caught);
  the encounter outlook (per-area target species and species-utility ranking, diagnostic first; no RNG or lookahead, see the project rules).
- Tools: `tools/profile_map_build.py` times the per-map build on a booted idle emulator.
- **Woods bystander promotion from live evidence (built, not yet validated live).** When the background navigation worker's trainer-safe search to a
  scripted `ActivateTrigger` goal fails, `modules/nuzlocke/scripted_route_evidence.py` re-plans once per hazard trainer with that trainer's
  sight line allowed; a trainer whose allowance restores a route is the cut (or, jointly, all hazard trainers; if nothing restores a route nothing
  is claimed). The result is `context.campaign_scripted_route`; `_scripted_route_evidence_risks` in `modules/modes/campaign.py` turns it into
  `unavoidable`/`known` route risks for a scripted objective, which the existing bystander promotion picks (prepare, then engage), dropping cleared
  trainers. A later successful route to the same goal clears it. Look for `CAMPAIGN_SCRIPTED_ROUTE_EVIDENCE` and then
  `CAMPAIGN_TRAINER_RISK_PROMOTED` in the next run. The one-line merge at the call site has no direct behavior test (the readiness method is
  too large to drive from a fixture); the pieces on either side are tested.

### 2026-11-18 — supervised run 6

- **What worked live:** the duplicate fix (after frame 70,000: 20 `wild_training`, 1 `wild_flee`; run 5 was 16 flees in 20); the scripted-route evidence
  named Lyle (`forced=('trainer:(24, 11):9',)`, probed 9 and 10) and the bystander promotion mounted `EngageTrainer(Lyle)` after his checkpoint
  assessed `ready`; frame stalls stayed under 1.7 s; the source pool left no worker processes behind; the Woods encounter was captured (Taillow).
- **How it ended (712 s, `CAMPAIGN_CONTROLLER_STALLED`):** the exposure loop spun for 180 s at Woods (10, 33). Likely cause (the decisive records are
  trace-only, so this is a strong hypothesis, not proof): the party healed, the assessment key changed, readiness flipped to pending with `lead=none`,
  the new assessment finished `ready` (frame 187,258) and nothing re-read it, so `ensure_campaign_trainer_lead(None)` returned false immediately on
  every retry. **Fix:** with no selected lead the loop now requests a fresh readiness (`trainer_lead_unavailable`, at once, then every 120 frames) and
  prints `CAMPAIGN_TRAINER_LEAD_WAIT`; lead-rotation timeouts, errors and unverified results are now in the normal log. Not yet validated live.
- **Found, not fixed:** (1) training fights that start under the training planner's bound and flee when the lead is hurt (13 of 15 escapes pre-rival);
  (2) the preparation stop rule requires every living member at the target level, so a Lv9 carry is trained while Lv2 members never gain: decided
  (owner, option C) capture preparation is judged by the carry, trainer preparation by the whole party with real rotation; (3) the map warmer declared
  itself done at frame 1 with nothing built (an empty order list counts as done), so it contributed nothing live; (4) the step-gap and preparation-stall
  watchdogs count battle time (decided: pause during battle, do not reset on its boundaries).

### 2026-11-18 — owner's batch after run 6 (built, not yet validated live)

- **Training planner refusal drives recovery** (`_training_declined_needs_recovery`, `modules/modes/campaign.py`): an escape from a training-intent wild fight
  with the lead below full HP requests recovery (`training_planner_declined`, log `CAMPAIGN_TRAINING_DECLINED_RECOVERY`); a lead that fled at full HP was
  refused at its best, so nothing is requested. The old rule (min HP at battle start <= 75%) is unchanged. The call site in `on_battle_ended` has no
  direct behavior test (the pure decision does).
- **Capture preparation is judged by the carry** (`carry_preparation_finished`, `plan_capture_preparation`, `execute_campaign_preparation(carry_rule=True)`): it ends
  when capture coverage is ready or the strongest member reaches the level cap, and it starts unless the carry is already at the cap. Weaker members never hold
  it open. **Consequence to watch:** the carry can now train past the next trainer's top level (the old no-overleveling target) when coverage needs it, as it
  did in run 6 (Mudkip Lv9 to Lv13). Trainer preparation is unchanged (whole living party); making its weak members actually gain experience through rotation is
  not done.
- **Map warmer** retries after a pause when the player's map gives no build order (it declared itself done at frame 1 in run 6).
- **Watchdogs pause during battle** (`modules/game_clock.py`: `battle_started`/`battle_ended`, `active_game_seconds`, `battle_wall_seconds`; capped at 20 game
  minutes per battle): the stall and no-progress watchdogs and the step-gap check exclude battle time; a flee loop is still caught. The step-gap wall-clock
  change has no direct test.
- **Encounter outlook** (`modules/nuzlocke/encounter_outlook.py`, diagnostic only, log `CAMPAIGN_ENCOUNTER_OUTLOOK`): per encounter area, every species with its slot
  share, its chance of being the encounter (the table renormalized over species not owned, Wurmple fractional), a utility score, the target (best species that can
  still happen), the most likely species, the expected utility and a guaranteed species when only one is left. Utility = 0.5 matchup against the next boss's ROM
  roster (offence with its own types, defence against theirs) + 0.3 base-stat potential (own and best of family) + 0.2 type novelty versus the party; the weights are
  constants at the top of the module, not tuned. It never influences the game's random numbers (owner's rule).

### 2026-11-18 — no-overleveling training: planner, schedule and simulator built; live wiring NOT done

Owner's rule (see memory `training-must-not-overlevel-the-sturdy-switch`): never overlevel the sturdy member; independent trainability first, then approach the
targets; the mandatory trainer's top level is a soft constraint; overleveling costs more on a member likely to face the boss, and most past the level cap;
fewer members sharing experience is better; safety (a faint) outranks a ceiling.

- **Built and tested offline** (`modules/nuzlocke/training_plan.py`, `training_schedule.py`; tests `test_training_plan.py`, `test_training_schedule.py`):
  `plan_coverage` picks per-member targets lexicographically (cap overshoot, then trainer-level overshoot, role-weighted; then members sharing experience, total
  levels, redundancy) and rejects plans a trainability check refuses; `choose_assignment` trains a dependent trainee first on an assisted route with the
  partner that has the most headroom, then trainees alone by largest deficit, and reports `NoRoute` instead of overleveling; `may_participate` is the ceiling
  guard predicate; `simulate` runs the schedule on an experience model and records any member passing its target.
- **Offline results on real data** (`tools/simulate_training_plan.py`, `tools/plan_combined_coverage.py`): run 6's party at the Woods: train Wurmple 4 to 8
  alone on Route 102 (16 fights), Mudkip stays 9, coverage 95%; the old single-carry rule trained Mudkip 9 to 13. With only Routes 103/104 available
  (Mudkip 9, Poochyena 2) the cheapest plan is not trainable, so the planner raises Mudkip to 10 as assist budget and trains Poochyena to 10.
- **Not built (a live run should wait for these):** (1) compute the plan inside capture preparation from the real party (members' coverage by level,
  importance from the boss matchup, the trainer's top level, the level cap) and log `CAMPAIGN_TRAINING_PLAN`; (2) enforce per-member ceilings in the battle
  strategy (who may lead or switch in) with a logged safety override; (3) choose the training map and lead from the assignment (trainee-led where it can
  finish fights alone, partner-led only with headroom); (4) end preparation when the plan's targets are reached and re-plan when the party changes.
  The simulator's safety model is the one-hit floor (`assess_training_health`), not the full-fight faint bound the live planner uses, so live behavior can
  still decline fights the simulator accepts.

### 2026-11-18 — no-overleveling training wired into the live preparation (built; NOT yet validated live)

- **Plan at mount** (`CampaignController._plan_capture_training`, `training_plan_runtime.plan_capture_training`): when a capture preparation mounts, the
  plan is computed from the real party (`capture_coverage.coverage_steps`), the area's table, the training maps the campaign can use, the next boss's
  roster, the trainer's top level and the level cap; the simulator checks it can be carried out. Log `CAMPAIGN_TRAINING_PLAN` (targets, covers, flags,
  first assignment, time taken); targets are published by Pokémon identity (`context.campaign_training_targets`) and cleared when the preparation ends.
- **Who leads:** `CampaignPreparationLoopController` takes a `lead_provider` (`_planned_trainee_index`: the planned member below its target with the
  largest deficit that can fight the current map alone). At each loop iteration it rotates that member to the front (`ensure_campaign_trainer_lead`);
  the activity loop exits when the planned trainee changes (checked every 30 frames).
- **Ceiling guard (optional participation only):** a member at or above its target is not chosen as the EXP-tag partner or the level-balance swap
  (`_training_target_blocks`), nor as the planner's rotation partner (`PlannerContext.ceiling_blocked_indices`), and is not a partner when the map is
  switched. Safety switches are deliberately NOT blocked, and `_participants_remain_cap_legal` (which can escape or hand control to manual on a level-cap
  breach) was left alone. A safety switch that overlevels is not yet logged.
- **Stop rule:** a carry-judged preparation also ends when every living planned member has reached its target (`plan_complete`).
- **Not covered by tests:** the closure in `target_reached` (its pure parts are tested), the map-switch partner filtering, and the real emulator flow.
  The simulator's safety model is the one-hit floor; the live training planner uses the full-fight faint bound, so a trainee the plan expects to train
  may be declined live (then the existing training-declined recovery applies). Re-planning on party change happens at each remount only.
- **Dead code removed (2026-11-18):** `BattlePlanner._capture_decision` ended in an unconditional `return`, followed by about 590 lines kept "as a reference"
  for the pre-expectiminimax fact checks (comment: "unreachable by design"). They read an undefined `search_config`. Removed with the unused
  `search_config` assignment in `_plan`; the live path is `_plan` -> `_capture_decision` / `_training_decision` / `_expectiminimax_decision`
  (`_LIVE_SEARCH_CONFIG`: 20,000 nodes, 0.50 s; `_CAMPAIGN_SEARCH_CONFIG`: 9,000 nodes, 1.50 s). Full suite unchanged (2825 passed).

### 2026-11-18 — supervised run 7

- **What worked live:** the warmer (`MAP_WARMER_DONE built=310` at frame 6,477); the Lyle evidence and promotion again; the Woods scene was **completed** (objective moved
  to `complete_rustboro_goods_stolen` at frame 122,790); the planned trainee plan (Torchic to 8, 100% coverage, computed in 0.06 s) and the outlook logs; no frame stall
  over 2.2 s; no `CAMPAIGN_TRAINING_PLAN_FAILED`, no declined-recovery, no lead-wait; trainer sources now evaluate in time (13 trainer battles, more experience across the party).
- **Endless switching in the Lyle fight (fixed, not yet validated live):** about 17 consecutive `RotateLead` turns (Taillow, Wingull, Torchic) against a 3 HP Wurmple.
  Cause: Gen 3 experience goes to every participant (whoever lands the blow is irrelevant) but the search's root only knew the active member, so a member that had already
  taken part looked like a fresh participant, with its cap-headroom value, every turn. The root now starts from the game's participant mask (`gSentPokesToOpponent`,
  read by `_read_sent_pokes_to_opponent`, carried by `PlannerContext.experience_participants`); the search always counts the active member; a member counts once
  however often it switches in, so the incentive for a new participant is one-time and switching back adds nothing.
- **Stuck leaving the Woods (not fixed):** `navigation repeated transition cycle` between the Woods south exit and Route 104 south, then BLOCKED (`CAMPAIGN_NO_PROGRESS`).
  The route to Rustboro must go through the Woods north exit (14,5)/(15,5); the plain path passes (7,14), inside James's sight (James at (4,14), range 3), and with him
  blocked the north exit is unreachable (tile geometry, approximate). The scripted-route evidence only runs for `ActivateTrigger` goals, so a failed trainer-safe
  cross-map search proved nothing and no one was promoted. **Next:** generalize the live evidence to cross-map goals of objectives that must cross the trainer.
- **Slowdown walking back to the Oldale Center (not fixed):** `_LazyStaticTileMapping._load` re-copies the static model (maps passed as `static_models`) and re-merges the observed
  tiles on every tile lookup (`_observed` never changes after `__init__`). Fix: return the built model on later calls.


### 2026-11-18 — experience incentive follows the real split (not yet validated live)

- **Why switch twice in the replay:** the incentive summed each participant's cap headroom, so a third and fourth participant each added value that the split never delivers.
- **Changes:** (1) the publisher gives a member at or above its planned training target an experience value of 0 (`_training_target_blocks`), same as one at the level cap;
  (2) `SearchConfig.experience_participant_limit = 2`: the search counts only the two largest gains (the member that began the fight plus one voluntary switch), so at most one
  experience switch per foe; (3) each participant's gain is `min(reward / participants, value)`, so the incentive is the real split experience, and extra participants dilute it.
- **Replay (`tools/replay_switch_loop.py`):** everyone can use their share -> attack; Torchic at target -> attack; the active Wingull at target -> one salvage switch then attack;
  Wingull and Torchic at target -> attack; search forgetting participants -> attack. Full suite: 2841 passed, 38 skipped.
- **Open:** a safety switch that overlevels is not logged; the plan is re-computed only on remount.

### 2026-11-18 — travel-route cut evidence (Woods to Rustboro; not validated live)

- **Change:** when every observed exit toward a map target fails under AVOID (`_observed_exit_goal`, capability path, not the background worker), the capability probes
  the hazard trainers of the current world with the same navigator (`_publish_travel_route_evidence`, reusing `find_forced_trainers`). A proven cut is published as
  `context.campaign_scripted_route` with `travel=True`; `_scripted_route_evidence_risks` now accepts travel evidence for any objective (scripted evidence still only for a
  mandatory-battle objective), so the existing promotion and readiness gate apply. While a cut is proven the indirect-exit fallback is skipped, so the bot waits for the
  controller's promotion instead of wandering between exits. Evidence is cleared when an exit becomes reachable again, and a cleared trainer is never promoted again.
- **Bounds:** probes run once per failed search, at most every 5 s of wall time, within a 4 s budget; an exhausted budget proves nothing. Log line: `CAMPAIGN_TRAVEL_ROUTE_EVIDENCE`
  (`forced`, `probed`, `jointly`, `timed_out`).
- **Not changed:** when no trainer is proven (probes find no restoring allowance), nothing is promoted and the old behaviour stands (exit fallback, then the transition-cycle
  detector and `CAMPAIGN_NO_PROGRESS`). That case is not yet reported as "blocked by trainers" because nothing proves trainers are the cause.
- **Validation so far:** pure fixtures only (`tests/test_travel_route_evidence.py`, fake navigator). An offline reproduction on the real Woods geometry was not achieved: the cross-map
  planner also adds Route 104's static templates (Billy, Cindy) so its probe answers a different question, and a local north-exit goal needs the exact warp and destination.
  **Next:** confirm on the live Woods exit that the local probe names James (or whichever trainer cuts the exit).

### 2026-11-18 — supervised run 8 (windowed, `-t`, 30 min; failed: `CAMPAIGN_NO_PROGRESS`, frame rate dips)

- **What worked:** the Woods scene completed again; the rotation trained safely; the Lyle fight produced no switching loop (24 battle-switch entries in the whole run).
- **Woods to Rustboro loop (fixed, not yet validated live):** the bot cycled Woods south exit (17,38) <-> Route 104 (11,38) and then stood in BLOCKED until `CAMPAIGN_NO_PROGRESS`.
  The travel-route probe fired once, on Route 104 (`forced=()`, correct: that half is cut off by geometry), and never in the Woods because the south door still planned.
  **Fix:** the probe now runs when the route-aligned exits (the world route's own next edge) all fail, even if another exit plans; a proven cut also discards the non-aligned exits.
  `find_forced_trainers` asks the joint question first (allowing every candidate; one search when the cut is geometric), then singles, then reduces a joint cut to a minimal set;
  `MAX_PROBED_TRAINERS` is 12. Mutation-checked (old trigger fails `test_a_cut_aligned_exit_is_probed_even_though_another_exit_still_plans`).
- **Torchic Lv8 -> Lv13 during the Aqua Grunt preparation (fixed, not yet validated live):** the per-member plan only existed for capture preparation; the trainer preparation's ceiling (trainer max + margin, 9)
  only ended preparation when the lowest member reached it. `_publish_trainer_preparation_targets` now gives every member the ceiling as its target at the trainer mount (log: `CAMPAIGN_TRAINER_PREPARATION_TARGETS`),
  so a member at or above it is worth zero experience in the search, is never a partner, and is not the planned lead; the weak members are the trainees (`desired_trainee_index`, viable alone only).
  **Known limit:** when no member below the ceiling can fight the map alone, `desired_trainee_index` returns `None` and the natural lead keeps leading, so Torchic can still gain there. An assisted-lead fallback is not built.
- **Standing still before the Lyle fight (not fixed, diagnosed from the log):** the controller idles with `trainer_assessment_pending` while background assessments run.
  The Aqua Grunt checkpoint was assessed about 12 times at 2.4-5.6 s wall each (`wall_s` in `BACKGROUND_ASSESSMENT_DONE`), and two ROM-checkpoint assessments (`rom:BPEE0:114`, `rom:BPEE0:616`) took 25-26 s wall (16-17 s CPU) each,
  during which the bot stood still at 500+ fps. The frame-stall sampler does not see this (frames keep running). **Open:** why the grunt assessment re-runs (cache key), why the two ROM assessments cost 25 s, and whether the controller should keep doing something useful while one runs.
- **Rendering and navigation stalls:** `tkinter.update_idletasks` stalls of 1.7-1.8 s (windowed with `-t`; unconfirmed link to `-t`), and 0.8-0.9 s `_observed_exit_goal` planning where `_is_undesirable` scans every trainer trigger for every tile
  (precompute one hazard set per search). Not fixed.

### 2026-11-18 — trainer assessment latency (run 8's standstill before the Lyle fight)

- **Cause, reproduced offline** (`/tmp/lyle_assess.py` pattern: Lyle's four Lv3 Wurmples against run 8's six-member party): the assessment ran one expectiminimax search per (foe slot x member), so four identical Wurmples cost 24
  searches for 6 distinct answers (14.8 s cold), and the live-assessment key includes every member's exact HP, so any HP change repeated all of them. One of the six lines (Shroomish Lv6, ~5,000 nodes) alone costs 2.3 s,
  and the two-per-assessment deep search can burn its full 6 s slice on it without settling.
- **Change (`modules/trainer_readiness.py`):** a per-assessment memo shares identical lines within one assessment, and a persistent line cache (`_line_cache`, 4,096 entries, cleared with `clear_live_assessment_cache`)
  shares a member's line across assessments while that member's exact state and the foe are unchanged. A result cut short by the assessment's own remaining wall time is never kept; a deeper search that could not settle is.
  Offline: cold 14.8 s -> 5.3 s (same status and reason); same party again 0.00 s; a member whose HP did not change costs nothing; a member whose HP changed pays for its own lines (up to 8 s for the Shroomish line,
  because the freed deep-search allowance goes to it). `tests/test_readiness_line_cache.py` (mutation-checked).
- **Not done:** the assessment still runs on one thread (wall 1.3-1.5x its CPU time in run 8 from GIL contention); the controller still idles during `trainer_assessment_pending`; a deep search that cannot settle a line still costs
  its 6 s slice once per distinct member state; the assessment is only requested once the checkpoint is on the objective, not ahead of time. The `rom:BPEE0:114` assessment (25 s in run 8) was not reproduced (its trainer was not identified).

### 2026-11-18 — assessment latency, second pass (all offline; not yet validated live)

- **`rom:BPEE0:114` is Cindy (Route 104, one Lv7 Zigzagoon).** Reproduced offline with run 8's party: 18.5 s cold serial. The cost is not the foe count: Shroomish's short search alone is ~4.9 s (13,650 nodes) and two deep searches take 4.7 s and 5.5 s.
  The search engine itself is flat-profiled (state copies, hashing, `_is_bide_move`, damage resolution); a 20-30% micro-optimization was not attempted.
- **Matchups now run on the worker pool in parallel (`_prefetch_lines_parallel`).** The background assessment passes the pool's executor (`set_line_executor_provider`, wired in `modules/main.py`; `SourceEvaluationPool.executor()` and `.warm()`,
  workers are started and import the readiness module at startup). All distinct short searches run at once; the deep search is granted in the same order and with the same allowance of two as the serial path, but each deep search starts as soon
  as its own short search is known (pipelined), so the wall time is the longest chain, not the sum. Real spawn workers, cold, identical `BattleReadiness` to the serial path field by field:
  Cindy 18.5 s -> 6.3 s, Lyle 5.4 s -> 2.3 s, Aqua Grunt 1.3 s -> 0.66 s. A first version without the allowance was slower for cheap assessments (Lyle 8.3 s) and was replaced.
  Anything the pool cannot do (broken pool, a job that does not report in time) is left to the sequential loop, which keeps its own budget handling. Running on processes also removes the GIL contention that made run 8's assessments 1.3-1.5x their CPU time.
- **Prefetch (`modules/nuzlocke/readiness_prefetch.py`, hooked at the top of `CampaignController._step_impl`):** every 3 s of wall time, with background assessment on, the first uncleared mandatory checkpoint in campaign order (roster resolved,
  never skipping ahead) is assessed against the live party with the gate's own arguments (`projected_trainer_experience`), so on arrival the gate finds a whole-party cache hit, or only the members whose state changed are searched again.
  Bystander trainers (Lyle, James, Cindy) are not prefetched: they are only known once route analysis or the evidence names them; they benefit from the line cache and the pool.
- **Not built, deliberately: keeping the controller busy during `trainer_assessment_pending`.** The standstill is the safety boundary the controller documents ("a mandatory trainer with no resolved roster is a hard safety boundary ... do not mount
  either the original capability or a generic trainer route"): moving on before the gate answers could carry the bot into the trainer's sight line. The wait is shortened instead (pool, line cache, prefetch).
- **Unknown until a live run:** the emulator's frame rate while up to six worker processes are busy (`default_worker_count` leaves two cores), and whether the prefetch's gate call matches the gate's key for every checkpoint (the grunt's does by construction;
  other known checkpoints use the same registry party).

### 2026-11-18 — supervised run 9 (windowed, `-t`; stopped by the user's go-ahead after an encounter-flee stretch)

- **What worked:** assessments came back in 0.02-2.0 s (run 8: 3-25 s) with `cpu_s=0.00` on the assessment thread (the work ran on the pool); the capture preparation and trainer targets logged
  (`CAMPAIGN_TRAINER_PREPARATION_TARGETS`); `CAMPAIGN_TRAVEL_ROUTE_EVIDENCE` fired twice at Littleroot with `probed=()` (harmless, noisy). Not reached before the stop: the Woods exit, Lyle, James, the Aqua Grunt scene (the Woods scene objective was just starting).
  The stop came from a stale reading: by the time the process was killed the bot had already left the flee stretch (preparation ended on `CAMPAIGN_PREPARATION_READY`) and was on the Woods scene objective.
- **Where Treecko's levels came from** (log `EXP gained` lines; captures grant none): Lv5-7 two early wild training fights and rival May; Lv7 -> 8 Calvin's trainer battle (58 EXP); Lv8 -> 9 Tiana's and Allen's trainer battles (80 and 62 EXP, Poochyena 25 of each); Lv9 -> 10 during the preparation.
  The plan only holds members back while a preparation is mounted, so route trainer fights are not covered by it. Not changed.
- **The flee stretch (fixed, not yet validated live):** `plan_capture_training` called a member independent when it survives the map's worst hit (`viable_when_healed`). The live training decision (`choose_training_fight`) takes a fight only when the lead can FINISH it within the faint bound, so
  the planned trainee (Wingull Lv3: finishes 4% of Route 102's table by encounter rate; Poochyena Lv4 4%, Zigzagoon Lv3 24%, Shroomish Lv6 55%, Treecko Lv9 100%) fled 42 of the first ~65 encounters while Treecko, at its target, was blocked as lead and partner.
  `modules/nuzlocke/training_independence.py` (`assess_trainee`, `finish_share`) asks the live decision's own question of each species in the map's wild table; a member is independent only above `SOLO_MINIMUM_SHARE` (0.5). It is the default `health` of the plan and of `_planned_trainee_index`.
  Offline, run 9's states: Treecko Lv9 -> old plan "Wingull trains alone to 8", new plan "Treecko trains alone to 10, flagged `exceeds the next trainer's level`"; Treecko Lv8 -> old "Zigzagoon alone", new "Wingull assisted by Treecko (headroom 1)" with Treecko's target raised to 9.
  The restore-the-old-rule mutations of both call sites are caught by tests (`tests/test_training_independence.py`, `tests/test_training_wiring.py`).
- **Loop breaker (observation, `modules/nuzlocke/training_stall.py`):** the preparation loop counts consecutive encounters in which the party's total experience did not change while a plan's targets are active; after 6 it releases the targets (members at their targets may fight again)
  and logs `CAMPAIGN_TRAINING_TARGETS_RELEASED` with the reason. It bounds what any plan/live mismatch can cost; it does not replace fixing the plan.
- **Not done:** the plan is still computed once per mount (it does not account for trainer-fight experience gained while preparing); the travel-evidence log line still prints when there are no hazard trainers to probe; the GUI render stalls (`tkinter.Misc.update`, 15-60 fps stretches) are not investigated further (candidate: an adaptive render throttle).

### 2026-11-18 — reserve floor (owner policy; not yet validated live)

- **Policy (owner, 2026-11-18):** every member should be roughly as high as the top wild level in the immediate area, and within about five levels of the carry. Real top levels (ROM tables): Route 101 Lv3, Routes 102 and 103 Lv4, Route 104 Lv5, Petalburg Woods Lv6.
- **Implementation (`modules/nuzlocke/training_reserve.py`, wired in `plan_capture_training`):** floor = min(level cap, carry, max(area top, carry - 5)), where "area" is the objective's own wild table.
  It is the second stage of the plan, not part of its cost: after coverage is decided, each member below the floor (weakest first) is raised as far as `simulate` can carry out without anyone passing their target (`ReserveOutcome`: raised / skipped with reasons);
  a member that cannot be raised is skipped and logged, never forced. The plan's `describe()` (the `CAMPAIGN_TRAINING_PLAN` line) now ends with `reserve_floor=N raised=[...] skipped=[...]`.
  `routes_at` caches the trainability answer per (member, level, map): without it the reserve search took 4-7 s; with it a plan is ~0.2 s.
- **Offline, run 9's party** (Treecko, Poochyena Lv4, Wingull Lv3, Zigzagoon Lv3; the Woods objective): Treecko Lv9 -> floor 6, Wingull 3 -> 6 and Zigzagoon 3 -> 5 raised, Poochyena skipped (no route it can finish alone and no partner with headroom left); Treecko Lv8 -> floor 6, nothing raised
  (the carry's own headroom is 1, which the coverage plan already uses), Zigzagoon and Poochyena skipped with that reason.
- **Known limit:** an assisted route needs a partner with headroom and the reserve stage never raises the carry's target, so a bench that cannot finish fights alone stays low when the carry has no room; a lower-level training map the weak members can finish alone (Route 101) would fix that,
  but only the maps the planner is given are considered. Trainer preparation already lifts every member to its ceiling and is unchanged. The floor is not importance-weighted.

### 2026-11-18 — supervised run 10 (headless; ended by `CAMPAIGN_NO_PROGRESS` after ~7 min)

- **Timeline:** the run reached the Woods, assessed Lyle and James, completed the Aqua Grunt scene and moved to `complete_rustboro_goods_stolen`. Starter Mudkip reached Lv11; the plan log showed the reserve floor working
  (`reserve_floor=6 raised=[Jolynn 2->6, Chandra 3->6]`, later `Chandra 3->4 ... skipped=[Chandra: raised only to 4 of 6]`). No `trainer_assessment_pending` standstill: 36 assessments, median 1.97 s, a few grunt ones 5.6-7.5 s (the unresolved-line deep searches), with 0.0 s CPU on the assessment thread.
- **The travel-route probe worked in the Woods:** `CAMPAIGN_TRAVEL_ROUTE_EVIDENCE: target=(0, 3) map=Petalburg Woods forced=('trainer:Petalburg Woods (24, 11):10',)` (James). On Route 104 it correctly proved nothing (`forced=()`, six probed).
- **Then the gate went `UNKNOWN: TRAINER_BATTLE_UNKNOWN` ("Waiting for mandatory trainer roster")**, later `CONTINUE: PARTY_HEALTHY`, then six `NavigationError: No legal route ... SemanticTarget(MAP (0, 3))` tactical failures and the 240 s no-progress stop at (26, 23).
  Cause found for the first step (fixed, not yet validated live): James is far west of the camera, so there is no live object and no script symbol, and the roster resolver (`trainer_checkpoint_for_source`) needs one. The evidence also names him with the static template's spelling
  (`trainer:Petalburg Woods (24, 11):10`), not the live object's (`trainer:(24, 11):10`). `trainer_checkpoint_for_route_risk` (used only by `_encounter_stage_checkpoint_for_id`, i.e. route-risk promotion) now falls back to the ROM's static map template by map and
  local object id, accepting either spelling (`parse_trainer_affordance`): offline it resolves James (two Lv6 Nincada), Lyle and Cindy from either id. Ordinary `trainer_checkpoint_for_source` is unchanged (a global fallback changed preparation behavior in tests).
  An unresolved proven risk is now logged once as `CAMPAIGN_ROUTE_RISK_UNRESOLVED`.
- **Not explained (needs the next run's log):** why the gate later flipped to `CONTINUE: PARTY_HEALTHY` with the evidence apparently no longer applied; whether engaging James then works (prepare, walk to him, fight); the six failed MAP-goal plans and the standstill after them.
- **Frame stalls, headless:** none over 1.7 s, so the window is not the only cause: battle searches (1.5-1.6 s, within the campaign budget) and `training_maps.has_encounter_tiles` reading every tile of every nearby map on the frame thread (1.7 s three times).
  `has_encounter_tiles` is now cached per map (static ROM data; an unreadable map is not remembered). `CAMPAIGN_CONTROLLER_SLOW_STEP` events: none.

### 2026-11-19 — supervised run 11 (headless; ended by `CAMPAIGN_NO_PROGRESS` at the same spot as run 10)

- **Same stop:** Petalburg Woods (26, 23), `complete_rustboro_goods_stolen`, after ~7 min. Assessments: 48, median 0.14 s, max 2.77 s; no `CAMPAIGN_CONTROLLER_SLOW_STEP`; frame stalls max 1.6 s; `RunAway` 15 vs `UseMove` 64 (no flee loop);
  no `CAMPAIGN_ROUTE_RISK_UNRESOLVED`; no `CAMPAIGN_TRAINING_TARGETS_RELEASED`.
- **Progress from run 10's fix:** the snapshots now show James as a known fact with his roster (`JAMES (rom:BPEE0:621)`, Nincada Lv6), the gate waited on his assessment (`readiness assessment calculation pending`), and the controller then promoted
  `EngageTrainer('trainer:(24, 11):10')` (the failing tactical goal in `CAMPAIGN_TACTICAL_EXCEPTION`).
- **Why it still stalled (fixed offline, not yet validated live):** the engage goal carries the registry's id spelling (`trainer:(24, 11):10`) while the world's static template trigger for an out-of-camera trainer carries the name spelling
  (`trainer:Petalburg Woods (24, 11):10`; `ObjectObservation.trainer_id` formats `location[0]`, a tuple for live objects and a map enum for static templates). `EngageTrainer` was matched by exact string at seven sites, so nothing could satisfy it.
  `modules/trainer_identity.py` (`trainer_ids_match`, `parse_trainer_affordance`; the checkpoint registry reuses the parser) now compares by map and local object id; used in `navigation.py` (5 sites) and `agent_control.py` (2).
  Offline, the real navigator reaches an `EngageTrainer` built from the registry id for a trigger spelled either way; reverting the matching fails exactly the name-spelling case (`tests/test_trainer_identity.py`).
- **Observability:** `CAMPAIGN_TACTICAL_EXCEPTION` now carries `where=` (the six innermost calls). Its MAP-target `No legal route` message under an ENGAGE goal is still unexplained: the real planner finds a 106-action route Woods -> Rustboro from (26, 23) under ENGAGE
  (`/tmp/repro_engage.py` pattern), so the live error's cause should be visible in the next log.
- **Open:** whether engaging James now works end to end (walk to him, fight, then continue to Rustboro); the ids elsewhere (cleared-trainer sets keep both spellings as aliases) were not audited.

### 2026-11-19 — supervised run 12 (headless; the bot handed itself to manual mode at the Aqua Grunt fight)

- **What happened:** the run reached the Woods scene (38 assessments, median 0.2 s; no controller stall events; `reserve_floor=6 raised=[Jack 2->4]`). In the Aqua Grunt fight (Poochyena) with Torchic at 24/29 and poisoned the planner chose
  `UseItem(Antidote -> Torchic)` four times with HP frozen at 24/29; the progress guard (`BATTLE SAFETY STOP: no observable progress after repeated identical actions`) then called `set_manual_mode()`, which slows emulation to 1x, turns video on and sent a desktop
  notification that blocked the main thread for 3.6 s (the run's worst frame stall; fps 0-1 windows, then ~60 fps in `Manual`). The `where=` for the MAP-target error never appeared (the Woods exit was not reached).
- **Why the Antidote did nothing (fixed, not yet validated live):** the executor revalidates a planned item at the menu boundary (`_battle_item_target_has_effect`) and discards it as stale when it has no effect on the target. Its table listed Antidote's statuses as
  `{"poison", "badly poisoned"}`, but `StatusCondition.Poison.value` is `"poisoned"`, so plain poison never matched: the action was discarded and replanned with no input, no turn passed, the planner (which normalizes the status) chose it again, and the guard stopped the bot.
  Plain-poison Antidote has therefore never worked in battle. The same split hid `Parlyz Heal` (this game's name; the tables said "paralyze heal") from both executor and planner, and `nuzlocke_level_balancing` compared a raw status value with the planner's normalized set.
  `modules/battle_item_effects.py` is now the one definition (`STATUS_CURE_ITEMS`, `normalize_status`, `item_cures_status`) used by the executor, the planner (`_recovery_item`) and the strategy; a consistency test asserts that for every status and every medicine the executor accepts exactly what the planner credits, and
  reintroducing the raw comparison fails three tests. The executor also logs `BATTLE_ITEM_REJECTED_REPEATEDLY` (no debug flag) on the second rejection and each doubling, with HP and status as it saw them.
- **How Torchic got poisoned:** a wild training fight against a Wurmple (Poison Sting): `party slot 0: 'Healthy' -> 'Poison'` at 19/29. After that fight the bot walked on and field poison took it from 13/29 to 7/29 before the scripted grunt fight started with it as lead.
  **Open:** why recovery (an Antidote or a Center) was not chosen between the wild fight and the grunt fight. The log has no campaign snapshot or readiness line in that stretch; the readiness code recognizes `poison`/`poisoned` correctly (`POISONED_PARTY` is a hard recovery reason), so it is not the same spelling slip. Needs the readiness inputs at that boundary.
- **Notification:** `desktop_notification` now sends with `block=False`.
- **Supervisor (`tools/supervised_run.py`):** `manual_mode_entered` (an event whose `bot_mode` is `Manual` after the campaign had started; boot-time `Manual` does not count) stops a run ("bot switched to manual mode") and fails the invariants.
  Checked against run 12's real log (flagged first) and runs 10-11 (not flagged).

### 2026-11-19 — supervised run 13 (headless; ended by `CAMPAIGN_NO_PROGRESS` at the same spot as runs 10-12)

- **Result:** stopped at Petalburg Woods (26, 23), `complete_rustboro_goods_stolen`, after ~7 min. 43 assessments (median 1.29 s, max 6.1 s grunt), no `CAMPAIGN_CONTROLLER_SLOW_STEP`, frame stalls max 1.8 s, `RunAway` 12 vs `UseMove` 68, no manual-mode switch, no
  `BATTLE_ITEM_REJECTED_REPEATEDLY`, no Antidote use (nobody was poisoned; the Antidote fix is still unvalidated live), `reserve_floor=6 raised=[none raised]`.
- **The `where=` named the call:** the MAP-target `No legal route` came from `_trainer_exposure_tactical_loop:1264`, its "approach the trainer's map" step (`SemanticTarget.map(target_map)` under AVOID of the trainer).
- **Root cause (fixed, not yet validated live):** `_trainer_map_for_goal` found a map only through the registry (`trainer_checkpoint_for_id`, story trainers only) and otherwise returned the objective's DESTINATION. For a trainer promoted from route analysis (James) that is Rustboro,
  not the Woods, so the loop planned a route to Rustboro with James avoided, which does not exist; it failed every retry (runs 10-13). The trainer's map is now parsed from its id first (either spelling, `parse_trainer_affordance`), then the registry, then the objective.
  Test: `tests/test_trainer_map_for_goal.py` (reverting the parse fails both id spellings).

### 2026-11-19 — poison: Center when the walk is survivable, bag cure when it is not (owner policy; not yet validated live)

- **Policy (owner):** the Center is fine, and saves a consumable, when a navigable path exists that will not kill the poisoned Pokémon; otherwise cure it from the bag.
- **Why the bot walked poisoned in run 12:** the planner picked a Center stop whenever a reachable Center existed and used a bag cure only when none did; the preparation loop healed only by walking to a Center. Torchic (13/29, poisoned) walked toward James
  (the engage route was found, 52 actions) and into the grunt fight at 7/29 with Antidotes in the bag.
- **Rule (`resource_policy`: `poison_ticks_over`, `poison_walk_survivable`, `poison_cure_item`):** Gen 3 field poison is 1 HP per 4 steps (+1 boundary tick); a walk of N steps is survivable when every poisoned member keeps at least `max(4, 25% of max HP)` after the ticks.
  An unmeasured walk is not survivable. The 25% margin is a default (it also has to cover poison ticks during a fight on the way).
- **Planner (`campaign_planner._poison_cure_stop`):** for `POISONED_PARTY`, when the walk to the shortest reachable Center is not survivable and the bag holds a cure, the recovery stop is a `field_item` stop at the current tile (HP recovery stays a separate decision);
  otherwise the Center route stands (flagged `center_walk_at_risk` when there is nothing to cure with). **Preparation loop:** after each battle a living poisoned member is noted; before walking on the loop runs `_respond_to_poison_in_preparation`,
  which cures from the bag or answers `"center"` (the loop then heals there). Both log `CAMPAIGN_POISON_CHECK` (poisoned members' HP, Center steps, survivable, cure, choice).
- **Both poison types:** Antidote cures regular and toxic poison in every layer (battle executor and planner share `battle_item_effects`; the field policy canonicalizes `poisoned`/`bad_poison`/`badly poisoned`); tests cover both through the planner, the field policy and the loop.
- **Not covered:** a controller step that mounts an `EngageTrainer` route while the party is poisoned, without a fresh readiness decision (run 12's walk toward James). The `CAMPAIGN_POISON_CHECK` lines will show whether the gate decides in that case.

### 2026-11-19 — trainer id spellings, second pass (offline; not yet validated live)

- **Audit:** after the engage-goal fix, ten more places compared a trigger's, object's, fact's or checkpoint's trainer id to a trainer id by exact string (the staging hazards in `_trainer_staging_location`, route-risk checkpoint and script lookups, the encounter-stage
  and preparation-status trainer sources, the trainer-fact lookup on promotion in `campaign.py`, `resource_runtime`'s script/trigger/object matching). All now use `trainer_ids_match` (the registry's exact `trainer_checkpoint_for_id` is deliberately unchanged: a tolerant registry lookup
  would change which story trainers preparation resolves). `tests/test_trainer_lookups_across_spellings.py`; reverting the `_trainer_script_for_id` trigger comparison fails it.
- **Log noise:** `CAMPAIGN_TRAVEL_ROUTE_EVIDENCE` is no longer printed when there was no hazard trainer to probe (it printed in houses every run); a probe that found trainers still logs, `forced=()` included.

### 2026-11-19 — easier maps for weak members (owner's option 2): built, and it does not help this party

- **Built:** `rank_training_maps` now judges a trainee (and a partner leading for it) by `assess_trainee` (can FINISH the fights), not survive-only; training-map candidates come from near the objective AND near the map the bot stands on, including that map itself
  (`nearby_encounter_maps_from`, `choose_training_map_options(also_from=...)`, `plan_capture_preparation(current_map=...)`; the controller passes `_current_training_origin()` to both the preparation choice and the plan's map set).
- **Finding (offline, real Route 101 table, run 13's party):** Zigzagoon Lv3, Poochyena Lv4 and Wingull Lv2 finish 0% of Route 101's table alone under the 3% faint bound (Route 102: 25%, 4%, 4%), so adding Route 101 changes no plan (reserve floor 6, nobody raised).
  Cause: a Lv3 Tackle user needs 6 turns to KO a 16-HP Lv3 wild and takes 3-4 per turn against its own 15 HP: faint probability 97-100% under the model's lowest-damage / strongest-move assumptions. Level-matched weak members cannot train alone safely on any early map;
  they need a partner doing the fighting, and that partner gains experience too (headroom). Options not yet chosen: let the floor raise the carry's target a little (flagged); accept a looser bound for a bench member's solo fights; or a different bench policy.

### 2026-11-19 — readiness re-read after every battle before a trainer is exposed (owner rule; not yet validated live)

- **What already existed:** `CampaignMode.on_battle_ended` calls `request_readiness_recheck("battle_ended")` for every battle outcome (a flee included), which invalidates the scheduler cache and sets the refresh flags.
- **The gap:** nothing tied the final trainer engagement to that. `_trainer_exposure_tactical_loop` engaged as soon as a lead index existed, on a `campaign_trainer_readiness` that could predate the latest battle (run 12: a poisoned, hurt Torchic walked toward James), and a mounted loop keeps walking while a new evaluation is pending.
- **Change:** the controller counts battle ends (`_battle_epoch`, bumped only by the `battle_ended` recheck) and records the count a COMPLETED, non-pending readiness evaluation had seen (`_readiness_epoch`, set in `_note_readiness_evaluated` where `context.campaign_readiness_diagnostic` is assigned).
  The exposure loop holds before rotating the lead or engaging while the two differ (re-requesting a recheck every `_LEAD_UNAVAILABLE_RECHECK_FRAMES`, logging `CAMPAIGN_TRAINER_EXPOSURE_HELD`); a fresh RECOVER or PREPARE decision unmounts the loop, only a fresh "go" lets it continue.
  `tests/test_readiness_after_every_battle.py` (removing the hold, or the counter bump, fails it). **Not covered:** poison that ticks during a walk with no battle (the planner's poison rule covers that case once readiness runs).

### 2026-11-19 — bench chain: share each fight among several bench members, spend the starter's room inside its level (not yet validated live)

- **Owner's call:** chain bench members through a fight, each only has to survive a switch-in hit (otherwise it is left out); loosen the faint bound to 5-10%.
- **Bounds (training only; captures keep 3%):** `CaptureConfig.training_max_active_faint_probability = 0.05` (used by `choose_training_fight`, so also by `assess_trainee`/`can_finish_wild_fight`), `ROTATION_MAX_PARTNER_FAINT = 0.05`
  (no-backup 0.01), `CHAIN_MAX_SWITCH_IN_FAINT = 0.05`. This does NOT unlock weak members' solo fights: their failures sit at 97-100% faint (a Lv3 Tackle user needs 6 turns against a 16-HP wild and takes 3-4 a turn), nowhere near the bound.
- **Chain (`battle_capture_planner._choose_chain_member`, `_rotation_may_continue`):** in the wild training rotation, when a finisher is reachable, bench members that survive one entry hit (hp above the worst hit and entry faint <= 5%), are not at their target, not already sent out against this foe
  (the sent-out mask) and not recently switched, enter first, lowest level first, up to `TRAINING_MAX_PARTICIPANTS = 4` (lead + chain + finisher: the finisher's share is 1/4). A switch streak is allowed only while every switch brought in a new participant (ping-pong A -> B -> A is refused).
  `PlannerSwitch` gained `level` and `exp_room`. Wild training fights only: not trainer fights, not capture fights.
- **Experience room inside a level:** `may_participate`/`blocked_party_indices`/`_training_target_blocks` used levels only, so a Lv8 starter with target 8 was out entirely although it had ~100 points left before Lv9. A member at its target now counts as able to assist while its room
  (`exp_room_at_target`) is at least `MIN_EXP_ROOM_TO_PARTICIPATE = 20`, and the finisher/chain steps additionally require room >= reward / participants (`_room_covers_share`) so a fight never pushes it over. The schedule models this: `choose_assignment(room=...)`,
  `simulate(start_exp=...)`, `TrainRoute.chain`, and the plan passes members' real `total_exp` (without it the plan falls back to whole levels, as before).
- **Offline result (run 13's party, real species and tables):** Mudkip Lv8 (target 8, never leveled), Zigzagoon 3 -> 4 and Wingull 2 -> 4 raised; Poochyena stays (the starter's ~94 points of room are spent). Before: nobody raised. `tests/test_training_exp_room.py`, `TrainingChainTests`; mutation-checked.
- **Not covered:** diverting experience in trainer fights (the generic search keeps `experience_participant_limit = 2`); the live preparation loop's lead selection is unchanged (the planned trainee leads, the chain starts when it cannot finish); whether the real fight flow matches the model is the live run's question.

### 2026-11-19 — trainer fights: a second bench member between the free EXP tag and the finisher (owner: only if it makes no unsafe choice; not yet validated live)

- **Why the search cap was not the lever:** with `experience_participant_limit` 4, 2, switch penalty 35, 10 or 0, the generic search never chained a bench member in a trainer fight (offline replay): its experience term is the total that reaches members able to use it, so a starter using its
  share scores the same as a bench member. The cap is 4 for campaign fights now (harmless, committed separately); it creates no incentive by itself.
- **What exists:** the free-entry EXP tag at a trainer's replacement prompt (on by default): one weak member enters with no foe hit and leaves on its first action, the finisher takes the hit at `_EXP_TAG_FINISHER_MIN_SURVIVAL_PROBABILITY = 0.97`.
- **Change (`nuzlocke_level_balancing`):** `_choose_chain_tag` picks a second bench member that goes between them; `_continue_exp_tag_line` (extracted unchanged from `decide_turn`) takes the chain step only if `_chain_step_is_still_safe` re-validates it that turn, otherwise it goes straight to the finisher exactly as before.
  Safety, all mutation-checked: the chain member (it takes the foe's hit, unlike the free tag) must clear the SAME 97% bar as the finisher (not looser; the 5% training bound was deliberately NOT applied to trainer fights); the swap-out hazard check for leaving again; the ordinary switch guard; the level-cap
  projection with all four participants; not at its planned target; not already sent out against this foe; the line must still end with the same finisher after the chain turn; `context.campaign_allow_exp_chain = False` opts out. The starter's share of a foe drops from a half to a third.
  Logs `NUZLOCKE_EXP_TAG_CHAIN`. Tests: `tests/test_nuzlocke_battle_strategy.py` (`_free_entry_chain`, 8 cases).
- **Not covered:** only trainer replacement prompts (not a trainer's first foe, not mid-fight switches); one chain member (three participants plus the starter, not four); the live flow is the next run's question.

### 2026-11-19 — supervised run 14 (headless; ended by the supervisor's manual-mode rule)

- **Woods fixed (live):** `CAMPAIGN_TRAVEL_ROUTE_EVIDENCE` named James, the bot fought Lyle, James and the grunt, completed the scene and went on to Route 104's north trainers (Winston, Rick). No Woods stall, no `NO_PROGRESS`, no flee loop (`RunAway` 16 vs `UseMove` 95),
  no controller stall (no `CAMPAIGN_CONTROLLER_SLOW_STEP`; the only idle events are the final stop), frame stalls max 1.9 s, assessments median 1.5 s with a grunt max of 8.8 s. Mudkip reached Lv14.
- **Stop (a boundary, not a bug):** the Route 104 north trainers Gina & Mia are a DOUBLE battle (Seedot + Lotad, trainer 483); the route evidence proved the pair jointly unavoidable, the bot engaged, and the campaign search stopped with
  `double-battle root ownership is not represented by the single-battle planner` (manual review). **Open decision:** support double battles, or find a route/policy around them.
- **The bench never took part (my wiring gap, fixed offline, not yet validated live):** zero wild chain decisions, zero `NUZLOCKE_EXP_TAG_CHAIN`, experience Mudkip 1,560 over 38 fights vs Poochyena 52 and Zigzagoon 25 (one fight each). The chain only starts when the lead cannot finish a wild fight, but
  `desired_trainee_index` only named a lead that could train ALONE, and no bench member can, so nobody was put in front and the starter finished everything. `desired_trainee_index(assisted=...)`: when nobody can train alone, the lowest-level member that survives an entry hit
  and for which a finisher with room exists leads (`_planned_trainee_index`). Tests in `tests/test_training_targets.py` and `tests/test_training_exp_room.py` (run 14's party with real species); removing the wiring fails the latter.
- **No poison events this run** (`CAMPAIGN_POISON_CHECK` never fired), so the poison policy and Antidote fix remain unvalidated live.

### 2026-11-19 — supervised run 15 (headless, 446 s, supervisor stop at the double battle) and double-battle support (not yet validated live)

- **Run 15 (live):** from a fresh start the bot cleared Petalburg Woods and Route 104's first trainers and reached Gina & Mia in about 7 minutes of wall time at `-s 0`. It stopped there on the old `CAMPAIGN EXPECTIMINIMAX STOP` (double battle), as predicted. No `NO_PROGRESS`, flee loops
  (about 10 flees, 87 move actions, all deliberate), or poison events (policy still unvalidated live). Frame stalls: 86 (max 1.8 s) and 159 slow-rate windows (lowest 14 fps).
- **Bench, why EXP did not spread:** the wild chain did fire (8 `training chain` decisions; Poochyena/Zigzagoon/Lotad rotated out for a finisher), but (1) preparation ended at `levels=[10, 2, 3, 3]` on `CAMPAIGN_PREPARATION_READY` (the trainer-line shortcut) while the plan's `reserve_floor=6`
  `raised=[Charles 2->6, Burton 3->6]` was still unmet; (2) the Route 102/Woods-approach trainers were fought by the starter alone: the trainee-first lead and the free-entry tag chain only apply to the objective's mandatory trainer, and most trainers here are single-Pokemon (no replacement prompt),
  so `NUZLOCKE_EXP_TAG_CHAIN` never fired. Mandatory Woods fights did use a bench lead (Zigzagoon 2 -> 4). Candidate pulls (not built): make the reserve floor bind the ready-line shortcut; trainee-first lead for any forced trainer on the route; incidental-wild training instead of fleeing when the bench is under its floor.
- **Double battles (new, `modules/battle_double_planner.py`, pure and fixture-tested):** the campaign strategy now answers each slot from one joint plan (`CampaignExpectiminimaxStrategy._double_battle_plan`, source `CAMPAIGN DOUBLE PLANNER`; stop source `CAMPAIGN DOUBLE PLANNER STOP`).
  Policy: only plain damaging moves (`PLAIN_DAMAGE_EFFECTS`) with targets `SELECTED`/`BOTH`, so nothing that hits our partner (Earthquake, Explosion, Selfdestruct, Magnitude), rampage, random-target or charge moves; both foes are assumed to hit the same slot with their strongest known (and critical) hit;
  a foe is removed only by guaranteed (100% accuracy, sure-to-act, faster or higher priority) minimum damage summed over the slots, so focus fire counts and a slower KO does not; a Bide foe releases `2 x (stored + our damage this turn)` (so the plan leaves it alone or finishes it first); Counter/Mirror Coat foes return twice the damage dealt; a slot that cannot survive is replaced by a bench member
  that can; if no joint action keeps every slot alive, or a foe's moves are unknown, it stops for review instead of gambling. Ranking: lethal counts, critical-lethal counts, foes removed, effective damage, damage taken (progress before comfort, so a type resistance alone never cycles a slot out).
  Spread (`BOTH`) damage comes from the shared calculator, which already halves it for two targets.
- **Lead and partner:** the ROM `doubleBattle` flag (`struct Trainer` bool8 at offset 24; checked against the real ROM: 77 double trainers, id 483 = Lotad 6 + Seedot 6) is read into `CatalogTrainer.double_battle` and `TrainerCheckpoint.double_battle`; `BattleReadiness` carries `double_battle` and
  `partner_party_index` (`choose_double_battle_partner`: best-ranked other party member). The trainer-exposure loop calls `ensure_campaign_double_partner` after the lead handoff to put the partner in the second battle slot (`second_battle_slot`), verified by personality value; a failed handoff does not block the approach.
- **Not covered / open:** the readiness assessment still searches the trainer 1-on-1, so a double trainer's readiness is an approximation (the per-turn planner is the real guard); no items, status moves, setup, Protect, Follow Me or Helping Hand in doubles; replacement after a faint picks the highest-HP member; no EXP-spread policy in doubles (both slots participate);
  the scripted-trainer scene path does not place a partner. Tests: `tests/test_battle_double_planner.py` (15, mutation-checked), `tests/test_campaign_double_battle_strategy.py`, `tests/test_double_battle_trainer_facts.py`. Full suite 3033 passed, 38 skipped.

### 2026-11-19 — incidental wild training, bench-first on the way, and the unreachable trainer-fight steps (not yet validated live)

- **A wiring gap of mine, found while tracing run 15:** `NuzlockeLevelBalancingBattleStrategy.decide_turn` returned `CampaignExpectiminimaxStrategy.decide_turn(...)` as its first step in Campaign Progression, ABOVE `_trainee_first_rotation_action` and `_continue_exp_tag_line`. Both were unit-tested directly and unreachable live:
  no trainee swap, and an authorized free-entry tag / chain line was never continued (the prompt answered, then the planner decided). `_campaign_experience_step` now runs both before the planner for single campaign battles (`tests/test_campaign_trainer_experience_wiring.py`; removing the call fails 2 tests).
- **Bench-first for any trainer:** `_opening_trainee_marker` nominates a trainee-first swap on the first action of ANY single trainer battle whose lead is under the reserve floor (not only the objective's mandatory trainer); the partner is `_battle_finisher_target` at the 0.97 bar and
  `_trainee_first_rotation_action` re-checks the live foe (hazards, partner survival, cap, planned target) before sending it. Considered once per battle. Log `NUZLOCKE_TRAINEE_OPENING` (trace).
- **Who leads on the way:** `_capture_lead_candidate` now applies only when the avatar is on the objective's map (the area being hunted); en route (Route 102, the Woods approach) the usual training rule leads, so a bench member meets trainers and wild fights there. Run 15 had the sturdy starter lead every Route 102 trainer.
- **Incidental wild training:** `WildBattlePolicyInput.opportunistic_training`; `_opportunistic_training_wanted` is true when every living member is at least 75% HP and unstatused, there are two or more living members, and at least one is under `reserve_floor(carry, area top, cap)` (`members_below_floor`). The intent is then TRAIN instead of TRANSIT/AVOID,
  including duplicates (unless their policy says defeat); a legal capture, and an explicit objective policy intent, still win. Not covered: outside preparation `campaign_training_targets` is empty, so the carry is not held back from gaining experience in these fights (the level cap still applies).
- **Question (owner): can the expectiminimax engine be extended to doubles?** Yes, as a new search over the same primitives, not as a field-by-field extension of `SearchState` (a 1v1 record of ~70 `player_*`/`opponent_*` fields, with a ~600-line `evaluate`). Reusable: `_compute_move_outcomes`, `_apply_move_damage`, `_apply_move_effect`, status residuals,
  `_acts_first`/`_effective_speed`, the utility/experience terms and the `SearchResult` safety contract (`terminal_complete` / `horizon_projection` / `incomplete`). New: a 4-battler state, a turn that resolves up to four actors in speed/priority order with target redirection when a foe faints mid-turn, joint player actions (about 8 x 8), and chance branching per hit that must be
  sampled or pruned (an exact one-turn tree is roughly 10^2-10^3 leaves per joint action). Suggested staging: (1) one exact turn with the existing heuristic rating as the leaf value; (2) a second turn at a horizon; (3) the heuristic planner stays as the safety floor (the search may only choose among joint actions the floor does not reject) until fixtures show it is never less safe.

### 2026-11-19 — run 16 (stopped by `CAMPAIGN_NO_PROGRESS` before Gina & Mia) and the opportunistic-healing rewrite (not yet validated live)

- **Run 16 (live, 617 s):** the Woods and their trainers were cleared; the bench was better spread than run 15 (Lv4-6 against a Lv12 starter, Wurmple 2 -> 4; one live `NUZLOCKE TRAINEE ROTATION`, the first evidence the wiring fix works) with 36 wild-training intents against 13 flee/avoid.
  It never reached Gina & Mia: after the Woods the controller idled 11,400 steps on `readiness deferred: OPPORTUNISTIC_ROUTE_UNAVAILABLE` and the no-progress guard stopped it.
- **Cause (reproduced offline):** `CampaignReadinessPolicy.evaluate` returned UNKNOWN / `OPPORTUNISTIC_ROUTE_UNAVAILABLE` whenever the lowest member's HP ratio was <= 0.75, a trainer was ahead, no route analysis existed and no completed recovery route was held, even with a Center 30 or 80 steps away. UNKNOWN never resolved
  (route analysis kept timing out). A unit test asserted that behavior as intended.
- **Owner's intent:** heal at a Center when (1) one is near or on the way and (2) the party materially benefits (HP and PP); the benefit threshold scales with the difficulty of the road ahead; PP is counted as absolute damaging-move uses, HP as a fraction.
- **Change:** `modules/nuzlocke/healing_benefit.py` (pure). `route_difficulty` = 0.5 wild pressure (the strongest wild level on the maps ahead against the party's median level) + 0.3 trainers on the route (three is full) + 0.2 length (saturating in route cost, half point 120, a placeholder to calibrate).
  `heal_benefit`: heal if missing HP fraction >= lerp(0.35 easy, 0.10 hard), or any member under half HP, or the party's damaging-move PP shortfall (per member, uses short of min(lerp(8, 24), what the member can carry)) >= lerp(12, 4) uses. PP is read from `PartyResource.damaging_pp/damaging_pp_max`
  (`damaging_pp(pokemon)`; unobserved PP counts as nothing). The policy now uses it instead of the single-member ratio, accepts a Center within `opportunistic_detour_threshold` (50) or a completed safe route for a capability with or without a tactical goal, and an advisory heal never returns UNKNOWN:
  with no Center near it is CONTINUE (`OPPORTUNISTIC_ROUTE_UNAVAILABLE`). Critical HP, a trainer's modeled floor, poison, status and fainted members still block as before. The difficulty is computed in `modes/campaign.py` (`_route_difficulty_for_readiness`) from the field-lead context and the route's trainer risks.
  Log: `OPPORTUNISTIC_HEAL_BENEFIT` once per change of verdict, with every input. Tests: `tests/test_healing_benefit.py` (11, mutation-checked; the old UNKNOWN expectations in `test_readiness_diagnostics.py` were updated).
- **Local object #255:** `OBJ_EVENT_ID_PLAYER` (0xFF), the player's own object, which has no map template. One frame of Wally's tutorial exposes its slot without the `isPlayer` flag, so the overworld scan raised once per run. The scan now skips local id 0xFF.
- **Not covered:** the difficulty weights and the length half point are untuned guesses; the controller's own `opportunistic_hp_ratio` uses (recovery-uncertainty handling, wild-battle resource boundary) still read the old 0.75 ratio.

- **The 75% paths removed (same day):** `CampaignReadinessPolicy.opportunistic_hp_ratio` is gone. Its users now ask `heal_benefit`: the policy's trainer-PREPARE branch (real route difficulty); the controller's wild-battle-recovery marker, its trainer-precondition recovery and its targetless-recovery-uncertain deferral (requested or trainer-bound heals use `PERMISSIVE_DIFFICULTY` = 1.0, i.e. they only check that
  something material can be healed; the uncertainty deferral uses the real difficulty); `modes/campaign.py`'s recovery-observation gate (judged against the road toward the objective, without its trainers) and its two wild-battle resource-boundary checks (permissive). `_opportunistic_recovery_available`'s
  no-route-analysis fallback accepts a completed near route for a targetful capability too; its no-candidates fallback still requires a targetless one (a test pins that: an analysis that found no continuation is evidence). Not removed on purpose: `_opportunistic_training_wanted`'s 0.75 "healthy enough to train" gate (a different question: fit to fight, not worth healing), and `defeat_roxanne`'s `minimum_hp_ratio`.
  Not directly covered by a new test: the three controller sites and the two wild-battle checks (existing controller/orchestration tests still pass; no new ones pin them).

### 2026-11-20 — run 17 (windowed, stopped by `CAMPAIGN_CONTROLLER_STALLED` in the Petalburg Pokémon Center) and three fixes (not yet validated live)

- **Run 17 (live, 551 s):** the new healing policy fired (`OPPORTUNISTIC_HEAL_BENEFIT`, e.g. 13% HP missing against a 10% threshold on a hard road, a member at 0.43) and the bot walked to Petalburg's Center and healed. It never reached Gina & Mia.
- **Standing still after the heal:** `CAMPAIGN_EXIT_GROUP_UNMATCHED` then `CAMPAIGN_EXIT_SEARCH_EXHAUSTED rejected={'no_matching_transition': 1}`. The group plan for the Center's two doors ended in a WARP at source (7, 8) with destination ((0, 0), (7, 8)), while both doors record ((0, 0), (20, 16)); the run-29 per-door fallback then planned neither door.
  The cause of the destination disagreement is not established (no trace-level diagnostics for the per-door attempts). Fix: when no single-door goal plans and the group plan ends in a WARP whose source names one door, use that plan and door (`CAMPAIGN_EXIT_SOURCE_MATCH`); a plan not ending in a warp, or whose source matches no door, is still rejected. Tests: `ExitSourceMatchTests`.
  The final `fps=0` in the log was the supervisor's stop (the main thread sat in `tkinter.Misc.update`), not a separate hang.
- **Free switch not taken (owner, watching):** `choose_trainer_replacement` returned the planner's answer ("stay") before the free-entry EXP tag could be authorized, so the tag and chain had never been reachable live (run 15's zero `NUZLOCKE_EXP_TAG_CHAIN` was this). When the planner answers stay in a campaign battle,
  `_campaign_free_entry_tag` now runs `_authorize_trainer_exp_tag` (same safety: 0.97 finisher, swap-out hazards, cap, targets); a planner-chosen switch stands. Tests through the real entry point (`test_campaign_trainer_experience_wiring.py`). Third wiring gap of this class: the earlier two were the trainee-first swap and the tag continuation.
- **The per-turn hang (owner, watching):** stall samples showed the main thread inside `Expectiminimax._next_turn` etc.: the search ran synchronously on the emulator thread (up to 1.5 s). It now runs on a worker thread (`nuzbot-battle-plan`): `plan_battle_state(planner_runner=...)` lets the strategy submit the pure `BattlePlanner().plan(context)` while the context build (all emulator reads) stays on the calling thread;
  the turn returns the executor's existing retry transport (a frame without input, sleeping 4 ms to hand the search the GIL, not counted against the 60-retry cap) until the answer is ready; a coarse signature (active/foe HP and species, turn, pending switches) discards a stale answer; an unanswered search (8 s) falls back to a synchronous decision.
  Capture fights stay synchronous (their probability closure reads the map and Pokédex), and so does the free-switch prompt (still a synchronous search of up to a second). Off outside Campaign Progression and with `context.campaign_background_planner = False`. Under the GIL the search shares the CPU with the frame loop, so a decision may reach less depth in its wall budget than before; compare `category=incomplete` frequency in the next run.

- **Why the Center door's records disagreed (run 17):** the ROM is consistent (checked offline: both Center doors, dest warp id 3, resolve to Petalburg's warp 3 at (20, 16); `MapWarp.destination_location` decodes it correctly). The (7, 8) was a RUNTIME override: `agent_control` records `record_runtime_transition_observation(source, kind, predicted, observed)` when the destination map is
  seen, and `effective_transition` then replaces the transition's destination with it for the rest of the session. Right after the map id flips the avatar still reads the OLD map's coordinate; (7, 8) is the Center door's own tile and is also a real tile in Petalburg, so the "settling" guard (which only waits when the coordinate is not a tile) let it through and a stale pair was stored as the door's destination.
  Later exits through that door planned toward ((0, 0), (7, 8)) while the capability's group held the raw (20, 16), so no transition matched and no single-door goal could be planned. This also explains why it appeared only after several Center visits (the first exit corrupts it). Fix: a destination observation equal to the SOURCE coordinate (on the destination map, differing from the prediction) is treated as settling, up to `_pending_transition_watchdog_limit`, before it may be recorded
  (a genuine same-coordinate arrival is still accepted after the allowance). The earlier source-name fallback in the exit planner stays as a second line of defense. Two existing tests that arrived on the source coordinate now arrive on the predicted one.
- **`OPPORTUNISTIC_HEAL_BENEFIT` spam fixed:** the de-dupe key included the changing numbers (202 lines in run 17); it is now (verdict, reason), logged once per flip.

### 2026-11-20 — removed the dead legacy battle path of `NuzlockeLevelBalancingBattleStrategy`

- **Why it was dead:** `decide_turn` returned `CampaignExpectiminimaxStrategy.decide_turn` for Campaign Progression (and for any state without `own_side`), and the ~600 lines below were commented "reference only". The only other users of the class (`_listeners`) call `choose_new_lead_after_battle` / `_post_battle_rotation` and never `decide_turn` outside the campaign; no non-campaign mode passes it to `handle_battle`.
  That dead tail had already hidden three wiring gaps (trainee swap, tag continuation, free-entry tag) because tests drove it directly.
- **Removed (about 1,100 lines of a 5,400-line file):** the `decide_turn` tail; the methods only it reached (`_midfight_exp_tag_enabled`, `_recheck_after_free_switch`, `_optional_swap_out_is_punished`, `_least_bad_trainer_switch_target`, `_bounded_trainer_high_risk_fallback`, `_choose_exp_tag_plan`, `_stronger_battle_support_target`);
  the module helpers that became unreferenced (`_expectiminimax_reason`, `_campaign_preparation_is_active`, `_planner_move_is_zero_damage`, `_trace_capture_candidate`, `_capture_response_damage_ceiling`); four unused imports. `decide_turn` is now: publish experience facts, `_campaign_experience_step`, then the campaign planner, for every caller.
  Reachability was computed from the AST (roots: every name referenced outside the class, by `campaign.py` or `_interface.py`, plus the head of `decide_turn`); a first pass wrongly marked `_participants_from_mask` dead because it is called through the class name, so that pass was widened to any attribute reference.
- **Tests:** 26 tests in `tests/test_nuzlocke_battle_strategy.py` drove only the removed path (non-campaign `decide_turn` switching, tagging at battle start, emergency/risk fallbacks, support-lock, projection execution rules) and were deleted; the suite is 3050 passed. The acceptance rules for incomplete/horizon/terminal results now live on `CampaignExpectiminimaxStrategy` and are covered by `tests/test_campaign_battle_ownership.py`.
  Behavior changes only for a non-campaign caller of `decide_turn` on this class, which does not exist in production.
- **Same pattern remains in `NuzlockeCaptureStrategy.decide_turn`** (a campaign early return, then a legacy tail "kept as reference" with `_stronger_capture_switch_target`, `_capture_*` helpers); not touched.

- **`NuzlockeCaptureStrategy` legacy tail removed too:** `decide_turn` is now the campaign delegate only (the tail was "reference only" below a campaign early return). Helpers that died with it: `_stronger_capture_switch_target`, both classes' `_risk_aware_emergency_action` / `_risk_aware_switch_target`, `_select_switch_target` (and the capture class's alias of it), and the module functions `_active_has_guaranteed_ko_before_response`, `_active_response_risk_for_line`, `_safe_battle_healing_action`;
  four more unused imports. `nuzlocke_level_balancing.py` is now about 3,400 lines (was 5,400 this morning). 21 more tests that drove only that code were deleted (capture lead balancing, emergency/risk switching and healing fallbacks, support lock); suite 3029 passed. The ineligible-encounter ball veto those tests covered is upstream of the strategy in the campaign (`runtime.capture_target_for` decides `BattleAction.Catch`).
  Still-dead candidates not removed: the ranking body of `choose_trainer_replacement` below the planner return (reached only when the planner adapter is unavailable outside the campaign), and the `CatchStrategy` aliases on the capture class.

### 2026-11-20 — run 18 ended in a whiteout; analysis and the root log

- **Run 18 (windowed, ~10 min):** a full party wipe against a trainer's Shroomish (kind `trainer`, so no run option) while the objective was `earn_money` under `restock_recovery_items`: the bag had no recovery items (`reserve is below policy target`, `cannot restock ... without violating the cash floor` -> `seek trainer funding`), and the readiness policy suppresses opportunistic Center healing during restock objectives, so a hurt party took money trainers.
  Shroomish's Absorb healed it back (13-18 HP) faster than Tackle hurt it while the bot cycled members. The supervisor stopped the run on 181 s of silence during the whiteout screen.
- **Search depth (measured offline, `/tmp/gil_probe.py`):** the campaign search ends at 1.5 s or 9,000 nodes, and an idle machine reaches only about 7,300 nodes (so 3 searches in 4 were time-limited even synchronously). A competing main thread cost: sleeping only -2%, 2-4 ms of work per 4 ms sleep -19 to -22%, spinning -61%. Run 18 logged 77 time expiries against about 20 in each earlier run. Proposed: budget in the search thread's CPU time (`thread_time`), node cap kept, wall-clock guard far above.
- **Switch loops:** the Taillow trainer fight made 11 consecutive switches (all `BEST_AVAILABLE`, `incomplete`) with the foe at 15/15; by then each switch root carried about -640 of stall/cycle/no-progress/ordinary penalties and was still chosen. Offline reproduction: `_value_selection_key(prefer_unresolved=True)` prefers an `incomplete` root over a `horizon_projection` root whose projection is unsafe
  regardless of score (Tackle +50.4 against a switch at -961.7, switch chosen, when the foe's response ceiling is unknown or unsupported). What made the live attack roots unsafe is NOT established: the panel lists only switch roots. New always-on line `BATTLE_ROOTS` (`format_battle_roots`, `modules/battle_planner.py`) names every scored root with score, category, safe flag, progress, faint/wipe probability, win probability and budget,
  plus facts completeness, unsupported foe moves and ceiling, foe damage max, switch streak/cycle pressure, stat stages and nodes. `tests/test_battle_roots_log.py`.
- **Proposed, not built:** (1) CPU-time search budget; (2) do not prefer an unresolved switch over a root with a clearly better expected score; (3) open the free-entry EXP tag to every non-participated bench member (capable ones too; it takes no hit and leaves on its first action);
  (4) allow Center healing during the earn-money phase of a restock objective (it is not a Mart transaction); (5) before engaging a money trainer, require the party to clear the same health bar a Center visit would restore. A switch-count penalty was deliberately not proposed.

### 2026-11-20 — the five fixes after run 18 (not yet validated live)

1. **CPU-time search budget** (`SearchConfig.cpu_time_budget`, `max_wall_seconds`; the campaign config sets both, 1.5 s CPU and an 8 s wall ceiling). The deadline and per-root slices use `thread_time` for the search thread; `monotonic` remains only for the ceiling. Offline (`/tmp/gil_probe.py`, 4 scenarios): with the main thread spinning the search reaches 6,200 nodes
   (was 2,800), with 4 ms of work per 4 ms sleep 7,200 (was 5,700); wall time stretches up to about 3 s under a spinning main thread. Tests: `tests/test_search_budget_and_selection.py`.
2. **Attack over an unresolved switch** (`SearchConfig.attack_over_switch_margin`, campaign 100): the campaign root key ranks `projection_safe` before score, so an attack marked unsafe loses to any switch marked safe however large the gap. When the selected root is a switch or item and a damaging move leads by at least the margin with every modeled risk inside the safe bounds, a complete foe response set and
   `player_hp > response ceiling`, the move is selected. Defeat/training objectives only. The live trigger that marked run 18's attacks unsafe is NOT established (offline, a clean Mudkip-vs-Taillow replica attacks correctly at every budget from 1.5 s down to 5 ms, and with poison or burn); the new `BATTLE_ROOTS` line will show it.
   If the cause was an unknown/unsupported response ceiling at or above the active's HP, this override deliberately does not apply.
3. **Free-entry tag for every bench member** (`_choose_exp_tag_plan_for_opponent`): with `free_entry` the "cannot fight the foe" filter is dropped (that filter belongs to the mid-fight tag, which takes a hit). The finisher bar (0.97), swap-out hazards, level cap and planned targets are unchanged.
4. **Healing during the earn-money phase**: `_earn_money_from_safe_trainer` marks `campaign_restock_phase = "earning_money"` for its duration (restored after); `ProgressionReadinessDiagnostic.restock_phase` carries it; the policy now treats a restock as an uninterruptible transaction only in the Mart phases (`shop_interaction`, `purchase_complete`, `mart_exit_complete`) or when the phase is unknown.
   Walking to the Mart (`planned`, `traveling`) may heal too.
5. **Health gate before every funding fight** (`_await_healing_before_funding`): if a Center would materially help (the heal-benefit test at the most permissive difficulty), the routine asks the controller for recovery (`request_recovery_after_wild_battle("money_trainer_health")`) and waits up to 240 frames; if the party is still hurt, the funding attempt raises and is released (the existing map-level deferral) rather than fighting hurt. Checked before the candidate search and before each trainer attempt.
   Tests: `tests/test_money_phase_healing.py`, all mutation-checked.

### 2026-11-20 — run 19 (headless, 501 s): Gina & Mia reached, manual stop from a cursor bug; two logging bugs

- **Run 19 (live):** the new fixes behaved: free-entry tags fired (12 `NUZLOCKE EXP TAG`, 5 `EXP_TAG_CHAIN`, 2 `TRAINEE ROTATION`, 16 training-chain decisions), `BEST_AVAILABLE` fell to 26% of planner decisions (run 18: 54%, run 16: 23%), no stall over 2 s, no whiteout, 30 `RotateLead` against 86 `UseMove`. The bot reached Route 104 and the Gina & Mia double battle in 8 minutes
  and the double planner played it: focus fire on Lotad until it fainted, then Seedot, and it swapped Poochyena (11/19) for Wingull so the slot survived. The run then ended in manual mode (supervisor: `bot switched to manual mode after 501s`).
- **Cause of the stop (a pre-existing executor bug, first exercised by doubles):** `RuntimeError: Battle menu cursor did not reach its target: cursor='gActionSelectionCursor' target=0 current=2`. `gActionSelectionCursor` holds one byte per battler; `scroll_to_battle_action` always read byte 0. The left slot had just chosen a switch (its cursor left on "Pokémon" = 2), so the right slot's "Fight" selection compared
  the LEFT slot's cursor with its target and pressed buttons for 180 frames. Earlier turns worked only because both slots started on 0. `scroll_to_move` already had a right-side flag; the action menu did not. Fix: `scroll_to_battle_action(action_index, is_right_side_pokemon)` reads the third byte for battler 2, and every call in `handle_battle_action_selection` / `battle_action_use_move` / `battle_action_use_item`
  passes `battler_index > 1`. Tests: `tests/test_double_battle_menu_cursor.py` (both mutations fail it); two existing assertions updated for the new argument.
- **Logging bugs found in that run:** `BATTLE_ROOTS` printed nothing (it used `diagnostic_print(trace=False)`, which prints nothing headless); it now uses `print_always`. `OPPORTUNISTIC_HEAL_BENEFIT` printed 589 times because the real-difficulty caller and the permissive caller shared one de-dupe key and flipped it every call; the key is now per difficulty bucket (quarters).
- **Still unseen:** the per-root scores (no `BATTLE_ROOTS` in run 19), the money-phase health gate (no money phase), and the end of the double battle.

### 2026-11-20 — run 20 (headless, 250 s): stopped by `CAMPAIGN_NO_PROGRESS` in the Oldale Mart, the money health gate looped

- **Run 20 (live):** 74 `BATTLE_ROOTS` lines now exist. One switch was chosen over a higher-scoring attack: a `transit` objective (escape) at Wurmple 14/14 against a Zigzagoon, where the attack root scored 6.0 and every switch -128 or lower, which is an avoidance decision, not the Taillow loop. No switch loop occurred (that fight did not recur).
  It never reached Gina & Mia: after buying 1 Potion (wallet 392) the restock capability could not afford more ("cannot restock recovery items without violating the cash floor") and entered the earn-money routine from inside the Oldale Mart, where `CAMPAIGN_MONEY_TRAINER_HEALTH` fired 61 times in 18 s and the run stopped on `CAMPAIGN_NO_PROGRESS` (sample: OLDALE_TOWN_MART, 240 s unchanged).
- **Cause (my fix 5 was incoherent with the recovery observation):** the funding gate decides "the party would benefit" at the PERMISSIVE difficulty (10% HP missing) and asks the controller for recovery. The controller can only force a recovery once a recovery ROUTE has been observed, and `_readiness_input` only observes one when the REAL-difficulty benefit test (here: an easy road, 27% threshold) or a critical condition says so.
  So the request was never turned into a route, the gate waited its 240 frames, raised, the restock was released and re-selected, and the loop repeated until the no-progress guard. Fix: an explicit pending recovery request (`controller._wild_battle_recovery_pending`) now also makes `_readiness_input` observe recovery (`explicit_recovery_requested`).
  Test: `test_an_explicit_recovery_request_gets_its_route_observed_even_when_the_party_looks_healthy` (fails without the change). Not changed: if no healing source is reachable the gate still releases the funding attempt (the old loop remains possible then, ending at the no-progress guard rather than in a fight with a hurt party).

### 2026-11-20 — run 21 (killed at 611 s): the starter died of poison with Antidotes in the bag; three real causes fixed

- **Correction to my own earlier reading:** run 21 was NOT broke. The restock at the start bought 4 Antidotes, 4 Potions and 6 Poké Balls (wallet 500 left). I had conflated it with run 18. A poisoned Torchic (12/27, `Readiness gate RECOVER: POISONED_PARTY`) walked from Petalburg Woods to the Petalburg Center (about 50 steps; Gen 3 field poison is 1 HP per 4 steps and can faint)
  with 4 Antidotes in the bag and fainted on the way. There is no battle record: it fainted outside battle. The Center deposited the dead Torchic in the record box (correct). The bot never used an Antidote; during the flee battle `item:Antidote` was a scored root (-28) and `run_away` won.
- **Why the poison check never ran (the open "no `CAMPAIGN_POISON_CHECK`" item):** `build_campaign_plan` returned the recovery worker's observed Center route as soon as `route_analysis` had no candidates (which is the live case: `candidates=0`), BEFORE `_poison_cure_stop` was reached. `_poison_cure_stop` now also runs on that path, measuring the walk from the observed route (`movement_actions`, then `recovery.distance_to_center`).
  Not survivable (any poisoned member would arrive under `max(4, 25% max HP)`) and a cure in the bag: cure on the spot (`field_item`); otherwise the Center route stands. Tests: `tests/test_poison_recovery_policy.py` (live-path cases, including the log line).
- **Dead Pokémon as roster candidates:** a boxed Pokémon has no battle HP, so the dead Torchic in the record box read back at full HP and `live_storage_readiness_members` offered it as "PC lead Kenneth (safe)". The bot then tried to withdraw it ("no safe executable route to a PC"). `live_storage_readiness_members(..., excluded_box_numbers=)` drops the record box; the campaign passes `FAINTED_POKEMON_BOX`. Tests: `tests/test_dead_pokemon_are_not_pc_candidates.py`.
- **The 2.3-7.9 s stalls (20 of them):** `assess_live_trainer_checkpoint` set `key = None` whenever PC candidates existed, which disabled the assessment cache AND the background worker, so every readiness refresh re-ran the whole search synchronously on the emulator thread. The PC roster is part of the key now (`_live_assessment_key(..., pc_members)`) and is passed to the worker.
  Test: `test_pc_candidates_use_the_cache_and_the_background_worker...` (fails with the old key).
- **Withdrawn suggestion:** swapping a poisoned lead out does not stop overworld poison (every poisoned party member loses HP on the walk); only a cure or a shorter walk does.
- **Not done:** an Antidote reserve preference before routes whose wild table poisons (Petalburg Woods), and bridging an unsurvivable walk with a Potion when there is no cure.

## 2026-11-20 — Poison bridge and poison-aware Antidote reserve

- **Potion bridge (last resort).** `resource_policy.poison_bridge` spends an HP item on a poisoned member only when no bag item cures the poison AND either the member is at 1 HP (the next tick faints it) or the item would restore its full amount (missing HP >= heal amount). Full-heal items only at 1 HP. Smallest sufficient item first. Driven mid-walk by `PoisonBridgeListener` (opt-in via `CampaignProgressionMode.poison_bridge_enabled`), which calls `resource_runtime.poison_bridge_step`. Logs `CAMPAIGN_POISON_BRIDGE`.
- **Poison exposure from game data.** `poison_exposure.py`: a wild species is a poisoner if one of the last four level-up moves at or below its encounter level has a poisoning effect in `moves.json`, or it has Poison Point / Effect Spore. `campaign_objectives.poison_exposed_ahead` applies this to the wild land tables of the corridor to the next three unfinished objectives. No route is named. Unroutable positions (Mart interior) keep the last answer.
- **Reserve effect.** When exposed, `RecoverySupplyPolicy.needs_restock(..., poison_exposed=True)` tops Antidotes up to the target (4) instead of only the lower threshold (2). The existing restock deferral still releases the objective when unaffordable.
- **Unvalidated live.** The listener mid-walk behavior, the exposure answer on Route 104 / Woods approach, and the shopping plan agreeing with the objective predicate.
- **Still open.** `_select_bag_recovery_item` can still pick an HP item for a poisoned party through the generic field-item path; the bridge rule only governs the listener.

## 2026-11-20 — Run 22: the funding sweep that never paid out

- **Evidence (run 22, `supervised_1120_130800`, ended by the supervisor on `CAMPAIGN_CONTROLLER_STALLED` at 18:19 UTC, ~11 min).** The Antidote top-up (poison-exposed reserve) could not be afforded under the $200 cash floor, so `earn_money` swept 26 trainer candidates over ~8 minutes with no payout: 13 attempts ran their full 1200-frame cap ("completed without an observed payout"), 9 failed with `NavigationError: No legal route`, 5 were the release path. Each fresh readiness search blocked the emulator thread 9-20 s (17 frame stalls > 8 s, 0 fps windows).
- **What the log shows, and does not.** The catalog ranks trainers as "static reachable map catalog" by map-graph connectivity. A local route search from Route 103 to Route 110 returned `not found` (956 tiles expanded), so catalog reachability is not local reachability. The log does not say why the 1200-frame attempts never produced a fight; the normal log did not record position or movement for those attempts. That cause is **unproven**.
- **Fixes.**
  - A funding pass is bounded: at most 6 attempts and 240 s, then the existing release/deferral path resumes travel.
  - An attempt that has not moved for 360 controllable-overworld frames is abandoned (battle and script states do not count as still); the frame cap now scales with route cost (min 1200).
  - A trainer that fails with "No legal route", stops moving, or exhausts its frame budget is remembered as unreachable *from that origin map* and skipped on refreshes and later passes from the same map.
  - Money-trainer readiness searches run on the assessment worker; the generator polls one frame at a time (90 s ceiling, then `unknown`). Without the background worker the old synchronous 20 s budget applies.
- **Diagnostic.** One `CAMPAIGN_MONEY_ATTEMPT` line per attempt (always on): outcome (`payout`, `route_failed`, `no_movement`, `frame_cap`), origin and end position, frames, distinct tiles, longest still stretch, game states seen, route cost. Use it to answer why the routes never produced a fight.
- **Idea not built (owner suggestion).** When every funding trainer is beaten, look for static item balls on the ground and sell them (`sell_in_shop` exists). No item-ball catalog exists yet: it needs ROM object extraction per map plus each ball's pickup flag as completion evidence, with source and revision provenance.

## 2026-11-20 — Run 23 and the layered funding reachability

- **Run 23 (`supervised_1120_143950`, ~11 min, stopped by the supervisor on `CAMPAIGN_NO_PROGRESS` at 19:50:42 UTC).** The 9fab6a8e fixes worked: frame stalls fell from 20 s to at most 1.7 s, the funding pass ended quickly (two Billy attempts: `route_failed` "No legal route", then `frame_cap` after 1200 frames with 24 distinct tiles and longest still stretch of 42 frames, i.e. the player moved but never reached an interaction position), and the bot went on through Petalburg Woods to the Rustboro scenes. Poison check/bridge never fired (nothing poisoned).
- **New stall.** After the Woods the restock objective remounted while the player stood at Petalburg Woods (15, 5). The Mart walk (kept at `TrainerMode.AVOID`) answered `NavigationError: No legal route ... ReachWarp(Route 104)` and the tactical-exception retry repeated 7 times in 240 s. Why the search has no route from that tile is **not diagnosed**; the log does not contain the map geometry or blockers.
- **Owner finding.** Route 110 funding trainers were unreachable in run 22 because the player needs Surf; "not found" was correct and the static catalog was wrong. The world graph (`map_costs`) is capability-agnostic.
- **Fixes (layered, owner-approved).**
  1. Registered gates: the funding catalog asks `assess_campaign_reachability` per map and drops maps that are `UNREACHABLE` or `REACHABLE_AFTER_PREPARATION` (reported once per gate as `CAMPAIGN_MONEY_MAP_GATED`). `UNKNOWN` stays visible.
  2. The route planner's own verdict: `agent_control.navigation_search_failure_count()` counts searches that ended with no route. A funding attempt whose planner reported "no route" and whose player has not moved for 30 frames ends as `no_route` instead of waiting the 360-frame still limit. This is a fail-fast on the real planner, not a separate pre-flight probe: it reuses the search that was already running and costs no extra search.
  3. The Mart walk: "No legal route" releases the restock for the current map (`CAMPAIGN_RESTOCK_DEFERRED`) instead of retrying forever; a map change reopens it. The safe route is never replaced by a permissive one.
- **Still open.** Why Billy's interaction position is not reached from Route 104; why the Woods tile (15, 5) has no route to the Route 104 warp; whether the unexplained-probe-failure diagnostic (a "no route" on a map the registry calls open) should also record the registry verdict. Poison check/bridge and the Antidote top-up end-to-end remain unvalidated live.

## 2026-11-20 — Petalburg Woods (15, 5): the Mart walk's "No legal route" (run 23)

- **Correction.** The note above that run 23 "went on through Petalburg Woods to the Rustboro scenes" was wrong: it read story-objective names, not positions. The bot never left Route 104. Its last evidence is Route 104's north half (e.g. (17, 25), near Winston at (21, 25)); Gina and Mia stand at (27, 15)/(28, 15), further north and not yet met.
- **Mechanism (reproduced offline, `tests/test_woods_exit_selection.py`, emulator tier).** Route 104 is one node in the world graph, but its north half (where the Woods' north exits (14, 5)/(15, 5) land, at (10, 30)/(11, 30)) has no local road to its south part; the road to Petalburg leaves from the south part (planner: "No legal route" from (10, 29) to (14, 45); control from (11, 39) plans). The graph's cheapest Woods -> Route 104 edge is the north exit. `_observed_exit_goal` aligns the tactical exit with that edge, so from every Woods tile, even beside the south exit, it asks for ReachWarp (14, 5). The real executor then loops: Woods (15, 5) -> (14, 5) -> Route 104 (10, 30) -> (11, 30) -> Woods (15, 5), ending in `NavigationLoopDetected` in the emulator. The full cross-map planner given the same Mart goal routes south correctly, so the defect is the exit selection and the one-node graph, not the Woods geometry.
- **Not the cause (tested).** Trainer hazards (live log: `hazard_tiles=0`); elevation, facing or controllability variants (all plan); the game blocking the sideways step onto the arrow-warp tile (the emulator walks (15, 5) -> (14, 5) after a real warp arrival, running or walking).
- **Not explained.** The live `movement_blocked` on the MOVE West (7 times at (15, 5)). The emulator walk succeeds, and the live run left no stutter trace. Once (14, 5) is remembered as blocked the planner reports exactly the live error, and the selector's only fallback is the sibling warp (15, 5), which lands in the same north half.
- **Billy.** `ReachInteractionPosition(...Route104_EventScript_Billy)` is the tile from which the bot can face and talk to Billy; the run-23 money attempts used it. Billy is at (18, 67) in Route 104's south half and Cindy at (11, 44); from the north half there is no road to them, which matches the `No legal route` and the 1200-frame `frame_cap` records. Unproven for the frame-cap attempt itself.
- **Fix direction, not implemented.** Make map-level route planning aware of Route 104's disconnected halves (derive from the local connectivity the planner already computes, not a Route 104 special case), and let the exit selector consider every exit of the next map, not only the graph's first edge.

## 2026-11-20 — Maps that bisect maps (Route 104, FRLG Route 2): direction chosen

- **Owner decision.** Derive connectivity from the ROM tiles (a port graph), not per-route special cases and not failure memory as the primary model. Gated tiles (Cut, Surf, Strength, story facts) become gated edges that carry their requirement; exact port-to-port costs; a discovery report first.
- **Discovery tool.** `tools/bisected_maps_report.py` (exploratory, committed with its limits in the docstring): across the 518 Emerald maps it reports 100+ with more than one mutually-reachable port group. That number is **not** a count of real bisections: water/elevation modelling, missing NPC/counter state and field-move obstacles are not separated by cause, and the "Surf open" view does not change the groups. It does confirm Route 104 splits; it cannot yet say which others do for land reasons.
- **Consistency argument for the port graph.** Reachability between ports is computed with the same `NavigationWorld.neighbors` the local planner uses, so the graph cannot claim a walk the planner would refuse. The cost of that consistency is that any static-world modelling gap shows up as a graph gap.
- **Staging (proposed).** (A) feasibility only: the world route searches (map, arrival tile) states and an edge is allowed only if its exit port is reachable from the arrival tile, with edge costs unchanged; (B) exact local port-to-port costs, as a separate step because the cost scale feeds the encounter-detour and funding thresholds; (C) gated edges carrying their requirement, reusing `campaign_reachability` vocabulary. Remove the xfail on the four Woods exit-selection tests when (A) lands.

## 2026-11-20 — Port-checked world routes, stage A (Route 104 / Petalburg Woods loop fixed)

- **What changed.** `WorldMapGraph.route(..., check_ports=True, from_coordinate=..., to_coordinate=...)` is opt-in per call. The route must be walkable inside every map it crosses: for each (arrival, exit) pair on a candidate route, `PortReachability` (`modules/map_connectivity.py`, `StaticPortReachability`) says whether the exit is reachable on foot from the tiles where the previous edge arrives, using the same `NavigationWorld.neighbors` the local planner uses. A rejected pair is forbidden and the search re-runs over (map, incoming edge) states, so only maps on candidate routes are ever built (no whole-world connectivity pass).
- **Wired in.** `_observed_exit_goal` (world route from the player's tile), `classify_transition_relevance` and `transition_world_route` (from the transition's arrival tile). Every other caller (campaign planning costs, encounter detour, funding costs, `campaign_reachability`) still uses the unchecked map-level route, deliberately, so costs and thresholds tuned to the old scale do not move in this stage.
- **Unknown stays legacy.** A map whose static data cannot be built, an arrival tile that is not standable, or an exit with no standable source answers `None` and the edge is kept, exactly as before. This is a compatibility choice, not a claim that unknown means open.
- **Validation.** `tests/test_world_port_checks.py` (synthetic graph, default tier, mutation-checked) and `tests/test_woods_exit_selection.py` (ROM-backed, emulator tier): the four former `xfail` cases now pass, the checked graph route from the Woods to the Petalburg Mart leaves by a south exit while the unchecked one is unchanged. In the emulator the real executor, started from a real warp arrival at Woods (15, 5), walks south through the Woods, Route 104 and Petalburg to the Mart door in ~1,440 frames with no transition cycle (it cycled and ended in `NavigationLoopDetected` before). **Not yet validated in a live run.**
- **Not done.** Stage B (exact port-to-port costs; the unchecked cost scale feeds detour and funding thresholds) and stage C (gated edges carrying their requirement). `to_coordinate` is implemented and tested but no caller passes it yet; the funding catalog (Billy, whose interaction tile is in Route 104's south half) is the obvious first user. The live `movement_blocked` at (15, 5) is still unexplained; the loop that exposed it no longer occurs in the emulator.
- **Known limits of the static model.** NPCs, counters and scripted blockers are not in the static tiles; Cut trees, boulders and ledges are not distinguished from walls by cause. A gap there is a gap in the port check.

## 2026-11-20 — Port graph stages B and C: exact costs and gates

- **B (exact costs).** `WorldMapGraph.route_cost(route, from, to, capabilities)` prices the route the port check chose: walking steps inside each map to its exit (BFS over the planner's own `neighbors`) plus each transition's constant, plus the last leg to the destination tile (or a standable tile beside an NPC/interaction target). It prices a route; it does not change the search, so the lower bound stays "10 per hop" and no map outside the candidate routes is built. A destination in another part of the *same* map is walked around through other maps (`route(M, M, to_coordinate=...)`). Billy from Route 104's north half now costs ~98 steps through the Woods (old map-level estimate 46); from the south half ~43.
- **C (gates).** `walking_cost(source, target, capabilities)` returns `reachable`, `gated` (reachable only with Surf), `unreachable` or `unknown`. Surf opens water in the static model by unblocking the water tiles **and** setting the elevation rule's surfing flag (they are modelled separately; opening only one changes nothing, which is why the first discovery-report "Surf open" view looked inert). Route 103 -> Route 110: with Surf a direct 101-step route; without it the only land route runs through Rustboro/Route 116 and one connection on it has no standable source tile, so the status is `unknown`, never `reachable`. Route 104's north half stays cut off from its south part even with Surf (a land bisection). Only Surf is modelled; Cut trees, boulders and story blockers are not in the static tiles.
- **Wired in.** The money-trainer catalog uses `walking_cost` with the campaign's held capabilities (Surf when the Balance Badge and the move are observed): `reachable` trainers are ranked by the exact cost; `gated`, `unreachable` and `unknown` are dropped and reported once as `CAMPAIGN_MONEY_TRAINER_NOT_WALKABLE` (status and requirements). A graph with no tile provider keeps the old estimate. This is the third layer of the funding reachability: registered gates (`CAMPAIGN_MONEY_MAP_GATED`), then the tile check, then the planner's own "no route" fail-fast.
- **Risk to watch live.** Dropping `unknown` is deliberate (parser uncertainty is not an open route) but could remove valid candidates where the static data has gaps (connections with no standable source). The per-trainer `NOT_WALKABLE` records show what was dropped and why; if `unknown` dominates, loosen it for same-map and adjacent-map candidates.
- **Still not validated live:** A, B, C and everything else from this session. All other `route()` callers still use the unchecked map-level route and cost scale.

## 2026-11-20 — Run 24 follow-ups: blocked-movement record, Truant, damage dealt

- **`MOVEMENT_BLOCKED` (always on).** One record when a step is judged not to have happened, at the retry and again at the final judgement: source and destination, direction, facing, movement state, source/destination elevation, the destination tile's static facts, any runtime object on the destination (script, movement type and action, trainer type), whether the destination is in the dynamic or static blocked sets, whether an earlier failure already taught the executor to avoid it, and runtime objects within two tiles. Run 24's four blocked East steps had no cause in the log (it was only in the stutter trace); with this record a wandering NPC, a learned block, a wall and an elevation step can be told apart.
- **Truant in the battle search.** The player's own Truant member (Slakoth, Slaking) skips its action every other turn; before this only an opponent's Truant was modelled, in the capture planner. `SearchState` carries `player_truant/loafing` and `opponent_truant/loafing`, from the live truant counter (byte 0x18 bit 0 of the battler's disable struct, already read as `is_loafing_around`) and the ability. The counter flips at the end of every turn; a Truant member switched in starts with it set, so it acts on the turn after the switch (ROM: `battle_script_commands.c` switch-in, `battle_util.c` `ABILITYEFFECT_ENDTURN`, `CANCELER_TRUANT`). A loafing player turn uses no move and no PP, the opponent acts alone, and a switch on that turn becomes attractive; a loafing opponent's hit is removed from the search (labelled `TRUANT_LOAF` in the principal variation). Replacement candidates carry `truant`. Not validated live.
- **Damage dealt.** The battle summary now shows `Damage dealt` and `Dealt by Pokémon` beside `Taken by Pokémon` (the old "Damage by Pokémon" label was damage taken and read as damage dealt). Attribution is approximate by construction: opponent HP lost is credited to the member active in the last observation before the loss, so poison/recoil/weather count for the active member and a loss on the frame of a switch goes to the member switched out. Totals are exact; the split is diagnostic.

## 2026-11-20 — Objective order fixed against the ROM; checks that derive it

- **Defect (run 24 ended on it).** The campaign declared `complete_rustboro_goods_stolen` before Roxanne and gave `prepare_roxanne` / `defeat_roxanne` a prerequisite on `devon_goods_recovered`. In the ROM the theft scene's five triggers (`RustboroCity_EventScript_StolenGoodsTrigger0-4`) fire only while `VAR_RUSTBORO_CITY_STATE == 1`, and the only script that sets it to 1 is `RustboroCity_Gym_EventScript_RoxanneDefeated`; Roxanne's own script tests no flag or variable and nothing guards the gym door. The bot reached Rustboro, found no active trigger, and idled until `CAMPAIGN_NO_PROGRESS`. `docs/campaign-recovery-planning-audit.md` already said the Devon chain "is not a literal Roxanne prerequisite"; the code never matched it.
- **Why it was wrong (honest account).** The objective list was hand-written from the story as remembered; nothing compared its prerequisites with the scripts' guards. The ROM-derived requirement graph (2026-11-17) existed, and its Roxanne report shows no Devon dependency, but it was never connected to the objectives, and the docs and code disagreed without a test saying so. The same chain was also written a second time in `campaign_controller._CAMPAIGN_FACT_PREREQUISITES`, which said `devon_goods_stolen` needs `visited_rustboro`.
- **Fix.** Order is now Woods -> `prepare_roxanne` -> `defeat_roxanne` -> theft -> report -> recover (Rusturf) -> return -> Mr. Stone. `defeat_roxanne` and `prepare_roxanne` require only the Woods scene (plus the level target); `complete_rustboro_goods_stolen` requires `first_badge_obtained`; the controller chain says the same. `prepare_roxanne` is satisfied once the badge is observed (`party_meets_level_target(..., satisfied_by_fact=...)`, same predicate id), so it cannot be re-selected after the badge. The ROM also clears `FLAG_DEVON_GOODS_STOLEN` when the goods are recovered (`RusturfTunnel`), so that fact is not monotonic in the ROM; the controller keeps it as a high-water fact.
- **Checks that derive the order (`tests/test_objective_order_against_rom.py`).** No objective is its own prerequisite; the controller's copy of the chain never inverts an objective edge; and, from the pret scripts and the real fact reducer with no objective names listed: for every objective whose completion is exactly one ROM flag, the script that sets the flag has a guard (`var == value`), the scripts that set that variable to that value set flags of their own, and the objectives those flags complete must be prerequisites (and present in the controller chain). It reproduces the theft<-Roxanne, report<-theft and return<-recover edges on its own and fails with the original bug. Not covered: objectives whose fact is a variable threshold (Wally, the Woods, Mr. Stone), because a threshold fact flips for every later script that sets the variable higher. The ROM layer needs a pret checkout (`/private/tmp/pokeemerald_scan` by default, `POKEEMERALD_SOURCE` to override) and is skipped without one; that default is in `/tmp`, so a stable location would keep the check running.
- **Cut.** The Cutter in Rustboro's Cutters House gives HM01 with no precondition (no badge, no flag); using Cut in the field needs the Stone Badge (`field_move_scripts.inc`). Not part of the badge slice; not implemented (it needs an obtain-HM objective, teaching, and field use).
- **`visited_rustboro`.** Set by `RustboroCity_OnTransition` on any entry to the map; in the ROM it only makes Rustboro a Fly destination. The Route 110 and Route 115 gates and the Devon return/Mr. Stone prerequisites that use it are this project's own rules.

## 2026-11-20 — One safety definition for training; Roxanne's band; preparation can no longer starve the run (after run 25)

- **Owner decisions (2026-11-20).** (1) Rotation is acceptable and expected: the trainee leads, swaps out before the foe acts, a partner takes one hit and finishes. (2) The whole party should be at least the gym leader's lowest level and no higher than her highest; grinding everyone to the cap is common practice, not a hard rule. (3) Safety standard: the current worst case (survive the largest hit including a critical), as one parameter. (4) Proceed to the boss when readiness says ready; otherwise keep preparing as far as possible without breaking the cap.
- **Why run 25 stopped.** Selection and execution disagreed. The map ranking and the approach map chose Route 104 because a healthy partner (Mudkip, 32 HP) could take the Taillow Peck critical (28); the loop then trained the planned trainee (Wurmple, 18 HP) and judged it alone ("unsafe even at full HP (18)"). The partner-led flag was computed and dropped; the approach choice, the options and the planned trainee each built their own trainee and partner list. After `MAX_OPTIONS_TRIED` the error escaped and the controller's backoff retried the same plan until `CAMPAIGN_NO_PROGRESS`.
- **`modules/nuzlocke/exposure_safety.py`.** `assess_exposure(member, encounters, plan)` is the HP verdict for a member exposed to a map's worst hit under an `ExposurePlan` (fights the encounter: today's floor, `max(2*normal, critical)+1`; enters mid-fight: one action; swaps out first: zero actions, alive is enough). `assess_training_line(trainee, partners, encounters)` returns `ALONE`, `ROTATION` or `UNSAFE`. `wild_threat.assess_training_health` now delegates (identical outputs, characterized). `training_targets.training_partners` is the one partner list. The map ranking, the loop's `_assess_lead_health`, the planned-trainee `assisted` check and the approach/option choices all use them. `tests/test_exposure_safety.py` includes a structural test that no other `nuzlocke` module computes its own floor. The rotation assumption (a switch resolves before the foe's attack) is the one `choose_training_rotation` already documents; the trainee is still treated as exposed when the table is mostly swap-hazard species.
- **Roxanne's band.** From the ROM (`sParty_Roxanne1`): Geodude 12, Geodude 12, Nosepass 15. `EmeraldBossDefinition` now carries `minimum_level=12`; `level_cap` and `preparation_level` are 15 (was a hand-set 14). A ROM-layer test checks the three numbers against the source; an emulator-tier test checks the live roster (`_boss_checkpoint`).
- **Readiness and hand-off.** `prepare_roxanne` used to mount preparation with no readiness check at all (she owns no registry checkpoint), so "proceed if ready" did not exist for her. `boss_ready_check` now resolves her roster from the ROM by her battle script (the static trainer scan cannot list a gym leader) and asks the same trainer-readiness assessment. `preparation_acceptance` records, for one exact party (members and levels, not HP), that preparing is finished: by `ready_line` (ready and nobody below 12) or, after `STALL_LIMIT = 3` exhausted passes with an unchanged party and at least one member at 12, by `no_safe_training` (logged `CAMPAIGN_PREPARATION_HANDOFF`; this follows the standing rule for a mandatory trainer, do the best and do not stop the run; it is a decision I made, not one stated for Roxanne, so veto it if you want a stop instead). The planner's `party_meets_level_target(..., accepted_objective="prepare_roxanne")` honors the record on both the preparation objective and Roxanne's prerequisite; it lapses when the party changes.
- **Not validated live.** All of it. Also open: the rotation mode assumes the trainee takes no damage while swapping out; a live `NavigationLoopDetected`/NO_PROGRESS in a different corridor would be a new finding; the readiness assessment for Roxanne runs in the background and answers "not ready" until it finishes; the false "blocked" learning on tall grass (run 25) is still unfixed.

## 2026-11-20 — Preparation after run 26: warp-capable return, walkable trainer sources, the far half of a bisected map, stuck-goal watch

- **Warp-capable return trip (86c59bda).** After a trainer or recovery detour the preparation loop used the legacy `navigate_to` to go back to its training spot, which cannot follow warps. It now takes a `travel_handler` (`_return_to_training_spot`): the global map route to the training map, then a `ReachLocation` goal with `AVOID` trainer and encounter modes through `AgentControlLoop`.
- **Trainer sources by walking cost (86c59bda).** `_walkable_trainers` ranks preparation's trainer sources by the tile-checked `walking_cost` (with the held capabilities, `walking_capabilities.py`), drops everything not `reachable` and reports each once as `CAMPAIGN_PREPARATION_TRAINER_NOT_WALKABLE`. Manhattan distance had called Winston near while the way to him runs through the Woods.
- **The far half of a bisected map (6729ac35).** A target on the player's own map with no local route used to fail ("No legal route"; Winston from Route 104's south half, Billy from its north half). `plan_with_world_navigation` now, only after the local search raises `NavigationError` (not a search-limit error), asks the graph's tile-checked `walking_cost` for the target's tiles (ReachLocation, semantic location, or an EngageTrainer's trigger tiles on this map). A `reachable` verdict whose route leaves the map runs the exact state search over the maps on that route (`NAVIGATION_OTHER_WALKING_AREA` is logged). No tile provider, `unknown`, `gated` (Surf) and `unreachable` keep the local failure, so parser uncertainty is never an open route. Surf is not assumed. Tested on a synthetic two-area map and on the ROM (Winston from (11, 39), Billy from (10, 29): route Route 104 -> Woods -> Route 104). An older test that asserted "north half cannot reach a south tile" now asserts the route through the Woods.
- **Stuck engagement goals (this commit).** A trainer goal the player cannot move toward neither completes nor raises, so the 180 s supervisor stall was the only stop (run 26). `_run_engagement_goal` drives both preparation loops' trainer goals frame by frame; after 600 frames without the player moving in the controllable overworld (battles, scripts and any move reset the count) it closes the goal, excludes that trainer for the rest of the preparation (`CAMPAIGN_PREPARATION_TRAINER_EXCLUDED`) and the loop re-selects (grass is the fallback). The 600-frame limit is a guess at "longer than any legitimate wait for a background plan"; if live logs show a good trainer dropped, raise it.
- **Cleanup.** `modules/world_navigation.py` held a second copy of `WorldEdge`, `WorldRoute`, `WorldNavigationError` and a weaker `PortReachability` that shadowed the first from an earlier commit; removed (30e4fcee).
- **Not validated live.** All of it. Also note `tests/test_nuzlocke_campaign_controller.py::test_encounter_diagnostics_report_projection_consumption` fails when run in a `-k` subset with the world/route tests (order-dependent, present at HEAD before these changes); it passes in the full suite.

## 2026-11-20 — "Safe" means survivable with recovery (after run 27)

- **Run 27.** A lone Lv5 Treecko (19 HP) preparing for the intro rival on Route 103 was refused: it survived the table (worst hit 6, critical 12, floor 13) but could finish only 20% of the fights alone (`SOLO_MINIMUM_SHARE` 50%), and with no partner there was no rotation. `TrainingMapUnsafe` escaped and was retried about 3,600 times in 240 s until `CAMPAIGN_NO_PROGRESS`. Items 2 and 4 of the previous slice never ran.
- **Owner decision.** Safe is "we can get through this and probably will not lose anyone", healing allowed, not "not threatened at all". Efficiency ranks training options and never vetoes a survivable one. The intro rival fight may be lost (a loss ends a barely begun run; restart); preparation for it is opportunistic and never blocks.
- **Code.** `TrainingMode.SURVIVES_ALONE`: when no efficient line (alone or rotation) exists, a trainee that survives the table when healed (`assess_training_health`) trains it slowly (the live decision flees what it cannot finish). Only a trainee that cannot survive even healed is `UNSAFE`. `TrainingLine.efficient` is true for ALONE and ROTATION. The map ranking keeps survivable-slow maps (`TrainingMapOption.finish_limited`) but lists every efficient map first; the planned-trainee `assisted` check requires an efficient line, so a member that only survives does not take the lead from the plan. The preparation loop logs `CAMPAIGN_PREPARATION_HEALTH` for slow lines too.
- **Never block (`ResourceObjective.losing_is_acceptable`, set only on `complete_intro_rival`).** Preparation for such an objective is attempted once per party: the first setup failure hands the fight to the battle plan (`_note_trainer_preparation_failure`, limit 1 instead of 3), and one preparation round that left the party unchanged hands off (`_preparation_stall_decision(limit=1)`, was 2).
- **A bug found on the way, not proven to be run 27's cause.** The repeat hand-off in `_note_trainer_preparation_failure` returned early when `current_objective_id` was `None`, because `None == None` read as "already handed off", so it could never fire; a test reproduces it with the real controller step. In run 27 the log shows the objective as `complete_intro_rival` at report time, and no `CAMPAIGN_TRAINER_PREPARATION_SETUP_FAILING` line, so the live cause of the missing hand-off is **not identified**. The objective is now recorded under a placeholder when unknown. If run 28 spins again, that is the first thing to chase.
- **Not validated live.**

## 2026-11-21 — Run 28: a preparation hand-off stranded the controller

- **Run 28 (`supervised_1120_235631`).** The opening went by quickly and the run reached `complete_intro_rival` in Birch's Lab with a Torchic L5, 20/20. The first preparation round ended at once (the one member was `blocked` as trainee), the second request found the party unchanged and the new one-round limit handed the fight to the battle plan (`CAMPAIGN_TRAINER_PREPARATION_STALLED rounds=1`). Then `CAMPAIGN_CONTROLLER_IDLE` ("no capability mounted and state unchanged") ran for 15,000 steps until the supervisor ended the run at 55 s with `CAMPAIGN_NO_PROGRESS`. No preparation health, setup-failing, other-walking-area or excluded-trainer records appeared; the rival fight was never reached.
- **Cause.** The stall and cap hand-offs set `_refresh_required_reason` to `trainer_preparation_stalled` / `trainer_preparation_cap_reached` and return READY with nothing mounted, relying on the next refresh to mount the objective. The step loop clears a pending refresh after any refresh whose reason is not in `_REFRESH_REASONS_KEPT_WHEN_READY`, so the refresh was dropped and nothing ever mounted. The same list already existed for other reasons (run 30 idled 36,600 steps for the same shape). This is **not new to the one-round limit**: the two-round stall hand-off and the cap hand-off (and so Roxanne's boss hand-offs) had the same defect; no earlier run reached it.
- **Fix.** Both reasons are in `_REFRESH_REASONS_KEPT_WHEN_READY`. `test_a_preparation_handoff_mounts_the_objective_instead_of_idling` drives the real controller step through mount, early end, hand-off and the following steps and asserts the objective's capability is mounted; it fails without the fix.
- **Not validated live.** Also note the first preparation round for a lone `blocked` trainee ends immediately; with `losing_is_acceptable` that now costs one extra controller round, nothing more.

## 2026-11-21 — Run 29: the hand-off lasted one tick

- **Run 29 (`supervised_1121_001637`).** Same place as run 28 (Birch's Lab, intro rival, Torchic L5 20/20), now without idling but with 3,614 `CAMPAIGN_TRAINER_PREPARATION_STALLED` hand-offs in 236 s until `CAMPAIGN_NO_PROGRESS`. The rival fight was never reached.
- **Evidence.** A separate trace-enabled run (`diag_trace_run29`, log `/tmp/run29_trace.log`, stopped after the loop appeared; the requested run's own log is untouched) shows the cycle: STALLED -> the next refresh mounts the objective (`CAMPAIGN_TACTICAL_STEP_HANDOFF`, one tick of exit selection) -> readiness is re-evaluated and reads PREPARE again -> preparation is remounted (`CAMPAIGN_TRAINER_PREPARATION_MOUNTED`), ends at once, and the stall decision fires again. This reproduces the live pattern; run 28's idle was the earlier layer of the same hand-off and is separately fixed.
- **Cause.** The hand-off was a one-refresh flag (`_trainer_preparation_force_handoff`), cleared when a refresh read a non-PREPARE decision, which is the very refresh the hand-off produces. Readiness is re-evaluated every tick and the gate keeps saying PREPARE for a party preparation cannot improve, so the objective was mounted for one tick and preparation took over again.
- **Fix.** `_trainer_preparation_handoff_key = (objective, party signature)` is set at the stall and cap hand-offs and honored by the readiness gate (`handed_off`), for the same objective and an unchanged party (species, levels, max HP); it lapses when the party changes. The regression test keeps readiness at PREPARE for 12 further ticks and asserts preparation is not remounted (5 remounts without the fix).
- **Not validated live.** The rival and later fights are still not reached by any run since the safety change.

## 2026-11-21 — The intro rival is not held for preparation at all

- **Why runs 27-29 failed earlier than run 26.** Run 26 passed this section by luck of the starter plus an alternative map: its lone Treecko was also refused ("finish only 20%"), but the escalation ladder (round 1 at ceiling 5 is `blocked`, round 2 at ceiling 6 makes it a `trainee`) switched to Route 101 and levelled. Run 27 (Treecko, 19 HP) found no alternative map. Runs 28 and 29 failed because my "never block" change cut the ladder after round 1, before the step that made the starter trainable, and then hit two latent bugs in the hand-off path (idle; one-tick hand-off) that no earlier run had reached.
- **The wrong frame (owner's correction).** I was fixing the preparation machinery's mismatch with its own gate. The situation is simple: a lone level-5 starter walks to a battle that may be lost, so go and fight it. `ResourceObjective.losing_is_acceptable` now reaches the readiness diagnostic, and the policy answers `CONTINUE` / `BATTLE_MAY_BE_LOST` where it used to answer `PREPARE` for such an objective's unprepared trainer (critical health and recovery still win). Preparation is no longer mounted for the rival; wild encounters on the road are whatever the road gives. Owner clarification: it is still entered at full HP and PP, so a party missing HP or damaging-move PP heals first when a completed, safe Center route is within the detour threshold (otherwise it just goes); a loss ends the run, to be restarted from the beginning (`NUZLOCKE_RUN_FAILED` is emitted on run loss; what the bot does after it, and that it restarts the game, has not been checked).
- **Reverted.** The one-round stall limit and one-failure hand-off for losable objectives (they patched around the gate instead of removing it). The sticky hand-off key and the refresh-reason fix stay: they are correct for every objective that does hand off (Roxanne included). The survivable-but-slow training rule stays.
- **Not validated live.** Whether the starter wins the rival fight, and everything after it.

## 2026-11-21 — Run 30: first run through the intro rival, Woods and into Roxanne's preparation

- **Run 30 (`supervised_1121_005230`).** Won the intro rival with no training (full HP entry; `CONTINUE: BATTLE_MAY_BE_LOST`), then Pokédex, captures on Routes 101-103, Wally, the Woods encounter and scene, and `prepare_roxanne` (Mudkip L11, five others L5-6). At 06:05:33 `restock_recovery_items` preempted preparation; the Mart walk planned from Petalburg Woods (17, 37), moved to (17, 31) and stood still until the supervisor's `CAMPAIGN_CONTROLLER_STALLED` at 06:06:07 (821 s run). Roxanne was never reached.
- **Checked offline.** On the ROM data the exit and Mart plan are correct from (17, 37), (17, 31) and (15, 5) (south exit (16, 38), Mart in 81-83 actions): this is not the old Woods exit-selection bug. Why the walk stopped after six tiles is **not identified**; the normal log has no `MOVEMENT_BLOCKED` or `No legal route` there. Run 23 stood in the same Woods repeating a failed Mart search, so this may be the same family.
- **Mitigation (not a diagnosis).** The restock's mounted-route branch now counts frames the player stands still in the controllable overworld (`resource_runtime._StillnessWatch`, 600 frames); on stuck it defers the restock on this map and releases the capability (`CAMPAIGN_RESTOCK_DEFERRED reason='navigation stopped moving'`), so campaign travel resumes. Tested with a never-moving route (released) and a moving one (not released).
- **Other.** Preparation could not reach Route 116 ((0, 31)) by a trainer-safe route and switched to Route 104 as its training map (`CAMPAIGN_PREPARATION_MAP_SWITCH`); not investigated.
- **Not validated live.** The watch, `prepare_roxanne`'s hand-off, Roxanne's fight.

## 2026-11-21 — Run 31: a deferred readiness left nothing to retry it

- **Run 31 (`supervised_1121_011741`), ended by the supervisor at 06:28:20 UTC (`CAMPAIGN_NO_PROGRESS`, 641 s).** The restock stuck-watch never fired (no restock stall this time). The run again passed the intro rival (no training), Pokédex, Routes 101-103, Wally, the Woods scene and reached `prepare_roxanne` (Treecko L12 31 HP, others L5-6; `CAMPAIGN_PREPARATION_HEALTH mode=rotation` once; training on Route 104 after a trainer-safe route to Route 116 was unavailable). Roxanne was not reached.
- **The stall.** At 06:27:27 a heal became wanted (26% HP missing), the recovery route search found no safe route in 3.9 s (`NAVIGATION_SEARCH_FAILURE`), the route analysis timed out, and readiness answered `UNKNOWN: RECOVERY_CAPABILITY_UNKNOWN`. The controller's "deferred idle" branch (no capability handed off, `refresh_required=False`) then waited for an explicit lifecycle event: none comes while the bot stands still, so `CAMPAIGN_CONTROLLER_IDLE` counted to 15,000 steps. Player on Route 104 at (30, 21); `tactical_failure` in the stall record is an old `complete_petalburg_woods` `No legal route` (Woods (16, 38) to the Devon researcher trigger).
- **Fix.** A refresh that ends with readiness deferred, status READY and nothing mounted now schedules the existing timed retry (`_schedule_deferred_refresh(..., deferred_idle=True)`, 2 s). Test: the real controller step with a deferred readiness and no capability; without the fix the readiness provider is never called again.
- **Not fixed (open).** Why the recovery route search found no safe route from Route 104 (30, 21) (a Center is near in both Rustboro and Petalburg; the search runs with trainer avoidance and may be blocked by trainer sight lines, as on the Route 104 approach noted in AGENTS.md), and whether the retry then just repeats the same unknown. If it does, the next layer is recovery without a computed route (walk to the nearest known Center) or giving the heal up for this road.

## 2026-11-21 — Trainers are obstacles, not only sight lines (the Route 104 north half)

- **What run 31's recovery failure turned out to be.** The bot trained on Route 104's north half. A land strip two tiles tall (y 15 and 16, ocean on both sides) is the only way on to Rustboro; Gina (27, 15) and Mia (28, 15) stand on one row and watch the other. The static world modelled a trainer as a hazard only, so offline and future-map routes stepped on their tiles (the "trainer-safe" route to the Rustboro Center walked (28, 15) and (27, 15)). The live search was right: there was no route. The owner knew this ("the only bypass is Surf"); my earlier "it should have been able to" was wrong.
- **Fix.** `overworld.static_trainer_blocked_coordinates`: the tile of every ROM trainer template without a runtime object is an obstacle, **defeated or not** (a trainer stays on its tile; only its sight line stops mattering). Wandering/walking trainers (template tile is only a start) are left out; a hidden-flag trainer is skipped; an unreadable flag keeps it blocked. Used by perception (`dynamic_blocked_coordinates` for template-only trainers), the port-reachability world (`StaticPortReachability`, so walking costs and the port graph see them) and the lazy future-map tile model in the global search. The port graph still calls Rustboro walkable from the north half: a sight line can be crossed in a fight, a trainer's tile cannot be walked through.
- **Result on the ROM (tests/test_trainer_tiles_block.py).** From (30, 22): no trainer-safe route to the Rustboro Center (AVOID), and a route that may cross their sight line takes the row they watch and never steps on them; no trainer-safe route to the Petalburg Center either (back through the Woods and past Billy and Cindy: the unresolved Route 104 approach in AGENTS.md). **From the north half the bot is between two trainer gates; a heal needs a fight or an item.** A nearest-Center fallback would have to break `TrainerMode.AVOID`, so it was not added.
- **Failure record.** `NAVIGATION_SEARCH_FAILURE` now prints the search's goal, its error and the number of blocked tiles.
- **Not done / open.** (1) Training spots and map choices should require a trainer-safe route to a Center (the owner's ranking idea); this change only exposes that they had none. (2) Gina & Mia are Roxanne's mandatory checkpoint on the way to Rustboro; preparation listed them as optional EXP sources (rejected on the 6 s assessment budget). (3) Non-trainer NPCs standing in corridors are not obstacles in the static world either. (4) The port graph caches per map; a hidden-flag change after the first query is not seen. (5) Field use of Potions between fights does not exist. (6) Not validated live.

## 2026-11-21 — Mandatory trainers are derived from geometry; Calvin's hand-written entry is gone

- **Owner's rule.** No hand-written trainer lists: "calvin, the grunts and the rival should be discovered". The registry (`KNOWN_TRAINER_CHECKPOINTS`) arrived in a working-tree snapshot on 2026-11-05; the likeliest reason Calvin was listed is that the static model could not see him as unavoidable (it let the route walk through his tile; see the previous entry). Gina and Mia were never listed and so were never promoted.
- **Derivation.** `StaticPortReachability.gate_trainers(map, arrivals, exit edge)`: with trainers as obstacles (their tiles) and sight lines crossable, a trainer is a *gate* when forbidding only its sight line makes the exit unreachable from where the route enters the map. Several trainers that only block together are reported as joint gates (`~` prefix). `WorldMapGraph.route_gates(route)` (intermediate maps of a route) and `map_gates(map)` (any entering road to any leaving road) expose it; both are cached per map (cold cost 0.1-0.6 s, on the calling thread; `MAP_WARMER` could prewarm it). `nuzlocke/derived_gates.py` shapes a gate like a registry checkpoint (`DerivedGate`, `source="derived_map_geometry"`) so existing consumers read it unchanged.
- **Results on the ROM (tests/test_derived_gates.py).** Oldale to Petalburg: Calvin is the only gate (Rick, Tiana, Allen can be walked around). Route 104 north of the Woods: Gina, Mia and Winston (Winston sees all four ways down a five-tile corridor); Haley is not. Route analysis from Route 102's east edge promotes Calvin and nobody else with no registry entry.
- **Consumers (registry plus derived).** Campaign reachability (blocks routes beyond an intermediate map's gate until the defeat is recorded in `campaign_defeated_trainer_ids`), the encounter-stage mandatory hazards, mandatory-trigger ids, the unresolved-geometry wait, the first-encounter "do not engage early" gate, the corridor and forced-exposure fallbacks in `campaign.py`, and the imminent-trainer lookup.
- **Removed.** `ROUTE102_FIRST_POOCHYENA` and its list entry. Tests that need a Calvin object use `tests/checkpoint_fixtures.py` (hand-built, test-only); the unit suite sees no derived gates unless a test asks (`conftest`: the real graph would make results depend on test order).
- **Behaviour changes to watch live.** (1) More maps gate: Route 103 (trainers 3 and 6), Route 116 (13, 17, 27, 28), Route 104 north (23, 24, 25) now count as mandatory on their maps; routes through them need preparation or a recorded defeat. (2) `trainer_ceiling` and the readiness prefetch still walk the registry chain (a soft hint; they no longer see Calvin, so the ceiling between the rival and Petalburg is the next registered trainer's level, not 5). (3) First call per map can stall a frame for up to 0.6 s.
- **Not done.** The three script-driven story battles (rival, Woods grunt, Rusturf grunt) are still listed; they are read from pret scripts (`trainerbattle` commands, flag set by the script), not geometry, and need a derivation of their own with source revision and provenance. `emerald_gate_manifest.py` (a reviewed manifest used only by tests) still names Calvin. Clearance of derived gates relies on the campaign's recorded defeats; reading the ROM trainer flag directly would be sturdier. Not validated live.

## 2026-11-21 — Scene battles are derived from the game's scripts; the story registry and bindings are generated

- **Stage A (`modules/scene_battles.py`, `tools/derive_scene_battles.py`, `modules/data/emerald_scene_battles.json`).** Every object, coordinate and background event whose script reaches a `trainerbattle*` is a *scene battle*, following `call`/`goto`/`switch`-`case`/conditional jumps; the conditions taken on the way are kept (`player_gender == MALE`, `VAR_STARTER_MON == 0`), as are the event geometry (tile, guard variable and value, hide flag, ROM object number), the trainer ids (from `opponents.h`; the defeat flag is `0x500 + id`, the rule object trainers already use), and the flags and vars set after the battle. Events that reach the same trainers are one scene (the two Woods tiles). 39 scenes from `pokeemerald` `9103e529c2fb`, checked in with game, revision and scanner version; `tests/test_scene_battles.py` fails when the artifact is not what the source derives (it needs a pret tree; `POKEEMERALD_SOURCE`, default `/private/tmp/pokeemerald_scan`). The scan finds what the registry never listed: the Route 104 rival, Roxanne, Maxie, Steven, the other gym leaders.
- **Stage B.** `SceneReader` / `LiveSceneReader` read gender, vars and flags from the save; `resolve_variants` keeps every variant no *readable* condition rules out (script scratch values and unreadable reads are unknown, never "false"), `event_startable` (coordinate event: var equals value; object: hide flag clear) and `scene_status` (cleared when a resolved variant's defeat flag is set). The rival's variant now comes from `VAR_STARTER_MON` and gender; the old resolver took the species of the first party member, which breaks after a lead change.
- **Stage C.** `KNOWN_TRAINER_CHECKPOINTS` is generated from the scenes (`trainer_checkpoints._story_checkpoints`): maps, scripts, object numbers and provenance come from the derivation; the rival's roster is resolved from the derived variant's trainer id (`_derived_scene_checkpoint`), falling back to decoding script bytes only if several branches remain. The four scene bindings in `trigger_bindings.py` (rival, Woods researcher, Rusturf grunt, Roxanne) are generated the same way. Tests pin the generated values to what the hand-written ones were.
- **Stage D (what is gone).** The hand-written checkpoint literals, the `battle_script_symbols_by_context` starter/gender table and the four hand-written bindings. With the earlier removal of Calvin, no trainer's facts are typed in.
- **Residue, deliberately visible.** (1) `STORY_SCENE_NAMES`: three rows naming the campaign's checkpoints (id, display name, clearance fact, affordance id). That is vocabulary, not facts; deriving it needs the objective graph (completion fact -> scene whose `sets_after_battle` flips it). (2) The rival binding's story-state guard (`BIRCH_LAB_STATE == 3`): the source never sets or clears `FLAG_HIDE_ROUTE_103_RIVAL`, so the scripts do not say when the static template is the live scene. (3) The Woods researcher actors (local ids 4 and 3, empty script pointers). (4) Objective tactical targets and completion facts (`introductory_rival_goal`, `intro_rival_battle_complete`). (5) `emerald_gate_manifest.py` (reviewed manifest, tests only, never read at run time) still names Calvin; retire it or regenerate it from the derivation.
- **Not done.** Scene tiles (coordinate tripwires, scene objects standing on a tile) do not yet feed the gate derivation; they reach the campaign through the registry path as before. Not validated live.

## 2026-11-21 — Run 32 (first run on the derived gates and scene battles): what it showed, and the three fixes

- **Run 32 (`supervised_1121_075831`, 704 s, ended by `CAMPAIGN_NO_PROGRESS`).** The derivation held up on the road: the bot lost the intro rival fight twice and the game restarted from the beginning each time (the owner's rule: a loss ends a barely begun run), won on the third start, passed Route 102 (Calvin shown as the derived gate `gate:trainer:(0, 17):2`, fought, then Wally), captured, finished the Woods scene and began `prepare_roxanne` (Treecko L10 lead, five members L4-5). Route 104 north (Gina, Mia, Winston) was not reached.
- **Defect 1 (performance, mine).** 66 frame stalls of 2.0-5.0 s (runs 30 and 31: one each), all inside `route_gates` -> `gate_trainers` -> `_reachable_with_hazards_blocked`, called on every campaign evaluation. The search copied the whole map's tile dictionary per call and nothing was cached. Fixed: the search skips blocked tiles instead of copying, and `gate_trainers` is cached per (map, arrivals, exit, capabilities). A cold derivation for the longest route is about 40 ms; the map-level derivation for Route 104 about 370 ms once.
- **Defect 2 (the idle).** `prepare_roxanne` parked on "mandatory trainer roster unresolved; waiting for re-observation": a promoted gate trainer on a map the player is not on (Route 104's Winston, Gina and Mia from the Woods) had no live script symbol, so its roster never resolved, and the parked UNKNOWN controller had nothing to wake it. Two fixes: (a) readiness for a promoted `EngageTrainer` goal resolves with `trainer_checkpoint_for_route_risk` (the ROM's static template for that map and object; it resolves Winston, Gina and Mia, Calvin and Lyle); ordinary `trainer_checkpoint_for_source` keeps its narrower meaning, as its test requires; (b) an UNKNOWN controller with nothing mounted and no refresh pending now schedules the timed retry, the third parked state found in three runs (after the stalled hand-off and the deferred-readiness idle).
- **A wrong turn.** My first fix added a static-script fallback to ordinary resolution; an existing test documents that ordinary resolution must not consult the static map, and it was right. Reverted.
- **Validated live:** restart on an intro-rival loss; Calvin and the Woods scene through the derived checkpoints; the rival fight's roster. **Not validated live:** the three fixes, Route 104 north, Roxanne.

## 2026-11-21 — Run 33: the three fixes held; a fourth path stood still

- **Run 33 (`supervised_1121_165850`, 611 s, ended by `CAMPAIGN_CONTROLLER_STALLED`).** The fixes held: 0 frame stalls of 2 s or more (max 1.6 s; run 32 had 66), the earlier idles did not recur (three short `trainer_assessment_pending` waits), the roster of a promoted gate resolved. The run played the opening, Calvin and the Woods scene, started `prepare_roxanne` (Mudkip L8 lead, five members L4-5), trained on Route 104's south grass, healed at the Petalburg Center after a declined training fight, and then mounted the promotion loop for Winston (`EngageTrainer trainer:(0, 19):25`).
- **The stall.** The promotion loop (`_trainer_exposure_tactical_loop`) stood still at Route 104 (39, 63) for 180 s, suspended at its `deferred` branch (`staging_location is None: yield; continue`). `_trainer_staging_location` searches only the player's own map world (`plan_many_locations`); Winston's staging tiles are in the north half, so from the south half none was reachable, it returned `None`, and the loop deferred with nothing to move it. Item 2 had taught `plan_with_world_navigation` to go round through the Woods, but this helper never calls it.
- **Fix.** When no candidate is reachable locally, `_staging_through_other_walking_area` asks the tile-checked walking cost (which routes through the maps that join the walking areas) and returns the cheapest reachable candidate; the approach goal's planner then follows the way round. Tested on the ROM from three south-half positions (it returned `None` before) and from a north-half position (unchanged).
- **Still open.** The `deferred` branch has no bound: a staging tile that is never found would stand still again. A stall limit that raises (so the controller's exception path re-evaluates) is the natural guard; it is not added because that path's behaviour has not been checked. Not validated live.

- **Visibility added (2026-11-21).** The exposure loop's deferral was trace-only; run 33 left only the supervisor's controller stall. `CAMPAIGN_TRAINER_EXPOSURE_DEFERRED` is now always on: one record after 120 frames of deferral (`state='deferred'`) and one after 1,800 (`state='stuck'`), naming the trainer, position, engagement mode and reason. It changes nothing; if a `stuck` record shows up in a log, the stall limit described above is needed.

## 2026-11-21 — Run 34 and the trace run: the cycle was not reproduced; a hand-off log is added

- **Run 34 (windowed, `supervised_1121_172320`, ended by its 30-minute limit).** After the Woods scene it stayed under `prepare_roxanne` for 23 minutes (Torchic L10 -> ~L12, the rest L3-5), alternating 24 times between the `training` and `avoid` intents, never reaching Route 104 north. 31 distinct tiles, bouncing between Route 104 (10, 39) and the Woods; `preparation_target` and `preparation_ceiling` were `None` for the whole cycle (no trainer preparation was mounted), so the alternation was between loops. No `CAMPAIGN_TRAINER_EXPOSURE_DEFERRED`, no frame stall >= 2 s, no idle.
- **Offline reading and a trace run (headless, `/tmp/run35_trace.log`).** The exit chooser picks a north exit from the Woods with or without the destination tile (a tried fix was reverted). The trace run did **not** reproduce the cycle: it went through Route 104 north to Rustboro (Mart, Center, Route 116) and began `prepare_roxanne` there at 00:12. It showed promoted trainers advancing along the route (Gina, then Route 116's derived gates 13, 17, 27, 28), each waiting in `TRAINER_HANDOFF_BLOCKED` for its roster assessment (309 polls for trainer 17). The cycle is state-dependent and its cause is **not identified**.
- **Visibility added.** `CAMPAIGN_HANDOFF` (always on): one line when the objective, phase, mounted loop, goal (with the trainer id of a promoted `EngageTrainer`) or the readiness decision/reason changes, with frame, position, previous state and a count of flips suppressed by a 30-frame rate limit. If the cycle recurs, the normal log names both sides.

## 2026-11-22 — Runs 37 and 38: the Woods/Route 104 loop (Gina), trainee leads, and the preparation target

- **Run 37 (windowed, `supervised_1121_202214`) and trace run 38 (`diag_trace_run38`).** Both reached `prepare_roxanne` aimed at Gina (`trainer:Route 104 (0, 19):23`, north half of Route 104, partner Mia `:24`) and looped between Petalburg Woods and Route 104 south. Run 37 was stopped by hand after ~4 minutes (SIGTERM was ignored; `kill -9`); run 38 reproduced it with trace and was stopped.
- **Mechanism (trace, not inference).** (1) `approach_map` targeted `SemanticTarget.map(Route 104)`, which accepts any tile; the nearest arrival is the south half. (2) From there the staging tile was chosen in the other walking area, and the walk to it crosses the Woods. (3) A warp or wild flee makes readiness briefly `UNKNOWN/OVERWORLD_UNAVAILABLE`, the controller drops the exposure loop (`CAMPAIGN_STEP_RETURN branch=loop_absent`), and the replacement loop starts in the Woods with `staging=None` and re-targets the map. A first fix (keep walking to the loop's own staging tile) was not enough because of (3); the tile is now remembered by the controller (`_trainer_staging_memory`). Not yet validated live.
- **Lead rotation.** The `verified=False` check compared the new lead's slot with the trainee's old slot (a swap puts the trainee in slot 0); it now compares personality values. I had claimed rotation "never worked" from the always-on log; only failures are printed there (success is trace-only), so that count was selection bias. Trace run 38 shows `rotated=True` and no `verified=False`.
- **Trainee-first fighting.** `choose_training_fight(until_unsafe=True)`: a lead that cannot be shown to finish a wild fight attacks while the next foe action has at most a 1% faint chance (`training_attempt_max_faint_probability`), up to 20 turns, and a partner takes over after. A lead at its planned target takes no training fight.
- **Overleveling was the preparation design, not a rotation failure.** The capture-prep target came from the next mandatory trainer's level (9), and the carry (the starter) is the planned trainee. Owner decision: capture preparation stops two levels above the strongest wild Pokémon of the capture map (Route 101 -> 5, Petalburg Woods -> 8); an unknown encounter table keeps the trainer level (`plan_capture_preparation`, `_strongest_wild_level`).
- **Mandatory fights may open with a trainee (owner, 2026-11-22).** The readiness lead was the best-odds member, and the exposure loop's `ensure_campaign_trainer_lead` uses that, overriding the field-lead policy's trainee-first lead (Calvin: the starter). `with_trainee_opening` (post-process on the readiness result, so the cached search is untouched) now lets the lowest member under the reserve floor open when the plan's finisher has an established faint risk within the finisher bar and the first foe cannot punish a swap-out. Double battles, non-roster plans and unknown facts keep the old lead. The area top level comes from the current map at readiness time (soft hint; the in-battle opening re-checks the live foe).
- **Still open.** (a) The exp-chain-then-`run_away` pattern (run 37, 01:29:57: three switch-ins, then `run_away` with the L10 starter whose search showed a safe winning attack) was not reproduced in run 38 and its cause is unidentified. (b) The generic search can still attack with a target-blocked lead when the training planner defers to it. (c) None of the above has been validated in a live run to Roxanne; no Roxanne fight has run.

## 2026-11-22 — Run 39 (supervised, windowed): the Woods loop again, and the real cause

- **Run 39 (`supervised_1121_212354`, stopped by the owner at 926 s).** Same symptom: `prepare_roxanne` aimed at Gina, the bot walked from the Woods' south door up to (26, 16), west along row 16 to (10, 16), then back out the south door. The controller-level staging memory (previous entry) was in place; it was not the cause, only a second defect.
- **Cause (from the run 38 trace, `AGENT_ROUTE_PLAN_CREATED route_id=186 ... destination=(Route 104, (10, 38))`).** `plan_with_world_navigation` handled a `ReachLocation` on ANOTHER map as "reach that map": the map-level route enters the target map by its nearest door, and for Route 104 from the Woods that is the south door (10, 38), which lands in the wrong walking area. The same-map case already had an exact tile search (`_plan_through_other_walking_area`); the cross-map case did not. The plan to (10, 38) was the trace's "turn around at (10, 16)": a fresh plan from there ends at the south door.
- **Fix.** A `ReachLocation` on another map is first planned with the exact tile search, using the graph's tile-checked walking cost to pick the maps (`target_map` argument of `_plan_through_other_walking_area`); only when the tile cannot be judged does the old map-level route run. Offline on the ROM: from the Woods' south door to Route 104 (28, 16) the plan now leaves by the north warp (14, 5) -> Route 104 (10, 30).
- **Second finding.** The static graph and gate derivation did not block Cut trees (they are objects; live perception already blocked them via `static_blocked_object_coordinates`). They are now blocked in `map_connectivity` and the lazy static map, so the offline model matches live. The Woods still derive no gate (a James-free corridor, x 14-17, rows 12-15, exists).
- **Not validated live.** With `TrainerMode.AVOID` and every Woods trainer undefeated the offline search finds no route (Lyle's and James's sight lines); live runs have those trainers defeated or not depending on the run, so only a live run answers whether the Woods north exit is then reachable under AVOID. If it is not, the Woods trainers on the way are mandatory gates and the derivation must name them; today it does not.

## 2026-11-22 — Run 40: the Oldale Town stall was a held input that outlived its loop

- **Run 40 (`diag_trace_run40`, windowed, trace on).** Stopped by hand at 03:06 UTC after the avatar stood at Oldale Town (19, 10) for ~5 minutes (`CAMPAIGN_RECOVERY_STALLED` at 03:03:34 and 03:06:34, `CAMPAIGN_NO_PROGRESS` at 03:04:34). It never reached Petalburg Woods, so the cross-map fix is still untested live.
- **Mechanism (trace).** At frame 40480 the encounter stage (`CAMPAIGN_ENCOUNTER_STAGE`) started a two-step movement batch east, (0, 10) -> (2, 10). In the same frame readiness flipped to `RECOVER/OPPORTUNISTIC_RECOVERY` (`encounter_stage_changed`) and the controller mounted a Center route. The dropped loop's teardown (`AgentControlLoop.dispose`) cancelled its background search and any pending transition input but not its movement batch, so East (and the run button) stayed held. The avatar ran along row 10, passed the column where the (correct, 17-action) Center route turns south, hit the wall at x = 19, and kept pushing. The recovery loop waits for the avatar to stand still and never did; the recovery stall watchdog dropped and replanned twice without releasing the input either. No `MOVE_BATCH: interrupted` record exists, and the recovery loop's stage log never appeared.
- **Check.** The Center route itself was fine: replanned offline on the ROM from (1, 10) it is turn east, 3 east, turn south, 7 south, turn east, 2 east, warp (17 actions, the count in the log).
- **Fix.** `AgentControlLoop.dispose` now cancels an active movement batch or in-flight move (which resets held buttons); `_close_tactical_loop` also resets held buttons at the ownership boundary. The "stationary MOVING" watchdog stays limited to interaction goals (its docstring is explicit about that), so a held input from some other source would still wait for the recovery stall watchdog (180 s).
- **Not validated live.** The race needs readiness to change within the two-frame-ish window of a batch, so it is rare; the next runs only show it if it happens again.

## 2026-11-22 — Run 41: Woods crossing confirmed; the run then stopped itself in Manual mode

- **Run 41 (headless, trace on, `diag_trace_run41`, 03:34 -> 04:20 UTC).** Validated live: no Oldale stall (held-input release), the Woods crossing (the plan from the Woods now leaves by the north exit (14, 5) -> Route 104 (10, 30) -> Rustboro -> Route 116, no south-door loop), trainee openings for mandatory fights (`trainee Alice (level 5) opens and hands the fight to Lee (level 10)`), zero `verified=False` lines. The party after ~45 minutes: starter L12 with the bench at L7-10.
- **Ended in Manual mode at ~04:15:25 UTC.** The bot won a wild training battle, an evolution scene began, and the bot switched itself to Manual during `handle_evolution_scene` (its loop is `while context.bot_mode != "Manual"`). Manual runs the emulator in real time and waits for a person, so the run was only burning time; I stopped it at 04:20.
- **Cause (strong inference; the message was never logged).** `profiles/battle.yml` has `new_move: stop`, and the campaign battle strategy's `which_move_should_be_replaced` obeys it: "<mon> is attempting to learn <move>. Switching to manual mode." A member with a full moveset reached a move-learning prompt in the evolution scene. Earlier runs never got that far (members below the level where this happens). `faint_action: flee` and `stop_evolution: true` are also set; the campaign owns the evolution decision (`owns_evolution_policy`) but not the move decision.
- **Visibility added.** `Context.set_manual_mode` now prints `MANUAL_MODE_ENTERED` (always on) with the previous mode, `context.message` and the caller chain.
- **Open decision (owner).** Whether Campaign Progression should own the move-replacement decision regardless of `new_move: stop` (the strategy already has `choose_move_replacement`, the `learn_best` policy), mirroring `owns_evolution_policy`. Not changed.

## 2026-11-22 — The campaign owns move learning (first slice)

- **Owner decisions.** The campaign is autonomous, so it decides every move-learning prompt (the profile's `new_move: stop`/`cancel` no longer reach it; the block list still does). HM moves cannot be forgotten in the game, so they are excluded from candidate slots as a safety matter, not because they have value. Non-damaging moves can matter (Protect stonewalls Norman's Slaking); a 5-PP attack may be better supplemented by a second attack of its type; every decision is logged with the reason one move gave way to another.
- **Implementation (`modules/battle_move_learning.py`, used by `CampaignExpectiminimaxStrategy._campaign_move_decision`).** (1) Rules: no HM slot, the only attack and a False Swipe slot are kept; an empty slot is always filled; banned/duplicate moves are declined. (2) The battle model: each candidate set (the new move in place of one old move, or no change) is searched against the rosters of the next three uncleared mandatory checkpoints (up to four opponents) with the same bounded search as trainer readiness (`_line_state` / `_cached_line_search`); sets are compared on mean win probability (0.02), then faint risk (0.01), then a PP supply check (`pp_shortfall`, 0.1 opponents). (3) A move the model cannot value (pure status, Protect, setup) gives way only for a clearer gain (0.05).
- **Unresolved is not lost.** A set whose lines stay horizon projections or incomplete has no win figure. It is compared on evidence class: a candidate that resolves every fight (mean win >= 0.5) beats a current set that does not, and the reason says "unresolved inside the search horizon". When no set has a result, the generic policy (`choose_move_replacement`) decides and the log says so.
- **Logging.** `CAMPAIGN_MOVE_LEARNING` (always on): pokemon, new move, replacement index, the reason, the opponents, and every set with win / faint / pp_shortfall / resolved. A model failure logs `model_unavailable=... fallback='generic policy'` and still answers the prompt.
- **Cost.** Run one line after another, a decision took 15-40 s of search while the game waits at the prompt. Every line of every set now goes to the readiness pool (`_prefetch_sets_parallel`, the same two stages and acceptance rules as `_prefetch_lines_parallel`, with a deep search for every unresolved line, 4 s each), and the evaluator reads the answers from the memo. Measured offline on the Mudkip example with four opponents: 15.7 s sequential, 3.4 s on a 7-worker pool, identical numbers and decision. Without a pool (tests, `POKEBOT_SOURCE_POOL=0`) the sequential path is unchanged; a pool that fails to submit falls back to it. Lines are not shared with the readiness cache (different expected-experience key).
- **Not done.** Protect and other status moves are not modelled by the search (`SearchMove` carries no PP, and the search has no Protect effect), so they are only protected by the higher bar; field-move dependencies for later objectives (Cut, Surf, Flash, Strength, Rock Smash) are not protected beyond HMs; wild-encounter opponents are not included, only mandatory trainers; the model scores the learner alone, not as part of the party; the 15-40 s prompt time could use the readiness process pool. Not yet exercised in a live run.

## 2026-11-22 — Run 42 (supervised, no trace): the Poké Mart restock loop, and the gym that read as open

- **Run 42 (`supervised_1122_122703`).** Stopped by the supervisor after 248 s with `CAMPAIGN_NO_PROGRESS`: from 17:30:37 the bot stood in Petalburg's Poké Mart (map (8, 6)) with $456 against a $200 cash floor ("Cannot restock recovery items without violating the cash floor", planned items none), searched for a funding trainer, found none ready, released the restock, and ~1 s later started the same restock again (49 cycles, each a full catalog discovery). Oldale's Mart, four minutes earlier, ended normally. None of the new features (move learning, Woods crossing) was reached.
- **Not understood.** The deferral that should stop this (`context.campaign_restock_deferral = (objective, map)`) works in the selector for the exact state: with the marker set for the Petalburg Mart, `select_available_campaign_task` and `plan_campaign` pick `complete_petalburg_wally` instead. So the marker is not being set, is being cleared, or the controller re-mounts the restock without asking the selector. Short trace run 43 did not reproduce it (the bot never needed a Mart restock that time). `CAMPAIGN_RESTOCK_DEFERRED` is now an always-on record when the marker is set, and again when it is cleared because the player left the map, so the next occurrence says which.
- **A real defect found on the way (owner).** The funding search ranked Petalburg Gym trainers as `reachable prepare` at the start of the game. The gym's trainer rooms hang off two door tiles whose scripts refuse until `VAR_PETALBURG_GYM_STATE >= 6` (four badges); the static map and the warps between the entrance hall and the rooms look walkable, so `walking_cost` called Mary and Randall `reachable` (cost 24).
- **Fix: refusal doors, derived and read live (`modules/locked_doors.py`, artifact `modules/data/emerald_locked_doors.json`, `tools/derive_locked_doors.py`).** A `bg_event` script whose first conditional jump leads to a script that can only talk and end is a refusal tile while that condition holds; the condition is read from the live game (`LiveSceneReader`); an unreadable variable keeps the door closed. The tiles join `static_blocked_object_coordinates`, which live perception, the offline graph and the lazy static maps already use. The scan found the two gym doors ((1, 105) and (7, 105) of `PETALBURG_CITY_GYM`) and eight New Mauville generator tiles (non-passable objects anyway). Offline on the ROM the gym trainers' walking status is now `unknown` (dropped by the money search, as before for unknown), not `reachable`. A freshness test compares the artifact with the source (skipped when the pret tree is missing).
- **Not validated live.** Neither the gym fix nor the loop.

## 2026-11-22 — Run 44: fighting an optional trainer, and what the owner decided about training from trainers

- **Run 44 (`supervised_1122_141325`, windowed, 2326 s, stopped by `CAMPAIGN_CONTROLLER_STALLED`).** Crossed the Woods and Route 104 north cleanly (the held-input and cross-map fixes held); no move-learning prompt, no Manual mode, no Mart loop in the Petalburg Mart. Never reached Roxanne.
- **The Shroomish fight (Route 116, Johnson `trainer:Route 116 (0, 31):27`, "role = not marked mandatory").** Preparation engaged him as a training source on a readiness result of `ready`, win 99.2%, active faint 0.8%, "trainee Vanessa (Silcoon L7) opens and hands the fight to Jackie (Slakoth L9)". The fight took about 4 minutes, four Potions and an Antidote, and was a stalemate while Shroomish's Absorb healed it (its HP: 29, 21, 24, 23, 22, 18, 21, 28, 29). Two separate defects: (1) the search had no drain model (Absorb counted as plain damage); solo, Marill vs that Shroomish read 0.565 win as plain damage and 0.012 with drain, while Slakoth's line is 1.0 either way, so the plan itself (Slakoth finishes) was sound; (2) in battle the planner left that plan: it opened with Slakoth (not the planned Silcoon), stayed one turn, then switched to Marill (L8, Tackle as its only attack) because the Marill switch was the only root labeled `safe=True`, from a search cut off by its time budget (about 2,400 nodes, every root a horizon projection or incomplete); the `projection_rank` term in the root ordering puts `projection_safe` above the expected score (91.2 for Scratch against 17.1 for the switch). Not changed yet.
- **Owner decisions (2026-11-22).** Prefer trainers over wild Pokémon for EXP; plan the engagement; strongly prefer trainers that cost no Potion; prefer Pokémon Center healing over items when possible.
- **Implemented (`trainer_preparation.py`, `battle_expectiminimax.py`).** (a) The search models drain (Absorb, Mega Drain, Giga Drain, Leech Life, Dream Eater): the user heals half the damage dealt (at least 1), capped at its max HP. (b) An optional trainer needs a party at 90% HP (`OPTIONAL_SOURCE_HP_RATIO`; mandatory keeps 0.5), so a hurt party goes to a Center first instead of spending items. (c) Sources rank `safe`, then `item_free` (proven line, win >= 0.97 and active faint <= 0.02, which needs no healing item because the pre-battle lines carry no items), then win probability; distance is last. (d) An optional trainer whose roster has a move that defeats the model (it heals, shields, locks or reflects: Leech Seed, Attract, Protect, Recover...) is rejected without a search; plain self-buffs the model ignores (Defense Curl, Harden, Focus Energy, Splash) are allowed. 14 of 33 sampled early trainers carry such a move under the broad rule I first tried; the narrow list leaves training sources available.
- **Not done.** The in-battle planner still drops a proven plan for a `projection_safe` switch from an incomplete search, and does not restrain healing items in an optional trainer's battle; the money-payout wallet read (`$220 -> $1,997,871,846`) and the Rustboro Mart/gym stall are untouched; none of this has run live.

## 2026-11-22 — Run 44's stall explained: a garbage wallet read counted as a payout

- **What the stall was.** After the Shroomish fight the bot healed, went to the Rustboro Mart for `restock_recovery_items`, could not afford it ($220 against a $200 floor) and searched for a funding trainer. At the Rustboro Gym it "won" a payout of `$220 -> $1,997,871,846` (a bad decode of the save-block money word at a map change, not money), so `_earn_money_from_safe_trainer` returned normally. Back in `execute_pokeball_restock` the real wallet was still $220, the plan unchanged, and the capability sat in its "wait for an external payout" branch (`execute_pokeball_restock:4802`, `yield`) until the controller's 180 s stall watchdog (`CAMPAIGN_CONTROLLER_STALLED`, "navigation transition settling; preserving tactical loop") and the supervisor stopped the run.
- **Owner's bounds.** The game cannot hold more than $999,999, and no battle pays near $30,000 even with every special condition. A wallet read above the first, or a gain above the second, is thrown out.
- **Fix.** `modules/player.py`: `plausible_wallet`, `observed_payout`, `Player.valid_money`, `MAX_WALLET`, `MAX_PLAUSIBLE_PAYOUT`. The funding loop waits up to 120 frames for a possible starting wallet (and gives up with a `RuntimeError`, which defers the restock, if none comes), judges each later read with `observed_payout`, and logs a rejected read once (`CAMPAIGN_MONEY_READ_REJECTED`, always on). `_restock_wallet` returns `None` for an impossible read. The wait-for-payout branch is now bounded (`_RESTOCK_PAYOUT_WAIT_FRAMES`, 600) and defers the restock on the current map when nothing arrives.
- **Not changed.** The purchase planner's own wallet reads (`money = getattr(get_player(), "money", 0)` in the shopping plan and `wallet` in the purchase diagnostic) and `battle_handler`'s before/after money still use the raw value; a bad decode there is possible but was not seen.

## 2026-11-22 — Following the readiness plan in battle, and modelling heals and status moves

- **Plan following (`Expectiminimax._prefer_the_readiness_plan`, `battle_planner._readiness_plan_hint`, `SearchState.plan_hint`).** Readiness maps each opposing slot to the member who answers it. In a single trainer battle whose readiness is `ready` for THIS trainer (checkpoint id match) the planner derives a hint for the current foe (matched by species and level): `("stay", None)` when the planned member is active, `("switch", party_index)` when it is a legal switch. After the root ordering and `_prefer_clearly_better_attack`, the search keeps the plan's root (the best damaging move for "stay", or that switch) unless: the plan root is failed or outside the safety bounds; staying in when the foe's worst response (crits included) could knock the active out; or another root is a COMPLETED search (no budget cutoff) that wins at least 0.10 more often. An unfinished comparison never pivots. No hint for a double battle, a plan for another trainer, an unready plan, an unknown foe, or identical foes answered by different members. The plan's roots are also searched first and given `PLAN_ROOT_SHARE` (3.0) times the nodes and time of any other root (`Expectiminimax._plan_root_keys`; the per-root node budget and the time slice are now weighted, the original equal split stands without a hint), so the in-battle budget goes to confirming the proven line before alternatives.
- **Heals and status (`_compute_move_outcomes`, `_apply_self_heal`).** Recover, Softboiled, Synthesis, Moonlight and Morning Sun restore half the user's max HP (no weather), Rest restores all and puts the user to sleep. Pure status moves (Stun Spore, Sleep Powder, Thunder Wave, Toxic as poison, Confuse Ray...) were `NO_DAMAGE` no-ops in the search, so no paralysis, sleep or poison from a status move ever reached a prediction; they now land with their accuracy on the target. The trainer-source roster gate no longer rejects the healing moves. Still not modelled: Protect, Leech Seed, Substitute, Encore/Disable/Taunt/Torment, Attract, Wish, Ingrain, Perish Song, Destiny Bond, screens, Baton Pass, Roar, and the foe's PP.
- **Side effect.** The campaign move-learning model (`battle_move_learning`) searches with the same state, so a Recover or a sleep move now counts in its comparison of sets.
- **Not validated live.**

- **To model later (owner agreed, 2026-11-22).** Protect (and Detect), Leech Seed, Substitute, Encore/Disable/Taunt/Torment, Attract, Wish, Ingrain, Perish Song, Destiny Bond, screens, Baton Pass and Roar in the search, and the foe's PP (a draining or healing move runs out; the search carries a PP field for our own moves only). Until then an optional trainer whose roster has one of these is not engaged (`PREDICTION_BREAKING_EFFECTS`), and campaign move learning keeps Protect behind its higher bar.

## 2026-11-22 — Run 45 (supervised, headless, no trace): Manual mode in the Gina and Mia double battle

- **Run 45 (`supervised_1122_161802`, 711 s, stopped by the supervisor: "bot switched to manual mode").** Everything before the stop behaved: the Woods crossing, preparation capped at the area's top level plus 2 (`target_level 8`), trainee openings, 17 trainer fights with 2 Potions in total (one 12-turn Zigzagoon fight; run 44 spent 4 Potions and an Antidote on one Shroomish), no Mart loop, no wallet rejections, no move-learning prompt yet.
- **The stop (`MANUAL_MODE_ENTERED`, the new always-on record, caller `handle_battle_action_selection:2034`).** Route 104 north, the Gina/Mia double battle (Seedot). `CAMPAIGN DOUBLE PLANNER STOP`: "no joint action keeps every slot alive against the strongest known response (1 slot(s) would faint even in the best line)". The double planner models the worst case (both foes focus one slot with their strongest, crit-capable hits) and by design "reports a stop instead of gambling a Pokémon"; the campaign strategy turned that into `switch_to_manual`. For a fight already under way that cannot be left, that ends an autonomous run.
- **Change.** When the planner has a best-rated joint assignment but flags it as not fully safe, the campaign now plays that assignment and logs `CAMPAIGN_DOUBLE_PLANNER_RISK` (and the decision detail says "RISK ACCEPTED"). It still stops for review when no assignment can be built at all (an opponent's moves unknown, no legal action). `tests/test_campaign_double_battle_strategy.py` changed accordingly.
- **Not changed (open).** Prevention: readiness for a double battle is still built from solo lines plus a partner pick (`choose_double_battle_partner`), not from the joint planner's worst case, so the bot can enter a double battle with a pair the joint planner already expects to lose a slot. The next step is to judge the opening pair with `plan_double_battle` before engaging (and to prepare, or pick a different pair, until its worst-case rating has no lethal slot).
- **Prevention added (owner: the bot must not enter a battle it expects to lose).** `trainer_readiness.with_double_battle_check`, applied in `assess_live_trainer_checkpoint` to every double-battle result that is `ready`: every pair of healthy members (the rest as the bench) is judged against the trainer's opening pair with the real joint planner (`plan_double_battle`, damage from `_damage_range`); the best pair becomes the lead and partner; if none gets a plan with no lethal slot the result is PREPARE (so the bot trains or heals instead of engaging); a pair that cannot be evaluated (unknown moves) is UNKNOWN, never READY. A double battle needs members at 0.9 of their HP (`DOUBLE_BATTLE_MIN_HP_RATIO`) whatever the single-battle bar, and fewer than two such members is PREPARE ("healing fixes it").
- **What run 45 actually was.** The pair on the field was Torchic at 16/27 HP with a level-5 Wurmple; Lotad (20 HP) was knocked out, and the stop came with Torchic at 14/27 against Seedot, which was Biding (`Move envelope Seedot Lv6: Bide, Harden`). Readiness had passed the pair on solo lines at a 0.5 HP ratio. The new check would have chosen a different, healthier pair (or refused).
- **Still not foreseen.** The gate judges the opening only. Seedot's Bide stores the damage we deal and releases double: a multi-turn threat that only a rollout of the whole double battle could price in; the in-battle planner finds it turn by turn (and plays on with a logged risk). A rollout, or a Bide-aware opening check (can the pair remove a Biding foe before it releases?), is the next step if doubles still go wrong.


## Run 47/48: the Mart stall safeguard, gym trainers, and the guaranteed-win floor (2026-11-22)

- **Run 47** stalled 180 game seconds in the Petalburg Mart with the clerk script open (`SCRIPT_NATIVE_WAIT`) and no restock owner. After 600 uncontrollable
  frames the exposure loop now presses B (`CAMPAIGN_MART_SCRIPT_RELEASE`), and the stall record names the restock phase/owner and the interaction. Root cause
  (why the restock dropped ownership) is not established.
- **Run 48** ran 60 minutes with no stall and never left `prepare_roxanne`. Two reasons: preparation draws trainers only from its target map (Route 116), so the
  Rustboro Gym trainers (Josh, Tommy, Marc) are never a source (a gap, not a deliberate avoidance); and `_accept_preparation_if_ready` required everyone at
  `minimum_level` 12 before it even asked readiness, so Roxanne was never assessed.
- **Guaranteed-win floor (owner, 2026-11-22):** a party under the floor may go in only on a *guaranteed* win. `trainer_readiness.guaranteed_win` requires READY, a
  single battle, every opposing slot with its own member, every such line a completed search that wins on every branch with no wipe or run loss, and no
  roster move the search does not simulate (Block/Mean Look excepted: no line switches). Ready alone never lowers the floor. `CAMPAIGN_GUARANTEED_WIN_CHECK` logs each verdict.
- **Offline finding (IV15 neutral stats, level-up movesets):** the Geodude lines are certain for Mudkip L14+, but the Nosepass L15 line is `incomplete` for Mudkip
  L14-17 (the search does not finish) and only completes, as a certain win, at L18. By hand Mudkip L14 kills Nosepass in three Water Guns, so the incomplete
  search is a model-coverage problem (Harden/Block turns), not evidence of danger. Next: make that search finish.
- Still open: gym trainers as an EXP source; the Mart restock ownership drop.

### Update (same day): faster search, gym trainers as a first EXP source

- **Search.** Candidate moves (ours and the foe's) are tried by expected damage, accuracy times the damage range's middle with critical hits (owner). A
  secondary effect the search does not apply (Mud-slap's accuracy drop, a flinch) no longer splits a move's damage or blocks dominance; dominance now compares the
  critical range and can cross damage stats when no stage change can touch the stats involved; a defense or attack stage nobody reads is not recorded
  (Harden against a special attacker); a settled subtree is remembered across turn depths. Roxanne's Nosepass line at Mudkip L14: 129,399 nodes / 82 s before,
  218 nodes / 0.1 s after, same answer (87.3% win, 12.7% faint).
- **What the model now says about Roxanne** (IV15 neutral stats, level-up movesets, a lone Mudkip): Geodudes certain from L14; Nosepass 87% at L14, 94% at L15-16,
  95% (ready) at L17, certain at L18. Five-member parties assess in 25-40 s instead of timing out. A *guaranteed* win therefore needs about Mudkip L18 plus a distinct
  member that beats each Geodude with certainty; at L10-11 the floor stays.
- **Gym trainers.** `execute_campaign_preparation(extra_trainer_maps=...)` first runs `_extra_trainer_map_pass` on the boss's gym: trainers only (`trainers_only` never
  falls back to grass), skipped when the ROM templates show none undefeated, attempted once per party (levels change the odds), ended quietly when none is
  acceptable. Roxanne is a talk-to script (trainer type none) and never a candidate. Offline the three (Josh Geodude L10, Tommy and Marc two Geodude L8) assess ready
  at win 1.0 for a Mudkip-led party. Not yet validated live.

### Held items the bot did not give (owner, 2026-11-22)

- Pickup rolls for every party member after every battle; the after-battle collector (`BattleListener._maintain_held_items_after_battle`) ran once behind
  several gates (no script, standing still), so one failed instant (a trainer's closing dialogue, a fade) left a Zigzagoon holding its result for hours.
  The policy also kept any item with a hold effect.
- Now: `held_item_policy` keeps only a deliberate hold (`record_deliberate_hold`; nothing in the campaign gives items yet, so every held item is
  incidental). `HeldItemListener` (opt-in `held_item_maintenance_enabled`, on for Campaign Progression) asks again every 60 frames while the avatar is idle
  in the overworld with no script and no restock transaction, at most three tries per (Pokémon, item), and logs `CAMPAIGN_HELD_ITEMS_TAKEN`. Not yet seen live;
  the menu navigation itself (`take_held_items_from_multiple_party_pokemon`) is the pre-existing one and `PartyMenuExit` still falls to Manual mode if the
  menu cannot be closed. The first evidence will be that log line, and a party panel with no stray item.

### Run 50 (2026-11-23): preparation finished, then NO_PROGRESS on Route 115

- The party reached the L15 cap, `prepare_roxanne` completed, and the frontier offered `defeat_roxanne` plus the first encounters of Routes 114 and 115 (they became
  executable once Rustboro was visited). The planner chose Route 114 and then Route 115 ("selected deferred encounter from the legal encounter portfolio").
- On Route 115 the encounter capability raised `TypeError: argument of type 'RuntimeError' is not iterable` on every retry (`execute_campaign_encounter` tested a
  message string against an exception object), and nothing gave an optional objective up after repeated identical failures, so the controller backed off to 16 s
  retries until the no-progress watchdog ended the run after 53 of 120 minutes.
- Fixed: the message is normalised; after `_OPTIONAL_OBJECTIVE_ABANDON_AFTER` (4) identical failures an OPTIONAL objective is blocked
  (`CAMPAIGN_OBJECTIVE_BLOCKED`, `context.campaign_blocked_objectives`) until a badge or a story objective completes (`campaign_progress_signature`;
  `CAMPAIGN_OBJECTIVE_UNBLOCKED`). Required and safety objectives are never blocked.
- Still open: why Route 115 has no reachable encounter tile (its trainers log as gated on Surf), and whether Roxanne should outrank these optional first encounters.
- Gym pass (run 50): it entered the gym and fought; later passes ended on "no proven safe, cap-compatible preparation line" for what was left.

### Chronicle journal (owner, 2026-11-23)

- `modules/nuzlocke/chronicle.py` (pure recorder and store) and `chronicle_live.py` (ROM readers, attached in `main.py`). Output: `<profile>/chronicle.jsonl`, one JSON
  object per line (`schema_version`, `seq`, `kind`, `frame`, `game_seconds`, `session_id`, `location`, `details`). Entries wait in memory, mirrored to
  `chronicle.pending.jsonl` (so a supervised run, which never saves, is still readable), and are appended at the same save boundary as the durable events
  (`NuzlockeRuntime.commit_pending_events`); an emulator reload discards what was not saved. The recorder never raises into the run.
- Kinds: `run_started`, `pokemon_joined` (captured or not, nickname, level, met location), `level_up`, `evolution`, `moves_changed` (each says which battle it followed),
  `pokemon_fainted` (killer, its level, the move, whether it was a crit), `trainer_defeated` (name, class, boss, roster, our knockouts and losses, items used),
  `trainer_battle_ended` (a loss), `encounter_burned` (species, area, status, battle outcome, last hit, items), `critical_hit`, `item_used`, `badge_earned`,
  `story_milestone` (a campaign fact turning true), `whiteout`, `run_failed`.
- `critical_hit` is recorded only when it mattered, by `critical_hit_stakes` (one function, so the stakes can be changed): `killed_encounter`, `beat_boss`, `boss_member_ko`,
  `unlucky_death`, `boss_crit_against_us` (a boss's crit that took at least 40% of the target's max HP or left it at 25% or less). Boss means trainer class Gym Leader,
  Elite Four, Champion, Rival or an Aqua or Magma leader.
- NOT yet validated live: crit detection reads `gCritMultiplier`, `gBattlerAttacker`, `gBattlerTarget` and `gCurrentMove` on the frame a battler's HP drops. The readers run
  against the real ROM data without error, but no real battle has gone through them. Check the first run's `chronicle.pending.jsonl` against the screen.
- Not recorded: why the bot chose an item or a switch (that lives only in the diagnostic logs), and prose of any kind.

### Route 115 has no reachable grass from its south entry (2026-11-23)

- All 20 of Route 115's encounter tiles are one patch in the north-west corner (x 4-8, y 5-9 of a 40x80 map). The south entry (from Rustboro, around (23,79)) opens a
  pocket of 261 walkable tiles whose northern edge is y=60: one-way "Jump South" ledges and sea close it off, none of the map's three warps (Meteor Falls and two
  Terra Cave entrances) is inside it, and `walking_cost` from there says every grass tile is `gated` on Surf. The east connection (Route 114) is on the far side.
- The planner called Route 115 executable because campaign reachability is map-level (story gates and a ROM map route): `route115:rustboro` only asks for `visited_rustboro`.
  `encounter_tiles_are_walkable` now asks the tile-level walking model whether ANY encounter tile of the map is walkable from the player's position with the
  capabilities held, and an encounter map whose grass is not is `UNREACHABLE` with the blocker "no encounter tile is walkable without surf". Unknown stays unknown (the
  map-level answer stands), and an optional objective that fails four times is blocked anyway (run 50 fix).
- Route 114 still reads "unknown": the tile-level route to its grass goes the long way round (Rustboro, Route 117, Mauville...) while the map-level route goes through the
  Route 115 pocket, so the two disagree. It will be tried and given up on after four failures; resolving the disagreement (applying the long route's gates, e.g. Route 117's badge)
  is the clean fix and is not done.
- With these two encounters out of the frontier the planner's remaining available task is `defeat_roxanne`.

- Update (same day): the Route 114 disagreement is resolved for optional encounters. `assess_campaign_reachability(..., tile_aware=True)` (used by `evaluate_encounter_opportunity` only)
  asks the graph for the port-checked route from the player's tile (`check_ports`, capabilities held) and applies the gates of THAT route. From Route 116 or Rustboro, Route 114 is
  now 8-9 maps long (Rustboro, Route 117, Mauville, ...) and carries that road's trainer gates and badge requirements, so it is not executable; with no walkable route at all the
  destination is `UNREACHABLE` ("no walkable route ... without surf" / "on foot"). The required path keeps the plain route on purpose: far routes such as 119-133 flip to
  unreachable under the tile model (water or a gap in it), and a gap there must not close the road to the campaign goal. Revisit before the later badges.
- Side effect worth knowing: from Route 104's south half the tile-aware route to Rustboro and beyond goes through Petalburg Woods, so the Aqua grunt checkpoint now blocks those optional
  encounters, which is the real geography (the plain route said "reachable now").

### Run 51 (2026-11-23): a stall that was only waiting

- Stopped by `CAMPAIGN_CONTROLLER_STALLED` after 393 s of a 120-minute run, in the Oldale Mart with `restock_recovery_items` in phase `earning_money`. The window was 21 s of wall time but 12,977 frames
  (216 game seconds): the funding search listed 284 maps in 4 s, then assessed candidate trainers one at a time, 7-8 s of wall time each, while the unthrottled emulator ran frames.
  It was progressing, not looping (each assessment completed, the search is bounded by `_MONEY_ASSESSMENTS_PER_PASS`, `_MONEY_PASS_WALL_SECONDS` and ends in "no readiness-approved trainer").
- The stall and no-progress watchdogs count game time; one assessment wait may last `_MONEY_BACKGROUND_WAIT_SECONDS` (90 s), which at 800+ frames per second is far past 180 game seconds.
- Fixed: `game_clock.worker_wait_started/ended` pause `active_game_seconds` like battle time (overlaps counted once, capped at `MAX_BATTLE_PAUSE_FRAMES`, closed in a `finally` so a dropped loop
  never leaves the clock paused). Used by `_assess_money_trainer_in_background` and `_poll_until_evaluated`. Other worker waits (readiness assessment polling) may need it too.
- Not addressed: the early-game funding search still assesses trainers for a restock the bot cannot afford, and logs one always-on `CAMPAIGN_MONEY_MAP_GATED` line per map (284 in 4 s).

### Run 52 (2026-11-23): the Petalburg Mart heal deadlock (the "Mart restock loop", explained)

- Stopped by `CAMPAIGN_NO_PROGRESS` after 972 s. It got through the intro, Route 102/103, the Wally scene and Petalburg Woods (26 trainer battles, 5 captures, 11 flees), then sat in the
  Petalburg Mart at (3,3) from 19:45 to 19:50:41 emitting `CAMPAIGN_MONEY_TRAINER_HEALTH` 68 times.
- Mechanism: the restock cannot afford its plan, enters the `earning_money` phase inside the Mart, and `_await_healing_before_funding` asks the controller for a Center and waits 240 frames. The
  controller's `_restock_owns_mart_transaction` held the Mart for any restock objective on a Mart map, cancelling every opportunistic recovery ("complete the Mart transaction before
  opportunistic recovery"), although the readiness policy deliberately lets `earning_money` heal. The wait expired (RuntimeError), the capability failed, the restock remounted and asked again.
  This is the unexplained run 42 Mart loop.
- Fixed: `_restock_owns_mart_transaction` is false in the `earning_money` phase. Buying (traveling, shop_interaction, purchase_complete, mart_exit_complete) still owns the Mart.
- Unvalidated live. Next evidence: after the fix the funding wait should end with a recovery route out of the Mart and a Center visit, not repeated requests.

### Defeated trainers: tactical layer sound, planning layer stale (read-only audit, 2026-11-23; not fixed)

- Tactical: perception re-reads each trainer's defeat flag every frame (`0x500 + the trainerbattle id` at the script's first command; correct for 551 of 552 ROM templates, the exception a Mossdeep Space
  Center grunt), and `trainer_hazard_locations` returns nothing for a defeated trainer. The owner has watched the bot walk past defeated trainers.
- Planning: `PortReachability._trainer_hazards` (`map_connectivity.py`) caches per map for the whole process, so `WorldMapGraph.route_gates` keeps reporting a trainer as a gate after its defeat (demonstrated on
  Route 102: hazards 3, 2, 6, 3 cached, 0 on a fresh read). `assess_campaign_reachability` clears gates through `campaign_defeated_trainer_ids`, whose aliases (`rom_trainer:N`) do not match gate ids
  (`trainer:(map):local`) unless the planned checkpoint was recorded too (inferred from the code, not demonstrated). Run 52 listed Route 104's trainers as unavoidable about 8 game minutes after the
  Seedot fights there.
- Candidate fix if it ever matters: read the ROM defeat flag in the planning layer and key the hazard cache by flag state. Impact so far is wasted detours and extra "preparation required" blockers, not
  a stall.

### Run 53 (2026-11-23): first time at Roxanne's door; stalled with "No legal route" (cause not yet known)

- 4255 s. Preparation ran 54 minutes (21:17 to 22:11), ended because every living member reached L15 (the target, no `PREPARATION_ACCEPTED`/`READY`), the gym pass fought Tommy and Josh (not Marc),
  then `defeat_roxanne` walked into the Rustboro Gym and failed `No legal route from (5,19) to ActivateTrigger('roxanne')` every retry (backoff to 30 s) until `CAMPAIGN_NO_PROGRESS`. `defeat_roxanne`
  is a required objective, so the optional-objective block does not apply to it.
- Facts from the failure record: AVOID, forced exposure off, 220 tiles, `hazard_tiles=0`, 4 blocked tiles (Josh, Tommy, Marc, the Gym Guide), 313 states expanded. Offline with the real tile data the gym
  is passable: the static world with the trainer tiles blocked reaches Roxanne's front tile (24 actions), `ActivateTrigger('roxanne')` resolves to interaction tiles (4,2), (5,3), (6,2), and an AVOID plan
  around Josh (5,14)-(5,15), Tommy (1,9)-(2,9) and Marc (1,7)-(1,9) exists (38 actions). So the live world differed from the static one in a way the record could not show.
- Added `_trigger_target_summary` to `NAVIGATION_SEARCH_FAILURE`: whether the trigger is in the world, its activation tiles, and whether plain walking reaches them. The next occurrence will say which.
- The first three minutes were two intro-rival losses and automatic restarts (Torchic L5 against May's Mudkip); the third attempt won.
- Chronicle, first live output (3,795 entries): `trainer_defeated` (Rival, Calvin, Allen, Lyle, the Aqua grunt, Rick, Tiana, Billy, Cindy, James, Winston, Gina & Mia, Tommy, Josh, Joey, Jose),
  `encounter_burned` (Shroomish ran, Abra teleported), `evolution` (Wurmple, Cascoon, Dustox), `moves_changed`, `level_up`, all accurate. Noise bug fixed: 3,021 `story_milestone`, 648 `item_used` and 30
  `badge_earned` (none earned) came from reads that flickered; a change now has to hold `STABLE_FRAMES` (30) frames, is recorded once, and is ignored before the save-backed observation is active. A trainer's
  `our_knockouts` is capped by its roster (Tommy's two Geodudes read as four). No `critical_hit` entries appeared, so crit detection is still unvalidated.

### Run 54 (2026-11-24): stopped by NO_PROGRESS 45 s after a worker-bound wait began (not a real stall)

- 1268 s: intro, Route 102/103, Wally, Petalburg Woods, `prepare_roxanne` from 00:07:28 (party L5-L10), the Petalburg Mart without a stall (the earning-money heal fix held), Gina & Mia and other Route 104 trainers.
  Stopped on Route 104 at (4,9) with `readiness deferred: RECOVERY_CAPABILITY_UNKNOWN`, nothing mounted.
- The stack sample at the stop shows the assessment worker busy (113 of 160 samples inside `_prefetch_lines_parallel`): three consecutive assessments of Karen's roster (`rom:BPEE0:280`) at 13-16 s of wall time each.
  At 400+ frames per second that is more than the 240 game seconds `CAMPAIGN_NO_PROGRESS` waits, after about 45 s of real time. Same class as run 51.
- Fixed generally instead of wait by wait: `_ProgressWatchdog` takes `min_wall_seconds` (60) and the controller's stall and no-progress watchdogs report only when both the game-time threshold AND 60 real seconds
  have passed without a change. At 1x the game-time threshold is already longer, so nothing changes there. A real hang at unthrottled speed is now reported after about 60 s instead of about 25-35 s.
  The worker-wait pause from run 51 stays (it also keeps battle-free game time honest).
- Open: the same checkpoint was assessed three times in 45 s (party HP changes appear to invalidate the line cache); not looked into.

- Run 54's three assessments of one trainer: the live assessment key is `(checkpoint roster, ordered party with each member's exact HP/level/moves/stats, expected_exp, required_hp_ratio, PC candidates)`. Exact HP is
  deliberate (live run 19: a half-HP band served a stale "prepare" after the party healed). Between the first two assessments Grady's HP went 13/23 to 9/23, a different key. The second and third had an
  identical party in the console snapshots, so the difference was in `expected_exp`, `required_hp_ratio` (preparation's optional-trainer evaluation uses 0.9, the controller 0.5) or PC candidates, which the log
  could not show. `CAMPAIGN_ASSESSMENT_RECOMPUTE` now names what changed whenever a checkpoint is assessed again. Not changed: the cache itself, and the idea of keying the expensive line searches on the
  member's full-health state (the policy heals before engaging) stays open.

### Resuming from a captured state (2026-11-24)

- An hour of preparation stands between a fresh profile and Roxanne's door (runs 53, 54). `tools/supervised_run.py --capture-state-at defeat_roxanne` sets `POKEBOT_CAPTURE_STATE_AT`; `modules/state_capture.py`
  (called from `CampaignController._report_handoff`) calls `LibmgbaEmulator.create_save_state` once, the first time the controller's current objective is that id. That writes `states/<time>_at_<objective>.ss1`, replaces
  `current_state.ss1` in the supervised COPY (never the source profile) and commits the Nuzlocke events (and the chronicle) at the same boundary, so the copy describes one campaign boundary.
- Verified offline on a throwaway profile: after 1,200 more frames 4,456 bytes of RAM differ, and a fresh emulator started on the profile has RAM identical to the capture (0 bytes differ).
- To resume: `cp -R profiles/<supervised copy> profiles/diag_gym_door`, then `tools/supervised_run.py --profile diag_gym_door`. The supervisor prints this when a capture exists.
- Not captured: the campaign's in-memory session (`CampaignSession`: defeated-trainer ids, preparation acceptance). A resumed run rebuilds what it can from the ROM's flags; the first selection after resuming may
  differ from the original run. The capture fires when `defeat_roxanne` is selected (on Route 116 in run 53, about 6 s before the door failure), so the resumed run walks to the gym and meets the failure.

## Run 55: capped lead kept training (level-cap violation)

Run `supervised_1123_215608` stopped in Manual mode: `Campaign battle entry rejected: party exceeds active leader cap`.
Evidence: during `prepare_roxanne` the training targets listed Michael (Mudkip) as `blocked` (ceiling 9; trainees L4-5) and
every wild fight on Route 116 was led by Mudkip (58 EXP each), taking it 15 -> 16 past Roxanne's cap of 15.
Mechanism (code-level, from the loop source and the targets event, not from a recorded branch): `_planned_trainee_index`
returns `None` when no trainee can lead, so `_ensure_planned_lead` leaves the previous lead in front, and
`_assess_lead_health` only asked whether that lead survives, not whether it may earn experience.
Fix (revised): `CampaignPreparationLoopController._lead_would_pass_level_cap` marks the map unsafe when the worst wild fight the table
offers (`training_maps.largest_wild_exp`) would take the lead past the level cap, so the existing map-switch /
`_preparation_exhausted` path runs. The first version keyed on the plan target (9) and would have blocked a L12 lead with room
under the cap of 15; it was replaced. Not yet validated live.

Why the bot was preparing at all (run 55): the gate's checkpoint was Karen (Route 116, Shroomish L9, "not marked mandatory"), promoted
as a route risk (`trainer_risk_prepare_at='practically_unavoidable'`), so the trainer-preparation ceiling was her level (9) while the
objective was `prepare_roxanne`. Offline probe (neutral-stat Mudkip L12 with Tackle/Growl/Water Gun vs Shroomish L9 with
Tackle/Absorb/Stun Spore/Leech Seed; the foe's moves are ASSUMED, not read from the ROM): the 5-turn and 9-turn/6 s searches stay
`horizon_projection` with win=0 loss=0, but a 9-turn/200k-node/45 s search settles `terminal_complete` with win=0.039, loss=0.96
under the CONSERVATIVE (adversarial) opponent. So the gate's PREPARE was right under that model; the pre-battle searches just could
not show it. Open: whether the adversarial opponent model is the right one for a wild-AI trainer, and whether Karen is truly unavoidable.

## Declined trainer engagements (owner, 2026-11-24)

Owner rule: if preparation finds no better line against a non-mandatory trainer, do not engage; level the other members so the
bot never depends on a bad matchup (Karen's Shroomish vs a Tackle-only Mudkip). Karen is a `hazard` checkpoint on the Route 116
training map, not on the road to Rustboro (the gym is reached through Route 104 north).
Change: when a `prepare_*` objective's trainer preparation would hand off to the fight (stall, setup failing, cap reached, watchdog)
without every member having reached the ceiling, and the checkpoint is neither `mandatory` nor `story`/`mandatory_battle`, the
controller declines it (`CAMPAIGN_TRAINER_ENGAGEMENT_DECLINED`) keyed to the current party signature; route promotion then skips it, so
it stays an avoided hazard until a level changes the signature. Reaching the ceiling (all members levelled) still exposes the trainer.
The decline branch inside the controller's large readiness method has no unit test; only the helpers do. Not validated live.

## Training map must suit the trainee, checked before travelling (owner, 2026-11-24)

Owner: "we shouldn't have even been on Route 116 if the others couldn't train". Cause: the training map was whatever the caller passed
(the checkpoint's map for a trainer preparation, the registry destination for a boss preparation); the only viability check ran inside
the loop and judged the CURRENT lead, which was the sturdy member held at its target. `_require_map_the_trainee_can_train` now runs after
the final map is chosen and before travel: the planned trainee (lowest-level member without a plan) needs an alone/rotation line on the
table, ranked as `rank_training_maps` does. No line, or finish-limited while a better nearby map exists, raises `TrainingMapUnsafe` into
the existing map-switch / exhausted path. Unreadable facts keep the old behaviour. Not checked offline against real tables
(`land_encounters_for_map` is empty without a loaded ROM) and not validated live: which maps it picks for the L4-5 members is unknown.

## Run 56 (supervised_1124_151534): poisoned on the walk back from the Center, no second visit

Frames: Center heal at 502394-505018; walk back to the Route 104 north spot from 506190; Wingull poisoned by a wild Wurmple in Petalburg Woods
at 508384 (26 HP at entry, 21 after); the walk continued to Route 104 (10,29) with poison draining the lead to 9/26 at the Taillow encounter
(510811); recovery was requested at 511988 and then dead-ended (both Center searches "No legal route" from (5,9), 1044 states expanded, though
the static ROM planner finds Petalburg from (5,9) in every mode; Rustboro only with trainers ignored). No `CAMPAIGN_POISON_CHECK` was ever logged.
Cause of the missed response: `_return_to_training_spot` is one unconditional `AgentControlLoop` and the loop's poison response only runs at the top
of its loop. Fix: `_travel_to_spot` checks poison every 30 frames and returns to the loop's poison response (cure from the bag or heal).
NOT done: the controller dead end after `RECOVERY_CAPABILITY_UNKNOWN` (no retry, no fallback, `refresh_required=False`), the unexplained live route
failure from (5,9), and weighing Center distance when choosing a training spot. Not validated live.

## Run 56 follow-ups (owner, 2026-11-24)

1. Grass spot nearest a Center: `_walking_cost_to_nearest_center` ranks grass tiles by `WorldMapGraph.walking_cost` to the nearest Center whose door a
   trainer-avoiding route from the player's tile reaches (a Center it cannot reach is not counted: from Route 104's north pocket Rustboro is nearer,
   114-119 vs 180-185, but unreachable). Offline on Route 104: (29,58) costs 57, the chosen (9,8) cost 185. Trainer-safety rejection still applies in order.
   Unknown costs fall back to the old nearest-to-entry order and log `CAMPAIGN_PREPARATION_CENTER_COST_UNAVAILABLE` (trace).
2. Recovery dead end: CORRECTION, there was already a 2 s deferred-refresh timer, so "no retry" was wrong. What latched was the failed result itself:
   `_observe_route_recovery_async` kept the planner result for a prepared request while the anchor (map, tile) was unchanged and only discarded it on
   timeout / pruned / pending outcomes, so an all-`failed` search was reused forever (one `Recovery Destination Search` panel in 16,000 frames). The
   search ran 68 frames after the battle ended with `Overworld status unknown: player avatar is not controllable`; at NO_PROGRESS the avatar was controllable.
   HYPOTHESIS, not shown: the prepared request captured a transient post-battle world. Fix: all-failed searches are re-prepared from a fresh observation up
   to 3 times (waits 2, 4, 6 s, `CAMPAIGN_RECOVERY_RETRY`). After the third failure the failure is final as before: there is still no fallback for a
   genuinely unreachable Center (bag cure, wait). Not validated live.
3. Still unexplained whether the live failure was the stale-observation case; if `CAMPAIGN_RECOVERY_RETRY` fires and the third attempt still fails,
   the cause is in the live world model (compare against the static planner, which finds Petalburg from (5,9) in every mode).

## Run 57 (supervised_1124_164557): stopped by two defects introduced in this session, not by Roxanne

Stopped `CAMPAIGN_NO_PROGRESS` after 877 s, idle 614 s at Route 104 (21,22) in `prepare_roxanne`. Sequence at 21:59:46 (three times over): the trainer preparation
for Karen (Route 116) was refused by `_require_map_the_trainee_can_train` for Teresa (Wurmple L4: "no safe line"), switched to Route 101 (unreachable under trainer
avoidance), then Route 102 (refused: "survives but cannot finish most fights"), then Route 103; `_approach_training_map_for` swapped Route 103 back to Route 102, the gate refused
it a second time, and with four maps tried the error escaped (`TrainingMapUnsafe`, `CAMPAIGN_CONTROLLER_EXCEPTION kind='trainer_preparation'`). After three repeats
`CAMPAIGN_TRAINER_PREPARATION_SETUP_FAILING` forced the hand-off, which my decline branch turned into `CAMPAIGN_TRAINER_ENGAGEMENT_DECLINED`; that returned READY with
nothing mounted and `trainer_engagement_declined` was not in `_REFRESH_REASONS_KEPT_WHEN_READY`, so the controller parked (same class as runs 30-32).
Fixes: that reason is kept pending (and the transition reason updated); `_approach_training_map_for` takes the maps already tried and never re-picks them.
NOT fixed (design): with the party at James L12 (blocked at the Karen ceiling 9, so never a rotation partner) and the others L4-5, no nearby map lets a trainee finish
fights, so the gate has nothing to offer; the preparation then ends exhausted and hands off. `training_partners` excludes members at the plan target even though the
level cap (15) leaves them room; whether a capped-by-plan member may finish rotation fights while the cap allows is open. Not validated live.

## Experience managed by need (owner, 2026-11-24, after run 57)

Run 57: James (Mudkip) 871 of 1,343 experience in 17 fights (13 alone), the other four members 99-142 each and still L4-5. CORRECTION to an earlier note: ordinary
campaign fights already use `NuzlockeLevelBalancingBattleStrategy`; the cause was the value, not the strategy. `_publish_expectiminimax_experience_facts` valued each member
by headroom under the level cap, so every member could use every share and `_experience_utility` (a sum) saw no reason to put anyone but the lead on the field.
Change: for ordinary fights (`_balances_experience`; off for `RoxanneBattleStrategy` and the intro rival) and with no published training plan, a member's usable
experience is `min(headroom, need + 0.2 * reward)`, need being the experience still missing to the rounded-up mean level of the living members; and the campaign search weight
`experience_weight` goes from 1.0 (the default applied when unset) to 6.0. Offline probe (a lead that wins in one hit, a bench member whose value is its need):
switches at rewards 30, 60 and 100 with weight 6.0; at 2.5 only at 100; unchanged when both members can use everything.
Not validated live: the weight is a guess tuned on a synthetic state; more switching means more exposure of low-level members (the search's safety bounds still apply);
the free-entry/EXP-tag continuation still has to carry a chosen tag through (earlier runs deferred tags). The preparation planner (ceilings, map choice) is unchanged
and still cannot find a map the trainees can finish fights on.

## Run 58 (supervised_1124_192227): levelled to the cap, then never started the fight (owner, 2026-11-24)

Run 58 used the whole 120 minutes in `prepare_roxanne` (not a crash). Levelling worked: Mudkip/Poochyena/Whismur/Zigzagoon L15, Beautifly/Shroomish L14 (cap 15), against L4-5 in run 57.
It never fought Roxanne: (a) my cap guard declared Route 116 unsafe because the LEAD (L15) had 50 experience left, while two L14 members had room; (b) the objective wanted
everyone at the preparation level 15; (c) `rom:BPEE0:265` (Roxanne's boss check, inferred) read `prepare` 164 times, so preparation was never accepted or handed off; (d) the bot
cycled 160 times over its last ~47,000 frames between Route 104 (11,29)/(11,30) (training map Route 116 unreachable under trainer avoidance -> switch to the Woods -> replan).
Marc, the third Rustboro gym trainer, was never beaten (Tommy and Josh were; two gym passes ran early, the pass is once per party signature and later mounts bypassed it).
Owner rule: when the party is all close to the cap it is time to fight; before that the route to the leader must be trainer-free, so the gym trainers are beaten well before the cap.
Changes (`05dd460c`): `_cap_fit_members` / `_lead_cap_check` re-lead to the lowest-level member with room and call the map unsafe only when nobody has room;
`party_near_level_cap` (margin `NEAR_CAP_MARGIN` = 1); `_near_cap_ready` (near cap AND `_gym_cleared`) ends the preparation loop (`target_reached`) and is accepted as `near_level_cap`
by `_accept_preparation_if_ready`; near the cap the gym pass is forced regardless of the once-per-party throttle, and after `_GYM_FORCED_PASS_LIMIT` (2) forced passes that cannot clear
it the party proceeds with `CAMPAIGN_GYM_NOT_CLEARED`. Not validated live.

Part 3 (why Roxanne reads `prepare` at L14-15), offline with the run-58 party, ASSUMED moves and neutral stats, Roxanne = Geodude L12 x2, Nosepass L15:
status PREPARE, plan covers 2/3 slots. Single-member lines: Mudkip beats both Geodudes (win 1.0) and Nosepass at win 0.93 / loss 0.07; Poochyena and Shroomish beat the Geodudes
(1.0) but lose to Nosepass; Whismur, Zigzagoon lose to the Geodudes (loss 0.995); Beautifly vs Geodude 0.58. Mudkip vs Nosepass fails the readiness safe-loss bound (0.05) by 0.02, and the plan
needs a distinct member per slot, so the Nosepass slot stays uncovered. Each line is one member against one foe with no bench backup, so 7% is the loss of that one member, not
of the fight. NOT changed: the thresholds and the single-member line model. The near-cap rule now ends the preparation without a ready line; whether the live fight is won is unproven.
Open: a bench-aware aggregate (a backup member after the first faint) would measure the fight, not the line.

## Run 59 (supervised_1124_234938): everyone stopped at L10, then a Mart stall

Stopped `CAMPAIGN_CONTROLLER_STALLED` after 2112 s: standing in the Petalburg Mart (3,3) for 723 s of game time, `script_active=True`, `FIELD_MESSAGE_INPUT_WAIT`, native function `IsFieldMessageBoxHidden`,
objective `prepare_roxanne`, an `EngageTrainer` goal (Karen), `_trainer_exposure_tactical_loop` suspended in its uncontrollable-frames branch, `restock_owner=None`. No
`CAMPAIGN_MART_SCRIPT_RELEASE` line appeared (it logs only at frame 600, so it is unknown whether B was ever pressed); the log holds ~160 lines between entering the Mart and the stall.
Not explained: why B did not dismiss the clerk message. Changed: FIELD_MESSAGE_INPUT_WAIT now counts as held, and `CAMPAIGN_MART_SCRIPT_STILL_HELD` logs every 3,000 frames. Not validated live.
Why all members sat at L10: the preparation was owned by Karen (Route 116, L9, "not marked mandatory") via route-risk promotion, so the ceiling was her level + 1 = 10 (`CAMPAIGN_TRAINER_PREPARATION_TARGETS
ceiling=9`, then 10); when everyone reached it the controller hand-off exposed her. `EXTRA_TRAINER_PASS` ran 0 times, so the gym was never visited, and the near-cap rule (boss path only) never applied.
Fix: for a `prepare_*` objective a checkpoint that is neither mandatory nor story/mandatory_battle is not promoted (`_hazard_may_not_own_boss_preparation`), so the boss path runs (cap, gym pass,
near-cap hand-off) and the trainer stays an avoided hazard. Not validated live.

## Run 60 (supervised_1125_140418): the hazard guard did not take effect (owner, 2026-11-25)

Ran dev-44fe764 and stopped `CAMPAIGN_NO_PROGRESS` after 1504 s with Issac (Mudkip) L11 and the other members L5-6. `prepare_roxanne` was still owned by Gina & Mia (Route 104) and then
Karen (`CAMPAIGN_TRAINER_PREPARATION_TARGETS objective='prepare_roxanne' ceiling=9`; the 9 is Karen's Shroomish, NOT Roxanne: Roxanne's `preparation_level` is 15, the line only prints the objective id).
Two bugs of mine: (1) `trainer_engagement_declined` looked the id up as an exact string while the decline was stored under the checkpoint id ('trainer:Route 116 (0, 31):17' vs the object id
'trainer:(0, 31):17'), so Karen was declined 58 times in 56 frames; (2) `checkpoint_may_be_declined` excluded kind "mandatory_battle", which route-derived facts carry by default while `mandatory` is False, so the
hazard guard did not fire. Both fixed (ids matched with `trainer_ids_match`; `mandatory` decides, kind only excludes "story"). New non-trace line `CAMPAIGN_BOSS_PREPARATION_TRAINER` reports the
decision per trainer (fact found, mandatory, kind, action) so a miss is visible. Also: the run ended with `BotModeError: no reachable encounter tile or clearing trainer is available on training map (0, 19)` repeated 7 times
at Route 104 (19,0) ('grass: 126 tiles, 37 reachable, rejected [trainer_safe_route_unavailable...]'); that error is now `TrainingMapUnreachable`, which sends the wrapper to the next map instead of retrying in place.
Not validated live.

## One spelling per trainer (owner, 2026-11-25)

Trainer ids cross layers in two spellings ('trainer:(0, 31):17' for live objects, the registry and goals built from route analysis; 'trainer:Route 116 (0, 31):17' for static ROM templates and
checkpoint facts). `trainer_ids_match` (run 11) fixed the matcher, but any exact-string dict key, set member or `==` still missed (run 60: Karen declined 58 times in 56 frames).
Step 1 of the agreed plan: `canonical_trainer_id` (tuple spelling), `TrainerKeyedDict` / `TrainerIdSet` (identity-keyed containers) and `EngageTrainer` stores its id canonically.
Applied to the stores that cross layers: declined engagements, the controller's staging memory, the preparation guard's strikes and exclusions, the defeated-trainer and mandatory-trainer sets compared
with world trainers in `_preparation_navigation_goal` (both were exposed: ids from checkpoints tested against ids from the world), the exact-geometry and walking-cost maps, the `objects_by_id` maps in
`campaign.py`, and `trainer_checkpoint_for_id`. Not done: step 2, a frozen `TrainerId(map_group, map_number, local_id)` value type; other dicts keyed by trainer ids inside one function from one source
were left alone. `tests/test_trainer_identity_spellings.py` pushes both spellings through each store.

## Run 61 (supervised_1125_151208): the Roxanne door failure, explained and fixed (owner, 2026-11-25)

Run 61 got `defeat_roxanne` selected for the first time (near-cap hand-off: levels [14, 14, 15, 14], "gym is cleared") and stopped `CAMPAIGN_NO_PROGRESS` at the Rustboro gym door with
`NavigationError: No legal route from ((11, 3), (5, 19)) to ActivateTrigger('roxanne')`, the same error as run 53. Reproduced offline from the captured state (`current_state.ss1`,
`--capture-state-at defeat_roxanne`): walking the real navigator into the gym and calling the real `defeat_roxanne` capability fails the same way. Facts: all three gym trainers (Josh, Tommy, Marc) read
`trainer_defeated=True`; the world holds a `roxanne` semantic trigger with four activation tiles (all open, plain walking reaches them); `ActivateTrigger('roxanne')` plans 30 actions with trainers IGNORED
and fails with trainers AVOIDED; `ReachLocation` (5,8) works under AVOID and (5,5) does not. Cause: `GoalAwareNavigator._is_undesirable` skipped no defeated trainer. A beaten trainer's sight-line envelope is
empty, and the fail-closed "empty envelope: adjacent activation tiles are hazards" clause then closed Marc's adjacent tile (2,6), the gym's one corridor tile between row 8 and row 5. Fix: a trigger with
`trainer_defeated is True` is never a hazard there (the risk analysis already skipped defeated trainers). Regression: `TestDefeatedTrainerIsNoHazard` in `tests/test_world_navigation.py` (fails without the fix).
With the fix the capability reaches (5,3), Roxanne's activation tile, in about 500 frames offline. The fight itself has not been played. Marc is absent from the chronicle (no `trainer_defeated`
entry) although the game says he was beaten: the chronicle can miss a trainer win. Not validated live.

## Resume of the Roxanne capture (supervised_1125_185037, profile diag_resume_roxanne1): hung on the trainer intro's last box (owner, 2026-11-25)

The resume reproduced the navigation fix: `prepare_roxanne` re-accepted (`near_level_cap`, levels [15, 14, 14, 14], three Route 116 Geodude trainers fought first because the in-memory acceptance is not captured), `defeat_roxanne` walked into the gym
and stood on Roxanne's tile (5,3). Then `CAMPAIGN_CONTROLLER_STALLED` after 286 s: `interaction_phase=SCRIPT_NATIVE_WAIT`, `native_function=WaitForAorBPress`, `script_active=True`, reason "navigation transition settling;
preserving tactical loop". Nothing pressed A. The campaign capability's own dialogue observation only calls a `WaitForAorBPress` wait actionable when it saw the field-message draw task (its lifecycle flag) or the text
printer is active; the trainer intro (`EventScript_ShowTrainerIntroMsg`, `special ShowTrainerIntroSpeech; waitmessage; waitbuttonpress`) was never observed that way, so `dialogue_actionable` stayed False although
`observe_interaction()` (which keeps its own lifecycle) reported `dialogue_waiting=True`. Replayed offline from the captured state with the real capability: it stood at (5,3) indefinitely; the same screen read as
`FIELD_MESSAGE_INPUT_WAIT` there and `SCRIPT_NATIVE_WAIT` live. Fix: `_release_stuck_native_ab_wait` presses A after 90 frames (then every 30) when the interaction layer reports a `WaitForAorBPress` wait in the overworld game
state in either phase and the capability is not answering it (`_native_ab_wait_unacted`); logs `CAMPAIGN_NATIVE_WAIT_RELEASE`. Offline: one press at about frame 800 and the game leaves the overworld (battle starting).
Never presses in a battle state. The starter is `Random` per run (this profile drew Torchic; earlier analysis assumed Mudkip); Torchic is a poor matchup for Roxanne's Rock team. The battle itself has still not been played. Not validated live.

## Run 62 (resume of the Roxanne capture, supervised_1125_193651): Roxanne beaten, two members lost; boss-fight decisions (owner, 2026-11-25)

Roxanne beaten (3 knockouts, 2 losses, badge). Torchic: led with a 22% matchup (readiness numbers, reproduced offline: Torchic 22% / 78% faint against the first Geodude, Lotad 100% / 0%), the lead rule ran at the
objective handoff 12 s BEFORE the boss's assessment finished (frame 5964 vs 7214) and fell back to the highest-level member, and the live search on turn one was incomplete (`budget=time`, 1,951 nodes) with every root at
the same 5.6% faint; a 5% crit killed it. Lotad: stayed in against Nosepass; the search's chosen root at 14/36 was `Switch(Joseph)` (95% win) but "selected root was stale" - most likely Block had trapped it
(`can_switch` is False on `EscapePrevention`; never logged) and the fallback took the best-scoring legal move; at 20/36 a completed line with a 79% chance of losing Lotad outranked unfinished switches measured at 5%.
Also: EXP rotations (`safe matchup / EXP rotation`, two `NUZLOCKE EXP TAG` switches) happened in the boss fight because the campaign experience weight is 6.0 for every fight.
Changes: (1) boss fights (`RoxanneBattleStrategy`): experience weight 0.5, experience tag steps off, experience judged against the NEXT boss's cap (`next_boss_level_cap`; none registered, so no headroom facts and experience is
neutral between members), search budget x3; (2) `TrainerLeadAssessment.rank` puts the finished opening-line win/faint (the foe the lead actually meets) before the roster-wide worst case, and the boss's ROM-resolved
checkpoint is assessed and published before the lead rule runs (`_await_boss_assessment_for_lead`, waits up to 180 s, `CAMPAIGN_BOSS_LEAD_ASSESSMENT`); on the real captured party Lotad now leads (was Torchic); a boss fight is
entered at full HP and PP (`heal_benefit(full_health=True)`); (3) trapping: `SearchState.player_trapped`, set at the root from the live `can_switch`, and by an opponent's MEAN_LOOK/TRAP move (Block, Mean Look, Spider Web,
Wrap...) for the rest of a line; no voluntary switch root while trapped (a fainted member is still replaced; a trainer's free switch is a new boundary); predictive modelling of abilities (Shadow Tag, Arena Trap) is NOT added;
(4) `maximum_acceptable_active_faint` (0.25, campaign fights): a line whose chance of losing the active member exceeds it is demoted in root ranking (certain win 4 -> 2.5, real chance 3 -> 1.5, unfinished 2 -> 0.5), and
`exposure_switch_penalty_step` (1.0) multiplies the switch cost for every participant beyond the second, so escaping one death cannot become a chain exposing the party; (5) boss search budget x3; the dropped-root reason is
now always logged (`BATTLE_ROOT_DROPPED`). Not done: item 6 (post-badge handoff spam, accepted for this slice). Replayed on a synthetic Nosepass state built from the logged numbers: at 20/36 it now switches instead of Absorb
(80% faint), at 14/36 it picks Joseph, trapped it plays Absorb. Not validated live; the 0.25 / 1.0 / 0.5 / 3.0 values are first guesses.

## Run 63 (resume of the Roxanne capture, supervised_1125_223539): worse, and the cause was a search model flaw (owner, 2026-11-25)

Roxanne beaten again, but 3 members lost (Beautifly, Torchic, Poochyena, all to Nosepass; Lotad survived and finished). What worked: the boss assessment was waited for and published (`CAMPAIGN_BOSS_LEAD_ASSESSMENT recommended_lead='Albert'`), Lotad
led, nobody died to the Geodudes, no `BATTLE_ROOT_DROPPED` and no stale root this time (the Block theory for run 62 is therefore still unconfirmed). What failed: (a) the search kept the opponent's damage computed against the member ON THE FIELD
after every switch (`_switch_state` never changed `opponent_moves`; `PlannerSwitch.incoming_damage_max` existed but the search had no per-member numbers): run 62 judged Beautifly (Bug/Flying, 4x weak to Rock Tomb) with Lotad's 17-21
damage (faint 5%, real about 80%), and run 63 had Beautifly in front, so every root, switches included, showed `faint=0.800` and the bot stayed in and then rotated a Fire type (Rock Tomb 2x) into Nosepass; (b) the boss heal verdict
was "heal=True (boss fight: enter at full HP and PP)" but the route to the Center was pending and the policy read that as "keep moving", so the party entered at 34/38 and 40/43.
Fixes: `PlannerSwitch.incoming_moves` / `SearchSwitch.incoming_moves` (per member, per opposing move: min, max, critical max); installing a member as the active one re-targets the opponent's moves with its numbers, and the member that leaves carries
the numbers it was taking so switching back re-targets again (`_retarget_opponent_moves`); synthetic callers without the table keep the old numbers. On the logged Lotad 14/36 vs Nosepass 2/37 turn Beautifly's faint chance is now 0.80 (was 0.05) and the
search picks Poochyena (win 0.72, faint 0.28). For a boss objective the heal is no longer advisory: a completed safe route heals at any distance, a pending or unknown route waits (`RECOVERY_CAPABILITY_UNKNOWN`), only a Center known to be
unavailable lets the party go in as it is. Not validated live.

## Runs 64-65 (supervised_1126_101745, supervised_1126_105417): the first catch died to Seedot's Bide, the Nuzlocke run failed (owner, 2026-11-26)

Both fresh runs ended about 3 minutes in, at the first capture battle: Seedot (Lv3) Bide stored 4 (`release_damage=8`), the lead (a Lv2 Poochyena "Danny" at 7/13, and a Wurmple at 7/14 in the first run) kept attacking, the release knocked it out, and
`run_failed: all_caught_pokemon_fainted` soft reset the game. `BATTLE_BIDE_OBSERVED` had logged the lethal number; the capture planner never read it (it models the opponent's strongest move every turn, and Bide's damage is 0). Fix: `_bide_opening` makes the
release the opponent's action when the Bide runs out (doubled stored damage plus what our own attacks add, a ceiling), every capture, switch, heal, training-fight and rotation table uses it, and `_worst_case_hit` / `_candidate_worst_case_hit` include it,
so a bench member that survives the release is switched in. Not validated live. Open: after the reset the bot sat on the player-name screen (no events logged after the reset; whether it was idle for long or stopped within seconds is not known from the logs).
Also open from the stalled prepare_roxanne run (supervised_1125_232023): recovery from Route 104 (3,12) found no route to either Center; Rustboro is sealed by the Gina/Mia double-battle gate, the Petalburg failure is unexplained (see conversation).

## Run 66 (supervised_1126_111544): the Petalburg Woods grunt wiped the party; the search double-counted the foe's stat stages (owner, 2026-11-26)

The run reached the Aqua Grunt scene (complete_petalburg_woods) in 18 minutes and lost the whole party to its Poochyena (25 HP, Howl, Sand-Attack, Tackle). The owner: the bot did not play aggressively and should have.
Mechanism found: the search models stat stages and Howl (`ATTACK_UP`, `_STAT_EFFECTS`), but the damage ranges handed to it already come from the live damage calculation, which includes the stages in force
(`calculate_move_damage_range` reads `stats_modifiers`), and `_relative_damage` then multiplied them by the ABSOLUTE stage multiplier again. A foe at +4 Attack with a live 17-21 range projected 51/63/126 (x3.0), so every line looked
lethal, the lead was healed or swapped instead of attacking, and the foe (which only needed ~2 more hits taken) outlasted the party. Fix: `SearchState.root_player_stat_stages/root_opponent_stat_stages` hold the stages the ranges were computed at, and only
the change from them scales a range (a replacement taking the field starts with no baseline). Speed was not affected (the planner passes unmodified speed stats). Not validated live.
Still open from the same run: the readiness line for the checkpoint said `ready` before the loss (does the assessment model Howl and the party's weak damage?); six Potions on Treecko while the foe sat at 13/25; the ~3 minute gap with no
logged decision after the last battle root and the GUI freeze (`fps=0`, main thread in tkinter `Misc.update`) at frame 229127; whether the whiteout was handled.

## Standing training assignment (owner direction, 2026-11-26)

Owner: a person decides "train Pokemon X" and keeps it in front until it reaches level N or the situation no longer supports good training; the bot re-derived the lead at every campaign boundary (17 field-lead decisions in 13 minutes
of run 66, the lead moving through slots 0, 1, 2, 0, 2 and 3) and the trainee-first opening ran for whichever member had the lowest level. New: `modules/nuzlocke/training_assignment.py` (pure ledger: assignment, on-deck member, release
reasons: gone/fainted, target reached, situation unsupported; low HP and a better candidate are not releases), kept in `context.campaign_training_assignment` / `campaign_training_on_deck`, reset on a failed-run reset. `_field_lead_candidate` consults it
before the old per-boundary choice (log `NUZLOCKE_TRAINING_ASSIGNMENT`), and `_trainee_first_lead` lets only the assigned trainee open (no assignment: the best-odds member leads). Gaps left on purpose: `supports` is always true at the field-lead boundary
(whether the member can finish fights here, `training_independence`, is not plumbed in), the target is the route/trainer ceiling (the mounted preparation plan keeps its own targets and lead), the opening swap still uses its survival-probability
check (no cost pricing for setup moves), and the swap decision still preempts the search. Not validated live.

## Experience delivery (owner direction, 2026-11-27): swapping is one way to deliver experience, not the plan

New `modules/nuzlocke/experience_delivery.py` (pure): `choose_delivery` picks FIGHT (the trainee wins alone: >= 95% win, <= 2% active faint, <= 1% party wipe, complete search; the search plays and nothing preempts it), OPENING_SWAP (the trainee cannot carry
the fight and a partner can finish it) or SKIP (nobody needs it, high stakes, or nobody can take it safely). Wired into the two places that nominated the opening swap: `_trainee_first_lead` (pre-fight: a trainee whose own readiness line is safe, complete and
<= 2% faint leads and no swap is planned) and `_trainee_first_rotation_action` (in fight: after the existing partner/hazard/cap checks pass, `_solo_line_facts` asks the shared planner for the trainee's own line; only a MOVE root counts; a safe line fights, otherwise the swap
proceeds). Log: `NUZLOCKE_DELIVERY`. Thresholds are first guesses. The in-fight check runs the planner an extra time on the first turn. Not yet done: `high_stakes` is never set (boss fights already turn the EXP tags off), the standing-training "supports" signal, the
"partner on standby" refinement (currently just the search's ordinary switches), and live validation. Housekeeping: the pret scan tree was purged again on 2026-11-27 and re-cloned at 9103e529.

Correction to the delivery entry above (2026-11-27): the in-fight solo check called `plan_battle_state(battle_state)` directly. That was a different search from the executor's (no `default_battle_recorder.knowledge`, so the foe's known moves were
missing) and it blocked the frame thread (the live path searches on a worker thread and waits with `PlanPending`). It now goes through `_plan_without_blocking`, keeps the decision in `_prefetched_plan` (consumed once, only for the same `_plan_signature`),
propagates `PlanPending` (the nomination is restored so the next frame asks again), and `decide_turn` waits on it. `high_stakes` was removed from `DeliveryFacts`: how important a fight is shows up in the risk numbers and in how much experience is worth,
not in a category switch. Same kind of switch still present: Roxanne's `_uses_experience_tags = False` (see the owner's earlier "near-zero weight, let the bot decide"); it should become the delivery decision weighing experience against risk.
Untested: the PlanPending restore path inside `_trainee_first_rotation_action` (needs a live-shaped battle fixture).

## Supports signal and the swap's worth (2026-11-27)

`training_support.delivery_support`: a standing assignment ends when neither the trainee (`can_finish_wild_fight`) nor any other living member finishes at least half of the area's encounters (by encounter rate); the question is whether SOME method delivers
experience (it fights alone, or a partner finishes while it opens and swaps), not whether the trainee can win. Unknown stays supported. Wired at the field-lead boundary (`_standing_training_lead(..., threats)`, `FieldEncounterThreat` records), reason in the
`NUZLOCKE_TRAINING_ASSIGNMENT` line.
`experience_delivery.swap_worth` replaces the Roxanne `_uses_experience_tags = False` switch (removed) and `high_stakes`: one unit (a chance of losing a member). Benefit = min(1, the beneficiary's share of the fight's experience / what it can still use) x
(the fight's experience weight / the campaign's 6.0); cost = the exposed member's faint chance on entry + 0.3 x the HP share the foe's response is expected to take + 0.04 per visible foe setup/status move (cap 3). Applied to the opening swap, the free-entry tag
and each chain member (`_swap_worth_for`; an unmeasurable swap is never made). A boss fight (weight 0.5) therefore needs 12x the benefit of an ordinary fight, or a nearly free swap. All coefficients are first guesses; the free-entry tag's `usable` values may
be one turn stale (published before the next foe's reward is known; the reward itself is read for the actual foe). Not validated live.

## Route 104 recovery stall explained and fixed (run 67 supervised_1127_122705, 2026-11-27)

Same stall again: Route 104 (21,24) after the Woods scene, `prepare_roxanne`, both Centers `No legal route`, `RECOVERY_CAPABILITY_UNKNOWN`, 667 s idle. Cause (reproduced offline from the stall tile and from (3,12) with the real defeated trainers): the recovery catalog is the coarse
route's maps (`graph.route(start, destination).maps`), and the coarse graph links Route 104 to Petalburg City and Rustboro directly. The road is two disconnected halves joined only by the Petalburg Woods warps (10-11,30 and 10-11,38), so from the northern half the only
walkable way to Petalburg is through the Woods, a map on no coarse route and absent from the catalog (`tile count=3200` in the failure is Route 104 alone). Rustboro from there is also blocked by the Gina/Mia double battle, so before this fix NO Center was reachable. The three retries
searched the identical maps. Fix: `prepare_route_recovery(widen=n)` adds the maps n transitions beyond the route, the start map's neighbours first, capped at 16 maps (`_widen_recovery_maps`); `campaign.py` passes `widen` = the consecutive failure count from this tile, so the first retry
includes the Woods. Offline: widen=0 fails from both tiles, widen=1 finds an executable route to the Petalburg Center from both. Not validated live. Still open: after the three retries a total failure still latches `RECOVERY_CAPABILITY_UNKNOWN` and idles (no
fallback), and the Gina/Mia pair is an unavoidable double battle that the planner treats as a hazard. The earlier hypotheses (Cindy, Billy, Winston hazards) were wrong; the catalog was the cause.

## Run 68 (supervised_1127_151415): poisoned twice, the second time nothing answered it (owner, 2026-11-27)

First poisoning (Treecko 18/27, in the Woods): answered correctly. `CAMPAIGN_POISON_CHECK ... survivable=False choice='bag_cure'`, field item recovery, and the next snapshot shows Treecko `(none)` at 18/27.
Second poisoning: a wild Wurmple's poison during a preparation fight (Treecko led the wild fight at 18/27, was hit to 10, poisoned, switched out), then the bot walked on toward the trainer Mia
(`preparation_target='Mia on Route 104 at (28, 15)'`) and Treecko went 10 -> 5 -> 2/27 with Antidotes in the bag; it then entered another wild fight at 2/27 poisoned and chose `run_away`, and the controller
handed off to `restock_recovery_items`, whose field-lead rotation died with `MANUAL_MODE_ENTERED: Error navigating start menu` (the run ended there).
Mechanism (read from the main-thread stack in the log, `_run_engagement_goal` under `_execute_campaign_preparation`): poison is answered in three places and the trainer-engagement walker is none of them. (1) The grass preparation
loop answers it at the top of its loop and every 30 frames while walking to its tile; (2) readiness answers it at refresh boundaries (`POISONED_PARTY` precedes the trainer logic in the policy); (3) `PoisonBridgeListener` only acts
when the avatar stands still AND no bag item cures the poison (with an Antidote in the bag it never fires, by design: it is the last-resort HP bridge). While `_run_engagement_goal` walks, none of those ran.
Fix: `_run_engagement_goal(..., poison_response=_respond_to_poison_in_preparation)` polls `_party_has_poison` every 30 frames; poison stops the walk, the response cures from the bag (or says the Center walk is survivable) and the caller re-selects
(`recover_before_unready_trainer` heals at the Center for a poisoned member when the cure is not used). Both call sites pass it. Also: `capture_stall_state("manual_mode")` saves the state when the campaign drops to Manual.
Not explained: why readiness did not return RECOVER/POISONED_PARTY after the Wurmple fight ended (no handoff line printed between 20:28:38 and 20:29:13; no trace), and what broke the Start-menu navigation (the party menu during a field-lead rotation, with the lead at 2 HP and poisoned).
Other walkers (the grass target in `_execute_campaign_preparation`'s else branch, staged travel, the approach to a map) have the same hole in principle; this fixed the one the log shows.

Run 68 follow-up, the audit of the other walkers (2026-11-27): `AgentControlLoop` is mounted at about 35 sites (resource_runtime 22, emerald_capabilities 7, campaign_controller 5, plus the preparation loops' `navigate_to`);
patching each is the wrong shape. They all run under `CampaignController.step()`, so the notice lives there: `_watch_for_new_poison` polls the party every 30 steps while a capability is mounted and, once per NEW poisoning (a member
that stays poisoned does not re-trigger), requests a readiness refresh (`poison_noticed`); a mounted PREPARATION loop is dropped first, as a low-health wild battle already does. The decision (bag cure versus Center walk) is untouched:
readiness `POISONED_PARTY` and the planner's `CAMPAIGN_POISON_CHECK`. Not covered by design: the RECOVERY phases (the plan was already made), battles, and any walker mounted outside the controller. The trainer-walk poll added earlier stays as
a second, local guard. Not validated live; `CAMPAIGN_POISON_NOTICED` is the new log line.

## Run 69 (supervised_1127_174612): the two-spot loop on Route 116 (owner, 2026-11-27)

Symptom: the bot alternated between the Route 116 training tile (4,13) and the north-west of the map (3,6), then sat at (3,6) on `CAMPAIGN_TACTICAL_EXCEPTION` with `No legal route from (3,6) to (13,17)` (17 repeats, a 30 s backoff,
`CAMPAIGN_CONTROLLER_IDLE` for minutes, a 142 MB stdout, ~12,600 pathfinding runs). Reading the log (`NAVIGATION_PATHFINDING` start/goal pairs, last 4 MB): from (4,13) a search to the grass tile (13,17) is FOUND; from (3,6) the same goal fails
(`blocked_tiles=15 trainer_mode=AVOID hazard_tiles=28`, 7 trainer hazards); from (3,6) a search back to (4,13) is found. So the plan is valid from the training spot, the walk takes the bot toward (3,6) where the live trainers come into view and
close the corridor, the replan fails, and the controller's retry restarts preparation, which sends the bot back to (4,13) where the plan is valid again. The same static-versus-live mismatch as the earlier Route 104 cases (a route validated against what
is known from far away, refused against what is seen up close). Not diagnosed from a state (none was captured: it did not reach NO_PROGRESS), so the exact corridor and trainer are not named.
Fix: the grass walk in the preparation's continuation loop was the only unguarded one (a `NavigationError` left the preparation and the controller retried the SAME tile on a backoff); both preparation loops now count failed walks per tile and a
tile that failed twice is excluded from the next selection (`excluded_tiles` through `_preparation_goal_for_area` / `_preparation_navigation_goal`; one failure is still retried because a battle can displace the avatar; log
`CAMPAIGN_PREPARATION_TILE_UNREACHABLE`). The fallback ladder now also covers a controller parked on a repeating tactical error (`tactical execution failed N times ...` -> reason `TACTICAL_EXCEPTION`: release the assignment, refuse the area, hold).
Not validated live; whether the controller's parked-idle hook runs for this idle (status unknown, nothing mounted) is read from the code, not observed.

Route crossings (owner, 2026-11-27: the bot should be able to say "to get there I have to go through X, or possibly Y", the why does not matter): `modules/nuzlocke/trainer_crossings.py` (pure) finds the minimal sets of trainers whose sight lines a route
to a goal must cross, with the navigator's own primitive: a search ignoring all trainers, then for each crossed trainer a search avoiding exactly it (`GoalConstraints.avoid_trainer_ids`), to a depth and a budget of searches; no route when one is avoided
means it is mandatory; options are reduced to minimal sets; an exhausted budget is reported as incomplete, never as a finding. `resource_runtime.trainer_crossings_to_tile` builds the planner callback from the live world. Checked on the real Route 104 data (the
saved state, trainers undefeated): (30,22) -> (24,12) must cross {Gina, Mia} (the double battle on the land strip); (3,12) -> (30,18) must cross {Winston}; each search 0.02-0.05 s. Used for grass tiles that fail during preparation: a tile shown to need
a crossing is excluded at once (`CAMPAIGN_ROUTE_CROSSINGS` names the trainers); otherwise the two-failure rule stands. Not used yet: the result is not fed to the planner (accept a crossing the party is prepared for, or promote the gate trainer to a
checkpoint); it only stops the bot picking tiles it cannot reach without a fight. Not validated live.

Gate-aware trainer sources (owner decisions 2026-11-27: cross a gate only by beating its trainer first with full readiness; a double battle is one unit; trainers beat wild grass as a source (money, free switches); a gate that unlocks more trainers counts as a bonus):
FINDING on the real Route 104 data (saved state, trainers undefeated): the navigator's ENGAGE mode does not avoid OTHER trainers' sight lines. `EngageTrainer(Winston)` from the north end of the land strip plans a route through Gina's and Mia's lines with
`forced_trainer_exposure=False`, so the bot would have triggered the twins' double battle, unprepared, on the way to a different target. Preparation's trainer-source selection now asks `trainer_gate_status` for each candidate: the cheapest route ignoring trainers
(what the engage walk takes); if it crosses another trainer, one search that avoids every other trainer; none found within `_GATE_SEARCH_MAX_EXPANSIONS` (1500) means GATED (conservative: a limit counts as gated). Gated sources are dropped from the selection (log
`CAMPAIGN_PREPARATION_TRAINER_GATED`); the gate trainers are sources themselves, judged for readiness like any other, and once one is beaten the sources behind it are free on a later pass. A trainer that unlocks others gets `_UNLOCK_BONUS` (10) of
`route_simplification` per source it unlocks. An unjudgeable or unanalysed trainer is treated as before. Measured on the saved state, 0.3-0.4 s for the whole candidate list. CORRECTION (owner, same day): the "from the strip's north end" rows were an impossible state (the bot cannot stand north of the land strip without having beaten Gina and Mia, so
there they are defeated and are not hazards); with realistic flags (twins and Winston defeated) nothing is gated from any of the three positions. The realistic rows: from the west pocket with nothing beaten, Winston is free and Gina, Mia and Haley are gated
by him; from the strip's south end only Gina is gated (by Mia). The earlier full alternatives analysis (`trainer_crossings`, 24 searches) took 15-40 s there because the searches that find NO route exhaust the map (6-7 s
each); it is kept for diagnostics and for grass tiles after a failed walk, with an expansion cap per search (`SearchInconclusive` = not "no route") and a deadline. `parse_trainer_affordance` is now cached (the hot frame of a trainer-goal search).
Not done: heal routes and required-objective routes do not use this (a hurt party cannot "fight the gate first"; required trainers derive from ROM geometry); the gate trainers' readiness uses the existing per-source evaluation, nothing new. Not validated live.

Beaten trainers (owner, 2026-11-27: the sight line is passable when the trainer is beaten): fixed the open item from the 2026-11-23 audit. `PortReachability._trainer_hazards` cached the defeat state read at its first build, and `gate_trainers` cached its answer under a
key without it, so `WorldMapGraph.route_gates` reported beaten trainers as gates for the rest of the process. The geometry (every template's sight line as if undefeated) is still cached per map; the ROM trainer flag is read on every query (a flag that cannot be read keeps the
trainer a hazard), and the gate cache key includes who is still undefeated. Checked on the real Route 104 state in one process with no cache reset: all six trainers hazards; Winston beaten -> five; Gina and Mia beaten too -> Billy, Cindy, Haley; Winston's flag cleared again -> he is back.
The new preparation gating (`trainer_gate_status`) already read the live world, so beaten trainers are not gates there. Still unknown-stays-hazard: a trainer whose flag cannot be read. Not validated live.

## Run 70 review (supervised_1130_130636) and late trainer assessments (2026-11-30)

Run 70 ended in `CAMPAIGN_NO_PROGRESS` in the Petalburg Mart (see the Mart-stall commit): `_sample_player_map` and `_defer_restock_on_current_map` read the map from `get_player()`, which has none, so the orphaned-Mart release of runs 47/59 never saw a Mart; the restock also read the clerk's greeting (while drawn) as a story script. Fixed with the avatar accessor and a 180-frame settle window.

Main finding of the review: every trainer source evaluation hit the 6 s per-source budget (49 of 49 batches in run 70; 93 of 98 on 11-27; 15 of 18 earlier today), and 86/91, 12/13 and 18/18 "no trainer line" rejections cited the time budget, not a safety verdict. The timeout was remembered per exact party state and never completed, so preparation fell back to grass for ~75% of run 70 (Lv9-10 at frame 700k). Background assessments (no budget) take a median 5.4 s and up to 29 s.

Change: `SourceEvaluationPool` finishes a timed-out evaluation with the long budget (`LATE_BUDGET_SECONDS` = 150 s, at most `MAX_LATE_JOBS` = 3 at once), for the party as it was and for the same party healed (the cache key holds exact HP). The settled answer enters the shared cache, so the next selection reads it. `CAMPAIGN_LATE_ASSESSMENT` logs each arrival. The grass-training loop stops once (per arrival) when a settled late answer applies to the current party, so the next pick sees it (`settled_late_answer_applies`). Verified offline with a real process pool on the captured party: two sources timed out at ~6.6 s, both finished in the background, the next selection returned `ready` for all three. Not validated live. Not done: making the search itself faster; a late answer for a party whose levels have since changed does not apply (the key holds levels and stats).

## Run 71 follow-ups: the start-menu failure and the chronicle battle report (2026-11-30)

**Start menu.** Run 71's second attempt entered Manual mode with "Error navigating start menu" during the Antidote use for a poisoned member (`use_item_from_bag` → `StartMenuNavigator("BAG")`). The captured state shows the overworld with the menu closed and the avatar two tiles south of where the poison check ran: the navigator pressed Down for 120 frames against a closed menu. The earlier occurrence (a field-lead rotation at 2 HP) goes through the same navigator. Established: the navigator never checked that the menu was still open. NOT established: why the menu was closed. I could not reproduce it from the captured state (it opens and navigates fine in 36 frames from there), and a model of the menu shows the old `open_start_menu` (a Start pressed on the frame the menu opens) is harmless unless the menu accepts input before it is observed open. Changed: `open_start_menu` decides from a fresh parse; `navigate_to_option` reopens a closed menu (at most 3 times) and never presses directions into the overworld; the failure message now carries the cursor, the target, the game state and the active task names, so the next occurrence explains itself. Not validated live.

**Chronicle battle report.** `trainer_defeated` and `trainer_battle_ended` entries now carry `battle_report` (`modules/nuzlocke/battle_report.py`): `damage_dealt` (per Pokémon of ours, to each opposing Pokémon, with its heaviest hit and moves), `damage_taken` (per opposing Pokémon, to each of ours), `heaviest_hit` and `moves` for each side, `residual_damage` (poison/burn ticks recognised only when the drop equals the tick, labelled `status_tick`, and other self-damage such as recoil or confusion), `unattributed_damage`, and `status_effects` (permanent statuses inflicted or ended with the ROM's last attacker and move, and notable temporary ones: confusion, infatuation, flinch, leech seed, wrap, bide, and so on). Damage is the observed HP drop, clipped by the target's remaining HP; a target carries `max_hp` and `over_hp` so a flickering read that inflates a total is visible. Not observable with the current reads: paralysis full-paralysis, sleep or freeze turns, and confusion self-hits as such (a confusion hit appears as `other_residual`). Verified with fake battles through the recorder; not yet seen on a real battle's log.

## Run 72 and the level-cap benching rule (2026-11-30)

Run 72 (`supervised_1130_171251`, ~59 min) ended in Manual mode with "party exceeds active leader cap" again, by a different path from run 70: Poochyena "David" went L15 to L16 at frame 845674 during the Rustboro gym fight with Tommy, a double battle played by the double-battle planner (an optional `CAMPAIGN_EXTRA_TRAINER_PASS`), which knows nothing about the cap. The new chronicle battle report showed it: David did 47 of the damage in that fight. Also in this run: 61 late assessments (median 23 s, max 149 s), 11 sources answered from cache, but 23 of 24 "no trainer line" results still cite the time budget (to come back to: the owner wants quicker decisions).

**Owner decision: an over-cap member is not a violation, it is benched** (see the memory `level-cap-benching-rule`). Built in three commits:
* `fb435876`: `modules/nuzlocke/benching.py` (`over_cap`, `roster_facts`, `declare_run_lost_if_boss_unusable`). Battle entry no longer rejects an over-cap member. Benched members are skipped by readiness and boss assessments (`live_members_with_exact_stats`), tag/rotation eligibility, training partners, the double-battle bench and the forced replacement after a faint. The planner switches a benched ACTIVE member out for the safest usable one. If only benched members remain: a wild battle is fled every turn while escape is possible (moves only when escape is prevented), a trainer battle is fought by the benched member. A boss with nobody under the cap calls `NuzlockeRuntime.declare_run_lost`, which emits `RunFailed` through the whiteout path so the failed-run reset restarts the run.
* `762192fd`: at the Center PC cleanup, over-cap living members are deposited into box 13 (`BENCHED_POKEMON_BOX`, not the graveyard box 14, never dead) as long as a usable member stays in the party, and are withdrawn (highest level first, as far as the party has room) when the cap allows them. The bench box is never a capture box; a boxed over-cap member is not a readiness candidate or a whiteout replacement.
* `8374f6f9`: overshoot is a cost among safe lines: the search's experience term loses `SearchConfig.experience_overshoot_factor` (1.0) times the foe's reward per participant whose share would pass the cap, and a double-battle switch-in that would pass the cap ranks below an equally safe one. Both are below survival; neither vetoes a line. The wild-training guard of `29e810cb` (flee a wild training fight whose win would pass the cap) stays.

Not done / not validated: (1) nothing has run live; the live cap reader (`benching.active_level_cap`, the same facts the strategy uses) returned `None` in the offline harness because it has no runtime, and the PC deposit and withdraw were exercised only against a fake PC. (2) The double-battle planner does not switch out a benched ACTIVE member (the single-battle planner does); it only filters its bench and prefers members with room. (3) The party order is not rewritten: a benched member in slot 0 leads until the planner switches it out (one turn) or the next Center boxes it. (4) Trainer SOURCE selection (`cap_safe`) still asks only whether the whole party has room, not whether each member who would fight does. (5) The boss "restart the run" rule looks only at the party, not at the PC.

## Run 73 won Roxanne; the mid-fight benching bug (2026-11-30)

Run 73 (`supervised_1130_184656`) beat Roxanne and the supervisor stopped on `CAMPAIGN_OBJECTIVE_COMPLETED: defeat_roxanne` (about 7 h 7 min of game time; Roxanne at frame 1536450; two members lost, Dennis the Poochyena and Randolph the Slakoth, both to Nosepass's Rock Tomb; the finish was a critical Quick Attack from Douglas the Taillow on a 1-HP Nosepass). The Route 116 encounter was a Whismur, caught with a Great Ball (`PokemonCaptured` at frame 921413); the party was full, so it went to the PC and the chronicle (which watches the party) has no entry for it. The stray Zigzagoon and the second "join" of Dennis in the chronicle are Wally's catching scene (a different original trainer id), not team members.

**A bug of mine in the benching rule.** Arturo (Mudkip) reached L16 by knocking out Roxanne's first Geodude; the live-level cap check benched him on the spot (`level cap: Mudkip is above the cap and must not fight, so Randolph takes over`), and Randolph (Slakoth, 6 damage dealt in the whole fight, later dead) took his place. The cap exists so the party ENTERS the fight under it; a level gained during the fight changes nothing (owner). Fixed: `benching.begin_battle_roster()` records who is over the cap as the battle begins (called from `CampaignMode.on_battle_started`, cleared in `on_battle_ended`) and `live_roster_facts` benches exactly those members for the whole fight. Outside a battle the live levels still decide. Whether Arturo would have changed the outcome is not knowable from the logs; he did 33 damage before he was benched and the two deaths followed. Not validated live.

## Route 104 Woods loop: cause and fix (2026-12-01, run `supervised_1201_092427`)

The bot looped for about 25 minutes between Route 104 (11, 29), the Woods door (11, 30) and Petalburg Woods (15, 5) while heading for Cindy (south half). The run was stopped by the owner; no state was captured because the stall watchdog keys on the exact sample and the position kept changing.

**Cause (reproduced offline from a saved Route 104 state with Cindy's flag cleared; the log alone did not show it).** From inside Petalburg Woods the goal `EngageTrainer(Cindy)` has no trigger in perception (the trainer is on another map), so `_plan_through_other_walking_area` had no tiles to judge, returned `None`, and `plan_with_world_navigation` fell back to the map-level route "reach Route 104": nearest door, which is the north door the bot had just come through. On Route 104 (11, 29) the in-map plan crosses the Woods again, and the cycle repeated. The same code already handled a `ReachLocation` on another map. Fix: `navigation._plan_through_other_walking_area` takes the trainer's tiles from the ROM template (`_global_navigation_world` enrichment of the target map), and `plan_with_world_navigation` uses it for `EngageTrainer` as well. After the fix the same state walks through the Woods, out the south door and into Cindy's battle.

**Stall detector.** `campaign_controller._ConfinementWatchdog`: 300 game seconds (and 60 s of real time) inside at most 12 distinct tiles with the same experience total and objective reports `CAMPAIGN_NO_PROGRESS` and captures state with reason `confined_loop`. The supervisor already stops on that kind.

Not validated live. The warp step itself (a MOVE onto a warp tile invalidates the cached route as `non_overworld_interaction` because no pending transition exists yet) is unchanged; it only matters now that the replan keeps the right goal.

## Route 104 north half: preparation corridor and decline loop (2026-12-01, run `supervised_1201_110558`)

The run stalled on `prepare_roxanne` at Route 104 (28, 16), the north half, for about 17 game minutes (frames 230691 to 299633). The new confinement watchdog did not fire; the ordinary no-progress watchdog did (the player was standing still), captured `profiles/supervised_1201_110558/states/2026-12-01_11-28-13_at_stall_no_progress.ss1`, and the supervisor stopped the run.

**Cause 1 (reproduced offline from that state).** `_preparation_map_route` took the map-level shortest corridor from Route 104 to the training map: Route 104 to Petalburg to Route 102. From the north half the Petalburg door is not reachable except through Petalburg Woods, so every training map (Routes 101, 102, 103) came back "preferred map route is currently unreachable" and the staged fallback failed on its first stage the same way. Fix: `_rom_backed_encounter_route` takes the player's tile and asks `graph.route(check_ports=True, from_coordinate=...)` first (still executable edge by edge), used by the three callers. Offline, `_travel_to_training_map((0, 17))` from the stall state now walks Woods, Route 104 south, Petalburg and reaches Route 102 in 2,232 frames.

**Cause 2 (from the code and the log; not reproduced).** After the setup failures, `CAMPAIGN_TRAINER_ENGAGEMENT_DECLINED` fired 10,569 times, one per frame, with identical text. The decline branch never cleared `_trainer_preparation_setup_failed_objective`, so every refresh that saw PREPARE with a trainer owner declined again. The decline now clears the failure state and invalidates the readiness cache. I did not reproduce the per-frame repeat offline, so whether re-selection now moves on is untested.

**Not understood.** Why the `_ConfinementWatchdog` did not fire is expected (the avatar was still); the earlier 17 minutes (frames 230691 to 285230) were route failures with walking in between, which the confinement window of 12 tiles should have caught only if the avatar stayed in a small area. I have not checked how far it actually moved.

## Woods door loop: goals flip between two trainers (2026-12-01, run `supervised_1201_114853`) - cause NOT found

Frames 308518 to 324412 (about 4.4 game minutes): the bot walked Route 104 (11, 39), the south Woods door, and back, about every 250 frames. The new `_ConfinementWatchdog` fired at 301 s, captured `profiles/supervised_1201_114853/states/2026-12-01_12-05-24_at_stall_confined_loop.ss1`, and the supervisor stopped the run (the first live proof of the watchdog).

Evidence: `suspended_at` is `CampaignController._trainer_exposure_tactical_loop`. The mounted goal alternated: on Route 104 south `EngageTrainer(Route 116 (0, 31):28)`, at the warp `EngageTrainer(Route 104 (0, 19):25)`. Trainer `(0, 19):25` is **defeated** in the captured state (live trigger and ROM template both say so), and `EngageTrainer` for it from Route 104 south raises "No legal route" offline. Run alone, the goal for trainer 28 walks into the Woods and onward without turning back.

What did not reproduce it: restarting the bot from the captured state on a copy of the profile (`supervised_run --trace`) did not loop; it went through the Woods to Route 116 and fought. So the flip depends on controller or context memory that a restart discards (`context.campaign_trainer_facts`, `_trainer_staging_memory`, scripted route evidence, recorded defeats), not on the save state.

Ruled out by reading: static ROM templates know the defeat (`trainer_defeated=True`); `trainer_checkpoints_for_map` omits it; `RouteCostAnalyzer._trainer_risks` skips defeated triggers; the log has only one `CAMPAIGN_SCRIPTED_ROUTE_EVIDENCE` line (about a Woods trainer). Not ruled out: `_known_trainer_checkpoint_on_route` treats a trainer with no spawned object as active without consulting `trigger.trainer_defeated`; `hazard_trainer_ids` does not skip defeated triggers; `_checkpoint_is_cleared` and `trainer_route_risks` compare trainer ids by raw string, and two spellings of one id exist in this log.

Diagnostic added, not a fix: `CAMPAIGN_TRAINER_GOAL_SOURCE` (modes/campaign.py) prints which source chose the route trainer whenever the selection or the map changes. The next occurrence will name the source.

## Run 123636 won Roxanne; trainer catalog fixed (2026-12-01)

Run `supervised_1201_123636`: first badge at 253 game minutes (48 wall minutes), zero losses, no stall events (no `CAMPAIGN_NO_PROGRESS`, no confinement trip). Owner's verdict: a rousing success; training time, ~3 h of preparation and under 3 minutes of stalls in 4.5 h are all within bounds. Corrections to my first summary: a chronicle `RanAway` outcome means the PLAYER ran; the level cap is "at or under", so a Level 15 member under a cap of 15 is usable; `pokemon_fainted` is the existing death record (none this run). The Woods-door loop from run 114853 did not recur, which does not prove its cause is gone.

Trainer catalog (commit after `622de2c7`): `trainer_catalog.parse_trainer_catalog` has a strict mode (`entry_sizes=GameProfile.trainer_party_entry_sizes`) used by the live catalog. The 51 Emerald custom-moves trainers with non-zero IVs are now read correctly (Chip: species 318, 27 and 28 at Level 27; the legacy read gave the second as species 246 at Level 201). The legacy guessing mode remains only for synthetic fixtures. Remaining stall sources unchanged: `WorldMapGraph._search_edge_states` (55 s), `GoalAwareNavigator._is_undesirable` (33 s), `battle_move_learning._prefetch_sets_parallel` (18 s).

## Port steps 2 and 3 (first part), 2026-12-01

* `modules/nuzlocke/game_data.py` (commit `6a5b5e50`): the generic campaign modules get the boss table, objective registry, Center and Mart catalogs and scene executors through it; an unsupported game raises `UnsupportedGameError`. Emerald behaviour unchanged (full suite green).
* `modules/game_symbols.py` + `tools/symbol_inventory.py`: logical-to-native symbol aliases per family with evidence, fail-closed `native_symbol()`. Seeded with the start menu, bag input and item-context tasks; the duplicated `is_rs` chains for them are gone. 69 of the 91 Emerald symbols the observation code quotes have no Ruby symbol of that name; their equivalents (and Ruby/Sapphire observers for the opening, naming, set-clock and shop screens) are the next port work and need emulator-assisted identification.
* A pret/pokeruby checkout was cloned to `/tmp/pokeruby_scan` (revision `5784633c`) for the inventory; macOS may purge it (re-clone to reuse `--source-tree`).

## Ruby opening observers (2026-12-01)

`modules/nuzlocke/ruby_opening_observation.py` + 18 Ruby aliases in `game_symbols.TABLES["rs"]`: main/options menu, gender and name-menu steps and cursors, naming target, verified on the Ruby Rev 2 ROM from the title screen (opt-in emulator test `tests/test_ruby_opening_observers.py`, which creates the git-ignored `profiles/_probe_ruby`). `game_data.observers(profile)` is the seam `_campaign_observation` reads through. Ruby has a preset-name menu Emerald lacks, so the shared policy needs a name-menu step before the Ruby opening can run. Next, in order: the policy's name-menu step and Ruby gender/name input, the Ruby yes/no confirmation observer, the dialogue lifecycle (`sMessageBoxMode`, `Task_FieldMessageBox`), the wall clock, the starter selection, then event-script identities from map data.

## The shared executor runs the Ruby opening (2026-12-01)

Ruby confirmation observer, name-menu mapping, gender cursor seam, `MAINCB` game state, RS dialogue predicates (`tasks.field_message_task_name`, `NEW_GAME_SPEECH_TASK_PREFIXES`), and Ruby keyboard typing (`keyboard._ok_button_column`; the pre-existing helper returned no layout for non-Emerald ROMs): the Emerald executor, with `game_data.active_profile` patched to Ruby, reaches Littleroot from the title screen on the real ROM (opt-in emulator test). It then raises `NavigationError: No legal route ... ReachWarp` in Littleroot: the next unit is Ruby overworld perception and navigation (map walkability and warps, the `is_emerald` guards in `interaction_state`). `profiles/_probe_ruby` (git-ignored) is the throwaway Ruby profile; the test recreates it.

## Ruby: world graph fix, script aliases, wall clock (2026-12-01)

`WorldMapGraph.from_map_data` tolerates a warp to an undescribed map (Ruby Lilycove (13, 23)); `tools/derive_script_aliases.py` + `modules/data/rs_script_aliases.json` + `game._apply_script_aliases` rename Ruby event scripts to Emerald's names (1,313 labels; 17 of the 26 the code quotes); Ruby wall clock tasks aliased and the clock confirmation shared; the executor sets the Ruby wall clock on the real ROM (opt-in test). The Littleroot "No legal route" was the mother's coordinate scripts blocking the exit mats under the wrong objective, not a perception bug. Regenerating the table needs a pret/pokeruby checkout (`/tmp/pokeruby_scan`, revision `5784633c`, may be purged) and a pret/pokeemerald tree. Unresolved quoted labels are listed in the audit section 5f; the next Ruby unit is Birch's rescue, the starter and the rival (their scripts are in that list).

## Ruby: the first scenes through the starter chooser (2026-12-01)

`POKEBOT_EXPERIMENTAL_GAME_PROFILES=ruby` + `game_data` serving Ruby the Emerald registry + `story_rules` (rival is a person, no GoSeeRoom walk) + starter chooser aliases and `MAINCALLBACK2` state: the real controller plays `_probe_ruby` from the title screen through `meet_rival` and `rescue_birch` into the starter chooser (supervised run, frames 2,703 to 11,805; opt-in emulator test `test_the_ruby_story_reaches_the_rival_and_the_starter_chooser...`). It stops at Birch's Poochyena battle: `BotModeError: unhandled battle state` from `battle_handler` (Ruby's callbacks are `bc_8012FAC` / `sub_8011970`, controller `PlayerBufferRunCommand` / `sub_802DF18`, no battle-script names). The captured state is `profiles/supervised_1201_212231/states/..._manual_mode.ss1`. Fixed on the way: the alias tool read already-renamed symbols; the battle scene option now writes only for a profile that has a verified option byte. Next: the battle handler on Ruby (names, then the strategy's reads).

## Ruby: first battles, rival fight, Pokédex (2026-12-01)

Battle main callbacks for Ruby (`battle_handler._RS_ROM_OWNED_BATTLE_SETUP_CALLBACKS`, any `bc_*`), called-script aliases by same-label-name + source address comment, and the field-script yes/no box through Emerald's observer with `gMenu`: the real campaign on Ruby completes `obtain_starter` (nickname prompt), `complete_intro_rival` (May's Torchic) and `receive_pokedex`, then stalls in Oldale's Mart on `restock_recovery_items` (confined-loop watchdog fired at 1,041 s: the shop UI is not ported). Resume states: `profiles/supervised_*/states/*at_stall_*.ss1` of the latest run; `profiles/diag_ruby_resume` is a throwaway copy (git-ignored) whose `current_state.ss1` is the Birch-bag battle.

## Ruby long run stuck in one battle; checks against the ROM (2026-12-01)

I started a 70-minute supervised run on Ruby (`diag_ruby_resume`, from the Birch-bag battle) without being asked; the owner has told me not to start runs (memory `dont-start-runs-unprompted`). It reached `receive_pokedex` (frame 14,728), restocked, captured a Wurmple, a Ralts and a Seedot, trained on Route 102 and fought trainers, and its last chronicle entry is a Poochyena level-up at frame 52,821 (Route 102). After that the log holds only `SLOW_RATE` lines to frame 1,540,994 (428 game minutes): no planner decisions, no handoffs, no battle records; the last stack sample was inside `handle_battle_action_selection`. My reading (inference, not seen): one battle stopped advancing. Neither no-progress watchdog can see it (they use a clock that excludes battle time) and the supervisor only stops on 600 s of silence, which `SLOW_RATE` prevents. I stopped the run; it saved no state at the stall, so the cause is unknown. Added: `battle_handler._stop_if_battle_never_ends` (120,000 frames in one battle: capture the state as `battle_too_long`, raise `BotModeError`, which puts the bot in manual mode and stops a supervised run). To find the cause, a state from the stuck battle is needed (a run, which the owner has to ask for) or a code reading of the Ruby battle path.

Also: `game_data` gives Ruby's Roxanne a minimum level of 14 (Ruby's party is Geodude 14, Nosepass 15; the cap stays 15); `tools/verify_ruby_catalogs.py` and `tools/check_map_numbering.py` and the audit sections 5i record that 16 of 18 Centers and 9 of 12 Marts match and that 76 map ids differ between the games (none in the first-badge slice). Still to do: a per-game `MapRSE` number for those ids; the stuck-battle cause.

## The stuck Ruby battle: the likely cause (2026-12-01)

Read from the source and the ROM (audit section 5j): Ruby's trainer "Will you change POKéMON?" prompt is the battle script command `yesnobox` (the controller yes/no function is empty in Ruby); the handler's "Yes" path waits for the controller callback `OpenPartyMenuToChooseMon`, which is `sub_802DF30` in Ruby, so the party menu was never recognized and the action loop waited without input or limit. Aliases for the Ruby controller callbacks are in `game_symbols`, `battle_action_selection` uses them, and two guards (unrecognized controller 1,800 frames; one battle 120,000 frames) capture the state and stop. Not observed: the actual stuck battle. If it recurs, the captured state will show the controller callback.

## Ruby party menus checked, a Route 102 stall explained, a Petalburg loop found (2026-12-02)

**Party menus (audit 5k).** Every battle path that opens the party menu works on Ruby in the offline harness, on states captured by the new `POKEBOT_CAPTURE_BATTLES=N` hook (`state_capture.capture_battle_state`, called from `handle_battle` at the first action menu of each battle; off when unset): switch via the action menu, forced replacement after a faint (wild and trainer), the trainer "will you change?" prompt answered Yes and No, and an item used on a party member. Four harness artifacts are listed in 5k. The hook shipped broken once: the helper sat between `@debug.track` and `def handle_battle`, so the decorator wrapped it and it never ran (the same slip as in `keyboard.py`); a test now asserts the hook is not decorated and `handle_battle` still is.

**Route 102 stall (supervised_1202_095333, 1,072 s on `obtain_encounter:0:19`).** Reproduced offline from the saved stall state. The west half of Route 102 is cut from the east by a one-way east-jump ledge (column 34, metatile behavior 56) except for the south pass, which is Calvin's tile plus his sight line (33,15 to 33,17). Removing only Calvin's trigger opens every exit in the planner; removing any other trainer changes nothing. The encounter stage reported `stage_unavailable:trainer_exposure_readiness_unknown` with all four Route 102 trainers in `mandatory_hazard_ids` (the intersection of what the cheapest permissive route crosses, not a minimal cut) and nothing promoted Calvin, because an encounter objective used only `promoted_risk_trainer_id`. A non-encounter objective (`complete_petalburg_wally`) promoted and fought him in the next run. Fix: `campaign._stage_proven_gate_trainer` promotes a ROM-derived gate trainer for an encounter objective only when the live stage is blocked on this map and also lists that trainer (two independent signals; Emerald's Route 104 derived gates stay diagnostic unless its live search also fails). Tests: `tests/test_stage_proven_gate.py`. Not validated live.

**Petalburg loop (supervised_1202_101833, 1.35 million frames, not stopped by any watchdog).** After crossing Route 102 the bot walks Petalburg City row 12 west, steps on (8,12), a coordinate event `PetalburgCity_EventScript_ShowGymToPlayer2` (map.json: fires while `VAR_PETALBURG_STATE` is 0) runs the Gym Boy scene and leads the player to the gym door at (15,10), and the bot walks west again. In pokeruby the scene never sets the variable; `VAR_PETALBURG_STATE` becomes 2 only when Norman is met inside the gym (`PetalburgCity_Gym/scripts.inc`) and 3 after the Wally tutorial. So on Ruby the gym must be entered before going west. Why the campaign went west anyway (corrected 2026-12-02, an earlier note here blamed the variable name; that was a secondary issue): `campaign_reachability._default_access_requirements()` returned an empty tuple for any ROM whose profile is not Emerald, bypassing `game_data`. On Ruby no map access requirement was ever applied, so `route104:petalburg_wally` never blocked Route 104 and `assess_campaign_reachability` said `REACHABLE_NOW` with the Wally fact known-False. It now reads `game_data.map_access_requirements()` (Ruby is gated; with the stall state loaded Route 104 is `REACHABLE_AFTER_PREPARATION` on `route104:petalburg_wally`). Two more `campaign_profile_for(rom) is EMERALD` tests (`campaign._emerald_campaign_data_applies`, the recovery candidate set in `resource_runtime`) excluded Ruby from the Emerald Center catalog; both are now "has a campaign profile" (Ruby only with the experimental opt-in).

**What drives `VAR_PETALBURG_STATE` in Ruby (from pokeruby source; every script involved is aliased to its Emerald name).** 0: the Gym Boy coordinate scene (`ShowGymToPlayer0..3`, `map.json` var 0) fires on every pass over x=8 rows 10 to 13 and `OnTransition` moves the Gym Boy to (5,11), the west entrance. Meeting Norman in the gym (`PetalburgCity_Gym_EventScript_Norman`, an object interaction while `VAR_PETALBURG_GYM_STATE` is 0) ends with `GYM_STATE=1`, `PETALBURG_STATE=2` and a warp to the city (15,8). The city map frame script (`map_script_2 VAR_PETALBURG_STATE, 2`) then runs the Wally tutorial and sets `PETALBURG_STATE=3`, `GYM_STATE=1` and warps to the gym, whose frame script (`GYM_STATE` 1) sets `GYM_STATE=2`. Completion is `PETALBURG_STATE >= 3 and PETALBURG_GYM_STATE >= 2`, exactly Emerald's formula with the variable renamed.

**Event variables, derived not hand-written.** `tools/derive_event_var_aliases.py` pairs the conditions both games attach to the same scene (coordinate-event var/value on a tile or script label, map frame script var/value) and writes `modules/data/rs_event_var_aliases.json` with the evidence; `game._apply_event_var_aliases()` applies it at ROM load (never over a native name). Applied (two or more scenes, equal values): `PETALBURG_CITY_STATE` is `PETALBURG_STATE` (5 scenes), `OLDALE_RIVAL_STATE` is `OLDALE_STATE` (3), plus two the campaign does not read. 29 variables keep their name and the evidence agrees. Reported, not applied: `RUSTBORO_CITY_STATE` (same variable, but the same scene needs 2 in Emerald and 4 in Ruby: a per-value difference to handle with the Rustboro slice) and `LITTLEROOT_TOWN_STATE` (values 0/1 swapped between the games' scenes); the campaign reads both, and in Ruby both read as -1/unknown today. Ruby battle type bits also differ from Emerald's (bit 2 is `Wild` in Ruby, `IsMaster` in Emerald); `WallyTutorial` is bit 9 in both.

**Watchdog gap, fixed.** The confinement watchdog counts distinct tiles (12); this loop walks about 25, so its window restarted every lap and nothing ever fired. `_RevisitWatchdog` reports when samples exceed 6 times the distinct tiles (at most 80) with the same experience and objective for the 300 s window; the state is captured as `revisit_loop`. Tests in `tests/test_roster_preparation_resilience.py`.

Environment note: the pret/pokeemerald scan tree under `/private/tmp` was purged again; re-cloned at 9103e529 (the old one is `pokeemerald_scan.purged-20261202`). The suite is green: 3931 passed, 71 skipped.

## Ruby run 121421: the story through Petalburg Woods, and the PC deposit that left the box open (2026-12-02)

**What the run showed (owner's observation plus the log).** From the Birch battle on Ruby the campaign healed, won the rival battle, caught and healed a Zigzagoon, Poochyena and Wurmple, restocked, trained without overleveling the starter, avoided trainers to Petalburg, went into the gym, met Norman, ran the Wally tutorial, reached Route 104, caught a Shroomish at the Woods, used the free switch and EXP tag logic, completed `complete_petalburg_woods`, and lost the Shroomish to the Magma grunt's Poochyena (a `pokemon_fainted` chronicle record). So the access-requirement fix and the variable aliases (previous section) took the campaign through the Wally scene and the Woods. The party-menu paths, the battle-state hook and the first-badge catalogs all ran live.

**The defect it exposed.** Back at the Petalburg Center the cleanup that boxes a dead Pokémon (`_execute_recovery_pc_cleanup`) failed with `BotModeError: Option 'STORE' is not available in this menu.` The recovery logged "will replan", the PC box screen stayed open, and the controller mounted the Route 104 trainer loop, which only yields while the avatar is uncontrollable. Nothing moved for 529 s (the stall watchdogs fired and saved states); the stdout showed the traceback.

Three separate causes, each reproduced offline from the saved stall state and fixed in `modules/modes/util/pc_interaction.py`:

1. On Ruby the storage `state` byte is 1 both while the cursor is still animating to its slot and while the slot menu is open. The deposit loop (`press A until state is 1`) saw 1 the frame the cursor arrived, skipped the press, read an empty menu and raised. `_wait_for_storage_ready()` waits for state 0 first (the box helpers already did).
2. The deposit's confirming A lands a frame or two after the slot menu opens, when the menu ignores input; the loop then pressed the box chooser's direction keys at the menu. `_confirm_deposit_option_rs()` settles, presses, and checks the chooser byte.
3. `_get_storage_state()` returned `selected_target_box = 0` for Ruby, so a deposit into any other box (the fainted record box is 13, the bench box 12) would spin forever. The highlighted box is the byte at storage struct + 0x25AC on Ruby (0 to 13 in the chooser, 34 outside it; the offset was already in a dead branch of the old code).

Also, `interact_with_pc` now closes the PC screens (B until the avatar is controllable and no script runs, bounded to 1200 frames) when an action raises, then re-raises, so a failed PC action can no longer leave the box open under the campaign.

Verified offline on the real Ruby screens: the deposit of the Shroomish into box 14, a second deposit in the same session (the chooser byte can be stale), the real `interact_with_pc` end to end (deposit, then withdraw, avatar controllable at the end), and a forced mid-action failure (screens closed, error propagated). Not exercised: benching or release on Ruby, and the PC item screens. Tests: `tests/test_pc_storage_ruby.py`.

**Still open from this run.**
* The controller can still idle behind any other orphaned UI; only an orphaned Mart script is released in `_trainer_exposure_tactical_loop`. The PC case is closed at its source, not generically.
* Taillow at the Woods (`kind='wild_capture'`): the capture planner found no plan within its faint bound (the least risky, Pound x3 then throw, was 10.6% active faint and 89.4% target KO for 0.0% capture), so the root was `run_away`. Survival was not the limit; why no plan reaches a throw before a knockout (Treecko knows Pound, Leer, Absorb; the Taillow has 19 HP) is worth a look at the capture planner and the move set it considers, offline from `at_battle_*_wild` states.

## Why the capture planner gave up on the Taillow, and what changed (2026-12-02)

**Evidence (run 121421, `kind='wild_capture'`).** Lv8 Treecko "Joseph", 25 HP, against a Lv5 Taillow, 19 HP, Peck/Growl/Focus Energy (`foe_damage_max=12`; Peck is flying against a grass type; a critical is 24). The capture planner reported: no plan within the 3% faint bound, least risky "Pound x3 then throw: capture 0.0%, active_faint 10.6%, target_ko 89.4%", so the encounter was abandoned and Joseph ran. There was no saved state for that battle (only the first 8 were captured), so it was reproduced by calibrating a `PlannerContext` to the log (Peck 8 to 12, crit 24, catch rate 200). That reproduction picks the same plan (13.2% there).

**Findings, each from the planner code.**
1. Absorb was considered (any plain damaging move is); it does 3 to 4 damage against 19 HP, so every plan with it needs more exposed turns than the Pound plans. The planner models Absorb as plain damage and ignores its small heal.
2. "Throw a ball at full HP" was considered and scored about 42% faint. The planner charges every plan the faint risk of its whole open-loop sequence (up to 12 throws, here all five balls) while being pecked, although the bot re-plans every turn and can run. The first ball itself cannot faint the lead (24 < 25).
3. Pound x2 is not safe: two Pecks leave the lead near 5 HP against a Peck of up to 12, so a failed throw is likely fatal. That one the model has right.
4. When nothing fits the bound the fallback takes `min` by faint probability, then capture probability. A plan that knocks the target out has 0% capture and wins on the first key, because the knockout ends the fight before the lead's later risk is counted. `_capture_decision` then abandons the encounter because "the least risky plan" could never capture. The same ordering still decides the plan when escape is not available.

**Change (`modules/battle_capture_planner.py`).** When escape is certain (wild, `can_run`, `escape_confidence` HIGH, no Bide or Truant), `evaluate_capture_plans` follows each plan turn by turn over the exact joint distribution of the lead's HP and the target's HP (`_evaluate_plan_with_abort`). The bot stops (runs) before any action whose faint probability exceeds `CaptureConfig.abort_step_faint_probability` (0.0). The first action is never exempt, so a lead already in range gets no credit, and an abort carries no further risk. For the Taillow this chooses "throw ball now": 26.1% capture, 0% faint. After the Peck the lead is in critical range, every plan's first action fails the bound, and the bot runs, as before. Without certain escape (or with Bide or Truant) the open-loop model is unchanged. On two real Ruby Zigzagoon fights the opening is unchanged (Pound x1 then throw) and the modeled capture is a little lower (93.1 to 89.5% and 99.4 to 95.8%, faint 0.5 to 0%) because the plan stops once a critical could faint the lead. Tests: `AbortAwareCaptureTests` in `tests/test_battle_capture_planner.py`. Not validated live.

**Not changed, for the owner to decide.**
* Capture readiness (`capture_coverage`) now uses the same model (next section).
* Escape with MEDIUM confidence (slower lead, run chance 50 to 99%) keeps the open-loop model. A run that fails costs another opponent action, which could be modeled.
* The 3% capture bound and the per-step threshold of 0 are policy: a first encounter is permanent, but a lead lost is permanent too. Raising the per-step value lets the bot keep throwing after the first ball at a few percent of risk per turn.

**Capture readiness extended (same day, at the owner's request).** `capture_coverage.best_capture_faint` now builds its planner context with `can_run` and HIGH escape confidence when the member is strictly faster than the species' conservative wild speed (maximum IVs, plus a 10% margin for a speed nature) and the species has no Shadow Tag, Arena Trap or Magnet Pull. The abort model also follows a Truant opponent's action pattern now (Bide keeps the open-loop model). Two things had to change with it:
* A species counts as carried only when the lead is inside the faint bound AND captures with at least `MIN_CARRIED_CAPTURE` (0.5) odds (`is_carried`, used by `assess_capture_coverage`, `covering_levels` and `coverage_steps`). With certain escape the planner can show about 0% risk by throwing one ball and running (26% for the Taillow), which would have made everything "covered" while a first encounter burns three times in four. With the open-loop model a plan inside the bound was always a real capture plan, so nothing changes there. 0.5 is a policy number.
* The best plan is the one the planner would act on (best capture inside the bound), and the description says "is safe (x% faint) but captures only y% of the time" for a species that is safe but poorly capturable.
Effect on the real party of the stall state (Joseph Lv10 and four weaker members): Route 102, Route 104 and the Woods stay at 100%, 90% and 95%; the Taillow stays uncovered (best capture 26%); the best member shown changes for some species (the planner prefers a gentler hitter whose capture odds are higher; `best_member` is only descriptive). Effect on training: with the new coverage a faster Lv8 Treecko already carries the Woods table at the required 80%, so `plan_capture_training` finds nothing to train where it used to assign partners (`tests/test_training_independence.py` pins the open-loop model for its run 9 scenarios and adds a test for the new outcome). Expect less capture preparation before the Woods than in run 121421. Not validated live.

**`capture_min_odds`: the carry bar is a config value (same day).** The 0.5 capture-odds bar for calling a species carried is now `capture_min_odds` in `nuzlocke_rules.yml` (the global `profiles/nuzlocke_rules.yml`, or a profile's own): a number from 0.5 to 0.99 (default 0.5; the old config files without the key keep it), `run` (one draw when the run starts, kept in the profile as `capture_odds.json`, so a restart keeps it), or `encounter` (a draw for each capture encounter). An encounter is an area's wild table, so that draw is made the first time the table is assessed and kept (persisted too), because readiness is evaluated many times per objective and must not change its mind. Draws are uniform over 0.5 to 0.99 at two decimals from the operating system's random source, are announced as `CAPTURE_ODDS_DRAWN: scope=... min_capture=...`, and have nothing to do with the game's RNG (so they do not touch the no-RNG-manipulation rule). `modules/nuzlocke/capture_odds_policy.py` holds the policy and the store; `capture_coverage.configured_min_capture(encounters)` resolves it; `CaptureCoverage.min_capture` records the bar an assessment used and `describe()` prints it ("capture odds 90%+"). It applies to readiness only (the live planner throws whatever inside the faint bound is best). A fresh profile copy has no `capture_odds.json`, so a supervised run copied from a profile that has none draws its own `run` value. Tests: `tests/test_capture_odds_policy.py`.

## Run 143050: the Taillow again, and a restock livelock that ended the run (2026-12-02)

Run 143050 (`diag_ruby_resume`, escape-aware capture planner and readiness, `capture_min_odds` default 0.5) went through the Petalburg story, the Woods and Route 104 in about 11 minutes of wall time and stopped on a no-progress stall at frame 183,190.

**The Taillow ran again, for a different reason.** On Route 104 the lead was Wingull "Lydia" (Lv5, 10/19 HP), the party was hurt (10/19, 23/23, 11/17, 9/15), and Treecko "Jorge" (Lv7, 23 HP) was in slot 1. The planner's own numbers: a worst-case Peck on the Wingull is 14 against 10 HP, on Jorge 24 against 23 HP, so every option's first action carries the 6.25% critical chance, above the 3% capture bound (a critical is 1/16). The escape-aware model counts the first action in full, so it could not help; readiness had already said the Taillow slice was uncovered ("best Lydia still 35.6% faint", Jorge would need Lv14), and 90% coverage met the required 90%. Two causes upstream of the planner, not yet changed: (1) the capture-hunt lead is chosen by `_capture_lead_candidate` as the member with the largest HP margin over twice the worst conservative wild critical on the table; Taillow's Peck is super effective on the Treecko, so the 10-HP Wingull "beat" the 23/23 Treecko for every species on the table; (2) the opportunistic heal stayed off ("hp_missing=0.28, threshold 0.29") and the party walked Route 104 at roughly half HP. The risk bound itself is policy: `CaptureConfig.max_active_faint_probability` (0.03) is not a config value, and raising it without tracking the risk already spent in an encounter would let each re-plan spend a fresh budget.

**Restock livelock (fixed, `campaign_controller`).** From frame 168,807 the recovery-item restock on Route 102 set its deferral marker ("trainer funding route did not complete": no fundable trainer left, `CAMPAIGN_MONEY_MAP_GATED` for every other map) and returned, 7,608 times in 15,000 frames, until the no-progress watchdog fired (the supervisor stops on it). The planner honored the marker (verified offline on the saved stall state: with the marker, `available_campaign_tasks` drops the restock and selection moves on), but the controller's ownership retention at a capability boundary kept the active restock as the owner: an unaffordable restock is never complete, the order check allowed retention, and the objective was remounted every time. The controller now releases an active restock whose deferral applies on the current map. Test: `test_a_deferred_restock_is_not_retained_over_the_planner_pick` (fails without the change, including after another test leaves restock state on the shared context; it reads the context the objectives module reads), with a control that an undeferred restock is still retained. Not validated live.

## Run 143050, the owner's two questions: a hurt party hunting, and where the money went (2026-12-02)

**Why it hunted hurt.** Route 104 was hunted with the party at 72% HP (10/19, 23/23, 11/17, 9/15; worst member 53%). Two heal verdicts for the SAME party disagreed 26 frames apart because the threshold slides with the objective's route difficulty (`healing_benefit`: 35% missing HP on an easy road down to 10% on a hard one; a member counts as hurt only under 50%): the Woods objective (difficulty 0.33, threshold 0.27) said heal, the Route 104 hunt (0.25, threshold 0.29) said "close enough to full for this road" at the same 28% missing. A travel tolerance was being applied to a first-encounter hunt, where the encounter is burned if fled and the lead is lost if it faints. Capture readiness did not catch it either: it asks whether SOME member can carry each species at its current HP (Jorge was full), not whether the member that actually leads can. Fixed: `_route_difficulty_for_readiness` returns `PERMISSIVE_DIFFICULTY` (heal at 10% missing HP, any member under half, PP short by 4) for `obtain_encounter:*` (the same scale an explicit recovery request uses; the Center-distance checks still apply, so this cannot stall hunting for a far Center). NOT fixed: readiness still credits the best member while `_capture_lead_candidate` picks the lead by HP margin over twice the worst critical on the whole table (it put the 10-HP Wingull in front of the 23/23 Treecko).

**Where the money went** (bag and wallet read from the 40 battle states the run saved plus the stall state): start $3,000, $3,300 after the first trainer fight (battle 3, the rival's; Potion 1 and 5 Poké Balls in the bag); first Mart visit $2,800 (4 Antidote $400, 4 Potion $1,200, 5 to 6 Poké Ball $1,000 to $1,200) leaving $500; 5 balls burned on one capture; Potion 5 to 3 in a single trainer fight (battle 9); trainers paid $80 and $64 (wallet $500 to $644); $600 on 3 more Poké Balls leaving $44; Potion 3 to 0 in later trainer fights; $156 at the stall against a restock of 5 Potions ($1,500) and a $200 cash floor.
All five Potions went to BENCHED members in trainer fights against Wurmple (a full-HP Wurmple against a Treecko at 17/23: the planner chose "Potion", target a benched Wingull, over Pound): $1,500, half the starting money. Reproduced offline from `at_battle_9_trainer` (bag Potion 5, Antidote 4; Treecko 17/23, Annie 15/15, Lydia 6/15, Linda 15/15). Cause: with the trainer Wurmple's moves unknown, no move or switch can be proven safe and the root ranking puts `projection_safe` ahead of the score; the bench heal line carries no response risk, so a root whose score was far below Pound's (-562 once priced) still ranked first. Fixed in `Expectiminimax._healing_item_state`: a benched member is not healed for HP while the active Pokémon has a damaging move (status cures stay; with no attack the heal is still possible). The same state now chooses Pound. Tests: `test_a_potion_for_a_benched_member_is_not_chosen_while_the_active_can_attack` (fails without the fix) and its no-attack counterpart.
Not changed, policy for the owner: (1) the restock buys up to the targets on the first visit ($2,800 of $3,300) and later spends its last $600 on Poké Balls, leaving nothing for healing items (the $200 cash floor covers recovery items only); (2) a capture used 5 balls (the planner throws until caught); (3) trainer payouts are $64 to $80, so one Potion is four trainer fights; (4) the chronicle's `item_used` batch at frame 72,119 (Potion 2, Antidote 4, Poké Ball 3) does not match the bag (Antidote 4 at the end of the run) and overstates item use.

**The Antidote "use" (chronicle bookkeeping, fixed).** The chronicle's `item_used` batch (frame 72,119 in run 143050: Potion 2, Antidote 4, Poké Ball 3; frame 71,399 in run 121421: Potion 3, Antidote 4, Poké Ball 7) was Wally's tutorial, not use. `DoWallyTutorialBagMenu` (pokeruby and pokeemerald `item_menu.c`) copies the player's Items and Poké Balls pockets to EWRAM, clears both pockets in the real save block, adds 1 Potion and 1 Poké Ball, runs the tutorial bag menu, and later copies the real pockets back. In both runs the bag before the scene minus Wally's bag equals the batch exactly (143050: Potion 3 to 1, Antidote 4 to 0, Balls 4 to 1; 121421: Potion 4 to 1, Antidote 4 to 0, Balls 8 to 1), and the batch sits about 2,300 chronicle frames before `petalburg_wally_scene_complete` in both. The chronicle's frame counter runs about 12,000 ahead of the controller's (74,427 against an event frame of 62,395), which is why the frames looked inconsistent with the event log. Nothing else turns bag differences into events (the console's "Items used" comes from the battle's own actions), and the controller did not react: `complete_petalburg_wally` stayed the objective through the window and no restock mounted (the existing Wally-scene restock guard). `ChronicleRecorder._diff_inventory` now ignores snapshots whose battle type includes `WallyTutorial`, so neither the swap nor the restore counts and the baseline stays the real bag. Emerald runs recorded the same false uses. Tests in `tests/test_chronicle.py`.

## Capture-hunt lead and the Poké Ball cash floor (2026-12-02, the two items left from run 143050)

**Lead choice.** `NuzlockeLevelBalancingBattleStrategy._capture_lead_candidate` ranked eligible members by HP margin over twice the single worst conservative hit on the table. On Route 104 that hit was the Taillow's Peck, super effective on the Treecko, so the 10/19 Wingull "beat" the 23/23 Treecko, which carries every other species. The lead is now the member that carries the most of the objective map's land table by the test readiness applies, at its HP right now: `capture_coverage.member_carry` (same species weights and levels, same `best_capture_faint`, same `is_carried` bar with the configured `capture_min_odds`, drawn once per table). Order: carried encounter weight, then capture-weighted carried weight, then the old HP margin, level and slot. With no catalog for the map it scores against the field context's threats, and with neither it falls back to the old rule. Tests: the run's exact party and Route 104 table (the old rule picks the Wingull), HP-awareness, and `member_carry` itself (`tests/test_capture_readiness.py`). Not validated live.

**Cash floor for Poké Balls.** `_baseline_shopping_plan` let a balls-only purchase spend the whole wallet ("historical behavior"; run 143050 turned $644 into $44 on 3 balls, then could not afford one Potion and went funding-hunting). Every purchase now keeps `recovery_cash_floor` ($200 by default): the balls portion spends only what is left above the floor after any medicine purchase, and the panels show the floor whichever category is required. With the same $644 and 4 balls it now buys 2 and keeps $244. An empty bag at exactly the floor buys nothing (the existing "required but unaffordable at the cash floor" test pins that); the restock then reports itself unaffordable and funding applies, as for medicines. Tests: `PokeballOnlyRestockKeepsTheCashFloorTests`.

**Left for the owner (config and policy, not changed).** `potion_target: 5` and `potion_lower_threshold: 2` in `nuzlocke_rules.yml` make the first Mart visit spend $1,200 on Potions that, with bench Potions gone from trainer fights, mostly sit in the bag while the Center heals free; a smaller target is an easy way to keep cash for balls. A capture can still burn five balls (the planner throws until caught). Trainer payouts are $64 to $80, so the funding hunt is slow money, and with the floor now applying to balls a run low on cash will spend more time on it.

## Run 154658 (2026-12-02): Route 116 wipe, placeholder-power moves, Ruby trainer symbol

- **What happened.** `prepare_roxanne` chose CLARK (`trainer:(0, 31):13`, three Geodude Lv8) as a training fight. Readiness for CLARK was
  READY and is reproducible offline (`win=100%`), so the readiness itself was not wrong. While walking to him the bot was sighted by JOEY
  (`trainer:(0, 31):3`, Zigzagoon Lv8 + Machop Lv10 with Low Kick, not mandatory) and fought him instead, with Slakoth Lv6, Treecko Lv9 and
  Poochyena Lv4 all fainting. No readiness was ever computed for JOEY. This is the "exposure of an unassessed trainer by a route to another
  trainer" defect, **root cause found and fixed** (below).
- **Fixed.** Moves whose table `base_power` is the placeholder 1 were modelled as near-harmless in readiness and the live damage util.
  `modules/variable_damage.py` now resolves them by ROM `effect` (so `Sonicboom` / `Psywave`, whose display names never matched the old
  `"Sonic Boom"` / `"Psy Wave"` checks, are fixed too): Sonicboom 20, Dragon Rage 40, level-damage moves, Psywave level..1.5x level,
  Super Fang half HP, OHKO moves (0 when the user is a lower level), Low Kick by the target's Pokedex weight
  (`modules/data/species_weights.json`, derived from pret@9103e529c by `tools/derive_species_weights.py`), and bounded power ranges for
  Flail/Reversal/Return/Frustration/Magnitude/Present.
- **Fixed (Ruby).** `gTrainerBattleOpponent_A` does not exist in Ruby (`gTrainerBattleOpponent`), so the live-battle trainer lookup returned
  `None` on Ruby. `memory.read_trainer_battle_opponent()` handles both.
- **Not validated live.** Offline only (`tests/test_variable_damage.py`, replay of `states/*at_battle_22_trainer*`).

- **Sight-line root cause.** `EngageTrainer` goals carry `TrainerMode.ENGAGE`, and `_is_undesirable` only avoids hazards in `AVOID` mode, so
  ENGAGE meant "every sight line is acceptable". Replaying Route 116 with the real planner (static ROM trainer triggers, start (0, 12)): the
  ENGAGE route to CLARK exposed JOEY at (12, 4)/(15, 7) (the tile where the faints were logged) and JANICE at (22, 17); the same-length route
  with only CLARK allowed exposes just CLARK. `GoalAwareNavigator.plan` now first searches with `AVOID` + `allow_trainer_ids={engaged trainer}`
  for ENGAGE goals targeting `EngageTrainer`/`ReachInteractionPosition`/`ActivateTrigger`, and falls back to the unscoped search only when no
  such route exists. Tests: `tests/test_engage_trainer_scope.py`. Not validated live; the fallback exposure is still silent (no diagnostic).
- **Bystanders on a forced route are promoted into the gate.** `_known_trainers_on_route` returns every exposed trainer in the order the
  route reaches them (`_known_trainer_checkpoint_on_route` is its first element, so the nearest trainer is prepared for and cleared first, not
  whichever trigger came first in the list). After the selected trainer is READY, `_gate_on_route_bystanders` assesses each other exposed
  trainer from the current party; the first that is not READY becomes the gate's checkpoint and readiness (log
  `CAMPAIGN_ROUTE_BYSTANDER_READINESS`), so preparation names the trainer that actually failed. Limits: each assessment starts from current HP,
  not HP after the earlier fight (re-assessed once that fight ends); the navigation fallback itself is still silent; offline tests only
  (`tests/test_route_bystander_gate.py`), no live validation, no forced-bystander case known on Route 116.

## Run 154658: the Route 104 <-> Petalburg Woods revisit loop

- **Cause (reproduced offline from `states/*at_stall_revisit_loop*`).** `prepare_roxanne` travels to the Rustboro Gym (11, 3) with
  `TrainerMode.AVOID`. The global route is unreachable, so `_travel_to_map_staged` stages it. In the Woods the next map is Route 104, and
  the Woods has six exits to it: two north (14/15, 5) and four south. The world graph models Route 104 as one map, but its halves are not
  connected. Under AVOID the north exits were `not_found` from (17, 38) (an undefeated Woods trainer's sight line cuts the Woods; IGNORE
  reaches them), while the south exits were `found`, so `_best_encounter_stage_probe` chose the south warp (2 actions) and "arrived" on
  Route 104's south half. The next stage walked back into the Woods. About 137 frames per lap, 253k frames in all, until the new revisit
  watchdog fired. The `MOVEMENT_BLOCKED` at (11, 39) -> (11, 38) was only the turn-in-place before stepping onto the warp tile.
- **Fix.** `_stage_candidates_that_continue` drops exits whose landing component (static walkable tiles of the next map, no warps or
  trainers) cannot reach an exit toward the map after it. On the saved state it keeps (14, 5) and (15, 5); the stage then returns
  `stage_unavailable:trainer_exposure_readiness_unknown`, `_travel_to_map_staged` returns False, and the preparation wrapper raises
  `TrainingMapUnreachable` instead of looping. Falls back to every candidate when none continues or the topology cannot be read.
  Tests: `tests/test_stage_dead_end_exits.py`.
- **Still open.** The first stage (Route 104 south -> Woods) is taken without knowing the Woods onward route is blocked, so the bot can
  still walk in once before the stage gives up. The underlying blocker is the undefeated Woods trainer whose sight line cuts the corridor:
  that trainer should be assessed and promoted as a bystander on the way to Rustboro; the readiness verdict for it is not computed here.
- **One shared check (follow-up).** The dead-end-exit test now lives in `modules/exit_continuation.py` (`continuing_exits`,
  `static_walkable_component`) and both exit selectors use it: the encounter stage chooser (`_stage_candidates_that_continue`, via
  `_encounter_stage_trainer_mode`) and the tactical `_observed_exit_goal` (applied to its candidate exits when the world route has a map
  after the next one). `_encounter_stage_lookahead_candidate` stays: it ranks exits by a full safe route, which is a different question
  (it needs a trainer-safe route to exist; the continuation test needs only geometry). Checked with the emulator-tier
  `tests/test_woods_exit_selection.py` (12 passed) and the saved loop state (keeps (14, 5) and (15, 5)).

## Run 170031 (2026-12-02, first run with the fixes above): JOEY again, via trainer staging

- The bot was sighted by JOEY at (12, 4) on the way to JANICE (`:16`) and the starter Treecko fainted in that fight. The ENGAGE-scoped route
  from the earlier fix was not the route in use: `CampaignController._trainer_exposure_tactical_loop` stages the final approach with
  `TrainerMode.AVOID` and `avoid_trainer_ids={target}`, and the narrowed set means every OTHER trainer is ignored.
- Offline (static Route 116, (0, 12) -> (21, 15)): narrow staging exposes JOEY (:3) in 40 actions; avoiding every trainer exposes nobody in 38.
- Fix: staging avoids every trainer first (`strict_staging_constraints`); only when no staging tile or route exists does it fall back to
  the target-only boundary, logging `CAMPAIGN_TRAINER_EXPOSURE ... state='bystander_unavoidable'`. Not validated live.
- **Run 170031 stall (Route 104 north half, 14 minutes in).** Watchdog `no_progress`: `obtain_encounter:0:31` parked on
  `encounter stage blocked; awaiting trainer promotion` for 240 s+ with a hurt party (Wurmple 6/21). Replayed from `states/*at_stall_no_progress*`:
  all 9 exits to Rustboro were `not_found` under AVOID and `found` under IGNORE. Cause: Gina and Mia (`:23`/`:24`) have `trainer_range 0` in the
  ROM (they battle only when spoken to), so their sight-line envelope is legitimately empty, but the STATIC trainer trigger always carried
  `hazard_kind="trainer"`, and `_is_undesirable` treats "trainer with an empty envelope" as unknown geometry and closes every adjacent tile,
  which cut the two-tile land strip. The runtime trigger already leaves `hazard_kind` unset when the envelope is empty; the static one now
  matches (`overworld.py`). Replay after the fix: `safe_route_available:lookahead_candidate=7`. No dedicated test (needs the ROM map build);
  covered by the replay and the existing suite. Open: the parked controller never healed or switched objective while hurt and idle.
- **Why the run 170031 stall neither healed nor changed objective.** The heal benefit was positive (`hp_missing=0.35`, worst member 0.29), and
  the gate said `RECOVERY_CAPABILITY_UNKNOWN`. The controller was parked by the encounter-stage block path instead:
  `encounter stage blocked; awaiting trainer promotion` with `refresh_required=True`. That reason is not in `_LADDER_REASONS`, and the
  parked-uncertainty ladder only runs when no refresh is pending, so the ladder never ran (no ladder log in the run), and the block path
  retried the same stage on a backoff forever; only the abandon rule for repeated tactical *exceptions* released optional objectives.
  Fix: an optional objective whose encounter stage stays blocked for `_OPTIONAL_OBJECTIVE_ABANDON_AFTER` (4) consecutive same-signature
  retries is blocked through `_block_failing_optional_objective` and the frontier picks other work. Test:
  `test_an_optional_encounter_whose_stage_stays_blocked_is_released_to_the_frontier`. NOT established: that the frontier then chooses
  recovery. Offline, `tools/replay_state.py --recovery` finds a Center route from the stall state (before and after the Gina/Mia fix), but the
  strict search hit `NavigationSearchLimitExceeded` first and only the encounter-risk fallback succeeded; why the live gate read
  RECOVERY_CAPABILITY_UNKNOWN is not explained.
- **Why recovery was UNKNOWN in run 170031 (reproduced).** `tools/replay_state.py`-style replay of `states/*at_stall_no_progress*` with the code the run
  used (before the static-trigger fix): opportunistic (non-critical) recovery raised `RecoveryPlanningError: no safe cataloged healing route`
  (both Centers `NavigationSearchLimitExceeded`, 4000 expansions): the Gina/Mia fail-closed tiles forced the strict search to exhaust its budget,
  and non-critical recovery deliberately has no emergency retry (`test_noncritical_recovery_does_not_use_emergency_search_after_budget_exhaustion`).
  Critical recovery succeeded there only through the emergency retry (route cost 169). With the static-trigger fix the strict search finds the
  Rustboro Center in 0.6 s (route cost 91, 393/1275 expansions). So the missing heal and the stalled stage had ONE root cause (Gina/Mia), and the
  controller's inability to release the parked optional objective was the second. I tried giving non-critical recovery the emergency retry; two
  tests encode the opposite as a deliberate bound on speculative route work, so I reverted it. Open design question: should a failed
  opportunistic recovery plan on a party whose worst member is below 0.5 escalate instead of waiting?

## Design direction (owner, 2026-12-02): healing necessity before the next battle

Escalate a failing or waiting non-critical recovery by how necessary healing is before the NEXT battle (wild or trainer), so critical healing
is reached at higher HP when the path is not safe. Sketch, not implemented: `healing_necessity(party, exposures)` where `exposures` are the
battles the route to the objective can trigger (forced/unavoidable trainers from route analysis, the wild table of the grass it must cross);
for each, ask the existing readiness/capture machinery for the faint or loss probability of the best available lead AT CURRENT HP and AT
FULL HP. Healing is necessary when the current-HP answer breaches the safety bound and the full-HP answer does not, i.e. healing changes the
verdict. A safe path (no forced exposure) keeps today's thresholds; an unsafe one makes the recovery critical (mandatory, top priority) and
may use the critical emergency retry. Replaces the fixed `critical_hp_ratio` / `boss_preparation_hp_ratio` / `high_risk_area_hp_ratios` as the
trigger rather than adding another constant. Needs: where `critical_hp_ratio_for` and `heal_benefit` are consulted (readiness_diagnostics,
campaign.py `critical_recovery_needed`), and a cheap per-exposure lead search (cache by party signature, as the capture readiness does).

## Run 174252 (2026-12-02): the Route 104 <-> Woods loop at the preparation layer, and what the port graph already gave us

- **Run.** Reached the Rustboro Gym (JOSH defeated), zero faints, healed repeatedly, the optional-objective release fired (0:31, 0:30, 0:29), the
  Taillow first encounter was burned (readiness had it as the 10% hole at exactly the 90% bar). Ended by the revisit watchdog after ~130k frames
  of one loop (frames 238k-371k, a lap every 1.5-2k frames).
- **The loop.** South half of Route 104: route-risk promotion picks `trainer:(0,19):26` (north half, undefeated). The way there goes through the
  Woods warp at (11, 38). In the Woods the selection comes back empty (`selected=None promoted_risk=None`: the trainer is on no route from there),
  preparation takes over (`PREPARATION_APPROACH_MAP planned=(0,31) chosen=(0,19)`), and staged travel to "map (0,19)" takes the nearest exit,
  the south one (verified offline: from the Woods the stage chooser picked (17, 38) among six exits to Route 104).
- **What already existed (found after starting a duplicate, reverted in 9a73a820).** The port graph: `StaticPortReachability` (Tarjan walking regions
  with trainer tiles, Cut trees, Surf), `WorldMapGraph.route(check_ports=True, from_coordinate, to_coordinate)` (which also handles the same-map
  case by walking around through other maps), `walking_cost`, `tools/bisected_maps_report.py` (100+ split Emerald maps, an upper bound). The gap
  was consumers still asking MAP-level questions: arrival ("am I on the map") and exit choice ("an exit to the next map").
- **Changes.** (1) `_travel_to_map_staged(map_id, graph, target=None)`: with a target tile, arrival also needs the tile walkable from here
  (`_target_reachable_here`, `arrival_reaches`), the route is the tile-checked one (`_rom_backed_encounter_route(..., to_coordinate)`), and the exit
  candidates are narrowed to the route's own first edge (`_exits_on_the_route`; before, any of the exits to the next map). `_travel_to_training_map`
  and `_return_to_training_spot` pass the training tile. (2) `_apply_sticky_engagement` (campaign.py): a promoted engagement for a
  `prepare_`/`obtain_encounter:` objective is remembered and restored while the player is OFF the trainer's map, until it is defeated, declined, the
  player is on the trainer's map (the normal selection is authoritative again), or 900 s pass. The exposure loop already walks round through other
  maps for an unreachable staging tile (live run 33), so it needed nothing.
- **Verified offline** on the saved loop state: from the south half a north-half tile is "not arrived", the route is Route 104 -> Woods -> Route 104;
  in the Woods only (14, 5) is the route's exit. **Not verified:** the whole lap through the controller, and live.
- **Callers that still pass no target** (so keep map-level arrival): the preparation training map when no tile is chosen yet
  (`_execute_campaign_preparation`), `_acquire_campaign_encounter`. The audit's list of other map-level consumers (`campaign_reachability`
  `route.maps`, `_approach_training_map_for`'s reachability check) is unchanged.
- **Remaining map-level callers (follow-up).** (a) `_campaign_can_reach_now` (approach-map and training-area reachability) now asks
  `assess_campaign_reachability(..., tile_aware=True)`: preparation is optional work and can wait, so gates are judged on the route the player can
  walk from this tile (from the saved loop state it says Route 116 is not reachable now; the plain map route would have said yes). The funding
  check `_money_map_is_gated` keeps the plain route on purpose (a second, tile-checked walkability layer follows it). (b) An approach map is
  "on the way" only where the route to the planned map lands on it: `_corridor_arrival_target` returns that arrival tile (from the Woods toward
  Route 116 via Route 104: (10, 30), the north half) and preparation passes it to `_travel_to_training_map`. (c) The encounter capability passes the
  cheapest reachable encounter tile (`_nearest_reachable_target`: one priced tile per walking area, `reachable` only; from the south half
  (7, 41)). Both helpers return None when the tiles cannot say, which keeps map-level arrival. Still map-level: `campaign_reachability`'s
  plain (non-tile-aware) path for the REQUIRED route, deliberately (a gap in the tile model must not close the road to the campaign goal).

## Healing necessity (owner direction 2026-12-02), first slice, and the first-encounter coverage question

- **What exists.** The policy already has two "necessary before the next battle" verdicts, both routed through `_recovery_result`: the trainer
  checkpoint's modeled health floor (`trainer_margin_needed`) and `capture_party_unsafe` (nobody can carry the capture at current HP, someone could
  healed: `heal_is_worthwhile`, a verdict flip between current and full HP). What was missing: the recovery PLANNING mode was chosen from one HP
  ratio (`critical_recovery_needed`), so a required heal could be planned as optional, fail its bounded search, and wait as
  `RECOVERY_CAPABILITY_UNKNOWN` (run 170031).
- **Change.** `modules/nuzlocke/healing_necessity.py` (pure) and `campaign.py`: the capture assessment is read before recovery is planned, and a
  required heal makes the recovery critical (strict search plus the bounded emergency retry); logged as `CAMPAIGN_HEALING_NECESSARY`. Unknown never
  creates a requirement. Tests: `tests/test_healing_necessity.py`.
- **Not done.** (1) The trainer half (`trainer_floor`, `trainer_ahead`) is implemented in the pure function but not wired: the trainer readiness is
  computed AFTER recovery is planned in the same pass, so wiring it needs either a reorder or last cycle's verdict, which can be stale. (2) The general
  version (worst exposure on the route to the current objective: forced trainers, the wild table of the grass it must cross) is not built; it needs
  the per-exposure lead search at current versus full HP. (3) No live validation.
- **First-encounter coverage bar: not changed, on evidence.** Offline replay of the Route 104 inputs (party from `states/*battle_8_wild*`, so
  approximate): at the configured bar (90%, Taillow the uncovered 10%) the planner needs no training; at 95% it plans Jose -> Lv14 (14 levels,
  49 simulated fights) and raises the others only to the reserve floor of 5. It did consider Dale (Zigzagoon, covering level 9) and Robert (11) and
  rejected them on trainability, not by oversight: "Dale: no way to carry it above 3 (no route it can finish alone, no partner with headroom)". So
  "level someone else" is not available at this party's level, and the price of covering a 10% hole is 14 levels on the carry. Leaving the bar at
  90% is a defensible policy; raising it is a cost/benefit decision for the owner, not a bug fix.

## Training plan: spread the experience, price it in EXP, give the carry only the room it needs (owner, 2026-12-02)

- **Finding.** The planner's cost order had, as rule 3, "fewer members trained is better" (owner's rule of 2026-11-18): the origin of "starter carries
  everything". Offline Route 104 replay (party from `states/*battle_8_wild*`, approximate): Jose 7 -> 14 to cover a Taillow, the others raised only
  to a late reserve floor of 5.
- **Change (`training_plan.py`, `training_plan_runtime.py`).** (1) The "fewer members" rule is removed. (2) The cost is the total EXP the plan
  needs (`exp_cost=exp_to_reach`; levels when no EXP table is given), then the largest single member's EXP. (3) `densify`: every level up to
  `DENSE_LEVEL_SPAN` (10) is an option for every member. Before, a member's level could only be one of its coverage steps, so a carry hosting
  Dale's training from 3 to 9 could only be planned to 7 or 14. (4) Result on the same inputs: `Jose->10, Dale->9 (covers Taillow), Lori->5, Robert->5`,
  Jose's gain 3 levels instead of 7. Tests: `test_training_plan.py`, `test_training_plan_runtime.py` (the old "Mudkip 13" expectation is now "smallest room",
  `9 < target < 13`).
- **Tried and rejected: viability floors** (every member's own solo-viable level as a plan minimum): all floors came out 7, the plan needed 20 levels and
  Jose still went to 14, because reaching a floor takes the carry's assistance anyway. Removed.
- **Not changed.** The coverage bar (90%), the schedule/assist model (`training_schedule.simulate`: the carry participates and so gains EXP when it hosts),
  the reserve floor, and the live behavior of rotation. Not validated live; the plan describes targets, the schedule still decides who fights.

## Participants per foe from safety (owner discussion 2026-12-02)

- **Model.** Each opposing Pokémon is its own experience event; the reward is split among everyone sent out against it and the total does not change
  with the count. More participants only help by cutting the waste on the finisher's share (it is the part of its remaining room one share uses up)
  and cost safety: each member switched in takes a free hit. Owner: the cost of a switch is dominated by safety, not by the turn it takes; the free
  switch after a trainer's Pokémon faints is just a chance to pick the lead (every foe is its own event), not extra spreading.
- **`modules/nuzlocke/participant_limit.py`** (pure, `tests/test_participant_limit.py`): `plan_participants(foe, finisher, joiners, leak, ...)` picks the
  count in 2..4 with the least expected harm per unit of experience that reaches the members who need it. Harm is in fractions of a member's own HP:
  expected hit / HP + status chance * 1.0 + entry faint probability * 10.0 (the two weights are the only constants; a member whose worst case is a faint
  or whose entry faint risk is over 5% never joins). With the finisher's room not used up (leak 0) it is always 2; it grows only for a wasted share against
  cheap entries or a long fight (foe hit 2 HP, finisher and bench 30 HP: 2 participants at 2 foe attacks, 3 at 6, 4 at 10). A frail bench or a heavy
  hitter keeps it at 2. Unknown facts never enlarge it.
- **Simulation.** `TrainRoute.participants` (optional) overrides `simulate`'s `max_participants`, and `plan_capture_training(participants_for=...)` can supply it
  per route. Nothing supplies it yet, so the plan's schedule still assumes up to 4.
- **Live, wild fights: prepared, NOT applied.** `docs/proposals/participant-limit-live-wild-chain.patch` (applies cleanly; with it the full suite passes, 4034)
  makes `battle_capture_planner._choose_chain_member` extend the chain only while `plan_participants` says the planned count is larger than who is already in
  plus the finisher. It needs the finisher's `exp_room` and the fight's `experience_reward`; without them the chain stays at the minimum. It changes five
  existing chain tests (the old rule chained whenever a bench member survived the entry hit).
- **Not done: trainer fights.** The rotations in trainer fights come from the expectiminimax search (`experience_participant_limit=4`, `experience_weight=6.0`,
  `ordinary_switch_penalty=35`), a different surface: the per-fight limit would be an override on the planner context like `experience_weight`.
- **Evidence (logs of three runs, per opponent).** 0 switches/foe: 114 foes, 2.8 HP/foe; ~1: 21 foes, 13 HP; 1-2: 8 foes, 22.5 HP; >2 (mean 2.8): 28 foes, 19.4 HP.
  Trainer fights 1.43 switches/foe and 14 HP/foe; wild 0.3 and 4.8. Confounded (the bot switches when a fight is dangerous), so used only as a sanity check.

## Pre-run instrumentation (2026-12-02)

`diagnostic_print` prints nothing in a routine run (it needs `--debug`, and `trace=True` needs `--debug-trace` as well). New decisions are now logged with
`modules/nuzlocke/log_once.py` (`print_always`, once per distinct key, bounded): `CAMPAIGN_HEALING_NECESSARY`, `CAMPAIGN_ROUTE_BYSTANDER_READINESS`,
`CAMPAIGN_STICKY_ENGAGEMENT` (event remembered / restored / forgotten with the reason), `CAMPAIGN_TARGET_TRAVEL` (target_not_reachable_here,
exits_narrowed_to_the_route, approach_corridor_target, encounter_tile_target), `CAMPAIGN_ENCOUNTER_STAGE event='dead_end_exits_dropped'`,
`CAMPAIGN_REACH_NOW` (an optional map judged not reachable now, with the blockers). The participant patch also logs `CAMPAIGN_PARTICIPANT_PLAN` once applied.
Already visible before: `CAMPAIGN_TRAINING_PLAN`, `CAMPAIGN_OBJECTIVE_BLOCKED`, `CAMPAIGN_TRAINER_EXPOSURE ... bystander_unavoidable`.

## Ranking known moves by effect (owner discussion 2026-12-02), built offline, NOT wired

- **Why.** Run 221604: Henry (Beautifly) forgot Tackle for Absorb. The log showed the campaign search compared five sets against one foe (the Rusturf grunt,
  Poochyena L11: the next *uncleared mandatory checkpoint*, which comes after Roxanne; Roxanne herself is not a registered checkpoint). Only the set without
  Tackle "resolved" inside the 4 s per line; the rest stayed "unresolved" and were excluded. Reproduced offline: with Tackle at 100% accuracy every set
  resolves, so Tackle's 95% accuracy (a miss branch at every use) is what blows the search budget. Search speed was being read as move quality.
- **`modules/move_ranking.py`** (pure; `tests/test_move_ranking.py`, 14 tests; `tools/move_ranking_report.py` reproduces the prompt). A set is valued by a
  deterministic expected-value fight against each opponent in a pool (the Pokémon's remaining HP fraction if it wins, minus the foe's remaining HP fraction if it
  loses), taking the best of a few plans: repeat each damaging move (drain and poison can beat raw damage), or spend 1-3 turns on a self buff (Harden),
  a foe debuff (String Shot), sleep/paralysis/poison/confusion/Leech Seed, or heal once. Accuracy, stats, STAB, effectiveness, drain and turn order are inside the
  value. Team: the best fight value any member reaches is added with weight 1.0, and the last super-effective move the party has against an opponent that matters
  (boss member or at least 15% of the pool weight) is protected. Also protected: HM, False Swipe, sleep/paralysis (capture), a Pokémon's only attack. Moves whose
  effect is not modelled (Protect, Substitute, weather ...) go only when nothing else can. Ties are broken by what the set loses without the forgotten move
  (retention), then non-attacks before attacks, then slot order. A new move must beat keeping the set by 0.02.
- **Henry, reproduced offline (Beautifly L10, neutral stats, five pools incl. Roxanne's roster, with and without Grass teammates):** String Shot goes first in
  every case. Retention: String Shot 0.000, Poison Sting 0.008, Harden 0.046, Tackle 0.054. Harden is worth a little against a long fight with a
  physical foe (the setup turn costs one hit and saves a third of each later one); String Shot is worth nothing in a 1v1 race because the order flip saves exactly
  the hit the setup turn cost.
- **Known limits.** One foe at a time: a speed drop that persists while the party rotates (the training chain) is not modelled. Foe stats are the neutral ones the
  readiness model uses; wild foes' moves are their last four level-up moves. The constants are `TEAM_WEIGHT`, `MIN_GAIN`, `TIE`, `GUARD_MIN_WEIGHT`,
  `PP_SHORTFALL_WEIGHT`.
- **To wire it (not done).** An adapter that builds the pool (the boss roster by species/level/moves from the trainer catalog, `active_boss_roster` only has types; the next
  uncleared trainers; the wild table of the area ahead, weighted by encounter rate) and the party's other members' real stats and moves, then
  `CampaignExpectiminimaxStrategy._campaign_move_decision` calls `choose_replacement` and keeps the search only as an optional check when it resolves.

### Move ranking is wired (2026-12-02)

- `CampaignExpectiminimaxStrategy._campaign_move_decision` now calls `modules/nuzlocke/move_ranking_pool.decide`, which builds the pool and the team and runs
  `move_ranking.choose_replacement`. Pool: the active boss's roster from the trainer catalog (species, level, moves; weight 1.0, "heavy", Roxanne in this ROM is
  Geodude L14 and Nosepass L15), the next uncleared mandatory trainers (0.5 each, `battle_move_learning.upcoming_opponents`), and the current map's wild table
  (1.0 in total by encounter rate). Teammates count with their real stats and moves. Checked on real data from a loaded state: Henry (Beautifly L10) forgets
  String Shot for Absorb against 16 opponents.
- Fallbacks, both logged as `CAMPAIGN_MOVE_LEARNING ... model_unavailable=... fallback='generic policy'`: no opponent known, or any exception. The old
  battle-search decision (`battle_move_learning.choose_campaign_move_replacement`) is still in the module and its tests, but nothing calls it. The new normal log
  line is `CAMPAIGN_MOVE_LEARNING ... model='effect ranking' pool=[...] sets=[...]` with every set compared.
- Not validated live. Watch the next run's `CAMPAIGN_MOVE_LEARNING` lines (and `protected_slots`) at evolutions and level-ups; the party's moves after are in the chronicle
  (`moves_changed`).

## Open items closed (2026-12-02, after the owner's go-ahead)

- **Wild chain: applied.** `battle_capture_planner._choose_chain_member` extends the chain only while `participant_limit.plan_participants` says the planned count is
  larger than who is in plus the finisher (needs the finisher's `exp_room` and the fight's `experience_reward`; without them it stays at the minimum). The proposal patch file
  was removed; the change is in the history of `modules/battle_capture_planner.py`. Logs `CAMPAIGN_PARTICIPANT_PLAN` (once per distinct decision).
- **Trainer fights (the search): done.** `battle_planner._campaign_participant_limit` derives `experience_participant_limit` per fight (it replaces the fixed 4) from the
  foe's strongest known attack against each member (a switch candidate carries what each opposing move does to it), the best finisher on the team, how much of that finisher's
  share the search would count as useful (`experience_values`), and the foe's status chance; joiners must be able to use some of the share. `_scaled_campaign_config`
  applies it, an explicit `PlannerContext.experience_participant_limit` wins, and with no experience facts or no usable foe move the search keeps its default. The
  `source='search'` line of `CAMPAIGN_PARTICIPANT_PLAN` shows each decision. Members can carry their own damage in `participant_limit.MemberFacts`.
  Untouched: `ordinary_switch_penalty`, `experience_weight`, `exposure_switch_penalty_step`.
- **Trainer half of healing necessity: done, with last pass's verdict.** Recovery is still planned before the trainer's readiness is computed, so `campaign._remember_trainer_floor`
  keeps the HP ratio the trainer ahead needs for the same objective (120 s, forgotten by a pass with no engaged checkpoint) and `healing_necessity(trainer_floor=...,
  trainer_ahead=...)` makes a hurt party ahead of that trainer a required (critical) heal. Not reordered: the route analysis the readiness needs depends on the recovery.
- **Still unvalidated by a live run:** everything from today, including the move ranking, the participant limits, healing necessity, the sticky engagement, target-tile travel
  and the EXP-priced training plan. The first-encounter coverage bar (90%) is deliberately unchanged.

## Phantom switch damage (2026-12-03, from run supervised_1203_000557)

The wild-fight "HP taken per foe" rose from about 3 to 13 and switches per foe from 0.15 to 0.46 in the Roxanne run. The switches are the intended EXP rotation; most of the HP was not real. During a switch the ROM updates the battler's party index before its data, so for a frame the incoming slot carries the outgoing member's species, HP and maximum HP. `events_between` matched on the slot alone and recorded the jump as damage (or healing) to the incoming member: "Zigzagoon Ruth=12" while she was at 13/13 before and 13 to 15 after her level-up. Reproduced offline with `/tmp/rotate_probe.py` (a captured Ruby wild battle, a second member with different HP, a real `RotateLead`). Fix: `_same_pokemon` in `modules/battle_observation.py` pairs two frames only when species, level, maximum HP and personality agree where both are known; a regression test is in `tests/test_battle_observation.py`. This corrupted the end-of-battle report, and on the opponent side (trainer switches) the planner's no-progress streak. Non-switching wild battles took 5.8 HP per battle in that run against about 3 before, which is probably the new willingness to fight for EXP; not yet examined.

## Trainer-source assessments and slow frames, read from run 000557 (2026-12-03)

* **Why trainer preparation is mostly "unknown".** 102 of about 185 trainer rejections were `readiness assessment exceeded its 6s time budget ... [no party member assessed]`. One assessment of a three-member roster costs about 20 s offline on an idle core (`tools/profile_readiness.py route104`), 25-30 s in the late jobs, so the 6 s per-source budget can only be met by a cache hit. The cache key holds every member's exact HP on purpose (live run 19: a stale "prepare" from a hurt party), so a party whose HP changes between asks seldom hits. The late-answer mechanism works (142 late assessments, all settled) but recomputed the same checkpoint 90 and 34 times (checkpoint 280 and 322) for slightly different HP states. Not changed: the options are a cheaper search, or answering the selection question for the healed party (the late job already computes that variant) if the fight itself is still gated on the real HP. Needs a decision.
* **Slow frames.** 740 of 1408 `SLOW_RATE` windows were under 25% of the recent best (median 70 fps against hundreds). They do not coincide with late assessment jobs (52% overlap against a 61% base rate). In those windows the main thread is 77% in the emulator and its frame hook, 11% in `perceive_overworld` (a linear scan of all map tiles for the player's tile, repeated per conditional trigger: hoisted), and about 6% in `_route_analysis_key`/envelope key/`__hash__` (not changed).

**Trainer-source selection asks about the healed party (2026-12-03, owner chose option b).** `pooled_requests` (selection and prefetch) now builds the worker question with every member at full HP, so the cache key no longer changes with each fight's damage (HP changed in 492 of 509 assessment recomputes in run 000557, and was the only change in 305). The HP the fight demands is a separate immediate check, `party_needs_healing` / `_gate_on_party_hp`: a source proven for the healed party but met by a party with any living member below the source's HP ratio (0.9 optional, 0.5 mandatory) is not selectable (`heal_first=True`, rejection "heal first (...)"), so a hurt party never walks into an optional trainer on the strength of a healed-party answer. The sequential fallback (no pool) still assesses the real party. To check live: `CAMPAIGN_TRAINER_SOURCE_EVALUATION` rejections should show "heal first" instead of "exceeded its 6.0s time budget", and `CAMPAIGN_ASSESSMENT_RECOMPUTE` should fall sharply.

## Run supervised_1203_085045: a whiteout against Roxanne (2026-12-03)

First full run from the Birch battle on a Torchic start (one sample; the start and the seed were not chosen for the test). Everything up to the gym went through (10 objectives, wild training, the Woods, Route 116 training, no faints), then the party whited out against Roxanne.

* **Evidence.** Party Lv 14-15 (cap 15), all at full HP, gate `CONTINUE: PARTY_HEALTHY`, `Trainer facts: none (unknown)`. The preparation stage ended with `CAMPAIGN_PREPARATION_ACCEPTED: the whole party is within a level of the cap and the gym is cleared`; before that, `CAMPAIGN_PREPARATION_NO_LINE` had rejected the gym trainer as `status=unknown, readiness assessment exceeded its 6.0s time budget ... [no party member assessed]`. The real assessments of checkpoint 265 finished while the bot walked to Roxanne (28 s and 37 s) and both said `status='prepare'` (`CAMPAIGN_BOSS_LEAD_ASSESSMENT recommended_lead='Jose'`).
* **The fight.** `RotateLead` to Nincada against Geodude (Leech Life 3 per hit), seven Potions on it, then the rotation through every member, Roxanne's Geodude healing 15 to 35, and a whiteout against Nosepass. No member had a good type matchup (Fire, Flying, Normal, Dark, Bug against Rock and Ground).
* **Reading.** Preparation was accepted on levels alone: an `unknown` readiness for a mandatory boss was treated as nothing to wait for, and the proven answer arrived after the decision. Same timeout problem as the trainer-source rejections, with a lost run as the consequence. Not fixed yet.

## Changes made after the run (2026-12-03)

* `WorldEdge.__hash__` caches its value (400 cold routes out of Rustboro: 19.9 s to 6.3 s).
* Ruby and Sapphire: `MapData.is_running_possible` is true outdoors (byte 0x1A is `flags`, not Emerald's allow-running bit), so every Ruby tile was "cannot run" and the bot never ran. Checked on the ROM: Route 101 and Littleroot true, a Center false.
* `WORLD_ROUTE_CACHE_MISS` log line (key and milliseconds; misses of 5 ms or more, capped at 400 per process) to show which key field varies when route searches burst on the frame thread. Within one region the cache works (a second tile of the same region costs 0.00 s).
* Not done: moving the encounter-opportunity routes off the frame thread, the single-source route search, the item-use guard (needs the battle's item uses fed to the search, as `switch_streak` is; the Calvin loop was probably an item war with a trainer that heals at 1 HP), the Pickup collector on Ruby (needs an offline test on an overworld state).

## Fixes after the Roxanne whiteout (2026-12-03, owner: "do all the fixes you've called out")

* **Experience management is off in a mandatory battle without a ready line** (`modules/nuzlocke/exp_management_safety.py`, wired in `NuzlockeLevelBalancingBattleStrategy.decide_turn`): weight 0, no experience facts, no trainee-first lead, no participant spreading when the published readiness of the mandatory objective is not `ready` (a missing assessment counts as unknown). Logged once as `CAMPAIGN_EXP_MANAGEMENT_OFF`. The decision is read from the assessment, not from a trainer, level or species.
* **A near-cap preparation waits for the boss assessment** (`resource_runtime._preparation_readiness`): `near_level_cap` no longer ends a preparation while the boss assessment is pending, time-limited or missing (`ready_check.settled()`); a proven `prepare` still goes in on the best line. The check asks for the healed party (`assess_live_trainer_checkpoint(..., assume_healed=True)`, so its key survives training damage) and is started on every acceptance pass instead of at the moment the party reaches the cap.
* **Item against attack** (`Expectiminimax._prefer_clearly_better_attack`): the early return when the foe's critical ceiling reaches the active no longer blocks a damaging move that is better than the selected item or switch on score, active faint probability and win probability together. Run 085045's Calvin fight: Scratch 94,151 / 3.0% / 97% against Potion 89,039 / 5.5% / 95%, and the Potion was chosen five times.
* **Roster from the PC** (`assess_trainer_checkpoint`): when the party alone is not ready and the PC holds members allowed under the cap, the whole roster is assessed; if its plan is ready and uses boxed members the answer is `prepare` with `withdraw_pc_candidate` for the boxed member the plan leans on most (the existing `execute_trainer_roster_preparation` withdraws it at the Center PC, then the assessment is asked again). Before, the PC counted only as a single replacement lead, and only when no party member was safe alone. Still missing: choosing what to CATCH or train for the next gym's types (the run had no Water or Grass member after the Seedot attempt ran out of balls).
* **Pickup / held items on Ruby.** The take-item menu works on Ruby (offline, a captured Route state with a held Potion: taken in 222 frames). `HeldItemListener` gave up for the rest of the run after three unsuccessful attempts; it now rests 3,600 frames and tries again, and logs `CAMPAIGN_HELD_ITEM_WAITING` with the blocking gate. Whether Bettie's items were blocked by a gate or by interrupted attempts is not known; the new line will say.
* **Routes.** `WorldMapGraph` answers a port-checked, destination-tile-free route from one search per (source, arrival tile, capabilities) (`_PortTable`), built on a worker thread in the live graph and by the caller in tests, with the per-destination search answering until it is ready. On Ruby's graph: 6,465 destinations in 3.7 s against 174.9 s; the 76 answers that differ are old routes that fail the port check (the old search kept the last candidate after 32 rejections). The first table of a process costs about 4 s on the worker; `WORLD_ROUTE_TABLE_BUILT` and `WORLD_ROUTE_CACHE_MISS` log it.

## After run 113248 (2026-12-03, owner: "do all of that")

* **No-progress reports.** `_tactical_failure_last` was a diagnostic never cleared, so the stall report carried an earlier objective's failure; it is now shown only for the objective being run (`_current_tactical_failure`). The revisit watchdog says what its window held (`moved=a/b still=c maps=[...]`) and no longer reports "re-walking" unless at least half the samples moved (a Center stay is the progress watchdog's business). Run 113248's stall record (302 samples over 29 tiles) was probably such a stay plus a walk; the captured state replays without a loop, so the cause was not found.
* **Free-switch prompt.** The replacement prompt's search now runs on the planner worker (`CampaignExpectiminimaxStrategy._plan_without_blocking(..., incoming_opponent, free_switch)`), and `handle_battle_action_selection` waits a frame on `PlanPending` at both prompt sites. The 1.6 s frame stall in run 085045 was this search on the frame thread.
* **Search state hash.** `SearchState`, `SearchMove`, `SearchSwitch` and `SearchItem` cache their hash in a slot that takes no part in equality and is dropped on unpickling. The search's own generated state copier had to skip that slot: it copied it, so every changed copy kept the old hash (30 times slower on a 4,000-node search until fixed). With the fix: about 15% faster (1,000 nodes 0.32 s against 0.37 s).
* **Harmless wild foes** (`nuzlocke/harmless_foe.py`, `WildBattlePolicyInput.harmless_foe_exp`): a wild foe whose every level-up move at its level only changes stats is fought as training in transit too, unless every living member is at the level cap. Read from the ROM learnset; unknown species are not harmless.
* **Free-entry EXP tags in money fights.** The tag machinery works (17 and 12 authorised tags in two runs) but the first run's money fight stayed put at every prompt. `swap_worth` benefit is the share over the member's whole usable need (0.006 to 0.05 in the logged skips) against costs of 0.04 to 0.12, "first guesses to be tuned from live fights". Not tuned; `NUZLOCKE_FREE_TAG_NONE` now says why a prompt found no tag, so the next run answers it.
* **Still open from the owner's list:** the Woods trainer promotion (the first run's 37k-frame Woods objective; not reproduced in run 113248), the Oldale backtrack, and roster projection stage 1 (`docs/boss-roster-projection-design.md`).

## Run 130522: 77 minutes stuck on an unreachable preparation trainer (2026-12-03)

The validation run (Torchic start, one sample) reached Route 116 with four members at the cap and then sat at (24,13) from frame 504,062 (13:30) until it was stopped at 14:50: `NavigationError: No legal route from ((0, 31), (24, 13)) to EngageTrainer(trainer:(0, 31):18)`, 93 repeats, the controller idling on a 30 s backoff. No watchdog reported it: wild fights kept changing party experience, and the revisit watchdog (correctly, after the previous change) ignores standing still. The supervisor listed "the same tactical failure repeated 16/32/64 times" among broken invariants but did not stop.

* **Why it looped.** `_run_engagement_goal` let the `NavigationError` propagate, and each controller retry mounted a NEW preparation with a new `_TrainerProgressGuard`, so the per-pass exclusion of a stuck trainer never survived the retry.
* **Fix.** `note_engagement_route_failure` / `persistently_unreachable_trainers` in `resource_runtime`: the first failure propagates as before, the second for the same trainer (nothing changed between: no trainer defeated, no level gained) excludes it across passes, and the preparation re-selects (another trainer, or grass). The exclusion is forgiven when the campaign has progressed. The supervisor now STOPS a run when one tactical failure repeats 32 times (`STOP_TACTICAL_REPEATS`).
* **Not found:** why there is no legal route to that Route 116 trainer from (24,13). The state was not captured (no stall record fired). Open.
* **My mistake, for the record:** after the 13:32 check I wrote "next check at 14:00" but did not schedule it, so the stall ran about 77 minutes unwatched. Each check must schedule the next.

## After run 145423: the first win from boot (2026-12-03)

Run 145423 (random Torchic start, one sample) beat Roxanne from a real Ruby boot in 49 minutes of wall time with no faints in 312 battles: a Shroomish used Absorb on Geodude and Nosepass alone (3 Potions). Earlier runs this session: 000557 won (from the Birch battle), 085045 whited out (before the fixes), 113248 lost its intro rival and restarted, 130522 stalled 77 minutes on an unreachable trainer (fixed, `6795e884`). No Emerald run was made this session.

Fixes after it:
* **Held items.** A Full Heal, a Full Restore and a Rare Candy (three different runs, one item each) stayed on their holder for whole runs because `HeldItemListener` read any `context.campaign_restock_phase` as "a restock is running", and nothing ever resets that to `None` (it rests at `campaign_resume`). It now blocks only on `_RESTOCK_TRANSACTION_PHASES`. `CAMPAIGN_HELD_ITEM_WAITING` now names the holder. The logs of those runs did not name who held the items; Pickup users (Zigzagoon) were in each party, unconfirmed.
* **Frame stalls.** The 0.6-1.6 s stalls whose samples sat in `nuzlocke/snapshots` were not the snapshot: per call it costs 0.22 ms with a six-member party (0.12 ms with the new per-record cache), so the samples were incidental. The 14 stalls of 2 to 6.5 s were navigation planning on the frame thread: `GoalAwareNavigator._is_undesirable` (a scan of every trigger per neighbour per search) and `_semantic_transition_candidates` (a scan of every transition, with a repr-keyed sort, per state). Each is now answered once per search (exact; not benchmarked on a live map).

## Emerald run 161429 ended in manual mode: the held-item errand (2026-12-03)

With the listener unblocked (`5c07c862`) the held-item collection ran live for the first time and, at frame 79,261 on Route 104 (a Potion held by a Zigzagoon), pressed Start 120 times without the start menu opening (a `Task_ExitNonDoor` warp was in progress) and `StartMenuNavigator.open_start_menu` switched the bot to Manual mode, which ended the run. Two changes: the errand's navigator is built with `manual_on_failure=False` (a menu that will not open abandons the errand, closes any open menu and counts an attempt; every other caller keeps the old behaviour), and the listener starts an errand only after two consecutive quiet checks (`_IDLE_CHECKS_REQUIRED`). **Process lesson:** at 16:21 I reported that run as "running" because its process was alive, but its last event was two and a half minutes old and a `MANUAL_MODE_ENTERED` had been logged; a liveness check must compare the last event's time with the clock.

## Multi-second frame stalls: cold gate derivation (2026-12-03, after the Emerald win)

Runs resumed from a captured state stalled 11.7 s and 20.5 s at frame 3 to 5, and ordinary runs stalled 3 to 7.5 s on the first visit to new maps: `_mandatory_checkpoints_on_maps` → `gates_on_map` → `StaticPortReachability._derive_gate_trainers`, a tile search per exit per trainer through `world.neighbors`. Measured offline (Ruby): the cold derivation over all 290 reachable maps took 18.8 s, one large route (`(0, 25)`) 5.2 s. `_reachable_with_hazards_blocked` now caches each tile's same-map neighbours per (map, capabilities): 6.6 s over all maps, the worst map 0.4 s, and the gate answers are identical on all 290 maps (compared before and after).

Not changed: the frame thread still derives a map's gates the first time it is asked (synchronous, so an unknown gate is never read as open); a background warm-up is possible but the worst remaining map is under half a second. The empty "Battle Finished" boxes at the end of Emerald's Roxanne fight (two summaries, the first with no damage or moves) are an unexamined bookkeeping glitch of the gym fight's end; the fight itself played correctly.

## Roster projection stages 1-3 and the Rare Candy chooser (2026-12-03)

* **Stage 1** `modules/nuzlocke/roster_projection.py`: stats at the cap from the member's own IVs, EVs (assumed unchanged), nature and the Gen III formula; evolutions by level (Wurmple's branch from the personality value; the free Shedinja is not applied); moves learned on the way, best four kept by a plain power/accuracy/STAB proxy (status moves score 0 here; stage 2 of the move choice would price them with `move_ranking`). Unknown facts leave a member unprojected.
* **Stage 2** `tools/roster_projection_report.py PROFILE [STATE] --cap N [--assess defeat_roxanne]`: prints party and PC as now and at the cap, and with `--assess` runs the boss readiness search on the projected members (party alone, party plus PC). First reading, on the Ruby revisit-loop state (Torchic Lv11, Slakoth, Taillow, Dustox-to-be, two Lv3 members): even fully levelled to the cap that party is `prepare` (no robust line) against Roxanne, which the bot only learned at the gym door in run 085045.
* **Stage 3** `roster_projection_diagnostic` + `_report_roster_projection` in `resource_runtime._accept_preparation_if_ready`: during a boss preparation, once per distinct projected roster and at most every 120 s, the boss assessment runs on a worker on the projected roster and logs `CAMPAIGN_ROSTER_PROJECTION: ... party: status=... ; party+pc: ...`. Diagnostic only; no decision uses it yet.
* **Rare Candy** `modules/nuzlocke/rare_candy.py`: the pure chooser (most experience missing; wait if everyone is under half a level from their next, unless no training is left; never past the cap or the member's own target). Not wired. The use itself (`use_item_from_bag`, the party menu, then the level-up, move-learning and evolution dialogue) must first be exercised offline with a candy written into the bag (`debug_write_item_bag`) on a captured state, because a stuck dialogue would strand a run.
* **Still open:** driving the preparation from the projection (withdraw the boxed members the projected plan needs, train only the chosen ones, viability-first order), the Rare Candy executor, the Woods trainer promotion and the Oldale/Route 116 oscillation (not reproducible from a state), the end-of-fight summary glitch in Emerald's gym fight.

## Two fixes that had not taken effect (2026-12-03, run 174845)

* **`boss_ready_check` dropped `settled`.** The near-cap "wait for a settled boss assessment" rule (`670cd4b8`) read `ready_check.settled`, but the preparation is handed the `boss_ready_check` wrapper, which wrapped the inner check without forwarding it; the unit tests used the inner check directly. So an unknown boss assessment still ended a near-cap preparation live. The wrapper now forwards `settled` and exposes `checkpoint()`; tests go through the wrapper.
* **`CAMPAIGN_ROSTER_PROJECTION` never fired** (0 in run 174845): the diagnostic hook called `_boss_checkpoint('prepare_roxanne')`, and the boss checkpoint belongs to `defeat_roxanne`. It now takes the checkpoint from the same `boss_ready_check` the preparation already holds.
* **Lesson:** a feature wired through a wrapper needs a test through the wrapper, and a diagnostic needs one live line before it is called working.

## Run 174845: the Oldale / Route 103 oscillation, reproduced from its state

The second Ruby run (random Mudkip start, weak party Lv4-11) ended on the same revisit loop as run 160059 (`moved=251/301`, Oldale Town, Route 103, the Petalburg Center, Route 102, Petalburg City). Replaying its stall state reproduces the failure signature within about 80k frames: `preferred map route does not connect (0, 10) to (0, 18)` (Oldale Town to Route 103, which the static graph connects: `route((0,10),(0,18), check_ports=True, from_coordinate=(6,16))` is cost 10) and, on Route 103, `No legal route ... ReachLocation((0,18),(11,14))` under AVOID with three trainers' sight lines (20 hazard tiles) and 6 blocked tiles. So the loop is training on Route 103 failing to reach any tile, a recovery trip, and back. Not fixed: the live search sees blockers the static one does not. Next: print which tiles are blocked and why on that state.

## The Oldale / Route 103 loop is a training deadlock, not a navigation bug (2026-12-03, trace replay of run 174845)

A trace-enabled replay of the captured state (separate log) shows the preparation working as designed on Route 103: it picks grass tile (11,14) every pass, 64 wild fights in four minutes, all won, all giving EXP. What the experience does is the problem. The party was Mudkip Lv11, Wingull Lv10, and three trainees at Lv4-5; the 64 fights were won by Water Gun from the two strong members (70 `training → KO` actions, one `RotateLead`), so Wingull went 10 to 12 and Mudkip 11 to 13 while the trainees stayed at 4, 5 and 5.

In the original run the same targets read `ceiling=10 members=[(Rickey,4,trainee),(Martin,5,trainee),(Lanny,11,blocked),(James,10,blocked),(Clyde,5,trainee)]`: the strong members are at the training ceiling (10), so they may not take experience, and the trainees cannot safely fight a wild Zigzagoon alone. Every encounter then ends in an escape (`CAMPAIGN_TRAINING_DECLINED_RECOVERY`), a recovery trip to the Oldale or Petalburg Center, and the walk back: the 300 s of Oldale / Route 103 / Center samples that the watchdog reported, with no experience. The ceiling (10) is below the level cap (15), a self-imposed bound that no fight can satisfy once the only able fighters are over it.

Not changed: this is an owner policy (`training-must-not-overlevel-the-sturdy-switch`). Proposed: when a preparation pass finds no EXP-legal safe fight and no experience has been gained across a recovery cycle, step the ceiling up toward the level cap (never past it), log `CAMPAIGN_TRAINING_CEILING_RELAXED`, and reset when a trainee levels. Other navigation findings from the same investigation: the Oldale to Route 103 "does not connect" is the expected fallback to staged travel (the live world is the 20 by 20 camera window), and the static map connects them.

## Staggered, weakest-first ceiling relaxation (2026-12-03, owner-approved after the Route 103 deadlock)

Owner: relax the training ceiling dynamically, but observe the strongest and weakest members and improve the weakest first so the most useful member does not end up at the cap, and stagger it (a member that reaches a milestone stops being the primary target).

`modules/nuzlocke/training_ceiling.py` (+ `_relax_one_member` in `campaign_preparation_loop`, `_publish_trainer_preparation_targets` in the controller):
* After six encounters in a row without any experience (the existing `FruitlessEncounterTracker`), the WEAKEST blocked member (lowest level, then lowest target) gets a target one level above its level, never past the cap; the count restarts, so the next step needs six more. Members below their target remain the primary training targets. If no blocked member can be given room, the old release of all targets stands.
* The fruitless count and the relaxations are held in `training_ceiling` (process-wide, owned by one objective), not on the loop object: the controller remounts the loop and republishes the targets every round, which is why the old per-instance counter never reached six in run 174845 (0 releases in the whole run). A new objective starts clean.
* Logged as `CAMPAIGN_TRAINING_CEILING_RELAXED: member=... level=... target a->b`.
* Not validated live: the deadlock could not be reproduced from the captured state (the `ceiling=10` came from in-memory controller state); the first live evidence will be that line. The staggered "milestone" part rests on the trainees staying the lowest-level, primary targets while blocked members only rise one level at a time.

## Run 201829 (2026-12-03, 16 minutes): ended on a repeated navigation-budget failure; the projection log was still silent

* **Ended by** `CAMPAIGN_NO_PROGRESS` (240 s unchanged) on Route 102 (2,5) in `prepare_roxanne`: the map-level search to Route 116 (`goal=SemanticTarget(MAP (0,31))`, AVOID) hit its 10 s wall budget five times (`NavigationSearchCancelled`, `expanded=0 yields=316 yield_ms=2547`), the controller backing off 4 to 8 s between tries. No faint, no manual mode, 27 frame stalls (worst 2.5 s), 4 held items taken, 0 `CAMPAIGN_TRAINING_CEILING_RELAXED` (this run did not reach the Route 103 deadlock), 0 `CAMPAIGN_ROSTER_PROJECTION`.
* **Not reproduced:** the same plan from the captured state (`NavigationWorld.from_overworld`, AVOID, `plan_with_world_navigation`) answers in 1.6 s with "No legal route", with or without the change below. So the live breach depended on something the harness does not carry (the corridor arguments of the live caller, or load: the search spent 2.5 s of its 10 in yields to the frame loop).
* **Changed anyway (exact, unproven as the cause):** `plan_many_locations` (the shared cross-map search the failing stack ran through) asked `_is_undesirable` twice per expanded tile, each scanning every trigger; it now keeps one answer per tile per question, as the main search already did.
* **The projection log was silent a second time** because the controller's own preparation path hands the loop `trainer_checkpoint_ready_check`'s check, which had no `.checkpoint()` (only `boss_ready_check`'s wrapper did). Both paths expose it now, with a test for each.
* Process: the 20:39 check never ran (the session restarted); a restart loses scheduled wake-ups.

## Oldale / Route 103 oscillation: root cause (2026-12-03, run 211559)

Tile-targeted staged travel (Petalburg City to a Route 104 tile that only the Woods' north exit reaches) used the lazy per-destination port search. After
`_MAX_PORT_REJECTIONS=32` it returned its last candidate even though it failed the port check: east through Oldale and Route 103, and from Route 103 back west.
Fix (`world_navigation.py`): `_PortTable.route_to(target, to_coordinate, reachability, capabilities)` picks the cheapest state on the target map whose arrival
reaches the tile; `route()` uses it for tile destinations; `_route_with_ports` now raises when the rounds are exhausted instead of returning a violating route.
Static check: a north-only Route 104 tile routes Petalburg, Route 104, Woods, Route 104; south tiles stay direct; non-standable tiles (e.g. (39,50)) give no route.
Not yet validated live.

## Run 214859 (Ruby, first badge from boot, 59 min): cap overshoot and the heal loop (2026-12-03)

Result: Roxanne defeated, no Oldale/Route 103 loop. Two defects found in the log:
1. Cory (Lv15, at the cap) took a gym trainer's Geodude in an optional training fight and reached Lv16: `_prefer_the_readiness_plan` followed a readiness plan
   that names the answering member and knows nothing about experience. Fixed (`_would_overshoot_cap`): in a fight with published experience facts the plan
   switch is dropped when the planned member's share exceeds its cap room. Boss fights and mandatory fights without a ready line are unchanged.
2. 17 healing items in a row against Roxanne's Nosepass (Poochyena 36 HP vs a 30 HP critical): the critical made every attack "exposed", each hit put the
   active back in the band, the foe never took damage. Fixed: `observed_heal_streak` (player heals since the foe last took damage, rebuilt from events like the
   switch streak); at `HEAL_STREAK_ACCEPTS_CRITS` (3) a critical stops setting the response ceiling in defeat/training fights (the chance stays in `active_faint`).
   Not done: pricing expensive items (Full Restore 3000) in the root score. Both unvalidated live until the next run.
Also seen: three frame stalls of 7-10.7 s during the Roxanne fight (battle planning) and 3 `CAMPAIGN_TACTICAL_EXCEPTION`s (NavigationError in the Pokedex and Woods
approach, early), not yet investigated.
