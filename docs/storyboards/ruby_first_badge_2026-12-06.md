# Nuzlocke storyboard: Ruby, first badge (run supervised_1206_134200)

Source: `profiles/supervised_1206_134200/chronicle.jsonl` (+ pending), 93 entries, 2 h 50 min of game time (badge at 10,226 s); 1,777 s of wall time.
Starter Treecko. Times are game time (h:mm:ss). Lines marked (inferred) are my reading, not a recorded fact.

**Caveat on trainer labels.** The chronicle's trainer-class table is Emerald's. On Ruby it mislabels ordinary trainers (Calvin "Elite Four", Lyle and James and Jose "Magma Leader", the Woods Grunt "Rival", Billy "Elite Four") and does not mark Roxanne as a boss. Use the trainer *names* only. (Logged as a port bug.)

## Cast
| Nickname | Species | Joined | Where | End of run |
|---|---|---|---|---|
| Hubert | Treecko (starter) | 0:02:55 | Route 101 | Lv15 |
| Linda | Wurmple → Silcoon (Lv7) → Beautifly (Lv10) | 0:08:53 | Route 101 | Lv15 |
| Wilburn | Shroomish | 0:34:24 | Petalburg Woods | Lv15 |

A small party: three real members. Nine balls were thrown (eight Poké Balls and a Great Ball: Route 101 once, Route 104 three times, the Woods once, Route 116 four times); the Route 101 and Woods throws caught Wurmple and Shroomish and the other seven failed. Four encounters were burned. In three (Routes 102, 104 and 116) **the player ended the fight, not the wild Pokémon**: the log's outcome is `RanAway` (the game's code for the player running), and the capture planner's own decision text gives the reason each time: safety (details in the panels). In the fourth (Route 103) the Zigzagoon was knocked out by a critical Pound. "ZIGZAGOON" at 0:16:55 and Hubert's "re-join" at 0:18:07 are Wally's tutorial swapping the party out and back (not real).

## Panels
1. **Rescue (0:02:32 – 0:03:45).** The rival is met, Birch is saved on Route 101, Treecko joins; starter obtained in the lab at 0:03:45.
2. **First rival fight (0:05:33, Route 103).** May is beaten, no loss. Nuzlocke starts and the Pokédex arrives at 0:06:44.
3. **First catch (0:08:34).** One Poké Ball on Route 101: Wurmple, nicknamed Linda, at Lv2.
4. **Burned encounters (0:10 – 0:14).** On Route 102 Hubert (22/22 HP) weakens a Seedot to 9/18 and the bot *chooses to run*: the capture planner put a ball at 78.5% to catch but 21.5% to lose Hubert (Seedot's worst hit is 22, Hubert's whole HP), and no bench member could take that hit. Route 103's Zigzagoon is knocked out by a critical Pound (Hubert at Lv6), which ends that route's chance. Calvin on Route 102 falls at 0:12:54.
5. **Petalburg (0:16:25 – 0:18:23).** Wally's catch tutorial plays; the party is swapped out and restored.
6. **Route 104 (0:19:21 – 0:19:46).** Three Poké Balls against a wild Taillow, none hold, and Taillow's Peck leaves Hubert at 2/26. The bot runs: even with a Potion first, a ball would be 43% to catch against a 57% chance of losing Hubert. The player fled; the route is burned.
7. **Petalburg Woods (0:34:05 – 0:51:59).** One ball catches Wilburn (Shroomish) at 0:34:24. Lyle (six down), a Team Aqua Grunt and James fall; the Devon researcher scene ends at 0:49:49. Hubert lands critical hits on Wurmple at 0:44:06 and 0:46:23 and on Nincada at 0:51:47.
8. **Rustboro (0:54:57).** "Roxanne available." On Route 116 a Great Ball and three Poké Balls (0:56:59 – 0:57:35) fail against another wild Taillow; with Hubert at 13/34 the bot runs (28% to catch against an 18% faint risk, and Wilburn would need more than 30 HP to take the worst hit). The player fled; burned.
9. **The long wait (≈ 1 – 2:50).** Linda evolves to Silcoon (1:05:41) and Beautifly (1:49:39); Jose falls on Route 116 at 2:22:40 (Linda gets a critical on his Wurmple at 2:19:55).
10. **Roxanne – plan (≈ 2:50).** Before the fight the bot records its intent: Hubert (Treecko) opens with Absorb on the Geodude; Nosepass is predicted at 99% no-faint, 0.01 expected faints, over about 9 turns.
11. **Roxanne – the fight (2:50:16).** Hubert's Absorb takes the Geodude (one Pokémon in Ruby, Lv14). Against Nosepass the plan is revised once, from Hubert to "switch to Wilburn (Shroomish) and attack with Absorb": the special Grass attack that Harden does not blunt. The fight's recorded totals: 9 Absorb hits dealt; Nosepass's 5 Rock Throws and 1 Rock Tomb dealt 70 to Hubert (heaviest single hit 12). No Pokémon lost.
12. **Badge (2:50:26).** `BADGE01_GET`. The Devon Goods theft is logged at 2:50:52.

## Notes for the artist / for me
- This is the run the earlier crit, Focus Energy and Harden-then-switch fixes were in for. The previous Ruby run (a different team) stalled on Nosepass and died in manual mode.
- The chronicle records only 8 pokemon_joined entries and the wild-capture list is thin: boxed captures and the tutorial are the known gaps (queued).
- `our_knockouts: 2` for Roxanne is correct: in Ruby she has two Pokémon (Geodude 14 and Nosepass 15). What the class bug does cost is her boss flag, her class label and her roster in the chronicle entry.
