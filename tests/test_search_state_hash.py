import dataclasses
import pickle

from modules.battle_expectiminimax import SearchMove, SearchState


def move(index=0, damage=5):
    return SearchMove(index, "Tackle", damage, damage + 1)


def state(**changes):
    values = dict(
        player_hp=20,
        player_max_hp=20,
        opponent_hp=15,
        opponent_max_hp=15,
        player_moves=(move(),),
        opponent_moves=(move(1),),
    )
    values.update(changes)
    return SearchState(**values)


def test_equal_states_hash_equal_and_the_value_is_stable():
    first, second = state(), state()
    assert first == second and hash(first) == hash(second) == hash(first)
    assert {first: 1}[second] == 1


def test_a_changed_state_is_a_different_key():
    first = state()
    hash(first)
    changed = dataclasses.replace(first, player_hp=19)
    assert changed != first and changed not in {first}
    assert hash(changed) == hash(state(player_hp=19))


def test_the_cached_hash_takes_no_part_in_equality_or_repr():
    first, second = state(), state()
    hash(first)  # only the first has the value cached
    assert first == second and "_hash_cache" not in repr(first)


def test_an_unpickled_state_forgets_the_cached_hash():
    first = state()
    hash(first)
    revived = pickle.loads(pickle.dumps(first))
    assert revived == first
    assert revived._hash_cache is None  # a hash from another process would not match a state built here
    assert hash(revived) == hash(first)  # same process: same value once recomputed


def test_the_fast_copy_does_not_inherit_the_cached_hash():
    from modules.battle_expectiminimax import replace as fast_replace

    first = state()
    hash(first)
    changed = fast_replace(first, player_hp=7)
    assert changed._hash_cache is None
    assert hash(changed) == hash(state(player_hp=7)) and hash(changed) != hash(first)
    same = fast_replace(first)
    assert same == first and hash(same) == hash(first)
