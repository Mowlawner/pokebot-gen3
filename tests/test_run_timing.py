from tools.run_timing import battle_report, blocking_report, summarize, waiting_report


def ev(event_kind, frame=0, mono=0.0, text="", **fields):
    return {
        "kind": event_kind,
        "frame": frame,
        "mono": mono,
        "text": text,
        "fields": {k: str(v) for k, v in fields.items()},
    }


def nuz(kind, frame):
    return {"type": kind, "frame": frame, "payload": {}}


def test_battle_time_is_split_by_kind_with_decisions_counted():
    events = [
        ev("BATTLE_KIND", 110, kind="wild_training"),
        ev("BATTLE_ROOTS", 150),
        ev("BATTLE_ROOTS", 400),
        ev("BATTLE_KIND", 1010, kind="trainer"),
        ev("BATTLE_ROOTS", 1100),
    ]
    nuzlocke = [
        nuz("BattleStarted", 100),
        nuz("BattleEnded", 700),
        nuz("BattleStarted", 1000),
        nuz("BattleEnded", 1600),
    ]
    report = battle_report(events, nuzlocke)
    assert report["wild_training"] == {"battles": 1, "frames": 600, "decisions": 2, "frames_per_decision": 300.0}
    assert report["trainer"]["frames"] == 600 and report["trainer"]["decisions"] == 1


def test_worker_waits_cost_their_wall_time_at_real_time_pace_and_more_unthrottled():
    events = [
        ev("CAMPAIGN_SOURCE_EVALUATION_POOL", text="sources=1 wall_s=6.0"),
        ev("CAMPAIGN_SOURCE_EVALUATION_POOL", text="sources=2 wall_s=4.0"),
    ]
    report = waiting_report(events, total_frames=60_000, wall_seconds=100.0)  # 600 frames per wall second
    assert report["wall_seconds"] == 10.0 and report["game_seconds_at_real_time"] == 10.0
    assert report["game_seconds_if_unthrottled"] == 100.0  # 10 s x 600 fps / 60


def test_the_function_holding_most_stall_time_is_named():
    stack = "[40% modules.stutter_trace.wrapped <- modules.world_navigation.WorldMapGraph._search_edge_states:549 <- modules.x.y:1 || 20% other]"
    events = [
        ev("FRAME_STALL", duration_s=3.0, stacks=stack),
        ev("FRAME_STALL", duration_s=1.0, stacks=stack),
        ev("CAMPAIGN_CONTROLLER_SLOW_STEP", elapsed_s=2.5),
    ]
    report = blocking_report(events)
    assert report["frame_stall_seconds"] == 4.0 and report["top_stall_functions"][0] == (
        "modules.world_navigation.WorldMapGraph._search_edge_states",
        4.0,
    )
    assert report["slow_controller_steps"] == 1 and report["slow_controller_step_seconds"] == 2.5


def test_the_summary_reports_game_and_wall_time():
    events = [ev("SLOW_RATE", 0, 10.0), ev("SLOW_RATE", 36_000, 70.0)]
    report = summarize(events)
    assert (
        report["game_minutes"] == 10.0
        and report["wall_minutes"] == 1.0
        and round(report["frames_per_wall_second"]) == 600
    )


def test_battle_plan_latency_is_summarised():
    from tools.run_timing import planning_report

    events = [
        ev("BATTLE_PLAN_LATENCY", text="wall_s=0.20 frames=60 objective='training'"),
        ev("BATTLE_PLAN_LATENCY", text="wall_s=4.00 frames=1200 objective='defeat'"),
        ev("BATTLE_PLAN_LATENCY", text="wall_s=0.40 frames=120 objective='defeat'"),
    ]
    report = planning_report(events)
    assert report["plans"] == 3 and report["max_wall_seconds"] == 4.0 and report["median_wall_seconds"] == 0.4
    assert round(report["total_wall_seconds"], 2) == 4.6 and report["total_frames"] == 1380
    assert planning_report([]) == {"plans": 0}


def test_a_trainer_battle_is_one_battle_however_many_pokemon_it_sends_out():
    """Supervised run 112455: Liam's gym fight logged BATTLE_KIND for Geodude (frame 811918) and again for Sandshrew (814356)."""

    events = [
        ev("BATTLE_KIND", 811918, kind="trainer"),
        ev("BATTLE_ROOTS", 812500),
        ev("BATTLE_KIND", 814356, kind="trainer"),
        ev("BATTLE_ROOTS", 815000),
        ev("BATTLE_KIND", 900000, kind="wild_training"),
    ]
    nuzlocke = [
        nuz("BattleStarted", 811800),
        nuz("BattleEnded", 816600),
        nuz("BattleStarted", 899900),
        nuz("BattleEnded", 900500),
    ]
    report = battle_report(events, nuzlocke)
    assert report["trainer"]["battles"] == 1
    assert report["trainer"]["frames"] == 4800  # not 9600
    assert report["trainer"]["decisions"] == 2
    assert report["wild_training"]["battles"] == 1


def test_battle_time_comes_from_the_log_when_the_profile_event_store_is_empty():
    # Supervised run 130025: nuzlocke_events.json held only its schema version (events wait for a save boundary), so no battle time was split.
    events = [
        ev("NUZLOCKE_BATTLE_BOUNDARY", 100, event="BattleStarted"),
        ev("BATTLE_KIND", 110, kind="wild_training"),
        ev("BATTLE_ROOTS", 150),
        ev("NUZLOCKE_BATTLE_BOUNDARY", 700, event="BattleEnded"),
        ev("NUZLOCKE_BATTLE_BOUNDARY", 1000, event="BattleStarted"),
        ev("BATTLE_KIND", 1010, kind="trainer"),
        ev("NUZLOCKE_BATTLE_BOUNDARY", 1600, event="BattleEnded"),
    ]
    report = summarize(events, [])
    assert report["battles"]["wild_training"]["frames"] == 600 and report["battles"]["trainer"]["frames"] == 600
    assert "battles_unavailable" not in report


def test_a_log_without_battle_boundaries_says_why_there_is_no_battle_split():
    report = summarize([ev("BATTLE_KIND", 110, kind="trainer")], [])
    assert "battles" not in report and "NUZLOCKE_BATTLE_BOUNDARY" in report["battles_unavailable"]
    from tools.run_timing import format_report

    assert "battles: no battle start/end events" in format_report(report)
