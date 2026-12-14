"""Why was this trainer assessed again? (live run 54: one trainer, three assessments, 13-16 s each, and nothing in the log said what changed)"""

from modules.trainer_readiness import describe_key_change

CHECKPOINT = ("rom:BPEE0:280", (("Shroomish", 9, ("Absorb",)),))


def member(species="Wurmple", level=6, max_hp=23, speed=10, moves=("Tackle",), hp=23, stats=(23, 8, 6, 10, 5, 5)):
    return (species, level, max_hp, speed, moves, hp, stats)


def key(party=None, exp=0, ratio=0.5, pc=(), checkpoint=CHECKPOINT):
    return (checkpoint, tuple(party or (member(), member("Lotad", hp=22, max_hp=22))), exp, ratio, pc)


def test_equal_keys_and_a_first_assessment_say_nothing():
    assert describe_key_change(key(), key()) == []
    assert describe_key_change(None, key()) == []


def test_a_hit_point_change_names_the_slot_and_the_numbers():
    changed = key(party=(member(hp=9), member("Lotad", hp=22, max_hp=22)))
    assert describe_key_change(key(party=(member(hp=13), member("Lotad", hp=22, max_hp=22))), changed) == [
        "slot0 Wurmple current_hp 13->9"
    ]


def test_a_reordered_party_shows_as_changes_in_both_slots():
    a = key(party=(member(), member("Lotad", hp=22, max_hp=22)))
    b = key(party=(member("Lotad", hp=22, max_hp=22), member()))
    changes = describe_key_change(a, b)
    assert any(c.startswith("slot0") for c in changes) and any(c.startswith("slot1") for c in changes)


def test_the_non_party_inputs_are_named_too():
    assert describe_key_change(key(ratio=0.5), key(ratio=0.9)) == ["required_hp_ratio 0.5->0.9"]
    assert describe_key_change(key(exp=0), key(exp=176)) == ["expected_exp 0->176"]
    assert describe_key_change(key(pc=()), key(pc=((1, "Zigzagoon", 5, 19, 19, ("Tackle",)),))) == ["pc candidates"]
    assert describe_key_change(key(), key(checkpoint=("rom:BPEE0:280", ()))) == ["checkpoint roster"]
    assert describe_key_change(key(), key(party=(member(),))) == ["party size 2->1"]
