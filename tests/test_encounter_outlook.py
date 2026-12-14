"""The encounter outlook: exact odds under the species clause, utility from observable facts, and a target."""

from types import SimpleNamespace

import pytest

from modules.nuzlocke.encounter_outlook import build_outlook, matchup_score
from modules.nuzlocke.rules import NuzlockeCampaignState, species_clause_availability
from modules.pokemon import Type


def make_types():
    water, grass, rock, ground, normal, fire = (
        Type(i, n) for i, n in enumerate(("Water", "Grass", "Rock", "Ground", "Normal", "Fire"))
    )
    chart = {
        (water, rock): 2.0,
        (water, ground): 2.0,
        (grass, rock): 2.0,
        (grass, ground): 2.0,
        (normal, rock): 0.5,
        (fire, rock): 0.5,
        (rock, water): 0.5,
        (rock, fire): 2.0,
        (ground, fire): 2.0,
        (rock, grass): 1.0,
        (ground, grass): 0.5,
        (ground, water): 1.0,
        (rock, normal): 1.0,
    }
    for (attacker, defender), value in chart.items():
        attacker.set_effectiveness(defender, value)
    return SimpleNamespace(water=water, grass=grass, rock=rock, ground=ground, normal=normal, fire=fire)


T = make_types()
BOSS = [(T.rock, T.ground), (T.rock,)]


def species(name, types, total=300):
    stat = total // 6
    base = SimpleNamespace(hp=stat, attack=stat, defence=stat, speed=stat, special_attack=stat, special_defence=stat)
    return SimpleNamespace(name=name, types=tuple(types), base_stats=base, family=())


def row(sp, percent, low=3, high=5):
    return SimpleNamespace(species=sp, encounter_rate=percent, min_level=low, max_level=high)


def outlook(encounters, owned=(), **kwargs):
    state = NuzlockeCampaignState(captured_species=tuple(owned))
    return build_outlook(
        (0, 1),
        encounters,
        availability=lambda name: species_clause_availability(state, name),
        family_best=lambda sp: float(sum(vars(sp.base_stats).values())),
        **kwargs,
    )


GRASSY, WATERY, PLAIN = species("Grassy", [T.grass]), species("Watery", [T.water]), species("Plain", [T.normal])
TABLE = [row(GRASSY, 40), row(WATERY, 30), row(PLAIN, 30)]


def test_species_that_beat_the_boss_rank_above_ones_that_do_not():
    result = outlook(TABLE, boss="Roxanne", boss_member_types=BOSS)
    ranking = [r.species for r in result.rows]
    assert ranking.index("Grassy") < ranking.index("Plain") and ranking.index("Watery") < ranking.index("Plain")
    assert result.target.species in {"Grassy", "Watery"}
    assert result.boss == "Roxanne"


def test_owned_species_drop_out_and_the_rest_are_renormalized():
    result = outlook(TABLE, owned=("Grassy",), boss="Roxanne", boss_member_types=BOSS)
    odds = {r.species: r.probability for r in result.rows}
    assert odds["Grassy"] == 0.0
    assert odds["Watery"] == pytest.approx(30 / 60) and odds["Plain"] == pytest.approx(30 / 60)
    assert sum(odds.values()) == pytest.approx(1.0)
    assert result.eligible_share == pytest.approx(0.6)


def test_the_encounter_is_guaranteed_when_only_one_species_is_left():
    result = outlook(TABLE, owned=("Grassy", "Watery"), boss="Roxanne", boss_member_types=BOSS)
    assert result.guaranteed == "Plain" and result.target.species == "Plain" and result.target.probability == 1.0


def test_with_every_species_owned_there_is_no_target():
    result = outlook(TABLE, owned=("Grassy", "Watery", "Plain"))
    assert result.target is None and result.expected_utility is None and "already owned" in result.describe()


def test_the_target_is_the_best_species_that_can_still_happen_not_the_most_likely_one():
    table = [row(PLAIN, 95), row(GRASSY, 5)]
    result = outlook(table, boss="Roxanne", boss_member_types=BOSS)
    assert result.target.species == "Grassy" and result.target.probability == pytest.approx(0.05)
    assert result.most_likely.species == "Plain"
    assert "most_likely='Plain'(95%)" in result.describe()


def test_expected_utility_is_the_probability_weighted_utility():
    result = outlook(TABLE, boss="Roxanne", boss_member_types=BOSS)
    assert result.expected_utility == pytest.approx(sum(r.probability * r.utility for r in result.rows))


def test_slots_of_one_species_are_merged_and_levels_span_them():
    table = [row(GRASSY, 20, 3, 4), row(GRASSY, 10, 5, 6), row(PLAIN, 70)]
    result = outlook(table)
    grassy = next(r for r in result.rows if r.species == "Grassy")
    assert (grassy.slot_percent, grassy.min_level, grassy.max_level) == (30, 3, 6)


def test_an_unknown_boss_leaves_the_matchup_out_instead_of_guessing():
    result = outlook(TABLE)
    assert all(r.matchup is None for r in result.rows)
    assert any("boss roster unknown" in note for note in result.notes)
    assert all(0.0 <= r.utility <= 1.0 for r in result.rows)


def test_a_species_adding_type_coverage_scores_higher_novelty():
    result = outlook(TABLE, party_type_names={"Grass"})
    novelty = {r.species: r.novelty for r in result.rows}
    assert novelty["Grassy"] == 0.0 and novelty["Watery"] == 1.0


def test_a_wurmple_is_half_available_when_exactly_one_branch_is_settled():
    wurmple = species("Wurmple", [T.normal])
    table = [row(wurmple, 50), row(PLAIN, 50)]
    result = build_outlook(
        (0, 1),
        table,
        availability=lambda name: species_clause_availability(
            NuzlockeCampaignState(captured_species=("Silcoon",)), name
        ),
        family_best=lambda sp: 300.0,
    )
    odds = {r.species: r.probability for r in result.rows}
    assert odds["Wurmple"] == pytest.approx(0.25 / 0.75)  # half as likely to be eligible as an ordinary species
    assert odds["Plain"] == pytest.approx(0.5 / 0.75)


def test_matchup_rewards_hitting_the_boss_and_taking_its_hits():
    good = matchup_score((T.water,), BOSS)
    bad = matchup_score((T.fire,), BOSS)
    assert good > 0.5 > bad
    assert matchup_score((T.water,), []) is None
    assert matchup_score((), BOSS) is None


def test_an_empty_table_has_no_outlook():
    assert outlook([]) is None


def test_the_log_hook_prints_once_per_set_of_owned_species_and_never_raises():
    from unittest.mock import patch

    from modules.modes import campaign

    printed = []
    party = [SimpleNamespace(species=SimpleNamespace(name="Mudkip"))]
    fake = SimpleNamespace(describe=lambda: "map=(0, 1) fake")
    campaign._print_encounter_outlook._last = None
    with (
        patch.object(campaign, "get_party", lambda: party),
        patch.object(campaign, "print_always", lambda m: printed.append(m() if callable(m) else m)),
        patch("modules.nuzlocke.encounter_outlook.live_outlook", lambda map_id: fake),
    ):
        campaign._print_encounter_outlook("obtain_encounter:0:17", (0, 17))
        campaign._print_encounter_outlook("obtain_encounter:0:17", (0, 17))  # same owned species: not repeated
        party.append(SimpleNamespace(species=SimpleNamespace(name="Wurmple")))
        campaign._print_encounter_outlook("obtain_encounter:0:17", (0, 17))  # a capture changes the odds
        assert [line for line in printed if line.startswith("CAMPAIGN_ENCOUNTER_OUTLOOK:")] == [
            "CAMPAIGN_ENCOUNTER_OUTLOOK: objective='obtain_encounter:0:17' map=(0, 1) fake"
        ] * 2

        def boom(map_id):
            raise RuntimeError("unreadable")

        printed.clear()
        campaign._print_encounter_outlook._last = None
        with patch("modules.nuzlocke.encounter_outlook.live_outlook", boom):
            campaign._print_encounter_outlook("obtain_encounter:0:17", (0, 17))
        assert printed and "OUTLOOK_FAILED" in printed[0]
    campaign._print_encounter_outlook._last = None
