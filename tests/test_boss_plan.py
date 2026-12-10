from types import SimpleNamespace as NS

import pytest

from modules.nuzlocke.boss_plan import build_boss_plan, counter_weights
from modules.nuzlocke.training_assignment import TrainingMember, maintain

pytestmark = pytest.mark.unit


def line(species, level, win, faint=0.1, category="terminal_complete"):
    return NS(
        opponent_species=species,
        opponent_level=level,
        result=NS(category=NS(value=category), win_probability=win, active_faint_probability=faint),
    )


def lead(index, name, *lines):
    return NS(party_index=index, name=name, lines=tuple(lines))


ROSTER = (NS(species="Geodude", level=12), NS(species="Onix", level=14))


def test_each_slot_gets_its_best_answer_and_the_runner_up_as_fallback():
    readiness = NS(
        lead_party_index=0,
        lead_name="Butterfree",
        lead_assessments=(
            lead(0, "Butterfree", line("Geodude", 12, 0.9), line("Onix", 14, 0.2)),
            lead(1, "Mankey", line("Geodude", 12, 0.7), line("Onix", 14, 0.95)),
            lead(2, "Rattata", line("Geodude", 12, 0.6), line("Onix", 14, 0.3)),
        ),
    )
    plan = build_boss_plan("defeat_brock", readiness, ROSTER)
    geodude, onix = plan.answers
    assert (geodude.primary_name, geodude.fallback_name) == ("Butterfree", "Mankey")
    assert (onix.primary_name, onix.fallback) == ("Mankey", None)  # Butterfree 0.2 and Rattata 0.3 are not answers
    assert plan.uncovered == () and plan.single_points_of_failure == (1,)
    assert "Onix L14: Mankey(95%), no fallback" in plan.describe()


def test_unfinished_lines_are_not_answers_and_a_missing_assessment_is_no_plan():
    readiness = NS(
        lead_party_index=None,
        lead_name=None,
        lead_assessments=(lead(0, "Mankey", line("Geodude", 12, 0.99, category="horizon_projection")),),
    )
    plan = build_boss_plan("b", readiness, ROSTER[:1])
    assert plan.uncovered == (0,)
    assert build_boss_plan("b", NS(lead_assessments=()), ROSTER) is None


def test_counter_weights_favour_the_member_that_counters_several_slots():
    weights = counter_weights([{0: 0.9, 1: 0.4, 2: 0.3}, {0: 0.8, 1: 0.7, 2: 0.1}, {0: 0.2, 1: 0.9, 2: 0.5}])
    assert weights == {0: 2.0, 1: 1.5, 2: 0.25}


def test_within_the_band_the_counter_trains_first_even_with_a_smaller_deficit():
    members = [
        TrainingMember("rattata", 0, 8, 12),  # deficit 4
        TrainingMember("mankey", 1, 10, 12, boss_priority=1.25),  # deficit 2, but counters the boss
    ]
    assert maintain(None, members).assignment.identity == "mankey"


def test_without_boss_priority_the_largest_deficit_still_goes_first():
    members = [TrainingMember("rattata", 0, 8, 12), TrainingMember("mankey", 1, 10, 12)]
    assert maintain(None, members).assignment.identity == "rattata"


@pytest.mark.unit
def test_cap_crossing_options_list_only_members_inside_the_cap_that_the_first_experience_would_carry_over():
    from modules.nuzlocke.boss_plan import cap_crossing_options

    members = [
        (0, "Joshua", 14, 3),  # inside the cap, 3 exp from passing it: crosses on the first KO
        (1, "Gregory", 12, 400),  # plenty of room
        (2, "Michell", 15, 0),  # above the cap already (room 0 is at the cap's edge; level > cap is benched)
        (3, "Amy", 14, None),  # unknown room is never read as a crossing
    ]
    options = cap_crossing_options(members, cap=14, first_reward=40)
    assert [(o.party_index, o.room) for o in options] == [(0, 3)]
    assert cap_crossing_options(members, cap=14, first_reward=0) == ()


@pytest.mark.unit
def test_the_boss_plan_log_names_who_would_cross_the_cap(monkeypatch):
    from types import SimpleNamespace

    from modules.modes import campaign

    species = SimpleNamespace(name="Geodude", base_experience_yield=60)
    checkpoint = SimpleNamespace(party=(SimpleNamespace(species=species, level=12),))
    close = SimpleNamespace(nickname="Joshua", species=species, level=14, current_hp=30, is_egg=False)
    far = SimpleNamespace(nickname="Gregory", species=species, level=10, current_hp=30, is_egg=False)
    monkeypatch.setattr("modules.battle_strategies.nuzlocke_level_balancing._active_level_cap", lambda: 14)
    monkeypatch.setattr(campaign, "get_party", lambda: [close, far])
    monkeypatch.setattr(
        "modules.nuzlocke.level_cap.experience_remaining_in_cap", lambda p, cap: 5 if p is close else 900
    )
    assert campaign._boss_cap_crossing_text(checkpoint).startswith("Joshua L14 room 5 < first KO ~")
    assert "Gregory" not in campaign._boss_cap_crossing_text(checkpoint)


# --- supervised run 112455 (Brock): Pidgey "Mary" opened, Butterfree "Brian" was planned for Geodude, Mankey "Nina" fought both --------------

BROCK_PARTY = {
    0: ("Pidgey", 8),
    1: ("Charmander", 14),
    2: ("Rattata", 14),
    3: ("Butterfree", 14),
    4: ("Mankey", 14),
}


def _brock_plan():
    from types import SimpleNamespace as NS

    from modules.nuzlocke.boss_plan import build_boss_plan

    def line(species, level, win):
        return NS(
            opponent_species=species,
            opponent_level=level,
            result=NS(category="terminal_complete", win_probability=win, active_faint_probability=0.0),
        )

    def lead(index, name, *lines):
        return NS(party_index=index, name=name, lines=lines)

    readiness = NS(
        lead_party_index=0,
        lead_name="Mary",
        lead_assessments=(
            lead(3, "Brian", line("Geodude", 12, 1.0), line("Onix", 14, 0.1)),
            lead(4, "Nina", line("Geodude", 12, 1.0), line("Onix", 14, 1.0)),
        ),
    )
    roster = (NS(species="Geodude", level=12), NS(species="Onix", level=14))
    return build_boss_plan("defeat_brock", readiness, roster, BROCK_PARTY)


@pytest.mark.unit
def test_the_plan_names_species_and_says_the_opener_is_a_trainee_handing_over():
    plan = _brock_plan()
    assert plan.opener_hands_over is True
    assert plan.describe_lead() == "Mary (Pidgey) L8, a trainee that opens and hands over to Brian (Butterfree)"
    assert "Geodude L12: Brian (Butterfree) 100%, fallback Nina (Mankey) 100%" in plan.describe()


@pytest.mark.unit
def test_a_fight_that_used_the_planned_fallback_is_reported_as_such_and_the_trainee_does_not_count_as_a_deviation():
    from modules.nuzlocke import boss_fight_log

    plan = _brock_plan()
    boss_fight_log.clear()
    boss_fight_log.note_turn(plan, "Geodude", 12, 0, "Mary (Pidgey)")
    boss_fight_log.note_turn(plan, "Geodude", 12, 4, "Nina (Mankey)")
    boss_fight_log.note_turn(plan, "Geodude", 12, 4, "Nina (Mankey)")  # a repeat turn adds nothing
    boss_fight_log.note_turn(plan, "Onix", 14, 4, "Nina (Mankey)")
    geodude, onix = boss_fight_log.finish(plan)
    assert (geodude["verdict"], geodude["fought"]) == ("fallback", ["Mary (Pidgey)", "Nina (Mankey)"])
    assert (onix["verdict"], onix["planned"]) == ("as_planned", "Nina")
    assert boss_fight_log.finish(plan) is None  # reported once


@pytest.mark.unit
def test_a_boss_pokemon_nobody_planned_for_fought_is_a_deviation_and_an_unseen_one_is_not_fought():
    from modules.nuzlocke import boss_fight_log

    plan = _brock_plan()
    boss_fight_log.clear()
    boss_fight_log.note_turn(plan, "Geodude", 12, 2, "Noel (Rattata)")
    geodude, onix = boss_fight_log.finish(plan)
    assert geodude["verdict"] == "deviated" and onix["verdict"] == "not_fought"


def partial_line(species, level, win, loss, category="incomplete", race=None):
    return NS(
        opponent_species=species,
        opponent_level=level,
        race_estimate=race,
        result=NS(
            category=NS(value=category), win_probability=win, loss_probability=loss, active_faint_probability=loss
        ),
    )


def test_an_unfinished_line_is_scored_not_called_nobody():
    """Run 164651: every Onix line was an unfinished search, yet Rattata won it. The plan names the best partial line."""

    readiness = NS(
        lead_party_index=0,
        lead_name="Joe",
        lead_assessments=(
            # Joe finished Geodude and left Onix unfinished with a small loss and a poor damage race.
            lead(0, "Joe", line("Geodude", 12, 1.0, 0.003), partial_line("Onix", 14, 0.0, 0.05, race=0.02)),
            # Jimmy's Onix line measured some wins and left most of the mass unresolved.
            lead(
                1,
                "Jimmy",
                line("Geodude", 12, 0.4, 0.2),
                partial_line("Onix", 14, 0.2, 0.1, "horizon_projection", race=0.45),
            ),
            lead(2, "Minnie", partial_line("Geodude", 12, 0.0, 0.0), partial_line("Onix", 14, 0.0, 0.0)),
        ),
    )
    plan = build_boss_plan("defeat_brock", readiness, ROSTER)
    onix = plan.answers[1]
    assert onix.primary is None and plan.uncovered == (1,)  # still not a finished answer
    assert (onix.partial, onix.partial_name) == (1, "Jimmy")
    assert onix.partial_win == pytest.approx(0.2)
    assert onix.partial_estimate == pytest.approx(
        0.45
    )  # the assessment's damage-race estimate, never below the measured win
    text = plan.describe()
    assert "NOBODY" not in text.split(";")[1]
    assert "best partial Jimmy" in text and "unresolved" in text


def test_a_line_that_measured_nothing_stays_nobody():
    readiness = NS(
        lead_party_index=0,
        lead_name="Joe",
        lead_assessments=(
            lead(0, "Joe", NS(opponent_species="Onix", opponent_level=14, result=NS(category="incomplete"))),
        ),
    )
    plan = build_boss_plan("b", readiness, ROSTER)
    assert plan.answers[1].partial is None and "NOBODY" in plan.describe()


def test_an_uncovered_slot_that_was_fought_reads_unplanned():
    from modules.nuzlocke.boss_fight_log import outcomes

    readiness = NS(
        lead_party_index=0,
        lead_name="Joe",
        lead_assessments=(lead(0, "Joe", line("Geodude", 12, 1.0, 0.0), partial_line("Onix", 14, 0.0, 0.05)),),
    )
    plan = build_boss_plan("defeat_brock", readiness, ROSTER)
    records = outcomes(plan, {0: [(0, "Joe")], 1: [(1, "Jimmy")]})
    assert [r["verdict"] for r in records] == ["as_planned", "unplanned"]


def test_an_unfinished_line_without_a_race_estimate_reports_only_its_lower_bound():
    readiness = NS(
        lead_party_index=0,
        lead_name="Joe",
        lead_assessments=(lead(0, "Joe", partial_line("Onix", 14, 0.1, 0.0)),),
    )
    onix = build_boss_plan("b", readiness, ROSTER).answers[1]
    assert onix.partial == 0 and onix.partial_estimate is None and onix.partial_win == pytest.approx(0.1)
    assert "at least 10%" in build_boss_plan("b", readiness, ROSTER).describe()
