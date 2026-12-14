from modules.nuzlocke.training_assignment import TrainingAssignment, TrainingMember, maintain, release_reason


def member(name, index, level, target=9, **kw):
    return TrainingMember(name, index, level, target, **kw)


def test_the_member_with_the_largest_deficit_is_assigned_and_the_next_is_on_deck():
    outcome = maintain(None, [member("a", 0, 4), member("b", 1, 6), member("c", 2, 5)])
    assert outcome.assignment.identity == "a"
    assert outcome.on_deck == "c"
    assert outcome.changed


def test_the_assignment_stands_while_a_better_candidate_appears():
    current = TrainingAssignment("b", 9, 6, "x")
    outcome = maintain(current, [member("a", 0, 3), member("b", 1, 7)])
    assert outcome.assignment is current and not outcome.changed
    assert outcome.on_deck == "a"


def test_low_hp_does_not_release_the_trainee():
    current = TrainingAssignment("b", 9, 6, "x")
    outcome = maintain(current, [member("a", 0, 3), member("b", 1, 7, hp_ratio=0.1)])
    assert outcome.assignment is current


def test_reaching_the_target_releases_and_the_next_member_takes_over():
    current = TrainingAssignment("a", 9, 4, "x")
    outcome = maintain(current, [member("a", 0, 9), member("b", 1, 5)])
    assert outcome.assignment.identity == "b" and outcome.changed
    assert "reached" in outcome.note


def test_an_unsupported_situation_releases_with_the_reason():
    current = TrainingAssignment("a", 9, 4, "x")
    outcome = maintain(
        current, [member("a", 0, 5, supports=False, support_reason="cannot finish a fight here"), member("b", 1, 6)]
    )
    assert outcome.assignment.identity == "b"
    assert "cannot finish a fight here" in outcome.note


def test_a_fainted_or_missing_trainee_is_released():
    current = TrainingAssignment("a", 9, 4, "x")
    assert release_reason(current, None)
    assert release_reason(current, member("a", 0, 5, alive=False))
    assert maintain(current, [member("b", 1, 5)]).assignment.identity == "b"


def test_nobody_trainable_leaves_no_assignment():
    outcome = maintain(None, [member("a", 0, 9), member("b", 1, 5, supports=False)])
    assert outcome.assignment is None and outcome.on_deck is None


def test_ties_break_on_matchup_then_health_then_the_lowest_slot():
    outcome = maintain(None, [member("a", 0, 5, matchup_score=1.0), member("b", 1, 5, matchup_score=2.0)])
    assert outcome.assignment.identity == "b"
    outcome = maintain(None, [member("a", 0, 5), member("b", 1, 5)])
    assert outcome.assignment.identity == "a"
