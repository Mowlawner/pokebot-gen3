# Robustness audit of the stall-prone systems (2026-11-27)

Scope: the systems behind the repeated "controller idle on Route 104" stall (recovery planning, the coarse map graph versus the exact
navigation model, the readiness policy and its UNKNOWN states, the controller's idle/stall handling, the trainer-hazard model) and the
other failures their design makes likely. Method: the live logs of runs 66-67, offline reproduction against the real ROM state, the
code, `docs/handoff-and-open-questions.md` (66 documented runs), and the earlier audit documents. Nothing here was validated live.

## Verdict

Do not redesign from the ground up. The primitives are sound: the exact local planner, the port-checked world route, the readiness
policy, the shared battle planner, and the ROM-derived gate/trainer facts. Sixty-six runs of fixes live in them. The repeated stalls
share three structural defects at the BOUNDARIES between those parts. Fixing those is a bounded piece of work; a rewrite would discard
the validated parts and recreate the same boundaries.

## What happened in the repeated stall

Runs 66-67 sat on Route 104's north half for 11 minutes: `RECOVERY_CAPABILITY_UNKNOWN`, nothing mounted, both Centers "No legal route".

- Route 104 is two disconnected halves joined only through the Petalburg Woods warps. The coarse map graph says Route 104 meets
  Petalburg City and Rustboro directly.
- The recovery search freezes a tile catalog from the coarse route's maps (`graph.route(start, destination).maps`). The Woods is on no
  coarse route, so it was never loaded, and from the north half the exact search had nothing to walk through. All three retries
  searched the identical maps.
- Rustboro from the north half is also closed: Gina and Mia (27-28, 15) stand on the only land strip, so no trainer-safe route exists.
- After the retries the result was marked "observation unavailable", which the policy reads as UNKNOWN, and UNKNOWN is classed as
  transient. A permanent failure therefore became a permanent wait.

This is not new. Run 31 (2026-11-21) was the same stall; it was explained as "between two trainer gates", the retry timer was added, and
the question "does the retry just repeat the same unknown?" was left open. The 2026-11-20 entry "Maps that bisect maps (Route 104,
FRLG Route 2)" had already named the cause and built the port-checked route, but deliberately wired it into only a few callers.

## The three structural defects

### 1. Two route models that disagree (the coarse graph and the exact planner)

The port-checked route (stage A) exists, but every other consumer still uses the unchecked map-level route: the recovery catalog
(`resource_runtime.prepare_route_recovery`), campaign planning costs, encounter detour, funding costs, `campaign_reachability`, field
lead (`field_lead.py`), the pokeball catalog and the exact-search map enrichment in `navigation.py` (`enrich_maps=tuple(route.maps)`).
Wherever a consumer treats `route.maps` as "the maps that matter", a bisected map breaks it. The discovery tool reports 100+ Emerald
maps with more than one walkable port group (not all real), and FRLG Route 2 is a known second case, so this class returns on every
port and on later objectives.

### 2. Uncertainty has no deadline

`Availability` has KNOWN / UNAVAILABLE / NOT_APPLICABLE / UNKNOWN. UNKNOWN covers "still calculating", "calculation failed after
retries", and "could not be observed", and `_TRANSIENT_READINESS_REASONS` assumes all of them clear by themselves. The 2 s deferred
refresh re-runs the same deterministic inputs and gets the same answer. There are ad-hoc escalations (recovery retry limit 3, a
stalled-recovery drop at 180 s, a Mart stall safeguard, a stuck-wait release) but none for this latch, and nothing generic: nothing
turns "unknown for N seconds with unchanged inputs" into "failed", and nothing turns "failed" into "unavailable, choose another
way". Eleven `UNKNOWN` returns in the policy and eight `evaluated = replace(...)` overrides in the controller each carry their own
version of this.

### 3. No fallback strategy when a needed capability is unavailable

When a heal is wanted and unreachable, the system has no policy: use bag items, continue carefully, leave the area some other way,
drop the optional objective that put the party there. Run 31's note already said so ("the next layer is recovery without a computed
route, or giving the heal up for this road") and nothing since has built it. Related: optional work (training spots, encounter
routes) is chosen without checking that the party can leave the place under the same constraints. The 2026-11-21 open item "training
spots and map choices should require a trainer-safe route to a Center" is still open; the stall is a direct instance.

## Other failures these defects make likely

1. Any bisected map other than Route 104 (FRLG Route 2 and unmeasured others): training, recovery, funding or encounter routes through it.
2. Any pocket whose only exits are trainer gates (an unavoidable trainer treated as a hazard under AVOID): the bot can walk in
   (engaging the gate trainer) and then have no AVOID route out. The Gina/Mia strip is the confirmed case.
3. Warp-only connectivity (caves, tunnels such as Rusturf, Meteor Falls): the coarse graph's edges versus real warp chains.
4. Other UNKNOWN reasons treated as transient (`OVERWORLD_UNAVAILABLE`, `RESOURCE_INFORMATION_UNKNOWN`, `PARTY_INFORMATION_UNKNOWN`)
   that can latch the same way if their cause persists.
5. State that survives a failed-run reset. (Correction, same day: the registry already existed, `CampaignSession` with its own
   `reset`; the gap was that the failed-run reset cleared 8 fields by hand instead of calling it, and four attributes (the restock
   phase/owner/parent and the diagnostics key, plus the new training assignment) were not in the session at all. Fixed: the reset is
   `context.campaign.reset()` and `tests/test_campaign_session_registry.py` fails any new `context.campaign_*` name that is neither
   registered nor explicitly listed as not session state.)
6. Untuned thresholds in the newest layers (delivery decision, swap worth, standing assignment): not stalls but behavioural
   regressions that will only show in live play.

## Gaps to robust and flexible (recommended order)

| # | Change | Size | Why |
|---|---|---|---|
| 1 | One reachability oracle: build every catalog and map set from the exact, port-checked model (or the maps the exact planner actually loads), not `graph.route(...).maps`; finish port-graph stages B and C | M-L | Removes defect 1 for every consumer, and is what makes the port to RS/FRLG cheap |
| 2 | Make uncertainty first-class: PENDING (with a deadline) / FAILED (reason, tries) / UNAVAILABLE (cooldown, retry on a changed input); only the policy decides, and the controller's `replace(...)` overrides move into it | M | Removes defect 2 and the class of "idle forever" latches |
| 3 | Fallback ladder per capability, starting with recovery: widen search, bag items, walk out by the known exit, drop optional work, then a defined safe action; log which rung ran | M | Removes defect 3 |
| 4 | Reversibility check for optional work: a training spot or encounter route must have an exit to a Center and to the next objective under the same constraints | S-M | Stops the bot choosing places it cannot leave |
| 5 | Capture a save state automatically on `CAMPAIGN_NO_PROGRESS` / idle, plus a single command that loads it offline and re-runs the planners (the ad-hoc scripts used for this diagnosis, made permanent) | S | Every stall becomes a reproducible fixture; the stall that took four sessions took one reproduction once the state existed |
| 6 | Reset: the failed-run reset calls the existing session registry; a lint test keeps the registry complete | S | Removes the stale-state risk (done) |

Already done in this session: the widened recovery retry (the immediate fix, `61a58838`). It fixes this stall; it does not remove
the three defects.

## What is already good

- Offline reproduction against the real ROM works once a state exists (`tools.profile_map_build.boot`, `load_save_state`).
- The readiness policy, the battle planner and the ROM-derived facts have broad unit coverage (3,675 tests) and clear provenance.
- Failure records (`NAVIGATION_SEARCH_FAILURE`, the recovery destination table, `CAMPAIGN_NO_PROGRESS` with the controller's view) were
  precise enough to diagnose this stall to the root once the right state was available.

## Caveats

This audit read code and logs; it did not run an exhaustive search for other bisected maps or for other latching UNKNOWN paths. The
list of likely failures is inference from the defect classes, not observed incidents, apart from items 1-2 which are confirmed on
Route 104.


## Implementation log (2026-11-27)

Done, in the order chosen (cheapest evidence first, largest change last):

- Item 5: `capture_stall_state` saves the emulator state the first time `CAMPAIGN_NO_PROGRESS` fires (at most twice per run; `POKEBOT_CAPTURE_STALL=0` disables it) and
  `tools/replay_state.py PROFILE [STATE] --recovery --widen N` re-runs the real recovery planner against it (checked end to end on a Route 104 state).
- Item 6: the failed-run reset is `context.campaign.reset()`; restock phase/owner/parent, the diagnostics key, the standing training decision, the refused training maps
  and the recovery re-search request are session fields; `tests/test_campaign_session_registry.py` fails a new unregistered `context.campaign_*` name.
- Items 2 and 3: `uncertainty.UncertaintyTracker` (the same unknown with the same inputs past a deadline is a failure), `fallback_ladder` (release optional work, refuse the
  area, hold and report), wired at the controller's parked-idle point (`_escalate_parked_uncertainty`, 45 s per rung; `CAMPAIGN_FALLBACK` / `CAMPAIGN_FALLBACK_EXHAUSTED`), and a
  finished-and-failed recovery search is now reported as `RouteRecovery.search_failed` (availability UNAVAILABLE) instead of an unknown that might still arrive. The
  preparation precheck honours a refused area (`TrainingMapUnreachable`, so the existing map-switch loop picks another). Not built: healing from the bag between fights
  (CORRECTION below: the bot does have field item use) and a deliberate, opted-in route through trainers; the ladder says so by ending in a logged hold.
  Known limit: the readiness gate that parks the controller (a critical heal wanted, no route) is unchanged, so the rungs change what the NEXT selection sees, not the
  gate itself; a story objective is held, never released.
- Item 4: the grass-spot choice already ranked tiles by their walking cost to a Center that a trainer-safe route reaches; it now also REFUSES the map when every Center was
  searched and none is reachable (`_NO_WAY_OUT` -> `TrainingMapUnsafe`, so the existing map-switch loop moves on or ends the preparation) and drops the pockets of a map that
  have no road to a Center when other spots do. A search that could not run stays "not judged". Scope limit: this guards the training spot chosen while standing on the map;
  encounter-hunt routes and other optional work do not have the check yet.
- Item 1 (reachability oracle), first stage: the recovery catalog is built from the PORT-CHECKED route from the player's tile (`_walkable_route`), so the Woods is in it from the
  north half of Route 104 without any retry (offline: widen=0 now finds the Petalburg Center from (3,12), (21,24) and (29,57)); the widened retry stays as the backstop.
  `tests/test_route_oracle_policy.py` makes every unchecked `graph.route(...)` call an explicit, listed choice (AST-based, per call), and fails a stale entry. Still unchecked, by listed
  reason: the global search's map enrichment and the cost consumers in `navigation.py` / `campaign_objectives.py` (the cost scale feeds detour and funding thresholds, so changing them is a
  separate, measured step: the port graph's stages B and C), `campaign_reachability.py` and `gate_impact.py` (gate evidence over the map-level route; the real remaining oracle work),
  `field_lead.py`, `campaign.py` (corridor ownership), and the encounter-route helpers in `resource_runtime.py`.

- Correction (same day, after the owner asked why bag healing was "not buildable"): it is built. `use_best_bag_healing_item` / `_use_field_recovery_item` exist and the planner mounts a bag
  `RecoveryStop` at the current tile when recovery is KNOWN through bag medicine and no Center route exists. My "the bot has no field item use" repeated an outdated handoff line, and my
  `search_failed` classification forced UNAVAILABLE regardless of the bag, which would have switched that path off. Fixed (`_recovery_availability`): a failed search is an observation
  with no Center; bag medicine still makes recovery KNOWN, and only with none is it UNAVAILABLE. This also means the Route 104 stall would most likely have resolved by itself once the failed
  search was reported as a failure instead of an unobserved search. Opportunistic (non-critical) heals with no Center still CONTINUE rather than spend bag medicine; only critical ones use it.

- Item 1, status after review (owner asked why it was not finished): most of what was listed as "still unchecked" is deliberate or already covered, not unfinished. `campaign_reachability` already
  judges optional objectives on the port-checked, tile-aware route and keeps the plain route for the required path ON PURPOSE (a gap in the tile model must not close the road to the goal);
  `gate_impact` is an offline topology analysis with no start tile; the global search in `navigation.py` loads the maps it needs lazily and finds the Woods route unaided. What is genuinely open is the port
  graph's stage B (exact port-to-port costs) for the cost consumers in `navigation.py` and `campaign_objectives.py`: it changes the cost scale that detour and funding thresholds were tuned to, so it needs a measured
  before/after on the real objective order, not a blind switch. That measurement has not been done.
- Navigation engines (owner asked, 2026-11-27): two runtime walkers. The campaign's goal-aware navigator (`navigation.py` + `agent_control.py`, with `world_navigation` for the map route and `map_connectivity` reusing its neighbour function) and
  the upstream legacy single-map A* (`map_path.calculate_path` behind `navigate_to` / `follow_path` / `walk_one_tile`, ~19 farming modes, 142 call sites), which cannot express trainer avoidance or follow warps. Campaign code has 5 legacy calls left
  (a door tile inside a Pokemon Center, the preparation loop's fallback and door exit, the shared Center loop's door exit and encounter-spot walk). `tests/test_single_navigation_engine.py` now fails if campaign code gains one and
  fails if a listed file loses one without the allowance shrinking. Migrating the 5 to goal-aware `ReachLocation` goals is small but touches the Center-healing path, so it waits for a live run.
  UPDATE, same day (owner: the campaign should have only the one walker): done. Campaign code now has ZERO legacy walker calls. The Center-exit walk in `_execute_preparation_recovery` and the FRLG
  whiteout door exit were removed (the loop's next step, `_return_to_training_spot` / `_travel_to_spot`, is the goal-aware navigator and starts from wherever the player stands, a Center included, following the warp out); the
  loop's default travel is `campaign_walk.walk_to_tile` (a trainer-safe `ReachLocation` goal). `pokecenter_loop` is the shared Center loop of `level_grind` / `item_steal`, not campaign code; the test asserts the campaign loop
  does not inherit it. Not validated live: in particular the first walk out of a Center after healing now relies on `_travel_to_training_map` from the interior.
