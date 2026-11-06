from types import SimpleNamespace

import pytest

from modules.nuzlocke.campaign_state import FactStatus
from modules.nuzlocke.trainer_ceiling import clear_trainer_ceiling_cache, next_mandatory_trainer_ceiling


@pytest.fixture(autouse=True)
def fresh():
    clear_trainer_ceiling_cache()
    yield
    clear_trainer_ceiling_cache()


def checkpoint(cid, fact, levels=(), mandatory=True):
    return SimpleNamespace(
        checkpoint_id=cid,
        clearance_fact=fact,
        mandatory=mandatory,
        party=tuple(SimpleNamespace(level=level) for level in levels),
    )


def facts(**cleared):
    return SimpleNamespace(
        **{name: SimpleNamespace(status=FactStatus.KNOWN, value=value) for name, value in cleared.items()}
    )


CHAIN = (
    checkpoint("rival", "rival_done", (5,)),
    checkpoint("grunt", "grunt_done", (7, 9)),
)


def test_first_uncleared_mandatory_trainer_sets_the_ceiling_from_its_top_level():
    assert next_mandatory_trainer_ceiling(facts(rival_done=False, grunt_done=False), CHAIN) == 5


def test_cleared_trainers_are_skipped():
    assert next_mandatory_trainer_ceiling(facts(rival_done=True, grunt_done=False), CHAIN) == 9


def test_everything_cleared_means_no_ceiling():
    assert next_mandatory_trainer_ceiling(facts(rival_done=True, grunt_done=True), CHAIN) is None


def test_unknown_clearance_is_not_treated_as_cleared():
    unknown = SimpleNamespace(rival_done=SimpleNamespace(status=FactStatus.UNKNOWN, value=None))
    assert next_mandatory_trainer_ceiling(unknown, CHAIN) == 5


def test_an_unresolved_roster_gives_none_and_does_not_skip_ahead():
    chain = (checkpoint("rival", "rival_done", ()), checkpoint("grunt", "grunt_done", (9,)))
    assert next_mandatory_trainer_ceiling(facts(rival_done=False), chain, resolver=lambda c: None) is None


def test_a_roster_can_come_from_the_resolver():
    chain = (checkpoint("rival", "rival_done", ()),)
    resolver = lambda c: SimpleNamespace(party=(SimpleNamespace(level=6),))
    assert next_mandatory_trainer_ceiling(facts(rival_done=False), chain, resolver=resolver) == 6


def test_non_mandatory_checkpoints_are_ignored():
    chain = (checkpoint("optional", "x", (20,), mandatory=False), checkpoint("rival", "rival_done", (5,)))
    assert next_mandatory_trainer_ceiling(facts(rival_done=False), chain) == 5
