from modules import recent_activity as ra


def test_repeats_are_folded_and_the_summary_shows_the_last_records():
    ra.clear()
    for frame in range(5):
        ra.note("nav", "Route 116 (4, 6) -> SemanticTarget found actions=0", frame)
    ra.note("nav", "Route 116 (4, 6) -> ReachLocation found actions=7", 9)
    text = ra.summary()
    assert "x5" in text and "actions=7" in text and text.count("actions=0") == 1


def test_the_ring_is_bounded_and_clear_empties_it():
    ra.clear()
    for index in range(200):
        ra.note("nav", f"record {index}", index)
    assert len(ra._records) <= 60
    ra.clear()
    assert ra.summary() == "nothing recorded"


def test_caller_summary_names_a_calling_function_outside_the_skipped_files():
    def asks():
        return ra.caller_summary()

    assert "test_recent_activity.asks" in asks()
