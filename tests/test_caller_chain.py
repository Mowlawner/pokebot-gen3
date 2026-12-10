"""The A-press tracker reads live frames instead of ``traceback.extract_stack`` (which stats every source file on the stack)."""

import traceback
from unittest.mock import patch

from modules.libmgba import _caller_chain


def outer():
    return middle()


def middle():
    return ask()


def ask():
    return _caller_chain(3)


def test_the_chain_is_outermost_first_and_starts_above_the_asking_function():
    chain = outer().split(" <- ")
    assert [name.split(":")[0] for name in chain] == ["test_the_chain_is_outermost_first_and_starts_above_the_asking_function", "outer", "middle"]


def test_it_never_stats_source_files():
    with patch.object(traceback, "extract_stack", side_effect=AssertionError("extract_stack stats files")):
        assert " <- " in outer()
