from types import SimpleNamespace
from unittest.mock import patch

from modules.nuzlocke import training_support
from modules.nuzlocke.training_support import delivery_support, encounters_from_threats


def species(name):
    return SimpleNamespace(name=name)


def encounters(*pairs):
    return tuple(SimpleNamespace(species=species(name), encounter_rate=rate, max_level=5) for name, rate in pairs)


def finish_table(table):
    """can_finish_wild_fight stand-in: table[(member, species name)] -> bool/None."""

    return lambda member, wild, level, **_: table.get((member, wild.name))


def test_a_trainee_that_finishes_most_encounters_alone_is_supported():
    with patch.object(
        training_support, "can_finish_wild_fight", finish_table({("t", "A"): True, ("t", "B"): True, ("t", "C"): False})
    ):
        result = delivery_support("t", ["p"], encounters(("A", 40), ("B", 40), ("C", 20)))
    assert result.supports and result.solo_share == 0.8


def test_a_trainee_that_cannot_win_is_still_supported_when_a_partner_finishes_for_it():
    table = {("t", "A"): False, ("t", "B"): False, ("p", "A"): True, ("p", "B"): True}
    with patch.object(training_support, "can_finish_wild_fight", finish_table(table)):
        result = delivery_support("t", ["p"], encounters(("A", 50), ("B", 50)))
    assert result.supports and result.solo_share == 0 and result.covered_share == 1.0
    assert "partner" in result.reason


def test_neither_trainee_nor_partner_covering_half_means_unsupported():
    table = {("t", "A"): True, ("t", "B"): False, ("p", "B"): False}
    with patch.object(training_support, "can_finish_wild_fight", finish_table(table)):
        result = delivery_support("t", ["p"], encounters(("A", 30), ("B", 70)))
    assert not result.supports and "30%" in result.reason


def test_unmeasurable_fights_stay_supported():
    with patch.object(training_support, "can_finish_wild_fight", finish_table({})):
        assert delivery_support("t", ["p"], encounters(("A", 1))).supports


def test_no_encounters_is_supported():
    assert delivery_support("t", [], ()).supports


def test_threats_become_encounter_records():
    threat = SimpleNamespace(species=species("A"), weight=20, max_level=7)
    (record,) = encounters_from_threats([threat])
    assert (record.species.name, record.encounter_rate, record.max_level) == ("A", 20, 7)
