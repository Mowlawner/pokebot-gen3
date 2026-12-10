"""A boss is entered with the lead its own assessment ranks best against the FIRST foe, and the assessment is waited for (run 62)."""

from types import SimpleNamespace
from unittest.mock import patch

from modules.battle_expectiminimax import SearchResultCategory
from modules.modes import campaign as campaign_module
from modules.trainer_readiness import TrainerLeadAssessment, TrainerLineAssessment


def line(win, faint, category=SearchResultCategory.TERMINAL_COMPLETE, species="Geodude"):
    result = SimpleNamespace(
        category=category, win_probability=win, active_faint_probability=faint, catastrophic_probability=faint
    )
    return TrainerLineAssessment(0, species, 12, result)


def lead(index, name, *lines, safe=False):
    wins = [l.result.win_probability for l in lines]
    faints = [l.result.active_faint_probability for l in lines]
    return TrainerLeadAssessment(index, name, "party", tuple(lines), True, safe, min(wins), max(faints), "x")


# Roxanne's roster against the run-62 party, from the offline reproduction of the live assessment.
TORCHIC = lead(
    0,
    "John",
    line(0.219, 0.781),
    line(0.219, 0.781),
    line(0.0, 0.05, SearchResultCategory.HORIZON_PROJECTION, "Nosepass"),
)
JACK = lead(1, "Jack", line(0.651, 0.349), line(0.651, 0.349), line(0.04, 0.96, species="Nosepass"))
JOSEPH = lead(
    2,
    "Joseph",
    line(0.578, 0.422),
    line(0.578, 0.422),
    line(0.0, 0.8, SearchResultCategory.HORIZON_PROJECTION, "Nosepass"),
)
LOTAD = lead(3, "Albert", line(1.0, 0.0), line(1.0, 0.0), line(0.0, 0.0, SearchResultCategory.INCOMPLETE, "Nosepass"))


def test_the_member_that_wins_the_opening_matchup_leads_even_if_a_later_line_is_unfinished():
    best = max((TORCHIC, JACK, JOSEPH, LOTAD), key=lambda assessment: assessment.rank)
    assert best.name == "Albert"  # the roster-wide worst case used to pick Jack here, and the fallback picked Torchic


def test_a_lead_is_judged_by_its_finished_opening_line_only():
    assert LOTAD.opening_line == (1.0, 0.0)
    assert TORCHIC.opening_line == (0.219, 0.781)
    unfinished = lead(5, "x", line(0.99, 0.0, SearchResultCategory.INCOMPLETE))
    assert unfinished.opening_line == (0.0, 1.0)  # an unfinished search proves nothing


def test_a_safe_full_roster_lead_still_outranks_everything():
    safe = lead(4, "Safe", line(0.9, 0.0), line(0.9, 0.0), line(0.9, 0.0), safe=True)
    assert max((LOTAD, safe), key=lambda assessment: assessment.rank).name == "Safe"


def test_equal_openings_fall_back_to_the_roster_wide_evidence():
    a = lead(1, "A", line(0.8, 0.0), line(0.1, 0.9))
    b = lead(2, "B", line(0.8, 0.0), line(0.7, 0.3))
    assert max((a, b), key=lambda assessment: assessment.rank).name == "B"


# -- waiting for the boss's assessment ---------------------------------------------------------------------------------------


def drive(generator, limit=50):
    steps = 0
    try:
        while steps < limit:
            next(generator)
            steps += 1
    except StopIteration:
        pass
    return steps


def patched(readiness_sequence, *, boss=True, checkpoint=object(), clock=None):
    context = SimpleNamespace()
    calls = iter(readiness_sequence)
    patches = [
        patch.object(campaign_module, "context", context),
        patch("modules.nuzlocke.readiness_diagnostics._is_boss_objective", return_value=boss),
        patch("modules.nuzlocke.resource_runtime._boss_checkpoint", return_value=checkpoint),
        patch.object(campaign_module, "assess_live_trainer_checkpoint", side_effect=lambda *a, **k: next(calls)),
        patch.object(campaign_module, "projected_trainer_experience", return_value=0),
        patch.object(campaign_module, "_pc_trainer_readiness_candidates", return_value=()),
        patch.object(campaign_module, "get_party", return_value=()),
        patch.object(campaign_module, "print_always"),
        patch.object(campaign_module.game_clock, "worker_wait_started"),
        patch.object(campaign_module.game_clock, "worker_wait_ended"),
    ]
    return context, patches


def run_wait(readiness_sequence, **kwargs):
    from contextlib import ExitStack

    context, patches = patched(readiness_sequence, **kwargs)
    with ExitStack() as stack:
        for p in patches:
            stack.enter_context(p)
        steps = drive(campaign_module._await_boss_assessment_for_lead(SimpleNamespace(objective_id="defeat_roxanne")))
    return context, steps


def readiness(done):
    return SimpleNamespace(
        lead_assessments=(LOTAD,) if done else (), status=SimpleNamespace(value="prepare"), lead_name="Albert"
    )


def test_it_waits_while_the_assessment_is_pending_then_publishes_it_for_the_lead_rule():
    context, steps = run_wait([readiness(False), readiness(False), readiness(True)])
    assert steps == 2  # two frames of waiting
    assert context.campaign_trainer_readiness.lead_assessments == (LOTAD,)
    assert context.campaign_trainer_checkpoint is not None


def test_an_assessment_that_is_already_there_costs_no_wait():
    context, steps = run_wait([readiness(True)])
    assert steps == 0 and context.campaign_trainer_readiness is not None


def test_it_does_nothing_for_an_objective_that_is_not_a_boss():
    context, steps = run_wait([], boss=False)
    assert steps == 0 and not hasattr(context, "campaign_trainer_readiness")


def test_it_gives_up_after_the_bounded_wait_and_chooses_without_it():
    from contextlib import ExitStack

    ticks = iter([0.0, 1.0, 999.0, 999.0])
    context, patches = patched([readiness(False)] * 5)
    patches.append(patch.object(campaign_module.time, "monotonic", side_effect=lambda: next(ticks)))
    with ExitStack() as stack:
        for p in patches:
            stack.enter_context(p)
        drive(campaign_module._await_boss_assessment_for_lead(SimpleNamespace(objective_id="defeat_roxanne")))
    assert not hasattr(context, "campaign_trainer_readiness")
