# Projected boss roster: choosing the full party at the level cap (design, 2026-12-03)

Owner's ideal: as part of preparation the bot estimates what every Pokémon in the party and the PC will look like at the level cap,
moves learned included, and determines the best full party for the boss. It must still level members up quickly, so that each one
reaches viability as soon as possible.

## What exists (verified in the code, 2026-12-03)

* `trainer_readiness.assess_trainer_checkpoint`: line searches of each member against each boss member, a roster plan, and since
  `b94e163c` a whole-roster pass that offers a PC withdrawal when party plus PC has a ready plan the party alone lacks. It judges members
  AS THEY ARE NOW (current level, current moves, current stats).
* `execute_trainer_roster_preparation(pc_index)`: deposits a party member and withdraws a boxed one at a Center PC.
* `nuzlocke/benching.py`: members above the cap are boxed and taken back when the cap rises.
* `nuzlocke/move_ranking_pool.py` + `move_ranking.py`: ranks known moves against the boss roster, the next mandatory trainers and the wild table,
  with a team-coverage guard.
* `species.learnset.level_up` (ROM), `trainer_readiness._neutral_stats(species, level)`, the live members' exact stats (IVs, nature, EVs).
* `training_plan` / `training_schedule`: who trains where, with level targets and an EXP-priced cost.

## What is missing

Everything is judged at the current level. A Lv 9 Lotad in the PC is "weak" now and looks irrelevant, though it is a Lv 15 Lotad with
Water Gun and Mega Drain at the cap, which is what the boss will meet. Equally, a Lv 15 Torchic that has no good move against Rock stays
in the party because nothing compares it with what the PC holds.

## Design

1. **Projection** (`nuzlocke/roster_projection.py`, pure): for each candidate (party members and boxed members allowed under the cap, never
   a dead one) build a `TrainerReadinessMember` as it will be at the cap level:
   * stats at the cap from the member's own IVs, EVs (assumed unchanged), nature and the species' base stats, using the game's stat formula;
   * moves: the current moves, plus every level-up move between the current level and the cap, then the best four by `move_ranking`
     against the boss roster (so a move the member would learn on the way counts, and a move it would keep or drop is chosen the way the
     campaign's move-learning decision chooses it). TM/HM moves already in the bag are not assumed.
   * evolution is out of scope for the first version (an evolution level at or below the cap is reported, not applied), then added from the
     species data.
   Unknown facts (no learnset, unreadable IVs) leave the member as it is now: unknown is never optimistic.
2. **Selection**: assess the whole candidate pool in its projected form with the existing line searches and `_roster_battle_plan`, then pick
   the best full party (up to six) by plan coverage first, then by the margin of the lines (win and faint probabilities), then by how little
   training the party still needs. This is one extra background assessment per preparation state, keyed on the projected members, and it
   reuses the line memo.
3. **Preparation**: the chosen party is the preparation's target:
   * members of the chosen party that are in the PC are withdrawn at the next Center (the existing roster step), members it does not use
     are deposited or left unlevelled (no EXP spent on a member the plan does not need);
   * the training plan gets level targets only for chosen members, ordered by the gap to viability.
4. **Viability first**: for each chosen member, viability is the lowest level at which its projected lines against the boss roster become
   ready given the others; the training order is by that level, cheapest first, so the bot spends its early experience where it first
   turns an unready plan into a ready one. Members already viable train toward the cap as before (single-member focus, owner's note).
5. **Ordering and fallback**: the real, current-level assessment stays the gate before the fight; the projection only chooses who to bring
   and who to train. If the projection is unavailable the preparation behaves as today.

## Staging (each stage additive, tested, with a log line)

1. `roster_projection.py` with tests on fixtures (levels, learnset, IVs, a boxed member that outperforms a party member at the cap).
2. A report tool (`tools/roster_projection_report.py`) printing, for a captured party and PC, each member's projected level, stats and moves
   and the chosen party, so the owner can read it before it drives anything.
3. Selection wired to the readiness assessment as a diagnostic (`CAMPAIGN_ROSTER_PROJECTION`), not yet driving.
4. Preparation targets and withdrawals driven by it, behind the real assessment gate.

## Open questions for the owner

* EVs: assume the current ones, or project the EXP from the training plan (small in Gen 3 early game)?
* Evolutions inside the cap (Wurmple to Silcoon/Cascoon at 7, to Beautifly/Dustox at 10; Taillow at 22): count them when the level is reached
  before the cap? The first version says yes for evolutions the party member will certainly reach.
* How many PC members may be withdrawn for one boss (the whole party can be rebuilt in principle).
