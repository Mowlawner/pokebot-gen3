# Campaign dependency graph: design note (draft for markup)

Status: draft, 2026-12-07. Nothing here is implemented. Written after the run 36/37 findings and the owner's answers on ceilings, level caps and
nonlinear fights. Sections marked **MARKUP** are where the owner's decision is wanted.

## 1. Why

The campaign is a linear list today (`EMERALD_OBJECTIVES`, `FRLG_OBJECTIVES`): "first uncleared milestone in campaign order". The game is not linear.
Rusturf Tunnel and Roxanne are interchangeable (the ROM has no story guard on the Rustboro gym); the Route 22 rivals, the Route 23 badge guards and
every optional item or capture sit beside the main line. Three live defects came from the missing shape:

- Run 36: the bot walked to Victory Road (needs eight badges) because nothing said that node was gated.
- Run 37: capture preparation gave up with "no known mandatory trainer level" because its target was tied to a checkpoint list that FireRed leaves empty.
- Emerald has the same blind spot between the Rusturf grunt and Roxanne.

Goal: the whole campaign is one dependency graph. The bot picks among the nodes that are available, with a cost function, and what it picks
sets what it prepares for.

## 2. Vocabulary (the owner's definitions)

- **Level cap**: a hard rule. Set only by gym leaders and the Elite Four. Nothing ends above it. Trainer fights are bounded by it too.
- **Ceiling**: a soft limit on **wild grinding**, so the bot does not trivialise the game by farming wild encounters. Its source is the next
  **milestone** fight (the boss that sets the cap), not an ordinary mandatory fight. The ceiling is not a rule about trainer fights, but the two
  interact through **priority** (owner's note): the bot should not spend a long time grinding wild encounters before engaging trainers. Trainer EXP
  comes first; wild grinding is only the gap-filler that makes the next trainer or milestone fight safe, and it stops at the ceiling.
- **Trainer fights are a limited, tactical resource**: EXP and money. The bot should take them whenever it can fight them safely. Wild encounters are
  effectively unlimited and are the thing to ration.
- **Milestone fight**: a gym leader or Elite Four member. A node that gates other nodes.
- **Mandatory fight**: a scripted or unavoidable trainer that is not a milestone (Rusturf grunt, Route 22 rival). A node to clear and an EXP source.

## 3. Nodes

One node type, with a `kind`:

| kind | examples | completion evidence |
|---|---|---|
| story scene | lab rival, parcel, Pokédex, Devon Goods | scene variable / flag (derived from the scripts) |
| mandatory fight | Rusturf grunt, Route 22 rival | trainer defeat flag |
| milestone fight | Brock, Roxanne, Elite Four room | badge flag / game-clear flags |
| access | badge guard, locked door, Cut tree | flag or variable (the locked-door derivation) |
| capture | first encounter per map | existing encounter facts |
| pickup | ground, hidden, gift items | item flag |
| training / recovery | Center, training map | not a graph goal; capabilities used by the nodes above |

**Trainer nodes are every trainer in the ROM's object templates** (trainer type, sight line, defeat flag), not only those on the route to the current goal
(owner's answer): the bot may deliberately go to an available trainer to use it as an EXP and money source. What stops it from wandering is the cost
function (travel, risk), the EXP and money value terms, and the preserve rule in section 6, not a route restriction.

A node carries: id, kind, the map it lives on, `required` (is it on every path to the campaign goal), its hard prerequisites, and a completion fact.

## 4. Edges

- **Hard edges** (prerequisites): a fact must hold before the node can run. Mostly **derivable from the ROM**: a scene's guard variable plus the script
  that sets that variable gives "scene B is available after scene A". The Route 23 guards, the gatehouse and Viridian's gym door are already this.
  Interchangeable nodes simply have no edge between them (Rusturf and Roxanne).
- **Geometry edges** (derived from the tiles, not the scripts): a trainer whose sight line cuts the only walk to some region is a prerequisite of
  everything behind it. This is `gate_trainers` / `route_gates` today. Example (owner): in RSE, after the Pokédex only Calvin is reachable on Route 102,
  and beating him opens the three trainers on the way to Petalburg; after the Wally tutorial everything on Route 104 south up to the Woods grunt opens.
  Availability of a trainer node is therefore "reachable on foot with the other undefeated trainers' sight lines avoided", and it grows as gates fall.
  Story variables (Pokédex, the Wally tutorial) open regions the same way, through the script edges above.
  A hard edge is not a level cap: Calvin gates the region behind him, he does not set any limit on levels (owner's clarification). Only gym leaders
  and the Elite Four set caps.
- **Soft edges** (cost and value): what choosing a node costs and earns. Computed at decision time from the party, not stored.

A node is **available** when its hard prerequisites hold and the tile-aware reachability check passes. The planner chooses among available nodes only.
Required work never automatically outranks optional work (AGENTS.md): a gate constrains reachability, it is not an urgent objective.

## 5. Choosing the next node (cost function)

For each available node, score `value - cost` (higher wins):

- **Risk (cost)**: probability the party loses a member, from the existing readiness projection. The bot prefers sure wins.
- **Travel (cost)**: player steps from the current position (the walking cost the pickup policy already uses). Out-of-the-way nodes only win when a gate needs them.
- **Unlock value (value)**: nodes behind this one, weighted by whether they are milestones. A milestone fight that opens many nodes is worth more.
- **EXP value (value)**: expected EXP of the fight, credited to the member with the largest gap to the next milestone's ready-line (see section 6),
  **counting members who could still receive it** (a low-level member on the bench, a future capture). A fight whose EXP would only go to members who
  are already past their ready-line is worth little, so it is preserved for later unless money is short (owner's answer 2). Trainers are finite;
  this term is what makes the bot treat them that way. Not a cost: this replaces my earlier "overlevel cost".
- **Money (value)**: prize money, converted at the same yen rate the pickup policy uses, **scaled by need**: worth more while the reserves the bot
  restocks (Poké Balls, healing, antidotes) are short, close to nothing when they are full (owner's answer 2).
- **Cap room (constraint, not a score)**: a fight whose EXP would push a member over the cap is worth only the part below the cap.

Tunable preference, not a ROM fact: an **open-node limit** ("focus"), capping how many nodes are active at once. The owner plays this way; the bot is
not required to.

**MARKUP 1**: is the value/cost split above the right shape, or do you want a lexicographic order (risk first, then unlock, then travel)?

**ANSWER 1**: I think value/cost split makes more sense, as a lexicographic ordering could have the bot traverse the entire map just to fight a trainer who's marginally safer.

## 6. EXP management

- Each member has a gap: next milestone's ready-line minus its level (bounded by the cap). The neediest member is the trainee for the next fight.
- Trainer fights are preferred EXP sources. The existing rotation machinery (trainee-first rotation, EXP split, per-member targets) already routes EXP to
  a chosen member. The graph supplies the **which fight** and **who is the trainee**; the rotation code supplies **how**.
- Wild grinding is the fallback, and it is bounded by the **ceiling**: stop when every needy member has reached the next milestone's ready-line, or the cap.
  Priority is trainers first: wild grinding only fills the gap needed to make the next trainer or milestone fight safe.
- A fight whose roster the party already beats trivially is taken when it is on the way and safe **and** (money is short, or a member who could still
  use the EXP exists). Otherwise it is preserved for later. It never pulls the bot off route.

**MARKUP 2**: should a fight the party outlevels by a lot (little EXP) be skipped, or still taken for the money?

**ANSWER 2**: Depends on how much money the player needs. If the player is short on cash, it's a good safe way to make money. If the player's party is well over the trainer's level, and money is not a concern, it may be smart to preserve the trainer for other future party members as needed.

**Reply (draft)**: adopted as the rule above: money value scales with the shortfall of the restock reserves, and EXP value counts only members who can still
use it. "Future party members" means members below their ready-line, including bench members and the next capture.

## 7. The ceiling, concretely

Today `next_mandatory_trainer_ceiling` returns the top roster level of the first uncleared mandatory checkpoint in list order. Emerald's list is the rival
and two grunts; FireRed's is empty (`_GameScopedCheckpoints`). Under this design:

- The ceiling comes from the **next milestone** (the boss that is available, by the cost function when several are). It is a soft bound on the wild-training aim only.
- Capture preparation already falls back to the area's level when there is no ceiling (commit `46e5d87f`), and clamps the aim to the cap.
- When several milestones are available at once, the ceiling is that of the node the planner has chosen. If none is chosen yet, use the highest available
  (undertraining risks a death, overlevelling only wastes EXP, and the cap bounds it anyway).

**MARKUP 3**: agreed that ordinary mandatory fights stop being ceiling sources?

**ANSWER 3**: I guess so? How will the bot know it hasn't overleveled on wild fights?

**Reply (draft)**: by measuring against need, not by counting wild fights. A member is "done" for wild training when it reaches the next milestone's
**ready-line** (the boss registry already carries a minimum and a target level, for example Brock 12 and 14; the readiness projection gives the
sure-win check behind it). Wild training toward a member stops at that line, or at the cap if that is lower. Past it, extra levels can only come
from trainer fights on the way, which is exactly the EXP the owner wants the bot to use. Two refinements to decide (see MARKUP 5):

- Whether the line is the **target** or the **minimum**, and how much margin above it a wild-trained member may carry.
- Whether to also log **wild EXP versus trainer EXP** per run, so an overlevelled run is visible after the fact without the bot needing the number to decide.

**MARKUP 5**: is "stop wild training at the next milestone's ready-line" the right definition of not trivialising, or do you want a margin above it?

## 8. The Elite Four

Five consecutive trainer fights with no healing between them. The graph needs a **sequence node** (a chain that cannot be interrupted: no Center, no
retreat) with a readiness check over the whole chain, not per fight: HP, PP and items carried from fight to fight. Level caps for the Elite Four are an
open question and out of scope for the first version.

## 9. Optional work

The same graph, no new machinery: optional nodes have no hard edges and compete on the cost function. Constraints that shape the implementation:

- **Size**: Kanto has hundreds of optional nodes (292 free items on unrouted maps in run 37). Create optional nodes lazily for the reachable frontier only, as the pickup gate does.
- **Costs move with the party**: risk and EXP value are recomputed at each decision. Readiness is already cached per party signature.
- **Not everything derives**: "which scenes are story or milestone" is still named per game (as `STORY_SCENE_NAMES` is). Names are per-game data, edges are derived.

## 10. Migration (additive, reviewable)

1. **Ceiling source**: the next milestone, per game (Brock/Roxanne named in a per-game table; rosters from the ROM). Stop using ordinary mandatory fights as ceiling sources. Small, testable offline.
   **Done** (`next_milestone_ceiling` in `modules/nuzlocke/trainer_ceiling.py`): the registry's active boss, roster top level read from the ROM trainer catalog by name (FireRed Brock 14, Emerald Roxanne 15). The old mandatory-checkpoint ceiling is gone; `battle_move_learning` keeps its own upcoming-opponents preview.
2. **Availability**: derive hard edges from scene variables and expose "available nodes"; the linear list becomes a view of the graph. No behaviour change at first.
3. **Selection among interchangeable nodes**: the cost function above, used only where more than one required node is available (Rusturf vs Roxanne). Everything else keeps the linear order.
4. **Optional nodes** join the same selection (pickups and captures are already priced separately; this unifies the currency).
5. **Sequence nodes** (Elite Four) when the slice reaches them.

**MARKUP 4**: is that order right, and is step 2's "no behaviour change" a good first milestone?

**ANSWER 4**: Yep, sounds good.

## 11. Not decided / out of scope

- **Farming time budget** (owner wants a design for this later): with every reachable trainer a node, how the bot avoids spending its run on
  low-value trainers. Candidate pieces, none designed: a per-source time and step account logged per run (wild EXP, trainer EXP, steps spent),
  the preserve rule, and a floor on the score below which a node is not worth a trip.

- Elite Four level caps.
- Whether a non-boss mandatory fight can ever raise the cap (assumed no: only gym leaders and the Elite Four set caps).
- How the open-node limit interacts with required nodes.

## 12. Status of the markup

1. Section 5: value/cost split. **Answered**: value/cost (a strict order could send the bot across the map for a marginally safer fight).
2. Section 6: low-EXP fights. **Answered and adopted**: money need and who could still use the EXP.
3. Section 7: ordinary mandatory fights stop being ceiling sources. **Tentatively agreed**; the open question is how the bot knows it has not overlevelled (MARKUP 5).
4. Section 10: migration order. **Agreed**.
5. Section 2 vocabulary: the ceiling/priority note is folded in. Anything else that does not match?
