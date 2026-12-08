from types import SimpleNamespace

import pytest

from modules.nuzlocke.trainer_ceiling import (
    boss_roster_max_level,
    clear_trainer_ceiling_cache,
    next_milestone_ceiling,
)


@pytest.fixture(autouse=True)
def fresh():
    clear_trainer_ceiling_cache()
    yield
    clear_trainer_ceiling_cache()


def boss_progression(name):
    definition = None if name is None else SimpleNamespace(display_name=name)
    return lambda facts: SimpleNamespace(active_boss=definition)


ROSTERS = {"Brock": 14, "Roxanne": 15}


def test_the_ceiling_is_the_next_milestones_top_roster_level():
    assert next_milestone_ceiling(None, boss_progression("Brock"), ROSTERS.get) == 14
    assert next_milestone_ceiling(None, boss_progression("Roxanne"), ROSTERS.get) == 15


def test_no_milestone_left_means_no_ceiling():
    assert next_milestone_ceiling(None, boss_progression(None), ROSTERS.get) is None


def test_an_unresolved_roster_gives_none():
    assert next_milestone_ceiling(None, boss_progression("Misty"), ROSTERS.get) is None


def test_an_unknown_boss_progression_gives_none():
    def broken(facts):
        raise KeyError("fact")

    assert next_milestone_ceiling(None, broken, ROSTERS.get) is None


def test_the_roster_comes_from_the_rom_trainer_catalog_by_name():
    catalog = (
        SimpleNamespace(name="GARY", party=(SimpleNamespace(level=5),)),
        SimpleNamespace(name="BROCK", party=(SimpleNamespace(level=12), SimpleNamespace(level=14))),
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("modules.trainer_catalog.active_trainer_catalog", lambda: catalog)
        assert boss_roster_max_level("Brock") == 14
        assert boss_roster_max_level("Nobody") is None
