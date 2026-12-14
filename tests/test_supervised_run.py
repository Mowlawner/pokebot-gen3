from pathlib import Path

from tools.supervised_run import build_command, evaluate_invariants, should_stop


def ev(kind, **fields):
    return {"kind": kind, "fields": {key: str(value) for key, value in fields.items()}, "text": ""}


def test_a_clean_run_holds_every_invariant():
    events = [
        ev("CAMPAIGN_CONTROLLER_SLOW_STEP", elapsed_s=3.0),
        ev("FRAME_STALL", duration_s=2.6),
        ev("SLOW_RATE", fps=300, best_recent=600),
    ]
    assert evaluate_invariants(events) == []


def test_each_known_failure_shape_breaks_an_invariant():
    assert any("NO_PROGRESS" in text for text in evaluate_invariants([ev("CAMPAIGN_NO_PROGRESS")]))
    assert any("frame stall" in text for text in evaluate_invariants([ev("FRAME_STALL", duration_s=229.5)]))
    assert any(
        "repeated 16 times" in text for text in evaluate_invariants([ev("CAMPAIGN_TACTICAL_EXCEPTION", repeats=16)])
    )
    collapsing = [ev("SLOW_RATE", fps=10, best_recent=700)] * 5
    assert any("frame rate fell" in text for text in evaluate_invariants(collapsing))


def test_the_run_is_stopped_for_silence_for_a_stall_record_or_the_time_limit():
    base = dict(silent_seconds=180.0, elapsed=60.0, limit_seconds=480.0)
    assert should_stop([], last_write_age=10.0, **base) is None
    assert "no event for 200s" == should_stop([], last_write_age=200.0, **base)
    assert "CAMPAIGN_NO_PROGRESS" in should_stop([ev("CAMPAIGN_NO_PROGRESS")], last_write_age=1.0, **base)
    assert (
        should_stop([], last_write_age=1.0, silent_seconds=180.0, elapsed=481.0, limit_seconds=480.0)
        == "time limit reached"
    )


def test_the_command_runs_the_campaign_without_saving_and_enables_the_event_log():
    command, env = build_command("copy", speed=0, headless=True, event_log=Path("/tmp/x.jsonl"))
    assert command[1:4] == ["pokebot.py", "copy", "-m"] and "--no-save-state" in command and "-hl" in command
    assert env["POKEBOT_EVENT_LOG"] == "/tmp/x.jsonl" and env["POKEBOT_STALL_SAMPLER_MS"] == "500"
    windowed, _ = build_command("copy", speed=4, headless=False, event_log=Path("/tmp/x.jsonl"))
    assert "-hl" not in windowed and "-nv" not in windowed and windowed[-2:] == ["-s", "4"] or "4" in windowed


def test_on_top_adds_the_flag_only_to_a_windowed_run():
    on_top, _ = build_command("copy", speed=0, headless=False, event_log=Path("/tmp/x.jsonl"), on_top=True)
    headless, _ = build_command("copy", speed=0, headless=True, event_log=Path("/tmp/x.jsonl"), on_top=True)
    plain, _ = build_command("copy", speed=0, headless=False, event_log=Path("/tmp/x.jsonl"))
    assert "-t" in on_top and "-t" not in headless and "-t" not in plain


def test_a_run_that_hands_over_to_manual_mode_is_stopped_and_judged_broken():
    """Supervised run 12 sat in manual mode at real-time speed after a battle safety stop; nothing stopped it."""

    from tools.supervised_run import manual_mode_entered

    playing = ev("SLOW_RATE", fps=300, best_recent=600, bot_mode="Campaign Progression")
    manual = ev("SLOW_RATE", fps=60, best_recent=700, bot_mode="Manual")
    base = dict(silent_seconds=180.0, elapsed=60.0, limit_seconds=1800.0)
    assert manual_mode_entered([playing, manual]) is True
    assert should_stop([playing, manual], last_write_age=1.0, **base) == "bot switched to manual mode"
    assert any("manual mode" in text for text in evaluate_invariants([playing, manual]))


def test_manual_mode_before_the_campaign_starts_or_never_does_not_stop_a_run():
    from tools.supervised_run import manual_mode_entered

    boot = ev("SLOW_RATE", fps=60, best_recent=60, bot_mode="Manual")
    playing = ev("SLOW_RATE", fps=300, best_recent=600, bot_mode="Campaign Progression")
    base = dict(silent_seconds=180.0, elapsed=60.0, limit_seconds=1800.0)
    assert manual_mode_entered([boot, playing]) is False  # the campaign took over from the boot-time mode
    assert should_stop([boot, playing], last_write_age=1.0, **base) is None
    assert manual_mode_entered([playing, ev("FRAME_STALL", duration_s=1.0)]) is False


def test_the_run_stops_when_a_named_objective_completes_and_not_for_other_objectives():
    base = dict(last_write_age=1.0, silent_seconds=180.0, elapsed=60.0, limit_seconds=480.0)
    done = ev("CAMPAIGN_OBJECTIVE_COMPLETED", objective="defeat_roxanne")
    assert should_stop([done], stop_after=frozenset({"defeat_roxanne"}), **base) == "objective defeat_roxanne completed"
    assert (
        should_stop(
            [ev("CAMPAIGN_OBJECTIVE_COMPLETED", objective="prepare_roxanne")],
            stop_after=frozenset({"defeat_roxanne"}),
            **base
        )
        is None
    )
    assert should_stop([done], **base) is None  # without --stop-after nothing changes


def test_the_completion_line_is_announced_once_per_objective_and_the_supervisor_can_read_it():
    from unittest.mock import patch

    from modules import console
    from modules.event_log import parse_fields

    printed = []
    with patch.object(
        console, "print_always", lambda message: printed.append(message() if callable(message) else message)
    ):
        console.reset_completed_objective_announcements()
        console._announce_completed_objectives(("prepare_roxanne",))
        console._announce_completed_objectives(("prepare_roxanne", "defeat_roxanne"))
        console._announce_completed_objectives(("prepare_roxanne", "defeat_roxanne"))
        console._announce_completed_objectives(())  # an idle frontier's "unknown" print lists nothing...
        console._announce_completed_objectives(
            ("prepare_roxanne", "defeat_roxanne")
        )  # ...and must not announce everything again
        console.reset_completed_objective_announcements()  # a failed-run reset starts a new run
        console._announce_completed_objectives(("prepare_roxanne",))
    printed = [
        line for line in printed if not line.startswith("CAMPAIGN_LEVEL_SPREAD")
    ]  # the milestone's spread line is its own record
    assert printed == [
        "CAMPAIGN_OBJECTIVE_COMPLETED: objective='prepare_roxanne'",
        "CAMPAIGN_OBJECTIVE_COMPLETED: objective='defeat_roxanne'",
        "CAMPAIGN_OBJECTIVE_COMPLETED: objective='prepare_roxanne'",
    ]
    assert parse_fields(printed[1].split(": ", 1)[1]) == {"objective": "defeat_roxanne"}


def test_a_tactical_failure_repeated_many_times_stops_the_run():
    from tools import supervised_run as sr

    few = [{"kind": "CAMPAIGN_TACTICAL_EXCEPTION", "fields": {"repeats": "16"}}]
    many = [{"kind": "CAMPAIGN_TACTICAL_EXCEPTION", "fields": {"repeats": str(sr.STOP_TACTICAL_REPEATS)}}]
    common = dict(last_write_age=0.0, silent_seconds=180.0, elapsed=10.0, limit_seconds=3600.0)
    assert sr.should_stop(few, **common) is None
    assert "repeated" in sr.should_stop(many, **common)


def test_the_rich_panels_are_opt_in_for_a_supervised_run():
    plain, _ = build_command("copy", speed=0, headless=True, event_log=Path("/tmp/x.jsonl"))
    verbose, _ = build_command("copy", speed=0, headless=True, event_log=Path("/tmp/x.jsonl"), verbose_console=True)
    assert "--verbose-console" not in plain
    assert "--verbose-console" in verbose
