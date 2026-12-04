"""A member with no attack is a tag-only trainee, not an excluded one (run 131851: Silcoon left at Lv6 while five attackers reached the cap)."""

from types import SimpleNamespace

from modules.nuzlocke.tag_only import has_attack, is_tag_only, move_can_attack

BANNED = ["None", "Bide", "Nature Power", "Counter", "Snore"]


def learned(name, power, effect="HIT", pp=10):
    return SimpleNamespace(move=SimpleNamespace(name=name, base_power=power, effect=effect), pp=pp)


def member(*moves, hp=20, egg=False):
    return SimpleNamespace(moves=tuple(moves), current_hp=hp, is_egg=egg)


def test_a_harden_only_member_is_tag_only_and_a_member_with_tackle_is_not():
    assert is_tag_only(member(learned("Harden", 0, "DEFENSE_UP")), BANNED)
    assert not is_tag_only(member(learned("Harden", 0), learned("Tackle", 35)), BANNED)


def test_bide_and_nature_power_count_as_attacks_even_though_the_shared_list_bans_them():
    assert has_attack(member(learned("Bide", 1, "BIDE")), BANNED)
    assert has_attack(member(learned("Nature Power", 0, "NATURE_POWER")), BANNED)
    assert not is_tag_only(member(learned("Growth", 0), learned("Bide", 1, "BIDE")), BANNED)


def test_other_banned_moves_still_do_not_count_and_pp_matters():
    assert not move_can_attack(learned("Snore", 40), BANNED)
    assert not move_can_attack(learned("Tackle", 35, pp=0), BANNED)
    assert not move_can_attack(None, BANNED)


def test_a_fainted_member_or_an_egg_is_not_a_tag_trainee():
    assert not is_tag_only(member(learned("Harden", 0), hp=0), BANNED)
    assert not is_tag_only(member(learned("Harden", 0), egg=True), BANNED)
