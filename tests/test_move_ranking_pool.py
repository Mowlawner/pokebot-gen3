"""The adapter that feeds the move-ranking model from the live campaign (``modules/nuzlocke/move_ranking_pool.py``)."""

from types import SimpleNamespace

from modules.nuzlocke import move_ranking_pool as pool_mod
from modules.pokemon import get_move_by_name, get_species_by_name


def member(species, level, moves=()):
    return SimpleNamespace(species=species, level=level, moves=tuple(moves))


def boss(_facts):
    return "Roxanne", (member("Geodude", 14, ("Tackle", "Rock Throw")), member("Nosepass", 15))


def test_the_boss_counts_heavily_then_the_next_trainers_then_the_wild_table():
    wild = lambda _map: [  # noqa: E731
        SimpleNamespace(species=SimpleNamespace(name="Zigzagoon"), min_level=3, max_level=5, encounter_rate=60),
        SimpleNamespace(species=SimpleNamespace(name="Wurmple"), min_level=3, max_level=5, encounter_rate=40),
    ]
    pool = pool_mod.build_pool(
        campaign_facts=None, current_map=(0, 17), boss=boss, upcoming=lambda _f: (member("Poochyena", 11),), wild=wild
    )
    labels = [o.label for o in pool]
    assert labels[:2] == ["boss Roxanne: Geodude L14", "boss Roxanne: Nosepass L15"]
    assert pool[0].heavy and pool[0].weight == pool_mod.BOSS_WEIGHT and pool[1].heavy
    assert (
        labels[2] == "next trainer: Poochyena L11" and pool[2].weight == pool_mod.TRAINER_WEIGHT and not pool[2].heavy
    )
    wild_weights = {o.label: o.weight for o in pool[3:]}
    assert abs(sum(wild_weights.values()) - pool_mod.WILD_TOTAL_WEIGHT) < 1e-9
    assert wild_weights["wild Zigzagoon L5"] > wild_weights["wild Wurmple L5"]


def test_a_trainer_uses_its_rom_moves_and_an_unlisted_set_gets_the_default_level_up_moves():
    pool = pool_mod.build_pool(boss=boss, upcoming=lambda _f: (), wild=lambda _m: ())
    geodude, nosepass = pool
    assert [m.name for m in geodude.moves] == ["Tackle", "Rock Throw"]
    assert nosepass.moves and all(getattr(m, "name", None) for m in nosepass.moves)


def test_a_source_that_fails_contributes_nothing_and_the_others_still_count():
    def broken(_x):
        raise RuntimeError("no catalog")

    pool = pool_mod.build_pool(boss=broken, upcoming=lambda _f: (member("Poochyena", 9),), wild=broken)
    assert [o.label for o in pool] == ["next trainer: Poochyena L9"]
    assert pool_mod.build_pool(boss=broken, upcoming=broken, wild=broken) == []


def learned(*names):
    return tuple(SimpleNamespace(move=get_move_by_name(n), pp=get_move_by_name(n).pp) for n in names)


def mon(name, species_name, level, moves, personality=1, hp=30, current=None):
    from modules import trainer_readiness as readiness

    species = get_species_by_name(species_name)
    stats = readiness._neutral_stats(species, level)
    return SimpleNamespace(
        nickname=name,
        name=name,
        species=species,
        level=level,
        total_hp=int(stats.hp),
        current_hp=int(stats.hp if current is None else current),
        stats=stats,
        ability=None,
        is_egg=False,
        moves=learned(*moves),
        personality_value=personality,
    )


def test_teammates_are_the_other_living_members_with_their_real_moves():
    henry = mon("Henry", "Beautifly", 10, ("Tackle", "String Shot", "Poison Sting", "Harden"), 1)
    tim = mon("Tim", "Treecko", 15, ("Pound", "Leer", "Absorb", "Quick Attack"), 2)
    dead = mon("Gone", "Zigzagoon", 5, ("Tackle",), 3, current=0)
    egg = mon("Egg", "Wurmple", 1, ("Tackle",), 4)
    egg.is_egg = True
    others = pool_mod.teammates([henry, tim, dead, egg], henry)
    assert [fighter.name for fighter, _ in others] == ["Tim"]
    assert [m.name for m in others[0][1]] == ["Pound", "Leer", "Absorb", "Quick Attack"]


def test_the_decision_reaches_the_ranking_and_reports_a_move_set_decision():
    from modules import trainer_readiness as readiness

    henry = mon("Henry", "Beautifly", 10, ("Tackle", "String Shot", "Poison Sting", "Harden"), 1)
    pool = pool_mod.build_pool(
        boss=boss, upcoming=lambda _f: (member("Poochyena", 11, ("Tackle", "Howl")),), wild=lambda _m: ()
    )
    decision, result, used = pool_mod.decide(
        henry, get_move_by_name("Absorb"), party=[henry], pool=pool, damage_range=readiness._damage_range
    )
    assert decision.replacement_index == 1  # String Shot: the move the set misses least
    assert used is pool and "forgot String Shot" in decision.reason
    assert decision.current_score and decision.candidate_score
    line = pool_mod.describe(henry, get_move_by_name("Absorb"), result, pool)
    assert (
        "model='effect ranking'" in line
        and "boss Roxanne: Geodude L14" in line
        and "forget String Shot for Absorb" in line
    )


def test_the_learner_is_judged_alone_when_the_party_is_unavailable():
    from modules import trainer_readiness as readiness

    henry = mon("Henry", "Beautifly", 10, ("Tackle", "String Shot", "Poison Sting", "Harden"), 1)
    pool = pool_mod.build_pool(boss=boss, upcoming=lambda _f: (), wild=lambda _m: ())
    decision, _result, _pool = pool_mod.decide(
        henry, get_move_by_name("Absorb"), party=None, pool=pool, damage_range=readiness._damage_range
    )
    assert decision.replacement_index in (0, 1, 2, 3, 4)
