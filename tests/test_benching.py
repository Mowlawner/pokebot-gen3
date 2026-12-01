"""Over-cap Pokémon are benched, not a violation (owner, 2026-11-30)."""

from types import SimpleNamespace

from modules.nuzlocke.benching import has_usable_member, is_over_cap, over_cap_indices, roster_facts


def mon(level, hp=20, egg=False):
    return SimpleNamespace(level=level, current_hp=hp, is_egg=egg)


def test_only_a_non_egg_member_above_the_cap_is_over_it():
    assert is_over_cap(mon(16), 15) and not is_over_cap(mon(15), 15) and not is_over_cap(mon(16, egg=True), 15)
    assert not is_over_cap(mon(99), None)  # no cap: nobody is benched
    assert not is_over_cap(SimpleNamespace(level=None), 15)  # an unreadable level is not guessed over


def test_the_over_cap_positions_are_reported():
    assert over_cap_indices([mon(10), mon(16), mon(15), mon(17)], 15) == (1, 3)


def test_a_benched_active_member_with_a_usable_bench_is_not_forced():
    facts = roster_facts([mon(16), mon(10), mon(12)], active_index=0, cap=15)
    assert facts.benched == frozenset({0}) and facts.active_benched and facts.usable_bench and not facts.forced


def test_when_only_benched_members_are_alive_the_roster_is_forced():
    facts = roster_facts([mon(16), mon(10, hp=0), mon(17)], active_index=0, cap=15)
    assert facts.forced and facts.benched == frozenset({0, 2})


def test_a_fainted_or_dead_member_is_not_usable():
    party = [mon(16), mon(10), mon(12)]
    assert roster_facts(party, 0, 15, is_dead=lambda p: p.level == 10).usable_bench  # the level-12 member remains
    assert roster_facts(party, 0, 15, is_dead=lambda p: p.level <= 12).forced


def test_a_usable_active_member_means_nothing_is_forced_even_with_no_bench():
    facts = roster_facts([mon(14), mon(16)], active_index=0, cap=15)
    assert not facts.forced and not facts.active_benched and not facts.usable_bench


def test_a_boss_has_a_usable_member_when_anyone_not_dead_is_at_or_under_the_cap():
    party = [mon(16), mon(14, hp=0)]
    assert has_usable_member(party, 15)  # health is restored by a Center
    assert not has_usable_member([mon(16), mon(17)], 15)
    assert not has_usable_member(party, 15, is_dead=lambda p: p.level == 14)


def test_a_member_above_the_cap_is_never_a_training_partner():
    from unittest.mock import patch

    from modules.nuzlocke.training_targets import training_partners

    trainee, benched, fine = mon(9), mon(16), mon(14)
    with patch("modules.nuzlocke.benching.active_level_cap", return_value=15):
        partners = training_partners(trainee, [trainee, benched, fine], {}, identity_of=lambda pokemon: id(pokemon))
    assert benched not in partners and fine in partners


def test_a_member_above_the_cap_is_not_an_eligible_tag_or_rotation_candidate():
    from types import SimpleNamespace
    from unittest.mock import patch

    from modules.battle_strategies import nuzlocke_level_balancing as nlb

    runtime = SimpleNamespace(rules_projection=SimpleNamespace(state=SimpleNamespace(dead_pokemon=())))
    with (
        patch.object(nlb.context, "nuzlocke_runtime", runtime, create=True),
        patch("modules.nuzlocke.benching.active_level_cap", return_value=15),
        patch.object(nlb.PokemonIdentity, "from_pokemon", return_value=None),
    ):
        assert nlb._is_eligible_pokemon(mon(14)) is True
        assert nlb._is_eligible_pokemon(mon(16)) is False
