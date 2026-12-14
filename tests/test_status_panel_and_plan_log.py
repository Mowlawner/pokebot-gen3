"""The short status panel, the battle-plan log that feeds it, and the chronicle entries that record the bot's intent."""

from types import SimpleNamespace

from modules import battle_plan_log
from modules.nuzlocke.campaign_status import PANEL_WIDTH, CampaignStatus, format_status_panel, next_badge_text


def summary(
    label="Shelly: Sand-attack x6, then Leech Life",
    faints=0.1,
    sacrifice=None,
    foe="Nosepass",
    intent="Shelly (Nincada) uses Sand-attack 6 times (lowers the foe's accuracy), then fights on with Leech Life",
):
    return SimpleNamespace(
        label=label,
        intent=intent,
        expected_faints=faints,
        turns=78.0,
        potions=3.3,
        clean_chance=0.9,
        sacrifice=sacrifice,
        faint_chances=(("Shelly (Nincada)", 0.07),),
        stay_in_label="Andres (Wingull): Water Gun",
        stay_in_faints=1.5,
        assumptions="foe follows its ROM trainer AI",
        next_label="use Sand-attack",
        foe=foe,
    )


def lines(text):
    return text.split("\n")


def test_overworld_panel_has_the_next_badge_the_step_and_a_reason_and_every_line_fits():
    status = CampaignStatus("Prepare the living party for Roxanne", None, "Navigate")
    text = format_status_panel(status)
    assert lines(text)[0] == "Next badge: Stone (Roxanne, Rustboro City)"
    assert lines(text)[1].startswith("Step: Prepare the living party for Roxanne")
    assert all(len(line) <= PANEL_WIDTH for line in lines(text))
    assert "Navigate" not in text  # a bare verb is not a reason


def test_a_reason_comes_from_readiness_when_the_party_is_not_ready():
    readiness = SimpleNamespace(
        status=SimpleNamespace(value="not_ready"), reason="Nosepass out-lasts the party at level 8"
    )
    text = format_status_panel(
        CampaignStatus("Prepare the living party for Roxanne", None, "Navigate"), readiness=readiness
    )
    assert "not ready to win yet: Nosepass" in text.replace("\n", " ")
    assert all(len(line) <= PANEL_WIDTH for line in lines(text))


def test_the_badge_follows_how_many_are_earned_and_a_long_step_is_clipped_not_overflowed():
    assert next_badge_text(1).startswith("Next badge: Knuckle (Brawly")
    assert next_badge_text(8) == "All eight badges earned"
    status = CampaignStatus("Prepare the living party for a very long objective name " * 3, None, "Navigate")
    assert all(len(line) <= PANEL_WIDTH for line in lines(format_status_panel(status)))


def test_battle_panel_shows_the_idea_the_cost_the_risk_and_the_move_now():
    text = format_status_panel(CampaignStatus("x", None, "y"), plan=summary(), in_battle=True)
    assert lines(text)[0].startswith("Battle plan: Shelly (Nincada) uses Sand-attack")
    assert any(line.startswith("Cost: ~0.1 faints, ~78 turns, ~3 Potions") for line in lines(text))
    assert any(line.startswith("Biggest risk: Shelly (Nincada) 7%") for line in lines(text))
    assert lines(text)[-1] == "Now: use Sand-attack"
    assert all(len(line) <= PANEL_WIDTH for line in lines(text))
    expecting = format_status_panel(
        CampaignStatus("x", None, "y"), plan=summary(faints=0.9, sacrifice="Shelly (Nincada)"), in_battle=True
    )
    assert "Expects to lose: Shelly (Nincada)" in expecting


def test_without_a_plan_a_battle_falls_back_to_the_overworld_lines():
    text = format_status_panel(CampaignStatus("Defeat Roxanne", None, "Navigate"), plan=None, in_battle=True)
    assert lines(text)[0].startswith("Next badge:")


def test_the_log_records_the_first_plan_as_intent_and_a_later_one_only_when_it_changes():
    battle_plan_log.clear()
    battle_plan_log.publish(summary(), frame=100)
    battle_plan_log.publish(summary(), frame=200)  # same plan again: nothing new
    first = battle_plan_log.take_pending()
    assert [entry["kind"] for entry in first] == ["battle_plan"] and first[0]["frame"] == 100
    assert first[0]["expected_faints"] == 0.1 and first[0]["staying_in_would_cost"]["expected_faints"] == 1.5
    battle_plan_log.publish(
        summary(label="Andres: Water Gun", intent="Andres (Wingull) attacks with Water Gun"), frame=300
    )
    revised = battle_plan_log.take_pending()
    assert [entry["kind"] for entry in revised] == ["battle_plan_revised"] and revised[0]["was"].startswith("Shelly")
    record = battle_plan_log.finish()
    assert len(record["foes"]) == 1 and record["revisions"] == 1
    assert record["foes"][0]["plan"].startswith("Shelly") and record["foes"][0]["final_plan"] == "Andres: Water Gun"
    assert battle_plan_log.current() is None and battle_plan_log.take_pending() == []


def test_each_opposing_pokemon_gets_its_own_plan_and_a_new_foe_is_not_a_revision():
    battle_plan_log.clear()
    battle_plan_log.publish(
        summary(label="Andres: Water Gun", foe="Geodude", faints=0.0, intent="Andres (Wingull) attacks with Water Gun"),
        frame=10,
    )
    battle_plan_log.publish(summary(label="John: Absorb", foe="Nosepass", faints=0.4), frame=20)
    battle_plan_log.publish(summary(label="John: Growl x2, then Absorb", foe="Nosepass", faints=0.3), frame=30)
    kinds = [(entry["kind"], entry["foe"]) for entry in battle_plan_log.take_pending()]
    assert kinds == [("battle_plan", "Geodude"), ("battle_plan", "Nosepass"), ("battle_plan_revised", "Nosepass")]
    record = battle_plan_log.finish()
    assert [item["foe"] for item in record["foes"]] == ["Geodude", "Nosepass"]
    assert (
        record["revisions"] == 1 and record["expected_faints"] == 0.4
    )  # 0.0 for the Geodude plus 0.4 for the Nosepass opening plan


def test_a_stale_plan_is_not_shown_against_a_later_fight():
    battle_plan_log.clear()
    battle_plan_log.publish(summary(), frame=1000)
    assert battle_plan_log.current(1500) is not None
    assert battle_plan_log.current(1000 + 4000) is None
    battle_plan_log.clear()


class Store:
    def __init__(self):
        self.entries = []

    def append(self, entry):
        self.entries.append(entry)


def test_the_chronicle_writes_the_plan_entries_and_attaches_the_plan_to_the_battle_record():
    from modules.nuzlocke.chronicle import ChronicleRecorder

    store = Store()
    recorder = ChronicleRecorder(store)
    snapshot = SimpleNamespace(
        frame=500, player=SimpleNamespace(map_group=11, map_number=3, map_name="RUSTBORO_CITY_GYM", coordinates=(1, 2))
    )
    battle_plan_log.clear()
    battle_plan_log.publish(summary(), frame=480)
    recorder._record_battle_plans(snapshot)
    assert [entry["kind"] for entry in store.entries] == ["battle_plan"]
    assert store.entries[0]["details"]["intent"].startswith("Shelly (Nincada) uses Sand-attack")
    assert store.entries[0]["frame"] == 480 and store.entries[0]["location"]["map_name"] == "RUSTBORO_CITY_GYM"
    assert store.entries[0]["details"]["foe"] == "Nosepass"
    record = recorder._finish_battle_plan()
    assert record["expected_faints"] == 0.1 and record["revisions"] == 0
    assert recorder._finish_battle_plan() is None  # taken once
