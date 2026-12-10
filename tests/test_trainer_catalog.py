import unittest

from modules.trainer_catalog import (
    parse_trainer_catalog,
    resolve_trainerbattle_id,
    resolve_trainerbattle_id_from_script,
)


class TrainerCatalogTests(unittest.TestCase):
    def test_parse_default_party_records_and_names(self):
        table = bytearray(80)
        table[0] = 0
        table[1] = 7
        table[4:16] = b"Calvin\xff\x00\x00\x00\x00\x00"
        table[32:36] = (1).to_bytes(4, "little")
        table[36:40] = (0x08000100).to_bytes(4, "little")
        party = bytearray(8)
        party[2:4] = (5).to_bytes(2, "little")
        party[4:6] = (286).to_bytes(2, "little")

        records = parse_trainer_catalog(
            bytes(table),
            party_reader=lambda address, size: bytes(party[:size]) if address == 0x08000100 else b"",
            name_decoder=lambda value: value.split(b"\xff", 1)[0].decode("ascii"),
        )

        self.assertEqual(len(records), 2)
        self.assertEqual(records[0].name, "Calvin")
        self.assertEqual(records[0].party[0].species_index, 286)
        self.assertEqual(records[0].party[0].level, 5)
        self.assertEqual(records[0].party[0].held_item_index, 0)
        self.assertEqual(records[1].party, ())

    def test_trainer_items_are_read_from_the_record_and_empty_slots_dropped(self):
        table = bytearray(40)
        table[16:24] = (13).to_bytes(2, "little") * 2 + bytes(4)  # two Potions, two empty slots
        table[32:36] = (1).to_bytes(4, "little")
        table[36:40] = (0x08000100).to_bytes(4, "little")
        party = bytearray(8)
        party[2:4] = (5).to_bytes(2, "little")
        party[4:6] = (286).to_bytes(2, "little")

        records = parse_trainer_catalog(bytes(table), party_reader=lambda address, size: bytes(party[:size]))

        self.assertEqual(records[0].items, (13, 13))

    def test_parse_custom_moves_and_rejects_invalid_party(self):
        table = bytearray(40)
        table[0] = 1
        table[32:36] = (1).to_bytes(4, "little")
        table[36:40] = (0x08000200).to_bytes(4, "little")
        party = bytearray(14)
        party[2:4] = (8).to_bytes(2, "little")
        party[4:6] = (286).to_bytes(2, "little")
        for index, move in enumerate((33, 45, 0, 0)):
            party[6 + index * 2 : 8 + index * 2] = move.to_bytes(2, "little")

        records = parse_trainer_catalog(
            bytes(table),
            party_reader=lambda address, size: bytes(party[:size]),
        )

        self.assertEqual(records[0].party[0].moves, (33, 45, 0, 0))
        self.assertIsNone(resolve_trainerbattle_id(b"\x66\x5c\x3e\x01"))
        self.assertEqual(resolve_trainerbattle_id(b"\x5c\x3e\x01", catalog_size=400), 318)
        self.assertIsNone(resolve_trainerbattle_id(b"\x5c\x3e\x01", catalog_size=10))
        self.assertEqual(resolve_trainerbattle_id(b"\x5c\x03\x17\x02", catalog_size=855), 535)

    def test_parse_held_item_default_moves_without_inventing_custom_moves(self):
        table = bytearray(40)
        table[0] = 2  # held item, default moves
        table[32:36] = (1).to_bytes(4, "little")
        table[36:40] = (0x08000200).to_bytes(4, "little")
        party = bytearray(8)
        party[2:4] = (7).to_bytes(2, "little")
        party[4:6] = (288).to_bytes(2, "little")  # Zigzagoon
        party[6:8] = (110).to_bytes(2, "little")  # held item, not a move

        records = parse_trainer_catalog(
            bytes(table),
            party_reader=lambda _address, size: bytes(party[:size]),
        )

        assert records[0] is not None
        assert records[0].party[0].held_item_index == 110
        assert records[0].party[0].moves == ()

    def test_parse_tries_compatible_layout_when_primary_party_reader_rejects_it(self):
        table = bytearray(40)
        table[0] = 1
        table[32:36] = (1).to_bytes(4, "little")
        table[36:40] = (0x08000300).to_bytes(4, "little")
        party = bytearray(14)
        party[2:4] = (8).to_bytes(2, "little")
        party[4:6] = (286).to_bytes(2, "little")
        for index, move in enumerate((33, 45, 0, 0)):
            party[6 + index * 2 : 8 + index * 2] = move.to_bytes(2, "little")

        records = parse_trainer_catalog(
            bytes(table),
            party_reader=lambda _address, size: bytes(party) if size == 14 else b"",
        )

        assert records[0] is not None
        assert records[0].party[0].moves == (33, 45, 0, 0)

    def test_resolve_wrapper_trainerbattle_beyond_short_prefix(self):
        script = b"\x01" * 96 + b"\x5c\x03\x17\x02"
        self.assertEqual(resolve_trainerbattle_id_from_script(script, catalog_size=855), 535)


SIZES = (8, 16, 8, 16)


def _table_with(flags: int, count: int = 1, pointer: int = 0x08000100) -> bytes:
    table = bytearray(40)
    table[0] = flags
    table[32:36] = count.to_bytes(4, "little")
    table[36:40] = pointer.to_bytes(4, "little")
    return bytes(table)


def _entry(size: int, *, iv=0, level=20, species=286, item=None, moves=None) -> bytes:
    entry = bytearray(size)
    entry[0:2] = iv.to_bytes(2, "little")
    entry[2:4] = level.to_bytes(2, "little")
    entry[4:6] = species.to_bytes(2, "little")
    if item is not None:
        entry[6:8] = item.to_bytes(2, "little")
    if moves is not None:
        offset = 8 if item is not None else 6
        for index, move in enumerate(moves):
            entry[offset + 2 * index : offset + 2 * index + 2] = move.to_bytes(2, "little")
    return bytes(entry)


def _strict(table: bytes, blob: bytes, sizes=SIZES):
    return parse_trainer_catalog(
        table, party_reader=lambda address, size: blob[:size] if address == 0x08000100 else b"", entry_sizes=sizes
    )


class StrictCatalogTests(unittest.TestCase):
    def test_a_custom_moves_entry_is_sixteen_bytes_with_the_moves_at_six_and_nonzero_ivs_survive(self):
        blob = _entry(16, iv=50, level=24, species=28, moves=(91, 163, 28, 40))
        trainer = _strict(_table_with(1), blob)[0]
        self.assertEqual(
            (trainer.party[0].species_index, trainer.party[0].level, trainer.party[0].moves),
            (28, 24, (91, 163, 28, 40)),
        )

    def test_flag_three_has_the_item_at_six_and_the_moves_at_eight(self):
        blob = _entry(16, species=100, item=50, moves=(33, 45, 0, 0))
        pokemon = _strict(_table_with(3), blob)[0].party[0]
        self.assertEqual((pokemon.held_item_index, pokemon.moves), (50, (33, 45, 0, 0)))

    def test_a_two_member_custom_moves_party_reads_the_second_entry_at_sixteen_bytes(self):
        blob = _entry(16, species=28, level=24, moves=(91, 0, 0, 0)) + _entry(
            16, species=29, level=26, moves=(1, 2, 3, 4)
        )
        party = _strict(_table_with(1, count=2), blob)[0].party
        self.assertEqual([(p.species_index, p.level) for p in party], [(28, 24), (29, 26)])

    def test_out_of_range_fields_reject_the_trainer_instead_of_guessing(self):
        for blob in (
            _entry(8, level=201),
            _entry(8, level=0),
            _entry(8, species=0),
            _entry(8, species=440),
            _entry(8, iv=256),
        ):
            self.assertIsNone(_strict(_table_with(0), blob)[0])
        self.assertIsNone(_strict(_table_with(1), _entry(16, moves=(355, 0, 0, 0)))[0])
        self.assertIsNone(_strict(_table_with(2), _entry(8, item=377))[0])

    def test_an_unverified_layout_is_no_record(self):
        self.assertIsNone(_strict(_table_with(1), _entry(16), sizes=(8, None, 8, 16))[0])
        self.assertIsNotNone(_strict(_table_with(0), _entry(8), sizes=(8, None, 8, 16))[0])

    def test_an_array_that_would_run_into_the_next_one_is_rejected(self):
        first = _table_with(1, pointer=0x08000100)
        second = _table_with(0, pointer=0x08000108)  # only eight bytes after the first array, which needs sixteen
        table = first + second
        blob = _entry(16, species=28)
        records = parse_trainer_catalog(
            table,
            party_reader=lambda address, size: blob[:size] if address == 0x08000100 else _entry(8)[:size],
            entry_sizes=SIZES,
        )
        self.assertIsNone(records[0])
        self.assertIsNotNone(records[1])


if __name__ == "__main__":
    unittest.main()
