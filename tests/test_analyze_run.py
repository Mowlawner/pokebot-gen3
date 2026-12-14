import json

from tools.analyze_run import load_events, summarize


def test_the_summary_reads_a_structured_log(tmp_path):
    path = tmp_path / "events.jsonl"
    rows = [
        {
            "t": "2026-11-17T18:00:00.000+00:00",
            "kind": "CAMPAIGN_CONTROLLER_SLOW_STEP",
            "frame": 10,
            "fields": {"elapsed_s": "24.0", "objective": "x"},
            "text": "a",
        },
        {
            "t": "2026-11-17T18:01:30.000+00:00",
            "kind": "FRAME_STALL",
            "frame": 99,
            "fields": {"duration_s": "5.8"},
            "text": "b",
        },
        {"t": "2026-11-17T18:02:00.000+00:00", "kind": "CAMPAIGN_NO_PROGRESS", "frame": 120, "fields": {}, "text": "c"},
    ]
    path.write_text("\n".join(json.dumps(row) for row in rows))
    summary = summarize(load_events(path))
    assert "120 s" in summary and "24.0s CAMPAIGN_CONTROLLER_SLOW_STEP" in summary and "5.8s FRAME_STALL" in summary
    assert "WARNING CAMPAIGN_NO_PROGRESS" in summary


def test_the_console_log_fallback_finds_records(tmp_path):
    path = tmp_path / "run.log"
    path.write_text("noise\nCAMPAIGN_TACTICAL_EXCEPTION: objective='o' repeats=2\nmore noise\n")
    events = load_events(path)
    assert events and events[0]["kind"] == "CAMPAIGN_TACTICAL_EXCEPTION" and events[0]["fields"]["repeats"] == "2"
