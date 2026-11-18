"""One matchup's search is the expensive part of a trainer assessment: identical foes and unchanged members must not repeat it
(supervised run 8: Lyle's four Wurmples cost 24 searches for 6 answers, 25 s with the bot standing still)."""

from types import SimpleNamespace

import pytest

from modules import trainer_readiness as tr
from modules.battle_expectiminimax import SearchResultCategory
from modules.pokemon import get_move_by_name, get_species_by_name
from modules.trainer_checkpoints import TrainerCheckpoint, TrainerPokemon
from modules.trainer_readiness import TrainerReadinessMember, _neutral_stats


def member(index, species_name, level, hp=None):
    species = get_species_by_name(species_name)
    stats = _neutral_stats(species, level)
    moves = tuple(SimpleNamespace(move=get_move_by_name(name), pp=20) for name in ("Tackle", "Growl"))
    return TrainerReadinessMember(
        index, species_name, species_name, level, stats.hp if hp is None else hp, stats.hp, stats.speed, moves, stats
    )


def lyle():
    wurmple = TrainerPokemon("Wurmple", 3, ("Tackle", "String Shot"))
    return TrainerCheckpoint("rom:test:lyle", (24, 11), "trainer:(24, 11):9", "LYLE", (wurmple,) * 4)


@pytest.fixture
def searches(monkeypatch):
    """Count the real search entry point; every call settles at the short horizon (cacheable) unless told otherwise."""

    class Calls(list):
        behavior: dict

    tr.clear_live_assessment_cache()
    calls = Calls()
    behavior = {"cacheable": True}

    def fake(state, search_seconds, deep_budget=None, outcome=None):
        calls.append(state.player_party_index)
        if not behavior["cacheable"] and outcome is not None:
            outcome["cacheable"] = False
        return SimpleNamespace(
            category=SearchResultCategory.TERMINAL_COMPLETE,
            is_safe=True,
            complete=True,
            win_probability=1.0,
            loss_probability=0.0,
            catastrophic_probability=0.0,
            active_faint_probability=0.0,
            action_name="Tackle",
            budget_exhaustion=None,
            reason="",
            experience_utility=0.0,
            expected_experience=0.0,
            party_wipe_probability=0.0,
            run_loss_probability=0.0,
            projection_safe=False,
        )

    monkeypatch.setattr(tr, "_search_pre_battle_line", fake)
    calls.behavior = behavior
    yield calls
    tr.clear_live_assessment_cache()


def party():
    return (member(0, "Mudkip", 7), member(1, "Zigzagoon", 5), member(2, "Poochyena", 4))


def test_identical_foes_are_searched_once_per_member(searches):
    tr.assess_trainer_checkpoint(lyle(), party())
    assert sorted(searches) == [0, 1, 2]  # 4 identical Wurmples x 3 members would be 12


def test_only_the_member_whose_hp_changed_is_searched_again(searches):
    tr.assess_trainer_checkpoint(lyle(), party())
    searches.clear()
    changed = (party()[0], member(1, "Zigzagoon", 5, hp=3), party()[2])
    tr.assess_trainer_checkpoint(lyle(), changed)
    assert searches == [1]


def test_a_result_that_may_not_be_kept_is_still_shared_within_one_assessment(searches):
    searches.behavior["cacheable"] = False
    tr.assess_trainer_checkpoint(lyle(), party())
    assert sorted(searches) == [0, 1, 2]  # still once per member inside the assessment
    searches.clear()
    tr.assess_trainer_checkpoint(lyle(), party())
    assert sorted(searches) == [0, 1, 2]  # but a fresh assessment searches again


def test_a_different_experience_reward_is_a_different_line(searches):
    tr.assess_trainer_checkpoint(lyle(), party(), expected_exp=100)
    searches.clear()
    tr.assess_trainer_checkpoint(lyle(), party(), expected_exp=200)
    assert sorted(searches) == [0, 1, 2]


def test_the_search_is_not_cacheable_only_when_the_assessments_remaining_time_shaped_it(monkeypatch):
    class FakeSearch:
        def __init__(self, config):
            self.config = config

        def evaluate(self, state):
            return SimpleNamespace(category=SearchResultCategory.HORIZON_PROJECTION, complete=True, budget_exhaustion=None)

    monkeypatch.setattr(tr, "Expectiminimax", FakeSearch)
    monkeypatch.setattr(tr, "_horizon_line_is_sufficient", lambda result: False)
    for deep_allowance in ([0], [1]):  # denied deepening and a deeper search that could not settle are both remembered
        outcome: dict = {}
        tr._search_pre_battle_line(object(), None, deep_allowance, outcome)
        assert outcome.get("cacheable", True) is True

    timed: dict = {}

    class TimedOut(FakeSearch):
        def evaluate(self, state):
            return SimpleNamespace(category=SearchResultCategory.HORIZON_PROJECTION, complete=False, budget_exhaustion="time")

    monkeypatch.setattr(tr, "Expectiminimax", TimedOut)
    tr._search_pre_battle_line(object(), 0.5, [1], timed)  # the short search itself was cut by wall time
    assert timed.get("cacheable") is False

    spent: dict = {}
    monkeypatch.setattr(tr, "Expectiminimax", FakeSearch)
    monkeypatch.setattr(tr.time, "monotonic", iter([0.0, 5.0, 5.0, 5.0, 5.0]).__next__)  # no time left to deepen
    tr._search_pre_battle_line(object(), 1.0, [1], spent)
    assert spent.get("cacheable") is False
