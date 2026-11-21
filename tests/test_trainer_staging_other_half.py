"""A promoted trainer standing in another walking area of the player's map gets a staging tile the approach can reach (live run 33).

Run 33 mounted the promotion loop for Winston (Route 104 north half) while the bot stood in the south half: no staging tile was reachable
inside the south half's own world, the helper returned ``None`` and the loop deferred forever, standing still for 180 s.
ROM and static map build needed (emulator tier).
"""

import pytest

pytestmark = pytest.mark.emulator

R104 = (0, 19)
WINSTON = "trainer:(0, 19):25"


@pytest.fixture(scope="module")
def booted():
    try:
        from tools.profile_map_build import boot

        boot("diag_prep1_20261105")
    except Exception as error:
        pytest.skip(f"emulator boot unavailable: {error}")


def _world(start):
    from dataclasses import replace

    from modules.map import get_map_metadata
    from modules.map_path import Direction
    from modules.navigation import NavigationWorld
    from modules.overworld import OverworldObservation, _static_map_observations, prewarm_static_map_observation, static_trainer_blocked_coordinates
    from tests.test_woods_exit_selection import _with_trainer_triggers

    prewarm_static_map_observation(R104)
    static = _static_map_observations[R104]
    observation = _with_trainer_triggers(
        OverworldObservation(
            map_id=R104, player_coordinates=start, facing=Direction.South, controllable=True, tiles=static.tiles, warps=static.warps,
            objects=(), triggers=static.triggers, transitions=static.transitions, player_elevation=3, player_current_elevation=3,
        )
    )
    return NavigationWorld.from_overworld(
        replace(observation, dynamic_blocked_coordinates=static_trainer_blocked_coordinates(R104, get_map_metadata(R104)))
    )


def _staging(start):
    from modules.goals import GoalConstraints, TrainerMode
    from modules.navigation import resolve_trainer_engagement_plan
    from modules.nuzlocke.campaign_controller import CampaignController

    world = _world(start)
    plan = resolve_trainer_engagement_plan(world, WINSTON)
    constraints = GoalConstraints(trainer_mode=TrainerMode.AVOID, avoid_trainer_ids=frozenset({WINSTON}))
    return CampaignController._trainer_staging_location(world, WINSTON, plan, start=(R104, start), constraints=constraints)


@pytest.mark.parametrize("start", [(12, 42), (39, 63), (27, 55)])
def test_a_trainer_in_the_north_half_gets_a_staging_tile_from_the_south_half(booted, start):
    staging = _staging(start)
    assert staging is not None, f"no staging tile from {start}: the exposure loop would defer forever"
    assert staging[0] == R104 and staging[1][1] < 30, "the staging tile is in the north half, beside Winston's sight line"


def test_a_trainer_in_the_same_half_still_uses_the_local_choice(booted):
    staging = _staging((30, 22))
    assert staging is not None and staging[0] == R104


# --- the deferral is visible in the normal log (not only in a trace) -------------------------------------------------------------

def test_a_long_deferral_is_noted_once_and_a_longer_one_flagged_once():
    from modules.nuzlocke.campaign_controller import _ExposureDeferralLog

    log = _ExposureDeferralLog()
    notes = [log.deferred() for _ in range(_ExposureDeferralLog.STUCK_FRAMES + 50)]
    assert [(frame + 1, note) for frame, note in enumerate(notes) if note] == [
        (_ExposureDeferralLog.NOTE_FRAMES, "deferred"),
        (_ExposureDeferralLog.STUCK_FRAMES, "stuck"),
    ]


def test_finding_a_staging_tile_resets_the_count():
    from modules.nuzlocke.campaign_controller import _ExposureDeferralLog

    log = _ExposureDeferralLog()
    for _ in range(_ExposureDeferralLog.NOTE_FRAMES - 1):
        log.deferred()
    log.reset()
    assert log.deferred() is None and log.frames == 1


def test_the_exposure_loop_reports_a_deferral_with_an_always_on_record():
    """Structural: the loop's deferred branch prints (not only traces) the deferral."""

    import inspect

    from modules.nuzlocke import campaign_controller

    source = inspect.getsource(campaign_controller.CampaignController._trainer_exposure_tactical_loop)
    block = source[source.index("state='deferred'"):][:1500]
    assert "print_always(" in block and "CAMPAIGN_TRAINER_EXPOSURE_DEFERRED" in block and "deferral_log.reset()" in source
