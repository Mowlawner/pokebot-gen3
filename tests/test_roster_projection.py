from types import SimpleNamespace

from modules.nuzlocke import roster_projection as rp
from modules.pokemon import get_move_by_name, get_species_by_index, get_species_by_name

IVS = SimpleNamespace(hp=31, attack=31, defence=31, speed=31, special_attack=31, special_defence=31)
NO_EVS = SimpleNamespace(hp=0, attack=0, defence=0, speed=0, special_attack=0, special_defence=0)
NEUTRAL = {}


def by_index(index):
    return get_species_by_index(index)


def project(species_name, level, cap, personality=None, moves=(), ivs=IVS, nature=NEUTRAL):
    return rp.project_member(
        name="test",
        species=get_species_by_name(species_name),
        level=level,
        cap=cap,
        ivs=ivs,
        evs=NO_EVS,
        nature_modifiers=nature,
        personality_value=personality,
        current_moves=tuple(get_move_by_name(name) for name in moves),
        species_by_index=by_index,
    )


def test_the_gen_three_stat_formula_matches_known_values():
    # Torchic (base HP 45, Attack 60) at level 50 with perfect IVs and no EVs.
    assert rp.stat_value("hp", 45, 31, 0, 50) == 120
    assert rp.stat_value("attack", 60, 31, 0, 50) == 80
    assert rp.stat_value("attack", 60, 31, 0, 50, 1.1) == 88
    assert rp.stat_value("attack", 60, 31, 0, 50, 0.9) == 72
    assert rp.stat_value("hp", 45, 31, 40, 50) == (2 * 45 + 31 + 10) * 50 // 100 + 60  # EVs count a quarter each


def test_wurmple_branch_follows_the_personality_value():
    wurmple = get_species_by_name("Wurmple")
    silcoon = rp.evolution_target(wurmple, 7, 3 << 16, by_index)
    cascoon = rp.evolution_target(wurmple, 7, 7 << 16, by_index)
    assert silcoon.name == "Silcoon" and cascoon.name == "Cascoon"
    assert rp.evolution_target(wurmple, 7, None, by_index) is None  # unknown personality: no guess
    assert rp.evolution_target(wurmple, 6, 3 << 16, by_index) is None  # not before its level


def test_a_wurmple_below_the_cap_projects_to_its_final_form_with_that_form_s_stats():
    result = project("Wurmple", 5, 15, personality=3 << 16)
    assert result.species == "Beautifly" and result.evolved_from == "Wurmple" and result.level == 15
    assert any("Silcoon at 7" in note for note in result.notes) and any(
        "Beautifly at 10" in note for note in result.notes
    )
    expected = rp.stat_value("hp", get_species_by_name("Beautifly").base_stats.hp, 31, 0, 15)
    assert result.stats["hp"] == expected and result.projected


def test_a_member_at_or_above_the_cap_is_never_raised():
    above = project("Torchic", 17, 15)
    assert above.level == 17 and above.species == "Torchic" and not above.notes


def test_a_species_without_a_level_evolution_before_the_cap_keeps_its_species():
    # Torchic evolves at 16; the cap is 15. Taillow at 22. Neither changes.
    assert project("Torchic", 9, 15).species == "Torchic"
    assert project("Taillow", 9, 15).species == "Taillow"


def test_shedinja_is_not_applied_the_empty_slot_evolution_is_left_alone():
    """Nincada's level 20 evolution is Ninjask; the free Shedinja needs an empty party slot and is a separate, later feature."""

    result = project("Nincada", 18, 23)
    assert result.species == "Ninjask" and result.evolved_from == "Nincada"
    assert "Shedinja" not in " ".join(result.notes)


def test_unreadable_individual_values_leave_the_stats_unprojected_not_guessed():
    result = project("Torchic", 9, 15, ivs=None)
    assert result.stats == {} and not result.projected
    assert any("could not be projected" in note for note in result.notes)


def test_moves_learned_on_the_way_join_the_pool_and_the_best_four_are_kept():
    result = project("Treecko", 5, 15, moves=("Pound", "Leer"))
    assert len(result.moves) <= rp.MOVE_SLOTS
    assert "Absorb" in result.moves or "Mega Drain" in result.moves  # Treecko learns a grass attack before 15


def test_an_existing_move_wins_a_tie_with_a_new_one():
    tackle = get_move_by_name("Tackle")
    pound = get_move_by_name("Pound")
    types = ()
    chosen = rp.choose_moves((tackle,), (pound,), types)
    assert chosen[0] == ("Tackle" if rp.move_value(tackle, types) >= rp.move_value(pound, types) else "Pound")


def test_choose_moves_prefers_a_stab_damage_move_to_a_status_move():
    from modules.pokemon import get_type_by_name

    water = [get_type_by_name("Water")]
    chosen = rp.choose_moves((get_move_by_name("Harden"),), (get_move_by_name("Water Gun"),), water)
    assert chosen[0] == "Water Gun"


def test_a_projected_member_becomes_a_readiness_member_at_full_hp():
    projected = project("Treecko", 9, 15, moves=("Pound", "Leer"))
    member = rp.to_readiness_member(projected, -3)
    assert (
        member.party_index == -3 and member.level == 15 and member.current_hp == member.max_hp == projected.stats["hp"]
    )
    assert member.speed == projected.stats["speed"] and member.species == projected.species
    assert [getattr(move.move, "name", None) for move in member.moves] == list(projected.moves)


def test_an_unprojected_member_is_not_offered_to_the_search():
    assert rp.to_readiness_member(project("Torchic", 9, 15, ivs=None), 0) is None
