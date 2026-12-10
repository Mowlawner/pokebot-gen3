"""``rival_route22_fight``: always, never, or a draw the bot makes once and keeps."""

import random

import pytest

from modules.config.schemas_v1 import NuzlockeRules
from modules.nuzlocke.optional_fight_policy import FightDecisions, validate_fight_setting
from modules.nuzlocke.rule_config import CampaignRulesConfig


def test_always_and_never_do_not_draw_or_persist(tmp_path):
    store = FightDecisions(tmp_path / "optional_fights.json")
    assert store.should_fight("rival_route22", "always") is True
    assert store.should_fight("rival_route22", "never") is False
    assert not (tmp_path / "optional_fights.json").exists()


def test_random_is_drawn_once_announced_and_kept_across_restarts(tmp_path):
    path = tmp_path / "optional_fights.json"
    seen = []
    first = FightDecisions(path)
    answer = first.should_fight(
        "rival_route22", "random", random.Random(3), lambda key, value: seen.append((key, value))
    )
    assert seen == [("rival_route22", answer)]
    # asked again, with a different random stream: the answer does not change and is not announced again
    assert (
        first.should_fight("rival_route22", "random", random.Random(99), lambda key, value: seen.append((key, value)))
        is answer
    )
    assert len(seen) == 1
    assert (
        FightDecisions(path).should_fight("rival_route22", "random", random.Random(99)) is answer
    )  # a restart keeps it


def test_random_draws_both_answers_over_many_runs():
    answers = {FightDecisions().should_fight("rival_route22", "random", random.Random(seed)) for seed in range(40)}
    assert answers == {True, False}


def test_a_corrupt_file_is_a_fresh_run(tmp_path):
    path = tmp_path / "optional_fights.json"
    path.write_text("not json")
    assert isinstance(FightDecisions(path).should_fight("rival_route22", "random", random.Random(1)), bool)


def test_settings_are_validated_and_the_default_is_random():
    assert validate_fight_setting(" Random ") == "random"
    with pytest.raises(ValueError):
        validate_fight_setting("sometimes")
    assert NuzlockeRules().rival_route22_fight == "random" and CampaignRulesConfig().rival_route22_fight == "random"
    assert NuzlockeRules(rival_route22_fight="never").rival_route22_fight == "never"
    with pytest.raises(Exception):
        NuzlockeRules(rival_route22_fight="sometimes")
    assert CampaignRulesConfig.from_names((), rival_route22_fight="Always").rival_route22_fight == "always"
