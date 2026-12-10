"""Independent training means finishing the fights, not just surviving them (supervised run 9: Wingull Lv3 'trains alone' and flees)."""

from types import SimpleNamespace

from modules.nuzlocke.training_independence import (
    SOLO_MINIMUM_SHARE,
    assess_trainee,
    can_finish_wild_fight,
    finish_share,
)
from modules.nuzlocke.wild_threat import assess_training_health
from modules.pokemon import get_move_by_name, get_species_by_name
from modules.trainer_readiness import _neutral_stats

# Route 102's land table as the bot read it in run 9: (species, max level, encounter rate)
ROUTE_102 = (
    ("Lotad", 3, 10),
    ("Lotad", 4, 10),
    ("Poochyena", 3, 20),
    ("Poochyena", 4, 10),
    ("Ralts", 4, 4),
    ("Seedot", 3, 1),
    ("Wurmple", 3, 20),
    ("Wurmple", 4, 10),
    ("Zigzagoon", 3, 5),
    ("Zigzagoon", 4, 1),
    ("Zigzagoon", 4, 4),
)


def table(rows=ROUTE_102):
    return tuple(
        SimpleNamespace(species=get_species_by_name(name), min_level=level, max_level=level, encounter_rate=rate)
        for name, level, rate in rows
    )


def mon(species_name, level, moves):
    species = get_species_by_name(species_name)
    stats = _neutral_stats(species, level)
    return SimpleNamespace(
        species=species,
        level=level,
        stats=stats,
        nickname=species_name,
        total_hp=stats.hp,
        current_hp=stats.hp,
        ability=None,
        moves=tuple(SimpleNamespace(move=get_move_by_name(name), pp=20) for name in moves),
    )


WINGULL = ("Wingull", 3, ("Growl", "Water Gun"))
TREECKO = ("Treecko", 9, ("Pound", "Leer", "Absorb"))


def test_a_member_that_survives_but_cannot_finish_the_fights_is_not_independent():
    wingull = mon(*WINGULL)
    assert assess_training_health(wingull, table()).viable_when_healed is True  # the old test: survives the worst hit
    assert finish_share(wingull, table()) < SOLO_MINIMUM_SHARE
    verdict = assess_trainee(wingull, table())
    assert verdict.viable_when_healed is False and "finish only" in verdict.reason


def test_the_carry_that_finishes_nearly_everything_is_independent():
    treecko = mon(*TREECKO)
    assert finish_share(treecko, table()) >= 0.9
    assert assess_trainee(treecko, table()).viable_when_healed is True


def test_a_single_fight_is_judged_by_the_live_trainings_own_rule():
    wurmple = get_species_by_name("Wurmple")
    assert can_finish_wild_fight(mon(*TREECKO), wurmple, 3) is True
    assert can_finish_wild_fight(mon("Wingull", 3, ("Growl",)), wurmple, 3) is False  # nothing to attack with


def test_an_unknown_share_keeps_the_old_verdict_and_an_unsafe_map_is_still_unsafe():
    assert (
        assess_trainee(mon(*WINGULL), ()).viable_when_healed
        == assess_training_health(mon(*WINGULL), ()).viable_when_healed
    )
    brittle = mon("Wurmple", 3, ("Tackle",))
    dangerous = table((("Poochyena", 14, 100),))
    base = assess_training_health(brittle, dangerous)
    if not base.viable_when_healed:
        assert assess_trainee(brittle, dangerous) == base


# The land tables as the bot read them from the ROM in run 9: (species, min level, max level, encounter rate)
WOODS_ROWS = (
    ("Cascoon", 5, 5, 10),
    ("Poochyena", 5, 5, 20),
    ("Poochyena", 6, 6, 10),
    ("Shroomish", 5, 5, 10),
    ("Shroomish", 6, 6, 5),
    ("Silcoon", 5, 5, 10),
    ("Slakoth", 5, 5, 4),
    ("Slakoth", 6, 6, 1),
    ("Taillow", 5, 5, 4),
    ("Taillow", 6, 6, 1),
    ("Wurmple", 5, 5, 20),
    ("Wurmple", 6, 6, 5),
)
ROUTE_104_ROWS = (
    ("Marill", 4, 4, 10),
    ("Marill", 5, 5, 10),
    ("Poochyena", 4, 4, 20),
    ("Poochyena", 5, 5, 10),
    ("Taillow", 4, 4, 5),
    ("Taillow", 5, 5, 5),
    ("Wingull", 3, 3, 1),
    ("Wingull", 4, 4, 4),
    ("Wingull", 5, 5, 1),
    ("Wurmple", 4, 4, 20),
)


def full_table(rows):
    return tuple(
        SimpleNamespace(species=get_species_by_name(name), min_level=low, max_level=high, encounter_rate=rate)
        for name, low, high, rate in rows
    )


def _plans(monkeypatch, treecko_level, *, escape_aware=False):
    """The training plan on run 9's tables. Coverage is pinned to the open-loop model (no certain escape) unless ``escape_aware`` asks for the live one:
    these tests are about how the training planner assigns partners and independence for a given coverage, and the escape-aware coverage finds that a
    faster Lv8 Treecko already carries the Woods, which leaves nothing to assign."""

    from modules.nuzlocke import capture_coverage
    from modules.nuzlocke.training_plan_runtime import plan_capture_training

    if not escape_aware:
        monkeypatch.setattr(capture_coverage, "_escape_is_certain", lambda *args: False)

    def at_level(member, level):
        stats = _neutral_stats(member.species, level)
        return SimpleNamespace(
            species=member.species,
            level=level,
            stats=stats,
            nickname=member.nickname,
            total_hp=stats.hp,
            current_hp=stats.hp,
            ability=None,
            moves=member.moves,
        )

    monkeypatch.setattr(capture_coverage, "_member_at_level", at_level)
    party = [
        SimpleNamespace(is_egg=False, **vars(mon("Treecko", treecko_level, ("Pound", "Leer", "Absorb")))),
        SimpleNamespace(is_egg=False, **vars(mon("Poochyena", 4, ("Tackle",)))),
        SimpleNamespace(is_egg=False, **vars(mon("Wingull", 3, ("Growl", "Water Gun")))),
        SimpleNamespace(is_egg=False, **vars(mon("Zigzagoon", 3, ("Tackle", "Growl")))),
    ]
    maps = [((0, 17), full_table(ROUTE_102_ROWS)), ((0, 19), full_table(ROUTE_104_ROWS))]

    def outcome(health):
        return plan_capture_training(
            party,
            full_table(WOODS_ROWS),
            trainer_level=9,
            level_cap=15,
            required=0.8,
            boss_types=(),
            train_maps=maps,
            health=health,
            member_at_level=at_level,
        )

    return outcome


ROUTE_102_ROWS = tuple((name, level, level, rate) for name, level, rate in ROUTE_102)


def test_a_weak_member_that_cannot_finish_the_fights_is_assisted_by_the_carry_not_sent_alone(monkeypatch):
    outcome = _plans(monkeypatch, 8)
    old, new = outcome(assess_training_health), outcome(assess_trainee)
    assert old is not None and new is not None
    # the old rule: a weak member "trains alone" on Route 102 because it survives there (it cannot finish the fights)
    assert old.first.trainee != "Treecko" and old.first.partner is None and old.first.independent
    # the new rule: the weak member needs a partner, and the carry is given the room (headroom) to be that partner
    assert new.first.trainee != "Treecko" and new.first.partner == "Treecko" and not new.first.independent
    assert new.plan.target_of("Treecko") > 8
    # and the default (what the controller calls) is the new rule
    assert outcome(None).first == new.first


def test_when_the_carry_is_already_at_its_level_nobody_flees_alone_and_the_overshoot_is_flagged(monkeypatch):
    outcome = _plans(monkeypatch, 9)
    old, new = outcome(assess_training_health), outcome(assess_trainee)
    assert old.first.trainee == "Wingull" and old.first.independent  # run 9's live state: the loop
    # nobody is sent to train alone on a map where it cannot finish the fights: the weak member is assisted by the carry
    assert not new.first.independent and new.first.partner == "Treecko"
    assert new.plan.target_of("Treecko") == 10  # the carry is given the room to assist
    assert new.plan.exceeds_trainer_level  # flagged: it passes the next trainer's level, on purpose and visibly


def test_with_certain_escape_a_faster_lv8_treecko_already_carries_the_woods_and_nothing_needs_training(monkeypatch):
    """Run 121421: the capture planner now judges a capture turn by turn when the bot can always run, so readiness agrees and asks for no capture training."""

    outcome = _plans(monkeypatch, 8, escape_aware=True)(assess_trainee)

    assert outcome is not None and outcome.first is None
