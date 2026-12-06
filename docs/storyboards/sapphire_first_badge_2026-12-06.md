# Nuzlocke storyboard: Sapphire (USA Rev 0), first badge (run supervised_1206_141520)

Source: `profiles/supervised_1206_141520/chronicle.jsonl`, 136 entries, 5 h 47 min of game time (badge at 20,841 s); 3,094 s of wall time.
Starter Mudkip, nicknamed Andrew. Times are game time (h:mm:ss). Lines marked (inferred) are my reading, not a recorded fact.

**Caveat on trainer labels.** Same Ruby port bug as before: the class table is Emerald's, so Calvin, Allen, Billy, Joey, Josh and Tommy show as "Elite Four", Rick, Lyle, James and Jose as "Magma Leader", and Roxanne is not marked a boss. Use the trainer *names* only. (Fix queued: labels come from the ROM's own class table, rivals count as bosses.)

## Cast
| Nickname | Species | Joined | Where | End of run |
|---|---|---|---|---|
| Andrew | Mudkip (starter) | 0:02:56 | Route 101 | Lv17 |
| Hugh | Wurmple → Cascoon (Lv7) → Dustox (Lv10) | 0:08:56 | Route 101 | Lv14 |
| Joann | Zigzagoon | 0:11:14 | Route 102 | Lv14 |
| Michael | Poochyena | 0:14:26 | Route 103 | Lv14 |
| Carmen | Wingull | 0:49:28 | Route 104 | Lv14 |
| Joshua | Silcoon → Beautifly (Lv10) | 1:15:21 | Petalburg Woods | Lv14 |

A full party of six. Seven captures are logged in the event store; the seventh, **a Whismur caught on Route 116** (the Ultra Ball at 3:00:59), went to the PC because the party was full, and the chronicle does not record boxed captures (queued fix). The Ralts at frame 158,445 is Wally's tutorial, not a real catch. "ZIGZAGOON" (0:42:50) and Hugh's "captured" re-entry (0:44:02) are the tutorial's party swap (not real).

## Panels
1. **Rescue (0:02:33 – 0:03:46).** The rival is met, Birch is saved on Route 101, Mudkip joins; starter obtained in the lab at 0:03:46.
2. **First rival fight (0:05:31, Route 103).** May is beaten, no loss. Nuzlocke starts and the Pokédex arrives at 0:06:42.
3. **One catch per route (0:08:56 – 0:14:26).** Hugh (Wurmple), Joann (Zigzagoon) and Michael (Poochyena) on Routes 101 – 103. Three Poké Balls on Route 103 for the Poochyena.
4. **Route 102 trainers (0:38 – 0:54).** Calvin (0:38:31), Rick (0:41:12), Tiana and Allen fall; no losses.
5. **Petalburg (0:42:03 – 0:44:17).** Wally's catch tutorial plays and the party is swapped out and restored.
6. **Route 104 (0:49:28).** Four Poké Balls to land Carmen (Wingull). Her critical-hit Wing Attack beats a Taillow of Billy's (0:53:35). Billy falls at 1:01:46.
7. **Petalburg Woods (1:15:02 – 1:30:38).** One ball for Joshua (Silcoon). Andrew's critical hit on a Wurmple (1:25:58) takes a Lyle member down; Lyle (six down, 1:27:27), a Team Aqua Grunt (1:28:32) and James (1:30:38) fall; the Devon researcher scene ends at 1:28:49.
8. **Rustboro (2:18:21).** "Roxanne available." The long training stretch follows: Hugh evolves to Cascoon (2:16:14, Route 104) and Dustox (3:22:59, Route 116); Joshua to Beautifly (3:46:13). Four Antidotes are used on the road (1:42 – 2:38).
9. **Gym trainers (3:54 – 3:55).** Josh and Tommy fall in the gym.
10. **Roxanne – plan (≈ 5:47).** The bot records one idea for both of her Pokémon: Andrew (Mudkip) attacks with Water Gun; predicted chance of no faint 100%.
11. **Roxanne – the fight (5:47:10).** Six Water Guns, 114 damage in total (one for 37, the heaviest): the Geodude and Nosepass go down, and the chronicle records **no damage taken** by Andrew. (inferred) Water Gun is super effective on both and Andrew outpaces them, so they rarely act.
12. **Badge (5:47:21).** `BADGE01_GET`. Final tally on trainer fights: 16 trainers beaten, 0 of our Pokémon lost; no `pokemon_fainted` entry anywhere in the run.

## Notes for the artist / for me
- No burned encounters are recorded for Sapphire (no `encounter_burned` entries), unlike Ruby's four. The only route the chronicle never accounts for is Route 116's Whismur (boxed).
- Roxanne's entry carries `battle_plan` but `boss: false` and no class label; the plan and the report are fine.
