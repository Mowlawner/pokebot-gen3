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

## Decisions (owner, 2026-12-03)

* **EVs:** assume each member's current EVs. Deliberate EV training is a possible later feature (a tall task), not part of this work.
* **Evolutions:** assume them. The projection applies every evolution a member will certainly reach by the cap (Wurmple at 7 to Silcoon or
  Cascoon, which is fixed by its personality value, then at 10 to Beautifly or Dustox; Lotad and Seedot at 14), with the evolved form's stats and
  learnset. An evolution above the cap is not applied.
* **Shedinja:** an optional free evolution of Nincada. When a Nincada evolves to Ninjask at level 20, the game adds a Shedinja to the party if there
  is room. Verified in the decompiled sources (`CreateShedinja`, pokeemerald `src/evolution_scene.c`, and the same function in pokeruby): the only
  condition is `gPlayerPartyCount < PARTY_SIZE`, an empty party slot at the moment of evolution. There is no Poké Ball condition (that is a later
  generation). The new Pokémon is a copy of the evolved Nincada (level, IVs, EVs, nature, personality, moves) with the species replaced, so it
  starts at the Ninjask's level and carries its moves, has Wonder Guard from the species, and takes no encounter slot.
  What the bot needs, when it has a Nincada at or near the evolution level and the cap allows level 20:
    1. keep a party slot empty at that moment (box a member beforehand if the party is full), and
    2. let the projection count the Shedinja as an extra candidate (1 HP, Wonder Guard: it is hit only by super-effective moves, status damage
       and weather, and ignores everything else) when choosing the boss roster. Whether the battle model represents Wonder Guard and 1 HP
       correctly is not verified; check `battle_expectiminimax` ability handling before the projection offers it.
  At the current cap (15) Nincada does not reach 20, so this applies to the later caps.
* **Swaps from the PC:** no fixed number. A swap is made only when the projected plan improves by more than the training the new member needs;
  never leave the party without a member that can fight the wild encounters on the way to the Center.

## Rare Candies as a preparation shortcut (owner idea, 2026-12-03)

A Rare Candy (a Pickup result in run 145423: a held Rare Candy waited on the collection listener) gives one level at no training cost, so it can shorten
preparation. Constraints and shape:

* **Collect first.** Today the held-item listener waits behind `restock` and `script_running` and has never taken one (Full Heal, Full Restore and a Rare
  Candy across three runs). Candies in the bag are the premise of everything below.
* **Never past the cap.** A candy is used only on a member under the level cap (and under its own training target, `training_plan`): it can never be the
  thing that makes a member illegal or benched. A member that would evolve at that level is fine: the projection already assumes evolutions.
* **Whom.** Among members of the CHOSEN roster that still need levels: the one for whom the candy saves the most experience, which is the one whose next
  level costs the most (a level at 14 costs far more experience than one at 6). Not a member the plan does not use; not a member already viable.
* **When.** As a preparation step at a safe place (a Center or the training map), before the training plan spends encounters on that member; the plan then
  re-prices that member's remaining need.
* **How many.** All of them, up to the plan's needs; no reserve (a candy has no emergency use). Owner to confirm: should a few be kept for later caps?
* **Evidence to log.** `CAMPAIGN_RARE_CANDY: member=... level a->b saved_exp=... plan_need_before/after`.

Staging: after the held-item collection works and the projection chooses the roster (stage 1-3), as an additive step in the preparation loop with a pure
chooser and tests.

### Rare Candy: owner's guidance (2026-12-03) and the timing rule

Use all of them, but sensibly. A Rare Candy sets the member's experience to the next level's threshold, so what it saves is the experience still missing,
`r = EXP(L+1) - current_exp`: a full level just after a level-up, almost nothing just before the next one (the progress toward the next level is not
lost, it is simply no longer needed, so a candy used late saves little). Therefore:

* **Choose by `r`, not by level alone:** among the intended recipients (the chosen roster's members that still need levels, and a preferred target when
  the plan names one), the candy goes to the largest `r`.
* **Everyone close to their next level:** do not spend it for a few experience points. Let the intended recipient level up by training first, then use
  the candy right away, when `r` is a whole level. The default test: use it when `r` is at least half of that member's level (to be confirmed or tuned
  from live use); otherwise keep training and ask again after the next level-up.
* **A preferred target** (the roster plan's lagging member, or the one whose viability the plan is waiting on) takes the candy when it makes the most
  sense for it, which is the same `r` test applied to that member alone.
* **No training left to wait for** (nothing planned that would level anyone): use it on the largest `r` anyway.
