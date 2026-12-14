"""Captures that go to a box, Wally's tutorial, who fled and why, wild faints, and trainer class labels (queued from the first three storyboards)."""

from types import SimpleNamespace
from unittest.mock import patch

from modules import battle_plan_log
from modules.nuzlocke import chronicle_live
from modules.nuzlocke.identity import PokemonIdentity
from modules.nuzlocke.events import (
    BattleStarted,
    PokemonCaptured,
    PokemonFainted,
    PokemonStorageLocation,
    StorageChanged,
    WhiteoutOccurred,
)
from tests.test_chronicle import (
    ALICE,
    BOB,
    battler,
    ended,
    member,
    of,
    recorder,
    snapshot,
    started,
    store,
)  # noqa: F401  (store is a fixture)


def tutorial_started(frame):
    return BattleStarted(
        frame,
        ("IsMaster", "WallyTutorial"),
        False,
        True,
        False,
        location=(0, 17),
        encounter_eligible=False,
        opponent_species=("Ralts",),
    )


class TestCaptures:
    def test_a_capture_that_goes_to_a_box_is_recorded(self, store):
        rec = recorder(store)
        mine = member(ALICE, "Linda", "Mudkip", 14)
        rec.observe(snapshot(100, [mine]))
        rec.observe(
            snapshot(110, [mine], own=[battler("Mudkip", 40, 40)], opponent=[battler("Nincada", 20, 20)]),
            events=[started(110, species=("Nincada",))],
        )
        rec.observe(
            snapshot(300, [mine]),
            events=[
                StorageChanged(
                    290, (PokemonStorageLocation(BOB, 0, 0),), ()
                ),  # stored before the capture event arrives (live run 105702)
                PokemonCaptured(300, BOB, (0, 31), "Nincada"),
                ended(300, "Caught"),
            ],
        )
        captured = of(store, "pokemon_captured")
        assert len(captured) == 1
        assert captured[0]["details"]["species"] == "Nincada" and captured[0]["details"]["destination"] == "box"
        assert captured[0]["details"]["box"] == 0 and captured[0]["details"]["slot"] == 0

    def test_a_capture_that_joins_the_party_says_so_and_still_has_its_join_entry(self, store):
        rec = recorder(store)
        mine = member(ALICE, "Linda", "Mudkip", 14)
        rec.observe(snapshot(100, [mine]))
        rec.observe(
            snapshot(110, [mine], own=[battler("Mudkip", 40, 40)], opponent=[battler("Wurmple", 20, 20)]),
            events=[started(110, species=("Wurmple",))],
        )
        rec.observe(snapshot(300, [mine]), events=[PokemonCaptured(300, BOB, (0, 16), "Wurmple"), ended(300, "Caught")])
        rec.observe(snapshot(310, [mine, member(BOB, "Edward", "Wurmple", 3, index=1)]))
        details = of(store, "pokemon_captured")[0]["details"]
        assert details["destination"] == "party" and details["nickname"] == "Edward"
        assert of(store, "pokemon_joined")[0]["details"]["how"] == "captured"

    def test_a_capture_whose_destination_is_never_seen_is_recorded_as_unknown_after_a_minute(self, store):
        rec = recorder(store)
        mine = member(ALICE, "Linda", "Mudkip", 14)
        rec.observe(snapshot(100, [mine]))
        rec.observe(
            snapshot(110, [mine], own=[battler("Mudkip", 40, 40)], opponent=[battler("Wurmple", 20, 20)]),
            events=[started(110)],
        )
        rec.observe(snapshot(300, [mine]), events=[PokemonCaptured(300, BOB, (0, 16), "Wurmple"), ended(300, "Caught")])
        assert of(store, "pokemon_captured") == []
        rec.observe(snapshot(300 + 3601, [mine]))
        assert of(store, "pokemon_captured")[0]["details"]["destination"] == "unknown"

    def test_wallys_tutorial_catch_is_not_a_capture(self, store):
        rec = recorder(store)
        mine = member(ALICE, "Linda", "Mudkip", 14)
        rec.observe(snapshot(100, [mine]))
        rec.observe(snapshot(110, [mine]), events=[tutorial_started(110)])
        rec.observe(snapshot(300, [mine]), events=[PokemonCaptured(300, BOB, (0, 17), "Ralts"), ended(300, "Caught")])
        rec.observe(snapshot(4000, [mine]))
        assert of(store, "pokemon_captured") == []


class TestPartySwap:
    def test_a_party_replaced_wholesale_and_handed_back_makes_no_entries(self, store):
        """Wally's tutorial lends a Zigzagoon and returns the party: the lent Pokémon did not join and the player's own did not re-join."""

        rec = recorder(store)
        mine = member(ALICE, "Richard", "Treecko", 7)
        lent = member(BOB, "ZIGZAGOON", "Zigzagoon", 7)
        rec.observe(snapshot(100, [mine]))
        rec.observe(snapshot(200, [lent]))
        rec.observe(snapshot(300, [lent]))
        rec.observe(snapshot(400, [member(ALICE, "Richard", "Treecko", 7)]))
        assert of(store, "pokemon_joined") == []
        assert of(store, "level_up") == []

    def test_an_empty_party_between_the_swap_steps_does_not_hide_it(self, store):
        """Run 44: the script clears the party before it adds the lent Pokémon, so one snapshot shows no party at all. That must not become the
        "previous" party, or the lent Pokémon (and later the player's own) is logged as a join."""

        rec = recorder(store)
        mine = member(ALICE, "Richard", "Treecko", 7)
        lent = member(BOB, "ZIGZAGOON", "Zigzagoon", 7)
        rec.observe(snapshot(100, [mine]))
        rec.observe(snapshot(150, []))
        rec.observe(snapshot(200, [lent]))
        rec.observe(snapshot(250, [member(BOB, "ZIGZAGOON", "Zigzagoon", 7, moves=("Tackle",))]))
        rec.observe(snapshot(300, []))
        rec.observe(snapshot(400, [member(ALICE, "Richard", "Treecko", 7)]))
        assert of(store, "pokemon_joined") == []
        assert of(store, "moves_changed") == []

    def test_a_party_swap_inside_a_tutorial_battle_is_not_the_players(self, store):
        """Run 47: the game lends the Zigzagoon while the tutorial battle starts, with part of the real party still present for a snapshot, so the
        overlap test alone calls it a join."""

        rec = recorder(store)
        mine = member(ALICE, "Richard", "Treecko", 7)
        other = member(PokemonIdentity(3, 10, 20), "Linda", "Zigzagoon", 4)
        lent = member(BOB, "ZIGZAGOON", "Zigzagoon", 7)
        rec.observe(snapshot(100, [mine, other]))
        rec.observe(snapshot(200, [lent, other]), events=[tutorial_started(200)])
        rec.observe(snapshot(210, [lent]))
        rec.observe(snapshot(400, [mine, other]), events=[ended(400, "Caught")])
        assert of(store, "pokemon_joined") == []
        assert of(store, "moves_changed") == []

    def test_a_lent_pokemon_built_over_several_frames_is_taken_back(self, store):
        """Run 48 (Ruby): the lent Zigzagoon appears at level 0 with no moves next to the player's party, gets its level and moves over the next frames, and only
        then does the real party vanish. Everything recorded for it is retracted, and the real party coming back is not a join.
        """

        rec = recorder(store)
        mine = member(ALICE, "Richard", "Treecko", 7)
        other = member(PokemonIdentity(3, 10, 20), "Linda", "Zigzagoon", 4)
        rec.observe(snapshot(100, [mine, other]))
        rec.observe(snapshot(200, [mine, other, member(BOB, "ZIGZAGOON", "Zigzagoon", 0)]))
        rec.observe(snapshot(201, [mine, other, member(BOB, "ZIGZAGOON", "Zigzagoon", 7)]))
        rec.observe(snapshot(300, [member(BOB, "ZIGZAGOON", "Zigzagoon", 7)]))
        rec.observe(snapshot(900, [mine, other]))
        assert of(store, "pokemon_joined") == []
        assert of(store, "level_up") == []
        assert of(store, "moves_changed") == []
        assert [entry["seq"] for entry in store.pending] == list(range(1, len(store.pending) + 1))

    def test_the_party_changes_before_a_tutorial_battle_are_taken_back(self, store):
        """Run 49 (Emerald): the lent Zigzagoon is in the party, with its moves rewritten two frames later, before the tutorial battle is announced.
        The player's whole party never leaves the snapshot in that time, so only the battle's own announcement can say it was not theirs.
        """

        rec = recorder(store)
        mine = member(ALICE, "Richard", "Treecko", 7)
        other = member(PokemonIdentity(3, 10, 20), "Linda", "Zigzagoon", 4)
        rec.observe(snapshot(100, [mine, other]))
        rec.observe(snapshot(200, [mine, other, member(BOB, "ZIGZAGOON", "Zigzagoon", 7)]))
        rec.observe(snapshot(202, [mine, other, member(BOB, "ZIGZAGOON", "Zigzagoon", 7, moves=("Tackle",))]))
        rec.observe(
            snapshot(260, [member(BOB, "ZIGZAGOON", "Zigzagoon", 7, moves=("Tackle",))]), events=[tutorial_started(260)]
        )
        rec.observe(snapshot(900, [mine, other]), events=[ended(900, "Caught")])
        assert of(store, "pokemon_joined") == []
        assert of(store, "moves_changed") == []
        assert [entry["seq"] for entry in store.pending] == list(range(1, len(store.pending) + 1))

    def test_a_tutorial_battle_seen_only_in_the_snapshot_still_takes_the_changes_back(self, store):
        """Ruby run 50: no ``BattleStarted`` event arrives for the scripted battle (its opponent never has a complete identity), but the snapshot's own
        battle type says it is the tutorial."""

        rec = recorder(store)
        mine = member(ALICE, "Richard", "Treecko", 7)
        other = member(PokemonIdentity(3, 10, 20), "Linda", "Zigzagoon", 4)
        lent = member(BOB, "ZIGZAGOON", "Zigzagoon", 7)
        rec.observe(snapshot(100, [mine, other]))
        rec.observe(snapshot(200, [mine, other, member(BOB, "ZIGZAGOON", "Zigzagoon", 0, moves=())]))
        rec.observe(snapshot(201, [mine, other, lent]))
        in_battle = snapshot(
            260, [mine, other, lent], own=[battler("Zigzagoon", 20, 20)], opponent=[battler("Ralts", 15, 15)]
        )
        in_battle.battle.battle_type = ("IsMaster", "WallyTutorial")
        rec.observe(in_battle)
        rec.observe(snapshot(900, [mine, other]))
        assert of(store, "pokemon_joined") == []
        assert of(store, "level_up") == []
        assert of(store, "moves_changed") == []

    def test_the_lent_join_is_found_however_long_before_the_battle_it_was_written(self, store):
        """Sapphire run 51: the join was written seconds before the battle was seen (its level and moves later, inside any short window)."""

        rec = recorder(store)
        mine = member(ALICE, "Richard", "Treecko", 7)
        lent = member(BOB, "ZIGZAGOON", "Zigzagoon", 7)
        rec.observe(snapshot(100, [mine]))
        rec.observe(snapshot(1000, [mine, lent]))
        in_battle = snapshot(4000, [lent], own=[battler("Zigzagoon", 20, 20)], opponent=[battler("Ralts", 15, 15)])
        in_battle.battle.battle_type = ("IsMaster", "WallyTutorial")
        rec.observe(in_battle)
        rec.observe(snapshot(5000, [mine]))
        assert of(store, "pokemon_joined") == []
        assert [entry["seq"] for entry in store.pending] == list(range(1, len(store.pending) + 1))

    def test_progress_after_the_party_is_back_is_still_recorded(self, store):
        rec = recorder(store)
        rec.observe(snapshot(100, [member(ALICE, "Richard", "Treecko", 7)]))
        rec.observe(snapshot(200, [member(BOB, "ZIGZAGOON", "Zigzagoon", 7)]))
        rec.observe(snapshot(400, [member(ALICE, "Richard", "Treecko", 8)]))
        assert of(store, "level_up")[0]["details"]["to_level"] == 8


class TestFlights:
    def setup_method(self):
        battle_plan_log.clear()

    def run_battle(self, store, outcome, *, trainer=False, flee=None):
        rec = recorder(store)
        mine = member(ALICE, "Linda", "Mudkip", 14)
        rec.observe(snapshot(100, [mine]))
        rec.observe(
            snapshot(110, [mine], own=[battler("Mudkip", 40, 40)], opponent=[battler("Seedot", 18, 18)]),
            events=[started(110, trainer=trainer, species=("Seedot",))],
        )
        if flee is not None:
            battle_plan_log.note_flee(
                *flee
            )  # the planner decides to run during the battle, after the chronicle opened it
        rec.observe(snapshot(300, [mine]), events=[ended(300, outcome, trainer=trainer)])
        return rec

    def test_the_player_running_is_recorded_as_the_player_with_the_reason(self, store):
        self.run_battle(
            store,
            "RanAway",
            flee=("safety", "capture planner: no plan keeps the active Pokemon within the faint bound"),
        )
        fled = of(store, "battle_fled")[0]["details"]
        assert fled["fled_by"] == "player" and fled["reason"] == "safety" and "faint bound" in fled["detail"]
        assert fled["opponent_species"] == ["Seedot"]

    def test_the_wild_pokemon_fleeing_is_recorded_as_the_wild_pokemon(self, store):
        self.run_battle(store, "OpponentFled")
        fled = of(store, "battle_fled")[0]["details"]
        assert fled["fled_by"] == "wild" and fled["reason"] is None

    def test_a_flight_with_no_recorded_decision_says_so_instead_of_guessing(self, store):
        self.run_battle(store, "RanAway")
        assert of(store, "battle_fled")[0]["details"]["reason"] is None

    def test_a_trainer_battle_has_no_flight_entry_and_a_win_has_none(self, store):
        self.run_battle(store, "Won")
        assert of(store, "battle_fled") == []

    def test_a_burned_encounter_carries_who_fled_and_why(self, store):
        from types import SimpleNamespace as NS

        rec = self.run_battle(store, "RanAway", flee=("no_balls", "out of balls"))
        after = NS(encounters=(NS(location=(0, 17), status="lost_without_capture", species="Seedot", eligible=True),))
        rec._encounters = {(0, 17): "pending"}
        rec.observe(snapshot(400, [member(ALICE, "Linda", "Mudkip", 14)]), rules_state=after)
        burned = of(store, "encounter_burned")[0]["details"]
        assert burned["fled_by"] == "player" and burned["flee_reason"] == "no_balls"


class TestWildFaints:
    def faint(self, name="Omar"):
        return PokemonFainted(300, 0, "Shroomish", name, 1, "battle", ALICE)

    def test_a_wild_battle_faint_is_recorded_as_wild(self, store):
        rec = recorder(store)
        mine = member(ALICE, "Omar", "Shroomish", 9)
        rec.observe(snapshot(100, [mine]))
        rec.observe(
            snapshot(110, [mine], own=[battler("Shroomish", 17, 31)], opponent=[battler("Taillow", 13, 21)]),
            events=[started(110, species=("Taillow",))],
        )
        rec.observe(
            snapshot(300, [mine], own=[battler("Shroomish", 0, 31)], opponent=[battler("Taillow", 13, 21)]),
            events=[self.faint()],
        )
        death = of(store, "pokemon_fainted")[0]["details"]
        assert death["wild"] is True and death["nickname"] == "Omar"

    def test_a_faint_in_the_same_frame_as_the_battles_end_is_still_wild(self, store):
        rec = recorder(store)
        mine = member(ALICE, "Omar", "Shroomish", 9)
        rec.observe(snapshot(100, [mine]))
        rec.observe(
            snapshot(110, [mine], own=[battler("Shroomish", 17, 31)], opponent=[battler("Taillow", 13, 21)]),
            events=[started(110, species=("Taillow",))],
        )
        rec.observe(snapshot(300, [mine]), events=[ended(300, "Lost"), self.faint()])  # the end is processed first
        assert of(store, "pokemon_fainted")[0]["details"]["wild"] is True

    def test_a_faint_that_ends_in_a_whiteout_is_recorded_with_the_whiteout(self, store):
        rec = recorder(store)
        mine = member(ALICE, "Omar", "Shroomish", 9)
        rec.observe(snapshot(100, [mine]))
        rec.observe(
            snapshot(110, [mine], own=[battler("Shroomish", 5, 31)], opponent=[battler("Taillow", 13, 21)]),
            events=[started(110, species=("Taillow",))],
        )
        rec.observe(snapshot(300, [mine]), events=[self.faint(), ended(300, "Lost"), WhiteoutOccurred(300, True)])
        assert [entry["kind"] for entry in store.pending if entry["kind"] in ("pokemon_fainted", "whiteout")] == [
            "pokemon_fainted",
            "whiteout",
        ]


class TestTrainerClassLabels:
    PROFILE = SimpleNamespace(gym_leader_class_id=25, rival_class_ids=(46,))

    def test_the_label_and_boss_flag_come_from_the_roms_own_class_names(self):
        names = {25: "LEADER", 24: "ELITE FOUR", 7: "BUG CATCHER", 46: "POKéMON TRAINER"}
        with patch.object(chronicle_live, "rom_trainer_class_name", side_effect=lambda class_id: names.get(class_id)):
            assert chronicle_live.trainer_class_facts(25, self.PROFILE) == ("Leader", True)
            assert chronicle_live.trainer_class_facts(24, self.PROFILE) == ("Elite Four", True)
            assert chronicle_live.trainer_class_facts(7, self.PROFILE) == ("Bug Catcher", False)

    def test_the_rival_class_of_a_game_is_a_boss_even_when_the_rom_calls_it_something_else(self):
        with patch.object(chronicle_live, "rom_trainer_class_name", return_value="POKéMON TRAINER"):
            assert chronicle_live.trainer_class_facts(46, self.PROFILE) == ("Rival", True)

    def test_a_trainer_record_with_its_own_flag_is_not_judged_by_emeralds_class_numbers(self, store):
        """On Ruby class 0x1f is an ordinary class: it must not turn Calvin into an 'Elite Four' boss because Emerald numbers it that way."""

        rec = recorder(store)
        calvin = {"name": "CALVIN", "class_id": 0x1F, "class_name": "Bug Catcher", "is_boss": False, "roster": []}
        assert rec._is_boss(calvin) is False
        assert rec._class_label(calvin) == "Bug Catcher"
        assert rec._is_boss({"name": "X", "class_id": 0x20}) is True  # a bare record falls back to Emerald's table


class TestExperiencePerBattle:
    """Experience gained in each battle is in the chronicle, so rates are read directly instead of from level-ups (supervised run 181116)."""

    def setup_method(self):
        battle_plan_log.clear()

    @staticmethod
    def with_exp(person, experience):
        person.experience = experience
        return person

    def run_battle(self, store, outcome, before, after, *, trainer=None):
        rec = recorder(store)
        start = self.with_exp(member(ALICE, "Linda", "Mudkip", 14), before)
        rec.observe(snapshot(100, [start]))
        rec.observe(
            snapshot(110, [start], own=[battler("Mudkip", 40, 40)], opponent=[battler("Seedot", 18, 18)]),
            events=[started(110, trainer=trainer is not None, species=("Seedot",))],
        )
        end = self.with_exp(member(ALICE, "Linda", "Mudkip", 14), after)
        rec.observe(snapshot(300, [end]), events=[ended(300, outcome, trainer=trainer is not None)])

    def test_a_won_wild_battle_records_who_gained_how_much(self, store):
        self.run_battle(store, "Won", 2000, 2043)
        entry = of(store, "wild_battle_ended")[0]["details"]
        assert entry["outcome"] == "Won" and entry["experience"] == {"total": 43, "by_member": {"Linda": 43}}

    def test_a_flight_records_zero_experience_not_a_missing_value(self, store):
        self.run_battle(store, "RanAway", 2000, 2000)
        assert of(store, "battle_fled")[0]["details"]["experience"] == {"total": 0, "by_member": {}}
        assert of(store, "wild_battle_ended") == []  # a flight has its own entry

    def test_unreadable_experience_is_unknown_not_zero(self, store):
        rec = recorder(store)
        plain = member(ALICE, "Linda", "Mudkip", 14)  # no experience attribute: the snapshot could not read it
        rec.observe(snapshot(100, [plain]))
        rec.observe(
            snapshot(110, [plain], own=[battler("Mudkip", 40, 40)], opponent=[battler("Seedot", 18, 18)]),
            events=[started(110, species=("Seedot",))],
        )
        rec.observe(snapshot(300, [plain]), events=[ended(300, "Won")])
        assert of(store, "wild_battle_ended")[0]["details"]["experience"] is None
