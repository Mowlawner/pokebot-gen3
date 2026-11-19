"""ROM double-battle flag, partner choice and second-slot position."""

from types import SimpleNamespace

from modules.modes.util.lead_rotation import second_battle_slot
from modules.trainer_catalog import parse_trainer_catalog
from modules.trainer_readiness import TrainerLeadAssessment, choose_double_battle_partner


def _record(*, double: bool) -> bytes:
    record = bytearray(40)
    record[4:16] = b"Gina\xff\x00\x00\x00\x00\x00\x00\x00"
    # struct Trainer: doubleBattle is the bool8 at offset 24, after trainerName[12] and items[4].
    record[24] = 1 if double else 0
    record[28:32] = (1).to_bytes(4, "little")
    record[32:36] = (1).to_bytes(4, "little")
    record[36:40] = (0x08000100).to_bytes(4, "little")
    return bytes(record)


def _parse(table: bytes):
    party = bytearray(8)
    party[2:4] = (6).to_bytes(2, "little")
    party[4:6] = (286).to_bytes(2, "little")
    return parse_trainer_catalog(
        table,
        party_reader=lambda address, size: bytes(party[:size]) if address == 0x08000100 else b"",
        name_decoder=lambda value: value.split(b"\xff", 1)[0].decode("ascii"),
    )


def test_rom_double_flag_is_read_from_the_trainer_record():
    records = _parse(_record(double=True) + _record(double=False))
    assert [record.double_battle for record in records] == [True, False]
    # The neighbouring AI flags must not be mistaken for the flag.
    assert records[0].ai_flags == 1


def _assessment(index, *, safe=True, win=1.0, faint=0.0, source="party"):
    return TrainerLeadAssessment(
        party_index=index,
        name=f"m{index}",
        source=source,
        lines=(),
        complete=True,
        safe=safe,
        minimum_win_probability=win,
        maximum_faint_probability=faint,
        recommended_action=None,
    )


def test_partner_is_the_best_ranked_other_party_member():
    assessments = (
        _assessment(0, win=0.99),
        _assessment(1, win=0.80),
        _assessment(2, win=0.95),
        _assessment(3, safe=False, win=1.0),
    )
    assert choose_double_battle_partner(assessments, 0) == 2


def test_partner_never_a_pc_candidate_and_none_without_company():
    assessments = (_assessment(0), _assessment(-1, source="pc"))
    assert choose_double_battle_partner(assessments, 0) is None


def _member(hp, egg=False):
    return SimpleNamespace(current_hp=hp, is_egg=egg)


def test_second_battle_slot_is_the_next_living_member_after_the_lead():
    assert second_battle_slot([_member(10), _member(8), _member(5)]) == 1
    assert second_battle_slot([_member(0), _member(8), _member(0), _member(5)]) == 3
    assert second_battle_slot([_member(10), _member(8, egg=True), _member(5)]) == 2
    assert second_battle_slot([_member(10)]) is None
