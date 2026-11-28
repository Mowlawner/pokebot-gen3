"""The bot can say "to get there I have to go through X (or Y)" instead of only "no route"."""

from modules.nuzlocke.trainer_crossings import trainer_crossings

# A route is a tuple of tile names; the fake planner returns the cheapest route that touches none of the avoided trainers' tiles.
HAZARDS = {"X": {"x1", "x2"}, "Y": {"y1"}, "Z": {"z1"}}


def planner(routes):
    """``routes``: candidate routes, cheapest first. The planner picks the first that avoids every avoided trainer's sight tiles."""

    calls = []

    def route_tiles(avoided):
        calls.append(avoided)
        blocked = set().union(*(HAZARDS[t] for t in avoided)) if avoided else set()
        for route in routes:
            if not blocked & set(route):
                return route
        return None

    route_tiles.calls = calls
    return route_tiles


def test_a_single_gate_is_mandatory():
    result = trainer_crossings(planner([("a", "x1", "b")]), HAZARDS)
    assert result.options == (frozenset({"X"}),) and result.mandatory == frozenset({"X"})
    assert result.needs_crossing and result.complete and not result.free


def test_two_alternative_gates_are_reported_as_either_or():
    # Cheapest route crosses X; avoiding X finds a longer one through Y: "through X, or through Y".
    result = trainer_crossings(planner([("a", "x1"), ("a", "y1")]), HAZARDS)
    assert set(result.options) == {frozenset({"X"}), frozenset({"Y"})}
    assert result.mandatory == frozenset()


def test_a_route_that_must_cross_two_trainers_at_once_is_one_option_of_both():
    result = trainer_crossings(planner([("x1", "y1")]), HAZARDS)
    assert result.options == (frozenset({"X", "Y"}),) and result.mandatory == frozenset({"X", "Y"})


def test_an_option_that_contains_a_smaller_one_is_dropped():
    # Ignoring everything the cheapest route crosses X and Z; avoiding X leaves a route through Y only, avoiding Z leaves X only.
    result = trainer_crossings(planner([("x1", "z1"), ("x1",), ("y1",)]), HAZARDS)
    assert set(result.options) == {frozenset({"X"}), frozenset({"Y"})}


def test_a_free_route_means_no_crossing_is_needed():
    result = trainer_crossings(planner([("a", "b")]), HAZARDS)
    assert result.free and not result.needs_crossing and result.options == (frozenset(),)


def test_no_route_even_ignoring_trainers_is_reported_as_walled_off():
    result = trainer_crossings(lambda avoided: None, HAZARDS)
    assert result.walled_off and result.options == () and not result.needs_crossing


def test_an_exhausted_budget_is_incomplete_not_a_finding():
    result = trainer_crossings(planner([("x1", "y1", "z1")]), HAZARDS, max_searches=1)
    assert result.complete is False and result.options == (frozenset({"X", "Y", "Z"}),)


def test_the_search_never_repeats_an_avoided_set():
    route_tiles = planner([("x1", "y1")])
    trainer_crossings(route_tiles, HAZARDS)
    assert len(route_tiles.calls) == len(set(route_tiles.calls))


def test_the_description_names_the_trainers_and_the_mandatory_ones():
    text = trainer_crossings(planner([("a", "x1"), ("a", "y1")]), HAZARDS).describe()
    assert "must cross one of" in text and "X" in text and "Y" in text


def test_a_single_option_reads_as_a_requirement_not_a_choice():
    text = trainer_crossings(planner([("a", "x1", "b")]), HAZARDS).describe()
    assert text == "must cross {X}"
    both = trainer_crossings(planner([("x1", "y1")]), HAZARDS).describe()
    assert both == "must cross {X, Y}"


def test_an_inconclusive_search_makes_the_result_incomplete_never_a_mandatory_finding():
    from modules.nuzlocke.trainer_crossings import SearchInconclusive

    def route_tiles(avoided):
        if avoided:
            raise SearchInconclusive("limit")
        return ("a", "x1")

    result = trainer_crossings(route_tiles, HAZARDS)
    assert result.complete is False and result.options == (frozenset({"X"}),)


def test_the_deadline_stops_further_searches_and_marks_the_result_incomplete():
    ticks = iter(range(0, 100, 10))  # the clock advances 10 s on every read
    route_tiles = planner([("x1", "y1")])
    result = trainer_crossings(route_tiles, HAZARDS, deadline_seconds=15, clock=lambda: next(ticks))
    assert result.complete is False and len(route_tiles.calls) < 4
