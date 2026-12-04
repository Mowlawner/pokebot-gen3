from modules import slow_call as sc


def test_a_slow_call_is_named_and_counted(monkeypatch):
    printed = []
    monkeypatch.setattr(sc, "print_always", lambda message: printed.append(message() if callable(message) else message))
    sc._counts.clear()

    @sc.slow_call("work", threshold=0.0)
    def work():
        return 7

    assert work() == 7 and work() == 7
    assert len(printed) == 2 and "call='work'" in printed[0] and "occurrence=2" in printed[1]


def test_a_fast_call_is_silent_and_exceptions_still_propagate(monkeypatch):
    printed = []
    monkeypatch.setattr(sc, "print_always", lambda message: printed.append(message))

    @sc.slow_call("quick", threshold=60.0)
    def quick():
        raise ValueError("boom")

    try:
        quick()
        raise AssertionError("should have raised")
    except ValueError:
        pass
    assert printed == []
