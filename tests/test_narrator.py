"""The narrator says one plain sentence per meaningful event and never repeats itself or flaps."""

from modules.event_log import parse_fields
from modules.narrator import Narrator, narrate, objective_phrase

LABEL = lambda pair: {(3, 19): "Route 1", (1, 0): "Viridian Forest", (3, 20): "Route 2"}.get(pair, f"map {pair}")


def say(text):
    kind = text.split(":", 1)[0]
    return narrate(kind, parse_fields(text), text, map_label=LABEL)


def test_objectives_have_names_and_unknown_ids_stay_readable():
    assert objective_phrase("prepare_brock", LABEL) == "getting ready for Brock"
    assert objective_phrase("obtain_encounter:1:0", LABEL) == "hunting for the first encounter on Viridian Forest"
    assert (
        objective_phrase("collect_item:MAP_VIRIDIAN_CITY:ground:17,5:ITEM_POTION", LABEL) == "picking up a free Potion"
    )
    assert objective_phrase("some_new_objective", LABEL) == "some new objective"
    assert objective_phrase(None, LABEL) is None and objective_phrase("None", LABEL) is None


def test_completion_and_handoff_lines():
    assert say("CAMPAIGN_OBJECTIVE_COMPLETED: objective='defeat_brock'") == "Finished beating Brock."
    handoff = "CAMPAIGN_HANDOFF: frame=4426 at=(PALLET_TOWN, (6, 6)) objective='obtain_starter' phase='CAMPAIGN' loop=mounted goal=none"
    assert say(handoff) == "Now: choosing a starter."
    recovery = (
        "CAMPAIGN_HANDOFF: frame=9 at=(X, (1, 1)) objective='prepare_brock' phase='RECOVERY' loop=mounted goal=none"
    )
    assert say(recovery) == "Heading to a Pokémon Center to heal."
    assert say("CAMPAIGN_HANDOFF: frame=1 at=(X, (1, 1)) objective=None phase='CAMPAIGN' loop=none") is None


def test_battle_lines_name_the_kind_and_the_reason():
    assert (
        say(
            "BATTLE_KIND: kind='wild_flee' objective='transit' opponent='Rattata' reason=\"campaign intent is 'transit'\""
        )
        is not None
    )
    flee = narrate("BATTLE_KIND", {"kind": "wild_flee", "opponent": "Mankey", "reason": "no safe capture plan"})
    assert flee == "Running from a wild Mankey (no safe capture plan)."
    assert narrate("BATTLE_KIND", {"kind": "wild_training", "opponent": "Pidgey"}) == "Training on a wild Pidgey."
    assert narrate("BATTLE_KIND", {"kind": "something_new", "opponent": "X"}) is None


def test_healing_and_pickups_and_training_lines():
    assert say(
        "CAMPAIGN_HEALING_NECESSARY: objective='obtain_encounter:3:20' reasons=capture_needs_a_healed_member worst_hp_ratio=0.6875 action='x'"
    ) == ("Going to heal first: the next capture needs a healthy Pokémon.")
    assert say("PICKUP_COLLECTED: MAP_VIRIDIAN_CITY:ground:17,5:ITEM_POTION (ITEM_POTION x1)") == "Picked up 1 Potion."
    assert (
        say("NUZLOCKE_TRAINING_ASSIGNMENT: assigned slot 0: deficit 10 to level 14; trainee=0 on_deck=1")
        == "Training party slot 1: 10 levels short of 14."
    )
    assert say(
        "CAMPAIGN_EXTRA_TRAINER_PASS: objective='prepare_brock' map=(1, 0) undefeated_trainers=3 reason='x'"
    ) == ("Fighting the 3 trainer(s) on Viridian Forest for experience before grass.")


def test_the_encounter_outlook_says_where_what_and_how_likely():
    text = "CAMPAIGN_ENCOUNTER_OUTLOOK: objective='obtain_encounter:3:20' map=(3, 20) boss='Brock' target='Caterpie' p_target=9% most_likely='Rattata'(82%) expected_utility=0.38"
    assert (
        say(text) == "Hunting on Route 2: hoping to catch a Caterpie (9% per encounter), most likely a Rattata (82%)."
    )


def test_the_approach_map_line_explains_a_substitution():
    text = "CAMPAIGN_PREPARATION_APPROACH_MAP: planned=(1, 0) chosen=(3, 20) expected_exp=26.4 route_cost=10 reason='x'"
    assert say(text) == "Training on Route 2 (planned Viridian Forest, but this is on the way and scores as well)."


def test_being_stuck_is_never_silent():
    line = narrate("CAMPAIGN_NO_PROGRESS", {"reason": "same state for 10 seconds"})
    assert line and "stuck" in line
    assert narrate("CAMPAIGN_CONTROLLER_STALLED", {"native_function": "WaitForAorBPress"}) is not None


def test_unlisted_events_are_not_narrated():
    assert narrate("WORLD_ROUTE_TABLE_BUILT", {}) is None
    assert narrate("BATTLE_ROOTS", {}) is None


def test_the_narrator_drops_repeats_inside_the_window_and_flapping_handoffs():
    now = [0.0]
    said = []
    narrator = Narrator(said.append, clock=lambda: now[0], repeat_seconds=20.0, map_label=LABEL)
    for _ in range(3):
        narrator.observe("PICKUP_COLLECTED", {}, "PICKUP_COLLECTED: a (ITEM_POTION x1)")
    assert said == ["Picked up 1 Potion."]
    now[0] = 25.0
    narrator.observe("PICKUP_COLLECTED", {}, "PICKUP_COLLECTED: a (ITEM_POTION x1)")
    assert len(said) == 2

    said.clear()
    fields = {"objective": "prepare_brock", "phase": "CAMPAIGN"}
    for _ in range(5):
        narrator.observe("CAMPAIGN_HANDOFF", fields, "")
    assert said == ["Now: getting ready for Brock."]
    narrator.observe("CAMPAIGN_HANDOFF", {"objective": "prepare_brock", "phase": "RECOVERY"}, "")
    assert said[-1] == "Heading to a Pokémon Center to heal."


def test_trainer_hunt_decisions_and_the_level_spread_are_narrated():
    from modules.narrator import narrate

    assert "safe" in narrate("CAMPAIGN_TRAINER_HUNT", {"decision": "engage", "trainer": "trainer:(1, 2):3"})
    deferred = narrate(
        "CAMPAIGN_TRAINER_HUNT", {"decision": "defer", "trainer": "x", "reason": "not safe yet: lead would faint"}
    )
    assert deferred.startswith("Putting off") and "lead would faint" in deferred
    assert "spread is 7" in narrate(
        "CAMPAIGN_LEVEL_SPREAD", {"spread": "7", "band": "4", "outside_band": "['Squirtle']"}
    )
