import pytest

from modules import console
from modules.nuzlocke import log_once as module


@pytest.fixture()
def printed(monkeypatch):
    lines = []
    monkeypatch.setattr(
        console, "print_always", lambda message: lines.append(message() if callable(message) else message)
    )
    module.reset()
    return lines


def test_a_key_prints_once_and_a_new_key_prints_again(printed):
    assert module.log_once(("a", 1), "FIRST") is True
    assert module.log_once(("a", 1), "FIRST") is False
    assert module.log_once(("a", 2), "SECOND") is True
    assert printed == ["FIRST", "SECOND"]


def test_a_lazy_message_is_not_built_for_a_repeat(printed):
    calls = []
    module.log_once("k", lambda: calls.append(1) or "X")
    module.log_once("k", lambda: calls.append(1) or "X")
    assert calls == [1]


def test_the_key_set_is_bounded(printed):
    for index in range(module._LIMIT + 50):
        module.log_once(index, "x")
    assert len(module._seen) == module._LIMIT


def test_a_failing_message_never_breaks_the_caller(printed):
    def boom():
        raise RuntimeError("no")

    assert module.log_once("boom", boom) is False
