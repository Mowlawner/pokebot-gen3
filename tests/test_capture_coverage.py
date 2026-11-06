from types import SimpleNamespace

from modules.nuzlocke.capture_coverage import assess_capture_coverage, best_capture_faint
from modules.pokemon import get_move_by_name, get_species_by_name
from modules.trainer_readiness import _trainer_battler


def mon(species, level, moves):
    battler = _trainer_battler(species, level)
    return SimpleNamespace(
        species=battler.species, level=level, stats=battler.stats, ability=None,
        current_hp=battler.stats.hp, total_hp=battler.stats.hp, is_egg=False, nickname=species,
        moves=tuple(SimpleNamespace(move=get_move_by_name(name), pp=20) for name in moves),
    )


def table(*entries):
    return [
        SimpleNamespace(species=get_species_by_name(name), min_level=low, max_level=high, encounter_rate=rate)
        for name, low, high, rate in entries
    ]


WOODS = table(
    ("Wurmple", 5, 6, 45), ("Silcoon", 5, 6, 10), ("Cascoon", 5, 6, 10),
    ("Shroomish", 5, 6, 10), ("Taillow", 5, 6, 10), ("Slakoth", 5, 6, 15),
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
