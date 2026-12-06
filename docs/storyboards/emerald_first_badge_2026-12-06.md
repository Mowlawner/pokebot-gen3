# Nuzlocke storyboard: Emerald, first badge (run supervised_1206_105702)

Source: `profiles/supervised_1206_105702/chronicle.jsonl` (+ `chronicle.pending.jsonl`), 138 entries, 6 h 1 min of game time (21,684 s).
Starter Treecko, nicknamed Richard. Everything below is read from the chronicle; times are game time. Lines marked (inferred) are my reading, not a recorded fact.

## Cast
| Nickname | Species | Joined | Where |
|---|---|---|---|
| Richard | Treecko | 2:49 | starter, Route 101 |
| Edward | Wurmple → Cascoon (Lv7) → Dustox (Lv10) | 9:30 | Route 101 |
| Lorraine | Poochyena | 11:12 | Route 102 |
| Alison | Zigzagoon | 13:00 | Route 103 |
| Martha | Wingull | 21:00 | Route 104 |
| Jennifer | Silcoon → Beautifly (Lv10) | 25:26 | Petalburg Woods |

Ten balls were thrown in total (nine Poké Balls and one Great Ball on Route 116); the event log records 7 captures, and 5 of them became party members (Route 101, 102, 103, 104, Woods). I have not traced the other two.

## Panels
1. **Rescue (0:02).** Birch is saved on Route 101 (2:48), Treecko joins; the rival (May) is met. Starter obtained in the lab at 3:55.
2. **First rival fight (6:06, Route 103).** Richard (Treecko) learns Absorb and beats May. No loss. "Nuzlocke started" and the Pokédex are logged at 7:20.
3. **Building the team (9:30 – 25:26).** One catch per route, first encounter only: Edward, Lorraine, Alison, Martha, Jennifer.
4. **Petalburg Woods (≈ 24:00 – 40:37).** Four balls to get Jennifer (Silcoon). Trainers Lyle (4 down, 32:40), a Team Aqua Grunt (35:26), then James (40:37). The Devon researcher scene completes at 35:44. No losses.
5. **The long training montage (≈ 45 min – 3 h).** The bot parks on Route 102 and Route 116 and levels the party, swapping members in and out. Highlights: Edward evolves into Cascoon (1:56:35, Petalburg Woods) and Dustox (3:27:30); Jennifer evolves into Beautifly (3:39:19); Martha learns Wing Attack, Alison Headbutt, Lorraine Bite, Jennifer Gust.
6. **Rustboro (3:00:01).** The map first reads "Roxanne available"; the party then goes back to train to the ceiling (Lv15) before the gym.
7. **Gym trainers (3:18:58 – 3:21:21).** Marc, Tommy, Josh each fall with no losses.
8. **Roxanne – plan (≈ 6:01).** Before the fight the bot records its intent: lead Martha (Wingull) with Water Gun on the Geodudes; Richard (Treecko) on Nosepass with Absorb. Predicted chance of no faint 92%, expected faints 0.13, assuming Roxanne's two Potions and Nosepass's held berry.
9. **Roxanne – Geodude x2.** Martha's Water Gun does 33 each time (Geodude HP 33): both Geodudes go down in one hit apiece. Plan expected 1 turn each; it took 1.
10. **Roxanne – Nosepass.** Richard takes 57 damage over the fight (Rock Tomb 16 x2, Tackle 13 x3) against 40 max HP, so the bot uses one Potion on him. Richard lands 8 Absorbs (86 damage) and a Quick Attack for the last point: 87 total against Nosepass's 37 max HP, i.e. it healed 50 (one berry and two Potions, as predicted). Mid-fight the plan was revised once: Absorb → Quick Attack once Nosepass had no items left and 1 HP.
11. **Badge (6:01:24).** Richard reaches Lv16. `BADGE01_GET`. Final tally on trainer fights: 18 trainers beaten, 0 of our Pokémon lost. Nuzlocke deaths: none recorded.

## Notes for the artist / for me
- The chronicle records losses only on trainer fights; wild fights do not log faints, so "no deaths" rests on there being no death event anywhere in the run, not on a wild-battle audit.
- Two entries look odd and I have not investigated them: a Zigzagoon named "ZIGZAGOON" (Lv7, Petalburg City) joins at 16:55 and Richard "re-joins" at 18:10 as a new identity. (inferred) A party re-sync after a PC/party change, not new Pokémon.
- The `after_battle` field is missing from several level-ups that did follow a battle (known gap, fix scheduled).
