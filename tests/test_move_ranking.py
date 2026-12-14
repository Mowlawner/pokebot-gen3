"""Ranking known moves by what they do in a fight (``modules/move_ranking.py``), on small synthetic fights and on Henry's real prompt."""

from types import SimpleNamespace

from modules import move_ranking as mr


def kind(name="Normal", physical=True, weak_to=()):
    return SimpleNamespace(
        name=name,
        is_physical=physical,
        get_effectiveness_against=lambda other: 2.0 if getattr(other, "name", other) in weak_to else 1.0,
    )


def move(
    name,
    power=0,
    accuracy=1.0,
    effect="HIT",
    physical=True,
    pp=20,
    type_name="Normal",
    secondary=0.0,
    weak_to=(),
    tm_hm=None,
):
    return SimpleNamespace(
        name=name,
        base_power=power,
        accuracy=accuracy,
        effect=effect if power or effect != "HIT" else "NONE",
        pp=pp,
        type=kind(type_name, physical, weak_to),
        secondary_accuracy=secondary,
        tm_hm=tm_hm,
    )


def fighter(name, hp, speed, types=("Normal",)):
    return mr.Fighter(
        name,
        tuple(SimpleNamespace(name=t) for t in types),
        10,
        hp,
        SimpleNamespace(speed=speed, attack=10, defence=10),
        None,
    )


def damage(table):
    """``table[(attacker, move)]`` is the HP of one hit; unknown pairs do nothing."""

    def rng(mv, attacker, defender):
        hit = table.get((attacker.name, mv.name), 0)
        return hit, hit, hit * 2

    return rng


ME = fighter("Me", 100, 50)
FOE_FAST = fighter("Foe", 100, 80)
FOE_SLOW = fighter("Foe", 100, 20)


def opponent(foe=FOE_SLOW, moves=None, weight=1.0, heavy=False, label=None):
    return mr.Opponent(
        label or foe.name, foe, tuple(moves if moves is not None else (move("Foe Hit", 40),)), weight, heavy
    )


def value(my_moves, foe=FOE_SLOW, table=None, foe_moves=None):
    table = table or {}
    return mr.fight_value(my_moves, ME, opponent(foe, foe_moves), damage(table))


def test_an_attack_is_worth_its_accuracy():
    table = {("Me", "Sure"): 34, ("Me", "Shaky"): 34, ("Foe", "Foe Hit"): 20}
    sure, shaky = move("Sure", 40, 1.0), move("Shaky", 40, 0.5)
    assert value((sure,), table=table) > value((shaky,), table=table)


def test_a_move_that_changes_nothing_is_worth_nothing():
    table = {("Me", "Hit"): 30, ("Foe", "Foe Hit"): 20}
    hit = move("Hit", 40)
    assert value((hit, move("String Shot", effect="SPEED_DOWN")), foe=FOE_SLOW, table=table) == value(
        (hit,), foe=FOE_SLOW, table=table
    )


def test_a_speed_drop_costs_the_turn_it_takes_even_when_it_flips_the_order():
    """The flip saves exactly the hit that the setup turn cost, so it never pays in a one-on-one fight."""

    table = {("Me", "Hit"): 34, ("Foe", "Foe Hit"): 30}
    hit, string_shot = move("Hit", 40), move("String Shot", effect="SPEED_DOWN")
    assert value((hit, string_shot), foe=FOE_FAST, table=table) <= value((hit,), foe=FOE_FAST, table=table)


def test_harden_pays_for_a_sturdy_fighter_in_a_long_fight_and_not_for_a_frail_one_in_a_short_one():
    harden = move("Harden", effect="DEFENSE_UP")
    long_fight = {("Me", "Hit"): 12, ("Foe", "Foe Hit"): 10}  # eight attacks to win, hits of 10% of our HP
    hit = move("Hit", 40)
    sturdy = value((hit, harden), foe=FOE_FAST, table=long_fight)
    assert sturdy > value((hit,), foe=FOE_FAST, table=long_fight)
    short_fight = {("Me", "Hit"): 60, ("Foe", "Foe Hit"): 40}  # two attacks to win: the setup turn is never repaid
    assert value((hit, harden), foe=FOE_FAST, table=short_fight) <= value((hit,), foe=FOE_FAST, table=short_fight)


def test_sleep_pays_when_the_foe_hits_hard_and_the_fight_is_long():
    table = {
        ("Me", "Hit"): 25,
        ("Foe", "Foe Hit"): 25,
    }  # four attacks to win; the faster foe would land the fourth hit first
    hit, sleep = move("Hit", 40), move("Sleep Powder", effect="SLEEP", accuracy=0.75)
    assert value((hit, sleep), foe=FOE_FAST, table=table) > value((hit,), foe=FOE_FAST, table=table)


def test_a_draining_attack_can_beat_a_stronger_one_in_a_long_fight():
    table = {("Me", "Strong"): 12, ("Me", "Drain"): 10, ("Foe", "Foe Hit"): 14}
    strong, drain = move("Strong", 40), move("Drain", 20, effect="ABSORB")
    assert value((strong, drain), foe=FOE_SLOW, table=table) > value((strong,), foe=FOE_SLOW, table=table)


def test_a_pokemon_with_nothing_that_damages_cannot_win():
    assert value((move("Harden", effect="DEFENSE_UP"),), table={("Foe", "Foe Hit"): 10}) == -1.0


def hit_table():
    return {("Me", "Hit"): 30, ("Me", "Fire"): 30, ("Me", "Weak"): 10, ("Me", "New"): 60, ("Foe", "Foe Hit"): 20}


def choose(existing, new, pool, others=(), table=None):
    return mr.choose_replacement(existing, new, ME, pool, damage(table or hit_table()), others=others)


def test_the_move_the_set_misses_least_goes_first():
    hit = move("Hit", 40)
    useless = move("Useless", effect="SPEED_DOWN")
    harden = move("Harden", effect="DEFENSE_UP")
    fire = move("Fire", 40, type_name="Fire")
    new = move("New", 40, type_name="Water")
    result = choose((hit, useless, harden, fire), new, [opponent(FOE_SLOW)])
    forgotten = (hit, useless, harden, fire)[result.replacement_index].name if result.replacement_index < 4 else None
    assert forgotten == "Useless"


def test_the_only_super_effective_coverage_of_an_opponent_that_matters_is_protected():
    water = fighter("Rock", 100, 20, ("Rock",))
    grass = move("Grass Move", 40, type_name="Grass", weak_to=("Rock",))
    pool = [opponent(water, weight=1.0, heavy=True)]
    existing = (move("Hit", 40), move("Weak", 40), move("Other", 40), grass)
    protected = mr.protected_slots(existing, move("New", 40), [], pool, ME)
    assert 3 in protected
    # A teammate that already has a super-effective move releases the protection.
    teammate = (move("Mate Grass", 40, type_name="Grass", weak_to=("Rock",)),)
    assert 3 not in mr.protected_slots(existing, move("New", 40), [teammate], pool, ME)
    # So does a new move that covers the same opponent.
    assert 3 not in mr.protected_slots(existing, move("New", 40, type_name="Grass", weak_to=("Rock",)), [], pool, ME)


def test_hm_false_swipe_capture_status_and_the_only_attack_are_protected():
    hm = move("Cut", 50, tm_hm=SimpleNamespace(name="HM01"))
    swipe = move("False Swipe", 40, effect="FALSE_SWIPE")
    sleep = move("Sleep Powder", effect="SLEEP")
    pool = [opponent()]
    protected = mr.protected_slots((hm, swipe, sleep, move("Growl", effect="ATTACK_DOWN")), None, [], pool, ME)
    assert protected >= {0, 1, 2}
    only_attack = mr.protected_slots(
        (
            move("Tackle", 40),
            move("A", effect="SPEED_DOWN"),
            move("B", effect="DEFENSE_UP"),
            move("C", effect="ATTACK_DOWN"),
        ),
        None,
        [],
        pool,
        ME,
    )
    assert 0 in only_attack


def test_a_new_move_that_does_not_help_is_declined():
    weak = move("Weak", 10)
    result = mr.choose_replacement(
        (
            move("Hit", 40),
            move("A", effect="SPEED_DOWN"),
            move("B", effect="DEFENSE_UP"),
            move("Fire", 40, type_name="Fire"),
        ),
        weak,
        ME,
        [opponent()],
        damage(hit_table()),
    )
    assert result.replacement_index == 4 and "declined" in result.reason


def test_an_unmodelled_move_is_never_the_first_to_go():
    protect = move("Protect", effect="PROTECT")
    useless = move("Useless", effect="SPEED_DOWN")
    result = choose(
        (move("Hit", 40), protect, useless, move("Fire", 40, type_name="Fire")),
        move("New", 40, type_name="Water"),
        [opponent()],
    )
    assert result.replacement_index == 2  # the speed drop goes, not Protect
    assert not mr.is_modelled(protect) and mr.is_modelled(useless)


def test_empty_slots_duplicates_and_bans_and_an_empty_pool():
    hit = move("Hit", 40)
    assert mr.choose_replacement((hit, hit, hit), move("New", 40), ME, [opponent()], damage({})).replacement_index == 3
    full = (move("A", 40), move("B", 40), move("C", 40), move("D", 40))
    assert mr.choose_replacement(full, move("A", 40), ME, [opponent()], damage({})).replacement_index == 4
    assert (
        mr.choose_replacement(full, move("New", 40), ME, [opponent()], damage({}), banned=("New",)).replacement_index
        == 4
    )
    assert mr.choose_replacement(full, move("New", 40), ME, [], damage({})).replacement_index == 4


def test_henry_the_beautifly_forgets_string_shot_first_not_tackle():
    """Supervised run 221604: the old search forgot Tackle because only that set 'resolved' within its time limit."""

    from tools.move_ranking_report import fighter as real_fighter
    from tools.move_ranking_report import moves as real_moves
    from tools.move_ranking_report import opponent as real_opponent
    from modules import trainer_readiness as readiness
    from modules.pokemon import get_move_by_name

    current = real_moves("Tackle", "String Shot", "Poison Sting", "Harden")
    pool = [
        real_opponent("Roxanne Geodude", "Geodude", 14, 1.0, True),
        real_opponent("Roxanne Nosepass", "Nosepass", 15, 1.0, True),
        real_opponent("grunt Poochyena", "Poochyena", 11, 1.0, moves=("Tackle", "Howl", "Sand-attack")),
        real_opponent("wild Zigzagoon", "Zigzagoon", 5, 0.4),
        real_opponent("wild Wingull", "Wingull", 5, 0.3),
    ]
    result = mr.choose_replacement(
        current, get_move_by_name("Absorb"), real_fighter("Beautifly", 10), pool, readiness._damage_range
    )
    assert result.replacement_index == 1, result.reason
    ranked = mr.rank_known_moves(current, real_fighter("Beautifly", 10), pool, readiness._damage_range)
    assert ranked[-1][0] == "String Shot" and ranked[0][0] in ("Tackle", "Harden")
