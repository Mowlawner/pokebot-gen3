from modules.nuzlocke.level_band import clamp_targets, describe_spread, level_spread


def test_spread_is_highest_minus_lowest():
    assert level_spread({"a": 14, "b": 5, "c": 9}) == 9
    assert level_spread({}) == 0 and level_spread({"a": 7}) == 0


def test_targets_are_clamped_to_the_lowest_member_plus_the_band():
    levels = {"carry": 13, "mid": 8, "weak": 5}
    assert clamp_targets(levels, 14, 4) == {"carry": 9, "mid": 9, "weak": 9}


def test_the_ceiling_still_wins_when_it_is_lower_than_the_band_limit():
    assert clamp_targets({"a": 10, "b": 9}, 11, 4) == {"a": 11, "b": 11}


def test_the_band_is_at_least_one_level_and_empty_teams_are_fine():
    assert clamp_targets({"a": 5, "b": 5}, 20, 0) == {"a": 6, "b": 6}
    assert clamp_targets({}, 20, 4) == {}


def test_the_milestone_line_names_who_is_outside_the_band():
    line = describe_spread({"Squirtle": 12, "Pidgey": 5, "Rattata": 7}, 4)
    assert "spread=7 band=4" in line and "outside_band=['Squirtle']" in line


def test_the_band_relaxes_one_level_at_a_time_until_someone_can_fight_so_it_is_never_a_hard_block():
    """Under-levelled members that cannot safely fight leave every strong member clamped; the fruitless-encounter relaxation must lift them again."""

    from modules.nuzlocke import training_ceiling

    levels = {"Charmander": 10, "Rattata": 8, "Mankey": 5, "Weedle": 5, "Caterpie": 5}
    targets = clamp_targets(levels, 14, 4)
    assert targets["Charmander"] == 9  # blocked: 10 >= 9
    steps = 0
    while True:
        step = training_ceiling.relax_weakest_blocked(levels, targets, 15, None)
        if step is None:
            break
        targets[step.identity] = step.new_target
        steps += 1
        if levels["Charmander"] < targets["Charmander"]:
            break
        assert steps < 20
    assert levels["Charmander"] < targets["Charmander"]  # the carry may fight again: the band gave way
    assert steps >= 1
