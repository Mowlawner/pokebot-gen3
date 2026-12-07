# FireRed / LeafGreen port audit (first pass, 2026-12-06)

Scope is the first-badge slice: new game, starter, rival, the parcel and the Pokédex, the first catches, Viridian Forest, and **Brock** in Pewter City. Everything here
is either read from a ROM in `roms/` (marked *ROM*), read from `pret/pokefirered` at commit `ce6406d8c2eaf46d543c8a2606de0c3cb1951982` (marked *source*), or
marked *not verified*. Nothing in the campaign layer runs on FireRed or LeafGreen yet: `game_data` has no implementation for either, so the campaign refuses them
(the fail-closed rule). Ruby and Sapphire are done through the first badge and are the model for the steps below.

## 1. Verified now

Both ROMs boot offline (`tools/profile_map_build.boot`, its own process, no bot run): FireRed (USA, Europe) **Rev 1** (BPRE v1) and LeafGreen (USA) **Rev 0** (BPGE v0).

*ROM*, identical in both:

* `gTrainers` is 743 records of 40 bytes. The strict party parse (`parse_trainer_catalog` with entry sizes 8, 16, 8, 16) rejects none.
* `gTrainerClassNames` is 107 entries of 13 bytes. Class 84 is `LEADER`, class 81 is `RIVAL`, class 23 `ELITE FOUR`, class 30 `CHAMPION`.
* **Brock** is trainer 414, class 84, party flags 1 (custom moves), AI flags 0x7, **no items**: Geodude 12 and Onix 14. *Source*: Geodude has Tackle and Defense Curl,
  Onix has Tackle, Bind and Rock Tomb, all with IV 0. Roxanne carries two Potions; Brock carries none, so the foe-potion modelling has nothing to do here.
* The Pewter gym holds Brock, one trainer (Camper Liam) and the Gym Guy (*source*, `data/maps/PewterCity_Gym/map.json`).

Recorded in `game_profile.FIRERED`/`LEAFGREEN`: record size, party entry sizes, gym leader class, rival class. The trainer-class labels and boss flags of the chronicle come from
the ROM's own class table, so no FRLG-specific table is needed there.

## 2. The slice, from the source

| Step | Where | Evidence (*source*) |
|---|---|---|
| New game, name entry, no clock to set | opening | FRLG has no real-time clock; the Emerald `set_wall_clock` objective has no counterpart |
| Oak stops the player at the grass; starter choice in the lab (three balls on a table); the rival takes the one that beats it | `PalletTown_ProfessorOaksLab` | `..._ChooseStarterScene`, `..._EventScript_RivalBattle{Squirtle,Charmander,Bulbasaur}` |
| Rival battle in the lab | same map | `..._EventScript_RivalBattleTrigger{Left,Mid,Right}`, ends with `..._EndRivalBattle` |
| Oak's Parcel from the Viridian Mart | `ViridianCity_Mart` | `..._EventScript_ParcelScene`, `VAR_MAP_SCENE_VIRIDIAN_CITY_MART` |
| Deliver it: Pokédex and **five Poké Balls** (no balls before this) | Oak's lab | `..._EventScript_ReceiveDexScene`, `FLAG_SYS_POKEDEX_GET`, `ITEM_POKE_BALL` x5 |
| The old man blocks Viridian's road until the scene var moves; **the catching tutorial is forced, not optional** (see below) | `ViridianCity` | `VAR_MAP_SCENE_VIRIDIAN_CITY_OLD_MAN` (0 blocking, 1 standing by the road, 2 done), coord triggers, `special StartOldManTutorialBattle` |
| Route 1, Route 2, Viridian Forest (trainers), Route 2's north entrance, Pewter City | maps `Route1`, `Route2`, `ViridianForest`, `PewterCity` | |
| Brock | `PewterCity_Gym` | `PewterCity_Gym_EventScript_Brock` |

Things that differ from Ruby, Sapphire and Emerald in ways the Nuzlocke layer has to handle:

* **The catching tutorial is the same flag as Wally's, and it cannot be skipped.** `BATTLE_TYPE_OLD_MAN_TUTORIAL` is bit 9, the bit the repo already calls `WallyTutorial`.
  The chronicle now ignores any battle type whose name contains "tutorial", so the old man's lent party and his Weedle catch are not recorded as joins or captures. The rules
  layer still has to be checked. Skipping it is impossible in the game (checked 2026-12-06 in the source and on the FireRed ROM's map): with the Pokédex scene done
  (`VAR_MAP_SCENE_VIRIDIAN_CITY_OLD_MAN` = 1) the old man is moved to (21, 8), the only tile of the corridor north that is not a coordinate trigger; the tiles either side,
  (20, 8) and (22, 8), run `ViridianCity_EventScript_TutorialTrigger{Left,Right}`, and row 9 below them is walkable only at x = 20, 21 and 22. Every way north therefore steps
  on a trigger or into the old man. The script has no yes/no prompt either (`ViridianCity_EventScript_DoTutorialBattle` shows its text and starts the battle), and before the
  Pokédex the road is closed from the south by `ViridianCity_EventScript_RoadBlocked` at (22, 11). It ends with `VAR_MAP_SCENE_VIRIDIAN_CITY_OLD_MAN` = 2 and a Teachy TV.
  So the tutorial is a mandatory objective of the slice, to be executed like Wally's scene.
* **No Poké Balls until the Pokédex.** The first encounters (Route 1) cannot be captured before the parcel is delivered, so the objective order differs: parcel and Pokédex come
  before the first `obtain_encounter`.
* **The rival is Oak's grandson in a lab battle**, not a Route 103 scene; his class is `RIVAL` (81), so `rival_class_ids` marks him a boss from the ROM class.
* **Brock has no Potions and uses Bind.** Onix's Bind traps for several turns. The rollout model only knows Block (`MEAN_LOOK`) as a trap: Bind and Wrap are not modelled
  (*not yet built*). Geodude and Onix are Rock and Ground, so Water and Grass are four times effective on Onix.
* **Starter**: Bulbasaur and Squirtle are strong against Brock, Charmander is not. `start_game.starter` is `Random`, so a Charmander run is possible; that is the planner's
  problem, not a rule to hard-code.

## 3. What has to exist (none of it does yet)

Each Emerald-only module below has a Ruby counterpart or an Emerald original; FRLG needs its own. The step order follows the Ruby port:

1. **Profile** (done above).
2. **`game_data` providers** for `firered` and `leafgreen`. **Partly done (2026-12-06):** the registry (Brock, level cap 14 and minimum 12 read from the ROM party, the slice's
   milestones, two map-access gates, execution contracts), the Center catalog (12 sources: the player's mother and eleven Centers) and the Mart catalog (8 ordinary Marts) are in
   `frlg_campaign_registry.py`, `frlg_healing_catalog.py` and `frlg_pokeball_catalog.py`, served through `game_data`; `tools/verify_frlg_catalogs.py` checks every nurse, clerk and
   warp against a booted ROM (all 20 sources and Brock's party pass on FireRed Rev 1 and LeafGreen Rev 0; Saffron's Center door is (24, 38), one tile off the repo's
   `PokemonCenter.SaffronCity` value, so the catalog states it itself). The record types moved to `campaign_registry_types.py` so a second game does not import Emerald's module.
   **Not done:** the scene executors (`campaign_capability` raises `UnsupportedGameError` for both games), and the facts the registry names (`oak_parcel_obtained`,
   `viridian_old_man_tutorial_complete`) are not computed anywhere: `CampaignFacts` has no field for them and no FRLG code reads the flags and variables (`frlg.txt` has them).
3. **Opening observers.** **Done for the readers (2026-12-06), `frlg_opening_observation.py`:** the main menu, Oak's speech and the naming screen, checked live on FireRed Rev 1 and LeafGreen
   Rev 0 from the title screen to the rival's naming screen (`tests/test_frlg_opening_observers.py`, emulator tier). Findings that shape the executor: the FRLG main menu has **no OPTION entry**
   (NEW GAME, CONTINUE, MYSTERY GIFT only); the **player's name goes straight to the naming screen** while only the **rival's** name offers a menu (NEW NAME and four presets, driven by
   `Task_OakSpeech_HandleRivalNameInput`); the naming screen's target (player 0, rival 4) is `templateNum` at 0x1E2C of `*sNamingScreen`; every gender, confirmation and rival-name cursor is
   `sMenu.cursorPos`. All four revisions' symbol tables name the same 39 `Task_OakSpeech_*` tasks (tested). **Not done:** a policy that presses the buttons (it is the scene executor, step 5),
   the Start-menu options screen for text speed, and the Oak's-lab and Viridian dialogues.
4. **Facts reader. Done (2026-12-06):** `frlg_campaign_facts.py` reduces the save-backed flags and variables to the registry's facts, and `campaign_observation_names.py` gives each game family
   its own names (an unknown name reads as clear or -1 with no error, so every FRLG name is tested against the compiled lists). Each boundary follows the script that sets it (the starter is not
   obtained at `FLAG_SYS_POKEMON_GET`, which is set before the nickname prompt, but when the lab variable reaches 3). The controller's causal chain, its two-observation confirmation and
   the runtime's history gate are now per game family: with Emerald's table `first_badge_obtained` would have waited for `visited_rustboro` forever, and history would never have been authorized
   because it waited for `rival_met` and `birch_rescued`. Verified live after the real opening on both ROMs (a flag and a variable the game sets itself read back correctly, so the offsets are right).
   **Not done:** the facts' behaviour mid-story (nothing past the player's room has been run), and the source-derived objective registry (`tools/derive_*.py` and the gate compiler against pokefirered).
5. **Scene executors.** **Started (2026-12-06), `frlg_scenes.py`:** `execute_new_game_setup` (title screen to the player's room: gender, the typed name, a rival preset) and `execute_obtain_starter`
   (out of the house, Oak's trigger, the lab, the chosen ball, the confirmation, a generated nickname typed on the keyboard) run end to end on both ROMs from the title screen, each of the three Kanto
   starters, with the saved name, gender, species, level and nickname checked (`tests/test_frlg_opening_observers.py`, emulator tier). What the scenes taught, now in the module's header: a script owns the
   player while `get_global_script_context().is_active` and A advances every box and takes a yes/no's default YES; the script stack names the running script; a stair warp is taken by walking Left while
   standing on it (Down only walks off), an arrow warp by holding its direction; `navigate_to` stops on a warp tile. English FRLG's keyboard is Emerald's grid (added to `keyboard.py`, proven by the typed names).
   **Written and run end to end on FireRed Rev 1 (2026-12-06, one Squirtle run through all of them; the rival battle on all three starters on both ROMs):** the lab rival battle (17 of 17 won on FireRed, 3 of 3 on LeafGreen, with the bedroom
   PC's Potion in the bag and Growl a search root), Oak's Parcel (`execute_obtain_oaks_parcel`: walk to the Mart, the clerk's on-frame scene), the Pokédex delivery (`execute_receive_pokedex`: talk to Oak below his desk; the parcel is taken and the Pokédex
   and five Poké Balls handed over) and the old man (`execute_complete_viridian_old_man`: the trigger tile at (20, 8); the forced tutorial battle runs under the game's own script and ends with a Teachy TV). The tutorial's Weedle catch joins nothing and is
   no longer an eligible encounter in the rules layer (`NuzlockeRuntime` marks any `*Tutorial*` battle ineligible; Wally's was exposed to the same fault after the Pokédex).
   **Not written:** restocking, preparation and Brock; each raises `UnsupportedGameError` when mounted.
   **Planner issue found by the parcel executor, root-caused and fixed (2026-12-06).** One `walk_to_tile` plan from Oak's lab to the Viridian Mart's interior (or from the Mart to Pallet Town) was refused with "No legal route" while every leg planned alone
   was found. Cause: `navigation._pokemon_center_map_ids()` read Hoenn's map enum on every game, and (3, 1) is Hoenn's Dewford Pokémon Center and Kanto's Viridian City, so every transition *into* Viridian City was filtered out as "entering a Center" unless the goal itself
   was in that map (the leg to Viridian's door was; the Mart's interior was not). The list is now the running game's. The explicit legs the executors used meanwhile are gone. Other `MapRSE` reads in game-agnostic code may hide the same collision.
   Text speed is not a scene: the campaign writes it to FAST from the overworld, as it does the Battle Scene bit (`battle_scene_option`); the FRLG options layout was measured by changing each option in the game's own
   menu on FireRed Rev 1 (text speed bits 0-2 of byte 0x14, Battle Style bit 0x02 and Battle Scene bit 0x04 of byte 0x15) and the writes are proven on both ROMs.
6. **Offline observation tests** per scene, as for Ruby (`tests/test_ruby_opening_observers.py`).
7. **Live validation** on FireRed Rev 1 and LeafGreen Rev 0, then the other revisions each ROM family ships (the symbol tables for `pokefirered.sym`, `pokefirered_rev1.sym`,
   `pokeleafgreen.sym` and `pokeleafgreen_rev1.sym` all exist).

## 4. Decisions

* **The old man's tutorial**: mandatory (section 2), so it is part of the slice. The earlier draft of this audit called it optional; that was wrong.
* **The rival on Route 22**: optional, controlled by `nuzlocke_rules.rival_route22_fight` = `always`, `never` or `random` (**the default**, so that the draw gets validated) (the bot decides once when the run starts and keeps
  the answer in the profile's `optional_fights.json`, announced as `OPTIONAL_FIGHT_DRAWN`). Built and tested (`modules/nuzlocke/optional_fight_policy.py`); nothing consumes it yet,
  because the objective that would is part of step 4.
* **Revisions**: the goal is all four (FireRed Rev 0 and Rev 1, LeafGreen Rev 0 and Rev 1). `game.set_rom` already loads the matching symbol table for each. Only FireRed Rev 1
  and LeafGreen Rev 0 are on hand, so only those two can be verified; the other two stay "expected to match" until ROMs for them are added to `roms/`.
