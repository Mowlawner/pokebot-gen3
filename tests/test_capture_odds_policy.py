"""``capture_min_odds``: a number from 0.5 to 0.99, or ``run`` / ``encounter`` for a draw the bot makes and keeps."""

import json
import random
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.config.schemas_v1 import NuzlockeRules
from modules.nuzlocke import capture_coverage
from modules.nuzlocke.capture_coverage import MIN_CARRIED_CAPTURE, assess_capture_coverage, configured_min_capture
from modules.capture_odds_policy import (
    ENCOUNTER,
    MAX_ODDS,
    MIN_ODDS,
    RUN,
    OddsStore,
    draw,
    resolve,
    table_scope,
    validate_setting,
)
from modules.nuzlocke.rule_config import CampaignRulesConfig
from modules.pokemon import get_species_by_name


def table(*rows):
    return [
        SimpleNamespace(species=get_species_by_name(name), min_level=low, max_level=high, encounter_rate=10)
        for name, low, high in rows
    ]


WOODS = table(("Wurmple", 5, 6), ("Shroomish", 5, 6), ("Taillow", 5, 6))
ROUTE_102 = table(("Zigzagoon", 3, 4), ("Poochyena", 3, 4))


def test_the_setting_accepts_a_number_in_range_or_a_sentinel_and_nothing_else():
    assert validate_setting(0.5) == 0.5 and validate_setting(0.99) == 0.99
    assert validate_setting(0.75) == 0.75
    assert validate_setting("run") == RUN and validate_setting(" Encounter ") == ENCOUNTER
    for bad in (0.49, 1.0, 0.0, -1, "often", "", None, True, [0.6]):
        with pytest.raises(ValueError):
            validate_setting(bad)


def test_the_draw_is_uniform_over_the_range_at_two_decimals():
    rng = random.Random(7)
    values = [draw(rng) for _ in range(2000)]
    assert all(MIN_ODDS <= value <= MAX_ODDS for value in values)
    assert all(round(value, 2) == value for value in values)
    assert min(values) < 0.53 and max(values) > 0.96  # it really spreads over the range


def test_a_fixed_number_needs_no_store_and_never_draws():
    store = OddsStore()
    assert resolve(0.8, WOODS, store) == 0.8
    assert store._data == {"run": None, "encounters": {}}


def test_run_draws_once_and_keeps_it_across_areas_and_restarts(tmp_path):
    path = tmp_path / "capture_odds.json"
    drawn = []
    first = resolve(RUN, WOODS, OddsStore(path), random.Random(1), lambda scope, value: drawn.append((scope, value)))
    assert (
        resolve(RUN, ROUTE_102, OddsStore(path), random.Random(2)) == first
    )  # another area, a restarted bot, a different rng: the same draw
    assert [scope for scope, _ in drawn] == ["run"]
    assert json.loads(path.read_text())["run"] == first


def test_encounter_draws_once_per_area_table_and_keeps_it(tmp_path):
    path = tmp_path / "capture_odds.json"
    rng = random.Random(3)
    store = OddsStore(path)
    woods = resolve(ENCOUNTER, WOODS, store, rng)
    assert (
        resolve(ENCOUNTER, WOODS, store, rng) == woods
    )  # readiness is evaluated many times per objective: no change of mind
    route = resolve(ENCOUNTER, ROUTE_102, store, rng)  # a second area has its own, independent draw
    assert resolve(ENCOUNTER, ROUTE_102, store, rng) == route
    assert OddsStore(path).encounter_value(table_scope(WOODS)) == woods  # and after a restart
    assert set(json.loads(path.read_text())["encounters"]) == {table_scope(WOODS), table_scope(ROUTE_102)}


def test_a_table_is_one_encounter_whatever_order_its_rows_come_in():
    assert table_scope(WOODS) == table_scope(list(reversed(WOODS)))
    assert table_scope(WOODS) != table_scope(ROUTE_102)


def test_an_unreadable_or_out_of_range_file_is_a_fresh_start(tmp_path):
    path = tmp_path / "capture_odds.json"
    path.write_text("{not json")
    assert OddsStore(path).run_value(random.Random(4)) >= MIN_ODDS
    path.write_text(json.dumps({"run": 3.0, "encounters": {"k": 0.1}}))
    store = OddsStore(path)
    assert MIN_ODDS <= store.run_value(random.Random(4)) <= MAX_ODDS
    assert MIN_ODDS <= store.encounter_value("k", random.Random(4)) <= MAX_ODDS


def test_the_schema_and_the_rules_config_validate_and_default_to_half():
    assert NuzlockeRules().capture_min_odds == 0.5 and CampaignRulesConfig().capture_min_odds == 0.5
    assert NuzlockeRules(capture_min_odds="run").capture_min_odds == "run"
    assert NuzlockeRules(capture_min_odds=0.8).capture_min_odds == 0.8
    for bad in (0.3, 1.0, "daily"):
        with pytest.raises(ValueError):
            NuzlockeRules(capture_min_odds=bad)
        with pytest.raises(ValueError):
            CampaignRulesConfig(capture_min_odds=bad)
    assert CampaignRulesConfig.from_names([], capture_min_odds="encounter").capture_min_odds == "encounter"


@pytest.fixture
def isolated_store(monkeypatch):
    monkeypatch.setattr(capture_coverage, "_odds_stores", {})


def runtime(setting):
    return SimpleNamespace(
        nuzlocke_runtime=SimpleNamespace(_rule_config=CampaignRulesConfig.from_names([], capture_min_odds=setting))
    )


def test_readiness_reads_the_setting_and_keeps_the_bar_it_judged_with(isolated_store):
    from modules.pokemon_party import get_party  # noqa: F401  (the planner imports need the party module loaded)
    from tests.test_capture_coverage import mon

    party = [mon("Mudkip", 7, ["Tackle", "Water Gun"])]
    assert configured_min_capture(WOODS) == MIN_CARRIED_CAPTURE  # no runtime: the default
    with patch("modules.context.context", runtime(0.9)):
        assert configured_min_capture(WOODS) == 0.9
        assert assess_capture_coverage(party, WOODS).min_capture == 0.9
        assert "capture odds 90%+" in assess_capture_coverage(party, WOODS).describe()


def test_a_higher_bar_never_covers_more_than_a_lower_one(isolated_store):
    from tests.test_capture_coverage import mon

    party = [mon("Mudkip", 9, ["Tackle", "Water Gun"]), mon("Zigzagoon", 9, ["Tackle"])]
    with patch("modules.context.context", runtime(0.5)):
        low = assess_capture_coverage(party, WOODS).covered_fraction
    with patch("modules.context.context", runtime(0.99)):
        high = assess_capture_coverage(party, WOODS).covered_fraction
    assert high <= low


def test_the_draw_is_announced(isolated_store):
    announced = []
    with patch("modules.context.context", runtime(RUN)), patch(
        "modules.console.print_always", lambda message: announced.append(message())
    ):
        value = configured_min_capture(WOODS, rng=random.Random(5))
        assert configured_min_capture(WOODS, rng=random.Random(6)) == value
    assert len(announced) == 1 and announced[0].startswith("CAPTURE_ODDS_DRAWN: scope='run'")
