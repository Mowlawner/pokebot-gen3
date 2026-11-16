# Trainee rotation design (draft)

Status: implemented 2026-11-16 (stages 1-4 below), unit-tested with fixtures only; not yet validated live. It
records the design discussed with the owner and the facts found in the code while drafting it.

Implemented in: `modules/battle_rotation_hazards.py` (stage 1), `NuzlockeLevelBalancingStrategy` free-entry tag with
`free_entry`, `_midfight_exp_tag_enabled` and `_EXP_TAG_FINISHER_MIN_SURVIVAL_PROBABILITY` (stage 2),
`choose_training_rotation` in `modules/battle_capture_planner.py` with `PlannerContext.swap_out_hazard` (stages 3
and 4 for battle lines), and `partners=` plus `TrainingMapOption.score` in `modules/nuzlocke/training_maps.py`
(map filter). Not done: approach-tile targets, and the lead choice for trainee-first trainer battles.

## Problem

A party member that cannot win a fight alone (a wild Ralts with only Growl, a Mudkip against a grass trainer)
gets no experience. Preparation picks a training map by survival and EXP yield
(`modules/nuzlocke/training_maps.py`), but never asks whether the trainee can finish a fight. In battle,
`choose_training_fight` skips every non-damaging move, so a no-attack trainee falls through to the generic
search, which prefers fleeing (live run 25: 34 straight escapes).

## Mechanic (Gen 3)

Every Pokémon sent out against a foe shares the EXP when that foe faints (to be confirmed against pokeemerald:
`gSentPokesToOpponent`). A trainee only has to be on the field at some point while the foe is out. EXP per
member is split, but a split is better than nothing until the trainee can finish encounters itself.

Entries have different costs:

| Entry | Cost to the entering Pokémon |
| --- | --- |
| Battle-start lead | none; it is already on the field |
| Replacement after our own faint | a free entry, but a near worst case: we have already lost a member |
| Switch-in mid-fight (we choose) | takes the foe's attack for that turn |
| Free entry after the foe faints (trainer battles, Switch style only) | none; the next foe has not acted |

## Existing machinery (found while drafting)

- `NuzlockeLevelBalancingStrategy` already has an EXP-tag plan: `_choose_exp_tag_plan_for_opponent`,
  `_authorize_trainer_exp_tag`, a pending-tag continuation, and a cap-legal participant check.
- `_choose_exp_tag_plan_for_opponent` rejects a tag when the foe is known to have Pursuit.
- Campaign Progression disables it: `_campaign_exp_tag_enabled` returns `context.campaign_allow_exp_tag`,
  which defaults to `False`, with the comment that the campaign "trains by rotating the intended lead
  directly". No `NUZLOCKE_EXP_TAG` line appears in runs 29 or 30.
- `battle_planner._training_decision` and `choose_training_fight` handle the wild case and only consider
  plain damaging moves.

## Design

### 1. Lead with the trainee when its rotation is safe (trainee-first lead)

- The lead is chosen by the mandatory-battle lead logic. Add a rotation-aware option: lead with the trainee
  when a rotation partner is rated safe against the opponent, and no hazard below applies.
- A lead is free for the trainee. The cost moves to the replacement, which takes the foe's attack on the turn
  of the swap. The partner's HP matters most: the plan must keep the partner's faint risk within the bound
  with a large margin, and must never rely on a partner that is already hurt.
- Otherwise the existing best-odds lead is used unchanged. The odds-based lead stays the default.

### 2. Free entry in trainer battles

- At the trainer's free-switch prompt after a foe faints (Switch style), enter the trainee. It has not been
  attacked yet. On the next turn rotate to the partner. This reuses the existing tag machinery; the work is
  enabling it for the campaign with the safety conditions below, not rebuilding it.
- This applies to trainer battles only. Wild battles have no prompt, so wild training uses design 1.
- The prompt exists only in Switch style. The existing code already branches on the battle style; keep that
  branch explicit and log when the free entry is unavailable.

### 3. Wild training

- No free entry. The trainee leads (design 1) or, for a trainee that already can win, fights alone.
- The first rotation exposes the partner to one foe attack. `choose_training_fight` generalizes from "best
  attack of the lead" to "best line of lead plus rotation partner", scored with the exact faint bound already
  used.

### 4. Hazards that block a rotation

A rotation is rejected, and the trainee does not lead, when the foe could punish the swap-out or the swap-in.
All of these are read from ROM data rather than a hand-written list:

- **Pursuit** in the foe's known or possible move set (a Gen 3 Pursuit hits the switching-out Pokémon at
  double power). Trainer move lists come from the ROM; a wild Pokémon's come from its level-up moveset.
- **Trapping moves**: Mean Look, Spider Web, Block, Ingrain, and binding moves. The existing evaluator's
  knowledge of these should be reused if present.
- **Trapping abilities**, resolved from `modules/data/abilities.json` and the species ability fields, not a
  species list: Shadow Tag (it traps any Pokémon), Arena Trap (grounded Pokémon only), and Magnet Pull
  (Steel types only). The partner or trainee types decide whether the ability applies.
- An unknown foe move set is treated as unsafe, not as safe. Unknown stays conservative.

### 5. Safety budget

- The partner is the exposed Pokémon, so its HP and survival margin dominate the score. A hurt partner,
  or one without a guaranteed survival against the foe's strongest known move including a critical, cancels
  the rotation.
- If the partner faints mid-fight, the forced replacement must not be the trainee. The plan keeps a second
  safe member on the bench, or the plan is not taken.
- The trainee must remain cap-legal (`_participants_remain_cap_legal`) for the EXP it would receive.

### 6. Training map selection

`assess_training_health` and `rank_training_maps` currently score only the trainee's survival. Change the
filter to score the pair:

- The trainee need not survive the map's whole table at full HP when a partner can lead and finish.
- The partner must be able to finish most of the table and survive the worst hit.
- Rank by EXP per unit of route and time cost, with proximity weighing in. Approach tiles on the route can
  then compete with distant maps.

## Staging

1. Pursuit, trapping-move and trapping-ability hazard detection in a shared helper, with fixtures.
2. Enable free-entry tagging in trainer battles under the safety budget, with fixtures for the style branch.
3. Trainee-first lead with the rotation partner score, replacing the lead choice only when the partner's
   margin is large.
4. Wild training lines and the pair-based map filter.

Each stage is tested with pure fixtures first. Live validation follows once the earlier stages are stable.

## Open questions

- ~~Confirm `gSentPokesToOpponent` semantics in pokeemerald.~~ Confirmed 2026-11-16 against `src/battle_util.c`: a player
  Pokémon's bit is OR'd in `Cmd_switchineffects` (every switch-in), and `OpponentSwitchInResetSentPokesToOpponentValue`
  resets the mask to the player Pokémon on the field whenever a foe is sent out. A trainee on the field when the next
  foe is sent out, or switched in while it is out, stays in the mask after it swaps out, and `Cmd_getexp` pays the mask.
- Whether any condition other than a trainee with no damaging move should trigger rotation. The owner's view:
  it should serve any underleveled member, so the trigger is probably "trainee cannot finish the fight",
  not "has no attack".
- How the campaign's own "rotate the intended lead directly" path relates to the EXP tag (why it was disabled
  and whether the reason still applies). Check the commit that disabled it before enabling anything.

## Pre-fight checks (added after review)

The owner prefers checking punish/block hazards before a Pokémon is committed to the fight:

- Mandatory trainer lead: `_trainee_first_lead` leads the lowest-level member only when the best-odds member has a
  safe, complete assessment with at most 1% faint risk and the first foe (from the readiness roster) carries no hazard
  (`species_swap_out_hazards`: level-up move envelope and every ability slot). The live foe is re-checked on the first
  action (`_trainee_first_rotation_action`); a failed check keeps the ordinary policy and logs
  `NUZLOCKE_TRAINEE_ROTATION_SKIPPED`.
- Wild maps: partner-led maps are screened by the share of their table whose species carry a hazard
  (`swap_hazard_fraction`); more than half drops the map, less discounts it.
- The optional level-balance swap is skipped for Pursuit or a trapping ability (`_optional_swap_out_is_punished`).
- Approach maps: `choose_approach_training_map` lets a map on the corridor to the planned training map compete under
  the same experience-per-route-cost score (`CAMPAIGN_PREPARATION_APPROACH_MAP`).

A wild foe's exact ability and moves are only knowable once it is on the field, so wild rotation keeps its live check.
