"""Pytest boundaries for the mixed unit/emulator test suite.

The repository is still compatible with unittest.  This file adds pytest
collection policy without requiring existing test classes to be rewritten.
Tests using the shared BotTestCase harness are conservatively classified as
emulator tests because they may mutate global emulator state or require ROM
fixtures.
"""

from __future__ import annotations

import contextlib

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("nuzbot test tiers")
    group.addoption(
        "--run-emulator",
        action="store_true",
        default=False,
        help="run ROM-backed emulator tests (disabled by default)",
    )
    group.addoption(
        "--run-e2e",
        action="store_true",
        default=False,
        help="run long-running end-to-end tests (also enables emulator tests)",
    )


def _inherits_from_bot_test_case(item: pytest.Item) -> bool:
    test_class = getattr(item, "cls", None)
    return test_class is not None and any(base.__name__ == "BotTestCase" for base in test_class.__mro__)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    run_emulator = config.getoption("--run-emulator") or config.getoption("--run-e2e")
    run_e2e = config.getoption("--run-e2e")
    skip_emulator = pytest.mark.skip(reason="emulator tier disabled; pass --run-emulator")
    skip_e2e = pytest.mark.skip(reason="e2e tier disabled; pass --run-e2e")

    for item in items:
        # libmgba is imported inside its test methods, so it cannot be
        # identified through BotTestCase. Keep it in the emulator tier
        # explicitly because it needs the native mGBA artifact.
        emulator_module = item.fspath.basename == "test_libmgba.py"
        if _inherits_from_bot_test_case(item) or emulator_module:
            item.add_marker("emulator")
        if item.get_closest_marker("emulator") and not run_emulator:
            item.add_marker(skip_emulator)
        if item.get_closest_marker("e2e") and not run_e2e:
            item.add_marker(skip_e2e)
        if not item.get_closest_marker("emulator") and not item.get_closest_marker("e2e"):
            item.add_marker("unit")


@pytest.fixture(autouse=True)
def _unit_tests_see_no_derived_gates(request, monkeypatch):
    """Derived trainer gates come from the real world graph, which any earlier test in the session may have built.

    A unit test written for the registry alone must not start seeing a gate on Route 116 because of test order, so the shared adapter sees
    an empty graph unless the test is emulator tier (which uses the real ROM data on purpose) or asks for derived gates itself.
    """

    if request.node.get_closest_marker("emulator") or request.node.get_closest_marker("e2e"):
        return
    try:
        from modules.nuzlocke import derived_gates
        from modules.world_navigation import WorldMapGraph
    except ImportError:
        return
    monkeypatch.setattr(derived_gates, "_graph", lambda: WorldMapGraph())


@pytest.fixture(autouse=True)
def _console_panels_are_not_rate_limited_across_tests():
    try:
        from modules import console
    except ImportError:
        yield
        return
    console._PANEL_WINDOWS.clear()
    yield


@pytest.fixture(autouse=True)
def _unit_tests_see_no_free_items(request, monkeypatch):
    """Free-item discovery reads flags from whatever emulator stub an earlier test left in ``context``; a unit test of task selection must
    not start seeing a Rare Candy in Petalburg because of test order. Tests of the pickups pass their own list (``pickups=``).
    """

    if request.node.get_closest_marker("emulator") or request.node.get_closest_marker("e2e"):
        return
    try:
        from modules.nuzlocke import pickup_tasks
    except ImportError:
        return
    monkeypatch.setattr(pickup_tasks, "load_map_items", lambda game=None: ())


# modules.game's ROM tables. set_rom() fills them for the emulator test's ROM; a later unit test must not inherit them.
_GAME_MODULE_STATE = (
    "_symbols",
    "_reverse_symbols",
    "_event_flags",
    "_reverse_event_flags",
    "_event_vars",
    "_reverse_event_vars",
    "_character_table_international",
    "_character_table_japanese",
    "_current_character_table",
    "_script_aliases_enabled",
)


def _snapshot(value):
    """(the object, a copy of its contents): the tables are filled in place and imported by name elsewhere, so they are restored in place."""

    return value, (value.copy() if isinstance(value, (dict, list, set)) else None)


def _restore(owner, name, snapshot) -> None:
    value, contents = snapshot
    if contents is None:
        setattr(owner, name, value)
        return
    if isinstance(value, dict):
        value.clear()
        value.update(contents)
    elif isinstance(value, list):
        value[:] = contents
    else:
        value.clear()
        value |= contents
    setattr(owner, name, value)


@contextlib.contextmanager
def _global_state_restored():
    """Put the global ``context`` and ``modules.game``'s ROM tables back as they were on entry (an attribute added meanwhile is removed)."""

    try:
        from modules import game
        from modules.context import context
    except ImportError:
        yield
        return
    saved_context = {name: _snapshot(value) for name, value in vars(context).items()}
    saved_game = {name: _snapshot(getattr(game, name)) for name in _GAME_MODULE_STATE if hasattr(game, name)}
    try:
        yield
    finally:
        for name in set(vars(context)) - set(saved_context):
            delattr(context, name)
        for name, snapshot in saved_context.items():
            _restore(context, name, snapshot)
        for name, snapshot in saved_game.items():
            _restore(game, name, snapshot)


def _is_emulator_tier(node) -> bool:
    return bool(node.get_closest_marker("emulator") or node.get_closest_marker("e2e"))


@pytest.fixture(autouse=True)
def _emulator_tests_leave_no_emulator_behind(request):
    """An emulator-tier test sets the global ``context`` up for its ROM (``tests.utility._set_up_test_emulator``: emulator, profile, config,
    listeners) and loads that ROM's symbols into ``modules.game``. Left in place, a later unit test runs against the stale emulator instead
    of its default "no emulator" state: it reads another game's memory (a FireRed Pidgey where the test expects an Emerald Poochyena) or
    dereferences a released core and the whole run dies with a bus error. The context and the ROM tables are put back as they were before
    the test, so the --run-emulator tier behaves like the default tier for every non-emulator test.
    """

    if not _is_emulator_tier(request.node):
        yield
        return
    with _global_state_restored():
        yield


@pytest.fixture(scope="module", autouse=True)
def _emulator_modules_leave_no_emulator_behind(request):
    """The same, around a whole module that holds emulator-tier tests: a module-scoped fixture that boots a profile (``boot`` in
    ``tools.profile_map_build``) runs before the per-test guard takes its snapshot, so only the module boundary can drop that emulator.
    Unit-only modules are left alone (the default tier is unchanged)."""

    if not any(
        _is_emulator_tier(item) for item in request.session.items if getattr(item, "module", None) is request.module
    ):
        yield
        return
    with _global_state_restored():
        yield


@pytest.fixture(autouse=True)
def _repeated_log_lines_are_per_test():
    """``print_always`` writes an identical line once per window; a line printed by an earlier test must not hide the same line here."""

    from modules import console

    console._repeat_table.clear()
    yield
    console._repeat_table.clear()
