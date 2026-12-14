import json

from modules import event_log
from modules.console import print_always


def test_a_kind_record_becomes_one_timestamped_json_line(tmp_path):
    path = tmp_path / "events.jsonl"
    event_log.configure(path)
    try:
        assert event_log.record_text(
            "CAMPAIGN_TACTICAL_EXCEPTION: objective='complete_petalburg_woods' repeats=4 goal=None", frame=77
        )
        assert not event_log.record_text("just a sentence without a kind", frame=78)
    finally:
        event_log.configure(None)
    lines = path.read_text().splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["kind"] == "CAMPAIGN_TACTICAL_EXCEPTION" and entry["frame"] == 77
    assert entry["fields"]["objective"] == "complete_petalburg_woods" and entry["fields"]["repeats"] == "4"
    assert entry["t"].endswith("+00:00") and entry["mono"] >= 0


def test_print_always_feeds_the_event_log(tmp_path):
    path = tmp_path / "events.jsonl"
    event_log.configure(path)
    try:
        print_always(lambda: "FRAME_STALL: duration_s=5.8 samples=76 frame=28506")
    finally:
        event_log.configure(None)
    assert json.loads(path.read_text().splitlines()[0])["fields"]["duration_s"] == "5.8"


def test_it_is_inert_when_disabled_and_swallows_unwritable_paths(tmp_path):
    event_log.configure(None)
    assert event_log.record_text("CAMPAIGN_X: a=1") is False
    assert event_log.configure(tmp_path / "no_such_dir" / "events.jsonl") is None
    assert event_log.record_text("CAMPAIGN_X: a=1") is False
