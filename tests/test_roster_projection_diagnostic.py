from types import SimpleNamespace

from modules.nuzlocke import roster_projection_diagnostic as diag
from modules.pokemon import get_species_by_index, get_species_by_name

IVS = SimpleNamespace(hp=31, attack=31, defence=31, speed=31, special_attack=31, special_defence=31)
EVS = SimpleNamespace(hp=0, attack=0, defence=0, speed=0, special_attack=0, special_defence=0)


def pokemon(name="Treecko", level=9):
    from modules.pokemon import get_move_by_name

    return SimpleNamespace(
        species=get_species_by_name(name),
        nickname=name,
        level=level,
        ivs=IVS,
        evs=EVS,
        nature=SimpleNamespace(modifiers={}),
        personality_value=3 << 16,
        moves=[SimpleNamespace(move=get_move_by_name("Pound"))],
    )


def test_a_roster_is_assessed_once_and_not_again_until_it_changes(monkeypatch):
    diag.reset()
    submitted = []

    class Inline:
        def submit(self, fn, *args):
            submitted.append(args)
            diag._in_flight = False  # the worker finished at once

    monkeypatch.setattr(diag, "_executor", Inline())
    checkpoint = SimpleNamespace(checkpoint_id="boss")
    party = [pokemon("Treecko", 9), pokemon("Torchic", 8)]
    assert diag.report_in_background(checkpoint, 15, party, [], get_species_by_index, now=lambda: 1e9)
    assert not diag.report_in_background(
        checkpoint, 15, party, [], get_species_by_index, now=lambda: 1e9 + 500
    )  # the same roster
    levelled = [pokemon("Treecko", 10), pokemon("Torchic", 8)]  # a level-up changes nothing at the cap: the same roster
    assert not diag.report_in_background(checkpoint, 15, levelled, [], get_species_by_index, now=lambda: 1e9 + 550)
    changed = party + [pokemon("Wurmple", 5)]  # a new member is a different roster
    assert diag.report_in_background(checkpoint, 15, changed, [], get_species_by_index, now=lambda: 1e9 + 600)
    assert len(submitted) == 2
    diag.reset()


def test_it_waits_between_assessments_and_while_one_is_running(monkeypatch):
    diag.reset()

    class Slow:
        def submit(self, fn, *args):
            pass  # never finishes: the flag stays set

    monkeypatch.setattr(diag, "_executor", Slow())
    checkpoint = SimpleNamespace(checkpoint_id="boss")
    assert diag.report_in_background(checkpoint, 15, [pokemon()], [], get_species_by_index, now=lambda: 1e9)
    assert not diag.report_in_background(
        checkpoint, 15, [pokemon("Torchic")], [], get_species_by_index, now=lambda: 1e9 + 1000
    )  # still in flight
    diag.reset()
    diag._last_finished = 1e9
    assert not diag.report_in_background(
        checkpoint, 15, [pokemon()], [], get_species_by_index, now=lambda: 1e9 + diag.MIN_SECONDS_BETWEEN - 1
    )
    diag.reset()


def test_without_a_cap_or_a_checkpoint_nothing_starts():
    diag.reset()
    assert not diag.report_in_background(None, 15, [pokemon()], [], get_species_by_index)
    assert not diag.report_in_background(SimpleNamespace(), None, [pokemon()], [], get_species_by_index)
    diag.reset()
