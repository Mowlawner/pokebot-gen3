from types import SimpleNamespace

from modules.nuzlocke.capture_coverage import assess_capture_coverage, best_capture_faint
from modules.pokemon import get_move_by_name, get_species_by_name
from modules.trainer_readiness import _trainer_battler


def mon(species, level, moves):
    battler = _trainer_battler(species, level)
    return SimpleNamespace(
        species=battler.species,
        level=level,
        stats=battler.stats,
        ability=None,
        current_hp=battler.stats.hp,
        total_hp=battler.stats.hp,
        is_egg=False,
        nickname=species,
        moves=tuple(SimpleNamespace(move=get_move_by_name(name), pp=20) for name in moves),
    )


def table(*entries):
    return [
        SimpleNamespace(species=get_species_by_name(name), min_level=low, max_level=high, encounter_rate=rate)
        for name, low, high, rate in entries
    ]


WOODS = table(
    ("Wurmple", 5, 6, 45),
    ("Silcoon", 5, 6, 10),
    ("Cascoon", 5, 6, 10),
    ("Shroomish", 5, 6, 10),
    ("Taillow", 5, 6, 10),
    ("Slakoth", 5, 6, 15),
)


def test_a_mudkip_cannot_carry_a_shroomish_capture_and_the_estimate_matches_the_live_planner():
    # Live run 14: the planner computed 21.9% faint for a full-HP Mudkip against a Shroomish.
    faint, capture = best_capture_faint(mon("Mudkip", 7, ["Tackle", "Water Gun"]), get_species_by_name("Shroomish"), 6)
    assert 0.10 < faint < 0.35
    assert capture > 0.5


def test_a_weak_wild_species_is_covered_and_the_strong_matchups_are_not():
    coverage = assess_capture_coverage([mon("Mudkip", 7, ["Tackle", "Water Gun"])], WOODS)
    by_name = {item.species: item for item in coverage.species}
    assert by_name["Silcoon"].covered and by_name["Cascoon"].covered
    assert not by_name["Shroomish"].covered
    assert 0.0 < coverage.covered_fraction < 1.0


def test_coverage_is_weighted_by_encounter_rate_and_gates_readiness():
    coverage = assess_capture_coverage([mon("Mudkip", 7, ["Tackle", "Water Gun"])], WOODS)
    assert coverage.ready is (coverage.covered_fraction >= coverage.required_fraction)
    strict = assess_capture_coverage([mon("Mudkip", 7, ["Tackle", "Water Gun"])], WOODS, required_fraction=0.99)
    assert strict.ready is False
    lenient = assess_capture_coverage([mon("Mudkip", 7, ["Tackle", "Water Gun"])], WOODS, required_fraction=0.1)
    assert lenient.ready is True


def test_a_second_member_can_cover_a_species_the_first_cannot():
    solo = assess_capture_coverage([mon("Mudkip", 7, ["Tackle", "Water Gun"])], WOODS)
    pair = assess_capture_coverage([mon("Mudkip", 7, ["Tackle", "Water Gun"]), mon("Zigzagoon", 7, ["Tackle"])], WOODS)
    assert pair.covered_fraction >= solo.covered_fraction


def test_no_members_or_no_table_means_no_assessment():
    assert assess_capture_coverage([], WOODS) is None
    assert assess_capture_coverage([mon("Mudkip", 7, ["Tackle"])], []) is None
    fainted = mon("Mudkip", 7, ["Tackle"])
    fainted.current_hp = 0
    assert assess_capture_coverage([fainted], WOODS) is None


def test_the_description_names_each_species_and_its_best_member():
    text = assess_capture_coverage([mon("Mudkip", 7, ["Tackle", "Water Gun"])], WOODS).describe()
    assert "Shroomish" in text and "Mudkip" in text and "%" in text


def test_only_a_species_whose_ability_is_truant_is_treated_as_truant():
    from modules.nuzlocke.capture_coverage import _only_ability_is_truant

    assert _only_ability_is_truant(get_species_by_name("Slakoth")) is True
    assert _only_ability_is_truant(get_species_by_name("Wurmple")) is False


def test_slakoth_is_a_much_weaker_threat_than_its_raw_damage_suggests(monkeypatch):
    from modules.nuzlocke import capture_coverage

    slakoth = get_species_by_name("Slakoth")
    member = mon("Zigzagoon", 9, ["Tackle"])
    # Open-loop model (no certain escape): acting every other turn roughly halves the damage it deals over a capture sequence.
    monkeypatch.setattr(capture_coverage, "_escape_is_certain", lambda *args: False)
    with_truant, _ = best_capture_faint(member, slakoth, 6)
    monkeypatch.setattr(capture_coverage, "_only_ability_is_truant", lambda species: False)
    without_truant, _ = best_capture_faint(member, slakoth, 6)
    assert with_truant < without_truant * 0.7


def test_with_certain_escape_a_truant_opponent_lets_the_capture_run_longer(monkeypatch):
    """The abort model stops before an attack that could faint the lead; a Truant opponent attacks every other action, so the bot gets more throws."""

    from modules.nuzlocke import capture_coverage

    slakoth = get_species_by_name("Slakoth")
    member = mon("Zigzagoon", 9, ["Tackle"])
    monkeypatch.setattr(capture_coverage, "_escape_is_certain", lambda *args: True)
    faint_with, capture_with = best_capture_faint(member, slakoth, 6)
    monkeypatch.setattr(capture_coverage, "_only_ability_is_truant", lambda species: False)
    faint_without, capture_without = best_capture_faint(member, slakoth, 6)
    assert faint_with <= 0.03 and faint_without <= 0.03
    assert capture_with > capture_without


def test_a_species_is_carried_only_with_decent_capture_odds_inside_the_faint_bound():
    from modules.nuzlocke.capture_coverage import MIN_CARRIED_CAPTURE, is_carried

    assert is_carried(0.0, 0.9)
    assert is_carried(0.03, MIN_CARRIED_CAPTURE)
    assert not is_carried(0.0, 0.26)  # one safe ball at 26% is a burned encounter three times in four
    assert not is_carried(0.05, 0.9)
    assert not is_carried(None, 0.9)


def test_certain_escape_needs_a_strictly_faster_member_and_no_trapping_ability():
    from types import SimpleNamespace

    from modules.nuzlocke.capture_coverage import _escape_is_certain

    fast = SimpleNamespace(stats=SimpleNamespace(speed=30))
    wild = SimpleNamespace(abilities=[SimpleNamespace(name="Keen Eye")])
    assert _escape_is_certain(fast, wild, 20)
    assert not _escape_is_certain(fast, wild, 29)  # a helpful nature (+10%) would tie or beat 30
    assert not _escape_is_certain(SimpleNamespace(stats=SimpleNamespace(speed=20)), wild, 20)
    assert not _escape_is_certain(fast, SimpleNamespace(abilities=[SimpleNamespace(name="Shadow Tag")]), 5)
    assert not _escape_is_certain(fast, SimpleNamespace(abilities=[SimpleNamespace(name="Arena Trap")]), 5)


def _with_growth(member):
    from modules.pokemon import StatsValues, get_nature_by_index

    zero = StatsValues(0, 0, 0, 0, 0, 0)
    member.ivs, member.evs, member.nature = zero, zero, get_nature_by_index(6)
    return member


def test_covering_levels_report_a_level_for_every_member_on_each_uncovered_species():
    from modules.nuzlocke.capture_coverage import covering_levels, describe_covering_levels

    party = [
        _with_growth(mon("Mudkip", 7, ["Tackle", "Water Gun"])),
        _with_growth(mon("Zigzagoon", 3, ["Tackle"])),
    ]
    coverage = assess_capture_coverage(party, WOODS)
    levels = covering_levels(party, coverage, WOODS)
    uncovered = {item.species for item in coverage.species if not item.covered}
    assert uncovered and set(levels) == uncovered
    for per_member in levels.values():
        assert set(per_member) == {"Mudkip", "Zigzagoon"}
        for member, needed in per_member.items():
            assert needed is None or needed > {"Mudkip": 7, "Zigzagoon": 3}[member]
    text = describe_covering_levels(levels)
    assert "Mudkip" in text and "Zigzagoon" in text


def test_covering_levels_are_empty_when_everything_is_covered_or_unassessed():
    from modules.nuzlocke.capture_coverage import covering_levels, describe_covering_levels

    assert covering_levels([], None, WOODS) == {}
    assert describe_covering_levels({}) == "none uncovered"


def test_an_empty_encounter_failure_names_repel_and_the_table(monkeypatch):
    from modules.nuzlocke import campaign_preparation_loop as loop

    lead = SimpleNamespace(
        species=SimpleNamespace(name="Wurmple"), level=3, ability=SimpleNamespace(name="Shield Dust")
    )
    monkeypatch.setattr(loop, "get_party", lambda: [lead])
    effective = SimpleNamespace(
        map_group=24,
        map_number=11,
        repel_level=9,
        regular_encounters=SimpleNamespace(land_encounters=[1, 2, 3], surf_encounters=[]),
        land_encounters=[],
        surf_encounters=[],
    )
    text = loop._describe_empty_encounters(SimpleNamespace(is_surfable=False), effective)
    assert "repel_level=9" in text and "table_land=3" in text and "effective_land=0" in text and "Wurmple Lv3" in text


def _coverage(fraction):
    from modules.nuzlocke.capture_coverage import CaptureCoverage

    return CaptureCoverage((), fraction, 0.75)


def _party_member(current, total):
    return SimpleNamespace(is_egg=False, current_hp=current, total_hp=total)


def test_a_two_hp_loss_is_not_worth_a_pre_heal_even_when_it_moves_the_coverage_figure():
    from modules.nuzlocke.capture_coverage import heal_is_worthwhile, healing_would_help

    # Run 23: Ronald at 23/25 dropped Woods coverage from 90% to 45%, so healing_would_help fired.
    now, healed = _coverage(0.45), _coverage(0.90)
    assert healing_would_help(now, healed) is True
    assert heal_is_worthwhile(now, healed, [_party_member(23, 25)]) is False


def test_a_large_hp_deficit_that_costs_coverage_is_worth_healing():
    from modules.nuzlocke.capture_coverage import heal_is_worthwhile

    assert heal_is_worthwhile(_coverage(0.45), _coverage(0.90), [_party_member(15, 25)]) is True


def test_a_pre_heal_is_not_needed_when_coverage_at_current_hp_is_already_ready():
    from modules.nuzlocke.capture_coverage import heal_is_worthwhile

    assert heal_is_worthwhile(_coverage(0.80), _coverage(1.0), [_party_member(5, 25)]) is False


def test_a_small_coverage_gain_is_not_worth_a_pre_heal_and_no_estimate_is_unknown():
    from modules.nuzlocke.capture_coverage import heal_is_worthwhile

    assert heal_is_worthwhile(_coverage(0.50), _coverage(0.55), [_party_member(5, 25)]) is False
    assert heal_is_worthwhile(None, _coverage(0.9), [_party_member(5, 25)]) is None
    fainted = _party_member(0, 25)
    assert heal_is_worthwhile(_coverage(0.45), _coverage(0.90), [fainted]) is False


def test_the_required_coverage_comes_from_the_rule_configuration_when_there_is_a_runtime():
    from unittest.mock import patch

    from modules.nuzlocke import capture_coverage as module
    from modules.nuzlocke.rule_config import CampaignRulesConfig

    party = [mon("Mudkip", 7, ["Tackle", "Water Gun"])]
    assert assess_capture_coverage(party, WOODS).required_fraction == module.DEFAULT_REQUIRED_FRACTION
    runtime = SimpleNamespace(_rule_config=CampaignRulesConfig.from_names([], capture_coverage_required_fraction=0.95))
    with patch("modules.context.context", SimpleNamespace(nuzlocke_runtime=runtime)):
        assert assess_capture_coverage(party, WOODS).required_fraction == 0.95
    # An explicit argument still wins.
    with patch("modules.context.context", SimpleNamespace(nuzlocke_runtime=runtime)):
        assert assess_capture_coverage(party, WOODS, required_fraction=0.5).required_fraction == 0.5


def test_the_coverage_fraction_is_validated_and_defaults_to_ninety_percent():
    import pytest

    from modules.config.schemas_v1 import NuzlockeRules
    from modules.nuzlocke.rule_config import CampaignRulesConfig

    assert CampaignRulesConfig().capture_coverage_required_fraction == 0.9
    assert NuzlockeRules().capture_coverage_required_fraction == 0.9
    for bad in (1.5, -0.1, True):
        with pytest.raises(ValueError):
            CampaignRulesConfig(capture_coverage_required_fraction=bad)


def test_the_description_says_when_a_safe_species_is_not_carried_for_its_capture_odds():
    from modules.nuzlocke.capture_coverage import CaptureCoverage, SpeciesCoverage

    coverage = CaptureCoverage(
        (
            SpeciesCoverage("Taillow", 5, 1, "Joseph", 0.0, 0.26, False),
            SpeciesCoverage("Wingull", 5, 1, "Shane", 0.08, 0.9, False),
        ),
        0.0,
        0.75,
    )

    text = coverage.describe()
    assert "Taillow Lv5: best Joseph is safe (0.0% faint) but captures only 26% of the time" in text
    assert "Wingull Lv5: best Shane still 8.0% faint" in text
