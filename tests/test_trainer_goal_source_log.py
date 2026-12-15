"""The engagement-selection log line records the trainer's clearance state in the campaign record and the ROM (round 15, FireRed Route 3)."""

from types import SimpleNamespace
from unittest.mock import patch

from modules.modes import campaign

TRAINER = "trainer:(3, 21):9"


def _overworld(rom_defeated):
    trigger = SimpleNamespace(affordance_id=TRAINER, trainer_defeated=rom_defeated)
    return SimpleNamespace(map_id=(3, 21), player_coordinates=(16, 6), triggers=(trigger,))


def _report(overworld, record, lines, unheld=TRAINER):
    campaign._last_reported_trainer_goal = None
    with patch.object(campaign.context, "campaign_defeated_trainer_ids", record, create=True), patch.object(
        campaign, "trainer_engagement_declined", return_value=False
    ), patch.object(campaign, "print_always", lambda produce: lines.append(produce())):
        campaign._report_trainer_goal_source(
            overworld,
            TRAINER,
            route_trainer_id=None,
            promoted_risk_trainer_id=TRAINER,
            static_facts=(),
            objective=SimpleNamespace(objective_id="obtain_encounter:1:1"),
            unheld=unheld,
        )


def test_a_cleared_trainer_is_logged_with_record_and_rom_state():
    lines = []
    _report(_overworld(True), {("trainer_affordance_id", TRAINER)}, lines)
    assert "record_defeated=True" in lines[0] and "rom_defeated=(True,)" in lines[0] and "held=False" in lines[0]
    assert "promoted_risk='trainer:(3, 21):9'" in lines[0]


def test_an_uncleared_trainer_and_a_sticky_hold_are_logged():
    lines = []
    _report(_overworld(False), set(), lines, unheld=None)
    assert "record_defeated=False" in lines[0] and "rom_defeated=(False,)" in lines[0] and "held=True" in lines[0]


def test_a_clearance_change_for_the_same_trainer_is_logged_again():
    lines = []
    campaign._last_reported_trainer_goal = None
    kwargs = dict(
        route_trainer_id=None,
        promoted_risk_trainer_id=None,
        static_facts=(),
        objective=SimpleNamespace(objective_id="x"),
    )
    with patch.object(campaign.context, "campaign_defeated_trainer_ids", set(), create=True), patch.object(
        campaign, "trainer_engagement_declined", return_value=False
    ), patch.object(campaign, "print_always", lambda produce: lines.append(produce())):
        campaign._report_trainer_goal_source(_overworld(False), TRAINER, **kwargs)
        campaign._report_trainer_goal_source(_overworld(False), TRAINER, **kwargs)
        campaign._report_trainer_goal_source(_overworld(True), TRAINER, **kwargs)
    assert len(lines) == 2
