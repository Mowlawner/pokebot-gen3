"""Multi-hit moves (Fury Swipes, Comet Punch) are searched with the ROM's hit-count distribution instead of being dropped as unsupported."""

import pytest

from modules.battle_expectiminimax import MULTI_HIT_COUNTS, SearchMove, _compute_move_outcomes, multi_hit_damage_bounds
from modules.battle_planner import _mechanics_supported
from types import SimpleNamespace


def test_hit_counts_follow_cmd_setmultihitcounter():
    assert dict(MULTI_HIT_COUNTS) == {2: 0.375, 3: 0.375, 4: 0.125, 5: 0.125}
    assert sum(share for _hits, share in MULTI_HIT_COUNTS) == pytest.approx(1.0)
    assert sum(hits * share for hits, share in MULTI_HIT_COUNTS) == pytest.approx(3.0)


def test_the_move_carries_the_whole_move_range_and_the_outcomes_sum_per_hit_damage():
    low, high = multi_hit_damage_bounds(1, 2)
    assert (low, high) == (2, 10)
    fury_swipes = SearchMove(1, "Fury Swipes", low, high, 0.8, secondary_effect="MULTI_HIT")
    outcomes = _compute_move_outcomes(fury_swipes, attacker_is_player=True)
    assert sum(outcome.probability for outcome in outcomes) == pytest.approx(1.0)
    assert outcomes[0].label == "MISS" and outcomes[0].probability == pytest.approx(0.2)
    # one hit does round(1.5) = 2: two to five hits
    assert [outcome.damage for outcome in outcomes[1:]] == [4, 6, 8, 10]
    expected = sum(outcome.probability * outcome.damage for outcome in outcomes)
    assert expected == pytest.approx(0.8 * 3.0 * 2)


def test_the_planner_no_longer_filters_multi_hit_moves_out():
    assert _mechanics_supported(SimpleNamespace(name="Fury Swipes", effect="MULTI_HIT")) is True
    assert _mechanics_supported(SimpleNamespace(name="Counter", effect="COUNTER")) is False
