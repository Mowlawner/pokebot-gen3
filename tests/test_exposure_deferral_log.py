"""A long deferral of the trainer-exposure loop is in the normal log, not only in a trace (live run 33 left only a supervisor stall)."""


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
    block = source[source.index("state='deferred'") :][:1500]
    assert (
        "print_always(" in block and "CAMPAIGN_TRAINER_EXPOSURE_DEFERRED" in block and "deferral_log.reset()" in source
    )
