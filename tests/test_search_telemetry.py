from unittest.mock import patch

from modules import navigation, search_telemetry
from modules.stutter_trace import suppress_background_instrumentation


def test_summary_without_a_tally_says_so():
    search_telemetry._state.__dict__.pop("data", None)
    assert search_telemetry.summary() == "search_stats=none"


def test_the_tally_counts_searches_nodes_maps_and_yields():
    search_telemetry.begin()
    search_telemetry.note_search((0, 19), 500, 7.0)
    search_telemetry.note_search((0, 19), 300, 2.0)
    search_telemetry.note_search((0, 16), 9000, 40.0)
    search_telemetry.note_yield(1.2)
    text = search_telemetry.summary()
    assert "local_searches=3" in text
    assert "expanded=9800" in text
    assert "yields=1" in text
    assert "slowest_map=(0, 16)" in text
    assert "distinct_start_maps=2" in text
    assert "(0, 19)x2" in text


def test_a_worker_search_yields_by_elapsed_work_not_by_node_count():
    sleeps = []
    navigation._yield_state.__dict__.clear()
    with suppress_background_instrumentation(), patch.object(navigation, "sleep", side_effect=sleeps.append):
        search_telemetry.begin()
        for expanded in range(1, 20001):
            navigation.GoalAwareNavigator._yield_to_frame_loop(expanded)
    # The old rule slept every 4 expansions (5,000 sleeps for 20,000 nodes). Pacing by work keeps it rare.
    assert len(sleeps) < 500


def test_a_foreground_search_never_yields():
    sleeps = []
    navigation._yield_state.__dict__.clear()
    with patch.object(navigation, "sleep", side_effect=sleeps.append):
        for expanded in range(1, 2000):
            navigation.GoalAwareNavigator._yield_to_frame_loop(expanded)
    assert sleeps == []


def test_a_suspended_generator_chain_names_the_innermost_wait():
    from modules.nuzlocke.campaign_controller import _suspended_generator_chain

    def inner():
        yield 1

    def outer():
        yield from inner()

    loop = outer()
    next(loop)
    chain = _suspended_generator_chain(loop)
    first, second = chain.split(" -> ")
    assert first.split(":")[0].endswith("outer") and second.split(":")[0].endswith("inner")
    assert _suspended_generator_chain(None) == "none"


def test_scripted_trainer_readiness_is_reported_once_per_distinct_answer():
    from types import SimpleNamespace
    from unittest.mock import patch

    from modules.modes import campaign

    printed = []
    objective = SimpleNamespace(objective_id="complete_petalburg_woods")
    kwargs = dict(
        owner_locals={"route_trainer_id": None, "promoted_risk_trainer_id": None},
        trainer_checkpoint=None,
        trainer_readiness=None,
        trainer_engagement_required=False,
        route_analysis=None,
        visible_trainer_facts=(object(),),
    )
    campaign._last_scripted_trainer_readiness_signature = None
    with patch.object(campaign, "print_always", lambda m: printed.append(m())):
        campaign._report_scripted_trainer_readiness(objective, **kwargs)
        campaign._report_scripted_trainer_readiness(objective, **kwargs)
        campaign._report_scripted_trainer_readiness(
            objective, **{**kwargs, "owner_locals": {"route_trainer_id": "trainer:x", "promoted_risk_trainer_id": None}}
        )
    assert len(printed) == 2
    assert "CAMPAIGN_SCRIPTED_TRAINER_READINESS" in printed[0] and "route_analysis=absent" in printed[0]
    assert "route_trainer='trainer:x'" in printed[1]


def test_land_tile_scan_answers_are_kept_on_disk_per_profile(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from modules.nuzlocke import encounter_catalog as ec

    fake_context = SimpleNamespace(profile=SimpleNamespace(path=tmp_path), rom=SimpleNamespace(id="ROM1"))
    monkeypatch.setattr(ec, "context", fake_context)
    monkeypatch.setattr(ec, "_land_tile_disk_cache", None)
    monkeypatch.setattr(ec, "_land_tile_last_write", 0.0)
    ec._land_encounter_tiles_available.cache_clear()
    scans = []
    tile = SimpleNamespace(has_encounters=True)
    monkeypatch.setattr(ec, "get_map_data", lambda location, offset: scans.append(location) or "map")
    monkeypatch.setattr(ec, "get_map_all_tiles", lambda map_data: [tile])

    assert ec._land_encounter_tiles_available((0, 16)) is True
    assert scans == [(0, 16)]
    assert (tmp_path / "land_encounter_tiles.json").exists()
    # A new process: empty in-memory caches, same profile directory. No scan happens.
    monkeypatch.setattr(ec, "_land_tile_disk_cache", None)
    ec._land_encounter_tiles_available.cache_clear()
    assert ec._land_encounter_tiles_available((0, 16)) is True
    assert scans == [(0, 16)]
    ec._land_encounter_tiles_available.cache_clear()


def test_land_tile_cache_writes_are_batched(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from modules.nuzlocke import encounter_catalog as ec

    monkeypatch.setattr(
        ec, "context", SimpleNamespace(profile=SimpleNamespace(path=tmp_path), rom=SimpleNamespace(id="ROM2"))
    )
    monkeypatch.setattr(ec, "_land_tile_disk_cache", None)
    monkeypatch.setattr(ec, "_land_tile_last_write", 0.0)
    monkeypatch.setattr(ec, "_land_tile_flush_registered", True)  # do not register an exit hook from a test
    writes = []
    monkeypatch.setattr(ec, "_flush_land_tile_cache", lambda: writes.append(1))
    for number in range(5):
        ec._remember_land_tile_answer((0, number), True)
    assert len(writes) == 1  # the first answer is written, the next four wait for the interval
