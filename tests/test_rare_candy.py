from modules.nuzlocke.rare_candy import CandyCandidate, candidate_for, choose_candy_recipient, missing_exp


def member(key, level, total_exp, at_level, at_next, target=15, preferred=False):
    return CandyCandidate(key, level, total_exp, at_level, at_next, target, preferred)


def test_the_candy_goes_to_the_member_with_the_most_experience_still_missing():
    fresh = member("fresh", 10, 1000, 1000, 1331)  # just levelled: all 331 missing
    late = member("late", 12, 1700, 1500, 1728)  # 28 of 228 missing
    choice = choose_candy_recipient([late, fresh], cap=15, training_pending=True)
    assert choice.key == "fresh" and choice.missing_exp == 331 and choice.fraction == 1.0


def test_when_everyone_is_close_to_a_level_it_waits_for_training():
    close = [member("a", 10, 1300, 1000, 1331), member("b", 12, 1720, 1500, 1728)]
    assert choose_candy_recipient(close, cap=15, training_pending=True) is None


def test_with_no_training_left_to_wait_for_the_largest_gap_gets_it_anyway():
    close = [member("a", 10, 1300, 1000, 1331), member("b", 12, 1720, 1500, 1728)]
    choice = choose_candy_recipient(close, cap=15, training_pending=False)
    assert choice.key == "a" and "no training left" in choice.reason


def test_a_preferred_target_is_judged_on_its_own_gap():
    preferred = member("p", 11, 1500, 1331, 1728, preferred=True)  # 228 of 397 missing: 57%
    bigger_gap = member("big", 9, 700, 700, 1000)
    choice = choose_candy_recipient([bigger_gap, preferred], cap=15, training_pending=True)
    assert choice.key == "p" and "preferred" in choice.reason
    nearly = member(
        "p", 11, 1700, 1331, 1728, preferred=True
    )  # 28 missing: it waits even though another member could use it
    assert choose_candy_recipient([bigger_gap, nearly], cap=15, training_pending=True) is None


def test_a_candy_never_pushes_a_member_past_the_cap_or_its_own_target():
    at_cap = member("cap", 15, 3000, 3000, 3375)
    at_target = member("target", 10, 1000, 1000, 1331, target=10)
    under = member("under", 9, 700, 700, 1000, target=12)
    assert choose_candy_recipient([at_cap, at_target], cap=15, training_pending=False) is None
    assert choose_candy_recipient([at_cap, at_target, under], cap=15, training_pending=False).key == "under"
    assert (
        choose_candy_recipient([member("x", 14, 2000, 2000, 2400, target=20)], cap=14, training_pending=False) is None
    )


def test_nobody_to_give_it_to_means_no_choice():
    assert choose_candy_recipient([], cap=15, training_pending=False) is None


def test_a_live_pokemon_gives_its_thresholds_from_the_growth_table():
    from types import SimpleNamespace

    from modules.pokemon import get_species_by_name

    species = get_species_by_name("Torchic")
    growth = species.level_up_type
    live = SimpleNamespace(species=species, level=10, total_exp=growth.get_experience_needed_for_level(10) + 50)
    candidate = candidate_for(live, 0, 15)
    assert candidate.exp_at_level == growth.get_experience_needed_for_level(10)
    assert missing_exp(candidate) == growth.get_experience_needed_for_level(11) - candidate.total_exp
    assert candidate_for(SimpleNamespace(), 0, 15) is None  # unreadable: not a candidate
