"""Bide and Nature Power are usable in the campaign planner (run 123032: a Seedot with only those attacks was never sent in)."""

from types import SimpleNamespace

from modules.battle_move_resolution import effective_banned_moves, resolve_nature_power

BANNED = [
    "None",
    "Bide",
    "Nature Power",
    "Counter",
    "Snore",
    "Roar",
    "Perish Song",
    "Memento",
    "Explosion",
    "False Swipe",
]


def test_bide_and_nature_power_leave_the_ban_list_and_the_rest_stays():
    banned = effective_banned_moves(BANNED)
    assert "Bide" not in banned and "Nature Power" not in banned
    assert {"Snore", "None", "Roar", "Perish Song", "Memento"} <= banned
    # modelled in the campaign planner (owner, 2026-12-04)
    assert not {"False Swipe", "Counter", "Explosion"} & banned


def nature_power():
    return SimpleNamespace(name="Nature Power", effect="NATURE_POWER", base_power=0)


def table(*move_ids):
    return b"".join(int(i).to_bytes(2, "little") for i in move_ids)


def reader(terrain, moves):
    def read_symbol(name, *_):
        return bytes([terrain]) if name == "gBattleTerrain" else table(*moves)

    return read_symbol


MOVES = {
    10: SimpleNamespace(name="Swift", effect="HIT", base_power=60),
    20: SimpleNamespace(name="Rock Slide", effect="HIT", base_power=75),
}


def test_nature_power_becomes_the_terrain_move_from_the_rom_table():
    # ten terrains; terrain 3 maps to move id 20, terrain 0 to move id 10
    ids = [10, 10, 10, 20, 10, 10, 10, 10, 10, 10]
    assert (
        resolve_nature_power(nature_power(), read_symbol=reader(3, ids), move_by_index=MOVES.__getitem__).name
        == "Rock Slide"
    )
    assert (
        resolve_nature_power(nature_power(), read_symbol=reader(0, ids), move_by_index=MOVES.__getitem__).name
        == "Swift"
    )


def test_an_unreadable_terrain_or_table_leaves_nature_power_unusable():
    ids = [10] * 10
    assert resolve_nature_power(nature_power(), read_symbol=reader(99, ids), move_by_index=MOVES.__getitem__) is None

    def broken(name, *_):
        raise KeyError(name)

    assert resolve_nature_power(nature_power(), read_symbol=broken, move_by_index=MOVES.__getitem__) is None


def test_other_moves_are_returned_unchanged():
    tackle = SimpleNamespace(name="Tackle", effect="HIT", base_power=35)
    assert resolve_nature_power(tackle) is tackle
