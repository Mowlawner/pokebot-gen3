# The Five-Game Gauntlet: one Nuzlocke, five regions, five first badges

*Comic outline. Each chapter is one validation run on the frozen commit `cb6bc9ad` (the same code is now `ede5904a` after a commit-email rewrite): one game, one fresh boot, one first-badge fight. Each chapter keeps everything its run recorded, and nothing is shared across chapters. Source for every number is that run's chronicle; "(inferred)" marks my reading. Written 2026-12-09. Plan-entry timestamps sometimes disagree with the fight they describe (a plan can read later than the fight's end); I have not traced why, so treat plan times as approximate.*

## Prologue: the rules of the world
Same bot, same rules in every panel: first wild Pokémon per area only, a faint is a death, no duplicate species, level caps set by the bosses, and a whiteout ends the run. Five games, one rule set. The story is whether the bot can walk out of the first gym with a badge and no casualties in every one of them.

## The cast across the whole comic
| Game | Run | Starter | Boss | Result |
|---|---|---|---|---|
| FireRed | 62 | Squirtle | Brock | Won, 0 losses, 2:49:34 |
| LeafGreen | 63 | Squirtle | Brock | Won, 0 losses, 3:24:53 |
| Emerald | 64 | Treecko | Roxanne | Won, 0 losses, 4:56:20 |
| Ruby | 65 | Torchic | Roxanne | Won, 0 losses, 5:09:35 |
| Sapphire | 66 | Mudkip (attempt 1, lost); Treecko (attempt 2, won) | Roxanne | Won on attempt 2, 0 losses, 5:29:59 |

## The cliffhangers that came before
Two earlier runs on earlier commits ended in a stall rather than a loss, and both fixes shipped before this set: run 57 (FireRed, Viridian Forest) stalled on a poisoned Squirtle whose Antidote the executor kept discarding; run 61 (Ruby, Petalburg Mart) stalled in a recovery loop. Neither is in the chapters below, which are the runs that passed.


---

# Chapter 1: FireRed — run 62, first badge (Brock)

Source: `profiles/supervised_1209_105036/chronicle.jsonl` + `chronicle.pending.jsonl`, 102 entries. Code under test: `cb6bc9ad`. Times are game time unless noted. (inferred) marks my reading rather than a recorded fact.


## FireRed: the run

### Cast

| Nickname | Species | First seen | Where | How |
|---|---|---|---|---|
| SQUIRTLE | Squirtle Lv5 | 2:15 | Pallet Town Professor Oak's Lab | starter |
| Mary | Pidgey Lv3 | 7:53 | Route 1 | caught, 1 ball(s) (Poké Ball) |
| Steven | Rattata Lv4 | 17:59 | Route 2 | caught, 1 ball(s) (Poké Ball) |
| Louis | Mankey Lv2 | 21:54 | Route 22 | caught, 1 ball(s) (Poké Ball) |
| James | Squirtle Lv9 | 36:40 | Viridian Forest | (inferred) the starter, recorded again under its nickname (the starter's join row carries the species name; its nickname shows in battle plans from the first rival fight) |

### Panels

1. (2:29) **Story beat — `starter_obtained`** at Pallet Town Professor Oak's Lab.
2. (2:58) Plan for the fight vs Bulbasaur: James (Squirtle): Tackle; predicted chance of no faint 1.0, expected faints 0.0, expected potions 0.0, 5 turns.
3. (3:50) **Rival TERRY defeated** (Pallet Town Professor Oak's Lab): Bulbasaur Lv5. Our knockouts 1, our losses **0**, items used 0.
  - **James** (Squirtle Lv5) dealt 19 in 5 hits (Tackle 19).
  - Foe **Bulbasaur** (Lv5) hit us for 12 in 4 hit(s); heaviest Tackle 3 on Squirtle.
4. (3:54) **Story beat — `intro_rival_battle_complete`** at Pallet Town Professor Oak's Lab.
5. (5:27) **Story beat — `oak_parcel_obtained`** at Viridian City Mart.
6. (6:37) **Story beat — `nuzlocke_started`** at Pallet Town Professor Oak's Lab.
7. (6:37) **Story beat — `pokedex_received`** at Pallet Town Professor Oak's Lab.
8. (7:54) **Caught Pidgey "Mary" (Lv3)** at Route 1, 1 ball(s).
9. (16:46) **Story beat — `viridian_old_man_tutorial_complete`** at Viridian City.
10. (18:00) **Caught Rattata "Steven" (Lv4)** at Route 2, 1 ball(s).
11. (18:32) **Burned encounter: Weedle** at Viridian Forest (`lost_without_capture`). The area's one chance is used up; not a failure.
12. (21:55) **Caught Mankey "Louis" (Lv2)** at Route 22, 1 ball(s).
13. (33:37) Trainer **RICK** (Bug Catcher) beaten at Viridian Forest; losses 0.
14. (42:21) Trainer **SAMMY** (Bug Catcher) beaten at Viridian Forest; losses 0.
15. (2:49:33) **Leader BROCK defeated** (Pewter City Gym): Geodude Lv12, Onix Lv14. Our knockouts 2, our losses **0**, items used 0.
  - **Louis** (Mankey Lv11) dealt 64 in 5 hits (Low Kick 33, Karate Chop 31).
  - Foe **Geodude** (Lv12) hit us for 9 in 1 hit(s); heaviest Tackle 9 on Mankey.
16. (2:49:34) **Boulder Badge earned** (`BADGE01_GET`). First badge. Run stopped here.
17. (2:49:34) **Story beat — `first_badge_obtained`** at Pewter City Gym.

### Moves learned
- **James**: Bubble, Withdraw
- **Steven**: Quick Attack, Hyper Fang
- **Mary**: Sand-attack, Gust, Quick Attack
- **Louis**: Low Kick, Karate Chop

### Tallies
- Level-ups recorded: 36. Wild flights (`battle_fled`): 24 (most common opponent: Caterpie). Trainer wins recorded: 4. Critical hits recorded: 0.
- Items used: Poké Ball x3, Potion x1, Antidote x3.
- Attempt length: 2:49:34 of game time.

---

# Chapter 2: LeafGreen — run 63, first badge (Brock)

Source: `profiles/supervised_1209_111928/chronicle.jsonl` + `chronicle.pending.jsonl`, 97 entries. Code under test: `cb6bc9ad`. Times are game time unless noted. (inferred) marks my reading rather than a recorded fact.


## LeafGreen: the run

### Cast

| Nickname | Species | First seen | Where | How |
|---|---|---|---|---|
| SQUIRTLE | Squirtle Lv5 | 2:14 | Pallet Town Professor Oak's Lab | starter |
| Arleen | Rattata Lv3 | 7:38 | Route 1 | caught, 1 ball(s) (Poké Ball) |
| Elvin | Pidgey Lv4 | 12:10 | Route 2 | caught, 2 ball(s) (Poké Ball) |
| Patricia | Caterpie Lv4 | 13:57 | Viridian Forest | caught, 1 ball(s) (Poké Ball) |
| Patricia | Caterpie → **Metapod** (Lv7) | 1:20:55 | Route 2 | evolution |
| Patricia | Metapod → **Butterfree** (Lv10) | 2:44:03 | Route 2 | evolution |

### Panels

1. (2:28) **Story beat — `starter_obtained`** at Pallet Town Professor Oak's Lab.
2. (2:57) Plan for the fight vs Bulbasaur: Robert (Squirtle): Tackle; predicted chance of no faint 1.0, expected faints 0.0, expected potions 0.0, 5 turns.
3. (3:49) **Rival TERRY defeated** (Pallet Town Professor Oak's Lab): Bulbasaur Lv5. Our knockouts 1, our losses **0**, items used 0.
  - **Robert** (Squirtle Lv5) dealt 19 in 5 hits (Tackle 19).
  - Foe **Bulbasaur** (Lv5) hit us for 13 in 4 hit(s); heaviest Tackle 4 on Squirtle.
4. (3:53) **Story beat — `intro_rival_battle_complete`** at Pallet Town Professor Oak's Lab.
5. (5:21) **Story beat — `oak_parcel_obtained`** at Viridian City Mart.
6. (6:30) **Story beat — `nuzlocke_started`** at Pallet Town Professor Oak's Lab.
7. (6:30) **Story beat — `pokedex_received`** at Pallet Town Professor Oak's Lab.
8. (7:39) **Caught Rattata "Arleen" (Lv3)** at Route 1, 1 ball(s).
9. (9:57) **Burned encounter: Spearow** at Route 22 (`lost_without_capture`). The area's one chance is used up; not a failure.
10. (10:54) **Story beat — `viridian_old_man_tutorial_complete`** at Viridian City.
11. (12:10) **Caught Pidgey "Elvin" (Lv4)** at Route 2, 2 ball(s).
12. (13:58) **Caught Caterpie "Patricia" (Lv4)** at Viridian Forest, 1 ball(s).
13. (23:05) Trainer **SAMMY** (Bug Catcher) beaten at Viridian Forest; losses 0.
14. (1:20:55) **Patricia evolves** Caterpie → Metapod at Lv7 (Route 2).
15. (2:44:03) **Patricia evolves** Metapod → Butterfree at Lv10 (Route 2).
16. (3:24:52) **Leader BROCK defeated** (Pewter City Gym): Geodude Lv12, Onix Lv14. Our knockouts 2, our losses **0**, items used 0.
  - **Robert** (Squirtle Lv12) dealt 64 in 3 hits (Water Gun 33, Bubble 31).
  - Foe **Onix** (Lv14) hit us for 4 in 1 hit(s); heaviest Tackle 4 on Squirtle.
17. (3:24:53) **Boulder Badge earned** (`BADGE01_GET`). First badge. Run stopped here.
18. (3:24:53) **Story beat — `first_badge_obtained`** at Pewter City Gym.

### Moves learned
- **Robert**: Bubble, Withdraw, Water Gun
- **Elvin**: Sand-attack, Gust, Quick Attack
- **Patricia**: Harden, Confusion
- **Arleen**: Quick Attack, Hyper Fang

### Tallies
- Level-ups recorded: 40. Wild flights (`battle_fled`): 19 (most common opponent: Weedle). Trainer wins recorded: 3. Critical hits recorded: 1.
- Items used: Poké Ball x4, Antidote x1.
- Attempt length: 3:24:53 of game time.

---

# Chapter 3: Emerald — run 64, first badge (Roxanne)

Source: `profiles/supervised_1209_115054/chronicle.jsonl` + `chronicle.pending.jsonl`, 170 entries. Code under test: `cb6bc9ad`. Times are game time unless noted. (inferred) marks my reading rather than a recorded fact.


## Emerald: the run

### Cast

| Nickname | Species | First seen | Where | How |
|---|---|---|---|---|
| TREECKO | Treecko Lv5 | 2:56 | Route 101 | starter |
| Christina | Zigzagoon Lv4 | 11:28 | Route 103 | caught, 1 ball(s) (Poké Ball) |
| James | Lotad Lv4 | 13:06 | Route 102 | caught, 1 ball(s) (Poké Ball) |
| Kathleen | Poochyena Lv2 | 15:27 | Route 101 | caught, 1 ball(s) (Poké Ball) |
| ZIGZAGOON | Zigzagoon Lv7 | 21:22 | Petalburg City | (inferred) Wally's lent Zigzagoon from the Petalburg tutorial, recorded as a join (the known chronicle bug), not a new catch |
| Tyler | Treecko Lv7 | 22:36 | Route 102 | (inferred) the starter, recorded again under its nickname (the starter's join row carries the species name; its nickname shows in battle plans from the first rival fight) |
| Mary | Marill Lv4 | 24:07 | Route 104 | caught, 1 ball(s) (Poké Ball) |
| John | Whismur Lv6 | 2:29:36 | Route 116 | caught, 1 ball(s) (Great Ball) |

### Panels

1. (2:32) **Story beat — `rival_met`** at Littleroot Town May's House 2F.
2. (2:55) **Story beat — `birch_rescued`** at Route 101.
3. (3:57) **Story beat — `starter_obtained`** at Littleroot Town Professor Birch's Lab.
4. (5:23) Plan for the fight vs Torchic: Tyler (Treecko): Pound; predicted chance of no faint 1.0, expected faints 0.0, expected potions 0.2, 5 turns.
5. (6:12) **Rival MAY defeated** (Route 103): Torchic Lv5. Our knockouts 1, our losses **0**, items used 1 (Potion x1).
  - **Tyler** (Treecko Lv5) dealt 19 in 5 hits (Pound 19).
  - Foe **Torchic** (Lv5) hit us for 20 in 5 hit(s); heaviest Scratch 4 on Treecko.
6. (6:19) **Story beat — `intro_rival_battle_complete`** at Route 103.
7. (9:24) **Story beat — `nuzlocke_started`** at Littleroot Town Professor Birch's Lab.
8. (9:24) **Story beat — `pokedex_received`** at Littleroot Town Professor Birch's Lab.
9. (11:29) **Caught Zigzagoon "Christina" (Lv4)** at Route 103, 1 ball(s).
10. (13:07) **Caught Lotad "James" (Lv4)** at Route 102, 1 ball(s).
11. (15:28) **Caught Poochyena "Kathleen" (Lv2)** at Route 101, 1 ball(s).
12. (17:48) Trainer **CALVIN** (Youngster) beaten at Route 102; losses 0.
13. (20:53) **Story beat — `visited_petalburg`** at Petalburg City.
14. (22:51) **Story beat — `petalburg_wally_scene_complete`** at Petalburg City Gym.
15. (24:08) **Caught Marill "Mary" (Lv4)** at Route 104, 1 ball(s).
16. (29:54) **Burned encounter: Slakoth** at Petalburg Woods (`lost_without_capture`). The area's one chance is used up; not a failure.
17. (39:51) Trainer **RICK** (Bug Catcher) beaten at Route 102; losses 0.
18. (44:26) Trainer **CINDY** (Lady) beaten at Route 104; losses 0.
19. (48:43) Trainer **TIANA** (Lass) beaten at Route 102; losses 0.
20. (53:09) Trainer **ALLEN** (Youngster) beaten at Route 102; losses 0.
21. (1:12:41) Trainer **LYLE** (Bug Catcher) beaten at Petalburg Woods; losses 0.
22. (1:20:18) Trainer **GRUNT** (Team Aqua) beaten at Petalburg Woods; losses 0.
23. (1:20:37) **Story beat — `petalburg_woods_scene_complete`** at Petalburg Woods.
24. (1:26:23) Trainer **JAMES** (Bug Catcher) beaten at Petalburg Woods; losses 0.
25. (1:29:42) Trainer **WINSTON** (Rich Boy) beaten at Route 104; losses 0.
26. (2:26:38) Trainer **GINA & MIA** (Twins) beaten at Route 104; losses 0.
27. (2:27:20) **Story beat — `roxanne_available`** at Rustboro City.
28. (2:27:20) **Story beat — `visited_rustboro`** at Rustboro City.
29. (2:28:51) Trainer **JOEY** (Youngster) beaten at Route 116; losses 0.
30. (2:29:37) **Caught Whismur "John" (Lv6)** at Route 116, 1 ball(s).
31. (2:30:59) Trainer **KAREN** (School Kid) beaten at Route 116; losses 0.
32. (2:33:19) Trainer **MARC** (Hiker) beaten at Rustboro City Gym; losses 0.
33. (2:34:47) Trainer **TOMMY** (Youngster) beaten at Rustboro City Gym; losses 0.
34. (2:50:03) Trainer **JOSH** (Youngster) beaten at Rustboro City Gym; losses 0.
35. (2:53:50) Trainer **JOSE** (Bug Catcher) beaten at Route 116; losses 0.
36. (4:47:18) Plan for the fight vs Geodude: Mary (Marill): Water Gun; predicted chance of no faint 1.0, expected faints 0.0, expected potions 0.0, 1 turns.
37. (4:48:46) Plan for the fight vs Nosepass: James (Lotad): Growl x2, then hand off to Tyler (Treecko); predicted chance of no faint 0.96, expected faints 0.04, expected potions 0.0, 12 turns.
38. (4:56:10) **Leader ROXANNE defeated** (Rustboro City Gym): Geodude Lv12, Geodude Lv12, Nosepass Lv15. Our knockouts 3, our losses **0**, items used 0.
  - **Mary** (Marill Lv14) dealt 66 in 2 hits (Water Gun 66).
  - **James** (Lotad Lv15) dealt 87 in 13 hits (Absorb 87).
  - Foe **Nosepass** (Lv15) hit us for 44 in 10 hit(s); heaviest Tackle 15 (critical) on Lotad.
39. (4:56:20) **Stone Badge earned** (`BADGE01_GET`). First badge. Run stopped here.
40. (4:56:20) **Story beat — `first_badge_obtained`** at Rustboro City Gym.

### Moves learned
- **Tyler**: Absorb, Quick Attack
- **Christina**: Tail Whip, Headbutt
- **James**: Absorb, Nature Power
- **Kathleen**: Howl, Sand-attack, Bite
- **Mary**: Tail Whip, Water Gun
- **John**: Astonish, Howl

### Tallies
- Level-ups recorded: 64. Wild flights (`battle_fled`): 35 (most common opponent: Abra). Trainer wins recorded: 18. Critical hits recorded: 0.
- Items used: Potion x1, Poké Ball x4, Antidote x1, Great Ball x1.
- Attempt length: 4:56:20 of game time.

---

# Chapter 4: Ruby — run 65, first badge (Roxanne)

Source: `profiles/supervised_1209_123600/chronicle.jsonl` + `chronicle.pending.jsonl`, 185 entries. Code under test: `cb6bc9ad`. Times are game time unless noted. (inferred) marks my reading rather than a recorded fact.


## Ruby: the run

### Cast

| Nickname | Species | First seen | Where | How |
|---|---|---|---|---|
| TORCHIC | Torchic Lv5 | 2:57 | Route 101 | starter |
| William | Wurmple Lv2 | 9:00 | Route 101 | caught, 1 ball(s) (Poké Ball) |
| Maria | Poochyena Lv3 | 10:44 | Route 102 | caught, 1 ball(s) (Poké Ball) |
| Chiquita | Zigzagoon Lv3 | 12:58 | Route 103 | caught, 1 ball(s) (Poké Ball) |
| ZIGZAGOON | Zigzagoon Lv0 | 17:50 | Petalburg City | (inferred) Wally's lent Zigzagoon from the Petalburg tutorial, recorded as a join (the known chronicle bug), not a new catch |
| Earnest | Torchic Lv8 | 19:02 | Route 102 | (inferred) the starter, recorded again under its nickname (the starter's join row carries the species name; its nickname shows in battle plans from the first rival fight) |
| Matthew | Wingull Lv4 | 20:42 | Route 104 | caught, 3 ball(s) (Poké Ball) |
| Kyle | Shroomish Lv6 | 28:07 | Petalburg Woods | caught, 1 ball(s) (Poké Ball) |
| (no nickname recorded) | Nincada Lv7 | 1:18:55 | Route 116 | caught, 1 ball(s) (Ultra Ball) |
| William | Wurmple → **Silcoon** (Lv7) | 1:20:51 | Route 116 | evolution |
| William | Silcoon → **Beautifly** (Lv10) | 1:50:43 | Route 116 | evolution |
| Earnest | Torchic → **Combusken** (Lv16) | 4:18:57 | Route 116 | evolution |

### Panels

1. (2:33) **Story beat — `rival_met`** at Littleroot Town Brendan's House 2F.
2. (2:56) **Story beat — `birch_rescued`** at Route 101.
3. (3:43) **Story beat — `starter_obtained`** at Littleroot Town Professor Birch's Lab.
4. (5:06) Plan for the fight vs Mudkip: Earnest (Torchic): Scratch; predicted chance of no faint 0.99, expected faints 0.01, expected potions 0.1, 4 turns.
5. (6:35) **Rival BRENDAN defeated** (Route 103): Mudkip Lv5. Our knockouts 1, our losses **0**, items used 1 (Potion x1).
  - **Earnest** (Torchic Lv5) dealt 20 in 7 hits (Scratch 20).
  - Foe **Mudkip** (Lv5) hit us for 26 in 7 hit(s); heaviest Tackle 6 on Torchic.
6. (6:42) **Story beat — `intro_rival_battle_complete`** at Route 103.
7. (7:41) **Story beat — `nuzlocke_started`** at Littleroot Town Professor Birch's Lab.
8. (7:41) **Story beat — `pokedex_received`** at Littleroot Town Professor Birch's Lab.
9. (9:01) **Caught Wurmple "William" (Lv2)** at Route 101, 1 ball(s).
10. (10:45) **Caught Poochyena "Maria" (Lv3)** at Route 102, 1 ball(s).
11. (12:59) **Caught Zigzagoon "Chiquita" (Lv3)** at Route 103, 1 ball(s).
12. (14:48) Trainer **CALVIN** (Youngster) beaten at Route 102; losses 0.
13. (16:20) Trainer **RICK** (Bug Catcher) beaten at Route 102; losses 0.
14. (17:02) **Story beat — `visited_petalburg`** at Petalburg City.
15. (19:17) **Story beat — `petalburg_wally_scene_complete`** at Petalburg City Gym.
16. (20:43) **Caught Wingull "Matthew" (Lv4)** at Route 104, 3 ball(s).
17. (28:08) **Caught Shroomish "Kyle" (Lv6)** at Petalburg Woods, 1 ball(s).
18. (32:29) Trainer **LYLE** (Bug Catcher) beaten at Petalburg Woods; losses 0.
19. (39:23) Trainer **BILLY** (Youngster) beaten at Route 104; losses 0.
20. (42:03) Trainer **GRUNT** (Team Magma) beaten at Petalburg Woods; losses 0.
21. (42:20) **Story beat — `petalburg_woods_scene_complete`** at Petalburg Woods.
22. (47:58) Trainer **JAMES** (Bug Catcher) beaten at Petalburg Woods; losses 0.
23. (1:13:11) Trainer **WINSTON** (Rich Boy) beaten at Route 104; losses 0.
24. (1:14:43) Trainer **CINDY** (Lady) beaten at Route 104; losses 0.
25. (1:14:51) **Story beat — `roxanne_available`** at Rustboro City.
26. (1:14:51) **Story beat — `visited_rustboro`** at Rustboro City.
27. (1:17:25) Trainer **JOSH** (Youngster) beaten at Rustboro City Gym; losses 0.
28. (1:18:55) **Caught Nincada "None" (Lv7)** at Route 116, 1 ball(s).
29. (1:20:51) **William evolves** Wurmple → Silcoon at Lv7 (Route 116).
30. (1:23:39) Trainer **JOSE** (Bug Catcher) beaten at Route 116; losses 0.
31. (1:48:45) Trainer **JOEY** (Youngster) beaten at Route 116; losses 0.
32. (1:50:43) **William evolves** Silcoon → Beautifly at Lv10 (Route 116).
33. (4:18:57) **Earnest evolves** Torchic → Combusken at Lv16 (Route 116).
34. (5:02:47) Plan for the fight vs Geodude: Matthew (Wingull): Water Gun; predicted chance of no faint 1.0, expected faints 0.0, expected potions 0.0, 1 turns.
35. (5:03:32) Plan for the fight vs Nosepass: Matthew (Wingull): Growl x2, then Water Gun; predicted chance of no faint 0.99, expected faints 0.02, expected potions 0.9, 8 turns.
36. (5:09:25) **Leader ROXANNE defeated** (Rustboro City Gym): Geodude Lv14, Nosepass Lv15. Our knockouts 2, our losses **0**, items used 1 (Super Potion x1).
  - **Matthew** (Wingull Lv15) dealt 74 in 3 hits (Water Gun 74).
  - Foe **Nosepass** (Lv15) hit us for 62 in 7 hit(s); heaviest Rock Tomb 19 on Wingull.
37. (5:09:35) **Stone Badge earned** (`BADGE01_GET`). First badge. Run stopped here.
38. (5:09:35) **Story beat — `first_badge_obtained`** at Rustboro City Gym.

### Moves learned
- **Earnest**: Focus Energy, Ember, Double Kick
- **ZIGZAGOON**: Tackle
- **Maria**: Howl, Sand-attack, Bite
- **William**: Poison Sting, Harden, Absorb
- **Kyle**: Stun Spore, Leech Seed
- **Chiquita**: Tail Whip, Headbutt
- **Matthew**: Supersonic, Wing Attack

### Tallies
- Level-ups recorded: 70. Wild flights (`battle_fled`): 31 (most common opponent: Zigzagoon). Trainer wins recorded: 13. Critical hits recorded: 1.
- Items used: Potion x3, Poké Ball x7, Ultra Ball x1, Super Potion x1.
- Attempt length: 5:09:35 of game time.

---

# Chapter 5: Sapphire — run 66, first badge (Roxanne)

Source: `profiles/supervised_1209_132824/chronicle.jsonl` + `chronicle.pending.jsonl`, 186 entries, **2 attempts** (the first ended in a reset). Code under test: `cb6bc9ad`. Times are game time unless noted. (inferred) marks my reading rather than a recorded fact.


## Sapphire: attempt 1 of 2

### Cast

| Nickname | Species | First seen | Where | How |
|---|---|---|---|---|
| MUDKIP | Mudkip Lv5 | 2:59 | Route 101 | starter |

### Panels

1. (2:35) **Story beat — `rival_met`** at Littleroot Town Brendan's House 2F.
2. (2:58) **Story beat — `birch_rescued`** at Route 101.
3. (3:56) **Story beat — `starter_obtained`** at Littleroot Town Professor Birch's Lab.
4. (5:18) Plan for the fight vs Treecko: Chester (Mudkip): Tackle; predicted chance of no faint 1.0, expected faints 0.0, expected potions 0.0, 4 turns.
5. (5:40) **Chester (Mudkip Lv5) faints** to BRENDAN's Treecko (Lv5) using Pound — a critical hit at Route 103.
6. (5:48) **Whiteout** at Route 103.
7. (5:48) **Run failed: `intro_rival_lost`.** The Nuzlocke rules end this attempt and the game resets.

### Tallies
- Level-ups recorded: 0. Wild flights (`battle_fled`): 2 (most common opponent: Wurmple). Trainer wins recorded: 0. Critical hits recorded: 1.
- Items used: none.
- Attempt length: 5:48 of game time.

## Sapphire: attempt 2 of 2

### Cast

| Nickname | Species | First seen | Where | How |
|---|---|---|---|---|
| TREECKO | Treecko Lv5 | 4:44 | Route 101 | starter |
| Steven | Zigzagoon Lv3 | 12:08 | Route 101 | caught, 1 ball(s) (Poké Ball) |
| Mildred | Wingull Lv3 | 16:22 | Route 103 | caught, 1 ball(s) (Poké Ball) |
| David | Wurmple Lv3 | 18:32 | Route 102 | caught, 2 ball(s) (Poké Ball) |
| ZIGZAGOON | Zigzagoon Lv0 | 40:58 | Petalburg City | (inferred) Wally's lent Zigzagoon from the Petalburg tutorial, recorded as a join (the known chronicle bug), not a new catch |
| Donald | Treecko Lv7 | 42:21 | Route 102 | (inferred) the starter, recorded again under its nickname (the starter's join row carries the species name; its nickname shows in battle plans from the first rival fight) |
| Mary | Shroomish Lv5 | 1:03:43 | Petalburg Woods | caught, 2 ball(s) (Poké Ball) |
| Joelle | Whismur Lv6 | 1:55:24 | Route 116 | caught, 1 ball(s) (Great Ball) |
| David | Wurmple → **Silcoon** (Lv7) | 2:02:53 | Route 116 | evolution |
| David | Silcoon → **Beautifly** (Lv10) | 4:11:32 | Route 116 | evolution |

### Panels

1. (4:15) **Story beat — `rival_met`** at Littleroot Town May's House 2F.
2. (4:43) **Story beat — `birch_rescued`** at Route 101.
3. (6:09) **Story beat — `starter_obtained`** at Littleroot Town Professor Birch's Lab.
4. (13:16) Plan for the fight vs Torchic: Donald (Treecko): Pound; predicted chance of no faint 1.0, expected faints 0.0, expected potions 0.2, 5 turns.
5. (8:29) **Rival MAY defeated** (Route 103): Torchic Lv5. Our knockouts 1, our losses **0**, items used 1 (Potion x1).
  - **Donald** (Treecko Lv5) dealt 19 in 5 hits (Pound 19).
  - Foe **Torchic** (Lv5) hit us for 32 in 5 hit(s); heaviest Scratch 10 (critical) on Treecko.
6. (8:43) **Story beat — `intro_rival_battle_complete`** at Route 103.
7. (10:00) **Story beat — `nuzlocke_started`** at Littleroot Town Professor Birch's Lab.
8. (10:00) **Story beat — `pokedex_received`** at Littleroot Town Professor Birch's Lab.
9. (12:09) **Caught Zigzagoon "Steven" (Lv3)** at Route 101, 1 ball(s).
10. (16:23) **Caught Wingull "Mildred" (Lv3)** at Route 103, 1 ball(s).
11. (18:33) **Caught Wurmple "David" (Lv3)** at Route 102, 2 ball(s).
12. (28:39) Trainer **CALVIN** (Youngster) beaten at Route 102; losses 0.
13. (30:19) Trainer **RICK** (Bug Catcher) beaten at Route 102; losses 0.
14. (39:31) **Story beat — `visited_petalburg`** at Petalburg City.
15. (42:58) **Story beat — `petalburg_wally_scene_complete`** at Petalburg City Gym.
16. (47:45) **Burned encounter: Taillow** at Route 104 (`lost_without_capture`). The area's one chance is used up; not a failure.
17. (56:22) Trainer **TIANA** (Lass) beaten at Route 102; losses 0.
18. (1:03:44) **Caught Shroomish "Mary" (Lv5)** at Petalburg Woods, 2 ball(s).
19. (1:09:31) Trainer **BILLY** (Youngster) beaten at Route 104; losses 0.
20. (1:19:37) Trainer **WINSTON** (Rich Boy) beaten at Route 104; losses 0.
21. (1:30:49) Trainer **LYLE** (Bug Catcher) beaten at Petalburg Woods; losses 0.
22. (1:39:02) Trainer **ALLEN** (Youngster) beaten at Route 102; losses 0.
23. (1:42:54) Trainer **GRUNT** (Team Aqua) beaten at Petalburg Woods; losses 0.
24. (1:43:29) **Story beat — `petalburg_woods_scene_complete`** at Petalburg Woods.
25. (1:50:41) Trainer **JAMES** (Bug Catcher) beaten at Petalburg Woods; losses 0.
26. (1:54:05) Trainer **CINDY** (Lady) beaten at Route 104; losses 0.
27. (1:54:17) **Story beat — `roxanne_available`** at Rustboro City.
28. (1:54:17) **Story beat — `visited_rustboro`** at Rustboro City.
29. (1:55:25) **Caught Whismur "Joelle" (Lv6)** at Route 116, 1 ball(s).
30. (2:02:53) **David evolves** Wurmple → Silcoon at Lv7 (Route 116).
31. (2:36:51) Trainer **JOSE** (Bug Catcher) beaten at Route 116; losses 0.
32. (3:24:02) Trainer **JOEY** (Youngster) beaten at Route 116; losses 0.
33. (3:26:13) Trainer **JANICE** (Lass) beaten at Route 116; losses 0.
34. (3:34:44) Trainer **JOSH** (Youngster) beaten at Rustboro City Gym; losses 0.
35. (4:11:32) **David evolves** Silcoon → Beautifly at Lv10 (Route 116).
36. (5:27:31) Plan for the fight vs Geodude: Mildred (Wingull): Water Gun; predicted chance of no faint 1.0, expected faints 0.0, expected potions 0.0, 1 turns.
37. (5:28:23) Plan for the fight vs Nosepass: Mildred (Wingull): Growl x2, then hand off to Donald (Treecko); predicted chance of no faint 1.0, expected faints 0.0, expected potions 0.0, 10 turns.
38. (5:29:46) **Leader ROXANNE defeated** (Rustboro City Gym): Geodude Lv14, Nosepass Lv15. Our knockouts 2, our losses **0**, items used 0.
  - **Mildred** (Wingull Lv15) dealt 37 in 1 hits (Water Gun 37).
  - **Donald** (Treecko Lv15) dealt 75 in 7 hits (Absorb 75).
  - **Steven** (Zigzagoon Lv15) dealt 2 in 2 hits (Headbutt 2).
  - Foe **Nosepass** (Lv15) hit us for 73 in 9 hit(s); heaviest Rock Throw 23 (critical) on Zigzagoon.
39. (5:29:59) **Stone Badge earned** (`BADGE01_GET`). First badge. Run stopped here.
40. (5:29:59) **Story beat — `first_badge_obtained`** at Rustboro City Gym.
41. (5:30:31) **Story beat — `devon_goods_stolen`** at Rustboro City.

### Moves learned
- **Donald**: Absorb, Quick Attack
- **Steven**: Tail Whip, Headbutt
- **ZIGZAGOON**: Tackle
- **David**: Poison Sting, Harden, Absorb
- **Mildred**: Supersonic, Wing Attack
- **Mary**: Stun Spore, Leech Seed
- **Joelle**: Astonish, Howl

### Tallies
- Level-ups recorded: 66. Wild flights (`battle_fled`): 23 (most common opponent: Zigzagoon). Trainer wins recorded: 16. Critical hits recorded: 4.
- Items used: Potion x3, Poké Ball x9, Antidote x2, Great Ball x1.
- Attempt length: 5:30:31 of game time.

---

# Epilogue: what the five chapters share
- Five first badges, five bosses beaten, **zero of our Pokémon lost on any boss fight** (the only death in all five runs is Sapphire's first attempt, at the rival on Route 103).
- Burned encounters: one each in FireRed (Weedle), LeafGreen (Spearow), Emerald (Slakoth) and Sapphire attempt 2 (Taillow); **none in Ruby**. None mattered to the outcome.
- Only one Pokémon death in all five runs: Sapphire attempt 1, a critical hit from the rival's Treecko, plan-predicted chance of no faint 1.0. The game reset by rule and attempt 2 won.
- Known blemish, all five chapters: the chronicle's "Wally lent Zigzagoon" entry in the Hoenn runs and the starter's repeated join after a rename or party swap (a recording-layer issue, parked, see `docs/PROJECT_BRIEF.md` section 5).
- Sequels: everything after the first badge is unbuilt.
