"""A declined trainer is dropped from the selection for encounter objectives too (rounds 15 and 17, FireRed Route 3, trainer 9)."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from modules.modes import campaign

TRAINER = "trainer:(3, 21):9"


@pytest.mark.parametrize("objective_id", ["prepare_misty", "obtain_encounter:1:1"])
def test_a_declined_trainer_is_not_selected(objective_id):
    with patch.object(campaign, "trainer_engagement_declined", return_value=True):
        assert campaign._without_declined_trainer(SimpleNamespace(objective_id=objective_id), TRAINER) is None


@pytest.mark.parametrize("objective_id", ["prepare_misty", "obtain_encounter:1:1"])
def test_a_trainer_that_is_not_declined_is_kept(objective_id):
    with patch.object(campaign, "trainer_engagement_declined", return_value=False):
        assert campaign._without_declined_trainer(SimpleNamespace(objective_id=objective_id), TRAINER) == TRAINER


def test_other_objectives_and_no_selection_are_untouched():
    with patch.object(campaign, "trainer_engagement_declined", return_value=True):
        assert campaign._without_declined_trainer(SimpleNamespace(objective_id="defeat_brock"), TRAINER) == TRAINER
        assert campaign._without_declined_trainer(SimpleNamespace(objective_id="obtain_encounter:1:1"), None) is None
