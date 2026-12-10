"""The chronicle records the facts a story needs: who a trainer was, how a Pokémon died, level-ups and moves, burned encounters, and critical hits
that decided something (owner, 2026-11-23). The owner writes the prose; this layer only records, and never reaches the run.
"""

import json
from types import SimpleNamespace

import pytest

from modules.nuzlocke import chronicle as ch
from modules.nuzlocke.chronicle import (
    BattleFacts,
    ChronicleRecorder,
    ChronicleStore,
    Hit,
    critical_hit_stakes,
)
from modules.nuzlocke.events import (
    BattleEnded,
    BattleStarted,
    NuzlockeStarted,
    PokemonCaptured,
    PokemonFainted,
    RunFailed,
    WhiteoutOccurred,
)
from modules.nuzlocke.identity import PokemonIdentity
from modules.nuzlocke.rules import LocationEncounter

ALICE = PokemonIdentity(1, 10, 20)
BOB = PokemonIdentity(2, 10, 20)
ROXANNE = {
    "name": "ROXANNE",
    "class_id": 0x20,
    "class_name": "Gym Leader",
    "is_boss": True,
    "roster": [{"species": "Geodude", "level": 12}],
}
JOHNSON = {"name": "JOHNSON", "class_id": 0x01, "class_name": None, "is_boss": False, "roster": []}


def move(name):
    return SimpleNamespace(name=name)


def member(identity, nickname, species, level, moves=("Tackle",), held_item=None, index=0):
    return SimpleNamespace(
        identity=identity,
        nickname=nickname,
        species=species,
        level=level,
        moves=tuple(move(m) for m in moves),
        held_item=held_item,
        egg=False,
        met_location="Route 101",
        party_index=index,
    )


def battler(species, hp, max_hp):
    return SimpleNamespace(species=species, current_hp=hp, max_hp=max_hp)


def snapshot(frame, party=(), own=None, opponent=None, items=None, badges=(), map_name="ROUTE_116"):
    battle = None
    if own is not None or opponent is not None:
        battle = SimpleNamespace(ready=True, own_active=tuple(own or ()), opponent_active=tuple(opponent or ()))
    return SimpleNamespace(
        frame=frame,
        player=SimpleNamespace(map_group=0, map_number=31, map_name=map_name, coordinates=(4, 13)),
        party=tuple(party),
        party_available=True,
        inventory=SimpleNamespace(
            items=tuple(
                SimpleNamespace(name=n, quantity=q) for n, q in (items or {}).items() if not n.endswith("Ball")
            ),
            poke_balls=tuple(
                SimpleNamespace(name=n, quantity=q) for n, q in (items or {}).items() if n.endswith("Ball")
            ),
        ),
        inventory_available=True,
        battle=battle,
        progression=SimpleNamespace(badges=tuple(SimpleNamespace(name=n, value=v) for n, v in badges)),
    )


def started(frame, *, trainer=False, eligible=False, species=("Geodude",), double=False):
    return BattleStarted(
        frame,
        ("Trainer",) if trainer else (),
        trainer,
        not trainer,
        double,
        location=(0, 31),
        encounter_eligible=eligible,
        opponent_species=species,
    )


def ended(frame, outcome="Won", trainer=False):
    return BattleEnded(frame, outcome, ("Trainer",) if trainer else (), trainer, not trainer, False, location=(0, 31))


class Probe:
    def __init__(self):
        self.reading = None

    def __call__(self):
        return self.reading


@pytest.fixture
def store(tmp_path):
    return ChronicleStore(tmp_path / "chronicle.jsonl")


def recorder(store, trainer=None, probe=None):
    return ChronicleRecorder(
        store, trainer_lookup=(lambda: trainer) if trainer is not None else None, battle_probe=probe
    )


def kinds(store):
    return [entry["kind"] for entry in store.pending]


def of(store, kind):
    return [entry for entry in store.pending if entry["kind"] == kind]


# -- the store ---------------------------------------------------------------------------------------------------------


class TestStore:
    def test_entries_wait_for_the_save_boundary_and_are_readable_meanwhile(self, store):
        store.append({"kind": "a"})
        store.append({"kind": "b"})
        assert [e["seq"] for e in store.pending] == [1, 2]
        assert store.read_committed() == []
        assert store.pending_path.exists()  # a run that never saves is still readable
        assert store.commit() == 2
        assert [e["kind"] for e in store.read_committed()] == ["a", "b"]
        assert not store.pending_path.exists() and store.pending == ()

    def test_discard_forgets_what_was_not_saved_and_the_sequence_continues_from_the_file(self, store, tmp_path):
        store.append({"kind": "kept"})
        store.commit()
        store.append({"kind": "lost"})
        assert store.discard() == 1
        assert store.read_committed()[0]["kind"] == "kept"
        reopened = ChronicleStore(tmp_path / "chronicle.jsonl")
        assert reopened.append({"kind": "next"})["seq"] == 2

    def test_a_bad_path_never_raises(self, tmp_path):
        broken = ChronicleStore(tmp_path / "missing" / "dir" / "chronicle.jsonl")
        broken.append({"kind": "x"})
        assert broken.commit() == 0 and len(broken.pending) == 1  # kept for the next boundary


# -- the stakes of a critical hit ---------------------------------------------------------------------------------------


def hit(side, *, before=20, after=0, max_hp=30, critical=True):
    return Hit(
        100,
        side,
        1 if side == "opponent" else 0,
        "Geodude",
        12,
        before,
        after,
        max_hp,
        "Mudkip",
        14,
        "Water Gun",
        critical,
    )


WILD = BattleFacts(False, False, True, "Won")
BOSS = BattleFacts(True, True, False, "Won")
TRAINER = BattleFacts(True, False, False, "Won")


class TestStakes:
    def test_our_crit_that_kills_the_areas_encounter(self):
        assert critical_hit_stakes(hit("opponent"), WILD, final_opponent_knockout=False) == (
            ch.STAKES_KILLED_ENCOUNTER,
        )

    def test_a_repeat_wild_pokemon_is_not_an_encounter(self):
        repeat = BattleFacts(False, False, False, "Won")
        assert critical_hit_stakes(hit("opponent"), repeat, final_opponent_knockout=False) == ()

    def test_our_crit_on_a_boss_is_the_win_only_on_the_last_knockout(self):
        assert critical_hit_stakes(hit("opponent"), BOSS, final_opponent_knockout=True) == (ch.STAKES_BEAT_BOSS,)
        assert critical_hit_stakes(hit("opponent"), BOSS, final_opponent_knockout=False) == (ch.STAKES_BOSS_MEMBER_KO,)

    def test_a_crit_that_kills_our_pokemon_is_an_unlucky_death_in_any_battle(self):
        for battle in (WILD, TRAINER, BOSS):
            assert critical_hit_stakes(hit("own"), battle, final_opponent_knockout=False) == (ch.STAKES_UNLUCKY_DEATH,)

    def test_a_non_lethal_crit_against_us_matters_only_in_a_boss_fight_and_only_when_big(self):
        big = hit("own", before=30, after=15, max_hp=30)  # half its HP
        small = hit("own", before=30, after=26, max_hp=30)
        low = hit("own", before=12, after=6, max_hp=30)  # left at 20%
        assert critical_hit_stakes(big, BOSS, final_opponent_knockout=False) == (ch.STAKES_BOSS_CRIT_AGAINST_US,)
        assert critical_hit_stakes(low, BOSS, final_opponent_knockout=False) == (ch.STAKES_BOSS_CRIT_AGAINST_US,)
        assert critical_hit_stakes(small, BOSS, final_opponent_knockout=False) == ()
        assert critical_hit_stakes(big, TRAINER, final_opponent_knockout=False) == ()

    def test_a_hit_that_is_not_a_critical_hit_never_counts(self):
        assert critical_hit_stakes(hit("own", critical=False), BOSS, final_opponent_knockout=False) == ()
        assert critical_hit_stakes(hit("opponent", critical=False), BOSS, final_opponent_knockout=True) == ()

    def test_our_crit_that_did_not_kill_decides_nothing(self):
        assert critical_hit_stakes(hit("opponent", after=5), WILD, final_opponent_knockout=False) == ()


# -- the recorder: party, items, badges ----------------------------------------------------------------------------------


class TestPartyAndProgress:
    def test_the_first_frame_is_a_baseline_and_records_nothing(self, store):
        rec = recorder(store)
        rec.observe(snapshot(1, [member(ALICE, "Linda", "Mudkip", 5)], items={"Potion": 3}, badges=[("Stone", False)]))
        assert store.pending == ()

    def test_a_capture_a_level_up_a_new_move_and_an_evolution(self, store):
        rec = recorder(store)
        rec.observe(snapshot(1, [member(ALICE, "Linda", "Mudkip", 5)]))
        rec.observe(
            snapshot(2, [member(ALICE, "Linda", "Mudkip", 5), member(BOB, "Wilma", "Wurmple", 3, index=1)]),
            events=[PokemonCaptured(2, BOB, (0, 31), "Wurmple")],
        )
        joined = of(store, "pokemon_joined")[0]["details"]
        assert (joined["how"], joined["nickname"], joined["species"], joined["level"]) == (
            "captured",
            "Wilma",
            "Wurmple",
            3,
        )
        rec.observe(
            snapshot(
                3,
                [
                    member(ALICE, "Linda", "Mudkip", 6, ("Tackle", "Mud-slap")),
                    member(BOB, "Wilma", "Wurmple", 3, index=1),
                ],
            )
        )
        assert of(store, "level_up")[0]["details"]["to_level"] == 6
        assert of(store, "moves_changed")[0]["details"]["learned"] == ["Mud-slap"]
        rec.observe(
            snapshot(
                4,
                [
                    member(ALICE, "Linda", "Marshtomp", 16, ("Tackle", "Mud-slap")),
                    member(BOB, "Wilma", "Wurmple", 3, index=1),
                ],
            )
        )
        assert of(store, "evolution")[0]["details"]["from_species"] == "Mudkip"

    def test_a_party_member_that_was_not_captured_joined_some_other_way(self, store):
        rec = recorder(store)
        rec.observe(snapshot(1, []))
        rec.observe(snapshot(2, [member(ALICE, "Linda", "Mudkip", 5)]))
        assert of(store, "pokemon_joined")[0]["details"]["how"] == "joined_party"

    def test_a_badge_a_story_fact_and_an_item_used_in_the_overworld(self, store):
        rec = recorder(store)
        facts = lambda **kw: SimpleNamespace(  # noqa: E731
            __dataclass_fields__={k: None for k in kw},
            **{k: SimpleNamespace(value=v) for k, v in kw.items()},
        )
        rec.observe(
            snapshot(1, items={"Potion": 3}, badges=[("Stone", False)]),
            campaign_facts=facts(rival_met=False, pokeballs_ready=False),
        )
        for frame in range(2, 2 + ch.STABLE_FRAMES):  # the change has to hold
            rec.observe(
                snapshot(frame, items={"Potion": 2}, badges=[("Stone", True)]),
                campaign_facts=facts(rival_met=True, pokeballs_ready=True),
            )
        assert of(store, "badge_earned")[0]["details"] == {"badge": "Stone", "total": 1}
        assert [e["details"]["fact"] for e in of(store, "story_milestone")] == [
            "rival_met"
        ]  # bookkeeping facts are not story
        assert of(store, "item_used")[0]["details"] == {
            "item": "Potion",
            "quantity": 1,
            "where": "overworld",
            "ball": False,
        }

    def test_a_flickering_read_is_not_a_milestone_a_badge_or_an_item_use(self, store):
        """Live run 53: 3,021 story milestones, 30 badges (none earned) and 648 item uses, all from reads that flickered."""

        rec = recorder(store)
        facts = lambda value: SimpleNamespace(  # noqa: E731
            __dataclass_fields__={"rival_met": None}, rival_met=SimpleNamespace(value=value)
        )
        rec.observe(
            snapshot(1, items={"Potion": 3, "Antidote": 2}, badges=[("Stone", False)]), campaign_facts=facts(False)
        )
        for frame in range(2, 400):  # true for a few frames, false again, over and over
            on = frame % 7 < 3
            rec.observe(
                snapshot(
                    frame,
                    items={"Potion": 0, "Antidote": 2} if on else {"Potion": 3, "Antidote": 2},
                    badges=[("Stone", on)],
                ),
                campaign_facts=facts(on),
            )
        assert store.pending == ()

    def test_a_milestone_is_recorded_once_even_if_the_fact_flips_off_and_on_again(self, store):
        rec = recorder(store)
        facts = lambda value: SimpleNamespace(  # noqa: E731
            __dataclass_fields__={"rival_met": None}, rival_met=SimpleNamespace(value=value)
        )
        rec.observe(snapshot(1), campaign_facts=facts(False))
        frame = 2
        for value in (True, False, True):
            for _ in range(ch.STABLE_FRAMES + 2):
                rec.observe(snapshot(frame), campaign_facts=facts(value))
                frame += 1
        assert [e["details"]["fact"] for e in of(store, "story_milestone")] == ["rival_met"]

    def test_a_title_screen_placeholder_is_not_a_baseline(self, store):
        """Before a save is loaded every flag reads set. That must neither be recorded nor become the baseline."""

        rec = recorder(store)
        inactive = SimpleNamespace(available=False, lifecycle=SimpleNamespace(value="fresh_start"))
        active = SimpleNamespace(available=True, lifecycle=SimpleNamespace(value="active"))
        facts = lambda value: SimpleNamespace(  # noqa: E731
            __dataclass_fields__={"rival_met": None}, rival_met=SimpleNamespace(value=value)
        )

        def snap(frame, observation, badge):
            shot = snapshot(frame, badges=[("Stone", badge)])
            shot.campaign_observation = observation
            return shot

        for frame in range(1, 60):
            rec.observe(snap(frame, inactive, True), campaign_facts=facts(True))  # all flags set at the title screen
        assert store.pending == () and rec._badges is None and rec._facts is None
        rec.observe(snap(100, active, False), campaign_facts=facts(False))  # the real baseline
        for frame in range(101, 101 + ch.STABLE_FRAMES):
            rec.observe(snap(frame, active, True), campaign_facts=facts(True))
        assert [e["kind"] for e in store.pending] == ["badge_earned", "story_milestone"]

    def test_a_garbled_inventory_read_that_empties_many_items_is_ignored(self, store):
        rec = recorder(store)
        full = {"Potion": 3, "Antidote": 2, "Super Potion": 1, "Escape Rope": 2, "Repel": 1}
        rec.observe(snapshot(1, items=full))
        for frame in range(2, 2 + ch.STABLE_FRAMES):
            rec.observe(snapshot(frame, items={}))
        assert of(store, "item_used") == []

    def test_wallys_tutorial_bag_swap_is_not_using_the_players_items(self, store):
        """Runs 121421 and 143050: Wally's tutorial saves the Items and Poké Balls pockets, empties them, puts in 1 Potion and 1 Poké Ball, and restores
        them afterwards (``DoWallyTutorialBagMenu``, pokeruby and pokeemerald alike). The chronicle recorded the difference as 'Potion 2, Antidote 4, Poké Ball
        3 used in battle': Antidotes the bag still held at the end of the run."""

        rec = recorder(store)
        real = {"Potion": 3, "Antidote": 4, "Poké Ball": 4}
        rec.observe(snapshot(1, items=real))
        for frame in range(2, 2 + 3 * ch.STABLE_FRAMES):  # the swap holds for the whole bag menu and the throw
            tutorial = snapshot(
                frame,
                own=[battler("Zigzagoon", 17, 17)],
                opponent=[battler("Ralts", 15, 15)],
                items={"Potion": 1, "Poké Ball": 1},
            )
            tutorial.battle.battle_type = ("WallyTutorial",)
            rec.observe(tutorial)
        for frame in range(200, 200 + 2 * ch.STABLE_FRAMES):  # the real pockets come back
            rec.observe(snapshot(frame, items=real))
        assert of(store, "item_used") == []
        assert rec._inventory == real

    def test_a_real_use_after_the_tutorial_is_still_recorded(self, store):
        rec = recorder(store)
        real = {"Potion": 3, "Antidote": 4}
        rec.observe(snapshot(1, items=real))
        tutorial = snapshot(
            2,
            own=[battler("Zigzagoon", 17, 17)],
            opponent=[battler("Ralts", 15, 15)],
            items={"Potion": 1, "Poké Ball": 1},
        )
        tutorial.battle.battle_type = ("WallyTutorial",)
        for frame in range(2, 2 + ch.STABLE_FRAMES):
            rec.observe(tutorial)
        for frame in range(100, 100 + ch.STABLE_FRAMES):
            rec.observe(snapshot(frame, items={"Potion": 2, "Antidote": 4}))
        assert [e["details"] for e in of(store, "item_used")] == [
            {"item": "Potion", "quantity": 1, "where": "overworld", "ball": False}
        ]

    def test_the_same_drop_in_an_ordinary_battle_is_still_an_item_use(self, store):
        rec = recorder(store)
        rec.observe(snapshot(1, items={"Potion": 3}))
        for frame in range(2, 2 + ch.STABLE_FRAMES):
            rec.observe(
                snapshot(
                    frame, own=[battler("Mudkip", 20, 40)], opponent=[battler("Geodude", 30, 30)], items={"Potion": 1}
                )
            )
        assert [e["details"]["quantity"] for e in of(store, "item_used")] == [2]

    def test_shopping_is_not_using(self, store):
        rec = recorder(store)
        rec.observe(snapshot(1, items={"Potion": 3}, map_name="PETALBURG_CITY_MART"))
        rec.observe(snapshot(2, items={"Potion": 1}, map_name="PETALBURG_CITY_MART"))
        assert of(store, "item_used") == []

    def test_an_emulator_rewind_resets_the_baseline_instead_of_inventing_changes(self, store):
        rec = recorder(store)
        rec.observe(snapshot(500, [member(ALICE, "Linda", "Mudkip", 9)]))
        rec.observe(snapshot(10, [member(ALICE, "Linda", "Mudkip", 5)]))  # frame went backwards: a reload
        rec.observe(snapshot(11, [member(ALICE, "Linda", "Mudkip", 5)]))
        assert store.pending == ()

    def test_run_boundaries_are_recorded(self, store):
        rec = recorder(store)
        rec.observe(snapshot(1, [member(ALICE, "Linda", "Mudkip", 5)]), events=[NuzlockeStarted(1)])
        rec.observe(snapshot(2), events=[WhiteoutOccurred(2, True), RunFailed(2, "whiteout")])
        assert kinds(store) == ["run_started", "whiteout", "run_failed"]
        assert of(store, "run_started")[0]["details"]["party"][0]["species"] == "Mudkip"

    def test_garbage_never_raises(self, store):
        rec = recorder(store)
        rec.observe(SimpleNamespace(frame=1), events=[object()], rules_state=object(), campaign_facts=object())
        rec.observe(None)


# -- battles ----------------------------------------------------------------------------------------------------------


def fight(rec, trainer, *, eligible, our_hits, outcome="Won", is_trainer=True, species=("Geodude",)):
    """Play one battle. ``our_hits`` is a list of (frame, own_hp, opp_hp, probe reading)."""

    mine = member(ALICE, "Linda", "Mudkip", 14)
    rec.observe(
        snapshot(100, [mine], own=[battler("Mudkip", 40, 40)], opponent=[battler("Geodude", 30, 30)]),
        events=[started(100, trainer=is_trainer, eligible=eligible, species=species)],
    )
    for frame, own_hp, opp_hp, reading in our_hits:
        rec._battle_probe.reading = reading
        rec.observe(
            snapshot(frame, [mine], own=[battler("Mudkip", own_hp, 40)], opponent=[battler("Geodude", opp_hp, 30)])
        )
    rec.observe(snapshot(400, [mine]), events=[ended(400, outcome, trainer=is_trainer)])


CRIT_BY_US = {"critical": True, "attacker": 0, "target": 1, "move": "Water Gun", "levels": {0: 14, 1: 12}}
CRIT_BY_THEM = {"critical": True, "attacker": 1, "target": 0, "move": "Rock Throw", "levels": {0: 14, 1: 12}}
PLAIN_BY_US = {"critical": False, "attacker": 0, "target": 1, "move": "Water Gun", "levels": {0: 14, 1: 12}}


class TestBattles:
    def test_beating_a_boss_with_a_crit_is_recorded_with_the_boss_and_the_crit(self, store):
        rec = recorder(store, trainer=ROXANNE, probe=Probe())
        fight(rec, ROXANNE, eligible=False, our_hits=[(200, 40, 18, PLAIN_BY_US), (300, 40, 0, CRIT_BY_US)])
        crit = of(store, "critical_hit")[0]["details"]
        assert crit["stakes"] == [ch.STAKES_BEAT_BOSS] and crit["by"] == "us" and crit["move"] == "Water Gun"
        assert crit["trainer"] == "ROXANNE" and crit["trainer_class"] == "Gym Leader" and crit["attacker"] == "Mudkip"
        assert of(store, "critical_hit")[0]["frame"] == 300  # stamped with the hit, not the battle's end
        defeated = of(store, "trainer_defeated")[0]["details"]
        assert defeated["trainer"] == "ROXANNE" and defeated["boss"] is True and defeated["our_knockouts"] == 1

    def test_an_unlucky_death_names_the_killer_the_move_and_the_crit(self, store):
        rec = recorder(store, trainer=JOHNSON, probe=Probe())
        mine = member(ALICE, "Linda", "Mudkip", 14)
        rec.observe(
            snapshot(100, [mine], own=[battler("Mudkip", 12, 40)], opponent=[battler("Geodude", 30, 30)]),
            events=[started(100, trainer=True)],
        )
        rec._battle_probe.reading = CRIT_BY_THEM
        rec.observe(
            snapshot(150, [mine], own=[battler("Mudkip", 0, 40)], opponent=[battler("Geodude", 30, 30)]),
            events=[PokemonFainted(150, 0, "Mudkip", "Linda", 1, "battle", ALICE)],
        )
        rec.observe(snapshot(400, [mine]), events=[ended(400, "Lost", trainer=True)])
        death = of(store, "pokemon_fainted")[0]["details"]
        assert (death["nickname"], death["killed_by"], death["move"], death["critical"]) == (
            "Linda",
            "Geodude",
            "Rock Throw",
            True,
        )
        assert of(store, "critical_hit")[0]["details"]["stakes"] == [ch.STAKES_UNLUCKY_DEATH]
        assert (
            of(store, "trainer_defeated") == [] and of(store, "trainer_battle_ended")[0]["details"]["outcome"] == "Lost"
        )

    def test_killing_the_areas_encounter_with_a_crit_and_the_burned_encounter_itself(self, store):
        rec = recorder(store, probe=Probe())
        before = SimpleNamespace(encounters=(LocationEncounter((0, 31), "pending", None, 90, True, "Geodude"),))
        after = SimpleNamespace(encounters=(LocationEncounter((0, 31), "fainted", None, 90, True, "Geodude"),))
        rec.observe(snapshot(99, [member(ALICE, "Linda", "Mudkip", 14)]), rules_state=before)
        mine = member(ALICE, "Linda", "Mudkip", 14)
        rec.observe(
            snapshot(100, [mine], own=[battler("Mudkip", 40, 40)], opponent=[battler("Geodude", 30, 30)]),
            events=[started(100, eligible=True, species=("Geodude",))],
            rules_state=before,
        )
        rec._battle_probe.reading = CRIT_BY_US
        rec.observe(
            snapshot(200, [mine], own=[battler("Mudkip", 40, 40)], opponent=[battler("Geodude", 0, 30)]),
            rules_state=before,
        )
        rec.observe(snapshot(400, [mine]), events=[ended(400, "Won")], rules_state=after)
        assert of(store, "critical_hit")[0]["details"]["stakes"] == [ch.STAKES_KILLED_ENCOUNTER]
        burned = of(store, "encounter_burned")[0]["details"]
        assert burned["species"] == "Geodude" and burned["area"] == [0, 31] and burned["status"] == "fainted"
        assert (
            burned["battle_outcome"] == "Won"
            and burned["last_hit"]["critical"] is True
            and burned["last_hit"]["attacker"] == "Mudkip"
        )

    def test_an_encounter_that_got_away_is_burned_too(self, store):
        rec = recorder(store, probe=Probe())
        before = SimpleNamespace(encounters=(LocationEncounter((0, 31), "pending", None, 90, True, "Whismur"),))
        after = SimpleNamespace(
            encounters=(LocationEncounter((0, 31), "lost_without_capture", None, 90, True, "Whismur"),)
        )
        rec.observe(snapshot(99, [member(ALICE, "Linda", "Mudkip", 14)]), rules_state=before)
        rec.observe(
            snapshot(400, [member(ALICE, "Linda", "Mudkip", 14)]), events=[ended(400, "RanAway")], rules_state=after
        )
        burned = of(store, "encounter_burned")[0]["details"]
        assert burned["status"] == "lost_without_capture" and burned["species"] == "Whismur"

    def test_a_capture_is_not_a_burn(self, store):
        rec = recorder(store, probe=Probe())
        before = SimpleNamespace(encounters=(LocationEncounter((0, 31), "pending", None, 90, True, "Whismur"),))
        after = SimpleNamespace(encounters=(LocationEncounter((0, 31), "captured", ALICE, 90, True, "Whismur"),))
        rec.observe(snapshot(99, []), rules_state=before)
        rec.observe(snapshot(400, []), rules_state=after)
        assert of(store, "encounter_burned") == []

    def test_an_ordinary_crit_in_an_ordinary_fight_is_not_recorded(self, store):
        rec = recorder(store, trainer=JOHNSON, probe=Probe())
        fight(rec, JOHNSON, eligible=False, our_hits=[(200, 40, 10, CRIT_BY_US), (300, 40, 0, PLAIN_BY_US)])
        assert of(store, "critical_hit") == []
        assert of(store, "trainer_defeated")[0]["details"]["boss"] is False

    def test_items_used_in_a_trainer_fight_are_listed_on_its_entry(self, store):
        rec = recorder(store, trainer=JOHNSON, probe=Probe())
        mine = member(ALICE, "Linda", "Mudkip", 14)
        rec.observe(snapshot(99, [mine], items={"Potion": 2}))
        rec.observe(
            snapshot(
                100, [mine], own=[battler("Mudkip", 40, 40)], opponent=[battler("Geodude", 30, 30)], items={"Potion": 2}
            ),
            events=[started(100, trainer=True)],
        )
        for frame in range(200, 200 + ch.STABLE_FRAMES):
            rec.observe(
                snapshot(
                    frame,
                    [mine],
                    own=[battler("Mudkip", 40, 40)],
                    opponent=[battler("Geodude", 30, 30)],
                    items={"Potion": 1},
                )
            )
        rec.observe(snapshot(400, [mine], items={"Potion": 1}), events=[ended(400, "Won", trainer=True)])
        assert of(store, "item_used")[0]["details"]["where"] == "battle"
        assert of(store, "trainer_defeated")[0]["details"]["items_used"] == [{"item": "Potion", "quantity": 1}]

    def test_level_ups_after_a_battle_say_which_battle(self, store):
        rec = recorder(store, trainer=JOHNSON, probe=Probe())
        fight(rec, JOHNSON, eligible=False, our_hits=[(300, 40, 0, PLAIN_BY_US)])
        rec.observe(snapshot(410, [member(ALICE, "Linda", "Mudkip", 15)]))
        context = of(store, "level_up")[0]["details"]["after_battle"]
        assert context["trainer"] == "JOHNSON" and context["outcome"] == "Won"

    def test_a_level_up_during_a_battle_names_that_battle_not_an_older_one(self, store):
        """Live run 105702: Jennifer levelled up while a wild Poochyena fight was still on screen; the only summary was a fight too old to attach."""

        rec = recorder(store, trainer=JOHNSON, probe=Probe())
        fight(rec, JOHNSON, eligible=False, our_hits=[(300, 40, 0, PLAIN_BY_US)])
        rec.observe(snapshot(5000, [member(ALICE, "Linda", "Mudkip", 14)]))
        rec.observe(
            snapshot(5100, [member(ALICE, "Linda", "Mudkip", 14)]), events=[started(5100, species=("Poochyena",))]
        )
        rec.observe(snapshot(5200, [member(ALICE, "Linda", "Mudkip", 15)]))  # the experience arrives before BattleEnded
        context = of(store, "level_up")[0]["details"]["after_battle"]
        assert context == {"trainer": None, "opponent_species": ["Poochyena"], "outcome": "in_progress"}


# -- the runtime hooks ------------------------------------------------------------------------------------------------


class TestKnockoutCount:
    def test_a_trainer_cannot_lose_more_pokemon_than_it_has(self, store):
        """Live run 53 recorded four knockouts for Tommy's two Geodudes (a flickering HP read repeats a knockout)."""

        tommy = {
            "name": "TOMMY",
            "class_id": 1,
            "class_name": None,
            "is_boss": False,
            "roster": [{"species": "Geodude", "level": 8}] * 2,
        }
        rec = recorder(store, trainer=tommy, probe=Probe())
        hits = [
            (200, 40, 0, PLAIN_BY_US),
            (210, 40, 30, PLAIN_BY_US),
            (220, 40, 0, PLAIN_BY_US),
            (230, 40, 30, PLAIN_BY_US),
            (240, 40, 0, PLAIN_BY_US),
        ]
        fight(rec, tommy, eligible=False, our_hits=hits)
        assert of(store, "trainer_defeated")[0]["details"]["our_knockouts"] == 2


class TestRuntimeHooks:
    def _runtime(self):
        from modules.nuzlocke.runtime import NuzlockeRuntime

        return NuzlockeRuntime(snapshot_provider=lambda: None)

    def test_observers_are_told_to_commit_and_a_failing_one_does_not_matter(self):
        runtime = self._runtime()
        calls = []

        class Good:
            def commit(self, boundary):
                calls.append(("commit", boundary))

            def discard(self):
                calls.append("discard")

        class Bad:
            def commit(self, boundary):
                raise RuntimeError("boom")

        runtime.add_frame_observer(Bad())
        runtime.add_frame_observer(Good())
        runtime.commit_pending_events("save")
        runtime._notify_observers("discard")
        assert calls == [("commit", "save"), "discard"]


# -- the battle report: who hurt whom ----------------------------------------------------------------------------------------


def bt(species, hp, max_hp, *, index=0, identity=None, status="none"):
    return SimpleNamespace(
        species=species, current_hp=hp, max_hp=max_hp, party_index=index, identity=identity, status=status
    )


def reading(attacker, target, move, *, critical=False, temporary=None):
    return {
        "critical": critical,
        "attacker": attacker,
        "target": target,
        "move": move,
        "levels": {0: 14, 1: 12},
        "temporary": temporary or {},
    }


class TestBattleReport:
    def play(self, store):
        """A won trainer battle: Linda (Mudkip) beats the first Geodude, Bob (Torchic) burns the second; a Rock Throw hits Linda; Linda gets confused."""

        rec = recorder(store, trainer=JOHNSON, probe=Probe())
        linda = member(ALICE, "Linda", "Mudkip", 14, index=0)
        bob = member(BOB, "Bob", "Torchic", 13, index=1)
        party = [linda, bob]

        def frame(n, own, opp, probe=None, events=()):
            rec._battle_probe.reading = probe
            rec.observe(snapshot(n, party, own=[own], opponent=[opp]), events=list(events))

        frame(
            100,
            bt("Mudkip", 40, 40, identity=ALICE),
            bt("Geodude", 30, 30, index=0),
            events=[started(100, trainer=True)],
        )
        frame(200, bt("Mudkip", 40, 40, identity=ALICE), bt("Geodude", 18, 30, index=0), reading(0, 1, "Water Gun"))
        frame(
            300,
            bt("Mudkip", 40, 40, identity=ALICE),
            bt("Geodude", 0, 30, index=0),
            reading(0, 1, "Water Gun", critical=True),
        )
        frame(350, bt("Mudkip", 40, 40, identity=ALICE), bt("Geodude", 30, 30, index=1))
        frame(
            400,
            bt("Mudkip", 28, 40, identity=ALICE),
            bt("Geodude", 30, 30, index=1),
            reading(1, 0, "Rock Throw", temporary={0: []}),
        )
        frame(450, bt("Torchic", 36, 36, index=1, identity=BOB), bt("Geodude", 30, 30, index=1))
        frame(500, bt("Torchic", 36, 36, index=1, identity=BOB), bt("Geodude", 21, 30, index=1), reading(0, 1, "Ember"))
        frame(
            520,
            bt("Torchic", 36, 36, index=1, identity=BOB),
            bt("Geodude", 21, 30, index=1, status="burned"),
            reading(0, 1, "Ember"),
        )
        frame(
            540,
            bt("Torchic", 36, 36, index=1, identity=BOB),
            bt("Geodude", 18, 30, index=1, status="burned"),
            reading(1, 1, "Ember"),
        )  # burn tick: 30 // 8 = 3
        frame(
            560,
            bt("Torchic", 36, 36, index=1, identity=BOB),
            bt("Geodude", 18, 30, index=1, status="burned"),
            reading(1, 0, "Confuse Ray", temporary={0: ["Confused"]}),
        )
        frame(
            580,
            bt("Torchic", 36, 36, index=1, identity=BOB),
            bt("Geodude", 0, 30, index=1, status="burned"),
            reading(0, 1, "Ember"),
        )
        rec.observe(snapshot(600, party), events=[ended(600, "Won", trainer=True)])
        return of(store, "trainer_defeated")[0]["details"]["battle_report"]

    def test_damage_is_tallied_per_member_and_per_opponent_with_same_species_kept_apart(self, store):
        report = self.play(store)
        linda, bob = report["damage_dealt"]
        assert (linda["nickname"], linda["species"], linda["total"]) == ("Linda", "Mudkip", 30)
        assert (
            len(linda["targets"]) == 1
            and linda["targets"][0]["damage"] == 30
            and linda["targets"][0]["fainted"] is True
        )
        assert (bob["nickname"], bob["total"]) == (
            "Bob",
            9 + 18,
        )  # the second Geodude: Ember 9, then the finishing hit (18 left after the burn tick)
        assert len(bob["targets"]) == 1 and bob["targets"][0]["species"] == "Geodude" and bob["targets"][0]["hits"] == 2

    def test_the_heaviest_hit_and_the_moves_used_on_each_side(self, store):
        report = self.play(store)
        assert report["heaviest_hit"]["dealt"] == {
            "attacker": "Mudkip",
            "nickname": "Linda",
            "move": "Water Gun",
            "damage": 18,
            "critical": True,
            "target": "Geodude",
        }
        assert (
            report["heaviest_hit"]["taken"]["move"] == "Rock Throw" and report["heaviest_hit"]["taken"]["damage"] == 12
        )
        dealt_moves = {entry["move"]: entry for entry in report["moves"]["dealt"]}
        assert (
            dealt_moves["Water Gun"]["total"] == 30
            and dealt_moves["Water Gun"]["hits"] == 2
            and dealt_moves["Ember"]["max"] == 18
        )
        assert [entry["move"] for entry in report["moves"]["dealt"]][0] == "Water Gun"  # heaviest single hit first
        assert report["damage_taken"][0]["species"] == "Geodude" and report["damage_taken"][0]["total"] == 12

    def test_a_burn_tick_is_not_given_to_the_last_attacker(self, store):
        report = self.play(store)
        residual = [item for item in report["residual_damage"] if item["kind"] == "status_tick"]
        assert residual == [{"side": "theirs", "kind": "status_tick", "damage": 3, "events": 1}]
        # Bob's total has no 3 in it: 9 (Ember) + 18 (the finish), not 30.
        assert report["damage_dealt"][1]["total"] == 27

    def test_status_effects_started_and_ended_are_listed_with_what_the_rom_blamed(self, store):
        report = self.play(store)
        effects = [
            (e["side"], e["species"], e["status"], e["change"], (e["by"] or {}).get("move"))
            for e in report["status_effects"]
        ]
        assert ("theirs", "Geodude", "burned", "inflicted", "Ember") in effects
        assert ("ours", "Torchic", "Confused", "started", "Confuse Ray") in effects  # Bob had switched in by then

    def test_a_lost_trainer_battle_carries_the_report_too(self, store):
        rec = recorder(store, trainer=JOHNSON, probe=Probe())
        mine = member(ALICE, "Linda", "Mudkip", 14)
        rec.observe(
            snapshot(100, [mine], own=[bt("Mudkip", 40, 40, identity=ALICE)], opponent=[bt("Geodude", 30, 30)]),
            events=[started(100, trainer=True)],
        )
        rec._battle_probe.reading = reading(1, 0, "Rock Throw")
        rec.observe(snapshot(200, [mine], own=[bt("Mudkip", 25, 40, identity=ALICE)], opponent=[bt("Geodude", 30, 30)]))
        rec.observe(snapshot(400, [mine]), events=[ended(400, "Lost", trainer=True)])
        report = of(store, "trainer_battle_ended")[0]["details"]["battle_report"]
        assert report["damage_taken"][0]["total"] == 15 and report["damage_dealt"] == []

    def test_a_wild_battle_has_no_report_and_old_style_probes_still_work(self, store):
        rec = recorder(store, probe=Probe())
        fight(rec, None, eligible=False, our_hits=[(200, 40, 10, PLAIN_BY_US)], is_trainer=False)
        assert of(store, "trainer_defeated") == [] and of(store, "trainer_battle_ended") == []


def _hit(side, damage, *, attacker="Mudkip", move="Tackle", max_hp=30, target="Geodude", **extra):
    return Hit(
        frame=1,
        target_side=side,
        target_slot=1 if side == "opponent" else 0,
        target_species=target,
        target_level=10,
        hp_before=max_hp,
        hp_after=max_hp - damage,
        max_hp=max_hp,
        attacker_species=attacker,
        attacker_level=10,
        move=move,
        **extra,
    )


class TestBattleReportPure:
    def test_status_tick_sizes(self):
        from modules.nuzlocke.battle_report import status_tick_matches

        assert (
            status_tick_matches("burned", 30, 3)
            and status_tick_matches("poisoned", 8, 1)
            and not status_tick_matches("burned", 30, 4)
        )
        assert status_tick_matches("badly poisoned", 32, 6) and not status_tick_matches("asleep", 30, 3)
        assert status_tick_matches("poisoned", 40, 2, fainted=True)  # a knockout deals less than the full tick

    def test_damage_above_a_targets_hp_is_flagged_instead_of_believed(self):
        from modules.nuzlocke.battle_report import build_battle_report

        hits = [_hit("opponent", 20, attacker_slot=0, attacker_side="own") for _ in range(3)]
        report = build_battle_report(hits)
        target = report["damage_dealt"][0]["targets"][0]
        assert target["damage"] == 60 and target["max_hp"] == 30 and target["over_hp"] is True

    def test_the_report_is_stable_and_serialisable(self):
        import json

        from modules.nuzlocke.battle_report import build_battle_report

        hits = [
            _hit("opponent", 5, attacker_slot=0, attacker_side="own"),
            _hit(
                "own",
                7,
                attacker="Geodude",
                move="Rock Throw",
                target="Mudkip",
                attacker_slot=1,
                attacker_side="opponent",
            ),
        ]
        first, second = build_battle_report(hits), build_battle_report(list(hits))
        assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
